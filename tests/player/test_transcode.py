"""the player's transcoder: copy what a browser plays, convert the rest,
from any start, on the best encoder that works, and always let ffmpeg go."""

from __future__ import annotations

import json

import pytest
from flask import Flask

from core.player import transcode as T
from core.player.playable import Source


def test_plan_copies_what_plays_and_converts_the_rest():
    ac3 = T.plan("h264", "ac3")
    assert (ac3.copy_video, ac3.copy_audio, ac3.needed) == (True, False, True)
    assert ac3.reasons == ["AC3 audio to AAC"]
    hevc = T.plan("hevc", "aac")
    assert (hevc.copy_video, hevc.copy_audio) == (False, True)
    assert T.plan("h264", "aac").needed is False
    # unknown converts: a guess that fails is a silent picture
    assert T.plan(None, None).copy_audio is False


def test_a_smaller_quality_shrinks_and_hdr_is_tonemapped():
    small = T.plan("h264", "aac", quality="720p", height=1080)
    assert small.copy_video is False and small.reasons == ["H264 video to H.264 at 720p"]
    # already that small: nothing to shrink
    assert T.plan("h264", "aac", quality="720p", height=480).copy_video is True
    assert T.plan("hevc", "aac", hdr="HDR10").tonemap is True
    assert T.plan("h264", "aac", hdr="HDR10").tonemap is False  # copied: left alone
    assert T.plan("h264", "aac", quality="8k").quality == "original"


def test_can_tonemap_needs_both_filters(monkeypatch):
    """zscale alone can read the HDR picture but not map it: the gate is
    both filters, the way chapter thumbs always asked"""
    have = {"zscale": True, "tonemap": False}
    monkeypatch.setattr(T, "has_filter", lambda ff, name: have[name])
    assert T.can_tonemap("ffmpeg") is False
    have["tonemap"] = True
    assert T.can_tonemap("ffmpeg") is True
    have["zscale"] = False
    assert T.can_tonemap("ffmpeg") is False


def test_has_filter_probes_once_and_never_caches_a_transient_failure(monkeypatch):
    """can_tonemap asks for zscale and tonemap in one ffmpeg -filters call,
    and a timed-out or failing probe must not poison the cache forever"""
    import subprocess
    monkeypatch.setattr(T, "_filters", {})
    monkeypatch.setattr(T, "_filter_sets", {})
    calls = []

    class Done:
        def __init__(self, rc, out):
            self.returncode, self.stdout = rc, out

    mode = {"state": "timeout"}

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if mode["state"] == "timeout":
            raise subprocess.TimeoutExpired("ffmpeg", 20)
        if mode["state"] == "fail":
            return Done(1, "")
        return Done(0, " .. zscale V->V scale\n .. tonemap V->V map\n")

    monkeypatch.setattr(T.subprocess, "run", fake_run)
    assert T.can_tonemap("/fake/ff") is False
    mode["state"] = "fail"
    assert T.can_tonemap("/fake/ff") is False
    assert T._filters == {} and T._filter_sets == {}
    mode["state"] = "ok"
    calls.clear()
    assert T.can_tonemap("/fake/ff") is True
    assert len(calls) == 1  # both zscale and tonemap answered from one call
    assert T.has_filter("/fake/ff", "scale") is False
    assert len(calls) == 1


def test_for_h264_and_plan_for_honor_can_tonemap(monkeypatch):
    """derived H.264 plans and _plan_for both keep tonemap honest when ffmpeg
    lacks zscale/tonemap"""
    import api.player_stream as PS
    hevc_hdr = T.plan("hevc", "aac", height=2160, hdr="HDR10", hevc=True, ten_bit=True, show_hdr=True)
    assert hevc_hdr.keep_hdr is True and hevc_hdr.tonemap is False
    h264_no = hevc_hdr.for_h264(can_tonemap=False)
    assert h264_no.tonemap is False
    assert "HDR not tone mapped (this ffmpeg can't)" in h264_no.reasons
    h264_yes = hevc_hdr.for_h264(can_tonemap=True)
    assert h264_yes.tonemap is True
    # _plan_for wires T.can_tonemap(ffmpeg) into T.plan
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "can_tonemap", lambda ff: False)
    monkeypatch.setattr(PS, "_video_facts", lambda s: {})
    src = Source("file", "video/x-matroska", path="/hdr.mkv", duration=120.0, extra={},
                 private={"video_codec": "hevc", "audio_codec": "aac", "height": 2160, "dynamic_range": "HDR10"})
    p = PS._plan_for(src, "original")
    assert p.tonemap is False and "HDR not tone mapped (this ffmpeg can't)" in p.reasons


def test_a_plan_that_cannot_tonemap_says_so():
    """the plan's tonemap means the mapping will really run: without the
    filters the picture still converts, and the plan (and what the player
    is told) says it went unmapped"""
    p = T.plan("hevc", "aac", hdr="HDR10", can_tonemap=False)
    assert p.tonemap is False
    assert "HDR not tone mapped (this ffmpeg can't)" in p.reasons
    assert p.public()["tonemap"] is False
    assert "HDR not tone mapped (this ffmpeg can't)" in p.public()["reasons"]
    mapped = T.plan("hevc", "aac", hdr="HDR10")
    assert mapped.tonemap is True
    assert not any("not tone mapped" in r for r in mapped.reasons)
    # a copied HDR picture is left alone either way: nothing to confess
    copied = T.plan("h264", "aac", hdr="HDR10", can_tonemap=False)
    assert copied.tonemap is False
    assert not any("not tone mapped" in r for r in copied.reasons)


def test_the_command():
    cpu = ("libx264", "CPU", [], "")
    copy = T.command("ffmpeg", "/m/a.mkv", T.plan("h264", "ac3"), 0, cpu)
    assert copy == ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", "/m/a.mkv",
                    "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-ac", "2",
                    "-movflags", "frag_keyframe+empty_moov+default_base_moof+delay_moov", "-f", "mp4", "pipe:1"]
    from core.player import hwaccel
    threads = str(hwaccel.cpu_threads())
    seek = T.command("ffmpeg", "/m/a.mkv", T.plan("hevc", "aac", quality="720p"), 754.5, cpu)
    assert seek == ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", "754.500",
                    "-i", "/m/a.mkv", "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
                    "-vf", "scale=-2:'min(720,ih)',format=yuv420p", "-c:v", "libx264",
                    "-threads", threads,
                    "-preset", "veryfast", "-crf", "21", "-profile:v", "high", "-maxrate", "4M", "-bufsize", "8000k",
                    "-g", "240", "-force_key_frames", "expr:gte(t,n_forced*2)", "-sc_threshold", "0", "-c:a", "copy",
                    "-movflags", "frag_keyframe+empty_moov+default_base_moof+delay_moov", "-f", "mp4", "pipe:1"]
    hdr = T.plan("hevc", "aac", hdr="HDR10")
    mapped = T.command("ffmpeg", "x", hdr, 0, cpu, can_tonemap=True)
    assert "tonemap" in mapped[mapped.index("-vf") + 1]
    # no zscale in this ffmpeg: it still plays, untouched
    assert "tonemap" not in " ".join(T.command("ffmpeg", "x", hdr, 0, cpu, can_tonemap=False))
    # an old-style VA-API tuple gets the backend's own device setup and the GPU scaler
    gpu = ("h264_vaapi", "VA-API GPU", ["-vaapi_device", "/dev/dri/renderD129"], ",format=nv12,hwupload")
    vaapi = T.command("ffmpeg", "x", T.plan("hevc", "aac"), 0, gpu)
    assert vaapi[:vaapi.index("-i")] == [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-init_hw_device", "vaapi=va:/dev/dri/renderD129", "-filter_hw_device", "va",
        "-hwaccel", "vaapi", "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi"]
    assert vaapi[vaapi.index("-vf") + 1] == "scale_vaapi=w=-2:h='min(1080,ih)':format=nv12"


