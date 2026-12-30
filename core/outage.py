"""one outage breaker per outside service.

when a service goes down every caller used to find out on its own: each one
waited out its timeout, retried, logged an error and moved to the next item.
an enrichment worker walked its whole backlog that way, marking every album
"not found" for what was really the service being down.

a breaker counts failures in a row: could not connect, timed out, or a 5xx.
a 4xx is the service answering, so it never counts, and neither does a
rate-limit answer (a 429, or anything carrying Retry-After): the clients
already handle those with their own cooldowns, the breaker is for outages.

enough failures in a row, spread over at least a few seconds, and the service
is paused: every call fails at once with ServicePausedError saying why and
until when, instead of hanging. when the pause runs out one call goes through
as a probe. it works, the service is back. it fails, the pause doubles, up to a
cap. an admin can resume a service by hand from the api monitor.

clients hook in at the transport: guard_session() wraps a requests session's
adapters, so retries the session does itself count once, and a test that mocks
session.get never reaches the breaker. plain requests.get calls use call(),
urllib ones urlopen().
"""

from __future__ import annotations

import re
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, List, NoReturn, Optional
from urllib.parse import urlparse

import requests
from requests.adapters import BaseAdapter

from utils.logging_config import get_logger

logger = get_logger("outage")

# the clock. tests swap it
_now: Callable[[], float] = time.time


@dataclass(frozen=True)
class BreakerConfig:
    label: str
    # failures in a row before a pause
    threshold: int = 5
    # and the streak has to span this long, so one burst of parallel calls
    # failing in the same second (a blip) never pauses a service
    min_span: float = 10.0
    # first pause, doubled on every failed probe, capped
    base_pause: float = 30.0
    max_pause: float = 900.0
    # a probe that never reports back frees the slot after this long
    probe_timeout: float = 120.0
    # statuses this service uses for "slow down" rather than "down"
    ignore_status: FrozenSet[int] = field(default_factory=frozenset)


# every service that calls out. registered up front so the api monitor and the
# tasks view list them before the first call
SERVICES: Dict[str, BreakerConfig] = {
    # musicbrainz answers its rate limit with a 503; the client's adaptive
    # pacing owns that
    'musicbrainz': BreakerConfig('MusicBrainz', ignore_status=frozenset({503})),
    'deezer': BreakerConfig('Deezer'),
    'listenbrainz': BreakerConfig('ListenBrainz'),
    'listenbrainz_labs': BreakerConfig('ListenBrainz Labs'),
    'lastfm': BreakerConfig('Last.fm'),
    # spotify's 429 ban stays spotify_client's job; this only sees outages
    'spotify': BreakerConfig('Spotify'),
    'itunes': BreakerConfig('Apple Music'),
    'discogs': BreakerConfig('Discogs'),
    'audiodb': BreakerConfig('AudioDB'),
    'ticketmaster': BreakerConfig('Ticketmaster'),
    'setlistfm': BreakerConfig('setlist.fm'),
    # archive.org says "slow down" with a 503 too
    'coverartarchive': BreakerConfig('Cover Art Archive', ignore_status=frozenset({503})),
    'critiquebrainz': BreakerConfig('CritiqueBrainz'),
    # road trips: the drive, and who comes from the towns on it
    'openstreetmap': BreakerConfig('OpenStreetMap'),
    'wikidata': BreakerConfig('Wikidata'),
    'fanart': BreakerConfig('fanart.tv'),
    # the amazon worker used to back off 30s, 60s, ... up to 30 min on its
    # own (#759). same schedule, now a breaker
    'amazon': BreakerConfig('Amazon Music', max_pause=1800.0),
}


_DEFAULT_SERVICES = dict(SERVICES)


class ServicePausedError(requests.exceptions.RequestException):
    """a call to a paused service. not a ConnectionError on purpose: clients
    retry those, and retrying a paused service is the wait this avoids."""

    def __init__(self, service: str, label: str, until: float, reason: str, probing: bool = False):
        self.service = service
        self.label = label
        self.until = until
        self.reason = reason
        self.probing = probing
        when = time.strftime('%H:%M:%S', time.localtime(until))
        if probing:
            msg = f"{label} is paused, checking if it's back ({reason})"
        else:
            msg = f"{label} is paused until {when} ({reason})"
        super().__init__(msg)


def _refuse(err: ServicePausedError) -> NoReturn:
    """raise it, and say so to a job that counts what could not be asked: no
    request goes out that could be counted, and most clients turn this into
    an empty answer."""
    from core.lookup_failures import report_lookup_failure
    report_lookup_failure()
    raise err


