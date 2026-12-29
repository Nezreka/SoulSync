"""fp v1 extractor: the P0 test vectors reproduce through the vendored copy.

core/hear/fpv1.py is a copy of the P0 reference implementation (fp v1
frozen Dec 28, 2026, gate passed). Two proofs live here:

* a synthetic vector whose expected values were produced by the P0
  reference implementation itself (hear-build/p0/fpv1.py) on the exact
  PCM this test renders — the vendored copy must reproduce them bit
  for bit, blob digest included;
* the shared P0 test vectors (hear-build/p0/test_vectors.json) against
  the P0 corpus files, when that corpus is on this machine. It is not
  part of the repo, so the test skips where the corpus is absent; it
  ran and passed where the format was frozen.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest

from core.hear import fpv1

# expected values from the P0 reference implementation on the PCM that
# _synthetic_pcm() renders (same seed, same chords as fpv1's self-test)
SYNTHETIC_COUNT = 420
SYNTHETIC_BLOB_SHA256 = "c00e60ceb6b71ba1de221154be814fb50f36f53a15ccdf096240be4797c84239"
SYNTHETIC_FIRST_HASHES = [
    83959818, 83996682, 84033546, 130097162, 130134026, 130170890,
    172040202, 172077066, 172113930, 344006666, 344043530, 344080394,
    432087050, 432123914, 432160778, 515973130,
]


def _synthetic_pcm() -> np.ndarray:
    rng = np.random.default_rng(7)
    sr = fpv1.SAMPLE_RATE
    chords = [
        [110.0, 165.0, 220.0, 277.0], [98.0, 147.0, 196.0, 247.0],
        [87.0, 131.0, 175.0, 220.0], [110.0, 165.0, 220.0, 262.0],
        [98.0, 147.0, 196.0, 294.0], [87.0, 131.0, 175.0, 262.0],
        [110.0, 165.0, 220.0, 330.0], [98.0, 147.0, 196.0, 247.0],
    ]

    def render(scale: float):
        pieces = []
        for chord in chords:
            ct = np.arange(sr // 2) / sr
            seg = np.zeros(len(ct))
            for f in chord:
                for harm, amp in ((1, 1.0), (2, 0.6), (3, 0.35), (4, 0.2)):
                    seg += amp * np.sin(2 * np.pi * f * scale * harm * ct + harm)
            pieces.append(seg * (0.4 + 0.6 * np.exp(-3 * ct)))
        return pieces

    tone = np.concatenate(render(1.0) + render(1.335))
    return (0.3 * tone + 0.01 * rng.standard_normal(len(tone))).astype(np.float32)


def test_frozen_constants_are_the_p0_ones():
    assert fpv1.FORMAT_VERSION == 1
    assert fpv1.SAMPLE_RATE == 11025
    assert fpv1.WINDOW == 2048 and fpv1.HOP == 512
    assert fpv1.MIN_SCORE == 8 and fpv1.MIN_MARGIN == 3
    assert fpv1.DEFAULT_DENSITY == 20.0


def test_synthetic_vector_reproduces_exactly():
    hashes, offsets = fpv1.extract_landmarks(_synthetic_pcm())
    assert len(hashes) == SYNTHETIC_COUNT
    assert [int(x) for x in hashes[:16]] == SYNTHETIC_FIRST_HASHES
    blob = fpv1.encode_blob(hashes, offsets)
    assert hashlib.sha256(blob).hexdigest() == SYNTHETIC_BLOB_SHA256
    h2, o2 = fpv1.decode_blob(blob)
    assert np.array_equal(hashes, h2) and np.array_equal(offsets, o2)


def test_synthetic_matches_itself_and_noise_does_not():
    pcm = _synthetic_pcm()
    hashes, offsets = fpv1.extract_landmarks(pcm)
    index = fpv1.build_index({1: (hashes, offsets)})
    rng = np.random.default_rng(3)
    start = fpv1.SAMPLE_RATE
    clip = pcm[start:start + 4 * fpv1.SAMPLE_RATE] + 0.02 * rng.standard_normal(4 * fpv1.SAMPLE_RATE)
    qh, qo = fpv1.extract_landmarks(clip.astype(np.float32))
    res = fpv1.match(index, qh, qo)
    assert res.track_id == 1 and res.score >= fpv1.MIN_SCORE and res.margin >= fpv1.MIN_MARGIN
    nh, no = fpv1.extract_landmarks(rng.standard_normal(fpv1.SAMPLE_RATE * 4).astype(np.float32))
    assert fpv1.match(index, nh, no).track_id is None


def _check_vector(track, hashes, offsets):
    blob = fpv1.encode_blob(hashes, offsets)
    assert len(hashes) == track["landmark_count"], track["file"]
    assert len(blob) == track["blob_bytes"], track["file"]
    assert fpv1.blob_digest(blob) == track["blob_digest_fnv1a64"], track["file"]
    assert [int(x) for x in hashes[:32]] == track["first_hashes"], track["file"]
    assert [int(x) for x in offsets[:32]] == track["first_offsets"], track["file"]


def test_p0_test_vectors_reproduce():
    """every track in the shared vectors, reproduced the way the vectors
    were made (make_test_vectors.py): the demo tracks end to end from
    their files, and all six from the battery's cached candidate peaks
    (the FMA library fingerprints were capped, so their vectors are
    statements about the cached peaks, not the full files)."""
    root = Path(os.environ.get("HEAR_P0_DIR") or Path.home() / "workspace" / "hear-build" / "p0")
    vectors = root / "test_vectors.json"
    manifest = root / "manifest.json"
    if not vectors.is_file() or not manifest.is_file():
        pytest.skip("the P0 corpus is not on this machine")
    data = json.loads(vectors.read_text())
    entries = {Path(e["path"]).name: e for e in json.loads(manifest.read_text())["library"]}
    for track in data["tracks"]:
        entry = entries[track["file"]]
        cache = root / "cache_lib" / f"{entry['id']:04d}.npz"
        if not cache.is_file():
            pytest.skip("the P0 peak cache is not on this machine")
        z = np.load(cache)
        fb, fi = fpv1.select_peaks((z["fb"], z["fi"], z["mags"], z["thresh"]),
                                   int(z["n_frames"]), density=data["density_peaks_per_sec"])
        hashes, offsets = fpv1.landmarks_from_peaks(fb, fi)
        _check_vector(track, hashes, offsets)
        if entry["source"] == "demo":
            full_hashes, full_offsets = fpv1.extract_file(entry["path"])
            _check_vector(track, full_hashes, full_offsets)


@pytest.mark.parametrize("frames", [10, 11, 30, 1319, 1320, 1321, 1331, 1332, 2645, 3000])
def test_a_block_at_a_time_is_the_same_fingerprint(frames):
    """core/hear/extract.py keeps a two hour mix out of memory. it may not
    change a single landmark, wherever a block ends"""
    from core.hear import extract
    assert extract.BLOCK == 1320
    length = (frames - 1) * fpv1.HOP + fpv1.WINDOW + 7
    t = np.arange(length) / fpv1.SAMPLE_RATE
    noise = np.random.default_rng(frames).standard_normal(length)
    pcm = 0.4 * np.sin(2 * np.pi * (200 + 60 * np.sin(t * 3)) * t) * np.exp(-3 * (t % 0.5)) + 0.05 * noise
    raw = (pcm * 32000).clip(-32768, 32767).astype(np.int16)
    hashes, offsets = extract.landmarks(raw)
    if frames < 11:
        assert len(hashes) == 0      # the reference can't take one this short at all
        return
    want_h, want_o = fpv1.extract_landmarks(raw.astype(np.float32) / 32768.0)
    assert len(want_h) and np.array_equal(hashes, want_h) and np.array_equal(offsets, want_o)


def test_the_analysis_process_answers_with_the_same_blob(tmp_path):
    """one real file through ffmpeg, the way the job does it"""
    import base64
    import wave

    from core.analysis import features
    from core.hear import extract
    path = tmp_path / "song.wav"
    raw = (_synthetic_pcm() * 32767).clip(-32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fpv1.SAMPLE_RATE)
        w.writeframes(raw.tobytes())
    got = extract.analyze(str(path), runner=features._plain)
    hashes, offsets = fpv1.extract_landmarks(raw.astype(np.float32) / 32768.0)
    assert base64.b64decode(got["blob"]) == fpv1.encode_blob(hashes, offsets)
    assert got["landmarks"] == len(hashes) > 100
