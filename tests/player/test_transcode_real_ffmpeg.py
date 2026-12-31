"""converting on real ffmpeg, and on this box's GPU when it has one.

skipped without ffmpeg; the GPU tests skip when no backend passes a test
encode. first run Nov 27 2026 on a GTX 1080 (nvenc + cuda), ffmpeg 8.0.1."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace

import pytest

from core.player import hls_cast as HLS
from core.player import hwaccel
from core.player import tracks as K
from core.player import transcode as T

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="needs ffmpeg and ffprobe")

BUSY = "testsrc2=size=1920x1080:rate=24:duration={d},noise=alls=25:allf=t+u"


def _run(cmd, timeout=300):
    return subprocess.run(cmd, capture_output=True, timeout=timeout)


def _make(path, src, *args):
    p = _run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", src,
              "-f", "lavfi", "-i", "sine=frequency=440:duration=60", "-shortest", *args, str(path)])
    if p.returncode != 0:
        pytest.skip("this ffmpeg can't make the test clip: " + p.stderr.decode("utf-8", "replace")[-200:])
    return str(path)


def _probe(path):
    out = _run([FFPROBE, "-v", "error", "-show_entries",
                "stream=codec_type,codec_name,pix_fmt,height,profile:format=bit_rate,duration",
                "-of", "json", str(path)]).stdout
    return json.loads(out)


def _video(info):
    return next(s for s in info["streams"] if s["codec_type"] == "video")


def _facts(path):
    """what the player learns from the file's header"""
    out = _run([FFPROBE, "-v", "error", "-show_entries",
                "stream=index,codec_type,codec_name,profile,pix_fmt,bits_per_raw_sample,bit_rate,height,width"
                ":format=bit_rate,duration", "-of", "json", str(path)]).stdout
    v = K.parse_probe(json.loads(out))["video"][0]
    return {"codec": v["codec"], "bit_depth": v["bit_depth"], "profile": v["profile"], "pix_fmt": v["pix_fmt"]}


def _to_file(cmd, out):
    """a player command, written to a file instead of the pipe"""
    assert cmd[-1] == "pipe:1"
    return cmd[:-1] + [str(out)]


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    d = tmp_path_factory.mktemp("clips")
    return {
        "hevc10": _make(d / "hevc10.mkv", BUSY.format(d=4), "-c:v", "libx265", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error", "-c:a", "ac3"),
        "hi10p": _make(d / "hi10p.mkv", BUSY.format(d=3), "-c:v", "libx264", "-preset", "ultrafast",
                       "-pix_fmt", "yuv420p10le", "-c:a", "aac"),
        "gop2": _make(d / "gop2.mkv", "testsrc2=size=640x360:rate=24000/1001:duration=40", "-c:v", "libx264",
                      "-preset", "ultrafast", "-g", "48", "-keyint_min", "48", "-sc_threshold", "0", "-c:a", "ac3"),
        "gop10": _make(d / "gop10.mkv", "testsrc2=size=640x360:rate=24:duration=40", "-c:v", "libx264",
                       "-preset", "ultrafast", "-g", "240", "-keyint_min", "240", "-sc_threshold", "0",
                       "-c:a", "ac3"),
        "mpeg2i": _make(d / "mpeg2i.mkv", "testsrc2=size=720x480:rate=25:duration=3,setfield=tff",
                        "-c:v", "mpeg2video", "-flags", "+ildct+ilme", "-field_order", "tt", "-c:a", "mp2"),
        "h264_422": _make(d / "h264_422.mkv", "testsrc2=size=640x360:rate=24:duration=2", "-c:v", "libx264",
                          "-preset", "ultrafast", "-pix_fmt", "yuv422p", "-c:a", "aac"),
    }


@pytest.fixture(autouse=True)
def auto_gpu(monkeypatch):
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 3, "gpu": "auto", "device": "auto"})
    hwaccel.forget()
    yield
    hwaccel.forget()


@pytest.fixture
def gpu():
    enc = hwaccel.detect(FFMPEG)
    if enc.key == "cpu":
        pytest.skip("no GPU encoder works on this box")
    return enc


# ── the CPU, everywhere ─────────────────────────────────────────────────

