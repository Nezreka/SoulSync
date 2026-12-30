"""the chromecast's HLS: every session cuts its segments at the same source
times (so segment N is the same frames whoever made it), a copied picture is
only copied when its keyframes allow 6 second segments, and a GPU that fails
hands the cast to the CPU. no ffmpeg here: the real run is in
test_hls_real_ffmpeg.py."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from core.player import hls_cast as H
from core.player import hwaccel
from core.player import transcode as T

CAST = ({"h264"}, {"aac", "mp3"})


def copied():
    return T.plan("h264", "ac3", quality="cast", height=1080, copyable=CAST)


def converted():
    return T.plan("hevc", "ac3", quality="cast", height=1080, copyable=CAST, codec_facts={"bit_depth": 10})


def test_cut_points_count_from_the_session_first_frame():
    # a session at segment 0: the boundaries themselves
    assert H.window_times(0, 3, first=0.0) == "6.000,12.000,18.000,24.000"
    # a session started by a seek to segment 10, its first frame a keyframe at 61.2:
    # the same source times (66, 72, ...) told as seconds after that frame
    assert H.window_times(10, 12, first=61.2) == "4.800,10.800,16.800"
    # a source that doesn't start at 0
    assert H.window_times(2, 3, first=13.4, t0=1.4) == "6.000,12.000"


def test_a_converted_session_forces_a_keyframe_at_every_cut():
    cmd = H.hls_command("ffmpeg", "in.mkv", converted(), 4, "/tmp/s", enc=hwaccel.CPU, end_seg=6)
    times = "6.000,12.000,18.000"
    threads = str(hwaccel.cpu_threads())
    assert cmd == ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", "24.000",
                   "-t", "24.000", "-i", "in.mkv", "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
                   "-vf", "scale=-2:'min(1080,ih)',format=yuv420p", "-c:v", "libx264",
                   "-threads", threads,
                   "-preset", "veryfast", "-crf", "21", "-profile:v", "high",
                   "-force_key_frames", times, "-g", "48", "-sc_threshold", "0",
                   "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-output_ts_offset", "24.000",
                   "-muxdelay", "0", "-muxpreload", "0",
                   "-f", "segment", "-segment_format", "mpegts", "-segment_times", times,
                   "-segment_list", os.path.join("/tmp/s", "list.csv"), "-segment_list_type", "csv",
                   "-reset_timestamps", "0", os.path.join("/tmp/s", "seg_%d.ts")]


def test_a_converted_cast_runs_on_the_gpu_with_its_decoder():
    cmd = H.hls_command("ffmpeg", "in.mkv", converted(), 0, "/tmp/s", enc=hwaccel.make("nvenc"), end_seg=2)
    assert cmd[5:9] == ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    assert cmd[cmd.index("-vf") + 1] == "scale_cuda=w=-2:h='min(1080,ih)':format=nv12"
    # session 0 starts at the start: no seek
    assert "-ss" not in cmd and cmd[cmd.index("-output_ts_offset") + 1] == "0.000"


def test_a_copied_session_starts_on_the_keyframe_inside_its_segment():
    cmd = H.hls_command("ffmpeg", "in.mkv", copied(), 10, "/tmp/s", seek=(61.5, 61.2), end_seg=11)
    assert cmd[cmd.index("-ss") + 1] == "61.500"
    assert cmd[cmd.index("-c:v") + 1:cmd.index("-c:v") + 4] == ["copy", "-bsf:v", "h264_mp4toannexb"]
    assert cmd[cmd.index("-segment_times") + 1] == "4.800,10.800"
    assert "-force_key_frames" not in cmd


def test_copy_start_finds_the_keyframe_and_seeks_just_past_it(monkeypatch):
    keys = [0.0, 2.0, 4.0, 6.4, 8.4, 10.4, 12.4, 26.0]
    monkeypatch.setattr(H, "keyframes_between",
                        lambda ff, src, a, b: [k for k in keys if a - 0.001 <= k <= b])
    assert H.copy_start("ffprobe", "x", 0) == (0.0, 0.0)
    seek, key = H.copy_start("ffprobe", "x", 1)
    assert key == 6.4 and seek == pytest.approx(6.7)
    # 12..18 has a keyframe at 12.4 but 18..24 has none: too far apart to copy
    assert H.copy_start("ffprobe", "x", 2)[1] == 12.4
    assert H.copy_start("ffprobe", "x", 3) is None
    # copy_ok looks a minute ahead and turns down the file from segment 0
    assert H.copy_ok("ffprobe", "x", 0) is None


def test_copy_ok_takes_a_steady_keyframe_rhythm(monkeypatch):
    keys = [round(k * 2.002, 3) for k in range(60)]
    monkeypatch.setattr(H, "keyframes_between",
                        lambda ff, src, a, b: [k for k in keys if a - 0.001 <= k <= b])
    assert H.copy_ok("ffprobe", "x", 0) == (0.0, 0.0)
    seek, key = H.copy_ok("ffprobe", "x", 5)
    assert key == pytest.approx(30.03)
    # near the end of the file: the windows past the last keyframe aren't held against it
    keys[:] = [0.0, 2.0, 4.0, 6.0, 8.0]
    assert H.copy_ok("ffprobe", "x", 0) == (0.0, 0.0)


def test_a_start_reads_the_film_once_and_no_further_than_it_looks(monkeypatch):
    reads = []

    def fake_run(cmd, **kw):
        lo, hi = (float(x) for x in cmd[cmd.index("-read_intervals") + 1].split("%"))
        reads.append((lo, hi))
        return type("R", (), {"stdout": "".join(f"{k * 2:.3f},K__\n" for k in range(400) if lo <= k * 2 <= hi)})()

    monkeypatch.setattr(H.subprocess, "run", fake_run)
    assert H.copy_ok("ffprobe", "/m/show.mkv", 30) == (180.3, 180.0)
    assert reads == [(179.0, 246.0)]


def _sess(tmp_path, start=0, copy=False, first=0.0, proc=None, t0=0.0):
    out = tmp_path / f"s{start}{copy}{t0}"
    out.mkdir(exist_ok=True)
    return H._HlsSession(key="k", start_seg=start, out_dir=str(out), proc=proc or Proc(None),
                         err_path=out / "ffmpeg.log", copy=copy, first=first, t0=t0)


class Proc:
    def __init__(self, code):
        self.returncode = code
        self.killed = False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def test_a_segment_is_ready_once_ffmpeg_moved_on(tmp_path):
    s = _sess(tmp_path, start=10, copy=True, first=61.2)
    d = Path(s.out_dir)
    (d / "seg_0.ts").write_bytes(b"a")
    # numbered from 0 in its session
    assert s.seg_path(10).name == "seg_0.ts" and not s.ready(10)
    (d / "seg_1.ts").write_bytes(b"b")
    assert s.ready(10) and not s.ready(11)
    # what ffmpeg writes: its first piece "starts at 0", the others where they are in the film
    (d / "list.csv").write_text("seg_0.ts,0.000000,66.300000\nseg_1.ts,66.300000,72.300000\n")
    assert s.listed() == {10: 0.0, 11: 66.3}
    assert s.ready(11)
    # 66.3 is inside segment 11's 66..72
    assert s.in_step(10) and s.in_step(11)
    (d / "list.csv").write_text("seg_0.ts,0.0,66.3\nseg_1.ts,66.3,76.3\nseg_2.ts,76.3,81.0\n")
    assert s.in_step(12)
    (d / "list.csv").write_text("seg_0.ts,0.0,66.3\nseg_1.ts,66.3,79.1\nseg_2.ts,79.1,86.0\n")
    # segment 12 should start before 78
    assert not s.in_step(12)
    # a file whose own clock starts at 1.4: ffmpeg counts from its start
    late = _sess(tmp_path, start=10, copy=True, first=62.6, t0=1.4)
    Path(late.out_dir, "list.csv").write_text("seg_0.ts,0.0,66.3\nseg_1.ts,71.9,78.0\n")
    assert late.in_step(10) and late.in_step(11)
    # a converted session is cut on forced keyframes: never off step
    assert _sess(tmp_path, start=3).in_step(5)


@pytest.fixture
def fake_ffmpeg(monkeypatch, tmp_path):
    """Popen that "runs" an HLS command by writing what each scenario says"""
    monkeypatch.setattr(H, "_sessions", {})
    monkeypatch.setattr(H, "_no_copy", set())
    monkeypatch.setattr(H, "_cpu_only", set())
    monkeypatch.setattr(H, "_cpu_decode", set())
    monkeypatch.setattr(H, "_ensure_reaper_locked", lambda: None)
    monkeypatch.setattr(H, "WAIT_SEGMENT_TIMEOUT_SEC", 2.0)
    # asking it for its version would be one of the runs below
    monkeypatch.setattr(H, "_build_ids", {"ffmpeg": "ffmpeg version 8.0.1"})
    monkeypatch.setattr(H.tempfile, "mkdtemp", lambda prefix="": str(_next_dir(tmp_path)))
    runs = []

    def popen(cmd, stdout=None, stderr=None, **_kw):
        out_dir = Path(cmd[-1]).parent
        runs.append(cmd)
        return scenario["fn"](cmd, out_dir)

    scenario = {"fn": None, "runs": runs}
    monkeypatch.setattr(H.subprocess, "Popen", popen)
    return scenario


_counter = [0]


def _next_dir(tmp_path):
    _counter[0] += 1
    d = tmp_path / f"hls{_counter[0]}"
    d.mkdir()
    return d


def test_a_long_keyframe_gap_found_later_converts_the_rest(fake_ffmpeg, monkeypatch):
    monkeypatch.setattr(H, "copy_ok", lambda ff, src, seg, t0=0.0: (0.0, 0.0))

    def run(cmd, out_dir):
        if "copy" in cmd:
            # segments 0 and 1 fine, then a 14 second gap: file 2 starts at 26
            for i in range(3):
                (out_dir / f"seg_{i}.ts").write_bytes(b"copy%d" % i)
            (out_dir / "list.csv").write_text("seg_0.ts,0,6.0\nseg_1.ts,6.0,26.0\nseg_2.ts,26.0,32.0\n")
        else:
            (out_dir / "seg_0.ts").write_bytes(b"conv")
            (out_dir / "list.csv").write_text("seg_0.ts,0,6.0\n")
        return Proc(0)

    fake_ffmpeg["fn"] = run
    plan = copied()
    assert H.get_segment_bytes("cast:1", 0, "ffmpeg", "in.mkv", plan) == b"copy0"
    assert H.get_segment_bytes("cast:1", 1, "ffmpeg", "in.mkv", plan) == b"copy1"
    # segment 2 from the copy started at 26s, not inside 12..18: that cast converts from here
    assert H.get_segment_bytes("cast:1", 2, "ffmpeg", "in.mkv", plan, enc=hwaccel.CPU) == b"conv"
    runs = fake_ffmpeg["runs"]
    assert len(runs) == 2 and "-force_key_frames" not in runs[0] and "-force_key_frames" in runs[1]
    assert runs[1][runs[1].index("-ss") + 1] == "12.000"
    assert "cast:1" in H._no_copy
    H.close_all()


@pytest.mark.parametrize("gap_at", ["start", "later"])
def test_a_copied_hevc_picture_goes_on_as_hevc_after_a_long_keyframe_gap(fake_ffmpeg, monkeypatch, gap_at):
    ok = [gap_at == "later"]
    monkeypatch.setattr(H, "copy_ok", lambda ff, src, seg, t0=0.0: (0.0, 0.0) if ok[0] else None)

    def run(cmd, out_dir):
        (out_dir / "seg_0.ts").write_bytes(b"copy0" if "copy" in cmd else b"conv")
        (out_dir / "seg_1.ts").write_bytes(b"copy1" if "copy" in cmd else b"conv")
        (out_dir / "list.csv").write_text("seg_0.ts,0,6.0\nseg_1.ts,26.0,32.0\n" if "copy" in cmd
                                          else "seg_0.ts,0,6.0\nseg_1.ts,6.0,12.0\n")
        return Proc(0)

    fake_ffmpeg["fn"] = run
    from dataclasses import replace
    asked = dict(quality="original", height=1080, hevc=True, copyable=ROKU, codec_facts={"codec": "hevc"})
    plan = replace(T.plan("hevc", "dts", **asked), instead=T.plan("hevc", "dts", **asked, recode=True))
    nvenc = hwaccel.make("nvenc")
    first = H.get_segment_bytes("cast:9", 0, "ffmpeg", "in.mkv", plan, enc=nvenc)
    assert first == (b"copy0" if gap_at == "later" else b"conv")
    assert H.get_segment_bytes("cast:9", 1, "ffmpeg", "in.mkv", plan, enc=nvenc) == b"conv"
    last = fake_ffmpeg["runs"][-1]
    assert "hevc_nvenc" in last and "h264_nvenc" not in last
    H.close_all()


def test_a_gpu_that_fails_before_the_first_segment_hands_the_cast_to_the_cpu(fake_ffmpeg, monkeypatch):
    marked = []
    monkeypatch.setattr(hwaccel, "mark_failed", lambda ff, enc, dec, reason, tester=None: marked.append(
        (enc.key, dec, reason)) or "gone")

    def run(cmd, out_dir):
        if "h264_nvenc" in cmd:
            (out_dir / "ffmpeg.log").write_text("[h264_nvenc] OpenEncodeSessionEx failed: out of memory\n")
            return Proc(1)
        (out_dir / "seg_0.ts").write_bytes(b"cpu")
        return Proc(0)

    fake_ffmpeg["fn"] = run
    got = H.get_segment_bytes("cast:2", 0, "ffmpeg", "in.mkv", converted(), enc=hwaccel.make("nvenc"))
    assert got == b"cpu"
    # the encoder said it failed: the encoder is checked, not the decoder
    assert marked == [("nvenc", None, "[h264_nvenc] OpenEncodeSessionEx failed: out of memory")]
    assert "cast:2" in H._cpu_only and "cast:2" not in H._cpu_decode
    # the cast's next session stays on the CPU, no CPU-decoded GPU retry first
    runs = fake_ffmpeg["runs"]
    assert len(runs) == 2 and "libx264" in runs[1]
    H.close_all()


def _uhd_av1():
    return T.plan("av1", "ac3", height=2160, hevc=True, codec_facts={"codec": "av1", "bit_depth": 8},
                  copyable=(("h264",), ("aac",)))


def test_a_refused_gpu_decode_keeps_the_gpu_encoding_at_4k_hevc(fake_ffmpeg, monkeypatch):
    """Dec 16 2026: a GTX 1080 can't decode AV1; the cast went to the CPU at
    1080p H.264 for the whole film. now the CPU decodes and the card still
    makes 4K HEVC"""
    marked = []
    monkeypatch.setattr(hwaccel, "mark_failed", lambda ff, enc, dec, reason, tester=None: marked.append(
        (enc.key, dec)) or "gone")

    def run(cmd, out_dir):
        if "-hwaccel" in cmd:
            (out_dir / "ffmpeg.log").write_text("[av1 @ 0x1] Your platform doesn't support hardware "
                                                "accelerated AV1 decoding.\n")
            return Proc(1)
        (out_dir / "seg_0.ts").write_bytes(b"swdec")
        return Proc(0)

    fake_ffmpeg["fn"] = run
    p = _uhd_av1()
    assert p.out_codec == "hevc" and p.height == 2160
    got = H.get_segment_bytes("cast:3", 0, "ffmpeg", "in.mkv", p, enc=hwaccel.make("nvenc"))
    assert got == b"swdec"
    runs = fake_ffmpeg["runs"]
    assert len(runs) == 2 and "-hwaccel" in runs[0] and "-hwaccel" not in runs[1]
    retry = runs[1]
    assert retry[retry.index("-c:v") + 1] == "hevc_nvenc" and "libx264" not in retry
    assert "'min(2160,ih)'" in " ".join(retry)
    assert marked == [("nvenc", ("av1", 8))]
    assert "cast:3" in H._cpu_decode and "cast:3" not in H._cpu_only
    H.close_all()


def _ask(got, seg, plan, enc=None):
    t = threading.Thread(target=lambda: got.__setitem__(
        seg, H.get_segment_bytes("cast:8", seg, "ffmpeg", "in.mkv", plan, enc=enc)))
    t.start()
    return t


def _until(true):
    end = time.monotonic() + 5
    while not true():
        assert time.monotonic() < end
        time.sleep(0.01)


def test_pieces_asked_for_out_of_order_are_not_the_gpu_failing(fake_ffmpeg, monkeypatch):
    """a roku asks for a few at once. 13 came after 14 and got a session of its own, 14 was
    left with a stopped ffmpeg, and the rest of the episode was made on the CPU"""
    monkeypatch.setattr(hwaccel, "mark_failed", lambda *a, **k: pytest.fail("the GPU did nothing wrong"))
    runs = fake_ffmpeg["runs"]

    def run(cmd, out_dir):
        if len(runs) == 1:
            (out_dir / "seg_0.ts").write_bytes(b"half of 14")
            return Proc(None)
        for i in range(2):
            (out_dir / f"seg_{i}.ts").write_bytes(b"%d" % (13 + i))
        return Proc(0)

    fake_ffmpeg["fn"] = run
    got, nvenc = {}, hwaccel.make("nvenc")
    first = _ask(got, 14, converted(), nvenc)
    _until(lambda: H._sessions.get("cast:8"))
    _ask(got, 13, converted(), nvenc).join(5)
    first.join(5)
    assert got == {13: b"13", 14: b"14"}
    assert len(runs) == 2 and all("h264_nvenc" in r for r in runs)
    assert not H._cpu_only and not H._cpu_decode
    H.close_all()


def test_everyone_who_waits_gets_the_converted_picture_after_a_long_gap(fake_ffmpeg, monkeypatch):
    monkeypatch.setattr(H, "copy_ok", lambda ff, src, seg, t0=0.0: (seg * 6.0, seg * 6.0))
    runs = fake_ffmpeg["runs"]

    def run(cmd, out_dir):
        if "copy" not in cmd:
            for i in range(2):
                (out_dir / f"seg_{i}.ts").write_bytes(b"made%d" % i)
            return Proc(0)
        (out_dir / "seg_0.ts").write_bytes(b"copied")
        return Proc(None)

    fake_ffmpeg["fn"] = run
    got = {}
    waits = [_ask(got, 5, copied(), hwaccel.CPU)]
    _until(lambda: H._sessions.get("cast:8"))
    waits.append(_ask(got, 6, copied(), hwaccel.CPU))
    time.sleep(0.2)
    # 5 turns out to start at 37 s, a gap from 29 s on
    folder = Path(H._sessions["cast:8"].out_dir)
    H._sessions["cast:8"].first = 37.0
    (folder / "list.csv").write_text("seg_0.ts,0.0,41.0\n")
    for t in waits:
        t.join(5)
    # 6 may wake first and start at its own piece, then 5 needs a start too
    assert got[5] == b"made0" and got[6] in (b"made0", b"made1") and "copy" in runs[0]
    assert len(runs) == (2 if got[6] == b"made1" else 3)
    H.close_all()


def test_a_stopped_session_never_hands_out_its_last_piece(tmp_path):
    s = _sess(tmp_path, start=3)
    s.seg_path(3).write_bytes(b"half")
    s.proc = Proc(-9)
    assert s.ready(3)
    s.closed = True
    assert not s.ready(3)


@pytest.mark.parametrize("version,cuts", [
    ("8.0.1-full_build", "4.800,10.800"), ("n7.1", "4.800,10.800"), ("N-118-gabc", "4.800,10.800"),
    ("4.4.2-0ubuntu0.22.04.1", "66.000,72.000"), ("5.1.6-0+deb12u1", "66.000,72.000")])
def test_an_ffmpeg_before_6_is_told_the_cuts_in_the_films_time(monkeypatch, version, cuts):
    monkeypatch.setattr(H, "_build_ids", {"ffmpeg": f"ffmpeg version {version} Copyright (c) 2000-2025"})
    cmd = H.hls_command("ffmpeg", "in.mkv", copied(), 10, "/tmp/s", seek=(61.5, 61.2), end_seg=11)
    assert cmd[cmd.index("-segment_times") + 1] == cuts
    # from the start they're the same
    cmd = H.hls_command("ffmpeg", "in.mkv", copied(), 0, "/tmp/s", seek=(0.0, 0.0), end_seg=1)
    assert cmd[cmd.index("-segment_times") + 1] == "6.000,12.000"


def test_a_cpu_decoded_retry_that_fails_too_goes_to_the_cpu(fake_ffmpeg, monkeypatch):
    marked = []
    monkeypatch.setattr(hwaccel, "mark_failed", lambda ff, enc, dec, reason, tester=None: marked.append(
        (enc.key, dec)) or "gone")

    def run(cmd, out_dir):
        if "hevc_nvenc" in cmd:
            (out_dir / "ffmpeg.log").write_text("Hardware is lacking required capabilities\n")
            return Proc(1)
        (out_dir / "seg_0.ts").write_bytes(b"cpu")
        return Proc(0)

    fake_ffmpeg["fn"] = run
    got = H.get_segment_bytes("cast:4", 0, "ffmpeg", "in.mkv", _uhd_av1(), enc=hwaccel.make("nvenc"))
    assert got == b"cpu"
    runs = fake_ffmpeg["runs"]
    assert len(runs) == 3 and "-hwaccel" not in runs[1] and "libx264" in runs[2]
    # the second failure had the CPU decoding: the encoder is checked
    assert marked == [("nvenc", None)]
    H.close_all()


def test_a_cast_reuses_its_session_and_a_far_seek_starts_another(fake_ffmpeg, monkeypatch):
    def run(cmd, out_dir):
        start = float(cmd[cmd.index("-ss") + 1]) if "-ss" in cmd else 0.0
        for i in range(3):
            (out_dir / f"seg_{i}.ts").write_bytes(f"{start}:{i}".encode())
        return Proc(None)  # still running: segments 0-1 are closed by the next one

    fake_ffmpeg["fn"] = run
    plan = converted()
    assert H.get_segment_bytes("c", 0, "ffmpeg", "x", plan, enc=hwaccel.CPU) == b"0.0:0"
    assert H.get_segment_bytes("c", 1, "ffmpeg", "x", plan, enc=hwaccel.CPU) == b"0.0:1"
    assert len(fake_ffmpeg["runs"]) == 1
    assert H.get_segment_bytes("c", 50, "ffmpeg", "x", plan, enc=hwaccel.CPU) == b"300.0:0"
    assert len(fake_ffmpeg["runs"]) == 2
    H.close_all()


def test_the_cast_limit_follows_the_admin_slots(monkeypatch, tmp_path):
    monkeypatch.setattr(H, "_sessions", {})
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 1, "gpu": "auto", "device": "auto"})
    a = _sess(tmp_path, start=0)
    H._sessions["a"] = a
    with H._lock:
        H._make_room_locked()
    assert H._sessions == {} and a.proc.killed


# a roku declares hevc and av1: a copied picture must fit a .ts segment

ROKU = ({"h264", "hevc", "av1"}, {"aac", "mp3", "ac3", "eac3"})


def test_copied_hevc_uses_the_hevc_annexb_filter():
    p = T.plan("hevc", "aac", quality="original", height=1080, copyable=ROKU)
    assert p.copy_video
    cmd = H.hls_command("ffmpeg", "in.mkv", p, 0, "/tmp/s", enc=None, seek=(0.0, 0.0), end_seg=2)
    assert cmd[cmd.index("-bsf:v") + 1] == "hevc_mp4toannexb"


def test_copied_h264_keeps_the_h264_filter():
    p = T.plan("h264", "aac", quality="original", height=1080, copyable=ROKU)
    cmd = H.hls_command("ffmpeg", "in.mp4", p, 0, "/tmp/s", enc=None, seek=(0.0, 0.0), end_seg=2)
    assert cmd[cmd.index("-bsf:v") + 1] == "h264_mp4toannexb"


def test_av1_is_converted_for_hls_even_when_the_device_decodes_it(monkeypatch, tmp_path):
    """a youtube download (av1 + opus) on a roku: the plan copies av1, the
    segment can't hold it, so the session converts the picture"""
    p = T.plan("av1", "opus", quality="original", height=1080, copyable=ROKU)
    assert p.copy_video and not p.copy_audio
    seen = {}

    class _Proc:
        pid = 1

        def poll(self):
            return None

    def fake_popen(cmd, **kw):
        seen["cmd"] = cmd
        return _Proc()
    monkeypatch.setattr(H.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(H, "copy_ok", lambda *a, **k: (0.0, 0.0))
    monkeypatch.setattr(H.tempfile, "mkdtemp", lambda prefix="": str(tmp_path))
    try:
        H._start("k-av1", 0, "ffmpeg", "in.mp4", p, hwaccel.CPU, False, 0.0)
    except Exception:  # noqa: BLE001 - only the command matters here
        pass
    cmd = seen["cmd"]
    assert "copy" not in cmd[cmd.index("-c:v") + 1]
    assert cmd[cmd.index("-c:a") + 1] == "aac"


# ── the cast probe: what's learned is kept, a failure isn't ─────────────

def _cast_source(path, duration=None):
    from types import SimpleNamespace
    return SimpleNamespace(mode="file", path=str(path), duration=duration,
                           private={}, verdict={}, extra={})


def _probe_setup(monkeypatch, tmp_path, answer):
    """_probe_cast_media with ffprobe's answer scripted: answer() is the
    JSON text, or raises. returns the list of probe calls made"""
    import subprocess

    import api.player_stream as PS
    monkeypatch.setattr(PS, "_CAST_PROBE_CACHE", {})
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    calls = []

    def fake_check_output(*a, **k):
        calls.append(1)
        return answer()
    monkeypatch.setattr(subprocess, "check_output", fake_check_output)
    media = tmp_path / "m.mkv"
    media.write_bytes(b"x" * 64)
    return PS, _cast_source(media), calls


def test_a_failed_cast_probe_is_not_kept(monkeypatch, tmp_path):
    """one transient ffprobe hiccup must not fix a title's cast plan to
    the fallback until the server restarts: a failed probe is asked again"""
    import subprocess

    def timed_out():
        raise subprocess.TimeoutExpired("ffprobe", 8)
    PS, src, calls = _probe_setup(monkeypatch, tmp_path, timed_out)
    assert PS._probe_cast_media(src) == ("", "", None)
    assert PS._probe_cast_media(src) == ("", "", None)
    assert len(calls) == 2
    assert PS._CAST_PROBE_CACHE == {}


def test_a_cast_probe_that_learned_nothing_is_not_kept(monkeypatch, tmp_path):
    PS, src, calls = _probe_setup(monkeypatch, tmp_path,
                                  lambda: '{"streams": [], "format": {}}')
    assert PS._probe_cast_media(src) == ("", "", None)
    assert PS._probe_cast_media(src) == ("", "", None)
    assert len(calls) == 2
    assert PS._CAST_PROBE_CACHE == {}


def test_a_learned_cast_probe_is_kept_until_the_file_changes(monkeypatch, tmp_path):
    import os
    PS, src, calls = _probe_setup(
        monkeypatch, tmp_path,
        lambda: '{"streams": [{"codec_type": "video", "codec_name": "hevc"},'
                ' {"codec_type": "audio", "codec_name": "ac3"}],'
                ' "format": {"duration": "95.5"}}')
    assert PS._probe_cast_media(src) == ("hevc", "ac3", 95.5)
    assert PS._probe_cast_media(src) == ("hevc", "ac3", 95.5)
    assert len(calls) == 1  # the second answer came from the cache
    # the file replaced at the same path (a better rip): probed again,
    # because the cache is keyed on the file as it is now
    path = Path(src.path)
    path.write_bytes(b"y" * 128)
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 5))
    assert PS._probe_cast_media(src) == ("hevc", "ac3", 95.5)
    assert len(calls) == 2


