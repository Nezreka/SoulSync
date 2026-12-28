"""one song's sound, measured: bpm, key, waveform, mix points and a sonic
fingerprint, from a single decode (numpy + librosa, both in the image).

the first version measured bpm on a 10 Hz loudness curve (it could only say
about 13 tempos), read key from a 700 Hz resample with no filter, and its
"sonic" vector was mostly the song's loudness shape. this one:

- bpm: an onset envelope at 172 frames a second over the middle minute,
  its autocorrelation weighted toward common tempos, the peak refined
  between frames, and an octave check (a 140 song isn't called 70)
- key: a constant-q chroma over three slices of the song (a fifth in, the
  middle, four fifths in), scored against two sets of key profiles. each
  answer carries a confidence
- the fingerprint: timbre (mfcc means and spreads), spectral contrast,
  brightness, noisiness, rhythm, energy and dynamics, and the harmony
  turned to the song's own key, so two songs in different keys can still
  sound alike. similarity scales every part across the library first
  (core/analysis/sonic.py), so no single measure drowns the rest

long files (a dj mix, a symphony) decode three excerpts and a coarse
envelope instead of the whole file, so memory stays small.
"""

from __future__ import annotations

import math
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from core import acceleration

FEATURE_VERSION = 3
# the fingerprint vector's length at this version, by construction in
# fingerprint() below: 3x20 MFCC stats (mean, std, delta mean) + 2x7
# spectral-contrast stats + 16 mel-band shares + 10 spectral scalars
# + 24 rhythm bins + 8 summary scalars + 12 tonal values = 144.
# consumers stack these vectors (core/analysis/sonic.py builds one
# matrix out of every stored blob), so the length is part of the
# version's contract: a vector of any other length is not a version-3
# fingerprint, wherever it was computed.
FEATURE_DIM = 144
# where the measures a person can hear sit in the fingerprint (fingerprint()
# below lists them in this order): what a sound mix is named after. onsets a
# second (124) isn't one: the detector is scale free, a steady hum "had" 14
FEEL = {"bright": 90, "noisy": 93, "bass": 98, "drums": 99, "loud": 127, "range": 129, "minor": 130}
SR = 22050
HOP = 128                 # onset envelope: 172 frames a second
WAVEFORM_BUCKETS = 200
LONG_S = 15 * 60          # past this, excerpts instead of the whole file
EXCERPT_S = 30.0
ENVELOPE_SR = 1000

_NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
# Krumhansl-Kessler and Temperley-Kostka-Payne profiles, C major / C minor
_KK_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_KK_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
_TKP_MAJ = np.array([0.748, 0.060, 0.488, 0.082, 0.670, 0.460, 0.096, 0.715, 0.104, 0.366, 0.057, 0.400])
_TKP_MIN = np.array([0.712, 0.084, 0.474, 0.618, 0.049, 0.460, 0.105, 0.747, 0.404, 0.067, 0.133, 0.330])

CAMELOT = {
    "B": "1B", "F#": "2B", "C#": "3B", "G#": "4B", "D#": "5B", "A#": "6B",
    "F": "7B", "C": "8B", "G": "9B", "D": "10B", "A": "11B", "E": "12B",
    "G#m": "1A", "D#m": "2A", "A#m": "3A", "Fm": "4A", "Cm": "5A", "Gm": "6A",
    "Dm": "7A", "Am": "8A", "Em": "9A", "Bm": "10A", "F#m": "11A", "C#m": "12A",
}
_FLATS = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#", "Cb": "B", "Fb": "E",
          "E#": "F", "B#": "C"}
_FROM_CAMELOT = {v: k for k, v in CAMELOT.items()}
_KEY_RE = re.compile(r"^([A-Ga-g])\s*([#♯b♭]?)\s*(.*)$")
# open key notation (traktor): 1d = C major ... 1m = A minor
_OPEN_KEY = {f"{(i + 1)}d": k for i, k in enumerate(
    ["C", "G", "D", "A", "E", "B", "F#", "C#", "G#", "D#", "A#", "F"])}
_OPEN_KEY.update({f"{(i + 1)}m": k for i, k in enumerate(
    ["Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m", "Fm", "Cm", "Gm", "Dm"])})


