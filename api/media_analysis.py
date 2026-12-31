"""REST API for Media Analysis Phase 2, 3, and 4:
- Music analysis (waveform, Sweet Fades transitions, BPM, key/Camelot)
- Sonic similarity (Track Radio) and Sonic Adventure paths
- Video Trickplay seek thumbnail manifests and sprite JPEGs
"""

from __future__ import annotations

import threading
from typing import Optional

from flask import Blueprint, jsonify, request, send_file

from core.analysis import automix, music_analysis, sonic
from core.connect.device_access import device_playback
from core.permissions import requires, requires_any
from core.profile_context import admin_only
from core.sides import lazy_module

trickplay = lazy_module("core.video.trickplay")   # on first use (#2783)
from utils.logging_config import get_logger

logger = get_logger("api.media_analysis")

bp = Blueprint("media_analysis_api", __name__)

VIEWER_SECTIONS = ("movies.access", "tv.access", "anime.access", "music.access")


def _music_db():
    from database.music_database import get_database
    return get_database()


def _track_file_path(db, track_id: int) -> Optional[str]:
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT path FROM lib2_track_files WHERE track_id = ? AND file_state = 'active' "
            "ORDER BY is_primary DESC, id ASC LIMIT 1",
            (int(track_id),),
        ).fetchone()
    return str(row["path"]) if row and row["path"] else None


def _video_file_path(kind: str, item_id: int) -> Optional[str]:
    if kind not in ("movie", "episode", "youtube", "home"):
        return None
    from core.player import playable
    try:
        src = playable.resolve(kind, item_id)
        return str(src.path) if src and src.path else None
    except playable.Refused:
        return None


def _allowed_sonic_ids(db):
    """Profile-scoped track IDs from the live sonic index, or None when unrestricted."""
    from core.profile_visibility import current_rules, visible_ids
    rules = current_rules()
    if not rules.is_music_restricted:
        return None
    if not rules.music_allowed:
        return set()
    idx = sonic.get_index(db)
    with db._get_connection() as conn:
        return visible_ids(
            "track",
            idx.ids.tolist(),
            rules=rules,
            music_conn=conn,
            require_owned=(rules.music_scope is not None),
        )


def _blocked_artist_ids(db):
    """library artists this profile blocked, or said not now to"""
    from core.discovery.blocked import BlockedArtists
    from core.profile_context import get_current_profile_id
    return BlockedArtists.load(db, get_current_profile_id()).library_artist_ids()


def _id_list(raw, cap: int = 200):
    return [int(p) for p in str(raw or "").split(",") if p.strip().isdigit()][:cap]


def _track_visible(db, track_id: int) -> bool:
    from core.profile_visibility import can_see_item, current_rules
    rules = current_rules()
    if not rules.is_music_restricted:
        return True
    with db._get_connection() as conn:
        return can_see_item(
            "track",
            track_id,
            rules=rules,
            music_conn=conn,
            require_owned=(rules.music_scope is not None),
        )


# ── music analysis (waveform, transitions, BPM, key) ─────────────────────

# the song a player is showing, analysed now rather than when the background
# job reaches it (weeks on a big library, and it waits while the server is
# busy): one at a time server-wide, the same song never twice at once
_now_lock = threading.Lock()
_now_running: set = set()


def _analyze_played_now(db, track_id: int) -> bool:
    """start analysing ``track_id`` in the background; False when one is
    already running (this song or another)"""
    with _now_lock:
        if _now_running:
            return False
        _now_running.add(track_id)

    def run():
        try:
            from core.analysis.worker import analyze_now
            analyze_now(db, track_id)
        except Exception:  # noqa: BLE001 - the bars just stay even
            logger.debug("on-demand analysis of %s failed", track_id, exc_info=True)
        finally:
            with _now_lock:
                _now_running.discard(track_id)
    threading.Thread(target=run, name="analysis-now", daemon=True).start()
    return True


