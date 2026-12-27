"""
System endpoints — status, activity feed, stats.
"""

import logging
import time

from flask import current_app, request
from .auth import require_api_key
from .helpers import api_error, api_success, parse_when

logger = logging.getLogger(__name__)


def log_time(when) -> str:
    """a time the way the log writes it, nothing for None"""
    from utils.structured_log import _iso
    return _iso(when.timestamp()) if when else ""


def register_routes(bp):

    @bp.route("/system/status", methods=["GET"])
    @require_api_key
    def system_status():
        """Server status including uptime and service connectivity."""
        try:
            app = current_app._get_current_object()
            ctx = app.soulsync

            uptime_seconds = time.time() - getattr(app, "start_time", time.time())
            hours, remainder = divmod(int(uptime_seconds), 3600)
            minutes, seconds = divmod(remainder, 60)

            spotify = ctx.get("spotify_client")
            spotify_ok = bool(spotify and spotify.is_authenticated())

            soulseek = ctx.get("download_orchestrator")
            soulseek_ok = bool(soulseek)

            hydrabase = ctx.get("hydrabase_client")
            hydrabase_ok = False
            if hydrabase:
                try:
                    ws, _ = hydrabase.get_ws_and_lock()
                    hydrabase_ok = ws is not None and ws.connected
                except Exception as e:
                    logger.debug("hydrabase status probe failed: %s", e)

            return api_success({
                "uptime": f"{hours}h {minutes}m {seconds}s",
                "uptime_seconds": int(uptime_seconds),
                "services": {
                    "spotify": spotify_ok,
                    "soulseek": soulseek_ok,
                    "hydrabase": hydrabase_ok,
                },
            })
        except Exception as e:
            return api_error("SYSTEM_ERROR", str(e), 500)

    @bp.route("/system/activity", methods=["GET"])
    @require_api_key
    def system_activity():
        """Recent activity feed."""
        try:
            from core.runtime_state import activity_feed
            items = list(activity_feed) if activity_feed else []
            return api_success({"activities": items})
        except Exception as e:
            return api_error("SYSTEM_ERROR", str(e), 500)

    @bp.route("/system/logs", methods=["GET"])
    @require_api_key
    def system_logs():
        """The app's log, newest line first: ?level and above, ?logger, ?search,
        ?job, ?request, ?since, ?until. Or with ?source the end of the log of
        acoustid, post_processing or source_reuse, by ?level and ?search.
        ?lines, at most 500. Admin keys only."""
        from .relay import relay, said
        ask, source = request.args.get, request.args.get("source") or "app"
        most = min(ask("lines", 100, type=int), 500)
        if source == "app":
            try:
                since, until = parse_when(ask("since")), parse_when(ask("until"), end=True)
            except ValueError as e:
                return api_error("BAD_REQUEST", str(e), 400)
            answer, status = relay("GET", "/api/help/events", query={
                "level": ask("level") or "", "q": ask("search") or "", "logger": ask("logger") or "",
                "job": ask("job") or "", "req": ask("request") or "", "limit": most,
                "since": log_time(since), "until": log_time(until)})
        else:
            answer, status = relay("GET", "/api/logs/tail", query={
                "source": source, "level": ask("level") or "", "search": ask("search") or "", "lines": most})
        why = said(answer, status)
        if why:
            return api_error("SYSTEM_ERROR", why, status if status >= 400 else 500)
        # newest first from the app's log, last from the others
        lines = answer["lines"][:most] if source == "app" else answer["lines"][-most:]
        return api_success({"source": source, "lines": lines})

    @bp.route("/system/stats", methods=["GET"])
    @require_api_key
    def system_stats():
        """Combined library + download statistics."""
        try:
            from database.music_database import get_database
            db = get_database()
            lib_stats = db.get_statistics_for_server()
            db_info = db.get_database_info_for_server()

            # Active download count
            download_count = 0
            try:
                from core.runtime_state import download_tasks, tasks_lock
                with tasks_lock:
                    download_count = sum(
                        1 for t in download_tasks.values()
                        if t.get("status") in ("downloading", "queued", "searching")
                    )
            except ImportError:
                pass

            return api_success({
                "library": {
                    "artists": lib_stats.get("artists", 0),
                    "albums": lib_stats.get("albums", 0),
                    "tracks": lib_stats.get("tracks", 0),
                },
                "database": {
                    "size_mb": db_info.get("database_size_mb"),
                    "last_update": db_info.get("last_update"),
                },
                "downloads": {
                    "active": download_count,
                },
            })
        except Exception as e:
            return api_error("SYSTEM_ERROR", str(e), 500)
