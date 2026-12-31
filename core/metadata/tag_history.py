"""Preview, selective apply, and one-click batch undo for music tag writes (Phase 7).

Provides:
- Side-by-side before/after diff per file across every field in ``tagfields.FIELDS``
  plus cover art, annotated with per-field lock status.
- Selective apply (apply all fields or a user-selected subset), holding the
  per-file lock and ``in_flight`` import registry so background watchers and
  Reorganize never race with a batch tag write.
- Persistent music file history (``lib2_music_tag_batches``,
  ``lib2_music_tag_changes``, ``lib2_music_cover_backups``) enabling one-click
  batch undo that restores exact prior tag values, removes newly added fields,
  and restores or clears embedded cover art atomically.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.tag_history")

LIB2_MUSIC_TAG_BATCHES_DDL = """
CREATE TABLE IF NOT EXISTS lib2_music_tag_batches (
    batch_id TEXT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT '',
    file_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    undone_at TIMESTAMP
)
"""

LIB2_MUSIC_TAG_CHANGES_DDL = """
CREATE TABLE IF NOT EXISTS lib2_music_tag_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    track_id INTEGER,
    file_path TEXT NOT NULL,
    field_name TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

DEFAULT_MAX_HISTORY_BATCHES = 20
DEFAULT_MAX_HISTORY_AGE_DAYS = 30

LIB2_MUSIC_COVER_BLOBS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_music_cover_blobs (
    sha256 TEXT PRIMARY KEY,
    mime TEXT,
    data BLOB NOT NULL
)
"""

LIB2_MUSIC_COVER_BACKUPS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_music_cover_backups (
    batch_id TEXT NOT NULL,
    track_id INTEGER,
    file_path TEXT NOT NULL,
    mime TEXT,
    data BLOB,
    had_cover INTEGER NOT NULL DEFAULT 0,
    blob_sha256 TEXT,
    PRIMARY KEY (batch_id, file_path)
)
"""

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_lib2_music_tag_changes_batch "
    "ON lib2_music_tag_changes(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_music_tag_changes_track "
    "ON lib2_music_tag_changes(track_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_music_cover_backups_blob "
    "ON lib2_music_cover_backups(blob_sha256)",
)


def _schema_present(cursor: Any) -> bool:
    names = {
        row[0]
        for row in cursor.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index')"
        ).fetchall()
    }
    return {
        "lib2_music_tag_batches",
        "lib2_music_tag_changes",
        "lib2_music_cover_backups",
        "idx_lib2_music_tag_changes_batch",
    } <= names


def ensure_tag_history_schema(cursor: Any) -> None:
    if not _schema_present(cursor):
        cursor.execute(LIB2_MUSIC_TAG_BATCHES_DDL)
        cursor.execute(LIB2_MUSIC_TAG_CHANGES_DDL)
        cursor.execute(LIB2_MUSIC_COVER_BLOBS_DDL)
        cursor.execute(LIB2_MUSIC_COVER_BACKUPS_DDL)
        for sql in _INDEXES:
            cursor.execute(sql)
        return
    # Ensure content-addressed blob table and upgraded columns exist.
    cursor.execute(LIB2_MUSIC_COVER_BLOBS_DDL)
    cols = {
        str(r[1]).lower()
        for r in cursor.execute("PRAGMA table_info(lib2_music_cover_backups)").fetchall()
    }
    if "track_id" not in cols:
        cursor.execute("ALTER TABLE lib2_music_cover_backups ADD COLUMN track_id INTEGER")
    if "blob_sha256" not in cols:
        cursor.execute("ALTER TABLE lib2_music_cover_backups ADD COLUMN blob_sha256 TEXT")
    for sql in _INDEXES:
        cursor.execute(sql)


