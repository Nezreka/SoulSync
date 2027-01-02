"""two bands called ISAAK: the import took the one MusicBrainz lists first, and
its id and genres went into the file and onto the artist (#3216)."""

from __future__ import annotations

import pytest

from core.metadata import source as ms


class _MusicBrainz:
    """knows who made what, and takes the first of the name when it isn't told"""

    def __init__(self, who):
        self.who, self.asked = who, []

    def match_artist(self, name, owned_titles=None):
        self.asked.append((name, tuple(owned_titles or ())))
        mine = self.who.get(name)
        if not mine:
            return None
        for mbid, titles in mine.items():
            if set(owned_titles or ()) & titles:
                return {"mbid": mbid}
        return None if owned_titles else {"mbid": next(iter(mine))}


@pytest.fixture(autouse=True)
def _nothing_kept():
    ms.mb_artist_cache.clear()
    yield
    ms.mb_artist_cache.clear()


ISAAK = {"ISAAK": {"stoner": {"The Longer The Beard"}, "singer": {"Always on the run"}}}


def _resolve(service, **tags):
    got = ms._resolve_mb_artist(service, {"artist": "ISAAK", **tags}, "ISAAK")
    return got and got["mbid"]


def test_the_album_says_which_one():
    service = _MusicBrainz(ISAAK)
    assert _resolve(service, title="Something", album="Always on the run", album_artist="ISAAK") == "singer"
    assert _resolve(service, title="Something", album="The Longer The Beard", album_artist="ISAAK") == "stoner"


@pytest.mark.parametrize("album, album_artist", [
    ("Eurovision Song Contest Malm\u00f6 2024", "Various Artists"),     # somebody else's
    ("Greatest Hits", "ISAAK"),                                         # everybody has one
    ("ISAAK", "ISAAK"),
    ("", ""),
])
def test_the_song_says_it_where_the_album_cant(album, album_artist):
    service = _MusicBrainz(ISAAK)
    assert _resolve(service, title="Always on the run (feat. Somebody)", album=album,
                    album_artist=album_artist) == "singer"


def test_nobody_is_better_than_somebody_else():
    service = _MusicBrainz(ISAAK)
    assert _resolve(service, title="A new song", album="A new album", album_artist="ISAAK") is None


def test_with_nothing_to_go_by_it_is_asked_as_before():
    service = _MusicBrainz(ISAAK)
    assert _resolve(service) == "stoner" and service.asked == [("ISAAK", ())]


def test_an_album_is_asked_about_once():
    service = _MusicBrainz(ISAAK)
    for number in range(3):
        assert _resolve(service, title=f"Song {number}", album="Always on the run", album_artist="ISAAK") == "singer"
    assert len(service.asked) == 1
    # the other ISAAK's album isn't answered from it
    assert _resolve(service, title="Song", album="The Longer The Beard", album_artist="ISAAK") == "stoner"
