"""Compare installed acceleration with the Python path on deterministic data.

Run from the checkout with python -m scripts.benchmark_native.
RapidFuzz is optional and only used to compare scores.
"""
from random import Random
from statistics import median
from time import perf_counter
from unittest.mock import patch

import numpy as np

from core import acceleration as acc
from core.analysis.without_compiler import _peak_pick
from core.matching_engine import MusicMatchingEngine


def timed(fn):
    times = []
    for _ in range(5):
        start = perf_counter()
        result = fn()
        times.append(perf_counter() - start)
    return result, median(times)


def compare(title, fn):
    with patch.object(acc, "native", None):
        expected, plain = timed(fn)
    actual, native = timed(fn)
    assert expected == actual, title
    print(f"{title:20} {plain*1000:8.2f} ms Python  {native*1000:8.2f} ms native  {plain/native:.2f}x")
    return expected


def main():
    if acc.native is None:
        raise SystemExit("Install the matching SoulSync native wheel first.")
    rng = Random(620)
    words = "The Fall Day Days Light Night Star River City With Live Edit Remix Part II 2026".split()
    titles = [" ".join(rng.choices(words, k=5)) for _ in range(5000)]
    pairs = [(s, s[:9] + rng.choice(titles)[9:]) for s in titles]
    engine = MusicMatchingEngine()
    compare("normalize", lambda: [engine.normalize_string(s) for s in titles])
    scores = compare("title ratios", lambda: [acc.ratio(a, b) for a, b in pairs])
    compare("artist block", lambda: list(acc.similar_names(titles[0], titles, 0, 0.8)))
    x = np.random.default_rng(620).normal(size=10000).astype(np.float32)

    def picks():
        out = np.zeros_like(x, dtype=bool)
        _peak_pick(x, 3, 4, 9, 10, 0.07, 2, out)
        return out.tobytes()

    compare("onset selection", picks)
    try:
        from rapidfuzz.fuzz import ratio
    except ImportError:
        return
    other, elapsed = timed(lambda: [ratio(a, b) / 100 for a, b in pairs])
    changed = sum((a >= .8) != (b >= .8) for a, b in zip(scores, other, strict=True))
    print(f"RapidFuzz {elapsed*1000:.2f} ms, {changed}/{len(scores)} changed decisions at 0.80")


if __name__ == "__main__":
    main()
