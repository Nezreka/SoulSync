"""User metadata edits — the Manage sidebar's engine.

One edit is three ordered writes:
  1. the local DB (database.video_database.update_item_fields), which also
     records the edited fields in ``locked_fields`` so scans/enrichment leave
     them alone;
  2. a best-effort push to the media server (Plex item.edit with per-field
     locks / Jellyfin full-DTO update with LockedFields), so the server —
     and its own metadata agents — carry the same value;
  3. nothing else: the next scan sees the server echo the pushed value back,
     and the local lock keeps the field stable even if it doesn't.

The push is best-effort by design: an unreachable server never loses the
user's edit (the DB write + lock landed first), it just reports pushed=False
so the UI can say so.
"""

from __future__ import annotations

from utils.logging_config import get_logger

logger = get_logger("video_metadata")

_UNSET = object()


def _resolve_source(source):
    if source is not _UNSET:
        return source
    try:
        from core.video.sources import get_active_video_source
        return get_active_video_source()
    except Exception:   # noqa: BLE001 - no server configured/reachable
        logger.debug("video metadata: no active video source", exc_info=True)
        return None


def _push(db, kind: str, item_id: int, source, *, changes=None, unlock=None) -> dict:
    """Push edits/lock-releases to the item's own server. Never raises."""
    target = db.poster_set_target(kind, item_id)
    if not target or not target.get("server_id"):
        return {"ok": False, "error": "not on a server"}
    src = _resolve_source(source)
    if src is None or getattr(src, "server_name", None) != target.get("server_source"):
        return {"ok": False, "error": "server unavailable"}
    if not hasattr(src, "edit_item_metadata"):
        return {"ok": False, "error": "server does not support edits"}
    return src.edit_item_metadata(target["server_id"], changes or {}, kind=kind,
                                  unlock_fields=unlock or [])


def edit_item(db, kind: str, item_id: int, changes: dict, source=_UNSET) -> dict:
    """Apply user edits: local write + lock, then server push. Raises ValueError
    for invalid fields/values (nothing applied); returns
    {ok, applied, locked, pushed[, push_error]}."""
    res = db.update_item_fields(kind, item_id, changes)
    if res is None:
        return {"ok": False, "error": "item not found"}
    push = _push(db, kind, item_id, source, changes=changes)
    out = {"ok": True, **res, "pushed": bool(push.get("ok"))}
    if not push.get("ok"):
        out["push_error"] = push.get("error")
    return out


def release_lock(db, kind: str, item_id: int, field: str, source=_UNSET) -> dict:
    """Hand a field back: drop the local lock (next scan re-adopts the server
    value) and release the server-side field lock so its agents may refresh it."""
    locks = db.set_field_lock(kind, item_id, field, False)
    if locks is None:
        return {"ok": False, "error": "unknown item or field"}
    push = _push(db, kind, item_id, source, unlock=[field])
    return {"ok": True, "locked": locks, "pushed": bool(push.get("ok"))}


def _watchers_server(db, target, source, watcher, member_token):
    """the server the title is on, signed in as whoever watches: a profile's own
    account through its token, else the shared one. None: nobody to tell"""
    if not target or not target.get("server_id"):
        return None
    if watcher is not None:
        if not member_token:
            return None
        from core.video.member_watch import member_source
        src = member_source(member_token, db=db)
    else:
        src = _resolve_source(source)
    return src if src is not None and getattr(src, "server_name", None) == target.get("server_source") else None


def push_place(db, kind: str, item_id: int, position_ms: int, duration_ms=None, source=_UNSET,
               watcher=None, member_token=None) -> bool:
    """where you are in it, told to the media server, so its own apps go on
    from there. True once the server took it"""
    target = db.poster_set_target(kind, item_id)
    src = _watchers_server(db, target, source, watcher, member_token)
    if src is None or not hasattr(src, "set_progress"):
        return False
    return bool(src.set_progress(target["server_id"], position_ms, duration_ms=duration_ms, kind=kind).get("ok"))


def set_watched(db, kind: str, item_id: int, watched: bool, source=_UNSET,
                push: bool = True, watcher=None, member_token=None) -> dict:
    """Played/unplayed toggle: local state + server markPlayed/markUnplayed.
    push=False keeps it local.

    ``watcher`` a profile id: the toggle is that profile's own (#1941). It
    lands in its own rows, and is played on its OWN server account through
    ``member_token``, never the shared server account; without a token it
    stays local. Marking it on the account keeps the next scan, which reads
    that account, from undoing the click."""
    if not db.set_watch_state(kind, item_id, watched, watcher=watcher):
        return {"ok": False, "error": "item not found"}
    target = db.poster_set_target(kind, item_id) if push else None
    src = _watchers_server(db, target, source, watcher, member_token)
    pushed = src is not None and hasattr(src, "set_watched") \
        and bool(src.set_watched(target["server_id"], watched, kind=kind).get("ok"))
    if push and watcher is None:
        # the same title on the linked second server (core/video/server_links.py)
        try:
            from core.video import server_links
            server_links.push_toggle(db, kind, item_id, watched)
        except Exception:   # noqa: BLE001 - the next compare carries it over
            logger.debug("linked server not told about a watched toggle", exc_info=True)
    # on_server: the item lives on a media server, so an unpushed mark can be undone by its next scan
    return {"ok": True, "watched": watched, "pushed": pushed,
            "on_server": bool(target and target.get("server_id"))}
