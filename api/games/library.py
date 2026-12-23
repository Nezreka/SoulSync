"""Games library, detail, and catalog-search endpoints.

  GET /api/games/library            -> one page of the catalog grid:
                                       ?system=&q=&owned=owned|missing|all
                                       &page=&per_page=
  GET /api/games/library/<game_id>  -> the detail page's full record
  GET /api/games/search?q=          -> catalog search (owned + missing)

Every row carries the owned verdict plus roms_owned / roms_total, so a
partially filed game reads as in progress — not owned, not simply
missing. Art is referenced by cache-key URL (/api/games/art/<key>),
never by filesystem path: responses are projected to whitelisted keys
so no absolute server path reaches a client (a filed rom's row keeps
its filename, size and hashes — never its path).

All three reads sit behind the setup gate: until the required setup
is complete they answer 409 naming the missing pieces.
"""

from __future__ import annotations

import copy
from pathlib import Path

from flask import jsonify, request

from core.permissions import signed_in

from core.connect.device_access import device_playback
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.library")

from core.single_flight import SingleFlight, StillBuilding  # noqa: E402

# the player's games catalog, one read per profile at a time (#2816)
_catalog_builds = SingleFlight("games-player-catalog")
_CATALOG_WAIT_SECONDS = 20.0


def _may_pick_releases():
    """a refusal, or None. searching the indexers and sending a release to the
    download client is getting a game, so games.get answers here too: it was
    asked for by Get and by nothing else, and anyone signed in could download"""
    from api.helpers import media_asks_first, media_download_error

    if media_asks_first("games.get"):
        return jsonify({"error": "Ask for this game with Get. Picking a release yourself needs "
                                 "permission to download games.", "code": "asks_first"}), 403
    return media_download_error("games.get")


def _int_arg(name: str, default: int) -> int:
    try:
        return int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default


def _owned_arg() -> bool | None:
    raw = (request.args.get("owned") or "all").strip().lower()
    if raw == "owned":
        return True
    if raw == "missing":
        return False
    return None


def _public_owned_file(owned_file: dict | None) -> dict | None:
    """An owned-file row without its absolute path.

    The detail page shows where a rom was filed AS — the filename —
    plus the size and hash that prove the copy; the server's directory
    layout is not the client's business.
    """
    if owned_file is None:
        return None
    return {
        "id": owned_file.get("id"),
        "rom_id": owned_file.get("rom_id"),
        "filename": Path(str(owned_file.get("path") or "")).name or None,
        "size": owned_file.get("size"),
        "sha1": owned_file.get("sha1"),
        "imported_at": owned_file.get("imported_at"),
    }


