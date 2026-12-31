"""#2936: the process that analyses songs held 300 to 440 MB for as long as there
were songs left, most of it numba's compiler, scikit-learn and memory it was
done with. it works without the first two now, and has to answer the same."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("librosa")
sf = pytest.importorskip("soundfile")

from core.analysis import features, without_compiler as W  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SR = 22050


def _song(bpm: float, seconds: float, root: float, seed: int) -> np.ndarray:
    """chords over a kick and a noise burst"""
    rng = np.random.default_rng(seed)
    t = np.arange(int(SR * seconds)) / SR
    y = rng.normal(size=t.size) * 0.01
    for i, chord in enumerate([(0, 4, 7), (5, 9, 12), (7, 11, 14), (0, 3, 7)] * 40):
        a = int(i * 240 / bpm * SR)
        part = t[a:a + int(240 / bpm * SR)]
        for q in chord:
            y[a:a + part.size] += sum(np.sin(2 * np.pi * root * 2 ** (q / 12) * h * part) / h for h in (1, 2, 3)) * 0.1
    for i in range(int(seconds * bpm / 60)):
        a = int(i * 60 / bpm * SR)
        k = np.arange(min(2600, y.size - a)) / SR
        y[a:a + k.size] += (np.sin(2 * np.pi * 70 * k) if i % 2 == 0 else rng.normal(size=k.size) * 0.5) * np.exp(-k * 28)
    return (y / np.abs(y).max() * 0.7).astype(np.float32)


@pytest.fixture(scope="module")
def songs(tmp_path_factory):
    at = tmp_path_factory.mktemp("songs")
    rng = np.random.default_rng(9)
    all_of_them = {"beat": _song(124, 40, 220.0, 1), "slow": _song(77, 33, 174.6, 2), "short": _song(140, 9, 261.6, 3),
                   "noise": (rng.normal(size=SR * 12) * 0.1).astype(np.float32),
                   "clicks": np.where(np.arange(SR * 12) % 9000 < 3, 0.9, 0.0).astype(np.float32),
                   "nothing": np.zeros(SR * 10, np.float32)}
    for name, y in all_of_them.items():
        sf.write(str(at / f"{name}.wav"), y, SR, subtype="FLOAT")
    return sorted(str(p) for p in at.glob("*.wav"))


def _run(code: str, *args: str) -> str:
    out = subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True, timeout=300,
                         cwd=ROOT, check=False)
    assert out.returncode == 0, out.stderr[-2000:]
    return out.stdout


CHILD = """
import io, json, sys
from core import memory_return
from core.analysis import isolated
given = []
memory_return.give_back = lambda: given.append(1)
out, sys.stdout = sys.stdout, io.StringIO()
sys.stdin = io.StringIO("".join(json.dumps({"path": p, "what": "features"}) + "\\n" for p in sys.argv[1:]))
replies = sys.stdout
isolated._serve()
print(json.dumps({"replies": [json.loads(x) for x in replies.getvalue().splitlines()], "given": len(given),
                  "loaded": [m for m in ("llvmlite", "sklearn") if m in sys.modules]}), file=out)
"""


def test_a_song_gets_the_same_answers_without_the_compiler(songs, monkeypatch):
    from core import acceleration

    # Exercise the installed wheel in the worker, but always compare the
    # complete returned fingerprint, tempo and key against plain Python.
    said = json.loads(_run(CHILD, *songs))
    monkeypatch.setattr(acceleration, "native", None)
    assert said["loaded"] == [], "the analysis process holds what it doesn't need"
    assert said["given"] == len(songs), "what a song took stays until the next one"
    for path, reply in zip(songs, said["replies"], strict=True):
        with np.errstate(all="ignore"):
            here = json.loads(json.dumps(features.analyze(path, runner=features._plain), default=float))
        assert reply == {"result": here}, path


BLEND = """
import io, json, sys
from core.analysis import isolated
out, sys.stdout = sys.stdout, io.StringIO()
sys.stdin = io.StringIO(sys.argv[1] + "\\n")
replies = sys.stdout
isolated._serve()
print(replies.getvalue(), file=out)
"""


def test_two_songs_go_over_into_each_other_the_same(songs, tmp_path):
    """that listens for the beat, which needs the compiler: it's loaded then"""
    from core.analysis import blend
    first, second = (next(p for p in songs if name in p) for name in ("beat", "slow"))
    args = {"to": second, "a_end": 40.0, "a_cue": 34.0, "b_cue": 0.0, "from_bpm": 124.0, "to_bpm": 77.0}
    said = json.loads(_run(BLEND, json.dumps(
        {"path": first, "what": "blend", "args": {**args, "save": str(tmp_path / "child.flac")}})))
    here = blend.analyze(first, runner=features._plain, save=str(tmp_path / "here.flac"), **args)
    assert said == {"result": json.loads(json.dumps(here, default=float))}
    np.testing.assert_array_equal(sf.read(str(tmp_path / "child.flac"))[0], sf.read(str(tmp_path / "here.flac"))[0])


