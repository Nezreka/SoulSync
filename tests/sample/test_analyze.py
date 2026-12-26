"""Sample Studio Phase 1 — analyze_track / compute_peaks / store round-trip.

Synthesizes a deterministic click track (no fixtures, no network), then asserts
the DSP finds the right tempo and most of the onsets. Mirrors the Phase-1 spike
(~/workspace/sampler-spike/make_track.py) in miniature.
"""

import numpy as np
import pytest
import soundfile as sf

from core.sample import analyze as sample_analyze
from core.sample import store as sample_store

SR = 22050
BPM = 100.0
BEAT_S = 60.0 / BPM


def _click_track(path, seconds=8.0, beat_s=BEAT_S):
    """Click on every beat + a soft off-beat tick, over a low hum."""
    n = int(seconds * SR)
    y = np.zeros(n, dtype=np.float32)
    # low hum so the signal isn't pure silence between clicks
    t = np.arange(n) / SR
    y += 0.05 * np.sin(2 * np.pi * 55 * t).astype(np.float32)
    click = np.exp(-np.arange(int(0.02 * SR)) / (0.004 * SR)).astype(np.float32)
    beats = []
    b = 0.0
    while b < seconds - 0.05:
        beats.append(b)
        i = int(b * SR)
        y[i : i + len(click)] += 0.9 * click
        # off-beat tick, quieter
        j = int((b + beat_s / 2) * SR)
        if j + len(click) < n:
            y[j : j + len(click)] += 0.3 * click
        b += beat_s
    peak = np.max(np.abs(y))
    y = (y / peak * 0.9).astype(np.float32)
    sf.write(str(path), y, SR, subtype="PCM_16")
    return beats


def _recall(detected, truth, tol=0.1):
    matched = 0
    for t in truth:
        if any(abs(d - t) <= tol for d in detected):
            matched += 1
    return matched / max(1, len(truth))


def test_analyze_track_finds_tempo_and_onsets(tmp_path):
    wav = tmp_path / "click.wav"
    beats = _click_track(wav)
    result = sample_analyze.analyze_track(str(wav))
    assert result["analyzer_version"] == sample_analyze.ANALYZER_VERSION
    # BPM within 2%
    assert abs(result["bpm"] - BPM) / BPM < 0.02, f"bpm={result['bpm']}"
    # onset recall sane (tolerance 100ms against beat times)
    assert _recall(result["onsets"], beats) >= 0.8, f"recall too low: {len(result['onsets'])} onsets vs {len(beats)} beats"
    assert abs(result["duration_s"] - 8.0) < 0.05


def test_tempo_is_not_tied_to_the_onset_grid(tmp_path):
    """140 BPM lies between two onset frames, 136.0 and 143.6 (#3034)."""
    wav = tmp_path / "click140.wav"
    _click_track(wav, seconds=20.0, beat_s=60.0 / 140)
    result = sample_analyze.analyze_track(str(wav))
    assert abs(result["bpm"] - 140) < 0.5, f"bpm={result['bpm']}"
    assert result["bpm_sure"] is True


def test_a_clip_too_short_for_a_tempo_keeps_its_bpm(tmp_path):
    wav = tmp_path / "short.wav"
    _click_track(wav, seconds=4.0)
    result = sample_analyze.analyze_track(str(wav))
    assert result["bpm_sure"] is False
    assert result["bpm"] > 0


def test_analyze_track_missing_file():
    with pytest.raises(FileNotFoundError):
        sample_analyze.analyze_track("/nonexistent/track.wav")


def test_compute_peaks_shape(tmp_path):
    wav = tmp_path / "click.wav"
    _click_track(wav)
    peaks = sample_analyze.compute_peaks(str(wav), buckets=1500)
    assert peaks["buckets"] == 1500
    assert len(peaks["min"]) == 1500
    assert len(peaks["max"]) == 1500
    assert all(lo <= hi for lo, hi in zip(peaks["min"], peaks["max"]))
    assert abs(peaks["duration_s"] - 8.0) < 0.05


def test_compute_peaks_bucket_s_places_audio_at_every_resolution(tmp_path):
    """the samples are padded to a multiple of n, so a bucket is a little
    longer than duration/n: the editor used k * duration/n and drifted
    (most at the finest tier, by the end of the track). bucket_s is the
    real length, and a click lands in the bucket it predicts"""
    wav = tmp_path / "click.wav"
    beats = _click_track(wav)
    peaks = sample_analyze.compute_peaks(str(wav), buckets=20000)
    n = len(peaks["max"])
    assert peaks["bucket_s"] > peaks["duration_s"] / n
    last = beats[-1]
    predicted = int(last / peaks["bucket_s"])
    window = peaks["max"][max(0, predicted - 2):predicted + 3]
    assert max(window) > 0.5, "the last beat's click isn't where bucket_s says"
    naive = int(last / (peaks["duration_s"] / n))
    assert naive - predicted > 10, "the test track should show the drift it guards"
    # 4 decimals at most
    assert all(round(v, 4) == v for v in peaks["max"][:200])


