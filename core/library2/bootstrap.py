"""Automatic, idempotent initial-import bootstrap for existing installations.

Problem (docs/library-v2.md §78, docs/library-v2-tool-integration-audit-2026-07-18.md
§7 item 7): on an existing installation, the legacy library only ever reaches
``lib2_*`` if someone manually opens the Library v2 UI and clicks Import. The
native repair/quality/wanted jobs (P3) already assume ``lib2_*`` is populated,
so an upgraded installation that restarts gets a schema with no rows and no
native job coverage for its existing library
until they discover the manual button.

This module makes the first import happen on its own, on server start, without
depending on the UI. Three properties the docs call for:

- **Persisted status** — survives a restart (unlike the in-memory
  ``_import_state`` the manual ``/api/library/v2/import`` endpoint already
  uses), stored in a dedicated single-row ``lib2_bootstrap_state`` table.
- **Lock against double-starts** — ``try_claim()`` is an optimistic
  compare-and-swap on ``(status, heartbeat_at)`` so two processes/threads
  racing at boot (or a dev-reload overlap) can't both run
  ``import_legacy_library()`` at once against the same DB. A ``running``
  claim with a stale heartbeat (no process actually alive, e.g. after a
  crash) is reclaimable.
- **Resume instead of restart** — every batch heartbeat also records the
  walk position the importer committed (stage, source rowid, run id). The
  next attempt continues from there rather than re-walking the whole legacy
  library, which on a large collection is the difference between seconds and
  another full migration. The checkpoint is only honoured while the legacy
  source still looks the same (``resume_point_for``); after a scan changed it
  the run starts clean, because the recorded row offsets no longer describe
  the same rows.
- **Error status + retry** — a failed run is recorded with its error and
  stays claimable, so the next server start (or an explicit retry) tries
  again instead of getting stuck.

``try_claim`` is intentionally reusable by *any* caller of
``import_legacy_library`` (not just this module's own ``run_bootstrap_if_needed``
loop) — the manual "Reimport"/"Reset & Reimport" admin action wraps its own
call with the same claim/mark_done/mark_failed primitives, so a manual run and
the automatic bootstrap can never race each other's writes. A completed
("done") state is claimable again for that reason: "done" only means the
automatic bootstrap has nothing left to do, never "permanently locked".
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
import json
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from core import activity
from core.library2 import ADMIN_PROFILE_ID
from core.library2.importer import ResumePoint
from core.library2.importer import import_legacy_library as _import_legacy_library
from core.library2.sql_util import pick
from utils.logging_config import get_logger

logger = get_logger("library2.bootstrap")

STALE_AFTER_SECONDS = 600  # a "running" claim with no heartbeat in 10min is dead
_HEARTBEAT_THROTTLE_SECONDS = 5
# iss29-A08: comfortably inside STALE_AFTER_SECONDS, so several beats have to be
# missed in a row before anything considers the run dead.
KEEPALIVE_INTERVAL_SECONDS = 60
# iss32-M01: how often the migration says where it is, in the log, regardless
# of how chatty the current stage happens to be. Nezreka asked for "every 30s
# or maybe faster"; 30 s is often enough to tell a working run from a hung one
# and rare enough not to drown the log over a multi-hour migration.
PROGRESS_LOG_INTERVAL_SECONDS = 30


class _ProgressTicker:
    """Log the migration's position on a timer, not on callback cadence.

    iss32-M01: progress used to reach only the claim row, for the UI. The log
    got ``starting``, ``resuming`` and ``completed`` and nothing in between, so
    a run that stopped moving looked exactly like a run that was working —
    which is precisely what happened on Nezreka's library: nine minutes of
    silence at "5/7 · 71%" with no way to tell the difference.

    Two properties matter and neither is free:

    - the timer fires **independently of the stage**, so a stage that reports
      no progress for minutes still produces a log line. A ticker driven by
      the progress callback would go quiet in exactly the situation it exists
      for.
    - a tick whose counter has not moved since the last one says so. "no
      progress in 4m 30s" is the sentence someone reading the log actually
      needs; repeating the same numbers without comment is not.
    """

    def __init__(self, label: str,
                 interval: float = PROGRESS_LOG_INTERVAL_SECONDS) -> None:
        self._label = label
        # Floor only guards against a caller passing 0 and spinning; the real
        # cadence is PROGRESS_LOG_INTERVAL_SECONDS.
        self._interval = max(float(interval), 0.01)
        self._lock = threading.Lock()
        self._state: Optional[tuple] = None       # (stage, current, total)
        self._changed_at = time.monotonic()
        self._started_at = time.monotonic()
        self._last_logged: Optional[tuple] = None
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="Lib2BootstrapProgressLog", daemon=True)

    def start(self) -> "_ProgressTicker":
        self._thread.start()
        return self

    def update(self, stage: Any, current: Any, total: Any) -> None:
        state = (str(stage or "?"), int(current or 0), int(total or 0))
        with self._lock:
            if state != self._state:
                self._state = state
                self._changed_at = time.monotonic()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    @staticmethod
    def _duration(seconds: float) -> str:
        seconds = int(seconds)
        if seconds < 60:
            return f"{seconds}s"
        if seconds < 3600:
            return f"{seconds // 60}m {seconds % 60:02d}s"
        return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            with self._lock:
                state, changed_at = self._state, self._changed_at
                last_logged = self._last_logged
                self._last_logged = state
            if state is None:
                continue
            stage, current, total = state
            elapsed = self._duration(time.monotonic() - self._started_at)
            position = f"{current:,}/{total:,}" if total else f"{current:,}"
            percent = f" ({current * 100 // total}%)" if total else ""
            if state == last_logged:
                stalled = self._duration(time.monotonic() - changed_at)
                logger.info("%s: %s %s%s — no progress in %s (%s elapsed)",
                            self._label, stage, position, percent, stalled, elapsed)
            else:
                logger.info("%s: %s %s%s — %s elapsed",
                            self._label, stage, position, percent, elapsed)

LIB2_BOOTSTRAP_STATE_DDL = """
CREATE TABLE IF NOT EXISTS lib2_bootstrap_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    stage TEXT,
    current_count INTEGER NOT NULL DEFAULT 0,
    total_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    started_at TEXT,
    finished_at TEXT,
    heartbeat_at TEXT,
    owner_token TEXT,
    source_watermark TEXT,
    resume_stage TEXT,
    resume_rowid INTEGER,
    resume_run_id TEXT,
    resume_watermark TEXT
)
"""

_ADDED_COLUMNS = (
    ("owner_token", "TEXT"),
    ("source_watermark", "TEXT"),
    ("resume_stage", "TEXT"),
    ("resume_rowid", "INTEGER"),
    ("resume_run_id", "TEXT"),
    ("resume_watermark", "TEXT"),
)


def ensure_bootstrap_schema(cursor) -> None:
    """Create the single-row bootstrap-status table. Idempotent."""
    cursor.execute(LIB2_BOOTSTRAP_STATE_DDL)
    columns = {
        row[1] for row in cursor.execute("PRAGMA table_info(lib2_bootstrap_state)")
    }
    for name, column_type in _ADDED_COLUMNS:
        if name not in columns:
            cursor.execute(
                f"ALTER TABLE lib2_bootstrap_state ADD COLUMN {name} {column_type}"
            )
    # iss29-A05: only INSERT when the row is genuinely absent. `ensure_bootstrap_schema`
    # runs on every `get_state`, i.e. on every `/import/status` poll — once a
    # second per open tab — and an unconditional `INSERT OR IGNORE` takes
    # SQLite's write lock even when it changes nothing, competing with the
    # artwork workers for the one writer this database has. The read is served
    # from the page cache; the write was pure contention.
    if cursor.execute(
        "SELECT 1 FROM lib2_bootstrap_state WHERE id = 1"
    ).fetchone() is None:
        cursor.execute(
            "INSERT OR IGNORE INTO lib2_bootstrap_state (id, status) VALUES (1, 'pending')"
        )


def source_watermark(database: Any) -> str:
    """Return a persisted, mutation-sensitive identity of the upgrade source."""
    from core.library2.source_snapshot import snapshot
    with closing(database._get_connection()) as conn:
        return snapshot(conn)


def same_source(one: Optional[str], other: Optional[str]) -> bool:
    """do two watermarks stand for the same old library? who owns which folder
    is in there too, for a run that has to resume. it says nothing about a
    finished one: a new profile or another music folder walked the frozen
    tables again on the next start, paused everything meanwhile and brought
    back what was deleted since (#2542)"""
    if one == other:
        return True
    try:
        a, b = json.loads(one or ""), json.loads(other or "")
        for watermark in (a, b):
            for routing in ("_profiles", "_roots"):
                watermark.pop(routing, None)
        return a == b
    except (TypeError, ValueError, AttributeError):
        return False


def source_row_count(watermark: str) -> int:
    try:
        data = json.loads(watermark or "{}")
        return sum(int((data.get(table) or [0])[0]) for table in ("artists", "albums", "tracks"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return 0


def legacy_user_state_waiting(database: Any) -> bool:
    """Is there legacy user state to carry over although no catalogue row is?

    An install that never scanned a library still has a wishlist and a
    watchlist. Its catalogue tables exist (empty), so it is an upgrade, and
    the import is what turns those wishes into native rows. A fresh install
    has no legacy tables at all and answers False here.
    """
    with closing(database._get_connection()) as conn:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"artists", "albums", "tracks"} <= tables:
            return False
        return any(table in tables
                   and conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None
                   for table in ("wishlist_tracks", "watchlist_artists"))


def legacy_source_present(database: Any) -> bool:
    """Does this install have an older library to import at all?

    An install created since the catalogue cutover has no ``artists`` /
    ``albums`` / ``tracks`` tables, under either their own names or the names a
    finished upgrade renames them to. There is nothing for the importer to
    read there, and its column check fails on the first table (#2062).
    """
    from core.library2.source_snapshot import SOURCE_TABLES, source_table
    with closing(database._get_connection()) as conn:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    return any(source_table(tables, table) for table in SOURCE_TABLES)


def settle_failed_without_source(database: Any) -> bool:
    """Clear a failed upgrade on an install that never had one to run.

    Pressing Import library on a fresh install used to start the legacy import,
    which failed on the missing tables and left ``failed`` behind: the Library
    page then said the upgrade had failed and everything was paused. Nothing
    was (the migration gate reads the tables, not this row), but the row is
    wrong and it is what the page shows. True when a row was corrected.
    """
    if legacy_source_present(database):
        return False
    with closing(database._get_connection()) as conn:
        try:
            now = _now_iso()
            cursor = conn.execute(
                "UPDATE lib2_bootstrap_state SET status='waiting_for_source', "
                "finished_at=?, owner_token=NULL, last_error=NULL "
                "WHERE id=1 AND status='failed'", (now,))
            conn.commit()
        except sqlite3.OperationalError:  # never bootstrapped: nothing to correct
            return False
    if cursor.rowcount:
        logger.info("Library bootstrap: cleared a failed upgrade on an install "
                    "with no older library to import")
    return cursor.rowcount > 0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _epoch_of(iso_value: Optional[str]) -> float:
    """Unix timestamp of a stored heartbeat; 0.0 when absent or unparsable
    (both mean "older than anything we could be comparing against")."""
    if not iso_value:
        return 0.0
    try:
        ts = datetime.fromisoformat(iso_value)
    except ValueError:
        return 0.0
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.timestamp()


def _is_stale(iso_value: Optional[str], stale_after_seconds: int) -> bool:
    if not iso_value:
        return True
    try:
        ts = datetime.fromisoformat(iso_value)
    except ValueError:
        return True
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - ts).total_seconds()
    return age >= stale_after_seconds


def get_state(database: Any) -> Dict[str, Any]:
    """Read the persisted bootstrap status. Safe to call before any claim."""
    with closing(database._get_connection()) as conn:
        cursor = conn.cursor()
        # Status polling also runs inside file-publish rollback paths. A second
        # connection must remain read-only while the publisher holds a write
        # lock. Schema creation belongs to startup/claim, never a reader.
        exists = cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_bootstrap_state'"
        ).fetchone()
        row = None
        if exists:
            columns = {r[1] for r in cursor.execute("PRAGMA table_info(lib2_bootstrap_state)")}
            fields = ("status", "attempts", "stage", "current_count", "total_count",
                      "last_error", "started_at", "finished_at", "heartbeat_at", "source_watermark",
                      "resume_stage", "resume_rowid", "resume_run_id", "resume_watermark")
            projection = ", ".join(name if name in columns else f"NULL AS {name}" for name in fields)
            row = cursor.execute(f"SELECT {projection} FROM lib2_bootstrap_state WHERE id=1").fetchone()
    if row is None:
        return {
            "status": "pending", "attempts": 0, "stage": None,
            "current": 0, "total": 0, "last_error": None,
            "started_at": None, "finished_at": None, "heartbeat_at": None,
            "source_watermark": None, "resume_stage": None, "resume_rowid": 0,
            "resume_run_id": None, "resume_watermark": None,
        }
    return {
        "status": row["status"],
        "attempts": row["attempts"],
        "stage": row["stage"],
        "current": row["current_count"],
        "total": row["total_count"],
        **pick(row, "last_error", "started_at", "finished_at", "heartbeat_at", "source_watermark",
               "resume_stage"),
        "resume_rowid": int(row["resume_rowid"] or 0),
        "resume_run_id": row["resume_run_id"],
        "resume_watermark": row["resume_watermark"],
    }


