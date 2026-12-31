"""how long a song stays in the discovery pool.

the pool grows by a few hundred songs a day and only age ever takes one out,
so the number of days decides how big it gets. every database backup holds
the pool too. ``discover.pool_keep_days`` sets it, a year when unset.
"""

from __future__ import annotations

from typing import Any

POOL_KEEP_DAYS_KEY = "discover.pool_keep_days"
POOL_KEEP_DAYS_DEFAULT = 365
POOL_KEEP_DAYS_RANGE = (30, 3650)


def pool_keep_days(config: Any = None) -> int:
    """the admin's number of days, kept inside the range; 365 when unset or unreadable"""
    try:
        if config is None:
            from core.settings import config_manager as config
        value = int(config.get(POOL_KEEP_DAYS_KEY, POOL_KEEP_DAYS_DEFAULT))
    except Exception:  # noqa: BLE001 - unreadable: the default
        return POOL_KEEP_DAYS_DEFAULT
    low, high = POOL_KEEP_DAYS_RANGE
    return max(low, min(high, value))
