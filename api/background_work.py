"""the live strip at the top of the notification pane: what the background
work is doing right now, in three lanes (music, video, enrichment), each
with the item it's on, how far along, and why it's waiting when it is.

GET  /api/background-work/live                  the three lanes + the machine (no
                                                video while that side is off)
POST /api/background-work/<lane>/pause|resume   music or video (enrichment
                                                keeps its own controls)
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from flask import Blueprint, jsonify

from core.background_work.live_counts import CAUGHT_UP
from core.profile_context import admin_only
from core.tasks_i18n import task_text as _t
from utils.logging_config import get_logger

logger = get_logger("api.background_work")

bp = Blueprint("background_work_api", __name__)

# the strip polls every few seconds; the jobs' counts walk whole tables
# (300k songs), so counts this old will do
LIVE_COUNTS_MAX_AGE = 45


def _eta(left: Optional[int], per_hour: Optional[float]) -> Optional[int]:
    if not left or not per_hour or per_hour <= 0:
        return None
    return int(left / per_hour * 3600)


def _live_status(job: Any) -> Dict[str, Any]:
    """a job's status for the strip: its state first, and its counts (which
    walk whole tables, in the background) only when it's doing something.
    a job that's off or caught up never counts while the bell is open"""
    st = job.status(counts=False)
    if _job_state(st) in ("working", "waiting", "paused"):
        st = job.status(max_age=LIVE_COUNTS_MAX_AGE)
    if _job_state(st) == "waiting" and _nothing_left(st):
        # it only looks for more once there's room, so on a busy server a
        # finished job stood at "8,501 of 8,501, the server is busy" (#2936)
        st = {**st, "waiting": CAUGHT_UP}
    return st


def _nothing_left(st: Dict[str, Any]) -> bool:
    total = st.get("total") or st.get("files")
    return bool(total) and int(st.get("done") or 0) + int(st.get("failed") or 0) >= int(total)


def _job_state(st: Dict[str, Any]) -> str:
    if st.get("paused"):
        return "paused"
    if not st.get("enabled", True):
        return "off"
    if st.get("current"):
        return "working"
    w = st.get("waiting")
    if w and w != CAUGHT_UP:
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


