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


def _without_wheel(monkeypatch, fn):
    with monkeypatch.context() as plain:
        plain.setattr(acc, "native", None)
        return fn()


def test_artist_keys_match_python_for_every_character(monkeypatch):
    """a mark folded in Python and not in Rust would give one act two keys"""
    from core.text.normalize import artist_name_key, credit_name_key

    chars = [chr(i) for i in range(0x3100)] + [chr(i) for i in range(0xD7F0, 0x10000)] + ["\U0001f98a"]
    names = [f"a{c}B , {c}" for c in chars] + [c for c in chars] + [
        "", " ", ",", ",,", " ,a", "a, ", "a,b", "a ,\t b", "Tyler,The Creator", "The The", "The",
        "alt\u2010J", "98\u00ba", "\u201cWeird Al\u201d", "Bj\u00f6rk", "\u738b\u83f2", "\u0130stanbul", "STRASSE\u00df",
        "a\udcff", None]
    rng = random.Random(41)
    names += ["".join(rng.choices(" ,,\t\x1f\xa0\u2019-aBTthe\u0301\u00e9", k=rng.randrange(14))) for _ in range(4000)]
    for key in (artist_name_key, credit_name_key):
        assert [key(n) for n in names] == _without_wheel(monkeypatch, lambda key=key: [key(n) for n in names])


def test_script_check_covers_exactly_its_ranges():
    from core.matching.script_compat import _NONLATIN_RANGES, has_strong_nonlatin

    for c in map(chr, range(0x20000)):
        assert has_strong_nonlatin("a" + c) == any(lo <= c <= hi for lo, hi in _NONLATIN_RANGES)
    assert not has_strong_nonlatin("") and not has_strong_nonlatin(None)


def test_bounded_ratio_decides_like_difflib(monkeypatch):
    from core.text.title_match import bounded_ratio

    rng = random.Random(77)
    names = ["", "a", "x" * 150] + ["".join(rng.choices("abc \u00e9", k=rng.randrange(12))) for _ in range(60)]
    for threshold in (0.5, 0.75, 0.85):
        def decide(threshold=threshold):
            alike = bounded_ratio(threshold)
            return [[(s := alike(a, b)) >= threshold and s for b in names] for a in names]
        expected = [[(s := SequenceMatcher(None, a, b).ratio()) >= threshold and s for b in names] for a in names]
        assert decide() == expected == _without_wheel(monkeypatch, decide)


def test_one_way_to_a_similarity_score():
    """a plain ``SequenceMatcher(None, a, b).ratio()`` is ``core.acceleration.ratio``:
    the same number, from the kernel that is measured and tested here"""
    from pathlib import Path
    import re

    root = Path(__file__).resolve().parent.parent
    plain = re.compile(r"SequenceMatcher\(\s*None,[^()]*(?:\([^()]*(?:\([^()]*\)[^()]*)*\)[^()]*)*\)\s*\.ratio\(\)")
    files = [root / "web_server.py", *(f for d in ("core", "api", "services", "database") for f in (root / d).rglob("*.py"))]
    assert [str(f.relative_to(root)) for f in files
            if f.name != "acceleration.py" and plain.search(f.read_text(encoding="utf-8"))] == []


# ── the FLAC tag reader ──────────────────────────────────────────────────────

def _block(kind, data, last=False, size=None):
    return bytes([kind | (128 if last else 0)]) + (len(data) if size is None else size).to_bytes(3, "big") + data


def _comments(*items, tail=b""):
    out = (4).to_bytes(4, "little") + b"test" + len(items).to_bytes(4, "little")
    for item in items:
        item = item if isinstance(item, bytes) else item.encode()
        out += len(item).to_bytes(4, "little") + item
    return out + tail


def _picture(data=b"\xff\xd8" * 40, claimed=None):
    be = lambda n: n.to_bytes(4, "big")  # noqa: E731
    return (be(3) + be(10) + b"image/jpeg" + be(3) + b"d\xc3\xa9" + be(1) * 4
            + be(len(data) if claimed is None else claimed) + data)


STREAM = bytes.fromhex("1000100000000000000a0ac442f0000158880000000000000000000000000000") + b"\0\0"
SONG = ("TITLE=One = Two", "Artist=A", "artist=B", "ALBUMARTIST=A", "ALBUM=X", "DATE=2001-02-03", "genre=Rock",
        "GENRE=Pop", "TRACKNUMBER=3/12", "discnumber=1", "DISCTOTAL=2", "BPM=120.5", "ISRC=USRC17607839", "LYRICS=",
        "REPLAYGAIN_TRACK_GAIN=-5.25 dB", "SPOTIFY_TRACK_ID=abc", "MUSICBRAINZ_TRACKID=x", "ARTISTS=A", "ARTISTS=B",
        "SOULSYNC_VERIFICATION=verified", "ORIGINALYEAR=1999", "comment=\u738b\u83f2")
