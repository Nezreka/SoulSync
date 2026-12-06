"""a show page's episodes carry this profile's place, like Home's recently
added ones: a part-watched episode its bar, a watched one its check, a
rewatch part way its bar, the guest nothing (Dec 4)."""
from types import SimpleNamespace

import pytest

web_server = pytest.importorskip("web_server")
from api.video import detail as D  # noqa: E402


def _page():
    return {"seasons": [{"season_number": 1, "episodes": [
        {"id": 1, "runtime_minutes": 42, "watched": False},
        {"id": 2, "runtime_minutes": 42, "watched": False},
        {"id": 3, "runtime_minutes": 42, "watched": True},
        {"id": 4, "runtime_minutes": None, "watched": False}]}]}


def _fake(monkeypatch, *, guest=False):
    import api.player as P
    import core.player.watched_overlay as WO
    monkeypatch.setattr(P, "_profile", lambda: 2)
    monkeypatch.setattr(P, "_is_guest", lambda pid: guest)
    monkeypatch.setattr(P, "player_db", lambda: None)
    monkeypatch.setattr(D, "get_video_db", lambda: None, raising=False)
    import api.video as AV
    monkeypatch.setattr(AV, "get_video_db", lambda: None)
    places = {"episode": {"1": {"position_seconds": 600.0, "duration_seconds": 2520, "watched": False},
                          "3": {"position_seconds": 300.0, "duration_seconds": 2520, "watched": False}},
              "movie": {}}
    monkeypatch.setattr(WO, "home_overlay", lambda *a, **k: ({"movie": [], "episode": ["2", "3"], "youtube": []}, places))


def test_each_episode_gets_its_place(monkeypatch):
    _fake(monkeypatch)
    page = _page()
    D._episode_places(page, SimpleNamespace(rows=None))
    eps = {e["id"]: e for e in page["seasons"][0]["episodes"]}
    assert eps[1]["position_seconds"] == 600.0 and eps[1]["duration_seconds"] == 2520 and eps[1]["watched"] is False
    assert eps[2]["watched"] is True and eps[2]["position_seconds"] == 0
    assert eps[3]["watched"] is False and eps[3]["position_seconds"] == 300.0   # a rewatch part way
    assert eps[4]["duration_seconds"] is None and eps[4]["position_seconds"] == 0


def test_the_guest_is_shown_nothing(monkeypatch):
    _fake(monkeypatch, guest=True)
    page = _page()
    D._episode_places(page, SimpleNamespace(rows=None))
    assert all("position_seconds" not in e for e in page["seasons"][0]["episodes"])
