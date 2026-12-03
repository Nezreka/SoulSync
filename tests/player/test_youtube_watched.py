"""youtube gets the watched tools a show has.

mark a channel watched (every video it lists, past the page cap too), mark
it unwatched, and the youtube home says how many videos each channel has
left. throwaway sqlite files and a bare flask app with only the player
blueprint, same as test_youtube_progress.
"""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask

import api.player as player_api
from core.player import progress, youtube
from tests.player.test_youtube_progress import SCHEMA, _VDB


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
        INSERT INTO youtube_channel_meta (channel_id, title) VALUES ('UC1', 'Chan'), ('UC2', 'Other');
        INSERT INTO youtube_channel_videos (channel_id, youtube_id, title, duration)
            VALUES ('UC1', 'a', 'A', '10:00'), ('UC1', 'b', 'B', '5:00'), ('UC1', 'c', 'C', '4:00'),
                   ('UC2', 'x', 'X', '3:00');
        INSERT INTO youtube_video_dates (youtube_id, published_at)
            VALUES ('a', '2026-11-01'), ('b', '2026-10-01'), ('c', '2025-09-01'), ('x', '2026-01-01');
        INSERT INTO video_download_history (kind, title, source, media_id, outcome, channel_id,
                                            published_at, completed_at, pruned_at)
            VALUES ('youtube', 'On disk', 'youtube', 'disk', 'completed', 'UC1',
                    '2024-08-01', '2024-08-02', NULL);
        INSERT INTO video_watchlist (kind, tmdb_id, title, source, source_id, state, profile_id)
            VALUES ('channel', 1, 'Chan', 'youtube', 'UC1', 'follow', 1),
                   ('channel', 2, 'Other', 'youtube', 'UC2', 'follow', 1);
    """)
    c.commit()
    c.close()
    return _VDB(path)


@pytest.fixture
def pdb(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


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


def _watched(client):
    return sorted(client.get("/api/player/watched?item_type=youtube").get_json()["ids"])


def _counts(client):
    body = client.get("/api/player/youtube").get_json()
    assert body["success"], body
    return {c["id"]: c.get("unwatched_count") for c in body["channels"]}


def test_mark_many_finishes_like_finish_and_keeps_the_length(pdb):
    progress.save(pdb, 1, "youtube", "a", 120, 600, meta={"title": "A"})
    assert progress.mark_many(pdb, 1, "youtube", ["a", "b", "a"], True, now=50) == 2
    a = progress.get(pdb, 1, "youtube", "a")
    # the end of the video, the way finish() puts it: the next play starts over
    assert a["finished"] is True and a["position_seconds"] == 600 and a["duration_seconds"] == 600
    assert a["meta"] == {"title": "A"}
    b = progress.get(pdb, 1, "youtube", "b")
    assert b["finished"] is True and b["position_seconds"] == 0
    assert progress.mark_many(pdb, 1, "youtube", ["a"], False) == 1
    assert progress.get(pdb, 1, "youtube", "a") is None
    assert progress.get(pdb, 1, "youtube", "b") is not None


def test_mark_many_takes_more_than_one_chunk(pdb):
    ids = [f"v{i}" for i in range(1203)]
    assert progress.mark_many(pdb, 1, "youtube", ids, True) == 1203
    assert len(progress.finished_ids(pdb, 1, "youtube")) == 1203
    progress.mark_many(pdb, 1, "youtube", ids, False)
    assert progress.finished_ids(pdb, 1, "youtube") == []


def test_mark_a_channel_watched_and_back(client):
    r = client.post("/api/player/watched", json={"item_type": "youtube_channel", "item_id": "UC1"})
    assert r.get_json() == {"success": True, "watched": True, "state": True, "count": 4}
    # the download the catalog doesn't list goes too, the other channel doesn't
    assert _watched(client) == ["a", "b", "c", "disk"]
    r = client.post("/api/player/watched",
                    json={"item_type": "youtube_channel", "item_id": "UC1", "watched": False})
    assert r.get_json()["count"] == 4
    assert _watched(client) == []


def test_marking_a_channel_reaches_past_the_page_cap(client, vdb, monkeypatch):
    monkeypatch.setattr(youtube, "CHANNEL_VIDEOS_MAX", 1)
    page = client.get("/api/player/youtube/channel/UC1").get_json()["videos"]
    assert len(page) == 2  # one from the catalog, plus the download
    client.post("/api/player/watched", json={"item_type": "youtube_channel", "item_id": "UC1"})
    assert _watched(client) == ["a", "b", "c", "disk"]


def test_an_unknown_channel_marks_nothing(client):
    r = client.post("/api/player/watched", json={"item_type": "youtube_channel", "item_id": "nope"})
    assert r.get_json()["count"] == 0
    assert _watched(client) == []


def test_a_channel_mark_is_this_profiles_only(client):
    client.post("/api/player/watched", json={"item_type": "youtube_channel", "item_id": "UC1"})
    with client.session_transaction() as sess:
        sess["profile_id"] = 2
    assert _watched(client) == []


def test_youtube_home_says_how_many_each_channel_has_left(client):
    assert _counts(client) == {"UC1": 4, "UC2": 1}
    client.post("/api/player/watched", json={"item_type": "youtube", "item_ids": ["a", "disk"]})
    assert _counts(client) == {"UC1": 2, "UC2": 1}
    client.post("/api/player/watched", json={"item_type": "youtube_channel", "item_id": "UC2"})
    assert _counts(client)["UC2"] == 0
    # a video part way through is still unwatched
    client.put("/api/player/progress", json={"item_type": "youtube", "item_id": "b",
                                             "position_seconds": 30, "duration_seconds": 300})
    assert _counts(client)["UC1"] == 2


def test_the_home_reads_without_counts_when_progress_is_broken(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no player db")
    monkeypatch.setattr(progress, "finished_ids", boom)
    body = client.get("/api/player/youtube").get_json()
    assert body["success"], body
    assert all("unwatched_count" not in c for c in body["channels"])


def test_the_watched_route_batches_one_transaction(client, pdb, monkeypatch):
    # the old loop opened a connection per id; a channel is hundreds of them
    calls = []
    real = progress.mark_many
    monkeypatch.setattr(progress, "mark_many", lambda *a, **k: calls.append(a) or real(*a, **k))
    monkeypatch.setattr(progress, "finish", lambda *a, **k: pytest.fail("one call per id"))
    client.post("/api/player/watched", json={"item_type": "youtube", "item_ids": ["a", "b", "c"]})
    assert len(calls) == 1
    assert _watched(client) == ["a", "b", "c"]


def test_a_youtube_save_past_the_players_mark_counts_as_watched(pdb):
    # the app marks it at 92%, the web engine too; the next save at 94% must
    # not reopen it (the old rule wanted the last 5%)
    row = progress.save(pdb, 1, "youtube", "v", 564, 600)
    assert row["finished"] is True
    assert progress.save(pdb, 1, "youtube", "v", 540, 600)["finished"] is False
    # a movie keeps the old rule (its watched state lives in the library)
    assert progress.save(pdb, 1, "movie", "1", 564, 600)["finished"] is False
