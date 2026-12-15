"""Tests for Amazon enrichment outage detection + back-off, now on the outage
breaker (core/outage.py; it was core/amazon_outage.py).

Pins the contract behind issue #759: when the public T2Tunes proxy is down
(503 "Amazon Music API is not initialized", 5xx, or unreachable) the worker must
recognize a *source outage* — not treat every album as a per-item error and
grind/flood the whole library.
"""

from __future__ import annotations

from core.amazon_client import AmazonClientError
from core import outage
from core.outage import is_source_outage


# --- is_source_outage: the reported case + the surfaces it can arrive in -----


def test_503_not_initialized_is_outage_via_status_code():
    exc = AmazonClientError("HTTP 503 for .../search — body: '...not initialized...'",
                            status_code=503)
    assert is_source_outage(exc) is True


def test_503_is_outage_even_without_status_code_attr():
    # Message-only (e.g. re-raised/wrapped) — parsed from the "HTTP 503" prefix.
    assert is_source_outage(Exception("HTTP 503 for https://t2tunes.site/...")) is True


def test_not_initialized_phrase_is_outage_without_code():
    assert is_source_outage(Exception("Amazon Music API is not initialized")) is True


def test_gateway_5xx_are_outages():
    for code in (500, 502, 504):
        assert is_source_outage(AmazonClientError("x", status_code=code)) is True


def test_connection_failure_is_outage():
    assert is_source_outage(AmazonClientError(
        "Request failed for https://t2tunes.site/...: Connection refused")) is True
    assert is_source_outage(Exception("Max retries exceeded ... Connection timed out")) is True


def test_non_json_error_page_is_outage():
    assert is_source_outage(AmazonClientError(
        "Response not JSON for ...: '<html>503 Service Unavailable</html>'")) is True


# --- NOT outages: real per-item misses / client errors -----------------------


def test_404_is_not_outage():
    assert is_source_outage(AmazonClientError("HTTP 404 for ...", status_code=404)) is False


def test_transient_400_failed_to_search_is_not_outage():
    # A per-query Amazon-side hiccup, not the whole source being down.
    assert is_source_outage(AmazonClientError(
        "HTTP 400 for ... — body: 'Failed to search'", status_code=400)) is False


def test_generic_error_is_not_outage():
    assert is_source_outage(ValueError("something unrelated")) is False


# --- the back-off: amazon's breaker keeps the old 30s, 60s, ... 30 min ----


class _Clock:
    def __init__(self):
        self.t = 5_000_000.0

    def __call__(self):
        return self.t


def test_backoff_escalates_then_caps(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(outage, "_now", clock)
    b = outage.get("amazon")
    b.trip("not answering")
    pauses = [b.seconds_left()]
    for _ in range(8):
        clock.t += b.seconds_left() + 1
        b.trip("not answering")   # the next item after the pause failed too
        pauses.append(b.seconds_left())
    assert pauses == [30, 60, 120, 240, 480, 960, 1800, 1800, 1800]


def test_a_paused_amazon_is_not_a_new_outage():
    exc = outage.ServicePausedError("amazon", "Amazon Music", 0, "could not connect")
    assert is_source_outage(exc) is False


# --- the worker: an outage leaves the item alone and pauses amazon --------

def _worker():
    from core.amazon_worker import AmazonWorker
    w = AmazonWorker.__new__(AmazonWorker)
    w.stats = {'matched': 0, 'not_found': 0, 'pending': 0, 'errors': 0}
    w.marked = []
    w._mark_status = lambda kind, item_id, status: w.marked.append((kind, item_id, status))
    return w


def test_outage_item_is_left_untouched_and_trips_the_breaker():
    w = _worker()

    def down(*a, **k):
        raise AmazonClientError("HTTP 503 for x — body: 'not initialized'", status_code=503)

    w._process_artist = down
    w._process_item({'type': 'artist', 'id': 7, 'name': 'X'})
    assert w.marked == []
    assert w.stats['errors'] == 0
    assert outage.get("amazon").snapshot()["paused"] is True


def test_paused_item_is_left_untouched_without_escalating():
    w = _worker()

    def paused(*a, **k):
        try:
            raise outage.ServicePausedError("amazon", "Amazon Music", 0, "could not connect")
        except outage.ServicePausedError as e:
            raise AmazonClientError("Request failed for x: paused") from e

    w._process_artist = paused
    w._process_item({'type': 'artist', 'id': 7, 'name': 'X'})
    assert w.marked == []
    assert outage.get("amazon").snapshot()["paused"] is False


def test_a_real_per_item_error_is_still_an_error():
    w = _worker()

    def miss(*a, **k):
        raise AmazonClientError("HTTP 404 for x", status_code=404)

    w._process_artist = miss
    w._process_item({'type': 'artist', 'id': 7, 'name': 'X'})
    assert w.marked == [('artist', 7, 'error')]
    assert outage.get("amazon").snapshot()["paused"] is False


def test_loop_waits_while_amazon_is_paused(monkeypatch):
    from core import amazon_worker
    w = _worker()
    w.paused = False
    w.should_stop = False
    w._stop_event = None
    fetched, sleeps = [], []
    w._get_next_item = lambda: fetched.append(1)
    outage.get("amazon").trip("not answering")

    def sleep(_event, seconds):
        sleeps.append(seconds)
        w.should_stop = True

    monkeypatch.setattr(amazon_worker, "interruptible_sleep", sleep)
    # a self-hosted instance: the dead-host pause (#2631) is its own test
    monkeypatch.setattr(amazon_worker.AmazonWorker, "_host_ok", staticmethod(lambda: True))
    w._run()
    assert fetched == []        # no item taken while paused
    assert sleeps == [2]        # short waits, so a resume by hand starts at once
