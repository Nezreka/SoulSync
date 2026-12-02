"""charts: a country's most played, how each moved, and what you own."""

from __future__ import annotations

import sqlite3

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
    monkeypatch.setattr(C, 'refresh_if_stale', lambda db, region, kind, force=False: False)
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


def test_the_region_routes(client):
    http, _ = client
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
