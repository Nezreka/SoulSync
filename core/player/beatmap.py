"""Cached rhythm beatmap, 3-band onsets, and instrument parts for music games (TimeSync).

Computes once per audio file using ffmpeg + numpy (no extra dependencies) and
caches a compact JSON file under ``<song_cache_root>/../beatmaps/``, the last
``KEEP`` of them. a song that couldn't be read gets a plain grid, and that one
isn't kept: the drive may have been asleep.

the parts come twice. a few seconds after the first ask they're told apart by
their sound (``separation: "hpss"``), and later, when the server has the time,
from the really split song (``"demucs"``, core/player/song_parts.py).

Payload schema::

    {
        "version": 2,
        "track_id": 42,
        "bpm": 124.0,
        "offset": 0.142,
        "duration": 211.4,
        "beats": [0.142, 0.626, ...],
        "sections": [{"t": 0.0, "e": 0.35}, ...],
        "onsets": {
            "low":  [...],   # 20..200 Hz  (kick / bass)
            "mid":  [...],   # 200..2500 Hz (vocals / lead)
            "high": [...]    # 2500..8000 Hz (snare / hi-hat)
        },
        "parts": {
            "drums": {
                "kick":  [[t, strength], ...],
                "snare": [[t, strength], ...],
                "hat":   [[t, strength], ...]
            },
            "bass":   [[t, strength, pitch, hold_s], ...],
            "vocals": [[t, strength, pitch, hold_s], ...],
            "lead":   [[t, strength, pitch, hold_s], ...]
        },
        "separation": "demucs" | "hpss" | "none",
        "source": "analysis" | "bpm"
    }
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from utils.logging_config import get_logger

logger = get_logger("player.beatmap")

VERSION = 2
WORKED_OUT = 3              # goes up when the same song gets other notes: the kept ones are done again
KEEP = 2000                 # about 90 KB each
FAILED_FOR_S = 600.0        # a file that couldn't be read isn't tried on every ask
AT_ONCE = 2                 # a party asks for its next song all together
BLOCK = 2048                # frames looked at in one go: a whole song took a gigabyte
SR = 22050
N_FFT = 1024
HOP = 256  # ~86.13 Hz frame rate (~11.6 ms resolution)
HPSS_KT = 17  # ~200 ms time-axis median filter isolates sustained harmonic notes
HPSS_KF = 17  # ~365 Hz freq-axis median filter isolates vertical percussive attacks
MEDIAN_ROWS = 256  # frames per median step, so it stays inside the cpu's cache
DRUM_FLOOR = 0.12  # this much quieter than a part's loud hits is another instrument leaking in
TUNE_FLOOR = 0.2
BOTH_DRUMS = 0.8  # from here on a kick under a snare is a real one
MAX_ANALYZE_S = 10 * 60  # cap full decode at 10 minutes
MIN_BPM = 60.0
MAX_BPM = 200.0
SECTION_SECONDS = 12.0
# a hit shows in a frame before the frame's middle gets there: the window's far
# edge has it first. measured on clicks; without it every note came this early
HEARD_S = 0.033
STEMS = ("drums", "bass", "vocals", "other")
UNHEARD = 0.03  # a stem this much (30 dB) under what sounds around it is what the splitting left over
SILENT = 0.002  # and this much under the song's loud parts nobody plays at all

WHOLE = {"low": (20.0, 200.0), "mid": (200.0, 2500.0), "high": (2500.0, 8000.01)}

_root_override: Optional[Path] = None
_build_locks: "weakref.WeakValueDictionary[str, Any]" = weakref.WeakValueDictionary()
_locks_guard = threading.Lock()
_room = threading.BoundedSemaphore(AT_ONCE)
_failed: Dict[str, float] = {}


def root() -> Path:
    if _root_override is not None:
        return _root_override
    from core.player import song_convert as SC
    return SC.root().parent / "beatmaps"


def set_root(path: Optional[Path]) -> None:
    global _root_override
    _root_override = Path(path) if path is not None else None


def _cache_key(path: str, size: int, mtime_ns: int, bpm_hint: Optional[float]) -> str:
    hint = f"{round(float(bpm_hint), 2)}" if bpm_hint and math.isfinite(bpm_hint) else ""
    raw = f"v{VERSION}.{WORKED_OUT}|{path}|{size}|{mtime_ns}|{hint}".encode("utf-8", errors="replace")
    return hashlib.sha256(raw).hexdigest()[:32]


def _clamp_bpm(bpm: Optional[float]) -> Optional[float]:
    if bpm is None:
        return None
    try:
        val = float(bpm)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    while val < MIN_BPM:
        val *= 2.0
    while val > MAX_BPM:
        val *= 0.5
    return round(val, 2)


def bpm_fallback(track_id: int, bpm: Optional[float], duration: float) -> Dict[str, Any]:
    """Deterministic BPM-grid fallback when raw audio cannot be decoded."""
    tempo = _clamp_bpm(bpm) or 120.0
    dur = max(0.0, float(duration or 0.0))
    step = 60.0 / tempo
    beats: List[float] = []
    t = 0.0
    while t <= dur and len(beats) < 2000:
        beats.append(round(t, 3))
        t += step
    sections: List[Dict[str, float]] = []
    if dur > 0.0:
        s = 0.0
        while s < dur:
            sections.append({"t": round(s, 3), "e": 0.5})
            s += SECTION_SECONDS
    return {
        "version": VERSION,
        "track_id": int(track_id),
        "bpm": tempo,
        "offset": 0.0,
        "duration": round(dur, 3),
        "beats": beats,
        "sections": sections,
        "onsets": {"low": [], "mid": [], "high": []},
        "parts": {
            "drums": {"kick": [], "snare": [], "hat": []},
            "bass": [],
            "vocals": [],
            "lead": [],
        },
        "separation": "none",
        "source": "bpm",
    }


def _median_of(rows: List[np.ndarray]) -> np.ndarray:
    """the median of an odd number of equal arrays, cell by cell. the smallest
    and the biggest of half of them go, one more comes in, until one is left:
    the same answer as np.partition on all the windows, about seven times
    faster and without holding every window at once"""
    first = len(rows) // 2 + 2
    a = [r.copy() for r in rows[:first]]
    rest = list(rows[first:])
    tmp = np.empty_like(a[0])

    def order(i: int, j: int) -> None:
        np.minimum(a[i], a[j], out=tmp)
        np.maximum(a[i], a[j], out=a[j])
        a[i][...] = tmp

    while len(a) > 1:
        n = len(a)
        for i in range(n // 2):
            order(i, n - 1 - i)
        for i in range(1, (n + 1) // 2):
            order(0, i)
        for i in range(n // 2, n - 1):
            order(i, n - 1)
        a = a[1:-1]
        if rest:
            a.append(rest.pop(0).copy())
    return a[0]


def _running_median(arr: np.ndarray, k: int, axis: int) -> np.ndarray:
    """exact running median of odd length ``k`` over time (axis 0) or pitch (axis 1)"""
    pad = k // 2
    out = np.empty_like(arr)
    wide = np.pad(arr, ((pad, pad), (0, 0)) if axis == 0 else ((0, 0), (pad, pad)), mode="edge")
    for at in range(0, arr.shape[0], MEDIAN_ROWS):
        end = min(arr.shape[0], at + MEDIAN_ROWS)
        out[at:end] = _median_of([wide[at + i:end + i] if axis == 0 else wide[at:end, i:i + arr.shape[1]]
                                  for i in range(k)])
    return out


def _bins(freqs: np.ndarray, lo: float, hi: float) -> np.ndarray:
    idx = np.flatnonzero((freqs >= lo) & (freqs < hi))
    return idx if idx.size > 0 else np.array([0], dtype=np.intp)


def _log_place(freqs: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """where each bin lies between the lowest and the highest, 0..1, an octave
    as wide as the next one: pitch the way it's heard"""
    lf = np.log2(np.maximum(freqs[mask], 1.0))
    span = float(lf[-1] - lf[0]) if lf.size > 1 else 1.0
    return ((lf - lf[0]) / max(1e-6, span)).astype(np.float32)


