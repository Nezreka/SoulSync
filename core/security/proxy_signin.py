"""sign in through an auth proxy as a profile.

the proxy (authelia, authentik, oauth2-proxy) already said who the person
is in its user header (core/security/auth_proxy.py, from a trusted peer
only, never X-Forwarded-For). this maps that name to a soulsync profile:

- linked once: an admin types the proxy username on a profile, or the
  person confirms on their first visit with that profile's password or pin.
  after that the header signs them straight in as that profile
- not linked and auto-create off (the default): nothing changes from
  before. the header still gets past the launch pin, and the person picks
  or signs in like anyone else, then can link
- auto-create on: an unknown name gets a new profile on the sign-up
  template. a groups header can pick a different template per group. a
  group makes someone an admin only when that group is in the admin groups
  setting, which is empty by default
- a profile's permissions are set when it's made and never again from a
  header: a later request with other groups changes nothing. the admin
  changes people in soulsync
- a session that signed in through the proxy lasts only while the proxy
  keeps sending the same name. a different name, or none, ends it
- while sign-in is oidc only (#1839) the proxy signs no one in

the trusted peer rule is auth_proxy.request_proxy_user's, unchanged.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from utils.logging_config import get_logger

logger = get_logger("security.proxy_signin")

GROUPS_HEADER_KEY = "security.auth_proxy_groups_header"
GROUP_TEMPLATES_KEY = "security.auth_proxy_group_templates"
ADMIN_GROUPS_KEY = "security.auth_proxy_admin_groups"
AUTO_CREATE_KEY = "security.auth_proxy_auto_create"
LOGOUT_URL_KEY = "security.auth_proxy_logout_url"

# the session remembers which proxy name signed it in
SESSION_KEY = "proxy_user"

USER_MAX = 200
_CACHE_TTL = 5.0

_lock = threading.Lock()
_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()


def clean_user(raw: Any) -> str:
    """a proxy username as stored: trimmed, no control characters, capped"""
    text = str(raw or "").strip()
    if not text or len(text) > USER_MAX or re.search(r"[\x00-\x1f\x7f]", text):
        return ""
    return text


def _group_list(raw: Any) -> List[str]:
    if isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        items = str(raw or "").split(",")
    return [g.strip() for g in items if g and g.strip()]


def request_groups(request, config_get) -> List[str]:
    """the groups header, comma separated. only read once the user header
    was trusted (the caller checks that first)"""
    try:
        name = (config_get(GROUPS_HEADER_KEY, "") or "").strip()
    except Exception:  # noqa: BLE001
        return []
    if not name:
        return []
    try:
        return _group_list(request.headers.get(name) or "")
    except Exception:  # noqa: BLE001
        return []


def group_templates(config_get) -> List[Dict[str, Any]]:
    """[{group, template_id}] in the admin's order, junk rows dropped"""
    try:
        raw = config_get(GROUP_TEMPLATES_KEY, []) or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    if not isinstance(raw, list):
        return out
    for row in raw:
        if not isinstance(row, dict):
            continue
        group = str(row.get("group") or "").strip()
        try:
            tid = int(row.get("template_id"))
        except (TypeError, ValueError):
            continue
        if group:
            out.append({"group": group, "template_id": tid})
    return out


def template_for(groups: List[str], mapping: List[Dict[str, Any]]) -> Optional[int]:
    """the first mapped group the person is in, in the admin's order"""
    have = set(groups)
    for row in mapping:
        if row["group"] in have:
            return row["template_id"]
    return None


def is_admin_by_group(groups: List[str], config_get) -> bool:
    """only when the admin named admin groups. empty means no one"""
    try:
        admin = _group_list(config_get(ADMIN_GROUPS_KEY, "") or "")
    except Exception:  # noqa: BLE001
        return False
    return bool(admin) and any(g in groups for g in admin)


def logout_url(config_get) -> Optional[str]:
    """the proxy's sign-out address, or None. an absolute http(s) url or a
    path on this host. anything else (javascript:, //elsewhere) is dropped"""
    try:
        raw = str(config_get(LOGOUT_URL_KEY, "") or "").strip()
    except Exception:  # noqa: BLE001
        return None
    if not raw or any(c in raw for c in "\"'<> \t\r\n\\"):
        return None
    if raw.startswith("/") and not raw.startswith("//"):
        return raw
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return raw
    return None


# -- the link --

def forget(user: Optional[str] = None) -> None:
    with _cache_lock:
        if user is None:
            _cache.clear()
        else:
            _cache.pop(user, None)


def linked_profile(db, user: str, *, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """the profile linked to this proxy name, or None. raises on a read error"""
    now = time.monotonic() if now is None else now
    with _cache_lock:
        hit = _cache.get(user)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]
    row = db.get_profile_by_proxy_user(user)
    with _cache_lock:
        _cache[user] = (now, row)
    return row


def usable(profile: Optional[Dict[str, Any]]) -> bool:
    if not profile or profile.get("is_guest"):
        return False
    return not (profile.get("disabled") and not profile.get("is_admin"))


