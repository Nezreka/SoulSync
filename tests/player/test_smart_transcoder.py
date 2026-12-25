"""the smarter converter (Dec 16 2026): a device that plays HEVC gets HEVC,
up to 4K with HDR kept; a 4K conversion that can't keep up steps down to
1080p and the server remembers; the 4K question only when something is lost.

Boulder's case: 4K YouTube AV1 on an NVIDIA Shield (codecs h264,hevc,vp9,
max_h 2160, hdr 1) came out 1080p H.264 behind a "Convert this 4K video?"
question. The GTX 1080 can't decode AV1 but makes 4K HEVC from it at 91-100
fps (CPU dav1d decode, measured on the real files)."""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from core.player import auto_quality as AQ
from core.player import hwaccel as H
from core.player import pace
from core.player import transcode as T


def v(file_id, height, codec="av1", gb=4.0, hdr=None, item_id=1, secs=1200):
    return {"file_id": file_id, "item_id": item_id, "height": height, "video_codec": codec,
            "dynamic_range": hdr, "size_bytes": int(gb * 1024 ** 3), "runtime_seconds": secs}


SHIELD = dict(max_height=2160, codecs={"h264", "hevc", "vp9"}, hdr=True)
YT_4K = v(1, 2160, "av1", gb=1.5)              # ~10 Mbps 4K AV1
HDR_4K = v(2, 2160, "av1", gb=8, hdr="HDR10", secs=5600)
NVENC = H.make("nvenc")
# what the shield decodes: AV1 isn't on it, so it's converted
DEV = ({"h264", "hevc", "vp9"}, {"aac", "opus", "eac3"})
DECLARED = "&containers=mp4,mkv&codecs=h264,hevc,vp9&acodecs=aac,opus"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(H, "settings", lambda: {"slots": 3, "gpu": "auto", "device": "auto", "four_k": "ask"})
    H.forget()
    yield
    H.forget()


# ── auto quality: the rung, the codec and what's lost ─────────────────────

def test_a_shield_gets_4k_hevc_from_a_4k_av1_file_and_loses_nothing():
    c = AQ.choose([YT_4K], AQ.Caps(**SHIELD, hevc_out=True, ten_bit_out=True, kbps=100_000))
    assert (c.converts, c.quality, c.codec, c.out_height) == (True, "original", "hevc", 2160)
    assert c.big_conversion and not c.loses_quality
    assert c.public()["codec"] == "hevc" and c.public()["out_height"] == 2160


def test_h264_out_stays_capped_at_1080p_and_that_loses_quality():
    c = AQ.choose([YT_4K], AQ.Caps(**SHIELD, kbps=100_000))  # an encoder with no HEVC
    assert (c.quality, c.codec, c.out_height) == ("1080p", "h264", 1080)
    assert c.loses_quality


def test_hdr_is_kept_only_with_a_10_bit_encoder_an_hdr_screen_and_hdr10_or_hlg():
    full = AQ.Caps(**SHIELD, hevc_out=True, ten_bit_out=True)
    c = AQ.choose([HDR_4K], full)
    assert c.hdr and not c.loses_quality
    for caps in (AQ.Caps(**SHIELD, hevc_out=True, ten_bit_out=False),
                 AQ.Caps(**{**SHIELD, "hdr": False}, hevc_out=True, ten_bit_out=True)):
        c = AQ.choose([HDR_4K], caps)
        assert c.out_height == 2160 and not c.hdr and c.loses_quality, "HDR gone is a loss"
    dv_only = v(3, 2160, "av1", gb=8, hdr="DV", secs=5600)
    assert AQ.choose([dv_only], full).loses_quality, "Dolby Vision alone can't stay HDR"
    assert AQ.hdr_keeps("DV HDR10") and AQ.hdr_keeps("HLG") and not AQ.hdr_keeps("DV")


