#!/usr/bin/env python3
"""fp v1 — SoulSync Hear fingerprint extractor + matcher.

Provenance: copied from the P0 reference implementation
(hear-build/p0/fpv1.py), fp v1 frozen Dec 28, 2026 after the P0 gate
passed (see hear-build/p0/RESULTS.md). The algorithm and every format
constant below are behavior-identical to that reference; the only
differences are this docstring and two zip(strict=True) annotations
the repo's linter requires (the zipped lengths are equal by
construction). tests/test_hear_fpv1.py proves the P0 test vectors
reproduce through this copy. Changing any constant here is a new
format version, not a tweak.

Implements the format pinned in design-hear.md §3:

- decode (ffmpeg) to mono PCM, 11,025 Hz, 16-bit
- STFT: 2048-sample Hann window, hop 512
- peak picking: local maxima above an adaptive local threshold, with a
  density cap (peaks/second) — the master knob, tuned by the P0 battery
- landmarks: each anchor peak pairs with up to 3 peaks 0.1-2.0 s later;
  hash = 32-bit packing of (anchor freq bin, paired freq bin, time delta)
- blob: binary (hash, offset) pairs, 8 bytes/landmark, versioned header
- matcher: classic offset voting over an inverted index

Stdlib + numpy only. The extractor is a pure function of (audio, density),
so every node running fp v1 on the same recording produces substantially
the same landmark set.
"""

from __future__ import annotations

import struct
import subprocess
import sys
from dataclasses import dataclass, field

import numpy as np

# ---------------------------------------------------------------------------
# Format constants (pinned by design §3 — changing any of these is a new
# format version, not a tweak)
# ---------------------------------------------------------------------------

FORMAT_VERSION = 1
SAMPLE_RATE = 11025
WINDOW = 2048
HOP = 512
N_BINS = WINDOW // 2 + 1  # 1025 magnitude bins, 0..1024
MAX_BIN = 1023  # bins packed into 10 bits; bin 1024 (Nyquist) unused

# Landmark target zone: 0.1-2.0 s after the anchor, expressed in hops.
HOP_SECONDS = HOP / SAMPLE_RATE  # ~0.04644 s
DT_MIN_HOPS = 3  # 0.139 s (first hop count >= 0.1 s is 3; 2 hops = 0.093 s)
DT_MAX_HOPS = 43  # 1.997 s
FANOUT = 3  # max pairs per anchor

# Peak-picking neighbourhood (local-max test), in bins x frames.
PEAK_FREQ_RADIUS = 4
PEAK_TIME_RADIUS = 2
# Adaptive threshold: peak must exceed this multiple of the local median
# magnitude (local window ~ +/-0.5 s x +/-40 bins) plus an absolute floor
# relative to the spectrogram's global median.
LOCAL_MEDIAN_MULT = 3.0
LOCAL_FREQ_RADIUS = 40
LOCAL_TIME_RADIUS = 11

BLOB_MAGIC = b"FPV1"
_BLOB_HEADER = struct.Struct("<4sB3xI")  # magic, version, pad, count = 12 B
_PAIR = struct.Struct("<II")  # hash, offset — 8 bytes per landmark

BUCKET_FRAMES = 22  # ~1.02 s at hop 512 / 11025 Hz
BUCKET_SECONDS = BUCKET_FRAMES * HOP_SECONDS

# Default density (peaks/second). The P0 battery measures the curve and
# recommends the frozen value; 20 is the middle of the design's 15-25 range.
DEFAULT_DENSITY = 20.0


# ---------------------------------------------------------------------------
# Decode
# ---------------------------------------------------------------------------