def resume_point_for(state: Dict[str, Any],
                     current_watermark: str) -> Optional[ResumePoint]:
    """Turn a persisted checkpoint into a usable resume point, or ``None``.

    The checkpoint is row offsets into the legacy tables, so it only means
    anything while those tables still hold the same rows. A media-server scan
    that ran while we were down invalidates it and the next attempt starts
    from the beginning — correctness over speed.
    """
    stage = (state.get("resume_stage") or "").strip()
    run_id = (state.get("resume_run_id") or "").strip()
    if not stage or not run_id:
        return None
    if state.get("resume_watermark") != current_watermark:
        return None
    return ResumePoint(stage=stage, rowid=int(state.get("resume_rowid") or 0),
                       run_id=run_id)


def try_claim(database: Any, *, stale_after_seconds: int = STALE_AFTER_SECONDS,
              watermark: Optional[str] = None) -> Optional[str]:
    """Try to acquire the exclusive right to run ``import_legacy_library`` now.

    Returns an opaque owner token iff this call won the race, otherwise None.
    A currently-``running`` claim
    with a fresh heartbeat refuses every other claimant; everything else
    (``pending``, ``failed``, ``done``, or a stale ``running``) is claimable.
    The swap is a compare-and-swap on the exact ``(status, heartbeat_at)``
    pair just read, so two concurrent claimants can't both "win" a stale
    lock — only whichever commits first actually changes those columns.

    ``watermark`` stamps the legacy-source snapshot this run walks, so the
    checkpoints it writes can later be checked against the source they were
    taken from. It is computed here when the caller has not already done so.
    """
    if watermark is None:
        watermark = source_watermark(database)
    conn = database._get_connection()
    try:
        cursor = conn.cursor()
        ensure_bootstrap_schema(cursor)
        cursor.execute(
            "SELECT status, heartbeat_at, attempts, resume_watermark "
            "FROM lib2_bootstrap_state WHERE id = 1"
        )
        row = cursor.fetchone()
        old_status = row["status"]
        old_heartbeat = row["heartbeat_at"]
        attempts = int(row["attempts"] or 0)

        if old_status == "running" and not _is_stale(old_heartbeat, stale_after_seconds):
            conn.commit()
            return None

        now = _now_iso()
        owner_token = uuid.uuid4().hex

        # iss29-A01: stamping the new watermark WITHOUT clearing the checkpoint
        # re-validates it. `resume_watermark` is the only invalidation signal a
        # checkpoint has (`resume_point_for`), so leaving row offsets taken
        # against a different source snapshot next to a freshly stamped
        # watermark declares them current again — and the caller already read
        # its resume point before this claim, so it never learns of the revival.
        # A later attempt then resumes at `stage='tracks'`, skips the artist and
        # album walks entirely, finds an empty album map, imports nothing, and
        # marks the migration done over an empty library.
        #
        # The invariant is local and holds for every caller: a checkpoint
        # survives a claim only if it was taken against the snapshot this claim
        # is stamping.
        keep_checkpoint = row["resume_watermark"] == watermark
        checkpoint_sql = "" if keep_checkpoint else (
            ", resume_stage=NULL, resume_rowid=NULL, resume_run_id=NULL"
        )
        if old_heartbeat is None:
            cursor.execute(
                "UPDATE lib2_bootstrap_state SET status='running', attempts=?, "
                "last_error=NULL, started_at=?, finished_at=NULL, heartbeat_at=?, "
                "owner_token=?, resume_watermark=?" + checkpoint_sql + " "
                "WHERE id=1 AND status=? AND heartbeat_at IS NULL",
                (attempts + 1, now, now, owner_token, watermark, old_status),
            )
        else:
            cursor.execute(
                "UPDATE lib2_bootstrap_state SET status='running', attempts=?, "
                "last_error=NULL, started_at=?, finished_at=NULL, heartbeat_at=?, "
                "owner_token=?, resume_watermark=?" + checkpoint_sql + " "
                "WHERE id=1 AND status=? AND heartbeat_at=?",
                (attempts + 1, now, now, owner_token, watermark, old_status,
                 old_heartbeat),
            )
        won = cursor.rowcount > 0
        conn.commit()
        if won:
            activity.notify(activity.EVERYONE)  # the bell shows it
        return owner_token if won else None
    except sqlite3.OperationalError as exc:
        logger.debug("lib2 bootstrap claim contended: %s", exc)
        try:
            conn.rollback()
        except Exception as rollback_exc:  # noqa: BLE001
            logger.debug("lib2 bootstrap claim rollback skipped: %s", rollback_exc)
        return None
    finally:
        conn.close()


