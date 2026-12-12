"""Games action endpoints: import + enrichment runs.

  POST /api/games/import            {folder, system} -> import report
  POST /api/games/enrich            {system?, force?} -> catalog counts
  POST /api/games/enrich/<game_id>  -> one game's enrichment outcome

These mutate the library or spend the user's metadata-service quota,
so they are admin-only, the posture the other sides use for management
surfaces (api/video's access table; core.profile_context.admin_only).

Import names its system outright: there is no auto-detection (a scan
matches against ONE system's DAT), so a missing/empty system is a 400
asking for one — never a silent default to some system the user did
not pick. Bodies must be JSON objects when present; anything else is
a 400, not a 500 from a .get() on a list.
"""

from __future__ import annotations

from flask import jsonify

from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.actions")


def register_routes(bp):
    @bp.route("/import", methods=["POST"])
    @admin_only
    def games_import():
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        folder = (body.get("folder") or "").strip()
        if not folder:
            return jsonify({"error": "a folder to import from is required"}), 400
        system = (body.get("system") or "").strip()
        if not system:
            return jsonify({
                "error": "a system is required — pick the system these roms belong to"
            }), 400
        try:
            report = get_games_library().run_import(folder, system)
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        except Exception:
            logger.exception("games import failed for %r", folder)
            return jsonify({"error": "import failed"}), 500
        return jsonify(report)

    @bp.route("/enrich", methods=["POST"])
    @admin_only
    def games_enrich_catalog():
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        try:
            counts = get_games_library().enrich_catalog(
                body.get("system") or None, force=bool(body.get("force"))
            )
        except Exception:
            logger.exception("games catalog enrichment failed")
            return jsonify({"error": "enrichment failed"}), 500
        return jsonify(counts)

    @bp.route("/enrich/<int:game_id>", methods=["POST"])
    @admin_only
    def games_enrich_game(game_id: int):
        from . import get_games_library

        try:
            outcome = get_games_library().enrich_game(game_id)
        except ValueError:
            return jsonify({"error": "game not found"}), 404
        except Exception:
            logger.exception("games enrichment failed for game %s", game_id)
            return jsonify({"error": "enrichment failed"}), 500
        return jsonify(outcome)
