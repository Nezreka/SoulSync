"""the outage breaker (core/outage.py): opens after failures in a row, fails
fast while paused, lets one probe through when the pause ends, closes when that
works, doubles when it doesn't, and only ever counts outages: never a 4xx, a
429, or a 5xx that carries Retry-After."""

from __future__ import annotations

import io
import threading
import time
import urllib.error

import pytest
import requests
from requests.adapters import BaseAdapter

from core import outage


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def tick(self, s):
        self.t += s


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(outage, "_now", c)
    return c


def _breaker(key="svc", **cfg):
    return outage.register(key, outage.BreakerConfig(key.title(), **cfg))


def _fail(b, clock, n, gap=3.0, reason="could not connect"):
    for _ in range(n):
        b.record_failure(reason, started=clock())
        clock.tick(gap)


# ── the state machine ──

def test_opens_after_failures_in_a_row_spread_over_time(clock):
    b = _breaker()
    _fail(b, clock, 4)
    b.check()   # 4 is under the threshold
    _fail(b, clock, 1)
    with pytest.raises(outage.ServicePausedError) as err:
        b.check()
    assert "Svc is paused until" in str(err.value)
    assert "could not connect" in str(err.value)
    assert b.snapshot()["state"] == "paused"


def test_a_burst_in_one_second_never_opens(clock):
    # 20 parallel calls failing in the same blip: a healthy source stays up
    b = _breaker()
    _fail(b, clock, 20, gap=0.01)
    b.check()
    assert b.snapshot()["paused"] is False


def test_a_success_resets_the_streak(clock):
    b = _breaker()
    _fail(b, clock, 4)
    b.record_success()
    _fail(b, clock, 4)
    b.check()


def test_paused_fails_fast_and_never_calls_out(clock):
    b = _breaker()
    _fail(b, clock, 5)
    started = time.monotonic()
    for _ in range(100):
        with pytest.raises(outage.ServicePausedError):
            b.acquire()
    assert time.monotonic() - started < 0.5


def test_half_open_lets_exactly_one_probe_through(clock):
    b = _breaker()
    _fail(b, clock, 5)
    clock.tick(31)
    b.acquire()   # the probe
    with pytest.raises(outage.ServicePausedError) as err:
        b.acquire()   # everyone else while it's out
    assert err.value.probing
    assert b.snapshot()["state"] == "probing"


def test_probe_success_closes(clock):
    b = _breaker()
    _fail(b, clock, 5)
    clock.tick(31)
    b.acquire()
    b.record_success()
    b.acquire()
    b.acquire()
    assert b.snapshot()["state"] == "ok"


def test_probe_failure_doubles_the_pause_up_to_the_cap(clock):
    b = _breaker(base_pause=30, max_pause=100)
    _fail(b, clock, 5)
    pauses = [b._until - b._opened_at]
    for _ in range(4):
        clock.tick(b.seconds_left() + 0.1)
        b.acquire()
        b.record_failure("timed out", started=clock())
        pauses.append(b.seconds_left())
    assert pauses == [30, 60, 100, 100, 100]


def test_a_straggler_from_before_the_pause_does_not_extend_it(clock):
    b = _breaker()
    before = clock()
    _fail(b, clock, 5)
    left = b.seconds_left()
    b.record_failure("timed out", started=before)
    assert b.seconds_left() == left


def test_a_straggler_landing_after_the_pause_does_not_reopen_it(clock):
    # a slow call sent before the pause fails once the pause has run out:
    # only the probe says whether the service is still down
    b = _breaker()
    before = clock()
    _fail(b, clock, 5)
    clock.tick(31)
    b.record_failure("timed out", started=before)
    assert b.snapshot()["state"] == "probing"
    b.acquire()   # the probe still goes out


def test_a_probe_that_never_reports_frees_the_slot(clock):
    b = _breaker(probe_timeout=120)
    _fail(b, clock, 5)
    clock.tick(31)
    b.acquire()
    clock.tick(121)
    b.acquire()   # a new probe, not stuck behind the lost one


def test_manual_resume(clock):
    b = _breaker()
    _fail(b, clock, 5)
    assert outage.resume("svc") is True
    b.acquire()
    assert b.snapshot()["state"] == "ok"
    assert outage.resume("svc") is False   # nothing to resume


def test_resume_unknown_service_raises():
    with pytest.raises(KeyError):
        outage.resume("nope-not-a-service")


def test_trip_pauses_now_and_only_once(clock):
    b = _breaker()
    b.trip("not answering")
    left = b.seconds_left()
    b.trip("not answering")
    assert b.seconds_left() == left == 30


def test_thread_safe_under_concurrent_failures(clock):
    b = _breaker()
    _fail(b, clock, 1)
    clock.tick(20)

    def hammer():
        for _ in range(200):
            b.record_failure("could not connect", started=clock())

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    snap = b.snapshot()
    assert snap["paused"] is True
    assert snap["seconds_left"] == 30   # opened once, never escalated by the crowd