def test_the_2160p_rung_needs_hevc_and_a_connection_that_carries_it():
    hevc = dict(**SHIELD, hevc_out=True, ten_bit_out=True)
    assert AQ.target_height(AQ.Caps(**hevc, kbps=30_000)) == 2160    # 22.5 usable >= 20
    assert AQ.target_height(AQ.Caps(**hevc, kbps=20_000)) == 1080    # 15 usable < 20
    assert AQ.target_height(AQ.Caps(**SHIELD, kbps=100_000)) == 1080  # h264: no 2160 rung
    c = AQ.choose([YT_4K], AQ.Caps(**hevc, kbps=20_000))
    assert (c.quality, c.out_height, c.loses_quality) == ("1080p", 1080, True)
    assert AQ.rung_for(2160, uhd=True) == "2160p" and AQ.rung_for(2160) == "1080p"
    assert AQ.rung_for(None, uhd=True) == "1080p", "not knowing the screen is 1080p"
    assert AQ.Caps.from_args({"cap": "2160p"}).cap == 2160


def test_a_4k_copy_too_big_for_the_connection_converts_at_the_2160p_rung():
    big = v(4, 2160, "av1", gb=6, secs=1200)  # ~43 Mbps
    c = AQ.choose([big], AQ.Caps(**SHIELD, hevc_out=True, ten_bit_out=True, kbps=40_000))
    assert (c.quality, c.out_height, c.loses_quality) == ("2160p", 2160, False)


def test_a_kind_of_4k_source_too_slow_here_converts_at_1080p_and_says_it_loses():
    caps = AQ.Caps(**SHIELD, hevc_out=True, ten_bit_out=True, kbps=100_000)
    asked = []
    c = AQ.choose([YT_4K], caps, too_slow=lambda ver: asked.append(ver["file_id"]) or True)
    assert asked == [1]
    assert (c.quality, c.codec, c.out_height, c.loses_quality) == ("1080p", "hevc", 1080, True)
    # not slow: 4K again
    assert AQ.choose([YT_4K], caps, too_slow=lambda ver: False).quality == "original"


def test_a_copy_that_plays_as_it_is_still_wins():
    copies = [YT_4K, v(5, 2160, "hevc", gb=10)]
    c = AQ.choose(copies, AQ.Caps(**SHIELD, hevc_out=True, ten_bit_out=True))
    assert (c.version["file_id"], c.converts) == (5, False)


# ── the plan: codec, size, HDR, the reasons and the pace ──────────────────

def test_the_plan_makes_4k_hevc_for_a_device_that_asked():
    p = T.plan("av1", "opus", copyable=DEV, height=2160, hevc=True, pace_key="nvenc:av1:sdr:2160")
    assert (p.copy_video, p.out_codec, p.height, p.cap) == (False, "hevc", 2160, "20M")
    assert p.reasons[0] == "AV1 video to HEVC" and p.pace == "nvenc:av1:sdr:2160"
    pub = p.public("NVIDIA GPU")
    assert (pub["video"], pub["height"], pub["hdr"]) == ("hevc", 2160, False)


def test_without_hevc_the_plan_is_h264_and_says_the_picture_shrinks():
    p = T.plan("av1", "opus", copyable=DEV, height=2160)
    assert (p.out_codec, p.height, p.pace) == ("h264", 1080, None)
    assert p.reasons[0] == "AV1 video to H.264 at 1080p"
    assert p.public()["height"] == 1080
    # 2160p asked of H.264: 1080p
    assert T.plan("av1", "opus", copyable=DEV, quality="2160p", height=2160).quality == "1080p"


def test_a_4k_that_cant_keep_up_here_plans_1080p_hevc():
    p = T.plan("av1", "opus", copyable=DEV, height=2160, hevc=True, uhd=False, pace_key="k")
    assert (p.out_codec, p.height, p.pace) == ("hevc", 1080, None)
    assert p.reasons[0] == "AV1 video to HEVC at 1080p"
    assert T.plan("av1", "opus", copyable=DEV, quality="2160p", height=2160, hevc=True, uhd=False).quality == "1080p"


def test_hdr_kept_needs_ten_bit_and_an_hdr_screen_else_it_is_tone_mapped():
    kept = T.plan("av1", "eac3", copyable=DEV, height=2160, hdr="HDR10", hevc=True, ten_bit=True, show_hdr=True)
    assert kept.keep_hdr and not kept.tonemap and "with HDR kept" in kept.reasons[0]
    assert kept.public()["hdr"] is True
    for p in (T.plan("av1", "eac3", copyable=DEV, height=2160, hdr="HDR10", hevc=True, ten_bit=False, show_hdr=True),
              T.plan("av1", "eac3", copyable=DEV, height=2160, hdr="HDR10", hevc=True, ten_bit=True, show_hdr=False),
              T.plan("av1", "eac3", copyable=DEV, height=2160, hdr="DV", hevc=True, ten_bit=True, show_hdr=True)):
        assert not p.keep_hdr and p.tonemap