def reclaim_abandoned_claim(database: Any, *, process_started_at: float) -> bool:
    """Release a ``running`` claim that a previous process died holding.

    SoulSync serves from a single application process (``workers = 1``), so the
    only writer of this row is us. A claim whose heartbeat has not moved since
    before this process existed therefore cannot belong to a live importer —
    its owner went away with the old process. Marking it failed here (the
    resume checkpoint is kept) lets the migration continue within seconds of a
    restart instead of waiting out the full ``STALE_AFTER_SECONDS`` window.

    Returns True when a claim was actually released.
    """
    conn = database._get_connection()
    try:
        cursor = conn.cursor()
        ensure_bootstrap_schema(cursor)
        row = cursor.execute(
            "SELECT status, heartbeat_at FROM lib2_bootstrap_state WHERE id=1"
        ).fetchone()
        if row is None or row["status"] != "running":
            conn.commit()
            return False
        heartbeat_at = row["heartbeat_at"]
        if _epoch_of(heartbeat_at) >= process_started_at:
            # Beaten since we booted: a live import in this process owns it.
            conn.commit()
            return False
        cursor.execute(
            "UPDATE lib2_bootstrap_state SET status='failed', owner_token=NULL, "
            "last_error=?, finished_at=? "
            "WHERE id=1 AND status='running' AND heartbeat_at IS ?",
            ("Interrupted by a restart", _now_iso(), heartbeat_at),
        )
        released = cursor.rowcount > 0
        conn.commit()
        if released:
            logger.info("Released a Library migration claim left by a previous process")
        return released
    except sqlite3.OperationalError as exc:
        logger.debug("lib2 bootstrap reclaim skipped: %s", exc)
        return False
    finally:
        conn.close()


def heartbeat(database: Any, owner_token: str, *, stage: Optional[str] = None,
              current: int = 0, total: int = 0, connection=None,
              rowid: Optional[int] = None, run_id: Optional[str] = None) -> bool:
    """Extend a held claim's lease and record progress. Fenced by owner.

    ``rowid``/``run_id`` additionally move the resume checkpoint. They are only
    written together: a beat without a rowid is a stage that has no position in
    a source walk (the post-import precache work), and must leave the import
    checkpoint of the walk that preceded it intact.
    """
    conn = connection or database._get_connection()
    owns_connection = connection is None
    writes_checkpoint = rowid is not None and bool(run_id)
    try:
        cursor = conn.cursor()
        if writes_checkpoint:
            cursor.execute(
                "UPDATE lib2_bootstrap_state SET heartbeat_at=?, stage=?, "
                "current_count=?, total_count=?, resume_stage=?, resume_rowid=?, "
                "resume_run_id=? WHERE id=1 AND status='running' AND owner_token=?",
                (_now_iso(), stage, current, total, stage, int(rowid), run_id,
                 owner_token),
            )
        else:
            cursor.execute(
                "UPDATE lib2_bootstrap_state SET heartbeat_at=?, stage=?, "
                "current_count=?, total_count=? WHERE id=1 AND status='running' "
                "AND owner_token=?",
                (_now_iso(), stage, current, total, owner_token),
            )
        updated = cursor.rowcount > 0
        if owns_connection:
            conn.commit()
        return updated
    except sqlite3.OperationalError as exc:
        logger.debug("lib2 bootstrap heartbeat skipped: %s", exc)
        return False
    finally:
        if owns_connection:
            conn.close()


def touch_claim(database: Any, owner_token: str) -> bool:
    """Extend a held claim's lease and nothing else.

    Deliberately narrower than ``heartbeat``: it writes only ``heartbeat_at``,
    leaving stage/progress *and* the resume checkpoint exactly as the last real
    progress report left them. A liveness beat is not progress, and must not be
    able to blank the stage the UI is showing or move a walk position no walk
    reached.
    """
    conn = database._get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE lib2_bootstrap_state SET heartbeat_at=? "
            "WHERE id=1 AND status='running' AND owner_token=?",
            (_now_iso(), owner_token),
        )
        updated = cursor.rowcount > 0
        conn.commit()
        return updated
    except sqlite3.OperationalError as exc:
        logger.debug("lib2 bootstrap keepalive skipped: %s", exc)
        return False
    finally:
        conn.close()


