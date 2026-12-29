"""Guest-to-server import API blueprint (Phase 7.2)."""

from __future__ import annotations

from typing import Any, Callable, Dict

from flask import Blueprint, jsonify, request

from core.permissions import requires
from core.player import guest_import as GI
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.guest_import")

bp = Blueprint("guest_import", __name__)

_deps: Dict[str, Any] = {"get_database": None}


def configure(*, get_database: Callable[[], Any]) -> None:
    _deps["get_database"] = get_database


def create_blueprint() -> Blueprint:
    return bp


def _db() -> Any:
    getter = _deps.get("get_database")
    if getter is None:
        from database.music_database import get_database
        return get_database()
    return getter()


@bp.route("/api/player/music/guest-import", methods=["POST"])
@requires("music.access")
def post_guest_import():
    """Import a demo guest's localStorage favorites and playlists into the active profile."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "JSON body is required"}), 400
    pid = str(get_current_profile_id() or "1")
    try:
        result = GI.import_guest_collection(_db(), pid, payload)
        return jsonify({"success": True, **result})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception as exc:
        logger.error("Guest import failed: %s", exc)
        return jsonify({"success": False, "error": "Guest import failed"}), 500