def is_paused_error(exc: BaseException | None) -> bool:
    """whether exc, or anything it was raised from, is a paused service."""
    seen = 0
    while exc is not None and seen < 10:
        if isinstance(exc, ServicePausedError):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def failure_reason(exc: BaseException) -> Optional[str]:
    """what kind of outage exc is, or None when it isn't one. words only, no
    status codes: some callers read digits like 503 out of a message."""
    if isinstance(exc, ServicePausedError):
        return None
    if isinstance(exc, urllib.error.HTTPError):
        return 'server error' if 500 <= exc.code <= 599 else None
    if isinstance(exc, (requests.exceptions.Timeout, socket.timeout, TimeoutError)):
        return 'timed out'
    if isinstance(exc, (requests.exceptions.ConnectionError, ConnectionError,
                        urllib.error.URLError)):
        text = str(exc).lower()
        if 'timed out' in text or 'timeout' in text:
            return 'timed out'
        return 'could not connect'
    return None


# what a client's own error says when the whole source is down. for a caller
# that sees the answer after the transport did: amazon's proxy says "Amazon
# Music API is not initialized" or sends an error page instead of json (#759)
# 52x and 530 are cloudflare saying the origin behind it is down or gone
# (a dead proxy host answers 530 forever)
_OUTAGE_STATUS = {500, 502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 530}
_OUTAGE_PHRASES = (
    "not initialized", "not configured", "service unavailable",
    "bad gateway", "gateway time", "request failed", "response not json",
    "max retries", "connection", "timed out", "temporarily unavailable",
)


def is_source_outage(exc: BaseException) -> bool:
    """whether a client's error means the whole source is down rather than
    this one item failing. reads a status_code attribute, an "HTTP 503" in the
    message, or one of the phrases above (connection failures and error pages
    carry no status). a paused service is not a new outage."""
    if is_paused_error(exc):
        return False
    code = getattr(exc, "status_code", None)
    if isinstance(code, int) and code in _OUTAGE_STATUS:
        return True
    msg = str(exc).lower()
    m = re.search(r"http\s+(\d{3})", msg)
    if m and int(m.group(1)) in _OUTAGE_STATUS:
        return True
    return any(p in msg for p in _OUTAGE_PHRASES)


def _status_reason(status: int, headers: Any, ignore: FrozenSet[int]) -> Optional[str]:
    """'server error' for a 5xx that means down, None for any other answer."""
    if not 500 <= status <= 599 or status in ignore:
        return None
    try:
        if headers and headers.get('Retry-After'):
            # a 5xx with Retry-After is a rate limit, not an outage
            return None
    except Exception as exc:   # noqa: BLE001 - odd header objects
        logger.debug("unreadable headers: %s", exc)
    return 'server error'


# their apis only ever send data. a web page with a 200 is their gateway
# checking for a browser: a no to programs, so they are left alone for a while
_DATA_ONLY_HOSTS = ("listenbrainz.org", "musicbrainz.org")


def _wants_a_browser(response: Any) -> bool:
    url, headers = getattr(response, 'url', None), getattr(response, 'headers', None)
    if not isinstance(url, str) or getattr(response, 'status_code', None) != 200:
        return False
    host = (urlparse(url).hostname or '').lower()
    if not any(host == h or host.endswith('.' + h) for h in _DATA_ONLY_HOSTS):
        return False
    try:
        return 'text/html' in str(headers.get('Content-Type') or '').lower()
    except Exception as exc:   # noqa: BLE001 - odd header objects
        logger.debug("unreadable headers: %s", exc)
        return False


