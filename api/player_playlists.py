"""REST API for Video Playlists and Up-Next manual auto-play (Web + Android/TV)."""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request, stream_with_context
import requests

from core.connect.device_access import device_playback
from core.permissions import requires_any
from core.player import trailer_stream as TS
from core.player import video_playlists as VP
from core.profile_context import get_current_profile_id

bp = Blueprint("player_video_playlists_api", __name__)
VIDEO_SECTIONS = ("movies.access", "tv.access")


def _pdb():
    from api.player import player_db
    return player_db()


def _vdb():
    from api.video import get_video_db
    return get_video_db()


def _pid() -> int:
    try:
        return int(get_current_profile_id() or 1)
    except (TypeError, ValueError):
        return 1


# ── Up-Next for manual playback (TV episodes & movie collections) ────────

@bp.route("/api/player/up-next/<item_type>/<int:item_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_up_next(item_type: str, item_id: int):
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    res = VP.resolve_up_next(_vdb(), item_type, item_id, limit=limit)
    return jsonify({"success": True, **res})


def _youtube_capped() -> bool:
    """a rating cap keeps youtube from playing on by itself: a video has no
    rating to hold it to, so kids fail closed (the same rule as api/video/kids)"""
    from api.video.kids import VideoCap, video_cap
    cap = video_cap()
    if cap is None:
        return False
    return not (isinstance(cap, VideoCap) and cap.movie is None and cap.show is None)


@bp.route("/api/player/up-next/youtube/<video_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_up_next_youtube(video_id: str):
    """the next video in this one's channel for this profile (core/player/youtube.up_next)"""
    from core.player import playable
    from core.player import progress
    from core.player import youtube as YT
    try:
        playable.check("youtube")
    except playable.Refused as exc:
        return jsonify({"success": False, "error": exc.message}), exc.status
    if not video_id or len(video_id) > 64:
        return jsonify({"success": False, "error": "unknown video"}), 400
    if _youtube_capped():
        return jsonify({"success": True, "reason": "none", "items": []})
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    watched = progress.finished_ids(_pdb(), _pid(), "youtube")
    conn = _vdb()._get_connection()
    try:
        res = YT.up_next(conn, video_id, watched, limit=limit)
    finally:
        conn.close()
    return jsonify({"success": True, **res})


# ── Video Playlists CRUD ─────────────────────────────────────────────────

@bp.route("/api/player/video-playlists", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_list():
    return jsonify({"success": True, "playlists": VP.list_playlists(_pdb(), _pid())})


@bp.route("/api/player/video-playlists", methods=["POST"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_create():
    body = request.get_json(silent=True) or {}
    try:
        pl = VP.create_playlist(
            _pdb(),
            _pid(),
            body.get("name", ""),
            description=body.get("description", ""),
            items=body.get("items") if isinstance(body.get("items"), list) else None,
        )
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, "playlist": pl}), 201


@bp.route("/api/player/video-playlists/<int:playlist_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_get(playlist_id: int):
    pl = VP.get_playlist(_pdb(), _pid(), playlist_id)
    if not pl:
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True, "playlist": pl})


@bp.route("/api/player/video-playlists/<int:playlist_id>", methods=["PATCH"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_update(playlist_id: int):
    body = request.get_json(silent=True) or {}
    try:
        pl = VP.update_playlist(
            _pdb(),
            _pid(),
            playlist_id,
            name=body.get("name"),
            description=body.get("description"),
            item_order=body.get("item_order"),
        )
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    if not pl:
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True, "playlist": pl})


@bp.route("/api/player/video-playlists/<int:playlist_id>", methods=["DELETE"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_delete(playlist_id: int):
    if not VP.delete_playlist(_pdb(), _pid(), playlist_id):
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True})


@bp.route("/api/player/video-playlists/<int:playlist_id>/items", methods=["POST"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_add_item(playlist_id: int):
    body = request.get_json(silent=True) or {}
    try:
        added = VP.add_item(_pdb(), _pid(), playlist_id, body)
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    if not added:
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True, "item": added}), 201


@bp.route("/api/player/video-playlists/<int:playlist_id>/items/<int:entry_id>", methods=["DELETE"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_remove_item(playlist_id: int, entry_id: int):
    if not VP.remove_item(_pdb(), _pid(), playlist_id, entry_id):
        return jsonify({"success": False, "error": "Item not found."}), 404
    return jsonify({"success": True})


# ── In-App Trailer Stream Proxy ──────────────────────────────────────────

@bp.route("/api/player/trailer/<youtube_key>/stream", methods=["GET", "HEAD"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_trailer_stream(youtube_key: str):
    """Proxy a resolved YouTube trailer stream with Range support for in-app playback."""
    resolved = TS.resolve_trailer(youtube_key)
    if not resolved:
        return jsonify({"success": False, "error": "Trailer stream unavailable."}), 404

    req_headers = dict(resolved.headers)
    range_hdr = request.headers.get("Range")
    if range_hdr:
        req_headers["Range"] = range_hdr

    try:
        upstream = requests.get(
            resolved.url,
            headers=req_headers,
            stream=True,
            timeout=(10, 30),
        )
    except requests.RequestException:
        return jsonify({"success": False, "error": "Could not reach trailer stream."}), 502

    if upstream.status_code >= 400:
        upstream.close()
        return jsonify({"success": False, "error": f"Upstream returned {upstream.status_code}"}), 502

    resp_headers: dict[str, str] = {
        "Content-Type": upstream.headers.get("Content-Type", resolved.content_type),
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=300",
    }
    for hdr in ("Content-Length", "Content-Range"):
        val = upstream.headers.get(hdr)
        if val:
            resp_headers[hdr] = val

    if request.method == "HEAD":
        upstream.close()
        return Response(b"", status=upstream.status_code, headers=resp_headers)

    def _generate():
        try:
            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    return Response(
        stream_with_context(_generate()),
        status=upstream.status_code,
        headers=resp_headers,
    )
