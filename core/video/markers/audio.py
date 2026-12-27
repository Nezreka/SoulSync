"""audio fingerprints and the matcher that finds a span two episodes share.

a fingerprint is one uint32 per ~0.124 s of sound. chromaprint's (fpcalc,
in the image) is used when it's there; otherwise soulsync makes its own
(Haitsma-Kalker style: 33 bands of 300-2000 Hz, one bit per band pair for
"rising or falling against the last frame", on long smoothed windows). two files only ever compare
fingerprints of the same algorithm.

matching two fingerprints:
  1. candidate time shifts from values the two have in common (an inverted
     index, so no all-shifts scan)
  2. at each shift, items that differ in at most 6 of 32 bits match; the
     longest run of matches, small gaps allowed, is the shared span
  3. the edges are then refined on a 75 Hz loudness envelope: the span
     grows or shrinks to where the two soundtracks really start and stop
     agreeing, and stops at silence, so a skip lands within 13 ms (under a
     frame) instead of a fingerprint step

heads and tails fit in memory (mono, 11025 Hz, 16 bit, about 13 MB for
ten minutes). whole episodes for recaps stream through a pipe. ffmpeg
uses one thread under the background governor.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import BinaryIO, Iterable, List, Optional, Tuple

import numpy as np

from core import acceleration
from core.background_work.governor import HEAVY
from core.background_work.proc import run as bg_run
from utils.logging_config import get_logger

logger = get_logger("video.markers.audio")

RATE = 11025
HOP = 1365                      # samples per item, chromaprint's own hop (4096 * 1/3)
STEP = HOP / RATE               # 0.1238 s
ENV_HZ = 75                      # 147 samples a value at 11025 Hz: 13 ms
MAX_BIT_ERRORS = 6
SILENT = 45                     # envelope value (dBFS + 100) under which it's silence: -55 dBFS

_POP16 = np.array([bin(i).count("1") for i in range(1 << 16)], dtype=np.uint8)


@dataclass
class Print:
    """a region's fingerprint: ``fp[i]`` covers ``offset + i * step``"""

    fp: np.ndarray
    offset: float
    step: float
    algo: str
    env: Optional[np.ndarray] = None   # uint8, ENV_HZ per second, from ``offset``

    def time(self, index: float) -> float:
        return self.offset + index * self.step


def popcount(x: np.ndarray) -> np.ndarray:
    x = x.astype(np.uint32, copy=False)
    return _POP16[x & 0xFFFF] + _POP16[x >> 16]


# ── running the tools ────────────────────────────────────────────────────

def low_priority() -> List[str]:
    """a prefix that keeps the analysis out of everyone's way"""
    if os.name != "posix":
        return []
    out: List[str] = []
    if shutil.which("nice"):
        out += ["nice", "-n", "19"]
    if shutil.which("ionice"):
        out += ["ionice", "-c", "3"]
    return out


def fpcalc_path() -> Optional[str]:
    return shutil.which("fpcalc")


def _decode_command(ffmpeg, source, start, length, rate):
    cmd = low_priority() + [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-i", source, "-map", "0:a:0", "-vn", "-sn", "-ac", "1", "-ar", str(rate),
            "-f", "s16le", "pipe:1"]
    return cmd


