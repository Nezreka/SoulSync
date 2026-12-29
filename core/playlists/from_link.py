"""a playlist made from a pasted link that isn't a playlist anywhere else: a
show or a tour on setlist.fm, a drive on google maps, whatever a plugin reads.

both take a while (a tour is ten pages, a drive asks about every town on it),
so looking is a job of its own: ``start`` it, ask ``state`` how it's going, and
``make`` the playlist once you've seen what it would be. a look is kept in
memory for half an hour, and only for the profile that asked.
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from typing import Any, Dict, Optional

from core.concerts_client import parse_setlistfm_url, setlistfm_configured
from core.playlists import road_trip
from core.playlists.source_refs import stable_source_track_id
from core.playlists.sources.base import (
    SOURCE_ROAD_TRIP,
    NormalizedTrack,
    PlaylistDetail,
    PlaylistMeta,
    to_mirror_track_dict,
)
from utils.logging_config import get_logger

logger = get_logger("playlists.from_link")

KEEP_S = 30 * 60
SHOWN = 30               # songs a look lists

NOT_THIS = "That isn't a setlist.fm show or artist, or directions on Google Maps."
NEEDS_KEY = "Setlists need a free setlist.fm key. An admin can add one in Settings > Connections > Concerts."
NO_SETLIST = "Nobody has written down the songs of that one yet."

_lock = threading.Lock()
_looks: Dict[str, Dict[str, Any]] = {}
_turns = threading.BoundedSemaphore(2)      # the services behind this are small


class LinkError(ValueError):
    """can't start on that, in words for the page"""


def kind_of(url: Any) -> Optional[str]:
    if parse_setlistfm_url(url):
        return "setlist"
    return "trip" if road_trip.is_directions_link(url) else None


def _plugin_for(profile_id: int, url: str) -> Optional[Dict[str, Any]]:
    from core.plugins import places
    from database.music_database import get_database
    return places.for_link(get_database(), profile_id, url)


def _from_plugin(profile_id: int, plugin: Dict[str, Any]):
    """a reader like the ones below, for this plugin and this person"""
    def read(url: str, step) -> PlaylistDetail:
        from core.plugins import host, places
        from database.music_database import get_database
        name = plugin["manifest"]["name"]
        step(f"Asking {name}")
        try:
            found = places.songs_of_link(get_database(), profile_id, plugin, url)
        except host.Stopped as exc:
            raise LinkError(f"{name}: {exc}") from None
        except host.Broken:
            raise LinkError(f"{name} has a problem with that link.") from None
        if not found["songs"]:
            raise LinkError(f"{name} found no songs behind that link.")
        return PlaylistDetail(tracks=[
            NormalizedTrack(position=at, track_name=s["track_name"], artist_name=s["artist_name"],
                            album_name=s["album_name"], duration_ms=s["duration_ms"], source_track_id="", extra={})
            for at, s in enumerate(found["songs"], start=1)],
            meta=PlaylistMeta(source="plugin", source_playlist_id=url, name=found["name"],
                              track_count=len(found["songs"]), description=found["about"], extra={}))
    return read


def _setlist(url: str, step) -> PlaylistDetail:
    from core.playlists.sources.setlistfm import SetlistFMPlaylistSource
    step("Reading setlist.fm")
    try:
        got = SetlistFMPlaylistSource().get_playlist(url)
    except RuntimeError:
        raise LinkError("setlist.fm didn't answer. Try again in a moment.") from None
    if got is None or not got.tracks:
        raise LinkError(NO_SETLIST)
    return got


def _trip(url: str, step) -> PlaylistDetail:
    found = road_trip.build(url, step)
    tracks = [
        NormalizedTrack(position=at, track_name=s.title, artist_name=s.artist, album_name=s.album,
                        duration_ms=int(s.duration_s * 1000), image_url=s.image_url or None,
                        source_track_id=stable_source_track_id({"track_name": s.title, "artist_name": s.artist}),
                        extra={"why": s.why})
        for at, s in enumerate(found["songs"], start=1)]
    about = found["about"]
    if found["short"]:
        about += f" It runs out {road_trip.in_words(found['short'])} before you get there."
    # the link can start at someone's home: its hash finds the same trip again,
    # and nothing of it is written down
    key = "trip:" + hashlib.sha256(url.strip().encode()).hexdigest()[:20]
    return PlaylistDetail(tracks=tracks, meta=PlaylistMeta(
        source=SOURCE_ROAD_TRIP, source_playlist_id=key, name=found["name"], track_count=len(tracks),
        description=about, extra={"seconds": found["seconds"]}))


_READERS = {"setlist": _setlist, "trip": _trip}