def test_hevc_10_bit_becomes_8_bit_h264_at_720p(clips, tmp_path):
    p = T.plan("hevc", "ac3", quality="720p", height=1080, codec_facts=_facts(clips["hevc10"]))
    out = tmp_path / "o.mp4"
    assert _run(_to_file(T.command(FFMPEG, clips["hevc10"], p, 0, hwaccel.CPU), out)).returncode == 0
    v = _video(_probe(out))
    assert (v["codec_name"], v["pix_fmt"], int(v["height"])) == ("h264", "yuv420p", 720)


def test_an_interlaced_broadcast_rip_is_deinterlaced_end_to_end(clips, tmp_path):
    """§7: an mpeg-2 broadcast recording always converts, so the old facts
    gate never fetched its facts and it was encoded with the fields woven
    in. planned through _plan_for on the real file, it deinterlaces, and
    what comes out is progressive"""
    import api.player_stream as PS
    from core.player.playable import Source
    src = Source("file", "video/x-matroska", path=clips["mpeg2i"], duration=3.0,
                 extra={}, private={"video_codec": "mpeg2video", "audio_codec": "mp2", "height": 480})
    p = PS._plan_for(src, "original")
    assert p.deinterlace is True and p.copy_video is False
    assert p.src_pix_fmt == "yuv420p"
    cmd = T.command(FFMPEG, clips["mpeg2i"], p, 0, hwaccel.CPU)
    assert "bwdif" in " ".join(cmd)
    out = tmp_path / "o.mp4"
    assert _run(_to_file(cmd, out)).returncode == 0
    info = _run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,field_order",
                 "-of", "json", str(out)]).stdout
    assert _video(json.loads(info)).get("field_order") not in ("tt", "bb", "tb", "bt")


def test_h264_422_pix_fmt_is_detected_and_converted_to_420_end_to_end(clips, tmp_path):
    """§7: pix_fmt survives tracks.parse_probe -> _video_facts -> T.plan so
    4:2:2 H.264 converts to 4:2:0 (and never requests GPU decode)"""
    import api.player_stream as PS
    from core.player.playable import Source
    src = Source("file", "video/x-matroska", path=clips["h264_422"], duration=2.0,
                 extra={}, private={"video_codec": "h264", "audio_codec": "aac", "height": 360})
    p = PS._plan_for(src, "original")
    assert p.src_pix_fmt == "yuv422p"
    assert p.copy_video is False and p.deep is True
    assert not hwaccel.can_decode("nvenc", p.src_codec, p.src_bit_depth, p.src_pix_fmt)
    out = tmp_path / "o420.mp4"
    assert _run(_to_file(T.command(FFMPEG, clips["h264_422"], p, 0, hwaccel.CPU), out)).returncode == 0
    assert _video(_probe(out))["pix_fmt"] == "yuv420p"


def _minimal_pgs_sup() -> bytes:
    """a valid 1-event Blu-ray PGS (.sup) bitmap subtitle (4x4 white square at
    t=0.1s), muxable with -c:s copy on any ffmpeg without a bitmap encoder"""
    import struct

    def seg(pts: int, kind: int, payload: bytes) -> bytes:
        return b"PG" + struct.pack(">IIBH", pts, 0, kind, len(payload)) + payload

    pcs = struct.pack(">HHBHBBBB", 720, 480, 0x10, 0, 0x80, 0, 0, 1) + struct.pack(">HBBHH", 0, 0, 0, 10, 10)
    pcs_end = struct.pack(">HHBHBBBB", 720, 480, 0x10, 1, 0x00, 0, 0, 0)
    wds = struct.pack(">BBHHHH", 1, 0, 10, 10, 4, 4)
    pds = struct.pack(">BB", 0, 0) + struct.pack(">BBBBB", 1, 235, 128, 128, 255)
    rle = bytes([1, 1, 1, 1, 0, 0]) * 4
    ods = struct.pack(">HBB", 0, 0, 0xC0) + struct.pack(">I", len(rle) + 4)[1:] + struct.pack(">HH", 4, 4) + rle
    return (
        seg(9000, 0x16, pcs) + seg(9000, 0x17, wds) + seg(9000, 0x14, pds)
        + seg(9000, 0x15, ods) + seg(9000, 0x80, b"")
        + seg(90000, 0x16, pcs_end) + seg(90000, 0x80, b"")
    )


