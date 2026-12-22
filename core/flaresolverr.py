"""Shared FlareSolverr client.

FlareSolverr is the headless-browser proxy that solves Cloudflare challenges.
Two scrapers lean on it - EXT.to (video torrent search) and the Beatport
scraper (music discovery) - and both speak the same /v1 wire protocol, so the
client lives here once. Each caller keeps its OWN browser session id so one
site's poisoned session never costs the other a re-solve.

A session is a whole Chrome (about 1 GB), so it is kept and reused, and only
closed once nobody has used it for IDLE_CLOSE seconds. Its requests take turns:
two first requests at once make FlareSolverr start two browsers and forget one,
which then runs until somebody kills it. Later ones would share a single tab.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import requests

from utils.logging_config import get_logger

logger = get_logger("flaresolverr")

DEFAULT_FLARESOLVERR_URL = "http://localhost:8191"

# how long a browser stays open after its last page
IDLE_CLOSE = 300.0


class _Session:
    """One named browser on one FlareSolverr: whose turn it is, and since when
    it has been idle. Shared by every client that names it."""

    def __init__(self, base_url: str, session_id: str):
        self.base_url = base_url
        self.session_id = session_id
        self.turn = threading.RLock()
        self.used = 0.0
        self.timer: threading.Timer | None = None

    def touch(self) -> None:
        """A page was just asked for (call with the turn held)."""
        self.used = time.monotonic()
        if self.timer is None:
            self._wait(IDLE_CLOSE)

    def _wait(self, seconds: float) -> None:
        self.timer = threading.Timer(seconds, self._idle)
        self.timer.daemon = True
        self.timer.start()

    def _idle(self) -> None:
        with self.turn:
            left = IDLE_CLOSE - (time.monotonic() - self.used)
            if left > 0:
                self._wait(left)
            else:
                self.destroy()

    def destroy(self) -> None:
        """Close the browser (call with the turn held). The next request opens a new one."""
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        try:
            requests.post(self.base_url + "/v1", timeout=30,
                          json={"cmd": "sessions.destroy", "session": self.session_id})
        except requests.RequestException:
            logger.debug("FlareSolverr session destroy failed", exc_info=True)


_sessions: dict[tuple[str, str], _Session] = {}
_sessions_lock = threading.Lock()


def _session(base_url: str, session_id: str) -> _Session:
    with _sessions_lock:
        return _sessions.setdefault((base_url, session_id), _Session(base_url, session_id))


class FlareSolverrClient:
    def __init__(self, base_url: str, timeout: int = 30, session_id: str = "soulsync"):
        self.base_url = str(base_url or "").rstrip("/")
        self.timeout = timeout
        self.session_id = session_id
        # The clearance FlareSolverr solved, kept so a DIRECT fetch (image bytes,
        # which FlareSolverr cannot stream) can reuse it. See extto_search.clearance().
        self.last_cookies: dict[str, str] = {}
        self.last_user_agent: str = ""

    def close(self) -> None:
        """Throw this browser away (its cookies went stale). Not for tidying up
        after a request: an idle one closes by itself."""
        session = _session(self.base_url, self.session_id)
        with session.turn:
            session.destroy()

    def request(self, method: str, url: str, data: dict[str, str] | None = None) -> tuple[int, str, str]:
        from urllib.parse import urlencode

        payload: dict[str, Any] = {
            "cmd": "request.post" if method.upper() == "POST" else "request.get",
            "url": url,
            "session": self.session_id,
            "maxTimeout": self.timeout * 1000,
        }
        if method.upper() == "POST":
            payload["postData"] = urlencode(data or {})
        session = _session(self.base_url, self.session_id)
        # the one before may take its whole timeout, and there can be a few
        if not session.turn.acquire(timeout=self.timeout * 2 + 10):
            raise RuntimeError("FlareSolverr is busy with other pages, try again in a moment")
        try:
            session.touch()
            r = requests.post(self.base_url + "/v1", json=payload, timeout=self.timeout + 10)
        finally:
            session.used = time.monotonic()
            session.turn.release()
        # FlareSolverr answers a failed solve with HTTP 500 AND a JSON body naming the
        # cause ("Error solving the challenge. Timeout after 20.0 seconds."). This used
        # to raise_for_status() first, which threw that body away and surfaced
        # "500 Server Error: Internal Server Error for url: http://localhost:8191/v1" —
        # a message that names the proxy instead of the problem and reads like
        # FlareSolverr is broken when it is really just out of time.
        try:
            body = r.json()
        except ValueError:
            body = {}
        if body.get("status") != "ok":
            raise RuntimeError(body.get("message")
                               or "FlareSolverr returned HTTP %s" % r.status_code)
        sol = body.get("solution") or {}
        try:
            self.last_cookies = {str(c.get("name")): str(c.get("value"))
                                 for c in (sol.get("cookies") or []) if c.get("name")}
            self.last_user_agent = str(sol.get("userAgent") or "")
        except Exception:   # noqa: BLE001 - clearance is a bonus, never the request
            logger.debug("FlareSolverr clearance capture failed", exc_info=True)
        return int(sol.get("status") or 0), str(sol.get("response") or ""), str(sol.get("url") or url)


def flaresolverr_url() -> str:
    from core.settings import config_manager

    return str(config_manager.get("flaresolverr.url", DEFAULT_FLARESOLVERR_URL) or "").rstrip("/")