class _ClaimKeepalive:
    """Keep a held bootstrap claim fresh for as long as the run is alive.

    iss29-A08: the lease used to be extended only by progress callbacks, so
    liveness depended on how chatty the current stage happens to be. Post-import
    precache is the sparse one — ``_resolve_stage`` beats every 20 albums and
    ``precache_tag_cache`` every 50 files — and fifty tag reads across a slow or
    wedged network mount outlast ``STALE_AFTER_SECONDS`` without difficulty. The
    claim then reads as abandoned while the work is still running: another
    process takes it, ``mark_done`` fails with "lease was lost before
    completion", and the whole migration runs again.

    Liveness therefore follows the run itself. The thread is a daemon so it can
    never hold up shutdown, and it stops beating the moment the claim stops
    being ours — a stolen claim must not be silently re-extended underneath its
    new owner.
    """

    def __init__(self, database: Any, owner_token: str, interval: float):
        self._database = database
        self._owner_token = owner_token
        self._interval = max(float(interval), 0.001)
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="Lib2BootstrapKeepalive", daemon=True)

    def start(self) -> "_ClaimKeepalive":
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                if not touch_claim(self._database, self._owner_token):
                    return  # no longer running, or no longer ours
            except Exception as exc:  # noqa: BLE001 - liveness must never crash the run
                logger.debug("lib2 bootstrap keepalive beat failed: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)


# Public name for the same guard outside this module. The manual import
# endpoint needs it for exactly the reason the autostart does (L2-009): its own
# heartbeat rides on progress callbacks, and the post-import precache stages
# deliberately report only every few dozen items.
ClaimKeepalive = _ClaimKeepalive


def mark_done(database: Any, owner_token: str, *, watermark: Optional[str] = None) -> bool:
    with closing(database._get_connection()) as conn:
        cursor = conn.cursor()
        now = _now_iso()
        # A completed run has nothing left to resume; clearing the checkpoint
        # keeps a later unrelated failure from continuing this run's walk.
        cursor.execute(
            "UPDATE lib2_bootstrap_state SET status='done', finished_at=?, "
            "heartbeat_at=?, last_error=NULL, source_watermark=?, owner_token=NULL, "
            "resume_stage=NULL, resume_rowid=NULL, resume_run_id=NULL, "
            "resume_watermark=NULL "
            "WHERE id=1 AND status='running' AND owner_token=?",
            (now, now, watermark, owner_token),
        )
        updated = cursor.rowcount > 0
        conn.commit()
        if updated:
            activity.notify(activity.EVERYONE)
            from core.library2.source_snapshot import retire_legacy_tables
            retire_legacy_tables(conn)
        return updated


def mark_failed(database: Any, owner_token: str, error: str) -> bool:
    """Record a failed run. The resume checkpoint is deliberately kept: the
    retry should continue where this attempt stopped, not start over."""
    with closing(database._get_connection()) as conn:
        cursor = conn.cursor()
        now = _now_iso()
        cursor.execute(
            "UPDATE lib2_bootstrap_state SET status='failed', finished_at=?, "
            "heartbeat_at=?, last_error=?, owner_token=NULL "
            "WHERE id=1 AND status='running' AND owner_token=?",
            (now, now, str(error)[:2000], owner_token),
        )
        updated = cursor.rowcount > 0
        conn.commit()
        if updated:
            activity.notify(activity.EVERYONE)
        return updated


def mark_waiting_for_source(database: Any, owner_token: str, *, watermark: str) -> bool:
    """Release an empty bootstrap without declaring it permanently complete."""
    with closing(database._get_connection()) as conn:
        now = _now_iso()
        cursor = conn.execute(
            "UPDATE lib2_bootstrap_state SET status='waiting_for_source', "
            "finished_at=?, heartbeat_at=?, source_watermark=?, owner_token=NULL, "
            "last_error=NULL WHERE id=1 AND status='running' AND owner_token=?",
            (now, now, watermark, owner_token),
        )
        conn.commit()
        return cursor.rowcount > 0


def _checkpoint_wal(database: Any, mode: Optional[str] = None) -> None:
    """Fold the WAL back into the main database on a fresh connection."""
    from core.library2.wal import CHECKPOINT_TRUNCATE, checkpoint_wal

    try:
        conn = database._get_connection()
    except Exception as exc:  # noqa: BLE001
        logger.debug("wal checkpoint could not open a connection: %s", exc)
        return
    try:
        pages = checkpoint_wal(conn, mode or CHECKPOINT_TRUNCATE)
        if pages:
            logger.info("Library migration checkpointed %d WAL pages", pages)
    finally:
        conn.close()


def bootstrap_is_active(database: Any, *,
                        stale_after_seconds: int = STALE_AFTER_SECONDS) -> bool:
    """Whether a bootstrap run is genuinely alive right now.

    iss32-M02: this is the persisted signal the worker pause hangs on. It is
    deliberately the claim row and not an in-memory flag — a process that dies
    mid-migration must not leave the enrichment workers paused forever. A dead
    run stops beating, its claim goes stale, and this returns False on its own
    without anyone having to clean up.
    """
    try:
        state = get_state(database)
    except Exception as exc:  # noqa: BLE001
        logger.debug("bootstrap activity check failed: %s", exc)
        return False
    if state.get("status") != "running":
        return False
    beat = state.get("heartbeat_at")
    if not beat:
        return False
    try:
        beat_at = datetime.fromisoformat(str(beat))
    except ValueError:
        return False
    if beat_at.tzinfo is None:
        beat_at = beat_at.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - beat_at).total_seconds()
    return age <= stale_after_seconds


def _carry_upgrade_state(conn: Any) -> Dict[str, Any]:
    """3.6.1 state the import itself leaves behind, carried once each (each
    keeps its own marker). Only meaningful once the import is done: they map
    legacy ids onto lib2 rows. Never raises."""
    stats: Dict[str, Any] = {}
    try:
        # issues reported before the upgrade, onto the catalogue's ids
        from core.library2.legacy_issues import carry_legacy_issue_ids
        stats["issues_carried"] = carry_legacy_issue_ids(conn)["issues"]
        # 3.6.1 genre-cleanup locks the import left behind
        from core.library2.legacy_locks import carry_legacy_genre_locks
        stats["genre_locks_carried"] = sum(carry_legacy_genre_locks(conn).values())
        # 3.6.1's spotify/deezer artist credits, which the import left
        # behind (collab releases on every credited artist's page)
        from core.library2.legacy_credits import carry_legacy_artist_credits
        stats["legacy_credits"] = sum(carry_legacy_artist_credits(conn).values())
        # each household member's 3.6.1 watchlist as their own watch
        # state (the Library's cards and filter read it per profile)
        from core.library2.monitor_sync import carry_member_watchlists
        stats["member_watchlists"] = carry_member_watchlists(conn)["artists"]
        # a re-identify still pending from 3.6.1 names the track it replaces
        # by its legacy id: onto the lib2 track, or no replace at all
        from core.imports.rematch_hints import carry_legacy_rematch_hints
        stats["rematch_hints_mapped"] = carry_legacy_rematch_hints(conn)
        # track artists, the server's paths and Deezer compilations the
        # import itself didn't carry
        from core.library2.legacy_columns import carry_legacy_columns
        stats["legacy_columns"] = sum(carry_legacy_columns(conn).values())
        # 3.6.1 download history keyed on legacy track ids, onto the catalogue
        from core.library2.source_info import carry_legacy_download_ids
        stats["download_ids_mapped"] = carry_legacy_download_ids(conn)
    except Exception as exc:  # noqa: BLE001 - each carry retries next start
        logger.warning("3.6.1 state not fully carried yet: %s", exc)
    return stats


_SHARED_FILES_MARKER = "_lib2_shared_files_folded"


