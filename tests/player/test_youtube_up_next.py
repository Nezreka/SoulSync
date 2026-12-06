"""youtube plays on like episodes do: the next video in the same channel.

catch-up order: after an older upload comes the next newer one; after the
newest comes the newest one you haven't seen. only its own channel, only
what's on disk, never one this profile finished. throwaway sqlite only.
"""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask

import api.player_playlists as PP
from core.player import progress
from core.player import youtube


class _VDB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        return sqlite3.connect(self.path)


def _ledger(c, vid, channel, day, title=None, pruned=None):
    c.execute(
        "INSERT INTO video_download_history (media_id, source, outcome, pruned_at, channel_id, "
        "completed_at, title, published_at, poster_url, size_bytes, quality_label) "
        "VALUES (?, 'youtube', 'completed', ?, ?, '2026-11-01T00:00:00', ?, ?, NULL, 1, '1080p')",
        (vid, pruned, channel, title or vid.upper(), day))


def _video_db(path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE video_download_history (media_id, source, outcome, pruned_at, channel_id, "
              "completed_at, title, published_at, poster_url, size_bytes, quality_label)")
    c.execute("CREATE TABLE youtube_channel_videos (channel_id, youtube_id, title, thumbnail_url, "
              "duration, view_count)")
    c.execute("CREATE TABLE youtube_video_dates (youtube_id, published_at)")
    c.execute("CREATE TABLE youtube_channel_meta (channel_id, title, handle, avatar_url, banner_url, "
              "subscriber_count, description)")
    c.execute("CREATE TABLE video_watchlist (kind, source, source_id, title, poster_url, date_added, "
              "state, profile_id)")
    c.execute("INSERT INTO youtube_channel_meta VALUES ('UCa', 'Chan A', '@a', NULL, NULL, 1, '')")
    # channel A on disk, out of order on purpose
    _ledger(c, "a3", "UCa", "20260301")
    _ledger(c, "a1", "UCa", "2026-01-01")
    _ledger(c, "a4", "UCa", "2026-04-01")
    _ledger(c, "a2", "UCa", "2026-02-01")
    # the ledger has no date for this one, the cache does
    _ledger(c, "a25", "UCa", None)
    c.execute("INSERT INTO youtube_video_dates VALUES ('a25', '2026-02-15')")
    # pruned off disk: can't play
    _ledger(c, "a35", "UCa", "2026-03-15", pruned="2026-11-02")
    # listed by the channel but never downloaded: an embed, can't play on
    c.execute("INSERT INTO youtube_channel_videos VALUES ('UCa', 'a5', 'A5', NULL, '10:00', 1)")
    c.execute("INSERT INTO youtube_video_dates VALUES ('a5', '2026-05-01')")
    c.execute("INSERT INTO youtube_channel_videos VALUES ('UCa', 'a3', 'A3', NULL, '12:30', 1)")
    # another channel, newer than all of A
    _ledger(c, "b1", "UCb", "2026-06-01")
    c.commit()
    c.close()
    return _VDB(path)


@pytest.fixture
def vdb(tmp_path):
    return _video_db(str(tmp_path / "v.db"))


def _next(vdb, vid, watched=()):
    conn = vdb._get_connection()
    try:
        return youtube.up_next(conn, vid, watched)
    finally:
        conn.close()


def _ids(res):
    return [i["item_id"] for i in res["items"]]


def test_an_older_video_leads_to_the_next_newer_one(vdb):
    res = _next(vdb, "a2")
    assert res["reason"] == "next_video"
    assert res["label"] == "Chan A"
    # newer ones oldest first, then back down the older ones
    assert _ids(res) == ["a25", "a3", "a4", "a1"]


def test_the_newest_leads_to_the_newest_one_not_seen(vdb):
    assert _ids(_next(vdb, "a4")) == ["a3", "a25", "a2", "a1"]
    assert _ids(_next(vdb, "a4", watched={"a3"})) == ["a25", "a2", "a1"]


def test_finished_ones_are_skipped(vdb):
    assert _ids(_next(vdb, "a2", watched={"a25", "a3"})) == ["a4", "a1"]
    assert _next(vdb, "a2", watched={"a1", "a25", "a3", "a4"})["items"] == []


def test_never_another_channel_or_an_embed(vdb):
    for start in ("a1", "a2", "a3", "a4"):
        ids = _ids(_next(vdb, start))
        assert "b1" not in ids and "a5" not in ids and "a35" not in ids
    assert _next(vdb, "b1")["items"] == []


def test_an_embed_start_plays_on_into_its_channels_downloads(vdb):
    # started in the embed (only the channel cache knows it): newest download next
    assert _ids(_next(vdb, "a5")) == ["a4", "a3", "a25", "a2", "a1"]
    assert _next(vdb, "nobody")["items"] == []


def test_items_carry_what_the_card_shows(vdb):
    item = _next(vdb, "a2")["items"][1]
    assert item == {
        "item_type": "youtube", "item_id": "a3", "title": "A3", "subtitle": "Chan A",
        "artwork": "https://i.ytimg.com/vi/a3/mqdefault.jpg", "duration_s": 750.0,
        "parent_id": "UCa", "parent_title": "Chan A", "published_at": "2026-03-01",
    }


# ── the route ────────────────────────────────────────────────────────────

@pytest.fixture
def pdb(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


@pytest.fixture
def client(pdb, vdb, monkeypatch):
    import api.video.kids as kids
    from core.player import playable
    perms = {"tv.access"}
    monkeypatch.setattr(playable, "_may", lambda perm: perm in perms)
    monkeypatch.setattr(PP, "_pdb", lambda: pdb)
    monkeypatch.setattr(PP, "_vdb", lambda: vdb)
    monkeypatch.setattr(kids, "video_cap", lambda: None)
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(PP.bp)
    c = app.test_client()
    c.perms = perms
    with c.session_transaction() as sess:
        sess["profile_id"] = 1
    return c


def test_route_holds_to_the_play_check(client):
    # no video side on this profile: refused like playing it would be
    client.perms.clear()
    res = client.get("/api/player/up-next/youtube/a2")
    assert res.status_code == 403
    assert res.get_json()["success"] is False


def test_route_skips_what_this_profile_finished(client, pdb):
    progress.finish(pdb, 1, "youtube", "a3", 600)
    # another profile's finish is theirs
    progress.finish(pdb, 2, "youtube", "a4", 600)
    body = client.get("/api/player/up-next/youtube/a2").get_json()
    assert body["success"] is True
    assert _ids(body) == ["a25", "a4", "a1"]


def test_route_gives_nothing_under_a_rating_cap(client, monkeypatch):
    import api.video.kids as kids
    monkeypatch.setattr(kids, "video_cap", lambda: kids.VideoCap(movie=7, show=7))
    body = client.get("/api/player/up-next/youtube/a2").get_json()
    assert body == {"success": True, "reason": "none", "items": []}
    # a cap that only blocks a kind has no rating: youtube still plays on
    monkeypatch.setattr(kids, "video_cap", lambda: kids.VideoCap(blocked=("movie",)))
    assert _ids(client.get("/api/player/up-next/youtube/a2").get_json()) == ["a25", "a3", "a4", "a1"]


def test_movie_and_episode_up_next_still_routes(client, monkeypatch):
    seen = {}

    def fake(_vdb, kind, item_id, limit=20):
        seen["args"] = (kind, item_id)
        return {"reason": "none", "items": []}

    monkeypatch.setattr(PP.VP, "resolve_up_next", fake)
    assert client.get("/api/player/up-next/episode/12").get_json()["success"] is True
    assert seen["args"] == ("episode", 12)
