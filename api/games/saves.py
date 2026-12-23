"""Games saves, version-tagged states, backups, and Continue Playing API routes (§7)."""

from __future__ import annotations

from flask import jsonify

from core.games.saves import save_kind
from core.permissions import signed_in
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("games_api.saves")


def _profile_id() -> int:
    try:
        return int(get_current_profile_id() or 1)
    except Exception:
        return 1


def _public_sram(rec: dict | None) -> dict | None:
    if rec is None:
        return None
    return {
        "id": rec.get("id"),
        "profile_id": rec.get("profile_id"),
        "game_id": rec.get("game_id"),
        "size": rec.get("size"),
        "sha256": rec.get("sha256"),
        "updated_at": rec.get("updated_at"),
    }


def _public_state(rec: dict) -> dict:
    return {
        "id": rec.get("id"),
        "profile_id": rec.get("profile_id"),
        "game_id": rec.get("game_id"),
        "session_id": rec.get("session_id"),
        "kind": rec.get("kind"),
        "slot": rec.get("slot"),
        "core_id": rec.get("core_id"),
        "core_version_hash": rec.get("core_version_hash"),
        "size": rec.get("size"),
        "label": rec.get("label"),
        "compatible": bool(rec.get("compatible", True)),
        "created_at": rec.get("created_at"),
    }


def _public_backup(rec: dict) -> dict:
    return {
        "id": rec.get("id"),
        "profile_id": rec.get("profile_id"),
        "game_id": rec.get("game_id"),
        "size": rec.get("size"),
        "sha256": rec.get("sha256"),
        "reason": rec.get("reason"),
        "created_at": rec.get("created_at"),
    }


def _owner_scope() -> int | None:
    """whose saves this request may touch: the signed-in profile's, or (for
    an admin) anyone's"""
    from core.profile_context import is_admin_request

    return None if is_admin_request() else _profile_id()


def register_routes(bp):
    @bp.route("/saves/<int:game_id>", methods=["GET"])
    @signed_in
    def games_saves_for_game(game_id: int):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        game = lib.db.get_game(game_id)
        if game is None:
            return jsonify({"error": "game not found"}), 404
        pid = _profile_id()
        sram = lib.saves.get_sram_record(pid, game_id)
        cur_core_id = cur_core_hash = None
        try:
            info = lib.cores.resolve_core_for_game(game_id, game["system"])
            cur_core_id = info["spec"].core_id
            cur_core_hash = info["version_hash"]
        except Exception:
            logger.debug("No installed core for compatibility check on game %s", game_id)
        states = lib.saves.list_states(
            pid, game_id, current_core_id=cur_core_id, current_core_version_hash=cur_core_hash
        )
        backups = lib.saves.list_backups(pid, game_id)
        kind, note = save_kind(str(game["system"]))
        return jsonify({
            "kind": kind,
            "sram": _public_sram(sram),
            "states": [_public_state(s) for s in states],
            "backups": [_public_backup(b) for b in backups],
            "note": note,
        })

    @bp.route("/saves/<int:game_id>/backup", methods=["POST"])
    @signed_in
    def games_save_backup(game_id: int):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        rec = lib.saves.backup_save(_profile_id(), game_id, reason="manual")
        if rec is None:
            return jsonify({"error": "no SRAM save exists yet for this game"}), 404
        return jsonify({"backup": _public_backup(rec)}), 201

    @bp.route("/saves/backups/<int:backup_id>/restore", methods=["POST"])
    @signed_in
    def games_save_backup_restore(backup_id: int):
        from core.games.saves import SaveInUseError

        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        try:
            # your own backups only (an admin may restore anyone's)
            sram = lib.saves.restore_backup(backup_id, profile_id=_owner_scope())
        except SaveInUseError as exc:
            return jsonify({"error": str(exc), "code": "save_in_use"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({"sram": _public_sram(sram)})

    @bp.route("/saves/states/<int:state_id>", methods=["DELETE"])
    @signed_in
    def games_save_state_delete(state_id: int):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        if not lib.saves.delete_state(state_id, profile_id=_owner_scope()):
            return jsonify({"error": "save state not found"}), 404
        return jsonify({"removed": True, "id": state_id})

    @bp.route("/continue-playing", methods=["GET"])
    @signed_in
    def games_continue_playing():
        from . import continue_art_url, get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        items = lib.saves.continue_playing_games(_profile_id())
        for item in items:
            item["boxart_url"] = continue_art_url(item)
        return jsonify({"items": items})
