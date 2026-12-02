"""the live strip at the top of the notification pane: what the background
work is doing right now, in three lanes (music, video, enrichment), each
with the item it's on, how far along, and why it's waiting when it is.

GET  /api/background-work/live                  the three lanes + the machine
POST /api/background-work/<lane>/pause|resume   music or video (enrichment
                                                keeps its own controls)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from flask import Blueprint, jsonify

from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("api.background_work")

bp = Blueprint("background_work_api", __name__)


def _eta(left: Optional[int], per_hour: Optional[float]) -> Optional[int]:
    if not left or not per_hour or per_hour <= 0:
        return None
    return int(left / per_hour * 3600)


def _job_state(st: Dict[str, Any]) -> str:
    if st.get("paused"):
        return "paused"
    if not st.get("enabled", True):
        return "off"
    if st.get("current"):
        return "working"
    w = st.get("waiting")
    if w and w != "all caught up":
        return "waiting"
    return "idle"


# ── music ───────────────────────────────────────────────────────────────────

def _track_label(track_id: Optional[int]) -> Dict[str, Any]:
    if not track_id:
        return {}
    try:
        from database.music_database import get_database
        with get_database()._get_connection() as conn:
            r = conn.execute(
                """SELECT t.title, t.album_id, COALESCE(t.track_artist, ar.name) AS artist, al.title AS album
                     FROM lib2_tracks t LEFT JOIN lib2_albums al ON al.id = t.album_id
                     LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE t.id = ?""", (int(track_id),)).fetchone()
        if not r:
            return {}
        return {"title": r["title"], "subtitle": " · ".join(x for x in (r["artist"], r["album"]) if x),
                "art": f"/api/library/v2/artwork/album/{r['album_id']}?size=thumb" if r["album_id"] else None}
    except Exception:  # noqa: BLE001 - the strip is a nicety
        return {}


def music_lane() -> Dict[str, Any]:
    jobs: List[Dict[str, Any]] = []
    try:
        from core.analysis.worker import get_worker
        w = get_worker()
        if w is not None:
            st = w.status()
            cur = st.get("current") or {}
            jobs.append({"key": "music-analysis", "label": "Song analysis", "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("done"), "total": st.get("total"),
                         "eta_s": st.get("eta_s"), "per_hour": st.get("per_hour"),
                         "verb": "Analysing", "item": _track_label(cur.get("track_id"))})
    except Exception:  # noqa: BLE001
        logger.debug("music analysis status failed", exc_info=True)
    try:
        from core.library2.loudness_worker import get_worker as get_loud
        lw = get_loud()
        if lw is not None:
            st = lw.status()
            st["current"] = st.get("current_album")
            jobs.append({"key": "loudness", "label": "Loudness", "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("measured"), "total": None,
                         "verb": "Measuring", "item": {}})
    except Exception:  # noqa: BLE001
        logger.debug("loudness status failed", exc_info=True)
    return _lane("music", "Music", jobs)


# ── video ───────────────────────────────────────────────────────────────────

def _video_label(cur: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"title": cur.get("name")}
    try:
        from api.video import get_video_db
        db = get_video_db()
        with db._get_connection() as conn:
            if cur.get("movie_id"):
                r = conn.execute("SELECT title, year FROM movies WHERE id = ?", (int(cur["movie_id"]),)).fetchone()
                if r:
                    out = {"title": r["title"], "subtitle": str(r["year"] or ""),
                           "art": f"/api/video/poster/movie/{int(cur['movie_id'])}?w=342"}
            elif cur.get("episode_id"):
                r = conn.execute(
                    """SELECT s.title AS show, e.season_number, e.episode_number, e.title
                         FROM episodes e JOIN shows s ON s.id = e.show_id WHERE e.id = ?""",
                    (int(cur["episode_id"]),)).fetchone()
                if r:
                    out = {"title": r["show"],
                           "subtitle": f"S{int(r['season_number'] or 0):02d}E{int(r['episode_number'] or 0):02d}"
                                       + (f" · {r['title']}" if r["title"] else ""),
                           "art": f"/api/video/poster/episode/{int(cur['episode_id'])}?w=500"}
    except Exception:  # noqa: BLE001
        logger.debug("video label failed", exc_info=True)
    return out


def video_lane() -> Dict[str, Any]:
    jobs: List[Dict[str, Any]] = []
    try:
        from core.video.markers.job import peek_job
        mj = peek_job()
        if mj is not None:
            st = mj.status()
            cur = st.get("current") or {}
            item = {}
            if cur:
                kind = cur.get("kind")
                item = _video_label({"movie_id": cur.get("item_id") if kind == "movie" else None,
                                     "episode_id": cur.get("item_id") if kind == "episode" else None})
            jobs.append({"key": "markers", "label": "Intros and credits", "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("done"), "total": st.get("files"),
                         "verb": "Finding the intro", "item": item})
    except Exception:  # noqa: BLE001
        logger.debug("marker status failed", exc_info=True)
    try:
        from core.video import preview_thumbs_job
        tj = preview_thumbs_job._job
        if tj is not None:
            st = tj.status()
            jobs.append({"key": "video-thumbnails", "label": "Preview thumbnails", "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("done"), "total": None,
                         "bytes": st.get("bytes"), "verb": "Making previews",
                         "item": _video_label(st.get("current") or {}) if st.get("current") else {}})
    except Exception:  # noqa: BLE001
        logger.debug("thumbnail status failed", exc_info=True)
    return _lane("video", "Video", jobs)


# ── enrichment ──────────────────────────────────────────────────────────────

def enrichment_lane() -> Dict[str, Any]:
    jobs: List[Dict[str, Any]] = []
    try:
        from core.enrichment.api import _cached_stats
        from core.enrichment.services import all_services
        for svc in all_services():
            try:
                st = _cached_stats(svc) or {}
            except Exception:  # noqa: BLE001
                continue
            if not st.get("running") or st.get("idle"):
                continue
            cur = st.get("current_item")
            name = cur.get("name") if isinstance(cur, dict) else cur
            prog = st.get("progress") or {}
            tiers = [v for v in prog.values() if isinstance(v, dict) and v.get("total")]
            done = sum(int(v.get("matched") or v.get("checked") or 0) for v in tiers)
            total = sum(int(v.get("total") or 0) for v in tiers)
            jobs.append({"key": f"enrich-{svc.id}", "label": getattr(svc, "display_name", None) or svc.id,
                         "state": "paused" if st.get("paused") else ("working" if name else "waiting"),
                         "why": st.get("yield_reason"), "done": done or None, "total": total or None,
                         "verb": "Looking up", "item": {"title": name} if name else {}})
    except Exception:  # noqa: BLE001
        logger.debug("enrichment status failed", exc_info=True)
    # the busiest first: the one with an item, then the most left to do
    jobs.sort(key=lambda j: (j["state"] != "working", -((j.get("total") or 0) - (j.get("done") or 0))))
    return _lane("enrichment", "Enrichment", jobs)


def _lane(key: str, title: str, jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """one lane: its lead job (the one working, else the one waiting with
    a reason) and the rest behind it"""
    order = {"working": 0, "waiting": 1, "paused": 2, "idle": 3, "off": 4}
    jobs = sorted(jobs, key=lambda j: order.get(j["state"], 9))
    for j in jobs:
        if j.get("eta_s") is None and j.get("per_hour") and j.get("total") is not None:
            j["eta_s"] = _eta((j.get("total") or 0) - (j.get("done") or 0), j.get("per_hour"))
    active = [j for j in jobs if j["state"] in ("working", "waiting", "paused")]
    return {"key": key, "title": title, "active": bool(active), "lead": active[0] if active else None,
            "jobs": jobs}


@bp.route("/api/background-work/live", methods=["GET"])
@admin_only
def live():
    from core.background_work import get_governor
    gov = get_governor().status()
    return jsonify({"success": True, "mode": gov.get("mode"), "pressure": gov.get("pressure"),
                    "lanes": [music_lane(), video_lane(), enrichment_lane()]})


_LANE_JOBS = {
    "music": ("core.analysis.worker:get_worker", "core.library2.loudness_worker:get_worker"),
    "video": ("core.video.markers.job:peek_job", "core.video.preview_thumbs_job:get_job"),
}


@bp.route("/api/background-work/<lane>/<action>", methods=["POST"])
@admin_only
def control(lane: str, action: str):
    if lane not in _LANE_JOBS or action not in ("pause", "resume"):
        return jsonify({"success": False, "error": "unknown lane or action"}), 404
    import importlib
    done = 0
    for ref in _LANE_JOBS[lane]:
        mod, fn = ref.split(":")
        try:
            job = getattr(importlib.import_module(mod), fn)()
        except Exception:  # noqa: BLE001 - a job that isn't there is skipped
            job = None
        if job is not None:
            getattr(job, action)()
            done += 1
    return jsonify({"success": True, "jobs": done, "paused": action == "pause"})
