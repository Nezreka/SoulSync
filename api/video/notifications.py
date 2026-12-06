"""Notification connections API (arr-parity P11), admin-only (the blueprint
gate covers the whole prefix). urls and tokens go out masked; a masked value
saved or tested back means the saved one."""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.notifications")


def register_routes(bp):
    @bp.route("/notifications", methods=["GET"])
    def video_notifications_list():
        from core.video.notifications import EVENTS, TYPES, load_connections, masked

        from . import get_video_db
        return jsonify({"connections": [masked(c) for c in load_connections(get_video_db())],
                        "events": list(EVENTS), "types": list(TYPES)})

    @bp.route("/notifications", methods=["POST"])
    def video_notifications_save():
        from core.video.notifications import MaskedSecretLost, masked, save_connection

        from . import get_video_db
        try:
            conn = save_connection(get_video_db(), request.get_json(silent=True) or {})
        except MaskedSecretLost as e:
            return jsonify({"success": False, "error": str(e)}), 400
        if not conn:
            return jsonify({"success": False,
                            "error": "A connection needs a valid type + target "
                                     "(a URL, a token, or a token + chat id for Telegram, "
                                     "a topic for ntfy, a server + token for Gotify)."}), 400
        return jsonify({"success": True, **masked(conn)})

    @bp.route("/notifications/<int:conn_id>", methods=["DELETE"])
    def video_notifications_delete(conn_id):
        from core.video.notifications import delete_connection

        from . import get_video_db
        if not delete_connection(get_video_db(), conn_id):
            return jsonify({"success": False, "error": "Unknown connection."}), 404
        return jsonify({"success": True})

    @bp.route("/notifications/test", methods=["POST"])
    def video_notifications_test():
        """Fire a test message at the posted (possibly unsaved) config."""
        from core.video.notifications import test_connection

        from . import get_video_db
        ok, why = test_connection(request.get_json(silent=True) or {}, get_video_db())
        if not ok:
            return jsonify({"success": False,
                            "error": f"Test failed: {why}" if why else
                                     "Test failed, check the URL/token and the server logs."}), 502
        return jsonify({"success": True})
