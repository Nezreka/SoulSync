"""A mix recipe kept as a playlist that renews with it.

"Keep this one" is a copy of the day. This is the other kind: one playlist
that always has the recipe's current songs, so it syncs to your server,
downloads what's missing and plays in every app like any other playlist. It is
a mirrored playlist whose source id is the recipe (``recipe-7``); a kept copy
has the day in its id too (``recipe-7-2026-12-22T...``).

Whatever renews the recipe writes it here (recipes.get_or_build), and the
hourly automation renews the ones that came due with nobody looking.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("personalized.recipe_playlist")

SOURCE = "soulsync_mix"
_FOLLOWS = re.compile(r"recipe-(\d+)")
_writing = threading.Lock()


def recipe_of(playlist: Optional[Dict[str, Any]]) -> Optional[int]:
    """the recipe this playlist renews with, None for every other playlist (a
    kept copy too)"""
    if (playlist or {}).get("source") != SOURCE:
        return None
    m = _FOLLOWS.fullmatch(str(playlist.get("source_playlist_id") or ""))
    return int(m.group(1)) if m else None


def _kept_up(database, profile_id: Optional[int] = None) -> List[Tuple[int, int]]:
    """(recipe id, playlist id) of the ones that renew, everybody's without a
    profile"""
    with database._get_connection() as conn:
        mine = " AND profile_id = ?" if profile_id is not None else ""
        rows = conn.execute(f"SELECT id, source, source_playlist_id FROM mirrored_playlists WHERE source = ?{mine}",
                            [SOURCE, *([int(profile_id)] if profile_id is not None else [])]).fetchall()
    named = [(recipe_of({"source": r[1], "source_playlist_id": r[2]}), int(r[0])) for r in rows]
    return [(recipe_id, playlist_id) for recipe_id, playlist_id in named if recipe_id]


def followed(database, profile_id: int) -> Dict[int, int]:
    """{recipe id: playlist id} for the mix cards"""
    return dict(_kept_up(database, profile_id))


def as_rows(tracks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """a mix's songs as playlist rows: one you own says which song it is, one
    you don't says which service's id it has, so neither is searched for again"""
    from core.playlists.user_playlists import clean_track
    rows = []
    for t in tracks:
        artists = [a.get("name") if isinstance(a, dict) else a for a in t.get("artists") or []]
        album = t.get("album") if isinstance(t.get("album"), dict) else {}
        images = album.get("images") or []
        source, source_id = t.get("source"), t.get("id")
        for service in ("spotify", "deezer", "itunes"):
            if not source and t.get(f"{service}_track_id"):
                source, source_id = service, t[f"{service}_track_id"]
        row = clean_track({
            "title": t.get("name"), "artist": artists[0] if artists else "", "artists": artists,
            "album": album.get("name"), "duration_ms": t.get("duration_ms"),
            "image_url": images[0].get("url") if images and isinstance(images[0], dict) else None,
            "source": source, "source_id": source_id, "lib2_track_id": t.get("library_track_id")})
        if row:
            rows.append(row)
    return rows


def _songs(rows: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    return [(r["track_name"], r["artist_name"]) for r in rows]


def _write(database, playlist: Dict[str, Any], tracks: List[Dict[str, Any]]) -> None:
    from core.playlists import auto_identify
    from core.playlists.materialize_service import rebuild_after_refill
    from core.playlists.user_playlists import _stored_tracks
    pid, rows = int(playlist["id"]), as_rows(tracks)
    with _writing:
        before = _songs(_stored_tracks(database, pid))
        # a mix that came out empty (a source down) never empties the playlist
        if not rows or _songs(rows) == before:
            return
        # one you made your own (#2506) keeps what you did to it
        if database.mirror_playlist(source=SOURCE, source_playlist_id=playlist["source_playlist_id"],
                                    name=playlist["name"], tracks=rows, profile_id=int(playlist["profile_id"]),
                                    edit=True, refill_of=pid) is None:
            if not database.get_mirrored_playlist(pid):
                return          # deleted while the mix was being built
            raise RuntimeError("the playlist could not be saved")
        after = _stored_tracks(database, pid)
    if _songs(after) != before:
        auto_identify.request_if_unmatched(pid, after)
        rebuild_after_refill(database, playlist)


def _about(name: str) -> str:
    return f"Renews with your {name} mix"


def follow(database, profile_id: int, recipe_id: int, *, kept_apart: bool = False) -> Optional[int]:
    """keep this recipe as a playlist from now on. its id; None when there is
    no such recipe or it has no songs yet. ``kept_apart``: what it downloads
    stays out of the library until it's saved (core/playlists/apart.py)"""
    from core.personalized import recipes as R
    from core.playlists import auto_identify
    there = followed(database, profile_id).get(int(recipe_id))
    if there:
        return there
    payload = R.get_or_build(database, profile_id, recipe_id)
    rows = as_rows((payload or {}).get("tracks") or [])
    if not rows:
        return None
    playlist_id = database.mirror_playlist(
        source=SOURCE, source_playlist_id=f"recipe-{int(recipe_id)}", name=payload["name"], tracks=rows,
        profile_id=profile_id, description=_about(payload["name"]))
    if playlist_id:
        if kept_apart:
            database.update_mirrored_playlist_preferences(playlist_id, profile_id=profile_id, kept_apart=True)
        auto_identify.request_if_unmatched(playlist_id, rows)
    return playlist_id


