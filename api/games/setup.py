"""Games setup + settings endpoints.

  GET  /api/games/setup    -> the finish-setup verdict (required IGDB +
                              ScreenScraper setup, docs/design-games.md
                              §3) plus the settings surface's view of the
                              world: credential configured-booleans and
                              the folder values.
  POST /api/games/settings -> write any subset of the settings fields.
  GET  /api/games/service-status      -> what the sidebar's Service Status
                              shows: read from what's saved and on disk.
  POST /api/games/service-status/test -> its test button: really asks IGDB
                              and ScreenScraper, once each.

Credentials are WRITE-ONLY over this API: a POST accepts values, and
every response reports only whether each field is configured. A stored
credential value never leaves the server in a response.
"""

from __future__ import annotations

from flask import jsonify

from core.permissions import signed_in
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.setup")


def _setup_payload(library) -> dict:
    """The setup/settings view: verdict + booleans + folders + DAT state."""
    settings = library.settings
    systems = []
    for system in library.db.list_systems():
        counts = library.db.catalog_counts(system["id"])
        systems.append({
            "code": system["code"],
            "name": system["name"],
            "games": counts["games"],
            "roms": counts["roms"],
        })
    return {
        **library.setup_state(),
        "credentials": settings.credential_flags(),
        "folders": {**settings.folders(), "library_writable": _library_writable(settings.library_folder)},
        "acquisition": settings.acquisition_settings(),
        "play": settings.play_settings(),
        # DATs ship and update with SoulSync — no user setup — so the
        # setup checklist shows the layer as available, with the
        # catalogs it has already brought in.
        "dat": {"available": True, "systems": systems},
    }


def _library_writable(folder):
    """can soulsync file into the library folder: a read-only mount can't (#2743)"""
    import os

    if not folder or not os.path.isdir(folder):
        return False
    from core.onboarding.paths import _is_read_only_mount

    # cheap: this runs on most games page loads, so no test file is written
    return not _is_read_only_mount(folder) and os.access(folder, os.W_OK)


def register_routes(bp):
    @bp.route("/setup", methods=["GET"])
    @signed_in
    def games_setup():
        from . import get_games_library

        return jsonify(_setup_payload(get_games_library()))

    @bp.route("/settings", methods=["POST"])
    @admin_only
    def games_settings_save():
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        library = get_games_library()
        written = library.settings.update(body)
        logger.info("Games settings updated: %s", ", ".join(written) or "nothing")
        return jsonify(_setup_payload(library))

    @bp.route("/service-status", methods=["GET"])
    @admin_only
    def games_service_status():
        from core.games import service_status

        from . import get_games_library

        return jsonify(service_status.snapshot(get_games_library().settings))

    @bp.route("/service-status/test", methods=["POST"])
    @admin_only
    def games_service_status_test():
        from core.games import service_status

        from . import get_games_library

        return jsonify(service_status.check(get_games_library().enrichment))