def test_every_registered_service_is_listed():
    keys = {s["service"] for s in outage.snapshot_all()}
    for key in ("musicbrainz", "deezer", "listenbrainz", "lastfm", "spotify", "itunes",
                "discogs", "audiodb", "ticketmaster", "setlistfm", "coverartarchive",
                "fanart", "amazon"):
        assert key in keys


def test_pause_message_has_no_status_digits(clock):
    # spotify and itunes read "503" / "403" out of a message to decide on retries
    b = _breaker()
    _fail(b, clock, 5, reason=outage.failure_reason(requests.exceptions.ConnectionError("x")))
    with pytest.raises(outage.ServicePausedError) as err:
        b.check()
    reason_part = str(err.value).split("(")[-1]
    assert not any(ch.isdigit() for ch in reason_part)


def test_paused_error_is_not_a_connection_error():
    # clients retry ConnectionError; a pause must not be retried
    exc = outage.ServicePausedError("svc", "Svc", 0, "timed out")
    assert isinstance(exc, requests.exceptions.RequestException)
    assert not isinstance(exc, requests.exceptions.ConnectionError)
    assert outage.failure_reason(exc) is None


def test_is_paused_error_follows_the_chain():
    try:
        try:
            raise outage.ServicePausedError("svc", "Svc", 0, "timed out")
        except outage.ServicePausedError as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as outer:
        assert outage.is_paused_error(outer)
    assert not outage.is_paused_error(RuntimeError("plain"))


# ── the transport hook ──

class FakeAdapter(BaseAdapter):
    def __init__(self, status=200, exc=None, headers=None):
        super().__init__()
        self.status, self.exc, self.headers, self.calls = status, exc, headers or {}, 0

    def send(self, request, **kwargs):
        self.calls += 1
        if self.exc:
            raise self.exc
        r = requests.Response()
        r.status_code = self.status
        r.headers.update(self.headers)
        r.url = request.url
        r.raw = io.BytesIO(b"{}")
        return r

    def close(self):
        pass


def _session(key, fake):
    s = requests.Session()
    s.mount("https://", fake)
    s.mount("http://", fake)
    outage.guard_session(s, key)
    return s


def _hit(s, n, clock, gap=3.0):
    for _ in range(n):
        try:
            s.get("https://example.invalid/x", timeout=1)
        except requests.RequestException:
            pass
        clock.tick(gap)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 410, 422])
def test_4xx_never_counts(clock, status):
    _breaker("svc")
    fake = FakeAdapter(status=status)
    s = _session("svc", fake)
    _hit(s, 30, clock)
    assert outage.get("svc").snapshot()["paused"] is False
    assert fake.calls == 30


def test_429_never_counts(clock):
    _breaker("svc")
    s = _session("svc", FakeAdapter(status=429))
    _hit(s, 30, clock)
    assert outage.get("svc").snapshot()["paused"] is False


def test_5xx_with_retry_after_is_a_rate_limit(clock):
    _breaker("svc")
    s = _session("svc", FakeAdapter(status=503, headers={"Retry-After": "5"}))
    _hit(s, 30, clock)
    assert outage.get("svc").snapshot()["paused"] is False


def test_ignored_status_never_counts(clock):
    _breaker("svc", ignore_status=frozenset({503}))
    s = _session("svc", FakeAdapter(status=503))
    _hit(s, 30, clock)
    assert outage.get("svc").snapshot()["paused"] is False


@pytest.mark.parametrize("exc", [
    requests.exceptions.ConnectionError("refused"),
    requests.exceptions.ReadTimeout("slow"),
    requests.exceptions.ConnectTimeout("slow"),
])
def test_connection_errors_and_timeouts_open(clock, exc):
    _breaker("svc")
    fake = FakeAdapter(exc=exc)
    s = _session("svc", fake)
    _hit(s, 5, clock)
    with pytest.raises(outage.ServicePausedError):
        s.get("https://example.invalid/x")
    assert fake.calls == 5   # the paused call never reached the transport


def test_5xx_opens_and_the_probe_closes(clock):
    _breaker("svc")
    fake = FakeAdapter(status=502)
    s = _session("svc", fake)
    _hit(s, 5, clock)
    assert outage.get("svc").snapshot()["paused"]
    clock.tick(31)
    fake.status = 200
    assert s.get("https://example.invalid/x").status_code == 200
    assert outage.get("svc").snapshot()["state"] == "ok"


def test_guard_keeps_the_inner_adapter_settings():
    s = requests.Session()
    inner = requests.adapters.HTTPAdapter(max_retries=3)
    s.mount("https://", inner)
    outage.guard_session(s, "svc")
    outage.guard_session(s, "svc")   # twice is once
    guard = s.adapters["https://"]
    assert isinstance(guard, outage._GuardAdapter)
    assert guard.inner is inner
    assert guard.max_retries.total == 3


