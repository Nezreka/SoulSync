"""the rows behind Processync: who the workers are, who is asking to
pair, and which jobs are out with whom.

the pairing claim follows the invite-code rules (core/connect/
invite_codes.py): the short code a worker shows its owner is never
stored whole, only its keyed hash plus the selector hash, so a database
copy alone cannot approve itself in. what the admin list shows for
matching is the code's first half (the display prefix the worker's
screen groups as XXX-XXX) and the key fingerprint, which is the
stronger check of the two anyway.

a job row is a lease, not a queue entry: state 'claimed' with an expiry.
when the lease lapses the row turns 'expired' and the item is simply
offerable again; nothing about the item itself is marked, so an expired
lease costs the song nothing.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import string
import uuid
from typing import Any, Optional

# the pairing code: six Crockford characters, the device-link shape
# (core/connect/device_link.py). I/L read as 1, O as 0.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 6
CLAIM_LIFETIME_S = 600
# how many unanswered pairing asks may pile up before new ones are
# refused; an unattended server should not grow an unbounded list
MAX_PENDING_CLAIMS = 20
MAX_PENDING_PER_KEY = 3

JOB_ANALYSIS = "analysis"
LEASE_SECONDS = 600


def fingerprint(public_key: bytes) -> str:
    """the short human name of a key: the first 12 of its lookup id."""
    return hashlib.sha256(public_key).hexdigest()[:12]


def lookup_id(public_key: bytes) -> str:
    return hashlib.sha256(public_key).hexdigest()


def _new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def display_code(code: str) -> str:
    """the grouped way a code is shown: ABC-DEF."""
    return f"{code[:3]}-{code[3:]}" if len(code) == CODE_LENGTH else code


def normalize_code(code: str) -> str:
    return "".join(
        ch for ch in str(code or "").upper()
        if ch not in string.whitespace + "-"
    ).translate(str.maketrans({"I": "1", "L": "1", "O": "0"}))


def ensure_tables(cursor: sqlite3.Cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS workers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lookup_id TEXT NOT NULL UNIQUE,
            public_key BLOB NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            platform TEXT NOT NULL DEFAULT '',
            worker_version TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 0,
            capabilities_json TEXT,
            jobs_completed INTEGER NOT NULL DEFAULT 0,
            jobs_failed INTEGER NOT NULL DEFAULT 0,
            last_seen_at REAL,
            created_at REAL NOT NULL,
            revoked_at REAL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS worker_claims (
            id TEXT PRIMARY KEY,
            code_hmac TEXT NOT NULL,
            selector_hmac TEXT NOT NULL,
            code_hint TEXT NOT NULL DEFAULT '',
            public_key BLOB NOT NULL,
            lookup_id TEXT NOT NULL,
            hostname TEXT NOT NULL DEFAULT '',
            platform TEXT NOT NULL DEFAULT '',
            worker_version TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            worker_id INTEGER,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_worker_claims_status "
                   "ON worker_claims (status, expires_at)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS worker_jobs (
            id TEXT PRIMARY KEY,
            job_type TEXT NOT NULL,
            file_id INTEGER NOT NULL,
            track_id INTEGER NOT NULL,
            worker_id INTEGER NOT NULL,
            state TEXT NOT NULL DEFAULT 'claimed',
            claimed_at REAL NOT NULL,
            lease_expires_at REAL NOT NULL,
            last_error TEXT,
            created_at REAL NOT NULL,
            finished_at REAL
        )
    """)
    # one live lease per item: the second claim of the same file loses
    # on this index even if two asks land in the same moment
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_worker_jobs_live_item "
                   "ON worker_jobs (job_type, file_id) WHERE state = 'claimed'")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_worker_jobs_lease "
                   "ON worker_jobs (state, lease_expires_at)")


def _code_hashes(secret_hex: str, code: str) -> tuple[str, str]:
    from core.connect.invite_codes import code_hmac, selector_hmac
    return code_hmac(secret_hex, code), selector_hmac(secret_hex, code)


# ── pairing claims ────────────────────────────────────────────────────

def create_claim(db, *, secret_hex: str, public_key: bytes, hostname: str,
                 platform: str, worker_version: str,
                 now: float) -> Optional[dict[str, Any]]:
    """open a pairing claim. returns {claim_id, code, expires_at} with
    the code in display form, or None when too many claims are already
    waiting (the ask is refused rather than queued forever)."""
    lid = lookup_id(public_key)
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        pending = conn.execute(
            "SELECT COUNT(*) FROM worker_claims WHERE status = 'pending' AND expires_at > ?",
            (now,)).fetchone()[0]
        mine = conn.execute(
            "SELECT COUNT(*) FROM worker_claims WHERE status = 'pending' "
            "AND expires_at > ? AND lookup_id = ?", (now, lid)).fetchone()[0]
        if pending >= MAX_PENDING_CLAIMS or mine >= MAX_PENDING_PER_KEY:
            return None
        for _ in range(8):
            code = _new_code()
            full, selector = _code_hashes(secret_hex, code)
            claim_id = uuid.uuid4().hex
            try:
                conn.execute(
                    "INSERT INTO worker_claims (id, code_hmac, selector_hmac, code_hint, "
                    "public_key, lookup_id, hostname, platform, worker_version, status, "
                    "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                    (claim_id, full, selector, code[:3], public_key, lid,
                     hostname[:120], platform[:60], worker_version[:40],
                     now, now + CLAIM_LIFETIME_S))
                conn.commit()
                return {"claim_id": claim_id, "code": display_code(code),
                        "expires_at": now + CLAIM_LIFETIME_S}
            except sqlite3.IntegrityError:
                continue  # selector collision: another live claim owns it
    return None


