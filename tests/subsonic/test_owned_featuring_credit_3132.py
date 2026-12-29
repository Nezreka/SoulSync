"""an owned song whose source writes the guest into the title (#3132)."""
from __future__ import annotations

import pytest

from core.subsonic import catalogue as C
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

ARTIST = {"id": 70, "name": "Aiobahn +81"}
SINGLE = {"id": 800, "title": "side by side (feat. FUWAMOCO)", "record_type": "single",
          "release_date": "2025-06-13", "artist": ARTIST}


def _track(i, title, seconds):
    return {"id": i, "title": title, "duration": seconds, "track_position": i - 70,
            "disk_number": 1, "artist": ARTIST,
            "album": {"id": 800, "title": SINGLE["title"]}}


class FakeDeezer:
    def search_artists(self, q, limit=20):
        return [ARTIST]

    def search_albums(self, q, limit=20):
        return [SINGLE]

    def get_artist_albums_list(self, artist_id, album_type="album,single"):
        return [SINGLE]

    def get_album_tracks_raw(self, album_id):
        return [_track(71, "side by side (feat. FUWAMOCO)", 300),
                _track(72, "side by side (feat. FUWAMOCO) (Video Edit)", 172),
                _track(73, "side by side (feat. FUWAMOCO) (Instrumental)", 300)]

    def get_artist_top_tracks(self, artist_id, limit=10):
        return [_track(71, "side by side (feat. FUWAMOCO)", 300),
                _track(72, "side by side (feat. FUWAMOCO) (Video Edit)", 172),
                _track(73, "side by side (feat. FUWAMOCO) (Instrumental)", 300)]


def song_search(q, limit):
    return [{"title": "side by side (feat. FUWAMOCO)", "artist": "Aiobahn +81",
             "album": SINGLE["title"], "duration_ms": 300000,
             "provider": "deezer", "provider_id": "71"},
            {"title": "side by side (feat. FUWAMOCO) (Video Edit)",
             "artist": "Aiobahn +81", "album": SINGLE["title"], "duration_ms": 172000,
             "provider": "deezer", "provider_id": "72"}]


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(C, "_client_factory", FakeDeezer)
    C._search_cache.clear()
    yield
    C._search_cache.clear()


def _setup(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    ai = s.artist("Aiobahn +81")
    s.track(s.album(ai, "side by side"), "side by side", n=1, duration=300000,
            path="/music/sbs.flac")
    _, auth = _make_auth(mdb)
    c = _make_app(mdb, {"music_apps.on_the_fly_enabled": True, C.SWITCH: True},
                  ext_search=song_search).test_client()

    def call(method, data):
        return c.post("/rest/" + method, data={**auth, **data}).get_json()["subsonic-response"]
    return call, ai


def test_owned_song_matches_source_title_with_a_guest_credit(tmp_path):
    call, ai = _setup(tmp_path)

    page = call("getArtist", {"id": "ar-%d" % ai})["artist"]["album"]
    single = next(a for a in page if a["id"].startswith("xal-"))
    songs = call("getAlbum", {"id": single["id"]})["album"]["song"]
    assert [(s["id"][:2], s["title"]) for s in songs] == [
        ("tr", "side by side"),
        ("ot", "side by side (feat. FUWAMOCO) (Video Edit)"),
        ("ot", "side by side (feat. FUWAMOCO) (Instrumental)"),
    ]


def test_top_songs_do_not_list_the_owned_song_again(tmp_path):
    call, ai = _setup(tmp_path)

    songs = call("getTopSongs", {"artist": "Aiobahn +81", "count": 5})["topSongs"]["song"]
    assert [(s["id"][:2], s["title"]) for s in songs] == [
        ("tr", "side by side"),
        ("ot", "side by side (feat. FUWAMOCO) (Video Edit)"),
        ("ot", "side by side (feat. FUWAMOCO) (Instrumental)"),
    ]


def test_search_does_not_list_the_owned_song_again(tmp_path):
    call, _ai = _setup(tmp_path)

    songs = call("search3", {"query": "side by side", "artistCount": 0,
                             "albumCount": 0})["searchResult3"]["song"]
    assert [(s["id"][:2], s["title"]) for s in songs] == [
        ("tr", "side by side"),
        ("ot", "side by side (feat. FUWAMOCO) (Video Edit)"),
    ]


def test_and_the_other_way_round_when_yours_has_the_guest_in_its_title(tmp_path):
    """your file is "side by side (feat. FUWAMOCO)", the source only says "side by side\""""
    from types import SimpleNamespace

    from api import subsonic as api
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    al = s.album(s.artist("Aiobahn +81"), "side by side")
    song = s.track(al, "side by side (feat. FUWAMOCO)", n=1, duration=300000, path="/music/a.flac")
    video = s.track(al, "side by side [ft. FUWAMOCO] (Video Edit)", n=2, duration=300500, path="/music/b.flac")
    s.track(al, "side by side forever", n=3, duration=300000, path="/music/c.flac")
    with mdb._get_connection() as conn:
        ctx = SimpleNamespace(conn=conn, lib=SimpleNamespace(_hidden=lambda *a: ""))

        def mine(title, artist="Aiobahn +81"):
            return api._owned_song_by_name(ctx, title, artist, 300000)
        assert mine("Side by Side") == song and mine("side by side (Video Edit)") == video
        assert mine("side by side (Instrumental)") is None and mine("side by side", "Somebody Else") is None
        assert mine("side by side", "Aiobahn +81 & FUWAMOCO") == song
