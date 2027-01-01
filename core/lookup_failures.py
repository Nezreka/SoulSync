"""Count the lookups an outside service could not answer.

The metadata clients mostly turn a failure (a throttle, an outage, a refused
key, a dropped connection) into ``None`` or ``[]`` instead of raising, so a job
cannot tell "nothing there" from "could not ask" by watching for exceptions. A
job wraps its lookups in ``watch_lookup_failures()`` and checks the count.

Two sources feed it. Every HTTP client sends through ``requests``, so the
adapter is wrapped once (on first use) and counts a failed request itself. A
client that does not use ``requests`` (Hydrabase talks over a websocket) calls
``report_lookup_failure()`` where it gives up. Only the thread that opened the
watch is counted.
"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from functools import wraps
from typing import Iterator

import requests

from utils.logging_config import get_logger

logger = get_logger("lookup_failures")

# why a request was not answered, for somebody who looks at the empty list (#3185)
REFUSED = "refused"          # the key or login is missing or not accepted
BUSY = "busy"                # too many requests
UNREACHABLE = "unreachable"  # it is down, or the connection failed

_active = threading.local()
_install_lock = threading.Lock()
_installed = False
_send = None


class LookupFailures:
    """How many requests in the watched block could not be answered."""

    def __init__(self):
        self.count = 0
        # failed requests by (method, url): a retry of the same request that
        # is answered takes its failures back. MusicBrainz throttles with a
        # 503 its client retries; counting those left every lookup "could not
        # ask", so an empty answer was never remembered (dec 11)
        self.pending = {}
        self._why = {}
        self._down = set()

    def failed(self, key, why: str = UNREACHABLE, down: bool = True) -> None:
        """``down`` False: it was answered with a no to this one request (a
        400), asking again in an hour would get the same one"""
        self.count += 1
        self.pending[key] = self.pending.get(key, 0) + 1
        self._why[key] = why
        if down and why != REFUSED:
            self._down.add(key)

    def answered(self, key) -> None:
        self.count -= self.pending.pop(key, 0)
        self._why.pop(key, None)
        self._down.discard(key)

    @property
    def down(self) -> bool:
        """something is still unanswered because the service was down or busy"""
        return bool(self._down)

    @property
    def why(self) -> str:
        """the reason of what is still unanswered, '' when all was. a refused
        key goes first: that one the user can do something about"""
        said = set(self._why.values())
        return next((why for why in (REFUSED, BUSY, UNREACHABLE) if why in said),
                    UNREACHABLE if self.count > 0 else '')


def _could_not_answer(response) -> str:
    """Why a reply says nothing about whether the item exists: a throttle, an
    outage, a refused key. '' for an answer, which a 404 and a normal empty
    result are."""
    status = getattr(response, 'status_code', 200)
    if status >= 400:
        return {404: '', 401: REFUSED, 403: REFUSED, 429: BUSY}.get(status, UNREACHABLE)
    # Deezer reports a spent quota as a 200 with an error body. "Not found" is
    # a DataException and is an answer.
    try:
        content = response.content
        if len(content) < 2048 and b'"error"' in content:
            error = json.loads(content).get('error')
            if isinstance(error, dict) and error.get('type') != 'DataException':
                return REFUSED if error.get('type') == 'OAuthException' else BUSY
    except Exception as e:  # an unreadable body is not evidence of a failure
        logger.debug("could not read a reply body to judge it: %s", e)
    return ''


def _install() -> None:
    global _installed, _send
    with _install_lock:
        if _installed:
            return
        _send = requests.adapters.HTTPAdapter.send

        def send(self, request, *args, **kwargs):
            watcher = getattr(_active, 'watcher', None)
            key = (getattr(request, 'method', None), getattr(request, 'url', None))
            try:
                response = _send(self, request, *args, **kwargs)
            except Exception:
                if watcher is not None:
                    _failed(watcher, key, UNREACHABLE)
                raise
            if watcher is not None:
                why = _could_not_answer(response)
                if why:
                    status = getattr(response, 'status_code', 200)
                    _failed(watcher, key, why, not 400 <= status < 500 or status in (408, 429))
                else:
                    _answered(watcher, key)
            return response

        requests.adapters.HTTPAdapter.send = send
        _installed = True


def _failed(watcher, key, why: str = UNREACHABLE, down: bool = True) -> None:
    if hasattr(watcher, 'failed'):
        watcher.failed(key, why, down)
    else:
        watcher.count += 1


def _answered(watcher, key) -> None:
    if hasattr(watcher, 'answered'):
        watcher.answered(key)


@contextmanager
def watch_lookup_failures() -> Iterator[LookupFailures]:
    """Count the requests this thread makes that could not be answered.

    Every metadata client sends through ``requests``, so this sees a 503 or a
    403 throttle that the client then swallows into an empty result. Requests
    from other threads are not counted.
    """
    _install()
    watcher = LookupFailures()
    previous = getattr(_active, 'watcher', None)
    _active.watcher = watcher
    try:
        yield watcher
    finally:
        _active.watcher = previous


def report_lookup_failure(why: str = UNREACHABLE) -> None:
    """For a client that does not send through ``requests``, or doesn't send at
    all (no key): say that a lookup could not be answered. Costs nothing when
    nobody is watching."""
    watcher = getattr(_active, 'watcher', None)
    if watcher is not None:
        _failed(watcher, object(), why)


def was_refused() -> bool:
    """this thread's watched lookups met a refused key or login: an empty
    answer then says nothing about the item"""
    return getattr(getattr(_active, 'watcher', None), 'why', '') == REFUSED


def was_down() -> bool:
    """this thread's watched lookups met a service that was down or busy: an
    empty answer then only says that nobody was there to ask (#3213)"""
    return bool(getattr(getattr(_active, 'watcher', None), 'down', False))


def watched(work):
    """decorator for a worker's one-item step: ``provider_attempts`` can tell a
    lookup nobody answered from one that found nothing"""
    @wraps(work)
    def watching(*args, **kwargs):
        with watch_lookup_failures():
            return work(*args, **kwargs)
    return watching