def test_cast_probe_skips_attached_cover_art_and_reuses_tracks_cache(monkeypatch, tmp_path):
    """embedded cover art (attached_pic=1) must not shadow the real video
    stream, and a file already in tracks._probe_cache skips spawning a second
    ffprobe subprocess"""
    from core.player import tracks as K
    PS, src, calls = _probe_setup(
        monkeypatch, tmp_path,
        lambda: '{"streams": ['
                ' {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},'
                ' {"codec_type": "video", "codec_name": "hevc", "disposition": {"attached_pic": 0}},'
                ' {"codec_type": "audio", "codec_name": "eac3"}],'
                ' "format": {"duration": "120.0"}}')
    assert PS._probe_cast_media(src) == ("hevc", "eac3", 120.0)
    assert len(calls) == 1
    # a second file already cached by tracks.probe needs no cast ffprobe at all
    media2 = tmp_path / "cached.mkv"
    media2.write_bytes(b"z" * 32)
    key2 = K.file_key(str(media2), None)
    K._probe_cache[key2] = K.parse_probe({
        "streams": [{"codec_type": "video", "codec_name": "h264"},
                    {"codec_type": "audio", "codec_name": "aac"}],
        "format": {"duration": "45.0"},
    })
    try:
        assert PS._probe_cast_media(_cast_source(media2)) == ("h264", "aac", 45.0)
        assert len(calls) == 1  # no new ffprobe call
    finally:
        K._probe_cache.pop(key2, None)