def test_a_copy_over_the_ceiling_still_copies_for_a_hevc_device_at_original():
    """the 4K HEVC ceiling (20 Mbps) is on what the converter makes, not a
    reason to convert a 60 Mbps HEVC file a device plays"""
    p = T.plan("hevc", "aac", height=2160, hevc=True, copyable=({"h264", "hevc"}, {"aac"}),
               codec_facts={"bitrate_kbps": 60_000})
    assert p.copy_video


def test_stepped_down_and_for_h264():
    p = T.plan("av1", "eac3", copyable=DEV, height=2160, hdr="HDR10", hevc=True, ten_bit=True, show_hdr=True, pace_key="k")
    down = p.stepped_down()
    assert (down.height, down.out_codec, down.keep_hdr, down.pace, down.quality) == (1080, "hevc", True, None, "1080p")
    assert "4K couldn't keep up" in down.reasons[0] and "at 1080p" in down.reasons[0]
    assert down.stepped_down() is down
    h = p.for_h264()
    assert (h.out_codec, h.height, h.keep_hdr, h.tonemap, h.pace) == ("h264", 1080, False, True, None)
    assert h.reasons[0] == "AV1 video to H.264 at 1080p"


# ── the ffmpeg command ────────────────────────────────────────────────────

def _after(cmd, flag):
    return cmd[cmd.index(flag) + 1]


def test_the_hevc_command_on_nvidia_keeps_hdr10_as_10_bit():
    p = T.plan("av1", "eac3", copyable=DEV, height=2160, hdr="HDR10", hevc=True, ten_bit=True, show_hdr=True, pace_key="k",
               codec_facts={"codec": "av1", "bit_depth": 10})
    job = T.build("ffmpeg", "in.mkv", p, 0, NVENC, can_tonemap=True)
    cmd = job.cmd
    assert _after(cmd, "-c:v") == "hevc_nvenc" and _after(cmd, "-profile:v") == "main10"
    assert "format=p010le" in _after(cmd, "-vf") and "tonemap" not in _after(cmd, "-vf")
    assert "min(2160,ih)" in _after(cmd, "-vf")
    assert _after(cmd, "-color_trc") == "smpte2084" and _after(cmd, "-color_primaries") == "bt2020"
    assert _after(cmd, "-tag:v") == "hvc1"
    assert _after(cmd, "-maxrate") == "20M"
    assert _after(cmd, "-progress") == T.PROGRESS_SLOT
    assert job.pace == "k" and job.enc.name == "hevc_nvenc"
    # the CPU retry is H.264 at 1080p, tone mapped, and isn't timed
    cpu = job.cpu_cmd
    assert _after(cpu, "-c:v") == "libx264" and "min(1080,ih)" in _after(cpu, "-vf")
    assert "tonemap" in _after(cpu, "-vf") and "-progress" not in cpu and "-tag:v" not in cpu


def test_hlg_gets_its_own_transfer_and_an_sdr_hevc_is_8_bit_main():
    hlg = T.plan("av1", "aac", copyable=DEV, height=2160, hdr="HLG", hevc=True, ten_bit=True, show_hdr=True)
    assert _after(T.command("ffmpeg", "x", hlg, 0, NVENC), "-color_trc") == "arib-std-b67"
    sdr = T.command("ffmpeg", "x", T.plan("av1", "aac", copyable=DEV, height=2160, hevc=True), 0, NVENC)
    assert _after(sdr, "-profile:v") == "main" and "p010le" not in _after(sdr, "-vf")
    assert "-color_trc" not in sdr and "-progress" not in sdr  # no pace key: not timed


def test_an_h264_plan_is_untouched():
    cmd = T.command("ffmpeg", "x", T.plan("av1", "aac", copyable=DEV, height=2160), 0, NVENC)
    assert _after(cmd, "-c:v") == "h264_nvenc" and _after(cmd, "-profile:v") == "high"
    assert "-tag:v" not in cmd


