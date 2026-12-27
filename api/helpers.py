"""
Shared response helpers for the SoulSync public API.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Optional, Set
from flask import jsonify

_AGO = re.compile(r"^(\d{1,4})\s*([mhdw])$")
_AGO_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def api_success(data, pagination=None, status=200):
    """Wrap a successful response in the standard envelope."""
    return jsonify({
        "success": True,
        "data": data,
        "error": None,
        "pagination": pagination,
    }), status


def api_error(code, message, status=400):
    """Wrap an error response in the standard envelope."""
    return jsonify({
        "success": False,
        "data": None,
        "error": {"code": code, "message": message},
        "pagination": None,
    }), status


def build_pagination(page, limit, total):
    """Build a pagination dict from page/limit/total."""
    total_pages = max(1, (total + limit - 1) // limit)
    return {
        "page": page,
        "limit": limit,
        "total": total,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_prev": page > 1,
    }


def parse_pagination(request, default_limit=50, max_limit=200):
    """Extract and validate page/limit from a Flask request."""
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (ValueError, TypeError):
        page = 1
    try:
        limit = min(max_limit, max(1, int(request.args.get("limit", default_limit))))
    except (ValueError, TypeError):
        limit = default_limit
    return page, limit


def parse_when(raw, *, end=False) -> Optional[datetime]:
    """A time somebody names, in utc: an ISO date or time (utc when it names no
    zone), or how long ago (30m, 24h, 7d, 2w). With ``end`` a date means the end
    of that day. None for nothing, ValueError for anything else."""
    raw = str(raw or "").strip()
    if not raw:
        return None
    ago = _AGO.match(raw.lower())
    if ago:
        return datetime.now(timezone.utc) - timedelta(**{_AGO_UNITS[ago[2]]: int(ago[1])})
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if end and len(raw) == 10:
            when += timedelta(days=1)
        return when.astimezone(timezone.utc) if when.tzinfo else when.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError(f"{raw!r} is no time: send a date, an ISO time, or how long ago like 24h or 7d.") from None


def parse_fields(request) -> Optional[Set[str]]:
    """Parse ?fields=id,name,thumb_url into a set. Returns None if not specified."""
    raw = request.args.get("fields", "").strip()
    if not raw:
        return None
    return {f.strip() for f in raw.split(",") if f.strip()}


def own_key_profile() -> Optional[int]:
    """the profile whose own api key this request carries, or None"""
    from flask import g, has_request_context
    key = getattr(g, "profile_key", None) if has_request_context() else None
    return int(key["profile_id"]) if key else None


def member_key_request() -> bool:
    """a profile's own api key that isn't an admin's: held to what the same
    person may do on the web"""
    from flask import g
    return own_key_profile() is not None and not getattr(g, "is_admin", False)


def parse_profile_id(request, default: int = 1) -> int:
    """Extract profile_id from X-Profile-Id header or ?profile_id query param.

    a profile's own api key (spk_) is that profile: a member's whatever the
    request names, an admin's until it names someone."""
    own = own_key_profile()
    if own is not None:
        if member_key_request():
            return own
        default = own
    try:
        header = request.headers.get("X-Profile-Id")
        if header:
            return max(1, int(header))
        param = request.args.get("profile_id")
        if param:
            return max(1, int(param))
    except (ValueError, TypeError):
        pass
    return default


def _admin_key_request() -> bool:
    """true when the request carries a valid admin-scope api key.

    an admin key is admin-minted, so it may act for any profile just like an
    admin session. is_admin_request() can't see that with require login (or
    the launch pin) on: it answers False for any request without a signed-in
    session before it reads g.is_admin. a read key never counts here.
    """
    try:
        from api.auth import SCOPE_ADMIN, key_scope, matched_api_key
        record = matched_api_key()
        return record is not None and key_scope(record) == SCOPE_ADMIN
    except Exception:
        return False


def may_name_profile(request) -> bool:
    """may this caller say whose data it is acting on.

    an admin session, an admin-scope api key, and a key-authed /api/v1 caller
    may. a plain member, the guest and a read key outside /api/v1 may not.
    """
    from core.profile_context import is_admin_request

    try:
        path = request.path or ''
    except RuntimeError:
        path = ''
    return path.startswith('/api/v1/') or is_admin_request() or _admin_key_request()


def acting_profile_id(request, requested=None) -> int:
    """whose data a session-ui call reads and writes.

    the session's profile, always, for a plain member: a header, query or
    body profile_id from them is ignored, so they can't read or edit another
    profile's lists by naming it. an admin (who may look after anyone), an
    admin-scope api key and a key-authed /api/v1 caller may name one, via
    ``requested`` or the X-Profile-Id header / ?profile_id param.
    """
    from core.profile_context import get_current_profile_id

    session_pid = get_current_profile_id()
    if may_name_profile(request):
        if requested not in (None, ''):
            try:
                return max(1, int(requested))
            except (TypeError, ValueError):
                pass
        return parse_profile_id(request, default=session_pid or 1)
    return session_pid


