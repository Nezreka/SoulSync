"""Embedded and sidecar lyrics codec for all supported audio containers.

Plain lyrics live in USLT (ID3), LYRICS (Vorbis), and ``©lyr`` (MP4).
Synced lyrics live in ID3 ``SYLT`` (millisecond timestamps, format=2, type=1),
Vorbis ``SYNCEDLYRICS`` (Picard-style LRC text), and optionally MP4 ``©lyr``
when the user enables synced lyrics in MP4.

Enhanced (word-level ``<mm:ss.xx>``) LRC is preserved in the optional ``.lrc``
sidecar next to the audio file; embedded synced tags receive clean line-level
LRC/SYLT so every player can read them without choking on inline word tags.
"""

from __future__ import annotations

import os
import re
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.lyrics_tags")

# Standard line timestamp: [mm:ss], [mm:ss.xx], or [mm:ss.xxx]
_LINE_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
# Enhanced word-level inline timestamp: <mm:ss.xx> or <mm:ss.xxx>
_WORD_TS_RE = re.compile(r"<(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?>")
# LRC metadata header lines: [ar:...], [ti:...], [al:...], [by:...], [length:...], [offset:...]
_HEADER_TAG_RE = re.compile(r"^\s*\[(ar|ti|al|au|by|length|re|ve|offset):([^\]]*)\]\s*$", re.IGNORECASE)


def _ts_to_ms(minutes: str, seconds: str, frac: Optional[str]) -> int:
    ms = (int(minutes) * 60 + int(seconds)) * 1000
    if frac:
        if len(frac) == 1:
            ms += int(frac) * 100
        elif len(frac) == 2:
            ms += int(frac) * 10
        else:
            ms += int(frac[:3])
    return ms


def _ms_to_lrc_ts(ms: int) -> str:
    ms = max(0, int(ms))
    total_cs = round(ms / 10)
    minutes, rem_cs = divmod(total_cs, 6000)
    seconds, cs = divmod(rem_cs, 100)
    return f"[{minutes:02d}:{seconds:02d}.{cs:02d}]"


def is_synced_lrc(text: Optional[str]) -> bool:
    """True when ``text`` contains at least one standard LRC line timestamp."""
    return bool(text and _LINE_TS_RE.search(str(text)))


def is_enhanced_lrc(text: Optional[str]) -> bool:
    """True when ``text`` has both line timestamps and inline ``<mm:ss.xx>`` word timestamps."""
    if not text:
        return False
    raw = str(text)
    return bool(_LINE_TS_RE.search(raw) and _WORD_TS_RE.search(raw))


def parse_lrc(text: Optional[str]) -> List[Tuple[str, int]]:
    """Parse standard or enhanced LRC into ``[(line_text, timestamp_ms), ...]``
    sorted by timestamp. Expands multi-timestamp lines, applies ``[offset:ms]``
    if present, and strips inline word-level ``<mm:ss.xx>`` tags."""
    if not text:
        return []
    offset_ms = 0
    raw_lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for line in raw_lines:
        m = _HEADER_TAG_RE.match(line)
        if m and m.group(1).lower() == "offset":
            try:
                offset_ms = int(m.group(2).strip())
            except ValueError:
                offset_ms = 0

    entries: List[Tuple[str, int, int]] = []
    order = 0
    for line in raw_lines:
        if _HEADER_TAG_RE.match(line):
            continue
        matches = list(_LINE_TS_RE.finditer(line))
        if not matches:
            continue
        body = _LINE_TS_RE.sub("", line)
        body = _WORD_TS_RE.sub("", body)
        body = " ".join(body.split()) if "<" in line else body.strip()
        for m in matches:
            ts = max(0, _ts_to_ms(m.group(1), m.group(2), m.group(3)) - offset_ms)
            entries.append((body, ts, order))
            order += 1

    entries.sort(key=lambda item: (item[1], item[2]))
    return [(body, ts) for body, ts, _ in entries]


