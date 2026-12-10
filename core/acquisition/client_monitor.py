"""Central Usenet client snapshot and acquisition reconciliation.

Network reads happen in :func:`collect_usenet_snapshot`, before a database
transaction is opened. Reconciliation persists business transitions only; live
progress, speed, ETA and byte counters remain owned by SABnzbd/NZBGet.
"""

from __future__ import annotations

import threading
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from core.acquisition.candidates import redact_sensitive_text
from core.acquisition.grabs import (
    STATUS_CANCEL_PENDING,
    STATUS_DOWNLOADING,
    STATUS_QUEUED,
    ensure_acquisition_grabs_schema,
    open_grabs,
    update_grab,
)
from core.acquisition.history import record_history_event
from core.acquisition.imports import record_download_completed
from core.acquisition.workflow import record_grab_cancelled, record_grab_outcome
from core.usenet_clients.base import UsenetClientAdapter, UsenetStatus
from utils.async_helpers import AsyncCallTimeout, run_async
from utils.logging_config import get_logger


logger = get_logger("acquisition.client_monitor")

# dd28-17: every external-client call below runs while `_cycle_lock` is held.
# An unbounded wait there is a silent, permanent stall of the whole persistence
# layer, so each one gets a budget generous enough for a slow SAB/NZBGet but
# far short of "forever".
CLIENT_CALL_TIMEOUT_S = 120


_ACTIVE_STATE_TO_STATUS = {
    "queued": STATUS_QUEUED,
    "paused": STATUS_QUEUED,
    "downloading": STATUS_DOWNLOADING,
    "extracting": STATUS_DOWNLOADING,
    "verifying": STATUS_DOWNLOADING,
    "repairing": STATUS_DOWNLOADING,
}


def _category_key(value: Any) -> str:
    return str(value or "").strip().casefold()