def test_guard_leaves_a_mock_alone():
    from unittest.mock import MagicMock
    m = MagicMock()
    assert outage.guard_session(m, "svc") is m


def test_call_counts_like_the_transport(clock):
    _breaker("svc")

    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("down")

    for _ in range(5):
        with pytest.raises(requests.exceptions.ConnectionError):
            outage.call("svc", boom)
        clock.tick(3)
    calls = []
    with pytest.raises(outage.ServicePausedError):
        outage.call("svc", lambda: calls.append(1))
    assert calls == []


def test_call_with_a_mocked_response_counts_nothing(clock):
    from unittest.mock import MagicMock
    _breaker("svc")
    for _ in range(10):
        outage.call("svc", lambda: MagicMock())
        clock.tick(3)
    assert outage.get("svc").snapshot()["failures_in_a_row"] == 0


def test_urlopen_counts_5xx_but_not_404(clock):
    _breaker("svc")

    def opener(status):
        def _open(req, timeout=None):
            raise urllib.error.HTTPError("https://x", status, "x", {}, None)
        return _open

    for _ in range(10):
        with pytest.raises(urllib.error.HTTPError):
            outage.urlopen("svc", "https://x", opener=opener(404))
        clock.tick(3)
    assert not outage.get("svc").snapshot()["paused"]
    for _ in range(5):
        with pytest.raises(urllib.error.HTTPError):
            outage.urlopen("svc", "https://x", opener=opener(500))
        clock.tick(3)
    assert outage.get("svc").snapshot()["paused"]


def test_urlopen_counts_unreachable(clock):
    _breaker("svc")

    def down(req, timeout=None):
        raise urllib.error.URLError("no route")

    for _ in range(5):
        with pytest.raises(urllib.error.URLError):
            outage.urlopen("svc", "https://x", opener=down)
        clock.tick(3)
    assert outage.get("svc").snapshot()["reason"] == "could not connect"


def test_pause_and_resume_land_in_the_api_monitor_events(clock):
    from core.api_call_tracker import api_call_tracker
    b = _breaker("evt")
    _fail(b, clock, 5)
    outage.resume("evt")
    kinds = [e["event"] for e in api_call_tracker.get_events(since=0) if e["service"] == "evt"]
    assert kinds[-2:] == ["outage_pause", "outage_resume"]


# ── a page instead of data ──

def _answer(url, kind="text/html; charset=utf-8", status=200):
    r = requests.Response()
    r.status_code, r.url, r.headers["Content-Type"] = status, url, kind
    return r


LB = "https://api.listenbrainz.org/1/user/x/similar-users"


def test_a_browser_check_is_a_no_and_the_service_is_left_alone(clock):
    asked = []
    page = _answer(LB)
    assert outage.call("listenbrainz", lambda: asked.append(1) or page) is page
    for _ in range(5):
        with pytest.raises(outage.ServicePausedError, match="asks for a browser"):
            outage.call("listenbrainz", lambda: asked.append(1))
    assert len(asked) == 1
    # one try after the pause, and twice the wait when it still says no
    first = outage.get("listenbrainz").snapshot()["seconds_left"]
    clock.tick(first + 1)
    outage.call("listenbrainz", lambda: page)
    assert outage.get("listenbrainz").snapshot()["seconds_left"] == first * 2
    clock.tick(first * 2 + 1)
    outage.call("listenbrainz", lambda: _answer(LB, "application/json"))
    assert not outage.blocked("listenbrainz")


@pytest.mark.parametrize("answer", [
    _answer("https://my-koito.example/1/validate-token"),      # somebody's own server
    _answer("https://notlistenbrainz.org/1/x"),
    _answer(LB, status=404),
    _answer(LB, kind="application/json"),
])
def test_other_pages_mean_nothing(clock, answer):
    outage.call("listenbrainz", lambda: answer)
    assert not outage.blocked("listenbrainz")


def test_a_session_hears_it_too(clock):
    class Inner(BaseAdapter):
        def send(self, request, **kwargs):
            return _answer(request.url)

        def close(self):
            pass
    session = requests.Session()
    session.mount("https://", Inner())
    outage.guard_session(session, "musicbrainz")
    session.get("https://musicbrainz.org/ws/2/artist?query=x")
    assert outage.blocked("musicbrainz")


def test_a_job_that_counts_failures_hears_of_a_pause():
    """no request goes out to a paused service, so nothing else would count"""
    from core.lookup_failures import watch_lookup_failures
    b = _breaker()
    b._open, b._until = True, outage._now() + 60
    for ask in (b.check, b.acquire):
        with watch_lookup_failures() as health:
            with pytest.raises(outage.ServicePausedError):
                ask()
        assert health.count == 1
