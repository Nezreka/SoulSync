"""youtube cards draw the watched bar like a movie's.

the youtube home, a channel page and the catalog's youtube row carry where the
profile is in each video (position_seconds, watched), read from the progress
store in one pass. everything runs on throwaway sqlite files and a bare flask
app with only the player blueprint.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from flask import Flask

import api.player as player_api
from core.player import progress, youtube

SCHEMA = Path(__file__).resolve().parents[2] / "database" / "video_schema.sql"


class _VDB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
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
    c.executescript("""
        INSERT INTO youtube_channel_meta (channel_id, title) VALUES ('UC1', 'Chan');
        INSERT INTO youtube_channel_videos (channel_id, youtube_id, title, duration)
            VALUES ('UC1', 'half', 'Half way', '10:00'),
                   ('UC1', 'done', 'Finished', '5:00'),
                   ('UC1', 'fresh', 'Never played', '4:00');
        INSERT INTO youtube_video_dates (youtube_id, published_at)
            VALUES ('half', '2026-11-01'), ('done', '2026-10-01'), ('fresh', '2026-09-01');
        INSERT INTO video_download_history (kind, title, source, media_id, outcome, channel_id,
                                            published_at, completed_at, pruned_at)
            VALUES ('youtube', 'On disk', 'youtube', 'disk', 'completed', 'UC1',
                    '2026-08-01', '2026-08-02', NULL);
        INSERT INTO video_watchlist (kind, tmdb_id, title, source, source_id, state, profile_id)
            VALUES ('channel', 1, 'Chan', 'youtube', 'UC1', 'follow', 1);
    """)
    c.commit()
    c.close()
    return _VDB(path)


@pytest.fixture
def pdb(tmp_path):
    from database.player_database import PlayerDatabase
    db = PlayerDatabase(str(tmp_path / "player.db"))
    progress.save(db, 1, "youtube", "half", 300, 600)
    progress.finish(db, 1, "youtube", "done", 300)
    # the ledger video has no catalog length: the player's saved one stands in
    progress.save(db, 1, "youtube", "disk", 60, 240)
    # someone else's place never shows on profile 1's cards
    progress.save(db, 2, "youtube", "fresh", 100, 240)
    return db


@pytest.fixture
def client(pdb, vdb, monkeypatch):
    monkeypatch.setattr(player_api, "player_db", lambda: pdb)
    monkeypatch.setattr(player_api, "get_video_db", lambda: vdb)
    monkeypatch.setattr(player_api, "_youtube_gate", lambda: None)
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["profile_id"] = 1
    return c


def _by_id(videos):
    return {v["id"]: v for v in videos}


def _check(videos):
    assert videos["half"]["position_seconds"] == 300
    assert videos["half"]["watched"] is False
    # finished: a check, not a full bar
    assert videos["done"]["watched"] is True
    assert videos["done"]["position_seconds"] == 0
    assert videos["fresh"]["position_seconds"] == 0
    assert videos["fresh"]["watched"] is False


def test_positions_reads_many_ids_past_the_lookup_cap(pdb):
    ids = [f"v{i}" for i in range(1200)] + ["half"]
    found = progress.positions(pdb, 1, "youtube", ids)
    assert set(found) == {"half"}
    assert found["half"] == {"position_seconds": 300.0, "duration_seconds": 600.0, "finished": False}
    assert progress.positions(pdb, None, "youtube", ids) == {}


def test_channel_page_videos_carry_this_profiles_place(client):
    r = client.get("/api/player/youtube/channel/UC1")
    assert r.status_code == 200, r.get_json()
    videos = _by_id(r.get_json()["videos"])
    _check(videos)
    assert videos["disk"]["position_seconds"] == 60
    assert videos["disk"]["duration_seconds"] == 240


def test_youtube_home_rows_carry_this_profiles_place(client):
    body = client.get("/api/player/youtube").get_json()
    assert body["success"], body
    _check(_by_id(body["latest"]))
    disk = _by_id(body["downloads"])["disk"]
    assert disk["position_seconds"] == 60
    assert disk["duration_seconds"] == 240


def test_another_profile_sees_its_own_place(client):
    with client.session_transaction() as sess:
        sess["profile_id"] = 2
    videos = _by_id(client.get("/api/player/youtube/channel/UC1").get_json()["videos"])
    assert videos["fresh"]["position_seconds"] == 100
    assert videos["half"]["position_seconds"] == 0


def test_catalog_youtube_row_carries_the_place_without_touching_the_cache(client, monkeypatch):
    cached = [{"id": "half", "youtube_id": "half", "title": "Half way", "duration_seconds": 600},
              {"id": "done", "youtube_id": "done", "title": "Finished", "duration_seconds": 300}]
    raw = {"movies": [], "shows": [], "recent_episodes": [], "youtube": cached}
    monkeypatch.setattr(player_api, "_video_view", lambda: (False, False, True, None))
    monkeypatch.setattr(player_api, "_read_catalog", lambda *a, **k: raw)
    monkeypatch.setattr(player_api, "_visible_libraries", lambda *a: [])
    body = client.get("/api/player/video-catalog").get_json()
    assert body["success"], body
    videos = _by_id(body["youtube"])
    assert videos["half"]["position_seconds"] == 300
    assert videos["done"]["watched"] is True
    # the catalog is one cached read for everyone: no profile's place lands in it
    assert all("position_seconds" not in y and "watched" not in y for y in cached)


def test_a_broken_progress_read_leaves_the_page_working(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no player db")
    monkeypatch.setattr(youtube, "with_progress", boom)
    r = client.get("/api/player/youtube/channel/UC1")
    assert r.status_code == 200
    assert "position_seconds" not in r.get_json()["videos"][0]
