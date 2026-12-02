"""Automation handler: ``refresh_mix_recipes`` action.

Renews the mix recipes (core/personalized/recipes.py) of the profile the
automation runs as, so any trigger can drive them: a time, a weekday, after
a library scan, after a playlist sync. The recipe's own schedule still
renews it too; this is for "renew when X happens".
"""

from __future__ import annotations

from typing import Any, Dict

from core.automation.deps import AutomationDeps
from core.profile_context import get_background_profile, is_admin_profile
from utils.logging_config import get_logger

logger = get_logger("recipes_automation")


def auto_refresh_mix_recipes(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    from core.personalized import recipes as R
    try:
        db = deps.get_database()
        # the automation renews its owner's recipes; only an admin's may name
        # another profile
        owner = int(get_background_profile() or 1)
        asked = config.get('profile_id')
        profile_id = owner
        if asked and int(asked) != owner and is_admin_profile(owner, database=db):
            profile_id = int(asked)
        rows = R.list_recipes(db, profile_id)
        if config.get('recipe_id'):
            rows = [r for r in rows if int(r['id']) == int(config['recipe_id'])]
        renewed, failed = 0, 0
        for row in rows:
            try:
                payload = R.get_or_build(db, profile_id, int(row['id']), force=True)
                renewed += 1 if payload else 0
            except Exception as exc:  # noqa: BLE001 - one recipe never stops the rest
                failed += 1
                logger.warning("recipe %s didn't renew: %s", row.get('id'), exc)
        status = 'error' if failed and not renewed else 'completed'
        return {'status': status, 'renewed': renewed, 'failed': failed, 'profile_id': profile_id}
    except Exception as e:  # noqa: BLE001 - automation handlers must never raise into the engine
        return {'status': 'error', 'error': str(e)}