def _store_cover_backup(
    cur: Any,
    batch_id: str,
    track_id: Optional[int],
    file_path: str,
    mime: Optional[str],
    data: Optional[bytes],
    had_cover: int,
) -> None:
    """Store each distinct cover image once in ``lib2_music_cover_blobs`` keyed by
    SHA-256 and point the per-file backup row at it (never duplicating BLOBs per file)."""
    blob_sha: Optional[str] = None
    if data:
        blob_sha = hashlib.sha256(data).hexdigest()
        cur.execute(
            "INSERT OR IGNORE INTO lib2_music_cover_blobs (sha256, mime, data) VALUES (?, ?, ?)",
            (blob_sha, mime, data),
        )
    cur.execute(
        """
        INSERT OR IGNORE INTO lib2_music_cover_backups
            (batch_id, track_id, file_path, mime, data, had_cover, blob_sha256)
        VALUES (?, ?, ?, ?, NULL, ?, ?)
        """,
        (batch_id, track_id, file_path, mime, int(had_cover), blob_sha),
    )


def _history_retention_limits(
    max_batches: Optional[int] = None,
    max_age_days: Optional[int] = None,
) -> Tuple[int, int]:
    if max_batches is None or max_age_days is None:
        try:
            from core.metadata.common import get_config_manager
            cfg = get_config_manager()
            if max_batches is None:
                raw_b = cfg.get("metadata_enhancement.tag_history_max_batches", DEFAULT_MAX_HISTORY_BATCHES)
                max_batches = DEFAULT_MAX_HISTORY_BATCHES if raw_b is None else int(raw_b)
            if max_age_days is None:
                raw_d = cfg.get("metadata_enhancement.tag_history_max_age_days", DEFAULT_MAX_HISTORY_AGE_DAYS)
                max_age_days = DEFAULT_MAX_HISTORY_AGE_DAYS if raw_d is None else int(raw_d)
        except Exception:  # noqa: BLE001
            if max_batches is None:
                max_batches = DEFAULT_MAX_HISTORY_BATCHES
            if max_age_days is None:
                max_age_days = DEFAULT_MAX_HISTORY_AGE_DAYS
    return max(0, int(max_batches)), max(0, int(max_age_days))


def prune_tag_history(
    conn: Any,
    *,
    max_batches: Optional[int] = None,
    max_age_days: Optional[int] = None,
) -> Dict[str, int]:
    """Prune old tag history batches (keeping the newest ``max_batches`` within
    ``max_age_days``) and delete any orphan cover blobs no longer referenced."""
    cur = conn.cursor()
    if not _schema_present(cur):
        return {"pruned_batches": 0, "pruned_blobs": 0}
    keep_batches, keep_days = _history_retention_limits(max_batches, max_age_days)

    to_delete: Set[str] = set()
    if keep_days > 0:
        old_rows = cur.execute(
            "SELECT batch_id FROM lib2_music_tag_batches "
            "WHERE created_at < datetime('now', ?)",
            (f"-{keep_days} days",),
        ).fetchall()
        to_delete.update(str(r[0]) for r in old_rows)

    if keep_batches > 0:
        all_rows = cur.execute(
            "SELECT batch_id FROM lib2_music_tag_batches ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
        for r in all_rows[keep_batches:]:
            to_delete.add(str(r[0]))

    pruned_batches = 0
    if to_delete:
        ids = list(to_delete)
        ph = ",".join("?" for _ in ids)
        cur.execute(f"DELETE FROM lib2_music_tag_changes WHERE batch_id IN ({ph})", ids)
        cur.execute(f"DELETE FROM lib2_music_cover_backups WHERE batch_id IN ({ph})", ids)
        cur.execute(f"DELETE FROM lib2_music_tag_batches WHERE batch_id IN ({ph})", ids)
        pruned_batches = len(ids)

    pruned_blobs = 0
    has_blobs = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_music_cover_blobs'"
    ).fetchone() is not None
    if has_blobs:
        cols = {
            str(r[1]).lower()
            for r in cur.execute("PRAGMA table_info(lib2_music_cover_backups)").fetchall()
        }
        if "blob_sha256" in cols:
            cur.execute(
                "DELETE FROM lib2_music_cover_blobs "
                "WHERE sha256 NOT IN ("
                "SELECT DISTINCT blob_sha256 FROM lib2_music_cover_backups WHERE blob_sha256 IS NOT NULL"
                ")"
            )
            pruned_blobs = int(cur.rowcount or 0)

    return {"pruned_batches": pruned_batches, "pruned_blobs": pruned_blobs}


