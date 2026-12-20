"""tests for Wave C (AI Subtitles auto-sync preview/apply & translation)."""

from __future__ import annotations

from pathlib import Path

from flask import Flask

from api.subtitle_tools import bp as subtitle_tools_bp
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
