"""an unowned album found by a search had no date, and the search wiped the one
it had (#3122). songs nobody played yet said mp3 at 192 (#3123). a search ended
at 50 songs (#3124). artist radio was that artist's top songs alone (#3125)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.deezer_client import DeezerClient, Track
from core.subsonic import catalogue as C
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

ON = {"music_apps.on_the_fly_enabled": True, C.SWITCH: True}
STARSET = {"id": 18, "name": "STARSET"}


def _song(n, title, artist, artist_id, album_id):
    return {"id": n, "title": title, "duration": 200, "artist": {"id": artist_id, "name": artist},
            "album": {"id": album_id, "title": "%s album" % title}}


class FakeDeezer:
    asked: list = []
    radio = [_song(1, "Satellite", "STARSET", 18, 32), _song(2, "Doomed", "Bring Me The Horizon", 19, 33),
             _song(3, "Popular Monster", "Falling In Reverse", 20, 34)]

    def search_artists(self, q, limit=20):
        return [{**STARSET, "picture_xl": None}]

    def search_albums(self, q, limit=20):       # deezer's search sends no date
        return [{"id": 32, "title": "Vessels", "artist": STARSET, "record_type": "album", "nb_tracks": 1,
                 "release_date": ""}]

    def get_album_raw(self, album_id):
        self.asked.append(str(album_id))
        return {"id": int(album_id), "title": "Vessels", "artist": STARSET, "record_type": "album",
                "nb_tracks": 1, "release_date": "2017-01-20"}

    def get_album_tracks_raw(self, album_id):
        return [{"id": 1, "title": "Satellite", "artist": STARSET, "track_position": 1, "disk_number": 1,
                 "duration": 200}]

    def get_artist_top_tracks(self, artist_id, limit=10):
        return [_song(1, "Satellite", "STARSET", 18, 32), _song(4, "Monster", "STARSET", 18, 32)]

    def get_artist_radio(self, artist_id):
        return self.radio


@pytest.fixture
def apps(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "_client_factory", FakeDeezer)
    monkeypatch.setattr(FakeDeezer, "asked", [])
    C._search_cache.clear()
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    auth = _make_auth(mdb)[1]

    def call(method, data, ext_search=None):
        with _make_app(mdb, ON, ext_search=ext_search).test_client() as c:
            return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]
    yield SimpleNamespace(mdb=mdb, call=call)
    C._search_cache.clear()


def _vessels(mdb, **facts):
    return C._remember(mdb, "album", "32", name="Vessels", artist_name="STARSET", artist_provider_id="18", **facts)


def test_a_search_never_wipes_what_the_artists_page_stored(apps):
    _vessels(apps.mdb, release_date="2017-01-20", release_type="album", image_url="http://x/32.jpg")
    row = _vessels(apps.mdb, release_date="", release_type="", image_url="")
    assert (row["release_date"], row["release_type"], row["image_url"]) == ("2017-01-20", "album", "http://x/32.jpg")


def test_an_album_only_a_search_knows_gets_its_date_when_opened(apps):
    row = _vessels(apps.mdb, release_date="")
    album = apps.call("getAlbum", {"id": "xal-%d" % row["id"]})["album"]
    assert album["year"] == 2017 and album["releaseDate"] == {"year": 2017, "month": 1, "day": 20}
    assert album["song"][0]["year"] == 2017
    apps.call("getAlbum", {"id": "xal-%d" % row["id"]})
    assert FakeDeezer.asked == ["32"]                       # once, then it's stored


def test_a_page_of_songs_doesnt_ask_for_every_albums_date(apps):
    hits = lambda q, limit: [{"title": "Satellite", "artist": "STARSET", "album": "Vessels", "duration_ms": 200000,
                              "provider": "deezer", "provider_id": "1"}]
    found = apps.call("search3", {"query": "satellite", "songCount": 10, "albumCount": 0, "artistCount": 0},
                     ext_search=hits)["searchResult3"]["song"]
    assert found[0]["albumId"].startswith("xal-") and FakeDeezer.asked == []


def test_an_unplayed_song_says_what_it_will_most_likely_be(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    row = OTF.register_track(db, title="Satellite", artist="STARSET", album="Vessels", duration_ms=239000)
    song = OTF.to_subsonic_song(OTF.get_track(db, row["id"]))
    assert (song["suffix"], song["contentType"], song["bitRate"]) == ("m4a", "audio/mp4", 128)
    with db._get_connection() as conn:
        conn.execute("UPDATE subsonic_otf_tracks SET suffix='webm', bitrate=160 WHERE id=?", (row["id"],))
        conn.commit()
    song = OTF.to_subsonic_song(OTF.get_track(db, row["id"]))
    assert (song["suffix"], song["bitRate"]) == ("webm", 160)          # played: what it is


# ── more than 50 songs ────────────────────────────────────────────────────

@pytest.fixture
def sources(monkeypatch):
    """spotify answers 50 and has no pages; deezer has 180, the first 30 of
    them the same songs"""
    import core.metadata.registry as reg
    import core.search.sources as src
    asked = []

    def song(n):
        return Track(id=str(n), name="Demon %d" % n, artists=["Artist %d" % n], album="A", duration_ms=200000,
                     popularity=0)

    class Deezer:
        def search_tracks_from(self, q, start, limit=100):
            asked.append(("deezer", start))
            return [song(n) for n in range(20, 200)][start:start + limit]

    def search_kind(client, q, kind, source_name=None, prefer_free=False, limit=10):
        asked.append((source_name, limit))
        return [{"name": "Demon %d" % n, "artist": "Artist %d" % n, "id": "sp%d" % n, "duration_ms": 200000}
                for n in range(limit)]
    monkeypatch.setattr(src, "search_kind", search_kind)
    monkeypatch.setattr(reg, "get_primary_source", lambda: "spotify")
    monkeypatch.setattr(reg, "get_client_for_source", lambda s: Deezer() if s == "deezer" else object())
    return asked


def _page(apps, offset, count):
    r = apps.call("search3", {"query": "demon", "songOffset": offset, "songCount": count, "albumCount": 0,
                             "artistCount": 0}, ext_search=OTF.default_otf_search)["searchResult3"]
    return [s["title"] for s in r.get("song", [])]


def test_a_search_goes_on_past_50_and_its_pages_fit_together(apps, sources, monkeypatch):
    monkeypatch.setattr(C, "_client_factory", lambda: SimpleNamespace(search_albums=lambda *a, **k: []))
    everything = _page(apps, 0, 500)                         # how feishin counts a search
    assert everything == ["Demon %d" % n for n in range(200)]
    pages = [t for offset in range(0, 250, 50) for t in _page(apps, offset, 50)]
    assert pages == everything


def test_a_short_page_still_asks_one_source_once(apps, sources):
    assert len(OTF.default_otf_search("demon", 20)) == 30
    assert sources == [("spotify", 30)]


def test_a_slow_second_source_leaves_the_first_ones_songs(monkeypatch, sources):
    import threading

    import core.metadata.registry as reg
    hold = threading.Event()
    slow = SimpleNamespace(search_tracks_from=lambda *a: hold.wait(5) and [])
    monkeypatch.setattr(reg, "get_client_for_source", lambda s: slow if s == "deezer" else object())
    try:
        assert len(OTF.default_otf_search("demon", 500, timeout_s=0.5)) == 50
    finally:
        hold.set()


def test_deezer_is_asked_from_where_the_page_starts(monkeypatch):
    client, sent = DeezerClient.__new__(DeezerClient), []
    kept = {}
    cache = SimpleNamespace(get_search_results=lambda s, k, q, n: kept.get(q),
                            store_entities_bulk=lambda *a: None,
                            store_search_results=lambda s, k, q, n, ids: kept.setdefault(q, None))
    monkeypatch.setattr("core.deezer_client.get_metadata_cache", lambda: cache)
    monkeypatch.setattr(client, "_api_get", lambda path, params=None, **k: sent.append((path, params)) or {
        "data": [_song(7, "Demon", "A", 1, 2)]}, raising=False)
    assert [t.name for t in client.search_tracks_from("demon", 100)] == ["Demon"]
    client.search_tracks_from("demon", 0)
    assert sent == [("search/track", {"q": "demon", "limit": 100, "index": 100}),
                    ("search/track", {"q": "demon", "limit": 100})]
    assert len(kept) == 2                                   # a page never answers for another


# ── radio ─────────────────────────────────────────────────────────────────

def _radio(apps):
    xar = apps.call("search3", {"query": "starset", "songCount": 0})["searchResult3"]["artist"][0]["id"]
    songs = apps.call("getSimilarSongs2", {"id": xar, "count": 10})["similarSongs2"]["song"]
    return xar, songs


def test_radio_of_an_unowned_artist_plays_artists_like_them(apps):
    xar, songs = _radio(apps)
    assert [(s["title"], s["artist"]) for s in songs] == [
        ("Satellite", "STARSET"), ("Doomed", "Bring Me The Horizon"),
        ("Popular Monster", "Falling In Reverse"), ("Monster", "STARSET")]      # once each, theirs fill up
    assert songs[0]["artistId"] == xar and songs[1]["artistId"] not in (xar, None)


def test_radio_without_an_answer_is_their_own_songs(apps, monkeypatch):
    monkeypatch.setattr(FakeDeezer, "radio", [])
    assert [s["title"] for s in _radio(apps)[1]] == ["Satellite", "Monster"]
