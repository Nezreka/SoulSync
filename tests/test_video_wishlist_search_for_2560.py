"""#2560: an admin searches a wish from everyone's view, for the profile
whose wish it is (its library and quality profile). nobody else can name
another profile: they get their own, or a 403."""

from __future__ import annotations

import pytest
from flask import Flask

from database.video_database import VideoDatabase


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    import api.video as videoapi
    import api.video.access as access
    import api.video.wishlist as W
    import core.video.sources as sources
    import core.video.wishlist_search as WS
    monkeypatch.setattr(sources, "resolve_video_server", lambda: "plex")
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "v.db"))
    state = {"me": 1, "admin": True, "calls": []}
    monkeypatch.setattr(W, "_profile", lambda: state["me"])
    monkeypatch.setattr(access, "may_see_all_requests", lambda: state["admin"])
    monkeypatch.setattr(WS, "manual_search",
                        lambda scope, tmdb, **kw: state["calls"].append(kw["profile_id"]) or {
                            "queued": 1, "skipped": 0, "total": 1})
    monkeypatch.setattr("core.automation.handlers.video_process_wishlist.reset_source_cooldowns",
                        lambda: None)
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    try:
        yield app.test_client(), state
    finally:
        videoapi._video_db = None


@pytest.mark.parametrize("path", ["/api/video/wishlist/search", "/api/video/wishlist/retry"])
def test_an_admin_searches_for_whoever_wants_it(setup, path):
    client, state = setup
    r = client.post(path, json={"scope": "movie", "tmdb_id": 5, "for_profile": 4})
    assert r.status_code == 200, r.get_json()
    assert state["calls"] == [4]


@pytest.mark.parametrize("path", ["/api/video/wishlist/search", "/api/video/wishlist/retry"])
def test_anyone_else_cannot_name_another_profile(setup, path):
    client, state = setup
    state["admin"] = False
    state["me"] = 3
    r = client.post(path, json={"scope": "movie", "tmdb_id": 5, "for_profile": 4})
    assert r.status_code == 403
    assert state["calls"] == []
    # their own is fine, said or not
    assert client.post(path, json={"scope": "movie", "tmdb_id": 5, "for_profile": 3}).status_code == 200
    assert client.post(path, json={"scope": "movie", "tmdb_id": 5}).status_code == 200
    assert state["calls"] == [3, 3]


def test_a_junk_profile_is_refused(setup):
    client, _state = setup
    r = client.post("/api/video/wishlist/search", json={"scope": "movie", "tmdb_id": 5, "for_profile": "x"})
    assert r.status_code == 400
