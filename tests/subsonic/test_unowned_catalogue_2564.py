"""#2564: music apps see artists and albums you don't own (behind a switch),
read-only from the catalogue: search, artist pages, albums, top songs,
similar artists, stars. opening anything never touches the library."""

from __future__ import annotations

from contextlib import closing

import pytest

from core.subsonic import catalogue as C
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth


class FakeDeezer:
    calls: list = []

    def search_artists(self, q, limit=20):
        self.calls.append(("search_artists", q))
        return [{"id": 27, "name": "Daft Punk", "picture_xl": "https://img/dp.jpg"},
                {"id": 99, "name": "Known Artist", "picture_xl": None}]

    def search_albums(self, q, limit=20):
        return [{"id": 302, "title": "Discovery", "artist": {"id": 27, "name": "Daft Punk"},
                 "cover_xl": "https://img/disc.jpg", "release_date": "2001-03-12", "record_type": "album",
                 "nb_tracks": 2},
                {"id": 303, "title": "Owned Album", "artist": {"id": 99, "name": "Known Artist"}}]

    def get_artist_albums_list(self, artist_id, album_type="album,single"):
        if str(artist_id) == "99":
            return [{"id": 303, "title": "Owned Album", "artist": {"id": 99, "name": "Known Artist"}},
                    {"id": 304, "title": "New Single", "record_type": "single",
                     "release_date": "2025-05-01", "artist": {"id": 99, "name": "Known Artist"}}]
        return [{"id": 302, "title": "Discovery", "record_type": "album", "release_date": "2001-03-12",
                 "artist": {"id": 27, "name": "Daft Punk"}}]

    def get_album_tracks_raw(self, album_id):
        return [{"id": 1, "title": "One More Time", "artist": {"name": "Daft Punk"},
                 "track_position": 1, "disk_number": 1, "duration": 320},
                {"id": 2, "title": "Owned Song", "artist": {"name": "Known Artist"},
                 "track_position": 2, "disk_number": 1, "duration": 200}]

    def get_artist_top_tracks(self, artist_id, limit=10):
        return [{"id": 1, "title": "One More Time", "artist": {"name": "Daft Punk"},
                 "album": {"id": 302, "title": "Discovery", "cover_xl": None}, "duration": 320}]


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(C, "_client_factory", FakeDeezer)
    C._search_cache.clear()
    yield
    C._search_cache.clear()


ON = {"music_apps.on_the_fly_enabled": True, C.SWITCH: True}
_auths = {}


def _lib(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    a = s.artist("Known Artist")
    al = s.album(a, "Owned Album", year=2020)
    # the deezer track's length: a copy has to be the same song, not only its title (#2574)
    s.track(al, "Owned Song", n=1, duration=200000, path="/music/owned.flac")
    return mdb, a, al


def _get(mdb, cfg, method, data):
    if str(mdb.database_path) not in _auths:
        _auths[str(mdb.database_path)] = _make_auth(mdb)[1]
    app = _make_app(mdb, cfg)
    with app.test_client() as c:
        return c.post(f"/rest/{method}", data={**_auths[str(mdb.database_path)], **data}).get_json()["subsonic-response"]


def _lib2_counts(mdb):
    with closing(mdb._get_connection()) as conn:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                     for t in ("lib2_artists", "lib2_albums", "lib2_tracks"))


def test_off_by_default(tmp_path):
    mdb, _a, _al = _lib(tmp_path)
    r = _get(mdb, {"music_apps.on_the_fly_enabled": True}, "search3", {"query": "daft"})
    assert all(not x["id"].startswith("xar-") for x in r["searchResult3"].get("artist", []))


def test_search_adds_what_the_library_lacks(tmp_path):
    mdb, _a, _al = _lib(tmp_path)
    before = _lib2_counts(mdb)
    r = _get(mdb, ON, "search3", {"query": "daft punk"})["searchResult3"]
    names = [(x["name"], x["id"][:4]) for x in r["artist"]]
    assert ("Daft Punk", "xar-") in names
    assert all(n != ("Known Artist", "xar-") for n in names)        # the library has them
    albums = [(x["name"], x["id"][:4]) for x in r["album"]]
    assert ("Discovery", "xal-") in albums and ("Owned Album", "xal-") not in albums
    assert _lib2_counts(mdb) == before                              # browsing writes nothing


