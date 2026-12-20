"""#2754, follow-up to #2564 / #2574: the catalogue fed what the REAL Deezer
client answers (its own converters on raw Deezer JSON), not hand-made dicts.
the #2564 fake answered raw dicts with "artist" and "duration", where the
client answers Album objects and spotify-shaped dicts, so these never showed:
"Unknown Artist" albums renaming their artist, 0:00 top songs credited to the
page's artist, collab songs with no album link, a timed-out call remembered
as "nothing found", an owned artist deezer spells another way, "0 albums"."""

from __future__ import annotations

import re
import time
from types import SimpleNamespace

import pytest

from core.deezer_client import Album, Artist, DeezerClient
from core.subsonic import catalogue as C
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

BM = {"id": 7805012, "name": "BABYMETAL", "picture_xl": "https://img/bm.jpg", "type": "artist", "nb_album": 31}
EC = {"id": 4040, "name": "Electric Callboy", "type": "artist"}
OTHER = {"id": 555, "name": "Other Band", "type": "artist"}
SAI = {"id": 145997502, "name": "Saishinonana", "type": "artist", "nb_album": 4}
COVER = {"cover_xl": "https://img/x.jpg", "cover_big": "https://img/b.jpg", "cover_medium": "https://img/m.jpg"}

# /artist/7805012/albums items carry no "artist" key (checked live 2026-12-13)
RAW_ARTIST_ALBUMS = [
    {"id": 1001, "title": "METAL GALAXY", "record_type": "album", "release_date": "2019-10-11",
     "type": "album", "tracklist": "t", **COVER},
    {"id": 1002, "title": "RATATATA", "record_type": "single", "release_date": "2024-05-23",
     "type": "album", "tracklist": "t", **COVER},
]
# /search/album items do carry the album artist
RAW_SEARCH_ALBUMS = [
    {"id": 1001, "title": "METAL GALAXY", "artist": BM, "record_type": "album", "nb_tracks": 14, **COVER},
    {"id": 1002, "title": "RATATATA", "artist": BM, "record_type": "single", "nb_tracks": 1, **COVER},
]
SAI_ALBUMS = [{"id": 3001, "title": "Owned EP", "artist": SAI, "record_type": "ep", "nb_tracks": 1, **COVER},
              {"id": 3002, "title": "Owned EP", "artist": OTHER, "record_type": "album", "nb_tracks": 12, **COVER}]
SAI_SECOND = [{"id": 3004, "title": "Second Single", "artist": SAI, "record_type": "single", "nb_tracks": 1,
               **COVER}]
STRANGER = {"id": 999, "name": "Stranger", "type": "artist"}
HOME = [{"id": 5001, "title": "Home", "artist": STRANGER, "record_type": "single", "nb_tracks": 1, **COVER}]
SAI_RELEASES = [{"id": 3001, "title": "Owned EP", "record_type": "ep", "release_date": "2021-01-01", **COVER},
                {"id": 3004, "title": "Second Single", "record_type": "single", "release_date": "2022-01-01",
                 **COVER},
                {"id": 3003, "title": "Drunker Tranquilizer", "record_type": "single",
                 "release_date": "2023-04-01", **COVER}]
# /artist/7805012/top items: the main artist, its contributors, its album, length in seconds
RAW_TOP = [
    {"id": 2001, "title": "RATATATA", "duration": 216, "artist": BM, "contributors": [BM, EC],
     "album": {"id": 1002, "title": "RATATATA", **COVER}},
    {"id": 2002, "title": "The End (feat. BABYMETAL)", "duration": 245, "artist": OTHER,
     "contributors": [OTHER, BM], "album": {"id": 1003, "title": "BEST OF", **COVER}},
]


