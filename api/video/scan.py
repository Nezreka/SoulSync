"""Video library scan endpoints.

POST /api/video/scan/request -> start a background scan of the active server
GET  /api/video/scan/status  -> current scan progress/state

The scan READS the media server (source of truth) into video.db. Triggering the
server's own rescan (post-download) is wired separately into the download flow.
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.scan")


def register_routes(bp):
    @bp.route("/scan/request", methods=["POST"])
    def video_scan_request():
        from . import get_video_db
        from core.video.scanner import get_video_scanner
        from core.video.sources import scan_video_source
        body = request.get_json(silent=True) or {}
        mode = body.get("mode", "full")
        # Which library to scan — movies and TV are independent libraries, so the
        # UI can target one or both. The scanner normalizes/validates it.
        media_type = body.get("media_type", "all")
        # one server library by name (#2655): incremental, full or deep, kept
        # inside that library; it runs after any scan already going
        library = str(body.get("library") or "").strip()
        if library:
            return _scan_one_library(mode, media_type, library)
        scanner = get_video_scanner(get_video_db())
        return jsonify(scanner.request_scan(scan_video_source, mode, media_type))

    def _scan_one_library(mode, media_type, library):
        from . import get_video_db
        from core.video import library_scan
        if mode not in ("incremental", "full", "deep"):
            return jsonify({"status": "error", "error": "mode must be incremental, full or deep"}), 400
        kind = "show" if media_type in ("show", "tv") else "movie" if media_type == "movie" else None
        choices = _scan_choices(get_video_db())
        if (kind, library) not in choices:
            return jsonify({"status": "error",
                            "error": "%s isn't one of the libraries SoulSync reads." % library}), 404
        library_scan.start(get_video_db(), [(kind, library)], manual=True, mode=mode)
        return jsonify({"status": "started", "mode": mode, "media_type": kind, "library": library})

    def _scan_choices(db):
        from core.video import library_scan
        from core.video.sources import resolve_video_server
        server = resolve_video_server(db)
        if not server:
            return []
        return library_scan.picks(db.get_library_selection(server))

    @bp.route("/scan/libraries", methods=["GET"])
    def video_scan_libraries():
        """the server libraries SoulSync reads, each scannable on its own (#2655)"""
        from . import get_video_db
        from core.video import library_scan
        db = get_video_db()
        try:
            picks = _scan_choices(db)
        except Exception:   # noqa: BLE001 - no server: nothing to pick
            picks = []
        return jsonify({"libraries": [{"kind": k, "title": t} for k, t in picks],
                        "scans": library_scan.status()})

    @bp.route("/scan/status", methods=["GET"])
    def video_scan_status():
        from . import get_video_db
        from core.video.scanner import get_video_scanner
        from core.video.stats import _iso_utc
        db = get_video_db()
        status = dict(get_video_scanner(db).get_status() or {})
        # when the whole library was last read in, so the tools card can say
        # "last scan: 2 days ago" instead of "Never" after every reload
        try:
            status.setdefault("last_scan_at", _iso_utc(db.get_setting("video_last_scan_at")))
        except Exception:   # noqa: BLE001 - a nicety on a status poll
            status.setdefault("last_scan_at", None)
        return jsonify(status)

    # ── removals a scan held back (#2488) ────────────────────────────────────
    # a scan that couldn't confirm it read the whole library keeps titles that
    # look removed instead of deleting most of it on a partial answer. these
    # let an admin see them and say yes (or keep them). database rows only.
    @bp.route("/scan/held", methods=["GET"])
    def video_scan_held():
        from . import get_video_db
        from .access import is_admin
        if not is_admin():
            return jsonify({"success": False, "error": "Admin only."}), 403
        return jsonify({"success": True, "held": get_video_db().held_prunes()})

    @bp.route("/scan/held/confirm", methods=["POST"])
    def video_scan_held_confirm():
        from . import get_video_db
        from core.video import library_manager
        body = request.get_json(silent=True) or {}
        table, server = str(body.get("table") or ""), str(body.get("server_source") or "")
        if table not in ("movies", "shows") or not server:
            return jsonify({"success": False, "error": "Which library?"}), 400
        db = get_video_db()
        removed = db.confirm_held_prune(table, server)
        try:
            library_manager.forget(db)   # the manager's summed rows describe the old library
        except Exception:   # noqa: BLE001 - it rebuilds on its own anyway
            logger.debug("library manager forget failed", exc_info=True)
        return jsonify({"success": True, "removed": removed})

    @bp.route("/scan/held/dismiss", methods=["POST"])
    def video_scan_held_dismiss():
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        table, server = str(body.get("table") or ""), str(body.get("server_source") or "")
        if table not in ("movies", "shows") or not server:
            return jsonify({"success": False, "error": "Which library?"}), 400
        get_video_db().dismiss_held_prune(table, server)
        return jsonify({"success": True})

    @bp.route("/scan/stop", methods=["POST"])
    def video_scan_stop():
        from . import get_video_db
        from core.video.scanner import get_video_scanner
        return jsonify(get_video_scanner(get_video_db()).cancel())

    # ── Server-side scan (distinct from the SoulSync-reads-server scan above) ──
    # This tells the media server (Plex/Jellyfin) to rescan its OWN folders so
    # newly-downloaded files get indexed — the manual twin of the post-download
    # 'Index New Video Files' automation. media_type scopes it to Movies / TV / both.
    @bp.route("/scan/server", methods=["POST"])
    def video_scan_server():
        from core.video.sources import refresh_video_server_sections
        body = request.get_json(silent=True) or {}
        media_type = body.get("media_type", "all")
        return jsonify(refresh_video_server_sections(media_type))

    @bp.route("/scan/server/status", methods=["GET"])
    def video_scan_server_status():
        # {scanning: true|false|null} — null when the adapter can't report state.
        from core.video.sources import video_server_scan_in_progress
        media_type = request.args.get("media_type", "all")
        return jsonify({"scanning": video_server_scan_in_progress(media_type)})