AUDIO = b"\xff\xf8" + bytes(400)
GOOD = {
    "plain": _block(0, STREAM) + _block(4, _comments(*SONG), True),
    "pictures": _block(0, STREAM) + _block(6, _picture()) + _block(4, _comments(*SONG)) + _block(6, _picture(b"")) + _block(1, bytes(64), True),
    "seek table": _block(0, STREAM) + _block(3, bytes(36)) + _block(2, b"appl1234") + _block(4, _comments("title=T"), True),
    "no tags in it": _block(0, STREAM) + _block(4, _comments(), True),
}
ODD = {
    "no comments": _block(0, STREAM, True),
    "two comment blocks": _block(0, STREAM) + _block(4, _comments("title=1")) + _block(4, _comments("title=2"), True),
    "two seek tables": _block(0, STREAM) + _block(3, bytes(18)) * 2 + _block(4, _comments("title=1"), True),
    "not utf-8": _block(0, STREAM) + _block(4, _comments(b"title=\xff\xfe"), True),
    "no equals sign": _block(0, STREAM) + _block(4, _comments("title"), True),
    "bad key": _block(0, STREAM) + _block(4, _comments("t\u00e9=1", "=2", "a~=3", "title=T"), True),
    "bytes after the comments": _block(0, STREAM) + _block(4, _comments("title=T", tail=bytes(8)), True),
    "comment size lies": _block(0, STREAM) + _block(4, _comments("title=T"), size=5) + _block(1, bytes(9), True),
    "picture size lies": _block(0, STREAM) + _block(6, _picture(), size=77) + _block(4, _comments("title=T"), True),
    "picture data too long": _block(0, STREAM) + _block(6, _picture(claimed=9999)) + _block(4, _comments("title=T"), True),
    "huge picture lengths": _block(0, STREAM) + _block(6, b"\xff" * 80) + _block(4, _comments("title=T"), True),
    "short stream": _block(0, STREAM[:20]) + _block(4, _comments("title=T"), True),
    "no sample rate": _block(0, STREAM[:10] + bytes(24)) + _block(4, _comments("title=T"), True),
    "stream not first": _block(4, _comments("title=T")) + _block(0, STREAM, True),
    "unknown block": _block(0, STREAM) + _block(90, b"zz") + _block(4, _comments("title=T"), True),
    "never ends": _block(0, STREAM) + _block(4, _comments("title=T")),
}


def _flac(tmp_path, body):
    path = tmp_path / "song.flac"
    path.write_bytes(b"fLaC" + body + AUDIO)
    return str(path)


@pytest.mark.parametrize("name", [*GOOD, *ODD])
def test_flac_tags_match_mutagen(tmp_path, monkeypatch, name):
    from core.tag_writer import read_file_tags

    path = _flac(tmp_path, {**GOOD, **ODD}[name])
    expected = _without_wheel(monkeypatch, lambda: read_file_tags(path))
    assert read_file_tags(path) == expected
    if name in GOOD:
        assert expected["error"] is None and expected["duration_ms"]


@needs_wheel
def test_flac_reader_only_takes_ordinary_files(tmp_path):
    read = getattr(acc.native, "flac_tags", None)
    if read is None:
        pytest.skip("a wheel from before the tag reader")
    for name, body in GOOD.items():
        assert read(_flac(tmp_path, body)) is not None, name
    for name, body in ODD.items():
        assert read(_flac(tmp_path, body)) is None, name
    path = tmp_path / "id3.flac"
    path.write_bytes(b"ID3\x04\0\0\0\0\0\0" + b"fLaC" + GOOD["plain"] + AUDIO)
    assert read(str(path)) is None and read(str(tmp_path / "missing.flac")) is None and read(str(tmp_path)) is None


def test_flac_tags_match_mutagen_for_a_file_cut_or_damaged_anywhere(tmp_path, monkeypatch):
    from core.tag_writer import read_file_tags

    whole = b"fLaC" + GOOD["pictures"] + AUDIO
    rng = random.Random(52)
    damaged = [whole[:cut] for cut in range(0, len(whole), 7)]
    for _ in range(400):
        body = bytearray(whole)
        for _ in range(rng.randrange(1, 4)):
            body[rng.randrange(len(whole) - len(AUDIO))] = rng.randrange(256)
        damaged.append(bytes(body))
    path = tmp_path / "damaged.flac"
    for body in damaged:
        path.write_bytes(body)
        expected = _without_wheel(monkeypatch, lambda: read_file_tags(str(path)))
        assert read_file_tags(str(path)) == expected
