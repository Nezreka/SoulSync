"""what a PC or a PlayStation is asked for: a picture as large as the screen it's
played on, HDR where the screen shows it, surround where there are speakers for
it. and a start that asks again quietly while a console lets go of our own last
stream, wakes a PC at its real address, and puts a PlayStation to rest."""

from __future__ import annotations

import io
import json
import threading
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

import core.games.remote_hosts as RH
from core.games import bridge_install as BI
from core.games import moonlight_protocol as ML
from core.games import settings as GS
from tests.games.test_games_session_control import _app
from tests.games.test_remote_playstation_start import _paired_ps5

ALL = {"webrtc": True, "chiaki": True, "moonlight": True, "hevc": True, "secrets_stdin": False,
       "pads": 4, "hdr": True, "surround": True, "rest": True, "eases": False, "pad_kinds": True}
SURROUND = {"channels": 6, "streams": 4, "coupled": 2, "mapping": [0, 1, 4, 5, 2, 3]}
MAIN10 = 0x301  # H.264, HEVC and HEVC in 10 bits


def _paired_pc(tmp_path, monkeypatch, *, caps=ALL, codecs=MAIN10, ready=None):
    """a paired PC, and what it was launched with and its bridge started with"""
    client, lib, _, who = _app(tmp_path, monkeypatch)
    who["profile"], who["admin"] = 1, True
    pc = lib.remote_hosts.add_host(kind="moonlight", host="192.168.86.21", name="GAMING-PC")
    monkeypatch.setattr(ML, "pair_sunshine_host", lambda host, pin, **kw: {
        "identity": {"uniqueid": "0" * 16, "cert_pem": "c", "key_pem": "k"},
        "server_cert_pem": "s", "server_cert_sha256": "f", "server_info": {"name": "GAMING-PC", "mac_address": "00:00:00:00:00:00"}})
    monkeypatch.setattr(ML, "paired_mac", lambda *a, **k: "")
    lib.remote_hosts.pair_host(pc["id"], pin="1234")
    exe = tmp_path / "soulsync-remote-bridge.exe"
    exe.write_bytes(b"stub")
    monkeypatch.setattr(BI, "resolve_bridge_binary", lambda: exe)
    monkeypatch.setattr(BI, "probe_caps", lambda e=None: dict(caps))
    asked: dict[str, list] = {"argv": [], "launch": []}

    class _Proc:
        def __init__(self, argv):
            asked["argv"].append(list(argv))
            self.stdin, self.stderr = io.StringIO(), io.StringIO()
            self.stdout = io.StringIO(json.dumps({"ready": True, "kind": "moonlight", **(ready or {})}) + "\n")
            self._rc = None

        def poll(self):
            return self._rc

        def terminate(self):
            self._rc = 0

        def wait(self, timeout=None):
            self._rc = 0

        def kill(self):
            self._rc = -9
    monkeypatch.setattr(RH.subprocess, "Popen", lambda argv, **kw: _Proc(argv))
    monkeypatch.setattr(RH.RemoteHostManager, "_watch", lambda self, sid: None)
    monkeypatch.setattr(ML, "probe_sunshine_host", lambda host, **kw: {"server_codec_mode_support": codecs})
    monkeypatch.setattr(ML, "launch_app", lambda host, identity, app_id, **kw: (
        asked["launch"].append(kw), {"rikey": "00" * 16, "rikeyid": 1, "session_url": "rtsp://x"})[1])
    return client, lib, pc, asked