def test_a_hevc_plan_on_the_cpu_is_h264():
    cmd = T.command("ffmpeg", "x", T.plan("av1", "aac", copyable=DEV, height=2160, hevc=True), 0, H.CPU)
    assert _after(cmd, "-c:v") == "libx264" and "min(1080,ih)" in _after(cmd, "-vf")


def test_frames_left_on_an_nvidia_card_scale_to_10_bit_there():
    p = T.plan("hevc", "aac", quality="2160p", height=2160, hdr="HDR10", hevc=True, ten_bit=True,
               show_hdr=True, codec_facts={"codec": "hevc", "bit_depth": 10, "bitrate_kbps": 60_000},
               copyable=({"h264", "hevc"}, {"aac"}))
    assert not p.copy_video  # over 2160p's 20 Mbps
    cmd = T.command("ffmpeg", "x", p, 0, NVENC)
    assert "-hwaccel_output_format" in cmd
    assert _after(cmd, "-vf") == "scale_cuda=w=-2:h='min(2160,ih)':format=p010le"
    assert H.gpu_scale(H.make("vaapi"), 2160, ten_bit=True) == "scale_vaapi=w=-2:h='min(2160,ih)':format=p010le"
    assert H.gpu_scale(H.CPU, 2160, ten_bit=True) is None


def test_hls_segments_carry_hevc_with_a_progress_file_and_no_mp4_tag(tmp_path):
    from core.player import hls_cast as HC
    p = T.plan("av1", "aac", copyable=DEV, height=2160, hevc=True, pace_key="k")
    cmd = HC.hls_command("ffmpeg", "x", p, 0, str(tmp_path), enc=NVENC)
    assert _after(cmd, "-c:v") == "hevc_nvenc" and "-tag:v" not in cmd
    assert _after(cmd, "-progress").endswith(HC.PROGRESS_FILE)
    cpu = HC.hls_command("ffmpeg", "x", p, 0, str(tmp_path), enc=H.CPU)
    assert _after(cpu, "-c:v") == "libx264" and "-progress" not in cpu


def test_rate_args_speak_hevc():
    hevc = H.as_hevc(NVENC)
    assert H.rate_args(hevc, None, 2160)[-2:] == ["-profile:v", "main"]
    assert H.rate_args(hevc, None, 2160, ten_bit=True)[-2:] == ["-profile:v", "main10"]
    amf = H.rate_args(H.as_hevc(H.make("amf")), None, 2160)
    assert "-qp_b" not in amf and "main" in amf
    assert "-qp_b" in H.rate_args(H.make("amf"), None, 1080)
    assert H.as_hevc(H.CPU) is H.CPU and H.as_hevc(H.make("v4l2m2m")).name == "h264_v4l2m2m"
    assert H.enc_for(("hevc_nvenc", "NVIDIA GPU", [], "")).name == "hevc_nvenc"


# ── does this GPU make HEVC ───────────────────────────────────────────────

def test_hevc_support_is_a_real_encode_once_and_10_bit_only_where_it_can():
    calls = []

    def tester(ffmpeg, enc, ten_bit=False):
        calls.append((enc.name, ten_bit))
        return True, ""
    assert H.hevc_support("ffmpeg", NVENC, tester) == (True, True)
    assert H.hevc_support("ffmpeg", NVENC, tester) == (True, True)
    assert calls == [("hevc_nvenc", False), ("hevc_nvenc", True)], "found once"
    assert H.hevc_support("ffmpeg", H.make("vaapi"), tester) == (True, True)
    assert ("hevc_vaapi", True) in calls, "vaapi probes 10-bit via p010le,hwupload (§4 step 4)"
    H.forget()
    assert H.hevc_support("ffmpeg", H.make("vaapi"), lambda f, e, t=False: (not t, "no p010")) == (True, False)
    assert H.hevc_support("ffmpeg", H.CPU, tester) == (False, False)
    H.forget()
    assert H.hevc_support("ffmpeg", NVENC, lambda f, e, t=False: (False, "no hevc")) == (False, False)


def test_a_failed_hevc_job_turns_hevc_off_but_keeps_the_gpu(monkeypatch):
    H.hevc_support("ffmpeg", NVENC, lambda f, e, t=False: (True, ""))
    what = H.mark_failed("ffmpeg", H.as_hevc(NVENC), None, "boom", tester=lambda f, e: (False, "dead"))
    assert "HEVC" in what
    assert H.hevc_support("ffmpeg", NVENC) == (False, False)
    assert "nvenc" not in H._broken, "its H.264 still works"