def format_lrc(lines: List[Tuple[str, int]]) -> str:
    """Format ``[(line_text, timestamp_ms), ...]`` as standard Picard-style LRC."""
    out = []
    for text, ts in lines or ():
        clean = str(text or "").replace("\r", "").replace("\n", " ").strip()
        out.append(f"{_ms_to_lrc_ts(ts)}{clean}")
    return "\n".join(out)


def strip_lrc_timestamps(text: Optional[str]) -> str:
    """Convert synced or enhanced LRC into clean plain-text lyrics."""
    if not text:
        return ""
    raw = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if not is_synced_lrc(raw):
        return raw.strip()
    out: List[str] = []
    for line in raw.split("\n"):
        if _HEADER_TAG_RE.match(line):
            continue
        stripped = _LINE_TS_RE.sub("", line)
        stripped = _WORD_TS_RE.sub("", stripped)
        if _WORD_TS_RE.search(line):
            stripped = " ".join(stripped.split())
        else:
            stripped = stripped.strip()
        if stripped or (out and out[-1] != ""):
            out.append(stripped)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def to_line_synced_lrc(text: Optional[str]) -> str:
    """Normalize synced or enhanced LRC to clean line-level LRC (no ``<mm:ss.xx>`` word tags)."""
    parsed = parse_lrc(text)
    return format_lrc(parsed) if parsed else ""


def _normalize_lang(lang: Optional[str]) -> str:
    code = re.sub(r"[^a-zA-Z]", "", str(lang or "eng")).lower()
    return code[:3] if len(code) >= 3 else "eng"


def lrc_sidecar_path(audio_file_path: str) -> str:
    return os.path.splitext(audio_file_path)[0] + ".lrc"


def write_lrc_sidecar(audio_file_path: str, lrc_text: str) -> Optional[str]:
    """Atomically write a UTF-8 ``.lrc`` sidecar next to ``audio_file_path``."""
    if not audio_file_path or not lrc_text:
        return None
    target = lrc_sidecar_path(audio_file_path)
    tmp = f"{target}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.sstmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(str(lrc_text))
        os.replace(tmp, target)
        return target
    except Exception as exc:  # noqa: BLE001
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        logger.warning("Could not write .lrc sidecar for %s: %s", os.path.basename(audio_file_path), exc)
        return None


def read_lrc_sidecar(audio_file_path: str) -> Optional[str]:
    """Read the ``.lrc`` sidecar next to ``audio_file_path``, or None."""
    if not audio_file_path:
        return None
    path = lrc_sidecar_path(audio_file_path)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read().strip()
            return content or None
    except OSError as exc:
        logger.debug("Could not read .lrc sidecar %s: %s", path, exc)
        return None


