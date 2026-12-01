"""a youtube channel in the app reads like a show: a video not on disk is
missing, says when it's already on its way, and gets its own request button.
"Get video" on a download-right-away profile wishes it now, like an episode."""

from __future__ import annotations

import pytest
from flask import Flask, g

from database.video_database import VideoDatabase


@pytest.fixture()
def app_db(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.video.sources as sources
    monkeypatch.setattr(sources, "resolve_video_server", lambda: "plex")
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    persona = {"profile_id": 1, "is_admin": True, "can_download": True, "profile_name": "Admin",
               "request_limit": 0, "request_limit_days": 7}

    @app.before_request
    def _persona():
        for k, v in persona.items():
            setattr(g, k, v)

    try:
        yield app.test_client(), db, persona
    finally:
        videoapi._video_db = None


def _yt_body(**extra):
    body = {"kind": "youtube", "youtube_id": "dQw4w9WgXcQ", "title": "Never Gonna",
            "channel": {"youtube_id": "UCchan", "title": "Rick"}}
    body.update(extra)
    return body


def _wished(db, profile_id=1):
    conn = db._get_connection()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT source_id, parent_source_id, title, episode_title FROM video_wishlist "
            "WHERE kind = 'video' AND profile_id = ?", (profile_id,))]
    finally:
        conn.close()


def _requests(db):
    conn = db._get_connection()
    try:
        return [dict(r) for r in conn.execute("SELECT kind, youtube_id, status FROM video_requests")]
    finally:
        conn.close()


def test_get_video_lands_on_the_youtube_wishlist_now(app_db):
    client, db, _ = app_db
    out = client.post("/api/video/requests", json=_yt_body(get=True)).get_json()
    assert out["success"] is True and out["got"] is True
    rows = _wished(db)
    assert len(rows) == 1
    assert rows[0]["source_id"] == "dQw4w9WgXcQ"
    # grouped under its channel, not the video standing in as one
    assert rows[0]["parent_source_id"] == "UCchan" and rows[0]["title"] == "Rick"
    assert rows[0]["episode_title"] == "Never Gonna"
    # a straight get files no request for the admin to approve
    assert _requests(db) == []


def test_without_get_a_youtube_video_is_still_a_request(app_db):
    client, db, _ = app_db
    out = client.post("/api/video/requests", json=_yt_body()).get_json()
    assert out["success"] is True and out.get("asked") is True
    assert _requests(db) == [{"kind": "youtube", "youtube_id": "dQw4w9WgXcQ", "status": "pending"}]
    assert _wished(db) == []


def test_a_member_who_must_ask_files_a_request_even_with_get(app_db):
    client, db, persona = app_db
    persona.update({"profile_id": 5, "is_admin": False, "can_download": False, "profile_name": "Kid"})
    body = client.post("/api/video/requests", json=_yt_body(get=True)).get_json()
    assert body["success"] is True and body.get("asked") is True and not body.get("got")
    assert _wished(db, 5) == []
    assert [r["youtube_id"] for r in _requests(db)] == ["dQw4w9WgXcQ"]


def _seed_channel(db):
    conn = db._get_connection()
    try:
        for vid in ("have1", "wish1", "ask1", "dl1", "none1"):
            conn.execute(
                "INSERT INTO youtube_channel_videos (channel_id, youtube_id, title) VALUES (?, ?, ?)",
                ("UCchan", vid, vid.upper()))
        conn.execute(
            "INSERT INTO video_download_history (kind, source, outcome, media_id, title, channel_id, completed_at) "
            "VALUES ('youtube', 'youtube', 'completed', 'have1', 'HAVE1', 'UCchan', '2026-01-01')")
        conn.execute(
            "INSERT INTO video_requests (profile_id, kind, tmdb_id, title, youtube_id, status) "
            "VALUES (5, 'youtube', 0, 'ASK1', 'ask1', 'pending')")
        conn.execute(
            "INSERT INTO video_downloads (kind, source, media_id, title, status) "
            "VALUES ('youtube', 'youtube', 'dl1', 'DL1', 'downloading')")
        conn.commit()
    finally:
        conn.close()
    db.add_videos_to_wishlist({"youtube_id": "UCchan", "title": "Rick"},
                              [{"youtube_id": "wish1", "title": "WISH1"}], profile_id=2)


def test_channel_marks_missing_videos_and_how_they_are_on_their_way(app_db):
    from core.player import youtube
    _, db, _ = app_db
    _seed_channel(db)
    conn = db._get_connection()
    try:
        data = youtube.channel(conn, "UCchan", 1)
    finally:
        conn.close()
    by_id = {v["id"]: v for v in data["videos"]}
    assert by_id["have1"]["downloaded"] is True and "wanted" not in by_id["have1"]
    assert by_id["none1"]["downloaded"] is False and by_id["none1"]["wanted"] is None
    assert by_id["ask1"]["wanted"] == "requested"
    assert by_id["dl1"]["wanted"] == "downloading"
    # another profile's wish counts: it's fetched for the house
    assert by_id["wish1"]["wanted"] not in (None, "requested", "downloading")


def test_wanted_ids_survives_an_unreadable_db():
    from core.player import youtube

    class Broken:
        def execute(self, *a, **k):
            raise RuntimeError("no tables")

    assert youtube.wanted_ids(Broken(), ["a", "b"]) == {}
    assert youtube.wanted_ids(Broken(), []) == {}
