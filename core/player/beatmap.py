"""Cached rhythm beatmap, 3-band onsets, and HPSS part extraction for music games (TimeSync).

Computes once per audio file using ffmpeg + numpy (no extra dependencies) and
caches a compact JSON file under ``<song_cache_root>/../beatmaps/``, the last
``KEEP`` of them. a song that couldn't be read gets a plain grid, and that one
isn't kept: the drive may have been asleep.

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
KEEP = 2000                 # about 50 KB each
FAILED_FOR_S = 600.0        # a file that couldn't be read isn't tried on every ask
AT_ONCE = 2                 # a party asks for its next song all together
BLOCK = 2048                # frames looked at in one go: a whole song took a gigabyte
SR = 22050
N_FFT = 1024
HOP = 256  # ~86.13 Hz frame rate (~11.6 ms resolution)
HPSS_KT = 17  # ~200 ms time-axis median filter isolates sustained harmonic notes
HPSS_KF = 17  # ~365 Hz freq-axis median filter isolates vertical percussive attacks
MAX_ANALYZE_S = 10 * 60  # cap full decode at 10 minutes
MIN_BPM = 60.0
MAX_BPM = 200.0
SECTION_SECONDS = 12.0
# a hit shows in a frame before the frame's middle gets there: the window's far
# edge has it first. measured on clicks; without it every note came this early
HEARD_S = 0.033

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
    raw = f"v{VERSION}|{path}|{size}|{mtime_ns}|{hint}".encode("utf-8", errors="replace")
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
        "source": "bpm",
    }


def _stft_band_flux(samples: np.ndarray, sr: int = SR) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute half-wave rectified spectral flux in low/mid/high bands plus RMS energy."""
    n = samples.shape[0]
    if n < N_FFT:
        empty = np.zeros(1, dtype=np.float32)
        return empty, empty, empty, empty
    frames = 1 + (n - N_FFT) // HOP
    windowed = np.lib.stride_tricks.sliding_window_view(samples, N_FFT)[::HOP][:frames]
    hann = np.hanning(N_FFT).astype(np.float32)
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / sr)
    bands = [np.flatnonzero((freqs >= lo) & (freqs < hi))
             for lo, hi in ((20.0, 200.0), (200.0, 2500.0), (2500.0, 8000.01))]
    flux = [np.empty(frames, dtype=np.float32) for _ in bands]
    rms = np.empty(frames, dtype=np.float32)
    last: List[Optional[np.ndarray]] = [None] * len(bands)
    for at in range(0, frames, BLOCK):
        part = windowed[at:at + BLOCK]
        spec = np.abs(np.fft.rfft(part * hann, axis=1))
        rms[at:at + BLOCK] = np.sqrt(np.mean(part * part, axis=1) + 1e-12)
        for i, mask in enumerate(bands):
            band = np.log1p(spec[:, mask] * 10.0)
            before = last[i] if last[i] is not None else band[:1]
            flux[i][at:at + BLOCK] = np.maximum(np.diff(band, axis=0, prepend=before), 0.0).mean(axis=1)
            last[i] = band[-1:]
    return flux[0], flux[1], flux[2], rms


def _median_axis0(arr: np.ndarray, k: int) -> np.ndarray:
    """Fast exact odd-kernel 1D median along time axis using np.partition."""
    pad = k // 2
    padded = np.pad(arr, ((pad, pad), (0, 0)), mode="edge")
    view = np.lib.stride_tricks.sliding_window_view(padded, k, axis=0)
    return np.partition(view, pad, axis=-1)[..., pad]


def _median_axis1(arr: np.ndarray, k: int) -> np.ndarray:
    """Fast exact odd-kernel 1D median along frequency axis using np.partition."""
    pad = k // 2
    padded = np.pad(arr, ((0, 0), (pad, pad)), mode="edge")
    view = np.lib.stride_tricks.sliding_window_view(padded, k, axis=1)
    return np.partition(view, pad, axis=-1)[..., pad]