def _signals(dtype):
    rng = np.random.default_rng(4)
    yield rng.normal(size=400).astype(dtype)
    yield np.round(rng.normal(size=(7, 300)), 1).astype(dtype)         # plenty of ties
    yield (rng.normal(size=(3, 5, 64)) * 1e-10).astype(dtype)          # around the threshold for silence
    yield np.asfortranarray(rng.normal(size=(40, 1300)).astype(dtype)).T
    yield np.array([[0.0, -0.0, 1e-12, -1e-12, 2, 2, -2, 0]], dtype)
    yield np.zeros((2, 3), dtype)


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_every_loop_matches_numbas(dtype, monkeypatch):
    from librosa.core import audio, pitch
    from librosa.util import utils
    monkeypatch.setattr(W, "_BLOCK", 512)       # in many small parts
    peaks = vars(utils)["__peak_pick"]
    for x in _signals(dtype):
        for real, plain, kind in ((utils._localmax, W._localmax, bool), (pitch._pi_wrapper, W._pi_wrapper, dtype)):
            a, b = np.full(x.shape, 7, dtype=kind), np.full(x.shape, 7, dtype=kind)
            real(x, a)
            plain(x, b)
            np.testing.assert_array_equal(a, b)
        for zero_pos in (True, False):
            a, b = np.empty(x.shape, bool), np.empty(x.shape, bool)
            audio._zc_wrapper(x, 1e-10, zero_pos, a)
            W._zc_wrapper(x, 1e-10, zero_pos, b)
            np.testing.assert_array_equal(a, b)
        for how in ((3, 4, 9, 10, 0.07, 2), (0, 1, 0, 1, 0.0, 0), (30, 30, 30, 30, 0.5, 5)):
            a, b = np.zeros(x.shape, bool), np.zeros(x.shape, bool)
            peaks(x, *how, a)
            W._peak_pick(x, *how, b)
            np.testing.assert_array_equal(a, b)
        z = x + 1j * x[..., ::-1]
        np.testing.assert_array_equal(utils._cabs2(z), W._cabs2(z))
        assert W._cabs2(z).dtype == utils._cabs2(z).dtype
        np.testing.assert_allclose(utils._phasor_angles(x), W._phasor_angles(x), rtol=3e-7)
        assert W._phasor_angles(x).dtype == utils._phasor_angles(x).dtype


def test_harmony_and_drums_are_librosas():
    import librosa
    mel = np.abs(np.random.default_rng(5).normal(size=(64, 500))).astype(np.float32)
    mel[:, 40:60] = 0
    for mine, theirs in zip(features._hpss(mel, 17), librosa.decompose.hpss(mel, kernel_size=17), strict=True):
        np.testing.assert_array_equal(mine, theirs)


def test_a_loop_we_dont_have_is_compiled_when_its_called():
    code = """
import sys
from core.analysis import without_compiler as W
assert W.install() is True
import numpy as np, librosa
assert librosa.util.localmax(np.array([0., 2, 1, 5, 0])).tolist() == [False, True, False, True, False]
assert "llvmlite" not in sys.modules
# localmin is numba's, and it calls a second one
assert librosa.util.localmin(np.array([3., 2, 4, 1, 5])).tolist() == [False, True, False, True, False]
assert "llvmlite" in sys.modules
import numba
assert numba.__version__ and W.install() is False
print("fine")
"""
    assert _run(code).strip() == "fine"


def test_pcm_conversion_ignores_partial_sample_and_preserves_all_levels():
    from types import SimpleNamespace

    samples = np.arange(-32768, 32768, dtype="<i2")
    response = SimpleNamespace(stdout=samples.tobytes() + b"x", returncode=0)
    y = features._decode("track.flac", runner=lambda *_: response)
    assert y.dtype == np.float32
    np.testing.assert_array_equal(y, samples.astype(np.float32) / 32768.0)


def test_envelope_bounds_squares_and_keeps_a_partial_frames_peak(monkeypatch):
    # A continuous section crosses two block boundaries. The lone last
    # sample counts toward peak but must not add a 100 ms RMS frame.
    sr = 1000
    y = np.zeros(60001, dtype=np.float32)
    y[25000:52000] = 0.25
    y[-1] = -1
    square = np.square

    def bounded(block, **kwargs):
        assert block.size < len(y)
        return square(block, **kwargs)

    monkeypatch.setattr(features.np, "square", bounded)
    env = features.envelope(y, sr, buckets=60)
    assert env["waveform"] == [0] * 25 + [255] * 27 + [0] * 8
    assert env["peak_db"] == 0
    assert env["leading_silence_s"] == 25 and env["trailing_silence_s"] == 8
