"""#3162: an album you don't own has its genres, and its songs their guests.
fed deezer's own shapes: a list names an album's genre by number only, a
single's page names all of them and its artists, a song's guests are on the
song's own page."""

from __future__ import annotations

import time

import pytest

from core.deezer_client import Album, Artist, DeezerClient, failures_noted
from core.subsonic import catalogue as C
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

HOST = {"id": 71, "name": "Host Band", "type": "artist", "nb_album": 4}
GUEST = {"id": 72, "name": "Tom Guest", "type": "artist"}
REMIXER = {"id": 73, "name": "Trail Mixer", "type": "artist"}


def _named(*pairs):
    return {"data": [{"id": n, "name": name, "type": "genre"} for n, name in pairs]}


def _track(n, title, artist=HOST, **kw):
    return {"id": n, "title": title, "artist": artist, "duration": 200, "type": "track", **kw}


# what /artist/71/albums says: no artist, no track count, one genre's number
LISTED = [
    {"id": 1, "title": "Long One", "record_type": "album", "release_date": "2018-09-28", "genre_id": 152},
    {"id": 2, "title": "Duet", "record_type": "single", "release_date": "2025-08-13", "genre_id": 152},
    {"id": 3, "title": "Hidden (feat. Tom Guest)", "record_type": "single", "release_date": "2024-01-01", "genre_id": -1},
    {"id": 4, "title": "Three Mixes", "record_type": "single", "release_date": "2023-01-01", "genre_id": 65},
    {"id": 5, "title": "Alone", "record_type": "single", "release_date": "2022-01-01", "genre_id": 999999},
]
# /album/{id}: the songs have no place and no guests in it
PAGES = {
    1: {"genres": _named((152, "Rock")), "contributors": [HOST], "songs": [_track(11, "First"), _track(12, "Second")]},
    2: {"genres": _named((152, "Rock"), (464, "Metal")), "contributors": [HOST, GUEST, HOST], "songs": [_track(21, "Duet")]},
    3: {"genres": _named(), "contributors": [HOST], "songs": [_track(31, "Hidden (feat. Tom Guest)")]},
    4: {"genres": _named((65, "Traditional Mexicano")), "contributors": [HOST, REMIXER],
        "songs": [_track(41, "Mix A"), _track(42, "Mix B"), _track(43, "Mix C")]},
    5: {"genres": _named((132, "Pop")), "contributors": [HOST], "songs": [_track(51, "Alone")]},
}
GUESTS = {11: [HOST], 12: [HOST, REMIXER], 31: [HOST, GUEST], 42: [HOST, REMIXER]}


class Deezer:
    asked: list = []
    down: set = set()

    def search_artists(self, q, limit=20):
        self.asked.append(("artist", q))
        return [Artist.from_deezer_artist(HOST)] if "host" in q.lower() else []

    def search_albums(self, q, limit=20):
        return [Album.from_deezer_album({**a, "artist": HOST}) for a in LISTED if a["title"].lower() in q.lower()]

    def get_artist_albums_list(self, artist_id, album_type="album,single", limit=200):
        return [Album.from_deezer_album(a) for a in LISTED]

    def get_album_raw(self, album_id):
        self.asked.append(("album", int(album_id)))
        if "album" in self.down:
            from core import deezer_client
            deezer_client._note_failure(f"album/{album_id}", "status 503")
            return None
        page = dict(PAGES[int(album_id)])
        songs = page.pop("songs")
        return {**next(a for a in LISTED if a["id"] == int(album_id)), "artist": HOST, "nb_tracks": len(songs),
                "tracks": {"data": songs}, **page}

    def get_album_tracks_raw(self, album_id):
        self.asked.append(("tracks", int(album_id)))
        return [{**t, "track_position": n, "disk_number": 1} for n, t in enumerate(PAGES[int(album_id)]["songs"], 1)]

    def get_track_raw(self, track_id):
        self.asked.append(("song", int(track_id)))
        people = GUESTS.get(int(track_id), [HOST])
        return {"id": int(track_id), "title": "x", "artist": HOST, "contributors": people}


@pytest.fixture(autouse=True)
def deezer(monkeypatch):
    def reset():
        with C._cache_lock:
            C._search_cache.clear()
            C._inflight.clear()
    monkeypatch.setattr(C, "_client_factory", Deezer)
    Deezer.asked, Deezer.down = [], set()
    reset()
    yield Deezer
    reset()


