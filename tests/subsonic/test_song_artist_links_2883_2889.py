"""#2883 and #2889: links from songs you don't own.

- a collab song lists each artist it credits, each one an app can open
- a song's link to an artist that was only wished for opens the catalogue page
- "(feat. X)" in only one of the two album titles still links the album
- a song whose album isn't in the catalogue still links its artist, when only
  one deezer artist has that name"""

from __future__ import annotations

import pytest

from core.deezer_client import Album, Artist
from core.subsonic import catalogue as C
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

COVER = {"cover_xl": "https://img/x.jpg", "cover_big": "https://img/b.jpg", "cover_medium": "https://img/m.jpg"}
BM = {"id": 7805012, "name": "BABYMETAL", "type": "artist"}
EC = {"id": 4040, "name": "Electric Callboy", "type": "artist"}
POPPY = {"id": 5050, "name": "Poppy", "type": "artist"}
AIO = {"id": 6060, "name": "Aiobahn +81", "type": "artist"}
DEMON = {"id": 6061, "name": "DEMONDICE", "type": "artist"}
ICWA = {"id": 6062, "name": "ItAllCanWait", "type": "artist"}
MIKE = {"id": 7070, "name": "Mike Klubnika", "type": "artist"}
TWIN_A = {"id": 8080, "name": "Junky", "type": "artist"}
TWIN_B = {"id": 8081, "name": "Junky", "type": "artist"}
ALBUMS = {
    "ratatata": [{"id": 1002, "title": "RATATATA", "artist": BM, "record_type": "single", "nb_tracks": 1, **COVER}],
    "from me to u": [{"id": 1003, "title": "from me to u", "artist": BM, "record_type": "single",
                      "nb_tracks": 1, **COVER}],
    "demon's shot": [
        {"id": 1004, "title": "DEMON'S SHOT", "artist": ICWA, "record_type": "single", "nb_tracks": 1, **COVER},
        {"id": 1005, "title": "DEMON'S SHOT (feat. DEMONDICE)", "artist": AIO, "record_type": "single",
         "nb_tracks": 1, **COVER}],
}


class Deezer:
    def search_artists(self, q, limit=20):
        hits = [a for a in (BM, EC, POPPY, AIO, DEMON, ICWA, MIKE, TWIN_A, TWIN_B)
                if a["name"].lower() == q.lower()]
        return [Artist.from_deezer_artist(a) for a in hits]

    def search_albums(self, q, limit=20):
        for key, albums in ALBUMS.items():
            if key in q.lower():
                return [Album.from_deezer_album(a) for a in albums]
        return []

    def get_artist_albums_list(self, artist_id, album_type="album,single", limit=200):
        mine = [a for albums in ALBUMS.values() for a in albums if a["artist"]["id"] == int(artist_id)]
        return [Album.from_deezer_album({**a, "release_date": "2024-01-01", "tracklist": "t"}) for a in mine]

    def get_album_tracks_raw(self, album_id):
        return []

    def get_album_raw(self, album_id):
        return None

    def get_artist_top_tracks(self, artist_id, limit=10):
        return []


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(C, "_client_factory", Deezer)
    with C._cache_lock:
        C._search_cache.clear()
        C._inflight.clear()
    yield
    with C._cache_lock:
        C._search_cache.clear()
        C._inflight.clear()


ON = {"music_apps.on_the_fly_enabled": True, C.SWITCH: True}


def _app(tmp_path, songs, wished=()):
    query = songs[0]["title"]
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    a = s.artist("Some Owned Artist")
    s.track(s.album(a, "Owned", year=2020), "Owned Song", n=1, duration=200000, path="/music/o.flac")
    for name in wished:
        # a wish made the row: no album, no file (#2883 point 2)
        s.artist(name)
    auth = _make_auth(mdb)[1]

    def ext(query, limit=20, **kw):
        return [dict(x, provider="deezer", provider_id=str(i + 9000)) for i, x in enumerate(songs)]

    app = _make_app(mdb, ON, ext_search=ext)

    def call(method, **data):
        with app.test_client() as c:
            return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]
    call.query = query
    return call


def _songs(call):
    return call("search3", query=call.query, artistCount=0, albumCount=0,
                songCount=50)["searchResult3"]["song"]


RATATATA = {"title": "RATATATA", "artist": "BABYMETAL, Electric Callboy",
            "artists": ["BABYMETAL", "Electric Callboy"], "album": "RATATATA", "duration_ms": 216000}


def test_a_collab_links_every_artist_it_credits(tmp_path):
    call = _app(tmp_path, [RATATATA])
    song = _songs(call)[0]
    assert [a["name"] for a in song["artists"]] == ["BABYMETAL", "Electric Callboy"]
    for entry in song["artists"]:
        assert call("getArtist", id=entry["id"])["artist"]["name"] == entry["name"]
    assert song["displayArtist"] == "BABYMETAL, Electric Callboy"


def test_a_credit_nobody_can_open_leaves_the_song_as_it_was(tmp_path):
    call = _app(tmp_path, [{**RATATATA, "artist": "BABYMETAL, Junky", "artists": ["BABYMETAL", "Junky"]}])
    song = _songs(call)[0]
    assert not song.get("artists")
    assert song["artist"] == "BABYMETAL, Junky"


def test_a_wished_for_artist_opens_the_catalogue_page(tmp_path):
    call = _app(tmp_path, [RATATATA], wished=["BABYMETAL"])
    song = _songs(call)[0]
    assert song["artistId"].startswith("ar-")
    page = call("getArtist", id=song["artistId"])
    assert page["status"] == "ok", page
    assert "RATATATA" in [a["name"] for a in page["artist"]["album"]]


def test_feat_in_the_song_album_title_only_still_links(tmp_path):
    call = _app(tmp_path, [{"title": "from me to u (feat. Poppy)", "artist": "BABYMETAL, Poppy",
                            "artists": ["BABYMETAL", "Poppy"], "album": "from me to u (feat. Poppy)",
                            "duration_ms": 200000}])
    song = _songs(call)[0]
    assert song.get("albumId", "").startswith("xal-")
    assert call("getAlbum", id=song["albumId"])["album"]["name"] == "from me to u"


def test_feat_in_the_catalogue_title_only_still_links_and_a_namesake_doesnt(tmp_path):
    call = _app(tmp_path, [{"title": "DEMON'S SHOT", "artist": "Aiobahn +81, DEMONDICE",
                            "artists": ["Aiobahn +81", "DEMONDICE"], "album": "DEMON'S SHOT",
                            "duration_ms": 180000}])
    song = _songs(call)[0]
    album = call("getAlbum", id=song["albumId"])["album"]
    assert album["name"] == "DEMON'S SHOT (feat. DEMONDICE)" and album["artist"] == "Aiobahn +81"


def test_no_album_in_the_catalogue_still_links_the_artist(tmp_path):
    call = _app(tmp_path, [{"title": "BUCKSHOT ROULETTE", "artist": "Mike Klubnika",
                            "album": "BUCKSHOT ROULETTE", "duration_ms": 190000}])
    song = _songs(call)[0]
    assert not song.get("albumId")
    assert song["artistId"].startswith("xar-")
    assert call("getArtist", id=song["artistId"])["artist"]["name"] == "Mike Klubnika"


def test_two_deezer_artists_of_one_name_link_nothing(tmp_path):
    call = _app(tmp_path, [{"title": "Some Song", "artist": "Junky", "album": "Nowhere",
                            "duration_ms": 190000}])
    assert not _songs(call)[0].get("artistId")
