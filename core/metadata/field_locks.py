"""Per-field tag locks: lock any field by hand and no writer ever overwrites it.

Extends SoulSync's existing album/artist locks (``core/library2/locks.py``) and
``tag_keep`` down to individual tag fields on individual files. Every tag writer
(``tag_writer``, ``enrichment.enhance_file_metadata``, ``file_tags.write_embedded_tag``,
``lyrics_tags.write_lyrics_to_file``) checks ``locked_fields_for_file`` before
mutating a file, so a locked field is never overwritten or cleared by any job,
re-tag, or re-download.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.field_locks")

LIB2_FIELD_LOCKS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_field_locks (
    file_path_key TEXT NOT NULL,
    track_id INTEGER,
    field_name TEXT NOT NULL,
    reason TEXT,
    locked_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (file_path_key, field_name)
)
"""

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_lib2_field_locks_track "
    "ON lib2_field_locks(track_id)",
)

# Normalize aliases so locking 'year' also locks 'date', 'albumartist' == 'album_artist', etc.
_FIELD_CANONICAL_ALIASES: Dict[str, str] = {
    "year": "date",
    "release_date": "date",
    "albumartist": "album_artist",
    "album_title": "album",
    "artist_name": "album_artist",
    "track_artist": "artist",
    "genres": "genre",
    "original_date": "originaldate",
    "initialkey": "key",
    "movementname": "movement",
    "albumartists": "album_artists",
    "itunesadvisory": "explicit",
    "syncedlyrics": "synced_lyrics",
    "unsyncedlyrics": "lyrics",
    "publisher": "label",
    "musicbrainz_albumid": "musicbrainz_release_id",
    "musicbrainz_trackid": "musicbrainz_recording_id",
    "musicbrainz_artistid": "musicbrainz_artist_id",
    "musicbrainz_work_id": "musicbrainz_workid",
}

# Small in-memory cache keyed by DB identity so hot tag-write paths don't hit SQLite per field.
_CACHE: Dict[str, Tuple[float, int, Dict[str, FrozenSet[str]]]] = {}
_CACHE_TTL = 20.0
_GENERATION = 0
_CACHE_GUARD = threading.Lock()


def canonical_field_name(name: Any) -> str:
    key = str(name or "").strip().lower()
    return _FIELD_CANONICAL_ALIASES.get(key, key)


def canonical_path_key(file_path: Any) -> str:
    if not file_path:
        return ""
    try:
        return os.path.normcase(os.path.realpath(str(file_path)))
    except (TypeError, ValueError, OSError):
        return os.path.normcase(str(file_path))


def invalidate() -> None:
    global _GENERATION
    with _CACHE_GUARD:
        _GENERATION += 1
        _CACHE.clear()


def _db_key(conn: Any) -> str:
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
        return str(row[2] or id(conn))
    except Exception:  # noqa: BLE001
        return str(id(conn))


def _open_conn():
    from database.music_database import get_database
    return get_database()._get_connection()


def _schema_present(cursor: Any) -> bool:
    names = {
        row[0]
        for row in cursor.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index')"
        ).fetchall()
    }
    return "lib2_field_locks" in names and "idx_lib2_field_locks_track" in names


def ensure_field_locks_schema(cursor: Any) -> None:
    if _schema_present(cursor):
        return
    cursor.execute(LIB2_FIELD_LOCKS_DDL)
    for sql in _INDEXES:
        cursor.execute(sql)


def _all_locks_map(conn: Any = None) -> Dict[str, FrozenSet[str]]:
    owned = conn is None
    try:
        conn = _open_conn() if owned else conn
    except Exception as exc:  # noqa: BLE001
        logger.debug("field_locks: no database to read: %s", exc)
        return {}
    try:
        key = _db_key(conn)
        now = time.monotonic()
        hit = _CACHE.get(key)
        if hit and hit[1] == _GENERATION and now - hit[0] < _CACHE_TTL:
            return hit[2]
        cur = conn.cursor()
        if not _schema_present(cur):
            found: Dict[str, FrozenSet[str]] = {}
        else:
            rows = cur.execute("SELECT file_path_key, field_name FROM lib2_field_locks").fetchall()
            buckets: Dict[str, set] = {}
            for path_key, fname in rows:
                buckets.setdefault(str(path_key), set()).add(canonical_field_name(fname))
            found = {k: frozenset(v) for k, v in buckets.items()}
        with _CACHE_GUARD:
            _CACHE[key] = (now, _GENERATION, found)
        return found
    finally:
        if owned:
            conn.close()


