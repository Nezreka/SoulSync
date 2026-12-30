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
import time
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
# keys are free to mint, so the caps above alone let one address hold
# every pending slot with fresh keys and pair nothing, forever. one
# address may therefore hold only a few pending asks at a time, and
# only so many asks an hour however they end up.
MAX_PENDING_PER_IP = 5
MAX_CLAIMS_PER_IP_WINDOW = 30
CLAIM_WINDOW_S = 3600
CLAIM_KEEP_S = 24 * 3600

JOB_ANALYSIS = "analysis"
JOB_LOUDNESS = "loudness"
JOB_MARKERS = "markers"
JOB_THUMBNAILS = "thumbnails"
JOB_HEAR = "hear"
JOB_TYPES = (JOB_ANALYSIS, JOB_LOUDNESS, JOB_MARKERS, JOB_THUMBNAILS, JOB_HEAR)
# a second and a half a song: a worker may hold this many of them at once
HEAR_AT_ONCE = 8
VIDEO_JOBS = (JOB_MARKERS, JOB_THUMBNAILS)
LEASE_SECONDS = 600

# what a machine couldn't do isn't handed to it again for a while: this
# server does it, or the next machine. a failure or a refused result for a
# week, one that went wrong on the way (LATER) for an hour
REFUSED = "result failed validation"
LATER = "later: "
SET_ASIDE_S = 7 * 24 * 3600
LATER_S = 3600

# how long a spent nonce is remembered: a signed request is only ever
# valid inside the signature window (core/workers/auth.py WINDOW_S),
# so a nonce only needs keeping a little past it; after that the same
# request would be refused for its clock anyway.
NONCE_KEEP_S = 900

# a worker that keeps failing jobs or handing back results that do
# not check out (design §10): this many strikes inside the window and
# the server stops offering it work for the cooldown, flagged in
# Settings with the reason, for the owner to revoke or forgive.
STRIKE_LIMIT = 5
STRIKE_WINDOW_S = 3600
FLAG_COOLDOWN_S = 3600
FLAG_REASON = "returning results that don't check out"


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


def _add_column(cursor: sqlite3.Cursor, table: str, column: str, decl: str) -> None:
    """grow a column onto a table an earlier build already created."""
    cols = {r[1] for r in cursor.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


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
            revoked_at REAL,
            flagged_reason TEXT,
            flagged_until REAL
        )
    """)
    _add_column(cursor, "workers", "flagged_reason", "TEXT")
    _add_column(cursor, "workers", "flagged_until", "REAL")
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
            source_ip TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL
        )
    """)
    _add_column(cursor, "worker_claims", "source_ip", "TEXT NOT NULL DEFAULT ''")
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
            finished_at REAL,
            media_file_id INTEGER,
            item_key TEXT,
            params_json TEXT
        )
    """)
    # Phase 2: video jobs name a media_files row instead of a lib2 file,
    # and every job carries the one key its item is claimed under (the
    # lib2 file id, or the media file id), so exclusivity is one rule
    # for every type. params_json pins the job's parameters (a markers
    # job's fingerprint algorithm, a thumbnails job's geometry) so the
    # result can be checked against what was actually asked for.
    _add_column(cursor, "worker_jobs", "media_file_id", "INTEGER")
    _add_column(cursor, "worker_jobs", "item_key", "TEXT")
    _add_column(cursor, "worker_jobs", "params_json", "TEXT")
    cursor.execute("UPDATE worker_jobs SET item_key = CAST(file_id AS TEXT) "
                   "WHERE item_key IS NULL")
    # one live lease per item: the second claim of the same item loses
    # on this index even if two asks land in the same moment. Phase 1's
    # version of it keyed on (job_type, file_id) — but video jobs all
    # carry file_id 0, so under it only one markers (and one
    # thumbnails) job could be live server-wide. (job_type, item_key)
    # governs now (item_key is backfilled from file_id above, so music
    # exclusivity is unchanged), and the legacy index must go: CREATE
    # ... IF NOT EXISTS would leave it in place forever otherwise.
    cursor.execute("DROP INDEX IF EXISTS idx_worker_jobs_live_item")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_worker_jobs_live_item_key "
                   "ON worker_jobs (job_type, item_key) "
                   "WHERE state = 'claimed' AND item_key IS NOT NULL")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_worker_jobs_lease "
                   "ON worker_jobs (state, lease_expires_at)")
    # one live lease per worker (§5.2), enforced by the database too;
    # a database that already holds a duplicate pair from before this
    # rule keeps working without the index rather than failing setup
    # hear jobs are the exception, a worker does several of those at once
    try:
        cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_worker_jobs_one_at_a_time "
                       "ON worker_jobs (worker_id) WHERE state = 'claimed' AND job_type <> 'hear'")
        cursor.execute("DROP INDEX IF EXISTS idx_worker_jobs_live_worker")
    except sqlite3.Error:
        pass
    # spent request nonces, one per (key, nonce): a signed request is
    # spent once, so a captured one cannot be replayed inside its
    # signature window to lease job after job
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS worker_nonces (
            lookup_id TEXT NOT NULL,
            nonce TEXT NOT NULL,
            ts REAL NOT NULL,
            PRIMARY KEY (lookup_id, nonce)
        )
    """)
    # the §10 counter: one row per job a worker failed or per result
    # that failed validation, pruned to the strike window on each note
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS worker_strikes (
            worker_id INTEGER NOT NULL,
            at REAL NOT NULL
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_worker_strikes_worker "
                   "ON worker_strikes (worker_id, at)")


