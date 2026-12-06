"""Write-through for UI metadata edits (``lib2_metadata_overrides`` -> audio files, Phase 11).

When a user edits metadata in the Library UI (track, album/release_group, or artist),
this module:
1. Maps the override field names to their canonical audio tag fields.
2. Supports Phase 7 side-by-side preview (``preview_override_write_through``).
3. Applies the changes atomically via Phase 7 ``apply_batch_tag_changes`` so the
   edit is one-click undoable via ``undo_tag_batch``.
4. Auto-locks each edited field on each affected file via Phase 6 ``field_locks``
   so no background enrichment, repair job, or re-tag overwrites the user's edit.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.override_write_through")

# Map (entity_type, override_field_name) -> audio tag field name.
_TRACK_FIELD_MAP: Dict[str, str] = {
    "title": "title",
    "artist": "artist",
    "artist_name": "artist",
    "album": "album",
    "album_title": "album",
    "album_artist": "album_artist",
    "date": "date",
    "release_date": "date",
    "year": "date",
    "genre": "genre",
    "genres": "genre",
    "track_number": "track_number",
    "disc_number": "disc_number",
    "bpm": "bpm",
    "key": "key",
    "mood": "mood",
    "lyrics": "lyrics",
    "synced_lyrics": "synced_lyrics",
    "isrc": "isrc",
    "copyright": "copyright",
    "composer": "composer",
    "conductor": "conductor",
    "lyricist": "lyricist",
    "remixer": "remixer",
    "producer": "producer",
    "engineer": "engineer",
    "mixer": "mixer",
    "arranger": "arranger",
    "label": "label",
    "explicit": "explicit",
    "work": "work",
    "movement": "movement",
    "grouping": "grouping",
    "language": "language",
    "original_date": "originaldate",
    "originaldate": "originaldate",
}

_ALBUM_FIELD_MAP: Dict[str, str] = {
    "title": "album",
    "album_title": "album",
    "artist_name": "album_artist",
    "album_artist": "album_artist",
    "release_date": "date",
    "date": "date",
    "year": "date",
    "release_year": "date",
    "label": "label",
    "genre": "genre",
    "genres": "genre",
    "album_type": "releasetype",
    "releasetype": "releasetype",
    "catalognumber": "catalognumber",
    "barcode": "barcode",
    "releasecountry": "releasecountry",
    "original_date": "originaldate",
    "originaldate": "originaldate",
    "originalalbum": "originalalbum",
    "compilation": "compilation",
}

_ARTIST_FIELD_MAP: Dict[str, str] = {
    "name": "album_artist",
    "sort_name": "albumartistsort",
}


def map_override_fields(entity_type: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Translate UI override field names into audio tag field names."""
    etype = str(entity_type or "").strip().lower()
    if etype == "track":
        fmap = _TRACK_FIELD_MAP
    elif etype in ("album", "release_group"):
        fmap = _ALBUM_FIELD_MAP
    elif etype == "artist":
        fmap = _ARTIST_FIELD_MAP
    else:
        return {}

    mapped: Dict[str, Any] = {}
    for k, v in (values or {}).items():
        tag_key = fmap.get(str(k or "").strip().lower())
        if tag_key and v is not None:
            mapped[tag_key] = v
    return mapped