def test_hls_command_applies_audio_sync_delay():
    later = T.plan("hevc", "aac", delay_ms=350)
    cmd_late = H.hls_command("ffmpeg", "in.mkv", later, 0, "/tmp/s", enc=hwaccel.CPU, end_seg=2)
    assert cmd_late[cmd_late.index("-af") + 1] == "adelay=350:all=1"
    assert cmd_late[cmd_late.index("-c:a") + 1] == "aac"
    earlier = T.plan("hevc", "aac", delay_ms=-400)
    cmd_early = H.hls_command("ffmpeg", "in.mkv", earlier, 0, "/tmp/s", enc=hwaccel.CPU, end_seg=2)
    assert cmd_early[cmd_early.index("-af") + 1] == "atrim=start=0.400,asetpts=PTS-STARTPTS"


def test_hls_fallback_from_copy_to_convert_keeps_hdr_tonemap(monkeypatch, tmp_path):
    """an HDR picture planned as copy that can't be copied into HLS (AV1 or
    long GOP) must turn tonemap on when converting instead of washing out"""
    p = T.plan("av1", "opus", quality="original", height=2160, hdr="HDR10", copyable=ROKU)
    assert p.copy_video is True and p.tonemap is False
    seen = {}

    class _Proc:
        pid = 1

        def poll(self):
            return None

    monkeypatch.setattr(H.subprocess, "Popen", lambda cmd, **kw: seen.__setitem__("cmd", cmd) or _Proc())
    monkeypatch.setattr(H, "copy_ok", lambda *a, **k: None)
    monkeypatch.setattr(H.tempfile, "mkdtemp", lambda prefix="": str(tmp_path))
    H._start("k-hdr-av1", 0, "ffmpeg", "in.mkv", p, hwaccel.CPU, True, 0.0)
    assert "tonemap=hable" in seen["cmd"][seen["cmd"].index("-vf") + 1]
    # and without tonemap support in ffmpeg, no tonemap filter is emitted
    seen.clear()
    H._start("k-hdr-av1-no-tm", 0, "ffmpeg", "in.mkv", p, hwaccel.CPU, False, 0.0)
    assert "tonemap" not in seen["cmd"][seen["cmd"].index("-vf") + 1]