def _code_hashes(secret_hex: str, code: str) -> tuple[str, str]:
    from core.connect.invite_codes import code_hmac, selector_hmac
    return code_hmac(secret_hex, code), selector_hmac(secret_hex, code)


# ── pairing claims ────────────────────────────────────────────────────

def create_claim(db, *, secret_hex: str, public_key: bytes, hostname: str,
                 platform: str, worker_version: str,
                 now: float, source_ip: str = "") -> Optional[dict[str, Any]]:
    """open a pairing claim. returns {claim_id, code, expires_at} with
    the code in display form, or None when too many claims are already
    waiting (the ask is refused rather than queued forever). the caps
    are per key, global, and per source address: keys cost nothing to
    mint, so without the address caps one caller could hold every
    pending slot with fresh keys and shut pairing down for everyone."""
    lid = lookup_id(public_key)
    ip = str(source_ip or "")[:64]
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        # an ask is over after ten minutes, whatever was answered
        conn.execute("DELETE FROM worker_claims WHERE created_at < ?", (now - CLAIM_KEEP_S,))
        pending = conn.execute(
            "SELECT COUNT(*) FROM worker_claims WHERE status = 'pending' AND expires_at > ?",
            (now,)).fetchone()[0]
        mine = conn.execute(
            "SELECT COUNT(*) FROM worker_claims WHERE status = 'pending' "
            "AND expires_at > ? AND lookup_id = ?", (now, lid)).fetchone()[0]
        if pending >= MAX_PENDING_CLAIMS or mine >= MAX_PENDING_PER_KEY:
            return None
        if ip:
            ip_pending = conn.execute(
                "SELECT COUNT(*) FROM worker_claims WHERE status = 'pending' "
                "AND expires_at > ? AND source_ip = ?", (now, ip)).fetchone()[0]
            ip_recent = conn.execute(
                "SELECT COUNT(*) FROM worker_claims WHERE source_ip = ? "
                "AND created_at > ?", (ip, now - CLAIM_WINDOW_S)).fetchone()[0]
            if ip_pending >= MAX_PENDING_PER_IP or ip_recent >= MAX_CLAIMS_PER_IP_WINDOW:
                return None
        for _ in range(8):
            code = _new_code()
            full, selector = _code_hashes(secret_hex, code)
            claim_id = uuid.uuid4().hex
            try:
                conn.execute(
                    "INSERT INTO worker_claims (id, code_hmac, selector_hmac, code_hint, "
                    "public_key, lookup_id, hostname, platform, worker_version, status, "
                    "source_ip, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
                    (claim_id, full, selector, code[:3], public_key, lid,
                     hostname[:120], platform[:60], worker_version[:40],
                     ip, now, now + CLAIM_LIFETIME_S))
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


# ── spent nonces ──────────────────────────────────────────────────────

def nonce_replay(db, lookup_id: str, nonce: str, *, now: float) -> bool:
    """spend one signed request's nonce. True when this key has already
    spent this nonce: the request is a replay of a captured one and
    must not act twice. rows older than the keep window are pruned on
    the way through, so the table stays the size of an hour's traffic."""
    if not nonce:
        return True
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        conn.execute("DELETE FROM worker_nonces WHERE ts < ?", (now - NONCE_KEEP_S,))
        try:
            conn.execute(
                "INSERT INTO worker_nonces (lookup_id, nonce, ts) VALUES (?, ?, ?)",
                (str(lookup_id), str(nonce)[:128], now))
            conn.commit()
            return False
        except sqlite3.IntegrityError:
            conn.rollback()
            return True