def test_the_first_working_encoder_wins_and_cpu_is_the_floor(monkeypatch):
    from core.player import hwaccel
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 3, "gpu": "auto", "device": "auto"})
    monkeypatch.setattr(hwaccel.sys, "platform", "linux")
    monkeypatch.setattr(hwaccel, "render_devices", lambda: ["/dev/dri/renderD128"])
    hwaccel.forget()
    monkeypatch.setattr(hwaccel, "try_encode", lambda ff, enc: (enc.key == "qsv", "no"))
    assert T.encoder("ffmpeg")[0] == "h264_qsv"
    hwaccel.forget()
    monkeypatch.setattr(hwaccel, "try_encode", lambda ff, enc: (False, "no device"))
    assert T.encoder("ffmpeg")[0] == "libx264"
    hwaccel.forget()


# ── the plan: 10-bit h264 and a bitrate ceiling on copies ───────────────

def test_a_copy_over_the_quality_bitrate_is_converted_down_to_it():
    big = {"bitrate_kbps": 30_000}
    p = T.plan("h264", "aac", quality="1080p", height=1080, codec_facts=big)
    assert p.copy_video is False
    assert p.reasons == ["H264 video to H.264 at 1080p (the source's 30 Mbps is over 8 Mbps)"]
    # under the ceiling: copied as before
    assert T.plan("h264", "aac", quality="1080p", height=1080, codec_facts={"bitrate_kbps": 6_000}).copy_video
    # original has no ceiling
    assert T.plan("h264", "aac", quality="original", height=1080, codec_facts=big).copy_video
    # a 720p source at 720p (no shrink) still gets the 4M ceiling
    assert not T.plan("h264", "aac", quality="720p", height=720, codec_facts={"bitrate_kbps": 9_000}).copy_video
    # and the conversion it gets is capped
    cmd = T.command("ffmpeg", "x", p, 0)
    assert cmd[cmd.index("-maxrate") + 1] == "8M"


def test_h264_only_a_pc_decodes_is_converted():
    ten = T.plan("h264", "aac", codec_facts={"bit_depth": 10})
    assert ten.copy_video is False and ten.reasons == ["10-bit H.264 to 8-bit H.264"]
    assert ten.src_bit_depth == 10
    # the profile alone says so when the depth isn't known
    assert not T.plan("h264", "aac", codec_facts={"profile": "High 10"}).copy_video
    assert T.plan("h264", "aac", codec_facts={"profile": "High 4:4:4 Predictive"}).reasons == [
        "4:4:4 H.264 to 4:2:0 H.264"]
    assert T.plan("h264", "aac", codec_facts={"pix_fmt": "yuv422p"}).reasons == ["4:2:2 H.264 to 4:2:0 H.264"]
    assert T.plan("h264", "aac", codec_facts={"pix_fmt": "gbrp"}).reasons == ["4:4:4 H.264 to 4:2:0 H.264"]
    assert T.plan("h264", "aac", codec_facts={"pix_fmt": "p210le"}).reasons == ["4:2:2 H.264 to 4:2:0 H.264"]
    assert T.plan("h264", "aac", codec_facts={"pix_fmt": "yuv422p"}).deep is True
    # 8-bit high profile plays
    assert T.plan("h264", "aac", codec_facts={"bit_depth": 8, "profile": "High"}).copy_video
    assert T.plan("h264", "aac", codec_facts={"bit_depth": 8, "profile": "High"}).deep is False
    # hevc 10-bit isn't h264's business: the codec table decides
    assert T.plan("hevc", "aac", codec_facts={"bit_depth": 10}).reasons == ["HEVC video to H.264"]


def test_a_chromecast_plan_copies_what_it_plays():
    cast = ({"h264"}, {"aac", "mp3"})
    ok = T.plan("h264", "aac", quality="cast", height=1080, copyable=cast)
    assert ok.needed is False
    vp9 = T.plan("vp9", "opus", quality="cast", height=1080, copyable=cast)
    assert (vp9.copy_video, vp9.copy_audio) == (False, False)
    # 4k h264 comes down to 1080p, HDR is tone mapped
    uhd = T.plan("hevc", "eac3", quality="cast", height=2160, hdr="HDR10", copyable=cast)
    assert uhd.tonemap and uhd.reasons[0] == "HEVC video to H.264 at 1080p"
    assert T.plan("h264", "aac", quality="cast", height=2160, copyable=cast).copy_video is False
    # a cast of a file with no height on record copies it; a picked quality still shrinks
    assert T.plan("h264", "aac", quality="cast", height=None, copyable=cast).copy_video
    assert not T.plan("h264", "aac", quality="720p", height=None).copy_video
    # hi10p on a chromecast: converted
    assert not T.plan("h264", "aac", quality="cast", height=1080, copyable=cast,
                      codec_facts={"bit_depth": 10}).copy_video


class FakeProc:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.killed = False
        self.returncode = None

        class Out:
            def read(_, n):
                return self.chunks.pop(0) if self.chunks else b""

        class Err:
            def read(_):
                return b""

        self.stdout, self.stderr = Out(), Err()

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def test_slots_are_freed_whether_the_viewer_watches_or_leaves(monkeypatch):
    procs = []
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T.subprocess, "Popen", lambda *a, **k: procs.append(FakeProc([b"ab", b"cd"])) or procs[-1])
    run = T.stream(["ffmpeg"])
    with pytest.raises(T.Busy):
        T.stream(["ffmpeg"])
    # left before the first byte: close still kills it and frees the slot
    run.close()
    assert procs[0].killed
    watched = T.stream(["ffmpeg"])
    assert b"".join(watched) == b"abcd"
    T.stream(["ffmpeg"]).close()  # the slot came back after the end