def register_routes(bp):
    from .addons import register_addons

    register_addons(bp)
    @bp.route("/library", methods=["GET"])
    @signed_in
    def games_library():
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        cap = current_games_rating_cap()
        req_page = max(1, _int_arg("page", 1))
        per_page = max(1, min(200, _int_arg("per_page", 48)))
        if cap is None:
            page = library.library_page(
                query=(request.args.get("q") or "").strip(),
                system=request.args.get("system") or None,
                owned=_owned_arg(),
                page=req_page,
                per_page=per_page,
            )
        else:
            all_page = library.library_page(
                query=(request.args.get("q") or "").strip(),
                system=request.args.get("system") or None,
                owned=_owned_arg(),
                page=1,
                per_page=200,
            )
            allowed_items = [
                it for it in all_page["items"] if game_rating_allowed(it.get("age_rating"), cap)
            ]
            total = len(allowed_items)
            pages = (total + per_page - 1) // per_page if total else 0
            start = (req_page - 1) * per_page
            page = {
                "items": allowed_items[start : start + per_page],
                "total": total,
                "page": req_page,
                "per_page": per_page,
                "pages": pages,
            }
        for item in page["items"]:
            item["boxart_url"] = art_url(item.pop("boxart_path", None)) or item.get("cover_url")
        return jsonify(page)

    @bp.route("/library/<int:game_id>", methods=["GET"])
    @signed_in
    def games_library_detail(game_id: int):
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        detail = library.game_detail(game_id)
        if detail is None:
            return jsonify({"error": "game not found"}), 404
        cap = current_games_rating_cap()
        if cap is not None:
            age_rating = (detail.get("metadata") or {}).get("age_rating")
            if not game_rating_allowed(age_rating, cap):
                return jsonify({"error": "game not found"}), 404
        for art in detail["art"]:
            art["url"] = art_url(art.pop("local_path", None))
        for rom in detail["roms"]:
            rom["owned_file"] = _public_owned_file(rom.get("owned_file"))
        boxart = next((a for a in detail["art"] if a["kind"] == "boxart"), None)
        detail["boxart_url"] = boxart["url"] if boxart else None
        return jsonify(detail)

    @bp.route("/title/<system>/<title_id>", methods=["GET"])
    @signed_in
    def games_title_detail(system: str, title_id: str):
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        try:
            detail = library.title_detail(system, title_id)
        except Exception:
            logger.exception("games title detail failed for %s/%s", system, title_id)
            return jsonify({"error": "title lookup failed"}), 500
        if detail is None:
            return jsonify({"error": "game not found"}), 404
        cap = current_games_rating_cap()
        if cap is not None and not game_rating_allowed(detail.get("age_rating"), cap):
            return jsonify({"error": "game not found"}), 404
        for art in detail.get("art") or []:
            art["url"] = art_url(art.pop("local_path", None))
        for rom in detail.get("roms") or []:
            rom["owned_file"] = _public_owned_file(rom.get("owned_file"))
        boxart = next((a for a in (detail.get("art") or []) if a.get("kind") == "boxart"), None)
        detail["boxart_url"] = boxart["url"] if boxart else detail.get("cover_url")
        return jsonify(detail)

    @bp.route("/search", methods=["GET"])
    @signed_in
    def games_search():
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        q = (request.args.get("q") or "").strip()
        include_igdb = (request.args.get("include_igdb") or "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if not q:
            empty_payload: dict = {"results": [], "query": ""}
            if include_igdb:
                empty_payload["igdb_results"] = []
            return jsonify(empty_payload)
        system = request.args.get("system") or None
        try:
            results = library.search_catalog(q, system)
        except Exception:
            logger.exception("games catalog search failed for %r", q)
            return jsonify({"error": "catalog search failed"}), 500
        cap = current_games_rating_cap()
        if cap is not None:
            results = [h for h in results if game_rating_allowed(h.get("age_rating"), cap)]
        for hit in results:
            hit["boxart_url"] = art_url(hit.pop("boxart_path", None)) or hit.get("cover_url")
        payload: dict = {"results": results, "query": q}
        if include_igdb:
            try:
                igdb_out = library.search_igdb(q, system)
            except Exception as exc:
                logger.exception("games IGDB search failed for %r", q)
                igdb_out = {"results": [], "configured": True, "error": str(exc)}
            igdb_hits = igdb_out["results"]
            if cap is not None:
                igdb_hits = [
                    h for h in igdb_hits if game_rating_allowed(h.get("age_rating"), cap)
                ]
            payload["igdb_results"] = igdb_hits
            payload["igdb_configured"] = igdb_out["configured"]
            payload["igdb_error"] = igdb_out["error"]
            try:
                payload["companies"] = library.search_companies(q, limit=8)
            except Exception:
                logger.debug("games company search skipped for %r", q)
                payload["companies"] = []
            served: list[str] = []
            if results:
                served.append("DAT Catalog")
            if igdb_out["configured"]:
                served.append("IGDB")
            payload["served_by"] = served
        return jsonify(payload)

    @bp.route("/search/files", methods=["POST"])
    @signed_in
    def games_search_files():
        from . import (
            games_access_gate,
            get_games_library,
            json_object_body,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body, error = json_object_body()
        if error is not None:
            return error
        refused = _may_pick_releases()
        if refused is not None:
            return refused
        q = (body.get("query") or body.get("q") or "").strip()
        if not q:
            return jsonify({"error": "query is required"}), 400
        system = (body.get("system") or "snes").strip().lower()
        raw_sources = body.get("sources")
        sources = (
            [str(s).strip().lower() for s in raw_sources if isinstance(s, str)]
            if isinstance(raw_sources, list)
            else None
        )
        try:
            game_id = int(body["game_id"]) if body.get("game_id") is not None else None
        except (TypeError, ValueError):
            game_id = None
        try:
            result = library.search_files(q, system=system, sources=sources, game_id=game_id)
        except Exception:
            logger.exception("games file search failed for %r (%s)", q, system)
            return jsonify({"error": "file search failed"}), 500
        return jsonify(result)

    @bp.route("/browse", methods=["GET"])
    @signed_in
    def games_browse_console():
        from . import (
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        system = (request.args.get("system") or "snes").strip().lower()
        limit = max(1, min(48, _int_arg("limit", 24)))
        data = library.browse_console(system, limit=limit)
        cap = current_games_rating_cap()
        if cap is not None:
            data["results"] = [
                h for h in data["results"] if game_rating_allowed(h.get("age_rating"), cap)
            ]
        return jsonify(data)

    @bp.route("/console/<system>", methods=["GET"])
    @signed_in
    def games_console_hub(system: str):
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        limit = max(1, min(48, _int_arg("limit", 36)))
        try:
            hub = library.console_hub(system, limit=limit)
        except Exception:
            logger.exception("games console hub failed for %r", system)
            return jsonify({"error": "console lookup failed"}), 500
        if hub is None:
            return jsonify({"error": f"unknown console: {system}"}), 404

        cap = current_games_rating_cap()
        if cap is not None:
            hub["games"] = [
                g for g in hub["games"] if game_rating_allowed(g.get("age_rating"), cap)
            ]
            hub["owned_items"] = [
                it for it in hub["owned_items"] if game_rating_allowed(it.get("age_rating"), cap)
            ]
            hub["catalog_items"] = [
                it for it in hub["catalog_items"] if game_rating_allowed(it.get("age_rating"), cap)
            ]
            genre_counts: dict[str, int] = {}
            for g in hub["games"]:
                for genre in g.get("genres") or []:
                    genre_counts[genre] = genre_counts.get(genre, 0) + 1
            hub["genres"] = [
                {"name": name, "count": cnt}
                for name, cnt in sorted(genre_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ]

        for item in hub["owned_items"]:
            item["boxart_url"] = art_url(item.pop("boxart_path", None))
        for item in hub["catalog_items"]:
            item["boxart_url"] = art_url(item.pop("boxart_path", None))
        return jsonify(hub)

    @bp.route("/search/grab", methods=["POST"])
    @signed_in
    def games_search_grab():
        from . import (
            games_access_gate,
            get_games_library,
            json_object_body,
            setup_gate,
        )
        from .downloads import public_download

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body, error = json_object_body()
        if error is not None:
            return error
        refused = _may_pick_releases()
        if refused is not None:
            return refused
        ref_key = (body.get("ref_key") or "").strip()
        if not ref_key:
            return jsonify({"error": "ref_key is required"}), 400
        system = (body.get("system") or "snes").strip().lower()
        title = (body.get("title") or "").strip()
        raw_gid = body.get("game_id")
        game_id = int(raw_gid) if isinstance(raw_gid, int) or (isinstance(raw_gid, str) and raw_gid.isdigit()) else None
        raw_igdb = body.get("igdb_id")
        igdb_id = (
            int(raw_igdb)
            if isinstance(raw_igdb, int) or (isinstance(raw_igdb, str) and raw_igdb.isdigit())
            else None
        )
        raw_rating = body.get("rating")
        rating = float(raw_rating) if isinstance(raw_rating, (int, float)) else None
        raw_genres = body.get("genres")
        genres = (
            [str(g).strip() for g in raw_genres if str(g).strip()]
            if isinstance(raw_genres, list)
            else None
        )
        metadata = {
            "igdb_id": igdb_id,
            "cover_url": (body.get("cover_url") or "").strip() or None,
            "release_date": (body.get("release_date") or body.get("release_year") or "").strip() or None,
            "developer": (body.get("developer") or "").strip() or None,
            "publisher": (body.get("publisher") or "").strip() or None,
            "summary": (body.get("summary") or "").strip() or None,
            "rating": rating,
            "genres": genres,
        }
        try:
            res = library.grab_file_candidate(
                ref_key,
                system=system,
                title=title,
                game_id=game_id,
                metadata=metadata,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception:
            logger.exception("games direct grab failed for %r", ref_key)
            return jsonify({"error": "grab failed"}), 500
        if res.get("download"):
            from core.games.download_monitor import ensure_started

            ensure_started(wake=True)
            res["download"] = public_download(res["download"])
        return jsonify(res)

    @bp.route("/favorites/<int:game_id>", methods=["POST"])
    @device_playback
    @signed_in
    def games_favorite(game_id: int):
        """this profile's star on a game: {on}"""
        from flask import g

        from . import games_access_gate, get_games_library, json_object_body

        denied = games_access_gate()
        if denied is not None:
            return denied
        body, error = json_object_body()
        if error is not None:
            body = {}
        pid = int(getattr(g, "profile_id", 1) or 1)
        on = bool(body.get("on", True))
        if not get_games_library().db.set_favorite(pid, game_id, on):
            return jsonify({"error": "no such game"}), 404
        return jsonify({"success": True, "favorite": on})

    @bp.route("/library/<int:game_id>/remove", methods=["POST"])
    @admin_only
    def games_library_remove(game_id: int):
        """admin: take an owned game out of the library. {delete_files}: also
        delete its files (and a disc set's .m3u). saves are kept"""
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            body = {}
        try:
            res = get_games_library().remove_from_library(game_id, delete_files=bool(body.get("delete_files")))
        except ValueError:
            return jsonify({"error": "no such game"}), 404
        except RuntimeError as err:
            return jsonify({"error": str(err)}), 409
        return jsonify({"success": True, **res})

    @bp.route("/library/<int:game_id>/redownload", methods=["POST"])
    @admin_only
    def games_library_redownload(game_id: int):
        """admin: delete the game's files and get a fresh verified copy"""
        from . import get_games_library, setup_gate
        from .downloads import public_download

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        try:
            res = library.redownload(game_id)
        except ValueError:
            return jsonify({"error": "no such game"}), 404
        except RuntimeError as err:
            return jsonify({"error": str(err)}), 409
        if res.get("download"):
            from core.games.download_monitor import ensure_started

            ensure_started(wake=True)
            res["download"] = public_download(res["download"])
        return jsonify({"success": True, **res})

    @bp.route("/title/wishlist", methods=["POST"])
    @signed_in
    def games_title_wishlist():
        from . import (
            games_access_gate,
            get_games_library,
            json_object_body,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body, error = json_object_body()
        if error is not None:
            return error
        name = (body.get("name") or "").strip()
        if not name:
            return jsonify({"error": "name is required"}), 400
        system = (body.get("system") or "retro").strip().lower()
        raw_iid = body.get("igdb_id")
        igdb_id = int(raw_iid) if isinstance(raw_iid, int) or (isinstance(raw_iid, str) and raw_iid.isdigit()) else None
        # games.get: Auto-approve wishlists it, Require approval files a
        # request for an admin or moderator, Requests off refuses
        from api.helpers import media_asks_first, media_download_error

        if media_asks_first("games.get"):
            from core.requests.media import file_game_request
            from core.profile_context import get_current_profile_id

            rid, why = file_game_request(get_current_profile_id(), {
                "name": name, "system": system, "system_name": body.get("system_name"),
                "igdb_id": igdb_id, "cover_url": body.get("cover_url"),
                "region_preference": body.get("region_preference"), "year": body.get("year")})
            if not rid and why != "already":
                return jsonify({"error": "Couldn't save the request"}), 500
            return jsonify({"requested": True, "already": why == "already", "request_id": rid,
                            "wishlisted": False})
        refused = media_download_error("games.get")
        if refused is not None:
            return refused
        try:
            res = library.wishlist_title(
                name=name,
                system=system,
                igdb_id=igdb_id,
                cover_url=body.get("cover_url") or None,
                search_now=bool(body.get("search_now")),
                region_preference=body.get("region_preference") or None,
                upgrade_policy=str(body.get("upgrade_policy") or "verified_and_chd"),
            )
        except Exception:
            logger.exception("games title wishlist failed for %r", name)
            return jsonify({"error": "could not wishlist title"}), 500
        return jsonify(res)

    @bp.route("/company/<path:company_ref>", methods=["GET"])
    @signed_in
    def games_company_detail(company_ref: str):
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        limit = max(1, min(100, _int_arg("limit", 60)))
        try:
            payload = library.company_detail(company_ref, limit=limit)
        except Exception:
            logger.exception("games company detail failed for %r", company_ref)
            return jsonify({"error": "company lookup failed"}), 500
        if payload is None:
            return jsonify({"error": "company not found"}), 404
        cap = current_games_rating_cap()
        if cap is not None:
            payload["games"] = [
                g for g in payload["games"] if game_rating_allowed(g.get("age_rating"), cap)
            ]
        for g in payload["games"]:
            boxart = art_url(g.pop("boxart_path", None))
            if boxart:
                g["cover_url"] = boxart
        return jsonify(payload)

    @bp.route("/player/catalog", methods=["GET"])
    @device_playback
    @signed_in
    def games_player_catalog():
        from core.profile_context import get_current_profile_id

        from . import (
            art_url,
            continue_art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
        )
        from .sessions import public_session

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        try:
            pid = int(get_current_profile_id() or 1)
            # one read per profile at a time: every tab asking at once joins
            # it instead of reading its own (#2816). a copy each, the rest of
            # this edits it
            payload = copy.deepcopy(_catalog_builds.lead_or_join(
                pid, lambda: library.player_catalog(profile_id=pid), _CATALOG_WAIT_SECONDS))
        except StillBuilding:
            return jsonify({"success": False, "error": "busy",
                            "message": "SoulSync is still reading the games library, try again in a few seconds."}
                           ), 503, {"Retry-After": "5"}
        except Exception:
            logger.exception("games player catalog failed")
            return jsonify({"error": "player catalog failed"}), 500

        cap = current_games_rating_cap()
        if cap is not None:
            allowed_games = [
                g for g in payload["games"] if game_rating_allowed(g.get("age_rating"), cap)
            ]
            allowed_ids = {int(g["id"]) for g in allowed_games}
            payload["games"] = allowed_games
            payload["continue_playing"] = [
                item
                for item in payload["continue_playing"]
                if int(item["game_id"]) in allowed_ids
            ]

            def _session_allowed(sess: dict) -> bool:
                gid = sess.get("game_id")
                if gid is None:
                    return False
                if int(gid) in allowed_ids:
                    return True
                meta = library.game_metadata(int(gid))
                return game_rating_allowed((meta or {}).get("age_rating"), cap)

            payload["live_sessions"] = [
                public_session(s)
                for s in payload["live_sessions"]
                if _session_allowed(s)
            ]
            sys_counts: dict[str, dict] = {}
            for g in allowed_games:
                entry = sys_counts.setdefault(
                    g["system"],
                    {"code": g["system"], "name": g["system_name"], "owned_games": 0},
                )
                entry["owned_games"] += 1
            payload["systems"] = sorted(
                sys_counts.values(), key=lambda x: (-x["owned_games"], x["name"])
            )
            payload["readiness"]["owned_games"] = len(allowed_games)
            payload["readiness"]["systems_count"] = len(payload["systems"])
        else:
            payload["live_sessions"] = [
                public_session(s) for s in payload["live_sessions"]
            ]

        cover_by_id: dict[int, str | None] = {}
        for g in payload["games"]:
            boxart = art_url(g.pop("boxart_path", None)) or g.get("cover_url")
            backdrop = art_url(g.pop("backdrop_path", None)) or boxart
            g["boxart_url"] = boxart
            g["backdrop_url"] = backdrop
            cover_by_id[int(g["id"])] = boxart

        for item in payload["continue_playing"]:
            resolved = continue_art_url(item)
            item["boxart_url"] = resolved or cover_by_id.get(int(item["game_id"]))

        return jsonify(payload)
