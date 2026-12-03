"""Shows near you: one area search, matched against every artist you care about."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from core.discovery import nearby_shows as N
from database.music_database import MusicDatabase


class Res:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status

    def json(self):
        return self._body


def _ev(eid, day, *acts, lat=45.52, lon=-122.68, when=None):
    return {"id": eid, "name": f"{acts[0]} live", "url": f"https://tm/{eid}",
            "dates": {"start": {"localDate": day, **({"dateTime": when} if when else {})}},
            "_embedded": {"attractions": [{"name": a} for a in acts],
                          "venues": [{"name": "Crystal Ballroom", "city": {"name": "Portland"},
                                      "country": {"name": "United States Of America", "countryCode": "US"},
                                      "location": {"latitude": str(lat), "longitude": str(lon)}}]}}


class FakeTM:
    def __init__(self, pages, status=200):
        self.pages, self.status, self.calls = pages, status, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(dict(params or {}))
        if self.status != 200:
            return Res({}, self.status)
        page = int((params or {}).get("page", 0))
        events = self.pages[page] if page < len(self.pages) else []
        return Res({"_embedded": {"events": events}, "page": {"totalPages": len(self.pages)}})


AREA = {"label": "Portland, Oregon", "lat": 45.5234, "lon": -122.6762, "radius_km": 80, "country_code": "US"}


@pytest.fixture(autouse=True)
def _fresh_module_state():
    # the search slots and the artist cache live in the module: one test's
    # leftovers would make the next one wait or read the wrong artists
    N._running.clear()
    N.forget_artists()
    yield
    N._running.clear()
    N.forget_artists()


@pytest.fixture()
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / "m.db"))
    d.add_artist_to_watchlist("sp-tool", "Tool", profile_id=1, source="spotify")
    with d._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (1, 'Deftones', 'deftones')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, origin) VALUES (10, 'White Pony', 1, 'library')")
        tid = conn.execute("INSERT INTO lib2_tracks (title, album_id) VALUES ('Change', 10)").lastrowid
        conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, '/m/1.flac', 1)", (tid,))
        conn.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, similarity_rank, "
                     "occurrence_count, profile_id) VALUES ('sp-tool', 'Soen', 1, 3, 1)")
        conn.commit()
    return d


def test_geohash_is_the_standard_one():
    assert N.geohash(57.64911, 10.40744, 11) == "u4pruydqqvj"


def test_one_area_search_pages_through_and_sends_no_ip_just_the_point():
    tm = FakeTM([[_ev("a", "2026-12-10", "Tool")], [_ev("b", "2026-12-11", "Soen"), _ev("a", "2026-12-10", "Tool")]])
    out = N.search_area(AREA, "KEY", tm, now=datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert [e["id"] for e in out] == ["a", "b"], "a repeat across pages counts once"
    p = tm.calls[0]
    assert p["geoPoint"] == N.geohash(AREA["lat"], AREA["lon"], 7) and p["radius"] == 80 and p["unit"] == "km"
    assert p["classificationName"] == "music" and p["size"] * N.MAX_PAGES <= 1000
    assert [c["page"] for c in tm.calls] == [0, 1]
    assert out[0]["km"] is not None and out[0]["km"] < 5


def test_shows_match_every_kind_of_your_artist_and_say_why(db):
    events = [_ev("1", "2026-12-10", "Tool"), _ev("2", "2026-12-11", "Deftones"), _ev("3", "2026-12-12", "Soen"),
              _ev("4", "2026-12-13", "Tool Tribute Night"), _ev("5", "2026-12-14", "Stranger", "Deftones")]
    parsed = [N._event(e, AREA["lat"], AREA["lon"]) for e in events]
    got = {s["id"]: s for s in N.matches(parsed, N.your_artists(db, 1))}
    assert got["1"]["reason"] == "watchlist" and got["2"]["reason"] == "library"
    assert got["3"]["reason"] == "recommended"
    assert "4" not in got, "a name in the event title is not the artist"
    assert got["5"]["artist_name"] == "Deftones", "the act you know leads a shared bill"


def test_the_area_is_per_profile_and_checked(db):
    N.set_area(db, 1, AREA)
    assert N.get_area(db, 1)["label"] == "Portland, Oregon" and N.get_area(db, 2) is None
    assert N.set_area(db, 1, {**AREA, "radius_km": 9000})["radius_km"] == N.RADIUS_KM[1]
    with pytest.raises(ValueError):
        N.set_area(db, 1, {"lat": 120, "lon": 0})
    N.set_area(db, 1, None)
    assert N.get_area(db, 1) is None


def test_a_failed_search_keeps_the_last_good_shows_and_retries_soon(db, monkeypatch):
    N.set_area(db, 1, AREA)
    assert N.refresh(db, AREA, "KEY", FakeTM([[_ev("1", "2026-12-10", "Tool")]]))
    assert not N.refresh(db, AREA, "KEY", FakeTM([], status=401))
    cached = N.cached_events(db, AREA)
    assert [e["id"] for e in cached["events"]] == ["1"] and "rejected" in cached["error"]
    started = []
    monkeypatch.setattr(N.threading, "Thread",
                        lambda target, name, daemon: type("T", (), {"start": lambda self: started.append(name)})())
    with db._get_connection() as conn:
        conn.execute("UPDATE concert_area_events SET fetched_at = fetched_at - 3600")
        conn.commit()
    assert N.refresh_if_stale(db, AREA, "KEY") is True, "an hour after a failure it tries again"


def test_the_inbox_takes_its_concerts_from_the_area(db, monkeypatch):
    from core import concerts_client
    from core.discovery import inbox
    monkeypatch.setattr(concerts_client, "_cfg", lambda path, default="": "KEY" if "ticketmaster" in path else default)
    N.set_area(db, 1, AREA)
    monkeypatch.setattr(N, "refresh", lambda database, area, key, http=None: None)
    with db._get_connection() as conn:
        N.ensure_tables(conn)
        events = [N._event(_ev("1", "2026-12-10", "Tool"), AREA["lat"], AREA["lon"]),
                  N._event(_ev("3", "2026-12-12", "Soen"), AREA["lat"], AREA["lon"])]
        conn.execute("INSERT INTO concert_area_events (area_key, fetched_at, events_json) VALUES (?, ?, ?)",
                     (N.area_key(AREA), N.time.time(), json.dumps(events)))
        conn.commit()
    assert inbox.collect_concerts(db, 1) == 1, "the inbox is for what you watch, own or play, not recs"
    with db._get_connection() as conn:
        rows = conn.execute("SELECT artist_name, payload_json FROM discovery_inbox WHERE kind = 'concert'").fetchall()
    assert [r[0] for r in rows] == ["Tool"] and json.loads(rows[0][1])["km"] is not None


def test_the_calendar_file_is_valid_and_escaped():
    shows = [{"id": "1", "datetime": "2026-12-10T04:00:00Z", "title": "Tool, live; again", "venue": "Moda",
              "city": "Portland", "url": "https://tm/1"},
             {"id": "2", "datetime": "2026-12-11", "title": "Soen", "venue": "", "city": "Portland"}]
    text = N.ics(shows, now=datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert "SUMMARY:Tool\\, live\\; again" in text
    assert "DTSTART:20261210T040000Z" in text and "DTSTART;VALUE=DATE:20261211" in text


@pytest.fixture()
def client(db, monkeypatch):
    import api.discover_routes as routes
    import web_server
    monkeypatch.setattr('database.music_database.get_database', lambda *a, **k: db)
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: db)
    monkeypatch.setattr('core.profile_context.get_current_profile_id', lambda: 1)
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: 1)
    monkeypatch.setattr(routes, '_ticketmaster_key', lambda: "KEY")
    monkeypatch.setattr(N, 'refresh_if_stale', lambda *a, **k: False)
    from core.discovery import inbox
    inbox_refreshes = []
    monkeypatch.setattr(inbox, 'refresh_in_background', lambda d, pid: inbox_refreshes.append(pid) or True)
    web_server.app.inbox_refreshes = inbox_refreshes
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_the_routes(client, db, monkeypatch):
    assert client.get('/api/discover/shows').get_json()["area"] is None
    assert client.put('/api/discover/shows/area', json={"lat": 999, "lon": 0}).status_code == 400
    assert client.put('/api/discover/shows/area', json=AREA).get_json()["area"]["label"] == "Portland, Oregon"
    with db._get_connection() as conn:
        events = [N._event(_ev("1", "2026-12-10", "Tool"), AREA["lat"], AREA["lon"]),
                  N._event(_ev("3", "2026-12-12", "Soen"), AREA["lat"], AREA["lon"])]
        conn.execute("INSERT INTO concert_area_events (area_key, fetched_at, events_json) VALUES (?, ?, ?)",
                     (N.area_key(AREA), N.time.time(), json.dumps(events)))
        conn.commit()
    body = client.get('/api/discover/shows').get_json()
    assert {s["artist_name"] for s in body["shows"]} == {"Tool", "Soen"}
    assert client.get('/api/discover/shows.ics').data.count(b"BEGIN:VEVENT") == 2
    one = client.get('/api/discover/shows.ics?id=1')
    assert one.data.count(b"BEGIN:VEVENT") == 1 and b"Tool live" in one.data, "one show's own calendar file"
    assert client.get('/api/discover/shows.ics?id=nope').data.count(b"BEGIN:VEVENT") == 0
    db.add_blocklist_entry(1, 'artist', 'Soen')
    assert {s["artist_name"] for s in client.get('/api/discover/shows').get_json()["shows"]} == {"Tool"}
    cal = client.get('/api/discover/shows.ics')
    assert cal.mimetype == 'text/calendar' and b"Tool live" in cal.data and b"Soen" not in cal.data
    monkeypatch.setattr(N, 'geocode', lambda q, http=None: [{"label": q, "lat": 1, "lon": 2, "country_code": "US"}])
    assert client.get('/api/discover/shows/places?q=97201').get_json()["places"][0]["label"] == "97201"
    assert client.put('/api/discover/shows/area', json={"area": None}).get_json()["area"] is None


def _cache(db, area, events, *, error=None, age_s=0):
    with db._get_connection() as conn:
        N.ensure_tables(conn)
        conn.execute("INSERT OR REPLACE INTO concert_area_events (area_key, fetched_at, events_json, error) "
                     "VALUES (?, ?, ?, ?)", (N.area_key(area), N.time.time() - age_s,
                                             json.dumps([N._event(e, area["lat"], area["lon"]) for e in events]),
                                             error))
        conn.commit()


def test_the_page_doesnt_rescan_your_library_on_every_ask(db, monkeypatch):
    # boulder's owned-artist read takes 3-5 s, and the page asks every few
    # seconds while a search runs. it was run on every one of them
    N.set_area(db, 1, AREA)
    _cache(db, AREA, [_ev("1", "2026-12-10", "Tool")])
    calls = []
    real = N.your_artists
    monkeypatch.setattr(N, "your_artists", lambda d, pid, **k: calls.append(pid) or real(d, pid, **k))
    for _ in range(3):
        out = N.for_profile(db, 1, "KEY")
    assert [s["artist_name"] for s in out["shows"]] == ["Tool"]
    assert calls == [1], "read once, then kept"
    monkeypatch.setattr(N.time, "time", lambda: 10**10)
    N.artists_for(db, 1)
    assert calls == [1, 1], "half an hour later it reads again"


def test_the_inbox_waits_for_the_running_search_instead_of_asking_twice(db, monkeypatch):
    import threading
    from core import concerts_client
    from core.discovery import inbox
    monkeypatch.setattr(concerts_client, "_cfg", lambda path, default="": "KEY" if "ticketmaster" in path else default)
    N.set_area(db, 1, AREA)
    asked = []
    release = threading.Event()

    def slow_refresh(database, area, key, http=None):
        asked.append(key)
        release.wait(5)
        _cache(database, area, [_ev("1", "2026-12-10", "Tool")])
        return True
    monkeypatch.setattr(N, "refresh", slow_refresh)
    assert N.refresh_if_stale(db, AREA, "KEY") is True
    got = []
    # the page's search is running when the inbox refresh comes along
    waiter = threading.Thread(target=lambda: got.append(inbox.collect_concerts(db, 1)))
    waiter.start()
    release.set()
    waiter.join(10)
    for t in threading.enumerate():
        if t.name.startswith("nearby-shows-"):
            t.join(10)
    assert asked == ["KEY"], "one ticketmaster search, not two"
    assert got == [1], "and the inbox got what that search found"
    assert not N.is_running(AREA)


def test_setting_an_area_clears_the_old_nationwide_concerts_from_the_inbox(db, monkeypatch):
    from core import concerts_client
    from core.discovery import inbox
    monkeypatch.setattr(concerts_client, "_cfg", lambda path, default="": "KEY" if "ticketmaster" in path else default)
    # what the per-artist lookup left before the area: vancouver, a saved one
    inbox.upsert(db, 1, 'concert', inbox.item_key("Tool", "2026-12-03", "Rogers Arena"),
                 title="Rogers Arena · Vancouver", artist_name="Tool", item_date="2026-12-03")
    kept = inbox.upsert(db, 1, 'concert', inbox.item_key("Tool", "2026-12-05", "Intuit Dome"),
                        title="Intuit Dome · Inglewood", artist_name="Tool", item_date="2026-12-05")
    inbox.set_state(db, 1, kept, 'saved')
    N.set_area(db, 1, AREA)
    _cache(db, AREA, [_ev("1", "2026-12-10", "Tool")])
    assert inbox.collect_concerts(db, 1) == 1
    with db._get_connection() as conn:
        rows = conn.execute("SELECT title, state FROM discovery_inbox WHERE kind = 'concert' "
                            "ORDER BY item_date").fetchall()
    assert [tuple(r) for r in rows] == [("Intuit Dome · Inglewood", "saved"), ("Crystal Ballroom · Portland", "unread")]


def test_saving_an_area_says_the_search_is_on_and_brings_the_inbox_along(client, db, monkeypatch):
    import web_server
    monkeypatch.setattr(N, 'refresh_if_stale', lambda *a, **k: True)
    body = client.put('/api/discover/shows/area', json=AREA).get_json()
    assert body["refreshing"] is True and body["configured"] is True
    assert web_server.app.inbox_refreshes == [1]


def test_saving_an_area_without_a_key_says_so(client, db, monkeypatch):
    import api.discover_routes as routes
    import web_server
    monkeypatch.setattr(routes, '_ticketmaster_key', lambda: None)
    body = client.put('/api/discover/shows/area', json=AREA).get_json()
    assert body["area"]["label"] == "Portland, Oregon"
    assert body["configured"] is False and body["refreshing"] is False
    assert web_server.app.inbox_refreshes == []
    shows = client.get('/api/discover/shows').get_json()
    assert shows["configured"] is False and shows["area"]["label"] == "Portland, Oregon"