def decode_pcm(path: str) -> np.ndarray:
    """Decode an audio file to mono float32 PCM at SAMPLE_RATE via ffmpeg."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        path,
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "-",
    ]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    pcm = np.frombuffer(out, dtype=np.int16).astype(np.float32)
    return pcm / 32768.0


def decode_pcm_bytes(data: bytes, input_format: str = "opus") -> np.ndarray:
    """Decode in-memory audio (e.g. an Opus capture) to mono float32 PCM."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        input_format,
        "-i",
        "-",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "-",
    ]
    out = subprocess.run(cmd, input=data, capture_output=True, check=True).stdout
    pcm = np.frombuffer(out, dtype=np.int16).astype(np.float32)
    return pcm / 32768.0


# ---------------------------------------------------------------------------
# Spectrogram + peak picking
# ---------------------------------------------------------------------------


def stft_magnitude(pcm: np.ndarray) -> np.ndarray:
    """Magnitude spectrogram, shape (N_BINS, n_frames)."""
    if len(pcm) < WINDOW:
        pcm = np.pad(pcm, (0, WINDOW - len(pcm)))
    n_frames = 1 + (len(pcm) - WINDOW) // HOP
    idx = np.arange(WINDOW)[None, :] + HOP * np.arange(n_frames)[:, None]
    frames = pcm[idx] * np.hanning(WINDOW).astype(np.float32)[None, :]
    spec = np.fft.rfft(frames, axis=1)
    return np.abs(spec).T  # (bins, frames)


def _local_max_mask(mag: np.ndarray) -> np.ndarray:
    """True where mag is the strict max of its (freq x time) neighbourhood
    (ties broken toward the lowest index so the result is deterministic)."""
    bins, frames = mag.shape
    fr, tr = PEAK_FREQ_RADIUS, PEAK_TIME_RADIUS
    padded = np.pad(mag, ((fr, fr), (tr, tr)), mode="constant")
    is_max = np.ones_like(mag, dtype=bool)
    for df in range(-fr, fr + 1):
        for dt in range(-tr, tr + 1):
            if df == 0 and dt == 0:
                continue
            shifted = padded[fr + df : fr + df + bins, tr + dt : tr + dt + frames]
            # strict > for neighbours "before" in scan order, >= for "after":
            # guarantees exactly one winner per plateau.
            if (df, dt) < (0, 0):
                is_max &= mag > shifted
            else:
                is_max &= mag >= shifted
    return is_max