def move_history_path(
    conn: Any,
    old_path: Optional[str],
    new_path: str,
    *,
    track_id: Optional[int] = None,
) -> int:
    """Update recorded ``file_path`` in undo history when a file moves on disk."""
    if not new_path:
        return 0
    cur = conn.cursor()
    if not _schema_present(cur):
        return 0
    updated = 0
    if track_id is not None and old_path and old_path != new_path:
        cur.execute(
            "UPDATE lib2_music_tag_changes SET file_path = ? WHERE track_id = ? OR file_path = ?",
            (new_path, int(track_id), old_path),
        )
        updated += cur.rowcount
        cols = {
            str(r[1]).lower()
            for r in cur.execute("PRAGMA table_info(lib2_music_cover_backups)").fetchall()
        }
        if "track_id" in cols:
            cur.execute(
                "UPDATE OR IGNORE lib2_music_cover_backups SET file_path = ? WHERE track_id = ? OR file_path = ?",
                (new_path, int(track_id), old_path),
            )
        else:
            cur.execute(
                "UPDATE OR IGNORE lib2_music_cover_backups SET file_path = ? WHERE file_path = ?",
                (new_path, old_path),
            )
    elif track_id is not None:
        cur.execute(
            "UPDATE lib2_music_tag_changes SET file_path = ? WHERE track_id = ?",
            (new_path, int(track_id)),
        )
        updated += cur.rowcount
    elif old_path and old_path != new_path:
        cur.execute(
            "UPDATE lib2_music_tag_changes SET file_path = ? WHERE file_path = ?",
            (new_path, old_path),
        )
        updated += cur.rowcount
        cur.execute(
            "UPDATE OR IGNORE lib2_music_cover_backups SET file_path = ? WHERE file_path = ?",
            (new_path, old_path),
        )
    return updated


def _cover_fingerprint(data: Optional[bytes]) -> Optional[Dict[str, Any]]:
    if not data:
        return None
    from core.metadata.cover_art import image_size, sniff_image_mime
    w, h = image_size(data)
    return {
        "sha1": hashlib.sha1(data).hexdigest(),
        "bytes": len(data),
        "width": w,
        "height": h,
        "mime": sniff_image_mime(data) or "image/jpeg",
    }


def _extract_cover_bytes(file_path: str) -> Tuple[Optional[bytes], Optional[str]]:
    import base64
    from core.metadata.art_apply import extract_embedded_art
    from core.metadata.common import get_mutagen_symbols
    from core.metadata.cover_art import sniff_image_mime

    data = extract_embedded_art(file_path)
    if data:
        return data, sniff_image_mime(data) or "image/jpeg"
    symbols = get_mutagen_symbols()
    if symbols and os.path.isfile(file_path):
        try:
            audio = symbols.File(file_path)
            if audio is not None and audio.tags is not None and "metadata_block_picture" in audio.tags:
                raw = audio.tags["metadata_block_picture"][0]
                pic = symbols.Picture(base64.b64decode(raw))
                if pic.data:
                    return bytes(pic.data), pic.mime or sniff_image_mime(pic.data) or "image/jpeg"
        except Exception as exc:  # noqa: BLE001
            logger.debug("metadata_block_picture extract skipped for %s: %s", file_path, exc)
    return None, None


def _norm_field_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v is not None and str(v) != ""]
    text = str(value)
    return [text] if text != "" else []


#: ``(field, what the file has, what would go in)`` -> None to write it, or why
#: the file keeps its own: "differs" is worth telling, anything else isn't
KeepRule = Callable[[str, List[str], List[str]], Optional[str]]


