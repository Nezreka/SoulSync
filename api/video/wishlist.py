"""Video wishlist API — the curated 'get this' list (movies + episodes).

Atomic units are movies and episodes; adding a whole show or a season just hands
us the explicit episodes to expand into rows. Manages membership + the tabbed
Movies/TV page, the live-state annotations (downloading / upgrade watch), and
manual acquisition ('Search now' / 'Search all missing' via
``core/video/wishlist_search``); the hourly drain does the rest.
Reads/writes only video_library.db via the shared VideoDatabase.
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.wishlist")

# a tab of the list. 'anime' is the shows on the anime side while an anime
# library is usable (and 'show' the rest); its cards are still shows
_KINDS = ("movie", "show", "anime")
_SCOPES = ("movie", "show", "season", "episode")
# a remove may name a whole anime show 'anime' (anime_kind)
_REMOVE_SCOPES = _SCOPES + ("anime",)


def _server():
    """Active video server_source (stored on rows, informational). None on error."""
    try:
        from core.video.sources import resolve_video_server
        return resolve_video_server()
    except Exception:
        return None


def _profile() -> int:
    """The requesting profile: the video watchlist/wishlist are per-profile
    (like the music side) — a non-admin must never see the admin's lists."""
    try:
        from core.profile_context import get_current_profile_id
        return int(get_current_profile_id() or 1)
    except Exception:
        return 1


def _counts(db, *, everyone: bool = False):
    """this profile's wishlist counts (``everyone``: the whole server's, as
    #2517's view counts them). one that can't see anime gets no anime counts
    (no Anime tab, no anime badge) and a total without them; one that can't
    see movies or shows gets none of those either."""
    from .kids import counts_on_sides, counts_seen, video_cap
    cap = video_cap()
    counts = counts_seen(db.wishlist_counts(profile_id=None if everyone else _profile()), cap, "anime_episode")
    return counts_on_sides(counts, cap, {"movie": "movie", "show": "show", "episode": "show"},
                           in_total=("movie", "episode"))


def _annotate_live_state(db, kind, items):
    """Stamp reality onto the page's rows: ``downloading`` (an active download
    row exists for the item) and ``upgrade_from`` (owned below the profile
    cutoff — the invisible 'upgrade watch' finally rendered). Best-effort:
    the wishlist must still load if the quality/downloads side hiccups."""
    try:
        from core.automation.handlers.video_process_wishlist import active_download_keys
        from core.video.quality_eval import resolution_rank
        keys = active_download_keys(db.get_active_video_downloads())
        owned = db.wishlist_owned_media_resolutions()
        from core.video.quality_profile import profile_by_id
        _cutoff_memo: dict = {}

        def cutoff_for_title(item_kind, tmdb):
            """Per-title cutoff rank (P2): the title's own profile when
            assigned, else Default. Memoized per profile id per page."""
            try:
                pid = db.quality_profile_id_for(item_kind, tmdb_id=tmdb) or 0
                if pid not in _cutoff_memo:
                    _cutoff_memo[pid] = resolution_rank(
                        (profile_by_id(db, pid) or {}).get("cutoff_resolution"))
                return _cutoff_memo[pid]
            except Exception:   # noqa: BLE001
                return 0

        def best_res(csv):
            rs = [x.strip() for x in str(csv or "").split(",") if x.strip()]
            if not rs:
                return 0, None
            top = max(rs, key=resolution_rank)
            return resolution_rank(top), top

        if kind == "movie":
            for it in items:
                if ("movie", str(it.get("tmdb_id"))) in keys:
                    it["downloading"] = True
                rank, label = best_res(owned.get("movie:%s" % it.get("tmdb_id")))
                # below cutoff (or no cutoff = always chasing) → live upgrade watch
                if rank:
                    cutoff = cutoff_for_title("movie", it.get("tmdb_id"))
                    if not cutoff or rank < cutoff:
                        it["upgrade_from"] = label
        else:
            for show in items:
                dl = up = 0
                cutoff = cutoff_for_title("show", show.get("tmdb_id"))
                for season in show.get("seasons") or []:
                    sn = season.get("season_number")
                    for ep in season.get("episodes") or []:
                        en = ep.get("episode_number")
                        if ("episode", str(show.get("tmdb_id")), int(sn or 0), int(en or 0)) in keys:
                            ep["downloading"] = True
                            dl += 1
                        rank, label = best_res(owned.get("ep:%s:%s:%s" % (show.get("tmdb_id"), sn, en)))
                        if rank and (not cutoff or rank < cutoff):
                            ep["upgrade_from"] = label
                            up += 1
                show["downloading_count"] = dl
                show["upgrade_count"] = up
    except Exception:   # noqa: BLE001
        logger.exception("wishlist live-state annotation failed")


