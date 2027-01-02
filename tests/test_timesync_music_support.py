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


def _clicks(bpm, offset, seconds):
    sr = BM.SR
    y = 0.02 * np.random.default_rng(1).standard_normal(int(sr * seconds)).astype(np.float32)
    at, k = offset, 0
    while at < seconds - 0.2:
        for freq, amp in ((70.0, 0.8), (5200.0, 0.4))[:1 + k % 2]:
            t = np.arange(int(0.08 * sr)) / sr
            pos = int(at * sr)
            y[pos:pos + t.size] += (amp * np.exp(-t * 45.0) * np.sin(2 * np.pi * freq * t)).astype(np.float32)
        k += 1
        at = offset + k * 60.0 / bpm
    return y


@pytest.mark.parametrize("bpm,hint", [(123.77, None), (123.77, 124.0), (87.31, None), (171.4, 171.0)])
def test_the_grid_is_still_on_the_beat_at_the_end_of_the_song(bpm, hint):
    """a tag says 124 for 123.77. four minutes later that's most of a beat"""
    bm = BM.build_from_pcm(1, _clicks(bpm, 0.37, 240.0), bpm_hint=hint)
    assert abs(bm["bpm"] - bpm) < 0.02
    real = 0.37 + np.arange(0, 800) * 60.0 / bpm
    off = [np.min(np.abs(real - b)) for b in bm["beats"] if 1 < b < 235]
    assert max(off) < 0.02, "20 ms is nothing a hand can feel"
    early = [float(real[np.argmin(np.abs(real - o))] - o) for o in bm["onsets"]["low"]]
    assert abs(np.median(early)) < 0.02, "every note came 33 ms early"


def test_a_song_is_looked_at_in_pieces_and_it_makes_no_difference(monkeypatch):
    y = _clicks(120.0, 0.1, 30.0)
    monkeypatch.setattr(BM, "BLOCK", 10 ** 9)
    whole = BM._stft_band_flux(y)
    monkeypatch.setattr(BM, "BLOCK", 100)
    for a, b in zip(whole, BM._stft_band_flux(y), strict=True):
        np.testing.assert_allclose(a, b, rtol=1e-4, atol=1e-5)


@pytest.fixture
def maps(tmp_path, monkeypatch):
    BM.set_root(tmp_path / "beatmaps")
    BM._failed.clear()
    BM._demucs_failed.clear()
    BM._demucs_pending.clear()
    monkeypatch.setattr(BM, "DEMUCS_UPGRADE", False)
    yield tmp_path / "beatmaps"
    BM.set_root(None)
    BM._failed.clear()
    BM._demucs_failed.clear()
    BM._demucs_pending.clear()


def test_a_beatmap_is_worked_out_once(maps, tmp_path, monkeypatch):
    from core.analysis import features
    song = tmp_path / "song.flac"
    song.write_bytes(b"x")
    reads = []
    monkeypatch.setattr(features, "_decode", lambda path, **k: reads.append(k) or _clicks(120.0, 0.25, 20.0))
    first = BM.for_file(7, str(song), duration=20.0)
    assert first["source"] == "analysis"
    assert BM.for_file(8, str(song), duration=20.0) == {**first, "track_id": 8}
    assert len(reads) == 1
    # somebody waits: not held back with the background's work
    assert reads[0]["runner"] is features._plain


def test_a_song_that_could_not_be_read_is_tried_again_later(maps, tmp_path, monkeypatch):
    from core.analysis import features
    song = tmp_path / "song.flac"
    song.write_bytes(b"x")
    reads = []

    def asleep(path, **_k):
        reads.append(path)
        raise TimeoutError("the drive")

    monkeypatch.setattr(features, "_decode", asleep)
    for _ in range(3):
        assert BM.for_file(7, str(song), bpm_hint=110.0, duration=20.0)["source"] == "bpm"
    assert len(reads) == 1 and not list(maps.glob("*.json")), "a plain grid isn't kept"
    monkeypatch.setattr(features, "_decode", lambda path, **k: _clicks(110.0, 0.25, 20.0))
    BM._failed.clear()      # ten minutes later
    assert BM.for_file(7, str(song), bpm_hint=110.0, duration=20.0)["source"] == "analysis"
    gone = BM.for_file(9, str(tmp_path / "missing.flac"), bpm_hint=128.0, duration=30.0)
    assert (gone["source"], gone["bpm"], len(gone["beats"]) > 60) == ("bpm", 128.0, True)


def test_only_the_last_ones_are_kept(maps, monkeypatch):
    import os
    monkeypatch.setattr(BM, "KEEP", 2)
    for n in range(4):
        BM._keep(maps / f"{n}.json", {"version": BM.VERSION})
        os.utime(maps / f"{n}.json", (1000 + n, 1000 + n))
    BM._keep(maps / "new.json", {"version": BM.VERSION})
    assert sorted(p.name for p in maps.iterdir()) == ["3.json", "new.json"]


