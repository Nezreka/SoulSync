"""Audiobook database — wishlist, download history and owned titles.

Its OWN SQLite file, not a set of tables inside music_library.db.

That is the whole point. The music database is 9GB of irreplaceable library and
enrichment data on Boulder's install, and every schema change to it is a change
to something the entire music side depends on. The video subsystem already
solved this by living in database/video_library.db, and audiobooks follow the
same rule: a new file, a new connection, nothing shared. A bug in here cannot
corrupt, lock, or migrate anything the music side reads.

Catalogue entries use ASINs. Unidentified library files use local: keys,
which are excluded from catalogue ownership checks.

Schema changes ride _COLUMN_MIGRATIONS rather than being edited into the CREATE
TABLE statements, because an existing install has already run the CREATE and
will never run it again — a column added only to the CREATE arrives for fresh
installs and silently never appears for anyone who has been running the app.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import weakref
import time
import unicodedata
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("audiobook_database")

DEFAULT_DB_PATH = os.path.join("database", "audiobooks.db")


def resolve_db_path(db_path: Optional[str] = None) -> str:
    """The file to open: an explicit path, else AUDIOBOOK_DATABASE_PATH.

    Same rule as video_library.db: unset, it sits beside the music database
    (core/data_dir.py). It used to default to database/ under the working
    folder: inside the image in Docker, the app folder on a native install,
    and an update or recreate wiped the wishlist, history and watchlist.
    """
    if db_path is None or db_path == DEFAULT_DB_PATH:
        from core.data_dir import audiobook_db_path
        return audiobook_db_path()
    return db_path

# Wishlist row states.
STATUS_WANTED = "wanted"        # waiting for the next search pass
STATUS_SEARCHING = "searching"  # a search is running right now
STATUS_GRABBED = "grabbed"      # handed to a download client, not yet imported
STATUS_DONE = "done"            # imported into the library
STATUS_FAILED = "failed"        # last attempt failed; retried on a later pass

STATUS_CANCELLED = "cancelled"  # explicitly stopped; never automatically retried



def remove_owned_from_wishlist() -> bool:
    """Whether a book that reaches the library leaves the wishlist entirely.

    Off by default: the row stays, marked done ("In library"). On, it is
    deleted the way the music wishlist drops a track once it is owned.
    """
    try:
        from core.settings import config_manager
        return bool(config_manager.get("audiobooks.remove_owned_from_wishlist", False))
    except Exception:                                       # noqa: BLE001
        return False


_STATUSES = (STATUS_WANTED, STATUS_SEARCHING, STATUS_GRABBED, STATUS_DONE, STATUS_FAILED, STATUS_CANCELLED)

# A library book that never matched a catalogue edition still owns a wishlisted
# one when its folder names the same series and number. Audio plays routed from
# the music side arrive exactly like that: tagged "Folge 6: ...", no narrator,
# so the conservative matcher never confirms them, and the wishlist went on
# hunting episodes that were already on disk. The runtime floor keeps a
# leftover theme song or a half-finished copy from counting as the episode.
SERIES_OWNERSHIP_MIN_RUNTIME = 0.9


def _series_key(title: Any) -> str:
    text = unicodedata.normalize("NFKD", str(title or "")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", text))


def _sequence_key(sequence: Any) -> str:
    """"06", "6" and "6.0" are the same episode; "4.5" is not "4"."""
    text = str(sequence or "").strip()
    try:
        number = float(text.replace(",", "."))
    except ValueError:
        return text.casefold()
    return f"{number:g}"

# Whether a wishlisted book must be downloaded in the narrator's reading it was
# wished for. On Audible the narrator is baked into the ASIN, so picking a book
# already picks a reading; this only says how strictly to hold the download to
# it. Never a list — a book is always exactly one narrator.
NARRATOR_EXACT = "exact"
NARRATOR_ANY = "any"
_NARRATOR_MODES = (NARRATOR_EXACT, NARRATOR_ANY)

# (table, column, DDL type/default). Applied on every open, in order. A column
# added only to CREATE TABLE arrives for fresh installs and silently never
# appears for anyone already running.
_COLUMN_MIGRATIONS = (
    ("audiobook_downloads", "imported_path", "TEXT DEFAULT ''"),
    # the download client instance a grab went to ('' = the default client),
    # from the audiobooks library routing (#2336)
    ("audiobook_downloads", "client_instance", "TEXT DEFAULT ''"),
    ("audiobook_library", "catalog_asin", "TEXT DEFAULT ''"),
    ("audiobook_library", "match_status", "TEXT DEFAULT 'unmatched'"),
    ("audiobook_library", "match_score", "REAL DEFAULT 0"),
    ("audiobook_library", "match_candidates", "TEXT DEFAULT '[]'"),
    ("audiobook_library", "match_evidence", "TEXT DEFAULT '[]'"),
    ("audiobook_library", "catalog_book", "TEXT DEFAULT '{}'"),
    ("audiobook_library", "match_checked_at", "REAL DEFAULT 0"),
    ("audiobook_library", "match_revision", "INTEGER DEFAULT 0"),
    ("audiobook_library", "origin", "TEXT DEFAULT 'unknown'"),
    ("audiobook_library", "download_id", "TEXT DEFAULT ''"),
    ("audiobook_library", "file_paths", "TEXT DEFAULT '[]'"),
    ("audiobook_library", "file_scope", "TEXT DEFAULT 'folder'"),
    ("audiobook_library", "fingerprint", "TEXT DEFAULT ''"),
    ("audiobook_library", "metadata_json", "TEXT DEFAULT '{}'"),
    ("audiobook_library", "grouping", "TEXT DEFAULT ''"),

    ("audiobook_library", "cover_url", "TEXT DEFAULT ''"),
    ("audiobook_library", "source", "TEXT DEFAULT 'download'"),
    ("audiobook_library", "scan_signature", "TEXT DEFAULT ''"),
    ("audiobook_wishlist", "narrator_mode", f"TEXT DEFAULT '{NARRATOR_EXACT}'"),
    # When the row last CHANGED STATE, which is not when it was last attempted:
    # last_attempt_at only moves when count_attempt is passed, and a user action
    # deliberately does not count as an attempt. Freeing a row stuck on
    # "grabbed" needs to know how long it has been grabbed, so it needs this.
    ("audiobook_wishlist", "status_changed_at", "REAL DEFAULT 0"),
    # Why a download is staged rather than imported, in the user's words.
    ("audiobook_downloads", "completeness", "TEXT DEFAULT ''"),
    # The whole book as the catalogue described it AT GRAB TIME. Importing needs
    # the series, the narrator and the runtime — to shelve the book, and to know
    # how long it should be — and re-fetching them hours later means the import
    # depends on Audible being reachable and unchanged. It often is not: the
    # storefront sheds load, and a title can be pulled outright.
    ("audiobook_downloads", "book_json", "TEXT DEFAULT ''"),
    # Per-author settings, mirroring the podcast card's own two: whether a new
    # release is queued for download or only recorded, and which narrator rule
    # to queue it under. The narrator choice has to live here because an
    # auto-wishlisted book is never seen by anyone before it is queued — there
    # is no modal to ask, so the answer is given once when the author is
    # followed.
    # The release's own id, so a download that fails can block exactly the
    # posting it came from rather than anything sharing its name.
    ("audiobook_downloads", "release_guid", "TEXT DEFAULT ''"),
    ("audiobook_watchlist", "auto_wishlist", "INTEGER NOT NULL DEFAULT 1"),
    ("audiobook_watchlist", "narrator_mode", f"TEXT DEFAULT '{NARRATOR_EXACT}'"),
    # A followed SERIES is found by its Audible series ASIN where we have one: the
    # name alone cannot tell two series that share a title apart. Empty for
    # authors and narrators, and for a series followed without an ASIN.
    ("audiobook_watchlist", "series_asin", "TEXT DEFAULT ''"),
)


def _now() -> float:
    return time.time()


def _json_dump(value: Any) -> str:
    try:
        return json.dumps(value or [])
    except (TypeError, ValueError):
        return "[]"


def _json_dump_book(book: Any) -> str:
    """Serialise the captured catalogue payload, or "" if it will not go.

    The release is already downloading by the time this runs, so failing to
    store the context must never fail the grab — the import falls back to a live
    lookup, which is what it did before this was captured at all.
    """
    if not book:
        return ""
    try:
        return json.dumps(book)
    except (TypeError, ValueError) as exc:
        logger.warning("Could not store the book context for a download: %s", exc)
        return ""


def _json_load(raw: Any) -> List[Any]:
    if not raw:
        return []
    try:
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, list) else []
    except (TypeError, ValueError):
        return []


def _alone(name: str) -> Callable[..., Any]:
    """sqlite3.Cursor's method, while nobody closes its connection"""
    method = getattr(sqlite3.Cursor, name)

    def step(self, *args: Any) -> Any:
        with self.connection.using:
            return method(self, *args)
    return step


