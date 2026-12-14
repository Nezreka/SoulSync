"""live tv relay (#2697 #2699 #2700 #2701): auto copies only what browsers
play and converts the rest, learning what each channel sends; viewers are
let go on a channel flip or when they stop asking; the cpu gets its own
preset and limits, and its speed is reported."""

from __future__ import annotations

import os

import pytest

from core.player.live import playback_settings, relay

MPEG2_1080I = ("mpeg2video (Main) ([2][0][0][0] / 0x0002), yuv420p(tv, top first), 1920x1080 "
               "[SAR 1:1 DAR 16:9], 29.97 fps, 29.97 tbr, 90k tbn")
MPEG2_720P = "mpeg2video (Main), yuv420p(tv, progressive), 1280x720 [SAR 1:1 DAR 16:9], 59.94 fps"
H264_720P = "h264 (High) ([27][0][0][0] / 0x001B), yuv420p(tv, bt709, progressive), 1280x720, 59.94 fps"
H264_1080I = "h264 (High), yuv420p(tv, bt709, top coded first (swapped)), 1920x1080, 29.97 fps"
HEVC_10 = "hevc (Main 10), yuv420p10le(tv, bt2020nc), 3840x2160, 59.94 fps"


def _log(video, audio="ac3, 48000 Hz, 5.1(side), fltp, 384 kb/s"):
    lines = ["Input #0, mpegts, from 'http://x':", "  Duration: N/A, start: 1.0, bitrate: N/A"]
    if video:
        lines.append(f"  Stream #0:0[0x31]: Video: {video}")
    lines.append(f"  Stream #0:1[0x34](eng): Audio: {audio}")
    lines += ["Stream mapping:", "  Stream #0:0 -> #0:0 (copy)", "Output #0, hls, to 'stream.m3u8':",
              "  Stream #0:0: Video: h264", "frame=  100 fps= 60 q=-1.0 size=N/A time=00:00:03.00 speed=1.02x"]
    return "\n".join(lines) + "\n"


class _Proc:
    def __init__(self, code=None):
        self.code = code
        self.terminated = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = 0

    def wait(self, timeout=None):
        return 0


class _Spawner:
    """a fake ffmpeg: writes its report (the source's streams) and a playlist"""

    def __init__(self, video=H264_720P, playlist=True):
        self.video = video
        self.playlist = playlist
        self.plans = []
        self.procs = []

    def __call__(self, ch, work_dir):
        self.plans.append(ch["_plan"])
        with open(os.path.join(work_dir, "ffmpeg.log"), "w") as fh:
            fh.write(_log(self.video))
        if self.playlist:
            open(os.path.join(work_dir, "stream.m3u8"), "w").close()
        p = _Proc()
        self.procs.append(p)
        return p


M3U = {"id": "c1", "source_id": "m3u", "display_name": "FOX 2", "stream_url": "http://x/1", "source_kind": "m3u"}
OTA = dict(M3U, id="c2", source_id="hdhr", display_name="NBC 5", source_kind="hdhomerun")
AUTO = {"video": "auto", "encoder": "cpu"}


def _sup(tmp_path, spawner, conf=None, idle=relay.IDLE_STOP_SECONDS):
    return relay.LiveRelaySupervisor(cache_root=str(tmp_path), spawner=spawner, conf=conf or AUTO,
                                     idle_seconds=idle)


# ── reading what a channel sends ─────────────────────────────────────────

def test_ffmpegs_description_of_a_picture_is_read():
    f = relay.parse_video(MPEG2_1080I)
    assert f == {"codec": "mpeg2video", "height": 1080, "fps": 29.97, "ten_bit": False, "interlaced": True}
    assert relay.parse_video(H264_720P)["interlaced"] is False
    assert relay.parse_video(H264_1080I)["interlaced"] is True
    assert relay.parse_video(HEVC_10)["ten_bit"] is True
    assert relay.parse_video(None) is None


def test_only_8_bit_progressive_h264_plays_everywhere():
    assert relay.browser_plays(relay.parse_video(H264_720P))
    for desc in (MPEG2_1080I, MPEG2_720P, H264_1080I, HEVC_10):
        assert not relay.browser_plays(relay.parse_video(desc)), desc


# ── auto decides from what the channel sends (#2697 #2700) ───────────────

def _facts(desc):
    return {"video": relay.parse_video(desc), "no_video": desc is None}