def test_a_screen_runs_one_conversion_and_hopping_frees_the_last(monkeypatch):
    """channel hopping on one screen filled every slot and the next channel
    came up black (503, nov 21 2026). a screen's new conversion stops its
    last; another screen's keeps running"""
    procs = []
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(2))
    monkeypatch.setattr(T, "_owners", {})
    monkeypatch.setattr(T.subprocess, "Popen", lambda *a, **k: procs.append(FakeProc([b"ab"])) or procs[-1])
    tv = T.stream(["ffmpeg"], owner="1:tv")
    T.stream(["ffmpeg"], owner="1:phone")
    for _ in range(5):  # hop, hop, hop: never busy
        tv = T.stream(["ffmpeg"], owner="1:tv")
    assert [p.killed for p in procs] == [True, False, True, True, True, True, False]
    # with no owner, the old rule: busy when full
    with pytest.raises(T.Busy):
        T.stream(["ffmpeg"])
    tv.close()
    assert T._owners.keys() == {"1:phone"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    import api.player_stream as S
    import core.player.playable as P
    sources = {
        "ac3": Source("file", "video/x-matroska", path=str(tmp_path / "a.mkv"), duration=100.0,
                      verdict={"verdict": "no", "reasons": ["ac3"]}, extra={"file_id": 7},
                      private={"video_codec": "h264", "audio_codec": "ac3", "height": 1080}),
        "fine": Source("file", "video/mp4", path=str(tmp_path / "b.mp4"), duration=100.0,
                       verdict={"verdict": "yes"}, extra={"file_id": 8},
                       private={"video_codec": "h264", "audio_codec": "aac", "height": 1080}),
    }
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: sources[i])
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("h264_nvenc", "NVIDIA GPU", [], ""))
    monkeypatch.setattr(T, "has_filter", lambda ff, name: True)
    app = Flask(__name__)
    app.register_blueprint(S.create_blueprint())
    return app.test_client()


def test_playable_offers_the_converted_stream_only_when_needed(client):
    body = client.get("/api/player/playable/movie/ac3").get_json()
    assert body["url"] == "/api/player/transcode/movie/ac3?q=original&part=7"
    assert body["transcode"] == {"video": "copy", "audio": "aac", "reasons": ["AC3 audio to AAC"],
                                 "quality": "original", "tonemap": False, "encoder": None,
                                 "hdr": False, "height": 1080}
    fine = client.get("/api/player/playable/movie/fine").get_json()
    assert "transcode" not in fine and fine["url"].startswith("/api/player/stream/")
    assert fine["fallback_url"] == "/api/player/transcode/movie/fine?q=original&part=8"
    smaller = client.get("/api/player/playable/movie/fine?q=480p").get_json()
    assert smaller["transcode"]["encoder"] == "NVIDIA GPU" and "q=480p" in smaller["url"]


def test_transcode_streams_and_says_when_it_is_full(client, monkeypatch):
    seen = []
    monkeypatch.setattr(T, "stream", lambda job, owner=None, preview=False: seen.append(job.cmd) or iter([b"mp4"]))
    res = client.get("/api/player/transcode/movie/ac3?t=90&q=original")
    assert res.status_code == 200 and res.data == b"mp4" and res.mimetype == "video/mp4"
    assert seen[0][seen[0].index("-ss") + 1] == "90.000"

    def busy(cmd, owner=None, preview=False):
        raise T.Busy()

    monkeypatch.setattr(T, "stream", busy)
    full = client.get("/api/player/transcode/movie/ac3")
    assert full.status_code == 503 and json.loads(full.data)["error"] == "busy"
    assert client.get("/api/player/transcode/track/ac3").status_code == 400


def test_the_seek_lands_on_the_keyframe_before(monkeypatch):
    assert T.parse_keyframes("0.000000\n2.002000,\nnope\n4.004000\n") == [0.0, 2.002, 4.004]
    assert T.ffprobe_for("C:/ff/bin/ffmpeg.EXE").endswith("ffprobe.exe")
    assert T.ffprobe_for("ffmpeg") == "ffprobe"

    class Done:
        stdout = "120.0\n122.0\n122.4\n130.0\n"

    monkeypatch.setattr(T.subprocess, "run", lambda *a, **k: Done())
    # 123.5: the keyframe at 122.0 starts it; ffmpeg seeks a bit past, under halfway to 122.4
    assert T.seek_point("ffprobe", "x", 121.0) == (120.0, 120.3)
    start, seek = T.seek_point("ffprobe", "x", 122.2)
    assert start == 122.0 and seek == pytest.approx(122.2)
    assert T.seek_point("ffprobe", "x", 0) == (0.0, 0.0)

    def broken(*a, **k):
        raise OSError("no ffprobe")

    monkeypatch.setattr(T.subprocess, "run", broken)
    assert T.seek_point("ffprobe", "x", 50.0) == (50.0, 50.0)


def test_start_snaps_only_when_the_video_is_copied(client, monkeypatch):
    monkeypatch.setattr(T, "seek_point", lambda probe, src, t: (118.0, 118.3))
    body = client.get("/api/player/transcode/movie/ac3/start?t=121").get_json()
    assert (body["start"], body["seek"]) == (118.0, 118.3)
    # converting the video starts frame exact
    fine = client.get("/api/player/transcode/movie/fine/start?t=121&q=480p").get_json()
    assert (fine["start"], fine["seek"]) == (121.0, 121.0)


def test_another_audio_track_or_burned_subtitles_always_convert(client, monkeypatch):
    import api.player_tracks as R
    tracks = {"audio": [{"codec": "aac"}, {"codec": "ac3"}],
              "subtitles": [{"external": False, "kind": "image", "codec": "hdmv_pgs_subtitle"}]}
    monkeypatch.setattr(R, "source_tracks", lambda s: (tracks, "x", "ffmpeg", "k"))
    jp = client.get("/api/player/playable/movie/fine?audio=1").get_json()
    assert jp["url"].endswith("&audio=1") and jp["transcode"]["audio"] == "aac"
    assert jp["transcode"]["reasons"] == ["AC3 audio to AAC"]
    burned = client.get("/api/player/playable/movie/fine?burn=0").get_json()
    assert burned["url"].endswith("&burn=0") and burned["transcode"]["video"] == "h264"


def test_audio_sync_moves_the_sound():
    cpu = ("libx264", "CPU", [], "")
    p = T.plan("h264", "aac", delay_ms=250)
    assert p.copy_video and "sound moved later by 250 ms" in p.reasons
    cmd = T.command("ffmpeg", "x.mkv", p, 60, cpu)
    # the sound itself moves (a timestamp shift would be undone by the muxer)
    assert cmd[cmd.index("-af") + 1] == "adelay=250:all=1"
    assert cmd[cmd.index("-c:a") + 1] == "aac" and cmd[cmd.index("-c:v") + 1] == "copy"
    early = T.command("ffmpeg", "x.mkv", T.plan("h264", "aac", delay_ms=-400), 0, cpu)
    assert early[early.index("-af") + 1] == "atrim=start=0.400,asetpts=PTS-STARTPTS"
    assert T.plan("h264", "aac", delay_ms=-999_999).delay_ms == -10_000


