"""take back what a music app changed on a My Playlist's server copy (#2561).

a my playlist syncs one way: soulsync writes the server playlist. add a song
to it in a navidrome app and the next sync (replace mode) took it off again,
or (append mode) it stayed there and never showed in soulsync.

with keep_server_edits on, each sync reads the server playlist first and
compares it with what the last sync left there (each row's library_track_id
and server_placement, stamped by core/discovery/sync):

- a server track no row knows was added in an app: it goes on the playlist
- a row the last sync put on the server that the server no longer holds was
  removed in an app: it comes off

a row the server never had (not on the server yet, or added in soulsync
since) is left alone, so a sync that hasn't run yet can't read as a removal.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("playlists.server_edits")

# placements that say the last sync saw the track on the server playlist
_WAS_ON_SERVER = ("on_playlist", "duplicate")


def _server_id(extra: Any) -> str:
    from core.sync.server_placement import norm_id
    if not isinstance(extra, dict) or extra.get("library_track_id_kind") != "server":
        return ""
    return norm_id(extra.get("library_track_id"))


def plan(rows: List[Dict[str, Any]], server_ids: Iterable[Any]) -> Dict[str, Any]:
    """which rows came off on the server and which server ids are new.

    pure. ``rows`` are the playlist's tracks (extra_data parsed), in order."""
    from core.sync.server_placement import norm_id
    held = [norm_id(s) for s in server_ids if norm_id(s)]
    held_set = set(held)
    known = {_server_id(r.get("extra_data")) for r in rows} - {""}
    removed = []
    # an empty read is more likely a glitch or a wiped playlist than someone
    # taking every song off one by one: never empty a playlist from it
    if held_set:
        removed = [i for i, r in enumerate(rows)
                   if (r.get("extra_data") or {}).get("server_placement") in _WAS_ON_SERVER
                   and _server_id(r.get("extra_data"))
                   and _server_id(r.get("extra_data")) not in held_set]
    added: List[str] = []
    for sid in held:
        if sid not in known and sid not in added:
            added.append(sid)
    return {"removed": removed, "added": added}


def _same_song(track: Dict[str, Any]) -> tuple:
    """exact title and artist, so a remix added on the server still goes in"""
    return (" ".join(str(track.get("artist_name") or "").casefold().split()),
            " ".join(str(track.get("track_name") or "").casefold().split()))


def _added_track(db: Any, server_id: str, server_source: str) -> Optional[Dict[str, Any]]:
    found = db.get_track_by_server_id(server_id, server_source)
    if found is None or not (found.title or "").strip():
        return None
    artist = (found.track_artist or found.artist_name or "").strip()
    if not artist:
        return None
    return {
        "track_name": found.title.strip(),
        "artist_name": artist,
        "album_name": (found.album_title or "").strip(),
        "duration_ms": int(found.duration or 0),
        "image_url": None,
        "source_track_id": None,
        # what the sync would stamp: the next pull knows it came from there
        "extra_data": {
            "in_library": True,
            "library_track_id": server_id,
            "library_track_id_kind": "server",
            "library_checked_via": "server_edit",
            "server_placement": "on_playlist",
        },
    }


def pull_server_edits(db: Any, playlist: Dict[str, Any], server_ids: Optional[Iterable[Any]],
                      server_source: str) -> Dict[str, int]:
    """apply what the server playlist says changed. ``server_ids`` None (it
    couldn't be read) changes nothing."""
    out = {"added": 0, "removed": 0}
    if server_ids is None or not server_source:
        return out
    from core.playlists import user_playlists as UP
    if not UP.is_user_playlist(playlist) or not playlist.get("keep_server_edits"):
        return out
    server_ids = list(server_ids)
    with UP._edit_lock:
        rows = UP._stored_tracks(db, playlist["id"])
        steps = plan(rows, server_ids)
        # a server rescan can hand a song a new id: the old one then knows no
        # library track, and that's not someone removing it
        gone = {i for i in steps["removed"]
                if db.get_track_by_server_id(_server_id(rows[i].get("extra_data")), server_source)
                is not None}
        have = {_same_song(r) for i, r in enumerate(rows) if i not in gone}
        new_rows = []
        for sid in steps["added"]:
            track = _added_track(db, sid, server_source)
            # the same song under its new id, or twice on the server
            if track is None or _same_song(track) in have:
                continue
            have.add(_same_song(track))
            new_rows.append(track)
        if not gone and not new_rows:
            return out
        kept = [r for i, r in enumerate(rows) if i not in gone]
        UP._write(db, playlist, kept + new_rows)
    out = {"added": len(new_rows), "removed": len(gone)}
    logger.info("playlist %s took back the server's edits: %d added, %d removed",
                playlist.get("id"), out["added"], out["removed"])
    return out


__all__ = ["plan", "pull_server_edits"]