def test_hls_throttle_pauses_at_ahead_gap_and_resumes_from_serve_path(monkeypatch, tmp_path):
    """§3a: SIGSTOP at AHEAD_SEGMENTS, never flagged GPU-stuck while parked,
    and requesting an unwritten segment past produced frontier resumes immediately"""
    import signal as _sig
    if not hasattr(_sig, "SIGSTOP") or os.name == "nt":
        pytest.skip("POSIX SIGSTOP/SIGCONT only")
    assert H.WINDOW_SEGMENTS == 30
    signals = []
    out_dir = tmp_path / "sess"
    out_dir.mkdir()

    class _FakeProc:
        def __init__(self):
            self.pid = 4242

        def poll(self):
            return None

        def send_signal(self, sig):
            signals.append(sig)
            if sig == _sig.SIGCONT:
                # Resumed producer writes the requested segment 14 immediately!
                (out_dir / "seg_14.ts").write_bytes(b"SEG14")
                with open(out_dir / "list.csv", "a", encoding="utf-8") as f:
                    f.write("seg_14.ts,84.0,90.0\n")

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 0

    proc = _FakeProc()
    # Producer already wrote segments 0..11 (12 segments ahead of served=0)
    rows = []
    for i in range(12):
        (out_dir / f"seg_{i}.ts").write_bytes(f"S{i}".encode())
        rows.append(f"seg_{i}.ts,{i * 6:.1f},{(i + 1) * 6:.1f}")
    (out_dir / "list.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    sess = H._HlsSession(
        key="thr:1", start_seg=0, out_dir=str(out_dir), proc=proc,
        err_path=out_dir / "ffmpeg.log", highest_written=0,
        hw_decode=("hevc", 10), end_seg=30,
    )
    sess.sync_throttle(requested_seg=0)
    assert sess.throttled is True
    assert signals == [_sig.SIGSTOP]
    # Parked session must NEVER be misdiagnosed as a hung GPU decode
    assert H._gpu_decode_stuck(sess, began=0.0) is False
    assert sess.too_slow() is False
    # Serve-path seek into unwritten segment 14 resumes immediately and serves it
    with H._lock:
        H._sessions["thr:1"] = sess
    try:
        path = H.get_segment_path("thr:1", 14, "ffmpeg", "in.mkv", converted(), enc=hwaccel.CPU)
        assert path is not None and path.read_bytes() == b"SEG14"
        assert _sig.SIGCONT in signals
        assert sess.throttled is False
    finally:
        H.close_all()