# ── the §10 strike counter ────────────────────────────────────────────

def worker_flagged(row, *, now: float) -> bool:
    """is this worker inside a §10 cooldown right now."""
    if row is None:
        return False
    try:
        until = row["flagged_until"]
    except (IndexError, KeyError):
        return False
    return until is not None and float(until) > now


def note_worker_strike(db, worker_id: int, *, now: float) -> bool:
    """one more strike against a worker: a job it failed, or a result
    that failed validation (design §10). at STRIKE_LIMIT strikes inside
    STRIKE_WINDOW_S the flag goes up: no offers until the cooldown
    passes, and the reason rides on the worker's row for Settings.
    returns True when this strike raised (or extended) the flag."""
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        conn.execute("INSERT INTO worker_strikes (worker_id, at) VALUES (?, ?)",
                     (int(worker_id), now))
        conn.execute("DELETE FROM worker_strikes WHERE at < ?",
                     (now - STRIKE_WINDOW_S,))
        count = int(conn.execute(
            "SELECT COUNT(*) FROM worker_strikes WHERE worker_id = ? AND at > ?",
            (int(worker_id), now - STRIKE_WINDOW_S)).fetchone()[0])
        flagged = count >= STRIKE_LIMIT
        if flagged:
            conn.execute(
                "UPDATE workers SET flagged_until = ?, flagged_reason = ? WHERE id = ?",
                (now + FLAG_COOLDOWN_S, FLAG_REASON, int(worker_id)))
        conn.commit()
        return flagged


# ── job leases ────────────────────────────────────────────────────────

def expire_leases(conn: sqlite3.Connection, *, now: float) -> int:
    """turn lapsed leases back into plain backlog. runs lazily wherever
    jobs are handed out or listed; the row stays as the record."""
    cur = conn.execute(
        "UPDATE worker_jobs SET state = 'expired', finished_at = ? "
        "WHERE state = 'claimed' AND lease_expires_at <= ?", (now, now))
    return cur.rowcount


