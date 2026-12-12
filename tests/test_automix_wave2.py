"""Tests for Wave 2: AutoMix (gapless album segues, Smart Fades, DJ beat/key/phrase
matching, queue flow ordering, and batch analysis/automix API routes)."""

from __future__ import annotations

import json

from flask import Flask

from api.media_analysis import bp as media_analysis_bp
from core.analysis import automix, music_analysis, sonic
from database.music_database import MusicDatabase


def _seed_track(
    db: MusicDatabase,
    *,
    track_id: int,
    album_id: int,
    artist_id: int,
    track_number: int,
    disc_number: int = 1,
    duration_ms: int = 210_000,
    bpm: float | None = 120.0,
    camelot: str | None = "8A",
    leading_silence_s: float = 0.8,
    trailing_silence_s: float = 2.0,
    mix_in_s: float = 1.5,
    mix_out_s: float = 198.0,
    waveform: list[float] | None = None,
    vec: list[float] | None = None,
) -> None:
    music_analysis.ensure_tables(db)
    sonic.ensure_tables(db)
    with db._get_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO lib2_artists (id, name, sort_name) VALUES (?, ?, ?)",
            (artist_id, f"Artist {artist_id}", f"Artist {artist_id}"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO lib2_albums (id, title, primary_artist_id) VALUES (?, ?, ?)",
            (album_id, f"Album {album_id}", artist_id),
        )
        conn.execute(
            "INSERT OR REPLACE INTO lib2_tracks "
            "(id, album_id, title, disc_number, track_number, duration) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (track_id, album_id, f"Track {track_id}", disc_number, track_number, duration_ms),
        )
        wf = waveform if waveform is not None else [0.25, 0.5, 0.75, 0.6]
        conn.execute(
            "INSERT OR REPLACE INTO lib2_music_analysis "
            "(track_id, duration_s, bpm, musical_key, camelot, peak_db, "
            "leading_silence_s, trailing_silence_s, mix_in_s, mix_out_s, waveform_json, analyzed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1700000000)",
            (
                track_id,
                duration_ms / 1000.0,
                bpm,
                "A minor",
                camelot,
                -1.0,
                leading_silence_s,
                trailing_silence_s,
                mix_in_s,
                mix_out_s,
                json.dumps(wf),
            ),
        )
        if vec is not None:
            conn.execute(
                "INSERT OR REPLACE INTO sonic_embeddings (track_id, vector_json, updated_at) "
                "VALUES (?, ?, 1700000000)",
                (track_id, json.dumps(vec)),
            )
        conn.commit()


def test_best_bpm_ratio_direct_half_double_and_six_percent_cap():
    # Direct within ±6%: 124 -> 120 needs 124/120 = 1.0333
    ratio, matched = automix.best_bpm_ratio(124.0, 120.0)
    assert matched is True
    assert 0.94 <= ratio <= 1.06
    assert abs(ratio - (124.0 / 120.0)) < 0.001

    # Half-time / double-time lock: 140 BPM -> 72 BPM (140 * 0.5 / 72 = 0.9722)
    ratio_half, matched_half = automix.best_bpm_ratio(140.0, 72.0)
    assert matched_half is True
    assert 0.94 <= ratio_half <= 1.06
    assert abs(ratio_half - (70.0 / 72.0)) < 0.001

    # Double-time lock: 68 BPM -> 134 BPM (68 * 2 / 134 = 1.0149)
    ratio_dbl, matched_dbl = automix.best_bpm_ratio(68.0, 134.0)
    assert matched_dbl is True
    assert abs(ratio_dbl - (136.0 / 134.0)) < 0.001

    # Outside ±6% cap: 120 -> 100 (20% gap) must NOT tempo-match
    ratio_far, matched_far = automix.best_bpm_ratio(120.0, 100.0)
    assert matched_far is False
    assert ratio_far == 1.0

    # Exact ±6% boundaries: 127.2/120 = 1.06 and 112.8/120 = 0.94 match and clamp inside [0.94, 1.06]
    r_hi, m_hi = automix.best_bpm_ratio(127.2, 120.0)
    assert m_hi is True and 0.94 <= r_hi <= 1.06
    r_lo, m_lo = automix.best_bpm_ratio(112.8, 120.0)
    assert m_lo is True and 0.94 <= r_lo <= 1.06
    # Just outside ±6%: 128/120 = 1.0667 must NOT match
    r_over, m_over = automix.best_bpm_ratio(128.0, 120.0)
    assert m_over is False and r_over == 1.0


