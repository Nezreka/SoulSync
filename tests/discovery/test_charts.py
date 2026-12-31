"""charts: a country's most played, how each moved, and what you own."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from core.discovery import charts as C


class Res:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status

    def json(self):
        return self._body


class FakeHttp:
    def __init__(self):
        self.urls = []
        self.apple_status = 200

    def get(self, url, timeout=None, headers=None):
        self.urls.append(url)
        if "/user/" in url:
            return Res({"data": [
                {"id": 11, "title": "Top France"}, {"id": 12, "title": "Top France 2025"},
                {"id": 13, "title": "Top Femmes France"}, {"id": 14, "title": "Top USA"},
                {"id": 15, "title": "Top Worldwide"}]})
        if "/playlist/" in url:
            pid = url.split("/playlist/")[1].split("/")[0]
            return Res({"data": [
                {"id": 100 + i, "title": f"Song {pid}-{i}", "artist": {"name": f"Artist {i}"},
                 "album": {"title": "LP", "cover_medium": "http://img"}} for i in range(1, 4)]})
        if "marketingtools.apple.com" in url:
            if self.apple_status != 200:
                return Res({}, self.apple_status)
            return Res({"feed": {"results": [
                {"id": "9", "name": "Big Album", "artistName": "Star", "artworkUrl100": "http://a/100x100bb.jpg"}]}})
        raise AssertionError(url)


@pytest.fixture(autouse=True)
def fresh_cache():
    C._deezer_lists.update(at=0.0, by_code={})
    yield
    C._deezer_lists.update(at=0.0, by_code={})
    for state in (C._running, C._fetched, C._published, C._deezer_missed):
        state.clear()


def test_deezers_country_lists_not_the_yearly_ones():
    by = C.deezer_chart_playlists(FakeHttp())
    assert by == {"fr": "11", "us": "14", "world": "15"}


def test_songs_come_from_deezer_and_albums_from_apple():
    http = FakeHttp()
    src, rows, pid = C.fetch("fr", "songs", http)
    assert (src, pid, len(rows), rows[0]["rank"], rows[0]["deezer_id"]) == ("deezer", "11", 3, 1, "101")
    src, rows, pid = C.fetch("us", "albums", http)
    assert (src, rows[0]["title"], rows[0]["image"]) == ("apple", "Big Album", "http://a/300x300bb.jpg")


def test_a_country_deezer_has_no_list_for_falls_back_to_apple_songs():
    src, rows, pid = C.fetch("jp", "songs", FakeHttp())
    assert src == "apple" and pid is None and rows


def _rows(order):
    return [{"rank": i, "title": t, "artist": "A", "album": None, "image": None} for i, t in enumerate(order, 1)]


class StyleHttp(FakeHttp):
    """deezer's genre charts and itunes' list per country and genre"""
    def get(self, url, timeout=None, headers=None):
        if "api.deezer.com/chart/" in url:
            self.urls.append(url)
            if "/albums" in url:
                return Res({"data": [{"id": 7, "title": "Big LP", "artist": {"name": "Star"}, "cover_medium": "http://c"}]})
            return Res({"data": [{"id": 70, "title": "Loud Song", "artist": {"name": "Star"},
                                  "album": {"id": 7, "title": "Big LP", "cover_medium": "http://c"}}]})
        if "itunes.apple.com" in url:
            self.urls.append(url)
            entry = {"im:name": {"label": "Local Song"}, "im:artist": {"label": "Local Star"},
                     "im:collection": {"im:name": {"label": "Local LP"}},
                     "im:image": [{"label": "http://i/55x55bb.png"}, {"label": "http://i/170x170bb.png"}],
                     "id": {"label": "http://x", "attributes": {"im:id": "42"}}}
            return Res({"feed": {"entry": entry if "genre=18" in url else [entry]}})
        return super().get(url, timeout, headers)


def test_the_world_is_deezers_for_songs_and_albums_and_never_apples_us_list():
    http = StyleHttp()
    assert C.fetch("world", "songs", http)[0::2] == ("deezer", "15")
    src, rows, _ = C.fetch("world", "albums", http)
    assert src == "deezer" and rows[0]["title"] == "Big LP" and rows[0]["album_id"] == "7"
    # deezer down: no chart, rather than the american one under the world's name
    assert C.fetch("world", "songs", DeezerDown())[1] == []


def test_a_style_is_deezers_for_the_world_and_itunes_for_a_country():
    http = StyleHttp()
    src, rows, pid = C.fetch(C.chart_key("world", "rock"), "songs", http)
    assert (src, pid, rows[0]["title"]) == ("deezer", None, "Loud Song")
    assert "/chart/152/tracks" in http.urls[-1]
    src, rows, _ = C.fetch(C.chart_key("fr", "rock"), "songs", http)
    assert src == "itunes" and "/fr/rss/topsongs/" in http.urls[-1] and "genre=21" in http.urls[-1]
    assert rows == [{"rank": 1, "title": "Local Song", "artist": "Local Star", "album": "Local LP",
                     "image": "http://i/300x300bb.png", "apple_id": "42"}]
    # a list of one comes without the list
    src, rows, _ = C.fetch(C.chart_key("fr", "rap"), "albums", http)
    assert "topalbums" in http.urls[-1] and [r["album"] for r in rows] == ["Local Song"]


def test_the_world_leads_the_countries(monkeypatch):
    monkeypatch.setattr(C, "_warm_deezer_lists", lambda http=None: None)
    assert [r["code"] for r in C.regions(http=None)][:2] == ["world", "dz"]


def test_movement_new_back_peak_and_days_at_one():
    conn = sqlite3.connect(":memory:")
    C.store(conn, "fr", "songs", "deezer", _rows(["x", "y", "z"]), "11", day="2026-11-28")
    C.store(conn, "fr", "songs", "deezer", _rows(["x", "y"]), "11", day="2026-11-29")
    C.store(conn, "fr", "songs", "deezer", _rows(["y", "x", "n", "z"]), "11", day="2026-11-30")
    out = C.read(conn, "fr", "songs")
    by = {r["title"]: r for r in out["rows"]}
    assert by["y"]["move"] == 1 and by["x"]["move"] == -1
    assert by["n"]["move"] == "new"
    assert by["z"]["move"] == "back", "it was on the chart before, just not yesterday"
    assert by["x"]["days_at_1"] == 2 and by["y"]["days_at_1"] == 1
    assert by["y"]["peak"] == 1 and by["z"]["days_on_chart"] == 2
    assert out["day"] == "2026-11-30"


def test_days_at_one_counts_the_last_two_weeks_only():
    conn = sqlite3.connect(":memory:")
    C.store(conn, "fr", "songs", "deezer", _rows(["x"]), "11", day="2026-11-01")
    C.store(conn, "fr", "songs", "deezer", _rows(["x"]), "11", day="2026-11-30")
    assert C.read(conn, "fr", "songs")["rows"][0]["days_at_1"] == 1


def test_a_first_snapshot_has_no_movement():
    conn = sqlite3.connect(":memory:")
    C.store(conn, "fr", "songs", "deezer", _rows(["x"]), "11", day="2026-11-30")
    assert C.read(conn, "fr", "songs")["rows"][0]["move"] is None


def test_snapshots_are_kept_thirty_days():
    conn = sqlite3.connect(":memory:")
    C.store(conn, "fr", "songs", "deezer", _rows(["x"]), "11", day="2026-10-01")
    C.store(conn, "fr", "songs", "deezer", _rows(["x"]), "11", day="2026-11-30")
    days = [r[0] for r in conn.execute("SELECT DISTINCT day FROM chart_entries")]
    assert days == ["2026-11-30"]


def test_the_same_song_matches_across_feat_and_remaster_spellings():
    assert C.row_key("Justice", "Song (feat. SZA)") == C.row_key("justice", "Song")
    assert C.row_key("A", "Song - Remastered 2011") != C.row_key("A", "Other")


class Db:
    def __init__(self, path, owned=()):
        self.path, self.owned = path, set(owned)

    def _get_connection(self):
        return sqlite3.connect(self.path)

    def check_track_exists(self, title, artist):
        return (object() if title in self.owned else None), 1.0

    def check_album_exists(self, title, artist):
        return (object() if title in self.owned else None), 1.0


def test_a_refresh_stores_ownership_and_a_failure_keeps_the_last_snapshot(tmp_path):
    db = Db(str(tmp_path / "c.db"), owned={"Song 11-1"})
    assert C.refresh(db, "fr", "songs", FakeHttp())
    with db._get_connection() as conn:
        rows = C.read(conn, "fr", "songs")["rows"]
    assert [r["owned"] for r in rows] == [True, False, False]

    class Down(FakeHttp):
        def get(self, url, timeout=None, headers=None):
            raise ConnectionError("deezer is down")
    C._deezer_lists.update(at=0.0, by_code={})
    assert not C.refresh(db, "fr", "songs", Down())
    with db._get_connection() as conn:
        out = C.read(conn, "fr", "songs")
    assert len(out["rows"]) == 3 and "down" in out["error"]


def test_the_region_is_the_profiles_own(tmp_path, monkeypatch):
    db = Db(str(tmp_path / "c.db"))
    assert C.profile_region(db, 2) == "us"
    assert C.set_profile_region(db, 2, "FR")
    assert not C.set_profile_region(db, 2, "atlantis")
    assert C.profile_region(db, 2) == "fr" and C.profile_region(db, 3) == "us"


# ── the routes ──────────────────────────────────────────────────────────────

pytest.importorskip("flask")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import api.discover_routes as routes
    import web_server
    from database.music_database import MusicDatabase
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    monkeypatch.setattr('database.music_database.get_database', lambda *a, **k: mdb)
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: mdb)
    monkeypatch.setattr('core.profile_context.get_current_profile_id', lambda: 1)
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: 1)
    monkeypatch.setattr(C, 'refresh_if_stale', lambda db, region, kind, force=False, interactive=False: False)
    # hermetic: the region list never reaches deezer from a test
    monkeypatch.setattr(C, '_warm_deezer_lists', lambda http=None: None)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client(), mdb


def test_the_chart_route_and_saving_it_as_a_playlist(client):
    http, mdb = client
    with mdb._get_connection() as conn:
        C.store(conn, "fr", "songs", "deezer", [
            {"rank": 1, "title": "One", "artist": "A", "album": "LP", "image": None, "deezer_id": "101"},
            {"rank": 2, "title": "Two", "artist": "B", "album": "LP", "image": None, "deezer_id": "102"}],
            "11", day="2026-11-30")
        conn.commit()
    body = http.get('/api/discover/charts?kind=songs&region=fr').get_json()
    assert body["success"] and [r["title"] for r in body["rows"]] == ["One", "Two"]
    assert body["country"] == "France" and body["can_save"]
    assert http.get('/api/discover/charts?kind=videos').status_code == 400
    assert http.get('/api/discover/charts?region=atlantis').status_code == 400
    saved = http.post('/api/discover/charts/save', json={"region": "fr"}).get_json()
    assert saved["success"]
    pl = mdb.get_mirrored_playlist(saved["playlist_id"])
    assert pl["name"] == "Top France" and pl["source"] == "deezer"
    # a blocked artist never shows on a chart, nor in a kept one
    mdb.add_blocklist_entry(1, 'artist', 'B')
    body = http.get('/api/discover/charts?kind=songs&region=fr').get_json()
    assert [r["title"] for r in body["rows"]] == ["One"]
    again = http.post('/api/discover/charts/save', json={"region": "fr"}).get_json()
    tracks = mdb.get_mirrored_playlist_tracks(again["playlist_id"])
    assert [t["track_name"] for t in tracks] == ["One"]


def test_a_style_is_its_own_chart_and_can_not_be_kept(client, monkeypatch):
    http, mdb = client
    monkeypatch.setattr(C, "refresh_if_stale", lambda *a, **k: False)
    with mdb._get_connection() as conn:
        C.store(conn, "fr", "songs", "deezer", [{"rank": 1, "title": "All", "artist": "A"}], "11", day="2026-11-30")
        C.store(conn, "fr:rock", "songs", "itunes", [{"rank": 1, "title": "Loud", "artist": "B"}], None,
                day="2026-11-30")
        conn.commit()
    body = http.get('/api/discover/charts?region=fr&style=rock').get_json()
    assert [r["title"] for r in body["rows"]] == ["Loud"]
    assert (body["region"], body["style"], body["country"]) == ("fr", "rock", "France")
    assert body["source"] == "itunes" and not body["can_save"]
    assert [r["title"] for r in http.get('/api/discover/charts?region=fr').get_json()["rows"]] == ["All"]
    assert http.get('/api/discover/charts?region=fr&style=polka').status_code == 400
    styles = http.get('/api/discover/charts/regions').get_json()["styles"]
    assert {"id": "rock", "name": "Rock"} in styles


def test_the_region_routes(client):
    http, _ = client
    assert http.put('/api/discover/charts/region', json={"region": "world"}).get_json()["region"] == "world"
    assert http.put('/api/discover/charts/region', json={"region": "de"}).get_json()["region"] == "de"
    assert http.put('/api/discover/charts/region', json={"region": "zz"}).status_code == 400
    body = http.get('/api/discover/charts/regions').get_json()
    assert body["region"] == "de" and any(r["code"] == "de" for r in body["regions"])


class DeezerDown(FakeHttp):
    def get(self, url, timeout=None, headers=None):
        if "deezer.com" in url:
            self.urls.append(url)
            raise ConnectionError("deezer is down")
        return super().get(url, timeout, headers)


def test_deezer_down_still_gives_the_song_chart_from_apple():
    src, rows, pid = C.fetch("fr", "songs", DeezerDown())
    assert src == "apple" and rows and rows[0]["title"] == "Big Album" and pid is None


def test_a_failed_fetch_is_tried_again_in_minutes_not_hours(tmp_path, monkeypatch):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "m.db"))
    started = []
    monkeypatch.setattr(C.threading, "Thread",
                        lambda target, name, daemon: type("T", (), {"start": lambda self: started.append(name)})())
    with db._get_connection() as conn:
        C.ensure_tables(conn)
        conn.execute("INSERT INTO chart_fetches (region, kind, fetched_at, error) VALUES ('fr', 'songs', ?, 'boom')",
                     (time.time() - 20 * 60,))
        conn.execute("INSERT INTO chart_fetches (region, kind, fetched_at, error) VALUES ('de', 'songs', ?, NULL)",
                     (time.time() - 20 * 60,))
        conn.commit()
    assert C.refresh_if_stale(db, "fr", "songs") is True, "failed 20 min ago: try again"
    assert C.refresh_if_stale(db, "de", "songs") is False, "fine 20 min ago: still fresh"


def test_the_region_list_never_waits_on_deezer(monkeypatch):
    warmed = []
    monkeypatch.setattr(C, "_warm_deezer_lists", lambda http=None: warmed.append(1))
    out = C.regions(http=None)   # any http call would blow up
    assert any(r["code"] == "fr" for r in out) and not any(r["deezer"] for r in out)
    assert warmed == [1], "a missing deezer list is fetched in the background"
    C._deezer_lists.update(at=time.time(), by_code={"fr": "11"})
    assert next(r for r in C.regions(http=None) if r["code"] == "fr")["deezer"] is True


# ── a person never waits behind background work (Boulder: albums and a new
# country loaded forever while the watchlist scanner was on deezer) ─────────

@pytest.fixture()
def busy_deezer():
    """the shared deezer budget queued a minute deep by background callers"""
    from core import deezer_throttle as T
    T._reset_for_tests()
    for _ in range(T.MAX_PER_WINDOW * 12):
        T.reserve_slot()
    yield T
    T._reset_for_tests()


def test_a_cold_song_chart_jumps_a_busy_deezer_queue(busy_deezer):
    started = time.monotonic()
    src, rows, pid = C.fetch("fr", "songs", FakeHttp(), interactive=True)
    assert src == "deezer" and rows, "deezer's own chart, not apple's stand-in"
    assert time.monotonic() - started < 2, "a person waited behind the scanners"


def test_a_background_refresh_still_queues(busy_deezer, monkeypatch):
    waits = []
    monkeypatch.setattr(busy_deezer, "wait_for_slot",
                        lambda max_wait_seconds=None, interactive=False: waits.append(interactive) or True)
    C.fetch("fr", "songs", FakeHttp())
    assert waits and not any(waits), "only a page someone is looking at jumps the queue"


def test_when_deezer_wont_answer_in_time_apple_does_and_deezer_is_asked_again_soon(tmp_path, monkeypatch):
    from core import deezer_throttle as T
    monkeypatch.setattr(T, "wait_for_slot", lambda max_wait_seconds=None, interactive=False: False)
    src, rows, _ = C.fetch("fr", "songs", FakeHttp(), interactive=True)
    assert src == "apple" and rows
    db = Db(str(tmp_path / "c.db"))
    with db._get_connection() as conn:
        C.store(conn, "fr", "songs", "apple", rows, None, now=time.time() - 20 * 60)
        conn.commit()
    monkeypatch.setattr(C.threading, "Thread",
                        lambda target, name, daemon: type("T", (), {"start": lambda self: None})())
    try:
        assert C.refresh_if_stale(db, "fr", "songs") is True, "apple stood in 20 min ago: try deezer again"
    finally:
        C._running.clear()
        C._deezer_missed.clear()


def test_movement_never_compares_apple_with_deezer():
    conn = sqlite3.connect(":memory:")
    C.store(conn, "fr", "songs", "deezer", _rows(["x", "y"]), "11", day="2026-11-29")
    C.store(conn, "fr", "songs", "apple", _rows(["y", "x"]), None, day="2026-11-30")
    out = C.read(conn, "fr", "songs")
    assert [r["move"] for r in out["rows"]] == [None, None], "a different list, not a reshuffle"


def test_reading_a_chart_takes_no_write_lock_once_the_tables_exist():
    # CREATE TABLE IF NOT EXISTS queued 4 s behind the scanners on every view
    conn = sqlite3.connect(":memory:")
    C.ensure_tables(conn)
    seen = []
    conn.set_trace_callback(seen.append)
    C.read(conn, "fr", "songs")
    assert not [q for q in seen if q.lstrip().upper().startswith(("CREATE", "ALTER"))], seen


def test_an_older_chart_table_gains_the_file_path_column():
    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE chart_entries (source TEXT, region TEXT, kind TEXT, day TEXT, rank INTEGER,
                    row_key TEXT, title TEXT, artist TEXT, album TEXT, image TEXT, deezer_id TEXT,
                    apple_id TEXT, owned INTEGER, PRIMARY KEY (source, region, kind, day, rank))""")
    C.ensure_tables(conn)
    assert "file_path" in {r[1] for r in conn.execute("PRAGMA table_info(chart_entries)")}


