"""a PC sends what it was asked for, come what may. over a network that's too
small for it the picture stood still for as long as it lasted. the bridge says
so, and the PC is asked for a smaller stream while the player stays connected."""

from __future__ import annotations

import json
import queue
import threading
import time

import pytest

import core.games.remote_hosts as RH
from core.games import moonlight_protocol as ML
from core.games import settings as GS
from tests.games.test_remote_play_picture_and_sound import ALL, TV, _flag, _paired_pc, _play

EASES = {**ALL, "eases": True}


class _Bridge:
    """a bridge that answers, and can say something by itself"""

    all: list[_Bridge] = []

    def __init__(self, argv):
        self.argv, self.told, self._rc = list(argv), [], None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self.answers = {}
        self.stdin = self.stdout = self
        self.stderr = iter(())
        self.say({"ready": True, "kind": "moonlight", "video_codec": "hevc"})
        _Bridge.all.append(self)

    def say(self, line):
        self._lines.put(json.dumps(line) + "\n")

    def write(self, text):
        said = json.loads(text)
        self.told.append(said)
        answer = self.answers.get(said["cmd"], {"ok": True})
        self.say(answer(said) if callable(answer) else answer)

    def flush(self):
        pass

    def __iter__(self):
        return iter(self._lines.get, None)

    def poll(self):
        return self._rc

    def terminate(self):
        if self._rc is None:
            self._rc = 0
            self._lines.put(None)
    kill = terminate

    def wait(self, timeout=None):
        return self._rc

    def heard(self, *cmds):
        return [m for m in self.told if m["cmd"] in cmds]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    _Bridge.all = []
    client, lib, host, asked = _paired_pc(tmp_path, monkeypatch, caps=EASES)
    monkeypatch.setattr(RH.subprocess, "Popen", lambda argv, **kw: _Bridge(argv))
    monkeypatch.setattr(RH.RemoteHostManager, "AGAIN_WITHIN_S", 0.6)
    return client, lib, host, asked


def _until(true, for_s=5.0):
    end = time.monotonic() + for_s
    while not true():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.01)


def _too_much(got, sent):
    _Bridge.all[-1].say({"event": "too_much", "got_kbps": got, "sent_kbps": sent})


def _now(client, s):
    return client.get(f"/api/games/remote/sessions/{s['session_id']}").get_json()["session"]


# ── what to come back as ─────────────────────────────────────────────────

@pytest.mark.parametrize("lines, kbps, got, sent, then", [
    (1080, 10_000, 0, 0, (1080, 8_500)),                # delay only, keep 1080p
    (2160, 42_000, 0, 0, (2160, 35_700)),              # delay only, keep 4K
    (1080, 8_500, 0, 0, (720, 7_225)),                 # persistent pressure can still reduce height
    (2160, 72_000, 60_000, 72_000, (2160, 48_000)),      # room for most of it: still 4K
    (2160, 72_000, 37_000, 72_000, (1440, 29_600)),
    (2160, 72_000, 15_000, 58_000, (1080, 12_000)),
    (2160, 72_000, 6_000, 72_000, (720, 4_800)),
    (2160, 72_000, 0, 72_000, (2160, 43_200)),           # nobody knows how much fits
    (2160, 72_000, 71_000, 72_000, (2160, 43_200)),      # it all fits, and something disturbs it
    (1080, 30_000, 29_000, 30_000, (1080, 18_000)),
    (1080, 12_000, 11_900, 12_000, (720, 7_200)),
    (720, 4_800, 1_000, 4_800, (720, 4_000)),            # never a stream of nothing
    (720, 4_000, 1_000, 4_000, None),                    # as small as it gets
    (480, 4_100, 1_000, 4_100, None),                    # and not twice for next to nothing
])
def test_it_comes_back_as_large_as_what_got_through(lines, kbps, got, sent, then):
    assert GS.easier_remote_play(lines, kbps, got_kbps=got, sent_kbps=sent) == then


@pytest.mark.parametrize("kbps, lines, fps, gets", [
    (72_000, 2160, 60, 2160), (36_000, 2160, 60, 2160), (30_000, 2160, 60, 1440), (16_000, 2160, 60, 1440),
    (15_000, 2160, 60, 1080), (7_000, 2160, 60, 720), (10_000, 1080, 60, 1080), (5_000, 900, 60, 900),
    (48_000, 2160, 120, 1440),                           # twice the pictures want more
    (30_000, 1600, 60, 1600), (10_000, 1600, 60, 1080),
])
def test_a_smaller_picture_where_a_large_one_would_only_smear(kbps, lines, fps, gets):
    assert GS.remote_play_lines_for(kbps, lines, fps) == gets


