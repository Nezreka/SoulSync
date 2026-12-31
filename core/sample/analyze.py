"""Sample Studio — server-side audio analysis (Phase 1).

Decode + onset/chop detection + BPM + waveform peaks for the sampler page.
librosa/soundfile are imported LAZILY inside the functions below so importing
this module (and therefore web_server.py) never pays the numba/JIT import cost
or hard-fails when the optional DSP deps are missing — callers get a clean
ImportError only when they actually try to analyze.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
from typing import Any, Dict, List, Tuple

from core import acceleration
from utils.logging_config import get_logger

logger = get_logger("sample.analyze")

# Bump when the analysis algorithm changes; the worker skips tracks already
# analyzed at the current version.
# v3: adds the musical key.
# v4: the tempo between two steps of the beat tracker's grid (#3034).
ANALYZER_VERSION = 4

# measured on 131 songs with a bpm in their tags: where both estimators land
# on the same tempo it is the tag's on four of five, where they don't on one
# of four. a clear beat (the song analysis' own bar) counts by itself
_SAME_TEMPO = 0.04
SURE_TEMPO = 0.5

# Analysis runs at 22050 Hz (librosa's canonical rate): ~4x fewer samples
# through the STFT than 44.1k source audio, with no measurable BPM loss
# (99.4 vs 99.4 on the real 100-BPM spike fixture; <=1.6% on synthetic).
_ANALYSIS_SR = 22050

# Keep the existing FFmpeg mix and rate for these formats.
_LOSSY_EXTS = {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".wma"}

# Tuned on the Phase-1 spike fixture (12s @100 BPM, 40 ground-truth onsets):
# precision 0.951 / recall 0.975 vs 0.736 / 0.975 for librosa defaults.
# See ~/workspace/sampler-spike/SPIKE_REPORT.md.
# v2: windows rescaled to the analysis frame rate (hop 512 @22050 Hz =
# 23.2ms/frame vs 11.6ms @44100) to preserve the tuned ~time constants
# (pre_max ~60ms, pre_avg ~350ms, wait ~90ms).
_PEAK_PICK_KWARGS = dict(pre_max=3, post_max=3, pre_avg=15, post_avg=15, delta=0.25, wait=4)


def _load_librosa():
    try:
        import librosa  # noqa: F401
        import librosa as _lr

        return _lr
    except ImportError as exc:
        raise ImportError("librosa is required for sample analysis (pip install librosa)") from exc


def _load_soundfile():
    try:
        import soundfile as sf

        return sf
    except ImportError as exc:
        raise ImportError("soundfile is required for sample analysis (pip install soundfile)") from exc


def ffmpeg_bin() -> str:
    """ffmpeg on PATH, else the copy soulsync downloads into tools/.

    a bare "ffmpeg" only worked where it was on PATH, so on installs that
    rely on tools/ffmpeg every mp3/m4a failed to analyze or draw.
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    tools_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
    for name in ("ffmpeg.exe", "ffmpeg") if os.name == "nt" else ("ffmpeg",):
        cand = os.path.join(tools_dir, name)
        if os.path.isfile(cand):
            return cand
    raise RuntimeError("ffmpeg isn't installed, so mp3/m4a/opus files can't be decoded")


