"""Reading every game in the library again, to find files that went bad.

That's hours for a big collection, so it runs on its own thread and the page
asks how far it is. One at a time, and it can be stopped."""

from __future__ import annotations

import threading
import time
from typing import Any

from core.games.tools import audit_library
from utils.logging_config import get_logger

logger = get_logger("games_file_check")

SHOWN = 200  # of each kind of problem: an unplugged drive is every game at once

_lock = threading.Lock()
_stop = threading.Event()
_state: dict[str, Any] = {"status": "idle"}


def state() -> dict[str, Any]:
    with _lock:
        return dict(_state)


def _set(**fields: Any) -> None:
    with _lock:
        _state.update(fields)


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"healthy": report["healthy"]}
    for kind in ("hash_drift", "missing_on_disk", "unreadable"):
        rows = report[kind]
        out[kind] = [{k: r.get(k) for k in ("game_id", "game_name", "system", "rom_name")} for r in rows[:SHOWN]]
        out[f"{kind}_count"] = len(rows)
    return out


def _work(db, system: str | None) -> None:
    try:
        report = audit_library(db, system=system, verify_hashes=True, should_stop=_stop.is_set,
                               progress=lambda done, total: _set(done=done, total=total))
        _set(status="stopped" if _stop.is_set() else "done", result=_summary(report), finished_at=time.time())
    except Exception:
        logger.exception("the library check failed")
        _set(status="failed", error="The check stopped on an error. The server's log has it.",
             finished_at=time.time())


def start(db, system: str | None = None) -> dict[str, Any]:
    """start it, or say how the one that's running does"""
    with _lock:
        if _state.get("status") == "running":
            return dict(_state)
        _stop.clear()
        _state.clear()
        _state.update(status="running", system=system, done=0, total=None, result=None, error=None,
                      started_at=time.time(), finished_at=None)
        now = dict(_state)
    threading.Thread(target=_work, args=(db, system), daemon=True, name="games-file-check").start()
    return now


def stop() -> dict[str, Any]:
    _stop.set()
    return state()
