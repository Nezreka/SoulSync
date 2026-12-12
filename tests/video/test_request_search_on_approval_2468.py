"""#2468: an approved movie or tv request is searched right away, not at the
next wishlist tick.

the approval runs the wishlist drain itself over just that title's rows (so
the release window, library switches, packs and the cutoff all still apply,
and the outcome is recorded on the row). a request held for a release pick
is not searched, and nothing runs while that wishlist automation is off or
has no library folder."""

from __future__ import annotations

import json

import pytest

from core.automation.handlers import video_process_wishlist as vpw
from core.video import wishlist_search as ws
from tests.video.test_video_request_release_pick_2199 import _ask, env  # noqa: F401 - the shared app fixture


@pytest.fixture()
def searched(monkeypatch):
    calls = []
    monkeypatch.setattr(ws, "search_approved",
                        lambda kind, tmdb, pids, **kw: calls.append((kind, int(tmdb), sorted(pids), kw)) or True)
    return calls


def test_an_approved_movie_is_searched_now(env, searched):  # noqa: F811
    client, db, _cfg, _admin, _member, _notes = env
    rid = _ask(db)
    _ask(db, pid=6, name="Sam")          # a second ask for the same film
    r = client.post(f"/api/video/requests/{rid}/approve", json={})
    assert r.status_code == 200 and r.get_json()["acquisition"] == "auto"
    assert [(k, t, p) for k, t, p, _kw in searched] == [("movie", 603, [5, 6])]


def test_a_request_held_for_a_release_pick_is_not_searched(env, searched):  # noqa: F811
    client, db, _cfg, _admin, _member, _notes = env
    rid = _ask(db)
    r = client.post(f"/api/video/requests/{rid}/approve", json={"acquisition": "manual"})
    assert r.status_code == 200 and r.get_json()["acquisition"] == "manual"
    assert searched == []


class _Automations:
    def __init__(self, enabled=True, cfg=None):
        self.row = {"enabled": 1 if enabled else 0, "action_config": json.dumps(cfg or {"max_simultaneous_downloads": 2})}

    def get_system_automation_by_action(self, action):
        return dict(self.row, action_type=action)


@pytest.fixture()
def drain(monkeypatch):
    """the drain as the approval calls it: what it was asked to fetch"""
    runs = []

    def fake(config, deps, *, media_type, fetch_items, still_wanted):
        deps.update_progress(None, phase="x")
        runs.append({"config": config, "media_type": media_type, "items": fetch_items(media_type)})
        return {"status": "completed", "searched": 1, "grabbed": 0}

    monkeypatch.setattr(vpw, "auto_video_process_wishlist", fake)
    monkeypatch.setattr(vpw, "_default_target_dir", lambda mt: "/media/" + mt)
    autos = _Automations()
    monkeypatch.setattr("database.music_database.get_database", lambda: autos)
    return runs, autos, monkeypatch


def test_the_approval_search_is_the_drain_over_just_that_title(env, drain):  # noqa: F811
    _client, db, *_ = env
    runs, _autos, monkeypatch = drain
    rows = {5: [{"tmdb_id": 603, "title": "The Matrix"}, {"tmdb_id": 604, "title": "Reloaded"}],
            6: [{"tmdb_id": 603, "title": "The Matrix"}]}
    monkeypatch.setattr(db, "movie_wishlist_to_download",
                        lambda due_only=True, profile_id=None: rows.get(profile_id, []))
    assert ws.search_approved("movie", 603, [5, 6], wait=True) is True
    [run] = runs
    assert run["media_type"] == "movie"
    assert run["config"] == {"max_simultaneous_downloads": 2}
    # the other film on the wishlist waits for its tick; two asks are one search
    assert [it["tmdb_id"] for it in run["items"]] == [603]


def test_an_episode_request_searches_that_episode_only(env, drain):  # noqa: F811
    _client, db, *_ = env
    runs, _autos, monkeypatch = drain
    eps = [{"show_tmdb_id": 1399, "season_number": s, "episode_number": e} for s, e in ((1, 1), (1, 2), (2, 1))]
    monkeypatch.setattr(db, "episode_wishlist_to_download", lambda due_only=True, profile_id=None: list(eps))
    monkeypatch.setattr(ws, "_scene", lambda items, _db: items)
    ws.search_approved("episode", 1399, [5], season_number=1, episode_number=2, wait=True)
    assert [(it["season_number"], it["episode_number"]) for it in runs[0]["items"]] == [(1, 2)]
    runs.clear()
    ws.search_approved("show", 1399, [5], season_number=1, episode_number=2, wait=True)
    assert len(runs[0]["items"]) == 3      # a show request searches every wished episode of it


def test_nothing_runs_with_the_automation_off_or_no_folder(env, drain):  # noqa: F811
    runs, autos, monkeypatch = drain
    autos.row["enabled"] = 0
    assert ws.search_approved("movie", 603, [5], wait=True) is False
    autos.row["enabled"] = 1
    monkeypatch.setattr(vpw, "_default_target_dir", lambda mt: "")
    assert ws.search_approved("movie", 603, [5], wait=True) is False
    assert ws.search_approved("youtube", 603, [5], wait=True) is False
    assert runs == []


def test_a_busy_drain_is_waited_for_not_doubled(env, monkeypatch):  # noqa: F811
    answers = [{"status": "skipped", "reason": "already_running"},
               {"status": "completed", "searched": 1, "grabbed": 1}]
    calls = []
    monkeypatch.setattr(vpw, "auto_video_process_wishlist",
                        lambda *a, **k: calls.append(k["media_type"]) or answers.pop(0))
    monkeypatch.setattr(vpw, "_default_target_dir", lambda mt: "/media")
    monkeypatch.setattr("database.music_database.get_database", lambda: _Automations())
    monkeypatch.setattr(ws, "_APPROVED_POLL_SECONDS", 0)
    ws.search_approved("movie", 603, [5], wait=True)
    assert calls == ["movie", "movie"]
