"""REST API for Video Playlists and Up-Next manual auto-play (Web + Android/TV)."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.permissions import requires_any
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
@requires_any(*VIDEO_SECTIONS)
def player_up_next(item_type: str, item_id: int):
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    res = VP.resolve_up_next(_vdb(), item_type, item_id, limit=limit)
    return jsonify({"success": True, **res})


# ── Video Playlists CRUD ─────────────────────────────────────────────────

@bp.route("/api/player/video-playlists", methods=["GET"])
@requires_any(*VIDEO_SECTIONS)
def video_playlists_list():
    return jsonify({"success": True, "playlists": VP.list_playlists(_pdb(), _pid())})


@bp.route("/api/player/video-playlists", methods=["POST"])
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
@requires_any(*VIDEO_SECTIONS)
def video_playlists_get(playlist_id: int):
    pl = VP.get_playlist(_pdb(), _pid(), playlist_id)
    if not pl:
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True, "playlist": pl})


@bp.route("/api/player/video-playlists/<int:playlist_id>", methods=["PATCH"])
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
@requires_any(*VIDEO_SECTIONS)
def video_playlists_delete(playlist_id: int):
    if not VP.delete_playlist(_pdb(), _pid(), playlist_id):
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True})


@bp.route("/api/player/video-playlists/<int:playlist_id>/items", methods=["POST"])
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
@requires_any(*VIDEO_SECTIONS)
def video_playlists_remove_item(playlist_id: int, entry_id: int):
    if not VP.remove_item(_pdb(), _pid(), playlist_id, entry_id):
        return jsonify({"success": False, "error": "Item not found."}), 404
    return jsonify({"success": True})