def _local_median(mag: np.ndarray) -> np.ndarray:
    """Coarse local background: median over blocks, upsampled back.

    Computed on a strided grid (every LOCAL_TIME_RADIUS frames, every
    LOCAL_FREQ_RADIUS bins) with a window twice the stride, then bilinearly
    expanded. Cheap and smooth — it only needs to track the local level.
    """
    bins, frames = mag.shape
    sf, st = LOCAL_FREQ_RADIUS, LOCAL_TIME_RADIUS
    # block medians via sorting along a flattened block view is overkill;
    # use a strided sample of block medians computed with np.median on
    # reshaped non-overlapping blocks, then nearest-expand.
    bf = max(1, bins // sf)
    bt = max(1, frames // st)
    trim = mag[: bf * sf, : bt * st]
    blocks = trim.reshape(bf, sf, bt, st)
    med = np.median(blocks, axis=(1, 3))  # (bf, bt)
    full = np.repeat(np.repeat(med, sf, axis=0), st, axis=1)
    if full.shape[0] < bins:
        full = np.pad(full, ((0, bins - full.shape[0]), (0, 0)), mode="edge")
    if full.shape[1] < frames:
        full = np.pad(full, ((0, 0), (0, frames - full.shape[1])), mode="edge")
    return full[:bins, :frames]


def candidate_peaks(
    mag: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """All local maxima above the base adaptive threshold, uncapped.

    Returns (freq_bins, frame_idx, magnitudes, thresholds) — the density
    cap is applied afterwards by select_peaks, so a battery can cache
    candidates once and sweep densities without recomputing the STFT.
    """
    is_max = _local_max_mask(mag)
    base_thresh = LOCAL_MEDIAN_MULT * _local_median(mag)
    cand = is_max & (mag > base_thresh)
    fb, fi = np.nonzero(cand)
    return fb, fi, mag[cand], base_thresh[cand]


def select_peaks(
    cand: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    n_frames: int,
    density: float = DEFAULT_DENSITY,
) -> tuple[np.ndarray, np.ndarray]:
    """Apply the density cap to candidate peaks.

    The cap is per-second, not global: candidates are ranked by how far
    they stand above their local background, and each ~1 s bucket keeps
    its strongest `density` peaks. A global threshold raise (the obvious
    alternative) starves quiet passages — exactly the passages a query
    clip may come from — so the P0 battery's first curve replaced it
    with this bucketed cap; see RESULTS.md.
    """
    fb, fi, mags, thresh = cand
    if len(fb) == 0:
        return fb, fi
    ratio = mags / np.maximum(thresh, 1e-12)
    bucket = fi // BUCKET_FRAMES
    per_bucket = max(1, round(density * BUCKET_SECONDS))
    order = np.lexsort((-ratio, bucket))
    sorted_bucket = bucket[order]
    # rank of each element within its bucket
    starts = np.searchsorted(sorted_bucket, sorted_bucket, side="left")
    rank = np.arange(len(order)) - starts
    keep_sorted = rank < per_bucket
    keep = np.zeros(len(fb), dtype=bool)
    keep[order[keep_sorted]] = True
    fb, fi = fb[keep], fi[keep]
    order2 = np.lexsort((fb, fi))
    return fb[order2], fi[order2]


def pick_peaks(
    mag: np.ndarray, density: float = DEFAULT_DENSITY
) -> tuple[np.ndarray, np.ndarray]:
    """Pick spectral peaks. Returns (freq_bins, frame_idx) int arrays."""
    return select_peaks(candidate_peaks(mag), mag.shape[1], density=density)


# ---------------------------------------------------------------------------
# Landmarks
# ---------------------------------------------------------------------------


def pack_hash(f1: int, f2: int, dt: int) -> int:
    """32-bit landmark hash: f1 (10 bits) | f2 (10 bits) | dt (12 bits)."""
    return ((f1 & 0x3FF) << 22) | ((f2 & 0x3FF) << 12) | (dt & 0xFFF)


def landmarks_from_peaks(
    freq_bins: np.ndarray, frame_idx: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Pair anchors with up to FANOUT peaks in the target zone.

    Pairs are taken in time order within the zone (earliest first), the
    classic audfprint-style choice: deterministic and stable under small
    peak perturbations. Returns (hashes uint32, anchor_offsets uint32),
    sorted by (offset, hash).
    """
    hashes: list[int] = []
    offsets: list[int] = []
    n = len(freq_bins)
    j0 = 0
    for i in range(n):
        t = int(frame_idx[i])
        f1 = int(freq_bins[i])
        if f1 > MAX_BIN:
            continue
        # advance window start to first peak >= t + DT_MIN_HOPS
        while j0 < n and int(frame_idx[j0]) < t + DT_MIN_HOPS:
            j0 += 1
        made = 0
        j = j0
        while j < n and made < FANOUT:
            tj = int(frame_idx[j])
            if tj > t + DT_MAX_HOPS:
                break
            f2 = int(freq_bins[j])
            if f2 <= MAX_BIN:
                hashes.append(pack_hash(f1, f2, tj - t))
                offsets.append(t)
                made += 1
            j += 1
    h = np.array(hashes, dtype=np.uint32)
    o = np.array(offsets, dtype=np.uint32)
    if len(h):
        order = np.lexsort((h.astype(np.int64), o.astype(np.int64)))
        h, o = h[order], o[order]
    return h, o


def extract_landmarks(
    pcm: np.ndarray, density: float = DEFAULT_DENSITY
) -> tuple[np.ndarray, np.ndarray]:
    """Full pipeline: PCM -> (hashes, anchor offsets in hops)."""
    mag = stft_magnitude(pcm)
    fb, fi = pick_peaks(mag, density=density)
    return landmarks_from_peaks(fb, fi)


def extract_file(
    path: str, density: float = DEFAULT_DENSITY
) -> tuple[np.ndarray, np.ndarray]:
    return extract_landmarks(decode_pcm(path), density=density)


# ---------------------------------------------------------------------------
# Blob encode / decode
# ---------------------------------------------------------------------------


def encode_blob(hashes: np.ndarray, offsets: np.ndarray) -> bytes:
    """Serialise landmarks: header + sorted (hash, offset) pairs, 8 B each."""
    if len(hashes) != len(offsets):
        raise ValueError("hashes/offsets length mismatch")
    order = np.lexsort((hashes.astype(np.int64), offsets.astype(np.int64)))
    pairs = np.empty(len(hashes), dtype=[("h", "<u4"), ("o", "<u4")])
    pairs["h"] = hashes[order]
    pairs["o"] = offsets[order]
    header = _BLOB_HEADER.pack(BLOB_MAGIC, FORMAT_VERSION, len(hashes))
    return header + pairs.tobytes()


def decode_blob(blob: bytes) -> tuple[np.ndarray, np.ndarray]:
    """Parse a blob back into (hashes, offsets). Raises on bad format."""
    magic, version, count = _BLOB_HEADER.unpack_from(blob, 0)
    if magic != BLOB_MAGIC:
        raise ValueError("bad blob magic")
    if version != FORMAT_VERSION:
        raise ValueError(f"unsupported fp version {version}")
    body = blob[_BLOB_HEADER.size :]
    if len(body) != count * _PAIR.size:
        raise ValueError("blob length does not match landmark count")
    pairs = np.frombuffer(body, dtype=[("h", "<u4"), ("o", "<u4")])
    return pairs["h"].copy(), pairs["o"].copy()


def blob_digest(blob: bytes) -> int:
    """Cheap content digest (FNV-1a 64) — the §6.4 witness-identity digest."""
    h = 0xCBF29CE484222325
    for b in blob:
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


# ---------------------------------------------------------------------------
# Index + matcher (offset voting)
# ---------------------------------------------------------------------------


@dataclass
class Index:
    """Inverted index: hash -> (track_id, anchor offset) postings.

    Stored as sorted flat arrays: 4 B hash + 4 B packed value per entry,
    where the value packs (track_id << 15) | offset — 17 bits of track
    id (131,071 tracks) and 15 bits of offset (32,767 hops, ~25 min).
    Entries that do not fit (longer tracks) spill into a small overflow
    dict. This matches design §3.4's budget of the index costing about
    as much again as the blobs (8 B per landmark).
    """

    hashes: np.ndarray = field(default_factory=lambda: np.empty(0, np.uint32))
    values: np.ndarray = field(default_factory=lambda: np.empty(0, np.uint32))
    overflow: dict = field(default_factory=dict)  # hash -> [(track, offset)]

    @property
    def n_entries(self) -> int:
        return len(self.hashes) + sum(len(v) for v in self.overflow.values())

    @property
    def nbytes(self) -> int:
        return int(
            self.hashes.nbytes
            + self.values.nbytes
            + 16 * sum(len(v) for v in self.overflow.values())
        )

    def postings(self, h: int) -> tuple[np.ndarray, np.ndarray]:
        # NOTE: the key must be np.uint32 — a Python int key makes
        # searchsorted promote the whole index array per call (~800x
        # slower; measured in the P0 battery).
        key = np.uint32(h)
        lo = int(np.searchsorted(self.hashes, key, side="left"))
        hi = int(np.searchsorted(self.hashes, key, side="right"))
        packed = self.values[lo:hi].astype(np.int64)
        tids = packed >> 15
        offs = packed & 0x7FFF
        extra = self.overflow.get(int(h))
        if extra:
            et = np.array([t for t, _ in extra], dtype=np.int64)
            eo = np.array([o for _, o in extra], dtype=np.int64)
            tids = np.concatenate([tids, et])
            offs = np.concatenate([offs, eo])
        return tids, offs


def build_index(track_landmarks: dict[int, tuple[np.ndarray, np.ndarray]]) -> Index:
    """Build the inverted index from {track_id: (hashes, offsets)}."""
    hs, vs = [], []
    overflow: dict[int, list[tuple[int, int]]] = {}
    for tid, (hashes, offsets) in track_landmarks.items():
        if tid >= 1 << 17:
            raise ValueError("track id does not fit packed index value")
        fits = offsets < (1 << 15)
        if not bool(fits.all()):
            bad_h = hashes[~fits]
            bad_o = offsets[~fits]
            for h, o in zip(bad_h.tolist(), bad_o.tolist(), strict=True):
                overflow.setdefault(int(h), []).append((int(tid), int(o)))
        hs.append(hashes[fits])
        vs.append(
            ((np.int64(tid) << 15) | offsets[fits].astype(np.int64)).astype(np.uint32)
        )
    if not hs:
        return Index()
    h = np.concatenate(hs)
    v = np.concatenate(vs)
    order = np.argsort(h, kind="stable")
    return Index(hashes=h[order], values=v[order], overflow=overflow)


@dataclass
class MatchResult:
    track_id: int | None
    score: int  # best (track, offset-delta) bin count
    runner_up: int  # best bin count of any other track
    delta_hops: int  # winning offset delta (track offset - query offset)

    @property
    def margin(self) -> int:
        return self.score - self.runner_up


# Acceptance rule (design §6.4): a match must clear BOTH a best-bin
# count floor and a best-vs-runner-up margin. Calibrated by the P0
# completion sweep over 78 negative queries against the 381-track
# library (density 20, Opus 32 kbps, raw scores in sweep_cache.json):
# negatives topped out at score 8 / margin 2, and the only negative
# with margin >= 3 scored 6 — so neither test alone separates the
# populations, but the pair does: floor 8 + margin 3 gives 0/78 false
# matches while keeping 8 s light-noise accuracy at 0.917. A floor of
# 10 with no margin test was strictly worse (same 0 false matches, but
# 8 s heavy accuracy 0.771 vs 0.833 and difffile 0.95 vs 1.00).
# See RESULTS.md.
MIN_SCORE = 8
MIN_MARGIN = 3


def match(
    index: Index,
    q_hashes: np.ndarray,
    q_offsets: np.ndarray,
    min_score: int = MIN_SCORE,
    min_margin: int = MIN_MARGIN,
) -> MatchResult:
    """Offset voting: for each query hash found in the index, vote on
    (track, track_offset - query_offset); the fullest bin wins.

    Vectorised: all (track, delta) votes are materialised as one int64
    key array and counted with np.unique, instead of a Python dict.
    """
    if index.n_entries == 0 or len(q_hashes) == 0:
        return MatchResult(None, 0, 0, 0)
    # group query offsets by hash
    order = np.argsort(q_hashes, kind="stable")
    sorted_h = q_hashes[order]
    sorted_o = q_offsets[order].astype(np.int64)
    uniq, starts = np.unique(sorted_h, return_index=True)
    ends = np.append(starts[1:], len(sorted_h))
    tid_parts: list[np.ndarray] = []
    delta_parts: list[np.ndarray] = []
    for h, s, e in zip(uniq.tolist(), starts.tolist(), ends.tolist(), strict=True):
        tids, toffs = index.postings(int(h))
        if len(tids) == 0:
            continue
        q_offs = sorted_o[s:e]
        deltas = toffs[None, :].astype(np.int64) - q_offs[:, None]
        tid_parts.append(np.broadcast_to(tids.astype(np.int64), deltas.shape).ravel())
        delta_parts.append(deltas.ravel())
    if not tid_parts:
        return MatchResult(None, 0, 0, 0)
    all_tid = np.concatenate(tid_parts)
    all_delta = np.concatenate(delta_parts)
    # delta range is (-2^21, 2^21) for any realistic track/query length
    keys = all_tid * (1 << 22) + (all_delta + (1 << 21))
    ukeys, counts = np.unique(keys, return_counts=True)
    bin_tid = ukeys // (1 << 22)
    bin_delta = (ukeys % (1 << 22)) - (1 << 21)
    # best bin per track
    best_count = np.zeros(int(bin_tid.max()) + 1, dtype=np.int64)
    np.maximum.at(best_count, bin_tid, counts)
    win_tid = int(np.argmax(best_count))
    win_score = int(best_count[win_tid])
    win_delta = int(bin_delta[(bin_tid == win_tid) & (counts == win_score)][0])
    others = np.delete(best_count, win_tid)
    runner = int(others.max()) if len(others) else 0
    if win_score < min_score or win_score - runner < min_margin:
        return MatchResult(None, win_score, runner, win_delta)
    return MatchResult(win_tid, win_score, runner, win_delta)


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------


def _self_test() -> int:
    rng = np.random.default_rng(7)
    sr = SAMPLE_RATE
    # synthetic "song": a chord progression, each chord with harmonics and
    # a percussive envelope — peak-rich like real music
    chords = [
        [110.0, 165.0, 220.0, 277.0],
        [98.0, 147.0, 196.0, 247.0],
        [87.0, 131.0, 175.0, 220.0],
        [110.0, 165.0, 220.0, 262.0],
        [98.0, 147.0, 196.0, 294.0],
        [87.0, 131.0, 175.0, 262.0],
        [110.0, 165.0, 220.0, 330.0],
        [98.0, 147.0, 196.0, 247.0],
    ]

    def render(scale: float) -> list[np.ndarray]:
        pieces = []
        for chord in chords:
            ct = np.arange(sr // 2) / sr  # 0.5 s per chord
            seg = np.zeros(len(ct))
            for f in chord:
                for harm, amp in ((1, 1.0), (2, 0.6), (3, 0.35), (4, 0.2)):
                    seg += amp * np.sin(2 * np.pi * f * scale * harm * ct + harm)
            env = 0.4 + 0.6 * np.exp(-3 * ct)
            pieces.append(seg * env)
        return pieces

    # second half transposed so no 4 s slice is ambiguous
    tone = np.concatenate(render(1.0) + render(1.335))  # 8 s total
    pcm = (0.3 * tone + 0.01 * rng.standard_normal(len(tone))).astype(np.float32)

    hashes, offsets = extract_landmarks(pcm)
    assert len(hashes) > 100, f"too few landmarks: {len(hashes)}"

    blob = encode_blob(hashes, offsets)
    assert len(blob) == _BLOB_HEADER.size + 8 * len(hashes)
    h2, o2 = decode_blob(blob)
    assert np.array_equal(hashes, h2) and np.array_equal(offsets, o2)

    index = build_index({1: (hashes, offsets)})
    # query: a 4 s slice starting at 1.0 s, lightly noised
    start = sr
    clip = pcm[start : start + 4 * sr] + 0.02 * rng.standard_normal(4 * sr)
    qh, qo = extract_landmarks(clip.astype(np.float32))
    res = match(index, qh, qo)
    assert res.track_id == 1 and res.score >= MIN_SCORE, res
    expected_delta = start // HOP
    assert abs(res.delta_hops - expected_delta) <= 2, (
        res.delta_hops,
        expected_delta,
    )
    # negative: unrelated noise must not match
    nh, no = extract_landmarks(rng.standard_normal(sr * 4).astype(np.float32))
    nres = match(index, nh, no)
    assert nres.track_id is None, nres
    print(
        f"self-test OK: {len(hashes)} landmarks, blob {len(blob)} B, "
        f"query score {res.score} margin {res.margin}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(_self_test())
