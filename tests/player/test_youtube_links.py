"""a youtube row opens its channel, on that video.

the app saved meta.href as a bare /player/youtube and older web saves named
the channel but not the video, so continue watching on home went to the
youtube page and on the youtube page did nothing. the server fills the link
from what the video db knows. everything here runs on throwaway sqlite files.
"""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask

import api.player as player_api
from core.player import youtube


class _VDB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        return sqlite3.connect(self.path)


def _video_db(path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE video_download_history (media_id, source, outcome, pruned_at, "
              "channel_id, completed_at)")
    c.execute("CREATE TABLE youtube_channel_videos (channel_id, youtube_id)")
    # on disk: the ledger knows its channel
    c.execute("INSERT INTO video_download_history VALUES "
              "('disk1','youtube','completed',NULL,'UCdisk','2026-11-28T10:00:00')")
    # an embed: only the follow cache knows it
    c.execute("INSERT INTO youtube_channel_videos VALUES ('UCcache','embed1')")
    c.commit()
    c.close()
    return _VDB(path)


@pytest.fixture
def vdb(tmp_path):
    return _video_db(str(tmp_path / "v.db"))


@pytest.fixture
def pdb(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


@pytest.fixture
def client(pdb, vdb, monkeypatch):
    monkeypatch.setattr(player_api, "player_db", lambda: pdb)
    monkeypatch.setattr(player_api, "get_video_db", lambda: vdb)
    monkeypatch.setattr(player_api, "_home_libraries", lambda: [])
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["profile_id"] = 1
    return c


# ── the helper ───────────────────────────────────────────────────────────

def test_video_href_needs_a_channel():
    assert youtube.video_href("abc", "UC1") == "/player/youtube/UC1?video=abc"
    assert youtube.video_href("a b", "UC/1") == "/player/youtube/UC%2F1?video=a%20b"
    assert youtube.video_href("abc", None) is None
    assert youtube.video_href("abc", "") is None


def test_channel_ids_reads_the_ledger_then_the_cache(vdb):
    conn = vdb._get_connection()
    try:
        assert youtube.channel_ids(conn, ["disk1", "embed1", "nobody", "", None]) == {
            "disk1": "UCdisk", "embed1": "UCcache"}
    finally:
        conn.close()


def test_link_items_points_youtube_rows_at_their_channel(vdb):
    items = [
        # what the app saves
        {"item_type": "youtube", "item_id": "disk1", "meta": {"title": "A", "href": "/player/youtube"}},
        # what the web saved before: the channel, no video
        {"item_type": "youtube", "item_id": "embed1", "meta": {"href": "/player/youtube/UCcache"}},
        # gone from both tables: the channel the row names still works
        {"item_type": "youtube", "item_id": "gone1", "meta": {"href": "/player/youtube/UCold"}},
        {"item_type": "youtube", "item_id": "gone2", "meta": {"parent_id": "UCpar"}},
        # nothing knows it: left as it was
        {"item_type": "youtube", "item_id": "lost", "meta": {"href": "/player/youtube"}},
        {"item_type": "youtube", "item_id": "nometa", "meta": None},
        {"item_type": "movie", "item_id": "7", "meta": {"href": "/player/movies/7"}},
    ]
    conn = vdb._get_connection()
    try:
        out = youtube.link_items(conn, items)
    finally:
        conn.close()
    meta = {i["item_id"]: i["meta"] for i in out}
    assert meta["disk1"] == {"title": "A", "href": "/player/youtube/UCdisk?video=disk1", "parent_id": "UCdisk"}
    assert meta["embed1"]["href"] == "/player/youtube/UCcache?video=embed1"
    assert meta["gone1"]["href"] == "/player/youtube/UCold?video=gone1"
    assert meta["gone2"]["href"] == "/player/youtube/UCpar?video=gone2"
    assert meta["lost"] == {"href": "/player/youtube"}
    assert meta["nometa"] is None
    assert meta["7"] == {"href": "/player/movies/7"}


def test_the_server_beats_a_wrong_channel_in_the_row(vdb):
    items = [{"item_type": "youtube", "item_id": "disk1",
              "meta": {"href": "/player/youtube/UCwrong", "parent_id": "UCwrong"}}]
    conn = vdb._get_connection()
    try:
        youtube.link_items(conn, items)
    finally:
        conn.close()
    assert items[0]["meta"]["href"] == "/player/youtube/UCdisk?video=disk1"
    assert items[0]["meta"]["parent_id"] == "UCdisk"


# ── the routes that hand rows to the apps ────────────────────────────────

def _save_like_the_app(client, vid):
    r = client.put("/api/player/progress", json={
        "item_type": "youtube", "item_id": vid, "position_seconds": 120, "duration_seconds": 1200,
        "meta": {"title": "Windows Are Absurd", "subtitle": "Practical Engineering",
                 "href": "/player/youtube"}})
    assert r.status_code == 200, r.get_json()


def test_continue_rail_links_youtube_to_the_channel(client):
    _save_like_the_app(client, "disk1")
    _save_like_the_app(client, "embed1")
    items = {i["item_id"]: i for i in client.get("/api/player/continue").get_json()["items"]}
    assert items["disk1"]["meta"]["href"] == "/player/youtube/UCdisk?video=disk1"
    assert items["disk1"]["meta"]["parent_id"] == "UCdisk"
    assert items["embed1"]["meta"]["href"] == "/player/youtube/UCcache?video=embed1"


def test_progress_read_links_youtube_to_the_channel(client):
    _save_like_the_app(client, "disk1")
    row = client.get("/api/player/progress?item_type=youtube&item_id=disk1").get_json()["progress"]
    assert row["meta"]["href"] == "/player/youtube/UCdisk?video=disk1"


def test_watchlist_links_youtube_to_the_channel(client):
    r = client.put("/api/player/watchlist", json={
        "item_type": "youtube", "item_id": "embed1",
        "meta": {"title": "x", "href": "/player/youtube/UCcache"}})
    assert r.status_code == 200, r.get_json()
    items = client.get("/api/player/watchlist").get_json()["items"]
    assert items[0]["meta"]["href"] == "/player/youtube/UCcache?video=embed1"


def test_watching_now_links_youtube_to_the_channel(client, monkeypatch):
    from core.player import presence
    monkeypatch.setattr(presence, "visible_to", lambda *a, **k: [{
        "profile_id": 1, "item_type": "youtube", "item_id": "disk1", "you": True,
        "meta": {"title": "x", "href": "/player/youtube"}}])
    monkeypatch.setattr(player_api, "_profiles_by_id", lambda: {})
    monkeypatch.setattr(player_api, "_shares", lambda pid: False)
    sessions = client.get("/api/player/presence").get_json()["sessions"]
    assert sessions[0]["meta"]["href"] == "/player/youtube/UCdisk?video=disk1"


def test_a_broken_video_db_never_fails_the_rail(client, monkeypatch):
    _save_like_the_app(client, "disk1")

    class _Broken:
        def _get_connection(self):
            raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(player_api, "get_video_db", lambda: _Broken())
    r = client.get("/api/player/continue")
    assert r.status_code == 200
    assert r.get_json()["items"][0]["meta"]["href"] == "/player/youtube"


def test_a_comment_on_a_youtube_video_links_to_it(vdb, monkeypatch):
    import api.player_social as social
    import api.video as video_api
    monkeypatch.setattr(video_api, "get_video_db", lambda: vdb)
    assert social._title_link("youtube", "disk1") == "/player/youtube/UCdisk?video=disk1"
    assert social._title_link("youtube", "lost") == "/player"