@pytest.mark.parametrize("desc,transcode,deint", [
    (H264_720P, False, False),
    (MPEG2_720P, True, False),
    (MPEG2_1080I, True, True),
    (H264_1080I, True, True),
    (HEVC_10, True, False),
])
def test_auto_converts_what_browsers_cant_play(desc, transcode, deint):
    for ch in (M3U, OTA):   # the source kind no longer decides once the stream is known
        plan = relay.relay_plan(ch, AUTO, _facts(desc))
        assert plan["transcode"] is transcode and plan["deinterlace"] is deint, (ch["source_kind"], desc)
        assert plan["verify"] is False and plan["reason"]


def test_a_channel_not_seen_yet_is_copied_and_checked_an_antenna_converted():
    m3u = relay.relay_plan(M3U, AUTO)
    assert m3u["transcode"] is False and m3u["verify"] is True
    ota = relay.relay_plan(OTA, AUTO)
    assert ota["transcode"] is True and ota["deinterlace"] is True and ota["verify"] is False


def test_radio_is_copied_and_explicit_modes_stand():
    assert relay.relay_plan(M3U, AUTO, _facts(None))["transcode"] is False
    assert relay.relay_plan(M3U, {"video": "copy"}, _facts(MPEG2_1080I))["transcode"] is False
    assert relay.relay_plan(M3U, {"video": "transcode"}, _facts(H264_720P))["transcode"] is True
    forced = relay.relay_plan(M3U, AUTO, dict(_facts(H264_720P), force_convert=True))
    assert forced["transcode"] is True and "no picture" in forced["reason"]


def test_the_first_tune_of_an_mpeg2_m3u_channel_converts_before_the_playlist_goes_out(tmp_path):
    """#2697: fox 2 over m3u was copied (mpeg-2): firefox played sound, no picture"""
    spawn = _Spawner(video=MPEG2_1080I)
    sup = _sup(tmp_path, spawn)
    sup.join(M3U, "v1")
    state = sup.wait_ready("c1", timeout=2, poll=0.01)
    assert state["ready"] is True
    assert [p["transcode"] for p in spawn.plans] == [False, True]
    assert spawn.plans[1]["deinterlace"] is True
    assert spawn.procs[0].terminated
    diag = sup.diagnostics("c1")
    assert diag["transcode"] is True and "mpeg2video" in diag["reason"] and diag["viewers"] == 1
    sup.stop_all()
    # the next tune knows: converting from the start, one ffmpeg
    spawn2 = _Spawner(video=MPEG2_1080I)
    sup2 = _sup(tmp_path, spawn2)
    sup2.join(M3U, "v1")
    sup2.wait_ready("c1", timeout=2, poll=0.01)
    assert [p["transcode"] for p in spawn2.plans] == [True]
    sup2.stop_all()


def test_compatible_video_never_starts_an_encoder(tmp_path):
    spawn = _Spawner(video=H264_720P)
    sup = _sup(tmp_path, spawn)
    sup.join(M3U, "v1")
    assert sup.wait_ready("c1", timeout=2, poll=0.01)["ready"] is True
    assert [p["transcode"] for p in spawn.plans] == [False]
    assert "copied" in sup.diagnostics("c1")["reason"]
    sup.stop_all()


def test_the_playlist_route_finishes_a_check_the_tune_outwaited(tmp_path):
    """a slow source: no report yet when the tune's wait ran out"""
    spawn = _Spawner(video=MPEG2_720P, playlist=False)
    real = spawn.__call__

    def silent(ch, work_dir):
        p = real(ch, work_dir)
        os.remove(os.path.join(work_dir, "ffmpeg.log"))
        return p
    sup = _sup(tmp_path, silent)
    sup.join(M3U, "v1")
    assert sup.wait_ready("c1", timeout=0.05, poll=0.01)["ready"] is False
    work = os.path.join(str(tmp_path), "c1")
    with open(os.path.join(work, "ffmpeg.log"), "w") as fh:
        fh.write(_log(MPEG2_720P))
    assert sup.check_verify("c1") is True                  # switched to converting
    assert spawn.plans[-1]["transcode"] is True
    assert sup.check_verify("c1") is False                 # settled
    sup.stop_all()


def test_a_player_with_sound_but_no_picture_gets_a_conversion_once(tmp_path):
    spawn = _Spawner(video=H264_720P)
    sup = _sup(tmp_path, spawn)
    sup.join(M3U, "v1")
    sup.wait_ready("c1", timeout=2, poll=0.01)
    assert sup.convert_now("c1") == {"converted": True, "reason": "converting"}
    assert spawn.plans[-1]["transcode"] is True
    assert sup.convert_now("c1") == {"converted": False, "reason": "already"}   # never loops
    assert sup.convert_now("nope")["reason"] == "no_session"
    sup.stop_all()
    # remembered: the next tune converts from the start
    assert relay.relay_plan(M3U, AUTO, relay.facts_for("c1"))["transcode"] is True


