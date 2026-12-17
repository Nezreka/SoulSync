"""profile-visible package status and administrator controls."""

from flask import g, jsonify, request

from core.games.addons import install, listing
from core.permissions import signed_in
from core.profile_context import admin_only


def register_addons(bp):
    from . import current_games_rating_cap, game_rating_allowed, games_access_gate, get_games_library, setup_gate

    def access(game_id):
        library = get_games_library()
        denied = games_access_gate() or setup_gate(library)
        if denied:
            return library, None, denied
        game = library.db.get_game(game_id)
        cap = current_games_rating_cap()
        if not game or (cap is not None and not game_rating_allowed((library.db.get_metadata(game_id) or {}).get("age_rating"), cap)):
            return library, None, (jsonify(error="game not found"), 404)
        return library, game, None

    @bp.route("/<int:game_id>/addons", methods=["GET"])
    @signed_in
    def game_addons(game_id):
        library, game, denied = access(game_id)
        if denied:
            return denied
        return jsonify(**listing(library.db, library.saves.saves_dir, game_id), title_id=game.get("title_id"), can_manage=bool(getattr(g, "is_admin", False)))

    @bp.route("/<int:game_id>/addons/search", methods=["POST"])
    @admin_only
    def find_addons(game_id):
        library, game, denied = access(game_id)
        if denied:
            return denied
        try:
            return jsonify(library.search_files(game["name"], game_id=game_id, addons=True))
        except ValueError as exc:
            return jsonify(error=str(exc)), 400

    @bp.route("/<int:game_id>/addons/install", methods=["POST"])
    @bp.route("/<int:game_id>/addons/<int:addon_id>", methods=["DELETE"])
    @admin_only
    def manage_addons(game_id, addon_id=None):
        library, game, denied = access(game_id)
        if denied:
            return denied
        remove = request.method == "DELETE"
        if not remove:
            body = request.get_json(silent=True) if request.data else {}
            if not isinstance(body, dict) or ("addon_id" in body and type(body["addon_id"]) is not int):
                return jsonify(error="invalid addon_id"), 400
            addon_id = body.get("addon_id")
        try:
            install(library.db, library.saves.saves_dir, game_id, library.cores, library.settings, addon_id=addon_id, remove=remove)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(listing(library.db, library.saves.saves_dir, game_id))
