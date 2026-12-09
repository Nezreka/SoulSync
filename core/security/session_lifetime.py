"""how long a sign-in lasts in the browser (#2538).

flask's session cookie had no Expires, so it was a browser-session cookie:
closing the browser (or a phone dropping the tab) signed you out, and with
oidc that meant a trip through the provider every time.

``security.session_days`` (30 by default) makes a signed-in session a
permanent cookie that lasts that many days since the last visit: flask
refreshes the cookie on every request (SESSION_REFRESH_EACH_REQUEST), so the
clock slides while the browser is used. 0 keeps the old behaviour, signed out
when the browser closes.

only a session with someone signed in is made permanent. an anonymous visitor
gets no cookie out of this. the setting is read per request, so a change in
settings applies on the next page without a restart.

signing out, the session epoch (sign out everywhere) and the oidc session
checks are unchanged: they still end a session whatever its cookie says.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from flask import session
from flask.sessions import SecureCookieSessionInterface

from utils.logging_config import get_logger

logger = get_logger("security.session_lifetime")

SETTING = "security.session_days"
DEFAULT_DAYS = 30
MIN_DAYS = 0
MAX_DAYS = 365
CHOICES = (0, 1, 7, 30, 90, 365)

# the session key that says someone is signed in
SIGNED_IN_KEY = "profile_id"


def session_days(config_get: Optional[Callable[..., Any]]) -> int:
    """the setting, held to 0..365. unreadable or junk is the default"""
    try:
        raw = config_get(SETTING, DEFAULT_DAYS) if config_get else DEFAULT_DAYS
        if isinstance(raw, bool):
            return DEFAULT_DAYS
        n = int(raw)
    except Exception:  # noqa: BLE001 - a bad setting never breaks a request
        return DEFAULT_DAYS
    return max(MIN_DAYS, min(MAX_DAYS, n))


def check_setting(raw: Any) -> Optional[str]:
    """None when ``raw`` is a value a settings save may store, else why not"""
    if isinstance(raw, bool) or not isinstance(raw, int) or not MIN_DAYS <= raw <= MAX_DAYS:
        return f"Stay signed in is {MIN_DAYS} to {MAX_DAYS} days."
    return None


class _LifetimeSessionInterface(SecureCookieSessionInterface):
    """flask's cookie session, with the lifetime read from the setting on
    each request instead of fixed in app.config at start"""

    def __init__(self, config_get: Callable[..., Any]):
        super().__init__()
        self._config_get = config_get

    def get_expiration_time(self, app, session_):  # noqa: D401 - flask's name
        if not session_.permanent:
            return None
        days = session_days(self._config_get)
        if days <= 0:
            return None
        return datetime.now(timezone.utc) + timedelta(days=days)


def apply(app, config_get: Callable[..., Any]) -> None:
    """install the lifetime on ``app``: a signed-in session is made
    permanent (or not, when the setting is 0) after each request, so the
    sign-in's own response already carries the lasting cookie"""
    app.session_interface = _LifetimeSessionInterface(config_get)

    @app.after_request
    def _session_lifetime(response):
        try:
            if SIGNED_IN_KEY in session:
                want = session_days(config_get) > 0
                # only touch it when it changes: setting it marks the session
                # modified. a permanent one is refreshed every request anyway
                if session.permanent != want:
                    session.permanent = want
        except Exception as e:  # noqa: BLE001 - never break a response over this
            logger.debug("session lifetime not applied: %s", e)
        return response


__all__ = ["SETTING", "DEFAULT_DAYS", "MIN_DAYS", "MAX_DAYS", "CHOICES",
           "session_days", "check_setting", "apply"]
