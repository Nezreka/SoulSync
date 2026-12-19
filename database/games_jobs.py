"""Saved game collections and durable background jobs (#2766 #2773 #2774 #2775).

A collection is a folder of games SoulSync indexes where it sits (a
Batocera / RomM tree, often a read-only mount). It keeps the container
path, the user's per-folder console choices ("" skips a folder) and what
the last detection found, so coming back never means discovering it again,
and one collection's choices never touch another's.

A job is long work the page follows: indexing a collection, syncing DAT
catalogs. Its row holds the state, the per-system progress and the final
report, so leaving the page, reloading or restarting the server never loses
it. At most one active job (running, paused or stopped by a restart) per
kind and scope: the partial unique index makes that reservation atomic,
across threads and processes alike.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS game_collections (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    root         TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    folder_map   TEXT NOT NULL DEFAULT '{}',
    folders      TEXT NOT NULL DEFAULT '[]',
    detected_at  REAL,
    available    INTEGER NOT NULL DEFAULT 1,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS game_jobs (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,
    scope         TEXT NOT NULL,
    collection_id INTEGER,
    title         TEXT NOT NULL DEFAULT '',
    state         TEXT NOT NULL,
    phase         TEXT NOT NULL DEFAULT '',
    params        TEXT NOT NULL DEFAULT '{}',
    progress      TEXT NOT NULL DEFAULT '{}',
    report        TEXT,
    error         TEXT,
    started_at    REAL NOT NULL,
    finished_at   REAL,
    updated_at    REAL NOT NULL,
    active_s      REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_game_jobs_started ON game_jobs(started_at);
CREATE INDEX IF NOT EXISTS idx_game_jobs_collection ON game_jobs(collection_id, started_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_game_jobs_one_active ON game_jobs(kind, scope)
    WHERE state IN ('running', 'paused', 'interrupted');
"""

ACTIVE_STATES = ("running", "paused", "interrupted")
FINISHED_STATES = ("done", "cancelled", "failed")
_KEEP_FINISHED = 40  # finished jobs kept for the history


class ActiveJobExists(Exception):
    """another job of this kind is already active for this scope"""

    def __init__(self, job_id: str):
        super().__init__(job_id)
        self.job_id = job_id


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def _collection(row: sqlite3.Row) -> dict:
    out = dict(row)
    out["folder_map"] = _loads(out.get("folder_map"), {})
    out["folders"] = _loads(out.get("folders"), [])
    out["available"] = bool(out.get("available"))
    return out


def _job(row: sqlite3.Row) -> dict:
    out = dict(row)
    out["params"] = _loads(out.get("params"), {})
    out["progress"] = _loads(out.get("progress"), {})
    out["report"] = _loads(out.get("report"), None)
    return out