def preview_file_tag_changes(
    file_path: str,
    fields: Dict[str, Any],
    *,
    clear: Iterable[str] = (),
    cover_data: Optional[Tuple[bytes, str]] = None,
    conn: Any = None,
    track_id: Optional[int] = None,
    keep: Optional[KeepRule] = None,
) -> Dict[str, Any]:
    """Compute a side-by-side before/after diff for one audio file without mutating it.
    ``keep``: see ``KeepRule``; what it holds back shows as "kept"."""
    from core.metadata import field_locks as FL
    from core.metadata import tagfields as TF
    from core.metadata.common import get_mutagen_symbols

    if not file_path or not os.path.isfile(file_path):
        return {"file_path": file_path, "available": False, "error": "File not found", "changes": [], "cover_change": None}

    symbols = get_mutagen_symbols()
    if not symbols:
        return {"file_path": file_path, "available": False, "error": "Mutagen unavailable", "changes": [], "cover_change": None}

    audio = symbols.File(file_path)
    if audio is None:
        return {"file_path": file_path, "available": False, "error": "Unreadable audio file", "changes": [], "cover_change": None}

    held_locks = FL.locked_fields_for_file(file_path, conn=conn, track_id=track_id)
    changes: List[Dict[str, Any]] = []

    for raw_key, new_val in (fields or {}).items():
        canon = FL.canonical_field_name(raw_key)
        is_locked = canon in held_locks
        before_vals = TF.read(audio, symbols, canon)
        after_vals = _norm_field_list(new_val)
        changed = (not is_locked) and (before_vals != after_vals)
        kept = keep(canon, before_vals, after_vals) if changed and keep is not None else None
        changed = changed and not kept
        changes.append({
            "field": raw_key,
            "canonical": canon,
            "before": before_vals,
            "after": after_vals,
            "changed": changed,
            "locked": is_locked,
            "action": (
                "locked" if is_locked
                else "kept" if kept == "differs"
                else ("unchanged" if not changed else ("replace" if before_vals else "add"))
            ),
        })

    for raw_key in (clear or ()):
        if raw_key in (fields or {}):
            continue
        canon = FL.canonical_field_name(raw_key)
        is_locked = canon in held_locks
        before_vals = TF.read(audio, symbols, canon)
        changed = (not is_locked) and bool(before_vals)
        changes.append({
            "field": raw_key,
            "canonical": canon,
            "before": before_vals,
            "after": [],
            "changed": changed,
            "locked": is_locked,
            "action": "locked" if is_locked else ("clear" if changed else "unchanged"),
        })

    cover_change = None
    if cover_data is not None:
        is_locked = "cover_art" in held_locks
        old_bytes, _old_mime = _extract_cover_bytes(file_path)
        old_fp = _cover_fingerprint(old_bytes)
        new_fp = _cover_fingerprint(cover_data[0])
        changed = (not is_locked) and (
            (old_fp or {}).get("sha1") != (new_fp or {}).get("sha1")
        )
        cover_change = {
            "field": "cover_art",
            "before": old_fp,
            "after": new_fp,
            "changed": changed,
            "locked": is_locked,
            "action": (
                "locked" if is_locked
                else ("unchanged" if not changed else ("replace" if old_fp else "add"))
            ),
        }

    return {
        "file_path": file_path,
        "available": True,
        "changes": changes,
        "cover_change": cover_change,
    }


def preview_batch_tag_changes(file_specs: Sequence[Dict[str, Any]], *, conn: Any = None) -> List[Dict[str, Any]]:
    """Preview side-by-side changes for a batch of files."""
    out = []
    for spec in file_specs or ():
        out.append(preview_file_tag_changes(
            spec.get("file_path", ""),
            spec.get("fields") or {},
            clear=spec.get("clear") or (),
            cover_data=spec.get("cover_data"),
            conn=conn,
            track_id=spec.get("track_id"),
            keep=spec.get("keep"),
        ))
    return out


@contextmanager
def _in_flight_hold(file_path: str):
    """Best-effort hold in ``core.imports.in_flight`` so folder watchers ignore our atomic swap."""
    held = False
    try:
        from core.imports import in_flight
        in_flight.hold(file_path)
        held = True
    except Exception as exc:  # noqa: BLE001
        logger.debug("in_flight hold skipped for %s: %s", file_path, exc)
    try:
        yield
    finally:
        if held:
            try:
                from core.imports import in_flight
                in_flight.release(file_path)
            except Exception as exc:  # noqa: BLE001
                logger.debug("in_flight release skipped for %s: %s", file_path, exc)


