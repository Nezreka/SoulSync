"""step-up: prove it's still you before the big stuff.

a browser left signed in shouldn't be enough to mint an api key, pull or
restore a backup, delete a profile, change security settings or make an
invite. those ask for the password (or pin, or a fresh oidc sign-in) again,
and the proof lasts ``security.step_up_minutes`` (15 by default, 1 to 60).

who gets asked:

- a browser session whose profile has something to prove with: a password,
  a pin or an oidc link. a password beats a pin (a pin is 4 digits), and
  while sign-in is oidc only (#1839) only oidc counts
- a profile with none of those is already open to anyone at that screen,
  so there is nothing to ask and the action goes on like before
- a profile with a credential but no way to prove it right now (oidc only
  with oidc broken, say) is refused, never waved through
- a per-profile api key is refused: it can't prove anything
- an admin api key from settings isn't a session and isn't asked, so the
  integrations that use one (invites, the v1 key routes) keep working

the proof lives in the signed session cookie with the profile it was for.
a sign-in, a sign-out or another profile drops it. a sign-in on its own
doesn't count as proof: you prove it again for the action.
"""

from __future__ import annotations

import functools
import time
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("security.step_up")

SETTING = "security.step_up_minutes"
DEFAULT_MINUTES = 15
MIN_MINUTES = 1
MAX_MINUTES = 60

SESSION_AT = "reauth_at"
SESSION_PID = "reauth_pid"

PASSWORD = "password"
PIN = "pin"
OIDC = "oidc"

ERROR = "reauth_required"
UNAVAILABLE = "reauth_unavailable"


def window_minutes(config_get: Optional[Callable[..., Any]]) -> int:
    """the setting, held to 1..60. unreadable or junk is the default"""
    try:
        raw = config_get(SETTING, DEFAULT_MINUTES) if config_get else DEFAULT_MINUTES
        n = int(raw)
    except (TypeError, ValueError, Exception):  # noqa: BLE001
        return DEFAULT_MINUTES
    return max(MIN_MINUTES, min(MAX_MINUTES, n))


def credentials_of(db, profile: Optional[Dict[str, Any]]) -> Dict[str, bool]:
    """which proofs a profile has at all: {'password', 'pin', 'oidc'}"""
    out = {PASSWORD: False, PIN: False, OIDC: False}
    if not profile:
        return out
    out[PASSWORD] = bool(profile.get("has_password"))
    out[PIN] = bool(profile.get("has_pin"))
    try:
        out[OIDC] = bool(db.profile_sign_in_methods(int(profile["id"])).get("oidc"))
    except Exception as e:  # noqa: BLE001 - unreadable reads as linked: ask, don't skip
        logger.debug("step-up: sign-in methods unreadable for %s: %s", profile.get("id"), e)
        out[OIDC] = True
    return out


def methods_for(db, profile: Optional[Dict[str, Any]], config_manager) -> List[str]:
    """the proofs this profile may give right now, best first"""
    have = credentials_of(db, profile)
    from core.security import oidc_only, oidc_signin
    only_oidc = oidc_only.is_on(config_manager)
    out: List[str] = []
    if have[OIDC] and oidc_signin.read_settings(config_manager) is not None:
        out.append(OIDC)
    if not only_oidc:
        # a password beats a pin: never take the 4 digits when there's more
        if have[PASSWORD]:
            out.insert(0, PASSWORD)
        elif have[PIN]:
            out.insert(0, PIN)
    return out


def prove(db, profile: Dict[str, Any], methods: List[str], *, password: Any = None, pin: Any = None) -> Optional[bool]:
    """is this the profile's own password or pin. None: nothing was sent that
    it may prove itself with (``methods``, from methods_for)"""
    if password and PASSWORD in methods:
        return bool(db.verify_profile_password(int(profile["id"]), str(password)))
    if pin and PIN in methods:
        # verify_profile_pin says yes to a profile with no pin, so the method
        # list (has_pin) has to be what let this through
        return bool(profile.get("has_pin")) and bool(db.verify_profile_pin(int(profile["id"]), str(pin)))
    return None


def needs_proof(db, profile: Optional[Dict[str, Any]]) -> bool:
    """has the profile anything to prove with. none = nothing to ask"""
    return any(credentials_of(db, profile).values())