def test_transition_plan_when_one_side_has_no_analysis():
    analyzed = {
        "duration_s": 200.0,
        "bpm": 122.0,
        "camelot": "8A",
        "leading_silence_s": 0.5,
        "trailing_silence_s": 2.0,
        "mix_in_s": 1.0,
        "mix_out_s": 192.0,
    }
    meta_a = {"album_id": 1, "disc_number": 1, "track_number": 1, "duration_s": 200.0}
    meta_b = {"album_id": 2, "disc_number": 1, "track_number": 1, "duration_s": 180.0}
    same_b = {"album_id": 1, "disc_number": 1, "track_number": 2, "duration_s": 180.0}

    # Next track missing analysis -> Smart Fades and DJ both degrade cleanly (no crash, tempo_ratio 1.0)
    sf_next_missing = automix.compute_transition_plan(
        analyzed, None, mode="smart_fades", curr_meta=meta_a, next_meta=meta_b
    )
    assert sf_next_missing["kind"] == "smart_fade"
    assert sf_next_missing["fade_s"] >= automix.MIN_FADE_S
    assert sf_next_missing["mix_in_s"] == 0.0

    dj_next_missing = automix.compute_transition_plan(
        analyzed, None, mode="dj", curr_meta=meta_a, next_meta=meta_b
    )
    assert dj_next_missing["kind"] == "dj_mix"
    assert dj_next_missing["tempo_matched"] is False
    assert dj_next_missing["tempo_ratio"] == 1.0

    # Current track missing analysis -> DJ falls back cleanly to smart_fade with duration from meta
    dj_curr_missing = automix.compute_transition_plan(
        None, analyzed, mode="dj", curr_meta=meta_a, next_meta=meta_b
    )
    assert dj_curr_missing["kind"] == "smart_fade"
    assert dj_curr_missing["mix_out_s"] > 0
    assert dj_curr_missing["fade_s"] >= automix.MIN_FADE_S

    # Same-album consecutive tracks stay gapless even when analysis is missing on one side
    alb_missing = automix.compute_transition_plan(
        analyzed, None, mode="smart_fades", curr_meta=meta_a, next_meta=same_b
    )
    assert alb_missing["kind"] == "gapless_album"
    assert alb_missing["fade_s"] == 0.0


def test_continuous_album_segue_protects_albums_and_concept_segues():
    # Consecutive tracks on the same album -> gapless
    assert automix.is_continuous_album_segue(
        {"album_id": 5, "disc_number": 1, "track_number": 2},
        {"album_id": 5, "disc_number": 1, "track_number": 3},
    ) is True

    # Disc boundary D1T10 -> D2T1 on same album -> gapless
    assert automix.is_continuous_album_segue(
        {"album_id": 5, "disc_number": 1, "track_number": 10},
        {"album_id": 5, "disc_number": 2, "track_number": 1},
    ) is True

    # Same album non-consecutive, but zero-silence live/concept segue -> gapless
    assert automix.is_continuous_album_segue(
        {"album_id": 5, "disc_number": 1, "track_number": 4},
        {"album_id": 5, "disc_number": 1, "track_number": 8},
        {"trailing_silence_s": 0.1},
        {"leading_silence_s": 0.05},
    ) is True

    # Same album non-consecutive WITH silence -> allowed to fade
    assert automix.is_continuous_album_segue(
        {"album_id": 5, "disc_number": 1, "track_number": 4},
        {"album_id": 5, "disc_number": 1, "track_number": 8},
        {"trailing_silence_s": 2.4},
        {"leading_silence_s": 1.2},
    ) is False

    # Different albums -> allowed to fade
    assert automix.is_continuous_album_segue(
        {"album_id": 5, "disc_number": 1, "track_number": 2},
        {"album_id": 6, "disc_number": 1, "track_number": 3},
    ) is False