def apply_batch_tag_changes(
    conn: Any,
    file_specs: Sequence[Dict[str, Any]],
    *,
    label: str = "Tag update",
    selected_fields: Optional[Iterable[str]] = None,
    force_locked: bool = False,
    batch_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Apply all or selected tag changes across a batch of files and record history
    for one-click undo via ``undo_tag_batch``.

    Passing an existing ``batch_id`` appends new file changes into that batch
    (used by resumed Make it perfect runs so one-click undo reverts the whole run).
    """
    from core import tag_writer as TW
    from core.metadata import field_locks as FL
    from core.metadata import tagfields as TF
    from core.metadata.common import get_file_lock, get_mutagen_symbols

    global_selected: Optional[Set[str]] = (
        {FL.canonical_field_name(f) for f in selected_fields} if selected_fields is not None else None
    )

    reusing_batch = bool(batch_id)
    batch_id = batch_id or uuid.uuid4().hex

    applied_files = 0
    changed_fields = 0
    kept_files = 0
    skipped_locked: List[str] = []
    errors: List[str] = []
    # Collect DB rows in memory so NO SQLite write transaction is held open across file I/O.
    pending_changes: List[Tuple[str, Optional[int], str, str, str, str]] = []
    pending_covers: List[Tuple[str, Optional[int], str, Optional[str], Optional[bytes], int]] = []

    symbols = get_mutagen_symbols()
    if not symbols:
        return {"success": False, "error": "Mutagen unavailable", "batch_id": None}

    for spec in file_specs or ():
        file_path = spec.get("file_path")
        track_id = spec.get("track_id")
        raw_fields = dict(spec.get("fields") or {})
        raw_clear = list(spec.get("clear") or ())
        cover_data = spec.get("cover_data")

        spec_sel = spec.get("selected_fields")
        allowed_set: Optional[Set[str]] = (
            {FL.canonical_field_name(f) for f in spec_sel}
            if spec_sel is not None else global_selected
        )

        if allowed_set is not None:
            raw_fields = {k: v for k, v in raw_fields.items() if FL.canonical_field_name(k) in allowed_set}
            raw_clear = [k for k in raw_clear if FL.canonical_field_name(k) in allowed_set]
            if "cover_art" not in allowed_set:
                cover_data = None

        if not file_path or not os.path.isfile(file_path):
            errors.append(f"File not found: {file_path}")
            continue

        with get_file_lock(file_path), _in_flight_hold(file_path):
            audio_before = symbols.File(file_path)
            if audio_before is None:
                errors.append(f"Could not open: {file_path}")
                continue

            held_locks = (
                frozenset() if force_locked
                else FL.locked_fields_for_file(file_path, conn=conn, track_id=track_id)
            )
            to_write: Dict[str, Any] = {}
            for k, v in raw_fields.items():
                if FL.canonical_field_name(k) in held_locks:
                    skipped_locked.append(k)
                else:
                    to_write[k] = v
            to_clear = []
            for k in raw_clear:
                if FL.canonical_field_name(k) in held_locks:
                    skipped_locked.append(k)
                else:
                    to_clear.append(k)
            if cover_data is not None and "cover_art" in held_locks:
                skipped_locked.append("cover_art")
                cover_data = None

            before_map: Dict[str, List[str]] = {}
            keep = spec.get("keep")
            for k in list(to_write.keys()) + list(to_clear):
                canon = FL.canonical_field_name(k)
                held = TF.read(audio_before, symbols, canon)
                kept = keep(canon, held, _norm_field_list(to_write[k])) if keep is not None and k in to_write else None
                if kept:
                    to_write.pop(k)
                    kept_files += int(kept == "differs")
                    continue
                before_map[canon] = held

            if not to_write and not to_clear and cover_data is None:
                continue

            old_cover_bytes, old_cover_mime = (
                _extract_cover_bytes(file_path) if cover_data is not None else (None, None)
            )

            res = TW.write_tag_fields(
                file_path,
                to_write,
                cover_data=cover_data,
                clear=tuple(to_clear),
                force_locked=True,  # already filtered above with explicit conn
            )
            if not res.get("success"):
                errors.append(f"{file_path}: {res.get('error')}")
                continue

            audio_after = symbols.File(file_path)
            file_changed = False
            tid_int = int(track_id) if track_id is not None else None
            for canon, before_vals in before_map.items():
                after_vals = TF.read(audio_after, symbols, canon) if audio_after is not None else []
                if before_vals != after_vals:
                    pending_changes.append((
                        batch_id,
                        tid_int,
                        file_path,
                        canon,
                        json.dumps(before_vals),
                        json.dumps(after_vals),
                    ))
                    changed_fields += 1
                    file_changed = True

            if cover_data is not None:
                after_cover_bytes, _ = _extract_cover_bytes(file_path)
                if after_cover_bytes != old_cover_bytes:
                    pending_covers.append((
                        batch_id,
                        tid_int,
                        file_path,
                        old_cover_mime,
                        old_cover_bytes,
                        1 if old_cover_bytes else 0,
                    ))
                    file_changed = True

            if file_changed:
                applied_files += 1

    # Persist all history rows in one fast DB burst AFTER file I/O finishes.
    if applied_files > 0:
        cur = conn.cursor()
        ensure_tag_history_schema(cur)
        for row in pending_changes:
            cur.execute(
                """
                INSERT INTO lib2_music_tag_changes
                    (batch_id, track_id, file_path, field_name, before_json, after_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                row,
            )
        for bid, tid_int, fp, mime, data_bytes, had_cov in pending_covers:
            _store_cover_backup(cur, bid, tid_int, fp, mime, data_bytes, had_cov)
        cur.execute(
            """
            INSERT INTO lib2_music_tag_batches (batch_id, label, file_count)
            VALUES (?, ?, ?)
            ON CONFLICT(batch_id) DO UPDATE SET
                file_count = lib2_music_tag_batches.file_count + excluded.file_count
            """,
            (batch_id, label, applied_files),
        )
        prune_tag_history(conn)
        try:
            from core.metadata.tag_health import invalidate_tag_health_cache
            invalidate_tag_health_cache()
        except Exception as exc:  # noqa: BLE001
            logger.debug("tag_health cache invalidation skipped: %s", exc)
    elif not reusing_batch:
        batch_id = None

    return {
        "success": len(errors) == 0,
        "batch_id": batch_id,
        "applied_files": applied_files,
        "changed_fields": changed_fields,
        "kept_files": kept_files,
        "skipped_locked": skipped_locked,
        "errors": errors,
    }


def _resolve_undo_path(
    conn: Any,
    recorded_path: str,
    track_id: Optional[int],
    resolve_path: Optional[Any] = None,
) -> Optional[str]:
    """Locate the current file on disk for undo: prefer ``track_id`` lookup in
    ``lib2_track_files`` when the recorded path no longer exists (file moved/reorganized)."""
    if recorded_path and os.path.isfile(recorded_path):
        return recorded_path
    if track_id is not None:
        try:
            has_tf = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_track_files'"
            ).fetchone()
            if has_tf:
                row = conn.execute(
                    "SELECT path FROM lib2_track_files WHERE track_id = ? AND path IS NOT NULL LIMIT 1",
                    (int(track_id),),
                ).fetchone()
                if row and row[0]:
                    cand = resolve_path(row[0]) if callable(resolve_path) else row[0]
                    if cand and os.path.isfile(cand):
                        return cand
        except Exception as exc:  # noqa: BLE001
            logger.debug("undo track_id path fallback skipped: %s", exc)
    return None