def _rise(lin: np.ndarray, last: Dict[str, Optional[np.ndarray]], name: str) -> Tuple[np.ndarray, np.ndarray]:
    """(log flux, plain rise) of one part's bins, and its last frame kept for the next block"""
    before = last[name] if last[name] is not None else lin[:1]
    last[name] = lin[-1:]
    with_before = np.concatenate((before, lin))
    up = np.maximum(np.diff(with_before, axis=0), 0.0).mean(axis=1)
    return np.maximum(np.diff(np.log1p(with_before * 10.0), axis=0), 0.0).mean(axis=1), up


def _stft_hpss_features(samples: np.ndarray, sr: int = SR) -> Dict[str, np.ndarray]:
    """Compute chunked 3-band fluxes, RMS, and HPSS separated drum & melodic features.

    Per part: ``_f`` the log flux that says where a hit is, ``_r`` how much
    louder it got in plain loudness (how big a hit it is), and for the melodic
    ones ``_e`` the log energy and ``_c`` the pitch.

    Uses Fitzgerald (2010) median-filter Harmonic-Percussive Source Separation with
    Wiener soft masking inside ``BLOCK``-sized chunks (+ ``HPSS_KT // 2`` halo frames)
    so peak RAM stays tiny even on 10-minute songs while remaining bit-identical
    across chunk boundaries.
    """
    n = samples.shape[0]
    keys = (
        "low", "mid", "high", "rms",
        "kick_f", "kick_r", "snare_f", "snare_r", "hat_f", "hat_r",
        "bass_f", "bass_r", "bass_e", "bass_c",
        "vocals_f", "vocals_r", "vocals_e", "vocals_c",
        "lead_f", "lead_r", "lead_e", "lead_c",
    )
    if n < N_FFT:
        return {k: np.zeros(1, dtype=np.float32) for k in keys}

    frames = 1 + (n - N_FFT) // HOP
    windowed = np.lib.stride_tricks.sliding_window_view(samples, N_FFT)[::HOP][:frames]
    hann = np.hanning(N_FFT).astype(np.float32)
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / sr)

    def _mask(lo: float, hi: float) -> np.ndarray:
        return _bins(freqs, lo, hi)

    v1_masks = [_mask(lo, hi) for lo, hi in WHOLE.values()]
    p_masks = {
        "kick": _mask(30.0, 145.0),
        "snare_lo": _mask(170.0, 600.0),
        "snare_hi": _mask(1800.0, 5500.0),
        "hat": _mask(5500.0, min(11000.0, sr * 0.5)),
    }
    h_masks = {
        "bass": _mask(40.0, 220.0),
        "vocals": _mask(220.0, 1800.0),
        "lead": _mask(500.0, 4800.0),
    }
    h_pos = {name: _log_place(freqs, m) for name, m in h_masks.items()}

    out: Dict[str, np.ndarray] = {k: np.empty(frames, dtype=np.float32) for k in keys}
    v1_last: List[Optional[np.ndarray]] = [None, None, None]
    p_last: Dict[str, Optional[np.ndarray]] = {name: None for name in p_masks}
    h_last: Dict[str, Optional[np.ndarray]] = {name: None for name in h_masks}

    pad_t = HPSS_KT // 2
    for at in range(0, frames, BLOCK):
        end = min(frames, at + BLOCK)
        s0 = max(0, at - pad_t)
        s1 = min(frames, end + pad_t)
        spec_halo = np.abs(np.fft.rfft(windowed[s0:s1] * hann, axis=1)).astype(np.float32)
        chunk_off = at - s0
        chunk_len = end - at
        spec = spec_halo[chunk_off:chunk_off + chunk_len]

        # 1) Legacy 3-band fluxes + RMS.
        part = windowed[at:end]
        out["rms"][at:end] = np.sqrt(np.mean(part * part, axis=1) + 1e-12)
        for i, mask in enumerate(v1_masks):
            band = np.log1p(spec[:, mask] * 10.0)
            before = v1_last[i] if v1_last[i] is not None else band[:1]
            out[("low", "mid", "high")[i]][at:end] = np.maximum(np.diff(band, axis=0, prepend=before), 0.0).mean(axis=1)
            v1_last[i] = band[-1:]

        # 2) Vectorized HPSS soft-masking (harmonic = sustained tones, percussive = drum attacks).
        ht = _running_median(spec_halo, HPSS_KT, 0)[chunk_off:chunk_off + chunk_len]
        pf = _running_median(spec, HPSS_KF, 1)
        ht2 = ht * ht
        pf2 = pf * pf
        denom = ht2 + pf2 + 1e-12
        h_spec = spec * (ht2 / denom)
        p_spec = spec * (pf2 / denom)

        # 3) Percussive drum channels (kick, geometric-mean snare body*crack, hi-hat).
        p_flux_chunk: Dict[str, np.ndarray] = {}
        p_up: Dict[str, np.ndarray] = {}
        for name, mask in p_masks.items():
            p_flux_chunk[name], p_up[name] = _rise(p_spec[:, mask], p_last, name)
        out["kick_f"][at:end] = p_flux_chunk["kick"]
        out["snare_f"][at:end] = np.sqrt(p_flux_chunk["snare_lo"] * p_flux_chunk["snare_hi"])
        out["hat_f"][at:end] = p_flux_chunk["hat"]
        out["kick_r"][at:end] = p_up["kick"]
        out["snare_r"][at:end] = np.sqrt(p_up["snare_lo"] * p_up["snare_hi"])
        out["hat_r"][at:end] = p_up["hat"]

        # 4) Harmonic melodic channels (flux, log energy for holds, normalized pitch centroid).
        for name, mask in h_masks.items():
            lin = h_spec[:, mask]
            out[f"{name}_f"][at:end], out[f"{name}_r"][at:end] = _rise(lin, h_last, name)
            out[f"{name}_e"][at:end] = np.log1p(lin * 10.0).mean(axis=1)
            out[f"{name}_c"][at:end] = (lin @ h_pos[name]) / (lin.sum(axis=1) + 1e-9)

    return out


