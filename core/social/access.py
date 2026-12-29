"""may this profile have a page other servers can see? the api asks through the
route's own permission; what goes out by itself (now playing, the daily send)
asks here."""

from __future__ import annotations

from typing import Any

PERMISSION = "music.social"


def allowed(music_db: Any, profile_id: Any) -> bool:
    """fails closed, like every other right"""
    try:
        from core import permission_store
        from core.permissions import can
        return bool(can(permission_store.context_for(music_db, int(profile_id)), PERMISSION))
    except Exception:  # noqa: BLE001
        return False


__all__ = ["PERMISSION", "allowed"]