def _fold_shared_files_once(database: Any, conn: Any) -> Dict[str, int]:
    """fold the 3.6.1 per-server twins once per finished import.

    the shared-path query walks every file path with a temp b-tree (about
    4.4 s on a big library) and ran on every start while the enrichment
    workers stood aside, finding nothing on a converged library. twins come
    from an import (which folds at its own end, repair_duplicate_artists),
    so this catch-up for installs imported before one-file-one-track runs
    once per finished import (a reimport gets a new finished_at). the
    maintenance repair-duplicates action still folds anything later.
    review 5 R5-E-6. does not commit."""
    state = get_state(database)
    if state.get("status") != "done":
        return {}
    # "|spellings": the fold now also pairs a file with its other path
    # spelling (H:\Music beside H:/Music), which the media-server scan wrote as
    # a second file or a twin track until Nov 13 2026. a library folded before
    # that runs it once more under this key.
    finished = f"{state.get('finished_at') or ''}|spellings"
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_SHARED_FILES_MARKER} "
                 "(import_finished_at TEXT PRIMARY KEY, "
                 "applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, folded INTEGER)")
    if conn.execute(f"SELECT 1 FROM {_SHARED_FILES_MARKER} WHERE import_finished_at=?",
                    (finished,)).fetchone():
        return {}
    from core.library2.dedup_repair import fold_shared_file_tracks
    stats = fold_shared_file_tracks(conn)
    conn.execute(f"INSERT OR REPLACE INTO {_SHARED_FILES_MARKER}(import_finished_at, folded) "
                 "VALUES(?, ?)", (finished, int(stats.get("shared_files_folded") or 0)
                                  + int(stats.get("file_rows_folded") or 0)))
    return stats


def _fold_server_twins_once(database: Any, conn: Any, *,
                            should_stop: Optional[Callable[[], bool]] = None) -> Dict[str, int]:
    """#1985: the same release listed by several media servers, folded once
    per finished import for installs that imported before the fold existed.
    commits artist by artist; a stopped run is not marked and picks up on the
    next start."""
    state = get_state(database)
    if state.get("status") != "done":
        return {}
    key = f"{state.get('finished_at') or ''}|server-twins"
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_SHARED_FILES_MARKER} "
                 "(import_finished_at TEXT PRIMARY KEY, "
                 "applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, folded INTEGER)")
    if conn.execute(f"SELECT 1 FROM {_SHARED_FILES_MARKER} WHERE import_finished_at=?",
                    (key,)).fetchone():
        return {}
    from core.library2.dedup_repair import fold_server_twins
    stats = fold_server_twins(conn, commit=conn.commit, should_stop=should_stop)
    if should_stop and should_stop():
        conn.commit()
        return stats
    conn.execute(f"INSERT OR REPLACE INTO {_SHARED_FILES_MARKER}(import_finished_at, folded) "
                 "VALUES(?, ?)", (key, int(stats.get("server_twins_folded") or 0)))
    conn.commit()
    if stats.get("server_twin_albums_folded"):
        # wishlist un-mirrors the album folds queued
        try:
            from core.library2.mirror_outbox import drain
            drain(database)
        except Exception as exc:  # noqa: BLE001
            logger.debug("post-fold outbox drain failed: %s", exc)
    return stats


def _fold_artist_twins_once(database: Any, conn: Any, *,
                            should_stop: Optional[Callable[[], bool]] = None) -> Dict[str, int]:
    """an artist two servers listed, kept as two rows because one lesser
    catalogue id disagreed: every release showed twice on the artist page,
    once owned and once as 0 of 14. merged once per finished import, then the
    releases the merge brought together fold like any other server twin."""
    state = get_state(database)
    if state.get("status") != "done":
        return {}
    # once per version of the name key (#2321 and after): rows the start
    # re-keyed may now share a key, so a library merged before runs it again
    from core.text.normalize import NAME_FOLD_VERSION
    key = f"{state.get('finished_at') or ''}|artist-twins|key-v{NAME_FOLD_VERSION}"
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_SHARED_FILES_MARKER} "
                 "(import_finished_at TEXT PRIMARY KEY, "
                 "applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, folded INTEGER)")
    if conn.execute(f"SELECT 1 FROM {_SHARED_FILES_MARKER} WHERE import_finished_at=?",
                    (key,)).fetchone():
        return {}
    from core.library2.dedup_repair import (
        _fold_albums_within_artist, fold_server_twins, merge_artist_twins)
    stats: Dict[str, int] = {"artists_merged": 0, "alias_linked": 0,
                             "albums_folded": 0, "album_review": 0}
    touched = merge_artist_twins(conn, stats)
    conn.commit()
    stats.update(fold_server_twins(conn, commit=conn.commit, should_stop=should_stop))
    if should_stop and should_stop():
        conn.commit()
        return stats
    cursor = conn.cursor()
    for artist_id in sorted(touched):
        _fold_albums_within_artist(conn, cursor, artist_id, stats)
        conn.commit()
    conn.execute(f"INSERT OR REPLACE INTO {_SHARED_FILES_MARKER}(import_finished_at, folded) "
                 "VALUES(?, ?)", (key, int(stats.get("artists_merged") or 0)))
    conn.commit()
    if stats.get("server_twin_albums_folded") or stats.get("albums_folded"):
        try:
            from core.library2.mirror_outbox import drain
            drain(database)
        except Exception as exc:  # noqa: BLE001
            logger.debug("post-merge outbox drain failed: %s", exc)
    return stats


def _split_same_named_releases(database: Any, conn: Any) -> Dict[str, int]:
    """#2110: albums of one name (weezer's three "weezer"s) merged into one row
    get their own rows back. every start, not once: the proof is read off the
    files' tag snapshots, which fill in and change as files are scanned, and
    the once-per-import marker this used to keep was spent on the first start
    whether or not the row could be proven yet (wolf's never split). one pass
    over the album/position index, then only the albums holding a position
    twice are read. commits."""
    if not is_settled(database):
        return {}
    from core.library2.release_split import split_same_named_releases
    stats = split_same_named_releases(conn)
    conn.commit()
    if stats.get("albums_made"):
        # wishlist un-mirrors of a provider listing a split album took over
        try:
            from core.library2.mirror_outbox import drain
            drain(database)
        except Exception as exc:  # noqa: BLE001
            logger.debug("post-split outbox drain failed: %s", exc)
    return {key: value for key, value in stats.items() if value}


def is_settled(database: Any) -> bool:
    """the upgrade import is over: it finished, or there never was a legacy
    library (an install that began on Library v2 stays ``waiting_for_source``
    for good). a healer of the native catalogue runs on both"""
    return get_state(database).get("status") in {"done", "waiting_for_source"}


