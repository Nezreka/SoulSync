"""a server playlist put in its source's order, by the tracks already on it.

the align button in the server editor and the sync of your own playlists
both end here. reconcile only adds and removes, so a playlist you reordered
in soulsync kept its old order on the server until someone pressed align
(#2374). nothing here adds a track: it reorders what the playlist holds, the
same plan the align button uses (``plan_align_rewrite``).
"""

from __future__ import annotations

from typing import Any, List, Optional

from utils.logging_config import get_logger

logger = get_logger("sync.playlist_order")

#: the servers that can reorder a playlist in place
SERVERS = ("navidrome", "plex", "jellyfin")


def server_playlist_ids(server_type: str, client: Any, playlist_id: Any,
                        playlist_name: str = "") -> List[str]:
    """the playlist's track ids on the server, in its current order"""
    if server_type == "navidrome":
        return [str(t.ratingKey) for t in (client.get_playlist_tracks(playlist_id) or [])
                if getattr(t, "ratingKey", None)]
    if server_type == "plex":
        return [str(i) for i in (client.get_playlist_track_ids(playlist_id, playlist_name) or [])]
    if server_type == "jellyfin":
        return [str(i) for i in (client.get_playlist_track_ids(playlist_id) or [])]
    return []


def write_server_order(server_type: str, client: Any, playlist_id: Any,
                       playlist_name: str, ordered: List[str]) -> bool:
    """rewrite the playlist in this order (every id already on it)"""
    if server_type == "navidrome":
        return bool(client.rewrite_playlist_order(playlist_id, playlist_name, ordered))
    if server_type in ("plex", "jellyfin"):
        return bool(client.reorder_playlist(playlist_id, playlist_name, ordered))
    return False


def align_after_sync(server_type: str, client: Any, playlist_name: str,
                     desired_ids: List[str], *, playlist_id: Optional[str] = None,
                     extras_in_place: bool = False) -> str:
    """put the synced playlist in the order the sync wrote it from. a track
    someone added on the server stays, after the rest, or with
    ``extras_in_place`` (a curated mirror, #2506) right after the track it
    followed there. answers 'aligned', 'in_order', 'skipped' (nothing to
    compare, or the playlist changed under us) or 'failed'. never raises."""
    if server_type not in SERVERS or client is None:
        return "skipped"
    desired = [str(i) for i in desired_ids if str(i or "")]
    if len(desired) < 2:
        return "skipped"
    try:
        if playlist_id is None:
            found = client.get_playlist_by_name(playlist_name)
            playlist_id = getattr(found, "id", None) if found else None
        if playlist_id is None:
            return "skipped"
        current = server_playlist_ids(server_type, client, playlist_id, playlist_name)
        from core.sync.playlist_edit import plan_align_keep_extras_in_place, plan_align_rewrite
        ordered = (plan_align_keep_extras_in_place(current, desired) if extras_in_place
                   else plan_align_rewrite(current, desired, keep_extras=True))
        if ordered is None:
            return "skipped"
        if ordered == current:
            return "in_order"
        if write_server_order(server_type, client, playlist_id, playlist_name, ordered):
            logger.info("put '%s' on %s in its playlist order (%d tracks)",
                        playlist_name, server_type, len(ordered))
            return "aligned"
        return "failed"
    except Exception as exc:  # noqa: BLE001 - the sync itself already landed
        logger.warning("could not put '%s' in order on %s: %s", playlist_name, server_type, exc)
        return "failed"


def follows_its_order(sync_id: Any, profile_id: Optional[int] = None, db: Any = None) -> bool:
    """the sync is of a soulsync playlist, so the server follows its order:
    your own (its order is set in soulsync) and a mirror (its order is its
    source's, and the sync wrote it in that order; a re-ordered spotify
    playlist kept its old order on the server). anything else, or a playlist
    we can't read, is left alone."""
    from core.sync.mirrored_server_link import mirrored_pk_from_sync_id
    pk = mirrored_pk_from_sync_id(sync_id)
    if pk is None:
        return False
    try:
        if db is None:
            from database.music_database import MusicDatabase
            db = MusicDatabase()
        row = db.get_mirrored_playlist(pk, profile_id=profile_id) if profile_id else \
            db.get_mirrored_playlist(pk)
        return bool(row)
    except Exception as exc:  # noqa: BLE001 - unsure: leave the order alone
        logger.debug("playlist order check for %s failed: %s", sync_id, exc)
        return False


def is_curated_mirror(sync_id: Any, profile_id: Optional[int] = None, db: Any = None) -> bool:
    """the sync is of a curated mirror (#2506): the server follows its order
    in every sync mode, and songs added on the server keep their place."""
    from core.sync.mirrored_server_link import mirrored_pk_from_sync_id
    pk = mirrored_pk_from_sync_id(sync_id)
    if pk is None:
        return False
    try:
        if db is None:
            from database.music_database import MusicDatabase
            db = MusicDatabase()
        row = db.get_mirrored_playlist(pk, profile_id=profile_id) if profile_id else \
            db.get_mirrored_playlist(pk)
        return bool(row and row.get('curated'))
    except Exception as exc:  # noqa: BLE001 - unsure: a plain mirror
        logger.debug("curated check for %s failed: %s", sync_id, exc)
        return False


__all__ = ["align_after_sync", "follows_its_order", "is_curated_mirror",
           "server_playlist_ids", "write_server_order"]
