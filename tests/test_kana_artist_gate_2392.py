"""Tests for #2392: the Soulseek artist gate accepts kana-filed artist folders for a romanized artist."""

from types import SimpleNamespace

from core.matching_engine import MusicMatchingEngine, _romanize_kana_only


def _track(name: str, artists: list):
    return SimpleNamespace(
        id="t1", name=name, artists=artists, album="", duration_ms=180_000,
        track_number=1, disc_number=1, popularity=0, isrc=None,
    )


def _slskd(filename: str):
    return SimpleNamespace(
        filename=filename, size=30_000_000, bitrate=900, duration=180_000,
        username="peer1", quality="flac", title_score=0.0,
    )


def test_romanize_kana_only_transliterates_kana():
    assert _romanize_kana_only("ぬぬぬぬ") == "nunununu"
    assert _romanize_kana_only("ずんだもん") == "zundamon"


def test_romanize_kana_only_leaves_kanji_alone():
    assert _romanize_kana_only("彩糸乃七") is None
    assert _romanize_kana_only("ずんだ彩") is None
    assert _romanize_kana_only("Nunu") is None


def test_kana_artist_folder_passes_gate_for_romanized_artist():
    engine = MusicMatchingEngine()
    sp = _track("Song Title", ["nunununu"])
    cand = _slskd(r"navidrome\ぬぬぬぬ\Album\01 Song Title.flac")
    assert engine.calculate_slskd_match_confidence(sp, cand) >= 0.75
    assert cand.artist_score == 1.0


def test_kana_metadata_artist_matches_romanized_folder():
    engine = MusicMatchingEngine()
    sp = _track("Song Title", ["ぬぬぬぬ"])
    cand = _slskd(r"music\nunununu\Album\01 Song Title.flac")
    assert engine.calculate_slskd_match_confidence(sp, cand) >= 0.75


def test_kanji_artist_folder_is_not_transliterated_into_a_match():
    engine = MusicMatchingEngine()
    sp = _track("Song Title", ["Cai Mi Nai Qi"])
    cand = _slskd(r"music\彩糸乃七\Album\01 Song Title.flac")
    assert engine.calculate_slskd_match_confidence(sp, cand) == 0.0


def test_unrelated_kana_artist_is_not_an_exact_match():
    engine = MusicMatchingEngine()
    sp = _track("Song Title", ["Metallica"])
    cand = _slskd(r"music\ずんだもん\Album\01 Song Title.flac")
    engine.calculate_slskd_match_confidence(sp, cand)
    assert cand.artist_score < 0.5