def write_lyrics_to_file(
    file_path: str,
    *,
    plain: Optional[str] = None,
    synced: Optional[str] = None,
    enhanced: Optional[str] = None,
    lang: str = "eng",
    embed: bool = True,
    write_sidecar: bool = True,
    synced_in_mp4: bool = False,
    override_lock: bool = False,
    track_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Write plain, synced, and/or enhanced lyrics to an audio file and optional ``.lrc`` sidecar.

    Container rules:
    - ID3 (MP3, AIFF): plain -> ``USLT``; synced -> ``SYLT`` (format=2 ms, type=1 lyrics).
    - Vorbis (FLAC, Ogg, Opus): plain -> ``lyrics``; synced -> ``syncedlyrics``.
    - MP4 (M4A): ``©lyr`` holds synced LRC when ``synced_in_mp4=True`` and synced lyrics
      exist, otherwise plain lyrics.
    - Sidecar ``.lrc`` (when ``write_sidecar=True``): keeps enhanced (word-level) LRC if
      provided, else line-level synced LRC.
    """
    from core.metadata import tagfields
    from core.metadata.common import get_file_lock, get_mutagen_symbols, save_audio_file

    # Resolve canonical plain / line-synced / sidecar text from whatever was given.
    if enhanced and is_enhanced_lrc(enhanced):
        sidecar_lrc = str(enhanced).strip()
        line_synced = to_line_synced_lrc(synced) if (synced and is_synced_lrc(synced)) else to_line_synced_lrc(enhanced)
    elif synced and is_enhanced_lrc(synced):
        sidecar_lrc = str(synced).strip()
        line_synced = to_line_synced_lrc(synced)
    elif synced and is_synced_lrc(synced):
        line_synced = to_line_synced_lrc(synced)
        sidecar_lrc = line_synced
    else:
        line_synced = ""
        sidecar_lrc = ""

    if plain is not None and str(plain).strip():
        plain_text = strip_lrc_timestamps(plain) if is_synced_lrc(plain) else str(plain).strip()
        if not line_synced and is_synced_lrc(plain):
            line_synced = to_line_synced_lrc(plain)
            sidecar_lrc = str(plain).strip() if is_enhanced_lrc(plain) else line_synced
    elif line_synced:
        plain_text = strip_lrc_timestamps(line_synced)
    else:
        plain_text = ""

    result: Dict[str, Any] = {
        "success": False,
        "embedded_plain": False,
        "embedded_synced": False,
        "sidecar_path": None,
        "error": None,
    }

    if not plain_text and not line_synced and not sidecar_lrc:
        result["error"] = "No lyrics provided"
        return result

    if embed:
        if not override_lock:
            from core.metadata.field_locks import locked_fields_for_file
            held_locks = locked_fields_for_file(file_path, track_id=track_id)
            if "lyrics" in held_locks:
                plain_text = ""
            if "synced_lyrics" in held_locks:
                line_synced = ""
        if not plain_text and not line_synced:
            embed = False

    if embed:
        symbols = get_mutagen_symbols()
        if not symbols:
            result["error"] = "Mutagen is unavailable"
            return result
        if not os.path.isfile(file_path):
            result["error"] = f"File not found: {file_path}"
            return result

        with get_file_lock(file_path):
            audio = symbols.File(file_path)
            if audio is None:
                result["error"] = "Could not open file with Mutagen"
                return result
            if audio.tags is None and hasattr(audio, "add_tags"):
                audio.add_tags()
            kind = tagfields.container(audio, symbols)
            if kind is None:
                result["error"] = "Unsupported audio tag format"
                return result

            iso_lang = _normalize_lang(lang)
            if kind == "id3":
                from mutagen.id3 import SYLT, USLT
                if plain_text:
                    audio.tags.delall("USLT")
                    audio.tags.add(USLT(encoding=3, lang=iso_lang, desc="", text=plain_text))
                    result["embedded_plain"] = True
                if line_synced:
                    pairs = parse_lrc(line_synced)
                    if pairs:
                        audio.tags.delall("SYLT")
                        audio.tags.add(
                            SYLT(encoding=3, lang=iso_lang, format=2, type=1, desc="", text=pairs)
                        )
                        result["embedded_synced"] = True
            elif kind == "vorbis":
                if plain_text:
                    audio["lyrics"] = [plain_text]
                    result["embedded_plain"] = True
                if line_synced:
                    audio["syncedlyrics"] = [line_synced]
                    result["embedded_synced"] = True
            elif kind == "mp4":
                if synced_in_mp4 and line_synced:
                    audio["\xa9lyr"] = [line_synced]
                    result["embedded_synced"] = True
                elif plain_text:
                    audio["\xa9lyr"] = [plain_text]
                    result["embedded_plain"] = True

            if not save_audio_file(audio, symbols):
                result["error"] = "Atomic save failed"
                return result

    if write_sidecar and sidecar_lrc:
        result["sidecar_path"] = write_lrc_sidecar(file_path, sidecar_lrc)

    result["success"] = True
    return result


def read_lyrics_from_file(file_path: str, *, include_sidecar: bool = True) -> Dict[str, Any]:
    """Read plain, synced, and enhanced lyrics from an audio file and optional ``.lrc`` sidecar."""
    from core.metadata import tagfields
    from core.metadata.common import get_mutagen_symbols

    out: Dict[str, Any] = {
        "plain": None,
        "synced": None,
        "enhanced": None,
        "sidecar": None,
        "has_lyrics": False,
    }

    symbols = get_mutagen_symbols()
    if symbols and file_path and os.path.isfile(file_path):
        try:
            audio = symbols.File(file_path)
        except Exception:  # noqa: BLE001
            audio = None
        if audio is not None and audio.tags is not None:
            kind = tagfields.container(audio, symbols)
            if kind == "id3":
                uslt = audio.tags.getall("USLT")
                if uslt and getattr(uslt[0], "text", None):
                    raw_uslt = str(uslt[0].text).strip()
                    if is_synced_lrc(raw_uslt):
                        out["synced"] = to_line_synced_lrc(raw_uslt)
                        out["plain"] = strip_lrc_timestamps(raw_uslt)
                    else:
                        out["plain"] = raw_uslt
                sylt = [f for f in audio.tags.getall("SYLT") if getattr(f, "format", None) == 2]
                if sylt:
                    pairs = getattr(sylt[0], "text", None) or []
                    if pairs:
                        out["synced"] = format_lrc([(str(t), int(ms)) for t, ms in pairs])
                        if not out["plain"]:
                            out["plain"] = strip_lrc_timestamps(out["synced"])
            elif kind == "vorbis":
                raw_plain = tagfields.read(audio, symbols, "lyrics")
                if not raw_plain and "unsyncedlyrics" in audio:
                    raw_plain = [str(v) for v in (audio.get("unsyncedlyrics") or []) if v]
                if raw_plain:
                    text = str(raw_plain[0]).strip()
                    if is_synced_lrc(text):
                        out["synced"] = to_line_synced_lrc(text)
                        out["plain"] = strip_lrc_timestamps(text)
                    else:
                        out["plain"] = text
                raw_synced = tagfields.read(audio, symbols, "synced_lyrics")
                if raw_synced:
                    stext = str(raw_synced[0]).strip()
                    if stext:
                        out["synced"] = to_line_synced_lrc(stext) if is_synced_lrc(stext) else stext
                        if not out["plain"]:
                            out["plain"] = strip_lrc_timestamps(stext)
            elif kind == "mp4":
                raw_mp4 = tagfields.read(audio, symbols, "lyrics")
                if raw_mp4:
                    text = str(raw_mp4[0]).strip()
                    if is_synced_lrc(text):
                        out["synced"] = to_line_synced_lrc(text)
                        out["plain"] = strip_lrc_timestamps(text)
                    else:
                        out["plain"] = text

    if include_sidecar and file_path:
        sidecar = read_lrc_sidecar(file_path)
        if sidecar:
            out["sidecar"] = sidecar
            if is_enhanced_lrc(sidecar):
                out["enhanced"] = sidecar
            if not out["synced"] and is_synced_lrc(sidecar):
                out["synced"] = to_line_synced_lrc(sidecar)
            if not out["plain"]:
                out["plain"] = strip_lrc_timestamps(sidecar)

    out["has_lyrics"] = bool(out["plain"] or out["synced"] or out["enhanced"])
    return out


__all__ = [
    "is_synced_lrc",
    "is_enhanced_lrc",
    "parse_lrc",
    "format_lrc",
    "strip_lrc_timestamps",
    "to_line_synced_lrc",
    "lrc_sidecar_path",
    "write_lrc_sidecar",
    "read_lrc_sidecar",
    "write_lyrics_to_file",
    "read_lyrics_from_file",
]