def test_shared_segment_store_reuses_bytes_and_invalidates_on_build_id(monkeypatch, tmp_path):
    """§3c: second session hits shared content-addressed store with 0 ffmpeg spawns;
    ffmpeg build change invalidates the signature"""
    cache_root = tmp_path / "segcache"
    monkeypatch.setattr(H, "segment_cache_dir", lambda: cache_root)
    monkeypatch.setattr(H, "_segment_cache_cap_bytes", lambda: 10 * 1024 * 1024)
    build = {"v": "ffmpeg version 8.0-build1"}
    monkeypatch.setattr(H, "_ffmpeg_build_id", lambda ff: build["v"])
    spawns = []

    def fake_popen(cmd, **kw):
        spawns.append(cmd)
        out_dir = Path(cmd[-1]).parent
        (out_dir / "seg_0.ts").write_bytes(b"TS-SEGMENT-ZERO")
        (out_dir / "list.csv").write_text("seg_0.ts,0.0,6.0\n", encoding="utf-8")
        return type("P", (), {"pid": 1, "returncode": 0, "poll": lambda self: 0, "kill": lambda self: None, "wait": lambda self, timeout=None: 0})()

    monkeypatch.setattr(H.subprocess, "Popen", fake_popen)
    src = tmp_path / "movie.mkv"
    src.write_bytes(b"media")
    plan = converted()
    # Viewer 1 produces and writes through to store
    p1 = H.get_segment_path("viewer:1", 0, "ffmpeg", str(src), plan, enc=hwaccel.CPU)
    assert p1 is not None and p1.read_bytes() == b"TS-SEGMENT-ZERO" and len(spawns) == 1
    H.close_all()
    # Viewer 2 hits store directly — zero ffmpeg spawns!
    p2 = H.get_segment_path("viewer:2", 0, "ffmpeg", str(src), plan, enc=hwaccel.CPU)
    assert p2 is not None and p2.read_bytes() == b"TS-SEGMENT-ZERO" and len(spawns) == 1
    # Distro ffmpeg upgrade changes signature -> re-encodes
    build["v"] = "ffmpeg version 8.1-build2"
    p3 = H.get_segment_path("viewer:3", 0, "ffmpeg", str(src), plan, enc=hwaccel.CPU)
    assert p3 is not None and len(spawns) == 2
    assert H.segment_cache_usage()["segments"] == 2
    assert H.clear_segment_cache() == 2
    H.close_all()


