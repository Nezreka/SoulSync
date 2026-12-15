"""Games automation builder support (isolated /api/games routes).

Mirrors api/video/automations.py: the automation ENGINE is app-wide (shared
with music and video), while the builder block palette is scoped to games +
generic blocks via ``core.automation.blocks.blocks_for_scope('games')``.
"""

from __future__ import annotations

from flask import jsonify

from core.permissions import requires_any
from utils.logging_config import get_logger

logger = get_logger("games_api.automations")


def register_routes(bp):
    @bp.route("/automations/blocks", methods=["GET"])
    # the same builder as /api/automations/blocks, scoped to games: the same gate
    @requires_any("automations.personal", "music.playlist_sync")
    def games_automation_blocks():
        from core.automation.blocks import blocks_for_scope

        return jsonify(blocks_for_scope("games"))