@pytest.fixture()
def rig(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    s.track(s.album(s.artist("Somebody Else"), "Owned"), "Owned Song", path="/music/o.flac")
    auth = _make_auth(mdb)[1]
    app = _make_app(mdb, {"music_apps.on_the_fly_enabled": True, C.SWITCH: True})

    def call(method, headers=None, **data):
        with app.test_client() as c:
            return c.post(f"/rest/{method}", data={**auth, **data}, headers=headers).get_json()["subsonic-response"]

    artist = next(a for a in call("search3", query="host")["searchResult3"]["artist"] if a["name"] == "Host Band")
    page = {a["name"]: a for a in call("getArtist", id=artist["id"])["artist"]["album"]}
    Deezer.asked.clear()
    return mdb, call, page, artist["id"], s


def _wait(until):
    end = time.time() + 5
    while time.time() < end:
        if until():
            return True
        time.sleep(0.02)
    return False


# ── genres ──────────────────────────────────────────────────────────────────

def test_the_artists_page_says_every_albums_genre_without_asking_for_it(rig):
    _mdb, _call, page, _aid, _s = rig
    assert {n: a.get("genre") for n, a in page.items()} == {
        "Long One": "Rock", "Duet": "Rock", "Three Mixes": "Traditional Mexicano",
        "Hidden (feat. Tom Guest)": None, "Alone": None}      # -1 is none, and a number nobody named isn't a genre
    assert page["Long One"]["genres"] == [{"name": "Rock"}]


def test_an_albums_songs_have_its_genre_and_cost_one_call(rig, deezer):
    _mdb, call, page, _aid, _s = rig
    album = call("getAlbum", id=page["Long One"]["id"])["album"]
    assert album["genre"] == "Rock" and [s["genre"] for s in album["song"]] == ["Rock", "Rock"]
    assert album["song"][0]["genres"] == [{"name": "Rock"}]
    assert deezer.asked == [("tracks", 1)], "the page doesn't say a song's disc, the tracklist does"
    song = call("getSong", id=album["song"][0]["id"])["song"]
    assert song["genre"] == "Rock"


def test_a_singles_own_page_has_them_all(rig, deezer):
    _mdb, call, page, aid, _s = rig
    album = call("getAlbum", id=page["Duet"]["id"])["album"]
    assert album["genres"] == [{"name": "Rock"}, {"name": "Metal"}] == album["song"][0]["genres"]
    assert album["songCount"] == 1 and album["duration"] == 200
    assert deezer.asked == [("album", 2)], "one call, like its tracklist was"
    again = {a["name"]: a for a in call("getArtist", id=aid)["artist"]["album"]}
    assert again["Duet"]["genres"] == [{"name": "Rock"}, {"name": "Metal"}], "the list's one number doesn't take them back"


def test_a_table_from_before_gets_the_columns(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE subsonic_catalogue (id INTEGER PRIMARY KEY, kind TEXT, album_count INTEGER)")
    C.ensure_table(conn)
    C.ensure_table(conn)
    assert {"genre_id", "genres"} <= {r[1] for r in conn.execute("PRAGMA table_info(subsonic_catalogue)")}


# ── guests ──────────────────────────────────────────────────────────────────

def _names(song):
    return [a["name"] for a in song.get("artists") or []]


def test_a_singles_song_credits_and_links_its_guest(rig, deezer):
    mdb, call, page, aid, _s = rig
    song = call("getAlbum", id=page["Duet"]["id"])["album"]["song"][0]
    assert _names(song) == ["Host Band", "Tom Guest"] and song["artist"] == "Host Band, Tom Guest"
    assert song["artists"][0]["id"] == aid == song["artistId"]
    assert not [a for a in deezer.asked if a[0] == "artist"], "known by id, no name to look up"
    guest = call("getArtist", id=song["artists"][1]["id"])["artist"]
    assert guest["name"] == "Tom Guest"
    assert C.find(mdb, "artist", 72)["name"] == "Tom Guest"


def test_a_guest_only_the_title_names_is_on_the_songs_page(rig, deezer):
    _mdb, call, page, _aid, _s = rig
    song = call("getAlbum", id=page["Hidden (feat. Tom Guest)"]["id"])["album"]["song"][0]
    assert _names(song) == ["Host Band", "Tom Guest"]
    assert deezer.asked == [("album", 3), ("song", 31)]


def test_a_single_with_more_songs_doesnt_credit_its_artists_on_each(rig):
    _mdb, call, page, _aid, _s = rig
    songs = call("getAlbum", id=page["Three Mixes"]["id"])["album"]["song"]
    assert [(s["title"], s["track"], s["discNumber"]) for s in songs] == [("Mix A", 1, 1), ("Mix B", 2, 1), ("Mix C", 3, 1)]
    assert all(s["artist"] == "Host Band" and not s.get("artists") for s in songs)


def test_one_song_asked_for_learns_its_guests_and_asks_once(rig, deezer):
    mdb, call, page, _aid, _s = rig
    first, second = call("getAlbum", id=page["Long One"]["id"])["album"]["song"]
    deezer.asked.clear()
    song = call("getSong", id=second["id"])["song"]
    assert _names(song) == ["Host Band", "Trail Mixer"]
    assert song["artist"] == "Host Band", "the line an app has shown already stays"
    assert song["displayArtist"] == "Host Band, Trail Mixer"
    call("getSong", id=second["id"])
    call("getSong", id=first["id"])
    C._search_cache.clear()
    call("getSong", id=first["id"])
    assert deezer.asked == [("song", 12), ("song", 11)], "nobody else on it is an answer too"
    n = int(first["id"].split("-")[1])
    assert OTF.row_artists(OTF.get_track(mdb, n)) == ["Host Band"]
    # and the album lists it that way from then on
    assert _names(call("getAlbum", id=page["Long One"]["id"])["album"]["song"][1]) == ["Host Band", "Trail Mixer"]


def test_a_song_that_starts_learns_them_without_waiting(rig, deezer):
    from api import subsonic as S
    mdb, call, page, _aid, _s = rig
    second = call("getAlbum", id=page["Long One"]["id"])["album"]["song"][1]
    n = int(second["id"].split("-")[1])
    S._learn_artists_later(mdb, n)
    assert _wait(lambda: OTF.row_artists(OTF.get_track(mdb, n)) == ["Host Band", "Trail Mixer"])


def test_only_the_start_of_a_play_asks(rig, monkeypatch):
    from api import subsonic as S
    from core.subsonic import on_the_fly
    mdb, call, _page, _aid, _s = rig
    asked = []
    monkeypatch.setattr(S, "_learn_artists_later", lambda _db, n: asked.append(n))
    monkeypatch.setattr(on_the_fly, "fetch_audio", lambda *a, **k: None)
    row = on_the_fly.register_track(mdb, title="x", artist="A", provider="deezer", provider_id="11")
    call("stream", id=f"otf-{row['id']}")
    call("stream", id=f"otf-{row['id']}", headers={"Range": "bytes=90000-"})
    assert asked == [row["id"]]


def test_a_song_from_elsewhere_is_never_asked_about(rig, deezer):
    mdb, _call, _page, _aid, _s = rig
    for kw in ({"provider": "spotify", "provider_id": "abc"}, {}, {"provider": "deezer", "provider_id": "9",
                                                                   "artists": ["A", "B"]}):
        row = OTF.register_track(mdb, title="x", artist="A", **kw)
        assert OTF.learn_artists(mdb, row) == row
    assert deezer.asked == []


def test_a_guest_the_library_has_links_there(rig):
    _mdb, call, page, _aid, s = rig
    mine = s.artist("Tom Guest")
    s.track(s.album(mine, "Theirs"), "Song Of Theirs", path="/music/t.flac")
    song = call("getAlbum", id=page["Duet"]["id"])["album"]["song"][0]
    assert [a["id"] for a in song["artists"]][1] == f"ar-{mine}"


# ── when deezer doesn't answer ──────────────────────────────────────────────

def test_a_single_whose_page_fails_still_has_its_songs(rig, deezer):
    _mdb, call, page, _aid, _s = rig
    deezer.down = {"album"}
    album = call("getAlbum", id=page["Duet"]["id"])["album"]
    assert [s["title"] for s in album["song"]] == ["Duet"] and album["genre"] == "Rock"
    assert deezer.asked == [("album", 2), ("tracks", 2)]


def test_a_page_nobody_can_read_costs_no_songs(rig, monkeypatch):
    _mdb, call, page, _aid, _s = rig
    monkeypatch.setattr(Deezer, "get_album_raw", lambda self, n: {"tracks": {"data": ["?"]}, "nb_tracks": 1, "contributors": 5})
    album = call("getAlbum", id=page["Duet"]["id"])["album"]
    assert [s["title"] for s in album["song"]] == ["Duet"]


def test_a_page_that_leaves_songs_out_isnt_taken_for_the_tracklist(rig, deezer, monkeypatch):
    _mdb, call, page, _aid, _s = rig
    whole = Deezer.get_album_raw
    monkeypatch.setattr(Deezer, "get_album_raw", lambda self, n: {**whole(self, n), "nb_tracks": 30})
    assert len(call("getAlbum", id=page["Three Mixes"]["id"])["album"]["song"]) == 3
    assert deezer.asked[-1] == ("tracks", 4)


def test_the_client_says_when_a_songs_page_failed(monkeypatch):
    from types import SimpleNamespace

    from core import deezer_client

    def get(*_a, **_k):
        raise ConnectionError("away")
    stub = SimpleNamespace(session=SimpleNamespace(get=get), BASE_URL="https://deezer.invalid")
    monkeypatch.setattr(deezer_client, "get_metadata_cache",
                        lambda: SimpleNamespace(get_entity=lambda *a: None, store_entity=lambda *a: None))
    fn = getattr(DeezerClient.get_track_raw, "__wrapped__", DeezerClient.get_track_raw)
    with failures_noted() as failed:
        assert fn(stub, 12) is None
    assert failed == ["track/12: away"]
