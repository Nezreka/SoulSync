"""music neighbours: what people with a taste like yours have been playing.

listenbrainz knows which of its listeners are alike. the songs those had on
the most last month, minus everything you've played yourself, make one
playlist beside the ones listenbrainz makes. a song two of them play counts
for more than either one's own favourite. only public pages are read, and
nobody is told.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set, Tuple

from core import listenbrainz_public
from core.listening_scope import listening_owner
from core.matching.artist_credit import split_names
from core.text.normalize import normalize_for_comparison
from utils.logging_config import get_logger

logger = get_logger("listenbrainz_neighbours")

TYPE = "neighbours"
#: not a playlist on listenbrainz: never ask it for this one
PLAYLIST_ID = "music_neighbours"
TITLE = "From listeners like you"

PEOPLE = 5          # whose songs go in
ASKED = 10          # of whom these many are asked, some played nothing last month
SONGS = 40
EACH_ARTIST = 2
MINE = 1000         # your own top songs there, for plays that never came here

Key = Tuple[str, str]


def _names(artist: Any) -> List[str]:
    return [n for n in (normalize_for_comparison(x) for x in split_names(str(artist or ""))) if n]


def _keys(title: Any, artist: Any) -> Set[Key]:
    song = normalize_for_comparison(str(title or ""))
    return {(song, name) for name in _names(artist)} if song else set()


def _ascii_lower(text: str) -> str:
    """as sqlite's LOWER does it"""
    return "".join(c.lower() if c.isascii() else c for c in text)


def _heard_here(connect, profile_id: int, songs: List[Dict[str, Any]]) -> Set[Key]:
    """which of these this profile has played"""
    owner = listening_owner(SimpleNamespace(_get_connection=connect), profile_id)
    titles = json.dumps(sorted({_ascii_lower(s["name"]) for s in songs}))
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT DISTINCT title, artist FROM listening_history "
            "WHERE profile_id = ? AND LOWER(title) IN (SELECT value FROM json_each(?))", (owner, titles)).fetchall()
    except Exception as exc:  # noqa: BLE001 - no history to hold it against
        logger.debug("listening history unreadable: %s", exc)
        return set()
    finally:
        conn.close()
    return {key for title, artist in rows for key in _keys(title, artist)}


def pick(people: List[Dict[str, Any]], heard: Set[Key], heard_ids: Set[str]) -> List[Dict[str, Any]]:
    """the songs of these people you haven't played, best first. people:
    [{name, similarity, songs: [{name, artist, mbid, plays, ...}]}]"""
    scored: Dict[Any, List[Any]] = {}
    for person in people:
        most = max((s["plays"] for s in person["songs"]), default=0) or 1
        told = set()
        for song in person["songs"]:
            keys = _keys(song["name"], song["artist"])
            if not keys or keys & heard or song["mbid"] in heard_ids:
                continue
            key = (normalize_for_comparison(song["name"]), _names(song["artist"])[0])
            if key in told:
                continue  # one song under two recordings isn't two people
            told.add(key)
            entry = scored.setdefault(key, [0.0, len(scored), song])
            entry[0] += person["similarity"] * (0.5 + 0.5 * song["plays"] / most)
    out, by_artist = [], {}
    for (_title, artist), (_score, _at, song) in sorted(scored.items(), key=lambda kv: (-kv[1][0], kv[1][1])):
        if by_artist.get(artist, 0) >= EACH_ARTIST:
            continue
        by_artist[artist] = by_artist.get(artist, 0) + 1
        out.append(song)
        if len(out) >= SONGS:
            break
    return out


def _by(people: List[Dict[str, Any]]) -> str:
    names = [p["name"] for p in people]
    if len(names) < 3:
        return " and ".join(names)
    return f"{names[0]}, {names[1]} and {len(names) - 2} more"


def _jspf(song: Dict[str, Any]) -> Dict[str, Any]:
    """as listenbrainz writes a playlist's song, so it's stored like any other"""
    more = {"caa_release_mbid": song["release_mbid"]} if song["release_mbid"] else {}
    return {"identifier": [f"https://musicbrainz.org/recording/{song['mbid']}"] if song["mbid"] else [],
            "title": song["name"], "creator": song["artist"], "album": song["album"],
            "extension": {"https://musicbrainz.org/doc/jspf#track": {"additional_metadata": more}}}


def build(connect, profile_id: int, username: str) -> Optional[Dict[str, Any]]:
    """the playlist, or None when there's nobody or nothing new"""
    alike = [p for p in listenbrainz_public.similar_users(username)
             if p["similarity"] > 0 and p["name"].casefold() != username.casefold()]
    people: List[Dict[str, Any]] = []
    for person in alike[:ASKED]:
        songs = listenbrainz_public.user_top_recordings(person["name"], "month", 100)
        if songs:
            people.append({**person, "songs": songs})
        if len(people) >= PEOPLE:
            break
    if not people:
        return None
    mine = listenbrainz_public.user_top_recordings(username, "all_time", MINE)
    heard = _heard_here(connect, profile_id, [s for p in people for s in p["songs"]])
    for song in mine:
        heard |= _keys(song["name"], song["artist"])
    songs = pick(people, heard, {s["mbid"] for s in mine if s["mbid"]})
    if not songs:
        return None
    known = {normalize_for_comparison(a["name"]) for a in listenbrainz_public.user_top_artists(username)}
    about = []
    for person in people:
        shared = dict.fromkeys(s["artist"] for s in person["songs"] if known & set(_names(s["artist"])))
        about.append({"name": person["name"], "similarity": round(person["similarity"], 3),
                      "shared": list(shared)[:3]})
    return {"identifier": PLAYLIST_ID, "title": TITLE, "creator": _by(people),
            "annotation": {"track_count": len(songs), "people": about},
            "track": [_jspf(s) for s in songs]}


def update(manager) -> str:
    """rebuild it for this manager's profile. 'new', 'updated' or 'skipped'"""
    client = manager.client
    username = getattr(client, "username", None)
    if not username or "listenbrainz.org" not in str(getattr(client, "base_url", "")):
        return "skipped"  # another server speaking the same api has no such people
    playlist = build(manager._get_db_connection, manager.profile_id, username)
    if not playlist:
        return "skipped"  # the last one stays
    return manager._update_playlist({"playlist": playlist}, TYPE)
