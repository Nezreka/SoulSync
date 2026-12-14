"""songs to add to one of your playlists, from its own artists (#2550).

like spotify's and deezer's "recommended songs" under a playlist: the artists
already on it and the ones similar to them (the similar_artists the watchlist
scan keeps), then

- songs you own by them that the playlist doesn't have yet
- songs you don't own by them, from the discovery pool (already fetched, so
  opening a playlist never sends a request anywhere)

mixed one and one, a few per artist, nothing the playlist already has. no
network, no writes: it reads what soulsync already knows.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from typing import Any, Dict, List, Sequence

from utils.logging_config import get_logger

logger = get_logger("playlists.suggestions")

SEED_ARTISTS = 8
SIMILAR_ARTISTS = 16
PER_ARTIST = 2
LIMIT = 30


def _seeds(rows: Sequence[Dict[str, Any]]) -> List[str]:
    counts = Counter()
    shown: Dict[str, str] = {}
    for r in rows:
        name = " ".join(str(r.get("artist_name") or "").split())
        if not name:
            continue
        key = name.casefold()
        counts[key] += 1
        shown.setdefault(key, name)
    return [shown[k] for k, _n in counts.most_common(SEED_ARTISTS)]


def _pool_tracks(conn, artists: Sequence[str], profile_id: int) -> List[Dict[str, Any]]:
    """discovery pool songs by these artists (not owned, the pool's whole point)"""
    names = sorted({a.casefold() for a in artists if a})
    if not names:
        return []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(discovery_pool)").fetchall()}
    if not cols:
        return []
    where = f"LOWER(artist_name) IN ({','.join('?' * len(names))})"
    params: List[Any] = list(names)
    if "profile_id" in cols:
        where += " AND profile_id = ?"
        params.append(int(profile_id))
    rows = conn.execute(
        "SELECT track_name, artist_name, album_name, album_cover_url, duration_ms, source, "
        "       spotify_track_id, itunes_track_id, popularity "
        f"  FROM discovery_pool WHERE {where} ORDER BY popularity DESC, id", params).fetchall()
    out = []
    for r in rows:
        source = r[5] or ""
        source_id = r[6] if source == "spotify" else r[7] if source == "itunes" else (r[6] or r[7])
        out.append({"track_name": r[0], "artist_name": r[1], "album_name": r[2] or "",
                    "image_url": r[3], "duration_ms": int(r[4] or 0), "in_library": False,
                    "source": source or None, "source_id": str(source_id) if source_id else None})
    return out


def suggest(database, playlist: Dict[str, Any], profile_id: int, limit: int = LIMIT) -> Dict[str, Any]:
    from core.personalized.for_you import _artists_named, _library_by_artists, _similar_names
    from core.playlists import user_playlists as UP

    rows = UP._stored_tracks(database, playlist["id"])
    seeds = _seeds(rows)
    from_listening = False
    if not seeds:
        # a new, empty playlist has no artists to start from: it showed no
        # suggestions at all (#2726). the artists you play most stand in
        seeds = _listening_seeds(database, profile_id)
        from_listening = bool(seeds)
        if not seeds:
            return {"tracks": [], "based_on": [], "from_listening": False}
    have = {UP.track_key(r) for r in rows}
    with closing(database._get_connection()) as conn:
        artist_rows = _artists_named(conn, seeds)
        similar = _similar_names(conn, seeds, int(profile_id), SIMILAR_ARTISTS, artist_rows)
        everyone = list(dict.fromkeys([*similar, *seeds]))
        owned = _library_by_artists(conn, everyone, max_plays=10 ** 9)
        pool = _pool_tracks(conn, everyone, profile_id)
    owned_rows = [{"track_name": t["title"], "artist_name": t["artist"], "album_name": t["album"],
                   "image_url": t["cover"], "duration_ms": int(t["duration"] or 0), "in_library": True,
                   "lib2_track_id": int(t["id"])} for t in owned]
    # similar artists first: a song by someone new is the point of a suggestion
    rank = {a.casefold(): i for i, a in enumerate(everyone)}
    owned_rows.sort(key=lambda t: rank.get(t["artist_name"].casefold(), len(rank)))
    pool.sort(key=lambda t: rank.get(t["artist_name"].casefold(), len(rank)))

    out: List[Dict[str, Any]] = []
    per_artist: Counter = Counter()

    def take(track) -> None:
        key = UP.track_key(track)
        artist = track["artist_name"].casefold()
        if key in have or per_artist[artist] >= PER_ARTIST:
            return
        have.add(key)
        per_artist[artist] += 1
        out.append(track)

    streams = [iter(owned_rows), iter(pool)]
    while len(out) < limit and streams:
        for stream in list(streams):
            for track in stream:
                before = len(out)
                take(track)
                if len(out) > before:
                    break
            else:
                streams.remove(stream)
            if len(out) >= limit:
                break
    return {"tracks": out, "based_on": seeds, "from_listening": from_listening}


def _listening_seeds(database, profile_id: int) -> List[str]:
    """the profile's most played artists over the last 90 days (all time when
    that's empty)"""
    from datetime import datetime, timedelta, timezone

    from core.listening_scope import listening_owner
    from core.personalized.for_you import _top_artists

    try:
        owner = listening_owner(database, profile_id)
        with closing(database._get_connection()) as conn:
            since = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
            names = _top_artists(conn, owner, since, SEED_ARTISTS) or _top_artists(conn, owner, "", SEED_ARTISTS)
    except Exception as e:  # noqa: BLE001 - no history to read: no seeds
        logger.debug("listening seeds unreadable: %s", e)
        return []
    return [n for n in names if n]


__all__ = ["suggest"]
