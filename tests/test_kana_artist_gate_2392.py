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
    # refused outright: only the share folder "music" was a bit like "metallica"
    assert engine.calculate_slskd_match_confidence(sp, cand) == 0.0


# The scorer is only the first gate: the final artist check in
# core/downloads/validation.py has to read the same kana folder the same way.

import pytest  # noqa: E402

from core.downloads import validation  # noqa: E402


class _Soulseek:
    def filter_results_by_quality_preference(self, results, profile_id=None):
        return list(results)


class _Orchestrator:
    def client(self, name):
        return _Soulseek()


@pytest.fixture()
def gate(monkeypatch):
    monkeypatch.setattr(validation, "matching_engine", MusicMatchingEngine())
    monkeypatch.setattr(validation, "download_orchestrator", _Orchestrator())
    monkeypatch.setattr(validation, "_artist_aliases", lambda name: [])
    return validation


def _row(filename: str):
    row = _slskd(filename)
    row.quality_score = 0.5
    row.queue_length = 0
    row.free_upload_slots = 1
    row.upload_speed = 1_000_000
    return row


def test_final_gate_keeps_a_kana_folder_for_a_romanized_artist(gate):
    row = _row(r"navidrome\ぬぬぬぬ\Album\01 Song Title.flac")
    ((_, decision),) = validation.evaluate_candidates([row], _track("Song Title", ["nunununu"]), "q")
    assert decision.accepted, decision


def test_final_gate_keeps_a_kana_folder_when_the_alias_is_the_same_kana(gate, monkeypatch):
    monkeypatch.setattr(validation, "_artist_aliases", lambda name: ["ぬぬぬぬ"])
    row = _row(r"navidrome\ぬぬぬぬ\Album\01 Song Title.flac")
    ((_, decision),) = validation.evaluate_candidates([row], _track("Song Title", ["nunununu"]), "q")
    assert decision.accepted, decision


def test_final_gate_keeps_a_romaji_folder_for_a_kana_artist(gate):
    row = _row(r"music\nunununu\Album\01 Song Title.flac")
    ((_, decision),) = validation.evaluate_candidates([row], _track("Song Title", ["ぬぬぬぬ"]), "q")
    assert decision.accepted, decision


def test_final_gate_still_refuses_an_unrelated_kana_folder(gate):
    row = _row(r"music\ずんだもん\Album\01 Song Title.flac")
    ((_, decision),) = validation.evaluate_candidates([row], _track("Song Title", ["nunununu"]), "q")
    assert not decision.accepted