@dataclass
class LinkResult:
    ok: bool
    error: Optional[str] = None
    status: int = 200


def link(db, profile_id: int, user: str) -> LinkResult:
    """link a proxy name to a profile. one name, one profile, and the guest
    never gets one"""
    user = clean_user(user)
    if not user:
        return LinkResult(False, "That isn't a username the proxy could send.", 400)
    with _lock:
        prof = db.get_profile(int(profile_id))
        if not prof:
            return LinkResult(False, "Profile not found", 404)
        if prof.get("is_guest"):
            return LinkResult(False, "The Guest profile can't be linked.", 400)
        holder = db.get_profile_by_proxy_user(user)
        if holder and int(holder["id"]) != int(profile_id):
            return LinkResult(False, "That proxy username is linked to another profile.", 409)
        if not db.set_profile_proxy_user(int(profile_id), user):
            return LinkResult(False, "Couldn't save the link.", 500)
    forget()
    logger.info("Auth proxy: profile %s linked to a proxy username", profile_id)
    return LinkResult(True)


def unlink(db, profile_id: int) -> LinkResult:
    with _lock:
        if not db.set_profile_proxy_user(int(profile_id), None):
            return LinkResult(False, "Profile not found", 404)
    forget()
    return LinkResult(True)


def _create(db, user: str, groups: List[str], config_get) -> Optional[int]:
    """a new profile for this proxy name: the sign-up template, or the one
    its group maps to, admin only by an admin group"""
    from core.security.oidc_signin import _create_profile
    from core.security.signup_defaults import signup_access
    from core.permission_store import move_signup_settings, place_on_template
    move_signup_settings(db, config_get)
    pid = _create_profile(db, user, can_download=False, access=signup_access(config_get))
    if pid is None:
        return None
    if not db.set_profile_proxy_user(int(pid), user):
        # a profile no one can reach is worse than none
        db.delete_profile(int(pid))
        return None
    if is_admin_by_group(groups, config_get):
        if not db.update_profile(int(pid), is_admin=1):
            logger.warning("Auth proxy: profile %s should be an admin by group, saving that failed", pid)
        else:
            logger.info("Auth proxy: made profile %s for a proxy user, an admin by group", pid)
        return pid
    tid = template_for(groups, group_templates(config_get))
    if tid is not None and not place_on_template(db, pid, tid):
        logger.warning("Auth proxy: profile %s stays on the sign-up template, template %s is gone", pid, tid)
    logger.info("Auth proxy: made profile %s for a proxy user", pid)
    return pid


def profile_for(db, user: str, groups: List[str], config_get) -> Optional[Dict[str, Any]]:
    """the profile this proxy name signs in as: the linked one, or a new one
    when auto-create is on. None for no sign-in (not linked, or can't)"""
    prof = linked_profile(db, user)
    if prof is not None:
        return prof if usable(prof) else None
    try:
        auto = bool(config_get(AUTO_CREATE_KEY, False))
    except Exception:  # noqa: BLE001
        auto = False
    if not auto:
        return None
    with _lock:
        # someone else's request may have made it while this one waited
        prof = db.get_profile_by_proxy_user(user)
        if prof is None:
            pid = _create(db, user, groups, config_get)
            if pid is None:
                return None
            prof = db.get_profile_by_proxy_user(user)
    forget(user)
    return prof if usable(prof) else None


def apply(request, sess, db, config_manager, *, sign_in: Callable[[int], None],
          sign_out: Callable[[], None]) -> None:
    """the before_request step: end a proxy session the proxy no longer
    vouches for, and sign the proxy's user in as their profile"""
    from core.security.auth_proxy import request_proxy_user
    get = config_manager.get if config_manager else None
    user = clean_user(request_proxy_user(request, get)) if get else ""
    signed_by = sess.get(SESSION_KEY)
    if signed_by and signed_by != user:
        logger.info("Auth proxy: session ended, the proxy no longer sends that user")
        sign_out()
        signed_by = None
    if not user:
        return
    from core.security import oidc_only
    if oidc_only.is_on(config_manager):
        return
    try:
        prof = profile_for(db, user, request_groups(request, get), get)
    except Exception as e:  # noqa: BLE001 - can't tell who: sign no one in
        logger.warning("Auth proxy: couldn't look up the proxy user: %s", e)
        return
    if prof is None:
        if signed_by:
            sign_out()   # unlinked or turned off since
        return
    pid = int(prof["id"])
    if signed_by == user and sess.get("profile_id") == pid and sess.get("login_authenticated"):
        return
    sign_in(pid)
    sess[SESSION_KEY] = user


def _reset_for_tests() -> None:
    forget()


__all__ = ["SESSION_KEY", "clean_user", "request_groups", "group_templates", "template_for",
           "is_admin_by_group", "logout_url", "linked_profile", "link", "unlink", "profile_for",
           "apply", "usable"]
