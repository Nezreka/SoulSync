"""#3082: a season picked on its own stays on its own.

SoulSync watches every running show the library owns a part of. Unticking "add
to watchlist" was forgotten the moment that season landed, and a request for
the first season always put the show on the asker's watchlist.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from flask import Flask

from database.video_database import VideoDatabase

SHOW = 95396
AIRED = (date.today() - timedelta(days=2)).isoformat()
NEW = (date.today() + timedelta(days=3)).isoformat()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import api.video as videoapi
    import api.video.requests as vreq
    import core.profile_notify as pn
    import core.video.monitor_policy as policy
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    monkeypatch.setattr(pn, "_journal", lambda *a: None)
    monkeypatch.setattr(pn, "_emitter", None)
    monkeypatch.setattr(vreq, "_tmdb_lookup", lambda kind, tid: None)
    monkeypatch.setattr(vreq, "_search_now", lambda *a: False)
    monkeypatch.setattr(policy, "episodes_for_policy", lambda engine, tid, which, today: [
        {"season_number": 1, "episode_number": 1, "title": "Good News", "air_date": AIRED}])
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")

    @app.before_request
    def _fake_profile():
        from flask import g, request
        g.profile_id = int(request.headers.get("X-Test-Profile", 1))
        g.profile_name = "Tester %s" % g.profile_id
        g.can_download = True
        g.request_limit = 0
        g.is_admin = g.profile_id == 1

    try:
        yield app.test_client(), videoapi._video_db
    finally:
        videoapi._video_db = None


def _the_season_lands(db):
    db.upsert_show_tree("plex", {
        "server_id": "s1", "title": "Severance", "tmdb_id": SHOW, "status": "Returning Series",
        "seasons": [{"season_number": 1, "episodes": [
            {"episode_number": 1, "title": "Good News", "air_date": AIRED,
             "file": {"relative_path": "/s01e01.mkv", "size_bytes": 5}},
            {"episode_number": 2, "title": "Half Loop", "air_date": NEW}]}]})


def _watched(db, profile=1):
    return bool(db.watchlist_state("show", [SHOW], profile_id=profile).get(SHOW))


def _new_episodes(db, profile=1):
    rows = db.calendar_upcoming(AIRED, NEW, watchlist_only=True, profile_id=profile)
    return [r["episode_number"] for r in rows]


def _add(c, **more):
    return c.post("/api/video/wishlist/add", json={
        "show": {"tmdb_id": SHOW, "title": "Severance"},
        "episodes": [{"season_number": 1, "episode_number": 1, "air_date": AIRED}], **more})


def test_unticked_stays_off_the_watchlist_when_the_season_lands(client):
    c, db = client
    assert _add(c, watch=False).get_json()["success"]
    # still searched for: it isn't a mute
    assert [r["episode_number"] for r in db.episode_wishlist_to_download()] == [1]
    _the_season_lands(db)
    assert not _watched(db)
    assert _new_episodes(db) == []
    assert SHOW not in [r["tmdb_id"] for r in db.list_watchlist("show")]
    assert db.watchlist_counts()["show"] == 0


def test_without_a_word_a_running_show_is_watched_as_before(client):
    c, db = client
    _add(c)
    _the_season_lands(db)
    assert _watched(db) and 2 in _new_episodes(db)


def test_a_show_already_followed_stays_followed(client):
    c, db = client
    db.add_to_watchlist("show", SHOW, "Severance")
    _add(c, watch=False)
    assert _watched(db)


def test_following_it_later_works(client):
    c, db = client
    _add(c, watch=False)
    _the_season_lands(db)
    db.add_to_watchlist("show", SHOW, "Severance")
    assert _watched(db) and 2 in _new_episodes(db)


def test_picking_from_a_muted_show_searches_for_what_was_picked(client):
    c, db = client
    db.remove_from_watchlist("show", SHOW)
    _add(c, watch=False)
    assert len(db.episode_wishlist_to_download()) == 1
    assert not _watched(db)


def _ask(c, profile=2, **more):
    return c.post("/api/video/requests", headers={"X-Test-Profile": str(profile)}, json={
        "kind": "show", "tmdb_id": SHOW, "title": "Severance", "monitor": "first_season", **more}).get_json()["id"]


def test_a_request_for_just_the_season(client):
    c, db = client
    rid = _ask(c, follow=False)
    answer = c.post(f"/api/video/requests/{rid}/approve", json={}).get_json()
    assert answer["success"] and answer["wished"] == 1 and answer["following"] is False
    _the_season_lands(db)
    # not the asker's, and not the house's: profile 1's run would bring them
    for profile in (1, 2):
        assert not _watched(db, profile) and _new_episodes(db, profile) == []


def test_a_request_that_says_nothing_follows_as_before(client):
    c, db = client
    answer = c.post(f"/api/video/requests/{_ask(c)}/approve", json={}).get_json()
    assert answer["following"] is True and _watched(db, 2)


def test_the_approver_can_change_it(client):
    c, db = client
    rid = _ask(c, follow=False)
    c.post(f"/api/video/requests/{rid}/approve", json={"follow": True})
    assert _watched(db, 2) and db.get_video_request(rid)["follow"] == 1


def test_two_askers_each_get_what_they_asked_for(client):
    c, db = client
    first = _ask(c, 2, follow=False)
    _ask(c, 3, follow=True)
    assert c.post(f"/api/video/requests/{first}/approve", json={}).get_json()["following"] is True
    assert not _watched(db, 2) and _watched(db, 3)


def test_the_house_keeps_a_show_it_already_has(client):
    c, db = client
    _the_season_lands(db)
    rid = _ask(c, follow=False)
    c.post(f"/api/video/requests/{rid}/approve", json={})
    assert _watched(db, 1)      # profile 1 had it before anyone asked


def test_only_new_episodes_always_come_with_new_episodes(client):
    c, db = client
    rid = _ask(c, follow=False, monitor="future")
    assert db.get_video_request(rid)["follow"] is None


def test_the_apps_are_told_they_can_offer_it(client):
    c, _db = client
    for q in ("", "?kind=show&tmdb_id=%d" % SHOW):
        assert c.get("/api/video/requests/options" + q).get_json()["follow"] is True


def test_a_show_that_ends_leaves_the_watchlist_not_the_search(client, monkeypatch):
    """its last season may not be found yet. the clean-up muted the show, and a
    muted show's wished episodes are never searched for"""
    _c, db = client
    db.add_to_watchlist("show", SHOW, "Severance")
    db.add_episodes_to_wishlist(SHOW, "Severance", [
        {"season_number": 2, "episode_number": 10, "title": "Finale", "air_date": AIRED}])
    from core.automation.handlers.video_auto_wishlist_airing import _default_remove_show
    _default_remove_show(SHOW)
    assert not _watched(db)
    assert [r["episode_number"] for r in db.episode_wishlist_to_download()] == [10]