def live_claimed_file_ids(conn: sqlite3.Connection, *, now: Optional[float] = None,
                          job_type: Optional[str] = None) -> set[int]:
    """the file ids a worker holds a live lease on right now. the local
    analysis worker skips these so the same song is never analyzed
    twice at once. a lease whose time has run out is not live, whether
    or not the sweep has turned the row yet: a worker that died
    mid-song must not wedge that song out of local analysis forever
    just because nothing on the local path runs the sweep. a database
    without the workers tables yet (an analysis-only test database)
    simply has no claims. ``job_type`` narrows it to one kind of job:
    an analysis claim must not hold a song out of the loudness queue,
    nor the other way round."""
    if now is None:
        now = time.time()
    try:
        if job_type is None:
            rows = conn.execute(
                "SELECT file_id FROM worker_jobs "
                "WHERE state = 'claimed' AND lease_expires_at > ?", (now,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT file_id FROM worker_jobs WHERE state = 'claimed' "
                "AND lease_expires_at > ? AND job_type = ?", (now, job_type)).fetchall()
    except sqlite3.OperationalError:
        return set()
    return {int(r[0]) for r in rows}


def live_claimed_media_ids(conn: sqlite3.Connection, job_type: str, *,
                           now: Optional[float] = None) -> set[int]:
    """the media_files ids a worker holds a live lease on for one video
    job type (markers, thumbnails), so the local video jobs skip them.
    same fail-open shape as live_claimed_file_ids: no workers tables
    yet (or no media_file_id column yet) reads as no claims."""
    if now is None:
        now = time.time()
    try:
        rows = conn.execute(
            "SELECT media_file_id FROM worker_jobs WHERE state = 'claimed' "
            "AND lease_expires_at > ? AND job_type = ? AND media_file_id IS NOT NULL",
            (now, job_type)).fetchall()
    except sqlite3.OperationalError:
        return set()
    return {int(r[0]) for r in rows}


def set_aside_items(conn: sqlite3.Connection, worker_id: int, job_type: str, *,
                    now: float) -> set[int]:
    """the items this worker tried and couldn't finish lately. without this a
    file its ffmpeg can't read came straight back, over and over, and the
    strikes for it kept the worker from everything else"""
    rows = conn.execute(
        "SELECT DISTINCT item_key FROM worker_jobs WHERE state IN ('failed', 'expired') "
        "AND lease_expires_at > ? AND worker_id = ? AND job_type = ? AND (state = 'failed' "
        "OR last_error = ? OR (substr(last_error, 1, ?) = ? AND finished_at > ?))",
        (now - SET_ASIDE_S, int(worker_id), job_type, REFUSED, len(LATER), LATER,
         now - LATER_S)).fetchall()
    return {int(r[0]) for r in rows if str(r[0] or "").isdigit()}


def claimed_media_ids(job_type: str, *, now: Optional[float] = None) -> set[int]:
    """live_claimed_media_ids on the app's own music database, for
    callers that live somewhere the music database is not theirs to
    import (core/video keeps its hands off the music side entirely).
    fail-open like the local jobs expect: any trouble at all reads as
    no claims, because workers are an accelerator, never a dependency."""
    try:
        from database.music_database import get_database
        with get_database()._get_connection() as conn:
            return live_claimed_media_ids(conn, job_type, now=now)
    except Exception:  # noqa: BLE001
        return set()


def live_job_for_worker(db, worker_id: int, *, now: float) -> Optional[sqlite3.Row]:
    """the one job this worker currently holds a live lease on, if any
    (design §5.2: a worker holds one job at a time; asking again gets
    it that same one until it is finished or released)."""
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return conn.execute(
            "SELECT * FROM worker_jobs WHERE worker_id = ? AND state = 'claimed' "
            "AND lease_expires_at > ? ORDER BY claimed_at LIMIT 1",
            (int(worker_id), now)).fetchone()


def live_jobs_for_worker(db, worker_id: int, *, now: float) -> list[sqlite3.Row]:
    """everything it holds: more than one only of the kind it does several of"""
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        return conn.execute(
            "SELECT * FROM worker_jobs WHERE worker_id = ? AND state = 'claimed' "
            "AND lease_expires_at > ? ORDER BY claimed_at", (int(worker_id), now)).fetchall()


def helping(conn: sqlite3.Connection, job_type: str, *, now: float) -> Optional[dict[str, Any]]:
    """which machine has this kind of work in hand, and the newest song of it"""
    try:
        row = conn.execute(
            "SELECT j.track_id, w.name FROM worker_jobs j JOIN workers w ON w.id = j.worker_id "
            "WHERE j.state = 'claimed' AND j.lease_expires_at > ? AND j.job_type = ? "
            "ORDER BY j.claimed_at DESC LIMIT 1", (now, job_type)).fetchone()
    except sqlite3.OperationalError:
        return None
    return {"track_id": row[0], "name": row[1] or "another computer"} if row else None


def claim_job(db, *, worker_id: int, job_type: str, file_id: int = 0, track_id: int = 0,
              media_file_id: Optional[int] = None, item_key: Optional[str] = None,
              params: Optional[dict] = None,
              now: float, lease_s: int = LEASE_SECONDS) -> Optional[str]:
    """lease one item to one worker. returns the job id, or None when
    another worker already holds the item (the live-item index is the
    last word, so two simultaneous claims cannot both win). music jobs
    name a lib2 file/track; video jobs name a media file instead, and
    the item_key (defaulted from whichever id the job carries) is what
    the per-type live index holds exclusive."""
    import json as _json
    job_id = uuid.uuid4().hex
    if item_key is None:
        item_key = str(int(media_file_id)) if media_file_id is not None else str(int(file_id))
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        expire_leases(conn, now=now)
        held = [r[0] for r in conn.execute(
            "SELECT job_type FROM worker_jobs WHERE worker_id = ? AND state = 'claimed'",
            (int(worker_id),)).fetchall()]
        if held and (job_type != JOB_HEAR or set(held) != {JOB_HEAR} or len(held) >= HEAR_AT_ONCE):
            conn.commit()
            return None  # §5.2: this worker already holds a live job
        try:
            conn.execute(
                "INSERT INTO worker_jobs (id, job_type, file_id, track_id, worker_id, "
                "state, claimed_at, lease_expires_at, created_at, media_file_id, "
                "item_key, params_json) "
                "VALUES (?, ?, ?, ?, ?, 'claimed', ?, ?, ?, ?, ?, ?)",
                (job_id, job_type, int(file_id), int(track_id), int(worker_id),
                 now, now + lease_s, now,
                 int(media_file_id) if media_file_id is not None else None,
                 str(item_key),
                 _json.dumps(params) if params is not None else None))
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