def _forget_old() -> None:
    old = time.time() - KEEP_S
    for key in [k for k, x in _looks.items() if x["at"] < old]:
        _looks.pop(key, None)


def start(profile_id: int, url: Any) -> Dict[str, Any]:
    """look at a link. the answer is a state (see ``state``) to ask about again"""
    url = str(url or "").strip()
    kind, reader = kind_of(url), None
    if kind is None and (plugin := _plugin_for(int(profile_id), url)):
        kind, reader = "plugin", _from_plugin(int(profile_id), plugin)
    if kind is None:
        raise LinkError(NOT_THIS)
    if kind == "setlist" and not setlistfm_configured():
        raise LinkError(NEEDS_KEY)
    look = {"id": uuid.uuid4().hex, "profile": int(profile_id), "kind": kind, "at": time.time(),
            "state": "working", "step": "Opening the link", "error": None, "found": None,
            "reader": reader or _READERS[kind]}
    with _lock:
        _forget_old()
        # one at a time each: a new link replaces the one before it
        for key in [k for k, x in _looks.items() if x["profile"] == look["profile"]]:
            _looks.pop(key)
        _looks[look["id"]] = look
    threading.Thread(target=_run, args=(look, url), name="playlist-from-link", daemon=True).start()
    return _view(look)


def _run(look: Dict[str, Any], url: str) -> None:
    def step(said: str) -> None:
        if look["id"] not in _looks:         # replaced by another link: stop asking around
            raise LinkError("replaced")
        look["step"] = said
    try:
        with _turns:
            look["found"] = look["reader"](url, step)
        look["state"] = "ready"
    except (LinkError, road_trip.TripError) as exc:
        look.update(state="failed", error=str(exc))
    except Exception as exc:  # noqa: BLE001 - the page has to hear something
        # the type only: a message can hold the address the route starts at
        logger.warning("couldn't read a %s link: %s", look["kind"], type(exc).__name__)
        look.update(state="failed", error="That link couldn't be read. Try again in a moment.")


def _view(look: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: look[k] for k in ("id", "kind", "state", "step", "error")}
    found: Optional[PlaylistDetail] = look["found"] if look["state"] == "ready" else None
    if found:
        out["found"] = {
            "name": found.meta.name, "count": len(found.tracks),
            "about": found.meta.description if look["kind"] != "setlist" else None,
            "refreshes": look["kind"] == "setlist",
            "duration_ms": sum(t.duration_ms for t in found.tracks) or None,
            "songs": [{"title": t.track_name, "artist": t.artist_name, "why": (t.extra or {}).get("why") or None}
                      for t in found.tracks[:SHOWN]]}
    return out


def _mine(profile_id: int, look_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        _forget_old()
        look = _looks.get(str(look_id))
    return look if look and look["profile"] == int(profile_id) else None


def state(profile_id: int, look_id: str) -> Optional[Dict[str, Any]]:
    look = _mine(profile_id, look_id)
    return _view(look) if look else None


def make(db, profile_id: int, look_id: str) -> Optional[Dict[str, Any]]:
    """the playlist, once the look is ready: {playlist_id, name, source, count}.
    the same link again fills the playlist it made before"""
    look = _mine(profile_id, look_id)
    found = look["found"] if look and look["state"] == "ready" else None
    if found is None:
        return None
    from core.playlists.auto_identify import request_if_unmatched
    meta = found.meta
    if look["kind"] == "plugin":
        # an ordinary playlist of theirs: nobody keeps it in step with anything
        from core.playlists import user_playlists as U
        playlist_id = U.create_playlist(db, int(profile_id), meta.name)
        U.add_tracks(db, db.get_mirrored_playlist(playlist_id, profile_id=int(profile_id)), [
            {"track_name": t.track_name, "artist_name": t.artist_name, "album_name": t.album_name,
             "duration_ms": t.duration_ms} for t in found.tracks], actor=int(profile_id))
        request_if_unmatched(playlist_id, db.get_mirrored_playlist_tracks(playlist_id, profile_id=int(profile_id)))
        return {"playlist_id": playlist_id, "name": meta.name, "source": "user", "count": len(found.tracks)}
    playlist_id = db.mirror_playlist(
        source=meta.source, source_playlist_id=meta.source_playlist_id, name=meta.name, profile_id=int(profile_id),
        tracks=[to_mirror_track_dict(t) for t in found.tracks], description=meta.description, owner=meta.owner or "")
    if playlist_id is None:
        return None
    request_if_unmatched(playlist_id, db.get_mirrored_playlist_tracks(playlist_id, profile_id=int(profile_id)))
    return {"playlist_id": playlist_id, "name": meta.name, "source": meta.source, "count": len(found.tracks)}
