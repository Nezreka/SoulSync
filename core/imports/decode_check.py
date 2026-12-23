"""Does the whole file play? One full decode, for every audio format.

A damaged file can have a perfect header, size and length, and only a decode
shows it. The catch is that plenty of good files make a decoder complain: an
old tag or a few junk bytes behind the last frame, a stream cut at a packet.
So a complaint alone never fails a file. It fails when sound is missing: the
decoder complained AND less came out than the file says it holds, or much less
came out at all. Measured on generated files, that tells every kind of damage
from every kind of harmless junk (tests/imports/test_decode_check.py).

Fails open: no ffmpeg, a format ffmpeg can't read or a run that takes too long
says nothing about the file, and a good download must never be thrown away for
that.
"""

from __future__ import annotations

import re
import subprocess
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("imports.decode_check")

#: a four minute song takes well under a second, an hour long mix a few
_TIMEOUT_S = 180
#: missing sound this short is encoder padding, not a hole. one damaged frame
#: is more in every format
_AUDIBLE_S = 0.1
#: refused packets that mean damage when the file doesn't say how long it is
#: (about half a second); junk between or behind the frames costs a few
_MANY_PACKETS = 20

_REFUSED_RE = re.compile(r"Error submitting packet to decoder|Decoding error|Error while decoding stream")
#: a frame that doesn't match its own checksum (ape says it the second way; ogg
#: has a "CRC mismatch!" too, for a page it then skips)
_CHECKSUM_RE = re.compile(r"CRC error|CRC mismatch! Previously")
_CANT_READ_RE = re.compile(r"not implemented|not supported|unsupported|no decoder|decoder .{0,60}not found",
                           re.IGNORECASE)
_PLAYED_RE = re.compile(r"^out_time_(?:us|ms)=(\d+)", re.MULTILINE)

#: a checksum in every frame, and ffmpeg only looks at it when asked. not for
#: mp3: encoders wrote wrong ones for years
_CHECKSUMMED = (".flac", ".wv", ".tta", ".ape")

#: mutagen types whose length is counted, not guessed from the bitrate
_COUNTED = {"FLAC", "WAVE", "AIFF", "WavPack", "TrueAudio", "MonkeysAudio", "MP4", "OggVorbis", "OggOpus",
            "OggFLAC", "OggSpeex", "DSF", "DSDIFF", "Musepack"}


def counted_length(audio: Any) -> float:
    """The seconds a file says it holds, 0 when that is only a guess: an MP3
    without a frame count, a raw AAC stream."""
    info = getattr(audio, "info", None)
    length = float(getattr(info, "length", 0) or 0)
    kind = type(audio).__name__
    if kind in _COUNTED:
        return length
    if kind in ("MP3", "EasyMP3"):
        from mutagen.mp3 import BitrateMode
        if getattr(info, "bitrate_mode", BitrateMode.UNKNOWN) != BitrateMode.UNKNOWN:
            return length
    return 0.0


def judge(errors: str, played_s: float, counted_s: float, tolerance_s: float) -> Optional[str]:
    """What is wrong with a decoded file, None when it's fine. ``errors`` is
    what ffmpeg complained about, ``played_s`` how much sound came out."""
    refused = len(_REFUSED_RE.findall(errors))
    if played_s <= 0:
        # nothing at all: broken when the packets were refused, no verdict when
        # ffmpeg couldn't open the file or doesn't know the format
        return "none of it plays" if refused and not _CANT_READ_RE.search(errors) else None
    if _CHECKSUM_RE.search(errors):
        return "a part of the sound is damaged"
    missing = counted_s - played_s
    if counted_s and missing > tolerance_s:
        return f"only {_clock(played_s)} of its {_clock(counted_s)} plays"
    if counted_s and errors.strip() and missing > _AUDIBLE_S:
        return f"{missing:.1f}s of the sound is damaged"
    if not counted_s and refused >= _MANY_PACKETS:
        return "parts of the sound are damaged"
    return None


def _clock(seconds: float) -> str:
    whole = int(round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def decode_fault(file_path: str, *, tolerance_s: Optional[float] = None) -> Optional[str]:
    """Decode ``file_path`` once and say what is damaged, None when it plays to
    the end or nothing can be said."""
    from core.imports.file_integrity import _find_ffmpeg, flac_decode_test

    name = file_path.lower()
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        ok, reason = flac_decode_test(file_path) if name.endswith(".flac") else (True, "")
        return None if ok else reason
    try:
        from mutagen import File as MutagenFile
        counted_s = counted_length(MutagenFile(file_path))
    except Exception as exc:  # noqa: BLE001 - tier 1 judges headers, not this
        logger.debug("no length for %s: %s", file_path, exc)
        counted_s = 0.0
    if tolerance_s is None:
        tolerance_s = 5.0 if counted_s > 600 else 3.0
    command = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "repeat+error",
               *(["-err_detect", "crccheck"] if name.endswith(_CHECKSUMMED) else []),
               "-i", file_path, "-map", "0:a:0",
               # the clock counts the samples that came out: a lost frame is
               # missing from it, the file's own times would step over the hole
               "-af", "asetpts=N/SR/TB", "-f", "null", "-progress", "pipe:1", "-"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.debug("%s wasn't decoded: %s", file_path, exc)
        return None
    played = _PLAYED_RE.findall(done.stdout or "")
    return judge(done.stderr or "", int(played[-1]) / 1_000_000 if played else 0.0, counted_s, tolerance_s)