class SlowOwnedDb(Db):
    """ownership is the slow part on a big library"""
    def __init__(self, path, gate):
        super().__init__(path, owned={"Song 11-1"})
        self.gate = gate

    def check_track_exists(self, title, artist):
        self.gate.wait(5)
        return super().check_track_exists(title, artist)


def test_the_rows_are_there_before_ownership_is_worked_out(tmp_path):
    gate = threading.Event()
    db = SlowOwnedDb(str(tmp_path / "c.db"), gate)
    t = threading.Thread(target=C.refresh, args=(db, "fr", "songs", FakeHttp()))
    t.start()
    try:
        deadline = time.monotonic() + 3
        rows = []
        while time.monotonic() < deadline and not rows:
            with db._get_connection() as conn:
                rows = C.read(conn, "fr", "songs")["rows"]
            time.sleep(0.02)
        assert len(rows) == 3 and rows[0]["owned"] is None, "the list waited on the matcher"
    finally:
        gate.set()
        t.join(10)
    with db._get_connection() as conn:
        rows = C.read(conn, "fr", "songs")["rows"]
    assert [r["owned"] for r in rows] == [True, False, False]


def test_a_refetch_keeps_the_badges_it_knew_while_checking_again():
    conn = sqlite3.connect(":memory:")
    first = _rows(["x", "y"])
    first[0].update(owned=1, file_path="/m/x.flac")
    first[1]["owned"] = 0
    C.store(conn, "fr", "songs", "deezer", first, "11", day="2026-11-30")
    C.store(conn, "fr", "songs", "deezer", _rows(["y", "x"]), "11", day="2026-12-01")
    by = {r["title"]: r for r in C.read(conn, "fr", "songs")["rows"]}
    assert by["x"]["owned"] is True and by["x"]["file_path"] == "/m/x.flac"
    assert by["y"]["owned"] is False and by["y"]["file_path"] is None


