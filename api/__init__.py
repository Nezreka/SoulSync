"""
SoulSync Public REST API  (v1)

Blueprint factory + rate-limiter initialisation.
"""

from flask import Blueprint
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from utils.logging_config import get_logger
from .helpers import api_error

logger = get_logger("api_v1")

# ---------------------------------------------------------------------------
# Rate limiter (initialised with the app in web_server.py via limiter.init_app)
# ---------------------------------------------------------------------------
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[],           # No global default — limits are applied per-blueprint
    storage_uri="memory://",
)

# a caller with a valid api key (metasync, dashboards) pages the library in
# bursts, and 60 a minute per address cut the weekly report off halfway
# (#1923). keyed callers get their own, bigger bucket; everyone else keeps
# the old one per address. a bogus key never earns the bigger bucket.
ANON_RATE = "60 per minute"
KEYED_RATE = "600 per minute"


def _valid_key_hash():
    from flask import current_app
    from .auth import _hash_key, _match_api_key, _request_api_key

    try:
        raw = _request_api_key()
        if raw and _match_api_key(current_app.soulsync["config_manager"], raw):
            return _hash_key(raw)
    except Exception:
        logger.debug("rate limit key check failed", exc_info=True)
    return None


def _rate_bucket():
    key_hash = _valid_key_hash()
    return "key:" + key_hash if key_hash else get_remote_address()


def _rate_value():
    return KEYED_RATE if _valid_key_hash() else ANON_RATE


def create_api_blueprint():
    """Build and return the /api/v1 Blueprint with all sub-modules registered."""

    bp = Blueprint("api_v1", __name__)

    # ---- import & register sub-module routes ----
    from .library import register_routes as reg_library
    from .library_check import register_routes as reg_library_check
    from .system import register_routes as reg_system
    from .search import register_routes as reg_search
    from .wishlist import register_routes as reg_wishlist
    from .soundcloud_exact import register_routes as reg_soundcloud_exact
    from .watchlist import register_routes as reg_watchlist
    from .downloads import register_routes as reg_downloads
    from .playlists import register_routes as reg_playlists
    from .settings import register_routes as reg_settings
    from .settings_areas import register_routes as reg_settings_areas
    from .discover import register_routes as reg_discover
    from .profiles import register_routes as reg_profiles
    from .retag import register_routes as reg_retag
    from .listenbrainz import register_routes as reg_listenbrainz
    from .cache import register_routes as reg_cache
    from .metasync import register_routes as reg_metasync
    from .metasync_depot import register_routes as reg_metasync_depot
    from .request import register_routes as reg_request
    from .video_v1 import register_routes as reg_video
    from .sample import register_routes as reg_sample
    from .links import register_routes as reg_links
    from .maintenance import register_routes as reg_maintenance
    from .source_search import register_routes as reg_source_search
    from .request import start_cleanup_thread as _start_request_cleanup

    # ---- rate-limit only /api/v1 routes (not the whole app) ----
    limiter.limit(_rate_value, key_func=_rate_bucket)(bp)

    reg_library(bp)
    reg_library_check(bp)
    reg_system(bp)
    reg_search(bp)
    reg_wishlist(bp)
    reg_soundcloud_exact(bp)
    reg_watchlist(bp)
    reg_downloads(bp)
    reg_playlists(bp)
    reg_settings(bp)
    reg_settings_areas(bp)
    reg_discover(bp)
    reg_profiles(bp)
    reg_retag(bp)
    reg_listenbrainz(bp)
    reg_cache(bp)
    reg_metasync(bp)
    reg_metasync_depot(bp)
    reg_request(bp)
    reg_video(bp)
    reg_sample(bp)
    reg_links(bp)
    reg_maintenance(bp)
    reg_source_search(bp)

    # Start the periodic cleanup timer for in-memory request tracking so
    # idle periods don't leave stale entries in memory. Idempotent across
    # calls; safe with multi-blueprint registration.
    _start_request_cleanup()

    # ---- error handlers (scoped to this Blueprint) ----
    @bp.errorhandler(400)
    def _bad_request(e):
        return api_error("BAD_REQUEST", str(e), 400)

    @bp.errorhandler(404)
    def _not_found(e):
        return api_error("NOT_FOUND", "Resource not found.", 404)

    @bp.errorhandler(429)
    def _rate_limited(e):
        return api_error("RATE_LIMITED", "Too many requests. Please slow down.", 429)

    @bp.errorhandler(500)
    def _internal(e):
        return api_error("INTERNAL_ERROR", "An internal server error occurred.", 500)

    @bp.errorhandler(Exception)
    def _unhandled(e):
        logger.error(f"Unhandled API error: {e}", exc_info=True)
        return api_error("INTERNAL_ERROR", "An unexpected error occurred.", 500)

    return bp
