"""AutoMix engine: Smart Fades, DJ beat/key/phrase transitions, concept-album
gapless detection, and sonic/Camelot/BPM queue "flow" ordering (Wave 2).

Builds directly on ``core/analysis/music_analysis.py`` (``lib2_music_analysis``)
and ``core/analysis/sonic.py`` (48-dim sonic embeddings + Camelot compatibility).
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from core.analysis import music_analysis, sonic

logger = logging.getLogger(__name__)

AUTOMIX_MODES = frozenset({"off", "smart_fades", "dj"})

# Hard cap on DJ tempo matching: ±6% max so pitch/timbre stays natural.
MAX_TEMPO_SHIFT = 0.06

# Edge silence threshold (seconds) for detecting continuous live/concept album segues.
CONTINUOUS_SEGUE_SILENCE_S = 0.25

DEFAULT_SMART_FADE_S = 4.0
MIN_FADE_S = 1.5
MAX_FADE_S = 12.0


def best_bpm_ratio(
    from_bpm: Optional[float],
    to_bpm: Optional[float],
    max_shift: float = MAX_TEMPO_SHIFT,
) -> Tuple[float, bool]:
    """Return ``(playback_rate_for_incoming, matched)`` within ``±max_shift``.

    Checks direct tempo, half-time (0.5x), and double-time (2x) so a 70 BPM
    half-time track can lock smoothly onto a 140 BPM track. Never exceeds
    ``±max_shift`` (default ±6%, i.e. 0.94..1.06).
    """
    if not from_bpm or not to_bpm:
        return 1.0, False
    try:
        a = float(from_bpm)
        b = float(to_bpm)
    except (TypeError, ValueError):
        return 1.0, False
    if a <= 0 or b <= 0 or math.isnan(a) or math.isnan(b):
        return 1.0, False

    best_ratio = 1.0
    best_err = 999.0
    for mult in (1.0, 0.5, 2.0):
        ratio = (a * mult) / b
        err = abs(ratio - 1.0)
        if err < best_err:
            best_err = err
            best_ratio = ratio

    if best_err <= float(max_shift) + 1e-9:
        lo = 1.0 - float(max_shift)
        hi = 1.0 + float(max_shift)
        return round(max(lo, min(hi, best_ratio)), 4), True
    return 1.0, False


def is_continuous_album_segue(
    curr_meta: Optional[Dict[str, Any]],
    next_meta: Optional[Dict[str, Any]],
    curr_analysis: Optional[Dict[str, Any]] = None,
    next_analysis: Optional[Dict[str, Any]] = None,
) -> bool:
    """True when two consecutive tracks belong to the same album in sequence
    (or share a continuous zero-silence concept/live album segue) and must play
    gapless with zero crossfade."""
    if not curr_meta or not next_meta:
        return False
    alb_a = curr_meta.get("album_id")
    alb_b = next_meta.get("album_id")
    if alb_a is None or alb_b is None or str(alb_a) != str(alb_b):
        return False

    # Same album: check sequential track order (disc/track) first.
    tn_a = curr_meta.get("track_number")
    tn_b = next_meta.get("track_number")
    dn_a = curr_meta.get("disc_number") or 1
    dn_b = next_meta.get("disc_number") or 1
    try:
        if tn_a is not None and tn_b is not None:
            ia, ib = int(tn_a), int(tn_b)
            da, db_ = int(dn_a), int(dn_b)
            if (da == db_ and ib == ia + 1) or (db_ == da + 1 and ib == 1):
                return True
        else:
            # Same album without track numbers: protect gapless album playback.
            return True
    except (TypeError, ValueError):
        return True

    # Even if played out of order on the same album, continuous live/concept
    # tracks with near-zero edge silence stay gapless.
    if curr_analysis and next_analysis:
        trail = curr_analysis.get("trailing_silence_s")
        lead = next_analysis.get("leading_silence_s")
        if (
            trail is not None
            and lead is not None
            and float(trail) <= CONTINUOUS_SEGUE_SILENCE_S
            and float(lead) <= CONTINUOUS_SEGUE_SILENCE_S
        ):
            return True
    return False


def compute_transition_plan(
    curr_analysis: Optional[Dict[str, Any]],
    next_analysis: Optional[Dict[str, Any]],
    *,
    mode: str = "smart_fades",
    curr_meta: Optional[Dict[str, Any]] = None,
    next_meta: Optional[Dict[str, Any]] = None,
    max_fade_s: float = MAX_FADE_S,
) -> Dict[str, Any]:
    """Compute the exact transition plan from ``curr`` into ``next``.

    Modes:
    - ``off``: true gapless at track end, 0s fade, 1.0x tempo.
    - ``smart_fades``: skips trailing/leading silence and long outros via
      analysis cue points (``mix_out_s`` / ``mix_in_s``) with equal-power fade.
    - ``dj``: beat-matched (±6% max tempo ease), Camelot-aware, phrase-aligned
      (8-beat or 16-beat) transition snapped to BPM boundaries.
    Album / concept-album segues always override to ``gapless_album`` (0s fade).
    """
    norm_mode = (mode or "smart_fades").strip().lower()
    if norm_mode not in AUTOMIX_MODES:
        norm_mode = "smart_fades"

    ca = curr_analysis or {}
    na = next_analysis or {}
    curr_dur = float(ca.get("duration_s") or (curr_meta or {}).get("duration_s") or 0.0)
    next_dur = float(na.get("duration_s") or (next_meta or {}).get("duration_s") or 0.0)
    cap_fade = max(MIN_FADE_S, min(MAX_FADE_S, float(max_fade_s or MAX_FADE_S)))

    curr_bpm = ca.get("bpm")
    next_bpm = na.get("bpm")
    curr_cam = ca.get("camelot")
    next_cam = na.get("camelot")
    cam_score = sonic.camelot_compatible(curr_cam, next_cam)

    # 1. Off mode -> true gapless, no fade.
    if norm_mode == "off":
        return {
            "mode": "off",
            "kind": "gapless",
            "mix_out_s": round(curr_dur, 3),
            "mix_in_s": 0.0,
            "fade_s": 0.0,
            "tempo_ratio": 1.0,
            "tempo_matched": False,
            "phrase_beats": 0,
            "camelot_score": cam_score,
            "from_bpm": curr_bpm,
            "to_bpm": next_bpm,
            "from_camelot": curr_cam,
            "to_camelot": next_cam,
            "reason": "gapless",
        }

    # 2. Album / concept-album gapless protection -> never fade consecutive album tracks.
    if is_continuous_album_segue(curr_meta, next_meta, ca, na):
        return {
            "mode": norm_mode,
            "kind": "gapless_album",
            "mix_out_s": round(curr_dur, 3),
            "mix_in_s": 0.0,
            "fade_s": 0.0,
            "tempo_ratio": 1.0,
            "tempo_matched": False,
            "phrase_beats": 0,
            "camelot_score": cam_score,
            "from_bpm": curr_bpm,
            "to_bpm": next_bpm,
            "from_camelot": curr_cam,
            "to_camelot": next_cam,
            "reason": "album_segue",
        }

    # Effective usable duration & cue points (skipping silence / quiet outro).
    lead_sil = max(0.0, float(na.get("leading_silence_s") or 0.0))
    trail_sil = max(0.0, float(ca.get("trailing_silence_s") or 0.0))
    raw_mix_in = float(na.get("mix_in_s") or lead_sil or 0.0)
    raw_mix_out = float(ca.get("mix_out_s") or (max(0.0, curr_dur - trail_sil) if curr_dur else 0.0))

    # Guard cue points so short tracks never jump past 25% in or before 65% out.
    if next_dur > 0:
        mix_in_s = max(0.0, min(raw_mix_in, next_dur * 0.25))
    else:
        mix_in_s = max(0.0, min(raw_mix_in, 15.0))

    usable_end = max(0.0, curr_dur - trail_sil) if curr_dur > 0 else 0.0
    if curr_dur > 0:
        out_floor = curr_dur * 0.65
        mix_out_anchor = max(out_floor, min(usable_end, raw_mix_out if raw_mix_out > 0 else usable_end))
    else:
        mix_out_anchor = 0.0

    # Max safe fade duration: never exceed 30% of either track.
    dur_limit = cap_fade
    if curr_dur > 0:
        dur_limit = min(dur_limit, max(0.0, curr_dur * 0.3))
    if next_dur > 0:
        dur_limit = min(dur_limit, max(0.0, next_dur * 0.3))

    if dur_limit < MIN_FADE_S:
        return {
            "mode": norm_mode,
            "kind": "gapless",
            "mix_out_s": round(usable_end or curr_dur, 3),
            "mix_in_s": round(lead_sil, 3),
            "fade_s": 0.0,
            "tempo_ratio": 1.0,
            "tempo_matched": False,
            "phrase_beats": 0,
            "camelot_score": cam_score,
            "from_bpm": curr_bpm,
            "to_bpm": next_bpm,
            "from_camelot": curr_cam,
            "to_camelot": next_cam,
            "reason": "track_too_short",
        }

    # 3. DJ Mode: beat-matched (±6% max), Camelot-aware, 8/16-beat phrase aligned.
    if norm_mode == "dj" and curr_bpm and float(curr_bpm) > 0:
        tempo_ratio, tempo_matched = best_bpm_ratio(curr_bpm, next_bpm, MAX_TEMPO_SHIFT)
        beat_s = 60.0 / float(curr_bpm)
        # Prefer 16-beat phrases when keys are compatible and track fits; else 8-beat phrase.
        beats = 16 if (cam_score >= 0.5 and 16 * beat_s <= dur_limit) else 8
        phrase_s = beats * beat_s
        if phrase_s > dur_limit:
            beats = 8
            phrase_s = min(dur_limit, 8 * beat_s)
        fade_s = max(MIN_FADE_S, min(dur_limit, phrase_s))

        # Snap mix_out_s to the nearest whole-beat grid boundary at or before mix_out_anchor.
        if curr_dur > 0:
            raw_start = max(0.0, mix_out_anchor - fade_s)
            snapped_beats = max(0, int(round(raw_start / beat_s)))
            mix_out_s = min(max(0.0, curr_dur - fade_s), snapped_beats * beat_s)
        else:
            mix_out_s = 0.0

        return {
            "mode": "dj",
            "kind": "dj_mix",
            "mix_out_s": round(mix_out_s, 3),
            "mix_in_s": round(mix_in_s, 3),
            "fade_s": round(fade_s, 3),
            "tempo_ratio": tempo_ratio,
            "tempo_matched": tempo_matched,
            "phrase_beats": beats,
            "camelot_score": cam_score,
            "from_bpm": curr_bpm,
            "to_bpm": next_bpm,
            "from_camelot": curr_cam,
            "to_camelot": next_cam,
            "reason": "dj_beat_match" if tempo_matched else "dj_phrase_blend",
        }

    # 4. Smart Fades (also fallback for DJ mode when BPM is not analyzed yet).
    outro_tail = max(0.0, usable_end - mix_out_anchor) if curr_dur > 0 else DEFAULT_SMART_FADE_S
    fade_s = max(MIN_FADE_S, min(dur_limit, max(DEFAULT_SMART_FADE_S, outro_tail)))
    mix_out_s = max(0.0, usable_end - fade_s) if curr_dur > 0 else 0.0

    return {
        "mode": norm_mode,
        "kind": "smart_fade",
        "mix_out_s": round(mix_out_s, 3),
        "mix_in_s": round(mix_in_s, 3),
        "fade_s": round(fade_s, 3),
        "tempo_ratio": 1.0,
        "tempo_matched": False,
        "phrase_beats": 0,
        "camelot_score": cam_score,
        "from_bpm": curr_bpm,
        "to_bpm": next_bpm,
        "from_camelot": curr_cam,
        "to_camelot": next_cam,
        "reason": "smart_fade",
    }


def get_tracks_analysis_batch(db: Any, track_ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """Batch-fetch ``lib2_music_analysis`` rows (up to 200 tracks) in one query."""
    clean_ids: List[int] = []
    seen = set()
    for tid in track_ids:
        try:
            n = int(tid)
        except (TypeError, ValueError):
            continue
        if n not in seen:
            seen.add(n)
            clean_ids.append(n)
        if len(clean_ids) >= 200:
            break
    if not clean_ids:
        return {}

    music_analysis.ensure_tables(db)
    placeholders = ",".join("?" for _ in clean_ids)
    out: Dict[int, Dict[str, Any]] = {}
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT track_id, duration_s, bpm, musical_key, camelot, peak_db, "
            f"leading_silence_s, trailing_silence_s, mix_in_s, mix_out_s, waveform_json, analyzed_at "
            f"FROM lib2_music_analysis WHERE track_id IN ({placeholders})",
            tuple(clean_ids),
        ).fetchall()
    for r in rows:
        wf = []
        if r[10]:
            try:
                wf = json.loads(r[10])
            except (TypeError, ValueError):
                wf = []
        out[int(r[0])] = {
            "track_id": int(r[0]),
            "duration_s": float(r[1] or 0.0),
            "bpm": r[2],
            "musical_key": r[3],
            "camelot": r[4],
            "peak_db": r[5],
            "leading_silence_s": float(r[6] or 0.0),
            "trailing_silence_s": float(r[7] or 0.0),
            "mix_in_s": float(r[8] or 0.0),
            "mix_out_s": float(r[9] or 0.0),
            "waveform": wf,
            "analyzed_at": r[11],
        }
    return out


def get_track_album_meta(db: Any, track_ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """Fetch album_id, disc_number, track_number, duration_s, artist_id for segue checks."""
    clean = [int(t) for t in track_ids if str(t).isdigit()]
    if not clean:
        return {}
    placeholders = ",".join("?" for _ in clean)
    out: Dict[int, Dict[str, Any]] = {}
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT t.id, t.album_id, t.disc_number, t.track_number, t.duration, al.primary_artist_id "
            f"FROM lib2_tracks t LEFT JOIN lib2_albums al ON al.id = t.album_id "
            f"WHERE t.id IN ({placeholders})",
            tuple(clean),
        ).fetchall()
    for r in rows:
        out[int(r[0])] = {
            "track_id": int(r[0]),
            "album_id": r[1],
            "disc_number": r[2],
            "track_number": r[3],
            "duration_s": float(r[4] or 0) / 1000.0 if r[4] else 0.0,
            "artist_id": r[5],
        }
    return out


# ── Queue "Flow" Ordering (Sonic Embedding + Camelot Key + BPM) ─────────────


def _pair_flow_score(
    a_info: Dict[str, Any],
    b_info: Dict[str, Any],
) -> float:
    """Higher score = smoother DJ transition from track A to track B."""
    score = 0.0
    va = a_info.get("vec")
    vb = b_info.get("vec")
    if va is not None and vb is not None and va.shape == vb.shape:
        # Unit-length cosine similarity mapped from [-1, 1] -> [0, 1]
        cos_sim = float(np.dot(va, vb))
        score += 0.45 * max(0.0, (cos_sim + 1.0) * 0.5)

    cam = sonic.camelot_compatible(a_info.get("camelot"), b_info.get("camelot"))
    score += 0.30 * cam

    bpm_a, bpm_b = a_info.get("bpm"), b_info.get("bpm")
    if bpm_a and bpm_b:
        ratio, matched = best_bpm_ratio(bpm_a, bpm_b, MAX_TEMPO_SHIFT)
        if matched:
            # 1.0 at exact match, tapering cleanly to 0.7 at ±6% edge.
            score += 0.25 * (1.0 - (abs(ratio - 1.0) / MAX_TEMPO_SHIFT) * 0.3)
        else:
            # Soft decay beyond ±6% so closer tempos still win over wild jumps.
            rel_diff = min(1.0, abs(float(bpm_a) - float(bpm_b)) / max(1.0, float(bpm_a)))
            score += 0.25 * max(0.0, 0.5 * (1.0 - rel_diff))

    # Gentle diversity nudge: avoid playing the exact same artist back-to-back in a mix.
    art_a, art_b = a_info.get("artist_id"), b_info.get("artist_id")
    if art_a is not None and art_b is not None and art_a == art_b:
        score -= 0.08
    return score


def order_tracks_for_flow(
    db: Any,
    track_ids: Sequence[int],
    *,
    seed_track_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Reorder a queue of tracks so mixes and radio flow like a DJ set.

    Uses sonic embeddings, Camelot key compatibility, and BPM proximity with
    greedy nearest-neighbor + 2-opt path refinement. Keeps ``seed_track_id``
    (or ``track_ids[0]``) pinned first so the currently playing track never moves.
    """
    unique_ids: List[int] = []
    seen = set()
    for raw in track_ids:
        try:
            tid = int(raw)
        except (TypeError, ValueError):
            continue
        if tid not in seen:
            seen.add(tid)
            unique_ids.append(tid)

    if len(unique_ids) <= 2:
        return {
            "track_ids": unique_ids,
            "metrics": {
                "total_count": len(unique_ids),
                "analyzed_count": 0,
                "avg_camelot": 0.0,
                "avg_bpm_delta": 0.0,
            },
        }

    # Pin seed track at index 0.
    start_id = int(seed_track_id) if (seed_track_id is not None and int(seed_track_id) in seen) else unique_ids[0]
    pool = [tid for tid in unique_ids if tid != start_id]

    analysis_map = get_tracks_analysis_batch(db, unique_ids)
    meta_map = get_track_album_meta(db, unique_ids)
    idx = sonic.get_index(db)

    # Also read raw vector_json fallback from sonic_embeddings if index is empty.
    raw_vecs: Dict[int, np.ndarray] = {}
    if len(idx) == 0:
        try:
            placeholders = ",".join("?" for _ in unique_ids)
            with db._get_connection() as conn:
                rows = conn.execute(
                    f"SELECT track_id, vector_json FROM sonic_embeddings WHERE track_id IN ({placeholders})",
                    tuple(unique_ids),
                ).fetchall()
            for r in rows:
                if r[1]:
                    v = np.asarray(json.loads(r[1]), dtype=np.float32)
                    n = float(np.linalg.norm(v))
                    if n > 0:
                        raw_vecs[int(r[0])] = v / n
        except Exception as exc:  # noqa: BLE001
            logger.debug("sonic_embeddings fallback query failed: %s", exc)

    info: Dict[int, Dict[str, Any]] = {}
    analyzed_count = 0
    for tid in unique_ids:
        a = analysis_map.get(tid) or {}
        m = meta_map.get(tid) or {}
        vec = None
        if tid in idx.row:
            vec = idx.vecs[idx.row[tid]]
        elif tid in raw_vecs:
            vec = raw_vecs[tid]
        bpm = a.get("bpm")
        cam = a.get("camelot")
        if vec is not None or bpm is not None or cam is not None:
            analyzed_count += 1
        info[tid] = {
            "vec": vec,
            "bpm": bpm,
            "camelot": cam,
            "artist_id": m.get("artist_id"),
        }

    # Greedy nearest-flow path starting from start_id.
    ordered: List[int] = [start_id]
    remaining = list(pool)
    while remaining:
        cur = ordered[-1]
        best_i = 0
        best_s = -1e9
        cur_info = info[cur]
        for i, cand in enumerate(remaining):
            sc = _pair_flow_score(cur_info, info[cand])
            if sc > best_s:
                best_s = sc
                best_i = i
        ordered.append(remaining.pop(best_i))

    # Bounded 2-opt refinement (keeps index 0 fixed; caps iterations for large queues).
    n = len(ordered)
    if 4 <= n <= 120:
        improved = True
        passes = 0
        while improved and passes < 12:
            improved = False
            passes += 1
            for i in range(1, n - 2):
                for j in range(i + 1, n - 1):
                    before = (
                        _pair_flow_score(info[ordered[i - 1]], info[ordered[i]])
                        + _pair_flow_score(info[ordered[j]], info[ordered[j + 1]])
                    )
                    after = (
                        _pair_flow_score(info[ordered[i - 1]], info[ordered[j]])
                        + _pair_flow_score(info[ordered[i]], info[ordered[j + 1]])
                    )
                    if after > before + 1e-4:
                        ordered[i : j + 1] = reversed(ordered[i : j + 1])
                        improved = True

    cam_scores: List[float] = []
    bpm_deltas: List[float] = []
    for k in range(len(ordered) - 1):
        ia, ib = info[ordered[k]], info[ordered[k + 1]]
        if ia.get("camelot") and ib.get("camelot"):
            cam_scores.append(sonic.camelot_compatible(ia["camelot"], ib["camelot"]))
        if ia.get("bpm") and ib.get("bpm"):
            bpm_deltas.append(abs(float(ia["bpm"]) - float(ib["bpm"])))

    return {
        "track_ids": ordered,
        "metrics": {
            "total_count": len(ordered),
            "analyzed_count": analyzed_count,
            "avg_camelot": round(sum(cam_scores) / len(cam_scores), 3) if cam_scores else 0.0,
            "avg_bpm_delta": round(sum(bpm_deltas) / len(bpm_deltas), 2) if bpm_deltas else 0.0,
        },
    }


__all__ = [
    "AUTOMIX_MODES",
    "MAX_TEMPO_SHIFT",
    "CONTINUOUS_SEGUE_SILENCE_S",
    "best_bpm_ratio",
    "is_continuous_album_segue",
    "compute_transition_plan",
    "get_tracks_analysis_batch",
    "get_track_album_meta",
    "order_tracks_for_flow",
]
