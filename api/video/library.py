"""Video library listing endpoint.

GET /api/video/library -> {"movies": [...], "shows": [...]}
Reads what the last scan mirrored from the media server into video.db.

``kind=anime`` lists the shows on the anime side and ``kind=shows`` the rest
(while no anime library is usable there is no anime side: anime is empty and
shows is every show). Anime is held to the anime rows: a profile asks the
kids code about 'anime' by name.
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.library")


def _capped_library(db, cap, server):
    """the library page for a kids profile: same filters and sort, over-cap
    and unrated titles left out, paged after the filter so counts and pages
    stay honest. walks the filtered set in big pages; only restricted
    profiles ever come through here."""
    from core.video.watch_scope import current_watcher

    from .kids import filter_library_items
    kind = request.args.get("kind", "movies")
    try:
        page = max(1, int(request.args.get("page", 1) or 1))
        limit = max(1, min(500, int(request.args.get("limit", 75) or 75)))
    except (TypeError, ValueError):
        page, limit = 1, 75
    kept, p = [], 1
    while True:
        chunk = db.query_library(
            kind, search=request.args.get("search") or None,
            letter=request.args.get("letter") or None,
            sort=request.args.get("sort", "title"),
            status=request.args.get("status", "all"),
            genre=request.args.get("genre") or None,
            resolution=request.args.get("resolution") or None,
            page=p, limit=500, server_source=server, include_size=False,
            watcher=current_watcher().rows,
            video_library=request.args.get("video_library") or None)
        kept.extend(filter_library_items(db, chunk.get("items") or [], cap, kind))
        if not (chunk.get("pagination") or {}).get("has_next"):
            break
        p += 1
    total = len(kept)
    total_pages = max(1, (total + limit - 1) // limit)
    return {"items": kept[(page - 1) * limit: page * limit],
            "total_size_bytes": sum(int(it.get("size_bytes") or 0) for it in kept),
            "pagination": {"page": page, "total_pages": total_pages, "total_count": total,
                           "has_prev": page > 1, "has_next": page < total_pages}}


def _profile() -> int:
    """The requesting user's profile for per-profile watchlist reads."""
    try:
        from core.profile_context import get_current_profile_id
        return int(get_current_profile_id() or 1)
    except Exception:
        return 1


def _display_titles(db, lib_kind, items) -> None:
    """each item's display_title, the name Settings picks to show (#2367).
    title stays the server's: a grab searches with it"""
    if not items:
        return
    kind = "show" if str(lib_kind).startswith("show") else "movie"
    from core.video import display_titles
    conn = db._get_connection()
    try:
        display_titles.annotate(conn, kind, items)
    except Exception:   # noqa: BLE001 - the page loads with the server's titles
        logger.debug("display titles failed", exc_info=True)
    finally:
        conn.close()


