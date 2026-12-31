"""Video watchlist API — the user's curated follow-list of shows + people.

Mirrors the music watchlist's add/remove/list/check shape. v1 just manages
membership (so cards can toggle + the Watchlist page can render); the
monitoring/discovery engine that turns a follow into new downloads is a later
phase. Reads/writes only video_library.db via the shared VideoDatabase.
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.watchlist")

_KINDS = ("show", "person", "studio")
# 'anime' is a show on the anime side while an anime library is usable: a tab
# of the list (and 'show' the rest), and a way to name a show on the per-title
# endpoints (anime_kind). it is always stored as a show
_LIST_KINDS = _KINDS + ("anime",)


def _as_show(db, body_kind, tmdb_ids, *, ask_tmdb=False):
    """('show', None) for kind=anime naming anime shows, (None, the 400) when
    they aren't; any other kind passes through as it is"""
    if body_kind != "anime":
        return body_kind, None
    if not tmdb_ids:
        return "show", None
    from .anime_kind import refuse_unless_anime
    refused = refuse_unless_anime(db, tmdb_ids, ask_tmdb=ask_tmdb)
    return ("show", None) if refused is None else (None, refused)


def _cap_shows(db, rows, cap, anime):
    """the kids cap over show rows: anime is asked about by name, held to the
    anime rows; the rows stay shows"""
    from .kids import filter_tmdb_items
    kept = filter_tmdb_items(db, [dict(r, cap_kind="anime" if r.get("tmdb_id") in anime else "show")
                                  for r in rows], cap, kind_key="cap_kind")
    return [{k: v for k, v in r.items() if k != "cap_kind"} for r in kept]


def _counts(db, server):
    """this profile's watchlist counts. one that can't see anime gets no
    anime count (no Anime tab, no anime badge) and a total without it; one
    that can't see shows counts no shows, and one that can't see movies no
    people or studios (their follows wish for films)."""
    from .kids import counts_on_sides, counts_seen, video_cap
    cap = video_cap()
    counts = counts_seen(db.watchlist_counts(server_source=server, profile_id=_profile()), cap, "anime")
    return counts_on_sides(counts, cap, {"show": "show", "person": "movie", "studio": "movie"},
                           in_total=("show", "person", "studio"))


def _server():
    """Active video server_source (scopes the airing-show default). None on error."""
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


