"""SoulSync — GAMES side API package (isolated).

A SEPARATE Flask blueprint from the music API (api_v1) and the video API
(api/video). It reads only database/games_library.db via the games
service layer (core.games.service.GamesLibrary) and imports nothing
from the music or video API layers. Registered in web_server.py with a
single additive line at url_prefix '/api/games', so music and video
routing are untouched.

Routes are thin adapters: every answer comes from the service layer
(setup state, dashboard, library pages, game detail, catalog search,
import, enrichment) — no games business logic lives here.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path

from flask import Blueprint, jsonify

from utils.logging_config import get_logger

logger = get_logger("games_api")

# Lazily-created, process-wide GamesLibrary handle (the api.video
# get_video_db pattern). GamesDatabase itself guards schema init
# once-per-path, so this just avoids rebuilding the wrapper.
_games_library = None
_games_library_lock = threading.Lock()


def get_games_library():
    """Return the shared GamesLibrary instance (created on first use)."""
    global _games_library
    lib = _games_library
    if lib is None:
        with _games_library_lock:
            lib = _games_library
            if lib is None:
                from core.games.service import GamesLibrary

                lib = GamesLibrary()
                if _games_library is None:
                    _games_library = lib
    return lib


def peek_games_library():
    """The shared GamesLibrary if something already opened it, else None.
    For readers outside the games side (server activity) that must not open
    the games database just to find nothing is playing."""
    return _games_library


# Art files are addressed by their cache key — the sha256 hex the art
# cache names its files with (core/games/artcache.py). A payload never
# carries a filesystem path to the browser, and the art route accepts
# nothing but a key, so there is no path for a request to traverse.
_ART_KEY_RE = re.compile(r"^[0-9a-f]{64}$")


def art_key_for_path(local_path) -> str | None:
    """The cache key for a recorded art file, or None when the recorded
    path is not a cache file (its stem is not a sha256 hex)."""
    if not local_path:
        return None
    stem = Path(str(local_path)).stem
    return stem if _ART_KEY_RE.match(stem) else None


def art_url(local_path) -> str | None:
    """The /api/games/art URL for a recorded art file, or None. Art used in
    place on a collection's own mount (#2779) is 'ref:<key>' and served by
    /api/games/media/<key>."""
    if isinstance(local_path, str) and local_path.startswith("ref:"):
        ref = local_path[4:]
        return f"/api/games/media/{ref}" if _ART_KEY_RE.match(ref) else None
    key = art_key_for_path(local_path)
    return f"/api/games/art/{key}" if key else None


def continue_art_url(item: dict) -> str | None:
    """The art a Continue playing card shows: the cached boxart, then the
    IGDB cover the metadata carries, then a cached title screen or snap.
    Pops the raw path fields so no local path leaves the server."""
    boxart = art_url(item.pop("boxart_path", None))
    snap = art_url(item.pop("snap_path", None))
    cover = item.pop("cover_url", None)
    return boxart or (cover if isinstance(cover, str) and cover else None) or snap


def json_object_body():
    """The request's JSON body as a dict: ``(body, None)`` or an error.

    An absent body reads as an empty dict (the routes' own field
    checks then answer). A body that IS present but is not a JSON
    object — an array, a string, unparseable — is a 400: the action
    routes read fields with .get(), and calling that on a list 500s.
    """
    from flask import jsonify, request

    if not request.data:
        return {}, None
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return None, (jsonify({"error": "a JSON object body is required"}), 400)
    return body, None


def setup_gate(library):
    """None when games setup is complete, else a 409 naming what's missing.

    The read routes sit behind this: until the required IGDB +
    ScreenScraper setup exists (docs/design-games.md §3) the section
    is in its finish-setup state, and the API says so instead of
    serving a library the UI would only have to gate again. Setup,
    settings, import, enrich and art stay open — they are how setup
    gets finished, and DATs/imports need no credentials.
    """
    from flask import jsonify

    state = library.setup_state()
    if state["ready"]:
        return None
    return jsonify({
        "error": "games setup is not complete",
        "missing": state["missing"],
        "setup_required": True,
    }), 409


def games_access_gate():
    """None when the current profile may use Games, else a 403 refusal.

    Admins always pass. Standalone unit tests that run without SoulSync's
    central profile permission context on ``flask.g`` also pass so isolated
    Games blueprint tests stay self-contained.
    """
    from flask import g, has_request_context, jsonify

    if not has_request_context():
        return None
    if getattr(g, "is_admin", False):
        return None
    perms = getattr(g, "perms", None)
    if isinstance(perms, dict) and perms.get("games.access") is False:
        return jsonify({"error": "Games access is disabled for this profile.", "code": "games_denied"}), 403
    return None


def current_games_rating_cap() -> int | None:
    """Maximum allowed age (int) for Games on the current request, or None.

    Checks ``games.max_rating`` from SoulSync's central permission map first,
    then falls back to the profile's ``max_rating`` via ``core.content_filter``.
    Admins and unrestricted profiles get None.
    """
    from flask import g, has_request_context

    if not has_request_context():
        return None
    if getattr(g, "is_admin", False):
        return None
    from core.content_filter import cap_age, current_restrictions

    perms = getattr(g, "perms", None)
    if isinstance(perms, dict) and "games.max_rating" in perms:
        val = perms.get("games.max_rating")
        if val == "follow":
            val = perms.get("movies.max_rating")
        if val in (None, "", "any"):
            return None
        return cap_age(str(val))
    return current_restrictions().get("cap")


def game_rating_allowed(age_rating: str | None, cap: int | None) -> bool:
    """True when a game with ``age_rating`` may be shown/played under ``cap``."""
    if cap is None:
        return True
    from core.content_filter import title_allowed

    return title_allowed(age_rating, cap)


_WATCH_PATHS = re.compile(
    r"^/(?:sessions/?|sessions/[^/]+/?|sessions/[^/]+/(?:watch/(?:join|leave|rtc)|hls/[^/]+|chat)"
    r"|remote/sessions/?|remote/sessions/[^/]+/watch/(?:join|rtc)|art/.+)$"
)


_MEDIA_PATH = re.compile(r"^/media/([0-9a-f]{64})$")


def _media_is_image(key: str) -> bool:
    from core.games.media_refs import lookup

    ref = lookup(get_games_library().db, key)
    return bool(ref) and ref["kind"] not in ("video", "manual")


def _games_subpath(path: str) -> str:
    """the part after /api/games (the blueprint mounts there, under any base path)"""
    i = path.find("/api/games")
    return path[i + len("/api/games"):] if i >= 0 else path


def create_games_blueprint() -> Blueprint:
    """Build the isolated /api/games blueprint with all games sub-routes."""
    bp = Blueprint("games_api", __name__)

    @bp.before_request
    def _games_access():
        # one gate for the whole side: a route that forgot its own
        # games_access_gate() call (downloads, wishlist, watchlist, saves,
        # tools and more did) no longer serves a profile with Games off.
        # watching stands on its own (games.watch): the live list, a session,
        # watch join/leave, its streams and chat, and the art on their cards
        from flask import request

        sub = _games_subpath(request.path)
        if _WATCH_PATHS.match(sub):
            return None
        media = _MEDIA_PATH.match(sub)
        if media and _media_is_image(media.group(1)):
            # box art used in place shows on the same cards art does; a
            # video or a manual needs Games access like the game itself
            return None
        return games_access_gate()

    from .actions import register_routes as reg_actions
    from .art import register_routes as reg_art
    from .automations import register_routes as reg_automations
    from .cores import register_routes as reg_cores
    from .dashboard import register_routes as reg_dashboard
    from .downloads import register_routes as reg_downloads
    from .issues import register_routes as reg_issues
    from .jobs import register_routes as reg_jobs
    from .library import register_routes as reg_library
    from .metadata import register_routes as reg_metadata
    from .remote import register_routes as reg_remote
    from .saves import register_routes as reg_saves
    from .sessions import register_routes as reg_sessions
    from .setup import register_routes as reg_setup
    from .tools import register_routes as reg_tools
    from .watchlist import register_routes as reg_watchlist
    from .wishlist import register_routes as reg_wishlist

    reg_setup(bp)
    reg_dashboard(bp)
    reg_library(bp)
    reg_art(bp)
    reg_automations(bp)
    reg_actions(bp)
    reg_wishlist(bp)
    reg_downloads(bp)
    reg_watchlist(bp)
    reg_tools(bp)
    reg_cores(bp)
    reg_saves(bp)
    reg_sessions(bp)
    reg_issues(bp)
    reg_jobs(bp)
    reg_metadata(bp)
    reg_remote(bp)

    @bp.errorhandler(sqlite3.OperationalError)
    def _games_db_unavailable(err):
        # #2708: a games db that can't be opened (an unwritable folder,
        # most often in Docker) said only "500". say what to fix.
        if "unable to open database file" not in str(err):
            raise err
        from database.games_database import default_path

        logger.error("Games database could not be opened at %s: %s", default_path(), err)
        return (
            jsonify(
                {
                    "error": "The games database could not be opened. SoulSync needs to write to its folder: "
                    "set GAMES_DATABASE_PATH to a file in your data folder (in Docker, /app/data/games_library.db).",
                    "code": "games_db_unavailable",
                }
            ),
            503,
        )

    return bp
