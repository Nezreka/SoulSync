"""Run with and without the optional wheel. Neither mode changes the oracle."""
from difflib import SequenceMatcher
import itertools
import random
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from core import acceleration as acc
from core.analysis import without_compiler as kernels

needs_wheel = pytest.mark.skipif(acc.native is None, reason="optional native wheel absent")


def test_disable_and_version_guard(monkeypatch):
    wheel = SimpleNamespace(API_VERSION=1, **dict.fromkeys(acc._KERNELS, str))
    monkeypatch.setitem(sys.modules, "soulsync_native", wheel)
    monkeypatch.setenv("SOULSYNC_NATIVE", "off")
    assert acc._load() is None
    monkeypatch.setenv("SOULSYNC_NATIVE", "1")
    assert acc._load() is wheel
    wheel.API_VERSION = 0
    assert acc._load() is None
    monkeypatch.setitem(sys.modules, "soulsync_native", SimpleNamespace(API_VERSION=1))
    assert acc._load() is None
    monkeypatch.setitem(sys.modules, "soulsync_native", None)
    assert acc._load() is None


def test_long_repetitions_and_surrogate_paths():
    for pair in [("x" + "a"*200, "y" + "a"*200), ("a\udcff", "abc"), ("a", "a"*199)]:
        assert acc.ratio(*pair) == SequenceMatcher(None, *pair).ratio()


def test_artist_batches_keep_order_and_thresholds():
    choices = ["abc", "abd", "x", "abcd", "é"] * 78 + ["a\udcff"]
    for threshold in [0, 0.5, 2/3, 1]:
        expected = [b for b in choices[5:] if SequenceMatcher(None, "abc", b).ratio() >= threshold]
        assert list(acc.similar_names("abc", choices, 5, threshold)) == expected


@needs_wheel
def test_ties_and_unicode_match_difflib():
    names = ["".join(chars) for n in range(5) for chars in itertools.product("ab ", repeat=n)]
    names.extend(["tide", "diet", "é", "e\u0301", "歌曲", "🦊", "𐐷a"])
    for name in names:
        expected = [SequenceMatcher(None, name, b).ratio() for b in names]
        assert acc.native.ratios(name, names) == expected
        assert [acc.ratio(name, b) for b in names] == expected


@needs_wheel
def test_normalization_preserves_search_and_unicode_rules(monkeypatch):
    from core.matching_engine import MusicMatchingEngine

    engine = MusicMatchingEngine()
    rng = random.Random(813)
    examples = ["A$AP", "Pt. 2", "Vol. IV", "KoЯn", "千葉", "AC/DC", "M@GICAL", "A*wy"]
    examples += ["a" + chr(i) + "B" for i in range(128)]
    examples += ["".join(chr(rng.randrange(128)) for _ in range(40)) for _ in range(500)]
    for kept in ["", "@*"]:
        engine._keep_in_words = kept
        with monkeypatch.context() as plain:
            plain.setattr(acc, "native", None)
            expected = list(map(engine.normalize_string, examples))
        assert list(map(engine.normalize_string, examples)) == expected


@needs_wheel
@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_native_onsets_match_python_including_skipped_output(monkeypatch, dtype):
    rng = np.random.default_rng(930)
    for x in [rng.normal(size=513), np.ones(300), np.zeros(900), np.arange(128) % 3,
              np.round(rng.normal(size=1500), 3), np.full(70, np.nan)]:
        x = x.astype(dtype)[::-1]
        for args in [(0, 1, 0, 1, 0.0, 0), (2, 5, 8, 10, 0.1, 3), (12, 8, 4, 9, 0, 4)]:
            a, b = np.ones_like(x, dtype=bool), np.ones_like(x, dtype=bool)
            with monkeypatch.context() as plain:
                plain.setattr(acc, "native", None)
                kernels._peak_pick(x, *args, a)
            kernels._peak_pick(x, *args, b)
            np.testing.assert_array_equal(a, b)


@needs_wheel
@pytest.mark.parametrize("ext", ["flac", "wav"])
@pytest.mark.parametrize("frames", [1024, 1033, 65537])
def test_stereo_pcm16_partial_buckets(tmp_path, monkeypatch, ext, frames):
    import soundfile as sf
    from core.sample import analyze

    path = str(tmp_path / ("blocks." + ext))
    y = np.random.default_rng(23).integers(-32768, 32768, (frames, 2), dtype=np.int16)
    y[:512] = 32767
    y[-100:] = -32768
    sf.write(path, y, 44100, subtype="PCM_16")
    monkeypatch.setattr(analyze, "_BLOCK_FRAMES", 251)
    with monkeypatch.context() as plain:
        plain.setattr(acc, "native", None)
        expected = analyze.compute_peaks(path, 16)
    monkeypatch.setattr(analyze, "_mono_blocks", lambda *a: pytest.fail("native path bypassed"))
    assert analyze.compute_peaks(path, 16) == expected