def test_audio_sync_always_converts(client):
    body = client.get("/api/player/playable/movie/fine?delay=-300").get_json()
    assert body["url"].endswith("&delay=-300") and "sound moved earlier by 300 ms" in body["transcode"]["reasons"]


def test_a_noisy_ffmpeg_does_not_stall(tmp_path):
    """stderr was a pipe nobody read until the end: past the pipe's buffer
    (4 KB on windows, 64 KB on linux) ffmpeg blocked writing its log and the
    viewer's stream froze while it held a slot."""
    import sys
    import threading

    from core.player import transcode as tc

    script = ("import sys; sys.stderr.write('frame= warn ' * 60000); sys.stderr.flush(); "
              "sys.stdout.write('done'); sys.stdout.flush()")
    out = []

    def run():
        body = tc.stream([sys.executable, "-c", script])
        out.append(b"".join(body))

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout=20)
    assert out == [b"done"]


def test_an_admin_stop_ends_the_screen_conversion(monkeypatch):
    procs = []
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(2))
    monkeypatch.setattr(T, "_owners", {})
    monkeypatch.setattr(T.subprocess, "Popen", lambda *a, **k: procs.append(FakeProc([b"ab"])) or procs[-1])
    T.stream(["ffmpeg"], owner="1:tv")
    T.stream(["ffmpeg"], owner="1:phone")
    assert T.stop_owner("1:tv") is True and T.stop_owner("1:tv") is False
    assert [p.killed for p in procs] == [True, False] and T._owners.keys() == {"1:phone"}


def test_a_stopped_screen_item_is_not_served_for_a_while(client, monkeypatch):
    """an admin stopped this profile on this film (server activity): asking
    again for it is refused, with the admin's words; other films still play"""
    from core.player import presence
    monkeypatch.setattr("core.profile_context.get_current_profile_id", lambda: 1)
    monkeypatch.setattr(T, "stream", lambda cmd, owner=None, preview=False: iter([b"mp4"]))
    presence._sessions.clear()
    presence._stops.clear()
    presence.beat(1, {"session": "tv", "item_type": "movie", "item_id": "ac3", "position": 1, "duration": 100,
                      "playing": True})
    presence.order_stop(1, "tv", "Bedtime")
    try:
        for url in ("/api/player/playable/movie/ac3", "/api/player/stream/movie/ac3",
                    "/api/player/transcode/movie/ac3"):
            res = client.get(url)
            assert res.status_code == 403, url
            assert res.get_json() == {"success": False, "error": "stopped", "message": "Bedtime"}
        assert client.get("/api/player/playable/movie/fine").status_code == 200
    finally:
        presence._sessions.clear()
        presence._stops.clear()


# ── a GPU that fails before the first byte: the CPU's turn ──────────────

class DeadProc(FakeProc):
    """a GPU ffmpeg that wrote nothing and exited with an error"""

    def __init__(self):
        super().__init__([])
        self.returncode = 1


def _gpu_job(cmd=("gpu",), hw_decode=None):
    from core.player import hwaccel
    return T.Job(cmd=list(cmd), enc=hwaccel.make("nvenc"), hw_decode=hw_decode, cpu_cmd=["cpu"], ffmpeg="ffmpeg")


def test_a_gpu_job_that_dies_first_runs_again_on_the_cpu(monkeypatch):
    from core.player import hwaccel
    started, marked = [], []
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T, "_owners", {})

    def popen(argv, **k):
        started.append(argv[0])
        return DeadProc() if argv[0] == "gpu" else FakeProc([b"cpu-bytes"])

    monkeypatch.setattr(T.subprocess, "Popen", popen)
    monkeypatch.setattr(hwaccel, "mark_failed",
                        lambda ff, enc, dec, reason, tester=None: marked.append((enc.key, dec)) or "NVIDIA GPU fell over")
    run = T.stream(_gpu_job(hw_decode=("h264", 10)), owner="1:tv")
    assert T.running("1:tv") == {"encoder": "NVIDIA GPU", "hw_decode": True, "fell_back": None}
    assert b"".join(run) == b"cpu-bytes"
    assert started == ["gpu", "cpu"] and marked == [("nvenc", ("h264", 10))]
    # the slot it held is free again, once
    T.stream(["x"]).close()


def test_the_cpu_retry_shows_in_server_activity(monkeypatch):
    from core.player import hwaccel
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T, "_owners", {})
    monkeypatch.setattr(T.subprocess, "Popen",
                        lambda argv, **k: DeadProc() if argv[0] == "gpu" else FakeProc([b"a", b"b"]))
    monkeypatch.setattr(hwaccel, "mark_failed", lambda *a, **k: "NVIDIA GPU stopped working")
    run = T.stream(_gpu_job(), owner="1:tv")
    assert next(run) == b"ab"
    assert T.running("1:tv") == {"encoder": "CPU", "hw_decode": False, "fell_back": "NVIDIA GPU stopped working"}
    from core.server_activity import soulsync as A
    got = A._transcoder({"transcode": {"video": "h264", "audio": "copy", "encoder": "NVIDIA GPU"}},
                        "transcode", "1:tv")
    assert got["hw"] is False and got["fell_back"] == "NVIDIA GPU stopped working"
    run.close()


def test_a_file_that_fails_on_the_cpu_too_is_not_blamed_on_the_gpu(monkeypatch):
    from core.player import hwaccel
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T, "_owners", {})
    started = []
    monkeypatch.setattr(T.subprocess, "Popen", lambda argv, **k: started.append(argv[0]) or DeadProc())
    monkeypatch.setattr(hwaccel, "mark_failed", lambda *a, **k: pytest.fail("the GPU isn't to blame"))
    assert b"".join(T.stream(_gpu_job())) == b""
    assert started == ["gpu", "cpu"]


def test_no_retry_once_bytes_went_out_or_on_the_cpu(monkeypatch):
    from core.player import hwaccel
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(2))
    monkeypatch.setattr(T, "_owners", {})
    monkeypatch.setattr(hwaccel, "mark_failed", lambda *a, **k: pytest.fail("no retry expected"))
    big = b"x" * T.PRIME_BYTES

    class LateDeath(FakeProc):
        def __init__(self):
            super().__init__([big])
            self.returncode = 1

    monkeypatch.setattr(T.subprocess, "Popen", lambda argv, **k: LateDeath())
    assert b"".join(T.stream(_gpu_job())) == big
    # a CPU job that fails just ends
    monkeypatch.setattr(T.subprocess, "Popen", lambda argv, **k: DeadProc())
    assert b"".join(T.stream(T.Job(cmd=["cpu"]))) == b""