def test_an_unowned_artist_and_album_open_and_play(tmp_path):
    mdb, _a, _al = _lib(tmp_path)
    before = _lib2_counts(mdb)
    r = _get(mdb, ON, "search3", {"query": "daft punk"})["searchResult3"]
    xar = next(x["id"] for x in r["artist"] if x["name"] == "Daft Punk")
    page = _get(mdb, ON, "getArtist", {"id": xar})["artist"]
    assert page["name"] == "Daft Punk" and page["albumCount"] == 1
    disc = page["album"][0]
    assert disc["name"] == "Discovery" and disc["releaseTypes"] == ["Album"]
    assert disc["releaseDate"] == {"year": 2001, "month": 3, "day": 12} and disc["artistId"] == xar
    album = _get(mdb, ON, "getAlbum", {"id": disc["id"]})["album"]
    songs = [(s["title"], s["id"][:3]) for s in album["song"]]
    # a song you own plays from your copy, the rest on the fly, all in this album
    assert songs == [("One More Time", "otf"), ("Owned Song", "tr-")]
    # your copy's length for the one you own
    assert album["songCount"] == 2 and album["duration"] == 320 + 200
    otf = album["song"][0]
    assert otf["albumId"] == disc["id"]
    assert _get(mdb, ON, "getSong", {"id": otf["id"]})["song"]["albumId"] == disc["id"]
    assert _lib2_counts(mdb) == before


def test_a_library_artist_page_lists_what_you_dont_own(tmp_path):
    mdb, a, _al = _lib(tmp_path)
    with closing(mdb._get_connection()) as conn:
        conn.execute("UPDATE lib2_artists SET external_ids = '{\"deezer\": \"99\"}' WHERE id = ?", (a,))
        conn.commit()
    page = _get(mdb, ON, "getArtist", {"id": "ar-%d" % a})["artist"]
    names = [(x["name"], x["id"][:3]) for x in page["album"]]
    assert names == [("Owned Album", "al-"), ("New Single", "xal")]
    assert page["albumCount"] == 2
    # switch off: just yours
    off = _get(mdb, {"music_apps.on_the_fly_enabled": True}, "getArtist", {"id": "ar-%d" % a})["artist"]
    assert [x["name"] for x in off["album"]] == ["Owned Album"]


def test_top_songs_of_someone_you_dont_have(tmp_path):
    mdb, _a, _al = _lib(tmp_path)
    r = _get(mdb, ON, "getTopSongs", {"artist": "Daft Punk"})["topSongs"]
    assert [(s["title"], s["id"][:3]) for s in r["song"]] == [("One More Time", "otf")]
    assert r["song"][0]["albumId"].startswith("xal-")


def test_stars_are_favourites_only(tmp_path):
    mdb, _a, _al = _lib(tmp_path)
    r = _get(mdb, ON, "search3", {"query": "daft punk"})["searchResult3"]
    xal = next(x["id"] for x in r["album"] if x["name"] == "Discovery")
    _get(mdb, ON, "star", {"albumId": xal})
    starred = _get(mdb, ON, "getStarred2", {})["starred2"]
    assert [x["id"] for x in starred["album"]] == [xal]
    with closing(mdb._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM wishlist_tracks").fetchone()[0] == 0
    _get(mdb, ON, "unstar", {"albumId": xal})
    assert _get(mdb, ON, "getStarred2", {})["starred2"].get("album", []) == []


def test_ids_from_the_catalogue_answer_not_found_when_switched_off(tmp_path):
    mdb, _a, _al = _lib(tmp_path)
    r = _get(mdb, ON, "search3", {"query": "daft punk"})["searchResult3"]
    xar = next(x["id"] for x in r["artist"] if x["name"] == "Daft Punk")
    off = _get(mdb, {"music_apps.on_the_fly_enabled": True}, "getArtist", {"id": xar})
    assert off["status"] == "failed" and off["error"]["code"] == 70
