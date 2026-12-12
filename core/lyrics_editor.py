"""Lyrics editor & timing-offset repair (Wave 1).

Fixes timing offset or edited lyrics per track and writes atomically to:
- ``<stem>.lrc`` (standard line-synced LRC)
- ``<stem>.elrc`` (word-by-word enhanced LRC, when present)
- ``<stem>.txt`` (when plain lyrics only)
- Embedded audio tags via ``LyricsClient._embed_lyrics``

Respects album/file locks (``core.library2.locks``), updates sibling files for
multi-file tracks, rescans the tag cache, and invalidates stale cached
translations when lyric text changes.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from core import lyrics_enhanced as LE
from core import lyrics_local as LL
from core import lyrics_translate as LT
from utils.logging_config import get_logger

logger = get_logger("lyrics_editor")

ResolveFn = Callable[[str], Optional[str]]


def _write_text_atomic(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content.rstrip("\n") + "\n")
        os.replace(tmp_name, str(target))
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _write_lyrics_to_file(
    audio_path: str,
    *,
    synced: Optional[str],
    enhanced: Optional[str],
    plain: Optional[str],
) -> None:
    from core.lyrics_client import lyrics_client

    stem = Path(audio_path).with_suffix("")
    lrc_path = stem.with_suffix(".lrc")
    elrc_path = stem.with_suffix(".elrc")
    txt_path = stem.with_suffix(".txt")

    if enhanced and LE.is_enhanced_lrc(enhanced):
        _write_text_atomic(elrc_path, enhanced)
    if synced and LE.is_synced_lrc(synced):
        _write_text_atomic(lrc_path, synced)
        lyrics_client._embed_lyrics(audio_path, synced)
    elif plain:
        _write_text_atomic(txt_path, plain)
        lyrics_client._embed_lyrics(audio_path, plain)


def save_track_lyrics(
    conn: Any,
    track_id: int,
    *,
    synced: Optional[str] = None,
    enhanced: Optional[str] = None,
    plain: Optional[str] = None,
    offset_ms: int = 0,
    resolve_fn: Optional[ResolveFn] = None,
    config_manager: Any = None,
    invalidate_translations: bool = True,
) -> Dict[str, Any]:
    """Apply optional ``offset_ms`` and persist lyrics to sidecar(s) + audio tags."""
    from core.library2.tag_cache import read_and_persist_tag_cache
    from core.library2.track_files import writable_file_rows

    file_rows = writable_file_rows(conn, track_id)
    if not file_rows:
        return {"success": False, "not_found": True, "error": "Track has no file"}

    if resolve_fn is not None:
        resolve = resolve_fn
    else:
        from core.library2.paths import resolve_lib2_path

        def resolve(path: str) -> Optional[str]:
            return resolve_lib2_path(path, config_manager)

    resolved_rows = []
    for row in file_rows:
        stored = row["path"]
        if not stored:
            continue
        rp = resolve(stored)
        if rp and os.path.isfile(rp):
            resolved_rows.append((row, rp))

    if not resolved_rows:
        return {"success": False, "not_found": True, "error": "File not found on disk"}

    primary_row, primary_path = resolved_rows[0]
    try:
        from core.library2 import locks

        if locks.blocks_file(primary_path, "tags", "Lyrics"):
            return {"success": False, "locked": True, "error": "This album is locked"}
    except Exception as exc:  # noqa: BLE001
        logger.debug("lyrics editor lock check skipped: %s", exc)

    norm_enh = (enhanced or "").strip() or None
    norm_syn = (synced or "").strip() or None
    norm_pln = (plain or "").strip() or None

    if norm_syn and LE.is_enhanced_lrc(norm_syn) and not norm_enh:
        norm_enh = norm_syn
        norm_syn = LE.enhanced_to_line_lrc(norm_enh)
    if norm_enh and not norm_syn:
        norm_syn = LE.enhanced_to_line_lrc(norm_enh)

    if offset_ms:
        if norm_enh:
            norm_enh = LE.shift_lrc_timestamps(norm_enh, int(offset_ms))
        if norm_syn:
            norm_syn = LE.shift_lrc_timestamps(norm_syn, int(offset_ms))

    if (norm_syn or norm_enh) and not norm_pln:
        norm_pln = LE.lrc_to_plain(norm_syn or norm_enh)

    if not norm_syn and not norm_enh and not norm_pln:
        return {"success": False, "error": "Lyrics text is required"}

    try:
        _write_lyrics_to_file(primary_path, synced=norm_syn, enhanced=norm_enh, plain=norm_pln)
    except OSError as exc:
        logger.error("Failed writing lyrics for track %s: %s", track_id, exc)
        return {"success": False, "error": "Could not write lyrics file"}

    try:
        read_and_persist_tag_cache(conn, primary_row["id"], primary_path)
        conn.commit()
    except Exception as scan_err:  # noqa: BLE001
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001, S110
            pass
        logger.debug("Tag cache rescan after lyrics save skipped: %s", scan_err)

    for sib_row, sib_path in resolved_rows[1:]:
        try:
            _write_lyrics_to_file(sib_path, synced=norm_syn, enhanced=norm_enh, plain=norm_pln)
            read_and_persist_tag_cache(conn, sib_row["id"], sib_path)
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001, S110
                pass
            logger.debug("Sibling lyrics update failed for %s: %s", sib_path, exc)

    if invalidate_translations:
        LT.invalidate_track_translations(conn, track_id)

    sync_type = (
        "word"
        if (norm_enh and LE.is_enhanced_lrc(norm_enh))
        else ("line" if norm_syn else "plain")
    )
    return {
        "success": True,
        "synced": norm_syn,
        "enhanced": norm_enh,
        "plain": norm_pln,
        "source": "sidecar",
        "sync_type": sync_type,
        "offset_ms": int(offset_ms or 0),
    }


def shift_track_lyrics_offset(
    conn: Any,
    track_id: int,
    offset_ms: int,
    *,
    resolve_fn: Optional[ResolveFn] = None,
    config_manager: Any = None,
    fallback_synced: Optional[str] = None,
    fallback_enhanced: Optional[str] = None,
) -> Dict[str, Any]:
    """Shift a track's synced/enhanced lyrics by ``offset_ms`` and save to file + .lrc."""
    from core.library2.track_files import writable_file_rows

    file_rows = writable_file_rows(conn, track_id)
    if not file_rows:
        return {"success": False, "not_found": True, "error": "Track has no file"}

    if resolve_fn is not None:
        resolve = resolve_fn
    else:
        from core.library2.paths import resolve_lib2_path

        def resolve(path: str) -> Optional[str]:
            return resolve_lib2_path(path, config_manager)

    primary_path = resolve(file_rows[0]["path"]) if file_rows[0]["path"] else None
    if not primary_path or not os.path.isfile(primary_path):
        return {"success": False, "not_found": True, "error": "File not found on disk"}

    local = LL.read_local_rich(primary_path)
    synced = local["synced"] or fallback_synced
    enhanced = local["enhanced"] or fallback_enhanced
    if not synced and not enhanced:
        return {"success": False, "error": "Track has no synced lyrics to shift"}

    return save_track_lyrics(
        conn,
        track_id,
        synced=synced,
        enhanced=enhanced,
        plain=local["plain"],
        offset_ms=int(offset_ms),
        resolve_fn=resolve_fn,
        config_manager=config_manager,
        invalidate_translations=False,  # text unchanged; timestamps shifted only
    )


__all__ = ["save_track_lyrics", "shift_track_lyrics_offset"]
