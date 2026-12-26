"""the seasonal music on /api/player/music-channels: first in the list, and
never the reason the others are missing."""

from __future__ import annotations

import threading

import pytest

web_server = pytest.importorskip("web_server")

import api.player as P  # noqa: E402

JAZZ = {"id": "music-genre-jazz", "name": "Jazz", "kind": "genre", "count": 30, "tracks": []}


@pytest.fixture
def world(tmp_path, monkeypatch):
    from core.player import guide_day, music_channels, season_music
    state = {"day": "2026-12-24", "mode": "season", "asked": []}

    def songs(_conn, holidays, hide_explicit=False):
        state["asked"].append([h.key for h in holidays])
        return [{"id": f"music-season-{h.key}", "name": h.name, "kind": "season", "count": 12, "tracks": []}
                for h in holidays]
    monkeypatch.setattr(P, "_music_disk_path", lambda: tmp_path / "kept.json")
    monkeypatch.setattr(music_channels, "read", lambda _conn, hide_explicit=False: [JAZZ])
    monkeypatch.setattr(season_music, "read", songs)
    monkeypatch.setattr(guide_day, "today", lambda *_a: state["day"])
    monkeypatch.setattr(P, "_season_mode", lambda: state["mode"])
    P._music_cache.clear()
    client = web_server.app.test_client()
    with client.session_transaction() as s:
        s["profile_id"] = 1

    def ids():
        r = client.get("/api/player/music-channels")
        assert r.status_code == 200
        return [c["id"] for c in r.get_json()["channels"]]
    yield ids, state, monkeypatch
    P._music_cache.clear()


def test_it_is_first_kept_and_gone_after_the_holiday(world):
    ids, state, _ = world
    assert ids() == ["music-season-christmas", "music-genre-jazz"] == ids()
    assert state["asked"] == [["christmas"]]                    # kept, not read again
    P._music_cache.clear()                                      # a restart
    assert ids()[0] == "music-season-christmas" and len(state["asked"]) == 1
    # the next holiday and the end of this one don't wait for the hours it is kept
    state["day"] = "2026-12-28"
    assert ids() == ["music-season-newyear", "music-season-christmas", "music-genre-jazz"]
    state["day"] = "2027-01-20"
    assert ids() == ["music-genre-jazz"]


def test_turned_off_it_is_gone_at_once(world):
    ids, state, monkeypatch = world
    assert len(ids()) == 2
    state["mode"] = "off"
    assert ids() == ["music-genre-jazz"]


def test_a_slow_or_failed_read_leaves_the_others(world):
    from core.player import season_music
    ids, _state, monkeypatch = world
    go = threading.Event()

    def slow(_conn, _holidays, hide_explicit=False):
        go.wait(20)
        return [{"id": "music-season-christmas", "name": "Christmas music", "kind": "season", "count": 12, "tracks": []}]
    monkeypatch.setattr(season_music, "read", slow)
    monkeypatch.setattr(P, "_SEASON_MUSIC_WAIT_SECONDS", 0.05)
    assert ids() == ["music-genre-jazz"]
    go.set()
    monkeypatch.setattr(P, "_SEASON_MUSIC_WAIT_SECONDS", 10.0)
    assert ids() == ["music-season-christmas", "music-genre-jazz"]
    P._music_cache.clear()
    P._music_disk_path().unlink()
    monkeypatch.setattr(season_music, "read", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("locked")))
    assert ids() == ["music-genre-jazz"]

def test_music_off_for_the_server_has_no_channels(world):
    from core import sides
    ids, state, monkeypatch = world
    assert ids()
    saved = sides._check
    sides.set_check(lambda side: side == "music")
    try:
        assert ids() == []
    finally:
        sides.set_check(saved)
    assert ids()