def _rehome_track_lead_releases(database: Any, conn: Any, *, lookups: int = 0, changed_only: bool = False,
                                should_stop: Optional[Callable[[], bool]] = None,
                                ) -> Dict[str, int]:
    """releases filed under someone who only sings on them (#2142) or under
    their whole credit line (#2240) go back under their own artist
    (``release_artist_repair``). the start and the repair worker, between its
    jobs, call this.

    one full pass per version of the repair, then only the albums whose files
    or provider answers changed since the last pass, and those that were kept
    by a lock: a full pass reads every live file's snapshot, 45-60 s on an 11
    GB library (#2372's review). ``changed_only``: nothing at all when neither
    moved on. ``lookups``: how many of the albums that wait for their provider
    to ask about now (none at the start), and only those are read again: a
    72,000 album library has 4,400 of them. the moved
    files wait in the follow-up queue (#2229's), which the worker hands to
    Re-tag and Reorganize as a findings-only run when it is idle. a pass that
    ``should_stop`` cut short says ``stopped`` and leaves the marks where they
    were, so the next one reads the rest. commits."""
    if not is_settled(database):
        return {}
    from core.library2 import release_credit
    from core.library2.release_artist_repair import PASS_VERSION, rehome_track_lead_releases
    from core.library2.schema import _done_once, _mark_done
    from core.library2.various_artists_guard import queue_findings_followup
    cursor = conn.cursor()
    full = f"track_lead_releases_rehomed_v{PASS_VERSION}"
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_REHOME_HELD} (album_id INTEGER PRIMARY KEY)")
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_REHOME_TO_ASK}"
                 " (album_id INTEGER PRIMARY KEY, provider TEXT NOT NULL, due TEXT NOT NULL)")
    marks = {name: conn.execute(newest).fetchone()[0] for name, (newest, _since) in _REHOME_MARKS.items()}
    scope = None
    if _done_once(cursor, full):
        since = dict(conn.execute(
            "SELECT name, applied_at FROM lib2_upgrade_repairs WHERE name IN (?,?)", tuple(marks)).fetchall())
        held = {row[0] for row in conn.execute(f"SELECT album_id FROM {_REHOME_HELD}")}
        if changed_only and not held and all(since.get(n) == mark for n, mark in marks.items() if mark):
            if not lookups or not _rehome_to_ask(conn, 1):
                return {}
            scope = []
        elif since.get(_REHOME_SEEN):
            # >=: a file stored in the same second as the last pass's mark
            changed = {row[0] for name, (_newest, albums) in _REHOME_MARKS.items()
                       for row in conn.execute(albums, (since.get(name) or "",))}
            if len(changed | held) <= _REHOME_SCOPE_MAX:   # else one full pass
                scope = sorted(changed | held)
    totals: Dict[str, int] = {}
    track_ids: List[int] = []
    followed: List[int] = []

    def read(albums: Optional[List[int]]) -> bool:
        """one pass over these (None: all), False when it was cut short"""
        stats = rehome_track_lead_releases(
            conn, album_ids=albums, commit_each=True, should_stop=should_stop,
            on_moved=lambda moved: followed.append(queue_findings_followup(
                conn, moved, reason="release_back_under_album_artist")))
        track_ids.extend(stats.pop("track_ids", None) or [])
        kept, to_ask = stats.pop("held", None) or [], stats.pop("to_ask", None) or {}
        stats.pop("waiting", None)
        stopped = stats.pop("stopped", False)
        for key, value in stats.items():
            totals[key] = totals.get(key, 0) + value
        if stopped:
            totals["stopped"] = True
            return False
        _remember_rehome_again(conn, albums, kept, to_ask)
        conn.commit()
        return True

    # one transaction a release, its follow-up with it: 376 merges in one
    # held the write lock for over 20 minutes, and a restart undid them all
    conn.commit()
    read_all = scope == [] or read(scope)   # []: nothing changed, only the marks
    if read_all and lookups:
        asked = _rehome_to_ask(conn, lookups)
        if asked:
            release_credit.ensure(database, asked, limit=lookups, should_stop=should_stop)
            read(asked)
    if track_ids:
        totals["files_followed_up"] = sum(followed)
    if read_all:
        _mark_done(cursor, full)
        conn.executemany("INSERT OR REPLACE INTO lib2_upgrade_repairs(name, applied_at) VALUES(?, ?)",
                         [(name, mark) for name, mark in marks.items() if mark])
    conn.commit()
    if track_ids:
        logger.info("releases moved to their own artist: %s", totals)
        try:
            from core.library2.mirror_outbox import drain
            drain(database)
        except Exception as exc:  # noqa: BLE001
            logger.debug("post-rehome outbox drain failed: %s", exc)
    return {key: value for key, value in totals.items() if value}


#: lib2_upgrade_repairs rows whose applied_at holds the newest file change and
#: the newest provider answer the release repair has seen: (the newest now,
#: the albums changed since). the snapshot index is named: the plain scan
#: reads past every tracklist's payload
_REHOME_SEEN = "track_lead_releases_seen"
_REHOME_MARKS = {
    _REHOME_SEEN: (
        "SELECT MAX(updated_at) FROM lib2_track_files",
        "SELECT DISTINCT album_id FROM lib2_tracks WHERE id IN"
        " (SELECT track_id FROM lib2_track_files WHERE updated_at >= ?)"),
    "track_lead_releases_answered": (
        "SELECT MAX(fetched_at) FROM library_provider_snapshots"
        " INDEXED BY idx_provider_snapshots_fetched",
        "SELECT DISTINCT entity_id FROM library_provider_snapshots WHERE entity_type='album'"
        " AND id IN (SELECT id FROM library_provider_snapshots"
        "            INDEXED BY idx_provider_snapshots_fetched WHERE fetched_at >= ?)"),
}
#: more changed albums than this and the start runs one full pass instead
_REHOME_SCOPE_MAX = 10000


#: the albums to read again though nothing changed: a lock kept them
_REHOME_HELD = "lib2_release_rehome_held"
#: the albums whose provider is still to be asked, and when (``due`` '': now, a
#: time: it named nobody, which may have been an outage)
_REHOME_TO_ASK = "lib2_release_rehome_to_ask"


def read_releases_again(conn: Any, album_ids: Iterable[int]) -> None:
    """whose albums these are is asked once more, though neither their files
    nor their provider's answer changed: who the artists are did (#2974)"""
    albums = [(int(album),) for album in album_ids]
    if not albums:
        return
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_REHOME_HELD} (album_id INTEGER PRIMARY KEY)")
    conn.executemany(f"INSERT OR IGNORE INTO {_REHOME_HELD}(album_id) VALUES(?)", albums)


def _remember_rehome_again(conn: Any, scope: Any, held: Iterable[int], to_ask: Dict[int, tuple]) -> None:
    """what this pass's scope (None: all) left open, in place of what was
    remembered of the albums it read"""
    for table, rows in ((_REHOME_HELD, [(int(a),) for a in held]),
                        (_REHOME_TO_ASK, [(int(a), *when) for a, when in to_ask.items()])):
        if scope is None:
            conn.execute(f"DELETE FROM {table}")
        else:
            conn.executemany(f"DELETE FROM {table} WHERE album_id=?", [(int(a),) for a in scope])
        for row in rows:
            conn.execute(f"INSERT OR REPLACE INTO {table} VALUES({','.join('?' for _ in row)})", row)


def _rehome_to_ask(conn: Any, limit: int) -> List[int]:
    """the next albums to ask a provider about, none of one that takes no
    calls: a service that is down for hours must not hold up the others"""
    from core.library2.release_credit import refuses
    providers = [row[0] for row in conn.execute(f"SELECT DISTINCT provider FROM {_REHOME_TO_ASK}")
                 if not refuses(row[0])]
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    return [row[0] for row in conn.execute(
        f"SELECT album_id FROM {_REHOME_TO_ASK} WHERE due<=?"
        " AND provider IN (SELECT value FROM json_each(?)) ORDER BY due, album_id LIMIT ?",
        (now, json.dumps(providers), int(limit)))]


