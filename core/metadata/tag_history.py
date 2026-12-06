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
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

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

LIB2_MUSIC_COVER_BACKUPS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_music_cover_backups (
    batch_id TEXT NOT NULL,
    track_id INTEGER,
    file_path TEXT NOT NULL,
    mime TEXT,
    data BLOB,
    had_cover INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (batch_id, file_path)
)
"""

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_lib2_music_tag_changes_batch "
    "ON lib2_music_tag_changes(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_music_tag_changes_track "
    "ON lib2_music_tag_changes(track_id)",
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
        cursor.execute(LIB2_MUSIC_COVER_BACKUPS_DDL)
        for sql in _INDEXES:
            cursor.execute(sql)
        return
    # Add track_id column to existing lib2_music_cover_backups if upgraded from earlier schema.
    cols = {
        str(r[1]).lower()
        for r in cursor.execute("PRAGMA table_info(lib2_music_cover_backups)").fetchall()
    }
    if "track_id" not in cols:
        cursor.execute("ALTER TABLE lib2_music_cover_backups ADD COLUMN track_id INTEGER")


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


def preview_file_tag_changes(
    file_path: str,
    fields: Dict[str, Any],
    *,
    clear: Iterable[str] = (),
    cover_data: Optional[Tuple[bytes, str]] = None,
    conn: Any = None,
    track_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute a side-by-side before/after diff for one audio file without mutating it."""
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
        changes.append({
            "field": raw_key,
            "canonical": canon,
            "before": before_vals,
            "after": after_vals,
            "changed": changed,
            "locked": is_locked,
            "action": (
                "locked" if is_locked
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

            if not to_write and not to_clear and cover_data is None:
                continue

            before_map: Dict[str, List[str]] = {}
            for k in list(to_write.keys()) + list(to_clear):
                canon = FL.canonical_field_name(k)
                before_map[canon] = TF.read(audio_before, symbols, canon)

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
        for crow in pending_covers:
            cur.execute(
                """
                INSERT OR IGNORE INTO lib2_music_cover_backups
                    (batch_id, track_id, file_path, mime, data, had_cover)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                crow,
            )
        cur.execute(
            """
            INSERT INTO lib2_music_tag_batches (batch_id, label, file_count)
            VALUES (?, ?, ?)
            ON CONFLICT(batch_id) DO UPDATE SET
                file_count = lib2_music_tag_batches.file_count + excluded.file_count
            """,
            (batch_id, label, applied_files),
        )
    elif not reusing_batch:
        batch_id = None

    return {
        "success": len(errors) == 0,
        "batch_id": batch_id,
        "applied_files": applied_files,
        "changed_fields": changed_fields,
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
    if "track_id" in cover_cols:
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
        cur.execute(
            """
            INSERT OR IGNORE INTO lib2_music_cover_backups
                (batch_id, track_id, file_path, mime, data, had_cover)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                bid,
                int(tid) if tid is not None else None,
                fp,
                mime,
                data,
                int(had_cover),
            ),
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


__all__ = [
    "ensure_tag_history_schema",
    "move_history_path",
    "preview_file_tag_changes",
    "preview_batch_tag_changes",
    "apply_batch_tag_changes",
    "record_external_batch",
    "undo_tag_batch",
    "list_tag_batches",
]
