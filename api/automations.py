"""Automation endpoints - lifted from web_server.py.

the /api/automations family (list/create/update/group/bulk/delete/
duplicate/toggle/run/progress/history/blocks/test-notify), the master
pause switch, and /api/scripts for the run-script block's dropdown.
route bodies were already thin handlers over core/automation/api.py -
now the thin handlers live out here too.

bodies byte-identical; only the decorator changed. automation_engine is
injected as the object itself: it is bound once at boot (engine or
None), never rebound, and the wiring runs after that binding.
"""

import json
import os
from datetime import datetime

from flask import Blueprint, jsonify, request, session

from core.automation import api as _auto_api
from core.automation import blocks as _auto_blocks
from core.automation import signals as _auto_signals
from core.automation import progress as _auto_progress
from core.automation import access as _auto_access
from core.notify import vault as _vault
from core.profile_context import admin_only, get_current_profile_id, is_admin_request
from core.permissions import can, enforcing, refusal, requires_any
from utils.logging_config import get_logger

logger = get_logger("api.automations")

# injected by configure()
get_database = None
config_manager = None
docker_resolve_path = None
automation_engine = None


def configure(*, get_database_, config_manager_, docker_resolve_path_,
              automation_engine_):
    global get_database, config_manager, docker_resolve_path, automation_engine
    get_database = get_database_
    config_manager = config_manager_
    docker_resolve_path = docker_resolve_path_
    automation_engine = automation_engine_


bp = Blueprint('automations', __name__)

# who reaches these routes (#2166 follow-up 23): a member with "Their own
# automations", or one with Playlist sync, whose auto-sync schedules
# (owned_by "auto_sync", the sync page's board) live here too. each route
# then holds every row to the permission it needs (_row_refused), so playlist
# sync alone reaches the auto-sync schedules and nothing else, and turning
# playlist sync off takes them away even from someone with automations.
_ROUTE_PERMS = ("automations.personal", "music.playlist_sync")


def _row_refused(row):
    """a 403 when the caller lacks the permission this row (or create /
    update body) needs (core.automation.access.permission_for), else None.
    admins pass; a bare app without profiles (unit tests) has no opinion."""
    if is_admin_request() or not enforcing():
        return None
    perm = _auto_access.permission_for(row)
    return None if can(None, perm) else refusal(perm)


def _rows_refused(automation_ids):
    database = get_database()
    for automation_id in automation_ids or []:
        try:
            row = database.get_automation(int(automation_id))
        except (TypeError, ValueError):
            continue
        refused = _row_refused(row) if row else None
        if refused:
            return refused
    return None


def _visible(rows):
    """the rows the caller may work with: all of them for an admin or with
    both rows on, only the auto-sync schedules with playlist sync alone."""
    if is_admin_request() or not enforcing() or not isinstance(rows, list):
        return rows
    return [r for r in rows if not isinstance(r, dict) or _row_refused(r) is None]


def _of_sides_on(rows):
    """the rows of the sides this server runs. an automation of a side that's
    off never runs (automation_engine.feature_paused), and showing it with a
    next run says it does (#2973). they're all back with the side."""
    from core import sides, ui_features
    if not isinstance(rows, list) or not sides.off_sides():
        return rows
    return [r for r in rows if not sides.is_off(ui_features.feature_for_automation(r) or 'music')]


def _refused(automation_ids, check):
    """A 403 when this caller may not do `check` to one of these automations
    (core/automation/access.py), else None."""
    if is_admin_request():
        return None
    pid = get_current_profile_id()
    database = get_database()
    for automation_id in automation_ids:
        try:
            automation = database.get_automation(int(automation_id))
        except (TypeError, ValueError):
            continue
        if not check(automation, pid, False):
            return jsonify({"error": _auto_access.DENIED}), 403
    return None


def _script_refused(data):
    if _auto_access.uses_run_script(data) and not is_admin_request():
        return jsonify({"error": _auto_access.SCRIPT_DENIED}), 403
    return None


# the fields that decide what an automation does (and whose it is): a member
# changing any of them must end up with a personal automation (S4)
_DOING_FIELDS = ("action_type", "then_actions", "notify_type", "owned_by")


def _not_personal(message):
    return jsonify({"success": False, "error": "not_allowed", "permission": "automations.personal",
                    "message": message}), 403


def _personal_refused(row):
    """a member's automation is personal (core.permissions
    PERSONAL_AUTOMATION_ACTIONS, notes only); an admin's is anything."""
    if is_admin_request():
        return None
    reason = _auto_access.personal_refusal(row)
    return _not_personal(reason) if reason else None