def run_deferred_backfills(database: Any, *,
                           should_stop: Optional[Callable[[], bool]] = None,
                           batch_size: int = 500) -> Dict[str, Any]:
    """Run the whole-library convergence passes off the startup path.

    iss32-M03: these are the five passes ``ensure_library_v2_schema`` used to
    do inline, inside ``_initialize_database``'s single transaction. Here they
    get their own connection, commit per batch, checkpoint the WAL as they go
    and log their position — none of which is possible from inside a schema
    step whose caller owns the transaction.

    Cheap and silent on a converged install: every pass is scoped by "not
    converged yet", so the whole function is a handful of indexed seeks that
    find nothing.
    """
    from core.library2.migration_gate import migration_activity
    from core.library2.schema import run_library_v2_backfills
    from core.library2.wal import CHECKPOINT_PASSIVE, PeriodicCheckpointer

    ticker = _ProgressTicker("Library convergence").start()
    conn = database._get_connection()
    # iss32-M02: on an interrupted migration these passes write as much as the
    # import itself, so the enrichment workers have to stand aside for them
    # too — and they hold no claim the persisted signal could see.
    try:
        with migration_activity():
            # PASSIVE, like the closing checkpoint below: this runs on every
            # start, beside readers. the pacer's TRUNCATE default waited on
            # every reader each 20th commit, and a 21st pass (the record label
            # repair) was enough to reach it on an empty library
            checkpointer = PeriodicCheckpointer(conn, mode=CHECKPOINT_PASSIVE)
            stats = run_library_v2_backfills(
                conn, commit=True, batch_size=batch_size,
                progress=ticker.update,
                on_batch=checkpointer.batch_committed,
                should_stop=should_stop,
            )
            # Installs migrated before one-file-one-track also converge here.
            stats["shared_files"] = _fold_shared_files_once(database, conn)
            conn.commit()
            stats["server_twins"] = _fold_server_twins_once(
                database, conn, should_stop=should_stop)
            stats["artist_twins"] = _fold_artist_twins_once(
                database, conn, should_stop=should_stop)
            try:
                stats["same_named_releases"] = _split_same_named_releases(database, conn)
            except sqlite3.Error as exc:
                logger.warning("same-named releases not split yet: %s", exc)
            try:
                stats["track_lead_releases"] = _rehome_track_lead_releases(
                    database, conn, should_stop=should_stop)
            except sqlite3.Error as exc:
                logger.warning("releases filed under a track's lead not moved yet: %s", exc)
            # guests an older twin merge dropped from the kept album, once
            # (review 5 W2-WE-1)
            try:
                from core.library2.catalogue_duplicates import restore_merged_album_credits
                stats["merged_credits_restored"] = restore_merged_album_credits(conn)
            except sqlite3.Error as exc:
                logger.warning("merged album credits not restored yet: %s", exc)
            conn.commit()
            # wishlist albums matched by title alone go back in the musicbrainz
            # worker's queue once (#2225); here, not on boot, which runs no
            # match-status update (test_a_boot_runs_no_match_status_backfill)
            recheck = getattr(database, "_recheck_wishlist_release_groups", None)
            if recheck is not None:
                recheck(conn.cursor())
                conn.commit()
            # 3.6.1 logged a scan import on every refresh; once, in batches
            from core.maintenance.library_history_dedupe import dedupe_scan_import_history
            stats["history_repeats_removed"] = dedupe_scan_import_history(
                database, should_stop=should_stop)["removed"]
            # the one-time 3.6.1 carries, once the import has filled lib2
            # (they run before the import loop too: on a first upgrade that
            # is an empty catalogue they must not use up their marker on)
            if get_state(database).get("status") == "done":
                stats.update(_carry_upgrade_state(conn))
            # the Songs tab's artist/album/year/recent sorts walk these
            # (a pass over every track the first time, then nothing)
            from core.library2.queries import ensure_album_sort_indexes, ensure_song_sort_indexes
            stats["song_sort_indexes"] = ensure_song_sort_indexes(conn)
            # and the album grid's sorts (a pass over every release, once)
            stats["album_sort_indexes"] = ensure_album_sort_indexes(conn)
    finally:
        ticker.stop()
        conn.close()
    # once the upgrade import is done: each release a 3.6.1 install listed
    # once per media server becomes one release (proven pairs only)
    from core.library2.catalogue_duplicates import merge_import_twins
    stats["import_twins"] = merge_import_twins(database)["merged"]
    stats["scan_findings_closed"] = _settle_scan_findings_once(database, should_stop)
    if any(stats.values()):
        logger.info("Library convergence complete: %s", stats)
    # PASSIVE: this runs on every start. a TRUNCATE takes the write lock and
    # then waits for every reader to finish, and on a busy server that held up
    # every writer, and through the connection pool every request, for half
    # a minute after each start (a search sat on "Searching Deezer..." behind
    # it). PASSIVE folds what it can without waiting; sqlite's own automatic
    # checkpoints keep the WAL in hand from there
    from core.library2.wal import CHECKPOINT_PASSIVE
    _checkpoint_wal(database, CHECKPOINT_PASSIVE)
    return stats


def _settle_scan_findings_once(database: Any, should_stop: Any = None) -> int:
    """close the tag-scan findings that are no longer issues, once (the
    one-disc "total_discs: missing" pile). a stopped pass runs again next
    start, it only marks itself done when it reached the end"""
    from core.library2.schema import _done_once, _mark_done
    # once per answer to "which differences are faults": the pass that closed
    # the one-disc totals ran as v1; turning genre or year differences off (the
    # default since Nov 2026) or back on changes what is still a finding
    try:
        from core.library2.validation import quiet_differences
        from core.metadata.common import get_config_manager
        quiet = "".join(sorted(field[0] for field in quiet_differences(get_config_manager())))
        name = f"retag_scan_findings_settled_v2_{quiet or 'none'}"
        with closing(database._get_connection()) as conn:
            if _done_once(conn.cursor(), name):
                return 0
        from core.library2.validation import settle_scan_findings
        stats = settle_scan_findings(database, should_stop=should_stop)
        if not (should_stop and should_stop()):
            with closing(database._get_connection()) as conn:
                _mark_done(conn.cursor(), name)
                conn.commit()
        if stats["closed"] or stats["updated"]:
            logger.info("tag-scan findings re-checked: %s", stats)
        return stats["closed"]
    except Exception as exc:  # noqa: BLE001 - tidying findings never fails a start
        logger.warning("tag-scan findings not re-checked: %s", exc)
        return 0


def should_stop_autostart(result: Dict[str, Any]) -> bool:
    """Whether the periodic autostart caller may retire for good.

    A fresh installation with no legacy rows is already converged: media-server
    scans no longer create catalogue ownership after the Library-v2 cutover.
    """
    if result.get("skipped") in {"already_done", "empty_source"}:
        return True
    return result.get("success") is True