def _wanted_again(db, kind: str, tmdb_id) -> None:
    """someone wished a title on the not-interested list (deleting a title
    puts it there): they want it now, so it comes off and shows in Discover
    again (#2645)"""
    try:
        db.remove_ignored(kind, int(tmdb_id))
    except Exception:  # noqa: BLE001 - the wish is what matters
        logger.debug("clearing not-interested for %s %s failed", kind, tmdb_id, exc_info=True)


def _destinations_kind(value) -> str:
    """the Destinations dialog's tab: movie, show (tv) or anime"""
    return "anime" if value == "anime" else "show" if value in ("show", "tv") else "movie"


def _everyone() -> bool:
    """?everyone=1 from someone who may see every profile's requests (#2517):
    the wishlist of the whole server, each title once. anyone else asking for
    it gets their own."""
    if request.args.get("everyone") not in ("1", "true", "yes"):
        return False
    try:
        from . import access
        return bool(access.may_see_all_requests())
    except Exception:  # noqa: BLE001 - unsure: their own
        return False


def _acting_profile(data) -> int:
    """whose wish a search acts on. ``for_profile`` (#2560) is someone
    else's, from everyone's view: only for whoever may see every profile's
    requests. anyone else gets their own, whatever they sent"""
    raw = (data or {}).get("for_profile")
    if raw in (None, ""):
        return _profile()
    try:
        wanted = int(raw)
    except (TypeError, ValueError):
        raise ValueError("for_profile must be a number") from None
    if wanted == _profile():
        return wanted
    try:
        from . import access
        allowed = bool(access.may_see_all_requests())
    except Exception:  # noqa: BLE001 - unsure: their own
        allowed = False
    if not allowed:
        raise PermissionError("only an admin searches someone else's wish")
    return wanted


def _annotate_requests(db, kind, items, everyone: bool) -> None:
    """#2517: each card says who asked for it and through what, from the
    approved requests that haven't arrived yet, and in everyone's view whose
    wishlists it is on (``wanted_by`` ids -> names). best-effort."""
    try:
        from . import access
        from .requests import _profiles_by_id
        names = _profiles_by_id() if (everyone or items) else {}
        reqs = db.open_requests_for("movie" if kind == "movie" else "show",
                                    [it.get("tmdb_id") for it in items])
        # who asked is for the people who may see everyone's requests; a
        # member (a kids profile included) sees their own asks only
        see_all = access.may_see_all_requests()
        me = _profile()
        for it in items:
            rows = [r for r in reqs.get(it.get("tmdb_id")) or []
                    if see_all or int(r.get("profile_id") or 0) == me]
            if rows:
                it["requests"] = [{
                    "id": r["id"],
                    "requester": r.get("requester_name") or (names.get(int(r.get("profile_id") or 0)) or {}).get("name"),
                    "source": r.get("source") or "soulsync",
                    "season_number": r.get("season_number"),
                    "episode_number": r.get("episode_number"),
                    "held": r.get("acquisition") == "manual",
                } for r in rows]
            if everyone:
                it["wanted_by_names"] = [(names.get(int(pid)) or {}).get("name") or f"Profile {pid}"
                                         for pid in it.get("wanted_by") or []]
    except Exception:   # noqa: BLE001 - the list shows without it
        logger.exception("wishlist request annotation failed")


def _note_removed(db, scope, tmdb_id, season_number, episode_number) -> None:
    """best-effort: the asker's approved requests this removal covers stop
    being re-filed (#2517)."""
    try:
        from flask import g
        db.note_wish_removed(_profile(), scope, tmdb_id, season_number, episode_number,
                             actor_name=getattr(g, "profile_name", None))
    except Exception:   # noqa: BLE001 - the removal already happened
        logger.exception("wishlist removal note failed")


def _annotate_trouble(kind, items):
    """Stamp each movie / episode row with ``trouble``: which kind of stuck its
    last search was (see core.video.wishlist_evidence.row_trouble), so the page
    can group by cause without re-implementing the refusal classifier in JS.
    Best-effort like the live state: a bad receipt must not break the page."""
    try:
        from core.video.wishlist_evidence import row_trouble
        if kind == "movie":
            rows = items
        else:
            rows = [ep for show in items for season in show.get("seasons") or []
                    for ep in season.get("episodes") or []]
        for row in rows:
            row["trouble"] = row_trouble(row.get("search_snapshot"))
    except Exception:   # noqa: BLE001
        logger.exception("wishlist trouble annotation failed")


