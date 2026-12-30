"""the GPU side of converting: the exact ffmpeg arguments for every backend
(golden lists), when the GPU decodes, how a backend is picked, what happens
when one breaks, and the admin's settings."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from flask import Flask

from core.player import hwaccel as H
from core.player import transcode as T

HEAD = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
TAIL_COPY_AUDIO = ["-c:a", "copy", "-movflags", "frag_keyframe+empty_moov+default_base_moof+delay_moov", "-f", "mp4", "pipe:1"]
GOP = ["-g", "240", "-force_key_frames", "expr:gte(t,n_forced*2)", "-sc_threshold", "0"]
MAP = ["-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn"]
# the real settings reader, before the fixture below stands in for it
REAL_SETTINGS = H.settings
# and the real kept-failure store and card name (tests/player/conftest stands in)
REAL_STORE_LOAD, REAL_STORE_SAVE, REAL_GPU_ID = H._store_load, H._store_save, H.gpu_id


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(H, "settings", lambda: {"slots": 3, "gpu": "auto", "device": "auto"})
    H.forget()
    yield
    H.forget()


def hevc10(quality="720p", **kw):
    return T.plan("hevc", "aac", quality=quality, height=2160, codec_facts={"bit_depth": 10}, **kw)


# ── golden commands, one per backend ────────────────────────────────────

def test_nvenc_decodes_scales_and_encodes_on_the_card():
    cmd = T.command("ffmpeg", "in.mkv", hevc10(), 0, H.make("nvenc"))
    assert cmd == HEAD + ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-i", "in.mkv", *MAP,
                          "-vf", "scale_cuda=w=-2:h='min(720,ih)':format=nv12", "-c:v", "h264_nvenc",
                          "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "23", "-b:v", "0",
                          "-profile:v", "high", "-maxrate", "4M", "-bufsize", "8000k", *GOP, *TAIL_COPY_AUDIO]
    # original: quality led, no ceiling
    orig = T.command("ffmpeg", "in.mkv", hevc10("original"), 0, H.make("nvenc"))
    assert "-maxrate" not in orig and orig[orig.index("-b:v") + 1] == "0"


def test_vaapi_caps_with_vbr_and_uses_cqp_uncapped():
    cmd = T.command("ffmpeg", "in.mkv", hevc10(), 0, H.make("vaapi", "/dev/dri/renderD128"))
    assert cmd == HEAD + ["-init_hw_device", "vaapi=va:/dev/dri/renderD128", "-filter_hw_device", "va",
                          "-hwaccel", "vaapi", "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi",
                          "-i", "in.mkv", *MAP, "-vf", "scale_vaapi=w=-2:h='min(720,ih)':format=nv12",
                          "-c:v", "h264_vaapi", "-rc_mode", "VBR", "-b:v", "3000k", "-maxrate", "4000k",
                          "-bufsize", "8000k", "-profile:v", "high", *GOP, *TAIL_COPY_AUDIO]
    orig = T.command("ffmpeg", "in.mkv", hevc10("original"), 0, H.make("vaapi", "/dev/dri/renderD128"))
    assert orig[orig.index("-rc_mode"):orig.index("-profile:v")] == ["-rc_mode", "CQP", "-qp", "23"]
    # the low power encoder (N100 class Intel) says so
    lp = T.command("ffmpeg", "in.mkv", hevc10(), 0, H.make("vaapi", "/dev/dri/renderD128", ("-low_power", "1")))
    assert lp[lp.index("-low_power") + 1] == "1"


def test_qsv_on_linux_derives_from_vaapi(monkeypatch):
    monkeypatch.setattr(H.sys, "platform", "linux")
    cmd = T.command("ffmpeg", "in.mkv", hevc10(), 0, H.make("qsv", "/dev/dri/renderD128"))
    assert cmd == HEAD + ["-init_hw_device", "vaapi=va:/dev/dri/renderD128", "-init_hw_device", "qsv=qs@va",
                          "-filter_hw_device", "qs", "-hwaccel", "qsv", "-hwaccel_device", "qs",
                          "-hwaccel_output_format", "qsv", "-i", "in.mkv", *MAP,
                          "-vf", "scale_qsv=w=-2:h='min(720,ih)':format=nv12", "-c:v", "h264_qsv",
                          "-preset", "veryfast", "-b:v", "3000k", "-maxrate", "4000k", "-bufsize", "8000k",
                          "-profile:v", "high", *GOP, *TAIL_COPY_AUDIO]
    orig = T.command("ffmpeg", "in.mkv", hevc10("original"), 0, H.make("qsv", "/dev/dri/renderD128"))
    assert "-global_quality" in orig and "-maxrate" not in orig


def test_videotoolbox_always_gets_a_bitrate():
    """no -b:v and ffmpeg's generic 200 kbps applies: a Mac's conversions looked awful"""
    cmd = T.command("ffmpeg", "in.mkv", hevc10("original"), 0, H.make("videotoolbox"))
    assert cmd == HEAD + ["-hwaccel", "videotoolbox", "-i", "in.mkv", *MAP,
                          "-vf", "scale=-2:'min(1080,ih)',format=yuv420p", "-c:v", "h264_videotoolbox",
                          "-b:v", "8000k", "-maxrate", "8000k", "-bufsize", "16000k", "-profile:v", "high",
                          "-realtime", "1", *GOP, *TAIL_COPY_AUDIO]
    capped = T.command("ffmpeg", "in.mkv", hevc10("480p"), 0, H.make("videotoolbox"))
    assert capped[capped.index("-b:v") + 1] == "1500k"


def test_amf_and_the_pi():
    amf = T.command("ffmpeg", "in.mkv", hevc10(), 0, H.make("amf"))
    assert amf[amf.index("-c:v"):amf.index("-g")] == [
        "-c:v", "h264_amf", "-quality", "speed", "-rc", "vbr_peak", "-b:v", "3000k", "-maxrate", "4000k",
        "-bufsize", "8000k", "-profile:v", "high"]
    pi = T.command("ffmpeg", "in.mkv", hevc10(), 0, H.make("v4l2m2m"))
    # the pi decodes on the CPU and hands the encoder plain yuv420p
    assert "-hwaccel" not in pi
    assert pi[pi.index("-vf") + 1] == "scale=-2:'min(720,ih)',format=yuv420p,format=yuv420p"
    assert pi[pi.index("-c:v") + 1:pi.index("-g")] == ["h264_v4l2m2m", "-b:v", "4000k"]


def test_a_capped_rate_gets_twice_its_size_in_vbv_buffer():
    """a buffer the size of the cap itself starves a busy scene (one second
    of headroom at most) and the picture pulses: the cpu and nvenc hold
    twice the cap, the way videotoolbox always did"""
    cpu = H.rate_args(H.make("cpu"), "8M", 1080)
    assert cpu[cpu.index("-maxrate") + 1] == "8M"
    assert cpu[cpu.index("-bufsize") + 1] == "16000k"
    nv = H.rate_args(H.make("nvenc"), "20M", 2160)
    assert nv[nv.index("-maxrate") + 1] == "20M"
    assert nv[nv.index("-bufsize") + 1] == "40000k"
    # videotoolbox, vaapi, qsv and amf all hold twice their maxrate too
    vt = H.rate_args(H.make("videotoolbox"), None, 1080)
    assert vt[vt.index("-bufsize") + 1] == "16000k"
    for key in ("vaapi", "qsv", "amf"):
        args = H.rate_args(H.make(key), "8M", 1080)
        assert args[args.index("-maxrate") + 1] == "8000k"
        assert args[args.index("-bufsize") + 1] == "16000k"
    # a tiny suffix-less cap must never degrade into "0k"
    assert H._bufsize("100") == "100"
    # uncapped, the cpu gets no rate words at all
    assert "-maxrate" not in H.rate_args(H.make("cpu"), None, 1080)


# ── when the GPU decodes ────────────────────────────────────────────────

def test_what_each_gpu_decodes():
    assert H.can_decode("nvenc", "hevc", 10)
    # NVDEC has no 10-bit h264 (real GTX 1080: ffmpeg fails, writes nothing)
    assert not H.can_decode("nvenc", "h264", 10)
    assert not H.can_decode("vaapi", "h264", 8, "yuv422p")
    assert not H.can_decode("nvenc", "h264", 8, "gbrp")
    assert not H.can_decode("nvenc", "hevc", 8, "rgb24")
    assert not H.can_decode("nvenc", "hevc", 10, "p210le")
    # bit depth derived from pix_fmt when bit_depth is missing
    assert not H.can_decode("nvenc", "h264", None, "yuv420p10le")
    assert not H.can_decode("nvenc", "h264", None, "p010le")
    assert H.can_decode("nvenc", "hevc", None, "p010le")
    assert not H.can_decode("v4l2m2m", "h264", 8)
    assert not H.can_decode("cpu", "h264", 8)
    assert not H.can_decode("nvenc", "mpeg4", 8)
    hi10 = T.plan("h264", "aac", codec_facts={"bit_depth": 10})
    cmd = T.command("ffmpeg", "x", hi10, 0, H.make("nvenc"))
    assert "-hwaccel" not in cmd and cmd[cmd.index("-c:v") + 1] == "h264_nvenc"
    assert cmd[cmd.index("-vf") + 1] == "scale=-2:'min(1080,ih)',format=yuv420p"


def test_tonemap_and_burn_in_decode_on_the_gpu_and_filter_on_the_cpu():
    hdr = T.plan("hevc", "aac", hdr="HDR10", codec_facts={"bit_depth": 10})
    cmd = T.command("ffmpeg", "x", hdr, 0, H.make("nvenc"), can_tonemap=True)
    # frames come back to the CPU for zscale (no -hwaccel_output_format)
    assert cmd[5:7] == ["-hwaccel", "cuda"] and "-hwaccel_output_format" not in cmd
    assert "tonemap=hable" in cmd[cmd.index("-vf") + 1]
    burn = T.plan("hevc", "aac", burn=0)
    vcmd = T.command("ffmpeg", "x", burn, 0, H.make("vaapi"))
    assert "-hwaccel_output_format" not in vcmd
    assert vcmd[vcmd.index("-filter_complex") + 1].endswith(",format=yuv420p,format=nv12,hwupload[v]")


def test_a_decode_that_failed_is_remembered_per_codec():
    tested = []
    what = H.mark_failed("ffmpeg", H.make("nvenc"), ("av1", 10), "No decoder surfaces",
                         tester=lambda *a: tested.append(a) or (True, ""))
    assert "10-bit AV1" in what and tested == []
    assert not H.can_decode("nvenc", "av1", 10) and H.can_decode("nvenc", "hevc", 10)
    cmd = T.command("ffmpeg", "x", T.plan("av1", "aac", quality="720p", codec_facts={"bit_depth": 10}), 0,
                    H.make("nvenc"))
    assert "-hwaccel" not in cmd and "h264_nvenc" in cmd
    assert H.status(None)["decode_cpu"] == [{"key": "nvenc", "codec": "av1", "bit_depth": 10,
                                             "reason": "No decoder surfaces"}]


# ── picking a backend ───────────────────────────────────────────────────

def _linux(monkeypatch, devices=("/dev/dri/renderD128",), arm=False):
    monkeypatch.setattr(H.sys, "platform", "linux")
    monkeypatch.setattr(H.platform, "machine", lambda: "aarch64" if arm else "x86_64")
    monkeypatch.setattr(H, "render_devices", lambda: list(devices))


def test_auto_tries_every_free_backend_this_box_could_have(monkeypatch):
    _linux(monkeypatch, devices=("/dev/dri/renderD128", "/dev/dri/renderD129"))
    order = [(e.key, e.device, e.extra) for e in H.candidates("auto")]
    assert order == [("nvenc", "", ()), ("qsv", "/dev/dri/renderD128", ()), ("qsv", "/dev/dri/renderD129", ()),
                     ("vaapi", "/dev/dri/renderD128", ()), ("vaapi", "/dev/dri/renderD129", ()),
                     ("vaapi", "/dev/dri/renderD128", ("-low_power", "1")),
                     ("vaapi", "/dev/dri/renderD129", ("-low_power", "1")), ("amf", "", ())]
    assert [e.key for e in H.candidates("auto", "/dev/dri/renderD129") if e.key == "vaapi"] == ["vaapi", "vaapi"]
    _linux(monkeypatch, arm=True)
    assert "v4l2m2m" in [e.key for e in H.candidates("auto")]
    assert H.candidates("off") == []
    monkeypatch.setattr(H.sys, "platform", "darwin")
    assert [e.key for e in H.candidates("auto")] == ["nvenc", "qsv", "videotoolbox", "amf"]


def test_the_second_gpu_wins_when_the_first_can_not(monkeypatch):
    _linux(monkeypatch, devices=("/dev/dri/renderD128", "/dev/dri/renderD129"))
    enc = H.detect("ffmpeg", tester=lambda ff, e: (e.key == "vaapi" and e.device.endswith("129"), "no"))
    assert (enc.key, enc.device) == ("vaapi", "/dev/dri/renderD129")
    st = H.status("ffmpeg")
    assert st["using"] == {"key": "vaapi", "label": "VA-API GPU", "device": "/dev/dri/renderD129"}
    assert {t["key"]: t["works"] for t in st["tried"]} == {"nvenc": False, "qsv": False, "vaapi": True}


def test_off_is_the_cpu_and_a_named_gpu_that_fails_says_why(monkeypatch):
    _linux(monkeypatch)
    monkeypatch.setattr(H, "settings", lambda: {"slots": 3, "gpu": "off", "device": "auto"})
    assert H.detect("ffmpeg", tester=lambda *a: pytest.fail("nothing is tried")) is H.CPU
    H.forget()
    monkeypatch.setattr(H, "settings", lambda: {"slots": 3, "gpu": "nvenc", "device": "auto"})
    assert H.detect("ffmpeg", tester=lambda ff, e: (False, "Cannot load libcuda.so.1")) is H.CPU
    assert H.status("ffmpeg")["tried"] == [{"key": "nvenc", "label": "NVIDIA GPU", "works": False,
                                            "reason": "Cannot load libcuda.so.1", "device": None,
                                            "low_power": False}]


def test_a_gpu_that_stops_working_is_off_until_tested_again(monkeypatch):
    _linux(monkeypatch)
    alive = {"nvenc": True, "vaapi": True}
    tester = lambda ff, e: (alive.get(e.key, False), "" if alive.get(e.key) else "OpenEncodeSessionEx failed")  # noqa: E731
    assert H.detect("ffmpeg", tester=tester).key == "nvenc"
    # one bad job, but a test encode still works: no mark, just that job on the CPU
    what = H.mark_failed("ffmpeg", H.make("nvenc"), None, "session limit", tester=tester)
    assert "still passes" in what and H.detect("ffmpeg", tester=tester).key == "nvenc"
    alive["nvenc"] = False
    what = H.mark_failed("ffmpeg", H.make("nvenc"), None, "CUDA_ERROR_NO_DEVICE", tester=tester)
    assert "off until it's tested again" in what
    st = H.status(None)
    assert st["broken"] == [{"key": "nvenc", "label": "NVIDIA GPU", "reason": "OpenEncodeSessionEx failed"}]
    assert st["last_fallback"]["reason"] == "CUDA_ERROR_NO_DEVICE"
    # the next pick skips it, even once it would pass again
    alive["nvenc"] = True
    assert H.detect("ffmpeg", tester=tester).key == "vaapi"
    H.forget()  # the admin's test button
    assert H.detect("ffmpeg", tester=tester).key == "nvenc"


def test_the_test_encode_runs_the_same_tail_a_job_uses(monkeypatch):
    seen = []

    class Done:
        returncode = 1
        stderr = b"[h264_vaapi @ 0x1] No usable encoding entrypoint found\nError while opening encoder\n"

    monkeypatch.setattr(H.subprocess, "run", lambda cmd, **k: seen.append(cmd) or Done())
    ok, why = H.try_encode("ffmpeg", H.make("vaapi", "/dev/dri/renderD128", ("-low_power", "1")))
    assert not ok and "No usable encoding entrypoint" in why
    cmd = seen[0]
    assert cmd[cmd.index("-vf") + 1] == "format=yuv420p,format=nv12,hwupload"
    assert cmd[cmd.index("-c:v") + 1:cmd.index("-c:v") + 4] == ["h264_vaapi", "-low_power", "1"]


# ── settings ────────────────────────────────────────────────────────────

class FakeConfig:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


@pytest.fixture
def config(monkeypatch):
    import core.settings as cs
    fake = FakeConfig()
    monkeypatch.setattr(cs, "config_manager", fake)
    monkeypatch.setattr(H, "settings", REAL_SETTINGS)
    return fake


def test_settings_are_checked_and_kept(config):
    defaults = {
        "slots": 3, "gpu": "auto", "device": "auto", "four_k": "ask",
        "speed": "balanced", "segment_cache_gb": 2.0, "remote_bitrate_mbps": 0.0,
        "browser_remux": True, "hls_throttle": True, "cast_declarations": True, "wake_drives": True,
    }
    assert H.settings() == defaults
    saved = H.save_settings({"slots": 6, "gpu": "vaapi", "device": "/dev/dri/renderD129",
                             "four_k": "never", "speed": "quality", "remote_bitrate_mbps": 8.0,
                             "browser_remux": False})
    assert saved == {
        **defaults, "slots": 6, "gpu": "vaapi", "device": "/dev/dri/renderD129",
        "four_k": "never", "speed": "quality", "remote_bitrate_mbps": 8.0, "browser_remux": False,
    }
    assert config.data["player.transcode"]["slots"] == 6
    for bad in ({"slots": 0}, {"slots": 99}, {"slots": "x"}, {"gpu": "cuda"}, {"device": "/etc/passwd"},
                {"device": "/dev/dri/../../etc"}, {"four_k": "sometimes"},
                {"speed": "ludicrous"}, {"remote_bitrate_mbps": -1}, {"remote_bitrate_mbps": 500},
                {"browser_remux": "yes"}, {"hls_throttle": 1}):
        with pytest.raises(ValueError):
            H.save_settings(bad)
    # junk in the config reads as the defaults
    config.data["player.transcode"] = {"slots": "lots", "gpu": "quantum", "device": "/tmp/x",
                                       "four_k": 9, "speed": "nope", "remote_bitrate_mbps": "fast",
                                       "browser_remux": "nope"}
    assert H.settings() == defaults


def test_speed_preset_maps_cpu_and_nvenc_rate_args():
    assert H.rate_args(H.CPU, "8M", 1080, speed="faster")[1] == "ultrafast"
    assert H.rate_args(H.CPU, "8M", 1080, speed="balanced")[1] == "veryfast"
    assert H.rate_args(H.CPU, "8M", 1080, speed="quality")[1] == "fast"
    nv = H.make("nvenc")
    assert H.rate_args(nv, "8M", 1080, speed="faster")[1] == "p2"
    assert H.rate_args(nv, "8M", 1080, speed="balanced")[1] == "p4"
    assert H.rate_args(nv, "8M", 1080, speed="quality")[1] == "p6"


def test_changing_a_setting_finds_the_gpu_again(config, monkeypatch):
    monkeypatch.setattr(H, "candidates", lambda mode, device="auto": [H.make("nvenc")])
    assert H.detect("ffmpeg", tester=lambda *a: (True, "")).key == "nvenc"
    H.save_settings({"gpu": "off"})
    assert H.chosen() is None and H._checked is False


# ── the admin routes ────────────────────────────────────────────────────

@pytest.fixture
def admin_client(monkeypatch, config):
    import api.player_stream as S
    fresh = H
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(fresh, "try_encode", lambda ff, e: (e.key == "nvenc", "" if e.key == "nvenc" else "no"))
    monkeypatch.setattr(fresh, "candidates", lambda mode, device="auto": [] if mode == "off" else [fresh.make("nvenc")])
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)
    app = Flask(__name__)
    app.register_blueprint(S.create_blueprint())
    return app.test_client(), fresh


def test_the_converting_settings_routes(admin_client, monkeypatch):
    c, fresh = admin_client
    got = c.get("/api/player/converting/settings").get_json()
    assert got["success"] and got["using"]["label"] == "NVIDIA GPU" and got["slots"] == 3
    assert got["modes"][:2] == ["auto", "off"]
    put = c.put("/api/player/converting/settings", json={"gpu": "off", "slots": 5}).get_json()
    assert put["using"]["key"] == "cpu" and put["slots"] == 5
    assert got["wake_drives"] is True       # the route has a list of its own: a switch that isn't on it does nothing
    assert c.put("/api/player/converting/settings", json={"wake_drives": False}).get_json()["wake_drives"] is False
    assert c.put("/api/player/converting/settings", json={"slots": 50}).status_code == 400
    assert c.put("/api/player/converting/settings", json=[]).status_code == 400


def test_the_gpu_test_button_runs_a_real_pipeline(admin_client, monkeypatch):
    c, fresh = admin_client
    runs = []

    def full(ff, enc, timeout=60):
        runs.append(enc.key)
        return {"ok": len(runs) > 1, "hw_decode": True, "seconds": 0.4,
                "reason": "" if len(runs) > 1 else "Impossible to convert between the formats"}

    monkeypatch.setattr(fresh, "full_test", full)
    body = c.post("/api/player/converting/test").get_json()
    # the decode failed, so the card encodes what the CPU decodes
    assert body["test"]["ok"] and body["test"]["note"].startswith("Decoding on the CPU")
    assert body["decode_cpu"][0]["codec"] == "h264"
    monkeypatch.setattr(fresh, "full_test", lambda ff, enc, timeout=60: {"ok": False, "hw_decode": False,
                                                                       "reason": "Cannot init CUDA"})
    body = c.post("/api/player/converting/test").get_json()
    assert not body["test"]["ok"] and body["broken"][0]["reason"] == "Cannot init CUDA"
    assert body["using"]["key"] == "cpu"


def test_only_an_admin_changes_them(monkeypatch, config):
    import api.player_stream as S
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: False)
    app = Flask(__name__)
    app.register_blueprint(S.create_blueprint())
    c = app.test_client()
    assert c.get("/api/player/converting/settings").status_code == 403
    assert c.put("/api/player/converting/settings", json={"slots": 2}).status_code == 403
    assert c.post("/api/player/converting/test").status_code == 403


# ── offline copies ──────────────────────────────────────────────────────

def test_an_offline_copy_retries_on_the_cpu_and_only_then_blames_the_gpu(monkeypatch, tmp_path):
    from core.player import offline_jobs as J
    monkeypatch.setattr(T, "encoder", lambda ff: H.make("nvenc"))
    monkeypatch.setattr(T, "has_filter", lambda ff, name: False)
    runs, marked = [], []

    def fake(cmd, duration, progress):
        runs.append("h264_nvenc" in cmd)
        if "h264_nvenc" in cmd:
            raise RuntimeError("[h264_nvenc] No capable devices found")

    monkeypatch.setattr(J, "_ffmpeg", fake)
    monkeypatch.setattr(H, "mark_failed", lambda ff, enc, dec, reason, tester=None: marked.append((enc.key, reason)))
    job = J.Job(id="t", kind="convert", media="video", quality="phone", out=str(tmp_path / "o.mp4"),
                item_type="movie", item_id="1", input="in.mkv", duration=3.0,
                video={"video_codec": "hevc", "audio_codec": "ac3", "height": 1080})
    J._convert_video("ffmpeg", job, str(tmp_path / "o.part"), lambda f: None)
    assert runs == [True, False] and marked == [("nvenc", "[h264_nvenc] No capable devices found")]
    # the CPU failing too: nobody's marked, the copy fails as before
    marked.clear()
    monkeypatch.setattr(J, "_ffmpeg", lambda *a: (_ for _ in ()).throw(RuntimeError("Invalid data found")))
    with pytest.raises(RuntimeError):
        J._convert_video("ffmpeg", job, str(tmp_path / "o.part"), lambda f: None)
    assert marked == []


# ── a refused GPU decode is kept across restarts, per card ──────────────

def _restart(monkeypatch):
    """what a server restart leaves: nothing in memory, the config kept"""
    monkeypatch.setattr(H, "_decode_broken", {})
    monkeypatch.setattr(H, "_decode_loaded", False)


def test_a_refused_decode_is_kept_across_a_restart(monkeypatch, _no_kept_gpu_decode_failures):
    kept = _no_kept_gpu_decode_failures
    H.mark_failed("ffmpeg", H.as_hevc(H.make("nvenc")), ("av1", 8), "no AV1 here")
    assert [(e["key"], e["gpu"], e["codec"], e["bit_depth"]) for e in kept] == [("nvenc", "test-gpu", "av1", 8)]
    # the same failure again is one entry, not two
    H.mark_failed("ffmpeg", H.make("nvenc"), ("av1", 8), "no AV1 here")
    assert len(kept) == 1
    _restart(monkeypatch)
    assert not H.can_decode("nvenc", "av1", 8) and H.can_decode("nvenc", "hevc", 8)
    job = T.build("ffmpeg", "x", T.plan("av1", "aac", height=2160, hevc=True,
                                        codec_facts={"codec": "av1", "bit_depth": 8},
                                        copyable=(("hevc",), ("aac",))), 0, H.make("nvenc"))
    assert "-hwaccel" not in job.cmd and job.hw_decode is None and job.sw_cmd is None
    assert job.cmd[job.cmd.index("-c:v") + 1] == "hevc_nvenc"
    assert H.status(None)["decode_cpu"][0]["codec"] == "av1"


def test_a_new_card_gets_its_own_go(monkeypatch, _no_kept_gpu_decode_failures):
    H.mark_failed("ffmpeg", H.make("nvenc"), ("av1", 8), "no AV1 here")
    _restart(monkeypatch)
    monkeypatch.setattr(H, "gpu_id", lambda key, device="": "NVIDIA GeForce RTX 4070")
    assert H.can_decode("nvenc", "av1", 8)


def test_testing_the_gpu_again_forgets_the_kept_decode_failures(monkeypatch, _no_kept_gpu_decode_failures):
    kept = _no_kept_gpu_decode_failures
    H.mark_failed("ffmpeg", H.make("nvenc"), ("av1", 8), "no AV1 here")
    H.forget()
    assert kept == []
    _restart(monkeypatch)
    assert H.can_decode("nvenc", "av1", 8)


# ── a decode that failed gets a second look ─────────────────────────────

@pytest.fixture
def looks(monkeypatch):
    """second looks run right here, and say what the test tells them to"""
    said = {"can": True, "asked": []}

    class Now:
        def __init__(self, target, name, daemon):
            self.start = target

    monkeypatch.setattr(H, "SECOND_LOOKS", True)
    monkeypatch.setattr(H, "threading", SimpleNamespace(Thread=Now, Event=threading.Event))
    monkeypatch.setattr(H, "try_decode", lambda ff, enc, codec, depth:
                        said["asked"].append((enc.key, codec, depth)) or said["can"])
    return said


def test_one_broken_job_doesnt_send_every_film_to_the_cpu(looks, _no_kept_gpu_decode_failures):
    H.mark_failed("ffmpeg", H.as_hevc(H.make("nvenc")), ("h264", 8), "")
    assert looks["asked"] == [("nvenc", "h264", 8)]
    assert H.can_decode("nvenc", "h264", 8) and _no_kept_gpu_decode_failures == []
    said = H.status(None)["last_fallback"]
    assert "failed to decode one 8-bit H264 job" in said["what"] and "decode" not in said


@pytest.mark.parametrize("can", [False, None])
def test_a_card_that_cant_stays_marked(looks, _no_kept_gpu_decode_failures, can):
    looks["can"] = can
    H.mark_failed("ffmpeg", H.make("nvenc"), ("av1", 8), "Function not implemented")
    assert not H.can_decode("nvenc", "av1", 8) and len(_no_kept_gpu_decode_failures) == 1
    assert "couldn't decode 8-bit AV1" in H.status(None)["last_fallback"]["what"]


def test_a_mark_from_before_the_restart_is_looked_at_too(monkeypatch, looks, _no_kept_gpu_decode_failures):
    kept = _no_kept_gpu_decode_failures
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    old = {"device": "", "gpu": "test-gpu", "bit_depth": 8, "reason": "ffmpeg stopped without saying why"}
    kept[:] = [{**old, "key": "nvenc", "codec": "h264"}, {**old, "key": "gone", "codec": "hevc"},
               {**old, "key": "nvenc", "codec": "vp9", "tested": True}]
    _restart(monkeypatch)
    H.can_decode("nvenc", "h264", 8)
    assert looks["asked"] == [("nvenc", "h264", 8)]
    assert H.can_decode("nvenc", "h264", 8) and not H.can_decode("nvenc", "vp9", 8)
    assert [e["codec"] for e in kept] == ["hevc", "vp9"]


def test_films_that_keep_failing_stay_on_the_cpu(looks):
    for _ in range(H.MOST_LOOKS):
        H.mark_failed("ffmpeg", H.make("nvenc"), ("hevc", 10), "")
        assert H.can_decode("nvenc", "hevc", 10)
    H.mark_failed("ffmpeg", H.make("nvenc"), ("hevc", 10), "")
    assert not H.can_decode("nvenc", "hevc", 10) and len(looks["asked"]) == H.MOST_LOOKS


def test_a_failed_gpu_test_isnt_looked_at_again(looks, _no_kept_gpu_decode_failures):
    H.mark_failed("ffmpeg", H.make("nvenc"), ("h264", 8), "Impossible to convert", tested=True)
    assert looks["asked"] == [] and not H.can_decode("nvenc", "h264", 8)
    assert _no_kept_gpu_decode_failures[0]["tested"] is True


@pytest.mark.parametrize(("frame", "words", "can"), [
    (b"x" * 256, b"", True),
    (b"", b"", False),
    # the CPU took over by itself, and ffmpeg is happy
    (b"x" * 256, b"Failed setup for format cuda: hwaccel initialisation returned error.", False),
])
def test_trying_a_decode_believes_the_frame_and_the_words(monkeypatch, frame, words, can):
    ran = []

    def run(cmd, **kw):
        ran.append(cmd)
        return SimpleNamespace(returncode=0, stdout=b"" if "libx265" in cmd else frame, stderr=b"" if "libx265" in cmd else words)

    monkeypatch.setattr(H.subprocess, "run", run)
    assert H.try_decode("ffmpeg", H.make("nvenc"), "hevc", 10) is can
    assert "yuv420p10le" in ran[0] and ran[1][ran[1].index("-hwaccel") + 1] == "cuda"
    assert H.try_decode("ffmpeg", H.make("nvenc"), "vc1", 8) is None


def test_the_card_is_named_by_nvidia_smi_and_asked_once(monkeypatch):
    monkeypatch.setattr(H, "gpu_id", REAL_GPU_ID)
    asked = []

    class Done:
        stdout = "NVIDIA GeForce GTX 1080\n"

    monkeypatch.setattr(H.subprocess, "run", lambda argv, **k: asked.append(argv[0]) or Done())
    assert H.gpu_id("nvenc") == "NVIDIA GeForce GTX 1080"
    assert H.gpu_id("nvenc") == "NVIDIA GeForce GTX 1080" and asked == ["nvidia-smi"]

    def gone(argv, **k):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(H, "_gpu_ids", {})
    monkeypatch.setattr(H.subprocess, "run", gone)
    assert H.gpu_id("nvenc") == ""
    assert H.gpu_id("videotoolbox") == ""


def test_the_kept_failures_live_in_the_config(config, monkeypatch):
    monkeypatch.setattr(H, "_store_load", REAL_STORE_LOAD)
    monkeypatch.setattr(H, "_store_save", REAL_STORE_SAVE)
    H.mark_failed("ffmpeg", H.make("nvenc"), ("av1", 10), "no AV1 here")
    assert config.data[H.DECODE_CONFIG_KEY][0]["codec"] == "av1"
    _restart(monkeypatch)
    assert not H.can_decode("nvenc", "av1", 10)
    H.forget()
    assert config.data[H.DECODE_CONFIG_KEY] == []


def test_offline_video_job_carries_probed_facts_so_hi10p_and_interlaced_plan_honestly(monkeypatch, tmp_path):
    """offline conversions read probed facts (bit_depth, pix_fmt, interlaced)
    for local files: a 10-bit or 4:2:2 H.264 clip never asks NVDEC to decode it
    as 8-bit (which would poison player.gpu_decode_cpu), and an interlaced rip
    gets deinterlaced"""
    import api.player_stream as PS
    from core.player import offline_jobs as OJ
    from core.player.playable import Source

    monkeypatch.setattr(OJ, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(OJ, "_text_subs", lambda s: [])
    monkeypatch.setattr(T, "can_tonemap", lambda ff: True)
    src = Source("file", "video/x-matroska", path="/anime.mkv", duration=120.0, extra={},
                 private={"video_codec": "h264", "audio_codec": "aac", "height": 1080})
    monkeypatch.setattr(PS, "_video_facts",
                        lambda s: {"codec": "h264", "bit_depth": 10, "pix_fmt": "yuv420p10le"})
    job = OJ._job_from("p1", "phone", "movie", "1",
                       {"kind": "convert", "media": "video", "file_key": "k", "ext": ".mp4",
                        "duration": 120.0, "source": src})
    cmd = OJ._video_cmd("ffmpeg", job, str(tmp_path / "out.mp4"), enc=H.make("nvenc"))
    assert "-hwaccel" not in cmd  # 10-bit h264 decoded on CPU, never booked as 8-bit on NVDEC
    # interlaced broadcast rip deinterlaces in offline copy too
    monkeypatch.setattr(PS, "_video_facts",
                        lambda s: {"codec": "mpeg2video", "bit_depth": 8, "pix_fmt": "yuv420p", "interlaced": True})
    src_i = Source("file", "video/mp2t", path="/tv.mpg", duration=120.0, extra={},
                   private={"video_codec": "mpeg2video", "audio_codec": "mp2", "height": 1080})
    job_i = OJ._job_from("p2", "phone", "movie", "2",
                         {"kind": "convert", "media": "video", "file_key": "k2", "ext": ".mp4",
                          "duration": 120.0, "source": src_i})
    cmd_i = OJ._video_cmd("ffmpeg", job_i, str(tmp_path / "out2.mp4"), enc=H.CPU)
    assert "bwdif" in " ".join(cmd_i)
    assert "-threads" in cmd_i


def test_detect_is_single_flight_and_persists_with_single_verify_on_restart(monkeypatch):
    import threading
    import time as _time
    calls = []
    started = threading.Event()
    release = threading.Event()
    cands = [H.make("nvenc"), H.make("qsv"), H.make("vaapi")]
    monkeypatch.setattr(H, "candidates", lambda mode, device="auto": list(cands))

    def slow_tester(ff, enc, ten_bit=False):
        calls.append(enc.key)
        started.set()
        release.wait(timeout=5)
        return (enc.key == "vaapi", "" if enc.key == "vaapi" else "no")

    out = []
    t1 = threading.Thread(target=lambda: out.append(H.detect("ffmpeg", tester=slow_tester).key))
    t2 = threading.Thread(target=lambda: out.append(H.detect("ffmpeg", tester=slow_tester).key))
    t1.start()
    assert started.wait(timeout=2)
    t2.start()
    _time.sleep(0.05)
    release.set()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert out == ["vaapi", "vaapi"]
    # Battery ran ONCE across both concurrent callers (nvenc -> fail, qsv -> fail, vaapi -> ok)
    assert calls == ["nvenc", "qsv", "vaapi"]

    # Lower-priority saved backend (vaapi) does NOT lock out higher-priority nvenc on restart:
    # full battery runs so a recovered NVENC driver wins!
    H._checked = False
    H._chosen = None
    recover_calls = []
    enc_rec = H.detect("ffmpeg", tester=lambda ff, e, ten=False: (recover_calls.append(e.key) or True, ""))
    assert enc_rec.key == "nvenc" and recover_calls == ["nvenc"]

    # Now nvenc IS the top candidate in candidates() order -> restart verifies it in ONE encode!
    H._checked = False
    H._chosen = None
    verify_calls = []
    enc2 = H.detect("ffmpeg", tester=lambda ff, e, ten=False: (verify_calls.append(e.key) or True, ""))
    assert enc2.key == "nvenc" and verify_calls == ["nvenc"]

    # Simulate top GPU removed (persisted nvenc now fails verify -> falls through full battery)
    H._checked = False
    H._chosen = None
    stale_calls = []
    enc3 = H.detect("ffmpeg", tester=lambda ff, e, ten=False: (
        stale_calls.append(e.key) or (e.key == "qsv"), "" if e.key == "qsv" else "gone"))
    assert enc3.key == "qsv" and stale_calls == ["nvenc", "nvenc", "qsv"]


def test_lower_priority_swallows_process_lookup_error(monkeypatch):
    def gone(which, pid, prio):
        raise ProcessLookupError("already exited")
    monkeypatch.setattr(H.os, "setpriority", gone, raising=False)
    monkeypatch.setattr(H.os, "PRIO_PROCESS", 0, raising=False)
    assert H.lower_priority(999999) is False


def test_vaapi_gpu_tonemap_keeps_frames_on_gpu_when_supported(monkeypatch):
    va = H.make("vaapi", "/dev/dri/renderD128")
    p = T.plan("hevc", "aac", hdr="HDR10", height=2160, codec_facts={"bit_depth": 10, "pix_fmt": "yuv420p10le"})
    assert p.tonemap is True
    # Proven GPU tonemap -> frames stay on VA-API GPU through tonemap_vaapi + scale_vaapi
    calls = []
    assert H.tonemap_support("ffmpeg", va, tester=lambda ff, e: (calls.append(e.key) or True, "")) is True
    assert H.tonemap_support("ffmpeg", va, tester=lambda ff, e: (calls.append("again") or False, "")) is True
    assert calls == ["vaapi"]  # cached per backend/device/extra
    cmd = T.command("ffmpeg", "/m/hdr.mkv", p, 0, va, can_tonemap=True)
    assert "-hwaccel_output_format" in cmd and cmd[cmd.index("-hwaccel_output_format") + 1] == "vaapi"
    vf = cmd[cmd.index("-vf") + 1]
    assert "tonemap_vaapi=format=nv12:matrix=bt709:primaries=bt709:transfer=bt709" in vf
    assert "scale_vaapi" in vf and "zscale" not in vf
    # Windows native QSV (no qsv=qs@va) never uses tonemap_vaapi
    win_qsv = H.Enc("h264_qsv", "Intel Quick Sync", ["-init_hw_device", "qsv=qs", "-filter_hw_device", "qs"],
                    ",format=nv12,hwupload=extra_hw_frames=64", "qsv")
    assert H.has_vaapi_device(win_qsv) is False
    assert H.gpu_tonemap_filter(win_qsv, 1080) is None


def test_vaapi_and_qsv_ten_bit_use_p010_hwupload_and_gate_on_real_test(monkeypatch):
    va = H.make("vaapi", "/dev/dri/renderD128")
    qsv = H.Enc("h264_qsv", "Intel Quick Sync",
                ["-init_hw_device", "vaapi=va:/dev/dri/renderD128", "-init_hw_device", "qsv=qs@va",
                 "-filter_hw_device", "qs"], ",format=nv12,hwupload=extra_hw_frames=64", "qsv", "/dev/dri/renderD128")
    seen_cmds = []

    def fake_run(cmd, **kw):
        seen_cmds.append(cmd)
        return type("P", (), {"returncode": 0, "stderr": b""})()

    monkeypatch.setattr(H.subprocess, "run", fake_run)
    ok_va, _ = H.try_encode("ffmpeg", H.as_hevc(va), ten_bit=True)
    ok_qsv, _ = H.try_encode("ffmpeg", H.as_hevc(qsv), ten_bit=True)
    assert ok_va and ok_qsv
    assert seen_cmds[0][seen_cmds[0].index("-vf") + 1] == "format=p010le,hwupload"
    assert seen_cmds[1][seen_cmds[1].index("-vf") + 1] == "format=p010le,hwupload=extra_hw_frames=64"
    # CPU-decoded 10-bit HDR encode on VA-API also appends p010 hwupload tail
    p_hdr = T.plan("hevc", "aac", hdr="HDR10", height=2160, hevc=True, ten_bit=True, show_hdr=True,
                   codec_facts={"bit_depth": 10, "pix_fmt": "yuv420p10le"})
    cmd_cpu_dec = T.command("ffmpeg", "/m/hdr.mkv", p_hdr.cpu_decoded(), 0, va, can_tonemap=True)
    assert "format=p010le,hwupload" in cmd_cpu_dec[cmd_cpu_dec.index("-vf") + 1]
    # hevc_support gates ten_bit on the 10-bit test encode passing
    H.forget()
    assert H.hevc_support("ffmpeg", va, tester=lambda ff, e, ten=False: (not ten, "no p010")) == (True, False)
    H.forget()
    assert H.hevc_support("ffmpeg", va, tester=lambda ff, e, ten=False: (True, "")) == (True, True)
