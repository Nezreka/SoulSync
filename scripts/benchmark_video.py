"""Compare video paths on generated inputs. Run python -m scripts.benchmark_video."""
from random import Random
from statistics import median
from time import perf_counter
from unittest.mock import patch

import numpy as np

from core import acceleration
from core.video.markers import audio, visual
from core.video.subtitles.scoring import filename_similarity


def timed(fn):
    samples = []
    for _ in range(5):
        start = perf_counter()
        result = fn()
        samples.append(perf_counter() - start)
    return result, median(samples)


def compare(label, fn, reference=None):
    with patch.object(acceleration, "native", None):
        expected, before = timed(reference or fn)
    result, after = timed(fn)
    assert result == expected, label
    print(f"{label:20} {before*1000:8.2f} ms reference  {after*1000:8.2f} ms optimized  {before/after:.2f}x")


def main():
    if not hasattr(acceleration.native, "marker_runs"):
        raise SystemExit("Install the video-enabled SoulSync wheel first.")
    rng = Random(7654)
    names = "Bright Winter Book August Lake Adventure Hall Ridge Station Night Dark Glass Sea Light Season Tower".split()
    pairs = []
    for i in range(2500):
        title = ".".join(rng.choices(names, k=rng.randint(1, 5)))
        if i % 5 == 0:
            title += rng.choice(["月", "星", "Écho", "ночь"])
        episode = f"S{rng.randrange(1, 11):02d}E{rng.randrange(1, 24):02d}"
        source = f"{title}.{episode}.1080p.WEB-DL.DDP5.1.H.264-Group.mkv"
        candidate = rng.choice([title, title.replace(".", " "), ".".join(rng.choices(names, k=3))])
        release = rng.choice(["720p.BluRay", "1080p.WEB-DL", "2160p.WEB"])
        pairs.append((source, f"{candidate}.{episode}.{release}.x264-Other.en.srt"))
    compare("2,500 subtitles", lambda: [filename_similarity(a, b) for a, b in pairs])

    gen = np.random.default_rng(21)

    def region(n):
        return audio.Print(gen.integers(0, 2**32, n, dtype=np.uint32), 0.0, audio.STEP, "soulsync")

    head, peer, body = region(5200), region(5200), region(21802)
    peer.fp[200:700] = head.fp[100:600]
    for i in range(10):
        j = i * 2100 + 37
        body.fp[j:j + 32] = head.fp[i * 45:i * 45 + 32]
    compare("Shared intro", lambda: audio.best_match(head, peer, min_s=10, max_s=150))
    compare("Ten recap clips", lambda: audio.all_matches(head, body, min_s=2))
    frames = gen.integers(0, 256, (1000, visual.W * visual.H), dtype=np.uint8)
    times = [i * 0.5 for i in range(len(frames))]
    compare("1,000 credits frames", lambda: visual._frames(frames, times),
            lambda: [visual.features(row.reshape(visual.H, visual.W), times[i]) for i, row in enumerate(frames)])


if __name__ == "__main__":
    main()
