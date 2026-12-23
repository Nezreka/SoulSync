"""#2867: music-app search stopped after the first page of songs, albums and
artists you don't own (feishin's quick search pages 4 at a time), and asked
the source for 10 songs / 25 albums whatever the page wanted.

#2868: a search in the artist's own script found the catalogue's romanised
spelling, which the library had, so it was dropped and nothing stood in."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.subsonic import catalogue as C
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

# a source lists a single and its album track: one duplicate in the ranking
RANKED = ["Magia", "Magia", "Connect", "Mata Ashita", "Sagitta luminis", "魔法少女A"] + \
    ["Other %d" % i for i in range(25)]


def ext_search(asked):
    def _search(q, limit):
        asked.append(limit)
        return [{"title": t, "artist": "彩糸乃七" if t == "魔法少女A" else "Kalafina", "album": t,
                 "duration_ms": 200000, "provider": "spotify", "provider_id": "sp%d" % i}
                # as default_otf_search answers now: room for the duplicates
                for i, t in enumerate(RANKED[:min(50, limit + 10)])]
    return _search


class FakeDeezer:
    def search_artists(self, q, limit=20):
        if q == "彩糸乃七":
            return [{"id": 145997502, "name": "Saishinonana", "picture_xl": None}]
        return [{"id": 1000 + i, "name": "Artist %02d" % i, "picture_xl": None} for i in range(min(limit, 30))]

    def search_albums(self, q, limit=20):
        if q == "彩糸乃七":
            return [{"id": 3785, "title": "Drunker Tranquilizer",
                     "artist": {"id": 145997502, "name": "Saishinonana"},
                     "record_type": "single", "release_date": "2022-09-10", "nb_tracks": 1}]
        return [{"id": 2000 + i, "title": "Album %02d" % i, "artist": {"id": 1000 + i, "name": "Artist %02d" % i},
                 "record_type": "album", "release_date": "2020-01-01", "nb_tracks": 10}
                for i in range(min(limit, 30))]


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(C, "_client_factory", FakeDeezer)
    C._search_cache.clear()
    yield
    C._search_cache.clear()


ON = {"music_apps.on_the_fly_enabled": True, C.SWITCH: True}


@pytest.fixture
def lib(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    auth = _make_auth(mdb)[1]
    asked = []

    def call(method, data):
        app = _make_app(mdb, ON, ext_search=ext_search(asked))
        with app.test_client() as c:
            return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]
    return SimpleNamespace(mdb=mdb, call=call, asked=asked)


def page(lib, kind, offset, count=4, query="magia"):
    data = {"query": query, "artistCount": 0, "albumCount": 0, "songCount": 0}
    data[kind + "Count"] = count
    data[kind + "Offset"] = offset
    r = lib.call("search3", data)["searchResult3"]
    return [x.get("title") or x.get("name") for x in r.get(kind, [])]


def test_song_pages_carry_on_past_the_first(lib):
    first, second = page(lib, "song", 0), page(lib, "song", 4)
    assert first == ["Magia", "Connect", "Mata Ashita", "Sagitta luminis"]   # a full page, not 3
    assert second == ["魔法少女A", "Other 0", "Other 1", "Other 2"]


def test_a_full_song_page_asks_the_source_for_what_it_needs(lib):
    assert len(page(lib, "song", 0, count=50)) == 30
    assert max(lib.asked) >= 30


def test_song_pages_after_the_librarys_own_hits(lib):
    s = Seed(lib.mdb)
    al = s.album(s.artist("Kalafina"), "Owned", year=2010)
    s.track(al, "Magia (owned)", n=1, path="/m/1.flac")
    s.track(al, "Magia (live owned)", n=2, path="/m/2.flac")
    seen = page(lib, "song", 0) + page(lib, "song", 4) + page(lib, "song", 8)
    assert len(seen) == 12 and len(set(seen)) == 12
    assert set(seen[:2]) == {"Magia (owned)", "Magia (live owned)"}    # the library's first


def test_album_and_artist_pages_carry_on(lib):
    assert page(lib, "album", 0) == ["Album 00", "Album 01", "Album 02", "Album 03"]
    assert page(lib, "album", 4) == ["Album 04", "Album 05", "Album 06", "Album 07"]
    assert page(lib, "artist", 4) == ["Artist 04", "Artist 05", "Artist 06", "Artist 07"]
    assert len(page(lib, "album", 0, count=50)) == 30           # past the old 25


def test_the_default_search_asks_for_the_page_and_keeps_every_hit(monkeypatch):
    import core.metadata.registry as reg
    import core.search.sources as sources
    asked = []

    def fake_kind(client, q, kind, src=None, prefer_free=False, limit=10):
        asked.append(limit)
        return [{"name": "Song %d" % i, "artist": "A", "id": str(i), "source": "spotify"} for i in range(limit)]
    monkeypatch.setattr(reg, "get_primary_source", lambda *a, **k: "spotify")
    monkeypatch.setattr(reg, "get_client_for_source", lambda src: object())
    monkeypatch.setattr(sources, "search_kind", fake_kind)
    out = OTF.default_otf_search("some song", 4, timeout_s=5)
    assert asked == [14] and len(out) == 14     # search_unowned stops at its limit


def test_a_search_in_the_artists_own_script_finds_the_library_entry(lib):
    s = Seed(lib.mdb)
    al = s.album(s.artist("Saishinonana"), "Drunker Tranquilizer", year=2022)
    s.track(al, "Drunker Tranquilizer", n=1, duration=196000, path="/music/saishinonana/01.opus")
    artists = lib.call("search3", {"query": "彩糸乃七", "artistCount": 4, "albumCount": 0,
                                   "songCount": 0})["searchResult3"].get("artist", [])
    albums = lib.call("search3", {"query": "彩糸乃七", "artistCount": 0, "albumCount": 4,
                                  "songCount": 0})["searchResult3"].get("album", [])
    assert [(a["id"][:3], a["name"]) for a in artists] == [("ar-", "Saishinonana")]
    assert [(a["id"][:3], a["name"]) for a in albums] == [("al-", "Drunker Tranquilizer")]


def test_a_search_in_the_artists_own_script_before_owning_lists_the_catalogue(lib):
    artists = lib.call("search3", {"query": "彩糸乃七", "artistCount": 4, "albumCount": 0,
                                   "songCount": 0})["searchResult3"].get("artist", [])
    assert [(a["id"][:4], a["name"]) for a in artists] == [("xar-", "Saishinonana")]
