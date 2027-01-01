"""Video detail payloads (drill-in pages).

GET /api/video/detail/show/<id>   → show + seasons→episodes tree (owned roll-ups)
GET /api/video/detail/movie/<id>  → movie + owned/file info

Reads only video.db; isolated from the music API.
"""

from __future__ import annotations

from core.connect.device_access import device_playback

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.detail")


def _person_profile() -> int:
    """the requesting profile, the way the video watchlist reads it"""
    try:
        from core.profile_context import get_current_profile_id
        return int(get_current_profile_id() or 1)
    except Exception:   # noqa: BLE001
        return 1


def _video_server(db):
    try:
        from core.video.sources import resolve_video_server
        return resolve_video_server(db)
    except Exception:   # noqa: BLE001 - unscoped, like the engine does
        return None


def _person_progress():
    """(finished, started, watcher rows) for the person page's watch layer:
    the player's own progress for this profile and whose library watch
    state to read"""
    from core.video.watch_scope import current_watcher
    from core.video.person_page import player_progress
    watcher = current_watcher().rows
    try:
        from api.player import player_db
        from core.profile_context import get_current_profile_id
        pid = get_current_profile_id()
        finished, started = player_progress(player_db(), int(pid) if pid is not None else None)
    except Exception:   # noqa: BLE001 - the library's own state still counts
        logger.debug("player progress unreadable for the person page", exc_info=True)
        finished, started = set(), {}
    return finished, started, watcher


def _person_watch_layer(db, credits) -> list:
    """watch + upcoming on the tmdb credits (in place), up next back"""
    from core.video.person_page import annotate_owned
    finished, started, watcher = _person_progress()
    conn = db._get_connection()
    try:
        return annotate_owned(conn, credits, watcher, finished, started)
    finally:
        conn.close()


def _mark_wanted_episodes(db, data) -> None:
    """each missing episode already on its way says so: ``wanted`` is its
    wishlist status (any profile's: it's being fetched for the house) or
    "requested" for a request waiting on approval. the player's "get N
    missing" counted them again after a page change, since nothing said
    they'd been asked for"""
    tmdb_id = data.get("tmdb_id")
    if not tmdb_id:
        return
    wanted: dict = {}
    conn = db._get_connection()
    try:
        for r in conn.execute(
                "SELECT season_number, episode_number, status FROM video_requests "
                "WHERE kind = 'episode' AND tmdb_id = ? AND status = 'pending'", (int(tmdb_id),)):
            if r[0] is not None and r[1] is not None:
                wanted[(int(r[0]), int(r[1]))] = "requested"
        for r in conn.execute(
                "SELECT season_number, episode_number, status FROM video_wishlist "
                "WHERE kind = 'episode' AND tmdb_id = ?", (int(tmdb_id),)):
            if r[0] is not None and r[1] is not None:
                wanted[(int(r[0]), int(r[1]))] = r[2] or "wanted"
    except Exception:   # noqa: BLE001 - the page loads without it
        logger.debug("wanted episodes unreadable for %s", tmdb_id, exc_info=True)
        return
    finally:
        conn.close()
    for season in data.get("seasons") or []:
        for ep in season.get("episodes") or []:
            if not ep.get("owned"):
                ep["wanted"] = wanted.get((season.get("season_number"), ep.get("episode_number")))


def _mark_anime(db, data, tmdb_id) -> dict:
    """``is_anime`` on a show's payload, only when it changes this profile's
    Request / Get button: its tv and anime switches or get modes differ
    (access.splits_gets, the gate's own rule). otherwise the page does no
    lookup and the dialog asks the server, which places the show itself.
    the anime rule here is the one an ask is placed by. (``anime`` on these
    payloads is the AniList layer, so the mark is ``is_anime``.)"""
    from . import access
    if not tmdb_id or not access.anime_live() or not access.splits_gets():
        return data
    try:
        anime = access.place_show(db, tmdb_id) == "anime"
    except Exception:   # noqa: BLE001 - unplaceable reads as tv, like an ask
        logger.debug("couldn't place show %s", tmdb_id, exc_info=True)
        anime = False
    return dict(data, is_anime=anime)


