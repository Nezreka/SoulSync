"""Cached rhythm beatmap and 3-band onset extraction for music games (TimeSync).

Computes once per audio file using ffmpeg + numpy (no extra dependencies) and
caches a compact JSON file under ``<song_cache_root>/../beatmaps/``.

Payload schema::

    {
        "version": 1,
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
        "source": "analysis" | "bpm"
    }
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from utils.logging_config import get_logger

logger = get_logger("player.beatmap")

VERSION = 1
SR = 22050
N_FFT = 1024
HOP = 256  # ~86.13 Hz frame rate (~11.6 ms resolution)
MAX_ANALYZE_S = 10 * 60  # cap full decode at 10 minutes
MIN_BPM = 60.0
MAX_BPM = 200.0
SECTION_SECONDS = 12.0

_root_override: Optional[Path] = None
_build_locks: Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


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
        "source": "bpm",
    }


def _stft_band_flux(samples: np.ndarray, sr: int = SR) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute half-wave rectified spectral flux in low/mid/high bands plus RMS energy."""
    n = samples.shape[0]
    if n < N_FFT:
        empty = np.zeros(1, dtype=np.float32)
        return empty, empty, empty, empty
    frames = 1 + (n - N_FFT) // HOP
    stride = samples.strides[0]
    windowed = np.lib.stride_tricks.as_strided(
        samples, shape=(frames, N_FFT), strides=(stride * HOP, stride)
    )
    hann = np.hanning(N_FFT).astype(np.float32)
    spec = np.abs(np.fft.rfft(windowed * hann, axis=1)).astype(np.float32)
    rms = np.sqrt(np.mean(windowed * windowed, axis=1) + 1e-12).astype(np.float32)

    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / sr)
    low_m = (freqs >= 20.0) & (freqs < 200.0)
    mid_m = (freqs >= 200.0) & (freqs < 2500.0)
    high_m = (freqs >= 2500.0) & (freqs <= 8000.0)

    def _flux(mask: np.ndarray) -> np.ndarray:
        band = np.log1p(spec[:, mask] * 10.0)
        diff = np.diff(band, axis=0, prepend=band[:1])
        return np.maximum(diff, 0.0).mean(axis=1).astype(np.float32)

    return _flux(low_m), _flux(mid_m), _flux(high_m), rms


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


def _estimate_offset(env: np.ndarray, fps: float, bpm: float) -> float:
    """Find the phase offset (0..beat) that maximizes beat-aligned onset energy."""
    beat_frames = (60.0 / bpm) * fps
    if beat_frames < 2.0 or env.size < int(beat_frames * 4):
        return 0.0
    steps = max(16, int(round(beat_frames)))
    best_phase = 0.0
    best_score = -1.0
    n = env.size
    for s in range(steps):
        phase = (s / steps) * beat_frames
        idx = np.arange(phase, n, beat_frames, dtype=np.float32)
        ii = np.clip(np.round(idx).astype(np.int32), 0, n - 1)
        score = float(np.mean(env[ii]))
        if score > best_score:
            best_score = score
            best_phase = phase
    return round(best_phase / fps, 3)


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
    return [round(i / fps, 3) for i in peaks]


def build_from_pcm(track_id: int, samples: np.ndarray, *, sr: int = SR,
                   bpm_hint: Optional[float] = None, duration: Optional[float] = None) -> Dict[str, Any]:
    """Build a full beatmap dictionary directly from mono float32 PCM samples."""
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    dur = float(duration) if duration and duration > 0 else float(arr.size) / float(sr)
    if arr.size < N_FFT * 4:
        return bpm_fallback(track_id, bpm_hint, dur)

    fps = float(sr) / float(HOP)
    low, mid, high, rms = _stft_band_flux(arr, sr=sr)
    combined = (low * 1.3 + mid * 1.0 + high * 0.8).astype(np.float32)

    bpm = _clamp_bpm(bpm_hint) or _estimate_bpm(combined, fps)
    offset = _estimate_offset(combined, fps, bpm)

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
    cache_dir = root()
    cache_file = cache_dir / f"{key}.json"
    if cache_file.is_file():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version") == VERSION:
                data["track_id"] = int(track_id)
                return data
        except (OSError, ValueError):
            pass

    with _locks_guard:
        lock = _build_locks.setdefault(key, threading.Lock())
    with lock:
        if cache_file.is_file():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("version") == VERSION:
                    data["track_id"] = int(track_id)
                    return data
            except (OSError, ValueError):
                pass
        try:
            from core.analysis.features import _decode
            pcm = _decode(path, sr=SR, start=0.0, length=float(MAX_ANALYZE_S), timeout=60)
            result = build_from_pcm(track_id, pcm, sr=SR, bpm_hint=bpm_hint, duration=duration)
        except Exception:  # noqa: BLE001 - never block rhythm gameplay on decode errors
            logger.debug("beatmap analysis failed for %s; falling back to BPM grid", path, exc_info=True)
            result = bpm_fallback(track_id, bpm_hint, float(duration or 0.0))

        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = cache_dir / f"{key}.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, cache_file)
        except OSError:
            logger.debug("beatmap cache write failed for %s", cache_file, exc_info=True)
        return result
