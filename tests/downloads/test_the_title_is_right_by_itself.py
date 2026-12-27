"""The right artist and the right length made up for a wrong title: three
parts artist and one part length are 0.40, so a title that shares a third of its
letters with the wanted one reached the 0.60 a store's song needs."""

import pytest

from core.downloads import validation
from core.matching_engine import MusicMatchingEngine
from tests.downloads.test_downloads_validation import _Candidate, _Track

ENGINE = MusicMatchingEngine()


def _find(monkeypatch, wanted, *candidates, source="deezer_dl", album=None):
    monkeypatch.setattr(validation, "matching_engine", ENGINE)
    monkeypatch.setattr(validation, "_artist_aliases", lambda _name: [])
    track = _Track(duration_ms=200_000, name=wanted, artists=("Nova Vale",))
    track.album = album
    rows = [_Candidate(username=source, duration=201_000, title=title, artist="Nova Vale") for title in candidates]
    why = {}
    kept = validation._score_streaming_candidates(rows, track, why)
    return [row.title for row in kept], {row.title: said for row, said in why.values()}


@pytest.mark.parametrize("wanted, found", [
    ("The Machine", "Fatal Attraction"),
    ("Strangers in Lisbon", "Man on the Stairs (Remastered Version)"),
    ("A Winter Garden", "Dinner in the Garage"),
    ("Paper Lanterns", "Paper Lanterns, Part 2"),
    ("Paper Lanterns", "Paper Lanterns 2"),
])
@pytest.mark.parametrize("source", ["deezer_dl", "hifi", "tidal", "youtube", "soundcloud"])
def test_another_song_of_the_artist_as_long_is_not_fetched(monkeypatch, source, wanted, found):
    assert _find(monkeypatch, wanted, found, source=source)[0] == []


def test_it_is_said_why(monkeypatch):
    kept, why = _find(monkeypatch, "The Machine", "Fatal Attraction", "The Machine")
    assert kept == ["The Machine"]
    assert "Fatal Attraction" in str(why["Fatal Attraction"]) and "match_weak" in str(why["Fatal Attraction"])


@pytest.mark.parametrize("wanted, found", [
    ("Glass Harbour - Synthwave", "Glass Harbour (Synthwave)"),
    ("Glass - Instrumental - Ultra Slowed", "Glass (Instrumental - Ultra Slowed)"),
    ("Glass featuring someone else", "Glass"),
    ("Harbour", "Nova Vale: Harbour"),
    ("Don't Stop..Paper Boats", "Paper Boats"),
    ("Paper Lanterns (Pt. 1)", "Paper Lanterns"),
    ("Paper Lanterns", "Paper Lantern"),
])
def test_the_song_spelled_another_way_still_is(monkeypatch, wanted, found):
    assert ENGINE.title_is_the_song(wanted, found, "Nova Vale")


def test_a_release_that_is_named_after_its_album_still_is_found(monkeypatch):
    """usenet, torrent and lidarr sell the album, its name is no song's"""
    kept, _ = _find(monkeypatch, "The Machine", "Winter Garden", source="lidarr", album="Winter Garden")
    assert kept == ["Winter Garden"]
