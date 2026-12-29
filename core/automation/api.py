"""Automation REST API helpers.

CRUD + run + progress + history logic for /api/automations/* routes.
Each function takes the deps it needs (database, automation_engine,
profile_id) so the route layer is left as pure HTTP shuffling.

Out of scope:
- /api/automations/blocks — static JSON + one call into signals.py;
  stays inline in web_server.py for now.
- /api/test/automation — touches scan manager + media clients +
  config_manager; stays inline.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from core.automation.migrate_repair_jobs import mirror_automation_toggle
from core.automation.reason_i18n import localize_reason, localize_result
from core.notify import vault

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Hydration helpers — convert raw DB rows to API-friendly dicts
# ---------------------------------------------------------------------------

_JSON_FIELDS = ('trigger_config', 'action_config', 'notify_config', 'last_result')
_JSON_DEFAULT_DICT = {'trigger_config', 'action_config', 'notify_config'}


def _hydrate_automation(auto: dict) -> dict:
    """Parse JSON columns and backfill `then_actions` from legacy notify_*."""
    for field in _JSON_FIELDS:
        try:
            auto[field] = json.loads(auto[field]) if isinstance(auto[field], str) else auto[field]
        except (json.JSONDecodeError, TypeError):
            auto[field] = {} if field in _JSON_DEFAULT_DICT else None

    try:
        raw = auto.get('then_actions')
        auto['then_actions'] = json.loads(raw or '[]') if isinstance(raw, str) else (raw or [])
    except (json.JSONDecodeError, TypeError):
        auto['then_actions'] = []

    if not auto['then_actions'] and auto.get('notify_type'):
        auto['then_actions'] = [{
            'type': auto['notify_type'],
            'config': auto.get('notify_config', {}),
        }]
    # a skipped run's reason is read by the page; the DB keeps the English and
    # the payload speaks the request's language (core/automation/reason_i18n.py)
    if isinstance(auto.get('last_result'), dict):
        auto['last_result'] = localize_result(auto['last_result'])
    # webhook urls, tokens and header values leave the server masked. saving
    # the mask back keeps what was there (_secure_steps)
    auto['then_actions'] = vault.mask_steps(auto['then_actions'])
    if auto.get('notify_type') and isinstance(auto.get('notify_config'), dict):
        auto['notify_config'] = vault.mask_config(auto['notify_type'], auto['notify_config'])
    return auto


def _stored_steps(auto: Optional[dict]) -> list:
    """the steps an automation has saved, legacy notify_config included,
    for matching masked values against"""
    if not auto:
        return []
    steps = vault.decrypt_steps(auto.get('then_actions'))
    if auto.get('notify_type'):
        try:
            legacy = json.loads(auto.get('notify_config') or '{}')
        except (TypeError, ValueError):
            legacy = {}
        steps = steps + vault.decrypt_steps([{'type': auto['notify_type'], 'config': legacy}])
    return steps


def _secure_steps(then_actions: Any, stored: list) -> list:
    """steps as they get saved: a masked value swapped back for the secret
    it stands for, then every secret encrypted. raises MaskedSecretLost."""
    if not isinstance(then_actions, list):
        return then_actions
    return vault.encrypt_steps(vault.restore_steps(then_actions, stored))


# ---------------------------------------------------------------------------
# Signal cycle detection
# ---------------------------------------------------------------------------

def _has_signal_concern(trigger_type: str, then_actions: list[dict]) -> bool:
    return trigger_type == 'signal_received' or any(
        t.get('type') == 'fire_signal' for t in then_actions
    )


def _check_create_cycle(
    automation_engine,
    database,
    profile_id: int,
    trigger_type: str,
    trigger_config_json: str,
    then_actions_json: str,
    then_actions: list[dict],
) -> Optional[str]:
    """Return cycle path string if creating this automation would loop, else None."""
    if not automation_engine or not _has_signal_concern(trigger_type, then_actions):
        return None
    all_autos = database.get_automations(profile_id)
    test_auto = {
        'trigger_type': trigger_type,
        'trigger_config': trigger_config_json,
        'then_actions': then_actions_json,
        'enabled': True,
    }
    all_autos.append(test_auto)
    cycle = automation_engine.detect_signal_cycles(all_autos)
    if cycle:
        return ' → '.join(cycle)
    return None


def _check_update_cycle(
    automation_engine,
    database,
    automation_id: int,
    data: dict,
) -> Optional[str]:
    """Return cycle path string if updating this automation would loop, else None."""
    if not automation_engine:
        return None
    trigger_type = data.get('trigger_type', '')
    then_actions = data.get('then_actions', [])
    if not _has_signal_concern(trigger_type, then_actions):
        return None

    all_autos = database.get_all_automations()
    test_autos = []
    for a in all_autos:
        if a['id'] == automation_id:
            merged = dict(a)
            if 'trigger_type' in data:
                merged['trigger_type'] = data['trigger_type']
            if 'trigger_config' in data:
                merged['trigger_config'] = json.dumps(data['trigger_config'])
            if 'then_actions' in data:
                merged['then_actions'] = json.dumps(data['then_actions'])
            merged['enabled'] = True
            test_autos.append(merged)
        else:
            test_autos.append(a)
    cycle = automation_engine.detect_signal_cycles(test_autos)
    if cycle:
        return ' → '.join(cycle)
    return None


# ---------------------------------------------------------------------------
# CRUD helpers — return (response_dict, http_status)
# ---------------------------------------------------------------------------

def list_automations(database, profile_id: int) -> list[dict]:
    """All automations for the profile, with JSON columns parsed."""
    automations = database.get_automations(profile_id)
    return _attach_playlists([_hydrate_automation(a) for a in automations], database)


def _playlist_id(auto: dict) -> Optional[int]:
    if auto.get('action_type') != 'playlist_pipeline':
        return None
    raw = str((auto.get('action_config') or {}).get('playlist_id') or '').strip()
    return int(raw) if raw.isdigit() else None


def _attach_playlists(automations: list[dict], database) -> list[dict]:
    """``playlist`` (name + cover) on each automation that syncs one playlist,
    so the page can show the playlist instead of a clock."""
    wanted = {pid for pid in map(_playlist_id, automations) if pid is not None}
    reader = getattr(database, 'get_mirrored_playlist_art', None)
    if not wanted or reader is None:
        return automations
    try:
        art = reader(wanted) or {}
    except Exception as exc:  # noqa: BLE001 - art is decoration, the list is not
        logger.debug("automation playlist art not attached: %s", exc)
        return automations
    for auto in automations:
        hit = art.get(_playlist_id(auto))
        if hit:
            auto['playlist'] = hit
    return automations


def _side_of(auto: dict) -> str:
    owner = auto.get('owned_by')
    if owner in ('video', 'games'):
        return owner
    action = str(auto.get('action_type') or '')
    if action.startswith('video_'):
        return 'video'
    if action.startswith('games_'):
        return 'games'
    return 'music'


ACTIVITY_DAYS = 7


def get_activity(database, profile_id: int, *, side: str = 'music', now=None) -> dict:
    """The last 24 hours by automation, and the last week by day.

    Scoped the way the list is: this profile's automations and the system
    ones, on one side of the app. ``recent`` leads with trouble."""
    from datetime import datetime, timedelta, timezone
    now = now or datetime.now(timezone.utc)
    wanted_side = side if side in ('video', 'games') else 'music'
    mine = {int(a['id']): a for a in database.get_automations(profile_id)
            if _side_of(a) == wanted_side}
    recent, day_rows = database.get_automation_activity(
        (now - timedelta(hours=24)).isoformat(),
        (now - timedelta(days=ACTIVITY_DAYS)).isoformat())
    out = []
    for row in recent:
        auto = mine.get(row['automation_id'])
        if auto is None:
            continue
        out.append({**row, 'name': auto.get('name') or '', 'action_type': auto.get('action_type'),
                    'avg_seconds': round(row['avg_seconds'], 1)})
    out.sort(key=lambda r: (-r['failed'], -r['runs'], r['name'].lower()))
    days: dict = {}
    for automation_id, day, status, count in day_rows:
        if automation_id not in mine:
            continue
        bucket = days.setdefault(day, {'day': day, 'completed': 0, 'failed': 0, 'skipped': 0})
        key = 'failed' if status == 'error' else 'skipped' if status == 'skipped' else 'completed'
        bucket[key] += count
    totals = {'runs': sum(r['runs'] for r in out), 'failed': sum(r['failed'] for r in out),
              'skipped': sum(r['skipped'] for r in out)}
    return {'recent': out, 'days': [days[d] for d in sorted(days)], 'totals': totals,
            'window_hours': 24, 'history_days': ACTIVITY_DAYS}


def get_automation(database, automation_id: int) -> Optional[dict]:
    """One automation, hydrated. Returns None if not found."""
    auto = database.get_automation(automation_id)
    if not auto:
        return None
    return _hydrate_automation(auto)


def create_automation(
    database,
    automation_engine,
    profile_id: int,
    data: dict,
) -> tuple[dict, int]:
    """Create + schedule an automation. Returns (response_body, http_status)."""
    name = (data.get('name') or '').strip()
    if not name:
        return {'error': 'Name is required'}, 400

    trigger_type = data.get('trigger_type', 'schedule')
    trigger_config = json.dumps(data.get('trigger_config', {}))
    action_type = data.get('action_type', 'process_wishlist')
    action_config = json.dumps(data.get('action_config', {}))
    try:
        then_actions = _secure_steps(data.get('then_actions', []), [])
    except vault.MaskedSecretLost as e:
        return {'error': str(e)}, 400
    then_actions_json = json.dumps(then_actions)

    if then_actions:
        notify_type = then_actions[0].get('type')
        notify_config = json.dumps(then_actions[0].get('config', {}))
    else:
        notify_type = data.get('notify_type') or None
        legacy = vault.encrypt_config(notify_type, data.get('notify_config', {})) if notify_type else {}
        notify_config = json.dumps(legacy) if notify_type else '{}'

    cycle_path = _check_create_cycle(
        automation_engine, database, profile_id,
        trigger_type, trigger_config, then_actions_json, then_actions,
    )
    if cycle_path:
        return {'error': f'Signal cycle detected: {cycle_path}. This would cause an infinite loop.'}, 400

    group_name = data.get('group_name') or None
    owned_by = data.get('owned_by') or None
    auto_id = database.create_automation(
        name, trigger_type, trigger_config, action_type, action_config,
        profile_id, notify_type, notify_config, then_actions_json, group_name,
        owned_by=owned_by,
    )
    if auto_id is None:
        return {'error': 'Failed to create automation'}, 500

    if automation_engine:
        automation_engine.schedule_automation(auto_id)
    return {'success': True, 'id': auto_id}, 200


def update_automation(
    database,
    automation_engine,
    automation_id: int,
    data: dict,
) -> tuple[dict, int]:
    """Update + reschedule an automation. Returns (response_body, http_status)."""
    update_fields: dict[str, Any] = {}
    if 'name' in data:
        update_fields['name'] = data['name'].strip()
    if 'trigger_type' in data:
        update_fields['trigger_type'] = data['trigger_type']
    if 'trigger_config' in data:
        update_fields['trigger_config'] = json.dumps(data['trigger_config'])
    if 'action_type' in data:
        update_fields['action_type'] = data['action_type']
    if 'action_config' in data:
        update_fields['action_config'] = json.dumps(data['action_config'])
    if 'then_actions' in data or 'notify_config' in data:
        stored = _stored_steps(database.get_automation(automation_id))
    if 'then_actions' in data:
        try:
            then_actions = _secure_steps(data['then_actions'], stored)
        except vault.MaskedSecretLost as e:
            return {'error': str(e)}, 400
        update_fields['then_actions'] = json.dumps(then_actions)
        if then_actions:
            update_fields['notify_type'] = then_actions[0].get('type')
            update_fields['notify_config'] = json.dumps(then_actions[0].get('config', {}))
        else:
            update_fields['notify_type'] = None
            update_fields['notify_config'] = '{}'
    elif 'notify_type' in data:
        update_fields['notify_type'] = data['notify_type'] or None
    if 'notify_config' in data and 'then_actions' not in data:
        ntype = data.get('notify_type') or (database.get_automation(automation_id) or {}).get('notify_type')
        try:
            legacy = _secure_steps([{'type': ntype or '', 'config': data['notify_config']}], stored)
        except vault.MaskedSecretLost as e:
            return {'error': str(e)}, 400
        update_fields['notify_config'] = json.dumps(legacy[0]['config'] if legacy else data['notify_config'])
    if 'group_name' in data:
        update_fields['group_name'] = data['group_name'] or None
    if 'owned_by' in data:
        update_fields['owned_by'] = data['owned_by'] or None

    if not update_fields:
        return {'error': 'No fields to update'}, 400

    cycle_path = _check_update_cycle(automation_engine, database, automation_id, data)
    if cycle_path:
        return {'error': f'Signal cycle detected: {cycle_path}. This would cause an infinite loop.'}, 400

    # Schedule-shape changes must invalidate the stored next_run so the
    # scheduler recomputes it; otherwise restart-survival logic keeps the
    # leftover timestamp from the previous interval.
    if {'trigger_type', 'trigger_config'} & update_fields.keys():
        update_fields['next_run'] = None

    success = database.update_automation(automation_id, **update_fields)
    if not success:
        return {'error': 'Automation not found'}, 404

    if automation_engine:
        auto = database.get_automation(automation_id)
        if auto and auto.get('enabled'):
            automation_engine.schedule_automation(automation_id)
        else:
            automation_engine.cancel_automation(automation_id)
    return {'success': True}, 200


def batch_update_group(database, automation_ids: list, group_name: Optional[str]) -> tuple[dict, int]:
    """Move/rename a set of automations into a single group (or ungroup)."""
    if not automation_ids or not isinstance(automation_ids, list):
        return {'error': 'automation_ids must be a non-empty list'}, 400
    try:
        automation_ids = [int(aid) for aid in automation_ids]
    except (ValueError, TypeError):
        return {'error': 'automation_ids must contain integers'}, 400

    updated = database.batch_update_group(automation_ids, group_name)
    return {'success': True, 'updated': updated}, 200


def bulk_toggle(
    database,
    automation_engine,
    automation_ids: list,
    enabled: bool,
) -> tuple[dict, int]:
    """Bulk enable/disable a set of automations + reschedule each affected."""
    if not automation_ids or not isinstance(automation_ids, list):
        return {'error': 'automation_ids must be a non-empty list'}, 400
    try:
        automation_ids = [int(aid) for aid in automation_ids]
    except (ValueError, TypeError):
        return {'error': 'automation_ids must contain integers'}, 400

    updated = database.bulk_set_enabled(automation_ids, bool(enabled))

    if updated > 0:
        for aid in automation_ids:
            mirror_automation_toggle(database, aid)

    if automation_engine and updated > 0:
        for aid in automation_ids:
            auto = database.get_automation(aid)
            if auto:
                if auto.get('enabled'):
                    # H17: schedule_automation takes the integer id, not the
                    # row dict — passing `auto` crashed inside and the timer
                    # stayed silent, so the automation never fired.
                    automation_engine.schedule_automation(aid)
                else:
                    automation_engine.cancel_automation(aid)
    return {'success': True, 'updated': updated}, 200


def delete_automation(database, automation_engine, automation_id: int) -> tuple[dict, int]:
    """Delete an automation. System automations are protected."""
    auto = database.get_automation(automation_id)
    if auto and auto.get('is_system'):
        return {'error': 'System automations cannot be deleted'}, 403
    if automation_engine:
        automation_engine.cancel_automation(automation_id)
    success = database.delete_automation(automation_id)
    if not success:
        return {'error': 'Automation not found'}, 404
    return {'success': True}, 200


def duplicate_automation(
    database,
    automation_engine,
    profile_id: int,
    automation_id: int,
) -> tuple[dict, int]:
    """Duplicate an automation. System automations are protected."""
    auto = database.get_automation(automation_id)
    if not auto:
        return {'error': 'Automation not found'}, 404
    if auto.get('is_system'):
        return {'error': 'System automations cannot be duplicated'}, 403
    new_id = database.create_automation(
        name=f"{auto['name']} (Copy)",
        trigger_type=auto['trigger_type'],
        trigger_config=auto.get('trigger_config', '{}'),
        action_type=auto['action_type'],
        action_config=auto.get('action_config', '{}'),
        profile_id=profile_id,
        notify_type=auto.get('notify_type'),
        notify_config=auto.get('notify_config', '{}'),
        then_actions=auto.get('then_actions', '[]'),
        group_name=auto.get('group_name'),
    )
    if new_id is None:
        return {'error': 'Failed to duplicate automation'}, 500
    if automation_engine:
        automation_engine.schedule_automation(new_id)
    return {'success': True, 'id': new_id}, 200


def toggle_automation(database, automation_engine, automation_id: int,
                      enabled: Optional[bool] = None) -> tuple[dict, int]:
    """Switch an automation on or off (``enabled``; flips without it) +
    reschedule/cancel. Answers with the state it is in now."""
    import sqlite3
    try:
        success = database.toggle_automation(automation_id, enabled)
    except sqlite3.OperationalError as e:
        # busy: nothing changed. said plainly, so the page can re-read the
        # real state instead of a retry flipping it back (#2582)
        logger.warning("automation %s not switched: %s", automation_id, e)
        return {'error': 'The database is busy, the automation was not changed. Try again in a moment.',
                'busy': True}, 503
    if not success:
        return {'error': 'Automation not found'}, 404
    mirror_automation_toggle(database, automation_id)

    auto = database.get_automation(automation_id) or {}
    if automation_engine:
        if auto.get('enabled'):
            automation_engine.schedule_automation(automation_id)
        else:
            automation_engine.cancel_automation(automation_id)
    return {'success': True, 'enabled': bool(auto.get('enabled'))}, 200


def run_automation(automation_engine, automation_id: int, profile_id: int) -> tuple[dict, int]:
    """Manually trigger an automation."""
    if not automation_engine:
        return {'error': 'Automation engine not available'}, 500
    success = automation_engine.run_now(automation_id, profile_id=profile_id)
    if not success:
        return {'error': 'Automation not found'}, 404
    return {'success': True}, 200


def get_history(database, automation_id: int, *, limit: int, offset: int) -> dict:
    """Run-history page for an automation, with log_lines/result_json parsed."""
    data = database.get_automation_run_history(automation_id, limit=limit, offset=offset)
    for entry in data.get('history', []):
        if entry.get('log_lines'):
            try:
                entry['log_lines'] = json.loads(entry['log_lines'])
            except (json.JSONDecodeError, TypeError):
                entry['log_lines'] = []
        else:
            entry['log_lines'] = []
        if entry.get('result_json'):
            try:
                entry['result_json'] = json.loads(entry['result_json'])
            except (json.JSONDecodeError, TypeError):
                pass
        if isinstance(entry.get('result_json'), dict):
            entry['result_json'] = localize_result(entry['result_json'])
        # the row's summary is the same words for a skipped run (the last log
        # line falls back to the reason); the stored text stays English
        if entry.get('status') == 'skipped' and isinstance(entry.get('summary'), str):
            entry['summary'] = localize_reason(entry['summary'])
    data['automation_id'] = automation_id
    return data


def system_automation_for(action_type: str) -> Optional[dict]:
    """The system-seeded automation row for one action type, or None.

    Lives here and not in the caller because the automation store IS the music
    database, and core/video may not import it (pinned by
    ``test_core_video_imports_nothing_from_music``). Automations are shared by
    both sides, so the automation package is the honest owner of the lookup and
    the video side asks it rather than reaching across the wall itself.
    """
    from database.music_database import MusicDatabase
    return MusicDatabase().get_system_automation_by_action(action_type)
