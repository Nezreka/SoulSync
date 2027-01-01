"""Tests for TimeSync music streaming support: MP3 target conversion,
cached rhythm beatmap extraction, and guest party route allow-listing.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from core.player import beatmap as BM
from core.player import share_links as SL
from core.player import song_convert as SC


def _fake_request(args):
    return SimpleNamespace(args=args)


def test_mp3_plan_native_passthrough_and_transcode():
    # Native stereo MP3 needs no conversion.
    mp3_facts = SC.Facts(codec="mp3", bits=16, rate=44100, channels=2, duration=180.0)
    assert SC.mp3_plan(".mp3", mp3_facts).needed is False

    # FLAC / M4A / Opus convert to cached stereo MP3.
    flac_facts = SC.Facts(codec="flac", bits=24, rate=96000, channels=2, duration=210.0)
    plan = SC.mp3_plan(".flac", flac_facts, kbps=192)
    assert plan.needed is True
    assert plan.target == "mp3"
    assert plan.mime == "audio/mpeg"
    assert plan.kbps == 192
    assert plan.rate == 48000

    # Multichannel audio downmixes to stereo.
    multi = SC.Facts(codec="aac", bits=16, rate=44100, channels=6, duration=120.0)
    mplan = SC.mp3_plan(".m4a", multi, kbps=256)
    assert mplan.target == "mp3"
    assert mplan.channels == 2
    assert mplan.kbps == 256

    cmd = SC.command("ffmpeg", "/music/song.flac", "/cache/out.mp3", mplan)
    assert "-c:a" in cmd and "libmp3lame" in cmd
    assert "-b:a" in cmd and "256k" in cmd
    assert "-ac" in cmd and "2" in cmd
    assert cmd[-2:] == ["mp3", "/cache/out.mp3"]


def test_wanted_format_validation():
    assert SC.wanted_format(_fake_request({"format": "mp3"})) == "mp3"
    assert SC.wanted_format(_fake_request({"format": "MP3"})) == "mp3"
    assert SC.wanted_format(_fake_request({"format": "flac"})) == ""
    assert SC.wanted_format(_fake_request({})) == ""


def test_beatmap_from_synthetic_120bpm_pcm():
    sr = BM.SR
    dur = 12.0
    n = int(sr * dur)
    t = np.arange(n, dtype=np.float32) / float(sr)
    pcm = np.zeros(n, dtype=np.float32)

    # Inject crisp 120 BPM kick (low, 70 Hz), vocal/lead (mid, 880 Hz), and hat (high, 5200 Hz).
    offset = 0.25
    beat = 0.5  # 120 BPM
    k = 0
    while offset + k * beat < dur - 0.1:
        pos = int((offset + k * beat) * sr)
        span = int(0.06 * sr)
        seg_t = np.arange(span, dtype=np.float32) / float(sr)
        env = np.exp(-seg_t * 45.0)
        pcm[pos:pos + span] += 0.8 * env * np.sin(2.0 * math.pi * 70.0 * seg_t)
        if k % 2 == 1:
            pcm[pos:pos + span] += 0.5 * env * np.sin(2.0 * math.pi * 5200.0 * seg_t)
        if k % 4 == 0:
            pcm[pos:pos + span] += 0.6 * env * np.sin(2.0 * math.pi * 880.0 * seg_t)
        k += 1

    bm = BM.build_from_pcm(42, pcm, sr=sr, bpm_hint=None, duration=dur)
    assert bm["source"] == "analysis"
    assert bm["track_id"] == 42
    assert abs(bm["bpm"] - 120.0) <= 2.5
    assert len(bm["beats"]) >= 20
    assert len(bm["sections"]) >= 1
    assert len(bm["onsets"]["low"]) >= 12
    assert len(bm["onsets"]["high"]) >= 6
    assert len(bm["onsets"]["mid"]) >= 4


def test_beatmap_fallback_and_cache(tmp_path):
    BM.set_root(tmp_path / "beatmaps")
    try:
        fb = BM.bpm_fallback(7, 128.0, 30.0)
        assert fb["source"] == "bpm"
        assert fb["bpm"] == 128.0
        assert len(fb["beats"]) > 60

        # Non-existent path safely falls back instead of raising.
        missing = BM.for_file(9, str(tmp_path / "missing.flac"), bpm_hint=110.0, duration=20.0)
        assert missing["source"] == "bpm"
        assert missing["bpm"] == 110.0
    finally:
        BM.set_root(None)


def test_share_link_visit_routes_include_beatmap():
    assert "/api/player/beatmap/track/<int:track_id>" in SL.VISIT_ROUTES
    extractor = SL.VISIT_ROUTES["/api/player/beatmap/track/<int:track_id>"]
    assert extractor({"track_id": 99}) == ("track", "99")


def test_timesync_device_always_hides_explicit():
    from flask import Flask, g
    from core.player.sources import music as M

    app = Flask(__name__)
    with app.test_request_context("/api/player/playlists"):
        g.device = {"id": 1, "app": "timesync", "kind": "music"}
        assert M.hides_explicit() is True
    with app.test_request_context("/api/player/playlists"):
        g.device = {"id": 1, "app": "TimeSync", "kind": "music"}
        assert M.hides_explicit() is True