def test_g1_master_playlist_and_segmented_webvtt_slicing():
    subs = [
        {"id": "s0", "kind": "text", "language": "eng", "label": "English", "default": True, "forced": False},
        {"id": "s1", "kind": "image", "language": "eng", "label": "PGS"},
    ]
    # Default: AUTOSELECT=NO, DEFAULT=NO so clients never turn subs on unsolicited
    master = H.render_master_playlist(18.0, query_string="ct=tok", subtitles=subs)
    assert '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="eng"' in master
    assert 'DEFAULT=NO,AUTOSELECT=NO' in master
    assert 'URI="sub/s0/index.m3u8?ct=tok"' in master
    assert 's1' not in master  # image subtitles stay burn-in only
    assert 'SUBTITLES="subs"' in master and "media.m3u8?ct=tok" in master

    # Opt-in autoselect restores DEFAULT=YES,AUTOSELECT=YES
    master_auto = H.render_master_playlist(18.0, query_string="ct=tok", subtitles=subs, autoselect=True)
    assert 'DEFAULT=YES,AUTOSELECT=YES' in master_auto

    sub_pl = H.render_subtitle_playlist(18.0, query_string="ct=tok", seg_sec=6)
    assert "seg/0.vtt?ct=tok" in sub_pl and "seg/2.vtt?ct=tok" in sub_pl and "#EXT-X-ENDLIST" in sub_pl

    vtt = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:04.000\nFirst cue\n\n"
        "00:00:05.500 --> 00:00:08.000\nCrosses boundary\n\n"
        "00:00:13.000 --> 00:00:15.000\nThird segment\n"
    )
    seg0 = H.slice_vtt_segment(vtt, 0, seg_sec=6)
    assert "X-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000" in seg0
    assert "First cue" in seg0 and "Crosses boundary" in seg0 and "Third segment" not in seg0
    seg1 = H.slice_vtt_segment(vtt, 1, seg_sec=6)
    assert "Crosses boundary" in seg1 and "First cue" not in seg1 and "Third segment" not in seg1
    seg2 = H.slice_vtt_segment(vtt, 2, seg_sec=6)
    assert "Third segment" in seg2 and "First cue" not in seg2
    empty = H.slice_vtt_segment(vtt, 5, seg_sec=6)
    assert empty.startswith("WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000\n")