# the route, cold: the first answer carries the rows

@pytest.fixture()
def live_client(tmp_path, monkeypatch):
    import api.discover_routes as routes
    import web_server
    from database.music_database import MusicDatabase
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: mdb)
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: 1)
    monkeypatch.setattr(C, '_warm_deezer_lists', lambda http=None: None)
    monkeypatch.setattr(C, '_owned', lambda db, kind, rows, budget_s=60.0: None)
    threads = []
    real_thread = threading.Thread

    def tracked(*a, **k):
        t = real_thread(*a, **k)
        if str(k.get("name") or "").startswith("chart-"):
            threads.append(t)
        return t
    monkeypatch.setattr(C.threading, "Thread", tracked)
    web_server.app.config['TESTING'] = True
    yield web_server.app.test_client(), mdb, monkeypatch
    for t in threads:
        t.join(15)
    C._running.clear()
    C._fetched.clear()
    C._published.clear()
    C._deezer_missed.clear()


def _route_http(monkeypatch, http):
    real = C.refresh
    monkeypatch.setattr(C, "refresh", lambda db, region, kind, http_=None, interactive=False:
                        real(db, region, kind, http, interactive))


class SlowHttp(FakeHttp):
    """apple and deezer take a moment, like they do"""
    def get(self, url, timeout=None, headers=None):
        time.sleep(0.4)
        return super().get(url, timeout, headers)


