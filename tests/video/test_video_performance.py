"""Equivalence and bounded processing for video analysis, with and without the wheel."""
import io
import math
import shutil
import sys
import wave

import numpy as np
import pytest
from PIL import Image

from core import acceleration
from core.background_work import governor, proc
from core.video.markers import audio, visual
from core.video.overlays.compositor import _linear_gradient


def test_marker_runs_keep_order_gaps_and_ties(monkeypatch):
    rng = np.random.default_rng(124)
    for n in (12, 128, 511, 5200):
        for gap in (1, 8, 28):
            a = rng.integers(0, 2**32, n, dtype=np.uint32)
            b = rng.integers(0, 2**32, 2 * n + 57, dtype=np.uint32)[::2]
            b[8:8 + n] = a
            b[::4] ^= 63
            b[2::11] = 0
            a[::6] = 77
            b[::6] = 77
            x, y = (audio.Print(v, 0, audio.STEP, "soulsync") for v in (a, b))
            actual = list(audio._matches(x, y, 30, gap, 0))
            with monkeypatch.context() as off:
                off.setattr(acceleration, "native", None)
                assert actual == list(audio._matches(x, y, 30, gap, 0))


@pytest.mark.skipif(not hasattr(acceleration.native, "marker_runs"), reason="needs video wheel")
def test_native_bounds_and_silence():
    scan = acceleration.native.marker_runs
    assert scan(b"x", bytes(16), 8, 2, 6, 0) is None
    assert scan(bytes(65537 * 4), bytes(16), 8, 2, 6, 0) is None
    assert scan(bytes(32), bytes(32), 31, 2, 6, 0) is None
    assert scan(bytes(512), bytes(512), 8, 2, 6, 0) == []


def test_chromaprint_noise_needs_two_confirmed_cuts():
    fp = np.arange(450, dtype=np.uint32)
    other = fp.copy()
    # Intermittent agreements on noise flank a clean match from 8 to 48 s.
    other[:54] ^= 255
    other[378:] ^= 255
    env = np.full(60 * audio.ENV_HZ, 60, dtype=np.uint8)
    env[8 * audio.ENV_HZ:48 * audio.ENV_HZ] = 84
    a = audio.Print(fp, 0, audio.STEP, "chromaprint", env)
    b = audio.Print(other, 0, audio.STEP, "chromaprint", env.copy())
    m = audio.Match(0, len(fp) - 1, 0, 0.72)
    assert audio.refine_intro(a, b, m) == (8.0, 48.0)
    # One missing cut, missing envelopes or a different fingerprint format
    # must retain the standard envelope refinement.
    for algo, level in (("chromaprint", 80), ("chromaprint", None), ("soulsync", 60)):
        a.algo = b.algo = algo
        b.env = env.copy() if level is not None else None
        if b.env is not None:
            b.env[:8 * audio.ENV_HZ] = level
        assert audio.refine_intro(a, b, m) == audio.refine(a, b, 0, a.time(m.a1 + 1), 0)


def test_credit_features_keep_float32_thresholds():
    rng = np.random.default_rng(933)
    raw = rng.integers(0, 256, (267, visual.W * visual.H), dtype=np.uint8)
    for i, level in enumerate([0, 15, 16, 39, 40, 150, 151, 255]):
        raw[i] = level
    times = [i / 24 for i in range(len(raw))]
    assert visual._frames(raw, times) == [
        visual.features(r.reshape(visual.H, visual.W), t) for r, t in zip(raw, times, strict=True)
    ]


@pytest.mark.parametrize("w,h", [(1, 1), (101, 168), (132, 67)])
def test_overlay_matches_square_rgba_render(w, h):
    a, b = (13, 251, 82, 0), (241, 11, 30, 236)
    d = int(math.hypot(w, h)) + 2
    ramp = Image.new("RGBA", (1, d))
    for i in range(d):
        ramp.putpixel((0, i), tuple(round(x + (y - x) * (i / (d - 1))) for x, y in zip(a, b, strict=True)))
    left, top = (d - w) // 2, (d - h) // 2
    for angle in (-90, 0, 90, 180, 270, 360, 41.5):
        square = ramp.resize((d, d)).rotate(180 - angle, resample=Image.BICUBIC)
        expected = square.crop((left, top, left + w, top + h))
        assert _linear_gradient(w, h, a, b, angle).tobytes() == expected.tobytes()


