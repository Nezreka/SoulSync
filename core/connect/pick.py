"""which profiles a paired device may pick (PAIRING_SPEC.md 4).

a music app only sees profiles with "Use music apps" (music.apps): on for
admins and members by default, off on the Kids template. a turned-off
profile is never offered. the same rule is held on every request the
device makes after its pick (``may_use``), so turning the permission off
stops a device that already picked.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping, Optional

from core.connect import device_tokens as T

logger = logging.getLogger(__name__)

# the permission each kind of app needs
KIND_PERMISSION = {
    T.KIND_MUSIC: "music.apps",
    T.KIND_PLAYER: "music.apps",
}

# what each kind of app may play (core/player/playable.py's item types). a
# kind missing here plays nothing; a new kind adds its line beside its permission.
KIND_ITEM_TYPES = {
    T.KIND_MUSIC: frozenset({"track", "blend"}),
    T.KIND_PLAYER: frozenset({"track", "blend", "movie", "episode", "youtube", "home", "podcast", "audiobook",
                                 "commercial"}),
}


_PLAYER_SECTIONS = ("movies.access", "tv.access", "anime.access", "music.access", "podcasts.access", "audiobooks.access")


def may_use(db, profile: Optional[Mapping[str, Any]], kind: str) -> bool:
    """may a device of this kind act as this profile? fails closed."""
    if not profile:
        return False
    if profile.get("disabled") and not profile.get("is_admin"):
        return False
    perm = KIND_PERMISSION.get(kind)
    if perm is None:
        return False
    from core import permission_store
    from core.permissions import can
    try:
        ctx = permission_store.context_for(db, profile.get("id"))
    except Exception:  # noqa: BLE001
        logger.warning("device pick: no permissions for profile %s", profile.get("id"), exc_info=True)
        return False
    if kind == T.KIND_PLAYER:
        return can(ctx, perm) or any(can(ctx, sec) for sec in _PLAYER_SECTIONS)
    return can(ctx, perm)


def pick_list(db, kind: str, *, login_mode: bool) -> List[Dict[str, Any]]:
    """the profiles a device of this kind may pick, with what each asks
    for at the pick: "password" in login mode, else "pin" when it has one.

    login mode (#2846): everyone signs in as themselves (POST
    /api/devices/me/sign-in), so the list names nobody: only the Guest,
    when it's on. a server's whole directory never reaches a device."""
    out = []
    for p in db.get_all_profiles():
        full = db.get_profile(p["id"]) or {}
        if login_mode and not full.get("is_guest"):
            continue
        if not may_use(db, full, kind):
            continue
        if full.get("is_guest"):
            needs = None  # no pin or password, ever (core/guest.py)
        elif login_mode:
            needs = "password"
        else:
            needs = "pin" if full.get("has_pin") else None
        out.append({"id": full.get("id"), "name": full.get("name"),
                    "avatar_color": full.get("avatar_color"), "avatar_url": full.get("avatar_url"),
                    "needs": needs, "guest": bool(full.get("is_guest"))})
    # the guest is always the last tile
    out.sort(key=lambda p: bool(p.get("guest")))
    return out


def sign_in_view(*, login_mode: bool, sso_only: bool, guest: bool) -> Dict[str, Any]:
    """how a device gets its profile (#2846): ``required`` in login mode, the
    ``methods`` it can use on a device (``password``; none on a single
    sign-on only server), and whether the Guest is there to pick"""
    return {"required": bool(login_mode), "methods": [] if sso_only else ["password"], "guest": bool(guest)}


__all__ = ["KIND_PERMISSION", "may_use", "pick_list", "sign_in_view"]