def is_fresh(sess, profile_id, *, minutes: int, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    try:
        at = float(sess.get(SESSION_AT) or 0)
        pid = sess.get(SESSION_PID)
    except (TypeError, ValueError):
        return False
    if not at or pid is None or profile_id is None:
        return False
    try:
        if int(pid) != int(profile_id):
            return False
    except (TypeError, ValueError):
        return False
    # a clock that went backwards doesn't make a proof last longer
    return 0 <= now - at <= minutes * 60


def expires_in(sess, profile_id, *, minutes: int, now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    if not is_fresh(sess, profile_id, minutes=minutes, now=now):
        return 0
    return max(0, int(float(sess.get(SESSION_AT)) + minutes * 60 - now))


def mark(sess, profile_id, *, now: Optional[float] = None) -> None:
    sess[SESSION_AT] = time.time() if now is None else now
    sess[SESSION_PID] = int(profile_id)


def forget(sess) -> None:
    try:
        sess.pop(SESSION_AT, None)
        sess.pop(SESSION_PID, None)
    except Exception:  # noqa: BLE001 - no session, nothing to drop
        logger.debug("step-up: no session to forget")


def _refuse(code: str, message: str, methods: List[str], minutes: int):
    from flask import jsonify
    return jsonify({"success": False, "error": code, "message": message,
                    "reauth": {"methods": methods, "minutes": minutes}}), 403


def refusal(*, db, config_manager, sess, profile_id, profile_key: bool = False,
            admin_key: bool = False, now: Optional[float] = None):
    """None when the caller may go on, else the 403 to send.

    pure over its inputs so the matrix is testable without the app"""
    minutes = window_minutes(getattr(config_manager, "get", None))
    if profile_key:
        return _refuse(UNAVAILABLE, "API keys can't do this. Sign in and do it from the app.", [], minutes)
    if admin_key:
        return None
    if profile_id is None:
        return _refuse(UNAVAILABLE, "Sign in first.", [], minutes)
    try:
        profile = db.get_profile(int(profile_id), raise_errors=True)
    except TypeError:
        profile = db.get_profile(int(profile_id))
    except Exception as e:  # noqa: BLE001 - can't tell what to ask for: refuse
        logger.warning("step-up: profile %s unreadable: %s", profile_id, e)
        return _refuse(UNAVAILABLE, "Couldn't check who you are. Try again in a moment.", [], minutes)
    if not profile:
        return _refuse(UNAVAILABLE, "Sign in first.", [], minutes)
    if not needs_proof(db, profile):
        return None
    if is_fresh(sess, profile_id, minutes=minutes, now=now):
        return None
    methods = methods_for(db, profile, config_manager)
    if not methods:
        return _refuse(UNAVAILABLE, "You can't confirm it's you right now, so this is blocked. "
                       "Check the sign-in settings.", [], minutes)
    return _refuse(ERROR, "Confirm it's you to do this.", methods, minutes)


def changed_security_keys(sec_in: Any, config_manager) -> List[str]:
    """the security.* keys a settings save would really change. the page
    sends whole sections back, and an untouched secret comes back masked or
    empty (core.settings keeps the stored one), so neither counts"""
    if not isinstance(sec_in, dict):
        return []
    sensitive = getattr(config_manager, "_SENSITIVE_PATHS", frozenset())
    sentinel = getattr(config_manager, "REDACTED_SENTINEL", object())
    out = []
    for key, value in sec_in.items():
        path = f"security.{key}"
        if path in sensitive and (value in (None, "") or value == sentinel):
            continue
        try:
            stored = config_manager.get(path, None)
        except Exception:  # noqa: BLE001 - can't tell: it counts
            out.append(key)
            continue
        if stored != value:
            out.append(key)
    return sorted(out)


def request_refusal():
    """the step-up check for the current request, for a route that only
    needs it some of the time (a settings save that touches security)"""
    return _request_refusal()


def _request_refusal():
    """the check for the current request"""
    from flask import g, session

    from core.settings import config_manager
    from database.music_database import get_database
    from api.auth import SCOPE_ADMIN, key_scope, matched_api_key
    profile_key = getattr(g, "profile_key", None) is not None
    admin_key = False
    if not profile_key:
        try:
            record = matched_api_key()
            admin_key = record is not None and key_scope(record) == SCOPE_ADMIN
        except Exception:  # noqa: BLE001 - no key
            admin_key = False
    from core.profile_context import get_current_profile_id
    return refusal(db=get_database(), config_manager=config_manager, sess=session,
                   profile_id=get_current_profile_id(), profile_key=profile_key, admin_key=admin_key)


def recent_auth(view_fn):
    """route decorator: the caller proved it's them in the last few minutes
    (see the module doc). put it under the access decorator (admin_only and
    the rest), so a caller who can't use the route at all is told that first"""
    @functools.wraps(view_fn)
    def wrapper(*args, **kwargs):
        refused = _request_refusal()
        if refused is not None:
            return refused
        return view_fn(*args, **kwargs)
    wrapper._soulsync_step_up = True
    return wrapper


def requires_step_up(view_fn) -> bool:
    """is this view marked @recent_auth, through functools.wraps layers"""
    fn, seen = view_fn, 0
    while fn is not None and seen < 20:
        if getattr(fn, "_soulsync_step_up", False):
            return True
        fn = getattr(fn, "__wrapped__", None)
        seen += 1
    return False


__all__ = ["SETTING", "DEFAULT_MINUTES", "window_minutes", "methods_for", "needs_proof", "is_fresh",
           "expires_in", "mark", "forget", "prove", "refusal", "recent_auth", "requires_step_up",
           "PASSWORD", "PIN", "OIDC", "ERROR", "UNAVAILABLE"]
