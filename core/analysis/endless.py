"""where a song can go on from somewhere else in itself without anyone hearing
the seam: the player's Endless repeat jumps between these.

the song is cut at its beats, and each beat described by what it sounds like
(harmony, timbre, loudness, in two halves so its rhythm counts). beat i can
be followed by beat j when j and the beats around it sound like i and the
beats around it: the ear expected i and gets its twin. the two places are
then lined up on the waveform itself, to the sample, and the seam moved to
the quiet moment just before the beat.

only the distance between the two places has to be exact: a browser's decoder
may start a file some milliseconds earlier or later than ffmpeg does, and
that moves both by the same.

runs in the analysis process (core/analysis/isolated.py). numpy, and librosa
for the beats, like the rest of core/analysis.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from core.analysis import features

VERSION = 1
SR = features.SR
HOP = 512                 # 23 ms: the features
BEAT_HOP = 128            # 6 ms: the beats
SHORT_S = 40.0
LONG_S = 10 * 60          # the player holds the whole song in memory
MIN_BEATS = 48            # a fast song may be followed at half its tempo
MIN_CONFIDENCE = 0.1      # of the tempo: rubato and noise have none
BACK, AHEAD = 4, 8        # beats around a jump that have to match
MIN_DISTANCE = 16         # beats: a shorter jump is a stutter
MAX_JUMPS = 80
# how unlike two places may be: at all, and next to what this song's places
# usually differ by
LIMIT, LIKENESS = 0.25, 0.3
SEARCH_S = 0.03           # how far a beat may be off where it's marked
MATCH_S = 0.18            # of waveform lined up around the seam

WHY_LONG, WHY_SHORT, WHY_BEAT, WHY_ALIKE = "long", "short", "no_beat", "nothing_alike"


def _no(why: str) -> Dict[str, Any]:
    return {"version": VERSION, "suited": False, "why": why, "jumps": [], "last": None, "beat": None}


def analyze(path: str, *, runner=None) -> Dict[str, Any]:
    y = features._decode(path, length=LONG_S + 1, runner=runner)
    return of(y)


def of(y: np.ndarray) -> Dict[str, Any]:
    """``{suited, why, beat, last, jumps: [[at, to, fade], ...]}`` in seconds.
    ``last`` is the final way back: past it the song would end"""
    if y.size > LONG_S * SR:
        return _no(WHY_LONG)
    if y.size < SHORT_S * SR:
        return _no(WHY_SHORT)
    beats = beats_of(y)
    if beats is None or beats.size < MIN_BEATS:
        return _no(WHY_BEAT)
    unlike = distances(describe(y, beats))
    pairs = choose(unlike, bar_of(unlike))
    if not any(j < i for i, j in pairs):
        return _no(WHY_ALIKE)
    jumps = [seam(y, int(beats[i]), int(beats[j])) for i, j in pairs]
    jumps.sort()
    return {"version": VERSION, "suited": True, "why": None,
            "beat": round(float(np.median(np.diff(beats))) / SR, 4),
            "last": max(at for at, to, _ in jumps if to < at),
            "jumps": [list(j) for j in jumps]}


# ── the beats ────────────────────────────────────────────────────────────

def beats_of(y: np.ndarray) -> Optional[np.ndarray]:
    """where the beats are, in samples. None without a steady one"""
    import librosa
    bpm, confidence = features.tempo(y, SR)
    if not bpm or confidence < MIN_CONFIDENCE:
        return None
    env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=BEAT_HOP, n_fft=1024, aggregate=np.median)
    _, frames = librosa.beat.beat_track(onset_envelope=env, sr=SR, hop_length=BEAT_HOP, bpm=bpm, trim=True)
    frames = np.asarray(frames, dtype=np.int64)
    return frames * BEAT_HOP if frames.size else None


# ── what each beat sounds like ───────────────────────────────────────────

def describe(y: np.ndarray, beats: np.ndarray) -> np.ndarray:
    """a row for each beat (but the last, which has no end), scaled so that the
    squared distance between two rows is how unlike they sound: about 1 for
    two beats picked at random"""
    import librosa
    power = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP)) ** 2
    chroma = librosa.feature.chroma_stft(S=power, sr=SR, norm=2)
    mel = librosa.power_to_db(librosa.feature.melspectrogram(S=power, sr=SR, n_mels=48), top_db=70)
    timbre = librosa.feature.mfcc(S=mel, n_mfcc=16)
    # the first is how loud it is, the rest what it's made of
    loud, timbre = mel.mean(axis=0, keepdims=True), timbre[1:]
    halves = np.sort(np.concatenate([beats[:-1], (beats[:-1] + beats[1:]) // 2, beats[-1:]])) / HOP

    def per_beat(m: np.ndarray) -> np.ndarray:
        edges = np.clip(np.round(halves).astype(int), 0, m.shape[1] - 1)
        total = np.concatenate([np.zeros((m.shape[0], 1)), np.cumsum(m, axis=1, dtype=np.float64)], axis=1)
        a, b = edges[:-1], np.maximum(edges[1:], edges[:-1] + 1)
        means = (total[:, b] - total[:, a]) / (b - a)
        return means.T.reshape(beats.size - 1, -1)

    def scaled(m: np.ndarray, weight: float, floor: float) -> np.ndarray:
        # by its usual spread, but one that hardly moves isn't blown up
        spread = max(float(np.sqrt(np.mean(np.var(m, axis=0)))), floor)
        return m / spread * np.sqrt(weight / (2 * m.shape[1]))

    return np.concatenate([scaled(per_beat(chroma), 0.45, 0.05), scaled(per_beat(timbre), 0.4, 3.0),
                           scaled(per_beat(loud), 0.15, 2.0)], axis=1).astype(np.float32)


def distances(rows: np.ndarray) -> np.ndarray:
    """how unlike beat i and beat j are, with the beats around them. inf where
    there aren't enough around"""
    n = rows.shape[0]
    sq = np.sum(rows ** 2, axis=1)
    d = np.maximum(sq[:, None] + sq[None, :] - 2 * rows @ rows.T, 0)
    out = np.full((n, n), np.inf, dtype=np.float32)
    m = n - BACK - AHEAD + 1
    if m <= 0:
        return out
    total = np.zeros((m, m), dtype=np.float32)
    worst = np.zeros((m, m), dtype=np.float32)
    for k in range(BACK + AHEAD):
        part = d[k:k + m, k:k + m]
        total += part
        if BACK - 1 <= k <= BACK + 1:      # right at the seam none may stick out
            worst = np.maximum(worst, part)
    out[BACK:BACK + m, BACK:BACK + m] = np.maximum(total / (BACK + AHEAD), worst / 2)
    return out