def register_routes(bp):
    # ── how this profile likes its movie and show pages (#2498) ──────────────
    @bp.route("/detail-layout", methods=["GET"])
    def video_detail_layout():
        from . import get_video_db
        from core.profile_context import get_current_profile_id
        from core.video import detail_layout
        return jsonify({"success": True,
                        "layout": detail_layout.load(get_video_db(), get_current_profile_id())})

    @bp.route("/detail-layout", methods=["PUT"])
    def video_detail_layout_save():
        from . import get_video_db
        from core.profile_context import get_current_profile_id
        from core.video import detail_layout
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"success": False, "error": "JSON body must be an object"}), 400
        return jsonify({"success": True,
                        "layout": detail_layout.save(get_video_db(), get_current_profile_id(), body)})

    @bp.route("/detail/tmdb/show/<int:tmdb_id>/series-type", methods=["GET"])
    def video_tmdb_show_series_type(tmdb_id):
        """The folder-routing type of a show, for the show page's Type chip and
        the approve sheet: {owned, series_type, source, anime_folder}.

        A show in a library reports its library's answer (source 'library').
        A show in no library reports its stored hint ('hint-user' / 'hint-tmdb'),
        or nothing yet. ``?suggest=1``, with an anime folder set, asks TMDB once
        and stores the suggestion first, for anyone who opens the show page (and
        the approve sheet): the same answer a follow, wish, approval or the drain
        would store, and never over a type an admin chose."""
        from . import get_video_db
        db = get_video_db()
        anime_folder = bool(db.get_setting("anime_path"))
        if db.owns_show(tmdb_id):
            return jsonify({"owned": True, "series_type": db.routing_series_type(tmdb_id=tmdb_id),
                            "source": "library", "anime_folder": anime_folder})
        hint = db.show_type_hint(tmdb_id)
        if not hint and anime_folder and request.args.get("suggest") in ("1", "true"):
            from core.video.anime_hint import ensure_show_type_hint
            ensure_show_type_hint(db, tmdb_id)
            hint = db.show_type_hint(tmdb_id)
        return jsonify({"owned": False,
                        "series_type": (hint or {}).get("series_type") or "standard",
                        "source": ("hint-" + hint["source"]) if hint else None,
                        "anime_folder": anime_folder})

    @bp.route("/detail/tmdb/show/<int:tmdb_id>/series-type", methods=["PUT"])
    def video_tmdb_show_series_type_set(tmdb_id):
        """Set the type of a show in NO library yet (admin; the path's
        '/series-type' suffix is admin-gated for writes). Body {series_type}.
        A show already in a library is set in its Manage panel instead (409)."""
        from . import get_video_db
        db = get_video_db()
        st = str((request.get_json(silent=True) or {}).get("series_type") or "").strip().lower()
        if st not in ("standard", "daily", "anime"):
            return jsonify({"success": False, "error": "series_type must be standard|daily|anime"}), 400
        if db.owns_show(tmdb_id):
            return jsonify({"success": False,
                            "error": "This show is in your library: set its type in Manage."}), 409
        if not db.set_show_type_hint(tmdb_id, st, source="user"):
            return jsonify({"success": False, "error": "Could not save."}), 500
        return jsonify({"success": True, "series_type": st, "source": "hint-user"})

    # ── packs numbered another way than TMDB (#2861) ──────────────────────────
    def _show_ids(db, library_id):
        """(tmdb id, tvdb id) of a show, None for what it has no match for"""
        conn = db._get_connection()
        try:
            row = conn.execute("SELECT tmdb_id, tvdb_id FROM shows WHERE id=?",
                               (int(library_id),)).fetchone()
            return (row[0], row[1]) if row else (None, None)
        finally:
            conn.close()

    @bp.route("/detail/show/<int:library_id>/pack-numbering", methods=["GET"])
    def video_show_pack_numbering(library_id):
        """{current: {id, name} | null, groups: [{id, name, type_name, seasons,
        episodes, description}], note?}: the orders TMDB and TVDB keep for the
        show, and the one its packs follow. note says which of the two didn't
        answer."""
        from core.video.enrichment.clients import build_clients
        from core.video.pack_numbering import describe_groups, describe_tvdb, read_order

        from . import get_video_db
        db = get_video_db()
        tmdb_id, tvdb_id = _show_ids(db, library_id)
        current = db.show_pack_numbering(library_id)
        cur = {"id": current.get("id"), "name": current.get("name")} if current else None
        if not tmdb_id:
            return jsonify({"success": True, "current": cur, "groups": [],
                            "note": "This show has no TMDB match yet."})
        clients, groups, quiet = build_clients(db), [], []
        try:
            groups = describe_groups(clients["tmdb"].episode_groups(tmdb_id))
        except Exception as exc:  # noqa: BLE001 - said on the sheet
            logger.info("TMDB episode groups for %s failed: %s", tmdb_id, exc)
            quiet.append("TMDB")
        # TVDB has orders TMDB lacks: Hunter x Hunter's 7 season DVD cut (#3036)
        tvdb = clients.get("tvdb")
        if tvdb_id and tvdb is not None and tvdb.enabled:
            try:
                groups += describe_tvdb(tvdb.season_orders(tvdb_id))
            except Exception as exc:  # noqa: BLE001 - said on the sheet
                logger.info("TVDB season orders for %s failed: %s", tvdb_id, exc)
                quiet.append("TVDB")
        if current and not quiet and "aired" not in current:
            # picked before an order kept its episodes' days, which is what
            # finds them in a library that is cut another way (#3224)
            try:
                db.set_show_pack_numbering(library_id, read_order(
                    db, clients, library_id, tmdb_id, tvdb_id, current["id"]) or current)
            except Exception as exc:  # noqa: BLE001 - the saved one still works
                logger.info("re-reading the order of show %s failed: %s", library_id, exc)
        out = {"success": True, "current": cur, "groups": groups}
        if quiet:
            out["note"] = "%s didn't answer. Try again in a minute." % " and ".join(quiet)
        return jsonify(out)

    @bp.route("/detail/show/<int:library_id>/pack-numbering", methods=["PUT"])
    def video_show_pack_numbering_set(library_id):
        """Body {group_id}: the TMDB episode group (or "tvdb:<order>") this
        show's packs are numbered by, or null for the library's own numbering
        (admin; the suffix is admin-gated for writes). The translation is read
        now and kept, so imports never wait on TMDB or TVDB."""
        from core.video.enrichment.clients import build_clients
        from core.video.pack_numbering import TVDB_PREFIX, read_order

        from . import get_video_db
        db = get_video_db()
        group_id = (request.get_json(silent=True) or {}).get("group_id")
        if not group_id:
            if not db.set_show_pack_numbering(library_id, None):
                return jsonify({"success": False, "error": "No such show."}), 404
            return jsonify({"success": True, "current": None})
        group_id = str(group_id)
        whose = "TVDB" if group_id.startswith(TVDB_PREFIX) else "TMDB"
        try:
            numbering = read_order(db, build_clients(db), library_id, *_show_ids(db, library_id), group_id)
        except Exception as exc:  # noqa: BLE001 - said on the sheet
            logger.info("%s order %s failed: %s", whose, group_id, exc)
            return jsonify({"success": False,
                            "error": "%s didn't answer. Try again in a minute." % whose}), 502
        if not numbering:
            return jsonify({"success": False,
                            "error": "That order lists no episodes on %s that this show has." % whose
                            if whose == "TVDB" else "That order lists no episodes on TMDB."}), 400
        if not db.set_show_pack_numbering(library_id, numbering):
            return jsonify({"success": False, "error": "No such show."}), 404
        return jsonify({"success": True,
                        "current": {"id": numbering["id"], "name": numbering["name"]},
                        "episodes": len(numbering["map"])})

    @bp.route("/monitor", methods=["POST"])
    def video_set_monitor():
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        kind, item_id = body.get("kind"), body.get("id")
        if kind not in ("movie", "show") or not isinstance(item_id, int):
            return jsonify({"error": "bad request"}), 400
        ok = get_video_db().set_monitored(kind, item_id, bool(body.get("monitored")))
        if not ok:
            return jsonify({"error": "not found"}), 404
        return jsonify({"success": True, "monitored": bool(body.get("monitored"))})

    @bp.route("/detail/<kind>/<int:library_id>/overrides", methods=["PUT"])
    def video_title_overrides(kind, library_id):
        """Per-title acquisition overrides: which sources to try, which release
        groups to insist on or refuse, and whether to reach for season packs.

        Empty lists and 'auto' mean FOLLOW THE GLOBAL CONFIG. That is the only
        safe reading of an unset override: an empty allow-list treated as a
        filter would quietly stop the title being grabbed by anything."""
        from . import get_video_db
        if kind not in ("movie", "show"):
            return jsonify({"success": False, "error": "kind must be movie|show"}), 400
        body = request.get_json(silent=True) or {}
        fields = {}
        for key in ("preferred_sources", "release_group_allow", "release_group_block",
                    "manual_aliases"):
            if key in body:
                if not isinstance(body[key], list):
                    return jsonify({"success": False, "error": "%s must be a list" % key}), 400
                fields[key] = body[key]
        if kind == "show" and "pack_preference" in body:
            valid_prefs = ("auto", "prefer", "prefer_packs", "prefer_episodes", "packs_only", "episodes_only", "never")
            if str(body["pack_preference"]) not in valid_prefs:
                return jsonify({"success": False,
                                "error": "pack_preference must be auto|prefer_packs|prefer_episodes|packs_only|episodes_only"}), 400
            fields["pack_preference"] = body["pack_preference"]
        if not fields:
            return jsonify({"success": False, "error": "nothing to set"}), 400
        db = get_video_db()
        if not db.set_title_overrides(kind, library_id, **fields):
            return jsonify({"success": False, "error": "Title not found."}), 404
        return jsonify({"success": True, **db.title_overrides(kind, library_id)})

    @bp.route("/detail/<kind>/<int:item_id>/acquisition", methods=["GET"])
    def video_title_acquisition(kind, item_id):
        """This title's CURRENT acquisition state in one roll-up - owned, wanted,
        queued, downloading, failed, ignored. The history endpoint above says what
        already happened; this says where things stand."""
        from . import get_video_db
        if kind not in ("movie", "show"):
            return jsonify({"error": "bad kind"}), 400
        db = get_video_db()
        from .kids import library_title_allowed, restricted_response, video_cap
        cap = video_cap()
        if cap is not None and not library_title_allowed(db, kind, item_id, cap):
            return restricted_response()
        detail = db.movie_detail(item_id) if kind == "movie" else db.show_detail(item_id)
        if not detail:
            return jsonify({"error": "not found"}), 404
        try:
            from core.profile_context import get_current_profile_id
            _pid = int(get_current_profile_id() or 1)
        except Exception:
            _pid = 1
        state = db.acquisition_state(kind, item_id, tmdb_id=detail.get("tmdb_id"), profile_id=_pid)
        return jsonify({"success": True, **state})

    @bp.route("/episode/monitor", methods=["POST"])
    def video_set_episode_monitor():
        """Monitor or unmonitor a single episode, addressed by show tmdb id +
        season/episode. That is the identity the calendar carries; it never has
        the local episode row id."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        try:
            tmdb_id = int(body["tmdb_id"])
            season = int(body["season_number"])
            episode = int(body["episode_number"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"success": False,
                            "error": "tmdb_id, season_number and episode_number required"}), 400
        if "monitored" not in body:
            return jsonify({"success": False, "error": "monitored required"}), 400
        moved = get_video_db().set_episode_monitored(
            tmdb_id, season, episode, bool(body.get("monitored")))
        if not moved:
            return jsonify({"success": False, "error": "No such episode."}), 404
        return jsonify({"success": True, "monitored": bool(body.get("monitored"))})

    @bp.route("/detail/show/<int:library_id>/season/<int:season_number>/monitor",
              methods=["POST"])
    def video_set_season_monitor(library_id, season_number):
        """Monitor or unmonitor a whole season at once. Unmonitoring is how you
        tell the wishlist drain to stop hunting a season you don't want."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        if "monitored" not in body:
            return jsonify({"success": False, "error": "monitored required"}), 400
        moved = get_video_db().set_season_monitored(
            library_id, season_number, bool(body.get("monitored")))
        if not moved:
            return jsonify({"success": False, "error": "No episodes in that season."}), 404
        return jsonify({"success": True, "monitored": bool(body.get("monitored")),
                        "episodes": moved})

    # ── Manage sidebar: metadata edits + field locks + watched ────────────────
    @bp.route("/detail/<kind>/<int:item_id>/metadata", methods=["PUT"])
    def video_edit_metadata(kind, item_id):
        """Apply user edits (title/sort/year/rating/genres/summary/tagline…).
        Writes locally + auto-locks the fields, then pushes to Plex/Jellyfin
        with the server's own field locks set."""
        from core.video import metadata as med

        from . import get_video_db
        if kind not in ("movie", "show"):
            return jsonify({"error": "bad kind"}), 400
        changes = (request.get_json(silent=True) or {}).get("changes")
        if not isinstance(changes, dict) or not changes:
            return jsonify({"error": "no changes"}), 400
        try:
            res = med.edit_item(get_video_db(), kind, item_id, changes)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if not res.get("ok"):
            return jsonify({"error": res.get("error", "not found")}), 404
        return jsonify(res)

    @bp.route("/detail/<kind>/<int:item_id>/lock", methods=["POST"])
    def video_field_lock(kind, item_id):
        """Lock or release one field. Releasing hands it back to the server:
        the next scan re-adopts the server's value."""
        from core.video import metadata as med

        from . import get_video_db
        body = request.get_json(silent=True) or {}
        field = body.get("field")
        if kind not in ("movie", "show") or not field:
            return jsonify({"error": "bad request"}), 400
        db = get_video_db()
        if body.get("locked"):
            locks = db.set_field_lock(kind, item_id, field, True)
            if locks is None:
                return jsonify({"error": "unknown item or field"}), 404
            return jsonify({"ok": True, "locked": locks})
        res = med.release_lock(db, kind, item_id, field)
        if not res.get("ok"):
            return jsonify({"error": res.get("error", "not found")}), 404
        return jsonify(res)

    @bp.route("/detail/<kind>/<int:item_id>/watched", methods=["POST"])
    def video_set_watched(kind, item_id):
        """Played/unplayed toggle — local watch state + server markPlayed. An
        episode or season id marks just that one. Whose state it is follows
        core.video.watch_scope (#1941): the server owner's click marks the shared
        state on the server account; a profile linked to its own server account
        marks its own rows and plays it on that account; any other profile has
        no watch state, so its click is refused."""
        from core.video import metadata as med
        from core.video.watch_scope import current_watcher

        from . import get_video_db
        if kind not in ("movie", "show", "episode", "season"):
            return jsonify({"error": "bad kind"}), 400
        watcher = current_watcher()
        if not watcher.can_mark:
            return jsonify({"error": "Connect your Plex account to keep your own "
                                     "watched list."}), 409
        watched = bool((request.get_json(silent=True) or {}).get("watched"))
        res = med.set_watched(get_video_db(), kind, item_id, watched, push=watcher.push,
                              watcher=watcher.rows, member_token=watcher.token)
        if not res.get("ok"):
            return jsonify({"error": res.get("error", "not found")}), 404
        # and the player's own place, as /api/player/watched does: a toggle
        # here left an in-progress player row resuming a "watched" film, and
        # a finished one keeping an "unwatched" episode checked
        try:
            from api.player import _is_guest, _profile, player_db
            from core.player.watched import reset_places
            pid = _profile()
            if pid is not None and not _is_guest(pid):
                reset_places(player_db(), pid, kind, item_id, watched, video_db=get_video_db())
        except Exception:  # noqa: BLE001 - the toggle itself went through
            logger.debug("player places not reset for %s %s", kind, item_id, exc_info=True)
        return jsonify(res)

    @bp.route("/detail/<kind>/<int:item_id>/history", methods=["GET"])
    def video_title_history(kind, item_id):
        """This title's permanent acquisition history (arr-parity P9): grabs,
        imports, upgrades, failures — matched under both the library and TMDB
        identities the title may have been grabbed as."""
        from . import get_video_db
        if kind not in ("movie", "show"):
            return jsonify({"error": "bad kind"}), 400
        db = get_video_db()
        from .kids import library_title_allowed, restricted_response, video_cap
        cap = video_cap()
        if cap is not None and not library_title_allowed(db, kind, item_id, cap):
            return restricted_response()
        detail = db.movie_detail(item_id) if kind == "movie" else db.show_detail(item_id)
        if not detail:
            return jsonify({"error": "not found"}), 404
        rows = db.title_download_history(kind, library_id=item_id,
                                         tmdb_id=detail.get("tmdb_id"))
        return jsonify({"success": True, "history": rows})

    @bp.route("/detail/show/<int:show_id>", methods=["GET"])
    @device_playback
    def video_show_detail(show_id):
        from . import get_video_db
        from .kids import rating_allowed, restricted_response, title_cap_kind, video_cap
        from core.video.watch_scope import current_watcher
        watcher = current_watcher()
        db = get_video_db()
        guide = request.args.get("view") == "guide"
        data = db.show_detail(show_id, guide=True) if guide else db.show_detail(show_id, watcher=watcher.rows)
        if not data:
            return jsonify({"error": "not found"}), 404
        if not guide:
            data["hands_off"] = db.is_hands_off("show", show_id)
            data = _mark_anime(db, data, data.get("tmdb_id"))
            _mark_wanted_episodes(db, data)
        from .library import _display_titles
        _display_titles(db, "show", [data])
        if not guide:
            data["can_mark_watched"] = watcher.can_mark
            _episode_places(data, watcher)
        # kids profiles: over the cap (or unrated) is a hard no. an anime show
        # is held to the anime rows
        cap = video_cap()
        if cap is not None:
            ck = title_cap_kind(get_video_db(), cap, "show", library_id=show_id)
            if not rating_allowed(cap, ck, data.get("content_rating")):
                return restricted_response(ck)
        return jsonify(data)

    @bp.route("/detail/movie/<int:movie_id>", methods=["GET"])
    @device_playback
    def video_movie_detail(movie_id):
        from . import get_video_db
        from .kids import rating_allowed, restricted_response, video_cap
        from core.video.watch_scope import current_watcher
        watcher = current_watcher()
        data = get_video_db().movie_detail(movie_id, watcher=watcher.rows)
        if not data:
            return jsonify({"error": "not found"}), 404
        data["hands_off"] = get_video_db().is_hands_off("movie", movie_id)
        from .library import _display_titles
        _display_titles(get_video_db(), "movie", [data])
        # a profile with no watch state of its own gets no watched toggle (#1941)
        data["can_mark_watched"] = watcher.can_mark
        cap = video_cap()
        if cap is not None and not rating_allowed(cap, "movie", data.get("content_rating")):
            return restricted_response("movie")
        # the tv pages name a file's first language: the one it will play in
        several = [f for f in data.get("files") or [] if "," in str(f.get("audio_languages") or "")]
        if several:
            from api.player_tracks import wanted_sound
            from core.player.track_choice import yours_first
            said = wanted_sound("movie", movie_id)
            for f in several:
                f["audio_languages"] = yours_first(f["audio_languages"], said)
        return jsonify(data)

    @bp.route("/detail/<kind>/<int:item_id>/freshen", methods=["GET", "POST"])
    def video_title_freshen(kind, item_id):
        """Keep the title someone is looking at current. GET: how old each
        source's answer is. POST: ask the sources that have gone stale (the
        media server for this one title, the metadata provider, the ratings)
        and say whether what the page shows moved. Open to any profile that
        can see the title: it is bound by each source's clock and never
        removes anything. Body {force: true} asks all three now, admins only."""
        if kind not in ("movie", "show"):
            return jsonify({"success": False, "error": "kind must be movie|show"}), 400
        from flask import g
        from core.video import freshness
        from . import get_video_db
        from .kids import library_title_allowed, restricted_response, video_cap
        db = get_video_db()
        cap = video_cap()
        if cap is not None and not library_title_allowed(db, kind, item_id, cap):
            return restricted_response()
        if request.method == "GET":
            sources = freshness.status(db, kind, item_id)
            if not sources:
                return jsonify({"success": False, "error": "not found"}), 404
            return jsonify({"success": True, "sources": sources})
        force = bool((request.get_json(silent=True) or {}).get("force"))
        if force and not bool(getattr(g, "is_admin", getattr(g, "profile_id", 1) == 1)):
            return jsonify({"success": False, "error": "Admin only."}), 403
        try:
            res = freshness.refresh(db, kind, item_id, force=force)
        except Exception:
            logger.exception("freshen failed for %s %s", kind, item_id)
            return jsonify({"success": False, "error": "Refresh failed, see app.log"}), 500
        return jsonify(res), (200 if res.get("success") else 404)

    @bp.route("/detail/show/<int:show_id>/sync", methods=["POST"])
    def video_show_sync(show_id):
        """Per-show Synchronize: re-read THIS show from the server and
        reconcile local rows (adds, updates, prunes vanished episodes; removes
        the show if the server verifiably no longer has it). Admin-gated via
        the blueprint's /sync write rule. Synchronous — a single show reads in
        seconds, and the response carries what changed."""
        from . import get_video_db
        try:
            from core.video.show_sync import ShowSyncError, sync_show
            res = sync_show(get_video_db(), show_id)
            return jsonify({"success": True, **res})
        except ShowSyncError as e:
            return jsonify({"success": False, "error": str(e)}), 409
        except Exception:
            logger.exception("show sync failed for %s", show_id)
            return jsonify({"success": False, "error": "Sync failed — see app.log"}), 500

    @bp.route("/detail/movie/<int:movie_id>/sync", methods=["POST"])
    def video_movie_sync(movie_id):
        """Per-movie Synchronize: re-read THIS movie from the server, update
        file/watch metadata, heal server re-keys, and remove the local row only
        when the server positively says the movie is gone."""
        from . import get_video_db
        try:
            from core.video.movie_sync import MovieSyncError, sync_movie
            res = sync_movie(get_video_db(), movie_id)
            return jsonify({"success": True, **res})
        except MovieSyncError as e:
            return jsonify({"success": False, "error": str(e)}), 409
        except Exception:
            logger.exception("movie sync failed for %s", movie_id)
            return jsonify({"success": False, "error": "Sync failed - see app.log"}), 500

    @bp.route("/detail/show/<int:show_id>/refresh-art", methods=["POST"])
    def video_show_refresh_art(show_id):
        """Lazy on-view backfill: pull missing season posters / episode art from
        TMDB and cache them. Best-effort — never errors the page."""
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            res = get_video_enrichment_engine().refresh_show_art(show_id)
        except Exception:
            logger.exception("refresh-art failed for show %s", show_id)
            res = {"ok": False, "reason": "error"}
        return jsonify(res)

    @bp.route("/detail/movie/<int:movie_id>/refresh-art", methods=["POST"])
    def video_movie_refresh_art(movie_id):
        """Lazy on-view backfill for a movie (cast / genres / backdrop / ratings)."""
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            res = get_video_enrichment_engine().refresh_movie_art(movie_id)
        except Exception:
            logger.exception("refresh-art failed for movie %s", movie_id)
            res = {"ok": False, "reason": "error"}
        return jsonify(res)

    @bp.route("/tmdb/<kind>/<int:tmdb_id>", methods=["GET"])
    @device_playback
    def video_tmdb_detail(kind, tmdb_id):
        """Full detail for a TMDB title not in the library (the search → detail
        view). May return {redirect:{source,kind,id}} if it's actually owned."""
        if kind not in ("movie", "show"):
            return jsonify({"error": "bad kind"}), 400
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            d = get_video_enrichment_engine().tmdb_detail(kind, tmdb_id)
        except Exception:
            logger.exception("tmdb detail failed for %s %s", kind, tmdb_id)
            d = None
        if not d:
            return jsonify({"error": "not found"}), 404
        # a redirect points at the library detail, which does its own check
        if not d.get("redirect"):
            from . import get_video_db
            if kind == "show":
                d = _mark_anime(get_video_db(), d, tmdb_id)
            from .kids import rating_allowed, restricted_response, title_cap_kind, video_cap
            cap = video_cap()
            if cap is not None:
                ck = title_cap_kind(get_video_db(), cap, kind, tmdb_id=tmdb_id)
                if not rating_allowed(cap, ck, d.get("content_rating")):
                    return restricted_response(ck)
        return jsonify(d)

    @bp.route("/tmdb/show/<int:tv_id>/season/<int:season_number>", methods=["GET"])
    @device_playback
    def video_tmdb_season(tv_id, season_number):
        """Lazy per-season episodes for a TMDB (un-owned) show detail."""
        from . import get_video_db
        from .kids import restricted_response, tmdb_title_allowed, video_cap
        cap = video_cap()
        if cap is not None and not tmdb_title_allowed(get_video_db(), "show", tv_id, cap):
            return restricted_response()
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            d = get_video_enrichment_engine().tmdb_season(tv_id, season_number)
        except Exception:
            logger.exception("tmdb season failed for %s S%s", tv_id, season_number)
            d = None
        if not d:
            return jsonify({"error": "not found"}), 404
        return jsonify(d)

    @bp.route("/episode/<int:tmdb_id>/<int:season>/<int:episode>", methods=["GET"])
    @device_playback
    def video_episode_extra(tmdb_id, season, episode):
        """Episode expand: guest stars + bigger still (by the SHOW's tmdb id)."""
        from . import get_video_db
        from .kids import restricted_response, tmdb_title_allowed, video_cap
        cap = video_cap()
        if cap is not None and not tmdb_title_allowed(get_video_db(), "show", tmdb_id, cap):
            return restricted_response()
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            d = get_video_enrichment_engine().episode_extra(tmdb_id, season, episode)
        except Exception:
            logger.exception("episode extra failed for %s S%sE%s", tmdb_id, season, episode)
            d = None
        if not d:
            return jsonify({"error": "not found"}), 404
        return jsonify(d)

    @bp.route("/person/<int:tmdb_id>", methods=["GET"])
    @device_playback
    def video_person_detail(tmdb_id):
        """In-app person page: bio + filmography (each credit annotated owned/not)."""
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            d = get_video_enrichment_engine().person_detail(tmdb_id)
        except Exception:
            logger.exception("person detail failed for %s", tmdb_id)
            d = None
        if not d:
            return jsonify({"error": "not found"}), 404
        from . import get_video_db
        db = get_video_db()
        # kids: the filmography keeps only what the profile's cap allows, and
        # the stills from their titles go the same way
        from .kids import filter_tmdb_items, video_cap
        cap = video_cap()
        d = dict(d)
        if cap is not None:
            d["credits"] = filter_tmdb_items(db, d.get("credits") or [], cap)
            d["stills"] = filter_tmdb_items(db, d.get("stills") or [], cap)
        # this profile's layer: watched/started on owned credits, upcoming,
        # and up next from the whole filmography
        try:
            d["up_next"] = _person_watch_layer(db, d.get("credits") or [])
        except Exception:   # noqa: BLE001 - the page still draws without it
            logger.exception("person watch layer failed for %s", tmdb_id)
            d["up_next"] = []
        return jsonify(d)

    @bp.route("/person/<int:tmdb_id>/library", methods=["GET"])
    @device_playback
    def video_person_library(tmdb_id):
        """the local half of a person page, no tmdb call: their titles in the
        library with this profile's watch state, up next, the people they
        work with most, and whether this profile follows them."""
        from . import access, get_video_db
        from .kids import library_title_allowed, video_cap
        from core.video import person_page
        db = get_video_db()
        cap = video_cap()
        allowed = None
        if cap is not None:
            def allowed(kind, library_id):
                return library_title_allowed(db, kind, library_id, cap)
        finished, started, watcher = _person_progress()
        conn = db._get_connection()
        try:
            out = person_page.local_page(
                conn, tmdb_id, server_source=_video_server(db), watcher=watcher,
                finished=finished, started=started, allowed=allowed)
        except Exception:
            logger.exception("person library failed for %s", tmdb_id)
            return jsonify({"error": "Could not read the library"}), 500
        finally:
            conn.close()
        pid = _person_profile()
        try:
            out["following"] = bool(db.watchlist_state("person", [tmdb_id], profile_id=pid))
        except Exception:   # noqa: BLE001 - shows as not followed
            logger.debug("person follow state unreadable", exc_info=True)
            out["following"] = False
        # following someone wishes their new work, so it needs the same right
        # as the watchlist's add (the gate holds the follow route to it too)
        out["can_follow"] = bool(access.is_admin() or access.may_get(None))
        return jsonify(out)

    @bp.route("/person/<int:tmdb_id>/follow", methods=["POST", "DELETE"])
    @device_playback
    def video_person_follow(tmdb_id):
        """follow (POST {name, photo?}) or unfollow (DELETE) a person: the
        video watchlist's person follow, the same rows the Watchlist page
        and its daily scan read."""
        from . import get_video_db
        db = get_video_db()
        pid = _person_profile()
        try:
            if request.method == "DELETE":
                db.remove_from_watchlist("person", tmdb_id, profile_id=pid)
                return jsonify({"success": True, "following": False})
            body = request.get_json(silent=True) or {}
            name = str(body.get("name") or "").strip()
            if not name:
                return jsonify({"success": False, "error": "name is required"}), 400
            photo = body.get("photo") if isinstance(body.get("photo"), str) else None
            if photo and not photo.startswith("https://image.tmdb.org/"):
                photo = None              # the watchlist draws it: tmdb's own images only
            ok = db.add_to_watchlist("person", tmdb_id, name[:300], poster_url=photo or None,
                                     server_source=_video_server(db), profile_id=pid)
            if not ok:
                return jsonify({"success": False, "error": "Could not follow"}), 400
            return jsonify({"success": True, "following": True})
        except Exception:
            logger.exception("person follow failed for %s", tmdb_id)
            return jsonify({"success": False, "error": "Failed"}), 500

    @bp.route("/detail/<kind>/<int:item_id>/extras", methods=["GET"])
    @device_playback
    def video_detail_extras(kind, item_id):
        """Live TMDB extras (trailer / where-to-watch / similar) for the detail page."""
        if kind not in ("movie", "show"):
            return jsonify({}), 400
        from . import get_video_db
        from .kids import library_title_allowed, restricted_response, video_cap
        cap = video_cap()
        if cap is not None and not library_title_allowed(get_video_db(), kind, item_id, cap):
            return restricted_response()
        from core.player import wake
        wake.page_opened(get_video_db(), kind, item_id)
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            from core.video.watch_scope import current_watcher
            return jsonify(get_video_enrichment_engine().item_extras(
                kind, item_id, watcher=current_watcher().rows))
        except Exception:
            logger.exception("extras failed for %s %s", kind, item_id)
            return jsonify({})


