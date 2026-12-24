"""Dec 13 2026: a GTX 1080 asked to decode AV1 doesn't fail, it says so for
every frame and writes nothing. HLS segments 504'd for minutes and a TV sat
at 33%; and stopping a conversion run through scoop's ffmpeg shim left the
real ffmpeg running for hours."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

from core.player import hwaccel

REFUSAL = ("[av1 @ 0x1] Hardware is lacking required capabilities\n"
           "[av1 @ 0x1] Your platform doesn't support hardware accelerated AV1 decoding.\n")


def test_ffmpegs_refusal_is_recognised():
    assert hwaccel.decode_refused(REFUSAL)
    assert hwaccel.decode_refused("Failed setup for format cuda: hwaccel initialisation returned error")
    assert not hwaccel.decode_refused("frame=  120 fps= 60 q=28.0 speed=2.4x")
    assert not hwaccel.decode_refused("")


def test_a_stuck_hls_session_goes_to_the_cpu(tmp_path, monkeypatch):
    from core.player import hls_cast as H

    err = tmp_path / "err.log"
    err.write_text(REFUSAL)
    proc = SimpleNamespace(poll=lambda: None)
    sess = SimpleNamespace(hw_decode=("av1", 8), proc=proc, out_dir=str(tmp_path),
                           read_stderr_tail=lambda n=300: err.read_text()[-n:])
    assert H._gpu_decode_stuck(sess, time.monotonic()) is True
    # quiet, early, nothing written yet: still starting
    err.write_text("")
    assert H._gpu_decode_stuck(sess, time.monotonic()) is False
    # quiet past the stall limit: a hang
    assert H._gpu_decode_stuck(sess, time.monotonic() - hwaccel.DECODE_STALL_SECONDS - 1) is True
    # a segment out: it works, whatever it said
    (tmp_path / "seg_0.ts").write_bytes(b"x")
    assert H._gpu_decode_stuck(sess, time.monotonic() - 100) is False
    # a CPU session is never judged this way
    (tmp_path / "seg_0.ts").unlink()
    assert H._gpu_decode_stuck(SimpleNamespace(**{**sess.__dict__, "hw_decode": None}),
                               time.monotonic() - 100) is False


def test_the_stream_converter_stops_a_refused_gpu_decode(monkeypatch):
    """the read for the first bytes waited forever; now the run is killed and
    the CPU retry can start"""
    from core.player import transcode as T

    script = ("import sys,time\n"
              f"sys.stderr.write({REFUSAL!r}); sys.stderr.flush()\n"
              "time.sleep(60)\n")
    err_file = tempfile.TemporaryFile()
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE,
                            stderr=err_file, stdin=subprocess.DEVNULL)
    run = T._Run.__new__(T._Run)
    run.proc, run.err_file = proc, err_file
    run.job = SimpleNamespace(hw_decode=("av1", 8), cpu_cmd=["ffmpeg"])
    started = time.monotonic()
    data = run._prime()
    assert data == b""
    assert time.monotonic() - started < 10
    # windows takes a moment to end what was killed. never killed, it runs 60 s
    assert proc.wait(timeout=10) is not None
    err_file.close()


def test_a_scoop_shim_resolves_to_the_real_ffmpeg(tmp_path):
    from core.podcast_post_processor import real_binary

    real = tmp_path / "apps" / "ffmpeg.exe"
    real.parent.mkdir()
    real.write_bytes(b"")
    shim = tmp_path / "shims" / "ffmpeg.exe"
    shim.parent.mkdir()
    shim.write_bytes(b"")
    (tmp_path / "shims" / "ffmpeg.shim").write_text(f'path = "{real}"\n')
    assert real_binary(str(shim)) == str(real)
    # no shim file, or one naming nothing that exists: the path as found
    assert real_binary(str(real)) == str(real)
    (tmp_path / "shims" / "ffmpeg.shim").write_text('path = "/nowhere/ffmpeg.exe"\n')
    assert real_binary(str(shim)) == str(shim)
    assert real_binary(None) is None


def test_ts_segments_never_copy_av1_or_vp9():
    """a roku that decodes av1 from a file still can't play it copied into
    the mpeg-ts segments its HLS uses: the picture is converted there"""
    from types import SimpleNamespace as NS
    from flask import Flask, g

    import api.player_stream as PS

    app = Flask(__name__)
    src = NS(private={"video_codec": "av1", "audio_codec": "opus", "height": 2160}, mode="file", path="x")
    q = "/?containers=mp4,ts&codecs=av1,h264,hevc&acodecs=aac,mp3"
    with app.test_request_context(q):
        assert PS._plan_for(src, "original").copy_video is True      # a file it may play as is
        PS._mark_ts_segments()
        assert g.ts_segments is True
        assert PS._plan_for(src, "original").copy_video is False     # but not inside ts
    with app.test_request_context(q):
        PS._mark_ts_segments()
        hevc = NS(private={"video_codec": "hevc", "audio_codec": "aac", "height": 1080}, mode="file", path="x")
        assert PS._plan_for(hevc, "original").copy_video is True
