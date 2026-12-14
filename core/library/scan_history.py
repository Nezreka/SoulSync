"""When each kind of library scan last finished, per media server (#2721).

The dashboard said "Last refreshed just now" when one row had changed,
while the last Deep Scan was ten days old and the last Full Refresh a month.
Each scan kind now keeps, for the server it read:

- ``last_success``: when a run of it last finished, and when that run began
- ``last_attempt``: the newest run whatever happened: running, finished,
  stopped or failed, with why

A run that's going, failed or was stopped never moves ``last_success``: the
last good run stays visible until a new one succeeds. Times are local
(``datetime.now().isoformat()``), like the stamps they sit beside.

Stored as one JSON value in the library's metadata table:
``{server: {kind: {"last_success": {...}, "last_attempt": {...}}}}``.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

from utils.logging_config import get_logger

logger = get_logger("library.scan_history")

KEY = "scan_history"
KINDS = ("quick", "deep", "full")
# what the scans stamped before this: shown for the server with no history yet
_LEGACY = {"deep": "last_deep_scan", "full": "last_full_refresh"}

_lock = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _load(db) -> dict:
    try:
        raw = db.get_metadata(KEY)
        data = json.loads(raw) if raw else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(db, data: dict) -> None:
    db.set_metadata(KEY, json.dumps(data, separators=(",", ":")))


def _server(server: str | None) -> str:
    return str(server or "unknown").strip().lower() or "unknown"


def record_start(db, server: str | None, kind: str) -> str:
    """a scan began: its attempt reads running. returns the start time"""
    started = _now()
    if kind not in KINDS:
        return started
    with _lock:
        try:
            data = _load(db)
            slot = data.setdefault(_server(server), {}).setdefault(kind, {})
            slot["last_attempt"] = {"started_at": started, "finished_at": None, "outcome": "running"}
            _save(db, data)
        except Exception as e:  # history is a nicety: never break a scan
            logger.debug("scan history start (%s %s) not recorded: %s", server, kind, e)
    return started


def record_end(db, server: str | None, kind: str, started_at: str, outcome: str,
               detail: str | None = None) -> None:
    """a scan ended: ``outcome`` is success, stopped or failed. only a
    success moves last_success"""
    if kind not in KINDS:
        return
    finished = _now()
    with _lock:
        try:
            data = _load(db)
            slot = data.setdefault(_server(server), {}).setdefault(kind, {})
            slot["last_attempt"] = {"started_at": started_at, "finished_at": finished, "outcome": outcome}
            if detail:
                slot["last_attempt"]["detail"] = str(detail)[:300]
            if outcome == "success":
                slot["last_success"] = {"started_at": started_at, "finished_at": finished}
            _save(db, data)
        except Exception as e:
            logger.debug("scan history end (%s %s) not recorded: %s", server, kind, e)


def history_for(db, server: str | None) -> dict[str, Any]:
    """one server's history, every kind present (None where nothing is on
    record). a kind with no history of its own falls back to the old stamp,
    marked ``legacy`` (it never said which server it read)"""
    data = _load(db).get(_server(server), {})
    out: dict[str, Any] = {}
    for kind in KINDS:
        slot = dict(data.get(kind) or {})
        if not slot.get("last_success") and kind in _LEGACY:
            try:
                stamp = db.get_metadata(_LEGACY[kind])
            except Exception:
                stamp = None
            if stamp:
                slot["last_success"] = {"started_at": None, "finished_at": stamp, "legacy": True}
        out[kind] = {"last_success": slot.get("last_success"), "last_attempt": slot.get("last_attempt")}
    return out