# ── the way there ────────────────────────────────────────────────────────

def test_the_pc_is_asked_for_less_and_the_player_stays(pc):
    client, lib, host, asked = pc
    s = _play(client, host, TV)
    bridge = _Bridge.all[-1]
    assert "--events" in bridge.argv and (s["height"], s["bitrate_kbps"]) == (2160, 72_000)
    _too_much(15_000, 58_000)
    _until(lambda: _now(client, s)["height"] == 1080)
    assert [m["cmd"] for m in bridge.heard("pause", "again", "stop")] == ["pause", "again"]
    # the same app goes on, and what the PC was asked is what the bridge was told
    launch, again = asked["launch"][-1], bridge.heard("again")[0]
    assert launch["resume"] is True and launch["hdr"] is True and launch["audio_channels"] == 6
    for told in (launch, again):
        assert (told["width"], told["height"], told["bitrate_kbps"]) == (1920, 1080, 12_000)
    assert (again["rikey"], again["rikeyid"], again["rtsp_url"]) == ("00" * 16, 1, "rtsp://x")
    now = _now(client, s)
    assert (now["width"], now["bitrate_kbps"], now["native_bridge"]) == (1920, 12_000, True)
    assert len(_Bridge.all) == 1


def test_what_it_says_by_itself_is_nobodys_answer(pc):
    client, lib, host, _ = pc
    s = _play(client, host, TV)
    sess, bridge = lib.remote_hosts.get_session(s["session_id"]), _Bridge.all[-1]
    sess.on_event = None
    bridge.answers["webrtc_ice"] = {"ok": True, "which": "ice"}
    bridge.say({"event": "too_much", "got_kbps": 1, "sent_kbps": 2})
    bridge.say({"event": "something new"})
    assert sess.send_rpc("webrtc_ice")["which"] == "ice"


def test_an_older_bridge_isnt_asked_to(tmp_path, monkeypatch):
    client, lib, host, asked = _paired_pc(tmp_path, monkeypatch, caps=ALL)
    s = _play(client, host, TV)
    assert "--events" not in asked["argv"][-1]
    before = len(asked["launch"])
    lib.remote_hosts._ease(s["session_id"], 10_000, 72_000)
    assert len(asked["launch"]) == before


def test_as_small_as_it_gets_stays_as_it_is(pc):
    client, lib, host, _ = pc
    s = _play(client, host, {**TV, "height": 720, "bitrate_kbps": 4_000})
    lib.remote_hosts._ease(s["session_id"], 1_000, 4_000)
    assert not _Bridge.all[-1].heard("pause", "again")


def test_a_pc_that_says_no_at_first_is_asked_again(pc, monkeypatch):
    client, lib, host, asked = pc
    s = _play(client, host, TV)
    real, tries = ML.launch_app, []

    def launch(*a, **kw):
        tries.append(1)
        if len(tries) == 1:
            raise ML.MoonlightError("The host's concurrent stream limit has been reached.")
        return real(*a, **kw)
    monkeypatch.setattr(ML, "launch_app", launch)
    lib.remote_hosts._ease(s["session_id"], 37_000, 72_000)
    assert len(tries) == 2 and _now(client, s)["height"] == 1440


@pytest.mark.parametrize("who", ["the PC", "the bridge"])
def test_one_that_never_comes_back_ends_and_says_why(pc, monkeypatch, who):
    client, lib, host, _ = pc
    s = _play(client, host, TV)
    if who == "the PC":
        def no(*a, **kw):
            raise ML.MoonlightError("no")
        monkeypatch.setattr(ML, "launch_app", no)
    else:
        _Bridge.all[-1].answers["again"] = {"ok": False, "error": "RTSP handshake failed"}
    lib.remote_hosts._ease(s["session_id"], 37_000, 72_000)
    now = _now(client, s)
    assert now["native_bridge"] is False
    assert "too slow" in now["unavailable_reason"] and "GAMING-PC" in now["unavailable_reason"]


def test_ending_it_doesnt_wait_for_a_pc_that_doesnt_answer(pc):
    client, lib, host, _ = pc
    s = _play(client, host, TV)
    sess, bridge = lib.remote_hosts.get_session(s["session_id"]), _Bridge.all[-1]
    stuck, go = threading.Event(), threading.Event()

    def never(_said):
        stuck.set()
        go.wait(20)
        return {"ok": True}
    bridge.answers["again"] = never
    _too_much(15_000, 58_000)
    assert stuck.wait(5)
    began = time.monotonic()
    client.post(f"/api/games/remote/sessions/{s['session_id']}/end", json={})
    took = time.monotonic() - began
    go.set()
    assert took < 6 and sess.running is False


