"""Games art file serving.

GET /api/games/art/<key> streams one file out of the games art cache.
The only addressable unit is the cache key (the sha256 hex the art
cache names its files with, core/games/artcache.py): the request names
no path, no game, and no kind, so there is nothing to traverse. A key
that is not 64 lowercase hex chars, or that names no picture a game has,
is a plain 404. A game's picture that's gone from the cache is downloaded
again from where it came from.
"""

from __future__ import annotations

from flask import abort, send_file

from core.permissions import signed_in
from core.connect.device_access import device_playback
from utils.logging_config import get_logger

logger = get_logger("games_api.art")


def register_routes(bp):
    @bp.route("/art/<key>", methods=["GET"])
    @device_playback
    @signed_in
    def games_art(key: str):
        from . import _ART_KEY_RE, get_games_library

        if not _ART_KEY_RE.match(key or ""):
            abort(404)
        found = get_games_library().enrichment.art_file(key)
        if found is None:
            abort(404)
        return send_file(found.resolve())