def _with_help(job: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """this server waits (somebody's watching), and a processync is at it all
    the same: then it isn't waiting"""
    if job["state"] not in ("waiting", "idle"):
        return job
    try:
        from core.workers import store
        from database.music_database import get_database
        with get_database()._get_connection() as conn:
            other = store.helping(conn, kind, now=time.time())
    except Exception:  # noqa: BLE001 - the strip is a nicety
        return job
    if other is None:
        return job
    return {**job, "state": "working", "why": None,
            "verb": _t("verbs.on", "On {{name}}", name=other['name']),
            "item": _track_label(other["track_id"])}


def music_lane() -> Dict[str, Any]:
    jobs: List[Dict[str, Any]] = []
    try:
        from core.analysis.worker import get_worker
        w = get_worker()
        if w is not None:
            st = _live_status(w)
            cur = st.get("current") or {}
            jobs.append(_with_help({"key": "music-analysis",
                         "label": _t("lanes.songAnalysis", "Song analysis"),
                         "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("done"), "total": st.get("total"),
                         "eta_s": st.get("eta_s"), "per_hour": st.get("per_hour"),
                         "verb": _t("verbs.analysing", "Analysing"),
                         "item": _track_label(cur.get("track_id"))}, "analysis"))
    except Exception:  # noqa: BLE001
        logger.debug("music analysis status failed", exc_info=True)
    try:
        from core.library2.loudness_worker import get_worker as get_loud
        lw = get_loud()
        if lw is not None:
            st = lw.status()
            st["current"] = st.get("current_album")
            jobs.append(_with_help({"key": "loudness",
                         "label": _t("lanes.loudness", "Loudness"), "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("measured"), "total": None,
                         "verb": _t("verbs.measuring", "Measuring"), "item": {}}, "loudness"))
    except Exception:  # noqa: BLE001
        logger.debug("loudness status failed", exc_info=True)
    try:
        from core.hear.worker import get_worker as get_hear
        hw = get_hear()
        if hw is not None:
            st = _live_status(hw)
            cur = st.get("current") or {}
            jobs.append(_with_help({"key": "hear-fingerprints",
                         "label": _t("lanes.hearFingerprints", "Hear fingerprints"),
                         "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("done"), "total": st.get("total"),
                         "eta_s": st.get("eta_s"), "per_hour": st.get("per_hour"),
                         "verb": _t("verbs.fingerprinting", "Fingerprinting"),
                         "item": _track_label(cur.get("track_id"))}, "hear"))
    except Exception:  # noqa: BLE001
        logger.debug("hear fingerprint status failed", exc_info=True)
    return _lane("music", _t("lanes.music", "Music"), jobs)


# ── video ───────────────────────────────────────────────────────────────────

def _video_on() -> bool:
    """movies & tv runs on this server. off, none of its jobs do, and asking
    them how it goes would load that side again (#2783, #2973)"""
    from core import sides
    return not sides.is_off("video")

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
            st = _live_status(mj)
            cur = st.get("current") or {}
            item = {}
            if cur:
                kind = cur.get("kind")
                item = _video_label({"movie_id": cur.get("item_id") if kind == "movie" else None,
                                     "episode_id": cur.get("item_id") if kind == "episode" else None})
            jobs.append({"key": "markers",
                         "label": _t("lanes.introsAndCredits", "Intros and credits"),
                         "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("done"), "total": st.get("files"),
                         "verb": _t("verbs.findingTheIntro", "Finding the intro"), "item": item})
    except Exception:  # noqa: BLE001
        logger.debug("marker status failed", exc_info=True)
    try:
        from core.video import preview_thumbs_job
        tj = preview_thumbs_job._job
        if tj is not None:
            st = _live_status(tj)
            jobs.append({"key": "video-thumbnails",
                         "label": _t("lanes.previewThumbnails", "Preview thumbnails"),
                         "state": _job_state(st),
                         "why": st.get("waiting"), "done": st.get("done"), "total": None,
                         "bytes": st.get("bytes"),
                         "verb": _t("verbs.makingPreviews", "Making previews"),
                         "item": _video_label(st.get("current") or {}) if st.get("current") else {}})
    except Exception:  # noqa: BLE001
        logger.debug("thumbnail status failed", exc_info=True)
    return _lane("video", _t("lanes.video", "Video"), jobs)


# ── enrichment ──────────────────────────────────────────────────────────────

def _no_login(st: Dict[str, Any]) -> bool:
    """nobody connected this service: its worker only looks now and then
    whether that changed, and stood there as "waiting, 0 of 11,675" (#3223)"""
    return st.get("authenticated") is False and not st.get("using_free") and not st.get("current_item")


def enrichment_lane() -> Dict[str, Any]:
    jobs: List[Dict[str, Any]] = []
    try:
        from core.enrichment.api import stats_at_hand
        from core.enrichment.services import all_services
        for svc in all_services():
            try:
                st = stats_at_hand(svc) or {}
            except Exception:  # noqa: BLE001
                continue
            if not st.get("running") or st.get("idle") or _no_login(st):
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
                         "verb": _t("verbs.lookingUp", "Looking up"),
                         "item": {"title": name} if name else {}})
    except Exception:  # noqa: BLE001
        logger.debug("enrichment status failed", exc_info=True)
    # the busiest first: the one with an item, then the most left to do
    jobs.sort(key=lambda j: (j["state"] != "working", -((j.get("total") or 0) - (j.get("done") or 0))))
    return _lane("enrichment", _t("lanes.enrichment", "Enrichment"), jobs)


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
                    "lanes": [music_lane(), *([video_lane()] if _video_on() else []), enrichment_lane()]})


_LANE_JOBS = {
    "music": ("core.analysis.worker:get_worker", "core.library2.loudness_worker:get_worker",
              "core.hear.worker:get_worker"),
    "video": ("core.video.markers.job:peek_job", "core.video.preview_thumbs_job:get_job"),
}


@bp.route("/api/background-work/<lane>/<action>", methods=["POST"])
@admin_only
def control(lane: str, action: str):
    if lane not in _LANE_JOBS or action not in ("pause", "resume"):
        return jsonify({"success": False, "error": "unknown lane or action"}), 404
    if lane == "video" and not _video_on():
        from core import sides
        return jsonify(sides.refuse("POST", "/api/video")), 409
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


# ── settings: the player setup's Extras step, and Settings ──────────────────

_MODES = ("smart", "idle", "night", "always")


def _cfg(key: str, default: Any) -> Any:
    try:
        from core.settings import config_manager
        v = config_manager.get(key, default)
        return default if v in (None, "") else v
    except Exception:  # noqa: BLE001
        return default


