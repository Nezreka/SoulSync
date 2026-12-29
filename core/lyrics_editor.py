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
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from core import lyrics_enhanced as LE
from core import lyrics_local as LL
from core import lyrics_translate as LT
from core.imports.file_ops import _apply_publish_mode
from utils.logging_config import get_logger

logger = get_logger("lyrics_editor")

ResolveFn = Callable[[str], Optional[str]]


def _write_texts_atomic(texts: Dict[str, str]) -> None:
    """Write each ``{path: text}``, or none of them: one sidecar shifted and the
    other not would be shifted again by a retry."""
    temps, staged, replaced = [], [], []
    backups: Dict[str, str] = {}

    def temp_beside(target: str):
        # not named after the song: a long title plus our own suffix can pass the name limit
        fd, name = tempfile.mkstemp(prefix=".lyrics.", suffix=".tmp", dir=os.path.dirname(target))
        temps.append(name)
        return fd, name

    try:
        for target, content in texts.items():
            fd, tmp_name = temp_beside(target)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content.rstrip("\n") + "\n")
            # mkstemp makes it 0600, which a media server running as another user can't read
            if os.path.exists(target):
                try:
                    shutil.copymode(target, tmp_name)
                except OSError as exc:
                    logger.debug("could not keep the permissions of %s: %s", target, exc)
            _apply_publish_mode(Path(tmp_name), Path(tmp_name).parent)
            staged.append((tmp_name, target))
        # a later replace can still fail (a file held open, or not ours to replace)
        for _tmp_name, target in staged[:-1]:
            if os.path.exists(target):
                fd, backup = temp_beside(target)
                os.close(fd)
                shutil.copyfile(target, backup)
                try:
                    shutil.copystat(target, backup)
                except OSError as exc:
                    logger.debug("could not keep the permissions of %s: %s", target, exc)
                backups[target] = backup
        for tmp_name, target in staged:
            os.replace(tmp_name, target)
            replaced.append(target)
    except Exception:
        for target in replaced:
            try:
                if target in backups:
                    os.replace(backups[target], target)
                else:
                    os.unlink(target)
            except OSError as exc:
                logger.error("could not put %s back: %s", target, exc)
        raise
    finally:
        for name in temps:
            try:
                os.unlink(name)
            except OSError:
                pass


def _write_lyrics_to_file(
    audio_path: str,
    *,
    synced: Optional[str],
    enhanced: Optional[str],
    plain: Optional[str],
) -> None:
    from core.lyrics_client import lyrics_client

    # only the audio extension comes off: "01. Song.flac" keeps its lyrics in "01. Song.lrc"
    stem = os.path.splitext(audio_path)[0]
    sidecars: Dict[str, str] = {}
    embed = None
    if enhanced and LE.is_enhanced_lrc(enhanced):
        sidecars[stem + ".elrc"] = enhanced
    if synced and LE.is_synced_lrc(synced):
        sidecars[stem + ".lrc"] = embed = synced
    elif plain:
        sidecars[stem + ".txt"] = embed = plain
    _write_texts_atomic(sidecars)
    if embed:
        lyrics_client._embed_lyrics(audio_path, embed)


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
        reason = f": {exc.strerror}" if exc.strerror else ""
        return {"success": False, "error": f"Could not write lyrics file{reason}"}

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


def _unreadable_sidecar(audio_path: str) -> Optional[str]:
    """Why a synced sidecar can't be shifted. The reader skips one it can't open
    and reads a non-UTF-8 one with characters missing: saving that over the file
    would lose its lyrics."""
    stem = os.path.splitext(audio_path)[0]
    for path in (stem + ".elrc", stem + ".lrc"):
        if not os.path.isfile(path):
            continue
        name = os.path.basename(path)
        try:
            with open(path, encoding="utf-8") as fh:
                fh.read()
        except UnicodeDecodeError:
            return f"{name} is not UTF-8 text. Save it as UTF-8 to change its timing"
        except OSError as exc:
            return f"Could not read {name}: {exc.strerror or exc}"
    return None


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

    unreadable = _unreadable_sidecar(primary_path)
    if unreadable:
        return {"success": False, "error": unreadable}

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
