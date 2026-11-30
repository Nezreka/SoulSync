"""
Video side of the public v1 API.

the music side had a v1 surface for a year; the video side had none, so an
app like Wavio could add a track to the music wishlist but had no way to
ask for a movie. these are thin: each one runs the app's own /api/video
handler in this request context (same query args, same body) and wraps the
answer in the v1 envelope. the handlers are looked up by their registered
endpoint name, so a change to the internal route is caught by the tests
here rather than by a client.
"""

from flask import current_app, request

from core.video.stats import ACTIVE_STATUSES, DOWNLOAD_STATUSES, FAILED_STATUSES, video_stats
from utils.logging_config import get_logger

from .auth import require_api_key
from .helpers import api_error, api_success

logger = get_logger("api.video_v1")

VIDEO_BLUEPRINT = "video_api"


def _call(view_name):
    """Run the internal video view under the current request, returning
    (payload dict, status)."""
    view = current_app.view_functions.get(f"{VIDEO_BLUEPRINT}.{view_name}")
    if view is None:
        return None, 503
    result = view(**request.view_args) if request.view_args else view()
    response, status = result if isinstance(result, tuple) else (result, 200)
    payload = response.get_json(silent=True)
    return (payload if isinstance(payload, dict) else {"data": payload}), status


def _relay(view_name, *, error_code="VIDEO_ERROR", conflict_message=None):
    """Envelope the internal answer. Internal handlers say success:false with
    an error string; those become the v1 error shape with the same status."""
    payload, status = _call(view_name)
    if payload is None:
        return api_error("NOT_AVAILABLE", "The video side is not enabled on this server.", 503)
    if status == 409:
        return api_error("CONFLICT", conflict_message or payload.get("error") or "Already running.", 409)
    if status >= 400 or payload.get("success") is False:
        return api_error(error_code, payload.get("error") or "Request failed.", status if status >= 400 else 500)
    payload.pop("success", None)
    return api_success(payload)


_STATUS_WORDS = ("active", "failed") + DOWNLOAD_STATUSES


def _download_statuses(raw):
    """?status= as a set of row statuses. None when absent, False when a word
    is not one we know (a typo should say so, not quietly return nothing)."""
    words = [w.strip().lower() for w in (raw or "").split(",") if w.strip()]
    if not words:
        return None
    out = set()
    for w in words:
        if w == "active":
            out.update(ACTIVE_STATUSES)
        elif w == "failed":
            out.update(FAILED_STATUSES)
        elif w in DOWNLOAD_STATUSES:
            out.add(w)
        else:
            return False
    return out


_CHECK_MAX = 300


def _check_items(raw):
    """[(kind, tmdb_id, season, episode)] from the body, junk dropped, capped"""
    out = []
    for it in raw if isinstance(raw, list) else []:
        if not isinstance(it, dict) or it.get("kind") not in ("movie", "show"):
            continue
        try:
            tid = int(it.get("tmdb_id"))
        except (TypeError, ValueError):
            continue
        if tid <= 0:
            continue
        season = episode = None
        if it["kind"] == "show" and it.get("season") is not None and it.get("episode") is not None:
            try:
                season, episode = int(it["season"]), int(it["episode"])
            except (TypeError, ValueError):
                season = episode = None
        out.append((it["kind"], tid, season, episode))
        if len(out) >= _CHECK_MAX:
            break
    return out


def _video_check(items):
    """one query per kind for ownership and the wishlist, one read of the
    show watchlist, one lookup per asked episode"""
    from api.video import get_video_db
    from api.video.title_status import _kids_ids
    from core.profile_context import get_current_profile_id
    from core.video.sources import resolve_video_server

    db = get_video_db()
    me = int(get_current_profile_id() or 1)
    server = resolve_video_server(db)
    want = {"movie": sorted({t for k, t, _s, _e in items if k == "movie"}),
            "show": sorted({t for k, t, _s, _e in items if k == "show"})}
    # a kids profile hears only about titles under its cap
    allowed = {k: {int(t) for t in v} for k, v in _kids_ids(db, want).items()}
    owned = {k: {int(t) for t in (db.library_ids_for_tmdb(k, sorted(allowed[k]), server) or {})}
             for k in ("movie", "show") if allowed.get(k)}
    wished_movies = set()
    if allowed.get("movie"):
        wished_movies = {int(t) for t in
                         (db.wishlist_state(movie_ids=sorted(allowed["movie"]), profile_id=me) or {})
                         .get("movies") or ()}
    show_keys, following = {}, set()
    if allowed.get("show"):
        show_keys = {int(k): v for k, v in
                     (db.wishlist_keys_for_shows(sorted(allowed["show"]), profile_id=me) or {}).items()}
        following = {int(t) for t in (db.watchlist_state(
            "show", sorted(allowed["show"]), server_source=server, profile_id=me) or {})}
    out = []
    for kind, tid, season, episode in items:
        row = {"kind": kind, "tmdb_id": tid}
        if tid not in allowed.get(kind, ()):
            row.update(in_library=None, on_wishlist=None, following=None)
            out.append(row)
            continue
        row["in_library"] = tid in owned.get(kind, ())
        if kind == "movie":
            row["on_wishlist"] = tid in wished_movies
            row["following"] = None
        else:
            keys = show_keys.get(tid) or set()
            row["on_wishlist"] = bool(keys)
            row["following"] = tid in following
            if season is not None:
                row["episode_in_library"] = bool(db.episode_in_library(tid, season, episode))
                row["episode_on_wishlist"] = f"{season}_{episode}" in keys
        out.append(row)
    return out


