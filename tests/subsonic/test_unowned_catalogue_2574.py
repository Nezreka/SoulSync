"""#2574, follow-up to #2564 (from the reporter's repro): owned non-ASCII
names aren't listed again, a same-title song on another album isn't "your
copy", and a searched song by an artist you don't have links its album."""

from __future__ import annotations

import pytest

from core.subsonic import catalogue as C
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth


class FakeDeezer:
    def search_artists(self, q, limit=20):
        return [{"id": 50, "name": "Дом"}, {"id": 51, "name": "花鳥風月"}, {"id": 52, "name": "Sigur Rós"},
                {"id": 99, "name": "Known Artist"}, {"id": 60, "name": "Daft Punk"}]

    def search_albums(self, q, limit=20):
        if "Discovery" in q:
            return [{"id": 900, "title": "Discovery (Live)", "artist": {"id": 60, "name": "Daft Punk"}},
                    {"id": 901, "title": "Discovery", "artist": {"id": 60, "name": "Daft Punk"}}]
        return [{"id": 500, "title": "Дом", "artist": {"id": 50, "name": "Дом"}},
                {"id": 510, "title": "花鳥風月", "artist": {"id": 51, "name": "花鳥風月"}},
                {"id": 520, "title": "Ágætis byrjun", "artist": {"id": 52, "name": "Sigur Rós"}}]

    def get_artist_albums_list(self, artist_id, album_type="album,single"):
        if str(artist_id) == "50":
            return [{"id": 500, "title": "Дом", "record_type": "album", "artist": {"id": 50, "name": "Дом"}}]
        return [{"id": 700, "title": "Other Album", "record_type": "album", "artist": {"id": 99, "name": "Known Artist"}}]

    def get_album_tracks_raw(self, album_id):
        return [{"id": 7, "title": "Intro", "artist": {"name": "Known Artist"},
                 "track_position": 1, "disk_number": 1, "duration": 60}]

    def get_artist_top_tracks(self, artist_id, limit=10):
        return []


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(C, "_client_factory", FakeDeezer)
    C._search_cache.clear()
    yield
    C._search_cache.clear()


ON = {"music_apps.on_the_fly_enabled": True, C.SWITCH: True}


def fake_song_search(q, limit):
    return [{"title": "One More Time", "artist": "Daft Punk", "album": "Discovery", "duration_ms": 320000,
             "provider": "deezer", "provider_id": "3135556"}]


def _setup(tmp_path, intro_ms=200000):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    dom = s.artist("Дом")
    s.track(s.album(dom, "Дом"), "Песня", n=1, path="/music/dom.flac")
    kf = s.artist("花鳥風月")
    s.track(s.album(kf, "花鳥風月"), "曲", n=1, path="/music/kf.flac")
    sr = s.artist("Sigur Rós")
    s.track(s.album(sr, "Ágætis byrjun"), "Svefn-g-englar", n=1, path="/music/sr.flac")
    ka = s.artist("Known Artist")
    s.track(s.album(ka, "Owned Album"), "Intro", n=1, duration=intro_ms, path="/music/intro.flac")
    _, auth = _make_auth(mdb)
    c = _make_app(mdb, ON, ext_search=fake_song_search).test_client()

    def call(method, data):
        return c.post("/rest/" + method, data={**auth, **data}).get_json()["subsonic-response"]
    return call, dom, ka


def test_owned_non_ascii_names_are_not_listed_again(tmp_path):
    call, dom, _ = _setup(tmp_path)
    r = call("search3", {"query": "Дом"})["searchResult3"]
    unowned_artists = {a["name"] for a in r["artist"] if a["id"].startswith("xar-")}
    unowned_albums = {a["name"] for a in r["album"] if a["id"].startswith("xal-")}
    assert not unowned_artists & {"Дом", "花鳥風月", "Sigur Rós"}
    assert not unowned_albums & {"Дом", "花鳥風月", "Ágætis byrjun"}
    assert "Daft Punk" in unowned_artists          # one you don't have still shows
    page = call("getArtist", {"id": "ar-%d" % dom})["artist"]["album"]
    assert [a["id"][:3] for a in page] == ["al-"]


def test_same_title_on_another_album_is_not_my_copy(tmp_path):
    call, _, ka = _setup(tmp_path)
    page = call("getArtist", {"id": "ar-%d" % ka})["artist"]["album"]
    other = next(a for a in page if a["id"].startswith("xal-"))
    song = call("getAlbum", {"id": other["id"]})["album"]["song"][0]
    assert song["title"] == "Intro" and song["id"].startswith("otf-")
    assert song.get("album") != "Owned Album" and song.get("duration") == 60


def test_the_same_song_within_tolerance_is_still_my_copy(tmp_path):
    call, _, ka = _setup(tmp_path, intro_ms=61000)
    page = call("getArtist", {"id": "ar-%d" % ka})["artist"]["album"]
    other = next(a for a in page if a["id"].startswith("xal-"))
    song = call("getAlbum", {"id": other["id"]})["album"]["song"][0]
    assert song["id"].startswith("tr-")


def test_searched_unowned_song_links_its_album_and_artist(tmp_path):
    call, _, _ = _setup(tmp_path)
    r = call("search3", {"query": "One More Time"})["searchResult3"]
    song = next(s for s in r["song"] if s["title"] == "One More Time")
    # the exact title, not the live album that came first
    album_id = song.get("albumId")
    assert album_id and album_id.startswith("xal-") and song.get("artistId", "").startswith("xar-")
    assert call("getAlbum", {"id": album_id})["album"]["name"] == "Discovery"
    full = call("getSong", {"id": song["id"]})["song"]
    assert full.get("albumId") == album_id


def test_a_name_that_folds_to_nothing_matches_nothing():
    assert C._norm("") == ""
    assert C._norm("!!!") != C._norm("???")


def test_album_info_for_an_unowned_album(tmp_path, monkeypatch):
    class FakeLastFM:
        def get_album_info(self, artist, album):
            return {"wiki": {"summary": "the notes"}, "url": "https://last.fm/x", "mbid": "m-1"}
    call, _, ka = _setup(tmp_path)
    page = call("getArtist", {"id": "ar-%d" % ka})["artist"]["album"]
    other = next(a for a in page if a["id"].startswith("xal-"))
    monkeypatch.setattr("core.lastfm_fallback.configured_client", lambda api_key=None: None)
    r = call("getAlbumInfo2", {"id": other["id"]})
    assert r["status"] == "ok" and "notes" not in r["albumInfo"]   # no key: still an answer
    C._search_cache.clear()
    monkeypatch.setattr("core.lastfm_fallback.configured_client", lambda api_key=None: FakeLastFM())
    info = call("getAlbumInfo", {"id": other["id"]})["albumInfo"]
    assert info["notes"] == "the notes" and info["lastFmUrl"] == "https://last.fm/x"
