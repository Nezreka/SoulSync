"""Every profile's mirrored playlists in one admin automation (#2378).

"Process all mirrored playlists" works on the automation owner's mirrors
(#1411). An admin can also tick "...for every profile": one scheduled run
then covers each profile's mirrors too, each one refreshed and synced as its
own owner.

What another profile's owner decided stays decided:

- a disabled profile and the guest profile are left out;
- a profile with its own "all mirrored playlists" automation (pipeline,
  refresh or sync, on or paused) runs on its own schedule, so it's left out;
- a playlist with its own schedule keeps it, and a playlist whose schedule
  its owner paused stays manual: both are left out.

The owner's own mirrors run exactly as "all" does today.

The check is on the server: the automation's stored owner must be an admin,
else the flag is ignored and the run covers the owner's own mirrors. The
owner is read from the automation row, not the run's profile, so an admin
pressing Run on a member's automation doesn't widen it.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

# automations that cover a profile's mirrored playlists
MIRRORED_ACTIONS = ('playlist_pipeline', 'refresh_mirrored', 'sync_playlist')


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _action_config(row: Dict[str, Any]) -> Dict[str, Any]:
    raw = row.get('action_config')
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or '{}')
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def all_profiles_owner(db: Any, config: Dict[str, Any]) -> Optional[int]:
    """The admin who owns this run when it may reach every profile, else None.

    Needs ``all`` and ``all_profiles`` set, a real automation behind the run,
    and that automation's owner to be an admin right now (a demoted owner's
    automation falls back to their own mirrors)."""
    if not (config.get('all') and config.get('all_profiles')):
        return None
    automation_id = _int(config.get('_automation_id'))
    if automation_id is None:
        return None
    try:
        row = db.get_automation(automation_id)
    except Exception:  # noqa: BLE001 - unreadable owner: stay on the owner's own
        return None
    if not row:
        return None
    owner = 1 if row.get('is_system') else (_int(row.get('profile_id')) or 1)
    from core.profile_context import is_admin_profile
    return owner if is_admin_profile(owner, database=db) else None


def _scheduled(automations: List[Dict[str, Any]], automation_id: Any):
    """(playlist ids with their own automation -> enabled, profile ids with
    their own "all" automation)"""
    own_id = _int(automation_id)
    per_playlist: Dict[int, bool] = {}
    profiles_with_all: set = set()
    for row in automations:
        if row.get('action_type') not in MIRRORED_ACTIONS:
            continue
        if own_id is not None and _int(row.get('id')) == own_id:
            continue
        cfg = _action_config(row)
        if cfg.get('all'):
            if not row.get('is_system'):
                pid = _int(row.get('profile_id'))
                if pid is not None:
                    profiles_with_all.add(pid)
            continue
        target = _int(cfg.get('mirrored_playlist_id') or cfg.get('playlist_id'))
        if target is not None:
            # an enabled one anywhere wins over a paused one
            per_playlist[target] = per_playlist.get(target, False) or bool(row.get('enabled'))
    return per_playlist, profiles_with_all


def profile_groups(db: Any, owner_id: int, automation_id: Any = None) -> List[Dict[str, Any]]:
    """One group per profile, the owner first, then the rest by id.

    Each group: ``profile_id``, ``name``, ``playlists`` (what this run
    takes), ``left_out`` (``[(playlist name, reason)]``), and ``skipped``
    (a reason the whole profile sits this run out, else None)."""
    from core import guest

    try:
        automations = db.get_all_automations() or []
    except Exception:  # noqa: BLE001 - unreadable schedules: take nobody else's
        automations = None
    per_playlist, profiles_with_all = _scheduled(automations or [], automation_id)
    guests = guest.guest_ids(db)

    profiles = sorted(db.get_all_profiles() or [], key=lambda p: _int(p.get('id')) or 0)
    owner = next((p for p in profiles if _int(p.get('id')) == owner_id), None)
    groups: List[Dict[str, Any]] = [{
        'profile_id': owner_id,
        'name': (owner or {}).get('name') or f'Profile {owner_id}',
        'playlists': db.get_mirrored_playlists(owner_id) or [],
        'left_out': [],
        'skipped': None,
    }]
    for profile in profiles:
        pid = _int(profile.get('id'))
        if pid is None or pid == owner_id:
            continue
        group = {'profile_id': pid, 'name': profile.get('name') or f'Profile {pid}',
                 'playlists': [], 'left_out': [], 'skipped': None}
        groups.append(group)
        if profile.get('disabled'):
            group['skipped'] = 'profile disabled'
            continue
        if profile.get('is_guest') or pid in guests:
            group['skipped'] = 'guest profile'
            continue
        if automations is None:
            group['skipped'] = "couldn't read its schedules"
            continue
        if pid in profiles_with_all:
            group['skipped'] = 'has its own all-playlists automation'
            continue
        for pl in db.get_mirrored_playlists(pid) or []:
            plid = _int(pl.get('id'))
            name = pl.get('name') or f'Playlist {plid}'
            if plid in per_playlist:
                group['left_out'].append(
                    (name, 'its own schedule' if per_playlist[plid] else 'auto sync paused'))
                continue
            group['playlists'].append(pl)
    return groups


__all__ = ['MIRRORED_ACTIONS', 'all_profiles_owner', 'profile_groups']
