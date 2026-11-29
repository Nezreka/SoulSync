"""/api/player/youtube-poster: the season poster soulsync wrote next to the
download, else the channel avatar streamed from here. never a redirect: the
app loads server images through a client pinned to this server's cert, so a
302 to google's host failed tls and the tile drew blank."""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask

import api.player as player_api


class _VDB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        return sqlite3.connect(self.path)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    dbp = str(tmp_path / "v.db")
    c = sqlite3.connect(dbp)
    c.execute("CREATE TABLE video_download_history (media_id, source, outcome, pruned_at, "
              "dest_path, published_at, channel_id, completed_at)")
    c.execute("CREATE TABLE youtube_channel_meta (channel_id, avatar_url)")
    c.commit()
    c.close()
    monkeypatch.setattr(player_api, "get_video_db", lambda: _VDB(dbp))
    import core.video.path_resolver as pr
    monkeypatch.setattr(pr, "video_base_dirs", lambda db: [])
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["profile_id"] = 1
    return dbp, client, tmp_path


def _row(dbp, dest, avatar):
    c = sqlite3.connect(dbp)
    c.execute("INSERT INTO video_download_history VALUES ('vid1','youtube','completed',NULL,?, "
              "'2026-11-28','UC1','2026-11-28T10:00:00')", (dest,))
    c.execute("INSERT INTO youtube_channel_meta VALUES ('UC1', ?)", (avatar,))
    c.commit()
    c.close()


def test_serves_the_season_folder_poster(setup):
    dbp, client, tmp = setup
    season = tmp / "MrBeast" / "Season 2026"
    season.mkdir(parents=True)
    (season / "ep.mp4").write_bytes(b"x")
    (season / "poster.jpg").write_bytes(b"SEASONPOSTER")
    _row(dbp, str(season / "ep.mp4"), "https://yt3.googleusercontent.com/a=s0")
    r = client.get("/api/player/youtube-poster/vid1")
    assert r.status_code == 200
    assert r.data == b"SEASONPOSTER"


def test_streams_the_avatar_instead_of_redirecting(setup, monkeypatch):
    dbp, client, tmp = setup
    _row(dbp, str(tmp / "gone" / "ep.mp4"), "https://yt3.googleusercontent.com/a=s0")
    seen = {}

    class _R:
        status_code = 200
        headers = {"Content-Type": "image/jpeg"}
        content = b"AVATAR"

    import requests
    monkeypatch.setattr(requests, "get", lambda url, timeout: seen.setdefault("url", url) and _R())
    r = client.get("/api/player/youtube-poster/vid1")
    assert r.status_code == 200
    assert r.data == b"AVATAR"
    assert seen["url"].endswith("=s512")


def test_other_avatar_hosts_are_not_fetched(setup, monkeypatch):
    dbp, client, tmp = setup
    _row(dbp, str(tmp / "gone" / "ep.mp4"), "https://evil.example/a.jpg")
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("fetched"))
    assert client.get("/api/player/youtube-poster/vid1").status_code == 404