def test_compute_transition_plan_modes_and_album_override():
    curr_a = {
        "duration_s": 210.0,
        "bpm": 120.0,
        "camelot": "8A",
        "leading_silence_s": 0.5,
        "trailing_silence_s": 3.0,
        "mix_in_s": 1.0,
        "mix_out_s": 200.0,
    }
    next_a = {
        "duration_s": 200.0,
        "bpm": 124.0,
        "camelot": "9A",
        "leading_silence_s": 1.0,
        "trailing_silence_s": 2.0,
        "mix_in_s": 2.5,
        "mix_out_s": 192.0,
    }
    diff_curr = {"album_id": 1, "disc_number": 1, "track_number": 1}
    diff_next = {"album_id": 2, "disc_number": 1, "track_number": 1}
    same_next = {"album_id": 1, "disc_number": 1, "track_number": 2}

    # Off mode -> true gapless
    off_plan = automix.compute_transition_plan(
        curr_a, next_a, mode="off", curr_meta=diff_curr, next_meta=diff_next
    )
    assert off_plan["kind"] == "gapless"
    assert off_plan["fade_s"] == 0.0
    assert off_plan["tempo_ratio"] == 1.0

    # Album consecutive tracks -> gapless_album even in Smart Fades and DJ modes
    for m in ("smart_fades", "dj"):
        alb_plan = automix.compute_transition_plan(
            curr_a, next_a, mode=m, curr_meta=diff_curr, next_meta=same_next
        )
        assert alb_plan["kind"] == "gapless_album"
        assert alb_plan["fade_s"] == 0.0
        assert alb_plan["reason"] == "album_segue"

    # Smart Fades -> trims trailing silence/outro and enters at next mix_in_s
    sf_plan = automix.compute_transition_plan(
        curr_a, next_a, mode="smart_fades", curr_meta=diff_curr, next_meta=diff_next
    )
    assert sf_plan["kind"] == "smart_fade"
    assert sf_plan["fade_s"] >= 4.0
    assert sf_plan["mix_in_s"] == 2.5
    assert sf_plan["mix_out_s"] < 207.0
    assert sf_plan["tempo_ratio"] == 1.0

    # DJ mode with compatible Camelot (8A -> 9A) and ±3.3% BPM -> 16-beat phrase, beat-matched
    dj_plan = automix.compute_transition_plan(
        curr_a, next_a, mode="dj", curr_meta=diff_curr, next_meta=diff_next
    )
    assert dj_plan["kind"] == "dj_mix"
    assert dj_plan["tempo_matched"] is True
    assert 0.94 <= dj_plan["tempo_ratio"] <= 1.06
    assert dj_plan["phrase_beats"] == 16
    assert dj_plan["camelot_score"] == 1.0
    # Snapped to 120 BPM beat grid (0.5s increments)
    assert abs((dj_plan["mix_out_s"] / 0.5) - round(dj_plan["mix_out_s"] / 0.5)) < 0.005

    # DJ mode with clashing Camelot (8A -> 2B) -> falls back to shorter 8-beat phrase
    clash_next = dict(next_a, camelot="2B", bpm=90.0)
    dj_clash = automix.compute_transition_plan(
        curr_a, clash_next, mode="dj", curr_meta=diff_curr, next_meta=diff_next
    )
    assert dj_clash["kind"] == "dj_mix"
    assert dj_clash["phrase_beats"] == 8
    assert dj_clash["tempo_matched"] is False
    assert dj_clash["tempo_ratio"] == 1.0