def test_recap_blocks_keep_overlap_and_drop_short_input():
    width = audio._FRAME + 511 * audio.HOP
    assert not list(audio._pcm_blocks(io.BytesIO(bytes(2 * (audio.RATE * 3 - 1)))))
    for n in (width - 1, width, width + audio.HOP, width * 2 + 57):
        pcm = np.arange(n, dtype="<i2")
        blocks = list(audio._pcm_blocks(io.BytesIO(pcm.tobytes() + b"x")))
        for i, block in enumerate(blocks):
            start = i * 512 * audio.HOP
            assert np.array_equal(block, pcm[start:start + width])
        assert sum(1 + (len(x) - audio._FRAME) // audio.HOP for x in blocks) == 1 + (n - audio._FRAME) // audio.HOP


@pytest.fixture()
def soundtrack(tmp_path, monkeypatch):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("needs ffmpeg")
    gov = governor.never_pauses()
    monkeypatch.setattr(audio, "bg_run", lambda cmd, **kw: proc.run(cmd, governor=gov, **kw))
    # Cross both the default fpcalc duration and two FFT batches.
    path = tmp_path / "noise.wav"
    pcm = np.random.default_rng(521).integers(-32000, 32000, audio.RATE * 135, dtype="<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, audio.RATE, 0, "NONE", ""))
        wav.writeframes(pcm.tobytes())
    return ffmpeg, str(path), pcm


def test_recap_matches_in_memory_and_recovers_from_early_exit(soundtrack, monkeypatch):
    ffmpeg, path, pcm = soundtrack
    expected = audio.own_fingerprint(pcm)
    run = audio.bg_run

    def substitute(cmd, **kw):
        if "stub-fpcalc" in cmd:
            cmd = [sys.executable, "-c", "print('FINGERPRINT=1,2,3,4,5,6,7,8,9')"]
        return run(cmd, **kw)

    monkeypatch.setattr(audio, "bg_run", substitute)
    for tool in (None, "stub-fpcalc"):
        result = audio.recap_print(ffmpeg, path, tool, lambda: False)
        assert result.env is None and result.algo == "soulsync"
        assert np.array_equal(result.fp, expected)


def test_head_interruption_does_not_fall_back(monkeypatch):
    def interrupt(*args, **kw):
        raise proc.Cancelled("stopped")

    monkeypatch.setattr(audio, "bg_run", interrupt)
    with pytest.raises(proc.Cancelled):
        audio.fingerprint(np.zeros(audio.RATE * 4, dtype="<i2"), 0, "stub-fpcalc")


def test_recap_interruption_does_not_fall_back(soundtrack, monkeypatch):
    ffmpeg, path, _ = soundtrack
    run = audio.bg_run

    def interrupt(cmd, **kw):
        if "stdin_file" in kw:
            raise proc.Parked("paused")
        return run(cmd, **kw)

    monkeypatch.setattr(audio, "bg_run", interrupt)
    with pytest.raises(proc.Parked):
        audio.recap_print(ffmpeg, path, "stub-fpcalc", lambda: False)


@pytest.mark.skipif(not shutil.which("fpcalc"), reason="needs fpcalc")
def test_chromaprint_reads_past_two_minutes(soundtrack):
    ffmpeg, path, pcm = soundtrack
    tool = shutil.which("fpcalc")
    expected = audio.chromaprint(tool, pcm)
    result = audio.recap_print(ffmpeg, path, tool, lambda: False)
    assert result.env is None and result.algo == "chromaprint"
    assert result.fp.size * audio.STEP > 120
    assert np.array_equal(result.fp, expected)