def decode(ffmpeg: str, source: str, start: float, length: Optional[float],
           rate: int = RATE, timeout: float = 900) -> np.ndarray:
    """mono 16-bit pcm of [start, start + length) (length None: to the end)"""
    cmd = _decode_command(ffmpeg, source, start, length, rate)
    # through the governor: a stream that needs the machine pauses it mid-file
    res = bg_run(cmd, job="markers", cost=HEAVY, capture_output=True, timeout=timeout)
    if res.returncode != 0 and not res.stdout:
        raise RuntimeError((res.stderr or b"").decode("utf-8", "replace")[-300:] or "ffmpeg failed")
    raw = res.stdout[: len(res.stdout) // 2 * 2]
    return np.frombuffer(raw, dtype="<i2")


def chromaprint(fpcalc: str, pcm: np.ndarray, rate: int = RATE) -> Optional[np.ndarray]:
    """chromaprint's raw fingerprint of some pcm, or None if fpcalc can't"""
    if pcm.size < rate * 3:
        return None
    seconds = int(pcm.size / rate) + 2
    cmd = low_priority() + [fpcalc, "-raw", "-rate", str(rate), "-channels", "1",
                            "-format", "s16le", "-length", str(seconds), "-"]
    try:
        res = bg_run(cmd, job="markers", cost=HEAVY, input=memoryview(pcm.astype("<i2", copy=False)).cast("B"),
                     capture_output=True, timeout=300)
    except InterruptedError:
        raise
    except (OSError, subprocess.SubprocessError):
        logger.debug("fpcalc failed", exc_info=True)
        return None
    return _parse_chromaprint(res.stdout)


def _parse_chromaprint(raw: bytes) -> Optional[np.ndarray]:
    for line in raw.decode("ascii", "replace").splitlines():
        if line.startswith("FINGERPRINT="):
            try:
                vals = [int(v) & 0xFFFFFFFF for v in line[12:].split(",") if v.strip()]
            except ValueError:
                return None
            return np.array(vals, dtype=np.uint32) if vals else None
    return None


# ── soulsync's own fingerprint and the envelope ──────────────────────────

_FRAME = 8192                   # 0.74 s: long windows keep the bits steady when two
_BANDS = np.geomspace(300.0, 2000.0, 34)   # files' frames don't line up to the sample
_SMOOTH = 3


def own_fingerprint(pcm: np.ndarray, rate: int = RATE) -> np.ndarray:
    """one uint32 per HOP samples, from band-energy changes (pure numpy).
    log energies over long, smoothed windows: the same sound read half a
    step later still gives (nearly) the same bits."""
    width = _FRAME + 511 * HOP
    return _from_blocks((pcm[i:i + width] for i in range(0, pcm.size, 512 * HOP)), rate)


def _pcm_blocks(stream: BinaryIO) -> Iterable[np.ndarray]:
    """Preserve the overlap needed by the next 512-frame FFT batch."""
    overlap = b""
    width = (_FRAME + 511 * HOP) * 2
    while True:
        data = overlap + stream.read(width - len(overlap))
        if len(data) < 2 * _FRAME or (not overlap and len(data) < 2 * RATE * 3):
            return
        yield np.frombuffer(data, dtype="<i2", count=len(data) // 2)
        if len(data) < width:
            return
        overlap = data[512 * HOP * 2:]


def _from_blocks(blocks: Iterable[np.ndarray], rate: int) -> np.ndarray:
    window = np.hanning(_FRAME).astype(np.float32)
    freqs = np.fft.rfftfreq(_FRAME, 1.0 / rate)
    bins = np.digitize(freqs, _BANDS) - 1
    bands = np.zeros((freqs.size, 33), dtype=np.float32)
    for b in range(33):
        bands[bins == b, b] = 1.0
    energies = []
    for pcm in blocks:
        if pcm.size < _FRAME:
            break
        x = np.multiply(pcm, 1.0 / 32768, dtype=np.float32)
        frames = np.lib.stride_tricks.sliding_window_view(x, _FRAME)[::HOP]
        power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
        energies.append(np.log(power @ bands + 1e-9).astype(np.float64))
        del power
    if not energies or sum(len(e) for e in energies) < 2:
        return np.zeros(0, dtype=np.uint32)
    # Smooth once across batch boundaries, exactly as in the in-memory path.
    energy = np.concatenate(energies)
    del energies
    if _SMOOTH > 1:
        kernel = np.ones(_SMOOTH) / _SMOOTH
        pad = np.pad(energy, ((_SMOOTH // 2, _SMOOTH // 2), (0, 0)), mode="edge")
        energy = np.stack([np.convolve(pad[:, b], kernel, "valid") for b in range(33)], axis=1)
    diff = energy[:, :-1] - energy[:, 1:]
    bits = (diff[1:] - diff[:-1]) > 0
    weights = (1 << np.arange(32, dtype=np.uint64))
    vals = (bits.astype(np.uint64) * weights[None, :]).sum(axis=1)
    return np.concatenate([[0], vals]).astype(np.uint32)


def envelope(pcm: np.ndarray, rate: int = RATE, hz: int = ENV_HZ) -> np.ndarray:
    """loudness every 1/hz s as dBFS + 100, 0..100 (uint8)"""
    win = rate // hz
    n = pcm.size // win
    out = np.zeros(n, dtype=np.uint8)
    # a block at a time: the sound as floats, twice, was 55 MB for the first
    # eleven minutes and 230 for 45, in the server's own memory (#2936)
    for i in range(0, n, 4096):
        x = pcm[i * win: min(n, i + 4096) * win].astype(np.float32).reshape(-1, win) / 32768.0
        db = 20 * np.log10(np.sqrt(np.mean(x * x, axis=1) + 1e-12))
        out[i:i + 4096] = np.clip(np.round(db + 100), 0, 100).astype(np.uint8)
    return out


def fingerprint(pcm: np.ndarray, offset: float, fpcalc: Optional[str]) -> Optional[Print]:
    """the region's fingerprint and envelope, chromaprint first"""
    if pcm.size < RATE * 3:
        return None
    env = envelope(pcm)
    if fpcalc:
        fp = chromaprint(fpcalc, pcm)
        if fp is not None and fp.size > 8:
            return Print(fp, offset, STEP, "chromaprint", env)
    fp = own_fingerprint(pcm)
    if fp.size < 8:
        return None
    return Print(fp, offset, STEP, "soulsync", env)


def _read_body(ffmpeg: str, source: str, fpcalc: Optional[str], should_stop):
    """A kernel pipe keeps ffmpeg and its reader in step, even when paused.

    Both subprocesses stay under the existing governor. Close the parent's
    reader before joining the producer so an early reader exit unblocks it.
    """
    cmd = _decode_command(ffmpeg, source, 0.0, None, RATE)
    read_fd, write_fd = os.pipe()

    def produce():
        with os.fdopen(write_fd, "wb") as writer:
            return bg_run(cmd, job="markers", cost=HEAVY, stdout=writer,
                          timeout=3600, cancel=should_stop)

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="recap") as pool:
        producer = pool.submit(produce)
        with os.fdopen(read_fd, "rb") as reader:
            if fpcalc:
                # Read to EOF, independent of inaccurate container durations.
                args = low_priority() + [fpcalc, "-raw", "-rate", str(RATE), "-channels", "1",
                                         "-format", "s16le", "-length", "0", "-"]
                try:
                    res = bg_run(args, job="markers", cost=HEAVY, stdin_file=reader,
                                 capture_output=True, timeout=3600, cancel=should_stop)
                    fp = _parse_chromaprint(res.stdout)
                    if reader.read(1):  # the reader stopped early
                        fp = None
                except InterruptedError:
                    raise
                except (OSError, subprocess.SubprocessError):
                    fp = None
            else:
                fp = _from_blocks(_pcm_blocks(reader), RATE)
        result = producer.result()
    if result.returncode and not fpcalc and not fp.size:
        raise RuntimeError((result.stderr or b"").decode("utf-8", "replace")[-300:] or "ffmpeg failed")
    return fp


def recap_print(ffmpeg: str, source: str, fpcalc: Optional[str], should_stop) -> Optional[Print]:
    """Recaps compare fingerprints only. No envelope or full PCM buffer."""
    if fpcalc:
        fp = _read_body(ffmpeg, source, fpcalc, should_stop)
        if fp is not None and fp.size > 8:
            return Print(fp, 0.0, STEP, "chromaprint")
    fp = _read_body(ffmpeg, source, None, should_stop)
    if fp.size < 8:
        return None
    return Print(fp, 0.0, STEP, "soulsync")


# ── matching ─────────────────────────────────────────────────────────────

def candidate_shifts(a: np.ndarray, b: np.ndarray, top: int = 8) -> List[int]:
    """the shifts (index in a minus index in b) the most shared values point at"""
    if a.size == 0 or b.size == 0:
        return []
    found: dict = {}
    for mask in (0xFFFFFFFF, 0xFFFFFF00):
        aa, bb = (a & mask), (b & mask)
        order = np.argsort(bb, kind="stable")
        bs = bb[order]
        left = np.searchsorted(bs, aa, "left")
        right = np.searchsorted(bs, aa, "right")
        counts = right - left
        ok = (counts > 0) & (counts <= 8) & (aa != 0)
        ia = np.nonzero(ok)[0]
        if ia.size == 0:
            continue
        reps = counts[ia]
        starts = left[ia]
        a_idx = np.repeat(ia, reps)
        within = np.arange(reps.sum()) - np.repeat(np.cumsum(reps) - reps, reps)
        b_idx = order[np.repeat(starts, reps) + within]
        shifts, n = np.unique(a_idx - b_idx, return_counts=True)
        for s, c in zip(shifts.tolist(), n.tolist(), strict=True):
            found[s] = found.get(s, 0) + c
    ranked = sorted((c, s) for s, c in found.items() if c >= 2)[::-1][:top]
    out: List[int] = []
    for _, s in ranked:
        for d in (0, -1, 1):
            if s + d not in out:
                out.append(s + d)
    return out


def _runs(match: np.ndarray, max_gap: int) -> List[Tuple[int, int, int]]:
    """(first, last, matched count) runs of True, gaps up to max_gap allowed"""
    idx = np.nonzero(match)[0]
    if idx.size == 0:
        return []
    cuts = np.nonzero(np.diff(idx) > max_gap + 1)[0]
    out = []
    begin = 0
    for c in list(cuts) + [idx.size - 1]:
        seg = idx[begin:c + 1]
        out.append((int(seg[0]), int(seg[-1]), int(seg.size)))
        begin = c + 1
    return out


@dataclass
class Match:
    a0: int
    a1: int          # inclusive
    shift: int       # index in a minus index in b
    ratio: float     # matched items / span items

    @property
    def length(self) -> int:
        return self.a1 - self.a0 + 1


def runs_at(a: np.ndarray, b: np.ndarray, shift: int, max_gap: int,
            max_bits: int = MAX_BIT_ERRORS) -> List[Match]:
    lo = max(0, shift)
    hi = min(a.size, b.size + shift)
    if hi - lo < 4:
        return []
    aa, bb = a[lo:hi], b[lo - shift:hi - shift]
    errs = popcount(aa ^ bb)
    # digital silence fingerprints as 0 in both: silence isn't a shared intro
    match = (errs <= max_bits) & (aa != 0) & (bb != 0)
    out = []
    for first, last, count in _runs(match, max_gap):
        span = last - first + 1
        out.append(Match(lo + first, lo + last, shift, count / span))
    return out


def _matches(a: Print, b: Print, top: int, max_gap: int, min_s: float):
    """Rank shifts and find runs in one call. Keep the final time checks below."""
    scan = getattr(acceleration.native, "marker_runs", None)
    if (scan is not None and 0 <= top <= 30 and max_gap <= 65536
            and all(x.ndim == 1 and x.dtype == np.uint32 and x.size <= 65536 for x in (a.fp, b.fp))):
        # Conservatively drop only runs shorter than the minimum, leaving
        # one frame of slack at floating-point boundaries.
        minimum = min(65536, max(0, int(min_s / a.step) - 1))
        runs = scan(a.fp.tobytes(), b.fp.tobytes(), top, max_gap, MAX_BIT_ERRORS, minimum)
        if runs is not None:
            for first, last, shift, count in runs:
                yield Match(first, last, shift, count / (last - first + 1))
            return
    for shift in candidate_shifts(a.fp, b.fp, top=top):
        yield from runs_at(a.fp, b.fp, shift, max_gap)


def best_match(a: Print, b: Print, *, min_s: float, max_s: float,
               a_start_max: Optional[float] = None, b_start_max: Optional[float] = None,
               a_end_min: Optional[float] = None, gap_s: float = 3.5,
               min_ratio: float = 0.45) -> Optional[Match]:
    """the longest span both fingerprints share, within the limits (times are
    the file's own clock), or None"""
    if a.algo != b.algo or a.fp.size < 8 or b.fp.size < 8:
        return None
    max_gap = max(1, int(round(gap_s / a.step)))
    best: Optional[Match] = None
    for m in _matches(a, b, 8, max_gap, min_s):
        secs = m.length * a.step
        if secs < min_s or m.ratio < min_ratio:
            continue
        if secs > max_s:
            continue
        if a_start_max is not None and a.time(m.a0) > a_start_max:
            continue
        if b_start_max is not None and b.time(m.a0 - m.shift) > b_start_max:
            continue
        if a_end_min is not None and a.time(m.a1 + 1) < a_end_min:
            continue
        if best is None or (m.length * m.ratio) > (best.length * best.ratio):
            best = m
    return best


def all_matches(a: Print, b: Print, *, min_s: float, gap_s: float = 1.0,
                top: int = 30) -> List[Tuple[float, float]]:
    """every span of ``a`` (times) that appears somewhere in ``b``, at any
    shift: a recap is many short clips, each from another place"""
    if a.algo != b.algo or a.fp.size < 8 or b.fp.size < 8:
        return []
    max_gap = max(1, int(round(gap_s / a.step)))
    spans = []
    for m in _matches(a, b, top, max_gap, min_s):
        if m.length * a.step >= min_s and m.ratio >= 0.5:
            spans.append((a.time(m.a0), a.time(m.a1 + 1)))
    return merge_spans(spans, 0.5)


def merge_spans(spans: List[Tuple[float, float]], gap: float) -> List[Tuple[float, float]]:
    out: List[List[float]] = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


# ── edges finer than a fingerprint step ──────────────────────────────────

def _env_at(p: Print, t: float) -> Optional[int]:
    if p.env is None:
        return None
    i = int(round((t - p.offset) * ENV_HZ))
    if 0 <= i < p.env.size:
        return int(p.env[i])
    return None


def fine_shift(a: Print, b: Print, start: float, end: float, shift_s: float,
               reach: float = 0.2) -> float:
    """the shift between two matched spans to the envelope's 13 ms: a
    fingerprint step is 124 ms, too coarse to line edges up on"""
    if a.env is None or b.env is None:
        return shift_s
    i0 = int(round((start - a.offset) * ENV_HZ))
    i1 = int(round((end - a.offset) * ENV_HZ))
    i0, i1 = max(0, i0), min(a.env.size, i1)
    if i1 - i0 < ENV_HZ:
        return shift_s
    seg = a.env[i0:i1].astype(np.int16)
    best, best_err = shift_s, None
    steps = int(reach * ENV_HZ)
    for k in range(-steps, steps + 1):
        cand = shift_s + k / ENV_HZ
        j0 = int(round((start - cand - b.offset) * ENV_HZ))
        if j0 < 0 or j0 + seg.size > b.env.size:
            continue
        err = float(np.mean(np.abs(seg - b.env[j0:j0 + seg.size].astype(np.int16))))
        if best_err is None or err < best_err:
            best, best_err = cand, err
    return best


def _shared_cut(a: Print, b: Print, t: float, shift: float) -> Optional[float]:
    """Find a sharp, simultaneous level change near a candidate intro edge."""
    i = round((t - a.offset) * ENV_HZ)
    j = round((t - shift - b.offset) * ENV_HZ)
    width = ENV_HZ // 4
    radius = 2 * ENV_HZ
    lo = max(-radius, width - i, width - j)
    hi = min(radius, len(a.env) - width - i, len(b.env) - width - j)
    if hi < lo:
        return None

    def change(env, center):
        segment = env[center + lo - width:center + hi + width]
        means = np.convolve(segment, np.full(width, 1.0 / width), "valid")
        return means[width:] - means[:-width]

    x, y = change(a.env, i), change(b.env, j)
    # Both tracks must jump by at least 12 dB in the same direction.
    strength = np.where(x * y > 0, np.minimum(np.abs(x), np.abs(y)), 0)
    peak = int(strength.argmax())
    if strength[peak] < 12:
        return None
    return a.offset + (i + lo + peak) / ENV_HZ


def refine_intro(a: Print, b: Print, m: Match) -> Tuple[float, float]:
    """Avoid skipping a cold open when similar noise bridges to a real intro.

    Chromaprint can intermittently agree on unrelated background noise.
    Look for two seconds of stronger agreement inside a loose match. Only
    trim a long weak flank if both recordings confirm both cuts.
    """
    start, end, shift = a.time(m.a0), a.time(m.a1 + 1), m.shift * a.step
    original = refine(a, b, start, end, shift)
    if a.algo != "chromaprint" or a.env is None or b.env is None:
        return original
    window = round(2 / a.step)
    if m.length < window:
        return original
    errors = popcount(a.fp[m.a0:m.a1 + 1] ^ b.fp[m.a0 - m.shift:m.a1 + 1 - m.shift])
    sums = np.convolve(errors, np.ones(window, dtype=np.int32), "valid")
    strong = np.flatnonzero(sums <= window * (MAX_BIT_ERRORS // 2))
    if not strong.size:
        return original
    # Approximate centre of Chromaprint's 2.6 s analysis window.
    left = start + int(strong[0]) * a.step + 1.3
    right = start + (int(strong[-1]) + window) * a.step + 1.3
    if max(left - original[0], original[1] - right) < 3:
        return original
    aligned = fine_shift(a, b, left, right, shift)
    s = _shared_cut(a, b, left, aligned)
    e = _shared_cut(a, b, right, aligned)
    if s is None or e is None or e - s < 0.5 * (end - start):
        return original
    return round(s, 3), round(e, 3)


def refine(a: Print, b: Print, start: float, end: float, shift_s: float,
           reach: float = 3.0, grow: float = 1.0, tol: int = 6) -> Tuple[float, float]:
    """move a shared span's edges (``a``'s clock; ``b`` runs ``shift_s``
    behind) to where the two envelopes really agree, never into silence.
    an edge moves in by up to ``reach`` but out by only ``grow``: a
    fingerprint window smears an edge by under a second, and two steady
    noises of the same loudness agree on an envelope without being the
    same sound.
    without envelopes the span is returned as it is."""
    if a.env is None or b.env is None:
        return start, end
    shift_s = fine_shift(a, b, start, end, shift_s)
    step = 1.0 / ENV_HZ

    def ok(t: float) -> Optional[bool]:
        va, vb = _env_at(a, t), _env_at(b, t - shift_s)
        if va is None or vb is None:
            return None
        if va < SILENT and vb < SILENT:
            return False
        return abs(va - vb) <= tol

    def steady(t: float, forward: bool) -> bool:
        # agreement that holds for a quarter second, so one lucky value
        # doesn't move an edge
        n = int(0.25 * ENV_HZ)
        for k in range(n):
            v = ok(t + (k if forward else -k) * step)
            if not v:
                return False
        return True

    s = start
    if steady(s, True):
        t = s
        while t - step >= start - grow and ok(t - step):
            t -= step
        s = t
    else:
        t = s
        while t <= start + reach and not steady(t, True):
            t += step
        s = t if t <= start + reach else start
    e = end
    if steady(e - step, False):
        t = e
        while t + step <= end + grow and ok(t):
            t += step
        e = t
    else:
        t = e
        while t >= end - reach and not steady(t - step, False):
            t -= step
        e = t if t >= end - reach else end
    if e - s < (end - start) * 0.5:
        return start, end
    # a gap of silence right at an edge is where the cut is: snap to it
    snap = int(0.2 * ENV_HZ)
    for k in range(snap + 1):
        v = _env_at(a, s - k * step)
        if v is not None and v < SILENT:
            s = s - k * step + step
            break
    for k in range(snap + 1):
        v = _env_at(a, e + k * step)
        if v is not None and v < SILENT:
            e = e + k * step
            break
    return round(s, 3), round(e, 3)


# ── storage shape ────────────────────────────────────────────────────────

def to_blob(arr: Optional[np.ndarray], dtype: str) -> Optional[bytes]:
    if arr is None:
        return None
    return np.asarray(arr).astype(dtype).tobytes()


def from_blob(blob: Optional[bytes], dtype: str) -> Optional[np.ndarray]:
    if blob is None:
        return None
    return np.frombuffer(blob, dtype=dtype).copy()
