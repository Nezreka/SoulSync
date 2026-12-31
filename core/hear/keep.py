"""keep a song Hear found: like it, or put it on the wishlist.

hear answers with a title, an artist and maybe an album. that's too little for
either list: a wish without a catalogue id, an album and a track number comes
down filed wrong, and a liked song without them has to be searched again by
name. so nobody sends us those, we look:

- a song from this library is its library number, and says the rest itself
- any other is looked up in the catalogue, and its album's own track list has
  its number, its disc and its date. a live cut, a remix or somebody else's
  cover is no answer, and neither is a half known song: then it's a no with a
  reason, never a guess (NotSure)
"""

from __future__ import annotations

import re
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("hear.keep")

# the same name and the same artist score 0.9 and up, a likely one stays under
SURE = 0.85
MOST_CATALOGUES = 3
# somebody holds a phone: past this no other catalogue is asked
ENOUGH_S = 8.0
MOST_CHARS = 300
_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}")


class NotSure(Exception):
    """no song that is certainly this one. the words are for the person"""


def said_song(body: Any) -> Dict[str, Any]:
    """what the app says was heard, cleaned. ValueError: no title or no artist"""
    body = body if isinstance(body, dict) else {}

    def text(key: str) -> str:
        value = body.get(key)
        return " ".join(value.split())[:MOST_CHARS] if isinstance(value, str) else ""

    out: Dict[str, Any] = {k: text(k) for k in ("title", "artist", "album", "recording_mbid")}
    if not out["title"] or not out["artist"]:
        raise ValueError("title and artist are required")
    track_id = body.get("track_id")
    if isinstance(track_id, int) and not isinstance(track_id, bool) and track_id > 0:
        out["track_id"] = track_id
    return out


def own_song(db: Any, said: Dict[str, Any], *, scope: Any = None,
             hide_explicit: bool = False) -> Optional[Dict[str, Any]]:
    """the song in this library, in the library's own words. None: it isn't
    there, or this profile may not play it"""
    from core.hear.sessions import library_lookup
    found = library_lookup(db, {"track_id": said.get("track_id"), "recording": said},
                           scope=scope, hide_explicit=hide_explicit)
    if not found:
        return None
    with db._get_connection() as conn:
        row = conn.execute(
            """SELECT t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name), al.title, t.duration
                 FROM lib2_tracks t
                 LEFT JOIN lib2_albums al ON al.id = t.album_id
                 LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                WHERE t.id = ?""", (found["track_id"],)).fetchone()
    title, artist, album, ms = tuple(row)
    return {"title": title or said["title"], "artist": artist or said["artist"], "album": album or "",
            "duration_ms": int(ms or 0), "lib2_track_id": found["track_id"]}


# ── the whole song ───────────────────────────────────────────────────────

def _catalogues() -> List[Tuple[str, Any]]:
    from core.metadata import registry
    from core.metadata.album_tracks import MetadataLookupOptions, _get_source_chain_for_lookup
    out = []
    for source in _get_source_chain_for_lookup(MetadataLookupOptions(allow_fallback=True)):
        client = registry.get_client_for_source(source)
        if client is not None and hasattr(client, "search_tracks") and hasattr(client, "get_track_details"):
            out.append((source, client))
    return out[:MOST_CATALOGUES]


def _score(title: str, artist: str, rows: list):
    from core.discovery.canonical import canonical_best_score
    from core.discovery.scoring import _discovery_score_candidates
    return canonical_best_score(SimpleNamespace(discovery_score_candidates=_discovery_score_candidates),
                                title, artist, 0, rows)