def test_the_admin_slots_setting_is_the_limit(monkeypatch):
    from core.player import hwaccel
    monkeypatch.setattr(T, "_slots", T._Slots())
    monkeypatch.setattr(T, "_owners", {})
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 1, "gpu": "auto", "device": "auto"})
    monkeypatch.setattr(T.subprocess, "Popen", lambda *a, **k: FakeProc([b"ab"]))
    first = T.stream(["ffmpeg"])
    with pytest.raises(T.Busy):
        T.stream(["ffmpeg"])
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 2, "gpu": "auto", "device": "auto"})
    T.stream(["ffmpeg"]).close()  # raised without a restart
    first.close()
    assert T._slots.in_use == 0


def test_interlaced_video_is_deinterlaced_not_copied():
    # a 1080i hdtv recording copied into the converter's mp4 stuttered on a
    # shield (frames dropped, sound fine); the file played direct was fine
    cpu = ("libx264", "CPU", [], "")
    i = T.plan("h264", "ac3", codec_facts={"interlaced": True})
    assert (i.copy_video, i.copy_audio, i.deinterlace) == (False, False, True)
    assert i.reasons == ["interlaced video deinterlaced", "AC3 audio to AAC"]
    vf = T.command("ffmpeg", "x.mkv", i, 0, cpu)
    assert vf[vf.index("-vf") + 1].startswith("bwdif=mode=send_field:deint=interlaced,scale=")
    # a gpu encode still deinterlaces: the frames come back to the cpu for it
    from core.player import hwaccel
    job = T.build("ffmpeg", "x.mkv", i, 0, hwaccel.make("nvenc"))
    assert "bwdif=mode=send_field:deint=interlaced" in " ".join(job.cmd)
    # progressive is copied as before, and never deinterlaced
    p = T.plan("h264", "ac3", codec_facts={"interlaced": False})
    assert (p.copy_video, p.deinterlace) == (True, False)
    assert "bwdif" not in " ".join(T.command("ffmpeg", "x", T.plan("hevc", "aac"), 0, cpu))
    # a shrink still says why it shrinks, and still deinterlaces
    small = T.plan("h264", "aac", quality="720p", height=1080, codec_facts={"interlaced": True})
    assert small.deinterlace and small.reasons == ["H264 video to H.264 at 720p"]


def test_a_converting_plan_with_interlaced_facts_deinterlaces():
    # a broadcast mpeg-2 picture converts whatever the client is: with its
    # facts in hand the plan deinterlaces, and the picture's pixel format
    # rides along for the decode checks
    p = T.plan("mpeg2video", "mp2", codec_facts={"interlaced": True, "pix_fmt": "yuv420p",
                                                 "bit_depth": 8, "codec": "mpeg2video"})
    assert p.copy_video is False and p.deinterlace is True
    assert p.src_pix_fmt == "yuv420p"
    cpu = ("libx264", "CPU", [], "")
    assert "bwdif" in " ".join(T.command("ffmpeg", "x.mpg", p, 0, cpu))


# ── §7: a file's facts reach every plan; a relay's gate is unchanged ────

def _facts_probe(**video):
    """a parsed probe whose picture is an interlaced broadcast stream"""
    from core.player import tracks as K
    st = {"codec_type": "video", "codec_name": "mpeg2video", "field_order": "tt",
          "pix_fmt": "yuv420p", "bits_per_raw_sample": "8", "width": 1920, "height": 1080}
    st.update(video)
    return K.parse_probe({"streams": [st, {"codec_type": "audio", "codec_name": "mp2"}],
                          "format": {"format_name": "mpegts", "bit_rate": "8000000"}})


def test_offer_transcode_drops_invalid_burn_and_routes_deep_h264_to_converter(client, monkeypatch):
    import api.player_stream as PS
    import api.player_tracks as R
    tracks = {"audio": [{"codec": "aac"}],
              "subtitles": [{"external": False, "kind": "text", "codec": "subrip"}]}
    monkeypatch.setattr(R, "source_tracks", lambda s: (tracks, "x", "ffmpeg", "k"))
    monkeypatch.setattr(PS, "_video_facts", lambda s: {})
    # invalid burn on a direct-playable file: burn is dropped, never leaks into
    # the fallback url, and the file still direct-plays
    dropped = client.get("/api/player/playable/movie/fine?burn=0").get_json()
    assert dropped["url"].startswith("/api/player/stream/")
    assert "burn=" not in dropped["fallback_url"]
    # invalid burn on a converting file: url omits &burn=0 and reasons confess
    dropped_conv = client.get("/api/player/playable/movie/ac3?burn=0").get_json()
    assert dropped_conv["url"].startswith("/api/player/transcode/")
    assert "burn=" not in dropped_conv["url"]
    assert "subtitle burn ignored: not an embedded picture subtitle" in dropped_conv["transcode"]["reasons"]
    # Hi10P / 4:2:2 H.264 in an mp4 (verdict "yes"): browsers show a black screen
    # without an error event, so playable routes it straight to the converter
    monkeypatch.setattr(PS, "_video_facts", lambda s: {"codec": "h264", "bit_depth": 10, "pix_fmt": "yuv420p10le"})
    hi10 = client.get("/api/player/playable/movie/fine").get_json()
    assert hi10["url"].startswith("/api/player/transcode/")
    assert hi10["transcode"]["video"] == "h264"
    assert hi10["transcode"]["reasons"] == ["10-bit H.264 to 8-bit H.264"]


def test_burn_runs_deinterlace_and_tonemap_before_overlay():
    """progressive SDR picture subtitles must be overlaid AFTER bwdif and HDR
    tone mapping, never fed through them"""
    cpu = ("libx264", "CPU", [], "")
    p_int = T.plan("mpeg2video", "mp2", burn=0, codec_facts={"interlaced": True})
    cmd_int = T.command("ffmpeg", "x.mpg", p_int, 0, cpu)
    g_int = cmd_int[cmd_int.index("-filter_complex") + 1]
    assert g_int.startswith("[0:v:0]bwdif=mode=send_field:deint=interlaced[vpre];[vpre][0:s:0]overlay=eof_action=pass,")
    assert g_int.endswith("[v]")
    p_hdr = T.plan("hevc", "aac", hdr="HDR10", burn=1)
    cmd_hdr = T.command("ffmpeg", "x.mkv", p_hdr, 0, cpu, can_tonemap=True)
    g_hdr = cmd_hdr[cmd_hdr.index("-filter_complex") + 1]
    assert g_hdr.index("tonemap=hable") < g_hdr.index("overlay")
    assert "[vpre][0:s:1]overlay=eof_action=pass," in g_hdr
    p_both = T.plan("hevc", "aac", hdr="HDR10", burn=0, codec_facts={"interlaced": True})
    cmd_both = T.command("ffmpeg", "x.mkv", p_both, 0, cpu, can_tonemap=True)
    g_both = cmd_both[cmd_both.index("-filter_complex") + 1]
    assert g_both.index("bwdif") < g_both.index("tonemap=hable") < g_both.index("overlay")


