"""Games dashboard endpoint.

GET /api/games/dashboard -> per-system catalog size, owned counts and
completeness, plus the most recent imports. Completeness follows
Boulder's owned rule (docs/design-games.md §3): only fully-owned games
count as owned; partially filed games surface as their own count.

Recent-import rows are projected before they leave: the rom's name,
game and system are the client's business, the filed copy's absolute
path is not. Behind the setup gate like the other reads — 409 naming
the missing pieces until setup is complete. A failure is a logged
500, never an empty 200 dressed up as an empty library.
"""

from __future__ import annotations

from flask import jsonify

from core.permissions import signed_in
from core.profile_context import get_current_profile_id, is_admin_request
from utils.logging_config import get_logger

logger = get_logger("games_api.dashboard")


def _asks_and_issues() -> dict:
    """the Requests and Issues badges, music's rule: an admin sees what's
    waiting on them, anyone else the news on their own (cleared as they look)"""
    out = {"requests": 0, "issues": 0}
    pid = int(get_current_profile_id() or 1)
    admin = is_admin_request()
    try:
        from core.requests.media import GAME
        from database.music_database import get_database

        mdb = get_database()
        if admin:
            out["requests"] = len(mdb.list_media_requests(status="pending", kind=GAME))
        else:
            out["requests"] = sum(
                1 for r in mdb.list_media_requests(profile_id=pid, kind=GAME)
                if r.get("status") != "pending" and not r.get("seen_at")
            )
    except Exception:
        logger.debug("games request count failed", exc_info=True)
    try:
        from . import issues as games_issues

        store = games_issues._store()
        if games_issues._manages():
            out["issues"] = int(store.get_issue_counts(True, pid).get("open", 0))
        else:
            out["issues"] = int(store.issue_threads.unread_count(pid))
    except Exception:
        logger.debug("games issue count failed", exc_info=True)
    return out


def register_routes(bp):
    @bp.route("/nav-counts", methods=["GET"])
    @signed_in
    def games_nav_counts():
        """the sidebar's little numbers: wishes still open, watchlist rules,
        downloads moving. three small counts, cheap enough to poll"""
        from . import games_access_gate, get_games_library

        denied = games_access_gate()
        if denied is not None:
            return denied
        try:
            db = get_games_library().db
            wl = db.wishlist_counts()
            dl = db.download_counts()
            with db.connect() as conn:
                watch = int(conn.execute("SELECT COUNT(*) FROM game_watchlist").fetchone()[0])
            out = {
                "wishlist": int(wl.get("total", 0)) - int(wl.get("fulfilled", 0)),
                "watchlist": watch,
                "downloads": int(dl.get("active", 0)),
            }
            out.update(_asks_and_issues())
            return jsonify(out)
        except Exception:
            logger.exception("games nav counts failed")
            return jsonify({"error": "could not count"}), 500

    @bp.route("/dashboard", methods=["GET"])
    @signed_in
    def games_dashboard():
        from . import (
            continue_art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )
        from .sessions import public_session

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        try:
            pid = int(get_current_profile_id() or 1)
            payload = library.dashboard(profile_id=pid)
        except Exception:
            logger.exception("games dashboard failed")
            return jsonify({"error": "dashboard failed"}), 500
        cap = current_games_rating_cap()
        for entry in payload["recently_imported"]:
            entry.pop("path", None)
            entry["boxart_url"] = continue_art_url(entry)
        if cap is not None:
            def _allowed_game_id(gid) -> bool:
                if gid is None:
                    return False
                meta = library.game_metadata(int(gid))
                return game_rating_allowed((meta or {}).get("age_rating"), cap)

            payload["watching_now"] = [
                public_session(s)
                for s in payload.get("watching_now", [])
                if _allowed_game_id(s.get("game_id"))
            ]
            payload["continue_playing"] = [
                item
                for item in payload.get("continue_playing", [])
                if _allowed_game_id(item.get("game_id"))
            ]
        else:
            payload["watching_now"] = [public_session(s) for s in payload.get("watching_now", [])]
        for item in payload.get("continue_playing", []):
            item["boxart_url"] = continue_art_url(item)
        return jsonify(payload)