class _Cursor(sqlite3.Cursor):
    execute, executemany, executescript = map(_alone, ("execute", "executemany", "executescript"))
    fetchone, fetchmany, fetchall = map(_alone, ("fetchone", "fetchmany", "fetchall"))
    __next__, close = map(_alone, ("__next__", "close"))


class _Connection(sqlite3.Connection):
    """One thread's connection, that another may close (a restore does).

    Never while a statement runs on it: python goes on with the closed one and
    crashes, and the whole server with it. ``using`` is held for every step."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.using = threading.RLock()
        self._cursors: "weakref.WeakSet[_Cursor]" = weakref.WeakSet()

    def cursor(self, factory: Any = _Cursor) -> sqlite3.Cursor:
        with self.using:
            cursor = super().cursor(factory)
            self._cursors.add(cursor)
        return cursor

    def execute(self, *args: Any) -> sqlite3.Cursor:
        return self.cursor().execute(*args)

    def executemany(self, *args: Any) -> sqlite3.Cursor:
        return self.cursor().executemany(*args)

    def executescript(self, *args: Any) -> sqlite3.Cursor:
        return self.cursor().executescript(*args)

    def commit(self) -> None:
        with self.using:
            super().commit()

    def rollback(self) -> None:
        with self.using:
            super().rollback()

    def __exit__(self, *exc: Any) -> Any:
        with self.using:
            return super().__exit__(*exc)

    def close(self) -> None:
        with self.using:
            # one read half way would keep the file open
            for cursor in list(self._cursors):
                cursor.close()
            super().close()


class AudiobookDatabase:
    """Thin SQLite wrapper for the audiobook subsystem.

    One connection per thread. sqlite3 objects cannot be shared across threads,
    and this is read from request handlers and written from a background search
    worker, so a thread-local is the simplest correct answer.
    """

    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        self.db_path = resolve_db_path(db_path)
        if db_path is None or db_path == DEFAULT_DB_PATH:
            from core.data_dir import refuse_fresh_db
            refuse_fresh_db("audiobooks", self.db_path)
        self._local = threading.local()
        # every thread's connection, so a restore can close them all (#2783
        # review L2); a thread whose connection was closed opens a new one
        self._conns_lock = threading.Lock()
        self._conns: list = []
        self._gen = 0
        self._init_lock = threading.Lock()
        self._initialized = False
        self._ensure_schema()

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is not None and getattr(self._local, "gen", -1) != self._gen:
            conn = None   # close_all() closed it
        if conn is None:
            directory = os.path.dirname(self.db_path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with _open_lock:   # not while the file is exchanged (file_away)
                conn = self._open()
            self._local.conn = conn
        return conn

    def _open(self) -> sqlite3.Connection:
        # still one per thread; not tied to it so close_all() can close it
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False, factory=_Connection)
        conn.row_factory = sqlite3.Row
        # WAL so a long search pass writing rows never blocks the page
        # reading them. Same reason the rest of the app uses it.
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error as exc:
            logger.debug("Could not set pragmas on the audiobook db: %s", exc)
        with self._conns_lock:
            # a thread that's gone took its connection's only use along:
            # close it now (the thread-local used to let it be collected)
            keep = []
            for ref, c in self._conns:
                t = ref()
                if t is not None and t.is_alive():
                    keep.append((ref, c))
                else:
                    try:
                        c.close()
                    except Exception:  # noqa: BLE001 - it was never going to be used again
                        logger.debug("audiobook db: a dead thread's connection didn't close",
                                     exc_info=True)
            keep.append((weakref.ref(threading.current_thread()), conn))
            self._conns = keep
            self._local.gen = self._gen
        return conn

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            with self._conns_lock:
                self._conns = [(r, c) for r, c in self._conns if c is not conn]
            try:
                conn.close()
            finally:
                self._local.conn = None

    def close_all(self) -> None:
        """close every thread's connection, not only this one's: a restore
        swaps the file, and a handle left open elsewhere would keep writing
        to the one set aside (linux) or refuse the swap (windows)."""
        with self._conns_lock:
            conns, self._conns = self._conns, []
            self._gen += 1
        for _ref, conn in conns:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 - closing what's left is best effort
                logger.debug("audiobook db: a connection didn't close", exc_info=True)
        self._local.conn = None

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def _ensure_schema(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            conn = self._connect()
            cursor = conn.cursor()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS audiobook_wishlist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    asin TEXT NOT NULL,
                    profile_id INTEGER NOT NULL DEFAULT 1,
                    title TEXT NOT NULL,
                    subtitle TEXT DEFAULT '',
                    authors TEXT DEFAULT '[]',
                    narrators TEXT DEFAULT '[]',
                    series_title TEXT DEFAULT '',
                    series_sequence TEXT DEFAULT '',
                    cover_url TEXT DEFAULT '',
                    runtime_minutes INTEGER DEFAULT 0,
                    release_date TEXT DEFAULT '',
                    language TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'wanted',
                    narrator_mode TEXT DEFAULT 'exact',
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    last_attempt_at REAL DEFAULT 0,
                    last_error TEXT DEFAULT '',
                    added_at REAL NOT NULL,
                    UNIQUE (asin, profile_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_ab_wishlist_status "
                "ON audiobook_wishlist (profile_id, status, last_attempt_at)"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS audiobook_downloads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    download_id TEXT NOT NULL UNIQUE,
                    asin TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT DEFAULT '',
                    source TEXT NOT NULL,
                    release_title TEXT DEFAULT '',
                    indexer TEXT DEFAULT '',
                    client_id TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'queued',
                    progress REAL NOT NULL DEFAULT 0,
                    bytes_done INTEGER NOT NULL DEFAULT 0,
                    bytes_total INTEGER NOT NULL DEFAULT 0,
                    save_path TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    completed_at REAL DEFAULT 0
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_ab_downloads_status "
                "ON audiobook_downloads (status, created_at)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_ab_downloads_asin "
                "ON audiobook_downloads (asin)"
            )

            # Followed authors. Keyed on the NAME, not an ASIN: Audible hands out
            # an author ASIN but accepts it as a search filter and then ignores
            # it, so the name is the only key that actually finds their books.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS audiobook_watchlist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    profile_id INTEGER NOT NULL DEFAULT 1,
                    role TEXT NOT NULL DEFAULT 'author',
                    cover_url TEXT DEFAULT '',
                    -- Only books published AFTER this get wishlisted. Following
                    -- an author must not dump their whole back catalogue into
                    -- the wishlist; the point is their next release.
                    since_date TEXT DEFAULT '',
                    last_scanned_at REAL DEFAULT 0,
                    found_total INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT DEFAULT '',
                    added_at REAL NOT NULL,
                    UNIQUE (name, role, profile_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_ab_watchlist_scan "
                "ON audiobook_watchlist (profile_id, last_scanned_at)"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS audiobook_library (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    asin TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    author TEXT DEFAULT '',
                    narrator TEXT DEFAULT '',
                    series_title TEXT DEFAULT '',
                    series_sequence TEXT DEFAULT '',
                    path TEXT NOT NULL,
                    file_count INTEGER DEFAULT 0,
                    size_bytes INTEGER DEFAULT 0,
                    audio_format TEXT DEFAULT '',
                    runtime_minutes INTEGER DEFAULT 0,
                    imported_at REAL NOT NULL
                )
            """)

            # Releases never to grab again. The key is the release's guid
            # where it has one, which is stable per indexer, and falls back to
            # indexer+title — enough to recognise the same posting without
            # blocking a different upload that happens to share a name.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS audiobook_blocklist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT NOT NULL UNIQUE,
                    profile_id INTEGER NOT NULL DEFAULT 1,
                    asin TEXT DEFAULT '',
                    book_title TEXT DEFAULT '',
                    release_title TEXT DEFAULT '',
                    indexer TEXT DEFAULT '',
                    protocol TEXT DEFAULT '',
                    reason TEXT DEFAULT '',
                    blocked_at REAL NOT NULL
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_ab_blocklist_asin "
                "ON audiobook_blocklist (asin)"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS audiobook_library_scan_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    payload TEXT NOT NULL
                )
            """)
            cursor.execute("""CREATE TABLE IF NOT EXISTS audiobook_library_file_cache (
                path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime INTEGER NOT NULL,
                payload TEXT NOT NULL)""")
            self._apply_column_migrations(cursor)
            self._apply_data_migrations(cursor)
            conn.commit()
            self._initialized = True

    def _apply_column_migrations(self, cursor: sqlite3.Cursor) -> None:
        """Add any column an existing install is missing.

        A column added only to CREATE TABLE arrives for fresh installs and never
        for anyone already running, because CREATE TABLE IF NOT EXISTS is a
        no-op the second time.
        """
        for table, column, ddl in _COLUMN_MIGRATIONS:
            try:
                existing = {row["name"] for row in cursor.execute(f"PRAGMA table_info({table})")}
                if column not in existing:
                    cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                    if table == "audiobook_library" and column == "catalog_asin":
                        cursor.execute("UPDATE audiobook_library SET catalog_asin = asin WHERE asin NOT LIKE 'local:%'")
                    if table == "audiobook_library" and column == "match_status":
                        cursor.execute("UPDATE audiobook_library SET match_status = 'identifier' WHERE catalog_asin != ''")
                    if table == "audiobook_library" and column == "origin" and "source" in {
                        r["name"] for r in cursor.execute("PRAGMA table_info(audiobook_library)")
                    }:
                        cursor.execute("UPDATE audiobook_library SET origin = 'disk' WHERE source = 'scan'")
                    logger.info("Added %s.%s to the audiobook database", table, column)
            except sqlite3.Error as exc:
                logger.warning("Audiobook column migration %s.%s failed: %s", table, column, exc)

    def _apply_data_migrations(self, cursor: sqlite3.Cursor) -> None:
        """One-time fixes to stored values, counted on PRAGMA user_version.

        1: Apple results used to carry the storefront country ("USA", "GBR")
           as their language. Audible never writes an uppercase three-letter
           value, so a wishlist language that is one is a country; a library
           book's stored catalogue match is cleared only when it came from
           Apple. Both become "" (no language), which is what Apple reports.
        """
        try:
            version = int(cursor.execute("PRAGMA user_version").fetchone()[0] or 0)
        except sqlite3.Error:
            return
        if version >= 1:
            return
        try:
            cursor.execute(
                "UPDATE audiobook_wishlist SET language = '' "
                "WHERE language GLOB '[A-Z][A-Z][A-Z]'"
            )
            # every json call sits behind json_valid in one CASE: SQLite may
            # evaluate an AND in any order, and json_extract on a malformed
            # value raises rather than returning null
            cursor.execute(
                "UPDATE audiobook_library "
                "SET catalog_book = json_set(catalog_book, '$.language', '') "
                "WHERE catalog_book LIKE '%apple%' AND CASE WHEN json_valid(catalog_book) "
                "THEN json_extract(catalog_book, '$.source') = 'apple' "
                "AND COALESCE(json_extract(catalog_book, '$.language'), '') != '' "
                "ELSE 0 END"
            )
            cursor.execute("PRAGMA user_version = 1")
        except sqlite3.Error as exc:
            # json1 missing or a locked table: left for the next open
            logger.warning("Audiobook data migration 1 failed: %s", exc)

    # ------------------------------------------------------------------
    # Wishlist
    # ------------------------------------------------------------------

    def add_to_wishlist(
        self,
        book: Dict[str, Any],
        profile_id: int = 1,
        narrator_mode: str = NARRATOR_EXACT,
    ) -> bool:
        """Want a book. Returns True when a row was created.

        Idempotent: wanting something already wanted is not an error and does
        not reset the attempt count, so re-adding from the UI cannot be used to
        dodge the retry backoff.
        """
        asin = str(book.get("asin") or "").strip()
        title = str(book.get("title") or "").strip()
        if not asin or not title:
            return False
        if narrator_mode not in _NARRATOR_MODES:
            narrator_mode = NARRATOR_EXACT

        series = (book.get("series") or [{}])[0] if book.get("series") else {}
        conn = self._connect()
        try:
            conn.execute("""
                INSERT INTO audiobook_wishlist
                    (asin, profile_id, title, subtitle, authors, narrators,
                     series_title, series_sequence, cover_url, runtime_minutes,
                     release_date, language, status, narrator_mode, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                asin, int(profile_id), title,
                str(book.get("subtitle") or ""),
                _json_dump(book.get("author_names")),
                _json_dump(book.get("narrator_names")),
                str(series.get("title") or ""),
                str(series.get("sequence") or ""),
                str(book.get("cover_url") or ""),
                int(book.get("runtime_minutes") or 0),
                str(book.get("release_date") or ""),
                str(book.get("language") or ""),
                STATUS_WANTED, narrator_mode, _now(),
            ))
            conn.commit()
            from core.audiobook_events import announce, first_author, series_title

            announce("audiobook_wishlist_item_added", owner=profile_id, title=title,
                     author=first_author(book), series=series_title(book), asin=asin)
            return True
        except sqlite3.IntegrityError:
            return False
        except sqlite3.Error as exc:
            logger.warning("Could not add %s to the audiobook wishlist: %s", asin, exc)
            return False

    def remove_from_wishlist(self, asin: str, profile_id: int = 1) -> bool:
        conn = self._connect()
        try:
            cursor = conn.execute(
                "DELETE FROM audiobook_wishlist WHERE asin = ? AND profile_id = ?",
                (str(asin or "").strip(), int(profile_id)),
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not remove %s from the audiobook wishlist: %s", asin, exc)
            return False

    def clear_wishlist(self, profile_id: int = 1) -> int:
        conn = self._connect()
        try:
            cursor = conn.execute(
                "DELETE FROM audiobook_wishlist WHERE profile_id = ?",
                (int(profile_id),),
            )
            conn.commit()
            return cursor.rowcount
        except sqlite3.Error as exc:
            logger.warning("Could not clear audiobook wishlist for profile %s: %s", profile_id, exc)
            return 0

    def is_wishlisted(self, asin: str, profile_id: int = 1) -> bool:
        conn = self._connect()
        row = conn.execute(
            "SELECT 1 FROM audiobook_wishlist WHERE asin = ? AND profile_id = ?",
            (str(asin or "").strip(), int(profile_id)),
        ).fetchone()
        return row is not None

    def get_wishlist_entry(self, asin: str, profile_id: int = 1) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        sql = """SELECT *, (SELECT d.status FROM audiobook_downloads d
                 WHERE d.asin = audiobook_wishlist.asin ORDER BY d.created_at DESC, d.rowid DESC LIMIT 1) AS download_status
                 FROM audiobook_wishlist WHERE asin = ? AND profile_id = ?"""
        row = conn.execute(sql, (str(asin or "").strip(), int(profile_id))).fetchone()
        return self._wishlist_row(row) if row else None

    def get_wishlist(self, profile_id: Optional[int] = 1, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """one profile's wanted books, or every profile's for None (#2640)"""
        conn = self._connect()
        sql = """SELECT *, (SELECT d.status FROM audiobook_downloads d
                 WHERE d.asin = audiobook_wishlist.asin ORDER BY d.created_at DESC, d.rowid DESC LIMIT 1) AS download_status
                 FROM audiobook_wishlist WHERE (? IS NULL OR profile_id = ?)"""
        pid = None if profile_id is None else int(profile_id)
        params: List[Any] = [pid, pid]
        if status:
            sql += " AND status = ?"
            params.append(status)
        # newest first; id breaks a tie, so rows added in the same instant
        # (a batch, or a fast test) come back in a stable order
        sql += " ORDER BY added_at DESC, id DESC"
        return [self._wishlist_row(row) for row in conn.execute(sql, params)]

    def get_wishlist_due(
        self,
        profile_id: int = 1,
        retry_after_seconds: float = 6 * 3600,
        limit: int = 20,
        due_only: bool = True,
    ) -> List[Dict[str, Any]]:
        """Rows the next search pass should try.

        Anything wanted or previously failed, whose last attempt is older than
        the backoff (when due_only=True). When due_only=False, skips the backoff check
        so manual search sweeps inspect all wanted/failed books. Rows already grabbed
        or done are never retried, and rows marked searching are skipped so two
        passes cannot both claim one.
        """
        conn = self._connect()
        if due_only:
            cutoff = _now() - max(0.0, float(retry_after_seconds))
            rows = conn.execute("""
                SELECT * FROM audiobook_wishlist
                WHERE profile_id = ?
                  AND status IN (?, ?)
                  AND last_attempt_at <= ?
                ORDER BY last_attempt_at ASC, added_at ASC
                LIMIT ?
            """, (int(profile_id), STATUS_WANTED, STATUS_FAILED, cutoff, max(1, int(limit))))
        else:
            rows = conn.execute("""
                SELECT * FROM audiobook_wishlist
                WHERE profile_id = ?
                  AND status IN (?, ?)
                ORDER BY last_attempt_at ASC, added_at ASC
                LIMIT ?
            """, (int(profile_id), STATUS_WANTED, STATUS_FAILED, max(1, int(limit))))
        return [self._wishlist_row(row) for row in rows]

    def reset_stale_searching(self, older_than_seconds: float = 3600.0,
                              profile_id: int = 1) -> int:
        """Free rows abandoned mid-search. Returns how many were freed.

        A row is set to "searching" before the search runs and moved off it
        afterwards. If the process stops in between — a restart, a crash, a
        container rebuild — the row stays "searching" forever, and the retry
        query only picks up "wanted" and "failed". That book is then never
        looked for again and nothing says so.

        Age-gated so a pass currently running cannot free its own rows out from
        under itself.
        """
        cutoff = _now() - max(0.0, float(older_than_seconds))
        conn = self._connect()
        try:
            cursor = conn.execute("""
                UPDATE audiobook_wishlist
                SET status = ?, last_error = 'Search was interrupted'
                WHERE profile_id = ? AND status = ? AND last_attempt_at <= ?
            """, (STATUS_WANTED, int(profile_id), STATUS_SEARCHING, cutoff))
            conn.commit()
            if cursor.rowcount:
                logger.info("Freed %d audiobook wishlist rows stuck mid-search",
                            cursor.rowcount)
            return cursor.rowcount
        except sqlite3.Error as exc:
            logger.warning("Could not free stale searching rows: %s", exc)
            return 0

    def reset_stale_grabbed(self, older_than_seconds: float = 21600.0,
                            profile_id: int = 1) -> int:
        """Free rows handed to a download client that nothing is following.

        A row goes to "grabbed" the moment a client accepts the release, and it
        is the download MONITOR that moves it off again — to done when the book
        imports, to failed when the client gives up. The monitor only looks at
        rows with an ACTIVE download, so if that download row never arrives, or
        is cleared, or the monitor itself stops running, the wishlist row sits
        on "grabbed" forever. The user sees "sent to downloads" against a book
        with nothing downloading, and no pass ever picks it up again because the
        retry query only takes "wanted" and "failed".

        Same shape as reset_stale_searching, and the same reasoning: a state
        that only something ELSE can clear needs a way back when that something
        does not run.

        A row is only freed when it has no live download to explain it, so a
        book genuinely sitting in a slow torrent is left alone however long it
        takes. The age gate is generous for the same reason — a large audiobook
        on a thin swarm is normal.
        """
        cutoff = _now() - max(0.0, float(older_than_seconds))
        conn = self._connect()
        try:
            cursor = conn.execute("""
                UPDATE audiobook_wishlist
                SET status = ?,
                    last_error = 'Sent to downloads, but nothing was tracking it'
                WHERE profile_id = ?
                  AND status = ?
                  AND status_changed_at > 0
                  AND status_changed_at <= ?
                  AND asin NOT IN (
                      SELECT asin FROM audiobook_downloads
                      WHERE status NOT IN ('completed', 'failed', 'cancelled')
                  )
            """, (STATUS_WANTED, int(profile_id), STATUS_GRABBED, cutoff))
            conn.commit()
            if cursor.rowcount:
                logger.info(
                    "Freed %d audiobook wishlist rows stuck on grabbed with no live download",
                    cursor.rowcount,
                )
            return cursor.rowcount
        except sqlite3.Error as exc:
            logger.warning("Could not free stale grabbed rows: %s", exc)
            return 0

    def mark_wishlist_status(
        self,
        asin: str,
        status: str,
        profile_id: Optional[int] = 1,
        error: str = "",
        count_attempt: bool = False,
    ) -> bool:
        """Move a row to a new state.

        ``count_attempt`` is what drives the backoff, and it is deliberately
        separate from the status: a pass that finds nothing must increment it,
        while a user re-adding a book must not.

        ``profile_id=None`` means every profile's row for this asin: the
        download monitor knows the book, not who wanted it, and a book that
        just imported is in the library for everyone.
        """
        if status not in _STATUSES:
            return False
        scope = "" if profile_id is None else " AND profile_id = ?"
        params_tail = [str(asin or "").strip()] + ([] if profile_id is None else [int(profile_id)])
        conn = self._connect()
        try:
            if status == STATUS_DONE and remove_owned_from_wishlist():
                cursor = conn.execute(
                    f"DELETE FROM audiobook_wishlist WHERE asin = ?{scope}", params_tail)
            elif count_attempt:
                cursor = conn.execute(f"""
                    UPDATE audiobook_wishlist
                    SET status = ?, last_error = ?, last_attempt_at = ?,
                        status_changed_at = ?,
                        attempt_count = attempt_count + 1
                    WHERE asin = ?{scope}
                """, [status, str(error or ""), _now(), _now(), *params_tail])
            else:
                cursor = conn.execute(f"""
                    UPDATE audiobook_wishlist
                    SET status = ?, last_error = ?, status_changed_at = ?
                    WHERE asin = ?{scope}
                """, [status, str(error or ""), _now(), *params_tail])
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not update wishlist status for %s: %s", asin, exc)
            return False

    def set_narrator_mode(self, asin: str, narrator_mode: str, profile_id: int = 1) -> bool:
        """Change how strictly a wanted book must match its narrator.

        Separate from add_to_wishlist because adding is idempotent: re-adding a
        book must not silently rewrite a choice the listener already made, and
        changing the choice must not reset the retry backoff.
        """
        if narrator_mode not in _NARRATOR_MODES:
            return False
        conn = self._connect()
        try:
            cursor = conn.execute(
                "UPDATE audiobook_wishlist SET narrator_mode = ? "
                "WHERE asin = ? AND profile_id = ?",
                (narrator_mode, str(asin or "").strip(), int(profile_id)),
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not set the narrator mode for %s: %s", asin, exc)
            return False

    def retry_wishlist_entry(self, asin: str, profile_id: int = 1) -> bool:
        """Want it again, now.

        The way back from "cancelled" (never retried on its own) and the way to
        skip the backoff on "failed" without removing and re-adding the book,
        which would also throw away the narrator choice. Attempts are kept:
        the count is history, and the backoff is what is being waived.
        """
        conn = self._connect()
        try:
            cursor = conn.execute("""
                UPDATE audiobook_wishlist
                SET status = ?, last_error = '', last_attempt_at = 0, status_changed_at = ?
                WHERE asin = ? AND profile_id = ? AND status IN (?, ?, ?)
            """, (STATUS_WANTED, _now(), str(asin or "").strip(), int(profile_id),
                  STATUS_FAILED, STATUS_CANCELLED, STATUS_GRABBED))
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not retry wishlist entry %s: %s", asin, exc)
            return False

    def mark_owned_wishlist_done(self) -> int:
        """Every wanted row whose book is already in the library becomes done.

        Ownership used to be checked only when a pass reached the row, so a
        book copied in by hand showed "Looking" for as long as the backoff and
        the batch size kept it out of the next few passes. Every profile: the
        library is shared. A book without a catalogue match counts too when
        its series and number say which one it is.
        """
        conn = self._connect()
        try:
            by_series = sorted(self._wishlist_asins_owned_by_series(conn))
            owned = """
                SELECT catalog_asin FROM audiobook_library
                WHERE match_status IN ('identifier', 'automatic', 'confirmed')
            """
            if by_series:
                owned += " UNION VALUES " + ", ".join("(?)" for _ in by_series)
            if remove_owned_from_wishlist():
                # Rows already marked done go too, so turning the setting on
                # clears what earlier passes left behind.
                cursor = conn.execute(
                    f"DELETE FROM audiobook_wishlist WHERE status = ? OR asin IN ({owned})",
                    (STATUS_DONE, *by_series))
                verb = "removed from the wishlist"
            else:
                cursor = conn.execute(f"""
                    UPDATE audiobook_wishlist
                    SET status = ?, last_error = '', status_changed_at = ?
                    WHERE status != ? AND asin IN ({owned})
                """, (STATUS_DONE, _now(), STATUS_DONE, *by_series))
                verb = "marked done"
            conn.commit()
            if cursor.rowcount:
                logger.info("%d wishlisted audiobook(s) are already in the library; %s",
                            cursor.rowcount, verb)
            return cursor.rowcount
        except sqlite3.Error as exc:
            logger.warning("Could not reconcile the wishlist with the library: %s", exc)
            return 0

    def _wishlist_asins_owned_by_series(self, conn) -> Set[str]:
        """Wishlisted ASINs a library book owns by series and number.

        Only for books the catalogue match left open: a confirmed edition is
        already owned by its ASIN, and one the user kept unmatched on purpose
        ("ignored") has been ruled out. Both runtimes must be known, so a book
        whose length nobody could read never counts.
        """
        library: Dict[tuple, int] = {}
        for title, sequence, runtime in conn.execute("""
            SELECT series_title, series_sequence, runtime_minutes FROM audiobook_library
            WHERE match_status NOT IN ('identifier', 'automatic', 'confirmed', 'ignored')
              AND series_title != '' AND series_sequence != ''
        """):
            key = (_series_key(title), _sequence_key(sequence))
            library[key] = max(library.get(key, 0), int(runtime or 0))
        if not library:
            return set()

        owned = set()
        for asin, title, sequence, runtime in conn.execute("""
            SELECT asin, series_title, series_sequence, runtime_minutes FROM audiobook_wishlist
            WHERE status != ? AND series_title != '' AND series_sequence != ''
        """, (STATUS_DONE,)):
            have = library.get((_series_key(title), _sequence_key(sequence)), 0)
            want = int(runtime or 0)
            if have and want and have >= want * SERIES_OWNERSHIP_MIN_RUNTIME:
                owned.add(str(asin))
        return owned

    def wishlist_counts(self, profile_id: Optional[int] = 1) -> Dict[str, int]:
        """by status for one profile, or every profile for None (#2640)"""
        conn = self._connect()
        counts = {status: 0 for status in _STATUSES}
        pid = None if profile_id is None else int(profile_id)
        for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM audiobook_wishlist WHERE (? IS NULL OR profile_id = ?) "
            "GROUP BY status",
            (pid, pid),
        ):
            counts[row["status"]] = row["n"]
        counts["total"] = sum(counts[status] for status in _STATUSES)
        return counts

    # ------------------------------------------------------------------
    # Downloads
    # ------------------------------------------------------------------

    def record_download(
        self,
        download_id: str,
        asin: str,
        title: str,
        source: str,
        client_id: str = "",
        release_title: str = "",
        release_guid: str = "",
        indexer: str = "",
        author: str = "",
        bytes_total: int = 0,
        book: Optional[Dict[str, Any]] = None,
        client_instance: str = "",
    ) -> bool:
        """Remember that a release was handed to a download client.

        Without a row here a grab is fire-and-forget: the client is downloading
        something the app has no idea about, so nothing can ever notice it
        finished and file it into the library.

        ``book`` is the catalogue's description of the title, stored so the
        import can shelve and measure it without going back to Audible hours
        later. Everything the import needs is captured at the moment we still
        have it.
        """
        download_id = str(download_id or "").strip()
        if not download_id:
            return False
        now = _now()
        conn = self._connect()
        try:
            conn.execute("""
                INSERT OR REPLACE INTO audiobook_downloads
                    (download_id, asin, title, author, source, release_title,
                     release_guid, indexer, client_id, client_instance, status, progress,
                     bytes_done, bytes_total, book_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'downloading', 0, 0, ?, ?, ?, ?)
            """, (download_id, str(asin or ""), str(title or ""), str(author or ""),
                  str(source or ""), str(release_title or ""), str(release_guid or ""),
                  str(indexer or ""), str(client_id or ""), str(client_instance or ""),
                  int(bytes_total or 0), _json_dump_book(book), now, now))
            conn.commit()
            return True
        except sqlite3.Error as exc:
            logger.warning("Could not record the audiobook download %s: %s", download_id, exc)
            return False

    # ------------------------------------------------------------------
    # Watchlist — followed authors
    # ------------------------------------------------------------------

    def follow_author(
        self,
        name: str,
        profile_id: int = 1,
        cover_url: str = "",
        since_date: str = "",
        role: str = "author",
        series_asin: str = "",
    ) -> bool:
        """Follow an author (or narrator, or series) so new releases get wishlisted.

        ``since_date`` is the cutoff: only books published after it are picked
        up. It defaults to today, because following an author means "tell me
        about the next one", not "download the 88 books they already wrote".
        """
        name = str(name or "").strip()
        if not name:
            return False
        if not since_date:
            since_date = time.strftime("%Y-%m-%d", time.gmtime())

        conn = self._connect()
        try:
            conn.execute("""
                INSERT INTO audiobook_watchlist
                    (name, profile_id, role, cover_url, since_date, series_asin, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (name, int(profile_id), str(role or "author"),
                  str(cover_url or ""), since_date, str(series_asin or ""), _now()))
            conn.commit()
            from core.audiobook_events import announce

            announce("audiobook_author_followed", owner=profile_id, name=name, role=role or "author")
            return True
        except sqlite3.IntegrityError:
            return False
        except sqlite3.Error as exc:
            logger.warning("Could not follow %s: %s", name, exc)
            return False

    def unfollow_author(self, name: str, profile_id: int = 1,
                        role: str = "author") -> bool:
        conn = self._connect()
        try:
            cursor = conn.execute(
                "DELETE FROM audiobook_watchlist "
                "WHERE name = ? AND role = ? AND profile_id = ?",
                (str(name or "").strip(), str(role or "author"), int(profile_id)),
            )
            conn.commit()
            if cursor.rowcount > 0:
                from core.audiobook_events import announce

                announce("audiobook_author_unfollowed", owner=profile_id, name=str(name or "").strip(),
                         role=role or "author")
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not unfollow %s: %s", name, exc)
            return False

    def is_following(self, name: str, profile_id: int = 1,
                     role: str = "author") -> bool:
        conn = self._connect()
        row = conn.execute(
            "SELECT 1 FROM audiobook_watchlist "
            "WHERE name = ? AND role = ? AND profile_id = ?",
            (str(name or "").strip(), str(role or "author"), int(profile_id)),
        ).fetchone()
        return row is not None

    # ------------------------------------------------------------------
    # Blocklist
    # ------------------------------------------------------------------

    @staticmethod
    def release_key(release: Dict[str, Any]) -> str:
        """A stable identity for one release.

        The guid where the source gives one — Prowlarr's is stable per indexer,
        and the Soulseek key already encodes peer and folder. Otherwise
        indexer+title, which recognises the same posting without blocking a
        different upload that merely shares a name.
        """
        release = release or {}
        guid = str(release.get("guid") or "").strip()
        if guid:
            return guid
        indexer = str(release.get("indexer") or "").strip()
        title = str(release.get("title") or "").strip()
        return f"{indexer}::{title}" if title else ""

    def block_release(
        self,
        release: Dict[str, Any],
        asin: str = "",
        book_title: str = "",
        reason: str = "",
        profile_id: int = 1,
    ) -> bool:
        """Never offer or grab this release again. Idempotent."""
        key = self.release_key(release)
        if not key:
            return False
        conn = self._connect()
        try:
            conn.execute("""
                INSERT INTO audiobook_blocklist
                    (key, profile_id, asin, book_title, release_title, indexer,
                     protocol, reason, blocked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    reason = COALESCE(NULLIF(excluded.reason, ''), audiobook_blocklist.reason)
            """, (
                key, int(profile_id), str(asin or ""), str(book_title or ""),
                str(release.get("title") or ""), str(release.get("indexer") or ""),
                str(release.get("protocol") or ""), str(reason or ""), _now(),
            ))
            conn.commit()
            return True
        except sqlite3.Error as exc:
            logger.warning("Could not block a release: %s", exc)
            return False

    def unblock_release(self, key: str, profile_id: int = 1) -> bool:
        conn = self._connect()
        try:
            cursor = conn.execute(
                "DELETE FROM audiobook_blocklist WHERE key = ? AND profile_id = ?",
                (str(key or ""), int(profile_id)),
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not unblock %s: %s", key, exc)
            return False

    def get_blocklist(self, profile_id: int = 1) -> List[Dict[str, Any]]:
        conn = self._connect()
        return [dict(row) for row in conn.execute(
            "SELECT * FROM audiobook_blocklist WHERE profile_id = ? "
            "ORDER BY blocked_at DESC",
            (int(profile_id),),
        )]

    def blocked_keys(self, profile_id: int = 1) -> Set[str]:
        """Every blocked key, in one read — a search asks about a page at a time."""
        conn = self._connect()
        try:
            return {
                str(row[0]) for row in conn.execute(
                    "SELECT key FROM audiobook_blocklist WHERE profile_id = ?",
                    (int(profile_id),),
                ) if row[0]
            }
        except sqlite3.Error as exc:
            logger.warning("Could not read the audiobook blocklist: %s", exc)
            return set()

    def clear_blocklist(self, profile_id: int = 1) -> int:
        conn = self._connect()
        try:
            cursor = conn.execute(
                "DELETE FROM audiobook_blocklist WHERE profile_id = ?", (int(profile_id),))
            conn.commit()
            return cursor.rowcount
        except sqlite3.Error as exc:
            logger.warning("Could not clear the audiobook blocklist: %s", exc)
            return 0

    def get_watchlist(self, profile_id: int = 1) -> List[Dict[str, Any]]:
        conn = self._connect()
        return [dict(row) for row in conn.execute(
            "SELECT * FROM audiobook_watchlist WHERE profile_id = ? "
            "ORDER BY name COLLATE NOCASE",
            (int(profile_id),),
        )]

    def update_watchlist_author(
        self,
        name: str,
        profile_id: int = 1,
        role: str = "author",
        **fields: Any,
    ) -> bool:
        """Change one followed author's settings.

        Only the settings a person can actually set from the card. The scan's
        own bookkeeping (last_scanned_at, found_total, last_error) is written by
        the scan and must not be editable from the UI.
        """
        name = str(name or "").strip()
        allowed = {"auto_wishlist", "narrator_mode", "since_date", "cover_url"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not name or not updates:
            return False

        if "auto_wishlist" in updates:
            updates["auto_wishlist"] = 1 if updates["auto_wishlist"] else 0
        if "narrator_mode" in updates:
            mode = str(updates["narrator_mode"] or "").strip().lower()
            updates["narrator_mode"] = mode if mode in (NARRATOR_EXACT, NARRATOR_ANY) \
                else NARRATOR_EXACT

        clause = ", ".join(f"{key} = ?" for key in updates)
        conn = self._connect()
        try:
            cursor = conn.execute(
                f"UPDATE audiobook_watchlist SET {clause} "
                f"WHERE name = ? AND role = ? AND profile_id = ?",
                (*updates.values(), name, str(role or "author"), int(profile_id)),
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not update the followed author %s: %s", name, exc)
            return False

    def profiles_with_rows(self) -> List[int]:
        """Every profile that has wishlisted or followed anything.

        The automations run on a timer with no request behind them, so there is
        no current profile to read. Sweeping only profile 1 meant a second
        person's wishlist was never searched and their followed authors never
        checked — their lists simply sat there.

        Derived from the rows themselves rather than the profiles table: this
        database does not own profiles, and a profile with nothing in it needs
        no pass anyway.
        """
        conn = self._connect()
        try:
            found = {
                int(row[0]) for row in conn.execute(
                    "SELECT DISTINCT profile_id FROM audiobook_wishlist "
                    "UNION SELECT DISTINCT profile_id FROM audiobook_watchlist"
                ) if row[0] is not None
            }
        except sqlite3.Error as exc:
            logger.warning("Could not list audiobook profiles: %s", exc)
            return [1]
        return sorted(found) or [1]

    def get_watchlist_due(self, profile_id: int = 1,
                          rescan_after_seconds: float = 20 * 3600,
                          limit: int = 25) -> List[Dict[str, Any]]:
        """Authors due another look.

        Spaced rather than every pass: a new audiobook is announced weeks ahead
        and published on a date, so checking an author more than once a day
        spends indexer-adjacent effort to learn nothing.
        """
        conn = self._connect()
        cutoff = _now() - max(0.0, float(rescan_after_seconds))
        return [dict(row) for row in conn.execute("""
            SELECT * FROM audiobook_watchlist
            WHERE profile_id = ? AND last_scanned_at <= ?
            ORDER BY last_scanned_at ASC
            LIMIT ?
        """, (int(profile_id), cutoff, max(1, int(limit))))]

    def mark_author_scanned(self, name: str, found: int = 0, error: str = "",
                            profile_id: int = 1, role: str = "author") -> bool:
        conn = self._connect()
        try:
            cursor = conn.execute("""
                UPDATE audiobook_watchlist
                SET last_scanned_at = ?, found_total = found_total + ?, last_error = ?
                WHERE name = ? AND role = ? AND profile_id = ?
            """, (_now(), int(found or 0), str(error or ""),
                  str(name or "").strip(), str(role or "author"), int(profile_id)))
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not record the scan of %s: %s", name, exc)
            return False

    @staticmethod
    def stored_book(row: Dict[str, Any]) -> Dict[str, Any]:
        """The catalogue payload captured when this download was grabbed.

        Empty when the row predates the column or the grab had nothing to store;
        callers fall back to asking the catalogue again.
        """
        try:
            loaded = json.loads(row.get("book_json") or "")
            return loaded if isinstance(loaded, dict) else {}
        except (TypeError, ValueError):
            return {}

    def get_downloads(self, active_only: bool = False) -> List[Dict[str, Any]]:
        conn = self._connect()
        sql = "SELECT * FROM audiobook_downloads"
        if active_only:
            # 'staged' is active on purpose: a book held back for missing
            # chapters must keep being re-checked, because the usual reason is a
            # torrent that has not finished yet.
            sql += " WHERE status IN ('queued', 'downloading', 'importing', 'staged', 'paused', 'unavailable')"
        sql += " ORDER BY created_at DESC"
        return [dict(row) for row in conn.execute(sql)]

    def cancel_active_downloads(self, task_ids=None):
        """Persist cancellation before runtime cleanup can erase its signal."""
        conn = self._connect()
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = self.get_downloads(active_only=True)
            if task_ids is not None:
                rows = [r for r in rows if r['download_id'] in task_ids]
            for row in rows:
                conn.execute("UPDATE audiobook_downloads SET status='cancelled', error='Cancelled by you', updated_at=? WHERE download_id=?",
                             (_now(), row['download_id']))
                conn.execute("UPDATE audiobook_wishlist SET status='cancelled', last_error='', status_changed_at=? WHERE asin=? AND status='grabbed' AND NOT EXISTS (SELECT 1 FROM audiobook_downloads d WHERE d.asin=audiobook_wishlist.asin AND d.status IN ('queued', 'downloading', 'importing', 'staged', 'paused', 'unavailable'))",
                             (_now(), row['asin']))
        return rows

    def update_download(
        self,
        download_id: str,
        status: Optional[str] = None,
        progress: Optional[float] = None,
        bytes_done: Optional[int] = None,
        bytes_total: Optional[int] = None,
        save_path: Optional[str] = None,
        error: Optional[str] = None,
        completeness: Optional[str] = None,
        imported_path: Optional[str] = None,
    ) -> bool:
        """Patch whatever changed. Only the fields given are written.

        Partial by design: the monitor learns the save path and the byte totals
        at different moments, and a full-row update would blank whichever it did
        not have yet.
        """
        fields: List[str] = ["updated_at = ?"]
        params: List[Any] = [_now()]
        for column, value in (
            ("status", status), ("progress", progress), ("bytes_done", bytes_done),
            ("bytes_total", bytes_total), ("save_path", save_path), ("error", error),
            ("completeness", completeness), ("imported_path", imported_path),
        ):
            if value is not None:
                fields.append(f"{column} = ?")
                params.append(value)
        if status in ("completed", "failed"):
            fields.append("completed_at = ?")
            params.append(_now())
        params.append(str(download_id or "").strip())

        conn = self._connect()
        try:
            cursor = conn.execute(
                f"UPDATE audiobook_downloads SET {', '.join(fields)} WHERE download_id = ?" + ("" if status == "cancelled" else " AND status != 'cancelled'"),
                params,
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not update the audiobook download %s: %s", download_id, exc)
            return False

    def add_to_library(self, book: Dict[str, Any], path: str, **extra: Any) -> bool:
        """Record a downloaded or scanned book; local: keys identify unmatched files."""
        asin = str(book.get("asin") or "").strip()
        if not asin or not path:
            return False
        authors = book.get("author_names") or book.get("authors") or []
        narrators = book.get("narrator_names") or book.get("narrators") or []
        series = (book.get("series") or [{}])[0] if book.get("series") else {}
        conn = self._connect()
        try:
            conn.execute("""
                INSERT OR REPLACE INTO audiobook_library
                    (asin, title, author, narrator, series_title, series_sequence,
                     path, file_count, size_bytes, audio_format, runtime_minutes, imported_at,
                     cover_url, source, scan_signature)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                asin, str(book.get("title") or ""),
                str(authors[0]) if authors else "",
                str(narrators[0]) if narrators else "",
                str(series.get("title") or ""), str(series.get("sequence") or ""),
                str(path), int(extra.get("file_count") or 0),
                int(extra.get("size_bytes") or 0), str(extra.get("audio_format") or ""),
                int(book.get("runtime_minutes") or 0), _now(),
                str(book.get("cover_url") or ""), str(extra.get("source") or "download"),
                str(extra.get("scan_signature") or ""),
            ))
            catalog_asin = str(extra.get("catalog_asin") or (asin if not asin.startswith("local:") else ""))
            conn.execute("""UPDATE audiobook_library SET catalog_asin=?, match_status=?,
                origin=?, download_id=?, file_paths=?, file_scope=?, fingerprint=?, metadata_json=?, grouping=? WHERE asin=?""",
                (catalog_asin, "identifier" if catalog_asin else "unmatched",
                 extra.get("origin") or ("soulsync" if extra.get("download_id") else "disk" if extra.get("source") == "scan" else "unknown"),
                 extra.get("download_id") or "", json.dumps(extra.get("file_paths") or []),
                 extra.get("file_scope") or "folder", extra.get("fingerprint") or "",
                 json.dumps(extra.get("metadata_json") or {}), extra.get("grouping") or "", asin))
            conn.commit()
            return True
        except sqlite3.Error as exc:
            logger.warning("Could not record %s in the audiobook library: %s", asin, exc)
            return False

    @staticmethod
    def _library_row(row) -> Dict[str, Any]:
        data = dict(row)
        for key, fallback in (("file_paths", []), ("match_candidates", []),
                              ("match_evidence", []), ("metadata_json", {}), ("catalog_book", {})):
            try:
                data[key] = json.loads(data.get(key) or json.dumps(fallback))
            except (ValueError, TypeError):
                data[key] = fallback
        return data

    def cached_library_file(self, path: str, size: int, mtime: int):
        row = self._connect().execute(
            "SELECT payload FROM audiobook_library_file_cache WHERE path=? AND size=? AND mtime=?",
            (path, size, mtime)).fetchone()
        return json.loads(row[0]) if row else None

    def cache_library_file(self, path: str, size: int, mtime: int, payload: dict):
        conn = self._connect()
        conn.execute("INSERT OR REPLACE INTO audiobook_library_file_cache VALUES (?, ?, ?, ?)",
                     (path, size, mtime, json.dumps(payload)))
        conn.commit()

    def apply_library_match(self, key: str, *, signature: str, revision: int,
                            status: str, catalog_asin: str = "", score: float = 0,
                            evidence=None, candidates=None, book=None, manual=False) -> bool:
        """Compare-and-set: a slow catalogue response cannot overwrite a newer decision."""
        conn = self._connect()
        guard = "" if manual else " AND match_status NOT IN ('confirmed', 'ignored', 'changed')"
        cursor = conn.execute("""UPDATE audiobook_library SET catalog_asin=?, match_status=?,
            match_score=?, match_evidence=?, match_candidates=?, catalog_book=?, match_checked_at=?,
            match_revision=match_revision+1 WHERE asin=? AND scan_signature=? AND match_revision=?""" + guard,
            (catalog_asin, status, score, json.dumps(evidence or []), json.dumps(candidates or []),
             json.dumps(book or {}), _now(), key, signature, revision))
        conn.commit()
        return cursor.rowcount > 0

    def library_download_history(self):
        return {row["download_id"]: dict(row) for row in self._connect().execute("""
            SELECT download_id, source, indexer, release_title, created_at, completed_at
            FROM audiobook_downloads WHERE download_id IN
            (SELECT download_id FROM audiobook_library WHERE download_id != '')""")}

    def get_library_scan_state(self) -> Dict[str, Any]:
        row = self._connect().execute(
            "SELECT payload FROM audiobook_library_scan_state WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else {"status": "never"}

    def set_library_scan_state(self, state: Dict[str, Any]) -> None:
        conn = self._connect()
        conn.execute("INSERT OR REPLACE INTO audiobook_library_scan_state (id, payload) VALUES (1, ?)",
                     (json.dumps(state),))
        conn.commit()

    def is_owned(self, asin: str) -> bool:
        conn = self._connect()
        row = conn.execute(
            "SELECT 1 FROM audiobook_library WHERE catalog_asin = ? AND match_status IN ('identifier', 'automatic', 'confirmed')", (str(asin or "").strip(),),
        ).fetchone()
        return row is not None

    def get_library_entry(self, asin: str) -> Optional[Dict[str, Any]]:
        row = self._connect().execute(
            "SELECT * FROM audiobook_library WHERE asin = ?", (asin,)).fetchone()
        return self._library_row(row) if row else None

    def get_library(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        return [self._library_row(row) for row in conn.execute(
            "SELECT * FROM audiobook_library ORDER BY imported_at DESC")]

    def owned_asins(self) -> Set[str]:
        """Every asin on disk, in one read.

        A page of search results asks about twenty books at once, and twenty
        round trips to answer "do I have this" is twenty more than one.
        """
        conn = self._connect()
        return {
            str(row[0]) for row in conn.execute("SELECT catalog_asin FROM audiobook_library WHERE match_status IN ('identifier', 'automatic', 'confirmed')")
            if row[0] and not str(row[0]).startswith("local:")
        }

    def remove_from_library(self, asin: str) -> bool:
        """Forget a book. Used by the library scan when the folder is gone.

        Deliberately does NOT touch the wishlist. A user who deletes a book off
        disk has said something about that copy, not about wanting the book,
        and re-wishlisting it behind their back would start a download they did
        not ask for.
        """
        asin = str(asin or "").strip()
        if not asin:
            return False
        conn = self._connect()
        try:
            cursor = conn.execute(
                "DELETE FROM audiobook_library WHERE asin = ?", (asin,))
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not remove %s from the audiobook library: %s", asin, exc)
            return False

    def update_library_entry(self, asin: str, **fields: Any) -> bool:
        """Refresh what the scan measured on disk: path, file count, size."""
        asin = str(asin or "").strip()
        allowed = {"path", "file_count", "size_bytes", "audio_format", "scan_signature",
                   "title", "author", "narrator", "series_title", "series_sequence",
                   "runtime_minutes", "cover_url", "catalog_asin", "match_status", "match_score",
                   "match_candidates", "match_evidence", "catalog_book", "match_checked_at",
                   "origin", "download_id", "file_paths", "file_scope", "fingerprint",
                   "metadata_json", "grouping"}
        updates = {k: json.dumps(v) if isinstance(v, (dict, list)) else v
                   for k, v in fields.items() if k in allowed}
        if not asin or not updates:
            return False
        clause = ", ".join(f"{key} = ?" for key in updates)
        conn = self._connect()
        try:
            cursor = conn.execute(
                f"UPDATE audiobook_library SET {clause} WHERE asin = ?",
                (*updates.values(), asin),
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            logger.warning("Could not update %s in the audiobook library: %s", asin, exc)
            return False

    @staticmethod
    def _wishlist_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "asin": row["asin"],
            # the row's owner. every status write used to default to profile 1
            # because callers had no way to know whose row they held: a second
            # profile's book was searched and grabbed on every pass, forever.
            "profile_id": (row["profile_id"] if "profile_id" in row.keys() else 1),
            "title": row["title"],
            "subtitle": row["subtitle"],
            "authors": _json_load(row["authors"]),
            "narrators": _json_load(row["narrators"]),
            "series_title": row["series_title"],
            "series_sequence": row["series_sequence"],
            "cover_url": row["cover_url"],
            "runtime_minutes": row["runtime_minutes"],
            "release_date": row["release_date"],
            "language": row["language"],
            "status": row["status"],
            "download_status": (row["download_status"] if "download_status" in row.keys() else None),
            # Older rows predate the column; "exact" is the safe reading of a
            # book wished for before the choice existed.
            "narrator_mode": (
                row["narrator_mode"] if "narrator_mode" in row.keys() else NARRATOR_EXACT
            ) or NARRATOR_EXACT,
            "attempt_count": row["attempt_count"],
            "last_attempt_at": row["last_attempt_at"],
            "last_error": row["last_error"],
            "added_at": row["added_at"],
        }


_default_db: Optional[AudiobookDatabase] = None
_db_lock = threading.Lock()
#: taken to open a connection, and for as long as the file is exchanged
_open_lock = threading.RLock()


def subsystem_in_use(db_path: str = DEFAULT_DB_PATH) -> bool:
    """True when this install has actually used audiobooks.

    The database file is only created on first real use, so its absence is a
    reliable "this user has never opened the audiobooks page". The background
    threads check this before starting, which keeps an install that never
    touches the feature completely unchanged by it — no file, no threads, no
    polling.
    """
    return os.path.exists(resolve_db_path(db_path))


def get_audiobook_db() -> AudiobookDatabase:
    """The process-wide audiobook database.

    Built lazily under a lock. Its file is created on first use, so an install
    that never opens the audiobooks page never grows one.
    """
    global _default_db
    if _default_db is None:
        with _db_lock:
            if _default_db is None:
                _default_db = AudiobookDatabase()
    return _default_db


@contextmanager
def file_away() -> Iterator[None]:
    """For whoever exchanges or deletes the database file: every connection to
    it is closed, and nobody opens one until this ends (they wait).

    One opened in the middle made an empty database at that path, and its -wal
    stayed beside the file put there next: the restored library read as the
    empty one.

    The shared handle is dropped and the file isn't made again here: no file is
    how the audiobook side knows it was never used, so its monitor stays asleep.
    """
    global _default_db
    with _db_lock, _open_lock:
        db, _default_db = _default_db, None
        if db is not None:
            db.close_all()
        yield


def _reset_for_tests(db_path: Optional[str] = None) -> AudiobookDatabase:
    """Point the singleton at a temp file. Tests only."""
    global _default_db
    with _db_lock:
        if _default_db is not None:
            _default_db.close()
        _default_db = AudiobookDatabase(db_path or DEFAULT_DB_PATH)
    return _default_db