def test_background_wav_keeps_excerpt_offsets(tmp_path, monkeypatch):
    import soundfile as sf
    from core.analysis.features import _read_wav
    from core.sample import analyze

    path = str(tmp_path / "selection.wav")
    data = np.random.default_rng(625).normal(size=(90000, 2)).astype(np.float32)
    sf.write(path, data, 22050, subtype="FLOAT")
    monkeypatch.setattr(analyze, "_BLOCK_FRAMES", 1000)
    for start, length in [(0, None), (0.5, 2.5), (3, 10), (8, 2)]:
        first = int(start * 22050)
        last = None if length is None else first + int(length * 22050)
        expected = data[first:last].mean(axis=1)
        np.testing.assert_array_equal(_read_wav(path, 22050, start, length), expected)


needs_new_wheel = pytest.mark.skipif(
    not hasattr(acc.native, "key_scores"), reason="needs the 0.2 native wheel")


def test_normalize_many_keeps_mixed_names_and_search_punctuation(monkeypatch):
    from core.matching_engine import MusicMatchingEngine

    engine = MusicMatchingEngine()
    names = ["One & Two", "Pt. 2", "Three_Four", "A$AP"] * 65 + ["歌曲", "M@GICAL", "", None]
    for punctuation in ["", "@*"]:
        engine._keep_in_words = punctuation
        with monkeypatch.context() as plain:
            plain.setattr(acc, "native", None)
            expected = list(map(engine.normalize_string, names))
        assert engine.normalize_many(names) == expected
        assert engine.normalize_many(iter(names)) == expected


@needs_new_wheel
def test_key_profiles_match_numpy_and_defer_ambiguous_results(monkeypatch):
    from core.analysis import features as f
    from core.sample import key

    rng = np.random.default_rng(55)
    examples = [np.roll(profile, i) for profile in (f._KK_MAJ, f._KK_MIN) for i in range(12)]
    examples.extend(rng.random((48, 12)).astype(np.float32))
    examples.extend([np.full(12, 0.5), np.ones(12) + 1e-12 * rng.random(12)])
    for c in examples:
        with monkeypatch.context() as plain, np.errstate(invalid="ignore"):
            plain.setattr(acc, "native", None)
            expected = f.key_of(c), key.key_from_chroma(c)
        with np.errstate(invalid="ignore"):
            assert (f.key_of(c), key.key_from_chroma(c)) == expected
    assert acc.native.key_scores([1.0] * 12, [key.MAJOR_PROFILE, key.MINOR_PROFILE]) is None
    assert acc.native.key_scores(key.MINOR_PROFILE, [key.MAJOR_PROFILE, key.MINOR_PROFILE])[0] == 1


@needs_new_wheel
def test_tempo_lag_matches_numpy_including_prior_and_limits():
    rng = np.random.default_rng(291)
    for fps in [86.1328125, 172.265625, 375.0]:
        lags = np.arange(1, int(fps * 1.5) + 2)
        bpms = fps * 60 / lags
        valid = (bpms >= 50) & (bpms <= 220)
        for _ in range(50):
            ac = rng.random(len(lags) + 1)
            scores = ac[1:] * np.exp(-0.5 * np.log2(bpms / 120.0) ** 2)
            assert acc.native.tempo_lag(ac.tolist(), fps) == 1 + np.argmax(np.where(valid, scores, -np.inf))
    assert acc.native.tempo_lag([0.0] * 100, 100.0) is None
    assert acc.native.tempo_lag([1.0, np.nan], 100.0) is None


@needs_new_wheel
def test_native_poll_snapshots_match_python_in_every_slice(tmp_path, monkeypatch):
    from core.library.folder_watch import DirectoryPoller

    excluded = tmp_path / "Excluded"
    for directory in [tmp_path, tmp_path / "écho 月", tmp_path / ".hidden", excluded,
                      tmp_path / "other.soulsync-moving"]:
        directory.mkdir(exist_ok=True)
        for name in ("02.FLAC", "aa.ogg", "Ab.ogg", "x.mp3.part", ".track.wav", "~$copy.flac", "μ.m4a"):
            (directory / name).write_bytes(name.encode())
    poller = DirectoryPoller(str(tmp_path), slices=3, excluded=(str(excluded),))
    for i in range(3):
        poller.rounds = i
        with monkeypatch.context() as plain:
            plain.setattr(acc, "native", None)
            expected = poller._walk()
        assert poller._walk() == expected
        assert len(expected) == 2
    assert acc.native.poll_directory(str(tmp_path / "absent"), [".flac"], True) is None
    assert acc.native.poll_directory(str(tmp_path), [".flac"], True)[1] == "02.FLAC"


@needs_new_wheel
def test_native_poll_discards_partial_observation_on_symlink(tmp_path):
    target = tmp_path / "track.flac"
    target.write_bytes(b"sound")
    try:
        (tmp_path / "link.flac").symlink_to(target)
    except OSError:
        pytest.skip("symlink creation unavailable")
    assert acc.native.poll_directory(str(tmp_path), [".flac"], True) is None
