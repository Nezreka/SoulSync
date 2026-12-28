"""Video backup management API (arr-parity P10) — admin-only (the blueprint
gate covers the prefix; restore is as sensitive as it gets)."""

from __future__ import annotations

from flask import jsonify, request, send_file

from core.security.step_up import recent_auth
from utils.logging_config import get_logger

logger = get_logger("video_api.backups")


def register_routes(bp):
    @bp.route("/backups", methods=["GET"])
    def video_backups_list():
        from core.video.backup_restore import list_backups, pending_restore
        return jsonify({"success": True, "backups": list_backups(),
                        "pending_restore": pending_restore()})

    @bp.route("/backups", methods=["POST"])
    def video_backups_create():
        from core.video.backup_restore import create_now

        def run(progress=None):
            res = create_now(progress=progress, lock_held=progress is not None)
            if not res.get("ok"):
                return {"success": False, "error": res.get("error")}
            return {"success": True, "name": res["name"], "size_bytes": res["size_bytes"]}

        if request.headers.get("Prefer") == "respond-async":
            from core.backup_jobs import start
            return start("video", run)
        result = run()
        return jsonify(result), 200 if result["success"] else 500

    @bp.route("/backups/status/<job_id>", methods=["GET"])
    def video_backup_status(job_id):
        from core.backup_jobs import status
        job = status("video", job_id)
        return jsonify(job) if job else (jsonify({"success": False, "error": "Backup job unavailable."}), 404)

    @bp.route("/backups/restore", methods=["POST"])
    @recent_auth
    def video_backups_restore():
        """Stage a backup — the swap happens on the next restart, and the
        current database is set aside (kept) rather than deleted."""
        from core.video.backup_restore import stage_restore
        body = request.get_json(silent=True) or {}
        res = stage_restore(body.get("name"))
        if not res.get("ok"):
            return jsonify({"success": False, "error": res.get("error")}), 400
        return jsonify({"success": True, "pending": res["pending"]})

    @bp.route("/backups/restore", methods=["DELETE"])
    def video_backups_restore_cancel():
        from core.video.backup_restore import cancel_restore
        if not cancel_restore():
            return jsonify({"success": False, "error": "No restore is staged."}), 404
        return jsonify({"success": True})

    @bp.route("/backups/<name>/download", methods=["GET"])
    @recent_auth
    def video_backups_download(name):
        from core.video.backup_restore import _resolve
        p = _resolve(name)
        if not p:
            return jsonify({"error": "Unknown backup."}), 404
        response = send_file(p, as_attachment=True, download_name=name)
        # a whole database: never kept by a browser or a proxy (the music side's rule)
        response.headers["Cache-Control"] = "no-store"
        return response