def _band_features(samples: np.ndarray, bands: Dict[str, Tuple[float, float]], sr: int = SR) -> Dict[str, np.ndarray]:
    """the same per band as ``_stft_hpss_features`` per part, for a sound that
    is one instrument already (or the whole song): ``_f`` log flux, ``_r`` plain
    rise, ``_e`` loudness, ``_c`` pitch. the loudness is a real one here and not
    a mean of logs: a little noise everywhere would beat one clear tone"""
    kinds = ("f", "r", "e", "c")
    n = samples.shape[0]
    if n < N_FFT:
        return {f"{name}_{k}": np.zeros(1, dtype=np.float32) for name in bands for k in kinds}

    frames = 1 + (n - N_FFT) // HOP
    windowed = np.lib.stride_tricks.sliding_window_view(samples, N_FFT)[::HOP][:frames]
    hann = np.hanning(N_FFT).astype(np.float32)
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / sr)
    bins = {name: _bins(freqs, lo, hi) for name, (lo, hi) in bands.items()}
    place = {name: _log_place(freqs, at) for name, at in bins.items()}
    out = {f"{name}_{k}": np.empty(frames, dtype=np.float32) for name in bands for k in kinds}
    last: Dict[str, Optional[np.ndarray]] = dict.fromkeys(bands)
    for at in range(0, frames, BLOCK):
        end = min(frames, at + BLOCK)
        spec = np.abs(np.fft.rfft(windowed[at:end] * hann, axis=1)).astype(np.float32)
        for name, mask in bins.items():
            lin = spec[:, mask]
            out[f"{name}_f"][at:end], out[f"{name}_r"][at:end] = _rise(lin, last, name)
            out[f"{name}_e"][at:end] = np.sqrt(np.mean(lin * lin, axis=1) + 1e-12)
            out[f"{name}_c"][at:end] = (lin @ place[name]) / (lin.sum(axis=1) + 1e-9)
    return out