# ── the pace ──────────────────────────────────────────────────────────────

def test_only_4k_sources_are_timed_and_slow_is_remembered_for_a_while():
    assert pace.key("nvenc", "av1", None, 1080) is None
    k = pace.key("nvenc", "AV1", "HDR10", 2160)
    assert k == "nvenc:av1:hdr:2160"
    assert not pace.too_slow(k)
    assert pace.record(k, 0.8) is True and pace.too_slow(k)
    later = time.time() + pace.KEEP_DAYS * 86400 + 1
    assert not pace.too_slow(k, now=later), "forgotten after a while: it gets another go"
    assert pace.record(k, 1.6) is False and not pace.too_slow(k)
    pace.forget()
    assert pace.remembered() == []


def test_the_meter_judges_after_the_window_and_not_when_the_reader_set_the_pace():
    clock = [100.0]
    m = pace.Meter("k", clock=lambda: clock[0])
    assert m.feed(None) is None and m.feed(0.0) is None  # nothing out yet
    assert m.feed(2.0) is None  # the first frame: the window starts
    clock[0] += 5
    assert m.feed(6.0) is None  # too soon
    clock[0] += 5
    assert m.feed(9.0) is True and m.speed == pytest.approx(0.7)
    assert pace.too_slow("k") and m.feed(50.0) is None, "answers once"
    # a piped stream whose reader held it back: nothing learned
    clock[0] = 0.0
    held = pace.Meter("held", clock=lambda: clock[0])
    held.feed(1.0, waited=0.0)
    clock[0] = 10.0
    assert held.feed(8.0, waited=2.0) is None and "held" not in {r["key"] for r in pace.remembered()}
    # starved the whole time and fast: keeps up
    fast = pace.Meter("fast", clock=lambda: clock[0])
    fast.feed(1.0, waited=0.0)
    clock[0] = 20.0
    assert fast.feed(16.0, waited=9.5) is False


def test_ffmpegs_progress_is_read():
    text = "frame=10\nout_time_us=1500000\nprogress=continue\nframe=20\nout_time_us=3250000\n"
    assert pace.out_seconds(text) == 3.25
    assert pace.out_seconds("out_time_us=N/A\n") is None


def test_a_piped_4k_stream_is_timed_from_its_progress_file(tmp_path, monkeypatch):
    clock = [0.0]
    run = T._Run.__new__(T._Run)
    run.meter = pace.Meter("pipe", clock=lambda: clock[0])
    run.used = {}
    run.progress_path = str(tmp_path / "p.txt")
    (tmp_path / "p.txt").write_text("out_time_us=1000000\n")
    run.waited = 0.0
    run._pace()
    clock[0] = 12.0
    run.waited = 11.5
    (tmp_path / "p.txt").write_text("out_time_us=1000000\nout_time_us=7000000\n")
    run._pace()
    assert run.used["pace"] == {"speed": 0.5, "slow": True} and pace.too_slow("pipe")


def test_a_slow_hls_session_starts_again_at_1080p_from_the_segment_asked(tmp_path, monkeypatch):
    from core.player import hls_cast as HC
    p = T.plan("av1", "aac", copyable=DEV, height=2160, hevc=True, pace_key="nvenc:av1:sdr:2160")
    started = []

    class Sess:
        def __init__(self, plan, slow):
            self.plan, self.slow, self.key = plan, slow, "s"
            self.proc = SimpleNamespace(poll=lambda: None, returncode=None)
            self.enc, self.hw_decode, self.out_dir = None, None, str(tmp_path)
            self.last_access = 0.0
            self.highest_written = -1

        def seg_path(self, idx):
            return tmp_path / f"seg_{idx}.ts"

        def ready(self, idx):
            return not self.slow

        def in_step(self, idx):
            return True

        def too_slow(self):
            return self.slow

    def session_for(key, seg_idx, ffmpeg, source, plan, enc, can_tonemap, t0, preview_end_seg=None):
        s = Sess(plan, slow=plan.height > 1080)
        started.append(plan)
        if not s.slow:
            s.seg_path(seg_idx).write_bytes(b"ts")
        return s
    monkeypatch.setattr(HC, "_session_for", session_for)
    monkeypatch.setattr(HC, "_drop", lambda sess: None)
    monkeypatch.setattr(HC, "_slow", set())
    monkeypatch.setattr(HC.time, "sleep", lambda s: None)
    assert HC.get_segment_bytes("s", 3, "ffmpeg", "x", p) == b"ts"
    assert [x.height for x in started] == [2160, 1080]
    assert "s" in HC._slow
    # the next segment of that cast starts at 1080p straight away
    started.clear()
    assert HC.get_segment_bytes("s", 4, "ffmpeg", "x", p) == b"ts"
    assert [x.height for x in started] == [1080]