def bar_of(unlike: np.ndarray) -> int:
    """beats to a bar: the song is most like itself whole bars apart"""
    n = unlike.shape[0]

    def apart(beats: int) -> float:
        # twelve beats are whole bars either way, so they don't tell
        lags = [lag for lag in range(beats, min(n, beats * 24), beats) if lag % 12]
        vals = [np.diagonal(unlike, lag) for lag in lags]
        vals = [float(np.median(v[np.isfinite(v)])) for v in vals if np.isfinite(v).any()]
        return float(np.mean(sorted(vals)[:max(1, len(vals) // 2)])) if vals else np.inf

    return 3 if apart(3) < 0.85 * apart(4) else 4


# ── which jumps ──────────────────────────────────────────────────────────

def choose(unlike: np.ndarray, bar: int) -> List[Tuple[int, int]]:
    """(from, to) in beats: the best ways out of a place, spread over the song"""
    known = np.isfinite(unlike)
    i, j = np.indices(unlike.shape)
    far = known & (np.abs(i - j) >= MIN_DISTANCE)
    if not far.any():
        return []
    limit = min(LIMIT, LIKENESS * float(np.median(unlike[far])))
    fits = far & (unlike <= limit) & ((j - i) % bar == 0)
    if not fits.any():
        return []
    cost = np.where(fits, unlike, np.inf)
    ways: List[Tuple[float, int, int]] = []
    for at in np.nonzero(fits.any(axis=1))[0]:
        row = cost[at]
        for to in np.argsort(row)[:3]:
            if np.isfinite(row[to]):
                ways.append((float(row[to]), int(at), int(to)))
    back = [w for w in ways if w[2] < w[1]]
    if not back:
        return []
    # the last ways back come first: without one the song ends there
    end = max(w[1] for w in back)
    picked = [w for w in back if w[1] == end]
    taken = {(a, b) for _, a, b in picked}
    for w in sorted(ways):
        if len(picked) >= MAX_JUMPS:
            break
        _, a, b = w
        # past the last way back the song would end, and close before it it
        # would have to jump again at once. one just beside another of the
        # same length is the same jump
        if a > end or b > end - MIN_DISTANCE or any(abs(a - x) < bar and abs((b - a) - (z - x)) < bar for x, z in taken):
            continue
        picked.append(w)
        taken.add((a, b))
    return [(a, b) for _, a, b in picked]


# ── the seam ─────────────────────────────────────────────────────────────

def _around(y: np.ndarray, at: int, half: int) -> np.ndarray:
    a = np.zeros(2 * half, dtype=np.float64)
    lo, hi = max(0, at - half), min(y.size, at + half)
    if hi > lo:
        a[lo - (at - half):hi - (at - half)] = y[lo:hi]
    return a


def seam(y: np.ndarray, a: int, b: int) -> Tuple[float, float, float]:
    """(at, to, fade) in seconds for a jump from the beat at sample ``a`` to the
    one at ``b``: ``to`` moved until the two waveforms lie on each other"""
    half, reach = int(MATCH_S * SR / 2), int(SEARCH_S * SR)
    here = _around(y, a, half)
    there = _around(y, b, half + reach)
    n = here.size + there.size
    corr = np.fft.irfft(np.fft.rfft(there, n) * np.conj(np.fft.rfft(here, n)), n)[:2 * reach + 1]
    energy = np.concatenate([[0.0], np.cumsum(there ** 2)])
    norms = np.sqrt((energy[here.size:here.size + 2 * reach + 1] - energy[:2 * reach + 1])
                    * float(np.sum(here ** 2))) + 1e-9
    match = corr / norms
    best = int(np.argmax(match))
    b += best - reach
    # just before the beat, where both are quietest: a fade over the hit
    # itself would be heard twice
    span, step = int(0.045 * SR), int(0.005 * SR)
    quiet = [float(np.sum(_around(y, a - s, step) ** 2) + np.sum(_around(y, b - s, step) ** 2))
             for s in range(0, span, step)]
    s = int(np.argmin(quiet)) * step
    # two waveforms that agree can take a short fade; two that only sound
    # alike need the ear a little longer
    fade = 0.012 if match[best] > 0.7 else 0.03 if match[best] > 0.35 else 0.05
    return round((a - s) / SR, 5), round((b - s) / SR, 5), fade