def _pick_part_events(
    flux: np.ndarray,
    rise: np.ndarray,
    fps: float,
    *,
    floor: float = DRUM_FLOOR,
    energy: Optional[np.ndarray] = None,
    centroid: Optional[np.ndarray] = None,
    min_gap_s: float = 0.14,
    thresh_k: float = 1.25,
    max_peaks: int = 900,
    with_pitch: bool = False,
    energy_floor_ratio: float = 0.0,
) -> List[List[float]]:
    """Adaptive peak picker returning ``[t, strength]`` or ``[t, strength, pitch, hold_s]``.

    ``strength`` is how big a hit is next to the part's big ones, in plain
    loudness: in the log flux a hat's trace in the snare counted like a snare.
    one far below them is another instrument leaking in and is left out.
    """
    n = flux.size
    if n < 5:
        return []
    win = max(5, int(round(fps * 0.45)))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    local_mean = np.convolve(flux, kernel, mode="same")
    local_std = np.sqrt(np.maximum(0.0, np.convolve(flux * flux, kernel, mode="same") - local_mean * local_mean))
    global_floor = float(np.percentile(flux, 70)) * 0.55
    thresh = np.maximum(local_mean + thresh_k * local_std, global_floor)
    silence_gate = 0.0
    if energy is not None and energy_floor_ratio > 0.0:
        silence_gate = max(1e-4, float(np.percentile(energy, 92)) * energy_floor_ratio)

    min_gap = max(1, int(round(min_gap_s * fps)))
    peaks: List[int] = []
    last = -min_gap
    for i in range(1, n - 1):
        val = flux[i]
        if val > thresh[i] and val >= flux[i - 1] and val > flux[i + 1]:
            if silence_gate > 0.0 and energy is not None and float(energy[min(n - 1, i + 1)]) < silence_gate:
                continue
            if i - last >= min_gap:
                peaks.append(i)
                last = i
            elif peaks and val > flux[peaks[-1]]:
                peaks[-1] = i
                last = i
    if not peaks:
        return []
    # a hit rises over a frame or two either side
    level = {i: float(np.sum(rise[max(0, i - 2):i + 3])) for i in peaks}
    full = max(1e-6, float(np.percentile(list(level.values()), 90)))
    peaks = [i for i in peaks if level[i] >= floor * full]
    if len(peaks) > max_peaks:
        strongest = sorted(peaks, key=lambda idx: level[idx], reverse=True)[:max_peaks]
        peaks = sorted(strongest)

    e_floor = float(np.percentile(energy, 45)) if energy is not None else 0.0
    max_hold_f = int(fps * 2.4)
    min_hold_f = int(fps * 0.28)
    events: List[List[float]] = []
    for i in peaks:
        t_s = round(i / fps + HEARD_S, 3)
        strength = round(min(1.0, math.sqrt(level[i] / full)), 2)
        if with_pitch and energy is not None and centroid is not None:
            peak_e = float(energy[min(n - 1, i + 2)])
            hold_f = 0
            if peak_e > e_floor * 1.15:
                cut = max(e_floor, peak_e * 0.58)
                lim = min(n, i + max_hold_f)
                for k in range(i + 2, lim):
                    if energy[k] < cut or (k > i + 6 and flux[k] > thresh[k] * 1.15):
                        break
                    hold_f += 1
            hold_s = round(hold_f / fps, 2) if hold_f >= min_hold_f else 0.0
            pitch = round(float(centroid[min(n - 1, i + 1)]), 2)
            events.append([t_s, strength, pitch, hold_s])
        else:
            events.append([t_s, strength])
    return events


