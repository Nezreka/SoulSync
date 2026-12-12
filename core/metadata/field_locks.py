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
# Stores (timestamp, generation, by_path_map, by_track_id_map).
_CACHE: Dict[str, Tuple[float, int, Dict[str, FrozenSet[str]], Dict[int, FrozenSet[str]]]] = {}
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


def _all_locks_maps(
    conn: Any = None,
) -> Tuple[Dict[str, FrozenSet[str]], Dict[int, FrozenSet[str]]]:
    owned = conn is None
    try:
        conn = _open_conn() if owned else conn
    except Exception as exc:  # noqa: BLE001
        logger.debug("field_locks: no database to read: %s", exc)
        return {}, {}
    try:
        key = _db_key(conn)
        now = time.monotonic()
        hit = _CACHE.get(key)
        if hit and hit[1] == _GENERATION and now - hit[0] < _CACHE_TTL:
            return hit[2], hit[3]
        cur = conn.cursor()
        if not _schema_present(cur):
            by_path: Dict[str, FrozenSet[str]] = {}
            by_track: Dict[int, FrozenSet[str]] = {}
        else:
            rows = cur.execute(
                "SELECT file_path_key, track_id, field_name FROM lib2_field_locks"
            ).fetchall()
            path_buckets: Dict[str, set] = {}
            track_buckets: Dict[int, set] = {}
            for path_key, tid, fname in rows:
                canon = canonical_field_name(fname)
                if path_key:
                    path_buckets.setdefault(str(path_key), set()).add(canon)
                if tid is not None:
                    try:
                        track_buckets.setdefault(int(tid), set()).add(canon)
                    except (TypeError, ValueError):
                        pass
            by_path = {k: frozenset(v) for k, v in path_buckets.items()}
            by_track = {k: frozenset(v) for k, v in track_buckets.items()}
        with _CACHE_GUARD:
            _CACHE[key] = (now, _GENERATION, by_path, by_track)
        return by_path, by_track
    finally:
        if owned:
            conn.close()


def _all_locks_map(conn: Any = None) -> Dict[str, FrozenSet[str]]:
    """Backwards-compatible path-keyed lock map."""
    by_path, _by_track = _all_locks_maps(conn)
    return by_path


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


def unlock_field(
    conn: Any,
    file_path: str,
    field_name: str,
    *,
    track_id: Optional[int] = None,
) -> bool:
    pkey = canonical_path_key(file_path)
    fname = canonical_field_name(field_name)
    if (not pkey and track_id is None) or not fname:
        return False
    cur = conn.cursor()
    if not _schema_present(cur):
        return False
    if track_id is not None and pkey:
        cur.execute(
            "DELETE FROM lib2_field_locks WHERE (track_id = ? OR file_path_key = ?) AND field_name = ?",
            (int(track_id), pkey, fname),
        )
    elif track_id is not None:
        cur.execute(
            "DELETE FROM lib2_field_locks WHERE track_id = ? AND field_name = ?",
            (int(track_id), fname),
        )
    else:
        cur.execute(
            "DELETE FROM lib2_field_locks WHERE file_path_key = ? AND field_name = ?",
            (pkey, fname),
        )
    removed = cur.rowcount > 0
    if removed:
        invalidate()
    return removed


def move_file_locks(
    conn: Any,
    old_path: Optional[str],
    new_path: str,
    *,
    track_id: Optional[int] = None,
) -> int:
    """Migrate field locks (and undo history paths) when a file moves on disk
    (Reorganize, quality upgrade, or format change)."""
    new_key = canonical_path_key(new_path)
    old_key = canonical_path_key(old_path) if old_path else ""
    if not new_key:
        return 0
    cur = conn.cursor()
    moved = 0
    if _schema_present(cur):
        if track_id is not None and old_key and old_key != new_key:
            cur.execute(
                "UPDATE OR IGNORE lib2_field_locks SET file_path_key = ? "
                "WHERE track_id = ? OR file_path_key = ?",
                (new_key, int(track_id), old_key),
            )
            moved = cur.rowcount
            cur.execute(
                "DELETE FROM lib2_field_locks WHERE file_path_key = ? AND file_path_key != ?",
                (old_key, new_key),
            )
        elif track_id is not None:
            cur.execute(
                "UPDATE OR IGNORE lib2_field_locks SET file_path_key = ? WHERE track_id = ?",
                (new_key, int(track_id)),
            )
            moved = cur.rowcount
        elif old_key and old_key != new_key:
            cur.execute(
                "UPDATE OR IGNORE lib2_field_locks SET file_path_key = ? WHERE file_path_key = ?",
                (new_key, old_key),
            )
            moved = cur.rowcount
            cur.execute(
                "DELETE FROM lib2_field_locks WHERE file_path_key = ? AND file_path_key != ?",
                (old_key, new_key),
            )
        if moved > 0:
            invalidate()
    try:
        from core.metadata.tag_history import move_history_path
        move_history_path(conn, old_path, new_path, track_id=track_id)
    except Exception as exc:  # noqa: BLE001
        logger.debug("move_history_path skipped: %s", exc)
    return moved


def locked_fields_for_file(
    file_path: Any,
    conn: Any = None,
    *,
    track_id: Optional[int] = None,
) -> FrozenSet[str]:
    """Return locked canonical field names, looking up by ``track_id`` first
    and ``file_path`` as fallback (unioned so neither loses locks)."""
    by_path, by_track = _all_locks_maps(conn)
    found: set = set()
    if track_id is not None:
        try:
            found.update(by_track.get(int(track_id), frozenset()))
        except (TypeError, ValueError):
            pass
    pkey = canonical_path_key(file_path)
    if pkey:
        found.update(by_path.get(pkey, frozenset()))
    return frozenset(found)


def is_field_locked(
    file_path: Any,
    field_name: Any,
    conn: Any = None,
    *,
    track_id: Optional[int] = None,
) -> bool:
    fname = canonical_field_name(field_name)
    if not fname:
        return False
    return fname in locked_fields_for_file(file_path, conn=conn, track_id=track_id)


def filter_unlocked_fields(
    file_path: Any,
    fields: Dict[str, Any],
    *,
    conn: Any = None,
    locked: Optional[FrozenSet[str]] = None,
    track_id: Optional[int] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Split ``fields`` into ``(unlocked_dict, skipped_locked_keys)``."""
    held = locked if locked is not None else locked_fields_for_file(file_path, conn=conn, track_id=track_id)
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
    "move_file_locks",
    "locked_fields_for_file",
    "is_field_locked",
    "filter_unlocked_fields",
    "snapshot_locked_fields",
    "restore_locked_fields",
]
