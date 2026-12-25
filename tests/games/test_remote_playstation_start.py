"""starting a PS5 stream: a console whose user has a sign-in passcode gets it
from the pairing (asked for once, kept with it), and a console in rest mode is
awake before the session asks for it."""

from __future__ import annotations

import io
import json

import pytest

from core.games import bridge_install as BI
from core.games import chiaki_protocol as CH
from tests.games.test_games_session_control import _app


def _paired_ps5(tmp_path, monkeypatch):
    client, lib, _, who = _app(tmp_path, monkeypatch)
    who["profile"], who["admin"] = 1, True
    ps5 = lib.remote_hosts.add_host(kind="chiaki", host="192.168.86.22", name="PS5-672")
    monkeypatch.setattr(CH, "pair_playstation_host", lambda host, pin, psn, **kw: {
        "paired": True, "host_type": "PS5", "rp_key": "aa" * 16, "regist_key": "a1b2c3d4",
        "psn_account_id": psn, "host_id": "PS5HOST", "host_name": "PS5-672", "mac_address": "112233445566"})
    lib.remote_hosts.pair_host(ps5["id"], pin="12345678",
                               psn_account_id=CH.normalize_psn_account_id("1234567890123456789"), host_type="PS5")
    fake_bin = tmp_path / "soulsync-remote-bridge.exe"
    fake_bin.write_bytes(b"stub")
    monkeypatch.setattr(BI, "resolve_bridge_binary", lambda: fake_bin)
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: {"webrtc": True, "chiaki": True, "hevc": True})
    argvs: list[list[str]] = []

    class _Proc:
        def __init__(self, argv):
            argvs.append(list(argv))
            self.stdin, self.stderr = io.StringIO(), io.StringIO()
            self.stdout = io.StringIO('{"ready": true, "kind": "chiaki"}\n')
            self._rc = None

        def poll(self):
            return self._rc

        def terminate(self):
            self._rc = 0

        def wait(self, timeout=None):
            self._rc = 0

        def kill(self):
            self._rc = -9

    import core.games.remote_hosts as RH
    monkeypatch.setattr(RH.subprocess, "Popen", lambda argv, **kw: _Proc(argv))
    monkeypatch.setattr(RH.time, "sleep", lambda s: None)
    # with no sleep its thread would spin, and race the tests that call it
    monkeypatch.setattr(RH.RemoteHostManager, "_watch", lambda self, sid: None)
    return client, lib, ps5, argvs


