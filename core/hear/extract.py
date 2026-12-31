"""a song's fingerprint for Hear, with the memory a server has.

core/hear/fpv1.py is the reference and stays as it is, but it takes a whole
file at once: a two hour mix asked for 5 GB. this walks the song a minute at a
time and gives the same bytes. a block is a whole number of the reference's own
steps (22 frames for the strongest peaks, 11 for the level around them), and
sees the two frames on either side that decide what a peak is.

runs in the analysis process (core/analysis/isolated.py), where a crash, a
pause or too much memory is that process's problem and not the server's.
"""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Tuple

import numpy as np

from core.hear import fpv1

BLOCK = fpv1.BUCKET_FRAMES * 60          # about a minute
_EDGE = fpv1.PEAK_TIME_RADIUS
_LEAST = fpv1.LOCAL_TIME_RADIUS          # the level around a peak needs this many frames
# the node takes 250,000 landmarks a song, about 70 minutes of music
LONGEST_S = 3600


def _pcm(raw: np.ndarray) -> np.ndarray:
    return raw.astype(np.float32) / 32768.0 if raw.dtype == np.int16 else raw


def landmarks(pcm: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """fpv1.extract_landmarks, a block at a time. too short to hear anything in
    it is nothing, not an error"""
    total = 1 + (len(pcm) - fpv1.WINDOW) // fpv1.HOP
    if total < _LEAST:
        return np.empty(0, np.uint32), np.empty(0, np.uint32)
    bins: List[np.ndarray] = []
    frames: List[np.ndarray] = []
    start = 0
    while start < total:
        # what's left after the last whole block goes with it: a few frames
        # alone have no level of their own to be measured against
        end = total if total - start < BLOCK + _LEAST else start + BLOCK
        a, b = max(0, start - _EDGE), min(total, end + _EDGE)
        mag = fpv1.stft_magnitude(_pcm(pcm[a * fpv1.HOP:(b - 1) * fpv1.HOP + fpv1.WINDOW]))
        peak = fpv1._local_max_mask(mag)[:, start - a:end - a]
        mag = mag[:, start - a:end - a]
        level = fpv1.LOCAL_MEDIAN_MULT * fpv1._local_median(mag)
        peak &= mag > level
        fb, fi = np.nonzero(peak)
        fb, fi = fpv1.select_peaks((fb, fi, mag[peak], level[peak]), end - start)
        bins.append(fb)
        frames.append(fi + start)
        start = end
    return fpv1.landmarks_from_peaks(np.concatenate(bins), np.concatenate(frames))


def decode(path: str, *, runner: Any, timeout: float = 600) -> np.ndarray:
    """the file as the 16 bit samples fp v1 is made from. always ffmpeg's: the
    fingerprint is only the same everywhere if the samples are"""
    from core.analysis.features import _ffmpeg
    res = runner([_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1",
                  "-t", str(LONGEST_S), "-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn",
                  "-ac", "1", "-ar", str(fpv1.SAMPLE_RATE), "-f", "s16le", "pipe:1"], timeout)
    out = res.stdout or b""
    if res.returncode != 0 and not out:
        raise RuntimeError((res.stderr or b"").decode("utf-8", "replace")[-300:] or "ffmpeg failed")
    return np.frombuffer(out, dtype="<i2", count=len(out) // 2).astype(np.int16, copy=False)


def analyze(path: str, *, runner: Any) -> Dict[str, Any]:
    """what the analysis process answers for one file"""
    hashes, offsets = landmarks(decode(path, runner=runner))
    return {"blob": base64.b64encode(fpv1.encode_blob(hashes, offsets)).decode("ascii"),
            "landmarks": len(hashes)}


def fingerprint_file(path: str) -> Tuple[bytes, int]:
    """(the blob, how many landmarks) of one file, from the analysis process"""
    from core.analysis import isolated
    got = isolated.analyze(path, what="hear")
    return base64.b64decode(got["blob"]), int(got["landmarks"])


__all__ = ["analyze", "decode", "fingerprint_file", "landmarks"]