def test_interlaced_plus_burned_picture_subtitle_deinterlaces_before_overlay(clips, tmp_path):
    """real-ffmpeg check that burn + deinterlace puts bwdif before overlay and
    produces a valid progressive output stream"""
    import api.player_stream as PS
    from core.player.playable import Source
    sup = tmp_path / "sub.sup"
    sup.write_bytes(_minimal_pgs_sup())
    sub_src = tmp_path / "mpeg2i_sub.mkv"
    made = _run([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-i", clips["mpeg2i"], "-i", str(sup),
        "-map", "0:v:0", "-map", "0:a:0", "-map", "1:s:0",
        "-c:v", "copy", "-c:a", "copy", "-c:s", "copy",
        str(sub_src),
    ])
    assert made.returncode == 0, made.stderr.decode("utf-8", "replace")[-400:]
    src = Source("file", "video/x-matroska", path=str(sub_src), duration=3.0,
                 extra={}, private={"video_codec": "mpeg2video", "audio_codec": "mp2", "height": 480})
    p = PS._plan_for(src, "original", burn=0)
    assert p.deinterlace is True and p.burn == 0
    cmd = T.command(FFMPEG, str(sub_src), p, 0, hwaccel.CPU)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.index("bwdif") < graph.index("overlay")
    out = tmp_path / "o_burn.mp4"
    res = _run(_to_file(cmd, out))
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")[-400:]
    info = _run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,field_order",
                 "-of", "json", str(out)]).stdout
    assert _video(json.loads(info)).get("field_order") not in ("tt", "bb", "tb", "bt")


def test_hi10p_is_seen_and_converted(clips, tmp_path):
    facts = _facts(clips["hi10p"])
    assert facts["bit_depth"] == 10
    p = T.plan("h264", "aac", codec_facts=facts)
    assert not p.copy_video and p.reasons == ["10-bit H.264 to 8-bit H.264"]
    out = tmp_path / "o.mp4"
    assert _run(_to_file(T.command(FFMPEG, clips["hi10p"], p, 0, hwaccel.CPU), out)).returncode == 0
    assert _video(_probe(out))["pix_fmt"] == "yuv420p"


def test_the_quality_ceiling_holds_on_the_cpu(clips, tmp_path):
    p = T.plan("hevc", "ac3", quality="480p", height=1080)
    out = tmp_path / "o.mp4"
    assert _run(_to_file(T.command(FFMPEG, clips["hevc10"], p, 0, hwaccel.CPU), out)).returncode == 0
    kbps = int(_probe(out)["format"]["bit_rate"]) / 1000
    assert kbps < 1500 * 1.25, kbps


# ── the GPU, when there is one ──────────────────────────────────────────

def test_the_whole_pipeline_runs_on_the_gpu(gpu):
    got = hwaccel.full_test(FFMPEG, gpu)
    assert got["ok"], got
    if gpu.key in ("nvenc", "vaapi", "qsv"):
        assert got["hw_decode"]


def test_a_gpu_conversion_decodes_on_the_card_and_holds_the_ceiling(gpu, clips, tmp_path):
    p = T.plan("hevc", "ac3", quality="720p", height=1080, codec_facts=_facts(clips["hevc10"]))
    job = T.build(FFMPEG, clips["hevc10"], p, 0, gpu)
    out = tmp_path / "o.mp4"
    run = _run(_to_file(job.cmd, out))
    assert run.returncode == 0, run.stderr[-500:]
    v = _video(_probe(out))
    assert (v["codec_name"], v["pix_fmt"], int(v["height"])) == ("h264", "yuv420p", 720)
    kbps = int(_probe(out)["format"]["bit_rate"]) / 1000
    assert kbps < 4000 * 1.25, kbps


def test_a_decode_the_gpu_refuses_runs_again_on_the_cpu(gpu, clips, monkeypatch):
    """tell the planner the 10-bit h264 clip is 8 bit, so the GPU is asked
    to decode it. NVDEC can't (checked on a GTX 1080): the CPU decodes
    instead, the GPU still encodes, the viewer gets bytes, and that decode
    is remembered. a GPU that can decode it just plays it."""
    monkeypatch.setattr(T, "_slots", T._Slots())
    p = T.plan("h264", "aac", quality="720p", height=1080, codec_facts={"codec": "h264", "bit_depth": 8})
    job = T.build(FFMPEG, clips["hi10p"], p, 0, gpu)
    if not job.hw_decode:
        pytest.skip(f"{gpu.label} doesn't decode h264 on the card")
    run = T.stream(job)
    data = b"".join(run)
    assert data[4:8] == b"ftyp" and len(data) > 10_000
    if run.used["fell_back"]:
        assert (run.used["encoder"], run.used["hw_decode"]) == (gpu.label, False)
        assert not hwaccel.can_decode(gpu.key, "h264", 8)
        assert hwaccel.status(None)["last_fallback"]["backend"] == gpu.key


