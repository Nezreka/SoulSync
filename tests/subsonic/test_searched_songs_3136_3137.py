"""a search of a music app: every song's album is asked for together (#3136),
and a song you own is itself however a source joins its artists (#3137)"""

import threading
import time

import pytest

from core.subsonic import catalogue as C
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth


class SlowDeezer:
    """answers an album search once it's let go"""

    def __init__(self):
        self.asked, self.most_at_once, self._now = [], 0, 0
        self.go, self._lock = threading.Event(), threading.Lock()

    def search_albums(self, q, limit=5):
        with self._lock:
            self.asked.append(q)
            self._now += 1
            self.most_at_once = max(self.most_at_once, self._now)
        self.go.wait(5)
        with self._lock:
            self._now -= 1
        n = q.split()[-1]
        return [{"id": 900 + int(n), "title": f"Album {n}", "record_type": "album", "release_date": "2020-01-01",
                 "artist": {"id": 70, "name": "Somebody"}}]

    def search_artists(self, q, limit=20):
        return []


@pytest.fixture
def deezer(monkeypatch):
    d = SlowDeezer()
    monkeypatch.setattr(C, "_client_factory", lambda: d)
    C._search_cache.clear()
    yield d
    d.go.set()
    end = time.monotonic() + 5
    while C._inflight and time.monotonic() < end:
        time.sleep(0.01)
    C._search_cache.clear()


def _app(tmp_path, found):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, auth = _make_auth(mdb)
    c = _make_app(mdb, {"music_apps.on_the_fly_enabled": True, C.SWITCH: True},
                  ext_search=lambda q, limit: found).test_client()

    def songs(query):
        got = c.post("/rest/search3", data={**auth, "query": query, "artistCount": 0, "albumCount": 0}).get_json()
        return got["subsonic-response"]["searchResult3"].get("song", [])
    return mdb, songs


def _hit(n, album=None):
    return {"title": f"Song {n}", "artist": "Somebody", "album": album or f"Album {n}", "duration_ms": 200000 + n,
            "provider": "deezer", "provider_id": str(n)}


def test_a_slow_deezer_holds_a_search_once_not_once_a_song(tmp_path, deezer, monkeypatch):
    monkeypatch.setattr("api.subsonic._LINK_ALBUMS_S", 0.4)
    _db, songs = _app(tmp_path, [_hit(n) for n in range(6)])
    began = time.monotonic()
    first = songs("song")
    assert time.monotonic() - began < 3
    assert len(first) == 6 and not any(s.get("albumId") for s in first)
    # asked for together, not one after the other
    assert deezer.most_at_once == 3
    deezer.go.set()
    end = time.monotonic() + 5
    while C._inflight and time.monotonic() < end:
        time.sleep(0.01)
    # what came late is there the next time, and nobody is asked again
    asked = len(deezer.asked)
    assert all(s.get("albumId") for s in songs("song"))
    assert len(deezer.asked) == asked == 6


def test_songs_of_one_album_ask_once(tmp_path, deezer):
    deezer.go.set()
    _db, songs = _app(tmp_path, [_hit(n, "Album 1") for n in range(4)])
    assert all(s.get("albumId") for s in songs("song"))
    assert len(deezer.asked) == 1


def test_typing_doesnt_pile_them_up(deezer, monkeypatch):
    monkeypatch.setattr(C, "_MOST_WAITING", 5)
    C.look_ahead_for_albums([("Somebody", f"Album {n}", None) for n in range(40)])
    assert len(C._inflight) == 5


@pytest.mark.parametrize("theirs", ["塞壬唱片-MSR & Crywolf", "塞壬唱片-MSR, Crywolf", "塞壬唱片-MSR feat. Crywolf",
                                    "塞壬唱片-MSR x Crywolf", "塞壬唱片-MSR"])
def test_a_song_you_own_is_itself_however_its_artists_are_joined(tmp_path, monkeypatch, theirs):
    monkeypatch.setattr(C, "_client_factory", lambda: None)
    mdb, songs = _app(tmp_path, [{"title": "Somniomancer", "artist": theirs, "album": "OST", "duration_ms": 217000,
                                  "provider": "deezer", "provider_id": "7713"}])
    s = Seed(mdb)
    msr, cw = s.artist("塞壬唱片-MSR"), s.artist("Crywolf")
    tid = s.track(s.album(msr, "OST"), "Somniomancer", n=7, duration=217000, path="/music/s.flac")
    for n, a in enumerate((msr, cw)):
        s._x("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, ?, 'primary', ?)",
             (tid, a, n))
    s._x("UPDATE lib2_tracks SET track_artist = ? WHERE id = ?", ("塞壬唱片-MSR; Crywolf", tid))
    assert [x["id"][:3] for x in songs("Somniomancer")] == ["tr-"]


def test_the_lead_of_a_credit_stays_the_same_on_both_sides():
    for one, other in (("Earth, Wind & Fire", "Earth, Wind & Fire"), ("Simon & Garfunkel", "Simon & Garfunkel"),
                       ("A; B", "A & B"), ("+44", "+44")):
        assert OTF.lead_artist(one) == OTF.lead_artist(other) != ""
    assert OTF.lead_artist("") == "" and OTF.lead_artist(None) == ""
    seen = OTF._Seen([("Simon & Garfunkel", "The Boxer")])
    assert seen.add("Garfunkel & Oates", "The Boxer") and not seen.add("Simon & Garfunkel", "The Boxer")
