"""which sides this server runs, and freeing the space of one that's off (#2783).

GET  /api/sides                       every side, on or off (anyone signed in;
                                      the apps read it to skip a side that's off)
GET  /api/sides/<side>/space          what an off side could free, with sizes (admin)
POST /api/sides/<side>/space          {items: [...]} remove them (admin, side off)

the switches themselves stay where they were, in the picker's card
(/api/profiles/me/features and its background pause).
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core import sides
from core.connect.device_access import device_playback
from core.permissions import public
from core.profile_context import admin_only, is_admin_request
from utils.logging_config import get_logger

logger = get_logger("api.sides")

def _audit(action, target_name=None):
    from api.profile_admin import audit
    audit(action, None, target_name, None)


def _side_or_404(side: str):
    # music has no space to free: the profiles and the settings live in its
    # database, and the other sides use both (#3051)
    if side not in sides.EXTRA_SIDES:
        return jsonify({"success": False, "error": "No such side."}), 404
    return None


def create_blueprint() -> Blueprint:
    bp = Blueprint("sides_api", __name__)

    @bp.route("/api/sides", methods=["GET"])
    @public
    @device_playback   # the tv and phone apps read it to hide an off side's tabs
    def sides_state():
        """{music: {on: true}, video: {on, label}, ...}. admins also get each
        side's workers, so they can see nothing runs."""
        admin = is_admin_request()
        body = {}
        for side, st in sides.state().items():
            body[side] = {"label": st["label"], "on": st["on"]}
            if admin:
                body[side]["workers"] = st["workers"]
        return jsonify({"success": True, "sides": body})

    @bp.route("/api/sides/<side>/space", methods=["GET"])
    @admin_only
    def side_space(side):
        bad = _side_or_404(side)
        if bad:
            return bad
        from core import sides_space
        try:
            return jsonify({"success": True, "off": sides.is_off(side), **sides_space.plan(side)})
        except Exception as e:  # noqa: BLE001
            logger.error("free up space plan for %s failed: %s", side, e)
            return jsonify({"success": False, "error": str(e)}), 500

    @bp.route("/api/sides/<side>/space", methods=["POST"])
    @admin_only
    def side_free_space(side):
        bad = _side_or_404(side)
        if bad:
            return bad
        data = request.get_json(silent=True) or {}
        items = data.get("items")
        if not isinstance(items, list) or not items or not all(isinstance(i, str) for i in items):
            return jsonify({"success": False, "error": "Pick what to remove."}), 400
        # the switch is read fresh: a profile that just turned it back on wins
        sides.forget()
        if not sides.is_off(side):
            return jsonify({"success": False, "error": f"{sides.LABELS[side]} is still on. Hide it for "
                            "everyone and pause its background jobs first."}), 409
        # nothing of it may run while its files go
        sides.apply()
        from core import sides_space
        try:
            result = sides_space.free_up(side, items, side_is_off=sides.is_off)
        except PermissionError as e:
            return jsonify({"success": False, "error": str(e)}), 409
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        except Exception as e:  # noqa: BLE001
            logger.error("free up space for %s failed: %s", side, e)
            return jsonify({"success": False, "error": str(e)}), 500
        try:
            _audit("side_space_freed", f"{side}: {', '.join(result['removed']) or 'nothing'}")
        except Exception:  # noqa: BLE001 - the audit line is extra
            logger.debug("audit failed", exc_info=True)
        return jsonify({"success": not result["errors"], **result})

    @bp.route("/api/sides/<side>/backups", methods=["GET"])
    @admin_only
    def side_kept_backups(side):
        """the backups Free up space kept of this side's database"""
        bad = _side_or_404(side)
        if bad:
            return bad
        from core import sides_space
        return jsonify({"success": True, "off": sides.is_off(side),
                        "backups": sides_space.kept_backups(side)})

    @bp.route("/api/sides/<side>/backups/restore", methods=["POST"])
    @admin_only
    def side_restore_backup(side):
        """{name}: put that backup back, now, while the side is off"""
        bad = _side_or_404(side)
        if bad:
            return bad
        name = (request.get_json(silent=True) or {}).get("name")
        sides.forget()
        from core import sides_space
        try:
            result = sides_space.restore(side, name, side_is_off=sides.is_off)
        except PermissionError as e:
            return jsonify({"success": False, "error": str(e)}), 409
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        except Exception as e:  # noqa: BLE001
            logger.error("restore for %s failed: %s", side, e)
            return jsonify({"success": False, "error": str(e)}), 500
        try:
            _audit("side_backup_restored", f"{side}: {result['restored']}")
        except Exception:  # noqa: BLE001
            logger.debug("audit failed", exc_info=True)
        return jsonify({"success": True, **result})

    return bp


__all__ = ["create_blueprint"]
