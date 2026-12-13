"""Games watchlist API routes (§4)."""

from __future__ import annotations

from flask import jsonify, request

from core.permissions import signed_in
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.watchlist")


def register_routes(bp):
    @bp.route("/watchlist", methods=["GET"])
    @signed_in
    def games_watchlist_list():
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        items = lib.watchlist.list_watches(
            kind=request.args.get("kind") or None,
            system_code=request.args.get("system") or None,
        )
        return jsonify({"items": items})

    @bp.route("/watchlist", methods=["POST"])
    @admin_only
    def games_watchlist_add():
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            watch = lib.watchlist.add_watch(
                kind=str(body.get("kind") or ""),
                target=str(body.get("target") or ""),
                system_code=body.get("system") or body.get("system_code") or None,
                game_id=int(body["game_id"]) if body.get("game_id") is not None else None,
                region_preference=body.get("region_preference") or None,
                auto_wishlist=bool(body.get("auto_wishlist", True)),
            )
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"item": watch}), 201

    @bp.route("/watchlist/<int:watch_id>", methods=["DELETE"])
    @admin_only
    def games_watchlist_delete(watch_id: int):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        if not lib.watchlist.remove_watch(watch_id):
            return jsonify({"error": "watch entry not found"}), 404
        return jsonify({"removed": True, "id": watch_id})

    @bp.route("/watchlist/scan", methods=["POST"])
    @admin_only
    def games_watchlist_scan():
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        return jsonify(lib.scan_watchlist(system=body.get("system") or None))