def let_go(database, profile_id: int, recipe_id: int) -> Optional[int]:
    """stop renewing it. the playlist stays, with the songs it has now, as a
    kept copy"""
    playlist_id = followed(database, profile_id).get(int(recipe_id))
    if not playlist_id:
        return None
    from core.personalized.recipes import _now
    with database._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlists SET source_playlist_id = ?, description = '' WHERE id = ?",
                     (f"recipe-{int(recipe_id)}-{_now().isoformat()}", playlist_id))
        conn.commit()
    return playlist_id


def renewed(database, profile_id: int, recipe_id: int, payload: Dict[str, Any]) -> None:
    """a new mix was built: its playlist gets it. never raises, the mix itself
    is fine"""
    try:
        playlist_id = followed(database, profile_id).get(int(recipe_id))
        playlist = database.get_mirrored_playlist(playlist_id) if playlist_id else None
        if playlist:
            _write(database, playlist, payload.get("tracks") or [])
    except Exception as exc:  # noqa: BLE001 - the hourly check writes it then
        logger.warning("the playlist of mix %s didn't get its new songs: %s", recipe_id, exc)


def renamed(database, profile_id: int, recipe_id: int, was: Any, name: str) -> None:
    """the mix has another name: its playlist goes along, unless you gave the
    playlist a name of its own"""
    playlist_id = followed(database, profile_id).get(int(recipe_id))
    if playlist_id and was != name:
        with database._get_connection() as conn:
            conn.execute("UPDATE mirrored_playlists SET name = ?, description = ? WHERE id = ? AND name = ?",
                         (name, _about(name), playlist_id, was))
            conn.commit()


def refresh(database, playlist: Dict[str, Any]) -> Dict[str, Any]:
    """the playlist's own refresh: the mix as it stands, renewed when it's due.
    {"changed", "count", "added", "removed"}, and "problem" when it can't be"""
    from core.personalized import recipes as R
    from core.playlists.user_playlists import _stored_tracks
    pid, recipe_id = int(playlist["id"]), recipe_of(playlist)
    before = _songs(_stored_tracks(database, pid))
    # a renewed one has written itself here by the time this returns
    payload = R.get_or_build(database, int(playlist["profile_id"]), recipe_id) if recipe_id else None
    if payload is not None:
        _write(database, playlist, payload.get("tracks") or [])
    after = _songs(_stored_tracks(database, pid))
    got = {"changed": after != before, "count": len(after), "added": len(set(after) - set(before)),
           "removed": len(set(before) - set(after))}
    return got if payload is not None else {**got, "problem": "its mix is gone"}


def refresh_due(database, profile_id: Optional[int] = None) -> Dict[str, int]:
    """renew the kept ones (of a profile) that came due. {"checked", "changed", "failed"}"""
    from core.profile_context import reset_background_profile, set_background_profile
    out = {"checked": 0, "changed": 0, "failed": 0}
    for _recipe_id, playlist_id in _kept_up(database, profile_id):
        playlist = database.get_mirrored_playlist(playlist_id)
        if not playlist:
            continue
        # as its owner: what they own, may hear and have blocked
        token = set_background_profile(int(playlist["profile_id"]))
        try:
            got = refresh(database, playlist)
            out["checked"] += 1
            out["changed"] += int(got["changed"])
            out["failed"] += int(bool(got.get("problem")))
        except Exception as exc:  # noqa: BLE001 - one never stops the rest
            out["failed"] += 1
            logger.warning("the playlist of a mix (%s) didn't renew: %s", playlist_id, exc)
        finally:
            reset_background_profile(token)
    return out


__all__ = ["SOURCE", "as_rows", "follow", "followed", "let_go", "recipe_of", "refresh", "refresh_due", "renamed",
           "renewed"]
