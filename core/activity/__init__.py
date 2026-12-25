"""one Activity view of the jobs SoulSync runs, and what they did lately (#2769).

every job system keeps its own state: the games jobs in the games database,
the automations and the repair jobs in their run history, the video jobs in
their JobChannel, the downloads in their batches. none of that moves here.
each system gets a small adapter (a Source) that reads what it already has
and says it in one shape, and the view lists them side by side:

    key, source, id, type, title, scope, state, phase, started_at,
    finished_at, elapsed_s, progress {done, total, unit}, summary, error,
    link {href, label}, controls, owner

``owner`` is the profile the job is for, None for the server's own. a
member sees their own jobs and the ones that hold up EVERYONE (the library
upgrade), an admin every one. a control (cancel, pause,
resume) is offered only when the source can do it to this job right now
(capability) and the viewer may (authorization: an admin, or the owner of a
job that is theirs where its source lets members control their own). the
API checks both again before it acts.

jobs whose system keeps no history of its own (the video jobs, the backup
download) are recorded here when they finish (record_finished), in a small
bounded table: store.py.

the view never starts a job. a refresh or a second tab reads the same job by
its id from the system that runs it; nothing is ever submitted again.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("activity")

ACTIVE_STATES = ("running", "queued", "paused", "interrupted", "cancelling")
#: what goes on by itself: the bell glows and polls for these. a queued job
#: is counted because it starts on its own once the one before it is done
RUNNING_STATES = ("running", "queued", "cancelling")
#: what waits for someone: listed under Needs you, never counted as running
WAITING_STATES = ("paused", "interrupted")
FINISHED_STATES = ("done", "failed", "cancelled")
ACTIONS = ("cancel", "pause", "resume")
#: the owner of a server job that holds everybody up: a member sees it too
EVERYONE = -1

#: how far back the history goes, and how many rows each SOURCE may bring:
#: every source reads its own window, so a busy one never pushes the rest out
HISTORY_DAYS = 7
HISTORY_LIMIT = 50


@dataclass(frozen=True)
class Viewer:
    profile_id: Optional[int]
    is_admin: bool


@dataclass(frozen=True)
class HistoryAsk:
    """what one history read is for: whose, and whether the server's own
    system jobs (a scheduled cleanup every few minutes) are wanted too"""
    viewer: Viewer
    show_system: bool = False


@dataclass
class Source:
    """one job system's adapter.

    active()   -> the jobs running (or paused, queued, interrupted) now
    history(since, limit, ask) -> finished jobs since an epoch, newest first,
                  at most ``limit``, for ``ask.viewer`` (a source may narrow
                  its own query to the viewer; the registry checks again)
    control(job_id, action) -> carries an action out; the job after, or None
    actions    -> what control() can do at all (the source's capability)
    """

    key: str
    label: str
    active: Callable[[], List[Dict[str, Any]]]
    history: Optional[Callable[[float, int, HistoryAsk], List[Dict[str, Any]]]] = None
    control: Optional[Callable[[str, str], Optional[Dict[str, Any]]]] = None
    actions: tuple = ()
    #: the sources a member can ever see jobs in; the rest are the server's
    per_profile: bool = False
    #: a member may control their own jobs here; elsewhere controls are an admin's
    member_controls: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)


_sources: Dict[str, Source] = {}
_lock = threading.Lock()
_emit: Optional[Callable[[Optional[int]], None]] = None
_recorder: Optional[Callable[[Dict[str, Any]], None]] = None
_history_reader: Optional[Callable[[float, int], List[Dict[str, Any]]]] = None


def register(source: Source) -> None:
    with _lock:
        _sources[source.key] = source


def unregister(key: str) -> None:
    with _lock:
        _sources.pop(key, None)


def all_sources() -> List[Source]:
    with _lock:
        return list(_sources.values())


def get_source(key: str) -> Optional[Source]:
    with _lock:
        return _sources.get(key)


def configure(*, emit: Optional[Callable[[Optional[int]], None]] = None,
              recorder: Optional[Callable[[Dict[str, Any]], None]] = None,
              history_reader: Optional[Callable[[float, int], List[Dict[str, Any]]]] = None) -> None:
    """web_server hands in the socket nudge and the history table"""
    global _emit, _recorder, _history_reader
    if emit is not None:
        _emit = emit
    if recorder is not None:
        _recorder = recorder
    if history_reader is not None:
        _history_reader = history_reader


def reset() -> None:
    """tests: no sources, no emitter, no table, nothing waiting to be written"""
    global _emit, _recorder, _history_reader
    with _lock:
        _sources.clear()
    drain()
    _emit = _recorder = _history_reader = None


def notify(owner: Optional[int] = None) -> None:
    """a job started, changed state or finished: open views fetch again,
    those of ``owner`` (EVERYONE: all) and the admins'. the nudge carries
    nothing, so it says nothing about anyone's jobs"""
    if _emit is None:
        return
    try:
        _emit(owner)
    except Exception:  # noqa: BLE001 - a nudge is a nicety
        logger.debug("activity nudge failed", exc_info=True)


# ── the shape ───────────────────────────────────────────────────────────────

def _num(value: Any) -> Optional[float]:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n == n else None  # NaN is no number


def epoch(value: Any) -> Optional[float]:
    """an epoch from an epoch or an iso string (sqlite's naive text is utc)"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value) or None
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def job(source: str, job_id: Any, *, type: str, title: str, state: str,
        owner: Optional[int] = None, scope: Optional[str] = None, phase: str = "",
        started_at: Any = None, finished_at: Any = None, elapsed_s: Any = None,
        done: Any = None, total: Any = None, unit: str = "",
        summary: str = "", error: Optional[str] = None,
        link: Optional[Dict[str, str]] = None, actions: Iterable[str] = ()) -> Dict[str, Any]:
    """one job in the view's shape. ``actions`` is what the source could do
    to this job now; the viewer's controls are worked out from it later"""
    started = epoch(started_at)
    finished = epoch(finished_at)
    elapsed = _num(elapsed_s)
    if elapsed is None and started is not None:
        elapsed = max(0.0, (finished or time.time()) - started)
    total_n = _num(total)
    done_n = _num(done)
    progress = None
    if total_n is not None and total_n > 0:
        progress = {"done": max(0.0, min(done_n or 0.0, total_n)), "total": total_n, "unit": unit}
    elif done_n is not None and done_n > 0:
        progress = {"done": done_n, "total": None, "unit": unit}
    try:
        owner_id = int(owner) if owner is not None else None
    except (TypeError, ValueError):
        owner_id = None
    return {
        "key": f"{source}:{job_id}",
        "source": source,
        "id": str(job_id),
        "type": type,
        "title": title or type,
        "scope": scope or None,
        "state": state,
        "phase": phase or "",
        "started_at": started,
        "finished_at": finished,
        "elapsed_s": round(elapsed, 1) if elapsed is not None else None,
        "progress": progress,
        "summary": summary or "",
        "error": error or None,
        "link": link,
        "owner": owner_id,
        "actions": [a for a in actions if a in ACTIONS],
    }


# ── who sees what, who may do what ──────────────────────────────────────────

def may_see(viewer: Viewer, item: Dict[str, Any]) -> bool:
    """an admin sees every job. a member only their own: a job with no owner
    is the server's, and the server's jobs are an admin's to see, unless they
    hold up everyone"""
    if viewer.is_admin or item.get("owner") == EVERYONE:
        return True
    owner = item.get("owner")
    return owner is not None and viewer.profile_id is not None and int(owner) == int(viewer.profile_id)


def may_control(viewer: Viewer, item: Dict[str, Any]) -> bool:
    """the authorization half: an admin, or the owner of a job that is theirs
    in a source that lets members control their own (none of the server's)"""
    if viewer.is_admin:
        return True
    source = get_source(item.get("source", ""))
    if source is None or not source.member_controls:
        return False
    owner = item.get("owner")
    return owner is not None and viewer.profile_id is not None and int(owner) == int(viewer.profile_id)


def can(source: Optional[Source], item: Dict[str, Any], action: str) -> bool:
    """the capability half: the source can do this at all, and to this job now"""
    return (source is not None and source.control is not None and action in source.actions
            and action in (item.get("actions") or ()))


def _public(viewer: Viewer, item: Dict[str, Any]) -> Dict[str, Any]:
    source = get_source(item.get("source", ""))
    out = {k: v for k, v in item.items() if k != "actions"}
    if out.get("owner") == EVERYONE:
        out["owner"] = None
    out["controls"] = [a for a in (item.get("actions") or ())
                       if can(source, item, a) and may_control(viewer, item)]
    return out


def _safe(fn: Callable[[], List[Dict[str, Any]]], what: str) -> List[Dict[str, Any]]:
    try:
        return list(fn() or [])
    except Exception:  # noqa: BLE001 - one source that fails leaves its rows out, not the view
        logger.debug("activity %s failed", what, exc_info=True)
        return []


def active_jobs(viewer: Viewer) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for source in all_sources():
        if not viewer.is_admin and not source.per_profile:
            continue
        for item in _safe(source.active, f"{source.key} active"):
            if item.get("state") in ACTIVE_STATES and may_see(viewer, item):
                out.append(_public(viewer, item))
    # the longest running first; a job with no start goes last
    out.sort(key=lambda j: j.get("started_at") or float("inf"))
    return out


def counts(active: List[Dict[str, Any]]) -> Dict[str, int]:
    """running (goes on by itself) and waiting (needs someone), apart"""
    return {
        "running": sum(1 for j in active if j.get("state") in RUNNING_STATES),
        "waiting": sum(1 for j in active if j.get("state") in WAITING_STATES),
    }


def history(viewer: Viewer, *, days: int = HISTORY_DAYS, limit: int = HISTORY_LIMIT,
            now: Optional[float] = None, show_system: bool = False) -> List[Dict[str, Any]]:
    """the finished jobs, newest first. ``limit`` is per source: each source
    reads its own window, so ten thousand cleanup runs never push a games
    index or a repair job out of the list"""
    days = max(1, min(int(days or HISTORY_DAYS), HISTORY_DAYS))
    limit = max(1, min(int(limit or HISTORY_LIMIT), HISTORY_LIMIT))
    since = (now or time.time()) - days * 86400
    ask = HistoryAsk(viewer=viewer, show_system=bool(show_system and viewer.is_admin))
    wanted = [s for s in all_sources() if viewer.is_admin or s.per_profile]
    rows: List[Dict[str, Any]] = []
    for source in wanted:
        if source.history is None:
            continue
        rows.extend(_safe(lambda s=source: s.history(since, limit, ask), f"{source.key} history"))
    # a source's own row is the truer one: the recorded copy of the same
    # job only fills in what the source no longer has
    seen: set = set()
    own = {r.get("key") for r in rows}
    if _history_reader is not None:
        keys = {s.key for s in wanted}
        recorded = _safe(lambda: _history_reader(since, limit * max(1, len(keys))), "recorded history")
        rows.extend(r for r in recorded if r.get("source") in keys and r.get("key") not in own)
    per_source: Dict[str, int] = {}
    out: List[Dict[str, Any]] = []
    rows.sort(key=lambda j: j.get("finished_at") or j.get("started_at") or 0, reverse=True)
    for item in rows:
        if item.get("state") not in FINISHED_STATES or not may_see(viewer, item):
            continue
        when = item.get("finished_at") or item.get("started_at") or 0
        if when < since or item.get("key") in seen:
            continue
        src = item.get("source", "")
        if per_source.get(src, 0) >= limit:
            continue
        per_source[src] = per_source.get(src, 0) + 1
        seen.add(item.get("key"))
        public = _public(viewer, item)
        public["controls"] = []  # a finished job has nothing left to control
        out.append(public)
    return out


def find(viewer: Viewer, source_key: str, job_id: str) -> Optional[Dict[str, Any]]:
    """one active job the viewer can see, in the source's own (unfiltered) form"""
    source = get_source(source_key)
    if source is None:
        return None
    if not viewer.is_admin and not source.per_profile:
        return None
    for item in _safe(source.active, f"{source_key} active"):
        if item.get("id") == str(job_id) and item.get("state") in ACTIVE_STATES:
            return item if may_see(viewer, item) else None
    return None


class ControlError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.message = message
        self.status = status


def control(viewer: Viewer, source_key: str, job_id: str, action: str) -> Dict[str, Any]:
    """carry out a control after both guards: the viewer may (authorization)
    and the source can, for this job, now (capability). raises ControlError
    with the status to answer with"""
    if action not in ACTIONS:
        raise ControlError("That isn't something a job can do.", 400)
    item = find(viewer, source_key, job_id)
    if item is None:
        # not there, finished, or not the viewer's to see: the same answer
        raise ControlError("That job isn't running.", 404)
    if not may_control(viewer, item):
        raise ControlError("Only an admin can change this job.", 403)
    source = get_source(source_key)
    if not can(source, item, action):
        raise ControlError(f"This job can't {action} right now.", 409)
    try:
        after = source.control(str(job_id), action)  # type: ignore[union-attr]
    except ControlError:
        raise  # the source's own answer (the job changed under the click)
    except Exception as exc:  # noqa: BLE001
        logger.warning("activity %s %s on %s failed: %s", action, job_id, source_key, exc)
        raise ControlError("That didn't work: the server log has the details.", 500) from exc
    notify(item.get("owner"))
    if after is None:
        after = find(viewer, source_key, job_id) or {**item, "state": item.get("state")}
    return _public(viewer, after)


# the history is written on its own thread: a job's last step (a JobChannel
# release, the end of an overlay run) never waits on the music database,
# which a long write can hold for its whole 30 s busy timeout
_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=1000)
_writer: Optional[threading.Thread] = None
_writer_lock = threading.Lock()


