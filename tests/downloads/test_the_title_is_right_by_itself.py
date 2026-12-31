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


@pytest.mark.parametrize("wanted, found", [
    ("Судно (Live at the Pier)", "Sudno (Live at the Pier)"),        # two alphabets: the letters say nothing
    ("Sudno (Live at the Pier)", "Судно (Live at the Pier Hotel)"),
    ("Paper Lanterns, Pt. 2", "Paper Lanterns (Part Two)"),
    ("Paper Lanterns", "02. Paper Lanterns"), ("Paper Lanterns", "02 Paper Lanterns"),
    ("Paper Lanterns", "Paper Lanterns 4K"), ("99 Lanterns", "99 Lanterns"),
    ("Pier Suite in C, Op. 7: III. Paper Lanterns", "Paper Lanterns"),
    ("Pier Suite in C, Op. 7: III. Paper Lanterns", "III. Paper Lanterns"),
])
def test_what_an_uploader_or_another_alphabet_writes_is_the_song_too(wanted, found):
    assert ENGINE.title_is_the_song(wanted, found, "Nova Vale")


@pytest.mark.parametrize("wanted, found", [
    ("Paper Lanterns, Pt. 2", "Paper Lanterns (Part Three)"),
    ("Paper Lanterns", "02. Glass Harbour"),
    ("Pier Suite in C, Op. 7: III. Paper Lanterns", "IV. Glass Harbour"),
])
def test_and_another_song_still_is_not(wanted, found):
    assert not ENGINE.title_is_the_song(wanted, found, "Nova Vale")


@pytest.mark.parametrize("video, channel, artist, title", [
    ("Painter (Double-Edged Sword)", "Nova Vale", "Nova Vale", "Painter (Double-Edged Sword)"),
    ("Pusher [From Tidewater: Original Score]", "Nova Vale", "Nova Vale", "Pusher [From Tidewater: Original Score]"),
    ("Semi-Charmed Harbour", "Nova Vale", "Nova Vale", "Semi-Charmed Harbour"),
    ("Va-L - 99 Lanterns", "x", "Va-L", "99 Lanterns"),
    ("Baby Vale-Paper Lanterns", "BabyValeVEVO", "Baby Vale", "Paper Lanterns"),
    ("Nova Vale - Paper Lanterns", "x", "Nova Vale", "Paper Lanterns"),
    ("Nova Vale–Paper Lanterns", "x", "Nova Vale", "Paper Lanterns"),
    ("Paper Lanterns by Nova Vale", "x", "Nova Vale", "Paper Lanterns"),
])
def test_a_video_title_is_split_where_the_artist_ends(video, channel, artist, title):
    """at a hyphen inside a word the song became "Edged Sword)\""""
    from core.youtube_client import YouTubeClient, YouTubeSearchResult
    row = YouTubeSearchResult("v", video, channel, 200, "", "", 0, "")
    assert (row.parsed_artist, row.parsed_title) == (artist, title)
    hit = YouTubeClient._youtube_to_track_result(
        YouTubeClient.__new__(YouTubeClient), {"id": "v", "title": video, "uploader": channel, "duration": 200})
    assert (hit.artist, hit.title) == (artist, title)