def normalize_key(text: Any) -> Optional[str]:
    """a key tag in any common spelling -> 'C#m' / 'F' style, or None.
    'A minor', 'Am', 'a', 'Abm', 'Ab min', '8A', '1m' (open key), 'Fmaj'"""
    raw = str(text or "").strip()
    if not raw:
        return None
    low = raw.lower().replace(" ", "")
    if low.upper() in _FROM_CAMELOT:
        return _FROM_CAMELOT[low.upper()]
    if low in _OPEN_KEY:
        return _OPEN_KEY[low]
    m = _KEY_RE.match(raw)
    if not m:
        return None
    letter, acc, rest = m.group(1), m.group(2), m.group(3).strip().lower()
    note = letter.upper() + ("#" if acc in ("#", "♯") else "b" if acc in ("b", "♭") else "")
    note = _FLATS.get(note, note)
    if note not in _NOTES:
        return None
    if rest in ("m", "min", "minor", "-") or rest.startswith("min"):
        minor = True
    elif rest in ("", "maj", "major") or rest.startswith("maj"):
        # a lone lowercase letter is the old minor shorthand ("a" = A minor)
        minor = rest == "" and letter.islower() and not acc
    else:
        return None
    return note + ("m" if minor else "")


# ── decoding ────────────────────────────────────────────────────────────────

