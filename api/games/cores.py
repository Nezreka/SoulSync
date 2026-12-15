"""Games cores manager, BIOS checklist, LRPS2 spike, overrides, permissions, controllers & P5 clients."""

from __future__ import annotations

from flask import jsonify, request

from core.permissions import signed_in
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("games_api.cores")


def _profile_id() -> int:
    try:
        return int(get_current_profile_id() or 1)
    except Exception:
        return 1


def register_routes(bp):
    @bp.route("/cores", methods=["GET"])
    @signed_in
    def games_cores_list():
        from . import get_games_library

        lib = get_games_library()
        return jsonify({"cores": lib.cores.list_cores(system=request.args.get("system") or None)})

    @bp.route("/cores/<core_id>/install", methods=["POST"])
    @admin_only
    def games_core_install(core_id: str):
        from . import get_games_library, json_object_body

        lib = get_games_library()
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            core = lib.cores.install_core(core_id, download_url=body.get("download_url") or None)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.exception("Core install failed for %s", core_id)
            return jsonify({"error": f"core download failed: {exc}"}), 502
        return jsonify({"core": core})

    @bp.route("/cores/<core_id>", methods=["DELETE"])
    @admin_only
    def games_core_remove(core_id: str):
        from . import get_games_library

        lib = get_games_library()
        if not lib.cores.remove_core(core_id):
            return jsonify({"error": "core not installed"}), 404
        return jsonify({"removed": True, "core_id": core_id})

    @bp.route("/host", methods=["GET"])
    @admin_only
    def games_host_status():
        """the game host: installed, where, whether it matches this server's
        source, and whether this server can install it in one click"""
        from core.games import host_install

        return jsonify(host_install.status())

    @bp.route("/host/install", methods=["POST"])
    @admin_only
    def games_host_install():
        """download this server's game host build, check it, put it in place
        (a Windows server; Docker images have it built in)"""
        from core.games import host_install

        if not host_install.supported():
            return jsonify({
                "error": "One-click install is for a Windows server. The Docker image includes the game host.",
                "code": "unsupported",
            }), 400
        try:
            return jsonify(host_install.install())
        except host_install.HostInstallError as exc:
            return jsonify({"error": str(exc), "code": "install_failed"}), 502

    @bp.route("/bios", methods=["GET"])
    @signed_in
    def games_bios_checklist():
        from . import get_games_library

        return jsonify(get_games_library().bios_checklist())

    @bp.route("/bios/upload", methods=["POST"])
    @admin_only
    def games_bios_upload():
        from . import get_games_library

        files = request.files.getlist("files") or request.files.getlist("file")
        if not files:
            return jsonify({"error": "attach one or more BIOS files or .zip archives"}), 400
        uploads: list[tuple[str, bytes]] = []
        for fh in files:
            if not fh or not fh.filename:
                continue
            uploads.append((fh.filename, fh.read()))
        if not uploads:
            return jsonify({"error": "no readable files in upload"}), 400
        try:
            res = get_games_library().upload_bios_files(uploads)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.exception("BIOS upload failed")
            return jsonify({"error": f"BIOS upload failed: {exc}"}), 500
        return jsonify(res)

    @bp.route("/bios/organize", methods=["POST"])
    @admin_only
    def games_bios_organize():
        from . import get_games_library

        try:
            res = get_games_library().organize_bios_folder()
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.exception("BIOS organize failed")
            return jsonify({"error": f"BIOS organize failed: {exc}"}), 500
        return jsonify(res)

    @bp.route("/lrps2-spike", methods=["GET"])
    @signed_in
    def games_lrps2_spike():
        from . import get_games_library

        return jsonify(get_games_library().lrps2_spike())

    @bp.route("/overrides/<int:game_id>", methods=["GET"])
    @signed_in
    def games_override_get(game_id: int):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        return jsonify({"override": lib.cores.get_game_override(game_id)})

    @bp.route("/overrides/<int:game_id>", methods=["POST"])
    @admin_only
    def games_override_set(game_id: int):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            override = lib.cores.set_game_override(game_id, body)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"override": override})

    @bp.route("/permissions/<int:profile_id>", methods=["GET"])
    @signed_in
    def games_permissions_get(profile_id: int):
        from . import get_games_library

        return jsonify({"permissions": get_games_library().sessions.get_permissions(profile_id)})

    @bp.route("/permissions/<int:profile_id>", methods=["POST"])
    @admin_only
    def games_permissions_set(profile_id: int):
        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        perms = get_games_library().sessions.set_permissions(profile_id, body)
        return jsonify({"permissions": perms})

    @bp.route("/controllers", methods=["GET"])
    @signed_in
    def games_controllers_list():
        from . import get_games_library

        return jsonify({"profiles": get_games_library().sessions.list_controller_profiles(_profile_id())})

    @bp.route("/controllers", methods=["POST"])
    @signed_in
    def games_controllers_save():
        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        try:
            saved = get_games_library().sessions.save_controller_profile(
                _profile_id(),
                name=str(body.get("name") or ""),
                system_code=str(body.get("system_code") or "default"),
                mapping=body.get("mapping") if isinstance(body.get("mapping"), dict) else {},
                rumble_enabled=bool(body.get("rumble_enabled", True)),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"profile": saved})

    @bp.route("/clients", methods=["GET"])
    @signed_in
    def games_client_capabilities():
        from . import get_games_library

        kind = request.args.get("client") or None
        caps = get_games_library().client_capabilities(kind)
        if kind:
            return jsonify({"client": caps})
        return jsonify({"clients": caps})