def _episode_places(data, watcher) -> None:
    """this profile's place on each episode of a show page, the same three
    fields Home's recently added episodes carry (position_seconds,
    duration_seconds, watched) from the same merge of the player's progress
    and the media server's (core/player/watched_overlay.home_overlay). the
    page only had the server's own watched flag, so a part-watched episode
    showed no bar (Dec 4). the guest records nothing, so it's shown nothing"""
    try:
        from api.player import _is_guest, _profile, player_db
        from core.player.watched_overlay import home_overlay
        from . import get_video_db
        eps = [e for s in (data.get("seasons") or []) for e in (s.get("episodes") or []) if isinstance(e, dict)]
        pid = _profile()
        if not eps or _is_guest(pid):
            return
        watched, places = home_overlay(get_video_db(), player_db(), watcher.rows, pid,
                                       movie_ids=[], episode_ids=[e.get("id") for e in eps])
        done, on = set(watched.get("episode") or ()), places.get("episode") or {}
        for e in eps:
            place = on.get(str(e.get("id")))
            runtime = (e.get("runtime_minutes") or 0) * 60 or None
            e["position_seconds"] = place["position_seconds"] if place else 0
            e["duration_seconds"] = (place and place["duration_seconds"]) or runtime
            if place:
                e["watched"] = False        # a rewatch part way shows its bar
            elif str(e.get("id")) in done:
                e["watched"] = True
    except Exception:  # noqa: BLE001 - the page without bars, never a broken page
        import logging
        logging.getLogger("api.video.detail").debug("episode places unreadable", exc_info=True)