def _ffmpeg() -> str:
    try:
        from core.player.transcode import ffmpeg_path
        return ffmpeg_path() or "ffmpeg"
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def _decode(path: str, *, sr: int = SR, start: float = 0.0, length: Optional[float] = None,
            runner=None, timeout: float = 600) -> np.ndarray:
    if str(path).lower().endswith(".wav"):
        y = _read_wav(path, sr, start, length)
        if y is not None:
            return y
    cmd = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(sr),
            "-f", "s16le", "pipe:1"]
    run = runner or _governed
    res = run(cmd, timeout)
    out = res.stdout or b""
    if res.returncode != 0 and not out:
        raise RuntimeError((res.stderr or b"").decode("utf-8", "replace")[-300:] or "ffmpeg failed")
    pcm = np.frombuffer(out, dtype="<i2", count=len(out) // 2)
    return np.multiply(pcm, 1.0 / 32768.0, dtype=np.float32)


def _read_wav(path: str, sr: int, start: float, length: Optional[float]) -> Optional[np.ndarray]:
    """a plain wav needs no ffmpeg"""
    try:
        import soundfile as sf
        from core.sample.analyze import read_mono_frames
        with sf.SoundFile(path) as audio:
            native = audio.samplerate
            first = min(len(audio), int(start * native))
            if first:
                audio.seek(first)
            frames = len(audio) - first
            if length is not None:
                frames = min(frames, int(length * native))
            y = read_mono_frames(audio, frames)
    except Exception:  # noqa: BLE001 - not one soundfile reads: ffmpeg's turn
        return None
    if native != sr:
        import librosa
        y = librosa.resample(y, orig_sr=native, target_sr=sr)
    return y.astype(np.float32, copy=False)


def _governed(cmd: Sequence[str], timeout: float):
    from core.background_work import HEAVY
    from core.background_work.proc import run
    try:
        from core.video.markers.audio import low_priority
        cmd = low_priority() + list(cmd)
    except Exception:  # noqa: BLE001, S110 - no nice here: run as is
        pass
    return run(cmd, job="music-analysis", cost=HEAVY, capture_output=True, timeout=timeout)


def _plain(cmd: Sequence[str], timeout: float):
    return subprocess.run(list(cmd), capture_output=True, timeout=timeout, check=False)  # noqa: S603


# ── the envelope: waveform, silences, mix points ───────────────────────────

def envelope(y: np.ndarray, sr: int, buckets: int = WAVEFORM_BUCKETS) -> Dict[str, Any]:
    n = int(y.size)
    if n == 0:
        return {"duration_s": 0.0, "peak_db": -96.0, "leading_silence_s": 0.0,
                "trailing_silence_s": 0.0, "mix_in_s": 0.0, "mix_out_s": 0.0,
                "waveform": [0] * buckets}
    frame = max(1, sr // 10)  # 100 ms
    usable = n // frame * frame
    frames = y[:usable].reshape(-1, frame) if usable else y.reshape(1, -1)
    # Square a few seconds of complete frames at a time. A 15-minute
    # decode would otherwise need another 151 MiB just for float64 squares.
    rms = np.empty(len(frames), dtype=np.float64)
    batch = 256
    for start in range(0, len(frames), batch):
        block = frames[start:start + batch]
        rms[start:start + len(block)] = np.sqrt(np.mean(np.square(block, dtype=np.float64), axis=1))
    # Include the trailing partial frame in the peak, as before.
    peak = max(abs(float(y.min())), abs(float(y.max()))) or 1e-6
    silence, mix_thr = 0.008, max(0.03, peak * 0.14)
    loud = np.nonzero(rms >= silence)[0]
    lead = int(loud[0]) if loud.size else len(rms)
    trail = int(len(rms) - 1 - loud[-1]) if loud.size else 0
    hot = np.nonzero(rms[lead:lead + 150] >= mix_thr)[0]
    mix_in = lead + int(hot[0]) if hot.size else lead
    end = len(rms) - trail
    tail = rms[max(0, end - 180):end]
    hot_t = np.nonzero(tail >= mix_thr)[0]
    mix_out = (max(0, end - 180) + int(hot_t[-1]) + 1) if hot_t.size else end
    top = float(np.max(rms)) or 1e-6
    edges = np.linspace(0, len(rms), buckets + 1).astype(int)
    wave = [int(round(min(255.0, float(np.max(rms[a:max(a + 1, b)])) / top * 255))) if a < len(rms) else 0
            for a, b in zip(edges[:-1], edges[1:], strict=True)]
    dur = n / float(sr)
    return {"duration_s": round(dur, 3), "peak_db": round(20 * math.log10(max(peak, 1e-6)), 2),
            "leading_silence_s": round(lead * 0.1, 2), "trailing_silence_s": round(trail * 0.1, 2),
            "mix_in_s": round(mix_in * 0.1, 2), "mix_out_s": round(min(dur, mix_out * 0.1), 2),
            "waveform": wave}


# ── tempo ───────────────────────────────────────────────────────────────────

def tempo(y: np.ndarray, sr: int) -> Tuple[Optional[float], float]:
    """(bpm, confidence 0..1) from the middle minute"""
    import librosa
    if y.size < sr * 8:
        return None, 0.0
    mid = y.size // 2
    seg = y[max(0, mid - sr * 30): mid + sr * 30]
    env = librosa.onset.onset_strength(y=seg, sr=sr, hop_length=HOP, n_fft=1024, aggregate=np.median)
    if env.size < 64 or float(np.std(env)) < 1e-6:
        return None, 0.0
    fps = sr / HOP
    env = env - env.mean()
    ac = librosa.autocorrelate(env, max_size=int(fps * 60 / 40) + 2)
    if ac[0] <= 0:
        return None, 0.0
    ac = ac / ac[0]
    rank = getattr(acceleration.native, "tempo_lag", None)
    lag = rank(ac.tolist(), fps) if rank is not None else None
    if lag is None:
        lags = np.arange(ac.size, dtype=np.float64)
        with np.errstate(divide="ignore"):
            bpms = 60.0 * fps / lags
        ok = (bpms >= 50) & (bpms <= 220)
        # a gentle prior: most music sits near 120, a little either way
        prior = np.exp(-0.5 * (np.log2(np.where(ok, bpms, 120.0) / 120.0) / 1.0) ** 2)
        score = np.where(ok, ac * prior, -np.inf)
        lag = int(np.argmax(score))
        if not np.isfinite(score[lag]) or ac[lag] <= 0:
            return None, 0.0
    # refine between frames (parabola through the peak)
    if 1 <= lag < ac.size - 1:
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        denom = a - 2 * b + c
        shift = 0.5 * (a - c) / denom if denom else 0.0
        exact = lag + max(-0.5, min(0.5, shift))
    else:
        exact = float(lag)
    bpm = 60.0 * fps / exact
    # octave check: a beat that is as strong at double speed is the real one
    half_lag = int(round(exact / 2))
    if bpm < 90 and 2 <= half_lag < ac.size and ac[half_lag] > 0.8 * ac[lag]:
        bpm *= 2
    conf = float(max(0.0, min(1.0, ac[lag])))
    return round(float(bpm), 1), round(conf, 3)


# ── key ─────────────────────────────────────────────────────────────────────

def chroma_of(slices: List[np.ndarray], sr: int) -> np.ndarray:
    import librosa
    parts = []
    for s in slices:
        if s.size < sr * 2:
            continue
        c = librosa.feature.chroma_cqt(y=s, sr=sr, hop_length=2048, bins_per_octave=36, n_octaves=6)
        parts.append(c)
    if not parts:
        return np.full(12, 1 / 12.0)
    c = np.concatenate(parts, axis=1)
    # frames that carry harmony count; quiet ones don't
    w = c.sum(axis=0)
    prof = (c * w).sum(axis=1)
    total = prof.sum()
    return prof / total if total > 0 else np.full(12, 1 / 12.0)


def key_of(chroma: np.ndarray) -> Tuple[str, float]:
    """(key like 'F#m', confidence 0..1)"""
    if isinstance(chroma, np.ndarray) and chroma.dtype in (np.float32, np.float64):
        result = acceleration.key_scores(chroma, (_KK_MAJ, _KK_MIN, _TKP_MAJ, _TKP_MIN))
        if result is not None:
            index, confidence = result
            return _NOTES[index // 2] + ("m" if index % 2 else ""), confidence
    scores = []
    for root in range(12):
        rot = np.roll(chroma, -root)
        for minor, profs in ((False, (_KK_MAJ, _TKP_MAJ)), (True, (_KK_MIN, _TKP_MIN))):
            s = sum(float(np.corrcoef(rot, p)[0, 1]) for p in profs) / 2
            scores.append((s, _NOTES[root] + ("m" if minor else "")))
    scores.sort(reverse=True)
    best, second = scores[0][0], scores[1][0]
    conf = max(0.0, min(1.0, (best - second) * 5 + max(0.0, best) * 0.5))
    return scores[0][1], round(conf, 3)


# ── the fingerprint ─────────────────────────────────────────────────────────

_RHYTHM_BPMS = np.geomspace(40, 240, 24)

FEATURE_NAMES: List[str] = (
    [f"mfcc{i}_mean" for i in range(20)] + [f"mfcc{i}_std" for i in range(20)]
    + [f"mfcc{i}_delta" for i in range(20)]
    + [f"contrast{i}_mean" for i in range(7)] + [f"contrast{i}_std" for i in range(7)]
    + [f"band{i}" for i in range(16)]
    + ["centroid_mean", "centroid_std", "rolloff", "flatness_mean", "flatness_std",
       "bandwidth", "zcr_mean", "zcr_std", "sub_bass", "percussive"]
    + [f"rhythm{i}" for i in range(len(_RHYTHM_BPMS))]
    + ["onset_rate", "pulse", "tempo", "rms_mean", "rms_std", "dynamic_range",
       "minor", "tonality"]
    + [f"tonal{i}" for i in range(12)]
)


def _rhythm_pattern(onset: np.ndarray, fps: float) -> np.ndarray:
    """how strongly the beat repeats at each of 24 tempos, 40 to 240 bpm: the
    shape of the groove (a backbeat, four on the floor, a shuffle), not just
    its speed"""
    if onset.size < 32:
        return np.zeros(len(_RHYTHM_BPMS))
    o = onset - onset.mean()
    ac = np.correlate(o, o, mode="full")[o.size - 1:]
    if ac[0] <= 0:
        return np.zeros(len(_RHYTHM_BPMS))
    ac = ac / ac[0]
    lags = 60.0 * fps / _RHYTHM_BPMS
    return np.interp(lags, np.arange(ac.size), ac, right=0.0)


def _hpss(S: np.ndarray, width: int) -> Tuple[np.ndarray, np.ndarray]:
    """what holds on (harmony) and what hits (drums): librosa.decompose.hpss,
    whose module loads all of scikit-learn for something else"""
    from librosa.util import softmask
    from scipy.ndimage import median_filter
    along = median_filter(S, size=(1, width), mode="reflect")
    across = median_filter(S, size=(width, 1), mode="reflect")
    return (S * softmask(along, across, power=2.0, split_zeros=True),
            S * softmask(across, along, power=2.0, split_zeros=True))


def fingerprint(slices: List[np.ndarray], sr: int, bpm: Optional[float], conf: float,
                chroma: np.ndarray, key: str) -> List[float]:
    import librosa
    y = np.concatenate([s for s in slices if s.size]) if slices else np.zeros(sr)
    if y.size < sr:
        y = np.pad(y, (0, sr - y.size))
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=512))
    power = S ** 2
    mel = librosa.feature.melspectrogram(S=power, sr=sr, n_mels=64)
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    sub = power[freqs < 80].sum() / max(power.sum(), 1e-9)
    del power  # drop the power spectrum before contrast and bandwidth allocate
    mel_db = librosa.power_to_db(mel)
    mfcc = librosa.feature.mfcc(S=mel_db, n_mfcc=20)
    delta = librosa.feature.delta(mfcc)
    contrast = librosa.feature.spectral_contrast(S=S, sr=sr)
    centroid_hz = librosa.feature.spectral_centroid(S=S, sr=sr)
    centroid = centroid_hz[0] / (sr / 2)
    rolloff = librosa.feature.spectral_rolloff(S=S, sr=sr)[0] / (sr / 2)
    flat = librosa.feature.spectral_flatness(S=S)[0]
    bw = librosa.feature.spectral_bandwidth(S=S, sr=sr, centroid=centroid_hz)[0] / (sr / 2)
    zcr = librosa.feature.zero_crossing_rate(y, hop_length=512)[0]
    rms = librosa.feature.rms(S=S)[0]
    del S
    # the spectrum's shape: 16 mel bands' share of the energy
    bands = np.array_split(mel, 16, axis=0)
    band_e = np.array([b.sum() for b in bands])
    band_share = np.log10(band_e / max(band_e.sum(), 1e-9) + 1e-6)
    # drums against everything else
    harm, perc = _hpss(mel, 17)  # on 64 bands: 16x cheaper
    perc_energy = (perc ** 2).sum()
    perc_share = float(perc_energy / max((harm ** 2).sum() + perc_energy, 1e-9))
    onset = librosa.onset.onset_strength(S=mel_db, sr=sr)
    fps = sr / 512.0
    rhythm = _rhythm_pattern(onset, fps)
    onsets = librosa.onset.onset_detect(onset_envelope=onset, sr=sr, hop_length=512)
    secs = y.size / float(sr)
    rms_db = 20 * np.log10(np.maximum(rms, 1e-5))
    root = _NOTES.index(key.rstrip("m")) if key.rstrip("m") in _NOTES else 0
    tonal = np.roll(chroma, -root)
    p = np.clip(chroma, 1e-9, None)
    tonality = 1.0 - float(-(p * np.log(p)).sum() / math.log(12))  # 0 noise .. 1 one note
    vec = (list(mfcc.mean(axis=1)) + list(mfcc.std(axis=1)) + list(np.abs(delta).mean(axis=1))
           + list(contrast.mean(axis=1)) + list(contrast.std(axis=1)) + list(band_share)
           + [float(centroid.mean()), float(centroid.std()), float(rolloff.mean()), float(flat.mean()),
              float(flat.std()), float(bw.mean()), float(zcr.mean()), float(zcr.std()), float(sub),
              perc_share]
           + list(rhythm)
           + [len(onsets) / max(secs, 1.0), conf, float(bpm or 0.0) / 200.0, float(rms.mean()),
              float(rms.std()), float(np.percentile(rms_db, 95) - np.percentile(rms_db, 10)) / 60.0,
              1.0 if key.endswith("m") else 0.0, tonality]
           + list(tonal))
    return [round(float(v), 5) for v in vec]


# ── one file ────────────────────────────────────────────────────────────────

def analyze(path: str, *, duration: Optional[float] = None, runner=None) -> Dict[str, Any]:
    """everything one decode can say about a song"""
    run = runner or _governed
    y = _decode(path, length=LONG_S, runner=run)
    if y.size == 0:
        raise RuntimeError("no audio")
    long_file = y.size >= SR * (LONG_S - 1)
    if long_file:
        # a long file: the envelope from a coarse full decode, the rest from excerpts
        del y  # the initial 15 minutes are no longer needed
        env = envelope(_decode(path, sr=ENVELOPE_SR, runner=run, timeout=1800), ENVELOPE_SR)
        total = env["duration_s"] or duration or LONG_S
        slices = [_decode(path, start=total * f, length=EXCERPT_S, runner=run) for f in (0.2, 0.5, 0.8)]
        body = slices[1]
    else:
        env = envelope(y, SR)
        total = y.size / float(SR)
        if total > EXCERPT_S * 3:
            slices = [y[int(SR * (total * f - EXCERPT_S / 2)): int(SR * (total * f + EXCERPT_S / 2))]
                      for f in (0.2, 0.5, 0.8)]
        else:
            slices = [y]
        body = y
    bpm, bpm_conf = tempo(body, SR)
    chroma = chroma_of(slices, SR)
    key, key_conf = key_of(chroma)
    vec = fingerprint(slices, SR, bpm, bpm_conf, chroma, key)
    return {**env, "bpm": bpm, "bpm_confidence": bpm_conf, "key": key, "key_confidence": key_conf,
            "camelot": CAMELOT.get(key), "features": vec, "feature_version": FEATURE_VERSION,
            "long_file": long_file}