def register_routes(bp):
    @bp.route("/library", methods=["GET"])
    def video_library():
        from . import get_video_db
        from core.video.sources import resolve_video_server
        try:
            # Channels tab: followed YouTube channels (no media server involved —
            # ownership comes from the permanent download history).
            if request.args.get("kind") == "channels":
                return jsonify(get_video_db().query_channel_library(
                    search=request.args.get("search") or None,
                    letter=request.args.get("letter") or None,
                    sort=request.args.get("sort", "title"),
                    page=request.args.get("page", 1),
                    limit=request.args.get("limit", 75),
                    profile_id=_profile(),
                ))
            from core.video.watch_scope import current_watcher

            from .kids import kind_visible, rating_capped, video_cap
            cap = video_cap()
            lib_kind = request.args.get("kind", "movies")
            if not kind_visible(cap, lib_kind):
                # a kind this profile can't see at all (a tv-only profile on
                # the Movies tab): an honest empty page, no walk
                return jsonify({"items": [], "total_size_bytes": 0,
                                "pagination": {"page": 1, "total_pages": 1, "total_count": 0,
                                               "has_next": False, "has_prev": False}})
            if rating_capped(cap, lib_kind):
                capped = _capped_library(get_video_db(), cap, resolve_video_server())
                _display_titles(get_video_db(), lib_kind, capped.get("items"))
                return jsonify(capped)
            out = get_video_db().query_library(
                request.args.get("kind", "movies"),
                search=request.args.get("search") or None,
                letter=request.args.get("letter") or None,
                sort=request.args.get("sort", "title"),
                status=request.args.get("status", "all"),
                genre=request.args.get("genre") or None,
                resolution=request.args.get("resolution") or None,
                page=request.args.get("page", 1),
                limit=request.args.get("limit", 75),
                server_source=resolve_video_server(),
                watcher=current_watcher().rows,
                # the video library its files sit in (#2029)
                video_library=request.args.get("video_library") or None,
            )
            _display_titles(get_video_db(), lib_kind, out.get("items"))
            return jsonify(out)
        except Exception:
            logger.exception("Failed to query video library")
            return jsonify({"error": "Failed to load video library"}), 500

    @bp.route("/library/video-libraries", methods=["GET"])
    def video_library_names():
        """The video libraries (#2029) for the library, wanted and activity
        filters: [{id, name, kind}] of the ones switched on with a folder.
        Names only, so any profile with video access can read it (the full
        config is the admin-only /libraries/folders). ``anime_side``: an
        anime library is usable, so the library page has an Anime tab.
        ``anime`` marks the Anime and Anime 4K libraries (the Anime tabs'
        filters list those, TV's the rest). A profile that can't see anime
        has no anime side, so it gets no Anime tab.

        ``sides``: the library tabs this profile can use, so the page draws
        only those. movies and shows by the profile's access, anime as
        ``anime_side``, channels while a YouTube library folder is set and
        YouTube channels are part of the profile. admins pass every
        permission; a folder that isn't set still hides its tab."""
        from . import access, get_video_db
        from core.video.libraries import list_libraries
        from .kids import kind_visible, video_cap
        try:
            db = get_video_db()
            cap = video_cap()
            anime = bool(db.anime_side_on()) and kind_visible(cap, "anime")
            youtube = bool(str(db.get_setting("youtube_path") or "").strip())
            return jsonify({"libraries": [{"id": x["id"], "name": x["name"], "kind": x["kind"],
                                           "anime": x.get("builtin") in ("anime", "anime4k")}
                                          for x in list_libraries(db) if x["usable"]],
                            "anime_side": anime,
                            "sides": {"movies": kind_visible(cap, "movie"), "shows": kind_visible(cap, "show"),
                                      "anime": anime, "channels": youtube and access.can("video.youtube")}})
        except Exception:
            logger.exception("Failed to list video library names")
            return jsonify({"libraries": [], "anime_side": False})

    @bp.route("/library/resolutions", methods=["GET"])
    def video_library_resolutions():
        """File resolutions in use in the movie library — the library page's
        resolution filter dropdown (movies tab only)."""
        from . import get_video_db
        from core.video.sources import resolve_video_server
        try:
            return jsonify({"resolutions": get_video_db().library_resolutions(
                server_source=resolve_video_server())})
        except Exception:
            logger.exception("Failed to list library resolutions")
            return jsonify({"resolutions": []})

    @bp.route("/library/episode", methods=["GET"])
    def video_library_episode():
        """Is a specific episode in the library?
        ?tmdb_id=<show_tmdb_id>&season=<n>&episode=<n>
        Returns {in_library: bool}."""
        from . import get_video_db
        try:
            tmdb_id = request.args.get("tmdb_id", type=int)
            season = request.args.get("season", type=int)
            episode = request.args.get("episode", type=int)
            if not tmdb_id or season is None or episode is None:
                return jsonify({"error": "tmdb_id, season, and episode are required."}), 400
            in_lib = get_video_db().episode_in_library(tmdb_id, season, episode)
            return jsonify({"success": True, "in_library": in_lib})
        except Exception:
            logger.exception("Failed to check episode library status")
            return jsonify({"success": False, "error": "Failed to check episode."}), 500

    @bp.route("/library/genres", methods=["GET"])
    def video_library_genres():
        """Genre names in use for the given kind — the library filter dropdown.
        Read-only and ungated (unlike the collections field-suggestions endpoint)."""
        from . import get_video_db
        from core.video.sources import resolve_video_server
        try:
            return jsonify({"genres": get_video_db().library_genres(
                request.args.get("kind", "movies"), server_source=resolve_video_server())})
        except Exception:
            logger.exception("Failed to list library genres")
            return jsonify({"genres": []})
