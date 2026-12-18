"""Is a downloaded video file whole? Checked before it is filed.

Dec 17: two yt-dlp runs of the same video wrote the same file on Boulder's
server. One of them "completed" and was filed into the library, and the Shield
refused it ("Atom size less than header length"): ftyp 32 bytes, moov 1.1 MB,
then an mdat whose size field was garbage (18446723289858725450) in a 265 MB
file, and ffprobe read a 65 minute duration off a 20 minute video.

Two cheap checks, both needed:

* structure: walk the top-level atoms (mp4/mov/m4v) or EBML elements
  (mkv/webm). Every size has to fit, and they have to add up to the file size
  exactly. Reads a few bytes per atom, never the payload.
* duration: ffprobe's duration within a few percent of the extractor's. Only
  when both are known; no ffprobe means the structure check stands alone.

Pure apart from reading the file (and running ffprobe when asked).
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
from typing import Any, Callable, Optional

_MP4_EXTS = (".mp4", ".m4v", ".mov", ".m4a")
_MKV_EXTS = (".mkv", ".webm", ".mka")
_MAX_ATOMS = 10000          # a real top level has a handful; a runaway walk is a broken file

# duration tolerance: a few percent, but never less than a few seconds
# (SponsorBlock cuts make the file SHORTER than the extractor says, so the
# allowance is generous on that side only when the caller says segments were cut)
DURATION_TOLERANCE = 0.05
DURATION_MIN_SLACK_S = 5.0


def _walk_mp4(f, size: int) -> Optional[str]:
    pos, seen, n = 0, set(), 0
    while pos < size:
        n += 1
        if n > _MAX_ATOMS:
            return "too many top-level atoms"
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return "truncated atom header at byte %d" % pos
        asize, atype = struct.unpack(">I4s", head)
        hlen = 8
        if asize == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return "truncated atom header at byte %d" % pos
            asize = struct.unpack(">Q", ext)[0]
            hlen = 16
        elif asize == 0:            # runs to the end of the file
            asize = size - pos
        if asize < hlen:
            return "atom %r at byte %d is smaller than its header" % (atype, pos)
        if pos + asize > size:
            return ("atom %r at byte %d claims %d bytes, the file has %d left"
                    % (atype.decode("latin-1"), pos, asize, size - pos))
        seen.add(atype)
        pos += asize
    if b"ftyp" not in seen:
        return "no ftyp atom"
    if b"moov" not in seen:
        return "no moov atom"
    if b"mdat" not in seen:
        return "no mdat atom"
    return None


def _vint(f, keep_marker: bool) -> tuple:
    """(value, length, all_ones) of an EBML variable-size integer, or (None, 0, False)."""
    first = f.read(1)
    if not first:
        return None, 0, False
    b0 = first[0]
    length = 1
    mask = 0x80
    while length <= 8 and not (b0 & mask):
        mask >>= 1
        length += 1
    if length > 8:
        return None, 0, False
    rest = f.read(length - 1)
    if len(rest) < length - 1:
        return None, 0, False
    value = b0 if keep_marker else (b0 & (mask - 1))
    for b in rest:
        value = (value << 8) | b
    all_ones = (not keep_marker) and value == (1 << (7 * length)) - 1
    return value, length, all_ones


def _walk_ebml(f, size: int) -> Optional[str]:
    pos, n, ids = 0, 0, set()
    while pos < size:
        n += 1
        if n > _MAX_ATOMS:
            return "too many top-level elements"
        f.seek(pos)
        eid, ilen, _ = _vint(f, keep_marker=True)
        if eid is None:
            return "truncated element id at byte %d" % pos
        esize, slen, unknown = _vint(f, keep_marker=False)
        if esize is None:
            return "truncated element size at byte %d" % pos
        ids.add(eid)
        if unknown:                 # live-style unknown size: runs to the end
            pos = size
            break
        end = pos + ilen + slen + esize
        if end > size:
            return ("element 0x%X at byte %d claims %d bytes, the file has %d left"
                    % (eid, pos, esize, size - pos - ilen - slen))
        pos = end
    if 0x1A45DFA3 not in ids:
        return "no EBML header"
    if 0x18538067 not in ids:
        return "no Segment"
    return None


def check_structure(path: str) -> Optional[str]:
    """None when the container's top level adds up, else what is wrong.
    Unknown extensions are not judged (None)."""
    ext = os.path.splitext(str(path))[1].lower()
    if ext not in _MP4_EXTS + _MKV_EXTS:
        return None
    try:
        size = os.path.getsize(path)
        if size <= 0:
            return "empty file"
        with open(path, "rb") as f:
            return _walk_mp4(f, size) if ext in _MP4_EXTS else _walk_ebml(f, size)
    except OSError as e:
        return "unreadable: %s" % e


def probe_duration(path: str, *, run: Callable = subprocess.run) -> Optional[float]:
    """ffprobe's container duration in seconds, or None (no ffprobe / no answer)."""
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        r = run([exe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return float(str(r.stdout).strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def duration_problem(actual: Any, expected: Any, *, cut: bool = False) -> Optional[str]:
    """None when the probed duration agrees with the extractor's, else why not.
    ``cut``: SponsorBlock removed segments, so shorter is expected (longer is not)."""
    try:
        a, e = float(actual or 0), float(expected or 0)
    except (TypeError, ValueError):
        return None
    if a <= 0 or e <= 0:
        return None
    slack = max(DURATION_MIN_SLACK_S, e * DURATION_TOLERANCE)
    if a > e + slack:
        return "runs %ds, the video is %ds" % (a, e)
    if a < e - slack and not cut:
        return "runs %ds, the video is %ds" % (a, e)
    return None


def verify_download(path: str, expected_duration: Any = None, *, cut: bool = False,
                    probe: Optional[Callable[[str], Optional[float]]] = None) -> Optional[str]:
    """None when the file is whole, else a short reason. Structure first (cheap);
    the duration only when the structure holds and the extractor gave one."""
    problem = check_structure(path)
    if problem:
        return problem
    if expected_duration:
        actual = (probe or probe_duration)(path)
        return duration_problem(actual, expected_duration, cut=cut)
    return None


__all__ = ["check_structure", "probe_duration", "duration_problem", "verify_download"]
