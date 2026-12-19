"""Video dashboard endpoint — live counts from video.db.

GET /api/video/dashboard -> {library:{...}, downloads:{...}, watchlist, wishlist}
With an empty database every value is a real 0.
"""

from __future__ import annotations

from flask import jsonify

from utils.logging_config import get_logger

logger = get_logger("video_api.dashboard")


def register_routes(bp):
    @bp.route("/health", methods=["GET"])
    def video_health():
        """Aggregated system health strip (library roots, disk space, recycle
        folder, maintenance errors, monitor liveness). Cheap + local only."""
        from . import get_video_db
        try:
            from core.video.health import collect
            return jsonify(collect(get_video_db()))
        except Exception:
            logger.exception("video health failed")
            return jsonify({"status": "ok", "checks": []})

    @bp.route("/dashboard/continue-watching", methods=["GET"])
    def video_continue_watching():
        """The resume row: what you are part-way through, newest first.

        Its own endpoint rather than a key on /dashboard, because it is the one
        part of that page that changes while you are not looking at it - you
        watch something on the TV and want the row right when you come back -
        and the rest of the dashboard payload is a set of counts that does not
        need re-fetching to answer that.

        Always 200 with a list. An empty row renders nothing, so a failure here
        must degrade to "nothing to resume" rather than to a broken band.
        """
        from . import get_video_db
        from core.video.sources import resolve_video_server
        try:
            db = get_video_db()
            from core.video.watch_scope import current_watcher
            from core.profile_context import get_current_profile_id
            from core.player import progress
            from database.player_database import get_player_database
            pid = get_current_profile_id()
            hidden = progress.dismissed_at(get_player_database(), pid) if pid is not None else {}
            rows = db.continue_watching(server_source=resolve_video_server(), limit=min(50, 20 + len(hidden)),
                                        watcher=current_watcher().rows)
            from .kids import filter_mixed_library_items, video_cap
            rows = progress.visible_server_cards(rows, hidden)[:20]
            # a show row's id is the episode, the rating is on show_id
            rows = filter_mixed_library_items(db, rows, video_cap(), show_id_key="show_id")
            return jsonify({"items": rows})
        except Exception:
            logger.exception("continue watching failed")
            return jsonify({"items": []})

    @bp.route("/dashboard", methods=["GET"])
    def video_dashboard():
        from . import get_video_db
        from core.video.sources import resolve_video_server
        try:
            server = resolve_video_server()                 # the VIDEO server, not music's active
            db = get_video_db()
            stats = db.dashboard_stats(server_source=server)
            stats["server"] = server
            stats["recent"] = db.recently_added(server_source=server, limit=20)
            from .kids import filter_mixed_library_items, video_cap
            stats["recent"] = filter_mixed_library_items(db, stats["recent"], video_cap())
            from .access import is_admin
            if not is_admin():
                # how much disk the library takes is the admin's (#2207)
                stats.get("library", {}).pop("size_bytes", None)
            return jsonify(stats)
        except Exception:
            logger.exception("Failed to build video dashboard stats")
            return jsonify({"error": "Failed to load video dashboard stats"}), 500
