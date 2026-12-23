"""Automation handler: ``refresh_smart_playlists`` action.

Checks the playlists that fill themselves of the profile the automation runs
as, or with ``all_profiles`` (the built-in hourly one, an admin's) everybody's:
smart playlists against the library (core/playlists/smart.py), and mixes kept
as a playlist whose day has come (core/personalized/recipe_playlist.py). Each
is filled as its owner.
"""

from __future__ import annotations

from typing import Any, Dict

from core.automation.deps import AutomationDeps
from core.profile_context import get_background_profile, is_admin_profile
from utils.logging_config import get_logger

logger = get_logger("smart_playlists_automation")


def auto_refresh_smart_playlists(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    from core.personalized import recipe_playlist
    from core.playlists import smart
    try:
        db = deps.get_database()
        owner = int(get_background_profile() or 1)
        everyone = bool(config.get('all_profiles')) and is_admin_profile(owner, database=db)
        whose = None if everyone else owner
        got = smart.refresh_all(db, profile_id=whose)
        mixes = recipe_playlist.refresh_due(db, whose)
        for k, n in mixes.items():
            got[k] += n
        broken = got['failed'] and not got['checked']
        out = {'status': 'error' if broken else 'completed', 'checked': got['checked'],
               'changed': got['changed'], 'failed': got['failed']}
        if got['waiting']:
            out['reason'] = 'Your library is still being read for the first time'
        return out
    except Exception as e:  # noqa: BLE001 - automation handlers must never raise into the engine
        return {'status': 'error', 'error': str(e)}