def _one_drum(kick: List[List[float]], snare: List[List[float]]) -> None:
    """a loud kick shows a little in the snare's range and the other way round.
    of two at the same moment the clearly smaller one goes; both played
    together are both big and both stay."""
    def without(mine: List[List[float]], other: List[List[float]]) -> List[List[float]]:
        return [m for m in mine if not (m[1] < BOTH_DRUMS and any(
            abs(o[0] - m[0]) <= 0.035 and o[1] > m[1] + 0.1 for o in other))]

    kick[:], snare[:] = without(kick, snare), without(snare, kick)


def _on_the_grid(env: np.ndarray, fps: float, bpms: np.ndarray) -> Tuple[float, float]:
    """(bpm, seconds to the first beat) of the even grid with the most going on
    under it, over the whole song"""
    # a hit is a frame or two wide and a hand is never that exact
    soft = np.convolve(env - float(np.mean(env)), (0.25, 0.5, 1.0, 0.5, 0.25), mode="same")
    best = (-np.inf, float(bpms[0]), 0.0)
    for bpm in bpms:
        step = 60.0 / float(bpm) * fps
        count = int((env.size - 1) / step)
        if count < 4:
            continue
        phases = np.arange(0.0, step, 1.0)
        at = np.rint(phases[:, None] + step * np.arange(count)).astype(np.int64)
        score = soft[np.minimum(at, env.size - 1)].mean(axis=1)
        i = int(np.argmax(score))
        if score[i] > best[0]:
            best = (float(score[i]), float(bpm), float(phases[i]))
    step = 60.0 / best[1]
    return best[1], (best[2] / fps + HEARD_S) % step


def _steady_grid(env: np.ndarray, fps: float, about: float) -> Tuple[float, float]:
    """the tempo near ``about`` that stays on the beat to the end. a tag says
    124 for 123.8, and a tempo read off whole frames is up to 1 % off: after
    four minutes either is a beat away"""
    # how far off it may be where the looking ends: a quarter beat, then a frame
    beats = max(8.0, env.size / fps * about / 60.0)
    coarse = np.arange(about * 0.985, about * 1.015, max(0.01, about * 0.25 / beats))
    bpm, _ = _on_the_grid(env, fps, coarse)
    near = about * 0.5 / beats
    return _on_the_grid(env, fps, np.linspace(bpm - near, bpm + near, 41))


def _estimate_bpm(env: np.ndarray, fps: float) -> float:
    """Autocorrelation tempo estimate weighted toward 90..150 BPM."""
    if env.size < int(fps * 4):
        return 120.0
    # Analyze up to 60s from the middle of the track for stable tempo.
    max_frames = int(fps * 60.0)
    if env.size > max_frames:
        start = (env.size - max_frames) // 2
        seg = env[start:start + max_frames]
    else:
        seg = env
    seg = seg - float(np.mean(seg))
    n = 1 << int(math.ceil(math.log2(max(2, seg.size * 2))))
    fft = np.fft.rfft(seg, n=n)
    ac = np.fft.irfft(fft * np.conj(fft), n=n)[:seg.size]
    lag_min = max(1, int(round(fps * 60.0 / MAX_BPM)))
    lag_max = min(ac.size - 1, int(round(fps * 60.0 / MIN_BPM)))
    if lag_max <= lag_min:
        return 120.0
    lags = np.arange(lag_min, lag_max + 1, dtype=np.float32)
    bpms = (fps * 60.0) / lags
    # Gentle log-normal prior centered around 120 BPM to avoid half/double-time errors.
    prior = np.exp(-0.5 * (np.log2(bpms / 120.0) / 0.55) ** 2)
    scored = ac[lag_min:lag_max + 1] * prior
    best_i = int(np.argmax(scored))
    best_lag = float(lags[best_i])
    return _clamp_bpm((fps * 60.0) / best_lag) or 120.0


