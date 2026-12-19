"""a downloaded youtube file is judged by its codecs (roku: picture, no sound).

youtube downloads are never scanned like library files, so their codecs were
never read: every one was a "maybe", and a roku direct-played opus audio it
can't decode. locate reads them with ffprobe now."""

from __future__ import annotations

import json
import sqlite3
import subprocess

import pytest

from core.player.sources import youtube as yt
from core.video.direct_play import device_verdict

_PROBE = {"format": {"duration": "612.4"},
          "streams": [{"codec_type": "video", "codec_name": "av1", "height": 1080},
                      {"codec_type": "audio", "codec_name": "opus"},
                      {"codec_type": "subtitle", "codec_name": "mov_text"}]}


@pytest.fixture()
def gmm(tmp_path, monkeypatch):
    f = tmp_path / "gmm.mp4"
    f.write_bytes(b"x")
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute("CREATE TABLE video_download_history (source, outcome, pruned_at, media_id, dest_path, completed_at)")
    conn.execute("CREATE TABLE youtube_channel_videos (youtube_id, duration)")
    conn.execute("INSERT INTO video_download_history VALUES ('youtube','completed',NULL,'hQbUSiVpq1I',?,1)", (str(f),))

    class _Conn:
        def execute(self, *a):
            return conn.execute(*a)

        def close(self):
            pass

    class _Db:
        def _get_connection(self):
            return _Conn()

    import api.video
    import core.video.path_resolver as pr
    monkeypatch.setattr(api.video, "get_video_db", lambda: _Db())
    monkeypatch.setattr(pr, "resolve_video_file_path", lambda p, dirs, **k: p)
    monkeypatch.setattr(pr, "video_base_dirs", lambda db: [])
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(_PROBE), "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(yt, "_PROBE_CACHE", {})
    return calls


def test_a_youtube_file_carries_its_codecs(gmm):
    src = yt.locate("hQbUSiVpq1I")
    assert src.verdict["video"] == "av1" and src.verdict["audio"] == "opus"
    assert src.private == {"video_codec": "av1", "audio_codec": "opus", "height": 1080, "dynamic_range": None}
    assert src.duration == pytest.approx(612.4)


def test_a_youtube_hdr_upload_says_so(gmm, monkeypatch):
    """an HDR upload (PQ or HLG) is tone mapped for an SDR screen and kept
    as HDR for an HDR one that plays HEVC: both need to know it's HDR"""
    hdr = {**_PROBE, "streams": [{**_PROBE["streams"][0], "height": 2160, "color_transfer": "smpte2084"},
                                 *_PROBE["streams"][1:]]}
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, json.dumps(hdr), ""))
    src = yt.locate("hQbUSiVpq1I")
    assert (src.private["height"], src.private["dynamic_range"]) == (2160, "HDR10")


def test_a_roku_is_told_it_cant_direct_play_opus(gmm):
    src = yt.locate("hQbUSiVpq1I")
    judged = device_verdict(src.verdict, containers={".mp4", ".mov", ".ts"},
                            video={"h264", "hevc", "av1"}, audio={"aac", "mp3", "ac3", "eac3"})
    assert judged["verdict"] == "no"
    assert "opus" in " ".join(judged["reasons"])


def test_the_probe_runs_once_per_file(gmm):
    yt.locate("hQbUSiVpq1I")
    yt.locate("hQbUSiVpq1I")
    assert len(gmm) == 1