def _flag(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def _hosts(**settings):
    """the manager alone, for its rules: no database, no server"""
    return RH.RemoteHostManager(None, SimpleNamespace(**{"remote_play_resolution": 0, "stream_resolution": 1080, **settings}))


# ── the picture's size ───────────────────────────────────────────────────

@pytest.mark.parametrize("kind, screen, hevc, lan, lines", [
    ("moonlight", 2160, True, True, 2160),
    ("moonlight", 2160, False, True, 1440),     # 4K in H.264 is more than most get through
    ("moonlight", 2160, True, False, 1080),     # over the internet it would only be blurrier
    ("moonlight", 1440, True, True, 1440),
    ("moonlight", 1600, True, True, 1440),      # a screen in between: the size below it
    ("moonlight", 800, True, True, 720),
    ("moonlight", 480, True, True, 720),
    ("moonlight", None, True, True, 1080),      # an app from before they said: the stream's setting
    ("chiaki", 2160, True, True, 1080),         # a console sends no more
    ("chiaki", 720, True, True, 720),
])
def test_the_picture_is_as_large_as_the_screen(kind, screen, hevc, lan, lines):
    assert _hosts()._lines(kind, None, screen, hevc=hevc, client_is_lan=lan) == lines


def test_a_size_that_was_chosen_is_kept_but_never_more_than_the_screen_shows():
    ask = _hosts(remote_play_resolution=1440)._lines
    assert ask("moonlight", None, 2160, hevc=True, client_is_lan=True) == 1440
    assert ask("moonlight", None, 1080, hevc=True, client_is_lan=True) == 1080
    assert ask("moonlight", None, None, hevc=True, client_is_lan=True) == 1440
    assert ask("moonlight", 720, 2160, hevc=True, client_is_lan=True) == 720     # this one time
    assert ask("chiaki", None, 2160, hevc=True, client_is_lan=True) == 1080


@pytest.mark.parametrize("more, kbps", [
    ({"height": 2160}, 72_000), ({"height": 1440}, 45_000), ({"height": 1080}, 30_000), ({}, 30_000), ({"height": 720}, 30_000),
    ({"height": 2160, "quality": "standard"}, 36_000), ({"height": 2160, "quality": "max"}, 120_000),
    ({"height": 2160, "quality": "max", "fps": 120}, GS.MOST_REMOTE_PLAY_KBPS),
    ({"height": 2160, "device_max_kbps": 40_000}, 40_000),
    ({"height": 2160, "device_max_kbps": 100}, 5_000),       # rubbish isn't a stream of nothing
    ({"height": 2160, "client_is_lan": False}, 10_000),
])
def test_a_larger_picture_gets_more_and_never_more_than_the_device_takes(more, kbps):
    asked = {"quality": "high", "client_is_lan": True, "prefer_hevc": True, **more}
    assert GS.resolve_remote_play_bitrate_kbps(asked.pop("quality"), **asked) == kbps


# ── the settings ─────────────────────────────────────────────────────────

def test_the_settings_are_kept_and_nonsense_isnt(tmp_path, monkeypatch):
    _, lib, _, _ = _app(tmp_path, monkeypatch)
    s = lib.settings
    assert (s.remote_play_resolution, s.remote_play_hdr, s.remote_play_surround) == (0, True, True)
    s.update({"remote_play_resolution": "2160", "remote_play_hdr": False, "remote_play_surround": False})
    assert (s.remote_play_resolution, s.remote_play_hdr, s.remote_play_surround) == (2160, False, False)
    shown = s.play_settings()
    assert (shown["remote_play_resolution"], shown["remote_play_hdr"], shown["remote_play_surround"]) == (2160, False, False)
    s.update({"remote_play_resolution": "900"})
    assert s.remote_play_resolution == 0


# ── HDR and surround, asked for only where they can be had ───────────────

TV = {"wake": True, "app_id": "1", "app_title": "Desktop", "screen_height": 2160, "prefer_hevc": True, "hdr": True, "audio_channels": 6}


def _play(client, host, body):
    r = client.post(f"/api/games/remote/hosts/{host['id']}/sessions", json=body)
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()["session"]


def test_a_4k_hdr_tv_with_speakers_gets_all_of_it(tmp_path, monkeypatch):
    client, lib, pc, asked = _paired_pc(tmp_path, monkeypatch, ready={"video_codec": "hevc", "hdr": True, "sound": SURROUND})
    s = _play(client, pc, TV)
    launch, argv = asked["launch"][-1], asked["argv"][-1]
    assert (launch["width"], launch["height"], launch["hdr"], launch["audio_channels"]) == (3840, 2160, True, 6)
    assert "--hdr" in argv and "--prefer-hevc" in argv and _flag(argv, "--audio-channels") == "6"
    # what its player has to ask for in the same words, here or with its addresses
    assert (s["video_codec"], s["hdr"], s["sound"]) == ("hevc", True, SURROUND)
    config = client.get(f"/api/games/remote/sessions/{s['session_id']}/webrtc/ice-config").get_json()
    assert config["sound"] == SURROUND
    assert s["can_rest"] is False                           # a PlayStation's button


@pytest.mark.parametrize("why", ["switched off", "an older bridge", "a graphics card without it", "a player without HEVC"])
def test_no_hdr_where_something_cant(tmp_path, monkeypatch, why):
    caps = {**ALL, "hdr": False, "surround": False} if why == "an older bridge" else ALL
    client, lib, pc, asked = _paired_pc(tmp_path, monkeypatch, caps=caps, codecs=0x101 if "card" in why else MAIN10)
    if why == "switched off":
        lib.settings.update({"remote_play_hdr": False, "remote_play_surround": False})
    _play(client, pc, {**TV, "prefer_hevc": "HEVC" not in why})
    # never half: a PC asked for HDR puts its screen in it
    assert asked["launch"][-1]["hdr"] is False and "--hdr" not in asked["argv"][-1]
    speakers = why not in ("switched off", "an older bridge")
    assert asked["launch"][-1]["audio_channels"] == (6 if speakers else 2)
    assert ("--audio-channels" in asked["argv"][-1]) is speakers


@pytest.mark.parametrize("has, gets", [(1, 2), (2, 2), (4, 2), (6, 6), (7, 6), (8, 8), (12, 8)])
def test_as_many_channels_as_there_are_speakers_for(tmp_path, monkeypatch, has, gets):
    client, lib, pc, asked = _paired_pc(tmp_path, monkeypatch)
    s = _play(client, pc, {**TV, "audio_channels": has})
    assert asked["launch"][-1]["audio_channels"] == gets
    assert s["sound"] is None  # this bridge said nothing of surround: two channels


@pytest.mark.parametrize("held, can, told", [
    ({}, True, None),                    # an Xbox one, as every PC game knows
    ({"pad_kind": 1}, True, "1"),
    ({"pad_kind": 3}, True, "3"),        # and it says how it's turned
    ({"pad_kind": 2}, True, None),       # nothing the bridge knows
    ({"pad_kind": 10**30}, True, None),  # it would stop at a number this long
    ({"pad_kind": 1}, False, None),      # an older bridge would stop at a word it doesn't know
])
def test_a_pc_hears_what_the_player_holds_before_its_first_game(tmp_path, monkeypatch, held, can, told):
    client, lib, pc, asked = _paired_pc(tmp_path, monkeypatch, caps={**ALL, "pad_kinds": can})
    s = _play(client, pc, {**TV, **held})
    assert _flag(asked["argv"][-1], "--pad-kind") == told
    assert s["pad_kinds"] is can  # whether the player offers the choice at all


def test_a_console_is_told_nothing_of_the_kind(tmp_path, monkeypatch):
    client, lib, ps5, argvs = _paired_ps5(tmp_path, monkeypatch)
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: dict(ALL))
    s = _play(client, ps5, {"wake": False, "pad_kind": 1})
    assert s["pad_kinds"] is False and "--pad-kind" not in argvs[-1]


