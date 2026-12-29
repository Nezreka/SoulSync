"""Durable background jobs for the games side (#2766 #2772 #2773 #2775).

Indexing a collection in place and syncing DAT catalogs run as jobs whose
state lives in the games database (database/games_jobs.py), not in a
request or a page: any page can find a running job again and follow it,
and a server restart leaves it "interrupted" and resumable rather than
lost. One active job per collection (and one catalog sync at a time) is
held by the database itself.

An index job can be paused and resumed: pausing stops at the next file
boundary after the batch in flight is written; resuming carries on from
the checkpoint (core/games/index_in_place.py). Cancel keeps what was
indexed and keeps the report. Nothing here ever writes to the collection.

The list / get shape is the same for every kind, so an activity view can
show them side by side: id, kind, title, collection, state, phase, start,
elapsed, progress and a summary.

Assumes one server process (gunicorn runs one worker): a "running" row no
thread of this process is running was cut off by a restart.
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from database.games_jobs import ActiveJobExists
from utils.logging_config import get_logger

logger = get_logger("games_jobs")

KIND_INDEX = "index"
KIND_DAT_SYNC = "dat_sync"
_ETA_MIN_S = 60.0  # no ETA before a minute of steady work
_ETA_MIN_FRACTION = 0.02


class _Live:
    """what only the running thread knows: its stop signal and a snapshot
    of the progress taken at each checkpoint (read by the API threads)"""

    def __init__(self, job_id: str, active_s: float, bytes_done: int):
        self.job_id = job_id
        self.signal: str | None = None  # "pause" | "cancel"
        self.phase = "Starting"
        self.snapshot: dict = {}
        self.state: dict | None = None
        self.run_started = time.time()
        self.active_base = active_s
        self.bytes_at_start = bytes_done
        self.thread: threading.Thread | None = None
        # a resume that came in while a pause was being written out
        self.resume_after = False

    def active_s(self) -> float:
        return self.active_base + (time.time() - self.run_started)


_lock = threading.Lock()
_live: dict[str, _Live] = {}


def _store(library):
    return library.db.jobs


def _nudge() -> None:
    """a job started, changed or finished: the Activity view (#2769) and the
    bell fetch again. games jobs are the server's, so it goes to the admins"""
    try:
        from core import activity

        activity.notify(None)
    except Exception:  # noqa: BLE001 - a nudge is a nicety
        logger.debug("activity nudge failed", exc_info=True)


def reconcile(library) -> None:
    """a 'running' row no thread runs: the server restarted under it"""
    store = _store(library)
    with _lock:
        dead = [jid for jid in store.running_job_ids() if jid not in _live]
    if dead:
        n = store.mark_interrupted(dead)
        if n:
            logger.info("%d games job(s) were cut off by a restart and wait to be resumed", n)


# ── public shape ────────────────────────────────────────────────────────
def _index_summary(progress: dict) -> dict:
    from core.games.index_in_place import summarize

    return summarize(progress) if progress.get("systems") is not None else {}


def _eta(live: _Live | None, progress: dict) -> float | None:
    """seconds left, only when it can be trusted: a minute of work in this
    run, some of the bytes done, and a steady rate"""
    if live is None or not progress.get("counted"):
        return None
    total = int(progress.get("bytes_total") or 0)
    done = int(progress.get("bytes_done") or 0)
    run_s = time.time() - live.run_started
    run_bytes = done - live.bytes_at_start
    if total <= 0 or done >= total or run_s < _ETA_MIN_S or run_bytes <= 0:
        return None
    if done / total < _ETA_MIN_FRACTION:
        return None
    return round((total - done) / (run_bytes / run_s))


def public(library, row: dict, *, with_report: bool = False) -> dict:
    with _lock:
        live = _live.get(row["id"])
    progress = row.get("progress") or {}
    phase = row.get("phase") or ""
    elapsed = float(row.get("active_s") or 0)
    if live is not None and row["state"] == "running":
        if live.snapshot:
            progress = live.snapshot
        current = (live.state or {}).get("current")
        if current is not None:
            progress = {**progress, "current": current}
        phase = live.phase
        elapsed = live.active_s()
    out: dict[str, Any] = {
        "job_id": row["id"],
        "kind": row["kind"],
        "title": row.get("title") or "",
        "collection_id": row.get("collection_id"),
        "state": row["state"],
        "phase": phase,
        "started_at": row["started_at"],
        "finished_at": row.get("finished_at"),
        "updated_at": row.get("updated_at"),
        "elapsed_s": round(elapsed, 1),
        "error": row.get("error"),
        "params": row.get("params") or {},
    }
    if row["kind"] == KIND_INDEX:
        out["progress"] = {
            "files_total": progress.get("files_total", 0),
            "files_done": progress.get("files_done", 0),
            "bytes_total": progress.get("bytes_total", 0),
            "bytes_done": progress.get("bytes_done", 0),
            "counted": bool(progress.get("counted")),
            "current": progress.get("current"),
            "systems": [
                {k: r.get(k) for k in (
                    "folder", "system", "state", "error", "files_total", "files_done", "bytes_total",
                    "bytes_done", "verified", "new", "already", "updated", "unverified", "failed",
                    "playlists", "rechecked", "games", "disc_sets", "reused",
                )}
                for r in progress.get("systems") or []
            ],
            "eta_s": _eta(live, progress) if row["state"] == "running" else None,
        }
        out["summary"] = _index_summary(progress)
        out["can_pause"] = row["state"] == "running"
        out["can_resume"] = row["state"] in ("paused", "interrupted")
        out["can_cancel"] = row["state"] in ("running", "paused", "interrupted")
        if with_report:
            out["report"] = row.get("report") or {
                "root": progress.get("root"),
                "systems": progress.get("systems") or [],
                "skipped_folders": progress.get("skipped_folders") or [],
                "summary": out["summary"],
            }
    else:
        systems = progress.get("systems") or []
        out["progress"] = {"systems": systems}
        out["summary"] = {
            "systems": len(systems),
            "done": sum(1 for s in systems if s.get("status") == "done"),
            "failed": sum(1 for s in systems if s.get("status") == "failed"),
        }
        out["can_pause"] = out["can_resume"] = False
        out["can_cancel"] = False
        # the bulk sync's own shape (#2742): a row per console
        out["status"] = "running" if row["state"] == "running" else "done"
        out["systems"] = systems
    return out


def list_jobs(library, *, kind=None, collection_id=None, active=None, limit=50) -> list[dict]:
    reconcile(library)
    rows = _store(library).list_jobs(kind=kind, collection_id=collection_id, active=active, limit=limit)
    return [public(library, r) for r in rows]


def peek_jobs(library, *, active: bool, limit: int = 50) -> list[dict]:
    """list_jobs for a read that must not write (the Activity view, #2769):
    no reconcile. a 'running' row no thread runs is shown the way reconcile
    would leave it, interrupted, and the next pause, resume, cancel or games
    page read writes that down"""
    rows = _store(library).list_jobs(active=active, limit=limit)
    with _lock:
        live = set(_live)
    out = []
    for row in rows:
        if row["state"] == "running" and row["id"] not in live:
            row = {**row, "state": "interrupted"}
        out.append(public(library, row))
    return out


def get_job(library, job_id: str, *, with_report: bool = True) -> dict | None:
    reconcile(library)
    row = _store(library).get_job(job_id)
    return public(library, row, with_report=with_report) if row else None


# ── index jobs ──────────────────────────────────────────────────────────
def _scope(collection_id: int) -> str:
    return f"collection:{int(collection_id)}"


def start_index(library, collection: dict, *, only_folders: list[str] | None = None) -> dict:
    """index a saved collection as a job. a job already active for it is
    returned (a paused or interrupted one is resumed) instead of a second"""
    from core.games.index_in_place import plan_index

    reconcile(library)
    store = _store(library)
    existing = store.active_job(KIND_INDEX, _scope(collection["id"]))
    if existing is not None:
        if existing["state"] in ("paused", "interrupted"):
            return resume(library, existing["id"])
        return public(library, existing)
    state = plan_index(library, collection["root"], collection.get("folder_map") or {}, only_folders)
    job_id = uuid.uuid4().hex[:12]
    title = f"Index {collection.get('name') or Path(collection['root']).name}"
    live = _reserve(job_id, 0.0, 0)  # before the row: a reconcile never sees it orphaned
    try:
        store.create_job(
            job_id, kind=KIND_INDEX, scope=_scope(collection["id"]), collection_id=collection["id"],
            title=title, params={"root": collection["root"], "only_folders": only_folders or None},
            progress=state, phase="Starting",
        )
    except ActiveJobExists as clash:  # another request won the race: follow it
        _release(job_id)
        return public(library, store.get_job(clash.job_id))
    _launch(library, live, state)
    _nudge()
    return public(library, store.get_job(job_id))


def _reserve(job_id: str, active_s: float, bytes_done: int) -> _Live | None:
    """register a job as run by this process; None when it already is"""
    with _lock:
        if job_id in _live:
            return None
        live = _Live(job_id, active_s, bytes_done)
        _live[job_id] = live
        return live


def _release(job_id: str) -> None:
    with _lock:
        _live.pop(job_id, None)


def _launch(library, live: _Live, state: dict) -> None:
    from core.games.index_in_place import IndexPaused, run_index, summarize
    from core.games.scanner import ScanCancelled

    store = _store(library)
    job_id = live.job_id
    live.state = state
    live.snapshot = copy.deepcopy(state)

    def phase(text: str) -> None:
        live.phase = text

    def checkpoint(s: dict, conn=None) -> None:
        snap = copy.deepcopy(s)
        # with conn: in the same transaction as the batch's records
        store.save_job(job_id, conn=conn, progress=snap, phase=live.phase, active_s=live.active_s())
        live.snapshot = snap

    def stop() -> str | None:
        return live.signal

    def finish(final_state: str, phase_text: str, *, error: str | None = None, report: bool = True) -> None:
        snap = copy.deepcopy(state)
        snap["current"] = None
        fields: dict[str, Any] = {
            "state": final_state, "phase": phase_text, "progress": snap,
            "active_s": live.active_s(), "error": error,
        }
        if final_state in ("done", "cancelled", "failed"):
            fields["finished_at"] = time.time()
        if report:
            fields["report"] = {
                "root": snap.get("root"),
                "systems": snap.get("systems") or [],
                "skipped_folders": snap.get("skipped_folders") or [],
                "summary": summarize(snap),
            }
        store.save_job(job_id, **fields)

    def run() -> None:
        final = "failed"
        try:
            run_index(library, state, phase=phase, should_stop=stop, checkpoint=checkpoint)
            final = "done"
            finish("done", "Done")
            _after_index(library, state)
        except IndexPaused:
            final = "paused"
            finish("paused", "Paused", report=False)
        except ScanCancelled:
            final = "cancelled"
            finish("cancelled", "Cancelled")
        except ValueError as err:
            finish("failed", "Failed", error=str(err))
        except Exception:  # noqa: BLE001
            logger.exception("games index job %s failed", job_id)
            finish("failed", "Failed", error="indexing failed: the server log has the details")
        finally:
            # a cancel or resume that came in while the pause was being
            # written out is carried out now, not lost. read under the lock
            # the controls take: after the pop they act on the row instead
            with _lock:
                _live.pop(job_id, None)
                signal, again = live.signal, live.resume_after
            if final == "paused":
                if signal == "cancel":
                    cancel(library, job_id)
                elif again:
                    resume(library, job_id)
            _nudge()

    thread = threading.Thread(target=run, name=f"games-index-{job_id}", daemon=True)
    live.thread = thread
    thread.start()


def _after_index(library, state: dict) -> None:
    try:
        from core.games import events as game_events

        from core.games.index_in_place import summarize

        out = summarize(state)
        game_events.publish("games_rom_imported", {
            "system": "collection", "verified": out["verified"], "unverified": out["unverified"],
        })
    except Exception:  # noqa: BLE001
        logger.debug("games index event skipped", exc_info=True)


def pause(library, job_id: str) -> dict | None:
    """an index stops at the next file boundary. a cancel already asked for wins"""
    with _lock:
        live = _live.get(job_id)
        if live is not None and live.signal is None:
            live.signal = "pause"
            live.resume_after = False
            live.phase = "Pausing after this file"
    _nudge()
    return get_job(library, job_id, with_report=False)


def _final_report(row: dict) -> dict | None:
    if row["kind"] != KIND_INDEX:
        return None
    from core.games.index_in_place import summarize

    progress = row.get("progress") or {}
    return {
        "root": progress.get("root"),
        "systems": progress.get("systems") or [],
        "skipped_folders": progress.get("skipped_folders") or [],
        "summary": summarize(progress) if progress.get("systems") is not None else {},
    }


def cancel(library, job_id: str) -> dict | None:
    """stop a job, keeping what was indexed and the report. a running one
    stops at the next file (or after the catalog download in hand); a
    paused or interrupted one is closed now, compare-and-set, so a racing
    resume can't bring it back"""
    reconcile(library)
    store = _store(library)
    for _attempt in range(3):
        with _lock:
            live = _live.get(job_id)
            if live is not None:
                live.signal = "cancel"
                live.resume_after = False
                live.phase = (
                    "Cancelling after the catalog download"
                    if live.phase.startswith("Preparing")
                    else "Cancelling after this file"
                )
        if live is not None:
            return get_job(library, job_id, with_report=False)
        row = store.get_job(job_id)
        if row is None:
            return None
        if row["state"] == "running":
            # Resume can register a worker after our live check but before
            # this read. Recheck the live map so it receives the cancel.
            continue
        if row["state"] not in ("paused", "interrupted"):
            break
        if store.transition(job_id, ("paused", "interrupted"), state="cancelled", phase="Cancelled",
                            finished_at=time.time(), report=_final_report(row)):
            break
        # it changed under us (a resume started it): signal the new run
    _nudge()
    return get_job(library, job_id, with_report=False)


def resume(library, job_id: str) -> dict | None:
    """carry on a paused or interrupted index from its checkpoint. a resume
    while a pause is still being written out goes ahead once it's written"""
    reconcile(library)
    store = _store(library)
    row = store.get_job(job_id)
    if row is None:
        return None
    with _lock:
        live = _live.get(job_id)
        if live is not None and live.signal == "pause":
            live.signal = None  # not acted on yet: it simply carries on
            live.resume_after = True  # already acted on: resumed once written
            live.phase = "Resuming"
    if live is not None:  # (public takes the lock itself)
        return public(library, row)
    if row["kind"] != KIND_INDEX or row["state"] not in ("paused", "interrupted"):
        return public(library, row)
    root = (row.get("params") or {}).get("root") or (row.get("progress") or {}).get("root")
    if not root or not Path(root).is_dir():
        # the mount is away: stay paused, keep everything, say why
        store.transition(job_id, ("paused", "interrupted"), state="paused", phase="Paused",
                         error="the collection folder isn't reachable: mount it, then resume")
        return get_job(library, job_id, with_report=False)
    state = row.get("progress") or {}
    live = _reserve(job_id, float(row.get("active_s") or 0), int(state.get("bytes_done") or 0))
    if live is None:  # another resume got here first
        return get_job(library, job_id, with_report=False)
    if not store.transition(job_id, ("paused", "interrupted"), state="running", phase="Resuming", error=None):
        _release(job_id)  # cancelled (or resumed) in the meantime: leave it be
        return get_job(library, job_id, with_report=False)
    _launch(library, live, state)
    _nudge()
    return get_job(library, job_id, with_report=False)


# ── DAT catalog sync jobs (#2742 #2767 #2772) ──────────────────────────
_DAT_SCOPE = "catalogs"


def start_dat_sync(library, systems: list[str], *, force: bool = False) -> dict:
    """sync ``systems`` in turn: a row per console, one failure never stops
    the rest. a sync already running is returned instead of a second one"""
    reconcile(library)
    store = _store(library)
    existing = store.active_job(KIND_DAT_SYNC, _DAT_SCOPE)
    if existing is not None:
        if existing["state"] == "running":
            return public(library, existing)
        # an interrupted sync can't pick up mid-download: close it, start over
        store.save_job(existing["id"], state="failed", phase="Stopped when the server restarted",
                       finished_at=time.time(), error="the server restarted during the sync")
    seen: set[str] = set()
    wanted = [s for s in systems if not (s in seen or seen.add(s))]
    progress = {"systems": [
        {"system": s, "status": "waiting", "games": None, "titles": None, "error": None} for s in wanted
    ]}
    job_id = uuid.uuid4().hex[:12]
    live = _reserve(job_id, 0.0, 0)
    assert live is not None
    live.snapshot = copy.deepcopy(progress)
    try:
        store.create_job(
            job_id, kind=KIND_DAT_SYNC, scope=_DAT_SCOPE, collection_id=None,
            title=f"Sync {len(wanted)} catalog{'s' if len(wanted) != 1 else ''}",
            params={"systems": wanted, "force": bool(force)}, progress=progress, phase="Starting",
        )
    except ActiveJobExists as clash:
        _release(job_id)
        return public(library, store.get_job(clash.job_id))

    def save(phase_text: str) -> None:
        live.phase = phase_text
        live.snapshot = copy.deepcopy(progress)
        store.save_job(job_id, progress=live.snapshot, phase=phase_text, active_s=live.active_s())

    def run() -> None:
        try:
            for n, row in enumerate(progress["systems"], start=1):
                row["status"] = "syncing"
                save(f"Syncing {row['system'].upper()} ({n} of {len(wanted)})")
                try:
                    res = library.ensure_system_dat(row["system"], force=force) or {}
                    row["games"] = res.get("games")
                    sid = library.db.system_id_for_code(row["system"])
                    # the same count the page header adds up (#2767)
                    row["titles"] = library.db.system_stats(sid)["games"] if sid is not None else None
                    row["status"] = "done"
                except Exception as exc:  # noqa: BLE001
                    logger.warning("DAT sync for %s failed: %s", row["system"], exc)
                    row["status"] = "failed"
                    row["error"] = str(exc) or "sync failed"
            store.save_job(job_id, state="done", phase="Done", progress=copy.deepcopy(progress),
                           finished_at=time.time(), active_s=live.active_s())
        except Exception:  # noqa: BLE001
            logger.exception("games DAT sync job %s failed", job_id)
            store.save_job(job_id, state="failed", phase="Failed", progress=copy.deepcopy(progress),
                           finished_at=time.time(), error="catalog sync failed")
        finally:
            _release(job_id)
            _nudge()

    threading.Thread(target=run, name=f"games-dat-sync-{job_id}", daemon=True).start()
    _nudge()
    return public(library, store.get_job(job_id))