def test_cast_receiver_declarations_and_picks_parity(monkeypatch, tmp_path):
    """§5 fixes 3-4: cast-token accepts receiver declarations (gated by
    cast_declarations kill switch) and cast-hls routes honor audio/burn/delay"""
    pytest.importorskip("flask")
    from flask import Flask
    import api.player_stream as PS
    import api.player_tracks as PT
    from core.player.playable import Source

    app = Flask(__name__)
    app.secret_key = "cast-decl-test"
    app.register_blueprint(PS.create_blueprint())
    src = Source("file", "video/x-matroska", path="/m/uhd.mkv", duration=120.0,
                 verdict={"verdict": "no", "container": ".mkv", "video": "hevc", "audio": "ac3"},
                 private={"video_codec": "hevc", "audio_codec": "ac3", "height": 2160, "audio_channels": 6})
    monkeypatch.setattr(PS, "_probe_cast_media", lambda s: ("hevc", "ac3", 120.0))
    monkeypatch.setattr(PS, "_video_facts", lambda s: {})
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "has_filter", lambda ff, name: True)
    monkeypatch.setattr(T, "encoder", lambda ff: hwaccel.CPU)

    # Without declaration: conservative CAST_COPYABLE + 1080p 'cast'
    with app.test_request_context("/x"):
        p_default = PS._cast_plan(src)
    assert not p_default.copy_video and not p_default.copy_audio and p_default.quality == "cast"

    # With HEVC + AC3 receiver declaration in signed token: copies BOTH at 'original'!
    decl = PS._parse_cast_declaration({"containers": ["mkv", "mp4"], "vcodecs": ["h264", "hevc"], "acodecs": ["aac", "ac3"]})
    with app.app_context():
        tok = PS._sign_cast_token(1, "movie", "5", "10", cast_decl=decl)
        pid, part, got_decl = PS._verify_cast_token_claims(tok, "movie", "5")
    assert pid == 1 and part == "10" and "hevc" in got_decl["v"] and "ac3" in got_decl["a"]
    with app.test_request_context("/x"):
        p_decl = PS._cast_plan(src, cast_decl=got_decl)
    assert p_decl.copy_video and p_decl.copy_audio and p_decl.quality == "original"

    # Kill switch off restores conservative CAST_COPYABLE even with a declared token
    monkeypatch.setattr(hwaccel, "settings", lambda: {
        "slots": 3, "gpu": "auto", "device": "auto", "four_k": "ask", "speed": "balanced",
        "segment_cache_gb": 0.0, "browser_remux": True, "hls_throttle": True, "cast_declarations": False,
    })
    with app.test_request_context("/x"):
        p_off = PS._cast_plan(src, cast_decl=got_decl)
    assert not p_off.copy_video and p_off.quality == "cast"

    # Cast HLS routes forward audio/burn/delay and enforce §13 burn validation
    captured = []
    monkeypatch.setattr(PS, "_resolve_cast_source", lambda t, i: (1, "10", src, None))
    monkeypatch.setattr(PT, "source_tracks", lambda s: (
        {"audio": [{"codec": "ac3", "channels": 6}, {"codec": "aac", "channels": 2}],
         "subtitles": [{"external": False, "kind": "text", "codec": "subrip"}], "chapters": []},
        "/m/uhd.mkv", "ffmpeg", ("k",),
    ))
    seg_file = tmp_path / "cast_seg.ts"
    seg_file.write_bytes(b"TS")
    monkeypatch.setattr(H, "get_segment_path",
                        lambda **kw: captured.append((kw["session_key"], kw["plan"])) or seg_file)
    client = app.test_client()
    pl = client.get(f"/api/player/cast-hls/movie/5/index.m3u8?ct={tok}&audio=1&burn=0&delay=250").get_data(as_text=True)
    assert "audio=1" in pl and "burn=0" in pl and "delay=250" in pl
    seg = client.get(f"/api/player/cast-hls/movie/5/seg/0.ts?ct={tok}&audio=1&burn=0&delay=250")
    assert seg.status_code == 200 and seg.get_data() == b"TS"
    skey, splan = captured[-1]
    assert splan.audio == 1 and splan.burn is None and splan.delay_ms == 250  # text burn dropped!
    assert skey.endswith(":1:None:250") and skey.startswith("cast-hls:1:movie:5:10:")