def test_order_tracks_for_flow_pins_seed_and_groups_compatible_tracks(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "flow.db"))
    monkeypatch.setattr(sonic, "_index", None)
    monkeypatch.setattr(sonic, "_index_db", None)

    # Cluster A (tracks 10, 11, 12): ~120 BPM, Camelot 8A/9A, bright vector [1, 0, 0, 0]
    _seed_track(db, track_id=10, album_id=1, artist_id=1, track_number=1, bpm=120.0, camelot="8A", vec=[1.0, 0.0, 0.0, 0.0])
    _seed_track(db, track_id=11, album_id=2, artist_id=2, track_number=1, bpm=122.0, camelot="8A", vec=[0.98, 0.2, 0.0, 0.0])
    _seed_track(db, track_id=12, album_id=3, artist_id=3, track_number=1, bpm=124.0, camelot="9A", vec=[0.95, 0.3, 0.0, 0.0])

    # Cluster B (tracks 20, 21, 22): ~85 BPM, Camelot 2B/3B, warm vector [0, 0, 1, 0]
    _seed_track(db, track_id=20, album_id=4, artist_id=4, track_number=1, bpm=84.0, camelot="2B", vec=[0.0, 0.0, 1.0, 0.0])
    _seed_track(db, track_id=21, album_id=5, artist_id=5, track_number=1, bpm=86.0, camelot="2B", vec=[0.0, 0.1, 0.99, 0.0])
    _seed_track(db, track_id=22, album_id=6, artist_id=6, track_number=1, bpm=88.0, camelot="3B", vec=[0.0, 0.2, 0.98, 0.0])

    # Scrambled input alternating clusters; seed is track 10 (placed mid-list on purpose)
    scrambled = [20, 11, 21, 10, 22, 12]
    res = automix.order_tracks_for_flow(db, scrambled, seed_track_id=10)
    ordered = res["track_ids"]

    # Seed MUST stay pinned at index 0 and all tracks preserved.
    assert ordered[0] == 10
    assert set(ordered) == set(scrambled)
    assert len(ordered) == len(scrambled)
    # Cluster A (10, 11, 12) should stay together in the first half before transitioning to Cluster B.
    assert set(ordered[:3]) == {10, 11, 12}
    assert set(ordered[3:]) == {20, 21, 22}
    assert res["metrics"]["analyzed_count"] == 6
    assert res["metrics"]["avg_camelot"] >= 0.7


def test_automix_api_routes_batch_plan_and_flow(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "api_automix.db"))
    monkeypatch.setattr(sonic, "_index", None)
    monkeypatch.setattr(sonic, "_index_db", None)
    _seed_track(db, track_id=1, album_id=10, artist_id=1, track_number=1, bpm=120.0, camelot="8A", vec=[1.0, 0.0])
    _seed_track(db, track_id=2, album_id=10, artist_id=1, track_number=2, bpm=122.0, camelot="8A", vec=[0.95, 0.1])
    _seed_track(db, track_id=3, album_id=20, artist_id=2, track_number=1, bpm=124.0, camelot="9A", vec=[0.9, 0.2])

    app = Flask(__name__)
    app.secret_key = "test-automix"
    app.register_blueprint(media_analysis_bp)

    monkeypatch.setattr("api.media_analysis._music_db", lambda: db)
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)

    client = app.test_client()

    # 1. Batch tracks analysis
    r_batch = client.get("/api/analysis/tracks?ids=1,2,3")
    assert r_batch.status_code == 200
    body_b = r_batch.get_json()
    assert body_b["success"] is True
    assert set(body_b["tracks"].keys()) == {"1", "2", "3"}
    assert body_b["tracks"]["1"]["bpm"] == 120.0

    # 2. Plan: consecutive album tracks 1 -> 2 stay gapless_album even in DJ mode
    r_alb = client.post(
        "/api/analysis/automix/plan",
        json={"current_track_id": 1, "next_track_id": 2, "mode": "dj"},
    )
    assert r_alb.status_code == 200
    assert r_alb.get_json()["transition"]["kind"] == "gapless_album"

    # 3. Plan: different album 1 -> 3 in DJ mode beat-matches
    r_dj = client.post(
        "/api/analysis/automix/plan",
        json={"current_track_id": 1, "next_track_id": 3, "mode": "dj"},
    )
    assert r_dj.status_code == 200
    tr = r_dj.get_json()["transition"]
    assert tr["kind"] == "dj_mix"
    assert tr["tempo_matched"] is True

    # 4. Plan: invalid mode rejected with 400
    r_bad = client.post(
        "/api/analysis/automix/plan",
        json={"current_track_id": 1, "next_track_id": 3, "mode": "turbo"},
    )
    assert r_bad.status_code == 400

    # 5. Flow route pins seed track and returns ordered IDs
    r_flow = client.post(
        "/api/analysis/automix/flow",
        json={"track_ids": [3, 1, 2], "seed_track_id": 1},
    )
    assert r_flow.status_code == 200
    flow_body = r_flow.get_json()
    assert flow_body["success"] is True
    assert flow_body["track_ids"][0] == 1
    assert set(flow_body["track_ids"]) == {1, 2, 3}
