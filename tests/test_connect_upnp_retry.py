"""the router's port: a missed answer tries again in a minute, not half an hour.

dec 2: a restart's one discovery missed the router, the port stayed shut until
the 30 minute renewal and the app couldn't get in from outside."""

from __future__ import annotations

import logging

from core.connect import upnp as U


class _Router(U.UpnpPortMapper):
    def __init__(self, answers):
        super().__init__(8443, lease_seconds=3600)
        self.answers = list(answers)

    def map_once(self):
        ok = self.answers.pop(0)
        if not ok:
            return None
        m = U.PortMapping(external_port=8444, internal_port=8443, external_ip="203.0.113.9", method="upnp")
        with self._lock:
            self._mapping = m
        return m


def test_a_missed_first_try_comes_back_in_a_minute_then_backs_off():
    r = _Router([False])
    assert r._try_map() is None
    waits, retry = [], U._RETRY_FIRST_SECONDS
    for _ in range(7):
        wait, retry = r.next_wait(retry)
        waits.append(wait)
    assert waits == [60, 120, 240, 480, 960, 1800, 1800]


def test_once_it_answers_the_renewal_goes_back_to_half_the_lease():
    r = _Router([False, True])
    r._try_map()
    r._try_map()
    assert r.next_wait(240) == (1800, U._RETRY_FIRST_SECONDS)


def test_a_failed_renewal_keeps_the_mapping_the_lease_may_still_hold():
    r = _Router([True, False])
    r._try_map()
    r._try_map()
    assert r.external_port == 8444
    assert r.next_wait(U._RETRY_FIRST_SECONDS)[0] == 60


def test_a_router_that_never_answered_is_said_once_in_app_log():
    seen = []

    class H(logging.Handler):
        def emit(self, rec):
            seen.append(rec.getMessage())
    h = H()
    logger = logging.getLogger("soulsync.connect.upnp")
    logger.addHandler(h)
    level = logger.level
    logger.setLevel(logging.INFO)
    try:
        r = _Router([False, False, True])
        r._try_map()
        r._try_map()
        r._try_map()
    finally:
        logger.removeHandler(h)
        logger.setLevel(level)
    assert U.log.name.startswith("soulsync.")
    assert sum("didn't open a port" in m for m in seen) == 1
    assert any("answered again" in m for m in seen)