def claim_by_id(db, claim_id: str) -> Optional[sqlite3.Row]:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return conn.execute("SELECT * FROM worker_claims WHERE id = ?",
                            (str(claim_id),)).fetchone()


def claim_status(row: sqlite3.Row, *, now: float) -> str:
    """the four words the worker's poll understands."""
    if row["status"] == "pending" and now >= row["expires_at"]:
        return "expired"
    return str(row["status"])


def pending_claims(db, *, now: float) -> list[dict[str, Any]]:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        rows = conn.execute(
            "SELECT * FROM worker_claims WHERE status = 'pending' AND expires_at > ? "
            "ORDER BY created_at", (now,)).fetchall()
    return [{
        "claim_id": r["id"],
        "code_hint": f"{r['code_hint']}-•••" if r["code_hint"] else "",
        "fingerprint": fingerprint(bytes(r["public_key"])),
        "hostname": r["hostname"], "platform": r["platform"],
        "worker_version": r["worker_version"],
        "created_at": r["created_at"], "expires_at": r["expires_at"],
    } for r in rows]


def approve_claim(db, claim_id: str, *, now: float) -> Optional[sqlite3.Row]:
    """approve a pending claim: the worker row appears, switched OFF.
    pairing never activates a worker (the owner's call, design §13);
    the toggle in Settings is what turns it on. re-pairing a machine
    that was here before reuses its row, history and all, and a
    revoked machine an admin approves again comes back un-revoked but
    still off."""
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        claim = conn.execute("SELECT * FROM worker_claims WHERE id = ?",
                             (str(claim_id),)).fetchone()
        if claim is None or claim["status"] != "pending" or now >= claim["expires_at"]:
            return None
        lid = claim["lookup_id"]
        conn.execute(
            "INSERT INTO workers (lookup_id, public_key, name, platform, worker_version, "
            "enabled, created_at) VALUES (?, ?, ?, ?, ?, 0, ?) "
            "ON CONFLICT(lookup_id) DO UPDATE SET public_key = excluded.public_key, "
            "name = excluded.name, platform = excluded.platform, "
            "worker_version = excluded.worker_version, enabled = 0, revoked_at = NULL",
            (lid, bytes(claim["public_key"]), claim["hostname"], claim["platform"],
             claim["worker_version"], now))
        worker = conn.execute("SELECT * FROM workers WHERE lookup_id = ?",
                              (lid,)).fetchone()
        moved = conn.execute(
            "UPDATE worker_claims SET status = 'approved', worker_id = ? "
            "WHERE id = ? AND status = 'pending'",
            (worker["id"], str(claim_id))).rowcount
        if moved != 1:
            conn.rollback()
            return None
        conn.commit()
        return worker


def deny_claim(db, claim_id: str) -> bool:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        moved = conn.execute(
            "UPDATE worker_claims SET status = 'denied' "
            "WHERE id = ? AND status = 'pending'", (str(claim_id),)).rowcount
        conn.commit()
        return moved == 1


# ── workers ───────────────────────────────────────────────────────────

def worker_by_lookup(db, lid: str) -> Optional[sqlite3.Row]:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return conn.execute("SELECT * FROM workers WHERE lookup_id = ?",
                            (str(lid),)).fetchone()


def worker_by_id(db, worker_id: int) -> Optional[sqlite3.Row]:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return conn.execute("SELECT * FROM workers WHERE id = ?",
                            (int(worker_id),)).fetchone()


def all_workers(db) -> list[sqlite3.Row]:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return conn.execute("SELECT * FROM workers ORDER BY created_at").fetchall()


def touch(db, worker_id: int, *, worker_version: str, capabilities_json: Optional[str],
          now: float) -> None:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        conn.execute(
            "UPDATE workers SET last_seen_at = ?, worker_version = ?, "
            "capabilities_json = COALESCE(?, capabilities_json) WHERE id = ?",
            (now, worker_version[:40], capabilities_json, int(worker_id)))
        conn.commit()


