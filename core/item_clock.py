"""how long a background worker has held its current item.

a worker sets self.current_item when it starts an item and clears it (or
moves on) when done. declare the attribute with ItemClock() in the class body
and every set is timed: since when the item is held, when the last one
finished, and how long items take on average. the tasks view reads that to
say "stuck": holding one item far longer than this worker's own normal.

no changes to the workers' code beyond the one line: setting and reading
current_item work as before.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

# how much a new item's time moves the average
_WEIGHT = 0.2


class ItemClock:
    """a data descriptor for current_item."""

    def __set_name__(self, owner, name):
        self.name = name
        self.slot = f"_{name}_value"

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return obj.__dict__.get(self.slot)

    def __set__(self, obj, value):
        d = obj.__dict__
        old = d.get(self.slot)
        d[self.slot] = value
        if value == old:
            return
        now = time.time()
        since = d.get('_item_clock_since')
        if old is not None and since is not None:
            took = max(0.0, now - since)
            avg = d.get('_item_clock_avg')
            d['_item_clock_avg'] = took if avg is None else avg + (took - avg) * _WEIGHT
            d['_item_clock_done_at'] = now
            d['_item_clock_done'] = d.get('_item_clock_done', 0) + 1
        d['_item_clock_since'] = now if value is not None else None


def item_timing(worker: Any) -> Dict[str, Optional[float]]:
    """{since, last_done_at, avg_seconds, done} for a worker with an ItemClock.
    all None for one without."""
    d = getattr(worker, '__dict__', {}) or {}
    return {
        'since': d.get('_item_clock_since'),
        'last_done_at': d.get('_item_clock_done_at'),
        'avg_seconds': d.get('_item_clock_avg'),
        'done': d.get('_item_clock_done', 0),
    }