@bp.route("/api/analysis/track/<int:track_id>", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def get_track_analysis(track_id: int):
    """?now=1: the player is showing it, so a song not analysed yet is
    analysed now (``pending`` says it started or is running): ask again in a
    few seconds for its waveform"""
    db = _music_db()
    if not _track_visible(db, track_id):
        return jsonify({"success": False, "error": "restricted", "restricted": True}), 403
    data = music_analysis.get_track_analysis(db, track_id)
    if not data:
        pending = False
        if request.args.get("now") == "1":
            pending = track_id in _now_running or _analyze_played_now(db, track_id)
        return jsonify({"success": True, "analyzed": False, "analysis": None, "pending": pending})
    return jsonify({"success": True, "analyzed": True, "analysis": data})


@bp.route("/api/analysis/track/<int:track_id>", methods=["POST"])
@admin_only
def run_track_analysis(track_id: int):
    body = request.get_json(silent=True) or {}
    db = _music_db()
    path = _track_file_path(db, track_id)
    if not path:
        return jsonify({"success": False, "error": "Track file not found."}), 404
    try:
        res = music_analysis.analyze_track_file(
            db, track_id, path, write_tags=bool(body.get("write_tags", False))
        )
    except Exception as exc:  # noqa: BLE001
        return jsonify({"success": False, "error": str(exc)}), 500
    return jsonify({"success": True, "analysis": res})


@bp.route("/api/player/music/endless/<int:track_id>", methods=["GET"])
@requires("music.access")
def endless_song(track_id: int):
    """where a song goes on from itself, for the player's Endless repeat:
    jumps [at, to, fade] in seconds, ``last`` the final way back. ``ready``
    false: it's being worked out, ask again in a moment"""
    from core.player import endless, playable
    try:
        source = playable.resolve("track", track_id)
    except playable.Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status
    file_id = source.private.get("file_id")
    if source.mode != "file" or not source.path or not file_id:
        found = endless.unsuited("unreadable")
    else:
        found = endless.ask(_music_db(), file_id, source.path)
    if found is None:
        return jsonify({"success": True, "ready": False})
    return jsonify({"success": True, "ready": True,
                    **{k: found[k] for k in ("suited", "why", "beat", "last", "jumps")}})


@bp.route("/api/player/music/blend/<int:from_id>/<int:to_id>", methods=["GET"])
@device_playback
@requires("music.access")
def song_blend(from_id: int, to_id: int):
    """what goes between two songs: a piece of sound that starts in the first
    and ends in the second, for a player that plays one file after another.
    ``mode`` dj (on the beat) or smart_fades, ``longest`` the seconds they may
    overlap, ``from_db``/``to_db`` how far each is turned up or down (even
    loudness). ``ready`` false: it's being made, ask again in a moment"""
    from api.player_stream import _signed_url
    from core.player import blend, playable
    mode = str(request.args.get("mode") or "dj").strip().lower()
    if mode not in blend.MODES:
        return jsonify({"success": False, "error": f"Invalid mode: {mode!r}"}), 400

    def number(name: str, fallback: float, lo: float, hi: float) -> float:
        value = request.args.get(name, type=float)
        return fallback if value is None or value != value else max(lo, min(hi, value))

    try:
        one, two = (playable.resolve("track", i) for i in (from_id, to_id))
    except playable.Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status
    found = blend.ask(_music_db(), (from_id, one), (to_id, two), mode=mode,
                      longest=number("longest", 12.0, 1.5, 16.0),
                      from_db=number("from_db", 0.0, -24.0, 12.0), to_db=number("to_db", 0.0, -24.0, 12.0))
    if found is None:
        return jsonify({"success": True, "ready": False})
    out = {k: v for k, v in found.items() if k not in ("key", "version", "from", "to")}
    key = found.get("key")
    if key:
        out["id"] = key
        out["url"] = f"/api/player/stream/blend/{key}"
        out["stream_url"] = _signed_url(out["url"], "blend", key)
    return jsonify({"success": True, "ready": True, **out})


@bp.route("/api/analysis/tracks", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def get_tracks_analysis_batch_route():
    """Batch-fetch waveform, BPM, Camelot key, and Smart Fade cue points (?ids=1,2,3)."""
    raw = (request.args.get("ids") or "").split(",")
    ids = [int(p.strip()) for p in raw if p.strip().isdigit()]
    if not ids:
        return jsonify({"success": True, "tracks": {}})
    data = automix.get_tracks_analysis_batch(_music_db(), ids[:200])
    return jsonify({"success": True, "tracks": {str(k): v for k, v in data.items()}})


@bp.route("/api/analysis/automix/plan", methods=["POST"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def automix_plan_route():
    """Compute a transition plan (Off / Smart Fades / DJ / album gapless) between two tracks."""
    body = request.get_json(silent=True) or {}
    try:
        curr_id = int(body.get("current_track_id") or 0)
        next_id = int(body.get("next_track_id") or 0)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid track ids."}), 400
    if not curr_id or not next_id:
        return jsonify({"success": False, "error": "current_track_id and next_track_id are required."}), 400
    mode = str(body.get("mode") or "smart_fades").strip().lower()
    if mode not in automix.AUTOMIX_MODES:
        return jsonify({"success": False, "error": f"Invalid AutoMix mode: {mode!r}"}), 400
    try:
        max_fade = float(body.get("max_fade_s") or automix.MAX_FADE_S)
    except (TypeError, ValueError):
        max_fade = automix.MAX_FADE_S

    db = _music_db()
    analyses = automix.get_tracks_analysis_batch(db, [curr_id, next_id])
    metas = automix.get_track_album_meta(db, [curr_id, next_id])
    plan = automix.compute_transition_plan(
        analyses.get(curr_id),
        analyses.get(next_id),
        mode=mode,
        curr_meta=metas.get(curr_id),
        next_meta=metas.get(next_id),
        max_fade_s=max_fade,
    )
    return jsonify({
        "success": True,
        "transition": plan,
        "current_analysis": analyses.get(curr_id),
        "next_analysis": analyses.get(next_id),
    })


@bp.route("/api/analysis/automix/flow", methods=["POST"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def automix_flow_route():
    """Reorder a queue of track IDs for smooth DJ flow (sonic embedding + Camelot + BPM)."""
    body = request.get_json(silent=True) or {}
    raw_ids = body.get("track_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return jsonify({"success": False, "error": "track_ids list is required."}), 400
    seed_raw = body.get("seed_track_id")
    seed_id = None
    if seed_raw is not None:
        try:
            seed_id = int(seed_raw)
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "Invalid seed_track_id."}), 400

    res = automix.order_tracks_for_flow(_music_db(), raw_ids[:200], seed_track_id=seed_id)
    return jsonify({"success": True, **res})


# ── sonic similarity & sonic adventure ───────────────────────────────────

@bp.route("/api/analysis/track/<int:track_id>/similar", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def get_similar_tracks(track_id: int):
    db = _music_db()
    if not _track_visible(db, track_id):
        return jsonify({"success": False, "error": "restricted", "restricted": True}), 403
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    allowed = _allowed_sonic_ids(db)
    items = sonic.similar_tracks(db, track_id, limit=limit, allowed_ids=allowed,
                                 skip_artists=_blocked_artist_ids(db))
    return jsonify({"success": True, "track_id": track_id, "similar": items})


@bp.route("/api/analysis/sonic-adventure", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def get_sonic_adventure():
    try:
        start_id = int(request.args.get("from", 0))
        end_id = int(request.args.get("to", 0))
        steps = int(request.args.get("steps", 8))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid track ids."}), 400
    if not start_id or not end_id:
        return jsonify({"success": False, "error": "from and to track ids are required."}), 400
    db = _music_db()
    if not _track_visible(db, start_id) or not _track_visible(db, end_id):
        return jsonify({"success": False, "error": "restricted", "restricted": True}), 403
    allowed = _allowed_sonic_ids(db)
    # ?avoid= the songs of the path you already saw: another way there
    path = sonic.sonic_adventure(db, start_id, end_id, steps=steps, allowed_ids=allowed,
                                 avoid=_id_list(request.args.get("avoid")),
                                 skip_artists=_blocked_artist_ids(db))
    return jsonify({"success": True, "path": path})


# ── video trickplay seek thumbnails ──────────────────────────────────────

@bp.route("/api/analysis/video/<kind>/<int:item_id>/trickplay", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def get_trickplay(kind: str, item_id: int):
    vpath = _video_file_path(kind, item_id)
    if not vpath:
        return jsonify({"success": True, "available": False, "manifest": None})
    manifest = trickplay.get_trickplay_manifest(vpath)
    if not manifest:
        return jsonify({"success": True, "available": False, "manifest": None})
    public = {k: v for k, v in manifest.items() if k != "folder"}
    public["sprite_url_template"] = f"/api/analysis/video/{kind}/{item_id}/trickplay/{{index}}.jpg"
    return jsonify({"success": True, "available": True, "manifest": public})


@bp.route("/api/analysis/video/<kind>/<int:item_id>/trickplay/<int:sprite_idx>.jpg", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def get_trickplay_sprite(kind: str, item_id: int, sprite_idx: int):
    vpath = _video_file_path(kind, item_id)
    if not vpath:
        return jsonify({"success": False, "error": "Video not found."}), 404
    fp = trickplay.sprite_file_path(vpath, sprite_idx)
    if not fp:
        return jsonify({"success": False, "error": "Sprite not found."}), 404
    resp = send_file(str(fp), mimetype="image/jpeg", conditional=True)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@bp.route("/api/analysis/video/<kind>/<int:item_id>/trickplay", methods=["POST"])
@admin_only
def build_trickplay(kind: str, item_id: int):
    vpath = _video_file_path(kind, item_id)
    if not vpath:
        return jsonify({"success": False, "error": "Video not found."}), 404
    body = request.get_json(silent=True) or {}
    try:
        res = trickplay.generate_trickplay(
            vpath,
            interval_s=int(body.get("interval_s", trickplay.DEFAULT_INTERVAL_S) or 10),
            force=bool(body.get("force", False)),
        )
    except Exception as exc:  # noqa: BLE001
        return jsonify({"success": False, "error": str(exc)}), 500
    public = {k: v for k, v in res.items() if k != "folder"}
    return jsonify({"success": True, "manifest": public})