class RealShapeDeezer:
    """the catalogue's client, answering with the real client's own shapes"""
    album_searches: list = []
    artist_searches: list = []

    def search_artists(self, q, limit=20):
        self.artist_searches.append(q)
        if "saishinonana" in q.lower() or "彩糸乃七" in q:
            return [Artist.from_deezer_artist(SAI)]
        if "babymetal" in q.lower():
            return [Artist.from_deezer_artist(BM)]
        return []

    def search_albums(self, q, limit=20):
        self.album_searches.append(q)
        if "owned ep" in q.lower():
            return [Album.from_deezer_album(a) for a in SAI_ALBUMS]
        if "second single" in q.lower():
            return [Album.from_deezer_album(a) for a in SAI_SECOND]
        if q.lower() == "home":
            return [Album.from_deezer_album(a) for a in HOME]
        if "babymetal" not in q.lower() and "ratatata" not in q.lower() and "metal" not in q.lower():
            return []
        return [Album.from_deezer_album(a) for a in RAW_SEARCH_ALBUMS]

    def get_artist_albums_list(self, artist_id, album_type="album,single", limit=200):
        raw = {str(SAI["id"]): SAI_RELEASES, str(BM["id"]): RAW_ARTIST_ALBUMS}.get(str(artist_id), [])
        return [Album.from_deezer_album(a) for a in raw]

    def get_album_tracks_raw(self, album_id):
        return [{"id": 2001, "title": "RATATATA", "artist": BM, "track_position": 1,
                 "disk_number": 1, "duration": 216}]

    def get_album_raw(self, album_id):
        return {"id": album_id, "title": "x", "artist": SAI} if str(album_id) == "3001" else None

    def get_artist_top_tracks(self, artist_id, limit=10):
        stub = SimpleNamespace(_api_get=lambda endpoint, params=None, **kw: {"data": RAW_TOP[:limit]})
        return DeezerClient.get_artist_top_tracks(stub, artist_id, limit=limit)


def _reset():
    with C._cache_lock:
        C._search_cache.clear()
        C._inflight.clear()


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(C, "_client_factory", RealShapeDeezer)
    RealShapeDeezer.album_searches = []
    RealShapeDeezer.artist_searches = []
    _reset()
    yield
    _reset()


ON = {"music_apps.on_the_fly_enabled": True, C.SWITCH: True}


def _app(tmp_path, ext_search=None):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    a = s.artist("Some Owned Artist")
    s.track(s.album(a, "Owned", year=2020), "Owned Song", n=1, duration=200000, path="/music/o.flac")
    auth = _make_auth(mdb)[1]
    app = _make_app(mdb, ON, ext_search=ext_search)

    def call(method, **data):
        with app.test_client() as c:
            return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]
    return mdb, s, call


def _xar(call):
    r = call("search3", query="babymetal")["searchResult3"]
    return next(x["id"] for x in r["artist"] if x["name"] == "BABYMETAL"), r


# ── 1: "Unknown Artist" ─────────────────────────────────────────────────────

def test_1_an_artists_albums_keep_their_name_and_opening_one_renames_nothing(tmp_path):
    _mdb, _s, call = _app(tmp_path)
    xar, _ = _xar(call)
    page = call("getArtist", id=xar)["artist"]
    assert {a["artist"] for a in page["album"]} == {"BABYMETAL"}
    album = call("getAlbum", id=page["album"][0]["id"])["album"]
    assert album["artist"] == "BABYMETAL" and album["artistId"] == xar
    assert call("getArtist", id=xar)["artist"]["name"] == "BABYMETAL"


def test_1_an_artists_own_album_list_is_theirs(tmp_path):
    """the converter's "Unknown Artist" is no artist: the page's fills it,
    from the first time the list is read"""
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    assert C._album_facts(Album.from_deezer_album(RAW_ARTIST_ALBUMS[0]))["artist_name"] is None
    row = C.artist_for_provider_id(mdb, 7805012, "BABYMETAL")
    assert {a["artist"] for a in C.releases(mdb, row, skip=set())} == {"BABYMETAL"}