class GameJobsStore:
    def __init__(self, connect: Callable[[], sqlite3.Connection]):
        self._raw = connect
        self._ready = False

    def _connect(self) -> sqlite3.Connection:
        conn = self._raw()
        conn.row_factory = sqlite3.Row
        if not self._ready:
            conn.executescript(_SCHEMA)
            conn.commit()
            self._ready = True
        return conn

    # ── collections ─────────────────────────────────────────────────────
    def collection_by_root(self, root: str) -> dict | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM game_collections WHERE root = ?", (root,)).fetchone()
        finally:
            conn.close()
        return _collection(row) if row else None

    def get_collection(self, collection_id: int) -> dict | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM game_collections WHERE id = ?", (int(collection_id),)
            ).fetchone()
        finally:
            conn.close()
        return _collection(row) if row else None

    def list_collections(self) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM game_collections ORDER BY name COLLATE NOCASE, id").fetchall()
        finally:
            conn.close()
        return [_collection(r) for r in rows]

    def create_collection(self, root: str, name: str, folder_map: dict[str, str]) -> dict:
        now = time.time()
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO game_collections (root, name, folder_map, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(root) DO NOTHING",
                (root, name, json.dumps(folder_map), now, now),
            )
            conn.commit()
        finally:
            conn.close()
        found = self.collection_by_root(root)
        assert found is not None
        return found

    def update_collection(self, collection_id: int, **fields: Any) -> dict | None:
        allowed = {"root", "name", "folder_map", "folders", "detected_at", "available"}
        sets, params = [], []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in ("folder_map", "folders"):
                value = json.dumps(value)
            elif key == "available":
                value = 1 if value else 0
            sets.append(f"{key} = ?")
            params.append(value)
        if sets:
            sets.append("updated_at = ?")
            params.append(time.time())
            conn = self._connect()
            try:
                conn.execute(
                    f"UPDATE game_collections SET {', '.join(sets)} WHERE id = ?",
                    (*params, int(collection_id)),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_collection(collection_id)

    def delete_collection(self, collection_id: int) -> bool:
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM game_collections WHERE id = ?", (int(collection_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    # ── jobs ────────────────────────────────────────────────────────────
    def create_job(
        self, job_id: str, *, kind: str, scope: str, collection_id: int | None,
        title: str, params: dict, progress: dict, phase: str = "Starting",
    ) -> dict:
        """reserve the scope's one active slot. raises ActiveJobExists (with
        that job's id) when another job already holds it"""
        now = time.time()
        conn = self._connect()
        try:
            try:
                conn.execute(
                    "INSERT INTO game_jobs (id, kind, scope, collection_id, title, state, phase, "
                    "params, progress, started_at, updated_at) VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)",
                    (job_id, kind, scope, collection_id, title, phase,
                     json.dumps(params), json.dumps(progress), now, now),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                conn.rollback()
                row = conn.execute(
                    "SELECT id FROM game_jobs WHERE kind = ? AND scope = ? AND state IN "
                    "('running', 'paused', 'interrupted')",
                    (kind, scope),
                ).fetchone()
                if row is None:
                    raise
                raise ActiveJobExists(row["id"]) from None
            self._prune(conn)
        finally:
            conn.close()
        job = self.get_job(job_id)
        assert job is not None
        return job

    def _prune(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            "DELETE FROM game_jobs WHERE state IN ('done', 'cancelled', 'failed') AND id NOT IN "
            "(SELECT id FROM game_jobs WHERE state IN ('done', 'cancelled', 'failed') "
            "ORDER BY started_at DESC LIMIT ?)",
            (_KEEP_FINISHED,),
        )
        conn.commit()

    def get_job(self, job_id: str) -> dict | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM game_jobs WHERE id = ?", (job_id,)).fetchone()
        finally:
            conn.close()
        return _job(row) if row else None

    def active_job(self, kind: str, scope: str) -> dict | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM game_jobs WHERE kind = ? AND scope = ? AND state IN "
                "('running', 'paused', 'interrupted')",
                (kind, scope),
            ).fetchone()
        finally:
            conn.close()
        return _job(row) if row else None

    def list_jobs(
        self, *, kind: str | None = None, collection_id: int | None = None,
        active: bool | None = None, limit: int = 50,
    ) -> list[dict]:
        sql = "SELECT * FROM game_jobs WHERE 1 = 1"
        params: list[Any] = []
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if collection_id is not None:
            sql += " AND collection_id = ?"
            params.append(int(collection_id))
        if active is True:
            sql += " AND state IN ('running', 'paused', 'interrupted')"
        elif active is False:
            sql += " AND state IN ('done', 'cancelled', 'failed')"
        sql += " ORDER BY started_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 200)))
        conn = self._connect()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        return [_job(r) for r in rows]

    def running_job_ids(self) -> list[str]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT id FROM game_jobs WHERE state = 'running'").fetchall()
        finally:
            conn.close()
        return [r["id"] for r in rows]

    @staticmethod
    def _sets(fields: dict[str, Any]) -> tuple[list[str], list[Any]]:
        allowed = {"state", "phase", "params", "progress", "report", "error", "finished_at", "active_s", "title"}
        sets, params = [], []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in ("params", "progress", "report") and value is not None:
                value = json.dumps(value)
            sets.append(f"{key} = ?")
            params.append(value)
        if sets:
            sets.append("updated_at = ?")
            params.append(time.time())
        return sets, params

    def save_job(self, job_id: str, *, conn: sqlite3.Connection | None = None, **fields: Any) -> None:
        """write some of a job's columns (one small transaction: a checkpoint).
        with ``conn`` it joins the caller's transaction (the caller commits):
        an index batch's records and its checkpoint land together"""
        sets, params = self._sets(fields)
        if not sets:
            return
        if conn is not None:
            conn.execute(f"UPDATE game_jobs SET {', '.join(sets)} WHERE id = ?", (*params, job_id))
            return
        own = self._connect()
        try:
            own.execute(f"UPDATE game_jobs SET {', '.join(sets)} WHERE id = ?", (*params, job_id))
            own.commit()
            if fields.get("state") in FINISHED_STATES:
                self._prune(own)
        finally:
            own.close()

    def transition(self, job_id: str, from_states: tuple[str, ...], **fields: Any) -> bool:
        """compare-and-set: write ``fields`` only while the job is in one of
        ``from_states``. True when it was (a racing resume / cancel / pause
        can't both win)"""
        sets, params = self._sets(fields)
        q = ",".join("?" for _ in from_states)
        conn = self._connect()
        try:
            cur = conn.execute(
                f"UPDATE game_jobs SET {', '.join(sets)} WHERE id = ? AND state IN ({q})",
                (*params, job_id, *from_states),
            )
            conn.commit()
            if cur.rowcount and fields.get("state") in FINISHED_STATES:
                self._prune(conn)
            return cur.rowcount > 0
        finally:
            conn.close()

    def mark_interrupted(self, job_ids: list[str]) -> int:
        """running rows no thread runs any more (the server restarted): kept,
        resumable, never silently finished"""
        if not job_ids:
            return 0
        conn = self._connect()
        try:
            q = ",".join("?" for _ in job_ids)
            cur = conn.execute(
                f"UPDATE game_jobs SET state = 'interrupted', "
                f"phase = 'Stopped when the server restarted', updated_at = ? "
                f"WHERE state = 'running' AND id IN ({q})",
                (time.time(), *job_ids),
            )
            conn.commit()
            return int(cur.rowcount)
        finally:
            conn.close()