def register_routes(bp):
    @bp.route("/watchlist", methods=["GET"])
    def video_watchlist_list():
        """All watchlist entries grouped by kind (for the tabbed page).

        Shows include actively-airing library shows by default, scoped to the
        active video server so Plex/Jellyfin libraries don't commingle. While
        an anime library is usable kind=anime lists the anime shows and
        kind=show the rest (grouped: ``anime`` beside ``shows``)."""
        from . import get_video_db
        try:
            db = get_video_db()
            server = _server()
            kind = request.args.get("kind")
            counts = _counts(db, server)
            if kind in _LIST_KINDS:
                # Paged + searchable, like the library page.
                res = db.query_watchlist(
                    kind, search=request.args.get("search", ""),
                    sort=request.args.get("sort", "default"),
                    page=request.args.get("page", 1), limit=request.args.get("limit", 60),
                    server_source=server, profile_id=_profile(),
                    show_filter=request.args.get("filter") or None)
                from .kids import video_cap
                cap = video_cap()
                if cap is not None and kind in ("show", "anime"):
                    items = res.get("items") or []
                    anime = {r.get("tmdb_id") for r in items} if kind == "anime" else set()
                    res = {**res, "items": _cap_shows(db, items, cap, anime)}
                return jsonify({"success": True, "kind": kind, "counts": counts, **res})
            # No kind → grouped (counts + first-glance lists).
            rows = db.list_watchlist(server_source=server, profile_id=_profile())
            all_shows = [r for r in rows if r.get("kind") == "show"]
            anime = db.anime_watchlist_tmdb_ids(all_shows)
            from .kids import video_cap
            cap = video_cap()
            if cap is not None:
                all_shows = _cap_shows(db, all_shows, cap, anime)
            shows = [r for r in all_shows if r.get("tmdb_id") not in anime]
            people = [r for r in rows if r.get("kind") == "person"]
            studios = [r for r in rows if r.get("kind") == "studio"]
            out = {"success": True, "shows": shows, "people": people,
                   "studios": studios, "counts": counts}
            if "anime" in counts:
                out["anime"] = [r for r in all_shows if r.get("tmdb_id") in anime]
            return jsonify(out)
        except Exception:
            logger.exception("Failed to list video watchlist")
            return jsonify({"success": False, "error": "Failed to load watchlist"}), 500

    @bp.route("/watchlist/counts", methods=["GET"])
    def video_watchlist_counts():
        from . import get_video_db
        try:
            return jsonify({"success": True, **_counts(get_video_db(), _server())})
        except Exception:
            logger.exception("Failed to count video watchlist")
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/watchlist/add", methods=["POST"])
    def video_watchlist_add():
        """Add a show/person. Body: {kind, tmdb_id, title, poster_url?, library_id?,
        monitor?}. ``monitor`` (shows only; arr-parity P2) picks what to wish at
        follow time: future (default) | all | first_season | latest_season | pilot —
        back-catalog expansion is best-effort, the follow itself always lands.
        kind 'anime' follows a show on the anime side (refused when it isn't),
        stored as a show."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        kind = body.get("kind")
        tmdb_id = body.get("tmdb_id")
        title = (body.get("title") or "").strip()
        if kind not in _LIST_KINDS or not tmdb_id or not title:
            return jsonify({"success": False, "error": "kind, tmdb_id and title are required"}), 400
        kind, refused = _as_show(get_video_db(), kind, [tmdb_id], ask_tmdb=True)
        if refused is not None:
            return refused
        if kind == "show":
            # a kids profile follows only a show its rating cap allows
            from .kids import restricted_response, tmdb_title_allowed, video_cap
            cap = video_cap()
            try:
                allowed = cap is None or tmdb_title_allowed(get_video_db(), "show", int(tmdb_id), cap)
            except (TypeError, ValueError):
                allowed = False
            if not allowed:
                return restricted_response("show")
        quality = None
        if kind == "show":
            # the quality (#2168): what this profile may pick for shows; a
            # quality that needs an OK first makes the follow a request
            from . import access
            if not access.is_admin():
                d = access.resolve(get_video_db(), "show", body.get("quality_profile_id"))
                if d.refused:
                    return access.quality_refusal(d)
                if d.needs_approval:
                    from .requests import file_request
                    return file_request({"kind": "show", "tmdb_id": tmdb_id, "title": title,
                                         "poster_url": body.get("poster_url"),
                                         "monitor": body.get("monitor") or "future",
                                         "quality_profile_id": d.profile_id})
                quality = d.profile_id
            elif str(body.get("quality_profile_id") or "").isdigit():
                quality = int(body["quality_profile_id"]) or None
        try:
            db = get_video_db()
            server = _server()
            unassigned_before = quality is not None and not db.quality_profile_id_for(
                "show", tmdb_id=int(tmdb_id))
            library_id = body.get("library_id") or None
            ok = db.add_to_watchlist(
                kind, int(tmdb_id), title,
                poster_url=body.get("poster_url") or None,
                library_id=library_id,
                server_source=server, profile_id=_profile())
            if not ok:
                return jsonify({"success": False, "error": "Could not add to watchlist"}), 400
            if kind == "show":
                # a show not in any library yet: store its type (TMDB's
                # suggestion) so its episodes are filed in the right folder
                from core.video.anime_hint import note_show_wanted
                note_show_wanted(get_video_db, tmdb_id)
            wished = 0
            monitor = str(body.get("monitor") or "future").lower()
            if kind == "show" and monitor != "future":
                try:
                    from datetime import date

                    from core.video.enrichment.engine import get_video_enrichment_engine
                    from core.video.monitor_policy import episodes_for_policy
                    eps = episodes_for_policy(get_video_enrichment_engine(), int(tmdb_id),
                                              monitor, date.today().isoformat())
                    if eps:
                        library_id = library_id or db.resolve_show_library_id(int(tmdb_id), server_source=server)
                        wished = db.add_episodes_to_wishlist(
                            int(tmdb_id), title, eps,
                            poster_url=body.get("poster_url") or None,
                            library_id=library_id, profile_id=_profile())
                except Exception:   # noqa: BLE001 - policy expansion must never sink the follow
                    logger.exception("monitor policy expansion failed for %s", tmdb_id)
            if quality is not None:
                # this profile's rows, and the series when the household
                # hasn't picked one for it (later episodes keep it)
                try:
                    if unassigned_before:
                        db.set_title_profile_choice("show", int(tmdb_id), quality)
                except Exception:  # noqa: BLE001 - the wishlist rows carry it below
                    logger.debug("show %s: couldn't keep the quality on the series", tmdb_id)
                db.set_wishlist_quality_for_tmdb(int(tmdb_id), quality, profile_id=_profile())
            return jsonify({"success": True, "watched": True, "wished": wished})
        except Exception:
            logger.exception("Failed to add to video watchlist")
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/watchlist/remove", methods=["POST"])
    def video_watchlist_remove():
        """Remove a show/person. Body: {kind, tmdb_id}. kind 'anime' names a
        show on the anime side (refused when it isn't)."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        kind = body.get("kind")
        tmdb_id = body.get("tmdb_id")
        if kind not in _LIST_KINDS or not tmdb_id:
            return jsonify({"success": False, "error": "kind and tmdb_id are required"}), 400
        kind, refused = _as_show(get_video_db(), kind, [tmdb_id])
        if refused is not None:
            return refused
        try:
            removed = get_video_db().remove_from_watchlist(kind, int(tmdb_id), profile_id=_profile())
            return jsonify({"success": True, "watched": False, "removed": removed})
        except Exception:
            logger.exception("Failed to remove from video watchlist")
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/watchlist/person/<int:tmdb_id>/settings", methods=["GET"])
    def video_watchlist_person_settings(tmdb_id):
        """A followed person's back-catalog window {tmdb_id, title, date_added, lookback_years}
        (0=forward-only, N=years, -1=everything) — for the person settings modal."""
        from . import get_video_db
        s = get_video_db().get_person_lookback(tmdb_id, profile_id=_profile())
        if not s:
            return jsonify({"success": False, "error": "not followed"}), 404
        return jsonify({"success": True, "settings": s})

    @bp.route("/watchlist/person/<int:tmdb_id>/settings", methods=["POST"])
    def video_watchlist_person_settings_save(tmdb_id):
        """Set a person's lookback window. Body: {lookback_years} (0=forward-only, N=years,
        -1=everything). The next daily scan backfills any newly-included films."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        ok = get_video_db().set_person_lookback(tmdb_id, body.get("lookback_years"), profile_id=_profile())
        if not ok:
            return jsonify({"success": False, "error": "not followed or invalid value"}), 400
        return jsonify({"success": True, "settings": get_video_db().get_person_lookback(
            tmdb_id, profile_id=_profile())})

    @bp.route("/watchlist/studio/<int:tmdb_id>/settings", methods=["GET"])
    def video_watchlist_studio_settings(tmdb_id):
        """A followed studio's back-catalog window {tmdb_id, title, date_added, lookback_years}
        (0=forward-only, N=years, -1=everything) — for the studio settings modal."""
        from . import get_video_db
        s = get_video_db().get_studio_lookback(tmdb_id, profile_id=_profile())
        if not s:
            return jsonify({"success": False, "error": "not followed"}), 404
        return jsonify({"success": True, "settings": s})

    @bp.route("/watchlist/studio/<int:tmdb_id>/settings", methods=["POST"])
    def video_watchlist_studio_settings_save(tmdb_id):
        """Set a studio's lookback window. Body: {lookback_years} (0=forward-only, N=years,
        -1=everything). The next daily scan backfills any newly-included films."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        ok = get_video_db().set_studio_lookback(tmdb_id, body.get("lookback_years"), profile_id=_profile())
        if not ok:
            return jsonify({"success": False, "error": "not followed or invalid value"}), 400
        return jsonify({"success": True, "settings": get_video_db().get_studio_lookback(
            tmdb_id, profile_id=_profile())})

    @bp.route("/watchlist/check", methods=["POST"])
    def video_watchlist_check():
        """Hydrate cards. Body: {kind, tmdb_ids: [...]} → {results: {id: true}}.
        Only watched ids appear in results (absent = not watched). kind 'anime'
        asks about shows on the anime side (refused when one isn't); kind
        'show' answers for any show, anime included."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        kind = body.get("kind")
        ids = body.get("tmdb_ids") or []
        if kind not in _LIST_KINDS:
            return jsonify({"success": False, "error": "kind is required"}), 400
        kind, refused = _as_show(get_video_db(), kind, ids)
        if refused is not None:
            return refused
        try:
            state = get_video_db().watchlist_state(kind, ids, server_source=_server(), profile_id=_profile())
            # JSON object keys must be strings.
            return jsonify({"success": True, "results": {str(k): True for k in state}})
        except Exception:
            logger.exception("Failed to check video watchlist")
            return jsonify({"success": False, "error": "Failed"}), 500