def _pick_peaks(flux: np.ndarray, fps: float, *, min_gap_s: float = 0.14,
                thresh_k: float = 1.15, max_peaks: int = 1200) -> List[float]:
    """Adaptive local-mean peak picker for musical onsets."""
    n = flux.size
    if n < 5:
        return []
    win = max(5, int(round(fps * 0.45)))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    local_mean = np.convolve(flux, kernel, mode="same")
    local_std = np.sqrt(np.maximum(0.0, np.convolve(flux * flux, kernel, mode="same") - local_mean * local_mean))
    global_floor = float(np.percentile(flux, 65)) * 0.5
    thresh = np.maximum(local_mean + thresh_k * local_std, global_floor)

    min_gap = max(1, int(round(min_gap_s * fps)))
    peaks: List[int] = []
    last = -min_gap
    for i in range(1, n - 1):
        val = flux[i]
        if val > thresh[i] and val >= flux[i - 1] and val > flux[i + 1]:
            if i - last >= min_gap:
                peaks.append(i)
                last = i
            elif peaks and val > flux[peaks[-1]]:
                peaks[-1] = i
                last = i
    if len(peaks) > max_peaks:
        # Keep the strongest musical peaks when a track is very long/dense.
        strongest = sorted(peaks, key=lambda idx: float(flux[idx]), reverse=True)[:max_peaks]
        peaks = sorted(strongest)
    return [round(i / fps + HEARD_S, 3) for i in peaks]


