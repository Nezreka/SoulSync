"""Game issues: the music and video issue contract, in the games database.

A profile reports a problem with one game (it won't start, the controller
does nothing, a save is lost, it's the wrong version); an admin or moderator
triages and answers it. The lifecycle, threads (comments, followers, the
reporter's unread flag) and permission split are the shared ones
(core/issues); this is only the storage, the same shape as video_issues.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Callable, Optional

from utils.logging_config import get_logger

logger = get_logger("games_issues")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS game_issues (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id     INTEGER NOT NULL DEFAULT 1,
    reporter_name  TEXT,
    entity_type    TEXT NOT NULL DEFAULT 'game',
    entity_id      TEXT NOT NULL,
    category       TEXT NOT NULL,
    title          TEXT NOT NULL,
    description    TEXT,
    snapshot_data  TEXT DEFAULT '{}',
    status         TEXT NOT NULL DEFAULT 'open',
    priority       TEXT NOT NULL DEFAULT 'normal',
    admin_response TEXT,
    resolved_by    INTEGER,
    resolved_at    TIMESTAMP,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_gissues_profile ON game_issues(profile_id);
CREATE INDEX IF NOT EXISTS idx_gissues_status  ON game_issues(status);
CREATE INDEX IF NOT EXISTS idx_gissues_entity  ON game_issues(entity_type, entity_id);
"""

_UPDATABLE = {"status", "priority", "admin_response", "resolved_by", "resolved_at", "title",
              "description", "category"}


class GameIssues:
    def __init__(self, connect: Callable[[], sqlite3.Connection]):
        self._raw = connect
        self._ready = False
        self._threads = None

    def _connect(self) -> sqlite3.Connection:
        conn = self._raw()
        conn.row_factory = sqlite3.Row
        if not self._ready:
            conn.executescript(_SCHEMA)
            conn.commit()
            self._ready = True
        return conn

    @property
    def issue_threads(self):
        if self._threads is None:
            from core.issues.thread_store import IssueThreadStore
            self._threads = IssueThreadStore(self._connect, "game_issues", "game_issue_comments",
                                             "game_issue_followers")
        return self._threads

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        try:
            d["snapshot_data"] = json.loads(d.get("snapshot_data") or "{}")
        except (ValueError, TypeError):
            d["snapshot_data"] = {}
        return d

    def create_issue(self, profile_id: int, entity_type: str, entity_id, category: str, title: str,
                     description: str = "", snapshot_data=None, priority: str = "normal",
                     reporter_name: Optional[str] = None) -> int:
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT INTO game_issues (profile_id, reporter_name, entity_type, entity_id, category, "
                "title, description, snapshot_data, priority) VALUES (?,?,?,?,?,?,?,?,?)",
                (int(profile_id), reporter_name, entity_type, str(entity_id), category, title,
                 description or "", json.dumps(snapshot_data or {}),
                 priority if priority in ("low", "normal", "high") else "normal"))
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def get_issues(self, profile_id: int, status=None, category=None, entity_type=None,
                   limit: int = 100, offset: int = 0, is_admin: bool = False) -> list:
        """open and urgent first, newest first inside; a member sees their own
        and the ones they follow"""
        where, params = ["1=1"], []
        if not is_admin:
            followed = self.issue_threads.followed_issue_ids(int(profile_id))
            if followed:
                where.append("(profile_id=? OR id IN (%s))" % ",".join("?" * len(followed)))
                params.append(int(profile_id))
                params.extend(followed)
            else:
                where.append("profile_id=?")
                params.append(int(profile_id))
        for col, val in (("status", status), ("category", category), ("entity_type", entity_type)):
            if val and val != "all":
                where.append(f"{col}=?")
                params.append(val)
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM game_issues WHERE " + " AND ".join(where) +
                " ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END, "
                "CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, created_at DESC, id DESC "
                "LIMIT ? OFFSET ?",
                (*params, max(1, min(200, int(limit or 100))), max(0, int(offset or 0)))).fetchall()
            return [self._row(r) for r in rows]
        finally:
            conn.close()

    def get_issue(self, issue_id: int):
        conn = self._connect()
        try:
            r = conn.execute("SELECT * FROM game_issues WHERE id=?", (int(issue_id),)).fetchone()
            return self._row(r) if r else None
        finally:
            conn.close()

    def update_issue(self, issue_id: int, updates: dict) -> bool:
        fields = {k: v for k, v in (updates or {}).items() if k in _UPDATABLE}
        if not fields:
            return False
        sets = ", ".join(f"{k}=?" for k in fields)
        conn = self._connect()
        try:
            cur = conn.execute(f"UPDATE game_issues SET {sets}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                               (*fields.values(), int(issue_id)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def delete_issue(self, issue_id: int) -> bool:
        try:
            self.issue_threads.delete_thread(issue_id)
        except Exception:  # noqa: BLE001 - the issue row is the thing asked for
            logger.debug("game issue thread cleanup failed", exc_info=True)
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM game_issues WHERE id=?", (int(issue_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def get_issue_counts(self, is_admin: bool = False, profile_id: int = 1) -> dict:
        w, params = ("", []) if is_admin else (" WHERE profile_id=?", [int(profile_id)])
        conn = self._connect()
        try:
            out = {"open": 0, "in_progress": 0, "resolved": 0, "dismissed": 0, "total": 0}
            for r in conn.execute(f"SELECT status, COUNT(*) n FROM game_issues{w} GROUP BY status", params):
                if r["status"] in out:
                    out[r["status"]] = r["n"]
                out["total"] += r["n"]
            return out
        finally:
            conn.close()