def lock_field(
    conn: Any,
    file_path: str,
    field_name: str,
    *,
    track_id: Optional[int] = None,
    reason: str = "manual",
) -> bool:
    pkey = canonical_path_key(file_path)
    fname = canonical_field_name(field_name)
    if not pkey or not fname:
        return False
    cur = conn.cursor()
    ensure_field_locks_schema(cur)
    cur.execute(
        """
        INSERT INTO lib2_field_locks (file_path_key, track_id, field_name, reason, locked_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(file_path_key, field_name) DO UPDATE SET
            track_id = COALESCE(excluded.track_id, lib2_field_locks.track_id),
            reason = excluded.reason,
            locked_at = CURRENT_TIMESTAMP
        """,
        (pkey, int(track_id) if track_id is not None else None, fname, reason),
    )
    invalidate()
    return True


def unlock_field(conn: Any, file_path: str, field_name: str) -> bool:
    pkey = canonical_path_key(file_path)
    fname = canonical_field_name(field_name)
    if not pkey or not fname:
        return False
    cur = conn.cursor()
    if not _schema_present(cur):
        return False
    cur.execute(
        "DELETE FROM lib2_field_locks WHERE file_path_key = ? AND field_name = ?",
        (pkey, fname),
    )
    removed = cur.rowcount > 0
    if removed:
        invalidate()
    return removed


def locked_fields_for_file(file_path: Any, conn: Any = None) -> FrozenSet[str]:
    pkey = canonical_path_key(file_path)
    if not pkey:
        return frozenset()
    return _all_locks_map(conn).get(pkey, frozenset())


def is_field_locked(file_path: Any, field_name: Any, conn: Any = None) -> bool:
    fname = canonical_field_name(field_name)
    if not fname:
        return False
    return fname in locked_fields_for_file(file_path, conn=conn)


def filter_unlocked_fields(
    file_path: Any,
    fields: Dict[str, Any],
    *,
    conn: Any = None,
    locked: Optional[FrozenSet[str]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Split ``fields`` into ``(unlocked_dict, skipped_locked_keys)``."""
    held = locked if locked is not None else locked_fields_for_file(file_path, conn=conn)
    if not held:
        return dict(fields), []
    allowed: Dict[str, Any] = {}
    skipped: List[str] = []
    for key, val in fields.items():
        if canonical_field_name(key) in held:
            skipped.append(key)
        else:
            allowed[key] = val
    return allowed, skipped


def snapshot_locked_fields(audio_file: Any, symbols: Any, locked_fields: Iterable[str]) -> Dict[str, List[str]]:
    """Capture the current embedded values of every locked field before a clear/rewrite.

    Empty fields are recorded as ``[]`` so ``restore_locked_fields`` can remove any
    value a writer tried to backfill into a locked-empty field.
    """
    from core.metadata import tagfields
    snap: Dict[str, List[str]] = {}
    for raw_name in locked_fields or ():
        fname = canonical_field_name(raw_name)
        if not fname or fname == "cover_art" or fname not in tagfields.FIELDS:
            continue
        snap[fname] = tagfields.read(audio_file, symbols, fname)
    return snap


def restore_locked_fields(audio_file: Any, symbols: Any, snapshot: Dict[str, List[str]]) -> int:
    """Re-apply snapshotted locked field values AFTER a writer finishes, guaranteeing
    no writer can overwrite or backfill a locked field."""
    from core.metadata import tagfields
    restored = 0
    for fname, vals in (snapshot or {}).items():
        if vals:
            if tagfields.write(audio_file, symbols, fname, vals):
                restored += 1
        else:
            if tagfields.remove(audio_file, symbols, fname):
                restored += 1
    return restored


__all__ = [
    "canonical_field_name",
    "canonical_path_key",
    "invalidate",
    "ensure_field_locks_schema",
    "lock_field",
    "unlock_field",
    "locked_fields_for_file",
    "is_field_locked",
    "filter_unlocked_fields",
    "snapshot_locked_fields",
    "restore_locked_fields",
]