def build_from_pcm(track_id: int, samples: np.ndarray, *, sr: int = SR, bpm_hint: Optional[float] = None,
                   duration: Optional[float] = None, parts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build a full beatmap dictionary directly from mono float32 PCM samples.
    ``parts``: the instruments when the song was split already."""
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    dur = float(duration) if duration and duration > 0 else float(arr.size) / float(sr)
    if arr.size < N_FFT * 4:
        return bpm_fallback(track_id, bpm_hint, dur)

    fps = float(sr) / float(HOP)
    if parts is None:
        feat = _stft_hpss_features(arr, sr=sr)
        low, mid, high, rms = feat["low"], feat["mid"], feat["high"], feat["rms"]
    else:
        feat = _band_features(arr, {**WHOLE, "all": (0.0, sr)}, sr=sr)
        low, mid, high, rms = feat["low_f"], feat["mid_f"], feat["high_f"], feat["all_e"]
    combined = (low * 1.3 + mid * 1.0 + high * 0.8).astype(np.float32)

    bpm, offset = _steady_grid(combined, fps, _clamp_bpm(bpm_hint) or _estimate_bpm(combined, fps))
    bpm, offset = round(bpm, 3), round(offset, 3)

    step = 60.0 / bpm
    beats: List[float] = []
    t = offset
    while t <= dur and len(beats) < 2000:
        beats.append(round(t, 3))
        t += step

    # Energy sections (~8 bars each, or ~12s) normalized 0..1.
    sec_s = max(6.0, min(18.0, step * 32.0))
    sec_frames = max(1, int(round(sec_s * fps)))
    raw_e: List[Tuple[float, float]] = []
    for f0 in range(0, rms.size, sec_frames):
        chunk = rms[f0:f0 + sec_frames]
        if chunk.size > 0:
            raw_e.append((round(f0 / fps, 3), float(np.mean(chunk))))
    peak_e = max((e for _, e in raw_e), default=1.0) or 1.0
    sections = [{"t": st, "e": round(min(1.0, e / peak_e), 3)} for st, e in raw_e]

    return {
        "version": VERSION,
        "track_id": int(track_id),
        "bpm": bpm,
        "offset": offset,
        "duration": round(dur, 3),
        "beats": beats,
        "sections": sections,
        "onsets": {
            "low": _pick_peaks(low, fps, min_gap_s=0.16, thresh_k=1.10),
            "mid": _pick_peaks(mid, fps, min_gap_s=0.15, thresh_k=1.15),
            "high": _pick_peaks(high, fps, min_gap_s=0.12, thresh_k=1.20),
        },
        "parts": parts if parts is not None else _parts_by_ear(feat, fps),
        "separation": "hpss" if parts is None else "demucs",
        "source": "analysis",
    }


def _parts_by_ear(feat: Dict[str, np.ndarray], fps: float) -> Dict[str, Any]:
    """the instruments told apart by how they sound in the whole song"""
    parts = {
        "drums": {
            "kick": _pick_part_events(feat["kick_f"], feat["kick_r"], fps, min_gap_s=0.14, thresh_k=1.30),
            "snare": _pick_part_events(feat["snare_f"], feat["snare_r"], fps, min_gap_s=0.16, thresh_k=1.35),
            "hat": _pick_part_events(feat["hat_f"], feat["hat_r"], fps, min_gap_s=0.11, thresh_k=1.25),
        },
        "bass": _pick_part_events(
            feat["bass_f"], feat["bass_r"], fps, floor=TUNE_FLOOR, energy=feat["bass_e"], centroid=feat["bass_c"],
            min_gap_s=0.16, thresh_k=1.20, with_pitch=True,
        ),
        "vocals": _pick_part_events(
            feat["vocals_f"], feat["vocals_r"], fps, floor=TUNE_FLOOR, energy=feat["vocals_e"], centroid=feat["vocals_c"],
            min_gap_s=0.16, thresh_k=1.20, with_pitch=True,
        ),
        "lead": _pick_part_events(
            feat["lead_f"], feat["lead_r"], fps, floor=TUNE_FLOOR, energy=feat["lead_e"], centroid=feat["lead_c"],
            min_gap_s=0.14, thresh_k=1.20, with_pitch=True,
        ),
    }
    _one_drum(parts["drums"]["kick"], parts["drums"]["snare"])
    return parts


def parts_from_stems(stems: Dict[str, np.ndarray], sr: int = SR) -> Dict[str, Any]:
    """the instruments of a song that is split already, each from its own
    sound: nothing of the others is in there to be told apart"""
    fps = float(sr) / float(HOP)
    sound = {name: np.asarray(stems[name], dtype=np.float32).reshape(-1) for name in STEMS}
    heard = _heard({name: _loudness(y, sr) for name, y in sound.items()})

    drums = _band_features(sound["drums"], {"kick": (30.0, 150.0), "snare_lo": (160.0, 650.0),
                                            "snare_hi": (1600.0, 6000.0), "hat": (5000.0, min(11000.0, sr * 0.5))}, sr)
    for k in ("f", "r"):
        drums[f"snare_{k}"] = np.sqrt(drums[f"snare_lo_{k}"] * drums[f"snare_hi_{k}"])
    drums["snare_e"] = 0.5 * (drums["snare_lo_e"] + drums["snare_hi_e"])

    def there(stem: str, events: List[List[float]]) -> List[List[float]]:
        return [e for e in events if heard[stem][int(e[0] * 10):int(e[0] * 10) + 3].any()]

    def hits(name: str, gap: float, k: float, quiet: float) -> List[List[float]]:
        return there("drums", _pick_part_events(drums[f"{name}_f"], drums[f"{name}_r"], fps, energy=drums[f"{name}_e"],
                                                min_gap_s=gap, thresh_k=k, energy_floor_ratio=quiet))

    def notes(stem: str, lo: float, hi: float, gap: float, quiet: float) -> List[List[float]]:
        one = _band_features(sound[stem], {"x": (lo, hi)}, sr)
        return there(stem, _pick_part_events(
            one["x_f"], one["x_r"], fps, floor=TUNE_FLOOR, energy=one["x_e"], centroid=one["x_c"],
            min_gap_s=gap, thresh_k=1.15, with_pitch=True, energy_floor_ratio=quiet))

    parts = {
        "drums": {"kick": hits("kick", 0.13, 1.22, 0.16), "snare": hits("snare", 0.15, 1.22, 0.16),
                  "hat": hits("hat", 0.10, 1.18, 0.14)},
        "bass": notes("bass", 35.0, 320.0, 0.15, 0.16),
        "vocals": notes("vocals", 150.0, 2400.0, 0.15, 0.18),
        "lead": notes("other", 250.0, 5200.0, 0.13, 0.16),
    }
    _one_drum(parts["drums"]["kick"], parts["drums"]["snare"])
    return parts


def _heard(loud: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """per tenth of a second, whether a stem is really playing. a song without
    a singer has a voice stem too: what the splitting left over, far down.
    next to itself that's full of notes, next to the others it's nothing"""
    size = max(1, *(x.size for x in loud.values()))
    rows = {name: np.pad(x, (0, size - x.size)) for name, x in loud.items()}
    around = np.pad(np.max(list(rows.values()), axis=0), 10)        # a second either way
    loudest = np.lib.stride_tricks.sliding_window_view(around, 21).max(axis=1)
    least = np.maximum(UNHEARD * loudest, SILENT * float(np.percentile(loudest, 95)))
    return {name: x > least for name, x in rows.items()}


def _loudness(y: np.ndarray, sr: int) -> np.ndarray:
    """rms per tenth of a second"""
    step = sr // 10
    if y.size < step:
        return np.zeros(1, dtype=np.float32)
    rows = y[:y.size // step * step].reshape(-1, step)
    return np.sqrt(np.mean(rows * rows, axis=1))


def build_from_stems(track_id: int, mix_pcm: np.ndarray, stem_pcm: Dict[str, np.ndarray], *, sr: int = SR,
                     bpm_hint: Optional[float] = None, duration: Optional[float] = None) -> Dict[str, Any]:
    """Build a beatmap whose parts come from isolated drums/bass/vocals/other PCM.
    the grid and the sections are the whole song's, the same ones the quick
    map has: what was learned there stays true."""
    return build_from_pcm(track_id, mix_pcm, sr=sr, bpm_hint=bpm_hint, duration=duration,
                          parts=parts_from_stems(stem_pcm, sr))


def for_file(track_id: int, path: str, *, bpm_hint: Optional[float] = None,
             duration: Optional[float] = None) -> Dict[str, Any]:
    """Return a cached or freshly analyzed beatmap for a local audio file.

    the first time it takes a few seconds. a song sample studio has split
    already gets its parts from there, any other one is split later in the
    background (core/player/song_parts.py) and has them the next time."""
    try:
        st = os.stat(path)
    except OSError:
        return bpm_fallback(track_id, bpm_hint, float(duration or 0.0))

    key = _cache_key(path, st.st_size, st.st_mtime_ns, bpm_hint)
    cache_file = root() / f"{key}.json"
    kept = _kept(cache_file, track_id)
    if kept is not None:
        return _split(kept, cache_file, track_id, path)
    plain = bpm_fallback(track_id, bpm_hint, float(duration or 0.0))
    with _locks_guard:
        lock = _build_locks.get(key)
        if lock is None:
            lock = _build_locks[key] = threading.Lock()
    with lock:
        kept = _kept(cache_file, track_id)
        if kept is not None:
            return kept
        if time.monotonic() - _failed.get(key, -FAILED_FOR_S) < FAILED_FOR_S:
            return plain
        try:
            from core.analysis import features
            with _room:
                pcm = features._decode(path, sr=SR, length=float(MAX_ANALYZE_S), timeout=60, runner=features._plain)
                result = build_from_pcm(track_id, pcm, sr=SR, bpm_hint=bpm_hint, duration=duration,
                                        parts=_parts_sample_studio_has(track_id, path))
        except Exception:  # noqa: BLE001 - never block rhythm gameplay on decode errors
            logger.warning("couldn't read the beats of %s, it gets an even grid", path, exc_info=True)
            if len(_failed) > 500:
                _failed.clear()
            _failed[key] = time.monotonic()
            return plain
        _keep(cache_file, result)
    return _split(result, cache_file, track_id, path)


def _split(beatmap: Dict[str, Any], cache_file: Path, track_id: int, path: str) -> Dict[str, Any]:
    """the map as it is, and the better one on its way when there's one to be had"""
    if beatmap.get("separation") != "hpss":
        return beatmap
    parts = _parts_sample_studio_has(track_id, path)        # split there since
    if parts is not None:
        return with_parts(cache_file, track_id, parts) or beatmap
    from core.player import song_parts
    song_parts.ask(cache_file, track_id, path, float(beatmap.get("duration") or 0.0))
    return beatmap


def with_parts(cache_file: Path, track_id: int, parts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the kept map with the parts of the split song. everything else in it
    stays, so nobody's beats move between two plays"""
    kept = _kept(cache_file, track_id)
    if kept is None:        # thrown out since
        return None
    kept = {**kept, "parts": parts, "separation": "demucs"}
    _keep(cache_file, kept)
    return kept


def _parts_sample_studio_has(track_id: int, path: str) -> Optional[Dict[str, Any]]:
    try:
        from core.sample import store
        cut_from = store.source_signature(path)
        found = store.get_stems(str(track_id), "demucs", source_sig=cut_from) if cut_from else None
        if not found or found.get("backend") == "stub":
            return None
        from core.player import song_parts
        return parts_from_stems({name: song_parts.read(found["stems"][name], SR, 1)[:, 0] for name in STEMS})
    except Exception:  # noqa: BLE001 - the parts told apart by ear are good too
        logger.debug("no use for sample studio's stems of %s", path, exc_info=True)
        return None


def _kept(cache_file: Path, track_id: int) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {**data, "track_id": int(track_id)} if isinstance(data, dict) and data.get("version") == VERSION else None


def _keep(cache_file: Path, result: Dict[str, Any]) -> None:
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, cache_file)
        kept = sorted(cache_file.parent.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in kept[KEEP:]:
            old.unlink(missing_ok=True)
    except OSError:
        logger.debug("beatmap cache write failed for %s", cache_file, exc_info=True)