def test_the_route_takes_the_tempo_soulsync_knows(monkeypatch, tmp_path):
    import sqlite3

    from flask import Flask

    import api.player_stream as S
    import database.music_database as mdb
    from core.player import playable
    from core.player.playable import Source
    path = tmp_path / "db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, bpm REAL);
            CREATE TABLE lib2_music_analysis (track_id INTEGER, bpm REAL, error TEXT);
            INSERT INTO lib2_tracks VALUES (1, 124), (2, NULL), (3, 0);
            INSERT INTO lib2_music_analysis VALUES (1, 62, NULL), (2, 99.5, NULL), (3, 88, 'no');""")
    monkeypatch.setattr(mdb, "get_database", lambda: SimpleNamespace(_get_connection=lambda: sqlite3.connect(path)))
    monkeypatch.setattr(playable, "resolve", lambda t, i, part=None: Source("file", "audio/flac", path="x", duration=9.0))
    asked = []
    monkeypatch.setattr(BM, "for_file", lambda tid, p, **k: asked.append(k["bpm_hint"]) or BM.bpm_fallback(tid, 100, 9))
    app = Flask(__name__)
    app.register_blueprint(S.create_blueprint())
    for n in (1, 2, 3):
        body = app.test_client().get(f"/api/player/beatmap/track/{n}").get_json()
        assert body["success"] and body["track_id"] == n
    assert asked == [124.0, 99.5, None]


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


def test_hpss_v2_separates_drums_and_sustained_melodic_parts():
    sr = BM.SR
    dur = 12.0
    n = int(sr * dur)
    rng = np.random.default_rng(7)
    pcm = (0.004 * rng.standard_normal(n)).astype(np.float32)

    # 1) Crisp 120 BPM percussive kick (65 Hz) on beats 0, 2 and broadband snare (240 Hz + 3200 Hz noise crack) on beats 1, 3.
    offset = 0.25
    beat = 0.5
    k = 0
    while offset + k * beat < dur - 0.8:
        pos = int((offset + k * beat) * sr)
        span = int(0.045 * sr)
        seg = np.arange(span, dtype=np.float32) / float(sr)
        env = np.exp(-seg * 65.0)
        if k % 2 == 0:
            pcm[pos:pos + span] += 0.85 * env * np.sin(2.0 * math.pi * 65.0 * seg)
        else:
            crack = rng.standard_normal(span).astype(np.float32)
            pcm[pos:pos + span] += 0.55 * env * np.sin(2.0 * math.pi * 240.0 * seg)
            pcm[pos:pos + span] += 0.45 * env * np.sin(2.0 * math.pi * 3200.0 * seg) + 0.15 * env * crack
        k += 1

    # 2) Sustained harmonic vocal/lead notes (0.7s long!) climbing from 440 Hz -> 1100 Hz every 2 beats.
    freqs = [440.0, 660.0, 880.0, 1100.0]
    for m in range(10):
        pos = int((offset + m * 1.0) * sr)
        span = int(0.70 * sr)
        if pos + span >= n:
            break
        seg = np.arange(span, dtype=np.float32) / float(sr)
        fade = np.minimum(seg / 0.015, 1.0) * np.minimum((0.70 - seg) / 0.04, 1.0)
        f0 = freqs[m % len(freqs)]
        pcm[pos:pos + span] += 0.42 * fade * np.sin(2.0 * math.pi * f0 * seg)

    bm = BM.build_from_pcm(77, pcm, sr=sr, bpm_hint=120.0, duration=dur)
    assert bm["version"] == 2
    assert bm["source"] == "analysis"
    parts = bm["parts"]
    assert len(parts["drums"]["kick"]) >= 6
    assert len(parts["drums"]["snare"]) >= 6
    assert len(parts["vocals"]) >= 5
    # Verify pitch centroids actually vary across the climbing melody and sustained notes register holds > 0.3s!
    pitches = [row[2] for row in parts["vocals"]]
    holds = [row[3] for row in parts["vocals"]]
    assert max(pitches) - min(pitches) >= 0.20, f"expected pitch contour spread, got {pitches}"
    assert any(h >= 0.30 for h in holds), f"expected sustained vocal hold >= 0.30s, got {holds}"


def test_hpss_chunked_matches_unchunked_exactly(monkeypatch):
    y = _clicks(120.0, 0.15, 22.0)
    monkeypatch.setattr(BM, "BLOCK", 10 ** 9)
    whole = BM._stft_hpss_features(y)
    monkeypatch.setattr(BM, "BLOCK", 120)
    chunked = BM._stft_hpss_features(y)
    for k in whole:
        np.testing.assert_allclose(whole[k], chunked[k], rtol=1e-4, atol=1e-5, err_msg=f"mismatch in {k}")


def test_build_from_stems_isolates_parts_and_gates_silence():
    sr = BM.SR
    dur = 12.0
    n = int(sr * dur)
    rng = np.random.default_rng(11)
    drums = (0.001 * rng.standard_normal(n)).astype(np.float32)
    bass = (0.001 * rng.standard_normal(n)).astype(np.float32)
    vocals = (0.001 * rng.standard_normal(n)).astype(np.float32)
    other = (0.001 * rng.standard_normal(n)).astype(np.float32)

    offset = 0.25
    beat = 0.5
    # Drums: 120 BPM kick on 0/2, snare on 1/3 throughout the whole song.
    for k in range(22):
        pos = int((offset + k * beat) * sr)
        span = int(0.045 * sr)
        seg = np.arange(span, dtype=np.float32) / float(sr)
        env = np.exp(-seg * 65.0)
        if k % 2 == 0:
            drums[pos:pos + span] += 0.85 * env * np.sin(2.0 * math.pi * 65.0 * seg)
        else:
            crack = rng.standard_normal(span).astype(np.float32)
            drums[pos:pos + span] += 0.55 * env * np.sin(2.0 * math.pi * 240.0 * seg) + 0.45 * env * np.sin(2.0 * math.pi * 3200.0 * seg) + 0.15 * env * crack

    # Vocals: ONLY sings in the first half (t < 5.5s), completely silent in second half (t >= 6.0s)!
    v_freqs = [330.0, 440.0, 660.0, 880.0]
    for m in range(5):
        pos = int((offset + m * 1.0) * sr)
        span = int(0.65 * sr)
        seg = np.arange(span, dtype=np.float32) / float(sr)
        fade = np.minimum(seg / 0.015, 1.0) * np.minimum((0.65 - seg) / 0.04, 1.0)
        vocals[pos:pos + span] += 0.45 * fade * np.sin(2.0 * math.pi * v_freqs[m % len(v_freqs)] * seg)

    # Bass: sustained 82 Hz / 110 Hz notes every 1s.
    for m in range(10):
        pos = int((offset + m * 1.0) * sr)
        span = int(0.55 * sr)
        seg = np.arange(span, dtype=np.float32) / float(sr)
        bass[pos:pos + span] += 0.5 * np.sin(2.0 * math.pi * (82.4 if m % 2 == 0 else 110.0) * seg)

    # Other (Lead): bright guitar arpeggio ONLY in second half (t >= 6.0s)!
    for m in range(8):
        pos = int((6.25 + m * 0.5) * sr)
        span = int(0.30 * sr)
        seg = np.arange(span, dtype=np.float32) / float(sr)
        other[pos:pos + span] += 0.45 * np.exp(-seg * 6.0) * np.sin(2.0 * math.pi * (660.0 + m * 110.0) * seg)

    mix = drums + bass + vocals + other
    bm = BM.build_from_stems(88, mix, {"drums": drums, "bass": bass, "vocals": vocals, "other": other}, sr=sr, bpm_hint=120.0, duration=dur)
    assert bm["version"] == 2
    assert bm["separation"] == "demucs"
    assert bm["source"] == "analysis"
    assert len(bm["parts"]["drums"]["kick"]) >= 6
    assert len(bm["parts"]["drums"]["snare"]) >= 6
    assert len(bm["parts"]["bass"]) >= 6
    assert len(bm["parts"]["vocals"]) >= 4
    # Silence gate: vocals must NOT fire during the silent instrumental second half (t > 6.5s)!
    assert all(row[0] < 6.5 for row in bm["parts"]["vocals"]), f"phantom vocal notes in silence: {bm['parts']['vocals']}"
    # Lead must NOT fire during the silent first half (t < 5.5s)!
    assert all(row[0] > 5.5 for row in bm["parts"]["lead"]), f"phantom lead notes in silence: {bm['parts']['lead']}"


def test_background_demucs_upgrade_replaces_hpss_cache(maps, tmp_path, monkeypatch):
    from core.analysis import features

    song = tmp_path / "song.flac"
    song.write_bytes(b"mix")
    clicks = _clicks(120.0, 0.25, 16.0)
    monkeypatch.setattr(features, "_decode", lambda path, **k: clicks)

    # First call serves instant HPSS v2.
    first = BM.for_file(12, str(song), bpm_hint=120.0, duration=16.0)
    assert first["separation"] == "hpss"

    # Background upgrade runs separator in temp dir and atomically replaces cache with separation="demucs".
    class FakeSep:
        def separate(self, track_path, out_dir):
            out = {}
            for s in ("drums", "bass", "vocals", "other"):
                p = tmp_path / out_dir / f"{s}.wav"
                p.write_bytes(b"wav")
                out[s] = str(p)
            return out

    key = BM._cache_key(str(song), song.stat().st_size, song.stat().st_mtime_ns, 120.0)
    cache_file = maps / f"{key}.json"
    upgraded = BM._upgrade_with_demucs(key, cache_file, 12, str(song), 120.0, 16.0, separator=FakeSep())
    assert upgraded is not None and upgraded["separation"] == "demucs"
    # Subsequent for_file() returns the upgraded 4-stem demucs beatmap directly from cache!
    second = BM.for_file(12, str(song), bpm_hint=120.0, duration=16.0)
    assert second["separation"] == "demucs"
