"""Library Tag Health score, per-album badges, and actionable finding summary (Phase 8).

Combines open tag-related findings from ``repair_findings`` with live embedded
tag coverage from ``lib2_track_files.tags_json`` to produce:
- A 0..100 library-wide Tag Health score and letter grade.
- Plain-English category summaries ("142 albums missing synced lyrics, 31 low-res
  covers, 9 missing ISRC"), each paired with its one-click fix action.
- Fast batched per-album health badges (``perfect``, ``good``, ``needs_attention``,
  ``incomplete``) suitable for library grids without per-row N+1 queries.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.tag_health")

_HEALTH_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_HEALTH_CACHE_TTL = 30.0
_HEALTH_CACHE_LOCK = threading.Lock()


def invalidate_tag_health_cache() -> None:
    with _HEALTH_CACHE_LOCK:
        _HEALTH_CACHE.clear()


def _db_cache_key(conn: Any) -> str:
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
        return str(row[2] or id(conn))
    except Exception:  # noqa: BLE001
        return str(id(conn))

# Repair job IDs that represent tag/art/metadata health issues, mapped to
# (category_key, plain_label, weight_per_item, fix_action).
TAG_HEALTH_JOBS: Dict[str, tuple] = {
    "library_retag": ("out_of_sync_tags", "files out of sync with library tags", 2.0, "retag_files"),
    "missing_cover_art": ("missing_cover_art", "missing cover art", 3.0, "fill_cover_art"),
    "missing_lyrics": ("missing_lyrics", "missing lyrics", 1.5, "fill_lyrics"),
    "album_tag_consistency": ("inconsistent_album_tags", "inconsistent album tags", 2.5, "fix_album_consistency"),
    "metadata_gap_filler": ("metadata_gaps", "missing metadata fields", 1.5, "fill_metadata_gaps"),
    "suspect_album_tag": ("suspect_album_tags", "suspect album tags", 3.0, "review_suspect_tags"),
    "replaygain_filler": ("missing_replaygain", "missing ReplayGain", 1.0, "fill_replaygain"),
    "bpm_backfill": ("missing_bpm_key", "missing BPM / key", 0.8, "fill_bpm_key"),
    "album_release_year_repair": ("missing_release_year", "missing or wrong release year", 1.5, "repair_release_year"),
    "mbid_mismatch_detector": ("mbid_mismatch", "mismatched MusicBrainz IDs", 2.5, "repair_mbids"),
    "track_number_repair": ("missing_track_numbers", "missing track numbers", 2.0, "repair_track_numbers"),
    "untagged_downloads": ("untagged_files", "untagged files", 4.0, "tag_untagged_files"),
}

# Track-scoped repair jobs normalize against total_tracks instead of total_albums
# so a large track count does not skew album-level normalization.
_TRACK_SCOPED_JOBS = frozenset({
    "library_retag",
    "missing_lyrics",
    "metadata_gap_filler",
    "replaygain_filler",
    "bpm_backfill",
    "track_number_repair",
    "untagged_downloads",
})


def _parse_entity_id(raw: Any) -> int | None:
    """Parse repair_findings.entity_id values like 'lib2:42', '42', or 42."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s.startswith("lib2:"):
        s = s[5:]
    try:
        return int(s)
    except (TypeError, ValueError):
        return None

# Per-track embedded tag checks used for live album badges (weights sum to 100).
_ALBUM_CHECK_WEIGHTS = {
    "core_tags": 25,       # title + artist + album + date
    "cover_art": 20,       # embedded cover or album image_url
    "isrc": 15,            # ISRC present
    "mbids": 15,           # MusicBrainz recording or release ID
    "synced_lyrics": 10,   # synced lyrics (plain-only gets partial credit)
    "replaygain": 8,       # ReplayGain track or album gain
    "bpm_key": 7,          # BPM or initial key
}


def score_to_grade(score: int) -> str:
    if score >= 98:
        return "A+"
    if score >= 92:
        return "A"
    if score >= 80:
        return "B"
    if score >= 65:
        return "C"
    if score >= 50:
        return "D"
    return "F"


def score_to_badge(score: int) -> str:
    if score >= 95:
        return "perfect"
    if score >= 80:
        return "good"
    if score >= 55:
        return "needs_attention"
    return "incomplete"


def _table_exists(conn: Any, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table_name,)
    ).fetchone()
    return row is not None


