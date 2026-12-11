"""plex home users at sign in (#2612).

an account in a plex home holds several people (the admin, managed users,
invited members), each with their own identity and maybe a pin. after plex
approves the sign-in, the login screen offers the home's users, the way
plex web does, and the one picked signs in as themselves:

- plex.tv switches the account to that home user (with their pin when they
  have one), which is plex's own check of the pin
- the switched token is that user's own: who they are, and whether they can
  see this server, come from it, never from the home admin's account. a
  managed user is never the server owner, so never soulsync's admin

the account token waits here, in memory, for a few minutes between the
approval and the pick. the browser only holds a random key to it (the flask
session is a signed cookie the client can read), and a few wrong pins drop it.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("security.plex_home")

TTL_SECONDS = 300
MAX_PIN_TRIES = 5


class WrongPin(Exception):
    """plex refused the pin"""


@dataclass
class _Pending:
    account_token: str
    users: List[dict]
    expires: float
    tries: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)


_lock = threading.Lock()
_pending: Dict[str, _Pending] = {}


def _flag(value) -> bool:
    return str(value).strip().lower() in ("1", "true")


def _account(account_token: str):
    from plexapi.myplex import MyPlexAccount
    return MyPlexAccount(token=account_token)


def home_users(account_token: str, account=None) -> List[dict]:
    """the users of the account's plex home, [] when it has none (or plex
    won't say: then sign-in goes on as the account, as before)"""
    try:
        account = account or _account(account_token)
        data = account.query(account.HOMEUSERS)
    except Exception as e:  # noqa: BLE001 - no picker is the old flow
        logger.info("Plex sign-in: home users not read, signing in as the account: %s", e)
        return []
    users = []
    for el in list(data) if data is not None else []:
        attrs = getattr(el, "attrib", {}) or {}
        if not attrs.get("id"):
            continue
        thumb = str(attrs.get("thumb") or "")
        users.append({
            "id": str(attrs["id"]),
            "title": str(attrs.get("title") or attrs.get("username") or "Plex user"),
            "thumb": thumb if thumb.startswith("https://") else "",
            "protected": _flag(attrs.get("protected")),
            "admin": _flag(attrs.get("admin")),
        })
    return users


def switch_home_user(account_token: str, user_id: str, pin: str = "", account=None) -> str:
    """the home user's own token. raises WrongPin when plex refuses the pin"""
    from plexapi.exceptions import BadRequest, Unauthorized
    account = account or _account(account_token)
    params = {"pin": pin} if pin else {}
    try:
        data = account.query(f"{account.HOMEUSERS}/{user_id}/switch",
                             account._session.post, params=params)
    except (Unauthorized, BadRequest) as e:
        raise WrongPin() from e
    token = (getattr(data, "attrib", {}) or {}).get("authenticationToken") if data is not None else None
    if not token:
        raise RuntimeError("Plex did not return the home user's token")
    return str(token)


def hold(account_token: str, users: List[dict], now: Optional[float] = None) -> str:
    """keep the approved account for the pick; returns the browser's key"""
    now = time.time() if now is None else now
    key = secrets.token_urlsafe(24)
    with _lock:
        for k in [k for k, p in _pending.items() if p.expires < now]:
            _pending.pop(k, None)
        _pending[key] = _Pending(account_token, users, now + TTL_SECONDS)
    return key


def held(key: Optional[str], now: Optional[float] = None) -> Optional[_Pending]:
    if not key:
        return None
    now = time.time() if now is None else now
    with _lock:
        p = _pending.get(key)
        if p is None or p.expires < now:
            _pending.pop(key, None)
            return None
        return p


def wrong_pin(key: str) -> bool:
    """count a wrong pin; True when the pick is used up and dropped"""
    with _lock:
        p = _pending.get(key)
        if p is None:
            return True
        p.tries += 1
        if p.tries >= MAX_PIN_TRIES:
            _pending.pop(key, None)
            return True
        return False


def drop(key: Optional[str]) -> None:
    with _lock:
        _pending.pop(key or "", None)


def public_users(users: List[dict]) -> List[dict]:
    """what the login screen is shown: no tokens, nothing but the picker's"""
    return [{"id": u["id"], "title": u["title"], "thumb": u["thumb"], "protected": u["protected"]}
            for u in users]


def _reset_for_tests() -> None:
    with _lock:
        _pending.clear()