def _quality_for_add(db, body, anime: bool = False):
    """{"quality": id or None} for a wishlist add by this profile, or the
    response to send instead: a refusal for a quality it may not pick, or
    the request the add became when the quality needs an OK first. a show
    on the anime side is held to the anime rows (``anime``: the add named it
    anime and was checked, else access.place_show)."""
    from flask import jsonify

    from . import access
    kind = "movie" if isinstance(body.get("movie"), dict) else "show"
    if access.is_admin():
        wanted = body.get("quality_profile_id")
        return {"quality": int(wanted) if str(wanted or "").isdigit() and int(wanted) > 0 else None}
    rk = kind
    if kind == "show":
        rk = "anime" if anime and access.anime_live() else access.place_show(db, (body.get("show") or {}).get("tmdb_id"))
    d = access.resolve(db, rk, body.get("quality_profile_id"))
    if d.refused:
        return access.quality_refusal(d)
    if not d.needs_approval:
        return {"quality": d.profile_id}
    from .requests import file_request
    item = body.get(kind) or {}
    episodes = [e for e in (body.get("episodes") or []) if isinstance(e, dict)]
    if kind == "movie":
        ask = {"kind": "movie", "tmdb_id": item.get("tmdb_id"), "title": item.get("title"),
               "year": item.get("year"), "poster_url": item.get("poster_url")}
    elif len(episodes) == 1:
        ask = {"kind": "episode", "tmdb_id": item.get("tmdb_id"), "title": item.get("title"),
               "season": episodes[0].get("season_number"), "episode": episodes[0].get("episode_number")}
    else:
        return jsonify({"success": False, "error": "needs_approval", "needs_approval": True,
                        "message": "That quality needs an OK first. Ask for the show from its "
                                   "Request button and you'll hear when it's decided."}), 403
    ask["quality_profile_id"] = d.profile_id
    return file_request(ask)