def test_a_ps5_sends_hdr_and_a_ps4_never(tmp_path, monkeypatch):
    client, lib, ps5, argvs = _paired_ps5(tmp_path, monkeypatch)
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: dict(ALL))
    _play(client, ps5, {"wake": False, "prefer_hevc": True, "hdr": True, "audio_channels": 6, "screen_height": 2160})
    assert "--hdr" in argvs[-1] and "--audio-channels" not in argvs[-1] and _flag(argvs[-1], "--height") == "1080"
    with lib.remote_hosts.db.connect() as conn:
        conn.execute("UPDATE game_remote_hosts SET metadata_json = ?", (json.dumps({"host_type": "PS4"}),))
        conn.commit()
    _play(client, ps5, {"wake": False, "prefer_hevc": True, "hdr": True})
    assert "--hdr" not in argvs[-1] and "--prefer-hevc" not in argvs[-1]


def _launched(monkeypatch, **more):
    """the words a PC is asked with"""
    asked = {}

    def get(url, params=None, **kw):
        asked.update(params or {})
        return ET.fromstring('<root status_code="200"><gamesession>1</gamesession><sessionUrl0>rtsp://x</sessionUrl0></root>')
    monkeypatch.setattr(ML, "_http_get", get)
    ident = ML.generate_client_identity()
    ML.launch_app("192.168.86.21", ident, "1", pinned_cert_sha256="ab" * 32, **more)
    return asked


