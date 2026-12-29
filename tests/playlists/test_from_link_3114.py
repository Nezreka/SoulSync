"""a playlist out of a setlist.fm link or a drive on google maps (#3114)"""

from __future__ import annotations

import random
import time

from types import SimpleNamespace

import pytest

from core import concerts_client as C
from core.playlists import from_link as L
from core.playlists import road_trip as T

DIR = "https://www.google.com/maps/dir/"


# ── the link ──

@pytest.mark.parametrize("url", [
    DIR + "Seattle,+WA/Portland,+OR/@46.5,-122.5,7z", "google.de/maps/dir/Berlin/Hamburg/",
    "https://www.google.co.uk/maps/dir/Leeds/York", "https://maps.app.goo.gl/AbC123?g_st=ic",
    "https://goo.gl/maps/AbC", "https://www.google.com/maps/dir/?api=1&origin=A&destination=B",
    "https://maps.google.com/?saddr=A&daddr=B"])
def test_a_directions_link_is_one(url):
    assert T.is_directions_link(url) and L.kind_of(url) == "trip"


@pytest.mark.parametrize("url", [
    "", "hello", "https://www.google.com/search?q=maps/dir", "https://google.com.evil.example/maps/dir/A/B",
    "https://notgoogle.com/maps/dir/A/B", "https://www.google.com/maps/place/Paris", "ftp://google.com/maps/dir/A/B",
    "https://goo.gl/xyz", "https://www.setlist.fm/venue/somewhere-3d6b9.html"])
def test_and_other_links_are_not(url):
    assert not T.is_directions_link(url) and L.kind_of(url) is None


@pytest.mark.parametrize("url,want", [
    (DIR + "Seattle,+WA/Tacoma,+WA/Portland,+OR/@46.5,-122.5,7z", ["Seattle, WA", "Tacoma, WA", "Portland, OR"]),
    (DIR + "47.6,-122.3/St.+John%27s/data=!4m2", ["47.6,-122.3", "St. John's"]),
    (DIR + "?api=1&origin=A+Town&destination=B&waypoints=C%7CD", ["A Town", "C", "D", "B"]),
    ("https://maps.google.com/maps?saddr=A&daddr=B+to:C", ["A", "B", "C"]),
    (DIR + "Seattle", ["Seattle"])])
def test_the_stops_in_order(url, want):
    assert T.stops(url) == want


@pytest.mark.parametrize("url", [DIR + "/Portland,+OR", DIR + "My+Location/Portland",
                                 DIR + "?api=1&destination=Portland"])
def test_a_drive_from_where_the_phone_is_says_what_to_do(url):
    with pytest.raises(T.TripError, match="Your location"):
        T.stops(url)


class _Answer:
    def __init__(self, status=200, body=None, to=None):
        self.status_code, self._body, self.headers = status, body, {"Location": to} if to else {}

    def json(self):
        return self._body


def test_a_short_link_only_ever_follows_google():
    asked = []

    def get(url, **_kw):
        asked.append(url)
        return _Answer(302, to=hops[len(asked) - 1])
    hops = ["https://consent.google.com/m?continue=https%3A%2F%2Fwww.google.com%2Fmaps%2Fdir%2FA%2FB"]
    assert T.expand("https://maps.app.goo.gl/x", get=get) == DIR + "A/B"
    asked.clear()
    hops = ["http://192.168.1.1/admin"]
    with pytest.raises(T.TripError):
        T.expand("https://maps.app.goo.gl/x", get=get)
    assert asked == ["https://maps.app.goo.gl/x"]


# ── the drive ──

def test_the_drives_own_shape():
    # google's documented example
    assert T.decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", 5) == [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]


def test_looks_all_along_the_road_by_distance():
    # a crowd of points in the first town, then one long straight
    road = [(36.0, -86.0 - i / 10000) for i in range(300)] + [(36.0, -90.0)]
    points, km = T.anchors(road)
    assert len(points) == T.MAX_ANCHORS and points[0][2] == 0 and points[-1][2] == 1
    assert points[1][1] == -90.0         # the long straight, not the first town again
    assert 10 <= km <= 30
    assert len(T.anchors([(36.0, -86.0), (36.0, -86.01)])[0]) == 1


