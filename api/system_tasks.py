"""the Tasks view and the outage breakers, admin only.

    GET  /api/system/tasks                           every background worker (core/tasks.py)
    POST /api/system/tasks/clear-stuck               reset a stuck wishlist / watchlist flag
    GET  /api/rate-monitor/outages                   every service's breaker
    POST /api/rate-monitor/outages/<service>/resume  unpause one service by hand
"""

from __future__ import annotations

from typing import Callable, Optional

from flask import Blueprint, jsonify

from core import outage, tasks
from core.profile_context import admin_only
from core.tasks_i18n import task_text as _t
from utils.logging_config import get_logger

logger = get_logger("api.system_tasks")

bp = Blueprint("system_tasks", __name__)

_recover_stuck: Optional[Callable[[], bool]] = None


def configure(*, recover_stuck: Optional[Callable[[], bool]] = None, **getters) -> None:
    """recover_stuck is web_server's check_and_recover_stuck_flags; the rest
    go to core.tasks.configure."""
    global _recover_stuck
    _recover_stuck = recover_stuck
    tasks.configure(**getters)


def create_blueprint() -> Blueprint:
    return bp


@bp.route('/api/system/tasks', methods=['GET'])
@admin_only
def system_tasks():
    try:
        return jsonify({'success': True, **tasks.collect()}), 200
    except Exception as exc:   # noqa: BLE001
        logger.error("tasks view failed: %s", exc)
        return jsonify({'success': False, 'error': str(exc)}), 500


@bp.route('/api/system/tasks/clear-stuck', methods=['POST'])
@admin_only
def clear_stuck():
    if _recover_stuck is None:
        return jsonify({'success': False,
                        'error': _t('validation.notAvailable', 'not available')}), 400
    try:
        cleared = bool(_recover_stuck())
    except Exception as exc:   # noqa: BLE001
        logger.error("clearing stuck flags failed: %s", exc)
        return jsonify({'success': False, 'error': str(exc)}), 500
    return jsonify({'success': True, 'cleared': cleared}), 200


@bp.route('/api/rate-monitor/outages', methods=['GET'])
@admin_only
def outages():
    return jsonify({'services': outage.snapshot_all()}), 200


@bp.route('/api/rate-monitor/outages/<service>/resume', methods=['POST'])
@admin_only
def resume_outage(service: str):
    try:
        was_paused = outage.resume(service)
    except KeyError:
        return jsonify({'success': False,
                        'error': _t('validation.unknownService', 'unknown service: {{service}}',
                                    service=service)}), 404
    return jsonify({'success': True, 'resumed': was_paused,
                    'service': outage.get(service).snapshot()}), 200
