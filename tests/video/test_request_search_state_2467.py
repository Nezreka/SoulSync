"""#2467: an approved request says what it's actually doing.

"On the way" covered searching, finding nothing, turning every release
down, waiting for a release date and downloading alike. each approved row
still on its way now carries ``search`` {stage, searches, last_search_at,
refusal}, read from the wishlist and the downloads table. and Search now on
the Requests page searches the requester's rows, not the admin's own
(empty) wishlist."""

from __future__ import annotations

from contextlib import closing

import pytest

from core.requests import video_progress
from tests.video.test_video_request_release_pick_2199 import _ask, env  # noqa: F401 - the shared app fixture


def _approve(db, kind="movie", tmdb=603, **kw):
    return db.claim_video_requests(kind, tmdb, resolved_by=1, **kw)


def _wish_row(db, sql, args=()):
    with closing(db._get_connection()) as conn:
        conn.execute(sql, args)
        conn.commit()


def _listed(client, tmdb=603):
    rows = client.get("/api/video/requests").get_json()["requests"]
    return next(r for r in rows if r["tmdb_id"] == tmdb)


def test_a_fresh_approval_waits_for_its_first_search(env):  # noqa: F811
    client, db, *_ = env
    _ask(db)
    _approve(db)
    db.add_movie_to_wishlist(603, "The Matrix", profile_id=5)
    assert _listed(client)["search"] == {"stage": "waiting", "searches": 0,
                                         "last_search_at": None, "refusal": None}


def test_searched_and_nothing_found_then_turned_down(env):  # noqa: F811
    client, db, *_ = env
    _ask(db)
    _approve(db)
    db.add_movie_to_wishlist(603, "The Matrix", profile_id=5)
    db.record_wishlist_search_outcome("movie", 603, False)
    db.record_wishlist_search_outcome("movie", 603, False)
    s = _listed(client)["search"]
    assert s["stage"] == "not_found" and s["searches"] == 2 and s["last_search_at"]
    db.record_wishlist_search_outcome("movie", 603, False, refusal="2160p WEB, over the size limit")
    s = _listed(client)["search"]
    assert s["stage"] == "refused" and s["searches"] == 3
    assert s["refusal"] == "2160p WEB, over the size limit"


def test_not_out_yet_and_downloading(env):  # noqa: F811
    client, db, *_ = env
    _ask(db)
    _approve(db)
    db.add_movie_to_wishlist(603, "The Matrix", profile_id=5, status="monitored")
    assert _listed(client)["search"]["stage"] == "not_released"
    _wish_row(db, "UPDATE video_wishlist SET status='wanted'")
    db.add_video_download({"kind": "movie", "media_id": 603, "title": "The Matrix", "status": "downloading"})
    assert _listed(client)["search"]["stage"] == "downloading"
    _wish_row(db, "UPDATE video_downloads SET status='importing'")
    assert _listed(client)["search"]["stage"] == "importing"


def test_an_episode_not_aired_is_not_out_yet(env):  # noqa: F811
    client, db, *_ = env
    _ask(db, kind="episode", tmdb=1399, title="GoT", season_number=1, episode_number=2)
    _approve(db, kind="episode", tmdb=1399, season_number=1, episode_number=2)
    db.add_episodes_to_wishlist(1399, "GoT", [
        {"season_number": 1, "episode_number": 2, "air_date": "2999-01-01"},
        {"season_number": 1, "episode_number": 3, "air_date": "2001-01-01"}], profile_id=5)
    assert _listed(client, 1399)["search"]["stage"] == "not_released"


def test_a_held_request_says_nothing_new(env):  # noqa: F811
    client, db, *_ = env
    rid = _ask(db)
    r = client.post(f"/api/video/requests/{rid}/approve", json={"acquisition": "manual"})
    assert r.status_code == 200
    assert "search" not in _listed(client)


def test_the_stage_order_is_most_telling_first():
    busy = {"wanted": 1, "unreleased": 0, "searches": 4, "refusal": "x"}
    assert video_progress.stage_of("on_the_way", busy, downloading=True, importing=True) == "importing"
    assert video_progress.stage_of("on_the_way", busy, downloading=True, importing=False) == "downloading"
    assert video_progress.stage_of("failed", busy, downloading=False, importing=False) == "gave_up"
    assert video_progress.stage_of("on_the_way", busy, downloading=False, importing=False) == "refused"


def test_search_now_searches_the_requesters_rows(env, monkeypatch):  # noqa: F811
    client, db, *_ = env
    import core.automation.handlers.video_process_wishlist as vpw
    from core.video import wishlist_search as ws
    _ask(db)
    _ask(db, pid=6, name="Sam")
    [first, _second] = _approve(db)
    for pid in (5, 6):
        db.add_movie_to_wishlist(603, "The Matrix", profile_id=pid)
    db.record_wishlist_search_outcome("movie", 603, False, refusal="cam")
    calls = []
    monkeypatch.setattr(ws, "manual_search", lambda scope, tmdb, **kw: calls.append(
        (scope, tmdb, kw["profile_id"], kw["all_sources"])) or {"queued": 1, "skipped": 0, "total": 1})
    monkeypatch.setattr(vpw, "reset_source_cooldowns", lambda: None)
    r = client.post(f"/api/video/requests/{first['id']}/search")
    assert r.status_code == 200 and r.get_json()["queued"] == 2
    assert calls == [("movie", 603, 5, True), ("movie", 603, 6, True)]
    # the backoff and the old reason are cleared on both rows
    with closing(db._get_connection()) as conn:
        assert {tuple(x) for x in conn.execute(
            "SELECT search_attempts, last_refusal FROM video_wishlist")} == {(0, None)}


def test_search_now_is_for_deciders_and_approved_titles(env, monkeypatch):  # noqa: F811
    client, db, _cfg, _admin, as_member, _notes = env
    from core.video import wishlist_search as ws
    monkeypatch.setattr(ws, "manual_search", lambda *a, **k: pytest.fail("searched"))
    rid = _ask(db)
    assert client.post(f"/api/video/requests/{rid}/search").status_code == 409   # still waiting
    _approve(db)
    as_member()
    assert client.post(f"/api/video/requests/{rid}/search").status_code == 403