def _the_track(client: Any, said: Dict[str, Any], *, thorough: bool = True) -> Any:
    """the catalogue's track that is certainly the heard one, or None.
    ``thorough``: apple's looks through every country's store, 20 seconds for a
    song that isn't there, so only the catalogue you chose does it"""
    from core.discovery.album_pref import album_query, another_recording, best_with_album
    from core.metadata.song_search import _merge, search_song
    from core.text.title_match import another_version, recording_version_markers
    title, artist, album = said["title"], said["artist"], said["album"]
    rows = (search_song(client, title, artist, limit=25) if thorough
            else client.search_tracks(f"{title} {artist}", limit=25))
    with_album = album_query(title, artist, album)
    if with_album:
        rows = _merge(client.search_tracks(with_album, limit=10), rows)
    marks = recording_version_markers(title)
    rows = [r for r in rows or [] if recording_version_markers(r.name) == marks
            and not another_version(title, r.name)]
    # the concert of an album that doesn't say so in the song's name
    if not another_recording(album):
        rows = [r for r in rows if not another_recording(getattr(r, "album", ""))]
    match, sure, _ = best_with_album(lambda some: _score(title, artist, some), album, rows, SURE)
    return match if match is not None and sure >= SURE else None


def _names(artists: Any) -> List[str]:
    names = [str((a.get("name") if isinstance(a, dict) else a) or "").strip() for a in artists or []]
    return [n for n in dict.fromkeys(names) if n]


