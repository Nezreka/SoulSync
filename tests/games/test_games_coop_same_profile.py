"""Several kids, one "Kids" profile, one game.

A co-op player was known by profile alone, so a second device on the host's own
profile was turned away ("This profile already has a controller."), and two
viewers on one profile were one: when one left, both had. A player is now a
profile on a device: each device gets a seat of its own.
"""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest
from flask import g

from api.games.sessions import SCREEN_COOKIE
from core.games.sessions import SessionPermissionError
from tests.games.test_games_profiles_and_onboarding import _make_games_app
from tests.games.test_games_session_control import _session
from tests.games.test_games_session_liveness import two_games  # noqa: F401

KIDS, DAD = 3, 1


@pytest.fixture
def party(two_games):  # noqa: F811
    """a four player game on the TV, played by Kids"""
    library, alpha, _ = two_games
    library.db.upsert_metadata(alpha, {"max_players_offline": 4, "coop": 1})
    sid = library.sessions.start_session(alpha, host_profile_id=KIDS, screen="tv")["session"]["id"]
    return library.sessions, sid, alpha


def _streaming(sessions, monkeypatch) -> Mock:
    """a game host that takes a connection for each player"""
    host = Mock(player_rtc=True, is_native=False, roster=None, effective_run_ahead=0, paused=False,
                has_stopped=False, hung_since=None)
    host.encode_config.return_value = {}
    host.why_unavailable.return_value = ""
    host.send_rpc.return_value = {"ok": True}
    host.negotiate_webrtc_offer.return_value = {"ok": True}
    host.add_webrtc_ice.return_value = {"ok": True}
    monkeypatch.setattr(sessions, "get_host", lambda _sid: host)
    return host


def test_four_kids_on_one_profile_get_a_seat_each(party):
    sessions, sid, _ = party
    join = lambda screen, **kw: sessions.join_coop_slot(sid, profile_id=KIDS, screen=screen, **kw)["slot"]  # noqa: E731
    assert [join("tablet"), join("phone"), join("laptop")] == [2, 3, 4]
    with pytest.raises(ValueError, match="No free co-op slot"):
        join("bedroom tv")
    # asking again is the same player, whatever seat it asks for
    assert join("phone") == 3 and join("phone", slot=2) == 3
    assert sorted(sessions.get_session(sid)["slots"]) == ["1", "2", "3", "4"]


def test_a_second_seat_needs_a_second_device(party):
    sessions, sid, _ = party
    with pytest.raises(ValueError, match="already playing this game on this device"):
        sessions.join_coop_slot(sid, profile_id=KIDS, screen="tv")
    # one that can't be told apart from the host's: as before
    with pytest.raises(ValueError, match="already has a controller"):
        sessions.join_coop_slot(sid, profile_id=KIDS)
    # and nobody can be told apart from a host nothing is known about
    with sessions.db.connect() as conn:
        conn.execute("UPDATE game_sessions SET slots_json = ? WHERE id = ?",
                     (json.dumps({"1": {"profile_id": KIDS, "client_kind": "desktop", "local": True}}), sid))
        conn.commit()
    with pytest.raises(ValueError, match="already has a controller"):
        sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet")
    assert sessions.join_coop_slot(sid, profile_id=DAD)["slot"] == 2


def test_a_guest_profile_can_bring_two_devices_as_well(party):
    sessions, sid, _ = party
    assert sessions.join_coop_slot(sid, profile_id=DAD, screen="phone")["slot"] == 2
    assert sessions.join_coop_slot(sid, profile_id=DAD, screen="laptop")["slot"] == 3


def test_only_the_hosts_device_adds_controllers_of_its_own(party):
    sessions, sid, _ = party
    with pytest.raises(SessionPermissionError):
        sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet", local=True)
    assert sessions.join_coop_slot(sid, profile_id=KIDS, screen="tv", local=True)["slot"] == 2
    # a second controller on the TV isn't the tablet's seat
    assert sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet")["slot"] == 3


def test_each_device_is_connected_to_its_own_seat(party, monkeypatch):
    sessions, sid, _ = party
    host = _streaming(sessions, monkeypatch)
    sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet")
    sessions.join_coop_slot(sid, profile_id=KIDS, screen="phone")
    offer = lambda screen: sessions.negotiate_webrtc_offer(sid, sdp="v=0", profile_id=KIDS, screen=screen)  # noqa: E731
    ice = lambda screen: sessions.add_webrtc_ice(sid, candidate="x", profile_id=KIDS, screen=screen)  # noqa: E731
    for screen, seat in (("phone", 3), ("tablet", 2)):
        for ask, command in ((offer, "webrtc_offer"), (ice, "webrtc_ice")):
            host.send_rpc.reset_mock()
            ask(screen)
            args, sent = host.send_rpc.call_args
            assert args == (command,) and (sent["peer_slot"], sent["peer_profile"]) == (seat, KIDS)
    host.negotiate_webrtc_offer.assert_not_called()
    offer("tv")
    ice("tv")
    host.negotiate_webrtc_offer.assert_called_once()
    host.add_webrtc_ice.assert_called_once()


