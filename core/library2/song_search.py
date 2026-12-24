"""The Songs tab's search index (upstream #1906 performance, on the catalogue).

``list_songs`` matches a search against every track's title, per-track artist
and album artist, each folded by ``queries._fold_sql``. On a 310k library that
is a pass over the whole catalogue per request, several seconds each. dev kept
it on indexes with stored ``*_norm`` columns; this is the catalogue's version:

- ``lib2_song_search`` holds the three folded fields per track in an FTS5
  trigram table, so a ``LIKE '%q%'`` reads the matches, not the library. Each
  field is folded exactly as ``_fold_sql`` folds it (LOWER for printable
  ASCII, ``normalize_for_comparison`` otherwise) and kept in its own column, so
  the index answers the same rows the query did.
- SQL-only triggers mark a track dirty when its title, credit, album or
  album artist really changes: a library update writes the same values again,
  ninety songs a second, and marking those left 30,000 tracks to fold live in
  every search. A search answers dirty tracks live, so it is exact before the
  index catches up and never writes.
- The index is filled once in the background and caught up after searches and
  library updates.
- Nothing here calls python once per row, or hands rows over one by one: each
  of those waits for python's lock, up to 5 ms when another thread is busy,
  and a search during a library update took 41 s that way (dec 24 2026).
  Names go over in one piece (``_in_one``) and are folded in python.
  Until it is filled, or for a query it cannot serve exactly (under three
  characters, or holding a LIKE wildcard), ``matching_ids`` returns None and
  the caller runs its original query.

``song_count_version`` is a counter the file triggers bump, so the unfiltered
song count can be cached exactly.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

from utils.logging_config import get_logger

logger = get_logger("library2.song_search")

TABLE = "lib2_song_search"
_COLUMNS = ("title", "track_artist", "artist")
_DIRTY = "lib2_song_search_dirty"
_STATE = "lib2_song_search_state"
# a batch is one hold of the write lock; the pause lets other writers in between
_BATCH = 1000
_PAUSE_SECONDS = 0.05


def _changed(*cols: str) -> str:
    return " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in cols)


_DIRTY_TRIGGERS = (
    f"""CREATE TRIGGER IF NOT EXISTS trg_lib2_song_search_track_insert
        AFTER INSERT ON lib2_tracks
        BEGIN INSERT OR IGNORE INTO {_DIRTY}(track_id) VALUES (NEW.id); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_lib2_song_search_track_update
        AFTER UPDATE OF title, track_artist, album_id ON lib2_tracks
        WHEN {_changed('title', 'track_artist', 'album_id')}
        BEGIN INSERT OR IGNORE INTO {_DIRTY}(track_id) VALUES (NEW.id); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_lib2_song_search_track_delete
        AFTER DELETE ON lib2_tracks
        BEGIN INSERT OR IGNORE INTO {_DIRTY}(track_id) VALUES (OLD.id); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_lib2_song_search_album_artist
        AFTER UPDATE OF primary_artist_id ON lib2_albums
        WHEN {_changed('primary_artist_id')}
        BEGIN INSERT OR IGNORE INTO {_DIRTY}(track_id)
              SELECT id FROM lib2_tracks WHERE album_id = NEW.id; END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_lib2_song_search_artist_name
        AFTER UPDATE OF name ON lib2_artists
        WHEN {_changed('name')}
        BEGIN INSERT OR IGNORE INTO {_DIRTY}(track_id)
              SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id
               WHERE al.primary_artist_id = NEW.id; END""",
)

_COUNT_COLUMNS = ("path", "file_state", "owner_profile_id", "track_id")
_COUNT_TRIGGERS = tuple(
    f"""CREATE TRIGGER IF NOT EXISTS trg_lib2_song_count_{name}
        AFTER {event} ON lib2_track_files{when}
        BEGIN UPDATE {_STATE} SET files_version = files_version + 1 WHERE id = 1; END"""
    for name, event, when in (("insert", "INSERT", ""),
                              ("update", f"UPDATE OF {', '.join(_COUNT_COLUMNS)}",
                               f" WHEN {_changed(*_COUNT_COLUMNS)}"),
                              ("delete", "DELETE", ""))
)


def _ensure_trigger(cursor: Any, sql: str) -> None:
    """the trigger as it is written here: one kept from an older version is
    replaced, IF NOT EXISTS alone would leave it"""
    name = sql.split("IF NOT EXISTS ", 1)[1].split()[0]
    kept = cursor.execute("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?",
                          (name,)).fetchone()
    if kept and " ".join(str(kept[0]).split()) != " ".join(sql.replace("IF NOT EXISTS ", "", 1).split()):
        cursor.execute(f"DROP TRIGGER IF EXISTS {name}")
    cursor.execute(sql)


def ensure_schema(cursor: Any) -> None:
    """Tables, triggers and the A-Z index. Bounded DDL, safe at every start;
    the index fill itself is never done here. Never raises: without FTS5
    trigram support the Songs tab keeps its original query."""
    from database.music_database import _library_sort_key_sql

    try:
        # the A-Z page walks this and stops after one page (11s -> 0.02s on 310k)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_alpha "
                       f"ON lib2_tracks({_library_sort_key_sql('title')}, id)")
    except Exception as exc:  # noqa: BLE001
        logger.error("songs A-Z index failed (will retry next start): %s", exc)
    try:
        cursor.execute(f"CREATE TABLE IF NOT EXISTS {_STATE} ("
                       "id INTEGER PRIMARY KEY CHECK (id = 1), built INTEGER NOT NULL DEFAULT 0, "
                       "files_version INTEGER NOT NULL DEFAULT 0)")
        cursor.execute(f"INSERT OR IGNORE INTO {_STATE}(id) VALUES (1)")
        for sql in _COUNT_TRIGGERS:
            _ensure_trigger(cursor, sql)
        cursor.execute(f"CREATE TABLE IF NOT EXISTS {_DIRTY} (track_id INTEGER PRIMARY KEY)")
        # derived data: a table of another shape (an older layout) is dropped
        # and rebuilt rather than failing every build
        columns = [r[1] for r in cursor.execute(f"PRAGMA table_info({TABLE})")]
        if columns and columns != list(_COLUMNS):
            cursor.execute(f"DROP TABLE {TABLE}")
            cursor.execute(f"UPDATE {_STATE} SET built = 0 WHERE id = 1")
        cursor.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS {TABLE} USING fts5("
                       f"{', '.join(_COLUMNS)}, tokenize='trigram', detail='none')")
        for sql in _DIRTY_TRIGGERS:
            _ensure_trigger(cursor, sql)
    except Exception as exc:  # noqa: BLE001
        logger.warning("songs search index unavailable, searches scan the catalogue: %s", exc)


def fold(value: Optional[str]) -> str:
    """``queries._fold_sql`` in Python: SQLite's LOWER (ASCII only) for a value
    of printable ASCII, ``normalize_for_comparison`` for anything else."""
    if not value:
        return ""
    if value.isascii() and value.isprintable():
        return value.lower()
    from core.text.normalize import normalize_for_comparison
    return normalize_for_comparison(value) or ""


def _in_one(conn, columns: str, rest: str, params: Any = ()) -> List[List[Any]]:
    """``SELECT columns rest`` as a list of rows, read as one value: one step of
    sqlite instead of one per row"""
    row = conn.execute(f"SELECT json_group_array(json_array({columns})) {rest}", params).fetchone()
    return json.loads(row[0]) if row and row[0] else []


def folded_names(conn, table: str, column: str, among: Optional[Sequence[int]] = None) -> Dict[int, str]:
    """``{id: folded}`` of every ``column`` that holds more than printable
    ascii: the ones SQLite's own LOWER can't fold. ``among``: these ids only."""
    some = "" if among is None else "id IN (SELECT value FROM json_each(?)) AND "
    return {int(i): fold(v) for i, v in _in_one(
        conn, f"id, {column}", f"FROM {table} WHERE {some}{column} GLOB '*[^ -~]*'",
        () if among is None else (json.dumps(list(among)),))}


def _ready(conn) -> bool:
    try:
        row = conn.execute(f"SELECT built FROM {_STATE} WHERE id = 1").fetchone()
    except Exception:  # noqa: BLE001 - no index table: not ready
        return False
    return bool(row and row[0])


def song_count_version(conn) -> Optional[int]:
    """A counter every live-file change bumps; None when it is unavailable."""
    try:
        row = conn.execute(f"SELECT files_version FROM {_STATE} WHERE id = 1").fetchone()
    except Exception:  # noqa: BLE001
        return None
    return int(row[0]) if row else None


def matching_ids(conn, folded_query: str) -> Optional[List[int]]:
    """Track ids whose folded title, credit or album artist contains the
    folded query, or None when the caller should run its original query."""
    if len(folded_query) < 3 or "%" in folded_query or "_" in folded_query:
        return None
    if not _ready(conn):
        return None
    tokens = [t for t in folded_query.split() if t]
    if len(tokens) < 2:
        tokens = [folded_query]
    params = {f"tok_{i}": f"%{tok}%" for i, tok in enumerate(tokens)}
    where = " AND ".join(f"(title LIKE :{k} OR track_artist LIKE :{k} OR artist LIKE :{k})" for k in params)
    try:
        # the waiting tracks first: one that is caught up between the two reads
        # is then found twice, never missed
        waiting = _dirty_ids(conn, tokens)
        hits = [r[0] for r in _in_one(
            conn, "rowid", f"FROM {TABLE} WHERE {where} AND rowid NOT IN (SELECT track_id FROM {_DIRTY})", params)]
    except Exception as exc:  # noqa: BLE001 - fall back, never fail a search
        logger.debug("songs search index read failed: %s", exc)
        return None
    return sorted({int(i) for i in hits}.union(waiting))


def _dirty_ids(conn, needles: Sequence[str]) -> List[int]:
    """Dirty tracks (index row stale or missing) that hold every one of the
    folded ``needles`` in their title, credit or album artist, folded as they
    are now. Read from the dirty table outward: joined the other way round
    sqlite walked every album to find them."""
    out = []
    for track_id, *texts in _in_one(
            conn, "t.id, t.title, t.track_artist, ar.name",
            f"""FROM {_DIRTY} d
              CROSS JOIN lib2_tracks t ON t.id = d.track_id
              CROSS JOIN lib2_albums al ON al.id = t.album_id
              LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id"""):
        held = [fold(x) for x in texts]
        if all(any(n in h for h in held) for n in needles):
            out.append(int(track_id))
    return out


# fts5 keeps its own copy of every row in this table (id, then c0..c2 in the
# order of _COLUMNS), part of its documented on-disk format. a scan of it is
# a plain table read: LIKE in C with ESCAPE, which the fts table's own LIKE
# cannot take, and about 3x faster than a full scan through the fts module
_CONTENT = f"{TABLE}_content"


def ready(conn) -> bool:
    """The index has been filled once (dirty tracks may still be pending)."""
    return _ready(conn)


def like_pattern(folded_query: str) -> str:
    """``%folded_query%`` with LIKE's own characters escaped (ESCAPE '\\'):
    a typed ``%`` or ``_`` is a letter, not a wildcard."""
    escaped = folded_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def register_fold(conn) -> None:
    """``norm_text``, which ``queries._fold_sql`` calls for non-ascii values."""
    from core.text.normalize import normalize_for_comparison
    conn.create_function("norm_text", 1, lambda x: normalize_for_comparison(x) if x else "",
                         deterministic=True)


def _match_columns(alias: str) -> str:
    return " OR ".join(f"{alias}.c{i} LIKE :like ESCAPE '\\'" for i in range(len(_COLUMNS)))


def indexed_match_sql(id_expr: str) -> str:
    """Per row: ``id_expr`` is a track whose index row is current and holds
    ``:like`` (a ``like_pattern``). Dirty tracks answer through
    ``dirty_matches`` instead. A rowid lookup, so it fits an ordered walk."""
    return (f"({id_expr} NOT IN (SELECT track_id FROM {_DIRTY})"
            f" AND EXISTS (SELECT 1 FROM {_CONTENT} s WHERE s.id = {id_expr}"
            f" AND ({_match_columns('s')})))")


def dirty_matches(conn, folded_query: str) -> List[int]:
    """Dirty tracks that hold the whole folded query: what ``indexed_ids``
    leaves out."""
    return _dirty_ids(conn, [folded_query])


def indexed_ids(conn, folded_query: str, limit: Optional[int] = None) -> Optional[List[int]]:
    """Tracks whose current index row holds the folded query, in no order,
    at most ``limit``; dirty tracks are left to ``dirty_matches``. None when
    the index is not built (or unreadable): the caller folds live instead.

    Three plain characters or more read the trigram index. Shorter, or
    holding a LIKE character, scans the index's folded copy: one C pass, no
    python per row, where the live fold ran three python calls per track."""
    if not folded_query or not _ready(conn):
        return None
    cap = f" LIMIT {int(limit)}" if limit is not None else ""
    try:
        if len(folded_query) >= 3 and "%" not in folded_query and "_" not in folded_query:
            rows = _in_one(
                conn, "id", f"""FROM (SELECT rowid AS id FROM {TABLE}
                     WHERE (title LIKE :like OR track_artist LIKE :like OR artist LIKE :like)
                       AND rowid NOT IN (SELECT track_id FROM {_DIRTY}){cap})""",
                {"like": f"%{folded_query}%"})
        else:
            rows = _in_one(
                conn, "id", f"""FROM (SELECT s.id FROM {_CONTENT} s
                     WHERE ({_match_columns('s')})
                       AND s.id NOT IN (SELECT track_id FROM {_DIRTY}){cap})""",
                {"like": like_pattern(folded_query)})
    except Exception as exc:  # noqa: BLE001 - fall back, never fail a search
        logger.debug("songs search index read failed: %s", exc)
        return None
    return [int(r[0]) for r in rows]


_ROW = "t.id, t.title, t.track_artist, ar.name"
_ROW_FROM = ("FROM lib2_tracks t "
             "JOIN lib2_albums al ON al.id = t.album_id "
             "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id")


def _rows_for(conn, track_ids: List[int]) -> List[List[Any]]:
    return _in_one(conn, _ROW, f"{_ROW_FROM} WHERE t.id IN (SELECT value FROM json_each(?))",
                   (json.dumps(track_ids),))


def _write(conn, rows) -> None:
    folded: Dict[str, List[str]] = {str(int(r[0])): [fold(x) for x in r[1:4]] for r in rows}
    conn.execute(
        f"INSERT INTO {TABLE}(rowid, title, track_artist, artist) "
        "SELECT CAST(key AS INTEGER), json_extract(value, '$[0]'), json_extract(value, '$[1]'), "
        "json_extract(value, '$[2]') FROM json_each(?)",
        (json.dumps(folded),))


def _rows_after(conn, last_id: int) -> List[List[Any]]:
    return _in_one(conn, "id, title, credit, artist",
                   "FROM (SELECT t.id, t.title, t.track_artist AS credit, ar.name AS artist "
                   f"{_ROW_FROM} WHERE t.id > ? ORDER BY t.id LIMIT {_BATCH})", (int(last_id),))


def rebuild(database) -> bool:
    """Fill the index from the whole catalogue, a batch per transaction.

    It used to be one transaction over the whole catalogue: on a 300k-track
    library the write lock was held for the entire build and downloads,
    scans and wishlist writes timed out on it. The index reads as unbuilt
    (searches answer live) until the last batch lands. Changes made while it
    runs stay dirty and are caught up by ``flush``."""
    conn = database._get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"UPDATE {_STATE} SET built = 0 WHERE id = 1")
        conn.execute(f"DELETE FROM {_DIRTY}")
        conn.execute(f"DELETE FROM {TABLE}")
        conn.commit()
        last_id = 0
        while True:
            conn.execute("BEGIN IMMEDIATE")
            rows = _rows_after(conn, last_id)
            if not rows:
                conn.execute(f"UPDATE {_STATE} SET built = 1 WHERE id = 1")
                conn.commit()
                return True
            _write(conn, rows)
            conn.commit()
            last_id = max(int(r[0]) for r in rows)
            time.sleep(_PAUSE_SECONDS)
    except Exception as exc:  # noqa: BLE001
        if conn.in_transaction:
            conn.rollback()
        logger.warning("songs search index build failed: %s", exc)
        return False
    finally:
        conn.close()


def flush(database) -> int:
    """Catch the index up with every dirty track, a batch per transaction.
    Each batch reads, rewrites and clears its tracks under one write lock,
    so a change landing meanwhile is never cleared unseen."""
    done = 0
    while True:
        conn = database._get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            ids = [int(r[0]) for r in _in_one(
                conn, "track_id", f"FROM (SELECT track_id FROM {_DIRTY} LIMIT {_BATCH})")]
            if not ids:
                conn.rollback()
                return done
            marks = json.dumps(ids)
            conn.execute(f"DELETE FROM {TABLE} WHERE rowid IN (SELECT value FROM json_each(?))", (marks,))
            _write(conn, _rows_for(conn, ids))
            conn.execute(f"DELETE FROM {_DIRTY} WHERE track_id IN (SELECT value FROM json_each(?))", (marks,))
            conn.commit()
            done += len(ids)
            if len(ids) < _BATCH:
                return done
        except Exception as exc:  # noqa: BLE001
            if conn.in_transaction:
                conn.rollback()
            logger.debug("songs search index catch-up failed: %s", exc)
            return done
        finally:
            conn.close()
        time.sleep(_PAUSE_SECONDS)


_worker_lock = threading.Lock()
_worker_running = False
#: the test suite turns this off: a thread outliving its test's database would
#: write into the next one. tests build and flush the index directly.
BACKGROUND = True


def refresh_in_background(database) -> None:
    """Build the index if it was never built, else catch it up. One worker at
    a time; a search never waits for it."""
    global _worker_running
    if not BACKGROUND:
        return
    with _worker_lock:
        if _worker_running:
            return
        _worker_running = True

    def _run():
        global _worker_running
        try:
            conn = database._get_connection()
            try:
                ready = _ready(conn)
                dirty = conn.execute(f"SELECT 1 FROM {_DIRTY} LIMIT 1").fetchone() is not None
            finally:
                conn.close()
            if not ready:
                if rebuild(database):
                    logger.info("songs search index built")
            elif dirty:
                flush(database)
        except Exception as exc:  # noqa: BLE001
            logger.debug("songs search index refresh failed: %s", exc)
        finally:
            with _worker_lock:
                _worker_running = False

    threading.Thread(target=_run, name="lib2-song-search", daemon=True).start()
