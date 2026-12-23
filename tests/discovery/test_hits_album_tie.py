"""A song whose source names no album (youtube, last.fm, listenbrainz, a text
list) scores the same on its own album and on every hits compilation. Whichever
the provider listed first was taken, so "Dracula" was filed under "Now That's
What I Call Music! 123"."""

from types import SimpleNamespace as NS

import pytest

from core.discovery import scoring
from core.discovery.album_pref import is_the_original_of, on_a_hits_album
from core.matching_engine import MusicMatchingEngine

NOW = ("Now That's What I Call Music! 123", None)


@pytest.fixture(autouse=True)
def _engine(monkeypatch):
    monkeypatch.setattr(scoring, "matching_engine", MusicMatchingEngine())


def copy(album, album_type=None, name="Dracula", duration_ms=205_000, artist="Tame Impala"):
    return NS(id=album, name=name, artists=[artist], album=album, album_type=album_type, duration_ms=duration_ms)


def picked(*results, duration_ms=0):
    match, _confidence, index = scoring._discovery_score_candidates("Dracula", "Tame Impala", duration_ms, list(results))
    assert results[index] is match
    return match.album


@pytest.mark.parametrize("hits", [NOW, ("Summer 2025", "compilation"), ("Tame Impala: Greatest Hits", "album"),
                                  ("The Very Best of Tame Impala", None), ("Top 40 2025", None)])
@pytest.mark.parametrize("own", [("Deadbeat", "album"), ("Dracula", "single")])
def test_the_songs_own_album_wins_a_tie_in_any_order(hits, own):
    assert picked(copy(*hits), copy(*own)) == own[0]
    assert picked(copy(*own), copy(*hits)) == own[0]


def test_a_better_score_still_wins():
    # the compilation has the length asked for, the album copy is another cut
    assert picked(copy(*NOW), copy("Deadbeat", "album", duration_ms=260_000), duration_ms=205_000) == NOW[0]
    assert picked(copy(*NOW), copy("Deadbeat", "album", name="Dracula (Live)")) == NOW[0]


@pytest.mark.parametrize("other", ["Live at Wembley", "MTV Unplugged", "Dracula Remixes", "Karaoke Party",
                                   "The Demos", "A Tribute to Tame Impala", ""])
def test_another_recordings_album_does_not_take_it_from_the_compilation(other):
    assert picked(copy(*NOW), copy(other, "album")) == NOW[0]


def test_between_two_albums_the_providers_order_stands():
    assert picked(copy("Deadbeat", "album"), copy("Dracula", "single")) == "Deadbeat"
    assert picked(copy("Dracula", "single"), copy("Deadbeat", "album")) == "Dracula"
    assert picked(copy(*NOW), copy("Top 40 2025")) == NOW[0]


def test_what_counts_as_a_hits_album():
    assert on_a_hits_album({"album": {"name": "Smash Hits"}}) and on_a_hits_album({"album_type": "compilation"})
    for name in ("The White Album", "Whitsun", "Bestial Devastation", "Nowhere", ""):
        assert not on_a_hits_album({"album": name}), name
    assert not is_the_original_of({"album": "Deadbeat"}, {"album": "Dracula"})