def test_the_pc_is_asked_in_moonlights_own_words(monkeypatch):
    plain = _launched(monkeypatch)
    assert plain["surroundAudioInfo"] == "196610" and "hdrMode" not in plain
    full = _launched(monkeypatch, hdr=True, audio_channels=6)
    assert full["surroundAudioInfo"] == "4128774" and full["hdrMode"] == "1"
    assert full["clientHdrCapMetaDataId"] == "NV_STATIC_METADATA_TYPE_1"
    assert _launched(monkeypatch, audio_channels=8)["surroundAudioInfo"] == "104792072"


# ── waking a PC ──────────────────────────────────────────────────────────

def test_a_pcs_address_of_zeros_is_none(tmp_path, monkeypatch):
    """every PC was stored with the zeros its open door says, and "waking" it
    sent a packet to nobody"""
    assert ML.real_mac("AA:BB:CC:00:11:22") and not ML.real_mac("00:00:00:00:00:00")
    assert not ML.real_mac("") and not ML.real_mac(None) and not ML.real_mac("nonsense")
    client, lib, pc, _ = _paired_pc(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(ML, "send_wol", lambda mac, **kw: sent.append(mac))
    with pytest.raises(ML.MoonlightError, match="Play on it once"):
        lib.remote_hosts.wake_host(pc["id"])
    assert not sent


def test_a_pc_that_cant_be_woken_is_not_waited_for(tmp_path, monkeypatch):
    client, lib, pc, asked = _paired_pc(tmp_path, monkeypatch)

    def gone(host, **kw):
        raise ML.MoonlightError("no answer")
    monkeypatch.setattr(ML, "probe_sunshine_host", gone)
    monkeypatch.setattr(RH.time, "sleep", lambda s: pytest.fail("waited for a PC nobody woke"))
    client.post(f"/api/games/remote/hosts/{pc['id']}/sessions", json=TV)


def test_a_pc_paired_long_ago_says_its_address_the_next_time_its_played(tmp_path, monkeypatch):
    client, lib, pc, _ = _paired_pc(tmp_path, monkeypatch)
    monkeypatch.setattr(ML, "paired_mac", lambda *a, **k: "AA:BB:CC:00:11:22")
    aside, thread = [], threading.Thread

    def noted(*a, **k):
        t = thread(*a, **k)
        if k.get("name") == "remote-play-mac":
            aside.append(t)
        return t
    monkeypatch.setattr(RH.threading, "Thread", noted)
    _play(client, pc, TV)
    assert len(aside) == 1
    aside[0].join(10)
    assert lib.remote_hosts._get_host_row(pc["id"])["mac_address"] == "AA:BB:CC:00:11:22"
    _play(client, pc, TV)
    assert len(aside) == 1  # known: not asked again


# ── a console that still holds on to our last stream ─────────────────────

def _in_use(sid="s"):
    return {"session_id": sid, "quit_reason_code": RH.RemoteHostManager.IN_USE_CODE}


@pytest.fixture
def busy(monkeypatch):
    """a console that says "in use" as long as `for_s` lasts, on a clock of the test's own"""
    rh, now = _hosts(), {"t": 1000.0, "for_s": 0.0, "starts": 0, "dropped": 0}
    monkeypatch.setattr(RH.time, "monotonic", lambda: now["t"])
    monkeypatch.setattr(RH.time, "sleep", lambda s: now.update(t=now["t"] + s))
    monkeypatch.setattr(rh, "_take_over", lambda *a: False)
    monkeypatch.setattr(rh, "_drop", lambda sid: now.update(dropped=now["dropped"] + 1))

    def start(host_id, **kw):
        now["starts"] += 1
        return _in_use() if now["t"] < 1000.0 + now["for_s"] else {"session_id": "s", "quit_reason_code": ""}
    monkeypatch.setattr(rh, "_start_session", start)
    return rh, now


def test_our_own_last_stream_is_waited_out_quietly(busy):
    """stop and start again: "Remote Play on Console is already in use", for the
    six seconds a PS5 takes to notice"""
    rh, now = busy
    now["for_s"], rh._ended["ps5"] = 5.5, 1000.0
    out = rh.start_session("ps5", host_profile_id=1)
    assert out["quit_reason_code"] == "" and now["t"] < 1007.0
    assert now["dropped"] == now["starts"] - 1  # none of the tries is left behind


def test_somebody_elses_is_said_at_once(busy):
    rh, now = busy
    now["for_s"] = 600.0
    assert rh.start_session("ps5", host_profile_id=1)["quit_reason_code"] == rh.IN_USE_CODE
    assert now["starts"] == 1
    # one of ours from long ago is nobody's reason either
    rh._ended["ps5"] = 1000.0 - rh.RELEASE_S - 1
    assert rh.start_session("ps5", host_profile_id=1)["quit_reason_code"] == rh.IN_USE_CODE
    assert now["starts"] == 2


def test_and_after_a_while_its_said_after_all(busy):
    rh, now = busy
    now["for_s"], rh._ended["ps5"] = 600.0, 1000.0
    assert rh.start_session("ps5", host_profile_id=1)["quit_reason_code"] == rh.IN_USE_CODE
    assert rh.RELEASE_S <= now["t"] - 1000.0 < rh.RELEASE_S + 2


# ── what a start is waiting for, and the end ─────────────────────────────

def test_the_screen_can_say_what_its_waiting_for(tmp_path, monkeypatch):
    client, lib, pc, _ = _paired_pc(tmp_path, monkeypatch)
    url = f"/api/games/remote/hosts/{pc['id']}/starting"
    seen = []
    launch = ML.launch_app
    monkeypatch.setattr(ML, "launch_app", lambda *a, **k: (seen.append(client.get(url).get_json()["stage"]), launch(*a, **k))[1])
    assert client.get(url).get_json() == {"stage": "", "for_s": 0.0}
    _play(client, pc, TV)
    assert seen == ["opening"]                              # trying out its encoders, maybe
    assert client.get(url).get_json()["stage"] == ""       # and nothing once it runs


def test_a_playstation_goes_to_rest_with_the_stream(tmp_path, monkeypatch):
    client, lib, ps5, _ = _paired_ps5(tmp_path, monkeypatch)
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: dict(ALL))
    said = []
    # it says goodbye itself, a moment after it was told
    answers = iter([{"ok": True}, {"ok": True, "upstream_connected": True}, {"ok": True, "upstream_connected": False}])
    monkeypatch.setattr(RH.RemoteBridgeSession, "send_rpc",
                        lambda self, cmd, **kw: (said.append((cmd, self.proc.poll())), next(answers, {"ok": True}))[1])
    sid = _play(client, ps5, {"wake": False})["session_id"]
    assert client.post(f"/api/games/remote/sessions/{sid}/end", json={"rest": True}).status_code == 200
    # its bridge was there the whole time, and only then told to stop
    assert said == [("rest", None), ("stats", None), ("stats", None), ("stop", None)]
    said.clear()
    started = _play(client, ps5, {"wake": False})
    assert started["can_rest"] is True
    assert client.post(f"/api/games/remote/sessions/{started['session_id']}/end", json={}).status_code == 200
    assert not [c for c, _ in said if c == "rest"]          # only when asked to
    assert ps5["id"] in lib.remote_hosts._ended
    # a bridge from before this has no such button
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: {k: v for k, v in ALL.items() if k != "rest"})
    assert _play(client, ps5, {"wake": False})["can_rest"] is False


