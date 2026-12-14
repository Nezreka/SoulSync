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
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("games_api.dashboard")


def register_routes(bp):
    @bp.route("/dashboard", methods=["GET"])
    @signed_in
    def games_dashboard():
        from . import (
            art_url,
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
            item["boxart_url"] = art_url(item.pop("boxart_path", None))
        return jsonify(payload)
