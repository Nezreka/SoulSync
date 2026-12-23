"""Games library maintenance tools API routes (§4)."""

from __future__ import annotations

from flask import jsonify, request

from core.permissions import signed_in
from core.profile_context import admin_only, is_admin_request
from utils.logging_config import get_logger

logger = get_logger("games_api.tools")


def register_routes(bp):
    @bp.route("/tools/audit", methods=["GET"])
    @signed_in
    def games_tools_audit():
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        verify = (request.args.get("verify") or "").strip().lower() in ("1", "true", "yes")
        if verify and not is_admin_request():
            # it reads every game on the disk, hours of it
            return jsonify({"error": "Only an admin can check every file."}), 403
        return jsonify(lib.audit_library(system=request.args.get("system") or None, verify_hashes=verify))

    @bp.route("/tools/file-check", methods=["GET", "POST", "DELETE"])
    @admin_only
    def games_tools_file_check():
        """reading every file again: POST starts it, GET says how far it is,
        DELETE stops it"""
        from core.games import file_check

        from . import get_games_library, setup_gate

        if request.method == "GET":
            return jsonify(file_check.state())
        if request.method == "DELETE":
            return jsonify(file_check.stop())
        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        return jsonify(file_check.start(lib.db, request.args.get("system") or None)), 202

    @bp.route("/tools/1g1r", methods=["GET"])
    @signed_in
    def games_tools_1g1r():
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        system = (request.args.get("system") or "").strip()
        if not system:
            return jsonify({"error": "system query parameter is required"}), 400
        owned_only = (request.args.get("owned_only") or "").strip().lower() in ("1", "true", "yes")
        try:
            return jsonify(lib.collapse_1g1r(system, owned_only=owned_only))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.route("/tools/duplicates", methods=["GET"])
    @signed_in
    def games_tools_duplicates():
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        return jsonify(lib.find_duplicates(system=request.args.get("system") or None))

    @bp.route("/tools/chdman", methods=["GET"])
    @signed_in
    def games_tools_chdman_status():
        from . import get_games_library

        lib = get_games_library()
        return jsonify(lib.chdman_status())

    @bp.route("/tools/chdman/install", methods=["POST"])
    @admin_only
    def games_tools_chdman_install():
        from . import get_games_library

        lib = get_games_library()
        res = lib.install_chdman()
        return jsonify(res), (200 if res.get("ok") else 400)

    @bp.route("/tools/chd/<int:game_id>", methods=["POST"])
    @admin_only
    def games_tools_chd(game_id: int):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        try:
            res = lib.convert_to_chd(game_id)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(res), (200 if res.get("ok") else 400)

    @bp.route("/tools/migrate", methods=["POST"])
    @admin_only
    def games_tools_migrate():
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        xml_path = (body.get("xml_path") or "").strip()
        system = (body.get("system") or "").strip()
        frontend = (body.get("frontend") or "emulationstation").strip()
        if not xml_path or not system:
            return jsonify({"error": "xml_path and system are required"}), 400
        try:
            res = lib.migrate_frontend(xml_path, system, frontend=frontend)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(res)
