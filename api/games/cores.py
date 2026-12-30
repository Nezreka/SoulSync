"""Games cores manager, BIOS checklist, LRPS2 spike, overrides, permissions, controllers & P5 clients."""

from __future__ import annotations

from flask import jsonify, request

from core.games.core_versions import CoreInUse
from core.permissions import signed_in
from core.profile_context import admin_only, get_current_profile_id
from core.security.step_up import recent_auth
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
        from . import get_games_library

        lib = get_games_library()
        try:
            # libretro's own build and nothing else: a file from anywhere else is
            # an upload, which asks for the admin's password first
            core = lib.cores.install_core(core_id)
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
        try:
            removed = lib.cores.remove_core(core_id)
        except CoreInUse as exc:
            return jsonify({"error": str(exc)}), 409
        if not removed:
            return jsonify({"error": "core not installed"}), 404
        return jsonify({"removed": True, "core_id": core_id})

    # ── versions of one core, side by side (core/games/core_versions.py) ──

    def _core(core_id: str):
        from core.games.cores import get_core_spec

        from . import get_games_library

        spec = get_core_spec(core_id)
        return get_games_library().cores, spec

    def _versions(manager, spec):
        from core.games import core_versions as V

        return jsonify({"core_id": spec.core_id, "display_name": spec.display_name,
                        "versions": V.view(manager, spec.core_id), "job": V.job(spec.core_id)})

    @bp.route("/cores/<core_id>/versions", methods=["GET"])
    @admin_only
    def games_core_versions(core_id: str):
        manager, spec = _core(core_id)
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        return _versions(manager, spec)

    @bp.route("/cores/<core_id>/releases", methods=["GET"])
    @admin_only
    def games_core_releases(core_id: str):
        """the RetroArch releases an older build can be had from"""
        from core.games import core_versions as V

        manager, spec = _core(core_id)
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        try:
            return jsonify({"releases": V.releases(manager._http)})
        except Exception:
            logger.warning("couldn't list the core releases", exc_info=True)
            return jsonify({"error": "Couldn't reach libretro's download server."}), 502

    @bp.route("/cores/<core_id>/versions", methods=["POST"])
    @admin_only
    def games_core_version_add(core_id: str):
        """{release: "1.22.2"}: that release's build of this core, beside the
        ones here. a big download, so it runs on: GET versions has its job"""
        from core.games import core_versions as V

        from . import json_object_body

        manager, spec = _core(core_id)
        body, err = json_object_body()
        if err is not None:
            return err
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        return jsonify({"job": V.start_release(manager, spec, str(body.get("release") or ""))}), 202

    @bp.route("/cores/<core_id>/versions/upload", methods=["POST"])
    @admin_only
    @recent_auth
    def games_core_version_upload(core_id: str):
        """a core file the admin has. it runs on this server with the server's
        rights, so it asks for the admin's password again first"""
        from core.games import core_versions as V

        manager, spec = _core(core_id)
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        sent = request.files.get("file")
        if sent is None or not sent.filename:
            return jsonify({"error": "attach the core's file"}), 400
        if (request.content_length or 0) > V.MAX_UPLOAD:
            return jsonify({"error": "That file is too big."}), 413
        try:
            library = V.checked_library(V.library_in(sent.read(), spec))
            V.add(manager, spec, library, source="file",
                  label=str(request.form.get("label") or "").strip() or f"Your file, {sent.filename}",
                  make_default=False)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return _versions(manager, spec), 201

    @bp.route("/cores/<core_id>/versions/<version_hash>/default", methods=["PUT"])
    @admin_only
    def games_core_version_default(core_id: str, version_hash: str):
        from core.games import core_versions as V

        manager, spec = _core(core_id)
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        try:
            V.set_default(manager, spec, version_hash)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return _versions(manager, spec)

    @bp.route("/cores/<core_id>/versions/<version_hash>", methods=["DELETE"])
    @admin_only
    def games_core_version_remove(core_id: str, version_hash: str):
        from core.games import core_versions as V

        manager, spec = _core(core_id)
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        try:
            V.remove(manager, spec, version_hash)
        except V.CoreInUse as exc:
            return jsonify({"error": str(exc), "code": "in_use"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return _versions(manager, spec)

    # ── an emulator's own settings ──

    def _listed(manager, spec, version_hash=None):
        """(settings the core lists, what SoulSync picks by itself). a version
        is asked for itself: they don't all have the same ones"""
        from core.games import core_versions as V
        from core.games.core_options import describe_options, overrides_for

        path = None
        if version_hash:
            held = V.one(manager, version_hash, spec.core_id)
            path = held["installed_path"] if held else None
        if path is None:
            installed = manager.get_installed_core(spec.core_id)
            if installed is None:
                return None, {}
            path = installed["installed_path"]
        listed = describe_options(path)
        if listed is None:
            return None, {}
        settings = manager.settings
        auto = overrides_for(spec.core_id, {o["key"]: o["values"] for o in listed},
                             stream_height=settings.stream_resolution, enhanced=settings.enhanced_graphics,
                             intro=settings.console_intro)
        return listed, auto

    @bp.route("/cores/<core_id>/settings", methods=["GET"])
    @admin_only
    def games_core_settings(core_id: str):
        """every setting this core has: its values, its own default, what
        SoulSync picks, and what the admin set for the emulator"""
        manager, spec = _core(core_id)
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        listed, auto = _listed(manager, spec, request.args.get("version") or None)
        if listed is None:
            return jsonify({"error": "This emulator's settings can't be read. Install the core and the game host "
                                     "first."}), 409
        return jsonify({"core_id": spec.core_id, "display_name": spec.display_name, "settings": listed,
                        "auto": auto, "saved": manager.core_settings(spec.core_id)})

    @bp.route("/cores/<core_id>/settings", methods=["PUT"])
    @admin_only
    def games_core_settings_save(core_id: str):
        """{settings: {name: value}}: for every game on this emulator"""
        from core.games.core_options import checked

        from . import json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        manager, spec = _core(core_id)
        if spec is None:
            return jsonify({"error": "unknown core"}), 404
        listed, _auto = _listed(manager, spec)
        if listed is None:
            return jsonify({"error": "This emulator's settings can't be read."}), 409
        try:
            manager.save_core_settings(spec.core_id, checked(listed, body.get("settings")))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"saved": manager.core_settings(spec.core_id)})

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
        from core.games import bios_i18n

        from . import get_games_library

        return jsonify(bios_i18n.localize_checklist(get_games_library().bios_checklist()))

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

    def _game_settings(manager, game_id: int, body: dict) -> dict[str, str]:
        """a game's own settings, held to what the core it will run on has"""
        from core.games import core_versions as V
        from core.games.core_options import checked
        from core.games.cores import default_core_for_system, get_core_spec

        before = manager.get_game_override(game_id) or {}
        version = body.get("core_version_hash", before.get("core_version_hash"))
        held = V.one(manager, version) if version else None
        core_id = held["core_id"] if held else body.get("core_id", before.get("core_id"))
        spec = get_core_spec(core_id) if core_id else default_core_for_system(
            str((manager.db.get_game(game_id) or {}).get("system") or ""))
        listed = _listed(manager, spec, version)[0] if spec else None
        if listed is None:
            raise ValueError("This emulator's settings can't be read.")
        return checked(listed, body["core_settings"])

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
            if body.get("core_settings"):
                body["core_settings"] = _game_settings(lib.cores, game_id, body)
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
