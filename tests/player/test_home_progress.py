"""the home rows' movie and episode cards draw the watched bar.

the video catalog is one shared, cached read for everyone. on top of it each
profile gets where it is in the titles it started (progress, and the place on
each recently added episode) next to what it watched, from the player's own
progress and the media server's resume point, newer first, in one read each.
everything runs on throwaway sqlite files and a bare flask app with only the
player blueprint.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from flask import Flask

import api.player as player_api
from core.player import progress
from core.player.watched_overlay import home_overlay

SCHEMA = Path(__file__).resolve().parents[2] / "database" / "video_schema.sql"
NOW = time.time()


def _iso(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(epoch))


class _VDB:
    """the video db, counting the queries the overlay sends it"""

    def __init__(self, path):
        self.path = path
        self.sql: list = []

    def _get_connection(self):
        c = sqlite3.connect(self.path)
        c.set_trace_callback(self.sql.append)
        return c


@pytest.fixture
def vdb(tmp_path):
    path = str(tmp_path / "video.db")
    c = sqlite3.connect(path)
    c.executescript(SCHEMA.read_text(encoding="utf-8"))
    from database.video_database import _COLUMN_MIGRATIONS
    for table, column, decl in _COLUMN_MIGRATIONS:
        try:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        except sqlite3.OperationalError:
            pass
    c.execute("INSERT INTO shows (id, title) VALUES (1, 'Show')")
    c.execute("INSERT INTO seasons (id, show_id, season_number) VALUES (1, 1, 1)")
    movies = [
        # id, play_count, offset ms, last viewed, runtime minutes
        (1, 0, 0, None, 100),                       # part watched in the player
        (2, 0, 1_800_000, _iso(NOW - 60), 100),     # part watched on plex
        (3, 1, 0, _iso(NOW - 60), 100),             # watched on plex
        (4, 0, 0, None, 100),                       # never played
        (5, 1, 600_000, _iso(NOW - 60), 100),       # watched, rewatch part way on plex
        (6, 0, 1_200_000, _iso(NOW - 86400), 100),  # plex place older than the player's finish
        (7, 1, 0, _iso(NOW + 60), 100),             # finished on plex after the player's save
        (8, 0, 5_000, _iso(NOW - 60), 100),         # a 5s tap on plex: no place
        (9, 0, 0, None, 100),                       # a 5s tap in the player: no place
    ]
    for mid, pc, off, lv, rt in movies:
        c.execute("INSERT INTO movies (id, title, play_count, view_offset_ms, last_viewed_at, runtime_minutes, "
                  "has_file) VALUES (?, ?, ?, ?, ?, ?, 1)", (mid, f"Movie {mid}", pc, off, lv, rt))
    for eid in range(1, 1301):
        c.execute("INSERT INTO episodes (id, show_id, season_id, season_number, episode_number, runtime_minutes, play_count, "
                  "view_offset_ms, last_viewed_at) VALUES (?, 1, 1, 1, ?, 40, ?, ?, ?)",
                  (eid, eid, 1 if eid == 11 else 0, 600_000 if eid == 12 else 0,
                   _iso(NOW - 60) if eid in (11, 12) else None))
    # profile 7 has its own plex account: its rows, never the owner's
    c.execute("INSERT INTO video_watch_state (profile_id, kind, item_id, play_count, last_viewed_at, view_offset_ms) "
              "VALUES (7, 'movie', 4, 0, ?, 900000)", (_iso(NOW - 60),))
    c.commit()
    c.close()
    return _VDB(path)


@pytest.fixture
def pdb(tmp_path):
    from database.player_database import PlayerDatabase
    db = PlayerDatabase(str(tmp_path / "player.db"))
    progress.save(db, 1, "movie", "1", 1500, 6000, now=NOW - 30)
    progress.finish(db, 1, "movie", "6", 6000, now=NOW - 3600)
    progress.save(db, 1, "movie", "7", 3000, 6000, now=NOW - 30)
    progress.save(db, 1, "movie", "9", 5, 6000, now=NOW - 30)
    progress.save(db, 1, "episode", "10", 1200, 2400, now=NOW - 30)
    progress.finish(db, 1, "episode", "13", 2400, now=NOW - 30)
    progress.save(db, 1, "youtube", "half", 300, 600, now=NOW - 30)
    progress.finish(db, 1, "youtube", "done", 300, now=NOW - 30)
    # another profile's place never shows on profile 1's cards
    progress.save(db, 2, "movie", "4", 2000, 6000, now=NOW - 30)
    return db


def test_movies_and_episodes_get_their_place(vdb, pdb):
    watched, places = home_overlay(vdb, pdb, None, 1, movie_ids=range(1, 10), episode_ids=[10, 11, 12, 13, 14])
    assert places["movie"] == {
        "1": {"position_seconds": 1500.0, "duration_seconds": 6000, "watched": False},
        "2": {"position_seconds": 1800.0, "duration_seconds": 6000, "watched": False},
        # a rewatch part way shows the bar
        "5": {"position_seconds": 600.0, "duration_seconds": 6000, "watched": False},
    }
    assert places["episode"] == {
        "10": {"position_seconds": 1200.0, "duration_seconds": 2400, "watched": False},
        "12": {"position_seconds": 600.0, "duration_seconds": 2400, "watched": False},
    }
    # the old overlay is unchanged: a watched title stays in it
    assert watched["movie"] == ["3", "5", "6", "7"]
    assert watched["episode"] == ["11", "13"]


def test_only_the_movies_asked_about(vdb, pdb):
    _w, places = home_overlay(vdb, pdb, None, 1, movie_ids=[2])
    assert set(places["movie"]) == {"2"}


def test_the_watch_scope_reads_the_profiles_own_rows(vdb, pdb):
    _w, places = home_overlay(vdb, pdb, 7, 7, movie_ids=range(1, 10))
    # the owner's shared plex places aren't profile 7's
    assert places["movie"] == {"4": {"position_seconds": 900.0, "duration_seconds": 6000, "watched": False}}


def test_episodes_read_500_ids_a_query(vdb, pdb):
    ids = list(range(1, 1301))
    vdb.sql.clear()
    _w, places = home_overlay(vdb, pdb, None, 1, movie_ids=[], episode_ids=ids)
    selects = [q for q in vdb.sql if q.lstrip().upper().startswith("SELECT")]
    # one movie scan and three episode chunks, never a query a title
    assert len(selects) == 4
    assert set(places["episode"]) == {"10", "12"}


@pytest.fixture
def client(pdb, vdb, monkeypatch):
    monkeypatch.setattr(player_api, "player_db", lambda: pdb)
    monkeypatch.setattr(player_api, "get_video_db", lambda: vdb)
    monkeypatch.setattr(player_api, "_video_view", lambda: (True, True, True, None))
    monkeypatch.setattr(player_api, "_visible_libraries", lambda *a: [])
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["profile_id"] = 1
    return c


@pytest.fixture
def cached(monkeypatch):
    from core.player import catalog
    movie = [None] * len(catalog.MOVIE_FIELDS)
    rows = []
    for mid in (1, 2, 3, 4):
        m = list(movie)
        m[0], m[1] = mid, f"Movie {mid}"
        rows.append(m)
    raw = {"movies": rows, "shows": [[1, "Show"] + [None] * (len(catalog.SHOW_FIELDS) - 2)],
           "recent_episodes": [{"id": 10, "show_id": 1, "runtime_seconds": 2400},
                               {"id": 11, "show_id": 1, "runtime_seconds": 2400},
                               {"id": 14, "show_id": 1, "runtime_seconds": None}],
           "youtube": [{"id": "half", "youtube_id": "half", "duration_seconds": 600},
                       {"id": "done", "youtube_id": "done", "duration_seconds": 300},
                       {"id": "fresh", "youtube_id": "fresh", "duration_seconds": 240}]}
    monkeypatch.setattr(player_api, "_read_catalog", lambda *a, **k: raw)
    return raw


def test_the_catalog_carries_the_place_without_touching_the_cache(client, cached):
    body = client.get("/api/player/video-catalog").get_json()
    assert body["success"], body
    # movies 5+ aren't in this catalog, so they aren't in its progress either
    assert body["progress"]["movie"] == {
        "1": {"position_seconds": 1500.0, "duration_seconds": 6000, "watched": False},
        "2": {"position_seconds": 1800.0, "duration_seconds": 6000, "watched": False},
    }
    assert body["progress"]["episode"] == {"10": {"position_seconds": 1200.0, "duration_seconds": 2400, "watched": False}}
    eps = {e["id"]: e for e in body["recent_episodes"]}
    assert eps[10]["position_seconds"] == 1200.0 and eps[10]["watched"] is False
    assert eps[10]["duration_seconds"] == 2400
    # finished: a check, not a full bar
    assert eps[11]["position_seconds"] == 0 and eps[11]["watched"] is True
    assert eps[14] == {**eps[14], "position_seconds": 0, "watched": False, "duration_seconds": None}
    assert "3" in body["watched"]["movie"]
    # youtube: the same three fields on the row and the same entry in the map
    yt = {y["id"]: y for y in body["youtube"]}
    assert (yt["half"]["position_seconds"], yt["half"]["duration_seconds"], yt["half"]["watched"]) == (300, 600, False)
    assert (yt["done"]["position_seconds"], yt["done"]["watched"]) == (0, True)
    assert (yt["fresh"]["position_seconds"], yt["fresh"]["watched"]) == (0, False)
    assert body["progress"]["youtube"] == {"half": {"position_seconds": 300, "duration_seconds": 600, "watched": False}}
    assert body["watched"]["youtube"] == ["done"]
    # the catalog is one cached read for everyone: no profile's place lands in it
    assert all(set(e) == {"id", "show_id", "runtime_seconds"} for e in cached["recent_episodes"])
    assert all(set(y) == {"id", "youtube_id", "duration_seconds"} for y in cached["youtube"])


def test_another_profile_sees_its_own_place(client, cached):
    with client.session_transaction() as sess:
        sess["profile_id"] = 2
    body = client.get("/api/player/video-catalog").get_json()
    # profile 2's player place, and the owner's shared plex state it reads
    assert body["progress"]["movie"]["4"] == {"position_seconds": 2000.0, "duration_seconds": 6000, "watched": False}
    assert "1" not in body["progress"]["movie"]


def test_the_guest_is_shown_nothing(client, cached, monkeypatch):
    monkeypatch.setattr(player_api, "_is_guest", lambda pid: pid == 1)
    body = client.get("/api/player/video-catalog").get_json()
    assert body["success"], body
    assert body["progress"] == {"movie": {}, "episode": {}, "youtube": {}}
    assert all(y["position_seconds"] == 0 and y["watched"] is False for y in body["youtube"])
    assert body["watched"] == {"movie": [], "episode": [], "youtube": []}
    assert all(e["position_seconds"] == 0 and e["watched"] is False for e in body["recent_episodes"])


def test_a_broken_overlay_leaves_the_catalog_working(client, cached, monkeypatch):
    import core.player.watched_overlay as overlay

    def boom(*a, **k):
        raise RuntimeError("no player db")
    monkeypatch.setattr(overlay, "home_overlay", boom)
    body = client.get("/api/player/video-catalog").get_json()
    assert body["success"]
    assert "progress" not in body
    assert "position_seconds" not in body["recent_episodes"][0]
