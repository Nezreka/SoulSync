"""#2866: music apps on an artist you don't own. Artist Radio answered "Item
not found", songs first met in Top songs never got their track number back
from the album page, and playlist songs never linked to the album a search
had already linked them to."""

from __future__ import annotations

import pytest

from core.subsonic import catalogue as C
from database.music_database import MusicDatabase
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

VESSELS = [("Satellite", 2), ("Monster", 13), ("The Order", 1)]


class FakeDeezer:
    def search_artists(self, q, limit=20):
        return [{"id": 18, "name": "STARSET", "picture_xl": None}]

    def search_albums(self, q, limit=20):
        return [{"id": 32, "title": "Vessels", "artist": {"id": 18, "name": "STARSET"},
                 "record_type": "album", "release_date": "2017-01-20", "nb_tracks": 3}]

    def get_artist_albums_list(self, artist_id, album_type="album,single"):
        return [{"id": 32, "title": "Vessels", "record_type": "album", "release_date": "2017-01-20",
                 "artist": {"id": 18, "name": "STARSET"}, "nb_tracks": 3}]

    def get_album_tracks_raw(self, album_id):
        return [{"id": 100 + n, "title": t, "artist": {"name": "STARSET"},
                 "track_position": n, "disk_number": 1, "duration": 250} for t, n in VESSELS]

    def get_artist_top_tracks(self, artist_id, limit=10):
        # the real client's shape: spotify-like, no release date, no position
        return [{"id": str(100 + n), "name": t, "artists": [{"id": "18", "name": "STARSET"}],
                 "album": {"id": "32", "name": "Vessels", "album_type": "album", "release_date": "",
                           "images": [], "total_tracks": 0, "artists": [{"name": "STARSET"}]},
                 "duration_ms": 250000, "track_number": None, "disc_number": 1}
                for t, n in VESSELS if t != "The Order"]


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(C, "_client_factory", FakeDeezer)
    C._search_cache.clear()
    yield
    C._search_cache.clear()


ON = {"music_apps.on_the_fly_enabled": True, C.SWITCH: True}


@pytest.fixture
def call(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    prof, auth = _make_auth(mdb)

    def _call(method, data, cfg=ON):
        app = _make_app(mdb, cfg)
        with app.test_client() as c:
            return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]
    _call.mdb = mdb
    _call.profile = prof
    return _call


def _artist_and_album(call):
    r = call("search3", {"query": "starset"})["searchResult3"]
    xar = next(a["id"] for a in r["artist"] if a["name"] == "STARSET")
    xal = next(a["id"] for a in r["album"] if a["name"] == "Vessels")
    return xar, xal


def test_top_songs_then_the_album_page_fill_in_track_numbers_and_year(call):
    xar, xal = _artist_and_album(call)
    top = call("getTopSongs", {"artist": "STARSET", "id": xar, "count": 50})["topSongs"]["song"]
    assert [(s["title"], s.get("year")) for s in top] == [("Satellite", 2017), ("Monster", 2017)]
    album = call("getAlbum", {"id": xal})["album"]["song"]
    assert [(s["title"], s.get("track"), s.get("discNumber")) for s in album] == [
        ("Satellite", 2, 1), ("Monster", 13, 1), ("The Order", 1, 1)]


def test_artist_and_album_radio_play_instead_of_failing(call):
    xar, xal = _artist_and_album(call)
    for seed in (xar, xal):
        r = call("getSimilarSongs2", {"id": seed, "count": 10})
        assert r["status"] == "ok", r
        assert [s["title"] for s in r["similarSongs2"]["song"]] == ["Satellite", "Monster"]


def test_catalogue_radio_with_the_switch_off_is_not_found(call):
    xar, _xal = _artist_and_album(call)
    r = call("getSimilarSongs2", {"id": xar}, cfg={"music_apps.on_the_fly_enabled": True})
    assert r["status"] == "failed" and r["error"]["code"] == 70


def test_a_playlist_song_links_to_the_album_search_linked_it_to(call):
    mdb = call.mdb
    prof = call.profile
    pid = mdb.mirror_playlist(source="listenbrainz", source_playlist_id="lb-weekly",
                              name="Weekly Exploration",
                              tracks=[{"track_name": "Monster", "artist_name": "STARSET",
                                       "album_name": "Vessels", "duration_ms": 250000,
                                       "source_track_id": "mbid-monster"}], profile_id=prof)
    xar, xal = _artist_and_album(call)
    call("getAlbum", {"id": xal})          # the album page links its songs
    lists = call("getPlaylists", {})["playlists"]["playlist"]
    pl = next(p for p in lists if p["name"] == "Weekly Exploration")
    entry = call("getPlaylist", {"id": pl["id"]})["playlist"]["entry"]
    assert pid and [(e["title"], e.get("albumId")) for e in entry] == [("Monster", xal)]
