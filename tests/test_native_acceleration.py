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
    monkeypatch.setitem(sys.modules, "soulsync_native", SimpleNamespace(API_VERSION=1))
    monkeypatch.setenv("SOULSYNC_NATIVE", "off")
    assert acc._load() is None
    monkeypatch.setenv("SOULSYNC_NATIVE", "1")
    assert acc._load() is not None
    monkeypatch.setitem(sys.modules, "soulsync_native", SimpleNamespace(API_VERSION=0))
    assert acc._load() is None
    monkeypatch.setitem(sys.modules, "soulsync_native", None)
    assert acc._load() is None


def test_long_repetitions_and_surrogate_paths():
    for pair in [("x" + "a"*200, "y" + "a"*200), ("a\udcff", "abc"), ("a", "a"*199)]:
        assert acc.ratio(*pair) == SequenceMatcher(None, *pair).ratio()


def test_artist_batches_keep_order_and_thresholds():
    choices = ["abc", "abd", "x", "abcd", "é", "a\udcff"] * 65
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
    examples = ["A$AP", "Pt. 2", "Vol. IV", "KoЯn", "千葉", "AC/DC", "M@GICAL", "A*wy", "x\udcff"]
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