# ── the routes: what playable promises, the converter makes ───────────────

@pytest.fixture()
def hevc_server(monkeypatch):
    import api.player_stream as PS
    monkeypatch.setattr(PS, "_hevc_encoder", lambda: (True, True, "nvenc"))
    return PS


def _source(codec="av1", height=2160, hdr=None):
    from core.player.playable import Source
    return Source("file", "video/mp4", path="/x.mp4", duration=1200.0, verdict={"verdict": "no"},
                  extra={"file_id": 9}, private={"video_codec": codec, "audio_codec": "opus",
                                                 "height": height, "dynamic_range": hdr})


def test_the_converter_makes_hevc_only_when_its_address_says_so(hevc_server):
    from flask import Flask
    PS = hevc_server
    app = Flask(__name__)
    with app.test_request_context("/x?q=original&vout=hevc&hdr=1" + DECLARED):
        p = PS._plan_for(_source(hdr="HDR10"), "original")
        assert (p.out_codec, p.height, p.keep_hdr) == ("hevc", 2160, True)
        assert PS._out_query(p) == "&vout=hevc&hdr=1"
    with app.test_request_context("/x?q=original" + DECLARED):
        assert PS._plan_for(_source(), "original").out_codec == "h264", "an old address stays H.264"
    # a declared device that doesn't decode hevc never gets it
    with app.test_request_context("/x?q=original&vout=hevc&containers=mp4&codecs=h264&acodecs=aac"):
        assert PS._plan_for(_source(), "original").out_codec == "h264"
    with app.test_request_context("/x?q=original&vout=hevc" + DECLARED):
        PS.g.video_out = ("h264", False)  # playable's own word wins
        assert PS._plan_for(_source(), "original").out_codec == "h264"


def test_a_device_that_stops_at_1080p_gets_no_4k_conversion(hevc_server):
    from flask import Flask
    PS = hevc_server
    app = Flask(__name__)
    with app.test_request_context("/x?q=original&max_h=1080&dec_h=1080&hdr=0" + DECLARED):
        PS.g.video_out = PS._playable_out()
        p = PS._plan_for(_source(hdr="DV"), "original")
        assert (p.out_codec, p.height) == ("hevc", 1080)
        said = PS._out_query(p)
        assert said == "&vout=hevc&vh=1080", "the converter's address carries it"
    with app.test_request_context("/x?q=original" + said + DECLARED):
        assert PS._plan_for(_source(hdr="DV"), "original").height == 1080, "and the converter keeps to it"
    # one that takes 4k, or doesn't say, gets it as before
    for more in ("&dec_h=2160", ""):
        with app.test_request_context("/x?q=original&max_h=1080" + more + DECLARED):
            PS.g.video_out = PS._playable_out()
            p = PS._plan_for(_source(hdr="DV"), "original")
            assert p.height == 2160 and "vh=" not in PS._out_query(p)