def named_profile_id(request, body=None) -> Optional[int]:
    """the profile a caller named (body profile_id, X-Profile-Id or
    ?profile_id), when it may name one: an admin, an admin key or a v1 key.
    None when it named nobody or may not, so the route keeps its own default
    (#2429, #2430: a request front end acting for the person who asked)"""
    if not may_name_profile(request):
        return None
    requested = (body or {}).get('profile_id') if isinstance(body, dict) else None
    named = requested not in (None, '') or bool(
        request.headers.get('X-Profile-Id') or request.args.get('profile_id'))
    return acting_profile_id(request, requested) if named else None


def _whole_number(raw) -> Optional[int]:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 1 else None
    if isinstance(raw, str) and raw.strip().isdigit():
        value = int(raw.strip())
        return value if value >= 1 else None
    return None


def target_profile_or_error(request, requested=None):
    """acting_profile_id for a route that makes or reads something FOR a profile.

    returns ``(profile_id, None)`` or ``(None, (response, status))``. a member
    always gets their own profile and never an error from what they sent. a
    caller who may name one gets a 400 for a profile id that isn't a whole
    number, and for the guest or a turned-off profile, and a 404 for a profile
    that doesn't exist, instead of acting_profile_id's quiet fallback.
    """
    from core.profile_context import get_current_profile_id

    if not may_name_profile(request):
        return get_current_profile_id(), None
    for raw in (requested, request.headers.get('X-Profile-Id'), request.args.get('profile_id')):
        if raw in (None, ''):
            continue
        if _whole_number(raw) is None:
            return None, (jsonify({"success": False, "error": "profile_id must be a whole number"}), 400)
    pid = acting_profile_id(request, requested)
    if pid == get_current_profile_id():
        return pid, None
    from database.music_database import get_database
    try:
        profile = get_database().get_profile(pid, raise_errors=True)
    except Exception:
        return None, (jsonify({"success": False, "error": "could not read that profile"}), 500)
    if not profile:
        return None, (jsonify({"success": False, "error": f"no profile {pid}"}), 404)
    if profile.get('is_guest'):
        return None, (jsonify({"success": False, "error": "the guest profile keeps nothing"}), 400)
    if profile.get('disabled') and not profile.get('is_admin'):
        return None, (jsonify({"success": False, "error": "that profile is turned off"}), 400)
    return pid, None


def download_permission_error():
    """A 403 response when the current profile may not download, else ``None``.

    "Can download" is one switch per profile, not one per media type, so
    podcasts and audiobooks answer to the same checkbox music and video
    already answer to. Profile 1 is the admin and is always allowed.

    The profile is resolved from the SESSION, never from the request. There is
    a parse_profile_id() helper that reads an X-Profile-Id header, and it is
    the right tool for scoping data (whose wishlist am I reading) — but it is
    caller-supplied, so using it to authorise an action means the caller votes
    on its own permissions: omit the header and the check reads profile 1 and
    waves everything through. It takes no argument for that reason. Tests
    patch get_current_profile_id, not an override parameter.

    Mirrors the music side's ``check_download_permission``, which resolves the
    same way, so callers read the same: ``err = download_permission_error()``
    then ``if err: return err``. It lives here rather than in web_server so the
    isolated blueprints can use it without importing the app.
    """
    from core.permissions import PROFILE_UNREADABLE, download_denied_reason, strict_profile_getter
    from core.profile_context import get_current_profile_id

    def _db():
        from database.music_database import get_database

        return get_database()

    # raises on a read error: unreadable is not "allowed"
    reason = download_denied_reason(get_current_profile_id(), strict_profile_getter(_db))
    if reason:
        return jsonify({"success": False, "error": reason}), (503 if reason == PROFILE_UNREADABLE else 403)
    return None


def media_download_error(permission: str):
    """download_permission_error for one kind of media (#2166): when the
    request carries a permission map (every signed-in profile behind the
    profile gate), ``permission`` (books.get, podcasts.get) on "download" in
    that map, under the global policy, is the whole answer: getting books or
    episodes is its own row, so a member who asks first for music can still
    get audiobooks right away, and the other way round (follow-up 14). with
    no map (an api key, or a helper unit-tested without the gate) the
    profile's one download switch answers, as before. the permission names
    the media, never the profile: that is still the session's."""
    from flask import g, has_request_context

    from core.permissions import map_refuses, refusal
    try:
        has_map = has_request_context() and "perms" in g
    except Exception:  # noqa: BLE001 - can't tell, the switch answers
        has_map = False
    if has_map:
        return refusal(permission) if map_refuses(permission, "download") else None
    return download_permission_error()


def media_asks_first(permission: str) -> bool:
    """True when the current request's permission map says ``permission``
    (books.get, podcasts.get) is Ask first: not right away, but asking is
    allowed (#2188). the caller files a request for an admin instead of
    downloading. no map (an api key, a bare test app) never asks: the
    download switch answers there, as before."""
    from flask import g, has_request_context

    from core.permissions import map_refuses
    try:
        has_map = has_request_context() and "perms" in g
    except Exception:  # noqa: BLE001 - can't tell, nothing asks
        return False
    return bool(has_map) and map_refuses(permission, "download") and not map_refuses(permission, "ask")