def undo_tag_batch(conn: Any, batch_id: str, *, resolve_path: Optional[Any] = None) -> Dict[str, Any]:
    """One-click undo of a recorded music tag batch."""
    from core import tag_writer as TW
    from core.metadata import tagfields as TF
    from core.metadata.common import get_file_lock, get_mutagen_symbols, save_audio_file

    cur = conn.cursor()
    if not _schema_present(cur):
        return {"success": False, "error": "No tag history available"}

    batch = cur.execute(
        "SELECT batch_id, undone_at FROM lib2_music_tag_batches WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()
    if not batch:
        return {"success": False, "error": f"Unknown batch: {batch_id}"}
    if batch[1] is not None:
        return {"success": True, "already_undone": True, "restored_files": 0, "restored_fields": 0}

    symbols = get_mutagen_symbols()
    if not symbols:
        return {"success": False, "error": "Mutagen unavailable"}

    change_rows = cur.execute(
        "SELECT track_id, file_path, field_name, before_json FROM lib2_music_tag_changes "
        "WHERE batch_id = ? ORDER BY id DESC",
        (batch_id,),
    ).fetchall()
    cover_cols = {
        str(r[1]).lower()
        for r in cur.execute("PRAGMA table_info(lib2_music_cover_backups)").fetchall()
    }
    has_blobs = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_music_cover_blobs'"
    ).fetchone() is not None
    if "blob_sha256" in cover_cols and has_blobs:
        cover_rows = cur.execute(
            """
            SELECT cb.track_id, cb.file_path, COALESCE(b.mime, cb.mime),
                   COALESCE(b.data, cb.data), cb.had_cover
            FROM lib2_music_cover_backups cb
            LEFT JOIN lib2_music_cover_blobs b ON b.sha256 = cb.blob_sha256
            WHERE cb.batch_id = ?
            """,
            (batch_id,),
        ).fetchall()
    elif "track_id" in cover_cols:
        cover_rows = cur.execute(
            "SELECT track_id, file_path, mime, data, had_cover FROM lib2_music_cover_backups WHERE batch_id = ?",
            (batch_id,),
        ).fetchall()
    else:
        cover_rows = [
            (None, fp, mime, data, had_cover)
            for fp, mime, data, had_cover in cur.execute(
                "SELECT file_path, mime, data, had_cover FROM lib2_music_cover_backups WHERE batch_id = ?",
                (batch_id,),
            ).fetchall()
        ]

    by_file: Dict[str, List[Tuple[str, List[str]]]] = {}
    track_id_for_path: Dict[str, Optional[int]] = {}
    for tid, file_path, field_name, before_json in change_rows:
        try:
            before_vals = json.loads(before_json) if before_json else []
        except Exception:  # noqa: BLE001
            before_vals = []
        by_file.setdefault(file_path, []).append((field_name, before_vals))
        if tid is not None and file_path not in track_id_for_path:
            track_id_for_path[file_path] = int(tid)

    covers_by_file: Dict[str, Tuple[Optional[str], Optional[bytes], int]] = {}
    for tid, fp, mime, data, had_cover in cover_rows:
        covers_by_file[fp] = (mime, bytes(data) if data else None, int(had_cover))
        if tid is not None and fp not in track_id_for_path:
            track_id_for_path[fp] = int(tid)

    all_paths = list(dict.fromkeys(list(by_file.keys()) + list(covers_by_file.keys())))
    restored_files = 0
    restored_fields = 0
    errors: List[str] = []

    for recorded_path in all_paths:
        target_path = _resolve_undo_path(
            conn, recorded_path, track_id_for_path.get(recorded_path), resolve_path=resolve_path
        )
        if not target_path:
            errors.append(f"File missing on undo: {recorded_path}")
            continue
        with get_file_lock(target_path), _in_flight_hold(target_path):
            audio = symbols.File(target_path)
            if audio is None:
                errors.append(f"Could not open on undo: {target_path}")
                continue
            if audio.tags is None and hasattr(audio, "add_tags"):
                audio.add_tags()

            for field_name, before_vals in by_file.get(recorded_path, []):
                if before_vals:
                    TF.write(audio, symbols, field_name, before_vals)
                else:
                    TF.remove(audio, symbols, field_name)
                restored_fields += 1

            if recorded_path in covers_by_file:
                mime, data, had_cover = covers_by_file[recorded_path]
                if had_cover and data:
                    TW._embed_cover_art_data(audio, data, mime or "image/jpeg")
                else:
                    TW._clear_tag_field(audio, "cover_art")

            if save_audio_file(audio, symbols):
                restored_files += 1
            else:
                errors.append(f"Atomic save failed on undo: {target_path}")

    if not errors:
        cur.execute(
            "UPDATE lib2_music_tag_batches SET undone_at = CURRENT_TIMESTAMP WHERE batch_id = ?",
            (batch_id,),
        )
        try:
            from core.metadata.tag_health import invalidate_tag_health_cache
            invalidate_tag_health_cache()
        except Exception as exc:  # noqa: BLE001
            logger.debug("tag_health cache invalidation skipped: %s", exc)

    return {
        "success": len(errors) == 0,
        "batch_id": batch_id,
        "restored_files": restored_files,
        "restored_fields": restored_fields,
        "errors": errors,
    }