def _parse_tags_json(raw: Any) -> Dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _track_health_flags(tags: Dict[str, Any], *, has_cover: bool = False) -> Dict[str, bool]:
    lower = {str(k).lower(): v for k, v in (tags or {}).items() if v not in (None, "", [])}
    has_core = all(lower.get(k) for k in ("title", "artist", "album")) and bool(lower.get("date") or lower.get("year"))
    has_isrc = bool(lower.get("isrc"))
    has_mbid = bool(
        lower.get("musicbrainz_trackid")
        or lower.get("musicbrainz_recording_id")
        or lower.get("musicbrainz_albumid")
        or lower.get("musicbrainz_release_id")
    )
    has_synced_lyrics = bool(lower.get("synced_lyrics") or lower.get("syncedlyrics"))
    has_plain_lyrics = bool(lower.get("lyrics") or lower.get("unsyncedlyrics"))
    has_rg = bool(lower.get("replaygain_track_gain") or lower.get("replaygain_album_gain"))
    has_bpm_key = bool(lower.get("bpm") or lower.get("key") or lower.get("initialkey"))
    return {
        "core_tags": has_core,
        "cover_art": bool(has_cover),
        "isrc": has_isrc,
        "mbids": has_mbid,
        "synced_lyrics": has_synced_lyrics,
        "plain_lyrics": has_plain_lyrics,
        "replaygain": has_rg,
        "bpm_key": has_bpm_key,
    }