def test_saving_song_cache_alone_does_not_wipe_gpu_state(monkeypatch):
    import api.player_stream as PS
    from core.player import hwaccel, song_convert as SC
    saved_gpu = []
    saved_song = []
    monkeypatch.setattr(hwaccel, "save_settings", lambda changes: saved_gpu.append(changes) or {})
    monkeypatch.setattr(hwaccel, "status", lambda ff: {"slots": 3})
    monkeypatch.setattr(SC, "save_cap_gb", lambda gb: saved_song.append(gb))
    monkeypatch.setattr(SC, "usage", lambda: {"cap_gb": 2})
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)
    app = Flask(__name__)
    app.register_blueprint(PS.create_blueprint())
    res = app.test_client().put("/api/player/converting/settings", json={"song_cache_gb": 2})
    assert res.status_code == 200
    assert saved_song == [2] and saved_gpu == []
    res2 = app.test_client().put("/api/player/converting/settings", json={"slots": 4, "four_k": "allow"})
    assert res2.status_code == 200
    assert saved_gpu == [{"slots": 4, "four_k": "allow"}]  # single call, not two


def _plan_with_facts(monkeypatch, source, facts, burn=None, subs=None):
    """_plan_for with the source's probe already read, and a count of how
    often the facts were fetched: (the plan, the count)"""
    import api.player_tracks as PT
    import api.player_stream as PS
    from core.player import tracks as K
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(PT, "source_tracks",
                        lambda s: ({"audio": [{"codec": "mp2"}], "subtitles": subs or [],
                                    "chapters": []}, "/x", "ffmpeg", "k"))
    monkeypatch.setattr(PT, "source_probe",
                        lambda s: (facts, "/x", "ffmpeg", "k"))
    monkeypatch.setattr(K, "cached", lambda key: facts)
    fetched = []
    real = PS._video_facts
    monkeypatch.setattr(PS, "_video_facts", lambda s: fetched.append(1) or real(s))
    return PS._plan_for(source, "original", 0, burn), len(fetched)


def test_video_facts_does_not_scan_folder_for_sidecars(monkeypatch, tmp_path):
    """_video_facts runs on every plan (and every HLS segment): it must read
    the probe cache directly without calling tracks.sidecars / os.listdir"""
    import api.player_stream as PS
    from core.player import tracks as K
    media = tmp_path / "m.mkv"
    media.write_bytes(b"x")
    key = K.file_key(str(media), None)
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(K, "probe", lambda ff, origin, k: K._probe_cache.setdefault(k, _facts_probe()))
    monkeypatch.setattr(K, "sidecars", lambda path: pytest.fail("sidecars must not run for _video_facts"))
    src = Source("file", "video/x-matroska", path=str(media), duration=120.0, extra={},
                 private={"video_codec": "mpeg2video", "audio_codec": "mp2", "height": 1080})
    try:
        got = PS._video_facts(src)
        assert got["interlaced"] is True and got["pix_fmt"] == "yuv420p"
    finally:
        K._probe_cache.pop(key, None)


def _file_source(codec="mpeg2video"):
    return Source("file", "video/mp2t", path="/x.mpg", duration=120.0, extra={},
                  private={"video_codec": codec, "audio_codec": "mp2", "height": 1080})


def _relay_source(codec="mpeg2video"):
    return Source("relay", "video/mp2t", url="http://server/x.mpg", duration=120.0, extra={},
                  private={"video_codec": codec, "audio_codec": "mp2", "height": 1080})


def test_a_file_that_always_converts_still_gets_its_facts(monkeypatch):
    # mpeg-2 is never a copy candidate, so the old gate never fetched its
    # facts and its plans never deinterlaced. a file's facts are now
    # fetched for every plan, and the pixel format rides along
    p, fetched = _plan_with_facts(monkeypatch, _file_source(), _facts_probe())
    assert fetched == 1
    assert p.deinterlace is True and p.copy_video is False
    assert p.src_pix_fmt == "yuv420p"


def test_a_burned_in_file_gets_its_facts_too(monkeypatch):
    # a burn closed the old gate as well, so burn + interlaced lost the
    # deinterlacing. the burn names an embedded picture subtitle, so it
    # is kept — and the plan deinterlaces under it
    subs = [{"external": False, "kind": "image", "codec": "hdmv_pgs_subtitle"}]
    p, fetched = _plan_with_facts(monkeypatch, _file_source("h264"),
                                  _facts_probe(codec_name="h264"), burn=0, subs=subs)
    assert fetched == 1 and p.burn == 0
    assert p.deinterlace is True


def test_a_relayed_source_keeps_the_old_gate(monkeypatch):
    # a relayed picture is planned exactly as before: no facts fetched
    # for a plan that wouldn't have probed today (the media server's url
    # is never probed fresh for it), and a copy candidate's still fetched
    p, fetched = _plan_with_facts(monkeypatch, _relay_source(), _facts_probe())
    assert fetched == 0 and p.deinterlace is False
    p, fetched = _plan_with_facts(monkeypatch, _relay_source("h264"),
                                  _facts_probe(codec_name="h264"))
    assert fetched == 1 and p.deinterlace is True


def test_build_keeps_a_cpu_twin_only_for_gpu_jobs():
    from core.player import hwaccel
    hevc = T.plan("hevc", "aac", quality="720p")
    job = T.build("ffmpeg", "x.mkv", hevc, 30, hwaccel.make("nvenc"))
    assert job.hw_decode == ("hevc", 8) and job.label == "NVIDIA GPU"
    assert job.cpu_cmd == T.command("ffmpeg", "x.mkv", hevc, 30)
    assert "-hwaccel" not in job.cpu_cmd
    # a copied picture has nothing to fall back from
    assert T.build("ffmpeg", "x", T.plan("h264", "ac3"), 0, hwaccel.make("nvenc")).cpu_cmd is None
    assert T.build("ffmpeg", "x", hevc, 0).cpu_cmd is None


def test_mp3_is_never_copied_into_a_converted_stream():
    """an xvid .avi's mp3, copied into the converted stream, stopped the
    shield's mp3 decoder at the first packet on a guide channel. converted
    streams carry aac; a chromecast still copies the mp3 it plays"""
    xvid = T.plan("mpeg4", "mp3", height=352)
    assert (xvid.copy_video, xvid.copy_audio) == (False, False)
    assert "MP3 audio to AAC" in xvid.reasons
    assert T.plan("h264", "mp3", quality="720p", height=1080).copy_audio is False
    # aac still rides along untouched
    assert T.plan("mpeg4", "aac", height=352).copy_audio is True
    cast = ({"h264"}, {"aac", "mp3"})
    assert T.plan("h264", "mp3", quality="cast", height=720, copyable=cast).copy_audio is True