def run_bootstrap_if_needed(database: Any, config_get, *,
                            profile_id: int = ADMIN_PROFILE_ID,
                            post_import: Optional[Callable[[Any], Any]] = None,
                            stale_after_seconds: int = STALE_AFTER_SECONDS,
                            keepalive_interval_seconds: float = KEEPALIVE_INTERVAL_SECONDS,
                            ) -> Dict[str, Any]:
    """Run the legacy → v2 import exactly once, only if it's actually needed.

    Always returns a dict: either ``{"skipped": reason}`` (``"already_done"``,
    ``"already_running"``) or the outcome of an actual
    run (``{"success": True, "stats": {...}}`` / ``{"success": False,
    "error": str}``). Safe to call repeatedly from a periodic autostart
    loop — cheap no-ops once the import has completed.

    ``post_import`` receives the same progress callback and runs the work that
    finishes a migration but is not catalogue rows (tracklist/tag/artwork
    precache). It runs while the claim is still held, so a restart cannot
    interleave a second migration with it, and a failure inside it never fails
    the migration: the rows are committed and the caches fill in later anyway.
    """
    from core.library2.feature import library_v2_enabled

    # iss29-A07 assumed this was a dead call because the return value is
    # discarded. It is not: `library_v2_enabled` emits the one-time
    # "features.library_v2=false is deprecated and ignored" warning, and this is
    # the only place on the automatic path that reaches it — the flag cannot
    # disable the migration any more, so the RESULT is genuinely irrelevant
    # while the warning is not. Called for the side effect, deliberately.
    library_v2_enabled(config_get=config_get)

    state = get_state(database)
    if state.get("status") == "done":
        # an older build's empty stubs would change the watermark and look
        # like a new, empty library to import
        from core.library2.source_snapshot import drop_empty_shadow_tables
        with closing(database._get_connection()) as conn:
            drop_empty_shadow_tables(conn)
    current_watermark = source_watermark(database)
    if state.get("status") in {"done", "waiting_for_source"}:
        # an empty catalogue with wishes behind it still has something to
        # import (F07): earlier builds parked exactly that as waiting
        if same_source(state.get("source_watermark"), current_watermark) and not (
                state.get("status") == "waiting_for_source"
                and legacy_user_state_waiting(database)):
            reason = "already_done" if state.get("status") == "done" else "empty_source"
            if reason == "already_done":
                # an install upgraded before the legacy tables were renamed
                from core.library2.source_snapshot import retire_legacy_tables
                with closing(database._get_connection()) as conn:
                    retire_legacy_tables(conn)
            return {"skipped": reason}

    resume = resume_point_for(state, current_watermark)
    owner_token = try_claim(database, stale_after_seconds=stale_after_seconds,
                            watermark=current_watermark)
    if not owner_token:
        return {"skipped": "already_running"}

    # Nothing to migrate. Since the compatibility tables stopped being created,
    # a fresh install reports zero source rows because the tables are ABSENT,
    # not because they are empty — and the importer's projection would fail on
    # a table that has none of its required columns. ``waiting_for_source`` is
    # the state written for exactly this: the skip above honours it while the
    # watermark is unchanged, and an upgrade whose legacy rows do exist changes
    # the watermark and runs normally. A resume checkpoint always wins: a run
    # interrupted mid-walk must finish, whatever the source counts today.
    if (not resume and not source_row_count(current_watermark)
            and not legacy_user_state_waiting(database)):
        mark_waiting_for_source(database, owner_token, watermark=current_watermark)
        logger.info("Library bootstrap: no legacy catalogue to import")
        return {"skipped": "empty_source"}

    if resume:
        logger.info("Library bootstrap import resuming at %s row %s",
                    resume.stage, resume.rowid)
    else:
        logger.info("Library bootstrap import starting")
    last_beat = {"t": 0.0}
    # iss32-M01: the log ticker sees EVERY progress call, including the ones
    # the heartbeat throttle below drops — throttling exists to spare the
    # database a write, not to keep the operator in the dark.
    ticker = _ProgressTicker("Library bootstrap import").start()

    def _progress(stage, current, total, *, connection=None, rowid=None, run_id=None):
        ticker.update(stage, current, total)
        now = time.monotonic()
        # iss29-A02: a beat carrying a rowid is the ONLY kind `heartbeat`
        # persists as a resume checkpoint, and those are exactly the stage
        # openings and the finalize transition — a handful per run, not a
        # stream. Throttling them meant that on any library whose walks finish
        # inside the 5 s window only the first checkpoint was ever written, so a
        # fully successful run ended with `resume_stage='tracks', rowid=0`
        # instead of the finalize marker. That is the value that turns
        # iss29-A01 from wasted work into an empty migrated library.
        writes_checkpoint = rowid is not None and bool(run_id)
        if (not writes_checkpoint and current != total
                and now - last_beat["t"] < _HEARTBEAT_THROTTLE_SECONDS):
            return
        last_beat["t"] = now
        heartbeat(
            database, owner_token, stage=stage, current=current, total=total,
            connection=connection, rowid=rowid, run_id=run_id,
        )

    _progress.lib2_connection_aware = True
    _progress.lib2_resume_aware = True

    # iss29-A08: hold the lease for as long as this run is alive, independent of
    # how often the stage it is in reports progress. Stopped before `mark_done`
    # so no beat can land after the run has settled.
    keepalive = _ClaimKeepalive(database, owner_token,
                                keepalive_interval_seconds).start()
    try:
        try:
            stats = _import_legacy_library(database, profile_id=profile_id,
                                           progress=_progress, resume=resume)
        except Exception as exc:  # noqa: BLE001
            logger.error("Library bootstrap import failed: %s", exc, exc_info=True)
            mark_failed(database, owner_token, str(exc))
            return {"success": False, "error": str(exc)}

        if source_row_count(current_watermark):
            # the import is committed: a failing repair must not leave the
            # claim "running" (workers paused, autostart refused) until the
            # stale window, then fail the same way on every reclaim. it also
            # runs from the maintenance import. review 5 W2-WE-3
            try:
                from core.maintenance.dedupe_source_ids import repair_imported_state
                repair_imported_state(database)
            except Exception as exc:  # noqa: BLE001
                logger.error("Library post-import repair failed: %s", exc, exc_info=True)

        if post_import is not None:
            try:
                post_import(_progress)
            except Exception as exc:  # noqa: BLE001
                from core.library2.post_import import ArtistPreparationError
                if isinstance(exc, ArtistPreparationError):
                    mark_failed(database, owner_token, str(exc))
                    return {"success": False, "error": str(exc)}
                logger.warning("Library post-import precache failed: %s", exc)
    finally:
        keepalive.stop()
        ticker.stop()
        # iss32-M04: the import committed in batches all the way through, so
        # by here the WAL holds everything it wrote and nothing is folded back
        # until some later checkpoint happens to run. Truncating it now is the
        # difference between the next start reading a 135 MB WAL and a fresh
        # one. Best-effort by contract; a reader holding the WAL just defers it.
        _checkpoint_wal(database)

    # iss29-A04: stamp the watermark the walks actually saw, not the one the
    # source had when this exclusive upgrade began.  Keeping the pre-run
    # snapshot also makes a resume deterministic if an older process wrote one
    # last legacy row immediately before the upgrade barrier took effect.
    if not mark_done(database, owner_token, watermark=current_watermark):
        return {"success": False, "error": "Bootstrap lease was lost before completion"}
    logger.info("Library bootstrap import completed: %s", stats)
    # straight after the import: the 3.6.1 carries first (they find rows by
    # legacy id, and the twin merge deletes the duplicate rows holding some)
    carry_conn = database._get_connection()
    try:
        carried = _carry_upgrade_state(carry_conn)
        if any(carried.values()):
            logger.info("3.6.1 state carried after the import: %s", carried)
    finally:
        carry_conn.close()
    from core.library2.catalogue_duplicates import merge_import_twins
    merge_import_twins(database)
    return {"success": True, "stats": stats}


__all__ = [
    "ClaimKeepalive",
    "KEEPALIVE_INTERVAL_SECONDS",
    "PROGRESS_LOG_INTERVAL_SECONDS",
    "bootstrap_is_active",
    "ensure_bootstrap_schema",
    "get_state",
    "reclaim_abandoned_claim",
    "run_deferred_backfills",
    "resume_point_for",
    "should_stop_autostart",
    "try_claim",
    "heartbeat",
    "touch_claim",
    "mark_done",
    "mark_failed",
    "mark_waiting_for_source",
    "run_bootstrap_if_needed",
    "source_watermark",
    "source_row_count",
    "STALE_AFTER_SECONDS",
]
