"""the adapters: each job system's own state, said in the Activity shape (#2769).

nothing here runs, starts or rewrites a job. each adapter reads what its
system already keeps (a table, a progress dict, a JobChannel) and its
controls call the system's own cancel / pause / resume, the same ones its
page uses.

    games            index a collection, sync catalogs  (database/games_jobs.py)
    automations      an automation's run                (core/automation/progress.py)
    repair           a library maintenance job          (core/repair_worker.py)
    downloads        a download batch (playlist, album) (core/runtime_state.py)
    scan             the media server library scan      (core/web_scan_manager.py)
    library-upgrade  the move to the new library        (core/library2/bootstrap.py)
    video            collection sync, artwork, cleanup, bulk edits, and any
                     other JobChannel job               (core/video/collections/job_channel.py)
    overlays         poster overlays                    (core/video/overlays/service.py)
    backup           the backup download being prepared (core/backup_bundle.py)

web_server hands in what it owns (the games library, the repair worker,
the database, the scan manager) through install().
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from core import activity
from core.activity import Source, job
from utils.logging_config import get_logger

logger = get_logger("activity.sources")

_getters: Dict[str, Callable[[], Any]] = {}


def _get(name: str) -> Any:
    fn = _getters.get(name)
    if fn is None:
        return None
    try:
        return fn()
    except Exception:  # noqa: BLE001 - a system that didn't start has no jobs
        return None


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _counts(pairs) -> str:
    return ", ".join(f"{int(n):,} {word}" for n, word in pairs if n)


# ── games ───────────────────────────────────────────────────────────────────

GAMES_LINK = {"href": "/games/import", "label": "Open Games import"}
_GAMES_TYPE = {"index": "Game indexing", "dat_sync": "Catalog sync"}


def _games_job(library, row: Dict[str, Any]) -> Dict[str, Any]:
    scope = None
    cid = row.get("collection_id")
    if cid is not None:
        try:
            found = library.db.jobs.get_collection(cid)
            scope = (found or {}).get("name")
        except Exception:  # noqa: BLE001
            scope = None
    progress = row.get("progress") or {}
    summ = row.get("summary") or {}
    if row.get("kind") == "index":
        done, total, unit = progress.get("files_done"), progress.get("files_total"), "files"
        if not progress.get("counted"):
            total = None
        said = _counts(((summ.get("verified"), "verified"), (summ.get("unverified"), "not verified"),
                        (summ.get("failed"), "failed")))
    else:
        done, total, unit = summ.get("done"), summ.get("systems"), "catalogs"
        said = _counts(((summ.get("done"), "synced"), (summ.get("failed"), "failed")))
    actions = [a for a, flag in (("pause", "can_pause"), ("resume", "can_resume"), ("cancel", "can_cancel"))
               if row.get(flag)]
    return job(
        "games", row["job_id"], type=_GAMES_TYPE.get(row.get("kind"), "Games job"),
        title=row.get("title") or "", scope=scope, state=row.get("state") or "running",
        phase=row.get("phase") or "", started_at=row.get("started_at"),
        finished_at=row.get("finished_at"), elapsed_s=row.get("elapsed_s"),
        done=done, total=total, unit=unit, summary=said, error=row.get("error"),
        link=GAMES_LINK, actions=actions,
    )


def games_source() -> Source:
    def library():
        return _get("games_library")

    def active() -> List[Dict[str, Any]]:
        lib = library()
        if lib is None:
            return []
        from core.games import jobs
        return [_games_job(lib, r) for r in jobs.list_jobs(lib, active=True, limit=50)]

    def history(since: float, limit: int) -> List[Dict[str, Any]]:
        lib = library()
        if lib is None:
            return []
        from core.games import jobs
        rows = jobs.list_jobs(lib, active=False, limit=min(limit, 200))
        return [_games_job(lib, r) for r in rows if (r.get("finished_at") or r.get("started_at") or 0) >= since]

    def control(job_id: str, action: str) -> Optional[Dict[str, Any]]:
        lib = library()
        if lib is None:
            return None
        from core.games import jobs
        fn = {"pause": jobs.pause, "resume": jobs.resume, "cancel": jobs.cancel}[action]
        row = fn(lib, job_id)
        return _games_job(lib, row) if row else None

    return Source("games", "Games", active, history, control, ("pause", "resume", "cancel"))


# ── automations ─────────────────────────────────────────────────────────────

AUTOMATIONS_LINK = {"href": "/automations", "label": "Open Automations"}
_AUTOMATION_STATE = {"completed": "done", "error": "failed", "timeout": "failed"}


def automations_source() -> Source:
    def active() -> List[Dict[str, Any]]:
        from core.automation import progress as ap
        out = []
        with ap.progress_lock:
            states = {aid: dict(st) for aid, st in ap.progress_states.items()}
        for aid, st in states.items():
            if st.get("status") != "running":
                continue
            total = st.get("total") or 0
            done, tot, unit = (st.get("processed"), total, "items") if total else (st.get("progress"), 100, "%")
            out.append(job(
                "automations", aid, type="Automation", title=st.get("automation_name") or "Automation",
                owner=ap.owner_of(aid), state="running", phase=st.get("phase") or "",
                started_at=st.get("started_at"), done=done, total=tot, unit=unit,
                summary=st.get("current_item") or "", link=AUTOMATIONS_LINK,
            ))
        return out

    def history(since: float, limit: int) -> List[Dict[str, Any]]:
        db = _get("database")
        if db is None:
            return []
        with db._get_connection() as conn:
            rows = conn.execute(
                "SELECT h.id, h.automation_id, h.started_at, h.finished_at, h.duration_seconds, "
                "h.status, h.summary, a.name, a.profile_id, a.is_system "
                "FROM automation_run_history h LEFT JOIN automations a ON a.id = h.automation_id "
                "WHERE h.started_at >= ? AND h.status != 'skipped' "
                "ORDER BY h.started_at DESC LIMIT ?",
                (_iso(since), int(limit)),
            ).fetchall()
        out = []
        for r in rows:
            state = _AUTOMATION_STATE.get(r["status"], "done")
            owner = None if r["is_system"] or r["profile_id"] is None else r["profile_id"]
            out.append(job(
                "automations", f"run-{r['id']}", type="Automation", title=r["name"] or "Automation",
                owner=owner, state=state, started_at=r["started_at"], finished_at=r["finished_at"],
                elapsed_s=r["duration_seconds"], summary=r["summary"] or "",
                error=(r["summary"] or "it stopped with an error") if state == "failed" else None,
                link=AUTOMATIONS_LINK,
            ))
        return out

    return Source("automations", "Automations", active, history, per_profile=True)


# ── library maintenance (repair) ────────────────────────────────────────────

TOOLS_LINK = {"href": "/tools", "label": "Open Tools"}
_REPAIR_STATE = {"completed": "done", "failed": "failed", "cancelled": "cancelled"}


def repair_source() -> Source:
    def active() -> List[Dict[str, Any]]:
        worker = _get("repair_worker")
        if worker is None:
            return []
        out = []
        current = getattr(worker, "_current_job_id", None)
        if current:
            prog = dict(getattr(worker, "_current_progress", None) or {})
            out.append(job(
                "repair", current, type="Library maintenance",
                title=getattr(worker, "_current_job_name", None) or worker._job_label(current),
                state="running", started_at=getattr(worker, "_current_job_started", None),
                done=prog.get("scanned"), total=prog.get("total"), unit="items",
                link=TOOLS_LINK, actions=("cancel",),
            ))
        for queued in list(getattr(worker, "_force_run_queue", None) or []):
            if queued == current:
                continue
            out.append(job(
                "repair", queued, type="Library maintenance", title=worker._job_label(queued),
                state="queued", phase="Waiting for the job before it", link=TOOLS_LINK, actions=("cancel",),
            ))
        return out

    def history(since: float, limit: int) -> List[Dict[str, Any]]:
        worker = _get("repair_worker")
        if worker is None:
            return []
        out = []
        for r in worker.get_history(limit=limit):
            state = _REPAIR_STATE.get(r.get("status"))
            if state is None:
                continue
            out.append(job(
                "repair", f"run-{r['id']}", type="Library maintenance",
                title=r.get("display_name") or r.get("job_id") or "Maintenance job", state=state,
                started_at=r.get("started_at"), finished_at=r.get("finished_at"),
                elapsed_s=r.get("duration_seconds"),
                summary=_counts(((r.get("items_scanned"), "checked"), (r.get("findings_created"), "found"),
                                 (r.get("auto_fixed"), "fixed"), (r.get("errors"), "errors"))),
                error=r.get("error_text"), link=TOOLS_LINK,
            ))
        return out

    def control(job_id: str, action: str) -> Optional[Dict[str, Any]]:
        worker = _get("repair_worker")
        if worker is None or action != "cancel":
            return None
        worker.stop_current_job(job_id)
        return None

    return Source("repair", "Library maintenance", active, history, control, ("cancel",))


# ── downloads ───────────────────────────────────────────────────────────────

DOWNLOADS_LINK = {"href": "/active-downloads", "label": "Open Downloads"}
_BATCH_DONE = ("complete", "error", "cancelled")


def downloads_source() -> Source:
    def active() -> List[Dict[str, Any]]:
        from core.runtime_state import download_batches, tasks_lock
        out = []
        with tasks_lock:
            batches = [(bid, dict(b)) for bid, b in download_batches.items()]
        for bid, b in batches:
            phase = b.get("phase")
            if phase in _BATCH_DONE:
                continue
            queue = b.get("queue") or []
            name = b.get("playlist_name") or ("Wishlist" if b.get("playlist_id") == "wishlist" else "Download")
            if phase == "analysis":
                done, total, unit = b.get("analysis_processed"), b.get("analysis_total"), "tracks checked"
            else:
                done, total, unit = None, len(queue) or None, "tracks"
            out.append(job(
                "downloads", bid, type="Download", title=name, owner=b.get("profile_id"),
                state="running", phase=str(phase or "").replace("_", " ").capitalize(),
                started_at=b.get("created_at") or b.get("auto_processing_timestamp"),
                done=done, total=total, unit=unit, link=DOWNLOADS_LINK,
            ))
        return out

    return Source("downloads", "Downloads", active, per_profile=True)


# ── the media server scan ───────────────────────────────────────────────────

def scan_source() -> Source:
    def active() -> List[Dict[str, Any]]:
        manager = _get("scan_manager")
        if manager is None:
            return []
        st = manager.get_scan_status() or {}
        if st.get("status") != "scanning":
            return []
        server = str(st.get("server_type") or "media server").capitalize()
        elapsed = st.get("elapsed_seconds")
        return [job(
            "scan", "media-scan", type="Library scan", title=f"Scanning {server}", scope=server,
            state="running", phase=str((st.get("progress") or {}).get("phase") or ""),
            started_at=time.time() - float(elapsed or 0), elapsed_s=elapsed,
        )]

    return Source("scan", "Library scan", active)


# ── the library upgrade ─────────────────────────────────────────────────────

LIBRARY_LINK = {"href": "/library", "label": "Open Library"}


def library_upgrade_source() -> Source:
    def state() -> Optional[Dict[str, Any]]:
        db = _get("database")
        if db is None:
            return None
        from core.library2 import bootstrap
        return bootstrap.get_state(db)

    def as_job(st: Dict[str, Any], s: str) -> Dict[str, Any]:
        return job(
            "library-upgrade", f"upgrade-{st.get('attempts') or 0}", type="Library upgrade",
            title="Moving to the new library", state=s, phase=str(st.get("stage") or "").replace("_", " "),
            started_at=st.get("started_at"), finished_at=st.get("finished_at"),
            done=st.get("current"), total=st.get("total"), unit="rows",
            error=st.get("last_error") if s == "failed" else None, link=LIBRARY_LINK,
        )

    def active() -> List[Dict[str, Any]]:
        st = state()
        return [as_job(st, "running")] if st and st.get("status") == "running" else []

    def history(since: float, limit: int) -> List[Dict[str, Any]]:
        st = state()
        if not st or st.get("status") not in ("done", "failed"):
            return []
        return [as_job(st, st["status"])]

    return Source("library-upgrade", "Library upgrade", active, history)


# ── video: every JobChannel job ─────────────────────────────────────────────

_CHANNEL_TYPE = {
    "collections:sync": "Collection sync",
    "collections:artwork": "Collection artwork",
    "collections:cleanup": "Collection cleanup",
    "collections:server-art": "Server artwork refresh",
    "video:bulk": "Bulk edit",
}
_CHANNEL_COUNTS = (
    ("synced", "synced"), ("added", "added"), ("removed", "removed"), ("wishlisted", "wishlisted"),
    ("rendered", "rendered"), ("deleted", "deleted"), ("updated", "updated"), ("ok", "updated"),
    ("unchanged", "unchanged"), ("skipped", "skipped"), ("failed", "failed"),
)


def channel_job(event: str, st: Dict[str, Any]) -> Dict[str, Any]:
    """a JobChannel's state as a job; its id is the event and its start"""
    started = st.get("started_at") or 0
    phase = st.get("phase") or "idle"
    if st.get("running"):
        state = "cancelling" if phase == "cancelling" else "running"
    else:
        state = {"done": "done", "error": "failed", "cancelled": "cancelled"}.get(phase, "done")
    kind = _CHANNEL_TYPE.get(event) or event.split(":")[-1].replace("-", " ").capitalize()
    title = st.get("label") or kind
    return job(
        "video", f"{event}@{int(started)}", type=kind, title=title, state=state,
        phase="" if phase in ("running", "done", "error") else phase.capitalize(),
        started_at=started or None, finished_at=st.get("finished_at"),
        done=st.get("done"), total=st.get("total"), unit="items",
        summary=(st.get("name") or "") if state == "running"
        else _counts((st.get(k), w) for k, w in _CHANNEL_COUNTS),
        error=st.get("error") if state == "failed" else None,
    )