def test_a_paused_viewers_slot_goes_to_the_next_one(monkeypatch):
    """#2575: a paused browser keeps the connection open, the request thread
    sits on a full socket and close never comes. three of those and every
    conversion after was Busy until a restart. a full house now stops the one
    nobody has read from longest (past STALL_SECONDS); a run still being read
    is never touched"""
    procs = []
    clock = [1000.0]
    monkeypatch.setattr(T.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(2))
    monkeypatch.setattr(T, "_owners", {})
    monkeypatch.setattr(T.subprocess, "Popen", lambda *a, **k: procs.append(FakeProc([b"a" * T.PRIME_BYTES] * 50)) or procs[-1])
    paused = T.stream(["ffmpeg"], owner="1:tab-one")
    watching = T.stream(["ffmpeg"], owner="2:tab-two")
    next(paused)
    clock[0] += 20
    next(watching)
    # every slot taken and nobody stalled long enough yet: busy, as before
    with pytest.raises(T.Busy):
        T.stream(["ffmpeg"], owner="3:tab-three")
    clock[0] += T.STALL_SECONDS
    next(watching)                       # still being read
    third = T.stream(["ffmpeg"], owner="3:tab-three")
    assert paused.closed and procs[0].killed
    assert not watching.closed and not procs[1].killed
    assert set(T._owners) == {"2:tab-two", "3:tab-three"}
    # the paused screen's thread wakes up later: its stream just ends
    with pytest.raises(StopIteration):
        next(paused)
    third.close()
    watching.close()
    assert T._live == set()


def test_a_long_abandoned_conversion_ends_with_slots_to_spare(monkeypatch):
    procs = []
    clock = [1000.0]
    monkeypatch.setattr(T.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(3))
    monkeypatch.setattr(T.subprocess, "Popen", lambda *a, **k: procs.append(FakeProc([b"ab"])) or procs[-1])
    gone = T.stream(["ffmpeg"])
    clock[0] += T.ABANDONED_SECONDS
    assert T._reclaim() == 1 and gone.closed
    fresh = T.stream(["ffmpeg"])
    assert T._reclaim() == 0 and not fresh.closed
    fresh.close()


# ── a GPU decode that fails: the CPU decodes, the GPU still encodes ─────
# Dec 16 2026: a 4K AV1 file on a GTX 1080 (no AV1 decode) fell back to the
# whole job on the CPU: 1080p libx264 for the film, 80% of a Ryzen 3700X

def _uhd_av1():
    # a TV that doesn't play AV1 (a Shield): converted, 4K HEVC on the card
    return T.plan("av1", "aac", height=2160, hevc=True, codec_facts={"codec": "av1", "bit_depth": 8},
                  copyable=(("h264", "hevc"), ("aac",)))


def test_a_gpu_decode_job_keeps_a_cpu_decoded_twin_at_the_same_size_and_codec():
    from core.player import hwaccel
    p = _uhd_av1()
    job = T.build("ffmpeg", "x.mkv", p, 0, hwaccel.make("nvenc"), duration=12.0)
    assert job.hw_decode == ("av1", 8) and "-hwaccel" in job.cmd
    sw = job.sw_cmd
    assert "-hwaccel" not in sw
    assert sw[sw.index("-c:v") + 1] == "hevc_nvenc" and "'min(2160,ih)'" in " ".join(sw)
    assert sw[sw.index("-t") + 1] == "12.000"  # a hero preview's clip stays a clip
    # the CPU job is still the last resort, and still the clip
    assert "libx264" in job.cpu_cmd and job.cpu_cmd[job.cpu_cmd.index("-t") + 1] == "12.000"
    # no GPU decode, nothing to retry with the CPU decoding
    assert T.build("ffmpeg", "x", p, 0, hwaccel.make("nvenc")).sw_cmd is not None
    assert T.build("ffmpeg", "x", p.cpu_decoded(), 0, hwaccel.make("nvenc")).sw_cmd is None
    assert T.build("ffmpeg", "x", p, 0).sw_cmd is None


def _decode_job(hw_decode=("av1", 8)):
    from core.player import hwaccel
    return T.Job(cmd=["gpu"], enc=hwaccel.as_hevc(hwaccel.make("nvenc")), hw_decode=hw_decode,
                 cpu_cmd=["cpu"], ffmpeg="ffmpeg", sw_cmd=["sw"])


def _popen_with(said, results):
    """Popen whose GPU run writes ``said`` to stderr; results: argv[0] -> proc maker"""
    started = []

    def popen(argv, **k):
        started.append(argv[0])
        if argv[0] == "gpu" and said:
            k["stderr"].write(said.encode())
            k["stderr"].flush()
        return results.get(argv[0], lambda: FakeProc([b"ok"]))()

    return popen, started


def test_a_refused_gpu_decode_retries_with_the_cpu_decoding_and_the_gpu_encoding(monkeypatch):
    from core.player import hwaccel
    marked = []
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T, "_owners", {})
    popen, started = _popen_with("[av1 @ 0x1] Your platform doesn't support hardware accelerated AV1 decoding.",
                                 {"gpu": DeadProc, "sw": lambda: FakeProc([b"sw-bytes"])})
    monkeypatch.setattr(T.subprocess, "Popen", popen)
    monkeypatch.setattr(hwaccel, "mark_failed",
                        lambda ff, enc, dec, reason, tester=None: marked.append((enc.name, dec)) or "decode marked")
    run = T.stream(_decode_job(), owner="1:tv", preview=True)
    assert next(run) == b"sw-bytes"
    assert started == ["gpu", "sw"] and marked == [("hevc_nvenc", ("av1", 8))]
    assert T.running("1:tv") == {"encoder": "NVIDIA GPU", "hw_decode": False, "fell_back": "decode marked"}
    assert run.preview is True
    run.close()
    T.stream(["x"]).close()  # the one slot is free again


def test_a_failed_encoder_goes_straight_to_the_cpu(monkeypatch):
    from core.player import hwaccel
    marked = []
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T, "_owners", {})
    popen, started = _popen_with("[hevc_nvenc @ 0x1] OpenEncodeSessionEx failed: out of memory",
                                 {"gpu": DeadProc, "cpu": lambda: FakeProc([b"cpu-bytes"])})
    monkeypatch.setattr(T.subprocess, "Popen", popen)
    monkeypatch.setattr(hwaccel, "mark_failed",
                        lambda ff, enc, dec, reason, tester=None: marked.append(dec) or "encoder marked")
    run = T.stream(_decode_job(), owner="1:tv")
    assert b"".join(run) == b"cpu-bytes"
    assert started == ["gpu", "cpu"] and marked == [None]


def test_a_cpu_decoded_retry_that_fails_too_ends_on_the_cpu(monkeypatch):
    from core.player import hwaccel
    marked = []
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T, "_owners", {})
    popen, started = _popen_with("Hardware is lacking required capabilities",
                                 {"gpu": DeadProc, "sw": DeadProc, "cpu": lambda: FakeProc([b"cpu-bytes"])})
    monkeypatch.setattr(T.subprocess, "Popen", popen)
    monkeypatch.setattr(hwaccel, "mark_failed",
                        lambda ff, enc, dec, reason, tester=None: marked.append(dec) or "encoder marked")
    run = T.stream(_decode_job(), owner="1:tv")
    assert next(run) == b"cpu-bytes"
    assert started == ["gpu", "sw", "cpu"] and marked == [None]
    assert T.running("1:tv")["encoder"] == "CPU"
    run.close()


