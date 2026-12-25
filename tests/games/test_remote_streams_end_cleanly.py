"""PC and PlayStation streams: started one at a time, their keys never where any
program can read them, gone from the list once they end, and a PC asked for as
many frames as the screen shows"""

from __future__ import annotations

import io
import json
import os
import threading
import time

import pytest

from core import child_processes
from core.games import bridge_install as BI
from core.games import moonlight_protocol as ML
from core.games import remote_hosts as RH
from core.games.settings import resolve_remote_play_bitrate_kbps
from tests.games.test_games_session_control import _app

READY = '{"ready": true, "kind": "moonlight"}\n'


class _Pipe(io.StringIO):
    """what was written, readable after a close"""


class FakeBridge:
    def __init__(self, argv, lines=READY, **kw):
        self.argv, self.kw = list(argv), kw
        self.stdin, self.stdout, self.stderr = _Pipe(), io.StringIO(lines), io.StringIO()
        self.rc = None

    def poll(self):
        return self.rc

    def terminate(self):
        self.rc = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.rc = -9


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """(library, client, the PC's id, bridges started, caps)"""
    client, lib, _, who = _app(tmp_path, monkeypatch)
    who["profile"], who["admin"] = 1, True
    host = lib.remote_hosts.add_host(kind="moonlight", host="192.168.86.20", name="GAMING-PC")
    with lib.remote_hosts.db.connect() as conn:
        conn.execute("UPDATE game_remote_hosts SET paired = 1, credentials_json = ? WHERE id = ?",
                     (json.dumps({"identity": {"uniqueid": "ab"}}), host["id"]))
        conn.commit()
    fake = tmp_path / "bridge.exe"
    fake.write_bytes(b"stub")
    caps = {"webrtc": True, "moonlight": True, "chiaki": True, "hevc": True, "secrets_stdin": True, "pads": 4}
    started: list[FakeBridge] = []

    def popen(argv, **kw):
        started.append(FakeBridge(argv, **kw))
        return started[-1]

    monkeypatch.setattr(BI, "resolve_bridge_binary", lambda: fake)
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: dict(caps))
    monkeypatch.setattr(ML, "probe_sunshine_host", lambda *a, **k: {"current_game": 0, "app_version": "7.1"})
    monkeypatch.setattr(ML, "launch_app", lambda *a, **k: {
        "rikey": "aa" * 16, "rikeyid": 77, "session_url": "rtsp://192.168.86.20:48010/secret"})
    monkeypatch.setattr(RH.subprocess, "Popen", popen)
    # its bridge isn't asked anything by itself in these tests
    monkeypatch.setattr(RH.RemoteHostManager, "_watch", lambda self, sid: None)
    yield lib, client, host["id"], started, caps
    for sid in list(lib.remote_hosts._sessions):
        lib.remote_hosts.end_session(sid)


def _start(lib, host_id, **kw):
    return lib.remote_hosts.start_session(host_id, host_profile_id=1, app_id="1", **kw)


def test_the_streams_keys_are_never_on_the_command_line(pc):
    lib, _, host_id, started, caps = pc
    _start(lib, host_id)
    bridge = started[-1]
    line = " ".join(bridge.argv)
    assert "--secrets-stdin" in bridge.argv and "aa" * 16 not in line and "secret" not in line.replace("--secrets-stdin", "")
    first = json.loads(bridge.stdin.getvalue().splitlines()[0])
    assert first == {"rikey": "aa" * 16, "rikeyid": 77, "rtsp_url": "rtsp://192.168.86.20:48010/secret"}
    # a bridge from before it could: the way it understands
    caps["secrets_stdin"] = False
    _start(lib, host_id)
    argv = started[-1].argv
    assert "--secrets-stdin" not in argv and argv[argv.index("--rikey") + 1] == "aa" * 16
    assert argv[argv.index("--rikeyid") + 1] == "77" and "--rtsp-url" in argv
    assert started[-1].stdin.getvalue() == "" and started[-1].kw["encoding"] == "utf-8"
    # one that hangs when its server is killed ends with the next (#2980)
    assert started[-1].kw["env"][child_processes.SERVER] == str(os.getpid())


def test_a_stream_that_ended_by_itself_isnt_listed_and_says_why(pc, monkeypatch):
    lib, client, host_id, started, _ = pc
    sid = _start(lib, host_id)["session_id"]
    assert [s["session_id"] for s in lib.remote_hosts.list_sessions()] == [sid]
    lib.remote_hosts.get_session(sid).quit_reason = "The PC went to sleep."
    started[-1].rc = 0
    assert lib.remote_hosts.list_sessions() == []
    assert client.get("/api/games/remote/sessions").get_json()["sessions"] == []
    assert lib.remote_hosts.playing(host_id) is None
    # whoever was playing is still told, for a while
    said = client.get(f"/api/games/remote/sessions/{sid}").get_json()["session"]
    assert said["native_bridge"] is False and said["unavailable_reason"] == "The PC went to sleep."
    cfg = lib.remote_hosts.webrtc_config(sid)
    assert cfg["native_host"] is False and cfg["unavailable_reason"] == "The PC went to sleep."
    monkeypatch.setattr(RH.RemoteHostManager, "GONE_S", -1.0)
    lib.remote_hosts.list_sessions()
    assert lib.remote_hosts.get_session(sid) is None


