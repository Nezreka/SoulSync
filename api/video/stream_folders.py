"""stream folders (#2565): where .strm files and stream links live, the
scan that reads them, and what it found. admin only (api/video/access)."""

from __future__ import annotations

import threading

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.stream_folders")

_scan_lock = threading.Lock()


def _cfg():
    from core.settings import config_manager
    return config_manager


def run_scan(db) -> dict:
    """read every stream folder now. one at a time: a second ask waits"""
    from core.video import stream_links as SL
    with _scan_lock:
        return SL.scan(db, SL.stream_paths(_cfg().get))


def register_routes(bp):
    @bp.route("/stream-folders", methods=["GET"])
    def video_stream_folders():
        from core.video import stream_links as SL
        from . import get_video_db
        return jsonify({"success": True, "paths": SL.stream_paths(_cfg().get),
                        **SL.summary(get_video_db())})

    @bp.route("/stream-folders", methods=["PUT"])
    def video_stream_folders_save():
        from core.video import stream_links as SL
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        paths = body.get("paths")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            return jsonify({"success": False, "error": "paths must be a list of folders"}), 400
        clean = list(dict.fromkeys(p.strip() for p in paths if p.strip()))
        _cfg().set(SL.STREAM_PATHS_KEY, clean)
        db = get_video_db()
        try:
            counts = run_scan(db)
        except Exception:  # noqa: BLE001 - the setting is saved either way
            logger.exception("stream folder scan failed")
            counts = None
        return jsonify({"success": True, "paths": clean, "scanned": counts, **SL.summary(db)})

    @bp.route("/stream-folders/scan", methods=["POST"])
    def video_stream_folders_scan():
        from core.video import stream_links as SL
        from . import get_video_db
        db = get_video_db()
        try:
            counts = run_scan(db)
        except Exception:  # noqa: BLE001
            logger.exception("stream folder scan failed")
            return jsonify({"success": False, "error": "The scan failed, the log says why"}), 500
        return jsonify({"success": True, "scanned": counts, **SL.summary(db)})