# ── the bridge's own first start ─────────────────────────────────────────

def test_a_bridge_on_a_busy_drive_isnt_one_that_cant(tmp_path, monkeypatch):
    """reading it and its libraries took a minute after an update: every console
    said "needs a bridge update" meanwhile, and a start "not in this build" """
    exe = tmp_path / "bridge.exe"
    exe.write_bytes(b"one")
    read, runs = threading.Event(), []

    def run(argv, **kw):
        runs.append(kw["timeout"])
        read.wait(10)
        return SimpleNamespace(returncode=0, stdout=json.dumps({"caps": ALL}))
    monkeypatch.setattr(BI, "_caps_cache", None)
    monkeypatch.setattr(BI, "_asking", None)
    monkeypatch.setattr(BI, "ASK_WAIT_S", 0.05)
    monkeypatch.setattr(BI.subprocess, "run", run)
    first = [BI.probe_caps(exe) for _ in range(3)]
    assert all(c["loading"] and not c["moonlight"] for c in first)
    assert len(runs) == 1 and runs[0] >= 60                 # asked once, and given its time
    read.set()
    monkeypatch.setattr(BI, "ASK_WAIT_S", 5.0)
    assert BI.probe_caps(exe) == {**ALL}                    # and then it's known


def test_a_start_waits_for_it_and_says_so(tmp_path, monkeypatch):
    client, lib, pc, asked = _paired_pc(tmp_path, monkeypatch)
    url = f"/api/games/remote/hosts/{pc['id']}/starting"
    seen = []

    def probe(exe=None):
        seen.append(client.get(url).get_json()["stage"])
        return {**BI.NOTHING, "loading": True} if len(seen) < 3 else dict(ALL)
    monkeypatch.setattr(BI, "probe_caps", probe)
    _play(client, pc, TV)
    assert seen[:3] == ["", "loading", "loading"] and asked["launch"]
    # still not there after all that: said as it is, and nothing was launched
    asked["launch"].clear()
    monkeypatch.setattr(RH.RemoteHostManager, "BRIDGE_LOADS_S", 0.0)
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: {**BI.NOTHING, "loading": True})
    r = client.post(f"/api/games/remote/hosts/{pc['id']}/sessions", json=TV)
    assert r.status_code == 400 and "still loading" in r.get_json()["error"]
    assert not asked["launch"]


def test_nothing_is_locked_while_its_loading(tmp_path, monkeypatch):
    client, lib, pc, _ = _paired_pc(tmp_path, monkeypatch, caps={**BI.NOTHING, "loading": True})
    page = client.get("/api/games/remote/player").get_json()
    assert page["hosts"][0]["can_play"] is True and page["hevc"] is True
    monkeypatch.setattr(BI, "probe_caps", lambda exe=None: dict(BI.NOTHING))
    page = client.get("/api/games/remote/player").get_json()
    assert page["hosts"][0]["can_play"] is False and page["hevc"] is False