def register_routes(bp):

    # ---- stats ----

    @bp.route("/video/stats", methods=["GET"])
    @require_api_key
    def video_stats_view():
        """Library, database, download and wishlist counts in one call (#1723)."""
        if f"{VIDEO_BLUEPRINT}.video_downloads_active" not in current_app.view_functions:
            return api_error("NOT_AVAILABLE", "The video side is not enabled on this server.", 503)
        try:
            from api.video import get_video_db
            from core.profile_context import get_current_profile_id
            from core.video.sources import resolve_video_server
            db = get_video_db()
            return api_success(video_stats(db, server_source=resolve_video_server(db),
                                           profile_id=int(get_current_profile_id() or 1)))
        except Exception:
            logger.exception("video stats failed")
            return api_error("VIDEO_ERROR", "Failed to load video stats.", 500)

    # ---- library ----

    @bp.route("/video/library", methods=["GET"])
    @require_api_key
    def video_library():
        """What is in the video library. ?kind=movies|shows|anime&search=&letter=&sort=&status=&genre=&page=&limit=
        While the anime folder is set, anime is the shows on the Anime tab and shows leaves them out."""
        return _relay("video_library")

    @bp.route("/video/library/genres", methods=["GET"])
    @require_api_key
    def video_library_genres():
        return _relay("video_library_genres")

    @bp.route("/video/library/episode", methods=["GET"])
    @require_api_key
    def video_library_episode():
        """Is a specific episode in the library?
        ?tmdb_id=<show_tmdb_id>&season=<n>&episode=<n> → {in_library: bool}"""
        return _relay("video_library_episode")

    @bp.route("/video/<kind>/<int:item_id>/library", methods=["GET"])
    @require_api_key
    def video_title_library(kind, item_id):
        """What you own of one movie or show: every file, its quality and
        where it lives, the match, and (for a show) every season with its
        counts. ?season=<n> adds the disk checks for that season's files."""
        return _relay("video_title_library")

    @bp.route("/video/<kind>/<int:item_id>/identify", methods=["POST"])
    @require_api_key
    def video_identify(kind, item_id):
        """Fix match. Body: {tmdb_id}. Re-points the title and locks it, so a
        scan can't switch it back."""
        return _relay("video_identify", error_code="MATCH_ERROR")

    @bp.route("/video/check", methods=["POST"])
    @require_api_key
    def video_check():
        """Batch status for page badges, by tmdb id. Body: {"items": [{kind:
        movie|show, tmdb_id, season?, episode?}]} (at most 300). Answers
        {"items": [{kind, tmdb_id, in_library, on_wishlist, following,
        episode_in_library?, episode_on_wishlist?}]} in the order asked.
        following is the effective show watchlist (follows plus airing
        library shows, less mutes), null for a movie. No provider calls."""
        if f"{VIDEO_BLUEPRINT}.video_title_status_batch" not in current_app.view_functions:
            return api_error("NOT_AVAILABLE", "The video side is not enabled on this server.", 503)
        body = request.get_json(silent=True) or {}
        items = _check_items(body.get("items"))
        if not items:
            return api_error("BAD_REQUEST", "Provide 'items': [{kind, tmdb_id}].", 400)
        try:
            return api_success({"items": _video_check(items)})
        except Exception:
            logger.exception("video check failed")
            return api_error("VIDEO_ERROR", "Video check failed.", 500)

    # ---- search ----

    @bp.route("/video/search", methods=["GET"])
    @require_api_key
    def video_search():
        """TMDB multi-search. ?q=<text>"""
        if not (request.args.get("q") or "").strip():
            return api_error("BAD_REQUEST", "q is required.", 400)
        return _relay("video_search")

    @bp.route("/video/trending", methods=["GET"])
    @require_api_key
    def video_trending():
        return _relay("video_trending")

    # ---- wishlist ----

    @bp.route("/video/wishlist", methods=["GET"])
    @require_api_key
    def video_wishlist_list():
        """?kind=movie|show|anime&search=&sort=&page=&limit= for a page of items; no kind for counts only.
        While the anime folder is set, anime is the anime shows and show the rest."""
        return _relay("video_wishlist_list")

    @bp.route("/video/wishlist/counts", methods=["GET"])
    @require_api_key
    def video_wishlist_counts():
        return _relay("video_wishlist_counts")

    @bp.route("/video/wishlist", methods=["POST"])
    @require_api_key
    def video_wishlist_add():
        """Body: {"movie": {tmdb_id, title, year?, poster_url?}} or
        {"show": {tmdb_id, title, poster_url?}, "episodes": [{season_number, episode_number, title?, air_date?}]}
        ("anime" in place of "show" for a show on the anime side; refused when it isn't)"""
        return _relay("video_wishlist_add", error_code="WISHLIST_ERROR")

    @bp.route("/video/wishlist", methods=["DELETE"])
    @require_api_key
    def video_wishlist_remove():
        """Body: {scope: movie|show|anime|season|episode, tmdb_id, season_number?, episode_number?}"""
        return _relay("video_wishlist_remove", error_code="WISHLIST_ERROR")

    # ---- watchlist (followed shows / people / studios) ----

    @bp.route("/video/watchlist", methods=["GET"])
    @require_api_key
    def video_watchlist_list():
        """?kind=show|anime|person|studio&search=&sort=&page=&limit= for a page; no kind for
        every list. While the anime folder is set, anime is the anime shows and show the rest."""
        return _relay("video_watchlist_list")

    @bp.route("/video/watchlist", methods=["POST"])
    @require_api_key
    def video_watchlist_add():
        """Body: {kind: show|anime|person|studio, tmdb_id, title, poster_url?}
        (anime: a show on the anime side, refused when it isn't; stored as a show)"""
        return _relay("video_watchlist_add", error_code="WATCHLIST_ERROR")

    @bp.route("/video/watchlist", methods=["DELETE"])
    @require_api_key
    def video_watchlist_remove():
        """Body: {kind: show|anime|person|studio, tmdb_id}"""
        return _relay("video_watchlist_remove", error_code="WATCHLIST_ERROR")

    # ---- youtube channels (followed channels live on the video watchlist) ----

    @bp.route("/video/youtube/resolve", methods=["GET"])
    @require_api_key
    def video_youtube_channel_resolve():
        """Preview a channel URL without committing. ?url=&limit="""
        return _relay("video_youtube_resolve", error_code="YOUTUBE_ERROR")

    @bp.route("/video/youtube/follow", methods=["POST"])
    @require_api_key
    def video_youtube_channel_follow():
        """Follow a channel + wish its recent uploads. Body: {url}"""
        return _relay("video_youtube_follow", error_code="YOUTUBE_ERROR")

    @bp.route("/video/youtube/unfollow", methods=["POST"])
    @require_api_key
    def video_youtube_channel_unfollow():
        """Un-follow a channel. Body: {youtube_id}"""
        return _relay("video_youtube_unfollow", error_code="YOUTUBE_ERROR")

    # ---- scan ----

    @bp.route("/video/scan", methods=["POST"])
    @require_api_key
    def video_scan_request():
        """Ask for a library scan. Body: {mode?: incremental|deep|full}"""
        return _relay("video_scan_request", error_code="SCAN_ERROR",
                      conflict_message="A video scan is already running.")

    @bp.route("/video/scan/status", methods=["GET"])
    @require_api_key
    def video_scan_status():
        return _relay("video_scan_status")

    # ---- downloads ----

    @bp.route("/video/downloads", methods=["GET"])
    @require_api_key
    def video_downloads_active():
        """The download list, active rows first then newest. ?status= takes one
        status or a comma list; active and failed are shorthand for their group."""
        wanted = _download_statuses(request.args.get("status"))
        if wanted is False:
            return api_error("BAD_REQUEST", "status must be one or more of: "
                             + ", ".join(_STATUS_WORDS) + ".", 400)
        if not wanted:
            return _relay("video_downloads_active")
        payload, status = _call("video_downloads_active")
        if payload is None:
            return api_error("NOT_AVAILABLE", "The video side is not enabled on this server.", 503)
        if status >= 400:
            return api_error("VIDEO_ERROR", payload.get("error") or "Request failed.", status)
        rows = [r for r in payload.get("downloads") or [] if r.get("status") in wanted]
        return api_success({"downloads": rows, "count": len(rows)})

    @bp.route("/video/downloads/status", methods=["GET"])
    @require_api_key
    def video_downloads_status():
        return _relay("video_downloads_status")

    @bp.route("/video/downloads/history", methods=["GET"])
    @require_api_key
    def video_downloads_history():
        return _relay("video_downloads_history")

    # ---- calendar ----

    @bp.route("/video/calendar", methods=["GET"])
    @require_api_key
    def video_calendar():
        """Upcoming and recent episodes / releases. ?start=&end= as ISO dates."""
        return _relay("video_calendar")

    # ---- requests (a viewer asks, an admin approves) ----

    @bp.route("/video/requests", methods=["GET"])
    @require_api_key
    def video_request_list():
        return _relay("video_request_list")

    @bp.route("/video/requests", methods=["POST"])
    @require_api_key
    def video_request_create():
        """Body: {kind: movie|show, tmdb_id, title, year?, poster_url?, note?, monitor?}"""
        return _relay("video_request_create", error_code="REQUEST_ERROR")

    @bp.route("/video/requests/<int:request_id>/approve", methods=["POST"])
    @require_api_key
    def video_request_approve(request_id):
        return _relay("video_request_approve", error_code="REQUEST_ERROR")

    @bp.route("/video/requests/<int:request_id>/deny", methods=["POST"])
    @require_api_key
    def video_request_deny(request_id):
        return _relay("video_request_deny", error_code="REQUEST_ERROR")