def test_the_cpu_decoded_retry_keeps_the_4k_pace(monkeypatch):
    monkeypatch.setattr(T, "_slots", __import__("threading").BoundedSemaphore(1))
    monkeypatch.setattr(T, "_owners", {})
    argvs = []

    def popen(argv, **k):
        argvs.append(list(argv))
        return DeadProc() if argv[0] == "gpu" else FakeProc([b"sw"])

    monkeypatch.setattr(T.subprocess, "Popen", popen)
    from core.player import hwaccel
    monkeypatch.setattr(hwaccel, "mark_failed", lambda *a, **k: "marked")
    job = _decode_job()
    job.cmd = ["gpu", "-progress", T.PROGRESS_SLOT]
    job.sw_cmd = ["sw", "-progress", T.PROGRESS_SLOT]
    job.pace = "nvenc:av1:sdr:2160"
    run = T.stream(job)
    path = run.progress_path
    assert path and argvs[0][2] == path
    assert next(run) == b"sw"
    assert argvs[1] == ["sw", "-progress", path] and run.meter is not None
    run.close()


def test_copied_hevc_gets_hvc1_tag():
    p = T.plan("hevc", "aac", copyable=({"h264", "hevc"}, {"aac"}))
    assert p.copy_video and p.copy_audio
    cmd = T.command("ffmpeg", "/m/uhd.mkv", p, 0, ("libx264", "CPU", [], ""))
    assert "-c:v" in cmd and cmd[cmd.index("-c:v") + 1] == "copy"
    assert "-tag:v" in cmd and cmd[cmd.index("-tag:v") + 1] == "hvc1"
    # H.264 copy does NOT get hvc1
    p264 = T.plan("h264", "aac")
    assert "-tag:v" not in T.command("ffmpeg", "/m/hd.mkv", p264, 0, ("libx264", "CPU", [], ""))


def test_multichannel_audio_preserved_for_tv_and_stereo_for_browser():
    # TV-class (max_audio_channels=6 or 3-tuple copyable) keeps 5.1 at 384k
    tv = T.plan("h264", "dts", audio_channels=6, copyable=({"h264"}, {"aac"}, 6))
    assert not tv.copy_audio and tv.out_channels == 6
    assert tv.public()["channels"] == 6
    tv_cmd = T.command("ffmpeg", "/m/a.mkv", tv, 0, ("libx264", "CPU", [], ""))
    assert tv_cmd[tv_cmd.index("-ac") + 1] == "6"
    assert tv_cmd[tv_cmd.index("-b:a") + 1] == T.AUDIO_SURROUND_KBPS
    # 7.1 caps at 5.1 (6 channels)
    tv71 = T.plan("h264", "truehd", audio_channels=8, max_audio_channels=6)
    assert tv71.out_channels == 6
    # Browser stays stereo at 192k
    br = T.plan("h264", "dts", audio_channels=6)
    assert br.out_channels == 2 and "channels" not in br.public()
    br_cmd = T.command("ffmpeg", "/m/a.mkv", br, 0, ("libx264", "CPU", [], ""))
    assert br_cmd[br_cmd.index("-ac") + 1] == "2"
    assert br_cmd[br_cmd.index("-b:a") + 1] == T.AUDIO_KBPS
    # Copied audio is untouched
    cp = T.plan("h264", "ac3", audio_channels=6, copyable=({"h264"}, {"ac3"}, 6))
    assert cp.copy_audio and "-ac" not in T.command("ffmpeg", "/m/a.mkv", cp, 0, ("libx264", "CPU", [], ""))


def test_seek_point_caches_keyframe_window_across_scrubbing(monkeypatch):
    T.clear_keyframe_cache()
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return type("R", (), {"stdout": "50.0\n55.0\n60.0\n65.0\n70.0\n80.0\n90.0\n120.0\n"})()

    monkeypatch.setattr(T.subprocess, "run", fake_run)
    # First seek probes once
    s1, k1 = T.seek_point("ffprobe", "/m/movie.mkv", 62.0)
    assert s1 == 60.0 and len(calls) == 1
    # Scrubbing to a DIFFERENT timestamp inside the cached window spawns NO subprocess
    s2, k2 = T.seek_point("ffprobe", "/m/movie.mkv", 71.0)
    assert s2 == 70.0 and len(calls) == 1
    # Resume at original point also hits cache
    s3, _ = T.seek_point("ffprobe", "/m/movie.mkv", 62.0)
    assert s3 == 60.0 and len(calls) == 1
    # only the seconds around it are read: a network drive took 2 to 8 seconds for four minutes
    assert _interval(calls[0]) == (57.0, 77.0)


def _interval(cmd):
    lo, hi = cmd[cmd.index("-read_intervals") + 1].split("%")
    return float(lo), float(hi)


def test_seek_point_looks_further_only_when_no_keyframe_came_before(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(_interval(cmd))
        return type("R", (), {"stdout": "205.0\n" if len(calls) == 1 else "150.0\n190.0\n205.0\n"})()

    monkeypatch.setattr(T.subprocess, "run", fake_run)
    assert T.seek_point("ffprobe", "/m/odd.mkv", 200.0)[0] == 190.0
    assert calls == [(195.0, 215.0), (140.0, 380.0)]
    # the short look is kept too, and doesn't answer for what it didn't see
    assert T.seek_point("ffprobe", "/m/odd.mkv", 201.0)[0] == 190.0 and len(calls) == 2


def test_seek_point_starts_where_asked_when_nothing_answers(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        raise T.subprocess.TimeoutExpired(cmd, 30)

    monkeypatch.setattr(T.subprocess, "run", fake_run)
    # a drive that doesn't answer isn't asked a second time
    assert T.seek_point("ffprobe", "/m/gone.mkv", 200.0) == (200.0, 200.0) and len(calls) == 1


def test_cpu_thread_budget_scales_with_slots(monkeypatch):
    from core.player import hwaccel
    monkeypatch.setattr(hwaccel.os, "cpu_count", lambda: 12)
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 1, "gpu": "off", "device": "auto", "four_k": "ask", "speed": "balanced"})
    cmd1 = T.command("ffmpeg", "/m/a.mkv", T.plan("hevc", "aac"), 0, hwaccel.CPU)
    assert cmd1[cmd1.index("-threads") + 1] == "12"
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 3, "gpu": "off", "device": "auto", "four_k": "ask", "speed": "balanced"})
    cmd3 = T.command("ffmpeg", "/m/a.mkv", T.plan("hevc", "aac"), 0, hwaccel.CPU)
    assert cmd3[cmd3.index("-threads") + 1] == "4"