@pytest.mark.parametrize("seed", range(12))
@pytest.mark.parametrize("hours", [0.4, 1, 3.2, 9])
def test_it_ends_about_when_you_get_there(seed, hours):
    rnd = random.Random(seed)
    who = max(6, min(48, int(hours * 3600 / 210 / 2 * 1.5) + 1))
    songs = [T.Song(title=f"{a}-{i}", artist=f"a{a}", duration_s=rnd.uniform(130, 420), at=a / (who - 1),
                    place=f"p{a}", popularity=rnd.random()) for a in range(who) for i in range(8)]
    plan = T.schedule(songs, hours * 3600)
    assert abs(sum(s.duration_s for s in plan) - hours * 3600) <= T.LANDS_WITHIN_S
    assert len({s.title for s in plan}) == len(plan)
    assert all(a.artist != b.artist for a, b in zip(plan, plan[1:]))
    # roughly where you are: the first quarter comes from early on, the last from late
    part = max(1, len(plan) // 4)
    early, late = plan[:part], plan[-part:]
    assert sum(s.at for s in early) / part < 0.45 < 0.55 < sum(s.at for s in late) / part


def test_a_drive_with_too_little_music_plays_it_all():
    songs = [T.Song(title=str(i), artist=f"a{i % 2}", duration_s=200, at=0.5) for i in range(4)]
    assert len(T.schedule(songs, 7200)) == 4


def test_every_stretch_gets_its_turn(monkeypatch):
    big = [{"artist": f"City {i}", "place": "Big City", "links": 200 - i} for i in range(80)]
    near = {0.0: big, 0.5: [{"artist": "Small Band", "place": "Smallville", "links": 1}, big[0]], 1.0: []}
    monkeypatch.setattr(T, "_from_here", lambda lat, lon, km: near[lat])
    got = T.artists_along([(0.0, 0, 0.0), (0.5, 0, 0.5), (1.0, 0, 1.0)], 10, 48)
    assert [a["artist"] for a in got] == ["City 0", "Small Band", "City 1", "City 2", "City 3"]
    assert got[1]["at"] == 0.5


def _hit(title, secs=200, artist="X", rank=50):
    return {"name": title, "duration_ms": secs * 1000, "popularity": rank,
            "artists": [{"name": artist}], "album": {"name": "LP", "images": [{"url": "u"}]}}


def test_one_of_each_song_and_none_that_isnt_one(monkeypatch):
    got = T.songs_for([{"artist": "X", "place": "Town", "at": 0.3}],
                      top=lambda _a, _n: [_hit("One"), _hit("One (Live)"), _hit("One - Remastered"),
                                          _hit("Skit", 12), _hit("Two")])
    assert [s.title for s in got] == ["One", "Two"] and got[0].why == "From Town" and got[0].album == "LP"


def test_a_song_named_after_the_town(monkeypatch):
    from core import lastfm_fallback as F
    rows = [{"id": 1, "title": "Spreading", "artist": {"name": "A"}, "rank": 900000, "duration": 200},
            {"id": 2, "title": "Reading Station", "artist": {"name": "B"}, "rank": 100000, "duration": 200},
            {"id": 3, "title": "Back to reading", "artist": {"name": "C"}, "rank": 500000, "duration": 200}]
    asked = []
    monkeypatch.setattr(F, "_deezer_get", lambda what, params: asked.append(params["q"]) or {"data": rows})
    monkeypatch.setattr(F.provider_cache, "cached", lambda p, m, a, t, fetch, **kw: (fetch(), "live"))
    got = T.songs_named_after([{"artist": "X", "place": "Reading", "at": 0.7},
                               {"artist": "Y", "place": "Berks County", "at": 0.8}])
    assert [(s.title, s.artist, s.at) for s in got] == [("Back to reading", "C", 0.7)]
    assert asked == ['track:"Reading"']


# ── the whole trip, with everybody outside played by us ──

@pytest.fixture
def outside(monkeypatch):
    """openstreetmap, wikidata and deezer. ``asked`` is everything that left"""
    asked = []

    def _call(service, _fn, url, **kw):
        asked.append((service, url, str(kw.get("params") or kw.get("json") or "")))
        if url.endswith("/search"):
            home = "Main" in kw["params"]["q"]
            return _Answer(body=[{"lat": "36.0", "lon": "-86.0" if home else "-88.0",
                                  "address": {"road": "Main St", "city": "Hometown" if home else "Farville"}}])
        if url == T.VALHALLA_URL:
            return _Answer(503)
        if url.startswith(T.OSRM_URL):
            return _Answer(body={"routes": [{"duration": 3600, "geometry": "_g~{E~cmlO??~h}K??"}]})
        return _Answer(body={"results": {"bindings": [
            {"placeLabel": {"value": "Farville"}, "artistLabel": {"value": f"Band {i}"}, "links": {"value": str(9 - i)}}
            for i in range(9)] + [{"placeLabel": {"value": "Q12"}, "artistLabel": {"value": "Q99"}, "links": {"value": "1"}}]}})
    monkeypatch.setattr(T.outage, "call", _call)
    monkeypatch.setattr(T, "NOMINATIM_GAP", 0)
    from core import lastfm_fallback as F
    monkeypatch.setattr(F, "deezer_top_songs", lambda a, n: [_hit(f"{a} {i}", 180 + i * 11) for i in range(12)])
    monkeypatch.setattr(F, "deezer_songs_titled", lambda w, n: [_hit(f"Back to {w}", 240, "Someone")])
    return asked


def test_a_trip_from_end_to_end(outside):
    said = []
    got = T.build(DIR + "12+Main+St,+Hometown/Farville", said.append)
    assert got["name"] == "Road trip: Hometown to Farville"
    assert got["about"].startswith("1 h from Hometown to Farville, with artists from 1 place")
    assert abs(sum(s.duration_s for s in got["songs"]) - 3600) <= 60 and got["short"] == 0
    assert any(s.title == "Back to Farville" for s in got["songs"])
    assert len(said) == 4
    # the address goes to the map and nobody else
    assert {s for s, _u, sent in outside if "Main" in sent} == {"openstreetmap"}
    assert "Main" not in str(got)


def test_nothing_about_the_route_is_logged(monkeypatch, caplog):
    import requests

    def _down(*_a, **_kw):
        raise requests.ConnectionError("https://nominatim.openstreetmap.org/search?q=12+Main+St failed")
    lines = []
    monkeypatch.setattr(T.outage, "call", _down)
    monkeypatch.setattr(T, "NOMINATIM_GAP", 0)
    for log in (T.logger, L.logger):
        for level in ("debug", "info", "warning", "error", "exception"):
            monkeypatch.setattr(log, level, lambda *a, **k: lines.append(str(a)))
    look = L.start(1, DIR + "12+Main+St/Farville")
    got = _wait(1, look["id"])
    assert got["state"] == "failed" and got["error"] == T.MAPS_DOWN
    assert "Main" not in str(lines) + str(got)


# ── looking first, then making it ──

def _wait(profile, look_id, until=("ready", "failed")):
    for _ in range(300):
        got = L.state(profile, look_id)
        if got is None or got["state"] in until:
            return got
        time.sleep(0.02)
    raise AssertionError("it never finished")


class _Db:
    def __init__(self):
        self.made = []

    def mirror_playlist(self, **kw):
        self.made.append(kw)
        return 41

    def get_mirrored_playlist_tracks(self, *_a, **_k):
        return []


def test_a_look_makes_nothing_until_you_say_so(outside):
    db, url = _Db(), DIR + "12+Main+St,+Hometown/Farville"
    look = L.start(1, url)
    assert look["state"] == "working" and look["kind"] == "trip"
    got = _wait(1, look["id"])
    assert got["state"] == "ready", got
    assert got["found"]["songs"][0]["why"] and got["found"]["duration_ms"] and not got["found"]["refreshes"]
    assert L.state(2, look["id"]) is None and L.make(db, 2, look["id"]) is None      # somebody else's
    assert not db.made
    assert L.make(db, 1, look["id"])["playlist_id"] == 41
    kept = db.made[0]
    assert kept["source"] == "road_trip" and kept["profile_id"] == 1
    assert "Main" not in str(kept) and "google" not in str(kept)
    # the same link is the same playlist, another one isn't
    again, other = L.start(1, url), None
    _wait(1, again["id"])
    L.make(db, 1, again["id"])
    other = L.start(1, url + "/x")
    _wait(1, other["id"])
    L.make(db, 1, other["id"])
    keys = [m["source_playlist_id"] for m in db.made]
    assert keys[0] == keys[1] != keys[2]
    assert L.state(1, look["id"]) is None        # a new link replaces the look before it


def test_a_trip_is_never_read_again():
    from core.playlists.user_playlists import has_upstream, pipeline_runs
    assert not has_upstream({"source": "road_trip"}) and pipeline_runs({"source": "road_trip"})
    assert has_upstream({"source": "setlistfm"})


# ── setlists ──

SHOW = "https://www.setlist.fm/setlist/slowdive/2026/the-fillmore-san-francisco-ca-1b2c3d4e.html"
TOUR = "https://www.setlist.fm/setlists/slowdive-5bd6b3a4.html"


def _show(day, *songs, tour="", code="5bd6b3a4", name="Slowdive"):
    return {"id": f"x{day}", "eventDate": day, "tour": {"name": tour} if tour else None,
            "artist": {"name": name, "mbid": "m1", "url": f"https://www.setlist.fm/setlists/slowdive-{code}.html"},
            "venue": {"name": "The Fillmore", "city": {"name": "San Francisco"}},
            "sets": {"set": [{"song": [{"name": s} if isinstance(s, str) else s for s in songs]}]}}


@pytest.fixture
def setlistfm(monkeypatch):
    pages = {}
    asked = []

    def get(path, *, params=None, timeout=12):
        asked.append((path, dict(params or {})))
        got = pages.get(path)
        return (got[int((params or {}).get("p", 1)) - 1] if isinstance(got, list) and
                len(got) >= int((params or {}).get("p", 1)) else {} if isinstance(got, list) else got) or {}
    monkeypatch.setattr(C, "_setlistfm_get", get)
    monkeypatch.setattr(C, "time", SimpleNamespace(time=time.time, sleep=lambda _s: None))
    monkeypatch.setattr(L, "setlistfm_configured", lambda: True)
    return pages, asked


def test_a_show_in_the_order_they_played_it(setlistfm):
    pages, _asked = setlistfm
    pages["/setlist/1b2c3d4e"] = _show("14-02-2026", {"name": "Tape", "tape": True}, "Shanty",
                                       {"name": "Golden Hair", "cover": {"name": "Syd Barrett"}}, "Alison")
    db, look = _Db(), L.start(1, SHOW)
    got = _wait(1, look["id"])["found"]
    assert got["name"] == "Slowdive at The Fillmore, Feb 14 2026" and got["refreshes"]
    assert [(s["title"], s["artist"]) for s in got["songs"]] == [
        ("Shanty", "Slowdive"), ("Golden Hair", "Syd Barrett"), ("Alison", "Slowdive")]
    L.make(db, 1, look["id"])
    # the link is what a refresh reads it by
    assert db.made[0]["description"] == SHOW and db.made[0]["source_playlist_id"] == "show:1b2c3d4e"
    from core.playlists.source_refs import require_refresh_url
    assert require_refresh_url("setlistfm", db.made[0]["description"]) == SHOW


def test_a_tour_is_the_artist_behind_the_link_not_the_name(setlistfm):
    pages, asked = setlistfm
    pages["/search/artists"] = {"artist": [
        {"name": "Slowdive", "mbid": "other", "url": "https://www.setlist.fm/setlists/slowdive-11111111.html"},
        {"name": "Slowdive", "mbid": "m1", "url": "https://www.setlist.fm/setlists/slowdive-5bd6b3a4.html"}]}
    pages["/artist/m1/setlists"] = [
        {"setlist": [_show("20-06-2026", tour="Alive"), _show("10-06-2026", "Shanty", "Alison", tour="Alive"),
                     _show("01-06-2026", "Shanty", "Souvlaki", "Rare", tour="Alive")]},
        {"setlist": [_show("20-05-2026", "Souvlaki", tour="Alive"), _show("01-05-2024", "Old One", tour="Before")]},
        {"setlist": [_show("01-04-2024", "Old One", tour="Before")]},
        {"setlist": [_show("01-03-2024", "Older", tour="Before")]}]
    got = C.fetch_artist_current_tour("slowdive", "5bd6b3a4")
    assert got["name"] == "Slowdive: Alive"
    # the latest show as it was, then what else they played, most often first
    assert [t["title"] for t in got["tracks"]] == ["Shanty", "Alison", "Souvlaki", "Rare"]
    assert [p["p"] for path, p in asked if path.startswith("/artist")] == [1, 2, 3]     # stops at the tour before


def test_a_tour_nobody_named_is_the_last_half_year(setlistfm):
    pages, _asked = setlistfm
    pages["/search/artists"] = {"artist": []}
    pages["/search/setlists"] = [{"setlist": [
        _show("10-06-2026", "New"), _show("01-06-2026", "Theirs", code="99999999", name="Slowdive (tribute)"),
        _show("01-03-2026", "Spring"), _show("01-03-2019", "Ancient")]}]
    got = C.fetch_artist_current_tour("slowdive", "5bd6b3a4")
    assert got["name"] == "Slowdive: current tour"
    assert [t["title"] for t in got["tracks"]] == ["New", "Spring"]


def test_no_songs_written_down_yet_says_so(setlistfm):
    assert _wait(1, L.start(1, SHOW)["id"])["error"] == L.NO_SETLIST


def test_setlists_say_where_the_key_goes(monkeypatch):
    monkeypatch.setattr(L, "setlistfm_configured", lambda: False)
    with pytest.raises(L.LinkError, match="setlist.fm key"):
        L.start(1, SHOW)
    with pytest.raises(L.LinkError, match="Google Maps"):
        L.start(1, "https://open.spotify.com/playlist/x")


# ── pasted into a search box ──

def test_search_offers_the_playlist_and_asks_nobody(monkeypatch):
    from core.search import by_id, link_resolver
    monkeypatch.setattr(link_resolver, "_default_client_resolver", lambda _d: pytest.fail("asked a catalog"))
    for url in (TOUR, DIR + "A/B"):
        got = link_resolver.resolve_music_link(url)
        assert got["available"] and got["kind"] == "playlist" and got["from_link"]
        assert got["actions"]["import_playlist"] and not got["actions"]["wishlist"]
        # the manager's search can't make one, so it says where
        said = by_id.resolve_identifier(url, None, client_resolver=lambda _s: None)
        assert "Add by link" in said["message"] and not said["available"]
