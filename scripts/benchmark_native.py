"""Compare installed acceleration with the Python path on deterministic data.

Run from the checkout with python -m scripts.benchmark_native.
RapidFuzz is optional and only used to compare scores.
"""
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from statistics import median
from time import perf_counter
from unittest.mock import patch

import numpy as np
import soundfile as sf
from mutagen.flac import FLAC, Picture

from core import acceleration as acc
from core.analysis.features import key_of
from core.analysis.without_compiler import _peak_pick
from core.library.folder_watch import DirectoryPoller
from core.matching_engine import MusicMatchingEngine
from core.sample.analyze import compute_peaks
from core.tag_writer import read_file_tags
from core.text.normalize import artist_name_key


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
    compare("batch normalize", lambda: engine.normalize_many(titles))
    profiles = np.random.default_rng(922).random((48, 12))
    compare("key profiles", lambda: [key_of(c) for c in profiles])
    compare("artist keys", lambda: [artist_name_key(s) for s in titles])
    scores = compare("title ratios", lambda: [acc.ratio(a, b) for a, b in pairs])
    compare("artist block", lambda: list(acc.similar_names(titles[0], titles, 0, 0.8)))
    x = np.random.default_rng(620).normal(size=10000).astype(np.float32)

    def picks():
        out = np.zeros_like(x, dtype=bool)
        _peak_pick(x, 3, 4, 9, 10, 0.07, 2, out)
        return out.tobytes()

    compare("onset selection", picks)
    with TemporaryDirectory() as folder:
        song = str(Path(folder) / "tagged.flac")
        sf.write(song, np.zeros(4410), 44100, subtype="PCM_16")
        audio = FLAC(song)
        audio.update({f"tag{i}": "x" * 40 for i in range(40)} | {"title": titles[0], "artist": "A", "isrc": "USRC17607839"})
        cover = Picture()
        cover.mime, cover.data = "image/jpeg", bytes(500_000)
        audio.add_picture(cover)
        audio.save()
        compare("flac tags", lambda: [read_file_tags(song) for _ in range(50)])
        library = Path(folder) / "library"
        library.mkdir()
        for i in range(16):
            album = library / str(i)
            album.mkdir()
            for j in range(32):
                (album / f"song-{j}.flac").touch()
        poller = DirectoryPoller(str(library), slices=1)
        compare("poll 512 files", poller._walk)
        stereo = np.random.default_rng(897).uniform(-0.6, 0.6, (44100, 2))
        for ext in ("wav", "flac"):
            path = str(Path(folder) / f"sample.{ext}")
            with sf.SoundFile(path, "w", 44100, 2, subtype="PCM_16") as stream:
                for _ in range(60):
                    stream.write(stereo)
            compare(f"stereo {ext}", lambda path=path: compute_peaks(path, 1500))
    try:
        from rapidfuzz.fuzz import ratio
    except ImportError:
        return
    other, elapsed = timed(lambda: [ratio(a, b) / 100 for a, b in pairs])
    changed = sum((a >= .8) != (b >= .8) for a, b in zip(scores, other, strict=True))
    print(f"RapidFuzz {elapsed*1000:.2f} ms, {changed}/{len(scores)} changed decisions at 0.80")


if __name__ == "__main__":
    main()
