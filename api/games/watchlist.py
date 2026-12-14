"""Games watchlist API routes (§4) — CRUD, global & per-item scan settings, and targeted scans."""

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
        return jsonify({
            "items": items,
            "global_config": lib.watchlist.get_global_config(),
        })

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
                config=body.get("config") if isinstance(body.get("config"), dict) else None,
            )
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"item": watch}), 201

    @bp.route("/watchlist/<int:watch_id>", methods=["PATCH"])
    @admin_only
    def games_watchlist_update(watch_id: int):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            updated = lib.watchlist.update_watch(watch_id, body)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        if updated is None:
            return jsonify({"error": "watch entry not found"}), 404
        return jsonify({"item": updated})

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

    @bp.route("/watchlist/<int:watch_id>/scan", methods=["POST"])
    @admin_only
    def games_watchlist_scan_one(watch_id: int):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        if lib.watchlist.get_watch(watch_id) is None:
            return jsonify({"error": "watch entry not found"}), 404
        return jsonify(lib.watchlist.scan_and_wishlist(watch_id=watch_id))

    @bp.route("/watchlist/config", methods=["GET"])
    @signed_in
    def games_watchlist_config_get():
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        return jsonify(lib.watchlist.get_global_config())

    @bp.route("/watchlist/config", methods=["PUT"])
    @admin_only
    def games_watchlist_config_save():
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            saved = lib.watchlist.save_global_config(body)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(saved)

    @bp.route("/watchlist/config/reset", methods=["POST"])
    @admin_only
    def games_watchlist_config_reset():
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        reset_count = lib.watchlist.reset_custom_watches()
        return jsonify({
            "reset_count": reset_count,
            "global_config": lib.watchlist.get_global_config(),
        })