# ── chromecast HLS ──────────────────────────────────────────────────────

def _first_pts(path):
    out = _run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                "-of", "csv=p=0", "-read_intervals", "%+#1", str(path)]).stdout.decode()
    return float(out.split()[0].strip(","))


def _session(src, plan, start, out_dir, enc=None, seek=None):
    out_dir.mkdir()
    cmd = HLS.hls_command(FFMPEG, src, plan, start, str(out_dir), enc=enc, seek=seek, end_seg=start + 4)
    run = _run(cmd)
    assert run.returncode == 0, run.stderr[-500:]
    return {start + i: _first_pts(out_dir / f"seg_{i}.ts") for i in range(5) if (out_dir / f"seg_{i}.ts").exists()}


@pytest.mark.parametrize("copy", [True, False])
def test_every_session_cuts_the_same_frames(clips, tmp_path, copy):
    """a cast that seeks gets a new ffmpeg; its segments must be the ones
    the first session would have made, or the cast skips or repeats"""
    if copy:
        plan = T.plan("h264", "ac3", quality="cast", height=360, copyable=({"h264"}, {"aac"}))
        assert plan.copy_video
        seeks = {0: HLS.copy_ok(FFPROBE, clips["gop2"], 0), 2: HLS.copy_ok(FFPROBE, clips["gop2"], 2)}
        assert seeks[0] and seeks[2]
    else:
        plan = T.plan("hevc", "ac3", quality="cast", height=360, copyable=({"h264"}, {"aac"}))
        seeks = {0: None, 2: None}
    a = _session(clips["gop2"], plan, 0, tmp_path / "a", hwaccel.CPU, seeks[0])
    b = _session(clips["gop2"], plan, 2, tmp_path / "b", hwaccel.CPU, seeks[2])
    for k in (2, 3, 4):
        # the same frame starts segment k in both (mpegts adds the same delay to both;
        # a session from 0 differs by a constant under a frame for copies, 0.13s converted)
        assert abs(a[k] - b[k]) < 0.2, (k, a, b)
    # and each starts inside its own 6 seconds (muxdelay=0 keeps PTS aligned with VTT X-TIMESTAMP-MAP=MPEGTS:0)
    for k, pts in b.items():
        assert 6 * k <= pts < 6 * k + 2.1, (k, pts)


def test_a_copied_picture_stays_copied_after_a_skip(clips, monkeypatch):
    """every session but the first was called out of step at its second piece: a film that
    could be passed on as it is was converted three minutes in, and after every skip"""
    monkeypatch.setattr(HLS, "_sessions", {})
    monkeypatch.setattr(HLS, "_no_copy", set())
    monkeypatch.setattr(T, "ffprobe_for", lambda ff: FFPROBE)
    plan = T.plan("h264", "ac3", quality="cast", height=360, copyable=({"h264"}, {"aac"}))
    try:
        for seg in (2, 3, 4, 5):
            assert HLS.get_segment_bytes("real:gop2", seg, FFMPEG, clips["gop2"], plan, enc=hwaccel.CPU)[0] == 0x47
            sess = HLS._sessions["real:gop2"]
            assert (sess.start_seg, sess.copy) == (2, True), seg
            assert 6 * seg <= _first_pts(sess.seg_path(seg)) < 6 * seg + 2.1
        assert not HLS._no_copy
    finally:
        HLS.close_all()


def _times(path, kind):
    out = _run([FFPROBE, "-v", "error", "-select_streams", f"{kind}:0", "-show_entries", "packet=pts_time",
                "-of", "csv=p=0", str(path)]).stdout.decode()
    return [float(x.strip(",")) for x in out.split()]


@pytest.mark.parametrize("delay", [0, 250, -250])
def test_the_first_piece_has_sound_from_its_first_frame(clips, tmp_path, delay):
    """a guide show joined halfway: the first 0.3 s were picture alone, and the
    roku played all of it without sound until another track was picked"""
    plan = replace(T.plan("h264", "ac3", quality="cast", height=360, copyable=({"h264"}, {"aac"})), delay_ms=delay)
    assert plan.copy_video and not plan.copy_audio
    seek = HLS.copy_ok(FFPROBE, clips["gop2"], 2)
    assert seek[0] > seek[1] + 0.1  # past the keyframe, or there's nothing to see here
    _session(clips["gop2"], plan, 2, tmp_path / "s", hwaccel.CPU, seek)
    picture, sound = (_times(tmp_path / "s" / "seg_0.ts", k) for k in "va")
    # an aac encoder starts a frame early, no more: the piece before ends here
    assert -0.05 < min(sound) - min(picture) < 0.03, (min(sound), min(picture))
    whole = sound + _times(tmp_path / "s" / "seg_1.ts", "a")
    assert max(b - a for a, b in zip(whole, whole[1:], strict=False)) < 0.03