# ── and the next time ────────────────────────────────────────────────────

def _end(client, s):
    assert client.post(f"/api/games/remote/sessions/{s['session_id']}/end", json={}).status_code == 200


def test_the_next_start_begins_with_what_fit(pc):
    client, lib, host, asked = pc
    s = _play(client, host, TV)
    lib.remote_hosts._ease(s["session_id"], 15_000, 58_000)
    _end(client, s)
    s = _play(client, host, TV)
    assert (s["width"], s["height"], s["bitrate_kbps"], s["eased"]) == (1920, 1080, 12_000, True)
    assert (asked["launch"][-1]["height"], _flag(_Bridge.all[-1].argv, "--height")) == (1080, "1080")
    _end(client, s)
    # another screen's network is its own
    other = lib.remote_hosts.start_session(host["id"], host_profile_id=1, app_id="1", screen_height=2160, prefer_hevc=True,
                                           viewer="device:9")
    assert (other["height"], other["eased"]) == (2160, False)


@pytest.mark.parametrize("asks", [{"height": 2160}, {"fresh": True}])
def test_the_full_picture_can_be_asked_for_again(pc, asks):
    client, lib, host, _ = pc
    s = _play(client, host, TV)
    lib.remote_hosts._ease(s["session_id"], 15_000, 58_000)
    assert _now(client, s)["eased"] is True
    _end(client, s)
    for body in ({**TV, **asks}, TV):                        # and the next one is no smaller either
        s = _play(client, host, body)
        assert (s["height"], s["bitrate_kbps"], s["eased"]) == (2160, 72_000, False)
        _end(client, s)


def test_a_stream_that_asks_for_less_anyway_isnt_called_smaller(pc):
    client, lib, host, _ = pc
    s = _play(client, host, TV)
    lib.remote_hosts._ease(s["session_id"], 60_000, 72_000)
    _end(client, s)
    s = _play(client, host, {**TV, "screen_height": 1080})
    assert (s["height"], s["bitrate_kbps"], s["eased"]) == (1080, 30_000, False)


def test_a_bad_moment_isnt_held_against_the_network_for_long(pc):
    client, lib, host, _ = pc
    s = _play(client, host, TV)
    lib.remote_hosts._ease(s["session_id"], 15_000, 58_000)
    _end(client, s)
    for at, (kbps, since) in lib.remote_hosts._carries.items():
        lib.remote_hosts._carries[at] = (kbps, since - lib.remote_hosts.CARRIES_FOR_S)
    assert _play(client, host, TV)["height"] == 2160


def test_console_pressure_is_learned_without_interrupting_play(pc):
    client, lib, host, asked = pc
    playing = _play(client, host, TV)
    manager = lib.remote_hosts
    sess = manager.get_session(playing["session_id"])
    sess.kind, sess._resume = "chiaki", None
    manager._ease(sess.session_id, 15_000, 58_000)
    assert sess.running and sess.bitrate_kbps == 72_000
    assert len(asked["launch"]) == 1
    assert manager._carried(sess.host_id, sess.viewer, True) == 12_000
    assert manager._carried(sess.host_id, sess.viewer, False) is None
    manager._said(sess.session_id, {"event": "stable"})
    assert manager._carried(sess.host_id, sess.viewer, True) == 15_000
    assert sess.running and not sess.eased


def test_stable_pc_only_probes_on_next_launch(pc):
    client, lib, host, asked = pc
    playing = _play(client, host, TV)
    manager = lib.remote_hosts
    manager._ease(playing["session_id"], 15_000, 58_000)
    manager._said(playing["session_id"], {"event": "stable"})
    manager._said(playing["session_id"], {"event": "stable"})
    assert _now(client, playing)["bitrate_kbps"] == 12_000
    _end(client, playing)
    assert _play(client, host, TV)["bitrate_kbps"] == 15_000


@pytest.mark.parametrize(("lan", "device", "expected"), [(True, 18_000, 18_000), (False, None, 10_000)])
def test_custom_rate_respects_limits(pc, monkeypatch, lan, device, expected):
    _, lib, host, _ = pc
    monkeypatch.setattr("core.player.hwaccel.remote_cap_kbps", lambda: None)
    sess = lib.remote_hosts.start_session(host["id"], host_profile_id=1, app_id="1", client_is_lan=lan,
                                          bitrate_kbps=72_000, max_kbps=device)
    assert sess["bitrate_kbps"] == expected