def test_a_player_who_is_out_never_takes_over_the_hosts_picture(party, monkeypatch):
    """its page tries to connect again, and on the host's own profile that was
    the host's connection"""
    sessions, sid, alpha = party
    host = _streaming(sessions, monkeypatch)
    sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet")
    sessions.leave_coop_slot(sid, slot=2, actor_profile_id=KIDS, screen="tv")  # the host removed it
    sessions.seat_back(sid, profile_id=KIDS, screen="tablet")
    with pytest.raises(SessionPermissionError, match="Join it again"):
        sessions.negotiate_webrtc_offer(sid, sdp="v=0", profile_id=KIDS, screen="tablet")
    with pytest.raises(SessionPermissionError, match="Join it again"):
        sessions.add_webrtc_ice(sid, candidate="x", profile_id=KIDS, screen="tablet")
    host.negotiate_webrtc_offer.assert_not_called()
    # joining again is asking, and so is pressing Play there
    assert sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet")["slot"] == 2
    sessions.leave_coop_slot(sid, slot=2, actor_profile_id=KIDS, screen="tablet")
    assert sessions.start_session(alpha, host_profile_id=KIDS, screen="tablet")["session"]["id"] == sid
    sessions.negotiate_webrtc_offer(sid, sdp="v=0", profile_id=KIDS, screen="tablet")
    host.negotiate_webrtc_offer.assert_called_once()


def test_a_player_whose_tv_slept_sits_where_it_sat(party, monkeypatch):
    sessions, sid, _ = party
    host = _streaming(sessions, monkeypatch)
    for pid, screen in ((KIDS, "tablet"), (DAD, "phone")):
        seat = sessions.join_coop_slot(sid, profile_id=pid, screen=screen, client_kind="android_tv")["slot"]
        sessions.leave_coop_slot(sid, slot=seat, actor_profile_id=pid, lost=True)
        assert str(seat) not in sessions.get_session(sid)["slots"]
        host.bind_slot.reset_mock()
        sessions.seat_back(sid, profile_id=pid, screen=screen)
        back = sessions.get_session(sid)["slots"][str(seat)]
        assert (back["profile_id"], back["client_kind"]) == (pid, "android_tv")
        host.bind_slot.assert_called_once_with(seat, profile=pid)
    # nobody's seat is taken from them for it
    sessions.leave_coop_slot(sid, slot=2, actor_profile_id=KIDS, lost=True)
    assert sessions.join_coop_slot(sid, profile_id=KIDS, screen="laptop")["slot"] == 2
    sessions.seat_back(sid, profile_id=KIDS, screen="tablet")
    assert sessions.get_session(sid)["slots"]["2"]["screen"] == "laptop"
    # and leaving the seat it lost doesn't put out whoever has it now
    with pytest.raises(SessionPermissionError):
        sessions.leave_coop_slot(sid, slot=2, actor_profile_id=KIDS, screen="tablet")
    # the host still can, from any of its devices
    assert "2" not in sessions.leave_coop_slot(sid, slot=2, actor_profile_id=KIDS, screen="office pc")["slots"]


def test_play_on_another_device_brings_the_game_there(party, monkeypatch):
    sessions, sid, alpha = party
    host = _streaming(sessions, monkeypatch)
    sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet")
    # the tablet takes the game over: it's the host's now, not player 2 as well
    assert sessions.start_session(alpha, host_profile_id=KIDS, screen="tablet")["session"]["id"] == sid
    slots = sessions.get_session(sid)["slots"]
    assert list(slots) == ["1"] and slots["1"]["screen"] == "tablet"
    host.unbind_slot.assert_called_once_with(2)
    # which leaves the TV free to join
    assert sessions.join_coop_slot(sid, profile_id=KIDS, screen="tv")["slot"] == 2


def test_two_viewers_on_one_profile_are_two(party):
    sessions, sid, _ = party
    host = sessions.get_host(sid)
    for screen in ("tablet", "phone", "phone"):
        sessions.join_watcher(sid, profile_id=KIDS, client_kind="android_tv", screen=screen)
    assert sessions.get_session(sid)["viewer_count"] == 2 and host.watchers == 2
    # one leaves: the other's stream goes on
    sessions.leave_watcher(sid, profile_id=KIDS, screen="tablet")
    assert sessions.get_session(sid)["viewer_count"] == 1 and host.watchers == 1
    # and one that vanished is dropped by itself
    sessions.join_watcher(sid, profile_id=KIDS, screen="tablet")
    at, there = sessions._watch_seen[(sid, KIDS, "phone")]
    sessions._watch_seen[(sid, KIDS, "phone")] = (at - 600, there)
    sessions.reap_idle()
    assert [v["screen"] for v in sessions.get_session(sid)["viewers"]] == ["tablet"]