class Breaker:
    def __init__(self, key: str, config: BreakerConfig):
        self.key = key
        self.config = config
        self._lock = threading.Lock()
        self._streak = 0
        self._streak_since = 0.0
        self._open = False
        self._opened_at = 0.0
        self._until = 0.0
        self._trips = 0
        self._probe_since: Optional[float] = None
        self._reason = ''
        self._last_failure_at: Optional[float] = None
        self._last_ok_at: Optional[float] = None
        self._paused_total = 0

    @property
    def label(self) -> str:
        return self.config.label

    # ── asking ──

    def _blocked_locked(self, now: float, claim: bool) -> Optional[ServicePausedError]:
        if not self._open:
            return None
        if now < self._until:
            return ServicePausedError(self.key, self.label, self._until, self._reason)
        probe = self._probe_since
        if probe is not None and now - probe < self.config.probe_timeout:
            return ServicePausedError(self.key, self.label, self._until, self._reason, probing=True)
        if claim:
            self._probe_since = now
        return None

    def check(self) -> None:
        """raise ServicePausedError when a call can't go out now. claims
        nothing: a funnel asks this before waiting on its rate limiter, and
        the transport asks acquire() after."""
        err = None
        with self._lock:
            err = self._blocked_locked(_now(), claim=False)
        if err is not None:
            _refuse(err)

    def acquire(self) -> None:
        """check(), and when the pause has run out make this call the probe."""
        with self._lock:
            err = self._blocked_locked(_now(), claim=True)
        if err is not None:
            _refuse(err)

    def blocked(self) -> bool:
        """whether a call now would fail at once. for worker loops that should
        wait instead of burning their queue."""
        with self._lock:
            return self._blocked_locked(_now(), claim=False) is not None

    def seconds_left(self) -> float:
        with self._lock:
            return max(0.0, self._until - _now()) if self._open else 0.0

    # ── hearing back ──

    def record_success(self) -> None:
        with self._lock:
            now = _now()
            was_open = self._open
            self._streak = 0
            self._open = False
            self._trips = 0
            self._probe_since = None
            self._last_ok_at = now
            reason = self._reason
        if was_open:
            logger.info("%s is back, unpaused", self.label)
            _event(self.key, 'outage_resume', f'back after {reason}')

    def record_failure(self, reason: str, started: Optional[float] = None) -> None:
        opened = None
        with self._lock:
            now = _now()
            self._last_failure_at = now
            self._reason = reason
            if self._open:
                # the pause stands until it runs out. after that only a call
                # sent since the pause began (the probe) says it's still down,
                # one sent before it is old news
                if now < self._until:
                    return
                if started is not None and started < self._opened_at:
                    return
                opened = self._open_locked(now, reason)
            else:
                if self._streak == 0:
                    self._streak_since = now
                self._streak += 1
                if (self._streak >= self.config.threshold
                        and now - self._streak_since >= self.config.min_span):
                    opened = self._open_locked(now, reason)
        if opened is not None:
            self._announce(*opened)

    def record_neutral(self) -> None:
        """the call ended without saying anything about the service (a bad
        url, a mocked response). frees the probe slot, counts nothing."""
        with self._lock:
            self._probe_since = None

    def trip(self, reason: str) -> None:
        """pause now. for a caller that knows the whole service is down from
        an answer the transport can't read (amazon's 'not initialized')."""
        opened = None
        with self._lock:
            now = _now()
            self._reason = reason
            self._last_failure_at = now
            if self._open and now < self._until:
                return
            opened = self._open_locked(now, reason)
        if opened is not None:
            self._announce(*opened)

    def _open_locked(self, now: float, reason: str):
        self._trips += 1
        pause = min(self.config.base_pause * (2 ** min(self._trips - 1, 16)), self.config.max_pause)
        self._open = True
        self._opened_at = now
        self._until = now + pause
        self._probe_since = None
        self._streak = 0
        self._paused_total += 1
        return pause, reason, self._trips

    def _announce(self, pause: float, reason: str, trips: int) -> None:
        if trips == 1:
            logger.warning("%s looks down (%s), pausing calls to it for %ds",
                           self.label, reason, int(pause))
        else:
            logger.info("%s still down (%s), pausing %ds more", self.label, reason, int(pause))
        _event(self.key, 'outage_pause', reason, duration=int(pause))

    def resume(self) -> bool:
        """an admin's resume: closed, counts cleared. True when it was paused."""
        with self._lock:
            was_open = self._open
            self._open = False
            self._streak = 0
            self._trips = 0
            self._probe_since = None
        if was_open:
            logger.info("%s resumed by hand", self.label)
            _event(self.key, 'outage_resume', 'resumed by hand')
        return was_open

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            now = _now()
            if not self._open:
                state = 'ok'
            elif now < self._until:
                state = 'paused'
            else:
                state = 'probing'
            return {
                'service': self.key,
                'label': self.label,
                'state': state,
                'paused': self._open,
                'paused_until': self._until if self._open else None,
                'seconds_left': max(0, int(self._until - now)) if self._open else 0,
                'reason': self._reason if self._open else '',
                'failures_in_a_row': self._streak,
                'threshold': self.config.threshold,
                'pauses': self._paused_total,
                'last_failure_at': self._last_failure_at,
                'last_ok_at': self._last_ok_at,
            }


def _event(service: str, kind: str, detail: str, duration: int = 0) -> None:
    # the api monitor's event log, so Copy Debug Info shows the pauses
    try:
        from core.api_call_tracker import api_call_tracker
        api_call_tracker.record_event(service, kind, detail=detail, duration=duration)
    except Exception as exc:   # noqa: BLE001 - a log line must never break a call
        logger.debug("outage event not recorded: %s", exc)


_registry_lock = threading.Lock()
_breakers: Dict[str, Breaker] = {}