def test_a_copied_hevc_picture_stays_hevc_where_copying_stops(hevc_server):
    """the stream changed to H.264 in the middle and a roku's picture stood
    still for eight seconds; an HDR one also lost its HDR there"""
    from flask import Flask
    PS = hevc_server
    app = Flask(__name__)
    with app.test_request_context("/x?q=original" + DECLARED + "&hdr=1"):
        PS.g.video_out = PS._playable_out()  # playable's side: the address carries it
        p = PS._plan_for(_source("hevc", 2160, "HDR10"), "original")
        assert p.copy_video and p.instead.copy_video is False
        assert (p.instead.out_codec, p.instead.keep_hdr, p.instead.height) == ("hevc", True, 2160)
        assert PS._out_query(p) == "&vout=hevc&hdr=1"
        # H.264 being copied stays H.264 there, as it always did
        h = PS._plan_for(_source("h264", 1080), "original")
        assert h.copy_video and h.instead is None and PS._out_query(h) == ""
    with app.test_request_context("/x?q=original&vout=hevc&hdr=1" + DECLARED):
        assert PS._plan_for(_source("hevc", 2160, "HDR10"), "original").instead.keep_hdr, "the converter's side"
    with app.test_request_context("/x?q=original" + DECLARED):
        assert PS._plan_for(_source("hevc", 1080), "original").instead is None, "an old address: H.264 as before"


def test_a_copy_that_goes_on_as_a_slow_4k_conversion_steps_down_too(hevc_server):
    from flask import Flask
    PS = hevc_server
    with Flask(__name__).test_request_context("/x?q=original&vout=hevc" + DECLARED):
        p = PS._plan_for(_source("hevc", 2160), "original")
    down = p.stepped_down()
    assert down.copy_video and (p.instead.height, down.instead.height) == (2160, 1080)
    from core.player import hls_cast as HC
    sig = [HC.plan_signature("x.mkv", q, H.CPU, True, "ffmpeg")
           for q in (p, down, replace(p, instead=None))]
    assert len(set(sig)) == 3, "stored segments of one are never served for another"


def test_a_slow_kind_of_source_plans_1080p_on_the_converter(hevc_server):
    from flask import Flask
    PS = hevc_server
    pace.record(pace.key("nvenc", "av1", None, 2160), 0.6)
    with Flask(__name__).test_request_context("/x?vout=hevc" + DECLARED):
        p = PS._plan_for(_source(), "original")
    assert (p.out_codec, p.height) == ("hevc", 1080)


@pytest.fixture()
def ask(hevc_server, monkeypatch):
    from flask import Flask

    import api.player_info as PI
    PS = hevc_server
    state = {"versions": [YT_4K], "rule": "ask"}
    monkeypatch.setattr(PI, "visible_versions", lambda kind, item_id: list(state["versions"]))
    monkeypatch.setattr(AQ, "policy", lambda: state["rule"])
    monkeypatch.setattr(PS, "_copy_offer", lambda item_type, version: None)
    app = Flask(__name__)

    def call(query):
        with app.test_request_context(f"/x?{query}"):
            return PS._auto_choice("movie", "5", None)
    return call, state, PS


SHIELD_Q = "q=auto&max_h=2160&codecs=h264,hevc,vp9&hdr=1&kbps=100000"


def test_a_full_quality_4k_hevc_conversion_asks_nothing(ask):
    call, state, _ = ask
    choice, asked = call(SHIELD_Q)
    assert asked is None and (choice.codec, choice.out_height, choice.quality) == ("hevc", 2160, "original")


def test_losing_hdr_or_size_still_asks_and_says_which(ask, monkeypatch):
    call, state, PS = ask
    state["versions"] = [HDR_4K]
    _, asked = call(SHIELD_Q.replace("hdr=1", "hdr=0"))
    assert asked and asked["quality"] == "2160p" and "keeps 4K but not HDR" in asked["message"]
    state["versions"] = [YT_4K]
    monkeypatch.setattr(PS, "_hevc_encoder", lambda: (False, False, None))  # no HEVC here
    _, asked = call(SHIELD_Q)
    assert asked and asked["quality"] == "1080p" and "Converting it to 1080p" in asked["message"]


def test_never_still_refuses_a_full_quality_4k_conversion(ask):
    call, state, _ = ask
    state["rule"] = "never"
    choice, asked = call(SHIELD_Q)
    assert choice is None and asked["never"] and "convert" not in asked["options"]


def test_a_slow_kind_of_4k_steps_auto_down_and_asks(ask):
    call, state, _ = ask
    pace.record(pace.key("nvenc", "av1", None, 2160), 0.7)
    _, asked = call(SHIELD_Q)
    assert asked and asked["quality"] == "1080p"
    choice, asked = call(SHIELD_Q + "&confirm4k=convert")
    assert asked is None and (choice.quality, choice.codec) == ("1080p", "hevc")