def test_the_second_kid_on_a_360_game_sits_on_a_guest_seat(party, tmp_path):
    from core.games.xenia_profiles import prepare

    sessions, sid, _ = party
    sessions.get_host(sid).roster = prepare(tmp_path, "4D530A81", "Kids", {DAD: "Dad"}, 4)
    assert sessions.join_coop_slot(sid, profile_id=KIDS, screen="tablet")["slot"] == 3
    assert sessions.join_coop_slot(sid, profile_id=DAD, screen="phone")["slot"] == 2


# ── the server's own side of it: who a request comes from ──────────────────


@pytest.fixture
def server(tmp_path, monkeypatch):
    app, lib, games = _make_games_app(tmp_path, monkeypatch)
    lib.db.upsert_metadata(games["Kirby Super Star (USA)"], {"max_players_offline": 4, "coop": 1, "age_rating": "E"})
    who = {"device": None}

    @app.before_request
    def _asking():
        g.profile_id, g.is_admin = KIDS, False
        if who["device"]:
            g.device_auth, g.device = True, {"id": who["device"], "profile_id": KIDS}

    _session(lib, games["Kirby Super Star (USA)"], "s1", host=KIDS)
    _streaming(lib.sessions, monkeypatch)
    with lib.db.connect() as conn:
        conn.execute("UPDATE game_sessions SET slots_json = ? WHERE id = 's1'", (json.dumps(
            {"1": {"profile_id": KIDS, "client_kind": "android_tv", "local": True, "screen": "device:11"}}),))
        conn.commit()
    return app, lib, who


def test_a_second_kids_tv_joins_as_player_2(server):
    app, lib, who = server
    client, base = app.test_client(), "/api/games/sessions/s1"
    who["device"] = 12
    joined = client.post(f"{base}/coop/join", json={"client_kind": "android_tv"})
    assert joined.status_code == 200 and joined.get_json()["slot"] == 2
    assert client.post(f"{base}/webrtc/offer", json={"sdp": "v=0"}).status_code == 200
    host = lib.sessions.get_host("s1")
    assert host.send_rpc.call_args.kwargs["peer_slot"] == 2
    host.negotiate_webrtc_offer.assert_not_called()
    # each knows which seat is its own, and nobody is told whose device is whose
    for device, seat in ((12, "2"), (11, "1")):
        who["device"] = device
        seen = client.get(base).get_json()["session"]
        assert [n for n, s in seen["slots"].items() if s["here"]] == [seat]
        assert "screen" not in json.dumps(seen["slots"]) and "device:" not in json.dumps(seen)
    # the first TV is still the host's
    assert client.post(f"{base}/webrtc/offer", json={"sdp": "v=0"}).status_code == 200
    host.negotiate_webrtc_offer.assert_called_once()
    # and once it removes the second, that one's told so, as anybody else would be
    assert client.post(f"{base}/coop/leave", json={"slot": 2}).status_code == 200
    who["device"] = 12
    for ask, body in (("offer", {"sdp": "v=0"}), ("ice", {"candidate": "x"})):
        no = client.post(f"{base}/webrtc/{ask}", json=body)
        assert no.status_code == 403 and no.get_json()["code"] == "not_your_session"
        assert "Join it again" in no.get_json()["error"]


def test_a_kid_back_from_the_home_screen_plays_on(server):
    app, lib, who = server
    client, base = app.test_client(), "/api/games/sessions/s1"
    who["device"] = 12
    client.post(f"{base}/coop/join", json={"client_kind": "android_tv"})
    lib.sessions.leave_coop_slot("s1", slot=2, actor_profile_id=KIDS, lost=True)
    assert client.get(f"{base}/webrtc/ice-config").status_code == 200
    assert lib.sessions.get_session("s1")["slots"]["2"]["screen"] == "device:12"


def test_browsers_that_never_signed_in_are_told_apart(server):
    app, lib, who = server
    base = "/api/games/sessions/s1"
    first, second = app.test_client(), app.test_client()
    # looking at a game names nobody
    first.get(base)
    assert first.get_cookie(SCREEN_COOKIE) is None
    joined = first.post(f"{base}/coop/join", json={}).get_json()
    assert joined["slot"] == 2 and joined["session"]["slots"]["2"]["here"] is True
    assert second.post(f"{base}/coop/join", json={}).get_json()["slot"] == 3
    assert first.post(f"{base}/coop/join", json={}).get_json()["slot"] == 2  # still itself
    cookie = first.get_cookie(SCREEN_COOKIE)
    assert cookie.http_only and cookie.same_site == "Lax"
    # a sign-in has a name of its own, and a made up cookie is no name
    with second.session_transaction() as signed_in:
        signed_in["device_id"] = "laptop"
    assert second.post(f"{base}/coop/join", json={}).get_json()["slot"] == 4
    third = app.test_client()
    third.set_cookie(SCREEN_COOKIE, "device:11")
    assert third.post(f"{base}/coop/join", json={}).status_code == 400  # full, and not the TV
    # a script keeps no cookies: it's nobody in particular
    script = app.test_client()
    res = script.post(f"{base}/coop/join", json={}, headers={"X-API-Key": "k"})
    assert res.status_code == 400 and "already has a controller" in res.get_json()["error"]
    assert script.get_cookie(SCREEN_COOKIE) is None