def test_review_fixes_token_hls_opt_in_master_burn_eviction_retry_pace_and_remote_throttle(monkeypatch, tmp_path):
    """Verify PR #2873 review fixes:
    - token-HLS /index.m3u8 stays a plain media playlist unless ?subs=1; /master.m3u8 is opt-in
    - burn suppresses subtitle renditions in master playlist
    - _send_hls_segment retries once on FileNotFoundError (cache eviction race)
    - pace.Meter subtracts paused_s so SIGSTOP time never marks 4K slow
    - remote_source (:// URL) never SIGSTOPs
    - transcoding_sessions excludes copy-only casts
    - mp4_codecs separates WebM VP9 direct-play from fMP4 VP9 remux"""
    pytest.importorskip("flask")
    import signal
    from flask import Flask
    import api.player_stream as PS
    import api.player_tracks as PT
    from core.player import pace
    from core.player.playable import Source

    app = Flask(__name__)
    app.secret_key = "review-fixes"
    app.register_blueprint(PS.create_blueprint())
    src = Source("file", "video/x-matroska", path="/m/uhd.mkv", duration=60.0,
                 verdict={"verdict": "no", "container": ".mkv", "video": "hevc", "audio": "ac3"},
                 private={"video_codec": "hevc", "audio_codec": "ac3", "height": 1080})
    monkeypatch.setattr(PS, "_resolve_cast_source", lambda t, i: (1, None, src, None))
    monkeypatch.setattr(PS, "_probe_cast_media", lambda s: ("hevc", "ac3", 60.0))
    monkeypatch.setattr(PS, "_four_k_refused", lambda *a, **k: None)
    monkeypatch.setattr(PS, "_admin_stopped", lambda *a, **k: None)
    monkeypatch.setattr(PT, "source_tracks", lambda s: (
        {"audio": [], "subtitles": [
            {"id": "s0", "external": False, "kind": "text", "language": "eng", "label": "English", "default": True},
        ], "chapters": []},
        "/m/uhd.mkv", "ffmpeg", ("k",),
    ))
    client = app.test_client()
    # Default /index.m3u8 stays plain VOD media playlist (Roku-safe)
    plain = client.get("/api/player/token-transcode/movie/5/index.m3u8?t=tok").get_data(as_text=True)
    assert "#EXT-X-MEDIA:TYPE=SUBTITLES" not in plain and "seg/0.ts" in plain
    # Opt-in ?subs=1 and /master.m3u8 include AUTOSELECT=NO subtitle renditions
    opt_in = client.get("/api/player/token-transcode/movie/5/index.m3u8?t=tok&subs=1").get_data(as_text=True)
    assert '#EXT-X-MEDIA:TYPE=SUBTITLES' in opt_in and "AUTOSELECT=NO" in opt_in
    master = client.get("/api/player/token-transcode/movie/5/master.m3u8?t=tok").get_data(as_text=True)
    assert '#EXT-X-MEDIA:TYPE=SUBTITLES' in master and "AUTOSELECT=NO" in master
    # Burn-in suppresses subtitle renditions
    burned = client.get("/api/player/token-transcode/movie/5/master.m3u8?t=tok&burn=0").get_data(as_text=True)
    assert "#EXT-X-MEDIA:TYPE=SUBTITLES" not in burned

    # Eviction race retry: first path vanished before open(), second succeeds
    real_seg = tmp_path / "good.ts"
    real_seg.write_bytes(b"GOOD_TS")
    calls = {"n": 0}
    def flaky_path(**kw):
        calls["n"] += 1
        return (tmp_path / "evicted.ts") if calls["n"] == 1 else real_seg
    monkeypatch.setattr(H, "get_segment_path", flaky_path)
    with app.test_request_context("/x"):
        resp = PS._send_hls_segment(H, {"session_key": "k", "seg_idx": 0}, cache_control="no-store")
        assert resp is not None and resp.status_code == 200
        resp.direct_passthrough = False
        assert resp.get_data() == b"GOOD_TS"
        resp.close()
    assert calls["n"] == 2

    # pace.Meter subtracts paused_s so SIGSTOP time never triggers false slow-4K
    recorded = []
    monkeypatch.setattr(pace, "record", lambda k, spd: recorded.append(spd) or False)
    m = pace.Meter("file:4k", clock=lambda: 0.0)
    assert m.feed(1.0, now=0.0, paused_s=0.0) is None
    # 20s wall clock passed, 15s of it was SIGSTOP paused -> only 5s active (< 10s window)
    assert m.feed(6.0, now=20.0, paused_s=15.0) is None
    # 30s wall clock passed, 15s paused -> 15s active, produced 15s -> 1.0x speed!
    m.feed(16.0, now=30.0, paused_s=15.0)
    assert m.done and recorded == [pytest.approx(1.0)]

    # Remote source (://) never SIGSTOPs
    sigs = []
    class _P:
        def poll(self): return None
        def send_signal(self, s): sigs.append(s)
    monkeypatch.setattr(signal, "SIGSTOP", 19, raising=False)
    monkeypatch.setattr(signal, "SIGCONT", 18, raising=False)
    monkeypatch.setattr(H.os, "name", "posix")
    rs = H._HlsSession("r:1", 0, str(tmp_path), _P(), tmp_path / "e.log",
                       highest_written=0, highest_produced=20, remote_source=True)
    rs.sync_throttle()
    assert sigs == [] and not rs.throttled

    # transcoding_sessions excludes copy-only casts
    H.close_all()
    copy_s = H._HlsSession("c:1", 0, str(tmp_path), _P(), tmp_path / "e1.log", copy=True, enc=None)
    enc_s = H._HlsSession("c:2", 0, str(tmp_path), _P(), tmp_path / "e2.log", copy=False, enc=hwaccel.CPU)
    with H._lock:
        H._sessions["c:1"] = copy_s
        H._sessions["c:2"] = enc_s
    assert H.watching_sessions() == 2
    assert H.transcoding_sessions() == 1
    assert H.cpu_transcoding_sessions() == 1
    with H._lock:
        H._sessions.clear()

    # mp4_codecs splits WebM VP9 direct play from fMP4 VP9 copyable
    with app.test_request_context("/x?codecs=h264,vp9&mp4_codecs=h264&acodecs=aac"):
        vids, auds = PS._browser_copyable()
        assert "vp9" not in vids and "h264" in vids
        from core.player.auto_quality import Caps
        caps = Caps.from_args(PS.request.args)
        assert "vp9" in caps.codecs  # .webm VP9 direct play still preserved!


def test_media_files_sync_preserves_probed_facts_when_size_unchanged(tmp_path):
    """_set_media_file carries over persisted transcoder facts across library syncs
    when size_bytes matches, and clears them when the file is replaced."""
    from database.video_database import VideoDatabase
    db = VideoDatabase(str(tmp_path / "v.db"))
    with db.connect() as conn:
        conn.execute("INSERT INTO movies (id, title, sort_title) VALUES (1, 'Dune', 'dune')")
        VideoDatabase._set_media_file(conn, "movie_id", 1, {
            "relative_path": "/m/dune.mkv", "size_bytes": 5000, "video_codec": "hevc",
        })
        conn.execute(
            "UPDATE media_files SET bit_depth = 10, pix_fmt = 'yuv420p10le', "
            "interlaced = 1, video_bitrate_kbps = 14500 WHERE movie_id = 1"
        )
        conn.commit()
    # Rescan with same size preserves all 4 facts
    with db.connect() as conn:
        VideoDatabase._set_media_file(conn, "movie_id", 1, {
            "relative_path": "/m/dune.mkv", "size_bytes": 5000, "video_codec": "hevc",
        })
        row = conn.execute(
            "SELECT bit_depth, pix_fmt, interlaced, video_bitrate_kbps FROM media_files WHERE movie_id = 1"
        ).fetchone()
    assert tuple(row) == (10, "yuv420p10le", 1, 14500)
    # Replaced file (different size) clears stale facts to NULL
    with db.connect() as conn:
        VideoDatabase._set_media_file(conn, "movie_id", 1, {
            "relative_path": "/m/dune.mkv", "size_bytes": 9999, "video_codec": "h264",
        })
        row2 = conn.execute(
            "SELECT bit_depth, pix_fmt, interlaced, video_bitrate_kbps FROM media_files WHERE movie_id = 1"
        ).fetchone()
    assert tuple(row2) == (None, None, None, None)