def test_the_sound_stays_with_the_picture_after_a_skip(tmp_path):
    """a beep every second, made by a session from the start and by one from the middle"""
    src = _make(tmp_path / "beep.mkv", "testsrc2=size=640x360:rate=24000/1001:duration=30[out0];"
                "aevalsrc='if(lt(mod(t,1),0.1),sin(2*PI*1000*t),0)':s=48000:d=30[out1]", "-map", "0:v", "-map", "0:a",
                "-c:v", "libx264", "-preset", "ultrafast", "-g", "48", "-keyint_min", "48", "-sc_threshold", "0",
                "-c:a", "ac3")
    plan = T.plan("h264", "ac3", quality="cast", height=360, copyable=({"h264"}, {"aac"}))
    for name, delay in (("on", 0), ("early", -250), ("late", 250)):
        _session(src, replace(plan, delay_ms=delay), 2, tmp_path / name, hwaccel.CPU, HLS.copy_ok(FFPROBE, src, 2))
        at = _beeps(tmp_path / name / "seg_1.ts")
        off = [((t - delay / 1000 + 0.5) % 1) - 0.5 for t in at]
        assert len(at) >= 4 and max(abs(o) for o in off) < 0.04, (name, at)


def _beeps(path):
    log = _run([FFMPEG, "-hide_banner", "-copyts", "-i", str(path), "-vn", "-af",
                "silencedetect=noise=-30dB:d=0.3", "-f", "null", "-"]).stderr.decode()
    ends = [line.split("silence_end:")[1].split("|") for line in log.splitlines() if "silence_end:" in line]
    # a whole second's pause ends in a beep. a shorter one is where the piece starts or stops
    return [float(at) for at, pause in ends if float(pause.split(":")[1]) > 0.8]


def test_a_long_gap_between_keyframes_is_converted_not_copied(clips, tmp_path, monkeypatch):
    assert HLS.copy_ok(FFPROBE, clips["gop10"], 0) is None
    assert HLS.copy_ok(FFPROBE, clips["gop2"], 0) == (0.0, pytest.approx(0.0, abs=0.1))
    monkeypatch.setattr(HLS, "_sessions", {})
    monkeypatch.setattr(HLS, "_no_copy", set())
    plan = T.plan("h264", "ac3", quality="cast", height=360, copyable=({"h264"}, {"aac"}))
    monkeypatch.setattr(T, "ffprobe_for", lambda ff: FFPROBE)
    try:
        seg3 = HLS.get_segment_bytes("real:gop10", 3, FFMPEG, clips["gop10"], plan, enc=hwaccel.CPU)
        assert seg3 and seg3[0] == 0x47  # an mpegts packet
        sess = HLS._sessions["real:gop10"]
        assert sess.copy is False
        assert 18 <= _first_pts(sess.seg_path(3)) < 18.2
    finally:
        HLS.close_all()


# ── Dec 16 2026: copied AC3/EAC3, and HEVC out ──────────────────────────

@pytest.mark.parametrize("codec", ["ac3", "eac3"])
def test_copied_ac3_and_eac3_make_a_stream(tmp_path, codec):
    """a device that plays AC3/EAC3 gets it copied beside a converted
    picture. without delay_moov ffmpeg 8 wrote nothing ("Cannot write moov
    atom before EAC3 packets parsed")"""
    src = _make(tmp_path / "s.mkv", "testsrc2=size=640x360:rate=24:duration=3", "-c:v", "libx264",
                "-preset", "ultrafast", "-c:a", codec)
    p = T.plan("vc1", codec, quality="480p", height=360, copyable=({"h264"}, {"aac", codec}))
    assert p.copy_audio and not p.copy_video
    out = tmp_path / "o.mp4"
    run = _run(_to_file(T.command(FFMPEG, src, p, 0, hwaccel.CPU), out))
    assert run.returncode == 0, run.stderr[-300:]
    assert any(s["codec_name"] == codec for s in _probe(out)["streams"])