def test_a_cold_album_chart_answers_with_its_rows(live_client):
    client, _, mp = live_client
    _route_http(mp, SlowHttp())
    started = time.monotonic()
    body = client.get('/api/discover/charts?kind=albums&region=us').get_json()
    assert body["success"] and [r["title"] for r in body["rows"]] == ["Big Album"]
    assert body["source"] == "apple" and time.monotonic() - started < C.COLD_WAIT_S


def test_a_cold_song_chart_answers_with_deezers_rows_under_a_busy_queue(live_client, busy_deezer):
    client, _, mp = live_client
    _route_http(mp, SlowHttp())
    # a loaded ci runner can pass the 4 s page wait; the queue here is a minute deep,
    # so 20 s still fails if deezer stops jumping it
    real_wait = C.wait_for_rows
    mp.setattr(C, "wait_for_rows", lambda region, kind, timeout=None: real_wait(region, kind, 20.0))
    body = client.get('/api/discover/charts?kind=songs&region=fr').get_json()
    assert body["source"] == "deezer" and len(body["rows"]) == 3


def test_a_fetch_waiting_on_the_db_lock_is_shown_from_memory(live_client):
    client, _, mp = live_client
    _route_http(mp, FakeHttp())
    gate = threading.Event()
    real_store = C.store
    mp.setattr(C, "store", lambda *a, **k: (gate.wait(10), real_store(*a, **k))[1])
    try:
        body = client.get('/api/discover/charts?kind=albums&region=us').get_json()
        assert [r["title"] for r in body["rows"]] == ["Big Album"] and body["refreshing"]
    finally:
        gate.set()


