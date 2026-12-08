"""download cooldowns for streaming sources (#2414).

    GET  /api/downloads/cooldowns                  each cooled source: until when, how many wait
    POST /api/downloads/waiting/<id>/cancel        take one waiting track out of its queue

the setting itself is ``download_source.cooldown_minutes`` and saves with the
rest of the settings page. the waiting tracks also show as rows on the
Downloads page (core/downloads/status.py).
"""

from __future__ import annotations

from flask import Blueprint, jsonify

from core.downloads import source_cooldown, source_waits
from core.permissions import requires
from core.profile_context import get_current_profile_id, is_admin_request
from utils.logging_config import get_logger

logger = get_logger("api.source_cooldowns")

bp = Blueprint("source_cooldowns", __name__)


def create_blueprint() -> Blueprint:
    return bp


@bp.route('/api/downloads/cooldowns', methods=['GET'])
@requires("music.downloads")
def cooldowns():
    try:
        sources = source_cooldown.snapshot()
    except Exception as exc:  # noqa: BLE001
        logger.error("cooldown status failed: %s", exc)
        return jsonify({'success': False, 'error': str(exc)}), 500
    return jsonify({'success': True, 'sources': sources,
                    'waiting': sum(s['waiting'] + s['running'] for s in sources)}), 200


@bp.route('/api/downloads/waiting/<int:wait_id>/cancel', methods=['POST'])
@requires("music.downloads")
def cancel_waiting(wait_id: int):
    ok, why = source_waits.cancel(wait_id, profile_id=get_current_profile_id(),
                                  admin=is_admin_request())
    if not ok:
        return jsonify({'success': False, 'error': why}), 409
    return jsonify({'success': True}), 200
