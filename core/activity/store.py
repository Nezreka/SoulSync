"""the finished jobs of the systems that keep no history of their own (#2769).

the games jobs, the automations and the repair jobs each have a run history
already, and the Activity view reads those. the video jobs (collection
sync, artwork, bulk edits, overlays) and the backup download kept only their
last run in memory, so the view keeps them here: one row a run, keyed by
source and id (recording the same run twice keeps one row), bounded to the
last HISTORY_DAYS days and KEEP rows.

the table is made on the first write. a read before that finds no table and
answers with nothing: a reader never writes (the music database can be held
by a long write, and a status poll must not wait on it).
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable, Dict, List

from core.activity import HISTORY_DAYS

KEEP = 300

_SCHEMA = """
CREATE TABLE IF NOT EXISTS activity_history (
    key          TEXT PRIMARY KEY,
    source       TEXT NOT NULL,
    owner        INTEGER,
    finished_at  REAL NOT NULL,
    payload      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_history_finished ON activity_history(finished_at);
"""


class ActivityHistory:
    def __init__(self, connect: Callable[[], sqlite3.Connection]):
        self._connect = connect
        self._ready = False

    def _ensure(self, conn: sqlite3.Connection) -> None:
        if not self._ready:
            conn.executescript(_SCHEMA)
            self._ready = True

    def record(self, item: Dict[str, Any]) -> None:
        finished = item.get("finished_at") or time.time()
        payload = {k: v for k, v in item.items() if k != "actions"}
        payload["finished_at"] = finished
        conn = self._connect()
        try:
            self._ensure(conn)
            conn.execute(
                "INSERT INTO activity_history (key, source, owner, finished_at, payload) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                "finished_at = excluded.finished_at, payload = excluded.payload, owner = excluded.owner",
                (item["key"], item["source"], item.get("owner"), float(finished), json.dumps(payload)),
            )
            cutoff = time.time() - HISTORY_DAYS * 86400
            conn.execute("DELETE FROM activity_history WHERE finished_at < ?", (cutoff,))
            conn.execute(
                "DELETE FROM activity_history WHERE key NOT IN "
                "(SELECT key FROM activity_history ORDER BY finished_at DESC LIMIT ?)",
                (KEEP,),
            )
            conn.commit()
        finally:
            conn.close()

    def since(self, since: float, limit: int) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            if not self._ready:
                there = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'activity_history'"
                ).fetchone()
                if not there:
                    return []
            rows = conn.execute(
                "SELECT payload FROM activity_history WHERE finished_at >= ? "
                "ORDER BY finished_at DESC LIMIT ?",
                (float(since), max(1, int(limit))),
            ).fetchall()
        finally:
            conn.close()
        out = []
        for (raw,) in rows:
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
        return out