def register_routes(bp):
    @bp.route("/wishlist", methods=["GET"])
    def video_wishlist_list():
        """Paged slice for a tab (kind='movie'|'show'|'anime'), or counts-only
        with no kind. Shows are grouped show→season→episode with wanted/done
        roll-ups. While an anime library is usable 'anime' lists the anime
        shows and 'show' the rest."""
        from . import get_video_db
        try:
            db = get_video_db()
            everyone = _everyone()
            whose = None if everyone else _profile()
            counts = _counts(db, everyone=everyone)
            kind = request.args.get("kind")
            if kind in _KINDS:
                res = db.query_wishlist(
                    kind, search=request.args.get("search", ""), sort=request.args.get("sort", "added"),
                    page=request.args.get("page", 1), limit=request.args.get("limit", 60),
                    profile_id=whose,
                    # where it files (#2029): a copy's library, else its own's
                    video_library=request.args.get("video_library") or None)
                _annotate_live_state(db, kind, res.get("items") or [])
                _annotate_trouble(kind, res.get("items") or [])
                _annotate_requests(db, kind, res.get("items") or [], everyone)
                res["everyone"] = everyone
                # who may switch to everyone's (admins, moderators, see-all)
                from . import access
                res["can_see_everyone"] = bool(access.may_see_all_requests())
                from .kids import filter_tmdb_items, video_cap
                cap = video_cap()
                if cap is not None:
                    tagged = [dict(it, kind=it.get("kind") if it.get("kind") in ("movie", "show")
                                   else ("movie" if kind == "movie" else "show"))
                              for it in res.get("items") or []]
                    # anime is asked about by name, held to the anime rows; its
                    # cards stay shows
                    kept = filter_tmdb_items(db, [dict(it, cap_kind="anime" if kind == "anime" else it["kind"])
                                                  for it in tagged], cap, kind_key="cap_kind")
                    res = {**res, "items": [{k: v for k, v in it.items() if k != "cap_kind"} for it in kept]}
                return jsonify({"success": True, "kind": kind, "counts": counts, **res})
            return jsonify({"success": True, "counts": counts})
        except Exception:
            logger.exception("Failed to list video wishlist")
            return jsonify({"success": False, "error": "Failed to load wishlist"}), 500

    @bp.route("/wishlist/destinations", methods=["GET"])
    def video_wishlist_destinations():
        """?kind=movie|show|anime: each wanted title with the library it files
        into and why, and each library's folder, categories and profile
        (#2657). while an anime library is usable 'anime' is the Anime tab's
        shows and libraries and 'show' the TV tab's"""
        from . import get_video_db
        from core.video.wishlist_destinations import destinations
        kind = _destinations_kind(request.args.get("kind"))
        try:
            whose = None if _everyone() else _profile()
            return jsonify({"success": True, **destinations(get_video_db(), kind, profile_id=whose)})
        except Exception:
            logger.exception("Failed to read wishlist destinations")
            return jsonify({"success": False, "error": "Couldn't work out the libraries"}), 500

    @bp.route("/wishlist/destinations", methods=["POST"])
    def video_wishlist_reassign():
        """body {kind, tmdb_ids, library_id (0 = automatic), adopt_profile}:
        file many wanted titles into a library at once (#2657). an admin's:
        a title's library is the household's"""
        from . import access, get_video_db
        from core.video.wishlist_destinations import reassign
        if not access.is_admin():
            return jsonify({"success": False, "error": "Only an admin picks a title's library."}), 403
        body = request.get_json(silent=True) or {}
        kind = _destinations_kind(body.get("kind"))
        ids = body.get("tmdb_ids")
        if not isinstance(ids, list) or not ids or len(ids) > 1000 \
                or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            return jsonify({"success": False, "error": "tmdb_ids must be a list of 1 to 1000 ids"}), 400
        try:
            lib = int(body.get("library_id") or 0)
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "library_id must be a number"}), 400
        try:
            out = reassign(get_video_db(), kind, ids, lib or None,
                           adopt_profile=bool(body.get("adopt_profile")))
        except LookupError as e:
            return jsonify({"success": False, "error": str(e)}), 404
        except Exception:
            logger.exception("Failed to reassign wishlist libraries")
            return jsonify({"success": False, "error": "Couldn't change the libraries"}), 500
        return jsonify({"success": True, **out})

    @bp.route("/wishlist/export", methods=["GET"])
    def video_wishlist_export():
        """The video wishlist as json or csv: everything, movies only
        (kind=movie), TV only (kind=show) or anime only (kind=anime), one row
        per wanted movie, episode or YouTube video. While an anime library is
        usable TV leaves anime out, as its tab does. The kids cap applies like
        it does to the list."""
        from flask import Response
        from . import get_video_db
        from core.exports.artist_export import export_mime_and_ext
        from core.exports.wishlist_export import (VIDEO_FIELDS, VIDEO_SCOPE_ANIME, VIDEO_SCOPES,
                                                  render, video_rows)
        try:
            fmt = "csv" if request.args.get("format") == "csv" else "json"
            scope = request.args.get("kind") if request.args.get("kind") in VIDEO_SCOPES else "all"
            db = get_video_db()
            items = db.wishlist_export_items(profile_id=_profile(), kinds=VIDEO_SCOPES[scope],
                                             anime=VIDEO_SCOPE_ANIME.get(scope))
            from .kids import filter_tmdb_items, video_cap
            cap = video_cap()
            if cap is not None:
                items = filter_tmdb_items(db, items, cap)
            rows = video_rows(items)
            mime, ext = export_mime_and_ext(fmt)
            return Response(render(rows, VIDEO_FIELDS, fmt), mimetype=mime,
                            headers={"X-Export-Count": str(len(rows)), "X-Export-Ext": ext})
        except Exception:
            logger.exception("Video wishlist export failed")
            return jsonify({"success": False, "error": "Export failed"}), 500

    @bp.route("/wishlist/counts", methods=["GET"])
    def video_wishlist_counts():
        from . import get_video_db
        try:
            db = get_video_db()
            # {movie, show, episode, total(movie+ep)}, + anime / anime_episode
            # while an anime library is usable (show / episode then leave it
            # out) and this profile can see anime; everyone's for #2517's view
            counts = _counts(db, everyone=_everyone())
            yt = db.youtube_wishlist_counts(profile_id=_profile())  # {channel, video}  (its own table-shape)
            counts["video"] = yt.get("video", 0)
            counts["channel"] = yt.get("channel", 0)
            # The header/sidebar badge is the WHOLE wishlist — movies + episodes + YouTube
            # videos — so fold the YouTube count into the total (it was movies+episodes only,
            # which is why a YouTube-only wishlist showed no badge).
            counts["total"] = counts.get("total", 0) + counts["video"]
            return jsonify({"success": True, **counts})
        except Exception:
            logger.exception("Failed to count video wishlist")
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/wishlist/search", methods=["POST"])
    def video_wishlist_search_now():
        """User-initiated 'Search now' for ONE wished item (or a season/show of
        episodes) — bypasses the release-window gate (the click is the override,
        like Sonarr's manual search) but keeps upgrade-until-cutoff semantics.
        Non-blocking: the search runs in the background; the downloads page /
        badge shows what it grabs. Body: {scope, tmdb_id, season_number?,
        episode_number?}."""
        try:
            data = request.get_json(silent=True) or {}
            scope = str(data.get("scope") or "").lower()
            tmdb_id = data.get("tmdb_id")
            if scope not in _SCOPES or not tmdb_id:
                return jsonify({"success": False, "error": "scope + tmdb_id required"}), 400
            from core.video.wishlist_search import manual_search
            # one library's row of a movie (#2029, 0 = the title's own)
            extra = {}
            if scope == "movie" and data.get("video_library_id") is not None:
                try:
                    extra["video_library_id"] = int(data.get("video_library_id") or 0)
                except (TypeError, ValueError):
                    return jsonify({"success": False, "error": "video_library_id must be a number"}), 400
            try:
                acting = _acting_profile(data)
            except ValueError as err:
                return jsonify({"success": False, "error": str(err)}), 400
            except PermissionError as err:
                return jsonify({"success": False, "error": str(err)}), 403
            res = manual_search(scope, tmdb_id,
                                season_number=data.get("season_number"),
                                episode_number=data.get("episode_number"),
                                profile_id=acting, **extra)
            return jsonify({"success": True, **res})
        except Exception:
            logger.exception("wishlist manual search failed")
            return jsonify({"success": False, "error": "Search failed to start"}), 500

    @bp.route("/wishlist/diagnostics", methods=["GET"])
    def video_wishlist_diagnostics():
        """Everything known about ONE stuck row, in one call.

        The row's tooltip could say how often it had been searched and the
        headline refusal. It could not say where the file would land, which
        external ids the search was keyed on, whether something was already
        downloading, or WHY any individual release lost - which is what turns
        "why is this stuck" from a guess into an answer.
        """
        from . import get_video_db
        kind = str(request.args.get("kind") or "").lower()
        if kind not in ("movie", "episode"):
            return jsonify({"success": False, "error": "kind must be movie|episode"}), 400
        try:
            tmdb_id = int(request.args.get("tmdb_id"))
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "tmdb_id required"}), 400

        def _opt(name):
            v = request.args.get(name)
            try:
                return int(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None

        data = get_video_db().wishlist_row_diagnostics(
            kind, tmdb_id, season_number=_opt("season_number"),
            episode_number=_opt("episode_number"), profile_id=_profile())
        if not data.get("row"):
            return jsonify({"success": False, "error": "No such wishlist row."}), 404
        return jsonify({"success": True, **data})

    @bp.route("/wishlist/retry", methods=["POST"])
    def video_wishlist_retry_all_sources():
        """User-forced retry for a stale row: clear backoff/evidence and search every source."""
        try:
            data = request.get_json(silent=True) or {}
            scope = str(data.get("scope") or "").lower()
            tmdb_id = data.get("tmdb_id")
            if scope not in _SCOPES or not tmdb_id:
                return jsonify({"success": False, "error": "scope + tmdb_id required"}), 400
            from . import get_video_db
            from core.automation.handlers.video_process_wishlist import reset_source_cooldowns
            from core.video.wishlist_search import manual_search
            kind = "movie" if scope == "movie" else "episode"
            # one library's row of a movie (#2029, 0 = the title's own)
            row, search = {}, {}
            if scope == "movie" and data.get("video_library_id") is not None:
                try:
                    vlib = int(data.get("video_library_id") or 0)
                except (TypeError, ValueError):
                    return jsonify({"success": False, "error": "video_library_id must be a number"}), 400
                row, search = {"video_library_id": vlib or None}, {"video_library_id": vlib}
            try:
                acting = _acting_profile(data)
            except ValueError as err:
                return jsonify({"success": False, "error": str(err)}), 400
            except PermissionError as err:
                return jsonify({"success": False, "error": str(err)}), 403
            reset = get_video_db().reset_wishlist_search_state(
                kind, tmdb_id,
                season_number=data.get("season_number"),
                episode_number=data.get("episode_number"),
                profile_id=acting, **row)
            reset_source_cooldowns()
            res = manual_search(scope, tmdb_id,
                                season_number=data.get("season_number"),
                                episode_number=data.get("episode_number"),
                                all_sources=True, profile_id=acting, **search)
            return jsonify({"success": True, "reset": reset, **res})
        except Exception:
            logger.exception("wishlist retry-all-sources failed")
            return jsonify({"success": False, "error": "Retry failed to start"}), 500

    @bp.route("/wishlist/search-all", methods=["POST"])
    def video_wishlist_search_all():
        """Search every eligible wished item NOW instead of waiting for the
        hourly drain tick. Gates stay intact (no hunting unreleased films);
        overlap with a running drain is refused per kind ('busy')."""
        try:
            from core.video.wishlist_search import search_all
            return jsonify({"success": True, "kinds": search_all()})
        except Exception:
            logger.exception("wishlist search-all failed")
            return jsonify({"success": False, "error": "Search failed to start"}), 500

    @bp.route("/wishlist/search-stop", methods=["POST"])
    def video_wishlist_search_stop():
        """Cancel all's other half: stop running wishlist searches so they don't
        keep grabbing after the download rows are cancelled."""
        from core.video.wishlist_search import stop_all
        stop_all()
        return jsonify({"success": True})

    @bp.route("/wishlist/add", methods=["POST"])
    def video_wishlist_add():
        """Add a movie or a set of a show's episodes. Body is one of:
            {"movie": {tmdb_id, title, year?, poster_url?, library_id?}}
            {"show": {tmdb_id, title, poster_url?, library_id?},
             "episodes": [{season_number, episode_number, title?, air_date?}, …],
             "watch": false}   (just these: owning them doesn't put a running
                                show on the watchlist, #3082)
            {"anime": {...as show}, "episodes": [...]}: a show on the anime
            side (refused when it isn't); stored as a show, like any other"""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        srv = _server()
        db = get_video_db()
        anime = body.get("anime")
        named_anime = isinstance(anime, dict) and not isinstance(body.get("show"), dict)
        if named_anime:
            from .anime_kind import refuse_unless_anime
            refused = refuse_unless_anime(db, [anime.get("tmdb_id")], ask_tmdb=True)
            if refused is not None:
                return refused
            body = {**{k: v for k, v in body.items() if k != "anime"}, "show": anime}
        # a kids profile wishes only for what its rating cap allows
        from .kids import restricted_response, tmdb_title_allowed, video_cap
        cap = video_cap()
        if cap is not None:
            for kind, key in (("movie", "movie"), ("show", "show")):
                item = body.get(key)
                if isinstance(item, dict) and item.get("tmdb_id") is not None:
                    try:
                        allowed = tmdb_title_allowed(db, kind, int(item["tmdb_id"]), cap)
                    except (TypeError, ValueError):
                        allowed = False
                    if not allowed:
                        return restricted_response(kind)
        # the quality (#2168): what this profile may pick for the kind, its
        # default when it picks none. a quality that needs an OK first turns
        # the add into a request (same row, same Requests page)
        held = _quality_for_add(db, body, anime=named_anime)
        if not isinstance(held, dict):
            return held
        try:
            movie = body.get("movie")
            if movie and movie.get("tmdb_id") and (movie.get("title") or "").strip():
                ok = db.add_movie_to_wishlist(
                    int(movie["tmdb_id"]), movie["title"].strip(), year=movie.get("year"),
                    poster_url=movie.get("poster_url") or None,
                    library_id=movie.get("library_id") or None, server_source=srv,
                    profile_id=_profile())
                if ok:
                    _wanted_again(db, "movie", movie["tmdb_id"])
                if ok and held.get("quality") is not None:
                    db.set_wishlist_quality_for_tmdb(int(movie["tmdb_id"]), held["quality"],
                                                     profile_id=_profile())
                return jsonify({"success": ok, "added": 1 if ok else 0, "counts": _counts(db)})

            show = body.get("show")
            episodes = body.get("episodes") or []
            if show and show.get("tmdb_id") and (show.get("title") or "").strip() and episodes:
                n = db.add_episodes_to_wishlist(
                    int(show["tmdb_id"]), show["title"].strip(), episodes,
                    poster_url=show.get("poster_url") or None,
                    library_id=show.get("library_id") or None, server_source=srv,
                    profile_id=_profile())
                if n > 0:
                    _wanted_again(db, "show", show["tmdb_id"])
                    if body.get("watch") is False:
                        db.only_picked_episodes(int(show["tmdb_id"]), [_profile()])
                    # a show not in any library yet: store its type (TMDB's
                    # suggestion) so its episodes are filed in the right folder
                    from core.video.anime_hint import note_show_wanted
                    note_show_wanted(get_video_db, show["tmdb_id"])
                    if held.get("quality") is not None:
                        for ep in episodes:
                            if not isinstance(ep, dict):
                                continue
                            db.set_wishlist_quality_for_tmdb(
                                int(show["tmdb_id"]), held["quality"],
                                season_number=ep.get("season_number"),
                                episode_number=ep.get("episode_number"), profile_id=_profile())
                return jsonify({"success": n > 0, "added": n, "counts": _counts(db)})

            return jsonify({"success": False, "error": "movie or show+episodes required"}), 400
        except Exception:
            logger.exception("Failed to add to video wishlist")
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/wishlist/remove", methods=["POST"])
    def video_wishlist_remove():
        """Remove at any granularity. Body: {scope, tmdb_id, season_number?, episode_number?}
        where scope ∈ movie|show|anime|season|episode. 'anime' is a whole show
        on the anime side (refused when it isn't), removed as a show."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        scope, tmdb_id = body.get("scope"), body.get("tmdb_id")
        if scope not in _REMOVE_SCOPES or not tmdb_id:
            return jsonify({"success": False, "error": "scope and tmdb_id are required"}), 400
        if scope == "anime":
            from .anime_kind import refuse_unless_anime
            refused = refuse_unless_anime(get_video_db(), [tmdb_id])
            if refused is not None:
                return refused
            scope = "show"
        try:
            db = get_video_db()
            # one library's row of a movie (#2029): video_library_id 0 is the
            # title's own row, a set one a copy wanted elsewhere (which stops
            # being wanted there). left out, every copy goes, as before
            extra = {}
            if scope == "movie" and "video_library_id" in body:
                try:
                    vlib = int(body.get("video_library_id") or 0)
                except (TypeError, ValueError):
                    return jsonify({"success": False, "error": "video_library_id must be a number"}), 400
                extra["video_library_id"] = vlib or None
                if vlib:
                    from core.video.libraries import remove_copy
                    remove_copy(db, "movie", int(tmdb_id), vlib)
            removed = db.remove_from_wishlist(
                scope, tmdb_id=int(tmdb_id),
                season_number=body.get("season_number"), episode_number=body.get("episode_number"),
                profile_id=_profile(), **extra)
            if removed and not (scope == "movie" and extra.get("video_library_id")):
                # #2517: taking it off is not wanting it: their approved
                # request for it isn't put back on the wishlist
                _note_removed(db, scope, int(tmdb_id), body.get("season_number"),
                              body.get("episode_number"))
            return jsonify({"success": True, "removed": removed, "counts": _counts(db)})
        except Exception:
            logger.exception("Failed to remove from video wishlist")
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/wishlist/youtube/download-all", methods=["POST"])
    def video_wishlist_youtube_download_all():
        """Queue every waiting YouTube video NOW — the tab's missing bulk action.

        "Search all missing" is hidden on the YouTube tab because there is nothing
        to search: the video IS the release. But the tab still needs a way to say
        "stop waiting and fetch these", which is what the hourly drain does. This
        is that verb, and it is the YouTube twin of search-all: same enqueue path
        the drain uses, same concurrency cap, and the user's click out-ranks the
        retry backoff exactly as a manual search out-ranks the release gate.

        Permanently unavailable videos (deleted / private / members-only) are
        still skipped and reported — the per-row button covers the one case where
        the user believes a video is back.
        """
        from . import get_video_db
        from core.automation.handlers.video_process_youtube_wishlist import (
            slots_free, videos_for_manual_run)
        from core.video.youtube_download import start_next_queued
        try:
            db = get_video_db()
            root = db.get_setting("youtube_path") or ""
            if not root:
                return jsonify({"success": False,
                                "error": "Set the YouTube library folder on Settings → Downloads first."}), 400

            wanted = db.youtube_wishlist_to_download(profile_id=_profile()) or []
            already = [d.get("media_id") for d in db.get_active_video_downloads()
                       if d.get("source") == "youtube" and d.get("media_id")]
            states = db.youtube_retry_state()
            todo = videos_for_manual_run(wanted, already, states)

            from core.automation.handlers.video_process_youtube_wishlist import _default_enqueue
            queued = refused = 0
            for v in todo:
                try:
                    if _default_enqueue(v, root) is not None:
                        queued += 1
                    else:
                        refused += 1      # disk guard
                except Exception:   # noqa: BLE001 - one bad row must not stop the rest
                    logger.exception("youtube download-all: could not queue %r", v.get("video_id"))

            started = 0
            for _ in range(slots_free(db.count_active_youtube_downloads(), 3)):
                if start_next_queued(get_video_db) is None:
                    break
                started += 1

            unavailable = sum(1 for v in wanted
                              if (states.get(v.get("video_id")) or {}).get("permanent"))
            return jsonify({"success": True, "queued": queued, "started": started,
                            "refused": refused, "unavailable": unavailable,
                            "already": len(already), "total": len(wanted)})
        except Exception:
            logger.exception("youtube wishlist download-all failed")
            return jsonify({"success": False, "error": "Could not start the downloads"}), 500

    @bp.route("/wishlist/clear", methods=["POST"])
    def video_wishlist_clear():
        """Empty an entire wishlist tab. Body: {kind} where kind ∈
        movie|show|anime|youtube. While an anime library is usable TV ('show')
        and Anime each clear only their own shows."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        kind = body.get("kind")
        if kind not in ("movie", "show", "anime", "youtube"):
            return jsonify({"success": False, "error": "kind must be movie|show|anime|youtube"}), 400
        try:
            db = get_video_db()
            removed = db.clear_wishlist(kind, profile_id=_profile())
            if removed and kind in ("movie", "show", "anime"):
                _note_removed(db, "all-" + kind, None, None, None)
            return jsonify({"success": True, "removed": removed, "counts": _counts(db),
                            "youtube_counts": db.youtube_wishlist_counts(profile_id=_profile())})
        except Exception:
            logger.exception("Failed to clear video wishlist")
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/wishlist/backfill-art", methods=["POST"])
    def video_wishlist_backfill_art():
        """Fill episode stills + season posters for rows that predate art-capture.
        One tmdb_season call per (show, season); best-effort. Returns rows filled."""
        from . import get_video_db
        from core.video.enrichment.engine import get_video_enrichment_engine
        db = get_video_db()
        eng = get_video_enrichment_engine()
        updated = 0
        try:
            for grp in db.wishlist_art_backfill_targets():
                try:
                    se = eng.tmdb_season(grp["tmdb_id"], grp["season_number"]) or {}
                except Exception:
                    continue
                if se.get("poster_url"):
                    updated += db.set_wishlist_season_poster(grp["tmdb_id"], grp["season_number"], se["poster_url"])
                for ep in (se.get("episodes") or []):
                    en = ep.get("episode_number")
                    if en is None:
                        continue
                    if ep.get("still_url") and db.set_wishlist_still(grp["tmdb_id"], grp["season_number"], en, ep["still_url"]):
                        updated += 1
                    if ep.get("overview"):
                        db.set_wishlist_episode_overview(grp["tmdb_id"], grp["season_number"], en, ep["overview"])
                    if (ep.get("title") or ep.get("air_date")) and db.set_wishlist_episode_details(
                            grp["tmdb_id"], grp["season_number"], en,
                            title=ep.get("title"), air_date=ep.get("air_date")):
                        updated += 1
            # the show's own poster, missing on episodes an app request wished for
            from core.video.episode_context import show_poster
            for show_id in db.wishlist_shows_missing_poster():
                updated += db.set_wishlist_show_poster(show_id, show_poster(show_id, engine=lambda: eng))
            return jsonify({"success": True, "updated": updated})
        except Exception:
            logger.exception("wishlist art backfill failed")
            return jsonify({"success": False, "updated": updated})

    @bp.route("/wishlist/backfill-movie-art", methods=["POST"])
    def video_wishlist_backfill_movie_art():
        """Fill posters for movie wishlist rows added while upcoming (no art yet). One cached
        tmdb_detail call per movie; best-effort. Returns rows filled."""
        from . import get_video_db
        from core.video.enrichment.engine import get_video_enrichment_engine
        db = get_video_db()
        eng = get_video_enrichment_engine()
        updated = 0
        try:
            for row in db.wishlist_movies_missing_art():
                try:
                    d = eng.tmdb_detail("movie", row["tmdb_id"]) or {}
                except Exception:   # noqa: BLE001 - one bad lookup shouldn't sink the batch
                    continue
                if d.get("redirect"):   # now owned → it'll drop off the wishlist on its own
                    continue
                if (d.get("poster_url") or d.get("year")) and db.set_wishlist_movie_art(
                        row["tmdb_id"], poster_url=d.get("poster_url"), year=d.get("year")):
                    updated += 1
            return jsonify({"success": True, "updated": updated})
        except Exception:
            logger.exception("wishlist movie art backfill failed")
            return jsonify({"success": False, "updated": updated})

    @bp.route("/wishlist/check", methods=["POST"])
    def video_wishlist_check():
        """Hydrate cards/modal. Body: {movie_ids: [...], show_tmdb_id?} →
        {movies: [ids already wished], episodes: ['S_E' already wished]}."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        try:
            db = get_video_db()
            st = db.wishlist_state(
                movie_ids=body.get("movie_ids") or [], show_tmdb_id=body.get("show_tmdb_id"),
                profile_id=_profile())
            out = {"success": True, "movies": sorted(st["movies"]), "episodes": sorted(st["episodes"])}
            # the Get panel's one movie: its wish and its newest download, so
            # the panel can show progress and offer Retry (#2720)
            if body.get("movie_state"):
                try:
                    out["movie_state"] = db.movie_get_state(int(body["movie_state"]), profile_id=_profile())
                except (TypeError, ValueError):
                    pass
            shows = body.get("shows")   # multi-show membership for the calendar button
            if shows:
                keys = db.wishlist_keys_for_shows(shows, profile_id=_profile())
                out["by_show"] = {str(tid): sorted(ks) for tid, ks in keys.items()}
            return jsonify(out)
        except Exception:
            logger.exception("Failed to check video wishlist")
            return jsonify({"success": False, "error": "Failed"}), 500
