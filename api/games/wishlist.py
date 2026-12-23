"""Games wishlist API endpoints (P2).

  GET    /api/games/wishlist                    -> list wishlisted games
  POST   /api/games/wishlist                    -> add game to wishlist
  PATCH  /api/games/wishlist/<wishlist_id>      -> update monitored/region/upgrade_policy
  DELETE /api/games/wishlist/<wishlist_id>      -> remove from wishlist
  POST   /api/games/wishlist/<wishlist_id>/search -> search & grab one entry now
  POST   /api/games/wishlist/search-all         -> process all monitored entries

Payloads are projected to whitelisted public keys (never server paths or
raw boxart filesystem locations). Reads sit behind ``setup_gate``.
"""

from __future__ import annotations

from flask import jsonify, request

from core.permissions import signed_in
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.wishlist")


def _public_wishlist_item(item: dict) -> dict:
    from . import art_url

    return {
        "id": item.get("id"),
        "game_id": item.get("game_id"),
        "igdb_id": item.get("igdb_id"),
        "game_name": item.get("game_name"),
        "system": item.get("system"),
        "system_name": item.get("system_name"),
        "region": item.get("region"),
        "revision": item.get("revision"),
        "developer": item.get("developer"),
        "publisher": item.get("publisher"),
        "release_date": item.get("release_date"),
        "rating": item.get("rating"),
        "region_preference": item.get("region_preference"),
        "effective_regions": item.get("effective_regions") or [],
        "monitored": bool(item.get("monitored")),
        "upgrade_policy": item.get("upgrade_policy") or "verified_and_chd",
        "upgrade_reason": item.get("upgrade_reason"),
        "status": item.get("status"),
        "owned": bool(item.get("owned")),
        "roms_owned": int(item.get("roms_owned") or 0),
        "roms_total": int(item.get("roms_total") or 0),
        "unverified_count": int(item.get("unverified_count") or 0),
        "active_download": bool(item.get("active_download")),
        "last_searched_at": item.get("last_searched_at"),
        "last_result": item.get("last_result"),
        # its attempt budget and why it stopped, when it did (core/games/acq_guard.py)
        "attempts": int(item.get("grab_count") or 0),
        "stopped_reason": item.get("stopped_reason"),
        "added_at": item.get("added_at"),
        "updated_at": item.get("updated_at"),
        "boxart_url": art_url(item.get("boxart_path")) or item.get("cover_url"),
    }


def _monitored_arg() -> bool | None:
    raw = (request.args.get("monitored") or "").strip().lower()
    if raw in ("1", "true", "yes"):
        return True
    if raw in ("0", "false", "no"):
        return False
    return None


def register_routes(bp):
    @bp.route("/wishlist", methods=["GET"])
    @signed_in
    def games_wishlist_list():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        items = library.list_wishlist(
            system=request.args.get("system") or None,
            status=request.args.get("status") or None,
            monitored=_monitored_arg(),
        )
        return jsonify({
            "items": [_public_wishlist_item(it) for it in items],
            "counts": library.db.wishlist_counts(),
        })

    @bp.route("/wishlist", methods=["POST"])
    @admin_only
    def games_wishlist_add():
        from . import get_games_library, json_object_body, setup_gate
        from .downloads import public_download

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body, error = json_object_body()
        if error is not None:
            return error
        raw_game_id = body.get("game_id")
        try:
            game_id = int(raw_game_id)
        except (TypeError, ValueError):
            return jsonify({"error": "a numeric game_id is required"}), 400
        try:
            item = library.add_wishlist_item(
                game_id,
                region_preference=body.get("region_preference"),
                monitored=bool(body.get("monitored", True)),
                upgrade_policy=str(body.get("upgrade_policy") or "verified_and_chd"),
            )
        except ValueError as err:
            return jsonify({"error": str(err)}), 400

        payload: dict = {"item": _public_wishlist_item(item)}
        if body.get("search_now"):
            res = library.search_wishlist_item(item["id"], force=True)
            if res.get("download"):
                from core.games.download_monitor import ensure_started

                ensure_started(wake=True)
            payload["search"] = {
                "outcome": res.get("outcome"),
                "reason": res.get("reason"),
                "download": public_download(res["download"]) if res.get("download") else None,
            }
            if res.get("wishlist"):
                payload["item"] = _public_wishlist_item(res["wishlist"])
        return jsonify(payload), 201

    @bp.route("/wishlist/<int:wishlist_id>", methods=["PATCH"])
    @admin_only
    def games_wishlist_update(wishlist_id: int):
        from . import get_games_library, json_object_body, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body, error = json_object_body()
        if error is not None:
            return error
        updated = library.update_wishlist_item(wishlist_id, body)
        if updated is None:
            return jsonify({"error": "wishlist entry not found"}), 404
        return jsonify({"item": _public_wishlist_item(updated)})

    @bp.route("/wishlist/<int:wishlist_id>", methods=["DELETE"])
    @admin_only
    def games_wishlist_delete(wishlist_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        removed = library.remove_wishlist_item(wishlist_id)
        if not removed:
            return jsonify({"error": "wishlist entry not found"}), 404
        return jsonify({"removed": True, "id": wishlist_id})

    @bp.route("/wishlist/<int:wishlist_id>/search", methods=["POST"])
    @admin_only
    def games_wishlist_search_one(wishlist_id: int):
        from . import get_games_library, setup_gate
        from .downloads import public_download

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        try:
            res = library.search_wishlist_item(wishlist_id, force=True)
        except ValueError:
            return jsonify({"error": "wishlist entry not found"}), 404
        except Exception:
            logger.exception("games wishlist search failed for %s", wishlist_id)
            return jsonify({"error": "wishlist search failed"}), 500
        if res.get("download"):
            from core.games.download_monitor import ensure_started

            ensure_started(wake=True)
        return jsonify({
            "outcome": res.get("outcome"),
            "reason": res.get("reason"),
            "download": public_download(res["download"]) if res.get("download") else None,
            "item": _public_wishlist_item(res["wishlist"]) if res.get("wishlist") else None,
        })

    @bp.route("/wishlist/search-all", methods=["POST"])
    @admin_only
    def games_wishlist_search_all():
        from . import get_games_library, json_object_body, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body, error = json_object_body()
        if error is not None:
            return error
        system = body.get("system") or None
        if body.get("background"):
            # every source for every missing game: minutes to hours, no page waits that long
            return jsonify(library.acquisition.start_wishlist_run(system=system)), 202
        try:
            summary = library.process_wishlist(system=system)
        except Exception:
            logger.exception("games wishlist search-all failed")
            return jsonify({"error": "wishlist search failed"}), 500
        if summary.get("grabbed"):
            from core.games.download_monitor import ensure_started

            ensure_started(wake=True)
        return jsonify(summary)

    @bp.route("/wishlist/cleanup", methods=["POST"])
    @admin_only
    def games_wishlist_cleanup():
        from . import get_games_library, json_object_body, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body, error = json_object_body()
        if error is not None:
            return error
        summary = library.cleanup_wishlist(
            system=body.get("system") or None,
            remove_not_found=bool(body.get("remove_not_found", False)),
            max_not_found_days=int(body.get("max_not_found_days") or 30),
        )
        return jsonify(summary)

    @bp.route("/wishlist/clear", methods=["DELETE"])
    @admin_only
    def games_wishlist_clear():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        sys_code = (request.args.get("system") or "").strip().lower() or None
        items = library.list_wishlist(system=sys_code)
        removed = 0
        for item in items:
            if library.remove_wishlist_item(int(item["id"])):
                removed += 1
        return jsonify({"removed": removed})
