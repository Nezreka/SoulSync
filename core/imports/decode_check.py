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

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import os
import re
import subprocess
import threading
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("imports.decode_check")

#: a four minute song takes well under a second, an hour long mix a few
_TIMEOUT_S = 180
#: missing sound this short is encoder padding, not a hole. one damaged frame
#: is more in every format
AUDIBLE_S = 0.1
#: refused packets that mean damage when the file doesn't say how long it is
#: (about half a second); junk between or behind the frames costs a few
_MANY_PACKETS = 20
#: tracks at least this long can be decoded as two parallel overlapping halves
_SPLIT_THRESHOLD_S = 90.0
_SPLIT_OVERLAP_S = 2.0
#: and only where a hole shows up in one of the halves. ogg and opus aren't here:
#: ffmpeg closes a gap in their times, and a missing half minute looked fine
_SPLITS_WELL = (".flac", ".mp3", ".m4a", ".wav", ".aif", ".aiff")
#: good files already looked at, by path, size, mtime_ns and tolerance
_CACHE_MAX = 4096
_CACHE_LOCK = threading.Lock()
_RESULT_CACHE: OrderedDict[tuple[str, int, int, float], Optional[str]] = OrderedDict()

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
    if counted_s and errors.strip() and missing > AUDIBLE_S:
        return f"{missing:.1f}s of the sound is damaged"
    if not counted_s and refused >= _MANY_PACKETS:
        return "parts of the sound are damaged"
    return None


def _clock(seconds: float) -> str:
    whole = int(round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def _cache_key(file_path: str, tolerance_s: float) -> Optional[tuple[str, int, int, float]]:
    try:
        st = os.stat(file_path)
    except OSError:
        return None
    return (os.path.abspath(file_path), st.st_size, st.st_mtime_ns, round(float(tolerance_s), 3))


def clear_decode_cache() -> None:
    """Clear the in-process decode result cache (useful for tests)."""
    with _CACHE_LOCK:
        _RESULT_CACHE.clear()


def _build_decode_command(
    ffmpeg: str,
    file_path: str,
    *,
    seek_s: Optional[float] = None,
    duration_s: Optional[float] = None,
) -> list[str]:
    name = file_path.lower()
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "repeat+error"]
    if name.endswith(_CHECKSUMMED):
        cmd.extend(["-err_detect", "crccheck"])
    if seek_s is not None and seek_s > 0:
        cmd.extend(["-ss", f"{seek_s:.3f}"])
    if duration_s is not None and duration_s > 0:
        # before -i it stops at that time in the file. behind it, it counts what
        # came out: a hole was filled up with sound from the second half
        cmd.extend(["-t", f"{duration_s:.3f}"])
    cmd.extend(["-i", file_path])
    cmd.extend([
        "-map", "0:a:0",
        # the clock counts the samples that came out: a lost frame is
        # missing from it, the file's own times would step over the hole
        "-af", "asetpts=N/SR/TB", "-f", "null", "-progress", "pipe:1", "-",
    ])
    return cmd


def _run_ffmpeg_decode(command: list[str]) -> Optional[tuple[str, float]]:
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.debug("ffmpeg decode did not complete: %s", exc)
        return None
    played = _PLAYED_RE.findall(done.stdout or "")
    played_s = int(played[-1]) / 1_000_000 if played else 0.0
    return (done.stderr or "", played_s)


def _try_parallel_split_clean(
    ffmpeg: str, file_path: str, counted_s: float, tolerance_s: float,
) -> bool:
    """Fast-path parallel 2-half decode for long tracks (>= 90s).

    Returns True ONLY when both overlapping halves decode cleanly with zero
    errors and full expected duration. Any error, checksum mismatch, or short
    read returns False so the caller runs the authoritative single-pass decode.
    """
    mid = counted_s / 2.0
    first_target = mid + _SPLIT_OVERLAP_S
    second_seek = max(0.0, mid - _SPLIT_OVERLAP_S)
    second_target = counted_s - second_seek

    cmd_a = _build_decode_command(ffmpeg, file_path, duration_s=first_target)
    cmd_b = _build_decode_command(ffmpeg, file_path, seek_s=second_seek)

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(_run_ffmpeg_decode, cmd_a)
        fut_b = pool.submit(_run_ffmpeg_decode, cmd_b)
        res_a = fut_a.result()
        res_b = fut_b.result()

    if res_a is None or res_b is None:
        return False

    err_a, played_a = res_a
    err_b, played_b = res_b
    combined_err = err_a + "\n" + err_b
    if _CHECKSUM_RE.search(combined_err) or _REFUSED_RE.search(combined_err):
        return False
    if played_a < first_target - min(AUDIBLE_S, tolerance_s):
        return False
    if played_b < second_target - min(AUDIBLE_S, tolerance_s):
        return False
    return True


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

    key = _cache_key(file_path, tolerance_s)
    if key is not None:
        with _CACHE_LOCK:
            if key in _RESULT_CACHE:
                _RESULT_CACHE.move_to_end(key)
                return _RESULT_CACHE[key]

    verdict: Optional[str]
    if name.endswith(_SPLITS_WELL) and counted_s >= _SPLIT_THRESHOLD_S and _try_parallel_split_clean(ffmpeg, file_path, counted_s, tolerance_s):
        verdict = None
    else:
        command = _build_decode_command(ffmpeg, file_path)
        result = _run_ffmpeg_decode(command)
        if result is None:
            return None
        errors, played_s = result
        verdict = judge(errors, played_s, counted_s, tolerance_s)

    # only a good file is remembered. a drive that hiccuped made one look damaged,
    # and trying again has to look again
    if key is not None and verdict is None:
        with _CACHE_LOCK:
            _RESULT_CACHE[key] = verdict
            _RESULT_CACHE.move_to_end(key)
            while len(_RESULT_CACHE) > _CACHE_MAX:
                _RESULT_CACHE.popitem(last=False)
    return verdict