def test_radio_and_always_copy_are_not_converted_on_request(tmp_path):
    radio = _Spawner(video=None)
    sup = _sup(tmp_path, radio)
    sup.join(M3U, "v1")
    sup.wait_ready("c1", timeout=2, poll=0.01)
    assert sup.convert_now("c1") == {"converted": False, "reason": "no_video"}
    sup.stop_all()
    relay.forget_facts()
    copy = _Spawner(video=MPEG2_720P)
    sup = _sup(tmp_path, copy, conf={"video": "copy", "encoder": "cpu"})
    sup.join(M3U, "v1")
    sup.wait_ready("c1", timeout=2, poll=0.01)
    assert sup.convert_now("c1")["reason"] == "always_copy"
    assert [p["transcode"] for p in copy.plans] == [False]
    sup.stop_all()


# ── viewers let go (#2699) ───────────────────────────────────────────────

def test_a_channel_flip_releases_the_last_channel(tmp_path):
    spawn = _Spawner()
    sup = _sup(tmp_path, spawn, idle=20)
    a, b, c = (dict(M3U, id=x, display_name=x) for x in ("A", "B", "C"))
    for ch in (a, b, c):
        sup.join(ch, "v1")
    t = __import__("time").time()
    assert sorted(sup.reap_idle(t + 21)) == ["A", "B"]
    assert [s["channel_id"] for s in sup.active_sessions()] == ["C"]
    reasons = {s["channel_id"]: s["reason"] for s in sup.recent_stops()}
    assert "changed channel" in reasons["A"] and "changed channel" in reasons["B"]
    sup.stop_all()


def test_another_viewer_keeps_a_shared_channel_running(tmp_path):
    sup = _sup(tmp_path, _Spawner(), idle=20)
    a, b = dict(M3U, id="A"), dict(M3U, id="B")
    sup.join(a, "v1")
    sup.join(a, "v2")
    sup.join(b, "v1")                      # v1 flips to B; v2 stays on A
    t = __import__("time").time()
    sup.touch("A", "v2")
    assert sup.reap_idle(t + 21) == []
    assert {s["channel_id"]: s["viewers"] for s in sup.active_sessions()} == {"A": 1, "B": 1}
    sup.stop_all()


def test_a_viewer_who_never_asks_for_the_stream_lets_go_of_it(tmp_path):
    """#2698 → #2699: the tune's answer never reached the player, so it never
    fetched a segment or said leave"""
    sup = _sup(tmp_path, _Spawner(), idle=20)
    sup.join(M3U, "v1")
    t = __import__("time").time()
    assert sup.reap_idle(t + relay.VIEWER_GONE_SECONDS - 1) == []
    assert sup.reap_idle(t + relay.VIEWER_GONE_SECONDS + 1) == []        # gone, the grace starts
    assert sup.reap_idle(t + relay.VIEWER_GONE_SECONDS + 22) == ["c1"]
    assert "stopped asking" in sup.recent_stops()[0]["reason"]


def test_a_viewer_fetching_segments_is_kept(tmp_path):
    sup = _sup(tmp_path, _Spawner(), idle=20)
    sup.join(M3U, "v1")
    t0 = __import__("time").time()
    for step in range(1, 30):
        sess = sup._sessions["c1"]
        sess.viewers["v1"] = sess.last_touch = t0 + step * 10   # a segment fetch every 10 s
        assert sup.reap_idle(t0 + step * 10 + 5) == []
    sup.stop_all()


def test_leaving_and_coming_back_inside_the_grace_keeps_the_relay(tmp_path):
    spawn = _Spawner()
    sup = _sup(tmp_path, spawn, idle=20)
    sup.join(M3U, "v1")
    sup.leave("c1", "v1")
    t = __import__("time").time()
    assert sup.reap_idle(t + 10) == []
    sup.join(M3U, "v1")
    assert sup.reap_idle(t + 30) == [] and len(spawn.plans) == 1
    sup.leave("c1", "v1")
    assert sup.reap_idle(__import__("time").time() + 21) == ["c1"]
    assert sup.recent_stops()[0]["reason"].startswith("nobody watching (the last viewer left")


def test_a_relay_whose_ffmpeg_ended_is_cleared(tmp_path):
    spawn = _Spawner()
    sup = _sup(tmp_path, spawn)
    sup.join(M3U, "v1")
    spawn.procs[0].code = 1
    assert sup.reap_idle() == ["c1"]
    assert sup.recent_stops()[0]["reason"] == "the stream ended"


# ── the cpu (#2701) ──────────────────────────────────────────────────────

