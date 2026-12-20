"""tests for Wave C (AI Subtitles auto-sync preview/apply & translation) and
Wave D (Segmented HLS VOD transcoding, capability negotiation, HDR tone-mapping)."""

from __future__ import annotations

from pathlib import Path

from flask import Flask

from api.subtitle_tools import bp as subtitle_tools_bp
from core.player import hls_vod
from core.video.subtitles import sync_preview, translate

SAMPLE_SRT = """1
00:00:01,000 --> 00:00:03,500
Hello world!

2
00:00:05,000 --> 00:00:08,000
Second line here.
"""


def test_subtitle_sync_preview_apply_and_translation(tmp_path, monkeypatch):
    srt = tmp_path / "Movie (2024).en.srt"
    srt.write_text(SAMPLE_SRT, encoding="utf-8")

    # 1. preview manual +1500ms shift without modifying disk
    prev = sync_preview.preview_sync(str(srt), offset_ms=1500)
    assert prev["changed"] is True
    assert prev["median_shift_ms"] == 1500
    assert prev["sample_after"][0]["start_ms"] == 2500
    # original file untouched
    assert "00:00:01,000" in srt.read_text(encoding="utf-8")

    # 2. apply shift atomically
    applied = sync_preview.apply_sync(str(srt), synced_srt=prev["synced_srt"])
    assert applied["cues"] == 2
    assert "00:00:02,500" in srt.read_text(encoding="utf-8")

    # 3. translate writes <stem>.es.srt beside the original without overwriting .en.srt
    def fake_translator(lines, src, tgt):
        assert src == "en" and tgt == "es"
        return [f"[{tgt}] {ln}" for ln in lines]

    out_path = translate.translate_subtitle_file(
        str(srt), source_lang="en", target_lang="es", translator=fake_translator
    )
    assert Path(out_path).name == "Movie (2024).es.srt"
    es_text = Path(out_path).read_text(encoding="utf-8")
    assert "[es] Hello world!" in es_text
    assert "00:00:02,500 --> 00:00:05,000" in es_text
    # original .en.srt still intact
    assert "Hello world!" in srt.read_text(encoding="utf-8")

    # 4. verify @admin_only on mutating subtitle routes
    app = Flask(__name__)
    app.secret_key = "test-sub"
    app.register_blueprint(subtitle_tools_bp)
    c = app.test_client()
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: False)
    assert c.post("/api/video/subtitles/sync/preview", json={"srt_path": str(srt), "offset_ms": 500}).status_code == 403
    assert c.post("/api/video/subtitles/translate", json={"srt_path": str(srt), "target_lang": "fr"}).status_code == 403


def test_hls_vod_negotiation_tonemap_quality_switch_and_reaping(tmp_path):
    # 1. HDR HEVC + AC3 to SDR browser -> transcodes video with HDR->SDR tone-mapping + AAC audio
    plan_sdr = hls_vod.negotiate_profile(
        {"video_codec": "hevc", "audio_codec": "ac3", "height": 2160, "color_transfer": "smpte2084"},
        quality="1080p",
        client_video_codecs=["h264"],
        client_audio_codecs=["aac", "opus"],
        hdr_supported=False,
    )
    assert plan_sdr.copy_video is False
    assert plan_sdr.copy_audio is False
    assert plan_sdr.tonemap is True
    cmd = hls_vod.build_hls_command("/movies/dune.mkv", str(tmp_path), plan_sdr, start_s=120.0)
    assert "-ss" in cmd and "120.000" in cmd
    vf_idx = cmd.index("-vf")
    assert "tonemap=tonemap=hable" in cmd[vf_idx + 1]
    assert "1080" in cmd[vf_idx + 1]

    # 2. H.264 + AAC to browser at original -> pure copy (zero transcode cost)
    plan_copy = hls_vod.negotiate_profile(
        {"video_codec": "h264", "audio_codec": "aac", "height": 1080},
        quality="original",
        client_video_codecs=["h264"],
        client_audio_codecs=["aac"],
    )
    assert plan_copy.copy_video is True
    assert plan_copy.copy_audio is True
    assert plan_copy.tonemap is False

    # 3. Session manager: mid-stream quality switch replaces old session & frees slot, idle reaper cleans up
    stopped = []

    class FakeProc:
        def __init__(self, tag):
            self.tag = tag

        def terminate(self):
            stopped.append(self.tag)

    spawned = []
    mgr = hls_vod.HlsVodManager(
        cache_root=str(tmp_path / "hls"),
        idle_seconds=10.0,
        max_sessions=1,
        spawner=lambda cmd, _d: (spawned.append(cmd), FakeProc(len(spawned)))[1],
    )
    s1 = mgr.start("/movies/dune.mkv", plan_sdr, start_s=0.0)
    assert mgr.active_count() == 1
    # switching quality replaces s1 even when max_sessions=1
    s2 = mgr.start("/movies/dune.mkv", plan_copy, start_s=45.0, replace_session_id=s1["session_id"])
    assert mgr.active_count() == 1
    assert s2["session_id"] != s1["session_id"]
    assert 1 in stopped

    # idle reaper stops abandoned sessions
    reaped = mgr.reap_idle(now=9e12)
    assert reaped == 1
    assert mgr.active_count() == 0