def _flag(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def test_the_passcode_is_kept_with_the_pairing_and_given_to_the_bridge(tmp_path, monkeypatch):
    client, lib, ps5, argvs = _paired_ps5(tmp_path, monkeypatch)
    monkeypatch.setattr(lib.remote_hosts, "_playstation_status", lambda addr: "awake")
    lib.remote_hosts.start_session(ps5["id"], host_profile_id=1)
    assert _flag(argvs[-1], "--login-pin") is None              # none yet
    r = client.post(f"/api/games/remote/hosts/{ps5['id']}/sessions", json={"login_pin": "4321"})
    assert r.status_code == 201
    assert _flag(argvs[-1], "--login-pin") == "4321"
    lib.remote_hosts.start_session(ps5["id"], host_profile_id=1)
    assert _flag(argvs[-1], "--login-pin") == "4321"            # kept for next time
    listed = client.get("/api/games/remote/hosts").get_data(as_text=True)
    assert '"4321"' not in listed                               # never sent back out (bare, an id can hold it)
    lib.remote_hosts.start_session(ps5["id"], host_profile_id=1, login_pin="")
    assert _flag(argvs[-1], "--login-pin") is None              # cleared


@pytest.mark.parametrize("bad", ["12", "abcd", "123456789"])
def test_a_passcode_that_isnt_one_is_refused(tmp_path, monkeypatch, bad):
    client, lib, ps5, argvs = _paired_ps5(tmp_path, monkeypatch)
    r = client.post(f"/api/games/remote/hosts/{ps5['id']}/sessions", json={"login_pin": bad})
    assert r.status_code == 400 and not argvs


def test_a_console_in_rest_mode_is_awake_before_the_session_starts(tmp_path, monkeypatch):
    client, lib, ps5, argvs = _paired_ps5(tmp_path, monkeypatch)
    said = iter(["standby", None, "standby", "awake"])
    events: list[str] = []
    monkeypatch.setattr(lib.remote_hosts, "_playstation_status",
                        lambda addr: (events.append("asked"), next(said))[1])
    monkeypatch.setattr(lib.remote_hosts, "wake_host", lambda host_id: events.append("woke"))
    lib.remote_hosts.start_session(ps5["id"], host_profile_id=1, wake=True)
    assert events == ["asked", "woke", "asked", "asked", "asked"]
    assert len(argvs) == 1                                       # and only then the bridge


def test_an_awake_console_isnt_woken(tmp_path, monkeypatch):
    client, lib, ps5, argvs = _paired_ps5(tmp_path, monkeypatch)
    monkeypatch.setattr(lib.remote_hosts, "_playstation_status", lambda addr: "awake")
    monkeypatch.setattr(lib.remote_hosts, "wake_host", lambda host_id: pytest.fail("woke an awake console"))
    lib.remote_hosts.start_session(ps5["id"], host_profile_id=1, wake=True)
    assert len(argvs) == 1


def test_starting_again_takes_over_your_own_stream_not_someone_elses(tmp_path, monkeypatch):
    """a tv app that was closed left its session running, and the console
    answered "already in use" to every start after it"""
    client, lib, ps5, _ = _paired_ps5(tmp_path, monkeypatch)
    start = f"/api/games/remote/hosts/{ps5['id']}/sessions"
    first = client.post(start, json={}).get_json()["session"]["session_id"]
    second = client.post(start, json={}).get_json()["session"]["session_id"]
    assert lib.remote_hosts.get_session(first) is None
    assert lib.remote_hosts.get_session(second) is not None
    lib.remote_hosts._sessions[second].host_profile_id = 9  # another admin is playing
    client.post(start, json={})
    assert lib.remote_hosts.get_session(second) is not None


@pytest.mark.parametrize("connected, ended", [(False, True), (True, False)])
def test_a_stream_nobody_is_connected_to_ends_itself(tmp_path, monkeypatch, connected, ended):
    client, lib, ps5, _ = _paired_ps5(tmp_path, monkeypatch)
    rh = lib.remote_hosts
    monkeypatch.setattr(type(rh), "ABANDONED_EVERY_S", 0.0)
    sid = client.post(f"/api/games/remote/hosts/{ps5['id']}/sessions", json={}).get_json()["session"]["session_id"]
    sess = rh.get_session(sid)
    import core.games.remote_hosts as RH
    clock = {"t": 0.0, "asked": 0}

    def stats(cmd, **kw):
        clock["t"] += 50.0
        clock["asked"] += 1
        if clock["asked"] > 6:
            rh._sessions.pop(sid, None)  # the test's own end
        return {"ok": True, "webrtc_connected": connected}
    monkeypatch.setattr(sess, "send_rpc", stats)
    monkeypatch.setattr(RH.time, "monotonic", lambda: clock["t"])
    rh._end_when_abandoned(sid)
    assert (clock["asked"] <= 4) is ended


def test_the_console_gets_time_to_let_go_of_the_stream_taken_over(tmp_path, monkeypatch):
    client, lib, ps5, _ = _paired_ps5(tmp_path, monkeypatch)
    rh, calls = lib.remote_hosts, []

    def start(host_id, **kw):
        calls.append(kw.get("wake"))
        return {"session_id": f"remote-{len(calls)}", "quit_reason_code": rh.IN_USE_CODE if len(calls) < 3 else None}
    monkeypatch.setattr(rh, "_start_session", start)
    # nothing of ours was running: the console really is in use, said at once
    assert rh.start_session(ps5["id"], host_profile_id=1, wake=True)["quit_reason_code"] == rh.IN_USE_CODE
    assert calls == [True]
    calls.clear()
    monkeypatch.setattr(rh, "_take_over", lambda *a: True)
    assert rh.start_session(ps5["id"], host_profile_id=1, wake=True)["session_id"] == "remote-3"
    assert calls == [True, False, False]


def test_the_in_use_code_is_the_bridges():
    from pathlib import Path
    src = (Path(CH.__file__).parents[2] / "services/remote_bridge/src/main.cpp").read_text(encoding="utf-8")
    from core.games.remote_hosts import RemoteHostManager
    after = src.split("case CHIAKI_QUIT_REASON_SESSION_REQUEST_RP_IN_USE:", 1)[1]
    assert after.lstrip().startswith(f'return "{RemoteHostManager.IN_USE_CODE}"')


def test_background_work_steps_aside_for_remote_play(tmp_path, monkeypatch):
    """a loudness scan pulled 900 Mbps off the nas while the PS5's picture came
    in on the same wire: the picture lost packets and skipped"""
    from core.background_work import governor as G
    client, lib, ps5, _ = _paired_ps5(tmp_path, monkeypatch)
    before = G._streaming_games()
    sid = client.post(f"/api/games/remote/hosts/{ps5['id']}/sessions", json={}).get_json()["session"]["session_id"]
    assert G._streaming_games() == before + 1
    lib.remote_hosts.end_session(sid)
    assert G._streaming_games() == before


def test_a_status_line_before_the_ready_line_is_not_taken_for_it(tmp_path, monkeypatch):
    import io
    from core.games.remote_hosts import RemoteBridgeSession

    class _P:
        stdout = io.StringIO('Starting RTSP handshake\n\n{"ready": true, "kind": "moonlight"}\n')
        stderr = None

        def poll(self):
            return None
    s = RemoteBridgeSession(session_id="remote-x", host_id="h", kind="moonlight", host_name="PC",
                            host_addr="1.2.3.4", host_profile_id=1, app_id=None, app_title="",
                            width=1920, height=1080, fps=60, bitrate_kbps=20000, proc=_P())
    s.start_reader()
    assert s._answers.get(timeout=2) == '{"ready": true, "kind": "moonlight"}'
    assert "Starting RTSP handshake" in s.log_tail