def _title_key(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    if text.casefold().endswith(".nzb"):
        text = text[:-4]
    return " ".join(text.split()).casefold()


# R4-C-7: the first journal retention sweep runs this long after start
FIRST_RETENTION_DELAY_S = 3600

# review 5 W2-WC-2: a job the client still has is refreshed this often, so
# updated_at reads "last seen in the client" without a write on every tick
SEEN_HEARTBEAT_S = 3600


@dataclass(frozen=True)
class UsenetJobSnapshot:
    id: str
    name: str
    state: str
    category: Optional[str]
    save_path: Optional[str]
    error: Optional[str]
    removed_by_user: bool = False

    @classmethod
    def from_status(cls, status: UsenetStatus) -> "UsenetJobSnapshot":
        job_id = str(status.id or "").strip()
        if not job_id:
            raise ValueError("Usenet client returned a job without an id")
        return cls(
            id=job_id,
            name=str(status.name or "").strip(),
            state=str(status.state or "unknown").strip().lower() or "unknown",
            category=(str(status.category).strip() if status.category is not None else None),
            save_path=(str(status.save_path).strip() if status.save_path else None),
            error=(redact_sensitive_text(status.error) if status.error else None),
            removed_by_user=bool(getattr(status, "removed_by_user", False)),
        )


@dataclass(frozen=True)
class UsenetClientSnapshot:
    client: str
    category: str
    jobs: Tuple[UsenetJobSnapshot, ...]
    lookup_errors: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ReconciliationResult:
    observed: Tuple[str, ...]
    updated: Tuple[str, ...]
    adopted: Tuple[str, ...]
    completed: Tuple[str, ...]
    failed: Tuple[str, ...]
    cancel_pending: Tuple[str, ...]
    missing: Tuple[str, ...]
    completed_without_path: Tuple[str, ...]
    ambiguous: Tuple[str, ...]
    unmatched_job_ids: Tuple[str, ...]


@dataclass(frozen=True)
class MonitorRunResult:
    open_grabs: int
    stale_submissions_failed: Tuple[str, ...] = ()
    reconciliation: Optional[ReconciliationResult] = None
    cancelled: Tuple[str, ...] = ()
    cancel_failed: Tuple[str, ...] = ()
    imports: Optional[Any] = None
    persistent_reconciliation: Optional[Any] = None
    skipped_reason: Optional[str] = None
    # review 5 W2-WC-2: closed because no configured client can see them
    unobservable_failed: Tuple[str, ...] = ()


async def collect_usenet_snapshot(
    adapter: UsenetClientAdapter,
    category: str,
    *,
    known_job_ids: Iterable[str] = (),
) -> UsenetClientSnapshot:
    """Read one category plus targeted known jobs from the external client.

    The returned type deliberately has no progress/bytes/speed fields. Known
    job ids receive a targeted fallback lookup because bulk history windows are
    finite in both supported clients.
    """
    category = str(category or "").strip()
    if not category:
        raise ValueError("Usenet acquisition category is required")
    if adapter is None or not adapter.is_configured():
        raise RuntimeError("No configured Usenet client is available")

    try:
        statuses = await adapter.get_all()
    except Exception as exc:  # noqa: BLE001 - adapter/network boundary
        raise RuntimeError(
            redact_sensitive_text(f"Usenet client snapshot failed: {exc}"),
        ) from exc
    if statuses is None:
        raise RuntimeError("Usenet client snapshot returned no result")

    known = {str(job_id).strip() for job_id in known_job_ids if str(job_id).strip()}
    jobs: Dict[str, UsenetJobSnapshot] = {}
    for status in statuses:
        job = UsenetJobSnapshot.from_status(status)
        if _category_key(job.category) == _category_key(category) or job.id in known:
            jobs[job.id] = job

    lookup_errors = []
    for job_id in sorted(known - jobs.keys()):
        try:
            status = await adapter.get_status(job_id)
        except Exception:  # noqa: BLE001 - one failed lookup is isolated
            lookup_errors.append(job_id)
            continue
        if status is not None:
            job = UsenetJobSnapshot.from_status(status)
            if job.id == job_id:
                jobs[job.id] = job

    return UsenetClientSnapshot(
        client=adapter.__class__.__name__,
        category=category,
        jobs=tuple(jobs[job_id] for job_id in sorted(jobs)),
        lookup_errors=tuple(lookup_errors),
    )


# dd28-15: SABnzbd's job list deliberately includes its HISTORY (the adapter
# asks for the last 50), so already-finished jobs from *earlier* grabs are in
# the snapshot. Adopting one of those binds a brand-new grab to a consumed
# directory: `reconcile_usenet_snapshot` then sees state == "completed" with a
# save_path and calls record_download_completed on a path that was already
# imported or deleted — a phantom completion with no error anywhere. Adoption
# is about attaching to work still in flight, so only non-terminal jobs
# qualify. This also keeps the one-to-one `near_title` pairing (dd28-44) working,
# which practically never fired because history flooded `remaining_jobs`.
_TERMINAL_CLIENT_STATES = frozenset({
    "completed", "complete", "failed", "error", "cancelled", "canceled",
    "deleted", "removed",
})


def _is_adoptable_job(job: UsenetJobSnapshot) -> bool:
    return str(job.state or "").strip().lower() not in _TERMINAL_CLIENT_STATES


def _adoption_pairs(
    unresolved: list[dict], unknown_jobs: list[UsenetJobSnapshot],
) -> Tuple[list[tuple[dict, UsenetJobSnapshot, str]], list[str]]:
    pairs: list[tuple[dict, UsenetJobSnapshot, str]] = []
    ambiguous: list[str] = []
    remaining_grabs = list(unresolved)
    remaining_jobs = list(unknown_jobs)

    grab_titles: Dict[str, list[dict]] = {}
    job_titles: Dict[str, list[UsenetJobSnapshot]] = {}
    for grab in remaining_grabs:
        key = _title_key(grab.get("title"))
        if key:
            grab_titles.setdefault(key, []).append(grab)
    for job in remaining_jobs:
        key = _title_key(job.name)
        if key:
            job_titles.setdefault(key, []).append(job)

    for key in sorted(set(grab_titles) & set(job_titles)):
        grabs = grab_titles[key]
        jobs = job_titles[key]
        if len(grabs) == 1 and len(jobs) == 1:
            pair = (grabs[0], jobs[0], "exact_title")
            pairs.append(pair)
            remaining_grabs.remove(grabs[0])
            remaining_jobs.remove(jobs[0])
        else:
            ambiguous.extend(str(grab["download_id"]) for grab in grabs)

    # never title-blind: the category is shared (the wishlist's usenet
    # plugin, the video side), and "one grab, one leftover job" bound a stuck
    # grab to someone else's download and imported the wrong release. one of
    # each still pairs when the client only reworded the title (dots for
    # spaces, a release tag), never when it names something else
    if (len(remaining_grabs) == 1 and len(remaining_jobs) == 1
            and _near_title(remaining_grabs[0].get("title"), remaining_jobs[0].name)):
        pairs.append((remaining_grabs[0], remaining_jobs[0], "near_title"))
        remaining_grabs.clear()
        remaining_jobs.clear()
    elif remaining_grabs and remaining_jobs:
        ambiguous.extend(str(grab["download_id"]) for grab in remaining_grabs)

    return pairs, sorted(set(ambiguous))


def _near_title(grab_title: Any, job_name: Any) -> bool:
    """the same release, reworded: one title's words all in the other's"""
    import re
    a = set(re.findall(r"\w+", _title_key(grab_title)))
    b = set(re.findall(r"\w+", _title_key(job_name)))
    if not a or not b:
        return False
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return len(small) >= 2 and small <= big


def _isolated(conn: Any, download_id: str, apply: Any, *args: Any, **kwargs: Any) -> bool:
    """Apply one grab's terminal transition under its own savepoint.

    The snapshot is applied in one transaction, and a grab whose request has
    already moved on (no longer ``grabbing``) raises. Unguarded, that rolled
    back every other grab's transition with it, on every cycle. Now it rolls
    back alone, says so, and the rest stand."""
    conn.execute("SAVEPOINT acquisition_grab")
    try:
        apply(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - one grab never blocks the others
        conn.execute("ROLLBACK TO SAVEPOINT acquisition_grab")
        conn.execute("RELEASE SAVEPOINT acquisition_grab")
        logger.warning("Usenet reconcile: grab %s left as it was: %s", download_id, exc)
        return False
    conn.execute("RELEASE SAVEPOINT acquisition_grab")
    return True


def _seen_at(grab: dict) -> Optional[float]:
    from core.acquisition.reconciler import _timestamp
    return _timestamp(grab.get("updated_at"))


def _missing_ttl(value: Any) -> int:
    from core.acquisition.reconciler import (
        DEFAULT_EVIDENCE_TTL_SECONDS,
        MIN_EVIDENCE_TTL_SECONDS,
    )
    try:
        ttl = int(value) if value is not None else DEFAULT_EVIDENCE_TTL_SECONDS
    except (TypeError, ValueError):
        ttl = DEFAULT_EVIDENCE_TTL_SECONDS
    return max(ttl, MIN_EVIDENCE_TTL_SECONDS)


def _fail_if_unseen(conn: Any, grab: dict, now: float, ttl: int, error: str) -> bool:
    """close a grab its client has not shown for ``ttl`` seconds (a runtime
    failure, so the release is never blocklisted)"""
    seen = _seen_at(grab)
    if seen is None or now - seen < ttl:
        return False
    request = conn.execute(
        "SELECT status FROM acquisition_requests WHERE id=?",
        (grab["acquisition_request_id"],)).fetchone()
    if request is None or request[0] != "grabbing":
        # nothing to close it into, and retrying would only log every cycle
        return False
    download_id = str(grab["download_id"])
    return _isolated(conn, download_id, record_grab_outcome,
                     conn, download_id, completed=False, error=error,
                     failure_kind="runtime")


def fail_unobservable_grabs(
    conn: Any,
    *,
    now: Optional[float] = None,
    missing_ttl_seconds: Optional[int] = None,
) -> Tuple[str, ...]:
    """with no usenet client configured nothing can see these jobs; age them
    out on the same clock the persistent reconciler used (review 5 W2-WC-2)"""
    timestamp = time.time() if now is None else float(now)
    ttl = _missing_ttl(missing_ttl_seconds)
    failed = []
    for grab in open_grabs(conn, "usenet"):
        if (grab.get("acquisition_request_id") and grab.get("external_job_id")
                and grab["status"] != STATUS_CANCEL_PENDING
                and _fail_if_unseen(conn, grab, timestamp, ttl,
                                    "No usenet client is configured to finish this job")):
            failed.append(str(grab["download_id"]))
    return tuple(sorted(failed))


def reconcile_usenet_snapshot(
    conn: Any,
    snapshot: UsenetClientSnapshot,
    *,
    now: Optional[float] = None,
    missing_ttl_seconds: Optional[int] = None,
) -> ReconciliationResult:
    """Apply one client snapshot in the caller's short DB transaction.

    review 5 W2-WC-2: this monitor owns its grabs' lifetime. the persistent
    reconciler no longer ages them out, because a job sitting in the client's
    queue for a day is alive. a job the client has dropped is closed here,
    once it has been gone longer than ``missing_ttl_seconds`` since last seen.
    """
    ensure_acquisition_grabs_schema(conn)
    timestamp = time.time() if now is None else float(now)
    missing_ttl = _missing_ttl(missing_ttl_seconds)
    all_open = [
        grab for grab in open_grabs(conn, "usenet")
        if grab.get("acquisition_request_id")
    ]
    jobs = {job.id: job for job in snapshot.jobs}
    attached: Dict[str, list[dict]] = {}
    for grab in all_open:
        job_id = grab.get("external_job_id")
        if job_id:
            attached.setdefault(str(job_id), []).append(grab)

    # every job SoulSync already follows, whichever feature submitted it
    known_ids = set(attached) | {
        str(grab["external_job_id"]) for grab in open_grabs(conn, "usenet")
        if grab.get("external_job_id")}
    unknown_jobs = [
        job for job in snapshot.jobs
        if job.id not in known_ids
        and _category_key(job.category) == _category_key(snapshot.category)
        and _is_adoptable_job(job)
    ]
    # ACQ-03: a grab whose submission had merely STARTED when the process died
    # is exactly as adoptable as one whose call timed out — in both cases the
    # client may be running the transfer under a job id we never stored.
    from core.acquisition.submission import SUBMISSION_IN_FLIGHT_STATES

    unresolved = [
        grab for grab in all_open
        if not grab.get("external_job_id")
        and grab.get("last_client_state") in SUBMISSION_IN_FLIGHT_STATES
        and _category_key(grab.get("category")) in {"", _category_key(snapshot.category)}
    ]
    adoption_pairs, ambiguous = _adoption_pairs(unresolved, unknown_jobs)
    adopted = []
    for grab, job, strategy in adoption_pairs:
        update_grab(
            conn,
            grab["download_id"],
            external_job_id=job.id,
            client=snapshot.client,
            category=snapshot.category,
            adopted=True,
            clear_error=True,
        )
        record_history_event(
            conn,
            "client_job_adopted",
            request_id=grab["acquisition_request_id"],
            candidate_id=grab.get("release_candidate_id"),
            download_id=grab["download_id"],
            payload={
                "source": "usenet",
                "client": snapshot.client,
                "category": snapshot.category,
                "strategy": strategy,
            },
        )
        grab = dict(grab)
        grab.update({
            "external_job_id": job.id,
            "client": snapshot.client,
            "category": snapshot.category,
            "adopted": 1,
            "error": None,
        })
        attached[job.id] = [grab]
        known_ids.add(job.id)
        adopted.append(grab["download_id"])

    observed = []
    updated = []
    completed = []
    failed = []
    cancel_pending = []
    missing = []
    completed_without_path = []
    conflicts = []

    for job_id, grabs in sorted(attached.items()):
        if len(grabs) != 1:
            conflicts.extend(str(grab["download_id"]) for grab in grabs)
            continue
        grab = grabs[0]
        download_id = str(grab["download_id"])
        if grab.get("client") and grab["client"] != snapshot.client:
            # another client's job: this one can never see it
            if grab["status"] != STATUS_CANCEL_PENDING and _fail_if_unseen(
                    conn, grab, timestamp, missing_ttl,
                    "Sent to a usenet client that is no longer the active one"):
                failed.append(download_id)
            else:
                conflicts.append(download_id)
            continue
        if grab["status"] == STATUS_CANCEL_PENDING:
            cancel_pending.append(download_id)
            job = jobs.get(job_id)
            if job is None:
                if job_id not in snapshot.lookup_errors:
                    missing.append(download_id)
                continue
            observed.append(download_id)
            if grab.get("last_client_state") != job.state:
                update_grab(conn, download_id, last_client_state=job.state)
                updated.append(download_id)
            continue

        job = jobs.get(job_id)
        if job is None:
            if job_id not in snapshot.lookup_errors:
                missing.append(download_id)
                if _fail_if_unseen(conn, grab, timestamp, missing_ttl,
                                   "The usenet client no longer has this job"):
                    failed.append(download_id)
            continue
        observed.append(download_id)
        seen = _seen_at(grab)
        if seen is None or timestamp - seen >= SEEN_HEARTBEAT_S:
            # last-seen heartbeat; a status change below writes it anyway
            update_grab(conn, download_id)

        business_status = _ACTIVE_STATE_TO_STATUS.get(job.state)
        if business_status is not None:
            if (
                grab.get("status") != business_status
                or grab.get("last_client_state") != job.state
                or grab.get("client") != snapshot.client
            ):
                update_grab(
                    conn,
                    download_id,
                    status=business_status,
                    client=snapshot.client,
                    category=grab.get("category") or job.category or snapshot.category,
                    last_client_state=job.state,
                    clear_error=True,
                )
                updated.append(download_id)
            continue

        if job.state == "completed":
            if not job.save_path:
                completed_without_path.append(download_id)
                if grab.get("last_client_state") != job.state:
                    update_grab(conn, download_id, last_client_state=job.state)
                    updated.append(download_id)
                continue
            if _isolated(conn, download_id, record_download_completed,
                         conn, download_id, output_path=job.save_path, client_state=job.state):
                completed.append(download_id)
            continue

        if job.state == "failed":
            # a job someone deleted in the client ends the grab, but the
            # release did nothing wrong: no blocklist for it
            if _isolated(conn, download_id, record_grab_outcome,
                         conn,
                         download_id,
                         completed=False,
                         error=job.error or (
                             "Removed in the usenet client" if job.removed_by_user
                             else "Usenet client reported failure"),
                         failure_kind="runtime" if job.removed_by_user else "candidate"):
                failed.append(download_id)
            continue

        if grab.get("last_client_state") != job.state:
            update_grab(conn, download_id, last_client_state=job.state)
            updated.append(download_id)

    matched_jobs = set(attached)
    unmatched_job_ids = tuple(sorted(job.id for job in unknown_jobs if job.id not in matched_jobs))
    return ReconciliationResult(
        observed=tuple(sorted(set(observed))),
        updated=tuple(sorted(set(updated))),
        adopted=tuple(sorted(set(adopted))),
        completed=tuple(sorted(set(completed))),
        failed=tuple(sorted(set(failed))),
        cancel_pending=tuple(sorted(set(cancel_pending))),
        missing=tuple(sorted(set(missing))),
        completed_without_path=tuple(sorted(set(completed_without_path))),
        ambiguous=tuple(sorted(set(ambiguous + conflicts))),
        unmatched_job_ids=unmatched_job_ids,
    )


def fail_stale_local_submissions(
    conn: Any,
    *,
    created_before: str,
) -> Tuple[str, ...]:
    """Fail pre-process grabs that never reached the external client.

    ACQ-03: every state in ``SUBMISSION_IN_FLIGHT_STATES`` is excluded, because
    the client may already hold the grab. ``submission_unknown`` alone was not
    enough — it is only ever written from an exception handler, which a process
    that dies inside ``add_nzb`` never runs. ``submission_started`` is committed
    before the network call, so what is left with no marker at all is what was
    provably never sent. Rows created by the current process are excluded by the
    process-start timestamp, so a slow live ``add_nzb`` call cannot race this
    cleanup.
    """
    from core.acquisition.submission import SUBMISSION_IN_FLIGHT_STATES

    failed = []
    for grab in open_grabs(conn, "usenet"):
        if (
            grab.get("acquisition_request_id")
            and grab["status"] == "submitting"
            and not grab.get("external_job_id")
            and grab.get("last_client_state") not in SUBMISSION_IN_FLIGHT_STATES
            and str(grab.get("created_at") or "") < str(created_before)
        ):
            record_grab_outcome(
                conn,
                grab["download_id"],
                completed=False,
                error="Lost before client submission during process restart",
                failure_kind="runtime",
            )
            failed.append(str(grab["download_id"]))
    return tuple(sorted(failed))


class UsenetAcquisitionMonitor:
    """Restart-safe periodic owner of request-bound Usenet client state."""

    def __init__(
        self,
        connection_factory: Callable[[], Any],
        *,
        adapter_getter: Optional[Callable[[], Optional[UsenetClientAdapter]]] = None,
        category_getter: Optional[Callable[[], Any]] = None,
        interval_getter: Optional[Callable[[], Any]] = None,
        process_started_at: Optional[str] = None,
        import_pipeline_runner: Optional[Callable[[], Any]] = None,
        persistent_reconciler_runner: Optional[Callable[[], Any]] = None,
        missing_ttl_getter: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._connection_factory = connection_factory
        self._adapter_getter = adapter_getter or self._default_adapter
        self._category_getter = category_getter or self._default_category
        self._interval_getter = interval_getter or (lambda: 15.0)
        self._import_pipeline_runner = (
            import_pipeline_runner or self._default_import_pipeline)
        self._persistent_reconciler_runner = persistent_reconciler_runner
        # ticks in a row the reconciler found the database busy (#2581)
        self._reconcile_busy = 0
        self._missing_ttl_getter = missing_ttl_getter
        self._process_started_at = process_started_at or datetime.now(
            timezone.utc,
        ).strftime("%Y-%m-%d %H:%M:%S")
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._cycle_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._last_result: Optional[MonitorRunResult] = None
        self._last_error: Optional[str] = None
        self._last_logged_error: Optional[str] = None
        self._cancel_missing_counts: Dict[str, int] = {}
        # G04-4: the journal's retention sweep, once a day. R4-C-7: the first
        # one waits an hour after start, not the first cycle, when startup
        # is busiest and a long journal makes the first sweep the biggest
        self._last_retention_at = time.monotonic() - self.RETENTION_INTERVAL_S + FIRST_RETENTION_DELAY_S

    @staticmethod
    def _default_adapter() -> Optional[UsenetClientAdapter]:
        from core.usenet_clients import get_active_adapter
        return get_active_adapter()

    def _default_import_pipeline(self) -> Any:
        from core.acquisition.import_pipeline import advance_open_imports
        return advance_open_imports(self._connection_factory)

    RETENTION_INTERVAL_S = 24 * 3600

    def _run_retention(self) -> None:
        """settled acquisition rows past their retention, once a day; never
        stops the cycle"""
        now = time.monotonic()
        if now - self._last_retention_at < self.RETENTION_INTERVAL_S:
            return
        self._last_retention_at = now
        try:
            from core.acquisition.retention import prune_acquisition_journal, retention_days
            conn = self._connection_factory()
            try:
                prune_acquisition_journal(conn, days=retention_days())
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - monitor must stay alive
            logger.warning("Acquisition journal retention skipped: %s", redact_sensitive_text(exc))

    def _run_import_pipeline(self) -> Any:
        try:
            return self._import_pipeline_runner()
        except Exception as exc:  # noqa: BLE001 - monitor must stay alive
            logger.warning(
                "Acquisition import pipeline cycle failed: %s",
                redact_sensitive_text(exc),
            )
            return None

    def _run_persistent_reconciler(self) -> Any:
        if self._persistent_reconciler_runner is None:
            return None
        try:
            result = self._persistent_reconciler_runner()
        except Exception as exc:  # noqa: BLE001 - one audit must not stop monitor
            if _is_lock_error(exc):
                # busy: the run rolled back, nothing was applied or inferred,
                # the next tick tries again. said once a streak with where and
                # which code, not every 15 s (#2581)
                self._reconcile_busy += 1
                if self._reconcile_busy in (1, 10) or self._reconcile_busy % 100 == 0:
                    logger.warning(
                        "Persistent acquisition reconciliation skipped, database busy "
                        "(%s, %d tick(s) in a row; nothing applied, retried next tick) at %s",
                        getattr(exc, "sqlite_errorname", None) or "SQLITE_BUSY",
                        self._reconcile_busy, _where(exc),
                    )
                return None
            logger.warning(
                "Persistent acquisition reconciliation failed: %s",
                redact_sensitive_text(exc),
            )
            return None
        if self._reconcile_busy:
            logger.info("Persistent acquisition reconciliation ran again after %d busy tick(s)",
                        self._reconcile_busy)
            self._reconcile_busy = 0
        return result

    @staticmethod
    def _default_category() -> str:
        from core.settings import config_manager
        return str(config_manager.get(
            "usenet_client.category", "soulsync") or "soulsync")

    def _interval(self) -> float:
        try:
            return max(0.05, float(self._interval_getter()))
        except (TypeError, ValueError):
            return 15.0

    def _has_live_work(self) -> bool:
        """one cheap read: an open grab, a request still grabbing, an import
        or a recovery under way. unreadable means yes (never skip real work)"""
        conn = self._connection_factory()
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('acquisition_grabs','acquisition_requests','acquisition_imports',"
                "'acquisition_quarantine_recoveries')")}
            checks = []
            if "acquisition_grabs" in tables:
                # a grab with no request is the plugins' own (legacy per-track,
                # album bundles): neither reconciler reads it (review 5 W2-WC-7)
                checks.append("SELECT 1 FROM acquisition_grabs "
                              "WHERE status NOT IN ('completed','failed','cancelled') "
                              "AND acquisition_request_id IS NOT NULL")
            if "acquisition_requests" in tables:
                checks.append("SELECT 1 FROM acquisition_requests WHERE status='grabbing'")
            if "acquisition_imports" in tables:
                checks.append("SELECT 1 FROM acquisition_imports "
                              "WHERE status IN ('pending','matching','importing')")
            if "acquisition_quarantine_recoveries" in tables:
                checks.append("SELECT 1 FROM acquisition_quarantine_recoveries "
                              "WHERE status IN ('recovered','reimporting')")
            return any(conn.execute(q + " LIMIT 1").fetchone() for q in checks)
        except Exception:  # noqa: BLE001
            return True
        finally:
            conn.close()

    def _read_open_grabs(self) -> Tuple[Tuple[dict, ...], Tuple[str, ...]]:
        conn = self._connection_factory()
        try:
            ensure_acquisition_grabs_schema(conn)
            stale = fail_stale_local_submissions(
                conn,
                created_before=self._process_started_at,
            )
            grabs = tuple(
                grab for grab in open_grabs(conn, "usenet")
                if grab.get("acquisition_request_id")
            )
            conn.commit()
            return grabs, stale
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _missing_ttl(self) -> Optional[int]:
        if self._missing_ttl_getter is None:
            return None
        try:
            return int(self._missing_ttl_getter())
        except Exception:  # noqa: BLE001 - a bad setting falls back to the default
            return None

    def _fail_unobservable(self) -> Tuple[str, ...]:
        conn = self._connection_factory()
        try:
            failed = fail_unobservable_grabs(
                conn, missing_ttl_seconds=self._missing_ttl())
            conn.commit()
            return failed
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _apply_snapshot(
        self, snapshot: UsenetClientSnapshot,
    ) -> ReconciliationResult:
        ttl = self._missing_ttl()
        conn = self._connection_factory()
        try:
            result = reconcile_usenet_snapshot(
                conn, snapshot, missing_ttl_seconds=ttl)
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _load_cancel_targets(
        self, download_ids: Iterable[str],
    ) -> Dict[str, str]:
        with closing(self._connection_factory()) as conn:
            from core.acquisition.grabs import get_grab
            targets = {}
            for download_id in download_ids:
                grab = get_grab(conn, download_id)
                if grab and grab.get("external_job_id"):
                    targets[str(download_id)] = str(grab["external_job_id"])
            return targets

    def _persist_cancelled(self, download_ids: Iterable[str]) -> Tuple[str, ...]:
        ids = tuple(sorted(set(str(item) for item in download_ids)))
        if not ids:
            return ()
        conn = self._connection_factory()
        try:
            for download_id in ids:
                record_grab_cancelled(conn, download_id)
            conn.commit()
            return ids
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _finish_cancellations(
        self,
        adapter: UsenetClientAdapter,
        result: ReconciliationResult,
    ) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
        targets = self._load_cancel_targets(result.cancel_pending)
        pending_ids = set(result.cancel_pending)
        missing_ids = pending_ids & set(result.missing)
        for download_id in set(self._cancel_missing_counts) - pending_ids:
            self._cancel_missing_counts.pop(download_id, None)
        confirmed = set()
        failed = set()
        for download_id in result.cancel_pending:
            if download_id in missing_ids:
                misses = self._cancel_missing_counts.get(download_id, 0) + 1
                self._cancel_missing_counts[download_id] = misses
                if misses >= 3:
                    confirmed.add(download_id)
                continue
            self._cancel_missing_counts.pop(download_id, None)
            job_id = targets.get(download_id)
            if not job_id:
                failed.add(download_id)
                continue
            try:
                removed = bool(run_async(
                    adapter.remove(job_id, delete_files=False),
                    timeout=CLIENT_CALL_TIMEOUT_S))
            except Exception as exc:  # noqa: BLE001 - external client boundary
                logger.warning(
                    "Usenet acquisition cancel remains pending for %s: %s",
                    download_id,
                    redact_sensitive_text(exc),
                )
                removed = False
            if removed:
                confirmed.add(download_id)
            else:
                failed.add(download_id)
        persisted = self._persist_cancelled(confirmed)
        for download_id in persisted:
            self._cancel_missing_counts.pop(download_id, None)
        return persisted, tuple(sorted(failed))

    def run_once(self) -> MonitorRunResult:
        """Run one complete read/network/reconcile cycle synchronously."""
        if not self._cycle_lock.acquire(blocking=False):
            return MonitorRunResult(
                open_grabs=0,
                skipped_reason="cycle_in_progress",
            )
        try:
            # the reconciler polls every download client, copies every task
            # and reads every quarantine sidecar: only when something is
            # actually in flight (an idle install did all that every 15 s)
            persistent_result = (self._run_persistent_reconciler()
                                 if self._has_live_work() else None)
            # Evidence reconciliation must precede the import coordinator's
            # legacy seven-day fallback sweep.  That preserves a real indexed
            # completion or quarantine sidecar instead of aging it out first.
            imports_result = self._run_import_pipeline()
            self._run_retention()
            grabs, stale = self._read_open_grabs()
            if not grabs:
                result = MonitorRunResult(
                    open_grabs=0,
                    stale_submissions_failed=stale,
                    imports=imports_result,
                    persistent_reconciliation=persistent_result,
                    skipped_reason="no_open_grabs",
                )
                self._record_success(result)
                return result

            adapter = self._adapter_getter()
            if adapter is None or not adapter.is_configured():
                unobservable = self._fail_unobservable()
                result = MonitorRunResult(
                    open_grabs=len(grabs) - len(unobservable),
                    stale_submissions_failed=stale,
                    unobservable_failed=unobservable,
                    imports=imports_result,
                    persistent_reconciliation=persistent_result,
                    skipped_reason="client_unconfigured",
                )
                self._record_success(result)
                return result

            category = str(
                self._category_getter() or "soulsync",
            ).strip() or "soulsync"
            known_ids = tuple(
                str(grab["external_job_id"])
                for grab in grabs if grab.get("external_job_id")
            )
            snapshot = run_async(
                collect_usenet_snapshot(
                    adapter,
                    category,
                    known_job_ids=known_ids,
                ),
                timeout=CLIENT_CALL_TIMEOUT_S,
            )
            reconciliation = self._apply_snapshot(snapshot)
            cancelled, cancel_failed = self._finish_cancellations(
                adapter, reconciliation)
            result = MonitorRunResult(
                open_grabs=len(grabs),
                stale_submissions_failed=stale,
                reconciliation=reconciliation,
                cancelled=cancelled,
                cancel_failed=cancel_failed,
                imports=imports_result,
                persistent_reconciliation=persistent_result,
            )
            self._record_success(result)
            if reconciliation.ambiguous:
                logger.warning(
                    "Usenet acquisition adoption is ambiguous for %d grab(s)",
                    len(reconciliation.ambiguous),
                )
            return result
        except AsyncCallTimeout as exc:
            # dd28-17: this used to be an unbounded wait taken while holding
            # `_cycle_lock`, so ONE hung client call stopped Usenet
            # reconciliation, the import pipeline and cancel completion for
            # good — while status() kept reporting running=True, last_error=None.
            safe_error = f"download client did not respond: {exc}"
            with self._state_lock:
                self._last_error = safe_error
            logger.warning("Usenet acquisition monitor cycle timed out: %s", exc)
            return MonitorRunResult(open_grabs=0, skipped_reason="client_timeout")
        except Exception as exc:
            safe_error = redact_sensitive_text(exc)
            with self._state_lock:
                self._last_error = safe_error
            if safe_error != self._last_logged_error:
                logger.warning(
                    "Usenet acquisition monitor cycle failed: %s", safe_error)
                self._last_logged_error = safe_error
            raise
        finally:
            self._cycle_lock.release()

    def _record_success(self, result: MonitorRunResult) -> None:
        with self._state_lock:
            self._last_result = result
            self._last_error = None
        self._last_logged_error = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception:  # noqa: BLE001 - run_once logs sanitized detail
                logger.debug("Usenet acquisition cycle will retry after its interval")
            self._wake_event.wait(self._interval())
            self._wake_event.clear()
        with self._state_lock:
            self._running = False

    def start(self) -> None:
        with self._state_lock:
            if self._running:
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._running = True
            self._thread = threading.Thread(
                target=self._run,
                daemon=True,
                name="UsenetAcquisitionMonitor",
            )
            self._thread.start()
        logger.info("Usenet acquisition monitor started")

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
        still_alive = bool(thread is not None and thread.is_alive())
        with self._state_lock:
            self._running = still_alive
            self._thread = thread if still_alive else None
        if still_alive:
            logger.warning(
                "Usenet acquisition monitor is still leaving client I/O")
        else:
            logger.info("Usenet acquisition monitor stopped")

    def notify_submission(self, *_args: Any) -> None:
        """Wake the monitor after a durable external submission."""
        self._wake_event.set()

    def status(self) -> Dict[str, Any]:
        with self._state_lock:
            return {
                "running": self._running,
                "last_error": self._last_error,
                "last_result": self._last_result,
            }


__all__ = [
    "MonitorRunResult",
    "ReconciliationResult",
    "UsenetAcquisitionMonitor",
    "UsenetClientSnapshot",
    "UsenetJobSnapshot",
    "collect_usenet_snapshot",
    "fail_stale_local_submissions",
    "fail_unobservable_grabs",
    "reconcile_usenet_snapshot",
]


def _is_lock_error(exc: BaseException) -> bool:
    """sqlite said busy or locked: the run waited out its timeout"""
    import sqlite3
    return isinstance(exc, sqlite3.OperationalError) and any(
        w in str(exc).lower() for w in ("database is locked", "database is busy", "busy"))


def _where(exc: BaseException) -> str:
    """the innermost SoulSync line the error came from"""
    import traceback
    for frame in reversed(traceback.extract_tb(exc.__traceback__)):
        path = frame.filename.replace("\\", "/")
        if "/site-packages/" not in path and "/lib/python" not in path:
            return f"{path.rsplit('/', 2)[-2]}/{path.rsplit('/', 1)[-1]}:{frame.lineno} in {frame.name}"
    return "unknown"