def test_a_stream_the_pc_ended_makes_room(pc, monkeypatch):
    """its bridge kept running with nothing to pass on, and the PC was "playing"
    for the next person"""
    lib, _, host_id, _, _ = pc
    sid = _start(lib, host_id)["session_id"]
    sess = lib.remote_hosts.get_session(sid)
    monkeypatch.setattr(RH.RemoteHostManager, "ABANDONED_EVERY_S", 0.01)
    monkeypatch.setattr(sess, "send_rpc", lambda cmd, **k: {
        "ok": True, "webrtc_connected": True, "upstream_connected": False, "quit_reason": "The app was closed."})
    lib.remote_hosts._end_when_abandoned(sid)
    assert lib.remote_hosts.playing(host_id) is None
    assert lib.remote_hosts.get_session(sid).public()["unavailable_reason"] == "The app was closed."


def test_two_starts_at_once_leave_one_stream(pc, monkeypatch):
    lib, _, host_id, started, _ = pc
    real = ML.launch_app

    def slow(*a, **k):
        time.sleep(0.15)
        return real(*a, **k)

    monkeypatch.setattr(ML, "launch_app", slow)
    both = [threading.Thread(target=_start, args=(lib, host_id)) for _ in range(2)]
    for t in both:
        t.start()
    for t in both:
        t.join(20)
    assert len(started) == 2
    assert [b.poll() is None for b in started] == [False, True]
    assert len(lib.remote_hosts.list_sessions()) == 1


@pytest.mark.parametrize(("setting", "screen", "got"), [
    (60, 144, 60), (120, None, 60), (120, 60, 60), (120, 59, 60), (120, 90, 90), (120, 100, 90),
    (120, 120, 120), (120, 144, 120), (90, 144, 90), (120, 30, 30),
])
def test_a_pc_is_asked_for_what_the_screen_shows(pc, setting, screen, got):
    lib, _, host_id, started, _ = pc
    lib.settings.update({"remote_play_fps": str(setting)})
    assert lib.settings.play_settings()["remote_play_fps"] == setting
    out = _start(lib, host_id, **({"fps": screen} if screen else {}))
    argv = started[-1].argv
    assert out["fps"] == got and argv[argv.index("--fps") + 1] == str(got)


def test_more_frames_get_more_bits():
    lan = {"client_is_lan": True, "prefer_hevc": True}
    assert resolve_remote_play_bitrate_kbps("high", **lan) == 30000
    assert resolve_remote_play_bitrate_kbps("high", fps=120, **lan) == 45000
    # but never past what a link from outside may use
    assert resolve_remote_play_bitrate_kbps("max", client_is_lan=False, prefer_hevc=True,
                                            remote_cap_kbps=8000, fps=120) == 8000


def test_the_player_hears_about_the_half_they_cant_measure(pc):
    lib, _, host_id, _, _ = pc
    sess = lib.remote_hosts.get_session(_start(lib, host_id)["session_id"])
    sess._note_stream({"video_codec": "hevc", "upstream_rtt_ms": 1.04, "host_latency_ms": 0,
                       "upstream_frames_lost": 3, "video_bytes": 1_000_000}, 10.0)
    sess._note_stream({"video_codec": "hevc", "upstream_rtt_ms": 1.04, "host_latency_ms": 6.25,
                       "upstream_frames_lost": 3, "video_bytes": 4_750_000}, 12.0)
    assert sess.public()["stream"] == {"video_codec": "hevc", "upstream_rtt_ms": 1.0, "host_latency_ms": 6.2,
                                       "upstream_frames_lost": 3, "sent_kbps": 15000}


def test_a_new_bridge_in_the_same_place_is_asked_again(tmp_path, monkeypatch):
    exe = tmp_path / "bridge.exe"
    exe.write_bytes(b"one")
    says = {"caps": {"webrtc": True}}
    monkeypatch.setattr(BI, "_caps_cache", None)

    class Done:
        returncode = 0

        @property
        def stdout(self):
            return json.dumps(says)

    monkeypatch.setattr(BI.subprocess, "run", lambda *a, **k: Done())
    assert BI.probe_caps(exe)["secrets_stdin"] is False
    says["caps"] = {"webrtc": True, "secrets_stdin": True, "pads": 4}
    assert BI.probe_caps(exe)["secrets_stdin"] is False  # the same file: remembered
    exe.write_bytes(b"another")
    assert BI.probe_caps(exe) == {"webrtc": True, "moonlight": False, "chiaki": False, "hevc": False,
                                  "secrets_stdin": True, "pads": 4, "hdr": False, "surround": False, "rest": False,
                                  "eases": False, "pad_kinds": False}