def test_4k_hdr10_becomes_4k_hevc_with_its_hdr_on_the_gpu(gpu, tmp_path):
    works, ten = hwaccel.hevc_support(FFMPEG, gpu)
    if not (works and ten):
        pytest.skip("this GPU doesn't make 10-bit HEVC")
    src = _make(tmp_path / "hdr.mkv", "testsrc2=size=3840x2160:rate=24:duration=2", "-c:v", "libx265",
                "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-color_primaries", "bt2020",
                "-color_trc", "smpte2084", "-colorspace", "bt2020nc", "-x265-params",
                "log-level=error:hdr10=1:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:"
                "master-display=G(13250,34500)B(7500,3000)R(34000,16000)"
                "WP(15635,16450)L(10000000,1):max-cll=1000,400", "-c:a", "aac")
    p = T.plan("hevc", "aac", quality="original", height=2160, hdr="HDR10", hevc=True, ten_bit=True,
               show_hdr=True, codec_facts=_facts(src), pace_key="k")
    job = T.build(FFMPEG, src, p, 0, gpu, can_tonemap=True)
    out = tmp_path / "o.mp4"
    cmd = [str(tmp_path / "progress.txt") if a == T.PROGRESS_SLOT else a for a in job.cmd]
    run = _run(_to_file(cmd, out))
    assert run.returncode == 0, run.stderr[-500:]
    info = json.loads(_run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=codec_name,codec_tag_string,profile,height,pix_fmt,color_transfer"
                            ":stream_side_data=side_data_type", "-of", "json", str(out)]).stdout)
    v = info["streams"][0]
    assert (v["codec_name"], v["codec_tag_string"], v["profile"], int(v["height"])) == \
        ("hevc", "hvc1", "Main 10", 2160)
    assert v["color_transfer"] == "smpte2084"
    kinds = {d.get("side_data_type") for d in v.get("side_data_list") or []}
    assert "Mastering display metadata" in kinds
    from core.player import pace
    assert pace.out_seconds((tmp_path / "progress.txt").read_text()) > 1.5


def test_60fps_piped_transcode_produces_two_second_keyframe_interval(tmp_path):
    """§12b: on a 60 fps clip, time-based -force_key_frames with raised -g 240
    produces ~2.0 s keyframe spacing, NOT 48/60 = 0.8 s."""
    src = tmp_path / "clip60.mkv"
    _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
          "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=60:duration=6",
          "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
          "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(src)])
    plan = T.plan("mpeg2video", "aac", quality="720p")  # forces video encode
    job = T.build(FFMPEG, str(src), plan, 0.0, hwaccel.CPU, False)
    out = tmp_path / "out60.mp4"
    _run(job.cmd[:-1] + [str(out)])
    res = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
         "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    )
    keys = sorted(T.parse_keyframes(res.stdout))
    assert len(keys) >= 3, keys
    gaps = [round(b - a, 2) for a, b in zip(keys, keys[1:])]
    # Every interior gap should be ~2.0 s (definitely > 1.5 s, proving -g 48 = 0.8s is gone)
    assert all(1.5 <= g <= 2.5 for g in gaps[:2]), gaps


def test_copied_hevc_mkv_remux_gets_hvc1_tag_in_fmp4(tmp_path):
    """§1 step 4: copying HEVC out of an MKV into fMP4 tags the output video
    stream 'hvc1' so Safari plays it without refusing an 'hev1' tag."""
    src = tmp_path / "hevc.mkv"
    try:
        _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
              "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=2",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
              "-c:v", "libx265", "-preset", "ultrafast", "-c:a", "aac", str(src)])
    except subprocess.CalledProcessError as exc:
        pytest.skip(f"libx265 unavailable in this ffmpeg: {exc}")
    plan = T.plan("hevc", "aac", copyable=({"h264", "hevc"}, {"aac"}))
    assert plan.copy_video is True and plan.copy_audio is True
    job = T.build(FFMPEG, str(src), plan, 0.0, hwaccel.CPU, False)
    out = tmp_path / "remux.mp4"
    _run(job.cmd[:-1] + [str(out)])
    tag_out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,codec_tag_string", "-of", "json", str(out)],
        capture_output=True, text=True, check=True,
    )
    v = json.loads(tag_out.stdout)["streams"][0]
    assert v["codec_name"] == "hevc"
    assert v.get("codec_tag_string") == "hvc1"