def _write_loop() -> None:
    while True:
        item = _queue.get()
        try:
            recorder = _recorder
            if recorder is not None:
                recorder(item)
        except Exception:  # noqa: BLE001
            logger.debug("activity history record failed", exc_info=True)
        finally:
            _queue.task_done()
        notify(item.get("owner"))


def _start_writer() -> None:
    global _writer
    with _writer_lock:
        if _writer is None or not _writer.is_alive():
            _writer = threading.Thread(target=_write_loop, name="activity-history", daemon=True)
            _writer.start()


def drain(timeout: float = 10.0) -> bool:
    """wait for every queued record to be written (tests, shutdown)"""
    end = time.time() + timeout
    while _queue.unfinished_tasks and time.time() < end:
        time.sleep(0.01)
    return not _queue.unfinished_tasks


def record_finished(item: Dict[str, Any]) -> None:
    """a job whose system keeps no history of its own has finished: keep it
    for the history (bounded, store.py), written on the history thread.
    returns at once and never raises"""
    if _recorder is None or item.get("state") not in FINISHED_STATES:
        notify(item.get("owner"))
        return
    try:
        _queue.put_nowait(dict(item))
    except queue.Full:
        logger.debug("activity history queue full: %s not kept", item.get("key"))
        return
    _start_writer()


def summary(viewer: Viewer) -> Dict[str, Any]:
    active = active_jobs(viewer)
    return {**counts(active), "jobs": active}


__all__ = [
    "ACTIONS", "ACTIVE_STATES", "FINISHED_STATES", "HISTORY_DAYS", "HISTORY_LIMIT", "RUNNING_STATES",
    "WAITING_STATES", "ControlError", "HistoryAsk", "Source", "Viewer", "active_jobs", "can",
    "configure", "control", "counts", "drain", "all_sources", "epoch", "find", "get_source", "history", "job", "may_control", "may_see", "notify",
    "record_finished", "register", "reset", "summary", "unregister",
]