def _library_estimates() -> List[Dict[str, Any]]:
    """each video library: how many videos, what its previews would take,
    how many have them, and the room on its drive"""
    import shutil

    from api.video import get_video_db
    from core.video import preview_thumbs as PT
    from core.video.libraries import list_libraries
    from database.video_database import FILE_LIBRARY_SQL
    db = get_video_db()
    libs = list_libraries(db)
    main = {}
    for lib in libs:
        if lib.get("builtin") == "main":
            main[lib["kind"]] = lib["id"]
    per: Dict[int, Dict[str, Any]] = {int(lib["id"]): {"videos": 0, "est_bytes": 0} for lib in libs}
    youtube = {"videos": 0, "est_bytes": 0}
    with db._get_connection() as conn:
        for r in conn.execute(
                f"""SELECT f.video_id, f.movie_id, f.runtime_seconds,
                          {FILE_LIBRARY_SQL} AS lib
                     FROM media_files f
                     LEFT JOIN movies m ON m.id = f.movie_id
                     LEFT JOIN episodes e ON e.id = f.episode_id
                     LEFT JOIN shows s ON s.id = e.show_id"""):
            est = PT.estimate_bytes(r["runtime_seconds"])
            if r["video_id"]:
                youtube["videos"] += 1
                youtube["est_bytes"] += est
                continue
            lib = r["lib"] if r["lib"] is not None else main.get("movie" if r["movie_id"] else "show")
            if lib is not None and int(lib) in per:
                per[int(lib)]["videos"] += 1
                per[int(lib)]["est_bytes"] += est
    out = []
    for lib in libs:
        free = None
        try:
            if lib.get("path"):
                free = shutil.disk_usage(lib["path"]).free
        except OSError:
            free = None
        out.append({"id": lib["id"], "name": lib["name"], "kind": lib["kind"],
                    "mode": (lib.get("options") or {}).get("preview_thumbs", "new"),
                    "free_bytes": free, **per.get(int(lib["id"]), {"videos": 0, "est_bytes": 0})})
    return [{**youtube, "id": None, "name": "YouTube", "kind": "youtube",
             "mode": str(_cfg("video_thumbs.youtube", "new")), "free_bytes": None}] + out if youtube["videos"] \
        else out


@bp.route("/api/background-work/settings", methods=["GET"])
@admin_only
def settings_get():
    from core.video import preview_thumbs as PT
    try:
        libraries = _library_estimates() if _video_on() else []
    except Exception:  # noqa: BLE001 - the rest still shows
        logger.exception("library estimates failed")
        libraries = []
    return jsonify({
        "success": True,
        "mode": str(_cfg("background_work.mode", "smart")),
        "thumbs": {"location": PT.location(), "folder": str(_cfg(PT.FOLDER_KEY, "")),
                   "fallback_path": str(PT.fallback_root()),
                   "reserve_pct": float(_cfg(PT.RESERVE_PCT_KEY, 5)), "reserve_gb": float(_cfg(PT.RESERVE_GB_KEY, 20)),
                   "cap_gb": float(_cfg(PT.CAP_GB_KEY, 10))},
        "music": {"enabled": str(_cfg("music_analysis.enabled", True)).lower() not in ("0", "false", "off"),
                  "write_tags": str(_cfg("music_analysis.write_tags", "new"))},
        "libraries": libraries,
    })


@bp.route("/api/background-work/settings", methods=["PUT"])
@admin_only
def settings_put():
    from flask import request

    from core.settings import config_manager
    from core.video import preview_thumbs as PT
    body = request.get_json(silent=True) or {}
    changes: Dict[str, Any] = {}
    if "mode" in body:
        if body["mode"] not in _MODES:
            return jsonify({"success": False, "error": "mode is smart, idle, night or always"}), 400
        changes["background_work.mode"] = body["mode"]
    if "location" in body:
        if body["location"] not in ("beside", "data"):
            return jsonify({"success": False, "error": "location is beside or data"}), 400
        changes[PT.LOCATION_KEY] = body["location"]
    if "folder" in body:
        folder = str(body.get("folder") or "").strip()
        if folder and not os.path.isabs(folder):
            return jsonify({"success": False, "error": "give a full folder path"}), 400
        changes[PT.FOLDER_KEY] = folder
    if "youtube" in body:
        if body["youtube"] not in ("off", "new", "played", "all"):
            return jsonify({"success": False, "error": "youtube is off, new, played or all"}), 400
        changes["video_thumbs.youtube"] = body["youtube"]
    if "music_enabled" in body:
        from core.analysis.worker import _on
        changes["music_analysis.enabled"] = _on(body["music_enabled"])
    if "music_write_tags" in body:
        if body["music_write_tags"] not in ("off", "new", "all"):
            return jsonify({"success": False, "error": "write_tags is off, new or all"}), 400
        changes["music_analysis.write_tags"] = body["music_write_tags"]
    for key, value in changes.items():
        config_manager.set(key, value)
    return jsonify({"success": True, "changed": sorted(changes)})
