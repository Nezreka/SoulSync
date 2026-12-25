"""Who may take a session's streams, and whose saves a request may touch.

Session ids are listed to every watcher, and the WebRTC offer carries the
input channel as well as the picture: a watcher (a kid's profile among them)
could negotiate it and drive someone else's game, or pull the HLS of a game
their age rating rules out. And any signed-in profile could delete another
profile's save states, restore over their battery save, or load another
profile's (or another game's) state into a running session.
"""

from __future__ import annotations

import json

import api.games.sessions as sessions_api
from tests.games.test_games_session_control import _app, _session


def _coop(lib, sid: str, pid: int) -> None:
    with lib.db.connect() as conn:
        conn.execute(
            "UPDATE game_sessions SET slots_json = ? WHERE id = ?",
            (json.dumps({"2": {"profile_id": pid, "client_kind": "desktop"}}), sid),
        )
        conn.commit()


def test_the_play_stream_is_the_players_alone(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s1", host=7)
    who["profile"] = 9  # a watcher
    for method, path, body in (
        ("get", "/api/games/sessions/s1/webrtc/ice-config", None),
        ("post", "/api/games/sessions/s1/webrtc/offer", {"sdp": "v=0", "type": "offer"}),
        ("post", "/api/games/sessions/s1/webrtc/ice", {"candidate": "x"}),
    ):
        res = getattr(client, method)(path, json=body) if body else getattr(client, method)(path)
        assert res.status_code == 403, path
        assert res.get_json()["code"] == "not_your_session"
    # the host, a co-op player and an admin get past the gate
    for pid, admin in ((7, False), (8, False), (1, True)):
        if pid == 8:
            _coop(lib, "s1", 8)
        who["profile"], who["admin"] = pid, admin
        assert client.get("/api/games/sessions/s1/webrtc/ice-config").status_code != 403, pid


def test_the_watch_stream_holds_to_watching_and_the_rating(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s2", host=7)
    who["profile"] = 9
    monkeypatch.setattr(sessions_api, "_watch_rating_ok", lambda lib_, sess: True)
    # allowed through the gate (then 404: no host is running in a test)
    assert client.get("/api/games/sessions/s2/hls/index.m3u8").status_code == 404
    monkeypatch.setattr(sessions_api, "_watch_rating_ok", lambda lib_, sess: False)
    for path in ("/api/games/sessions/s2/hls/index.m3u8", "/api/games/sessions/s2/hls/seg1.m4s",
                 "/api/games/sessions/s2", "/api/games/sessions/s2/chat"):
        res = client.get(path)
        assert res.status_code == 403, path
        assert res.get_json()["code"] == "rating_restricted"
    # the game's own player always sees it
    who["profile"] = 7
    assert client.get("/api/games/sessions/s2").status_code == 200
    # watching turned off for a profile
    monkeypatch.setattr(sessions_api, "_watch_rating_ok", lambda lib_, sess: True)
    monkeypatch.setattr(lib.sessions, "get_permissions", lambda pid: {"can_watch": False})
    who["profile"] = 9
    assert client.get("/api/games/sessions/s2/hls/index.m3u8").get_json()["code"] == "watch_denied"


def _state(lib, pid, game, core="bsnes", ver="v1"):
    return lib.saves.save_state(profile_id=pid, game_id=game, core_id=core,
                                core_version_hash=ver, payload=b"state-bytes")


def test_save_states_and_backups_are_their_owners(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    kirby = games["Kirby Super Star (USA)"]
    st = _state(lib, 7, kirby)
    lib.saves.write_sram(7, kirby, b"sram-7")
    backup = lib.saves.backup_save(7, kirby, reason="manual")
    lib.saves.write_sram(7, kirby, b"sram-7-later")
    who["profile"] = 8
    assert client.delete(f"/api/games/saves/states/{st['id']}").status_code == 404
    assert client.post(f"/api/games/saves/backups/{backup['id']}/restore", json={}).status_code == 404
    assert lib.saves.list_states(7, kirby)  # still there
    # the owner can
    who["profile"] = 7
    assert client.post(f"/api/games/saves/backups/{backup['id']}/restore", json={}).status_code == 200
    assert client.delete(f"/api/games/saves/states/{st['id']}").status_code == 200


def _running(lib, sid: str) -> None:
    """the control stand-in behind a session's row"""
    from core.games.emu_host import EmuHostHandle

    lib.sessions._hosts[sid] = EmuHostHandle(
        session_id=sid, system_code="snes", core_id="bsnes", core_path="", rom_launch_path="")


def test_a_session_loads_only_its_own_players_state_of_its_game(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    names = list(games)
    kirby, other = games[names[0]], games[names[1]]
    _session(lib, kirby, "s3", host=7)
    theirs = _state(lib, 8, kirby)
    other_game = _state(lib, 7, other)
    mine = _state(lib, 7, kirby)
    who["profile"] = 7
    for st in (theirs, other_game):
        res = client.post("/api/games/sessions/s3/load-state", json={"state_id": st["id"]}).get_json()
        assert res["loaded"] is False and res["error"] == "save state not found"
    # a game that isn't running loads nothing, and says so
    res = client.post("/api/games/sessions/s3/load-state", json={"state_id": mine["id"]}).get_json()
    assert res["loaded"] is False and "running" in res["error"]
    _running(lib, "s3")
    assert client.post("/api/games/sessions/s3/load-state", json={"state_id": mine["id"]}).get_json()["loaded"] is True


def test_a_slot_loads_what_was_saved_in_it(tmp_path, monkeypatch):
    """the app asks for the slot, and the route knew only state ids: Load on
    a TV said nothing was saved, whatever was"""
    client, lib, games, who = _app(tmp_path, monkeypatch)
    names = list(games)
    kirby, other = games[names[0]], games[names[1]]
    _session(lib, kirby, "s5", host=7)
    _running(lib, "s5")
    who["profile"] = 7
    load = lambda **body: client.post("/api/games/sessions/s5/load-state", json=body)  # noqa: E731
    _state(lib, 8, kirby)  # another player's slot 0, and this player's of another game
    _state(lib, 7, other)
    lib.saves.save_state(profile_id=7, game_id=kirby, core_id="bsnes", core_version_hash="v1",
                         payload=b"left off", kind="instant_resume")
    assert load(slot=0).status_code == 404  # none of those is this slot
    taken = []
    monkeypatch.setattr(lib.sessions._hosts["s5"].__class__, "load_state_bytes",
                        lambda _self, payload: taken.append(payload) or True)
    assert client.post("/api/games/sessions/s5/save-state", json={"slot": 0}).status_code == 201
    res = load(slot=0)
    assert res.status_code == 200 and res.get_json()["loaded"] is True
    assert len(taken) == 1
    # saved with another version of the emulator: refused, and in words
    _state(lib, 7, kirby, ver="v2")
    res = load(slot=0)
    assert res.status_code == 409 and res.get_json()["loaded"] is False and res.get_json()["error"]
    assert load(slot="x").status_code == 400 and load().status_code == 400


def test_saving_a_state_is_for_the_host_or_driver(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s4", host=7)
    who["profile"] = 9
    res = client.post("/api/games/sessions/s4/save-state", json={"slot": 1})
    assert res.status_code == 403 and res.get_json()["code"] == "not_your_session"
    who["profile"] = 7
    # with nothing running there's nothing to save (it wrote five bytes as a state)
    res = client.post("/api/games/sessions/s4/save-state", json={"slot": 1})
    assert res.status_code == 409 and res.get_json()["code"] == "not_running"
    assert lib.saves.list_states(7, games["Kirby Super Star (USA)"]) == []
    _running(lib, "s4")
    assert client.post("/api/games/sessions/s4/save-state", json={"slot": "one"}).status_code == 400
    assert client.post("/api/games/sessions/s4/save-state", json={"slot": 1}).status_code == 201


def test_a_paused_game_is_resumed_by_whoever_may_pause_it(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s5", host=7)
    who["profile"] = 7
    assert client.post("/api/games/sessions/s5/resume", json={}).get_json()["code"] == "not_running"
    _running(lib, "s5")
    assert client.post("/api/games/sessions/s5/pause", json={}).get_json()["session"]["state"] == "paused"
    who["profile"] = 9
    assert client.post("/api/games/sessions/s5/resume", json={}).status_code == 403
    who["profile"] = 7
    assert client.post("/api/games/sessions/s5/resume", json={}).get_json()["session"]["state"] == "playing"
    assert client.post("/api/games/sessions/nope/resume", json={}).status_code == 404


def test_input_with_words_for_numbers_is_refused(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s6", host=7)
    who["profile"] = 7
    for body in ({"axes": ["left"]}, {"seq": None}, {"slot": "two"}, {"axes": 5}):
        assert client.post("/api/games/sessions/s6/input", json=body).status_code == 400, body


def test_games_off_closes_the_whole_side_but_watching(tmp_path, monkeypatch):
    """one gate for the blueprint: routes that forgot their own check
    (downloads, wishlist, watchlist, saves, tools) served a profile with
    Games off. watching stands on its own"""
    from flask import g

    from tests.games.test_games_profiles_and_onboarding import _make_games_app

    app, lib, games = _make_games_app(tmp_path, monkeypatch)
    who = {"admin": False}

    @app.before_request
    def _games_off():
        g.profile_id, g.is_admin = 9, who["admin"]
        g.perms = {"games.access": False, "games.watch": True}

    client = app.test_client()
    _session(lib, games["Kirby Super Star (USA)"], "s5", host=7)
    monkeypatch.setattr(sessions_api, "_watch_rating_ok", lambda lib_, sess: True)
    for path in ("/api/games/downloads", "/api/games/wishlist", "/api/games/watchlist",
                 "/api/games/continue-playing", "/api/games/tools/audit", "/api/games/controllers"):
        res = client.get(path)
        assert res.status_code == 403, path
        assert res.get_json()["code"] == "games_denied", path
    for path in ("/api/games/sessions", "/api/games/sessions/s5", "/api/games/sessions/s5/chat"):
        assert client.get(path).status_code == 200, path
    assert client.get("/api/games/sessions/s5/hls/index.m3u8").status_code == 404  # no host in a test
    who["admin"] = True
    assert client.get("/api/games/downloads").status_code == 200


def test_controller_signaling_follows_server_owned_seats(tmp_path, monkeypatch):
    from unittest.mock import Mock

    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "multi", host=7, driver=9)
    _coop(lib, "multi", 8)
    host = Mock(player_rtc=True, is_native=False, has_stopped=False)
    host.encode_config.return_value = {}
    host.send_rpc.return_value = {"ok": True}
    host.negotiate_webrtc_offer.return_value = {"ok": True}
    host.add_webrtc_ice.return_value = {"ok": True}
    monkeypatch.setattr(lib.sessions, "get_host", lambda sid: host)
    base = "/api/games/sessions/multi"
    for profile, seat in [(8, 2), (9, 1)]:
        who["profile"] = profile
        for route, cmd in [("offer", "webrtc_offer"), ("ice", "webrtc_ice")]:
            response = client.post(f"{base}/webrtc/{route}", json={
                "sdp": "v=0", "candidate": "x", "peer_slot": 0, "profile_id": 7,
            })
            assert response.status_code == 200
            args, kw = host.send_rpc.call_args
            assert args == (cmd,)
            assert (kw["peer_slot"], kw["peer_profile"]) == (seat, profile)
    host.negotiate_webrtc_offer.assert_not_called()
    host.add_webrtc_ice.assert_not_called()
    assert not lib.sessions.process_input_packet("multi", profile_id=9, slot=2)["accepted"]
    who["profile"] = 8
    assert client.post(base + "/return-control", json={}).status_code == 403
    host.player_rtc = False
    assert client.post(base + "/webrtc/offer", json={"sdp": "v=0"}).status_code != 200
    host.negotiate_webrtc_offer.assert_not_called()
    who["profile"] = 7
    assert client.post(base + "/webrtc/offer", json={"sdp": "v=0"}).status_code == 200
    host.negotiate_webrtc_offer.assert_called_once()
    with lib.db.connect() as conn:
        conn.execute("UPDATE game_sessions SET handoff_state='GUEST_DRIVING' WHERE id='multi'")
        conn.commit()
    who["profile"] = 9
    returned = client.post(base + "/return-control", json={})
    assert returned.get_json()["session"]["driver_profile_id"] == 7
    host.transition_driver.assert_called_once_with(2, guest=0)
    assert client.post(base + "/webrtc/offer", json={"sdp": "v=0"}).status_code == 403


def test_controller_monitor_reclaims_and_releases_disconnected_seat(tmp_path, monkeypatch):
    import threading
    import time
    from types import SimpleNamespace
    from unittest.mock import Mock

    import core.games.sessions as sessions

    _, lib, games, _ = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "seats", host=7, driver=9)
    _coop(lib, "seats", 8)
    with lib.db.connect() as conn:
        conn.execute("UPDATE game_sessions SET handoff_state='GUEST_DRIVING' WHERE id='seats'")
        conn.commit()
    host = Mock(player_rtc=True, is_native=True, effective_run_ahead=0)
    host.encode_config.return_value = {}
    host.send_rpc.side_effect = [
        {"ok": True, "connected": [1, 2], "epoch": 1, "reclaim": True},
        {"ok": True, "connected": [], "epoch": 2, "reclaim": False},
        {"ok": True, "connected": [], "epoch": 2, "reclaim": False},
    ]
    monkeypatch.setattr(lib.sessions, "get_host", lambda sid: host)
    tasks = []
    monkeypatch.setattr(sessions, "threading", SimpleNamespace(
        Thread=lambda **kw: SimpleNamespace(start=lambda: tasks.append(kw["target"]))))
    # this thread's own clock: the idle check of another test's game took a tick
    # from it now and then, and the seat was never let go
    ticks, here = iter([0, 4]), threading.current_thread()
    monkeypatch.setattr(sessions, "time", SimpleNamespace(
        sleep=lambda s: None if threading.current_thread() is here else time.sleep(s),
        monotonic=lambda: next(ticks) if threading.current_thread() is here else time.monotonic()))
    lib.sessions._monitor_players("seats", host)
    tasks[0]()
    assert lib.sessions.get_session("seats")["driver_profile_id"] == 7
    assert not lib.sessions.get_session("seats")["slots"]
    host.transition_driver.assert_called_once_with(2, guest=0)
    host.unbind_slot.assert_called_once_with(2)