def test_the_cpu_converts_with_its_preset_limits_and_a_keyframe_per_segment():
    conf = {"video": "transcode", "encoder": "cpu", "cpu_preset": "superfast", "cpu_max_height": 720,
            "cpu_max_fps": 30, "segment_seconds": 3}
    plan = relay.relay_plan(OTA, conf)
    cmd = relay._default_ffmpeg_cmd(dict(OTA), "/tmp/x", plan)
    vf = cmd[cmd.index("-vf") + 1]
    assert vf == "yadif=0:-1:0,scale=-2:'min(720,ih)',fps=30,format=yuv420p"
    assert cmd[cmd.index("-preset") + 1] == "superfast"
    assert cmd[cmd.index("-force_key_frames") + 1] == "expr:gte(t,n_forced*3)"
    # no limits set: the source's size and rate
    plain = relay._default_ffmpeg_cmd(dict(M3U), "/tmp/x", relay.relay_plan(M3U, {"video": "transcode",
                                                                                "encoder": "cpu"}))
    assert plain[plain.index("-vf") + 1] == "format=yuv420p"
    assert plain[plain.index("-preset") + 1] == "veryfast"


def test_copying_starts_no_encoder():
    cmd = relay._default_ffmpeg_cmd(dict(M3U), "/tmp/x", relay.relay_plan(M3U, {"video": "copy"}))
    assert cmd[cmd.index("-c:v") + 1] == "copy"
    assert "-force_key_frames" not in cmd and "-preset" not in cmd


def test_the_settings_keep_only_known_cpu_choices():
    ok = playback_settings.normalize({"cpu_preset": "ultrafast", "cpu_max_height": 720, "cpu_max_fps": 30})
    assert (ok["cpu_preset"], ok["cpu_max_height"], ok["cpu_max_fps"]) == ("ultrafast", 720, 30)
    bad = playback_settings.normalize({"cpu_preset": "placebo", "cpu_max_height": 333, "cpu_max_fps": "x"})
    assert (bad["cpu_preset"], bad["cpu_max_height"], bad["cpu_max_fps"]) == ("veryfast", 0, 0)


def test_the_encoders_speed_and_falling_behind(tmp_path):
    log = tmp_path / "ffmpeg.log"
    log.write_bytes(b"frame=1 speed=1.20x\rframe=2 speed=0.884x\r")
    assert relay._encode_speed(str(log), True, 60) == {"speed": 0.88, "falling_behind": True}
    assert relay._encode_speed(str(log), True, 5)["falling_behind"] is False      # warming up
    assert relay._encode_speed(str(log), False, 60) == {"speed": None, "falling_behind": False}
    log.write_bytes(b"frame=2 speed=1.01x\r")
    assert relay._encode_speed(str(log), True, 60)["falling_behind"] is False


# ── the api ──────────────────────────────────────────────────────────────

def test_the_convert_and_sessions_routes(tmp_path, monkeypatch):
    from flask import Flask, g

    import api.live as live_api
    spawn = _Spawner(video=H264_720P)
    sup = _sup(tmp_path, spawn)
    monkeypatch.setattr(relay, "get_supervisor", lambda: sup)
    monkeypatch.setattr(live_api, "_tune_wait", lambda: 1.0)
    app = Flask(__name__)
    app.register_blueprint(live_api.create_live_blueprint())

    @app.before_request
    def _admin():
        g.profile_id = 1
        g.is_admin = True
        g.can_download = True

    sup.join(M3U, "p1:tab")
    sup.wait_ready("c1", timeout=2, poll=0.01)
    c = app.test_client()
    body = c.post("/api/live/convert/c1", headers={"X-SoulSync-Client-Id": "tab"}).get_json()
    assert body["success"] is True and body["converted"] is True and body["ready"] is True
    assert c.post("/api/live/convert/c1").get_json()["reason"] == "already"
    running = c.get("/api/live/sessions").get_json()["running"]
    assert running[0]["transcode"] is True and running[0]["viewers"] == 1
    sup.stop_channel("c1")
    assert c.get("/api/live/sessions").get_json()["stopped"][0]["reason"] == "stopped by an admin"


def test_a_paired_device_and_a_browser_tab_are_each_their_own_viewer():
    from flask import Flask, g

    import api.live as live_api
    app = Flask(__name__)
    with app.test_request_context("/", headers={"X-SoulSync-Client-Id": "tab-1"},
                                  environ_base={"REMOTE_ADDR": "172.17.0.1"}):
        g.profile_id = 2
        assert live_api._viewer_id() == "p2:tab-1"
        g.device = {"id": 9}
        assert live_api._viewer_id() == "p2:d9"
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": "172.17.0.1"}):
        g.profile_id = 2
        assert live_api._viewer_id() == "p2:172.17.0.1"