def test_1_a_stand_in_name_never_replaces_a_real_one(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    row = C.artist_for_provider_id(mdb, 7805012, "BABYMETAL")
    assert C.artist_for_provider_id(mdb, 7805012, "Unknown Artist")["name"] == "BABYMETAL"
    assert C.artist_for_provider_id(mdb, 7805012, "")["name"] == "BABYMETAL"
    al = C.album_row_for(mdb, 1001, name="METAL GALAXY", artist_name="BABYMETAL", artist_provider_id=7805012)
    again = C.album_row_for(mdb, 1001, name="METAL GALAXY", artist_name="Unknown Artist")
    assert again["artist_name"] == "BABYMETAL" and again["id"] == al["id"] and row["id"]


def test_1_rows_renamed_before_heal(tmp_path):
    mdb, _s, call = _app(tmp_path)
    xar, _ = _xar(call)
    call("getArtist", id=xar)
    conn = C._conn(mdb)
    conn.execute("UPDATE subsonic_catalogue SET name='Unknown Artist' WHERE kind='artist'")
    conn.execute("UPDATE subsonic_catalogue SET artist_name='Unknown Artist' WHERE kind='album'")
    conn.commit()
    conn.close()
    _reset()
    call("search3", query="babymetal")
    page = call("getArtist", id=xar)["artist"]
    assert page["name"] == "BABYMETAL" and {a["artist"] for a in page["album"]} == {"BABYMETAL"}


def test_1_the_client_names_an_albums_artist_by_id():
    assert Album.from_deezer_album(RAW_SEARCH_ALBUMS[0]).artist_id == "7805012"
    assert Album.from_deezer_album(RAW_ARTIST_ALBUMS[0]).artist_id is None


# ── 2: top songs ─────────────────────────────────────────────────────────────

def test_2_top_songs_keep_their_length_and_their_artists(tmp_path):
    _mdb, _s, call = _app(tmp_path)
    xar, _ = _xar(call)
    songs = call("getTopSongs", artist="BABYMETAL", artistId=xar)["topSongs"]["song"]
    assert [(s["title"], s["artist"], s["duration"]) for s in songs] == [
        ("RATATATA", "BABYMETAL, Electric Callboy", 216),
        ("The End (feat. BABYMETAL)", "Other Band, BABYMETAL", 245)]
    assert songs[0]["artistId"] == xar and songs[0].get("coverArt")
    assert songs[1].get("artistId") != xar, "another band's song isn't the page artist's"


def test_2_another_bands_album_is_filed_under_them(tmp_path):
    _mdb, _s, call = _app(tmp_path)
    xar, _ = _xar(call)
    songs = call("getTopSongs", artist="BABYMETAL", artistId=xar)["topSongs"]["song"]
    end = next(s for s in songs if s["title"].startswith("The End"))
    album = call("getAlbum", id=end["albumId"])["album"]
    assert album["artist"] == "Other Band" and album.get("artistId") not in (None, xar)
    assert call("getArtist", id=album["artistId"])["artist"]["name"] == "Other Band"
    own = call("getAlbum", id=songs[0]["albumId"])["album"]
    assert own["artist"] == "BABYMETAL" and own["artistId"] == xar


def test_2_the_client_lists_every_artist_of_a_top_song():
    stub = SimpleNamespace(_api_get=lambda endpoint, params=None, **kw: {"data": RAW_TOP})
    got = DeezerClient.get_artist_top_tracks(stub, "7805012", limit=2)
    assert [[a["name"] for a in t["artists"]] for t in got] == [
        ["BABYMETAL", "Electric Callboy"], ["Other Band", "BABYMETAL"]]
    assert got[0]["duration_ms"] == 216000


# ── 3: a searched collab links its album ────────────────────────────────────

def test_3_a_searched_collab_links_its_album_and_artist(tmp_path):
    def ext(query, limit=20, **kw):
        return [{"title": "RATATATA", "artist": "BABYMETAL, Electric Callboy",
                 "artists": ["BABYMETAL", "Electric Callboy"], "album": "RATATATA",
                 "duration_ms": 216000, "provider": "deezer", "provider_id": "2001"}]
    _mdb, _s, call = _app(tmp_path, ext_search=ext)
    song = call("search3", query="ratatata")["searchResult3"]["song"][0]
    assert song.get("albumId", "").startswith("xal-")
    assert song.get("artistId", "").startswith("xar-")
    assert call("getArtist", id=song["artistId"])["artist"]["name"] == "BABYMETAL"


def test_3_a_near_miss_still_links_nothing(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    assert C.find_album(mdb, "Someone, Else", "RATATATA", artists=["Someone", "Else"]) is None


# ── 4: a failed call is not remembered ──────────────────────────────────────

def test_4_a_timed_out_search_is_not_remembered_as_nothing(tmp_path, monkeypatch):
    """deezer answers after the app stopped waiting: the app got nothing that
    time, and the real answer is what's remembered, not "nothing found"
    for half an hour"""
    monkeypatch.setattr(C, "TIMEOUT_S", 0.2)

    def search_albums(self, q, limit=20):
        RealShapeDeezer.album_searches.append(q)
        time.sleep(0.5)
        return [Album.from_deezer_album(a) for a in RAW_SEARCH_ALBUMS]
    monkeypatch.setattr(RealShapeDeezer, "search_albums", search_albums)
    _mdb, _s, call = _app(tmp_path)
    assert call("search3", query="babymetal")["searchResult3"].get("album", []) == []
    time.sleep(0.6)
    assert len(call("search3", query="babymetal")["searchResult3"].get("album", [])) == 2
    assert len(RealShapeDeezer.album_searches) == 1


def test_4_a_failed_call_is_asked_again(tmp_path, monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("deezer down")
    assert C._cached(("t", "x", 0), boom, ["fallback"]) == ["fallback"]
    time.sleep(0.05)
    assert C._cached(("t", "x", 0), lambda: ["real"], None) == ["real"]
    assert C._cached(("t", "x", 0), boom, None) == ["real"], "the real answer is the one remembered"
    assert calls == [1]


def test_4_a_timed_out_call_that_then_fails_is_asked_again(monkeypatch):
    monkeypatch.setattr(C, "TIMEOUT_S", 0.1)

    def slow_fail():
        time.sleep(0.3)
        raise RuntimeError("deezer down")
    assert C._cached(("t", "slowfail", 0), slow_fail, []) == []
    time.sleep(0.4)
    assert C._cached(("t", "slowfail", 0), lambda: ["real"], []) == ["real"]


def test_4_a_late_answer_is_remembered_and_one_call_serves_many(monkeypatch):
    monkeypatch.setattr(C, "TIMEOUT_S", 0.1)
    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.3)
        return ["late"]
    assert C._cached(("t", "late", 0), slow, []) == []
    assert C._cached(("t", "late", 0), slow, []) == [], "still running: no second call queued"
    time.sleep(0.4)
    assert C._cached(("t", "late", 0), slow, []) == ["late"]
    assert calls == [1]


# ── 6: an owned artist deezer spells another way ────────────────────────────

def _sai(tmp_path, titles=("Owned EP", "Second Single")):
    mdb, s, call = _app(tmp_path)
    a = s.artist("彩糸乃七")
    for i, title in enumerate(titles):
        s.track(s.album(a, title, year=2021 - i), title + " song", n=1, duration=180000,
                path="/music/s%d.flac" % i)
    return mdb, a, call


def _link(mdb, a):
    from contextlib import closing
    with closing(mdb._get_connection()) as conn:
        r = conn.execute("SELECT catalogue_id, via FROM subsonic_catalogue_links WHERE library_artist_id = ?",
                         (a,)).fetchone()
    return tuple(r) if r else None


def test_6_found_by_two_of_its_owned_releases(tmp_path):
    mdb, a, call = _sai(tmp_path)
    page = call("getArtist", id="ar-%d" % a)["artist"]
    names = [(x["name"], x["id"][:3]) for x in page["album"]]
    assert ("Drunker Tranquilizer", "xal") in names
    assert ("Owned EP", "xal") not in names, "never one you have"
    assert _link(mdb, a)[1] == "titles"


def test_6_one_title_is_not_enough(tmp_path):
    """one 1-track release whose title matches is how a stranger gets linked
    (every other artist has a "Home" single): no link, and the miss is kept"""
    mdb, s, call = _app(tmp_path)
    a = s.artist("Some Small Band")
    s.track(s.album(a, "Home", year=2020), "Home", n=1, duration=200000, path="/music/home.flac")
    page = call("getArtist", id="ar-%d" % a)["artist"]
    assert all(not x["id"].startswith("xal") for x in page["album"])
    assert _link(mdb, a) == (None, "none")


def test_6_one_title_with_a_near_name_is_enough(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    assert C.artist_by_albums(mdb, [("Home", 1)], ["Stranger"])["name"] == "Stranger"
    assert C.artist_by_albums(mdb, [("Home", 1)], ["The Stranger"])["name"] == "Stranger"
    assert C.artist_by_albums(mdb, [("Home", 1)], ["Some Small Band"]) is None
    assert C.artist_by_albums(mdb, [("Home", 5)], ["Stranger"]) is None, "the track count disagrees"


def test_6_a_miss_is_not_asked_again_until_stale(tmp_path):
    mdb, s, call = _app(tmp_path)
    a = s.artist("Nobody Deezer Has")
    s.track(s.album(a, "Home", year=2020), "Home", n=1, duration=200000, path="/music/home.flac")
    call("getArtist", id="ar-%d" % a)
    asked = len(RealShapeDeezer.artist_searches) + len(RealShapeDeezer.album_searches)
    _reset()                                    # the call cache gone: the stored miss answers
    call("getArtist", id="ar-%d" % a)
    assert len(RealShapeDeezer.artist_searches) + len(RealShapeDeezer.album_searches) == asked
    conn = C._conn(mdb)
    conn.execute("UPDATE subsonic_catalogue_links SET checked_at = 0")
    conn.commit()
    conn.close()
    call("getArtist", id="ar-%d" % a)
    assert len(RealShapeDeezer.artist_searches) + len(RealShapeDeezer.album_searches) > asked


def test_6_a_stale_weak_link_is_checked_again_and_cleared(tmp_path, monkeypatch):
    mdb, a, call = _sai(tmp_path)
    call("getArtist", id="ar-%d" % a)
    assert _link(mdb, a)[1] == "titles"
    conn = C._conn(mdb)
    conn.execute("UPDATE subsonic_catalogue_links SET checked_at = 0")
    conn.commit()
    conn.close()
    _reset()
    monkeypatch.setattr(RealShapeDeezer, "search_albums", lambda self, q, limit=20: [])
    page = call("getArtist", id="ar-%d" % a)["artist"]
    assert _link(mdb, a) == (None, "none")
    assert all(not x["id"].startswith("xal") for x in page["album"])


def test_6_a_failed_lookup_stores_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "TIMEOUT_S", 0.1)

    def slow(self, q, limit=20):
        time.sleep(0.3)
        return []
    def down(self, q, limit=20):
        raise RuntimeError("deezer down")
    monkeypatch.setattr(RealShapeDeezer, "search_artists", slow)
    monkeypatch.setattr(RealShapeDeezer, "search_albums", down)
    mdb, a, call = _sai(tmp_path)
    call("getArtist", id="ar-%d" % a)
    assert _link(mdb, a) is None, "deezer didn't answer: nothing is known, not even a miss"


def test_6_the_whole_lookup_has_one_deadline(tmp_path, monkeypatch):
    """a name, three aliases and three titles is seven lookups: on a slow
    deezer they stop at the deadline instead of each waiting its own timeout"""
    from contextlib import closing
    import api.subsonic as API
    monkeypatch.setattr(API, "LIBRARY_ARTIST_BUDGET_S", 0.5)
    monkeypatch.setattr(C, "TIMEOUT_S", 0.3)
    asked = []

    def slow(self, q, limit=20):
        asked.append(q)
        time.sleep(0.4)
        return []
    monkeypatch.setattr(RealShapeDeezer, "search_artists", slow)
    monkeypatch.setattr(RealShapeDeezer, "search_albums", slow)
    mdb, s, call = _app(tmp_path)
    a = s.artist("Slow One")
    with closing(mdb._get_connection()) as conn:
        conn.execute("UPDATE lib2_artists SET aliases = ? WHERE id = ?", ('["A one", "B two", "C three"]', a))
        conn.commit()
    for i in range(3):
        s.track(s.album(a, "Title %d" % i, year=2020), "x%d" % i, n=1, duration=1000, path="/music/t%d.flac" % i)
    call("getArtist", id="ar-%d" % a)
    assert len(asked) <= 2, asked
    assert _link(mdb, a) is None, "ran out of time: nothing is known"


def test_6_search_shows_the_library_artist_once(tmp_path):
    _mdb, a, call = _sai(tmp_path)
    call("getArtist", id="ar-%d" % a)              # found and remembered
    r = call("search3", query="saishinonana")["searchResult3"]
    assert [x["id"] for x in r.get("artist", [])] == ["ar-%d" % a]
    assert all(x["name"] != "Owned EP" for x in r.get("album", [])), "the library has it"


@pytest.mark.parametrize("deezer_id", [145997502, "145997502"])
def test_6_search_knows_a_library_artist_by_its_deezer_id(tmp_path, deezer_id):
    import json
    from contextlib import closing
    mdb, a, call = _sai(tmp_path)
    with closing(mdb._get_connection()) as conn:
        conn.execute("UPDATE lib2_artists SET external_ids = ? WHERE id = ?", (json.dumps({"deezer": deezer_id}), a))
        conn.commit()
    r = call("search3", query="saishinonana")["searchResult3"]
    assert [x["id"] for x in r.get("artist", [])] == ["ar-%d" % a]


def test_6_the_deezer_id_lookup_rides_the_index(tmp_path):
    from contextlib import closing
    from api.subsonic import _lib2_artists_by_deezer_sql
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    with closing(mdb._get_connection()) as conn:
        plan = " ".join(str(r[3]) for r in conn.execute(
            "EXPLAIN QUERY PLAN " + _lib2_artists_by_deezer_sql(2), ("1", "2")))
    # newer SQLite says COVERING INDEX for the same seek
    assert re.search(r"USING (COVERING )?INDEX idx_lib2_artists_ext_deezer", plan), plan


def test_6_found_by_another_name_it_goes_by(tmp_path):
    from contextlib import closing
    mdb, a, call = _sai(tmp_path)
    with closing(mdb._get_connection()) as conn:
        conn.execute("UPDATE lib2_artists SET aliases = ? WHERE id = ?", ('["Saishinonana"]', a))
        conn.commit()
    page = call("getArtist", id="ar-%d" % a)["artist"]
    assert any(x["name"] == "Drunker Tranquilizer" for x in page["album"])
    assert RealShapeDeezer.album_searches == [], "the alias was enough"
    assert _link(mdb, a)[1] == "alias"


# ── 7: album count in search ────────────────────────────────────────────────

def test_7_search_gives_an_unowned_artists_album_count(tmp_path):
    _mdb, _s, call = _app(tmp_path)
    xar, r = _xar(call)
    assert next(x for x in r["artist"] if x["id"] == xar)["albumCount"] == 31     # deezer's nb_album
    page = call("getArtist", id=xar)["artist"]
    _xar2, r2 = _xar(call)
    assert next(x for x in r2["artist"] if x["id"] == xar)["albumCount"] == page["albumCount"] == 2


def test_7_an_unknown_count_is_0_never_missing():
    """albumCount is required (the subsonic xsd): a strict app refuses an
    answer without it"""
    row = {"id": 1, "name": "X", "image_url": None}
    assert C.artist_id3(row)["albumCount"] == 0
    assert C.artist_id3(row, 3)["albumCount"] == 3
    assert C.artist_id3({**row, "album_count": 7})["albumCount"] == 7


# ── 4 against the real client: its failures answer [] / None ────────────────

class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code != 200:
            raise RuntimeError("status %s" % self.status_code)


class _NoCache:
    def __getattr__(self, name):
        return lambda *a, **k: None


def _real_client(monkeypatch, answers):
    """the real DeezerClient with its http layer answering ``answers`` in turn:
    a _Resp, or an exception to raise"""
    import requests
    import core.deezer_client as DZ
    import core.deezer_throttle as TH
    monkeypatch.setattr(DZ, "get_metadata_cache", lambda: _NoCache())
    monkeypatch.setattr(TH, "wait_for_slot", lambda *a, **k: None)
    monkeypatch.setattr(DZ, "outage_blocked", lambda *a, **k: False)
    monkeypatch.setattr(DZ.time, "sleep", lambda s: None)       # the client's retry pause
    client = DeezerClient.__new__(DeezerClient)
    client._access_token = None
    client.calls = []

    def get(url, params=None, timeout=None):
        client.calls.append(url)
        a = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(a, BaseException):
            raise a
        return a
    client.session = SimpleNamespace(get=get)
    monkeypatch.setattr(C, "_client_factory", lambda: client)
    return client, requests


GOOD = _Resp(200, {"data": RAW_SEARCH_ALBUMS})


@pytest.mark.parametrize("failure", ["status", "quota", "timeout"])
def test_4_the_real_clients_failure_is_never_remembered(tmp_path, monkeypatch, failure):
    import requests
    bad = {"status": _Resp(503),
           "quota": _Resp(200, {"error": {"type": "Exception", "message": "Quota limit exceeded", "code": 4}}),
           "timeout": requests.exceptions.Timeout("read timed out")}[failure]
    answers = [bad]
    client, _ = _real_client(monkeypatch, answers)
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    search = lambda: C.search(mdb, "babymetal", artist_count=0, album_count=5,   # noqa: E731
                              owned_artists=set(), owned_albums=set())[1]
    assert search() == []
    time.sleep(0.05)
    assert C._search_cache == {}, "a failure is not deezer's answer"
    answers[:] = [GOOD]
    assert len(search()) == 2


def test_4_a_real_empty_answer_is_remembered_briefly(tmp_path, monkeypatch):
    answers = [_Resp(200, {"data": []})]
    client, _ = _real_client(monkeypatch, answers)
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    search = lambda: C.search(mdb, "babymetal", artist_count=0, album_count=5,   # noqa: E731
                              owned_artists=set(), owned_albums=set())[1]
    assert search() == []
    time.sleep(0.05)
    asked = len(client.calls)
    assert search() == [] and len(client.calls) == asked, "remembered"
    monkeypatch.setattr(C, "EMPTY_TTL_S", 0)
    answers[:] = [GOOD]
    assert len(search()) == 2, "but only briefly"


def test_4_a_failed_tracklist_keeps_what_was_stored(tmp_path, monkeypatch):
    _real_client(monkeypatch, [_Resp(500)])
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    row = C.album_row_for(mdb, 1001, name="METAL GALAXY", artist_name="BABYMETAL")
    assert C.tracklist(mdb, row) == []
    assert C.get(mdb, "album", row["id"])["data_json"] is None, "no empty tracklist kept for a day"


# ── 9: reading a page writes only a change ──────────────────────────────────

def test_9_an_artist_page_view_writes_only_a_change(tmp_path, monkeypatch):
    _mdb, _s, call = _app(tmp_path)
    xar, _ = _xar(call)
    assert call("getArtist", id=xar)["artist"]["albumCount"] == 2

    def no_write(*a, **k):
        raise AssertionError("the count didn't change")
    monkeypatch.setattr(C, "_set", no_write)
    assert call("getArtist", id=xar)["status"] == "ok"