def _decode_via_ffmpeg(file_path: str, target_sr: int = 44100) -> io.BytesIO:
    """Decode any format ffmpeg understands to a mono WAV in memory.

    The timeout is load-bearing: the analysis worker is a single FIFO thread,
    so a hung ffmpeg would wedge analysis for every track behind it. A
    timeout surfaces as a normal worker error (sticky status + Try again).
    """
    try:
        proc = subprocess.run(
            [ffmpeg_bin(), "-v", "error", "-i", file_path, "-ac", "1", "-ar", str(target_sr), "-f", "wav", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffmpeg timed out decoding {file_path}") from exc
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg could not decode {file_path}: {proc.stderr.decode(errors='replace')[:300]}")
    return io.BytesIO(proc.stdout)


_BLOCK_FRAMES = 65536


def _read_audio(file_path: str, read):
    """Read native audio where possible, otherwise the usual 44.1 kHz mono WAV."""
    if not os.path.isfile(file_path):
        raise FileNotFoundError(f"audio file not found: {file_path}")
    sf = _load_soundfile()
    if os.path.splitext(file_path)[1].lower() not in _LOSSY_EXTS:
        try:
            with sf.SoundFile(file_path) as audio:
                return read(audio)
        except (OSError, RuntimeError, ValueError):
            logger.info("soundfile could not read %s — falling back to ffmpeg", file_path)
    with sf.SoundFile(_decode_via_ffmpeg(file_path)) as audio:
        return read(audio)


def _blocks(audio, frames, dtype):
    for start in range(0, frames, _BLOCK_FRAMES):
        count = min(_BLOCK_FRAMES, frames - start)
        block = audio.read(count, dtype=dtype, always_2d=True)
        if len(block) != count:
            raise RuntimeError("short audio read")
        yield start, block


def _mono_blocks(audio, frames):
    """Downmix a block at a time so the multichannel track never has to fit."""
    for start, block in _blocks(audio, frames, "float32"):
        if audio.channels == 1:
            mono = block[:, 0]
        elif audio.channels == 2:
            # A vector addition avoids a separate reduction per stereo frame.
            mono = (block[:, 0] + block[:, 1]) * 0.5
        else:
            mono = block.mean(axis=1)
        yield start, mono


def read_mono_frames(audio, frames: int):
    """Read from the current position of an open SoundFile."""
    import numpy as np

    mono = np.empty(frames, dtype=np.float32)
    for start, block in _mono_blocks(audio, frames):
        mono[start:start + len(block)] = block
    return mono


def decode_mono(file_path: str) -> Tuple[Any, int]:
    """Decode an audio file to mono float32 for analysis."""
    return _read_audio(file_path, lambda audio: (read_mono_frames(audio, len(audio)), audio.samplerate))


def _tempo_of(y: Any, sr: int, beats: float) -> Tuple[float, bool]:
    """(bpm, whether it is sure). ``beats`` is the beat tracker's answer, a
    whole number of onset frames: 140 comes out as 143.6, the next step of its
    grid. the song analysis reads between the frames (#3034)"""
    try:
        from core.analysis.features import tempo
        exact, confidence = tempo(y, sr)
    except Exception:  # noqa: BLE001 - the beat tracker's answer is still one
        logger.debug("precise tempo skipped", exc_info=True)
        return round(beats, 1), False
    if not exact:
        return round(beats, 1), False
    if beats > 0 and abs(exact / beats - 1) <= _SAME_TEMPO:
        return exact, True
    return (exact, True) if confidence >= SURE_TEMPO else (round(beats, 1), False)


def analyze_track(file_path: str, *, bpm_only: bool = False) -> Dict[str, Any]:
    """Full analysis for one track: BPM, onset times, duration.

    Returns {"bpm": float, "bpm_sure": bool, "onsets": [seconds...], "duration_s": float,
             "key": {"name", "confidence"} | None, "analyzer_version": int}.

    BPM backfill requests only bpm and bpm_sure. Both paths use the same
    full-track beat estimate and the same fine tempo check.

    Performance: the audio is downsampled to 22050 Hz once, and the onset
    envelope is computed ONCE and shared with beat tracking (beat_track's
    internal onset_strength used to double the STFT cost). Measured on a
    4:34 track: 6.9s -> 0.8s with no BPM loss on real audio.
    """
    librosa = _load_librosa()
    import numpy as np

    mono, sr = decode_mono(file_path)
    duration_s = float(len(mono) / sr)

    y = (
        librosa.resample(mono, orig_sr=sr, target_sr=_ANALYSIS_SR)
        if sr != _ANALYSIS_SR
        else mono
    )
    del mono  # drop the native-rate copy before the spectrograms
    onset_envelope = librosa.onset.onset_strength(y=y, sr=_ANALYSIS_SR)
    tempo_raw, _ = librosa.beat.beat_track(
        onset_envelope=onset_envelope, sr=_ANALYSIS_SR
    )
    bpm, bpm_sure = _tempo_of(y, _ANALYSIS_SR, float(np.atleast_1d(tempo_raw)[0]))

    if bpm_only:
        return {"bpm": bpm, "bpm_sure": bpm_sure}

    peak_frames = librosa.util.peak_pick(onset_envelope, **_PEAK_PICK_KWARGS)
    onsets = [
        round(float(t), 3)
        for t in librosa.frames_to_time(peak_frames, sr=_ANALYSIS_SR)
    ]

    from .key import detect_key

    return {
        "bpm": bpm,
        "bpm_sure": bpm_sure,
        "onsets": onsets,
        "duration_s": round(duration_s, 3),
        "key": detect_key(y, _ANALYSIS_SR),
        "analyzer_version": ANALYZER_VERSION,
    }


def warm_dsp() -> None:
    """Pay the librosa import + numba JIT cost off the critical path.

    Fire-and-forget from the worker at boot: the first real track then skips
    the cold-start stall (import + JIT can dwarf the DSP itself on slow
    machines). Never raises — a missing librosa must still surface as the
    honest per-track ImportError, not a dead warmup thread.
    """
    try:
        librosa = _load_librosa()
        import numpy as np

        y = np.zeros(_ANALYSIS_SR, dtype=np.float32)
        y[::_ANALYSIS_SR // 10] = 0.5  # 10 Hz clicks: non-degenerate envelope
        env = librosa.onset.onset_strength(y=y, sr=_ANALYSIS_SR)
        librosa.beat.beat_track(onset_envelope=env, sr=_ANALYSIS_SR)
    except Exception:
        logger.debug("DSP warmup skipped", exc_info=True)


def _peak_blocks(audio, width):
    """Extrema per block, including the pieces of buckets split across reads."""
    import numpy as np

    # Conversion to int16 is lossless only for PCM16. For short buckets,
    # converting many tiny results back to arrays costs more than it saves.
    if (acceleration.native is not None and width >= 64 and audio.channels == 2
            and audio.format in ("WAV", "FLAC") and audio.subtype == "PCM_16"):
        for start, block in _blocks(audio, len(audio), "int16"):
            first, offset = divmod(start, width)
            low, high = acceleration.native.stereo_peaks(block.tobytes(), width - offset, width)
            yield first, low, high
        return

    for start, block in _mono_blocks(audio, len(audio)):
        first, offset = divmod(start, width)
        cuts = np.r_[0, np.arange(width - offset, len(block), width)]
        yield first, np.minimum.reduceat(block, cuts), np.maximum.reduceat(block, cuts)


def compute_peaks(file_path: str, buckets: int = 1500) -> Dict[str, Any]:
    """Min/max waveform peaks for the editor canvas.

    Returns {"buckets": n, "duration_s": float, "bucket_s": float,
    "min": [...], "max": [...]}. ~0.1s for a 4-minute track — cheap enough to
    compute on demand and cache.

    bucket_s is the real length of one bucket: the samples are padded up to a
    multiple of n, so a bucket is ceil(len/n) samples, a little more than
    duration/n, and the last ones run past the end. The editor places bucket
    i at i * bucket_s, so every resolution lines up with the playhead and grid.
    """
    import numpy as np

    if buckets < 16 or buckets > 20000:
        raise ValueError(f"buckets must be 16..20000, got {buckets}")

    def read(audio):
        frames, sr = len(audio), audio.samplerate
        if not frames:
            raise ValueError("empty audio file")
        per_bucket = (frames + buckets - 1) // buckets
        lo = np.full(buckets, np.inf, dtype=np.float32)
        hi = np.full(buckets, -np.inf, dtype=np.float32)
        # Zero padding contributes to the final partial bucket and
        # every empty one, but must never flatten a wholly positive bucket.
        lo[frames // per_bucket:] = hi[frames // per_bucket:] = 0
        for first, low, high in _peak_blocks(audio, per_bucket):
            span = slice(first, first + len(low))
            lo[span] = np.minimum(lo[span], low)
            hi[span] = np.maximum(hi[span], high)

        return {"buckets": buckets, "duration_s": round(frames / sr, 3),
                "bucket_s": per_bucket / sr,
                "min": np.round(lo.astype(float), 4).tolist(),
                "max": np.round(hi.astype(float), 4).tolist()}

    return _read_audio(file_path, read)


def onsets_list(result: Dict[str, Any]) -> List[float]:
    """Convenience accessor for the onset list in an analyze_track() result."""
    return [float(t) for t in result.get("onsets", [])]