def get(key: str) -> Breaker:
    with _registry_lock:
        breaker = _breakers.get(key)
        if breaker is None:
            breaker = Breaker(key, SERVICES.get(key) or BreakerConfig(key))
            _breakers[key] = breaker
        return breaker


def register(key: str, config: BreakerConfig) -> Breaker:
    """add a service, or replace its settings. keeps nothing of the old one."""
    with _registry_lock:
        SERVICES[key] = config
        breaker = Breaker(key, config)
        _breakers[key] = breaker
        return breaker


def snapshot_all() -> List[Dict[str, Any]]:
    return [get(key).snapshot() for key in list(SERVICES)]


def resume(key: str) -> bool:
    if key not in SERVICES:
        raise KeyError(key)
    return get(key).resume()


def blocked(key: str) -> bool:
    return get(key).blocked()


def reset_all() -> None:
    """for tests: every breaker closed with nothing counted, and only the
    services this file lists."""
    with _registry_lock:
        _breakers.clear()
        SERVICES.clear()
        SERVICES.update(_DEFAULT_SERVICES)


# ── hooks for the clients ──

def _record_outcome(breaker: Breaker, started: float, *, exc: BaseException | None = None,
                    status: Any = None, headers: Any = None) -> None:
    if exc is not None:
        reason = failure_reason(exc)
        if reason:
            breaker.record_failure(reason, started=started)
        else:
            breaker.record_neutral()
        return
    if isinstance(status, int) and not isinstance(status, bool):
        reason = _status_reason(status, headers, breaker.config.ignore_status)
        if reason:
            breaker.record_failure(reason, started=started)
        else:
            breaker.record_success()
        return
    breaker.record_neutral()


def _record_response(breaker: Breaker, started: float, response: Any) -> None:
    if _wants_a_browser(response):
        breaker.trip('it asks for a browser')
        return
    _record_outcome(breaker, started, status=getattr(response, 'status_code', None),
                    headers=getattr(response, 'headers', None))


class _GuardAdapter(BaseAdapter):
    """the session's own adapter with the breaker in front of it."""

    def __init__(self, key: str, inner: BaseAdapter):
        super().__init__()
        self.outage_key = key
        self.inner = inner

    def send(self, request, **kwargs):
        breaker = get(self.outage_key)
        # before acquire: a call let out just before a pause began counts as
        # sent before it
        started = _now()
        breaker.acquire()
        try:
            response = self.inner.send(request, **kwargs)
        except BaseException as exc:
            _record_outcome(breaker, started, exc=exc)
            raise
        _record_response(breaker, started, response)
        return response

    def close(self):
        self.inner.close()

    def __getattr__(self, name):
        # max_retries, poolmanager and friends still read through
        inner = self.__dict__.get('inner')
        if inner is None:
            raise AttributeError(name)
        return getattr(inner, name)


def guard_session(session: Any, key: str) -> Any:
    """put the breaker for key in front of every adapter the session has.
    call it after the client mounts its own adapters. a mock passes through."""
    if not isinstance(session, requests.Session):
        return session
    get(key)
    for prefix, adapter in list(session.adapters.items()):
        if isinstance(adapter, _GuardAdapter):
            continue
        session.adapters[prefix] = _GuardAdapter(key, adapter)
    return session


def call(key: str, fn: Callable[..., Any], *args, **kwargs) -> Any:
    """fn(*args, **kwargs) through the breaker, for a plain requests.get."""
    breaker = get(key)
    started = _now()
    breaker.acquire()
    try:
        response = fn(*args, **kwargs)
    except BaseException as exc:
        _record_outcome(breaker, started, exc=exc)
        raise
    _record_response(breaker, started, response)
    return response


def urlopen(key: str, req: Any, timeout: float = 10, opener: Callable[..., Any] | None = None):
    """urllib.request.urlopen through the breaker. an HTTPError is an answer:
    only a 5xx counts."""
    breaker = get(key)
    started = _now()
    breaker.acquire()
    try:
        response = (opener or urllib.request.urlopen)(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        _record_outcome(breaker, started, status=exc.code, headers=exc.headers)
        raise
    except BaseException as exc:
        _record_outcome(breaker, started, exc=exc)
        raise
    _record_outcome(breaker, started, status=getattr(response, 'status', 200),
                    headers=getattr(response, 'headers', None))
    return response


__all__ = [
    'Breaker', 'BreakerConfig', 'SERVICES', 'ServicePausedError', 'blocked', 'call',
    'failure_reason', 'get', 'guard_session', 'is_paused_error', 'is_source_outage',
    'register', 'reset_all',
    'resume', 'snapshot_all', 'urlopen',
]