def _on_its_album(source: str, track_id: str, name: str, artist: str, album: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{source, track, album}: the song as its album's own track list has it.
    a track's own answer isn't enough: musicbrainz calls every one number 1"""
    from core.metadata.album_tracks import get_artist_album_tracks
    listed = get_artist_album_tracks(str(album["id"]), artist_name=artist,
                                     album_name=str(album.get("name") or ""), source_override=source)
    rows = listed.get("tracks") or []
    row = None
    if listed.get("source") == source:
        row = next((r for r in rows if str(r.get("id")) == track_id), None)
    if row is None:
        same = [SimpleNamespace(name=r.get("name") or "", artists=_names(r.get("artists")) or [artist],
                                duration_ms=0, album="", row=r) for r in rows]
        match, sure = _score(name, artist, same)
        row = match.row if match is not None and sure >= SURE else None
    if row is None:
        return None
    return {"source": listed.get("source") or source, "track": row, "album": listed.get("album") or {}}


def whole_song(said: Dict[str, Any]) -> Dict[str, Any]:
    """{source, track, artist, album} the way the album page's own add sends
    them, everything there. NotSure when any of it isn't"""
    seen = down = False
    began = time.monotonic()
    for place, (source, client) in enumerate(_catalogues()):
        if place and time.monotonic() - began > ENOUGH_S:
            break
        try:
            track = _the_track(client, said, thorough=not place)
            if track is None:
                continue
            seen = True
            track_id = str(track.id)
            if source == "spotify" and not _SPOTIFY_ID.fullmatch(track_id):
                continue   # without a login it answers with another catalogue's
            details = client.get_track_details(track_id) or {}
            album = details.get("album")
            if not isinstance(album, dict) or not album.get("id"):
                continue
            found = _on_its_album(source, track_id, track.name, (_names(track.artists) or [said["artist"]])[0], album)
        except Exception:  # noqa: BLE001 - one catalogue that's down is no reason not to ask the next
            logger.debug("hear: %s couldn't say more about the song", source, exc_info=True)
            down = True
            continue
        whole = _complete(found) if found else None
        if whole:
            return whole
    raise NotSure("SoulSync found the song, but not all of its album's details. Try again in a moment." if seen
                  else "SoulSync can't look songs up right now. Try again in a moment." if down
                  else "SoulSync isn't sure which recording this is, so it wasn't added.")


def _complete(found: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    row, album = found["track"], dict(found["album"])
    names = _names(row.get("artists"))
    by = [a if isinstance(a, dict) else {"name": a} for a in album.get("artists") or [] if a]
    by = [a for a in by if str(a.get("name") or "").strip()] or [{"name": n} for n in names[:1]]
    number = row.get("track_number")
    if not (row.get("id") and row.get("name") and names and by and album.get("id") and album.get("name")
            and isinstance(number, int) and number > 0):
        return None
    artist = dict(by[0])
    artist.setdefault("id", album.get("artist_id") or artist["name"])
    album["artists"] = by
    if not album.get("images") and album.get("image_url"):
        album["images"] = [{"url": album["image_url"]}]
    track = {k: v for k, v in row.items() if k != "album"}
    track["artists"] = [{"name": n} for n in names]
    return {"source": found["source"], "track": track, "artist": artist, "album": album}


def _cover(album: Dict[str, Any]) -> Optional[str]:
    first = (album.get("images") or [None])[0]
    return album.get("image_url") or (first.get("url") if isinstance(first, dict) else None)


def _shown(whole: Dict[str, Any]) -> Dict[str, Any]:
    """what the app says it added"""
    track, album = whole["track"], whole["album"]
    return {"title": track["name"], "artist": ", ".join(_names(track["artists"])), "album": album["name"],
            "track_number": track["track_number"], "year": str(album.get("release_date") or "")[:4] or None,
            "image_url": _cover(album)}


# ── liked songs ──────────────────────────────────────────────────────────

def _is_liked(db: Any, profile_id: int, title: str, artist: str) -> bool:
    from core.playlists import user_playlists as up
    playlist = up.liked_playlist(db, profile_id)
    if not playlist:
        return False
    key = up.track_key({"track_name": title, "artist_name": artist})
    return any(up.track_key(t) == key for t in db.get_mirrored_playlist_tracks(playlist["id"]))


def like(db: Any, profile_id: int, said: Dict[str, Any], *, on: bool = True, scope: Any = None,
         hide_explicit: bool = False) -> Dict[str, Any]:
    """{liked, song, playlist_id}. a song that is liked already stays where it is"""
    from core.playlists import user_playlists as up
    song = own_song(db, said, scope=scope, hide_explicit=hide_explicit)
    if not on:
        up.unlike(db, profile_id, [song or said])
        return {"liked": False, "song": song or said, "playlist_id": None}
    if song is None:
        whole = whole_song(said)
        shown = _shown(whole)
        song = {**shown, "artists": _names(whole["track"]["artists"]),
                "duration_ms": whole["track"].get("duration_ms") or 0,
                "source": whole["source"], "source_id": whole["track"]["id"]}
    out = up.like(db, profile_id, [song])
    return {"liked": True, "song": song, "playlist_id": out["id"] if out["added"] else None}


# ── the wishlist ─────────────────────────────────────────────────────────

def _is_wanted(db: Any, profile_id: int, *songs: Dict[str, Any]) -> bool:
    from core.wishlist.presence import load_wishlist_keys, presence_key
    with db._get_connection() as conn:
        keys = load_wishlist_keys(conn.cursor(), int(profile_id))
    return any(presence_key(s["title"], s["artist"]) in keys for s in songs)


def wish(db: Any, profile_id: int, said: Dict[str, Any], runtime: Any, *, scope: Any = None,
         hide_explicit: bool = False) -> Dict[str, Any]:
    """{state: 'added' | 'already' | 'owned', song}. through the manager's own add"""
    from core.wishlist import routes as wishlist_routes
    own = own_song(db, said, scope=scope, hide_explicit=hide_explicit)
    if own is not None:
        return {"state": "owned", "song": own}
    if _is_wanted(db, profile_id, said):
        return {"state": "already", "song": said}
    whole = whole_song(said)
    song = _shown(whole)
    first = {"title": song["title"], "artist": _names(whole["track"]["artists"])[0]}
    if _is_wanted(db, profile_id, first):
        return {"state": "already", "song": song}
    # metadata_source says whose ids these are: without it they're taken for spotify's
    payload, status = wishlist_routes.add_album_track_to_wishlist(
        runtime, track=whole["track"], artist=whole["artist"], album=whole["album"], source_type="album",
        source_context={"source_page": "hear", "metadata_source": whole["source"]})
    if status != 200 or not payload.get("success"):
        raise NotSure("SoulSync couldn't put that song on your wishlist.")
    return {"state": "owned" if payload.get("skipped") else "added", "song": song}


def standing(db: Any, profile_id: int, result: Dict[str, Any]) -> Dict[str, bool]:
    """{liked, wanted}: what the buttons under a found song start as"""
    rec = result.get("recording") or {}
    title, artist = str(rec.get("title") or "").strip(), str(rec.get("artist") or "").strip()
    if not title or not artist:
        return {}
    song = {"title": title, "artist": artist}
    return {"liked": _is_liked(db, profile_id, title, artist),
            "wanted": not result.get("in_library") and _is_wanted(db, profile_id, song)}


__all__ = ["NotSure", "like", "own_song", "said_song", "standing", "whole_song", "wish"]