def _stft_hpss_features(samples: np.ndarray, sr: int = SR) -> Dict[str, np.ndarray]:
    """Compute chunked 3-band fluxes, RMS, and HPSS separated drum & melodic features.

    Uses Fitzgerald (2010) median-filter Harmonic-Percussive Source Separation with
    Wiener soft masking inside ``BLOCK``-sized chunks (+ ``HPSS_KT // 2`` halo frames)
    so peak RAM stays tiny even on 10-minute songs while remaining bit-identical
    across chunk boundaries.
    """
    n = samples.shape[0]
    keys = (
        "low", "mid", "high", "rms",
        "kick_f", "snare_f", "hat_f",
        "bass_f", "bass_e", "bass_c",
        "vocals_f", "vocals_e", "vocals_c",
        "lead_f", "lead_e", "lead_c",
    )
    if n < N_FFT:
        return {k: np.zeros(1, dtype=np.float32) for k in keys}

    frames = 1 + (n - N_FFT) // HOP
    windowed = np.lib.stride_tricks.sliding_window_view(samples, N_FFT)[::HOP][:frames]
    hann = np.hanning(N_FFT).astype(np.float32)
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / sr)

    def _mask(lo: float, hi: float) -> np.ndarray:
        idx = np.flatnonzero((freqs >= lo) & (freqs < hi))
        return idx if idx.size > 0 else np.array([0], dtype=np.intp)

    v1_masks = [_mask(20.0, 200.0), _mask(200.0, 2500.0), _mask(2500.0, 8000.01)]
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
    h_pos = {name: np.linspace(0.0, 1.0, m.size, dtype=np.float32) for name, m in h_masks.items()}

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

        # 1) Legacy 3-band fluxes + RMS (exact match with _stft_band_flux).
        part = windowed[at:end]
        out["rms"][at:end] = np.sqrt(np.mean(part * part, axis=1) + 1e-12)
        for i, mask in enumerate(v1_masks):
            band = np.log1p(spec[:, mask] * 10.0)
            before = v1_last[i] if v1_last[i] is not None else band[:1]
            out[("low", "mid", "high")[i]][at:end] = np.maximum(np.diff(band, axis=0, prepend=before), 0.0).mean(axis=1)
            v1_last[i] = band[-1:]

        # 2) Vectorized HPSS soft-masking (harmonic = sustained tones, percussive = drum attacks).
        ht = _median_axis0(spec_halo, HPSS_KT)[chunk_off:chunk_off + chunk_len]
        pf = _median_axis1(spec, HPSS_KF)
        ht2 = ht * ht
        pf2 = pf * pf
        denom = ht2 + pf2 + 1e-12
        h_spec = spec * (ht2 / denom)
        p_spec = spec * (pf2 / denom)

        # 3) Percussive drum channels (kick, geometric-mean snare body*crack, hi-hat).
        p_flux_chunk: Dict[str, np.ndarray] = {}
        for name, mask in p_masks.items():
            band = np.log1p(p_spec[:, mask] * 10.0)
            before = p_last[name] if p_last[name] is not None else band[:1]
            p_flux_chunk[name] = np.maximum(np.diff(band, axis=0, prepend=before), 0.0).mean(axis=1)
            p_last[name] = band[-1:]
        out["kick_f"][at:end] = p_flux_chunk["kick"]
        out["snare_f"][at:end] = np.sqrt(p_flux_chunk["snare_lo"] * p_flux_chunk["snare_hi"])
        out["hat_f"][at:end] = p_flux_chunk["hat"]

        # 4) Harmonic melodic channels (flux, log energy for holds, normalized pitch centroid).
        for name, mask in h_masks.items():
            lin = h_spec[:, mask]
            band = np.log1p(lin * 10.0)
            before = h_last[name] if h_last[name] is not None else band[:1]
            out[f"{name}_f"][at:end] = np.maximum(np.diff(band, axis=0, prepend=before), 0.0).mean(axis=1)
            out[f"{name}_e"][at:end] = band.mean(axis=1)
            out[f"{name}_c"][at:end] = (lin @ h_pos[name]) / (lin.sum(axis=1) + 1e-9)
            h_last[name] = band[-1:]

    return out


