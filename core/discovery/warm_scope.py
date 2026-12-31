"""Which profiles the Discover warmer warms, and when it waits (#2614).

The warmer recomputes every Discover shelf as every enabled profile, every 25
minutes. On a family install that is a few profiles and costs little. On a
60-profile install it was 1,140 requests a cycle, 22 minutes of work started
15 seconds after boot, during the library upgrade, while people were using
the app.

* Up to ``ALL_PROFILES_UP_TO`` enabled profiles, all of them are warmed as
  before.
* Above that, the admin profile and the profiles seen recently: a request in
  this process within ``ACTIVE_HOURS``, or a signed-in device seen within
  ``ACTIVE_DAYS``. Everyone else's shelves are computed on their first visit,
  as on a cold start, and then warmed while they keep coming back.
* The sweep never starts while the library upgrade runs, and each request
  waits (up to ``BUSY_WAIT_SECONDS``) while a person's request is in flight.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Iterable, List, Optional

ALL_PROFILES_UP_TO = 8
ACTIVE_HOURS = 72
ACTIVE_DAYS = 14
BUSY_WAIT_SECONDS = 20.0
BUSY_POLL_SECONDS = 0.5

#: a request older than this no longer counts as someone waiting: an audio
#: stream or a long poll stays open for minutes and must not hold the warmer
BUSY_REQUEST_SECONDS = 30.0

_asked: set = set()


def asks_for(paths: Iterable[str]) -> None:
    """the shelves the warmer builds again on every sweep"""
    _asked.update(p if '?' in p else f"{p}?" for p in paths)


def renews(full_path: str) -> bool:
    """does the warmer ask for this one too (flask's request.full_path)"""
    return full_path in _asked


_lock = threading.Lock()
_seen: Dict[int, float] = {}
_in_flight: Dict[int, float] = {}
_next_token = 0


def note_request_start(profile_id: Any, now: Optional[float] = None) -> int:
    """a person's request began (never the warmer's own); returns its token"""
    global _next_token
    now = time.monotonic() if now is None else now
    with _lock:
        _next_token += 1
        token = _next_token
        _in_flight[token] = now
        try:
            if profile_id is not None:
                _seen[int(profile_id)] = time.time()
        except (TypeError, ValueError):
            pass
        return token


def note_request_end(token: Optional[int]) -> None:
    with _lock:
        _in_flight.pop(token, None)


def people_busy(now: Optional[float] = None) -> bool:
    now = time.monotonic() if now is None else now
    with _lock:
        for token, began in list(_in_flight.items()):
            if now - began > 600:
                _in_flight.pop(token, None)  # a request that never told us it ended
        return any(now - began <= BUSY_REQUEST_SECONDS for began in _in_flight.values())


def wait_for_playback(max_wait: float = 60.0, sleep=time.sleep, clock=time.monotonic) -> None:
    """Give a busy player a head start once per sweep, never once per shelf."""
    from core.background_work.governor import SAMPLE_SECONDS, playback_under_pressure
    deadline = clock() + max_wait
    while playback_under_pressure():
        left = deadline - clock()
        if left <= 0:
            return
        sleep(min(left, SAMPLE_SECONDS))


def wait_for_quiet(max_wait: float = BUSY_WAIT_SECONDS, sleep=time.sleep,
                   clock=time.monotonic) -> bool:
    """Wait briefly for foreground requests and playback pressure to subside."""
    from core.background_work.governor import HEAVY, SAMPLE_SECONDS, current_governor
    monitor = current_governor()
    start = clock()
    while True:
        now = clock()
        # A long conversion must not add the full page wait to every shelf.
        # Give it one governor sampling interval between requests.
        if people_busy(now):
            budget = max_wait
        elif monitor and monitor.pressed(HEAVY):
            budget = min(max_wait, SAMPLE_SECONDS)
        else:
            return True
        if now - start >= budget:
            return False
        sleep(BUSY_POLL_SECONDS)


def recently_seen(now: Optional[float] = None) -> set:
    now = time.time() if now is None else now
    cutoff = now - ACTIVE_HOURS * 3600
    with _lock:
        return {pid for pid, at in _seen.items() if at >= cutoff}


def _device_active(db: Any) -> set:
    """profiles with a signed-in device seen in the last ACTIVE_DAYS"""
    try:
        with db._get_connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT owner_id FROM profile_devices "
                "WHERE revoked_at IS NULL AND last_seen > datetime('now', ?)",
                (f"-{int(ACTIVE_DAYS)} days",)).fetchall()
        return {int(r[0]) for r in rows if r[0] is not None}
    except Exception:  # noqa: BLE001 - no table, no signal
        return set()


def profiles_to_warm(profiles: Iterable[Dict[str, Any]], db: Any = None,
                     now: Optional[float] = None) -> List[Dict[str, Any]]:
    enabled = [p for p in profiles if p.get('id') is not None and not p.get('disabled')]
    if len(enabled) <= ALL_PROFILES_UP_TO:
        return enabled
    active = recently_seen(now) | (_device_active(db) if db is not None else set())
    return [p for p in enabled
            if int(p['id']) == 1 or p.get('is_admin') or int(p['id']) in active]


def _reset_for_tests() -> None:
    with _lock:
        _seen.clear()
        _in_flight.clear()