def set_enabled(db, worker_id: int, on: bool) -> bool:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        moved = conn.execute(
            "UPDATE workers SET enabled = ? WHERE id = ? AND revoked_at IS NULL",
            (1 if on else 0, int(worker_id))).rowcount
        conn.commit()
        return moved == 1


def rename(db, worker_id: int, name: str) -> bool:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        moved = conn.execute(
            "UPDATE workers SET name = ? WHERE id = ?",
            (str(name or "")[:120], int(worker_id))).rowcount
        conn.commit()
        return moved == 1


def revoke(db, worker_id: int, *, now: float) -> bool:
    """revoking is the kill switch for one machine: its live leases end
    here too, so its items are offerable again at once."""
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        moved = conn.execute(
            "UPDATE workers SET revoked_at = ?, enabled = 0 "
            "WHERE id = ? AND revoked_at IS NULL", (now, int(worker_id))).rowcount
        if moved:
            conn.execute(
                "UPDATE worker_jobs SET state = 'expired', finished_at = ?, "
                "last_error = 'worker revoked' WHERE worker_id = ? AND state = 'claimed'",
                (now, int(worker_id)))
        conn.commit()
        return moved == 1


def count_completed(db, worker_id: int) -> int:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return int(conn.execute(
            "SELECT COUNT(*) FROM worker_jobs WHERE worker_id = ? AND state = 'done'",
            (int(worker_id),)).fetchone()[0])


# ── job leases ────────────────────────────────────────────────────────

def expire_leases(conn: sqlite3.Connection, *, now: float) -> int:
    """turn lapsed leases back into plain backlog. runs lazily wherever
    jobs are handed out or listed; the row stays as the record."""
    cur = conn.execute(
        "UPDATE worker_jobs SET state = 'expired', finished_at = ? "
        "WHERE state = 'claimed' AND lease_expires_at <= ?", (now, now))
    return cur.rowcount


def live_claimed_file_ids(conn: sqlite3.Connection) -> set[int]:
    """the file ids a worker holds a live lease on right now. the local
    analysis worker skips these so the same song is never analyzed
    twice at once. a database without the workers tables yet (an
    analysis-only test database) simply has no claims."""
    try:
        rows = conn.execute(
            "SELECT file_id FROM worker_jobs WHERE state = 'claimed'").fetchall()
    except sqlite3.OperationalError:
        return set()
    return {int(r[0]) for r in rows}


def claim_job(db, *, worker_id: int, job_type: str, file_id: int, track_id: int,
              now: float, lease_s: int = LEASE_SECONDS) -> Optional[str]:
    """lease one item to one worker. returns the job id, or None when
    another worker already holds the item (the live-item index is the
    last word, so two simultaneous claims cannot both win)."""
    job_id = uuid.uuid4().hex
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        expire_leases(conn, now=now)
        try:
            conn.execute(
                "INSERT INTO worker_jobs (id, job_type, file_id, track_id, worker_id, "
                "state, claimed_at, lease_expires_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'claimed', ?, ?, ?)",
                (job_id, job_type, int(file_id), int(track_id), int(worker_id),
                 now, now + lease_s, now))
            conn.commit()
            return job_id
        except sqlite3.IntegrityError:
            conn.rollback()
            return None


def job_by_id(db, job_id: str) -> Optional[sqlite3.Row]:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return conn.execute("SELECT * FROM worker_jobs WHERE id = ?",
                            (str(job_id),)).fetchone()


def job_held_by(job: sqlite3.Row, worker_id: int, *, now: float) -> bool:
    """a live lease in this worker's hands: the only state in which the
    input bytes and the result door are open."""
    return (job is not None and job["state"] == "claimed"
            and int(job["worker_id"]) == int(worker_id)
            and float(job["lease_expires_at"]) > now)


def extend_lease(db, job_id: str, worker_id: int, *, now: float,
                 lease_s: int = LEASE_SECONDS) -> bool:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        moved = conn.execute(
            "UPDATE worker_jobs SET lease_expires_at = ? WHERE id = ? "
            "AND worker_id = ? AND state = 'claimed' AND lease_expires_at > ?",
            (now + lease_s, str(job_id), int(worker_id), now)).rowcount
        conn.commit()
        return moved == 1


def finish_job(db, job_id: str, worker_id: int, *, state: str,
               error: Optional[str], now: float) -> bool:
    """close out a lease exactly once, by the worker holding it."""
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        moved = conn.execute(
            "UPDATE worker_jobs SET state = ?, last_error = ?, finished_at = ? "
            "WHERE id = ? AND worker_id = ? AND state = 'claimed'",
            (state, (error or None) and str(error)[:500], now,
             str(job_id), int(worker_id))).rowcount
        if moved and state in ("done", "failed"):
            column = "jobs_completed" if state == "done" else "jobs_failed"
            conn.execute(
                f"UPDATE workers SET {column} = {column} + 1 WHERE id = ?",
                (int(worker_id),))
        conn.commit()
        return moved == 1