def record_external_batch(
    conn: Any,
    label: str,
    changes: Sequence[Tuple[Optional[int], str, str, List[str], List[str]]],
    cover_backups: Sequence[Tuple[Optional[int], str, Optional[str], Optional[bytes], int]] = (),
    *,
    batch_id: Optional[str] = None,
) -> Optional[str]:
    """Record tag changes made by another writer (Re-tag, Edition Retag) into the
    unified ``lib2_music_tag_*`` history tables so one-click undo covers them too.

    ``changes`` items are ``(track_id, file_path, canonical_field, before_vals, after_vals)``.
    ``cover_backups`` items are ``(track_id, file_path, mime, data_bytes, had_cover_int)``.
    Returns the recorded ``batch_id`` or ``None`` if nothing changed.
    """
    if not changes and not cover_backups:
        return None
    bid = batch_id or uuid.uuid4().hex
    cur = conn.cursor()
    ensure_tag_history_schema(cur)
    touched_files: Set[str] = set()
    for tid, fp, canon, before_vals, after_vals in changes:
        cur.execute(
            """
            INSERT INTO lib2_music_tag_changes
                (batch_id, track_id, file_path, field_name, before_json, after_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                bid,
                int(tid) if tid is not None else None,
                fp,
                canon,
                json.dumps(before_vals),
                json.dumps(after_vals),
            ),
        )
        touched_files.add(fp)
    for tid, fp, mime, data, had_cover in cover_backups:
        _store_cover_backup(
            cur,
            bid,
            int(tid) if tid is not None else None,
            fp,
            mime,
            data,
            int(had_cover),
        )
        touched_files.add(fp)
    cur.execute(
        """
        INSERT INTO lib2_music_tag_batches (batch_id, label, file_count)
        VALUES (?, ?, ?)
        ON CONFLICT(batch_id) DO UPDATE SET
            file_count = lib2_music_tag_batches.file_count + excluded.file_count
        """,
        (bid, label, len(touched_files)),
    )
    prune_tag_history(conn)
    return bid


def list_tag_batches(conn: Any, limit: int = 20) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    if not _schema_present(cur):
        return []
    rows = cur.execute(
        "SELECT batch_id, label, file_count, created_at, undone_at "
        "FROM lib2_music_tag_batches ORDER BY created_at DESC LIMIT ?",
        (int(limit),),
    ).fetchall()
    return [
        {
            "batch_id": r[0],
            "label": r[1],
            "file_count": int(r[2] or 0),
            "created_at": r[3],
            "undone_at": r[4],
        }
        for r in rows
    ]


def list_tag_changes(conn: Any, *, batch_id: Optional[str] = None, track_ids: Iterable[int] = (),
                     limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
    """what one batch wrote, or what was written into some songs' files: each
    tag before and after, newest first"""
    ids = [int(i) for i in track_ids]
    if not _schema_present(conn.cursor()) or not (batch_id or ids):
        return []
    where = "c.batch_id=?" if batch_id else f"c.track_id IN ({','.join('?' for _ in ids)})"
    return [
        {"batch_id": r[0], "track_id": r[1], "file_path": r[2], "field": r[3],
         "before": json.loads(r[4]) if r[4] else None, "after": json.loads(r[5]) if r[5] else None,
         "written_at": r[6], "label": r[7], "undone_at": r[8]}
        for r in conn.execute(
            "SELECT c.batch_id, c.track_id, c.file_path, c.field_name, c.before_json, c.after_json, c.created_at,"
            "       b.label, b.undone_at FROM lib2_music_tag_changes c"
            "  LEFT JOIN lib2_music_tag_batches b ON b.batch_id=c.batch_id"
            f" WHERE {where} ORDER BY c.id DESC LIMIT ? OFFSET ?",
            (*([batch_id] if batch_id else ids), int(limit), int(offset)))]


__all__ = [
    "list_tag_changes",
    "DEFAULT_MAX_HISTORY_BATCHES",
    "DEFAULT_MAX_HISTORY_AGE_DAYS",
    "ensure_tag_history_schema",
    "move_history_path",
    "prune_tag_history",
    "preview_file_tag_changes",
    "preview_batch_tag_changes",
    "apply_batch_tag_changes",
    "record_external_batch",
    "undo_tag_batch",
    "list_tag_batches",
]