def _pick_part_events(
    flux: np.ndarray,
    fps: float,
    *,
    energy: Optional[np.ndarray] = None,
    centroid: Optional[np.ndarray] = None,
    min_gap_s: float = 0.14,
    thresh_k: float = 1.25,
    max_peaks: int = 900,
    with_pitch: bool = False,
) -> List[List[float]]:
    """Adaptive peak picker returning ``[t, strength]`` or ``[t, strength, pitch, hold_s]``."""
    n = flux.size
    if n < 5:
        return []
    win = max(5, int(round(fps * 0.45)))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    local_mean = np.convolve(flux, kernel, mode="same")
    local_std = np.sqrt(np.maximum(0.0, np.convolve(flux * flux, kernel, mode="same") - local_mean * local_mean))
    global_floor = float(np.percentile(flux, 70)) * 0.55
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
        strongest = sorted(peaks, key=lambda idx: float(flux[idx]), reverse=True)[:max_peaks]
        peaks = sorted(strongest)

    p96 = max(1e-6, float(np.percentile(flux, 96)))
    e_floor = float(np.percentile(energy, 45)) if energy is not None else 0.0
    max_hold_f = int(fps * 2.4)
    min_hold_f = int(fps * 0.28)
    events: List[List[float]] = []
    for i in peaks:
        t_s = round(i / fps + HEARD_S, 3)
        strength = round(min(1.0, float(flux[i]) / p96), 2)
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


def build_from_pcm(track_id: int, samples: np.ndarray, *, sr: int = SR,
                   bpm_hint: Optional[float] = None, duration: Optional[float] = None) -> Dict[str, Any]:
    """Build a full beatmap dictionary directly from mono float32 PCM samples."""
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    dur = float(duration) if duration and duration > 0 else float(arr.size) / float(sr)
    if arr.size < N_FFT * 4:
        return bpm_fallback(track_id, bpm_hint, dur)

    fps = float(sr) / float(HOP)
    feat = _stft_hpss_features(arr, sr=sr)
    low, mid, high, rms = feat["low"], feat["mid"], feat["high"], feat["rms"]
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

    parts = {
        "drums": {
            "kick": _pick_part_events(feat["kick_f"], fps, min_gap_s=0.14, thresh_k=1.30),
            "snare": _pick_part_events(feat["snare_f"], fps, min_gap_s=0.16, thresh_k=1.35),
            "hat": _pick_part_events(feat["hat_f"], fps, min_gap_s=0.11, thresh_k=1.25),
        },
        "bass": _pick_part_events(
            feat["bass_f"], fps, energy=feat["bass_e"], centroid=feat["bass_c"],
            min_gap_s=0.16, thresh_k=1.20, with_pitch=True,
        ),
        "vocals": _pick_part_events(
            feat["vocals_f"], fps, energy=feat["vocals_e"], centroid=feat["vocals_c"],
            min_gap_s=0.16, thresh_k=1.20, with_pitch=True,
        ),
        "lead": _pick_part_events(
            feat["lead_f"], fps, energy=feat["lead_e"], centroid=feat["lead_c"],
            min_gap_s=0.14, thresh_k=1.20, with_pitch=True,
        ),
    }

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
        "parts": parts,
        "source": "analysis",
    }


def for_file(track_id: int, path: str, *, bpm_hint: Optional[float] = None,
             duration: Optional[float] = None) -> Dict[str, Any]:
    """Return a cached or freshly analyzed beatmap for a local audio file."""
    try:
        st = os.stat(path)
    except OSError:
        return bpm_fallback(track_id, bpm_hint, float(duration or 0.0))

    key = _cache_key(path, st.st_size, st.st_mtime_ns, bpm_hint)
    cache_file = root() / f"{key}.json"
    kept = _kept(cache_file, track_id)
    if kept is not None:
        return kept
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
                # somebody waits for it, so it isn't held back like the
                # background's own analysis
                pcm = features._decode(path, sr=SR, length=float(MAX_ANALYZE_S), timeout=60, runner=features._plain)
                result = build_from_pcm(track_id, pcm, sr=SR, bpm_hint=bpm_hint, duration=duration)
        except Exception:  # noqa: BLE001 - never block rhythm gameplay on decode errors
            logger.warning("couldn't read the beats of %s, it gets an even grid", path, exc_info=True)
            if len(_failed) > 500:
                _failed.clear()
            _failed[key] = time.monotonic()
            return plain
        _keep(cache_file, result)
        return result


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