def test_a_cached_chart_answers_at_once_while_its_refresh_is_stuck(live_client):
    client, mdb, mp = live_client
    with mdb._get_connection() as conn:
        C.store(conn, "us", "albums", "apple", _rows(["Old"]), None, now=time.time() - 6 * 3600)
        conn.commit()
    gate = threading.Event()
    mp.setattr(C, "refresh", lambda *a, **k: gate.wait(10))
    try:
        started = time.monotonic()
        body = client.get('/api/discover/charts?kind=albums&region=us').get_json()
        assert time.monotonic() - started < 1.0
        assert [r["title"] for r in body["rows"]] == ["Old"] and body["refreshing"]
    finally:
        gate.set()


def test_a_failed_cold_chart_says_so_and_try_again_fetches_now(live_client):
    client, _, mp = live_client
    http = FakeHttp()
    http.apple_status = 503
    _route_http(mp, http)
    body = client.get('/api/discover/charts?kind=albums&region=us').get_json()
    assert body["success"] and body["rows"] == [] and body["error"] and not body["refreshing"]
    # a minute later the page asks again: no refetch on its own for 15 min
    again = client.get('/api/discover/charts?kind=albums&region=us').get_json()
    assert not again["refreshing"]
    http.apple_status = 200
    body = client.get('/api/discover/charts?kind=albums&region=us&refresh=1').get_json()
    assert [r["title"] for r in body["rows"]] == ["Big Album"]


def test_a_dead_fetch_doesnt_say_refreshing_forever(monkeypatch):
    C._running[("fr", "songs")] = time.monotonic() - C.GIVE_UP_S - 1
    try:
        assert not C.is_running("fr", "songs")
    finally:
        C._running.clear()


def test_a_hung_apple_call_gets_one_more_try():
    import requests

    class Hangs(FakeHttp):
        def __init__(self):
            super().__init__()
            self.tries = 0

        def get(self, url, timeout=None, headers=None):
            if "apple.com" in url:
                self.tries += 1
                if self.tries == 1:
                    raise requests.ReadTimeout("apple sat on it")
            return super().get(url, timeout, headers)
    http = Hangs()
    src, rows, _ = C.fetch("us", "albums", http)
    assert rows and http.tries == 2