def video_source() -> Source:
    def active() -> List[Dict[str, Any]]:
        from core.video.collections.job_channel import JobChannel
        return [channel_job(ch.event, ch.status()) for ch in JobChannel.channels() if ch.job.get("running")]

    return Source("video", "Video", active)


def _channel_started(channel) -> None:
    activity.notify(None)


def _channel_finished(channel) -> None:
    activity.record_finished(channel_job(channel.event, channel.status()))


# ── overlays ────────────────────────────────────────────────────────────────

def overlays_source() -> Source:
    def as_job(st: Dict[str, Any]) -> Dict[str, Any]:
        mode = st.get("mode")
        kind = {"remove": "Removing overlays", "reset": "Resetting posters"}.get(mode, "Applying overlays")
        running = bool(st.get("running"))
        phase = st.get("phase") or ""
        if running:
            state = "cancelling" if phase == "cancelling" else "running"
        else:
            state = {"error": "failed", "cancelled": "cancelled"}.get(phase, "done")
        return job(
            "overlays", f"overlays@{int(st.get('started_at') or 0)}", type="Poster overlays", title=kind,
            state=state, started_at=st.get("started_at"), finished_at=st.get("finished_at"),
            done=st.get("done"), total=st.get("total"), unit="posters",
            summary=(st.get("title") or "") if running else _counts(
                ((st.get("applied"), "updated"), (st.get("skipped"), "unchanged"), (st.get("failed"), "failed"))),
            error=st.get("error") if state == "failed" else None,
            actions=("cancel",) if state == "running" else (),
        )

    def active() -> List[Dict[str, Any]]:
        from core.video.overlays import service
        st = service.status()
        return [as_job(st)] if st.get("running") else []

    def history(since: float, limit: int) -> List[Dict[str, Any]]:
        from core.video.overlays import service
        st = service.status()
        if st.get("running") or not st.get("started_at"):
            return []
        return [as_job(st)]

    def control(job_id: str, action: str) -> Optional[Dict[str, Any]]:
        from core.video.overlays import service
        service.cancel()
        return None

    return Source("overlays", "Poster overlays", active, history, control, ("cancel",))