def _table_exists(conn: Any, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _resolve_entity_files(
    conn: Any,
    entity_type: str,
    entity_id: int,
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> List[Tuple[int, str]]:
    """Return ``[(track_id, absolute_file_path), ...]`` for existing files on disk."""
    if not _table_exists(conn, "lib2_track_files") or not _table_exists(conn, "lib2_tracks"):
        return []
    etype = str(entity_type or "").strip().lower()
    rows = []
    if etype == "track":
        rows = conn.execute(
            "SELECT track_id, path FROM lib2_track_files WHERE track_id = ? AND path IS NOT NULL",
            (int(entity_id),),
        ).fetchall()
    elif etype in ("album", "release_group"):
        rows = conn.execute(
            """
            SELECT tf.track_id, tf.path
            FROM lib2_track_files tf
            JOIN lib2_tracks t ON t.id = tf.track_id
            WHERE t.album_id = ? AND tf.path IS NOT NULL
            ORDER BY t.id ASC
            """,
            (int(entity_id),),
        ).fetchall()
    elif etype == "artist":
        if _table_exists(conn, "lib2_albums"):
            rows = conn.execute(
                """
                SELECT tf.track_id, tf.path
                FROM lib2_track_files tf
                JOIN lib2_tracks t ON t.id = tf.track_id
                LEFT JOIN lib2_albums a ON a.id = t.album_id
                WHERE (t.artist_id = ? OR a.artist_id = ?) AND tf.path IS NOT NULL
                ORDER BY t.id ASC
                """,
                (int(entity_id), int(entity_id)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT tf.track_id, tf.path
                FROM lib2_track_files tf
                JOIN lib2_tracks t ON t.id = tf.track_id
                WHERE t.artist_id = ? AND tf.path IS NOT NULL
                ORDER BY t.id ASC
                """,
                (int(entity_id),),
            ).fetchall()

    resolved: List[Tuple[int, str]] = []
    for tid, raw_path in rows:
        fp = resolve_path(raw_path) if resolve_path else raw_path
        if fp and os.path.isfile(fp):
            resolved.append((int(tid), fp))
    return resolved


def build_override_file_specs(
    conn: Any,
    entity_type: str,
    entity_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> List[Dict[str, Any]]:
    tag_fields = map_override_fields(entity_type, values)
    if not tag_fields:
        return []
    files = _resolve_entity_files(conn, entity_type, entity_id, resolve_path=resolve_path)
    return [
        {"track_id": tid, "file_path": fp, "fields": dict(tag_fields)}
        for tid, fp in files
    ]


def preview_override_write_through(
    conn: Any,
    entity_type: str,
    entity_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> List[Dict[str, Any]]:
    """Return Phase 7 side-by-side tag diffs for a UI metadata edit without writing."""
    from core.metadata.tag_history import preview_batch_tag_changes
    specs = build_override_file_specs(conn, entity_type, entity_id, values, resolve_path=resolve_path)
    if not specs:
        return []
    return preview_batch_tag_changes(specs, conn=conn)


def apply_override_write_through(
    conn: Any,
    entity_type: str,
    entity_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
    auto_lock: bool = True,
) -> Dict[str, Any]:
    """Write UI metadata edits through to audio files via Phase 7 (undoable batch)
    and auto-lock every edited field via Phase 6."""
    from core.metadata import field_locks as FL
    from core.metadata.tag_history import apply_batch_tag_changes

    specs = build_override_file_specs(conn, entity_type, entity_id, values, resolve_path=resolve_path)
    if not specs:
        return {
            "applied_files": 0,
            "changed_fields": 0,
            "batch_id": None,
            "locked_fields": [],
            "errors": [],
        }

    res = apply_batch_tag_changes(
        conn,
        specs,
        label=f"UI edit ({entity_type} #{entity_id})",
        force_locked=True,  # deliberate user UI edit updates the file and re-locks
    )

    locked: List[str] = []
    if auto_lock and res.get("success"):
        for spec in specs:
            fp = spec["file_path"]
            tid = spec.get("track_id")
            for fname in spec["fields"].keys():
                canon = FL.canonical_field_name(fname)
                if FL.lock_field(conn, fp, canon, track_id=tid, reason="ui_edit"):
                    if canon not in locked:
                        locked.append(canon)

    return {
        "applied_files": int(res.get("applied_files") or 0),
        "changed_fields": int(res.get("changed_fields") or 0),
        "batch_id": res.get("batch_id"),
        "locked_fields": sorted(locked),
        "errors": list(res.get("errors") or []),
    }


def unlock_cleared_override(
    conn: Any,
    entity_type: str,
    entity_id: int,
    field_name: str,
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> int:
    """Release Phase 6 field locks when a user clears a UI metadata override."""
    from core.metadata import field_locks as FL

    mapped = map_override_fields(entity_type, {field_name: "x"})
    if not mapped:
        return 0
    tag_field = next(iter(mapped.keys()))
    files = _resolve_entity_files(conn, entity_type, entity_id, resolve_path=resolve_path)
    unlocked = 0
    for _tid, fp in files:
        if FL.unlock_field(conn, fp, tag_field):
            unlocked += 1
    return unlocked


__all__ = [
    "map_override_fields",
    "build_override_file_specs",
    "preview_override_write_through",
    "apply_override_write_through",
    "unlock_cleared_override",
]
