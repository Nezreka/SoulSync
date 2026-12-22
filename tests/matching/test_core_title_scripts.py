"""The strict title comparison keeps the letters of every script: stripped to
a-z0-9, different Japanese, Chinese or Korean songs were one and the same."""

import unicodedata

import pytest

from core.matching_engine import MusicMatchingEngine

engine = MusicMatchingEngine()


def score(wanted, found, wanted_s=240, found_s=240):
    return engine.score_track_match(wanted, ["Artist"], wanted_s * 1000, found, ["Artist"], found_s * 1000)


@pytest.mark.parametrize("wanted,found", [
    ("魔法少女A", "別の歌A"),
    ("愛 2", "恋 2"),
    ("さくら (Remix)", "うみ (Remix)"),
    ("사랑 1", "이별 1"),
    ("夜 (Live)", "朝 (Live)"),
])
def test_different_songs_have_different_cores(wanted, found):
    assert engine.get_core_string(wanted) != engine.get_core_string(found)
    confidence, how = score(wanted, found)
    assert how != "core_title_match"
    assert confidence < 0.9


@pytest.mark.parametrize("wanted,found", [
    ("魔法少女A", "別の歌A"),
    ("さくら (Remix)", "うみ (Remix)"),
    ("夜 (Live)", "朝 (Live)"),
])
def test_and_they_do_not_pass_as_a_download(wanted, found):
    assert score(wanted, found)[0] < 0.60


@pytest.mark.parametrize("wanted,found", [
    ("魔法少女A", "魔法少女A"),
    ("さくら", "さくら!"),
    ("愛與夢", "爱与梦"),                                  # traditional and simplified
    ("ガール", unicodedata.normalize("NFD", "ガール")),        # the marks as characters of their own
    ("사랑", unicodedata.normalize("NFD", "사랑")),
    ("モミアゲ・2", "モミアゲ 2"),
    ("Déjà Vu", "deja vu"),
    ("Кукушка", "кукушка"),
    ("HUMBLE.", "Humble"),
])
def test_one_song_spelled_two_ways_still_shares_a_core(wanted, found):
    assert engine.get_core_string(wanted) == engine.get_core_string(found) != ""
    assert score(wanted, found)[1] == "core_title_match"


def test_latin_titles_keep_the_core_they_had():
    for title, core in [("Song 2", "song2"), ("A$AP", "aap"), ("Under_Pressure (feat. X)", "underpressurefeaturedx"),
                        ("99 Problems", "99problems"), ("!!!", "")]:
        assert engine.get_core_string(title) == core