# ── the backup download ─────────────────────────────────────────────────────

SETTINGS_LINK = {"href": "/settings", "label": "Open Settings"}


def backup_source() -> Source:
    def as_job(st: Dict[str, Any]) -> Dict[str, Any]:
        s = {"preparing": "running", "cancelling": "cancelling", "ready": "done", "failed": "failed"}.get(
            st.get("state"), "done")
        return job(
            "backup", st.get("id") or "export", type="Backup", title="Preparing the backup download",
            state=s, phase=st.get("stage") or "", started_at=st.get("created"),
            done=st.get("done"), total=st.get("total"), unit="bytes",
            summary="ready to download" if s == "done" else "", error=st.get("error"),
            link=SETTINGS_LINK, actions=("cancel",) if s == "running" else (),
        )

    def active() -> List[Dict[str, Any]]:
        from core import backup_bundle
        st = backup_bundle.export_status()
        return [as_job(st)] if st and st.get("state") in ("preparing", "cancelling") else []

    def history(since: float, limit: int) -> List[Dict[str, Any]]:
        from core import backup_bundle
        st = backup_bundle.export_status()
        return [as_job(st)] if st and st.get("state") in ("ready", "failed") else []

    def control(job_id: str, action: str) -> Optional[Dict[str, Any]]:
        from core import backup_bundle
        backup_bundle.discard_export()
        return None

    return Source("backup", "Backup", active, history, control, ("cancel",))


# ── wiring ──────────────────────────────────────────────────────────────────

BUILTIN = (games_source, automations_source, repair_source, downloads_source, scan_source,
           library_upgrade_source, video_source, overlays_source, backup_source)


def install(**getters: Callable[[], Any]) -> None:
    """register every built-in adapter. getters: games_library, repair_worker,
    database, scan_manager (each may answer None)"""
    _getters.update(getters)
    for make in BUILTIN:
        activity.register(make())
    try:
        from core.video.collections.job_channel import JobChannel
        JobChannel.on_start = _channel_started
        JobChannel.on_finish = _channel_finished
    except Exception:  # noqa: BLE001 - video then shows its jobs live, with no history
        logger.debug("video job channel hooks not set", exc_info=True)


__all__ = ["BUILTIN", "channel_job", "install"] + [f.__name__ for f in BUILTIN]
