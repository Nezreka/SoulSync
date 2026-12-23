"""endless: where a song in the library can go on from itself, for the player's
Endless repeat (core/analysis/endless.py finds the places).

worked out once for each file, in the analysis process, the first time
somebody plays it this way, and kept; a file that changed is done again.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("player.endless")

TABLE = "lib2_endless"
TIMEOUT_S = 240.0
# one that couldn't be read isn't tried again for this long
FAILED_FOR_S = 900.0

_lock = threading.Lock()
_running: Optional[int] = None
_failed: Dict[int, float] = {}
_ready: set = set()


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "db_path", getattr(db, "database_path", id(db))))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                file_id INTEGER PRIMARY KEY,
                stamp TEXT NOT NULL,
                version INTEGER NOT NULL,
                result_json TEXT NOT NULL,
                made_at REAL NOT NULL
            )
        """)
        conn.commit()
    _ready.add(key)


def _stamp(path: str) -> Optional[str]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return f"{st.st_size}:{int(st.st_mtime)}"


def _kept(db: Any, file_id: int, stamp: str) -> Optional[Dict[str, Any]]:
    from core.analysis.endless import VERSION
    with db._get_connection() as conn:
        row = conn.execute(f"SELECT stamp, version, result_json FROM {TABLE} WHERE file_id = ?",
                           (file_id,)).fetchone()
    return json.loads(row[2]) if row and row[0] == stamp and row[1] == VERSION else None


def _keep(db: Any, file_id: int, stamp: str, result: Dict[str, Any]) -> None:
    with db._get_connection() as conn:
        conn.execute(f"INSERT OR REPLACE INTO {TABLE} (file_id, stamp, version, result_json, made_at) "
                     "VALUES (?, ?, ?, ?, ?)",
                     (file_id, stamp, int(result["version"]), json.dumps(result), time.time()))
        conn.commit()


def _analyze(path: str) -> Dict[str, Any]:
    from core.analysis import isolated
    # somebody is waiting to hear it, so it isn't held back like the background's
    return isolated.analyze(path, what="endless", governed=False, timeout=TIMEOUT_S)


def unsuited(why: str) -> Dict[str, Any]:
    return {"suited": False, "why": why, "jumps": [], "last": None, "beat": None}


def ask(db: Any, file_id: int, path: str, *, analyze: Callable[[str], Dict[str, Any]] = _analyze,
        now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """``{suited, why, beat, last, jumps}``, or None while it's being worked
    out: ask again in a moment. one song at a time on this server; another one
    asked for meanwhile gets its turn when it's asked for again"""
    global _running
    t = time.time() if now is None else now
    file_id, stamp = int(file_id), _stamp(path)
    if stamp is None:
        return unsuited("unreadable")
    ensure_schema(db)
    have = _kept(db, file_id, stamp)
    if have is not None:
        return have
    with _lock:
        if t - _failed.get(file_id, float("-inf")) < FAILED_FOR_S:
            return unsuited("unreadable")
        if _running is not None:
            return None
        _running = file_id

    def run() -> None:
        global _running
        try:
            _keep(db, file_id, stamp, analyze(path))
        except Exception:  # noqa: BLE001 - the player says it couldn't and repeats the song
            logger.warning("couldn't work out where file %s can go on from", file_id, exc_info=True)
            with _lock:
                if len(_failed) > 500:
                    _failed.clear()
                _failed[file_id] = time.time() if now is None else now
        finally:
            with _lock:
                _running = None

    threading.Thread(target=run, name="endless", daemon=True).start()
    return None


__all__ = ["ask", "ensure_schema", "unsuited"]