def albums_tag_health_batch(conn: Any, album_ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """Compute per-album tag health scores and badges in one batched read."""
    ids = [int(a) for a in dict.fromkeys(album_ids or ()) if a is not None]
    if not ids or not _table_exists(conn, "lib2_albums"):
        return {}

    placeholders = ",".join("?" for _ in ids)
    album_covers: Dict[int, bool] = {}
    for row in conn.execute(
        f"SELECT id, image_url FROM lib2_albums WHERE id IN ({placeholders})", ids
    ).fetchall():
        album_covers[int(row[0])] = bool(row[1])

    tracks_by_album: Dict[int, List[Dict[str, bool]]] = {aid: [] for aid in ids}
    track_to_album: Dict[int, int] = {}
    if _table_exists(conn, "lib2_tracks") and _table_exists(conn, "lib2_track_files"):
        rows = conn.execute(
            f"""
            SELECT t.id, t.album_id, tf.tags_json
            FROM lib2_tracks t
            LEFT JOIN lib2_track_files tf ON tf.track_id = t.id
            WHERE t.album_id IN ({placeholders})
            """,
            ids,
        ).fetchall()
        for tid, aid, tags_raw in rows:
            aid_int = int(aid)
            track_to_album[int(tid)] = aid_int
            tags = _parse_tags_json(tags_raw)
            has_cov = album_covers.get(aid_int, False) or bool(tags.get("has_picture"))
            tracks_by_album.setdefault(aid_int, []).append(_track_health_flags(tags, has_cover=has_cov))

    findings_by_album: Dict[int, List[str]] = {aid: [] for aid in ids}
    if _table_exists(conn, "repair_findings"):
        job_keys = tuple(TAG_HEALTH_JOBS.keys())
        job_ph = ",".join("?" for _ in job_keys)
        try:
            # RepairWorker stores entity_id as TEXT like 'lib2:42' (and older/test rows may store '42').
            album_eids = [val for aid in ids for val in (f"lib2:{aid}", str(aid))]
            for i in range(0, len(album_eids), 400):
                chunk = album_eids[i:i + 400]
                eid_ph = ",".join("?" for _ in chunk)
                frows = conn.execute(
                    f"""
                    SELECT entity_id, job_id FROM repair_findings
                    WHERE status = 'pending' AND entity_type = 'album'
                      AND entity_id IN ({eid_ph}) AND job_id IN ({job_ph})
                    """,
                    (*chunk, *job_keys),
                ).fetchall()
                for eid, jid in frows:
                    parsed = _parse_entity_id(eid)
                    if parsed is not None and parsed in findings_by_album:
                        findings_by_album[parsed].append(str(jid))

            if track_to_album:
                track_eids = [val for tid in track_to_album for val in (f"lib2:{tid}", str(tid))]
                for i in range(0, len(track_eids), 400):
                    chunk = track_eids[i:i + 400]
                    eid_ph = ",".join("?" for _ in chunk)
                    trows = conn.execute(
                        f"""
                        SELECT entity_id, job_id FROM repair_findings
                        WHERE status = 'pending' AND entity_type = 'track'
                          AND entity_id IN ({eid_ph}) AND job_id IN ({job_ph})
                        """,
                        (*chunk, *job_keys),
                    ).fetchall()
                    for eid, jid in trows:
                        tid_parsed = _parse_entity_id(eid)
                        aid_mapped = track_to_album.get(tid_parsed) if tid_parsed is not None else None
                        if aid_mapped is not None and aid_mapped in findings_by_album:
                            findings_by_album[aid_mapped].append(str(jid))
        except Exception as exc:  # noqa: BLE001
            logger.debug("repair_findings lookup skipped: %s", exc)

    out: Dict[int, Dict[str, Any]] = {}
    for aid in ids:
        tflags = tracks_by_album.get(aid) or []
        open_jobs = list(dict.fromkeys(findings_by_album.get(aid) or []))
        if not tflags:
            base = 100.0 if album_covers.get(aid) else 50.0
            score = int(round(max(0.0, base - 4.0 * len(open_jobs))))
            missing = [] if album_covers.get(aid) else ["cover_art"]
        else:
            n = len(tflags)
            earned = 0.0
            missing = []
            for key, weight in _ALBUM_CHECK_WEIGHTS.items():
                if key == "synced_lyrics":
                    synced_ratio = sum(1 for f in tflags if f["synced_lyrics"]) / n
                    plain_only_ratio = sum(1 for f in tflags if not f["synced_lyrics"] and f["plain_lyrics"]) / n
                    earned += weight * (synced_ratio + 0.5 * plain_only_ratio)
                    if synced_ratio < 0.8:
                        missing.append("synced_lyrics")
                else:
                    ratio = sum(1 for f in tflags if f[key]) / n
                    earned += weight * ratio
                    if ratio < 0.8:
                        missing.append(key)
            # Deduct slightly for any open album-level repair findings.
            earned = max(0.0, earned - 4.0 * len(open_jobs))
            score = int(round(min(100.0, earned)))
        out[aid] = {
            "album_id": aid,
            "score": score,
            "grade": score_to_grade(score),
            "badge": score_to_badge(score),
            "missing": missing,
            "open_findings": open_jobs,
        }
    return out


def album_tag_health(conn: Any, album_id: int) -> Dict[str, Any]:
    return albums_tag_health_batch(conn, [album_id]).get(int(album_id), {
        "album_id": int(album_id),
        "score": 0,
        "grade": "F",
        "badge": "incomplete",
        "missing": [],
        "open_findings": [],
    })


def library_tag_health(conn: Any, *, use_cache: bool = True) -> Dict[str, Any]:
    """Compute the library-wide Tag Health score and actionable category counts.

    Results are cached per database for 30s so repeated UI reads stay instant
    even on 300k-track libraries.
    """
    cache_key = _db_cache_key(conn) if use_cache else ""
    if use_cache:
        now = time.monotonic()
        with _HEALTH_CACHE_LOCK:
            hit = _HEALTH_CACHE.get(cache_key)
            if hit and now - hit[0] < _HEALTH_CACHE_TTL:
                return dict(hit[1])

    total_albums = 0
    total_tracks = 0
    if _table_exists(conn, "lib2_albums"):
        total_albums = int(conn.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0] or 0)
    if _table_exists(conn, "lib2_tracks"):
        total_tracks = int(conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] or 0)

    categories: List[Dict[str, Any]] = []
    penalty = 0.0

    if _table_exists(conn, "repair_findings"):
        job_keys = tuple(TAG_HEALTH_JOBS.keys())
        ph = ",".join("?" for _ in job_keys)
        try:
            rows = conn.execute(
                f"SELECT job_id, COUNT(*) FROM repair_findings "
                f"WHERE status = 'pending' AND job_id IN ({ph}) GROUP BY job_id",
                job_keys,
            ).fetchall()
            counts = {str(r[0]): int(r[1]) for r in rows}
        except Exception as exc:  # noqa: BLE001
            logger.debug("library_tag_health findings query skipped: %s", exc)
            counts = {}

        album_denom = max(total_albums, 1)
        track_denom = max(total_tracks, album_denom)
        for job_id, (cat_key, label, weight, fix_action) in TAG_HEALTH_JOBS.items():
            cnt = counts.get(job_id, 0)
            if cnt <= 0:
                continue
            categories.append({
                "key": cat_key,
                "job_id": job_id,
                "label": label,
                "count": cnt,
                "fix_action": fix_action,
            })
            denom = track_denom if job_id in _TRACK_SCOPED_JOBS else album_denom
            # Penalty follows the share of the library affected: min(40, 100 * fraction * weight),
            # e.g. ~7.7% out of sync at weight 2 costs ~15 points (85 / B), capped at 40 per category.
            penalty += min(40.0, 100.0 * (cnt / denom) * weight)

    categories.sort(key=lambda c: c["count"], reverse=True)
    score = int(round(max(0.0, min(100.0, 100.0 - penalty))))
    summary_parts = [f"{c['count']} {c['label']}" for c in categories[:4]]
    summary = ", ".join(summary_parts) if summary_parts else "No open tag issues"

    result = {
        "score": score,
        "grade": score_to_grade(score),
        "badge": score_to_badge(score),
        "total_albums": total_albums,
        "total_tracks": total_tracks,
        "open_issue_count": sum(c["count"] for c in categories),
        "categories": categories,
        "summary": summary,
    }
    if use_cache:
        with _HEALTH_CACHE_LOCK:
            _HEALTH_CACHE[cache_key] = (time.monotonic(), dict(result))
    return result


__all__ = [
    "TAG_HEALTH_JOBS",
    "invalidate_tag_health_cache",
    "score_to_grade",
    "score_to_badge",
    "album_tag_health",
    "albums_tag_health_batch",
    "library_tag_health",
]
