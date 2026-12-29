"""Unified durable fenced SQLite step-queue (Phase 6.1).

Provides crash-safe durable job execution directly on SQLite:
* ``jobs``: priority-ordered durable queue with atomic ``BEGIN IMMEDIATE`` +
  ``UPDATE ... RETURNING`` claiming and monotonically increasing
  ``claim_generation`` fencing tokens.
* Fenced heartbeats, progress checkpoints, completions, and failures: every
  write checks ``WHERE id = ? AND claimed_by = ? AND claim_generation = ?``,
  so a paused/zombie worker can never clobber a reclaimed job.
* ``job_locks``: shared & exclusive **hierarchical** resource locks (e.g.
  ``library`` -> ``library/artist:42`` -> ``library/artist:42/album:9``).
* ``job_schedules``: durable recurring job schedules enqueued without duplicates.
* ``playlist_cancel_generations``: generation-fenced playlist cancellation so
  late-arriving jobs from an older playlist sync generation are discarded.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

DEFAULT_LEASE_SECONDS = 60.0
DEFAULT_MAX_ATTEMPTS = 3


class StaleClaimError(RuntimeError):
    """Raised when a worker attempts to mutate a job with a stale fencing token."""


class LockConflictError(RuntimeError):
    """Raised when a requested hierarchical lock conflicts with an existing holder."""


def ancestor_lock_keys(resource_key: str) -> List[str]:
    """Return all ancestor prefixes of ``resource_key`` (excluding itself).

    Example: ``'library/artist:42/album:9'`` -> ``['library', 'library/artist:42']``.
    """
    parts = [p for p in str(resource_key).strip("/").split("/") if p]
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _normalize_lock_key(resource_key: str) -> str:
    cleaned = "/".join(p for p in str(resource_key or "").strip().split("/") if p)
    if not cleaned:
        raise ValueError("Lock resource_key must be non-empty")
    return cleaned


def ensure_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                step_state_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT,
                status TEXT NOT NULL DEFAULT 'queued',
                priority INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3,
                run_after REAL NOT NULL,
                claimed_by TEXT,
                claim_generation INTEGER NOT NULL DEFAULT 0,
                heartbeat_at REAL,
                lease_until REAL,
                lock_key TEXT,
                lock_mode TEXT,
                playlist_id TEXT,
                playlist_gen INTEGER,
                dedupe_key TEXT,
                last_error TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_claim "
            "ON jobs(status, run_after, priority DESC, id ASC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_lease "
            "ON jobs(status, lease_until)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_playlist "
            "ON jobs(playlist_id, status)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS job_locks (
                resource_key TEXT NOT NULL,
                holder_id TEXT NOT NULL,
                mode TEXT NOT NULL,
                job_id INTEGER,
                expires_at REAL NOT NULL,
                PRIMARY KEY (resource_key, holder_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_job_locks_expires ON job_locks(expires_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS job_schedules (
                name TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                interval_seconds REAL NOT NULL,
                next_run_at REAL NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_enqueued_at REAL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS playlist_cancel_generations (
                playlist_id TEXT PRIMARY KEY,
                generation INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.commit()


class FencedJobQueue:
    """Durable, fenced SQLite step-queue with hierarchical locks and playlist cancellation."""

    def __init__(self, db: Any, *, default_lease_seconds: float = DEFAULT_LEASE_SECONDS) -> None:
        self.db = db
        self.default_lease_seconds = float(default_lease_seconds)
        ensure_schema(db)

    def _begin_immediate(self, conn: sqlite3.Connection) -> None:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")

    # ── playlist generation fencing ───────────────────────────────────────

    def get_playlist_generation(self, playlist_id: str) -> int:
        with self.db._get_connection() as conn:
            row = conn.execute(
                "SELECT generation FROM playlist_cancel_generations WHERE playlist_id = ?",
                (str(playlist_id),),
            ).fetchone()
        return int(row[0]) if row else 0

    def cancel_playlist(self, playlist_id: str, *, now: Optional[float] = None) -> Dict[str, int]:
        """Bump playlist cancellation generation and cancel any older queued/running jobs."""
        ts = time.time() if now is None else float(now)
        pid = str(playlist_id)
        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                conn.execute(
                    """
                    INSERT INTO playlist_cancel_generations (playlist_id, generation, updated_at)
                    VALUES (?, 1, ?)
                    ON CONFLICT(playlist_id) DO UPDATE SET
                        generation = playlist_cancel_generations.generation + 1,
                        updated_at = excluded.updated_at
                    """,
                    (pid, ts),
                )
                new_gen = int(
                    conn.execute(
                        "SELECT generation FROM playlist_cancel_generations WHERE playlist_id = ?",
                        (pid,),
                    ).fetchone()[0]
                )
                cur = conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled',
                        last_error = 'playlist_cancelled',
                        updated_at = ?
                    WHERE playlist_id = ?
                      AND status IN ('queued', 'running')
                      AND COALESCE(playlist_gen, 0) < ?
                    """,
                    (ts, pid, new_gen),
                )
                cancelled = max(0, cur.rowcount)
                # Release locks held by cancelled jobs
                conn.execute(
                    "DELETE FROM job_locks WHERE job_id IN "
                    "(SELECT id FROM jobs WHERE playlist_id = ? AND status = 'cancelled')",
                    (pid,),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"playlist_id": pid, "generation": new_gen, "cancelled_jobs": cancelled}

    def is_playlist_generation_current(self, playlist_id: str, generation: int) -> bool:
        return int(generation) >= self.get_playlist_generation(playlist_id)

    # ── hierarchical locks (shared / exclusive) ───────────────────────────

    def _lock_conflicts_locked(
        self,
        conn: sqlite3.Connection,
        key: str,
        holder_id: str,
        mode: str,
        now: float,
    ) -> bool:
        conn.execute("DELETE FROM job_locks WHERE expires_at <= ?", (now,))
        ancestors = ancestor_lock_keys(key)
        desc_prefix = f"{key}/%"
        clauses = ["resource_key = ?", "resource_key LIKE ?"]
        params: List[Any] = [key, desc_prefix]
        if ancestors:
            placeholders = ",".join("?" for _ in ancestors)
            clauses.append(f"resource_key IN ({placeholders})")
            params.extend(ancestors)
        where_tree = " OR ".join(clauses)
        if mode == "exclusive":
            row = conn.execute(
                f"SELECT 1 FROM job_locks WHERE holder_id != ? AND ({where_tree}) LIMIT 1",  # noqa: S608
                (holder_id, *params),
            ).fetchone()
        else:
            row = conn.execute(
                f"SELECT 1 FROM job_locks WHERE holder_id != ? AND mode = 'exclusive' AND ({where_tree}) LIMIT 1",  # noqa: S608
                (holder_id, *params),
            ).fetchone()
        return row is not None

    def acquire_lock(
        self,
        resource_key: str,
        holder_id: str,
        *,
        mode: str = "exclusive",
        ttl_seconds: Optional[float] = None,
        job_id: Optional[int] = None,
        now: Optional[float] = None,
    ) -> bool:
        if mode not in ("shared", "exclusive"):
            raise ValueError("Lock mode must be 'shared' or 'exclusive'")
        key = _normalize_lock_key(resource_key)
        ts = time.time() if now is None else float(now)
        expires = ts + float(ttl_seconds or self.default_lease_seconds)
        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                if self._lock_conflicts_locked(conn, key, str(holder_id), mode, ts):
                    conn.execute("ROLLBACK")
                    return False
                conn.execute(
                    """
                    INSERT INTO job_locks (resource_key, holder_id, mode, job_id, expires_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(resource_key, holder_id) DO UPDATE SET
                        mode = excluded.mode,
                        job_id = excluded.job_id,
                        expires_at = excluded.expires_at
                    """,
                    (key, str(holder_id), mode, job_id, expires),
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def release_lock(self, resource_key: str, holder_id: str) -> bool:
        key = _normalize_lock_key(resource_key)
        with self.db._get_connection() as conn:
            cur = conn.execute(
                "DELETE FROM job_locks WHERE resource_key = ? AND holder_id = ?",
                (key, str(holder_id)),
            )
            conn.commit()
            return cur.rowcount > 0

    # ── enqueue / claim / fence / recover ─────────────────────────────────

    def enqueue(
        self,
        kind: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        priority: int = 0,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        run_after: Optional[float] = None,
        lock_key: Optional[str] = None,
        lock_mode: str = "exclusive",
        playlist_id: Optional[str] = None,
        playlist_gen: Optional[int] = None,
        dedupe_key: Optional[str] = None,
        now: Optional[float] = None,
    ) -> int:
        ts = time.time() if now is None else float(now)
        due = ts if run_after is None else float(run_after)
        norm_lock = _normalize_lock_key(lock_key) if lock_key else None
        if norm_lock and lock_mode not in ("shared", "exclusive"):
            raise ValueError("lock_mode must be 'shared' or 'exclusive'")
        p_gen = playlist_gen
        if playlist_id is not None and p_gen is None:
            p_gen = self.get_playlist_generation(playlist_id)

        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                if dedupe_key:
                    existing = conn.execute(
                        "SELECT id FROM jobs WHERE dedupe_key = ? AND status IN ('queued', 'running') LIMIT 1",
                        (str(dedupe_key),),
                    ).fetchone()
                    if existing:
                        conn.execute("COMMIT")
                        return int(existing[0])
                cur = conn.execute(
                    """
                    INSERT INTO jobs (
                        kind, payload_json, step_state_json, status, priority,
                        attempts, max_attempts, run_after, lock_key, lock_mode,
                        playlist_id, playlist_gen, dedupe_key, created_at, updated_at
                    )
                    VALUES (?, ?, '{}', 'queued', ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(kind),
                        json.dumps(dict(payload or {}), ensure_ascii=False),
                        int(priority),
                        max(1, int(max_attempts)),
                        due,
                        norm_lock,
                        lock_mode if norm_lock else None,
                        str(playlist_id) if playlist_id is not None else None,
                        int(p_gen) if p_gen is not None else None,
                        str(dedupe_key) if dedupe_key else None,
                        ts,
                        ts,
                    ),
                )
                job_id = int(cur.lastrowid)
                conn.execute("COMMIT")
                return job_id
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def claim_next(
        self,
        worker_id: str,
        *,
        kinds: Optional[Sequence[str]] = None,
        lease_seconds: Optional[float] = None,
        now: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Atomically claim the next ready job using ``BEGIN IMMEDIATE`` +
        ``UPDATE ... RETURNING``, acquiring its hierarchical lock if configured."""
        ts = time.time() if now is None else float(now)
        lease = ts + float(lease_seconds or self.default_lease_seconds)
        wid = str(worker_id)

        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                kind_clause = ""
                params: List[Any] = [ts]
                if kinds:
                    marks = ",".join("?" for _ in kinds)
                    kind_clause = f"AND kind IN ({marks})"
                    params.extend(str(k) for k in kinds)

                candidates = conn.execute(
                    f"""
                    SELECT id, lock_key, lock_mode, playlist_id, playlist_gen
                    FROM jobs
                    WHERE status = 'queued' AND run_after <= ? {kind_clause}
                    ORDER BY priority DESC, run_after ASC, id ASC
                    LIMIT 32
                    """,  # noqa: S608
                    tuple(params),
                ).fetchall()

                chosen_id: Optional[int] = None
                chosen_lock: Optional[Tuple[str, str]] = None
                for cid, lkey, lmode, pid, pgen in candidates:
                    # Drop stale-generation playlist jobs before claiming
                    if pid is not None:
                        gen_row = conn.execute(
                            "SELECT generation FROM playlist_cancel_generations WHERE playlist_id = ?",
                            (pid,),
                        ).fetchone()
                        cur_gen = int(gen_row[0]) if gen_row else 0
                        if int(pgen or 0) < cur_gen:
                            conn.execute(
                                "UPDATE jobs SET status = 'cancelled', last_error = 'stale_playlist_generation', updated_at = ? WHERE id = ?",
                                (ts, cid),
                            )
                            continue
                    if lkey:
                        holder = f"job:{cid}"
                        if self._lock_conflicts_locked(conn, lkey, holder, lmode or "exclusive", ts):
                            continue
                        chosen_lock = (lkey, lmode or "exclusive")
                    chosen_id = int(cid)
                    break

                if chosen_id is None:
                    conn.execute("COMMIT")
                    return None

                row = conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'running',
                        claimed_by = ?,
                        claim_generation = claim_generation + 1,
                        attempts = attempts + 1,
                        heartbeat_at = ?,
                        lease_until = ?,
                        updated_at = ?
                    WHERE id = ? AND status = 'queued'
                    RETURNING id, kind, payload_json, step_state_json, status, priority,
                              attempts, max_attempts, claimed_by, claim_generation,
                              heartbeat_at, lease_until, lock_key, lock_mode,
                              playlist_id, playlist_gen
                    """,
                    (wid, ts, lease, ts, chosen_id),
                ).fetchone()
                if row is None:
                    conn.execute("COMMIT")
                    return None

                if chosen_lock is not None:
                    lkey, lmode = chosen_lock
                    conn.execute(
                        """
                        INSERT INTO job_locks (resource_key, holder_id, mode, job_id, expires_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(resource_key, holder_id) DO UPDATE SET
                            mode = excluded.mode,
                            job_id = excluded.job_id,
                            expires_at = excluded.expires_at
                        """,
                        (lkey, f"job:{chosen_id}", lmode, chosen_id, lease),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return {
            "id": row[0],
            "kind": row[1],
            "payload": json.loads(row[2] or "{}"),
            "step_state": json.loads(row[3] or "{}"),
            "status": row[4],
            "priority": row[5],
            "attempts": row[6],
            "max_attempts": row[7],
            "claimed_by": row[8],
            "claim_generation": row[9],
            "heartbeat_at": row[10],
            "lease_until": row[11],
            "lock_key": row[12],
            "lock_mode": row[13],
            "playlist_id": row[14],
            "playlist_gen": row[15],
        }

    def heartbeat(
        self,
        job_id: int,
        worker_id: str,
        claim_generation: int,
        *,
        step_state: Optional[Mapping[str, Any]] = None,
        lease_seconds: Optional[float] = None,
        now: Optional[float] = None,
    ) -> bool:
        """Renew lease and optionally checkpoint step_state using fenced (worker_id, claim_generation)."""
        ts = time.time() if now is None else float(now)
        lease = ts + float(lease_seconds or self.default_lease_seconds)
        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                if step_state is not None:
                    cur = conn.execute(
                        """
                        UPDATE jobs
                        SET heartbeat_at = ?, lease_until = ?, step_state_json = ?, updated_at = ?
                        WHERE id = ? AND claimed_by = ? AND claim_generation = ? AND status = 'running'
                        """,
                        (ts, lease, json.dumps(dict(step_state), ensure_ascii=False), ts,
                         int(job_id), str(worker_id), int(claim_generation)),
                    )
                else:
                    cur = conn.execute(
                        """
                        UPDATE jobs
                        SET heartbeat_at = ?, lease_until = ?, updated_at = ?
                        WHERE id = ? AND claimed_by = ? AND claim_generation = ? AND status = 'running'
                        """,
                        (ts, lease, ts, int(job_id), str(worker_id), int(claim_generation)),
                    )
                if cur.rowcount == 0:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute(
                    "UPDATE job_locks SET expires_at = ? WHERE job_id = ?",
                    (lease, int(job_id)),
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def complete(
        self,
        job_id: int,
        worker_id: str,
        claim_generation: int,
        *,
        result: Any = None,
        now: Optional[float] = None,
    ) -> None:
        """Fenced completion: raises ``StaleClaimError`` if the fencing token no longer matches."""
        ts = time.time() if now is None else float(now)
        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                cur = conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'completed',
                        result_json = ?,
                        updated_at = ?
                    WHERE id = ? AND claimed_by = ? AND claim_generation = ? AND status = 'running'
                    """,
                    (json.dumps(result, ensure_ascii=False) if result is not None else None,
                     ts, int(job_id), str(worker_id), int(claim_generation)),
                )
                if cur.rowcount == 0:
                    conn.execute("ROLLBACK")
                    raise StaleClaimError(
                        f"Stale claim for job {job_id} (worker={worker_id}, gen={claim_generation})"
                    )
                conn.execute("DELETE FROM job_locks WHERE job_id = ?", (int(job_id),))
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def fail(
        self,
        job_id: int,
        worker_id: str,
        claim_generation: int,
        error: str,
        *,
        retry_delay_seconds: float = 0.0,
        now: Optional[float] = None,
    ) -> str:
        """Fenced failure: requeues if attempts < max_attempts, otherwise marks failed."""
        ts = time.time() if now is None else float(now)
        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                row = conn.execute(
                    "SELECT attempts, max_attempts FROM jobs "
                    "WHERE id = ? AND claimed_by = ? AND claim_generation = ? AND status = 'running'",
                    (int(job_id), str(worker_id), int(claim_generation)),
                ).fetchone()
                if not row:
                    conn.execute("ROLLBACK")
                    raise StaleClaimError(
                        f"Stale claim for job {job_id} (worker={worker_id}, gen={claim_generation})"
                    )
                attempts, max_attempts = int(row[0]), int(row[1])
                next_status = "queued" if attempts < max_attempts else "failed"
                next_run = ts + max(0.0, float(retry_delay_seconds))
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        run_after = ?,
                        last_error = ?,
                        claimed_by = NULL,
                        lease_until = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (next_status, next_run, str(error)[:1000], ts, int(job_id)),
                )
                conn.execute("DELETE FROM job_locks WHERE job_id = ?", (int(job_id),))
                conn.execute("COMMIT")
                return next_status
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def reap_abandoned(
        self,
        *,
        on_abandoned: Optional[Callable[[Dict[str, Any]], None]] = None,
        now: Optional[float] = None,
    ) -> Dict[str, int]:
        """Crash recovery: detect expired leases, invoke ``on_abandoned``,
        release stuck locks, and requeue or fail abandoned jobs."""
        ts = time.time() if now is None else float(now)
        abandoned_records: List[Dict[str, Any]] = []
        requeued = 0
        failed = 0
        with self.db._get_connection() as conn:
            self._begin_immediate(conn)
            try:
                rows = conn.execute(
                    """
                    SELECT id, kind, payload_json, step_state_json, attempts, max_attempts,
                           claimed_by, claim_generation
                    FROM jobs
                    WHERE status = 'running' AND lease_until <= ?
                    """,
                    (ts,),
                ).fetchall()
                for jid, kind, pjson, sjson, attempts, max_attempts, claimed_by, cgen in rows:
                    next_status = "queued" if int(attempts) < int(max_attempts) else "failed"
                    conn.execute(
                        """
                        UPDATE jobs
                        SET status = ?,
                            claimed_by = NULL,
                            lease_until = NULL,
                            last_error = 'abandoned_lease_expired',
                            run_after = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (next_status, ts, ts, jid),
                    )
                    conn.execute("DELETE FROM job_locks WHERE job_id = ?", (jid,))
                    if next_status == "queued":
                        requeued += 1
                    else:
                        failed += 1
                    abandoned_records.append({
                        "id": jid,
                        "kind": kind,
                        "payload": json.loads(pjson or "{}"),
                        "step_state": json.loads(sjson or "{}"),
                        "attempts": attempts,
                        "max_attempts": max_attempts,
                        "previous_worker": claimed_by,
                        "previous_generation": cgen,
                        "new_status": next_status,
                    })
                conn.execute("DELETE FROM job_locks WHERE expires_at <= ?", (ts,))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        if callable(on_abandoned):
            for rec in abandoned_records:
                on_abandoned(rec)
        return {"abandoned": len(abandoned_records), "requeued": requeued, "failed": failed}

    def get_job(self, job_id: int) -> Optional[Dict[str, Any]]:
        with self.db._get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, kind, payload_json, step_state_json, result_json, status,
                       priority, attempts, max_attempts, claimed_by, claim_generation,
                       last_error, playlist_id, playlist_gen
                FROM jobs WHERE id = ?
                """,
                (int(job_id),),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "kind": row[1],
            "payload": json.loads(row[2] or "{}"),
            "step_state": json.loads(row[3] or "{}"),
            "result": json.loads(row[4]) if row[4] else None,
            "status": row[5],
            "priority": row[6],
            "attempts": row[7],
            "max_attempts": row[8],
            "claimed_by": row[9],
            "claim_generation": row[10],
            "last_error": row[11],
            "playlist_id": row[12],
            "playlist_gen": row[13],
        }

    # ── durable schedules ─────────────────────────────────────────────────

    def upsert_schedule(
        self,
        name: str,
        kind: str,
        interval_seconds: float,
        *,
        payload: Optional[Mapping[str, Any]] = None,
        next_run_at: Optional[float] = None,
        enabled: bool = True,
        now: Optional[float] = None,
    ) -> None:
        ts = time.time() if now is None else float(now)
        due = ts if next_run_at is None else float(next_run_at)
        with self.db._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO job_schedules (name, kind, payload_json, interval_seconds, next_run_at, enabled)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    kind = excluded.kind,
                    payload_json = excluded.payload_json,
                    interval_seconds = excluded.interval_seconds,
                    next_run_at = excluded.next_run_at,
                    enabled = excluded.enabled
                """,
                (str(name), str(kind), json.dumps(dict(payload or {})), max(1.0, float(interval_seconds)), due, 1 if enabled else 0),
            )
            conn.commit()

    def enqueue_due_schedules(self, *, now: Optional[float] = None) -> List[int]:
        ts = time.time() if now is None else float(now)
        enqueued: List[int] = []
        with self.db._get_connection() as conn:
            due_rows = conn.execute(
                "SELECT name, kind, payload_json, interval_seconds FROM job_schedules "
                "WHERE enabled = 1 AND next_run_at <= ?",
                (ts,),
            ).fetchall()
        for name, kind, pjson, interval in due_rows:
            jid = self.enqueue(
                kind,
                json.loads(pjson or "{}"),
                dedupe_key=f"schedule:{name}",
                now=ts,
            )
            enqueued.append(jid)
            with self.db._get_connection() as conn:
                conn.execute(
                    "UPDATE job_schedules SET next_run_at = ?, last_enqueued_at = ? WHERE name = ?",
                    (ts + float(interval), ts, name),
                )
                conn.commit()
        return enqueued


def active_locks_for_test(db: Any) -> List[Tuple[str, str, str]]:
    with db._get_connection() as conn:
        return list(
            conn.execute("SELECT resource_key, holder_id, mode FROM job_locks ORDER BY resource_key, holder_id").fetchall()
        )