def _owner_refused(data):
    reason = _auto_access.owner_refusal(data, is_admin_request())
    return _not_personal(reason) if reason else None


@bp.route('/api/automations', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def list_automations():
    """List all automations for the current profile."""
    try:
        profile_id = session.get('profile_id', 1)
        return jsonify(_of_sides_on(_visible(_auto_api.list_automations(get_database(), profile_id))))
    except Exception as e:
        logger.error(f"Error listing automations: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/master', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def get_automations_master():
    """The per-side global pause state ({music: bool, video: bool, games: bool}).
    It gates whether ANY automation runs on that side — individual enabled
    flags are untouched, so un-pausing restores exactly what the user had."""
    try:
        from core.automation_engine import AutomationEngine
        return jsonify({side: (automation_engine.master_enabled(side) if automation_engine
                               else AutomationEngine.MASTER_DEFAULTS[side])
                        for side in ('music', 'video', 'games')})
    except Exception as e:
        logger.error(f"Error reading automations master state: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/master', methods=['POST'])
@admin_only
def set_automations_master():
    """Flip one side's global automation pause. Body: {side, enabled}.
    Admin-only — it silences every automation on a side, not just yours."""
    try:
        data = request.get_json(silent=True) or {}
        side = (data.get('side') or '').strip().lower()
        if side not in ('music', 'video', 'games'):
            return jsonify({"success": False, "error": "side must be music, video, or games"}), 400
        if automation_engine is None:
            return jsonify({"success": False, "error": "Automation engine unavailable"}), 503
        enabled = bool(data.get('enabled'))
        automation_engine.set_master_enabled(side, enabled)   # persists to the engine DB
        logger.info("Automations master for %s side set to %s", side, 'ON' if enabled else 'PAUSED')
        return jsonify({"success": True, "side": side, "enabled": enabled})
    except Exception as e:
        logger.error(f"Error setting automations master state: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@bp.route('/api/automations', methods=['POST'])
@requires_any(*_ROUTE_PERMS)
def create_automation():
    """Create a new automation."""
    try:
        profile_id = session.get('profile_id', 1)
        data = request.get_json(silent=True)
        refused = (_script_refused(data) or _owner_refused(data) or _row_refused(data)
                   or _personal_refused(data))
        if refused:
            return refused
        body, status = _auto_api.create_automation(get_database(), automation_engine, profile_id, request.get_json())
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error creating automation: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/<int:automation_id>', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def get_automation(automation_id):
    """Get a single automation."""
    try:
        refused = _refused([automation_id], _auto_access.may_read) or _rows_refused([automation_id])
        if refused:
            return refused
        auto = _auto_api.get_automation(get_database(), automation_id)
        if auto is None:
            return jsonify({"error": "Automation not found"}), 404
        return jsonify(auto)
    except Exception as e:
        logger.error(f"Error getting automation: {e}")
        return jsonify({"error": str(e)}), 500

@bp.route('/api/automations/<int:automation_id>', methods=['PUT'])
@requires_any(*_ROUTE_PERMS)
def update_automation_endpoint(automation_id):
    """Update an automation."""
    try:
        data = request.get_json(silent=True)
        refused = (_refused([automation_id], _auto_access.may_change) or _rows_refused([automation_id])
                   or _script_refused(data) or _owner_refused(data))
        if not refused and isinstance(data, dict) and any(k in data for k in _DOING_FIELDS):
            after = _auto_access.merged(get_database().get_automation(automation_id), data)
            # moving a row in or out of auto-sync needs the permission it lands under too
            refused = _row_refused(after) or _personal_refused(after)
        if refused:
            return refused
        body, status = _auto_api.update_automation(get_database(), automation_engine, automation_id, request.get_json())
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error updating automation: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/group', methods=['PUT'])
@requires_any(*_ROUTE_PERMS)
def batch_update_automation_group():
    """Batch update group_name for multiple automations."""
    try:
        data = request.get_json()
        refused = (_refused(data.get('automation_ids', []), _auto_access.may_change)
                   or _rows_refused(data.get('automation_ids', [])))
        if refused:
            return refused
        body, status = _auto_api.batch_update_group(get_database(), data.get('automation_ids', []), data.get('group_name'))
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error batch updating automation group: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/bulk-toggle', methods=['POST'])
@requires_any(*_ROUTE_PERMS)
def bulk_toggle_automations():
    """Bulk enable/disable multiple automations."""
    try:
        data = request.get_json()
        refused = (_refused(data.get('automation_ids', []), _auto_access.may_change)
                   or _rows_refused(data.get('automation_ids', [])))
        if refused:
            return refused
        body, status = _auto_api.bulk_toggle(get_database(), automation_engine,
                                              data.get('automation_ids', []), data.get('enabled', True))
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error bulk toggling automations: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/<int:automation_id>', methods=['DELETE'])
@requires_any(*_ROUTE_PERMS)
def delete_automation_endpoint(automation_id):
    """Delete an automation. System automations cannot be deleted."""
    try:
        refused = _refused([automation_id], _auto_access.may_change) or _rows_refused([automation_id])
        if refused:
            return refused
        body, status = _auto_api.delete_automation(get_database(), automation_engine, automation_id)
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error deleting automation: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/<int:automation_id>/duplicate', methods=['POST'])
@requires_any(*_ROUTE_PERMS)
def duplicate_automation_endpoint(automation_id):
    """Duplicate an automation. System automations cannot be duplicated."""
    try:
        profile_id = session.get('profile_id', 1)
        refused = _refused([automation_id], _auto_access.may_read) or _rows_refused([automation_id])
        if refused:
            return refused
        source = get_database().get_automation(automation_id) or {}
        try:
            then_actions = json.loads(source.get("then_actions") or "[]")
        except (TypeError, ValueError):
            then_actions = []
        refused = _script_refused({"action_type": source.get("action_type"),
                                   "notify_type": source.get("notify_type"),
                                   "then_actions": then_actions}) or _personal_refused(source)
        if refused:
            return refused
        body, status = _auto_api.duplicate_automation(get_database(), automation_engine, profile_id, automation_id)
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error duplicating automation: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/<int:automation_id>/toggle', methods=['POST'])
@requires_any(*_ROUTE_PERMS)
def toggle_automation_endpoint(automation_id):
    """Toggle an automation's enabled state."""
    try:
        refused = _refused([automation_id], _auto_access.may_change) or _rows_refused([automation_id])
        if refused:
            return refused
        # the state the page wants, so a retry after a slow answer can't flip it back (#2582)
        want = (request.get_json(silent=True) or {}).get('enabled')
        body, status = _auto_api.toggle_automation(get_database(), automation_engine, automation_id,
                                                   want if isinstance(want, bool) else None)
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error toggling automation: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/<int:automation_id>/run', methods=['POST'])
@requires_any(*_ROUTE_PERMS)
def run_automation_endpoint(automation_id):
    """Manually trigger an automation."""
    try:
        refused = _refused([automation_id], _auto_access.may_run) or _rows_refused([automation_id])
        if not refused and not is_admin_request():
            row = get_database().get_automation(automation_id)
            refused = _personal_refused(row) if row else None
        if refused:
            return refused
        body, status = _auto_api.run_automation(automation_engine, automation_id, get_current_profile_id())
        return jsonify(body), status
    except Exception as e:
        logger.error(f"Error running automation: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/progress', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def get_automation_progress():
    """Get current progress state for all running/recently finished automations.
    a member sees their own automations' runs only, never the system's (#2170)."""
    try:
        running = _auto_progress.get_running_progress()
        return jsonify(_auto_progress.visible_to(running, get_current_profile_id(), is_admin_request()))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/activity', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def get_automations_activity():
    """The last 24 hours by automation and the last week by day, for one side."""
    try:
        raw_side = (request.args.get('side') or '').strip().lower()
        side = raw_side if raw_side in ('video', 'games') else 'music'
        profile_id = session.get('profile_id', 1)
        return jsonify(_auto_api.get_activity(get_database(), profile_id, side=side))
    except Exception as e:
        logger.error(f"Error getting automation activity: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/<int:automation_id>/history', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def get_automation_history(automation_id):
    """Get run history for a specific automation."""
    refused = _refused([automation_id], _auto_access.may_read) or _rows_refused([automation_id])
    if refused:
        return refused
    try:
        limit = request.args.get('limit', 50, type=int)
        offset = request.args.get('offset', 0, type=int)
        return jsonify(_auto_api.get_history(get_database(), automation_id, limit=limit, offset=offset))
    except Exception as e:
        logger.error(f"Error getting automation history: {e}")
        return jsonify({"error": str(e)}), 500


def _collect_known_signals():
    """Collect all signal names used across automations (for autocomplete)."""
    return _auto_signals.collect_known_signals(get_database())

@bp.route('/api/scripts', methods=['GET'])
@admin_only
def list_available_scripts():
    """List executable scripts in the scripts directory."""
    try:
        scripts_dir = docker_resolve_path(config_manager.get('scripts.path', './scripts'))
        if not scripts_dir or not os.path.isdir(scripts_dir):
            return jsonify({'scripts': []})

        allowed_ext = {'.sh', '.py', '.bat', '.ps1', '.rb', '.pl', '.js'}
        scripts = []
        for fname in sorted(os.listdir(scripts_dir)):
            ext = os.path.splitext(fname)[1].lower()
            fpath = os.path.join(scripts_dir, fname)
            if os.path.isfile(fpath) and (ext in allowed_ext or os.access(fpath, os.X_OK)):
                scripts.append({
                    'name': fname,
                    'extension': ext,
                    'size': os.path.getsize(fpath),
                })
        return jsonify({'scripts': scripts})
    except Exception as e:
        return jsonify({'scripts': [], 'error': str(e)})


@bp.route('/api/automations/blocks', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def get_automation_blocks():
    """Return available block types for the automation builder sidebar.

    Music builder only — video-only blocks (scope='video') are filtered out
    so the music builder never offers a video action. The video side fetches
    its own scope via /api/video/automations/blocks."""
    scoped = _auto_blocks.blocks_for_scope('music')
    scoped['known_signals'] = _collect_known_signals()
    return jsonify(scoped)

@bp.route('/api/automations/test-notify', methods=['POST'])
@admin_only
def test_automation_notify():
    """Fire ONE notification step with sample variables — the builder's Test
    button. Sends for real (that's the point: prove the webhook/token works)
    but against sample data, without running any automation."""
    try:
        if automation_engine is None:
            return jsonify({'success': False, 'error': 'Automation engine not running'}), 400
        data = request.get_json(silent=True) or {}
        ntype = str(data.get('type') or '')
        config = data.get('config') or {}
        variables = {
            'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'name': 'Test Automation',
            'run_count': '1',
            'status': 'completed',
            'artist': 'Test Artist', 'title': 'Test Track', 'album': 'Test Album',
            'kind': 'movie', 'quality': '1080p', 'error': 'sample error text',
            'releases': 'Test Release', 'releases_typed': 'Test Release (Single)', 'release_type': 'Single',
            # soulsync's own icon, somewhere the other end can open it
            'image_url': 'https://raw.githubusercontent.com/Nezreka/SoulSync/main/webui/static/pwa-icon-512.png',
        }
        senders = {
            'discord_webhook': automation_engine._send_discord_notification,
            'pushbullet': automation_engine._send_pushbullet_notification,
            'telegram': automation_engine._send_telegram_notification,
            'ntfy': automation_engine._send_ntfy_notification,
            'gotify': automation_engine._send_gotify_notification,
            'webhook': automation_engine._send_webhook,
        }
        sender = senders.get(ntype)
        if sender is None:
            return jsonify({'success': False, 'error': f'Cannot test {ntype or "this step"}'}), 400
        # a saved step comes back masked: test with the secret it stands for
        if isinstance(config, dict) and any(_vault.is_masked(v) for v in config.values()):
            stored = []
            try:
                aid = int(data.get('automation_id') or 0)
            except (TypeError, ValueError):
                aid = 0
            if aid:
                stored = _auto_api._stored_steps(get_database().get_automation(aid))
            try:
                config = _vault.restore_steps([{'type': ntype, 'config': config}], stored)[0]['config']
            except _vault.MaskedSecretLost as e:
                return jsonify({'success': False, 'error': str(e)}), 200
        sender(config, variables)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 200


@bp.route('/api/automations/outbox', methods=['GET'])
@requires_any(*_ROUTE_PERMS)
def get_notification_outbox():
    """the notes that didn't go out on one side: waiting to retry and dead,
    with the reason. an admin sees everyone's, a member their own."""
    try:
        from core.notify.outbox import get_outbox
        raw_side = (request.args.get('side') or '').strip().lower()
        side = raw_side if raw_side in ('video', 'games') else 'music'
        who = None if is_admin_request() else get_current_profile_id()
        return jsonify(get_outbox().problems(side, profile_id=who))
    except Exception as e:
        logger.error(f"Error reading the notification outbox: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/automations/outbox/<int:note_id>/replay', methods=['POST'])
@admin_only
def replay_notification(note_id):
    """send a dead (or waiting) note again, with fresh tries"""
    try:
        from core.notify.outbox import get_outbox
        if not get_outbox().replay(note_id):
            return jsonify({"success": False,
                            "error": "That note can't be replayed (already sent, or gone)."}), 404
        return jsonify({"success": True})
    except Exception as e:
        logger.error(f"Error replaying note {note_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


def create_blueprint() -> Blueprint:
    return bp