def test_compute_peaks_rejects_bad_buckets(tmp_path):
    wav = tmp_path / "click.wav"
    _click_track(wav)
    with pytest.raises(ValueError):
        sample_analyze.compute_peaks(str(wav), buckets=4)


def test_store_round_trip():
    # conftest redirects DATABASE_PATH to a throwaway temp DB; the
    # sample_analysis table is created by MusicDatabase._initialize_database.
    track_id = 424242
    assert sample_store.get_analysis(track_id) is None
    assert not sample_store.is_current(track_id)
    sample_store.save_analysis(
        track_id,
        {
            "bpm": 100.0,
            "onsets": [0.6, 1.2, 1.8],
            "duration_s": 8.0,
            "analyzer_version": sample_analyze.ANALYZER_VERSION,
        },
    )
    row = sample_store.get_analysis(track_id)
    assert row["bpm"] == 100.0
    assert row["onsets"] == [0.6, 1.2, 1.8]
    assert sample_store.is_current(track_id)


def test_decode_mono_lossy_fallback(tmp_path):
    # soundfile can't read this; the ffmpeg fallback must kick in.
    pytest.importorskip("numpy")
    import shutil

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    wav = tmp_path / "click.wav"
    _click_track(wav, seconds=2.0)
    mp3 = tmp_path / "click.mp3"
    import subprocess

    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-codec:a", "libmp3lame", "-b:a", "128k", str(mp3)], check=True)
    mono, sr = sample_analyze.decode_mono(str(mp3))
    assert sr == 44100
    assert abs(len(mono) / sr - 2.0) < 0.15
    peaks = sample_analyze.compute_peaks(str(mp3), 16)
    assert peaks["duration_s"] == round(len(mono) / sr, 3)
    assert peaks["bucket_s"] == ((len(mono) + 15) // 16) / sr
    assert max(peaks["max"]) == round(float(mono.max()), 4)


@pytest.mark.parametrize("frames,channels,buckets", [
    (9, 1, 16),        # empty buckets
    (160, 2, 16),      # exact boundary, no padding
    (165, 4, 16),      # partial bucket
    (1019, 2, 16),     # several reads per bucket
    (20117, 2, 20000), # many buckets per read, including a split one
])
def test_block_reads_match_full_decode(tmp_path, monkeypatch, frames, channels, buckets):
    path = tmp_path / "source.flac"
    samples = np.random.default_rng(42).uniform(-0.9, 0.9, (frames, channels))
    samples[:10] = 0.25
    samples[-10:] = -0.5
    sf.write(path, samples, 48000, subtype="PCM_24")
    data, sr = sf.read(path, dtype="float32", always_2d=True)
    expected = data.mean(axis=1)
    width = (frames + buckets - 1) // buckets
    padded = np.pad(expected, (0, buckets * width - frames)).reshape(buckets, width)

    monkeypatch.setattr(sample_analyze, "_BLOCK_FRAMES", 17)
    original = sf.SoundFile.read

    def bounded_read(self, frames=-1, *args, **kwargs):
        assert 0 < frames <= 17
        return original(self, frames, *args, **kwargs)

    monkeypatch.setattr(sf.SoundFile, "read", bounded_read)
    mono, rate = sample_analyze.decode_mono(str(path))
    assert rate == sr and mono.dtype == np.float32
    np.testing.assert_array_equal(mono, expected)
    monkeypatch.setattr(sample_analyze, "decode_mono", lambda *_: pytest.fail("whole-track allocation"))
    assert sample_analyze.compute_peaks(str(path), buckets) == {
        "buckets": buckets,
        "duration_s": round(frames / sr, 3),
        "bucket_s": width / sr,
        "min": np.round(padded.min(axis=1).astype(float), 4).tolist(),
        "max": np.round(padded.max(axis=1).astype(float), 4).tolist(),
    }


def test_a_short_read_restarts_peaks_from_ffmpeg(tmp_path, monkeypatch):
    import io

    source = tmp_path / "source.wav"
    sf.write(source, np.ones(64), SR)
    fallback = io.BytesIO()
    sf.write(fallback, np.full(32, -0.25), 44100, format="WAV")
    monkeypatch.setattr(sample_analyze, "_decode_via_ffmpeg", lambda path: io.BytesIO(fallback.getvalue()))
    monkeypatch.setattr(sample_analyze, "_BLOCK_FRAMES", 16)
    original = sf.SoundFile.read

    def short_read(self, count, **kw):
        if self.samplerate == SR and self.tell() == 16:
            count -= 1
        return original(self, count, **kw)

    monkeypatch.setattr(sf.SoundFile, "read", short_read)
    peaks = sample_analyze.compute_peaks(str(source), 16)
    assert peaks["max"] == peaks["min"] == [-0.25] * 16
    assert peaks["bucket_s"] == 2 / 44100
