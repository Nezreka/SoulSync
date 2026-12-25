"""songs to add to one of your playlists (#2550).

like spotify's and deezer's "recommended songs" under a playlist, from three
places soulsync already knows, so opening a playlist never sends a request
anywhere:

- songs you own that sound like a few of the playlist's own (the sonic index).
  a few of them, not their average: a playlist of ballads and house wants more
  ballads and more house
- songs you own by artists similar to the playlist's
- songs you don't own by those artists, from the discovery pool

each says why it's there. owned and new are mixed one and one, a couple per
artist, nothing the playlist already has and nobody you've blocked. ``page``
goes further down the same list, which only changes when the playlist does.
"""

from __future__ import annotations

import random
from collections import Counter
from contextlib import closing
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("playlists.suggestions")

SEED_ARTISTS = 8             # named as what it's based on, and all a new playlist starts from
SEEDS = 200                  # songs of the playlist that are listened to, the newest
FRESH = 10                   # the last ones added say most about what's missing
PER_ARTIST = 2
LIMIT = 30
MAX_PAGE = 20
SOUND_MIN = 0.35             # further off than this doesn't sound like it
SOUND, WHO = 0.45, 0.55      # sound against similar artist, measured on listening sessions (core/radio/smart)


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
    return [shown[k] for k, _n in counts.most_common()]


def _pool_tracks(conn, name_keys: Dict[str, Any], profile_id: int) -> List[Dict[str, Any]]:
    """discovery pool songs by these artists (not owned, the pool's whole point)"""
    from core.text.normalize import artist_name_key
    if not name_keys:
        return []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(discovery_pool)").fetchall()}
    if not cols:
        return []
    mine = "WHERE profile_id = ?" if "profile_id" in cols else ""
    params = [int(profile_id)] if mine else []
    names = [r[0] for r in conn.execute(f"SELECT DISTINCT artist_name FROM discovery_pool {mine}", params)
             if r[0] and artist_name_key(r[0]) in name_keys]
    deezer = "deezer_track_id" if "deezer_track_id" in cols else "NULL"
    out = []
    for i in range(0, len(names), 400):
        chunk = names[i:i + 400]
        for r in conn.execute(
                "SELECT track_name, artist_name, album_name, album_cover_url, duration_ms, source, "
                f"       spotify_track_id, itunes_track_id, {deezer}, popularity FROM discovery_pool "
                f" {mine or 'WHERE 1=1'} AND artist_name IN ({','.join('?' * len(chunk))}) "
                "ORDER BY popularity DESC, id", [*params, *chunk]):
            by = {"spotify": r[6], "itunes": r[7], "deezer": r[8]}
            source = r[5] if by.get(r[5] or "") else next((s for s, v in by.items() if v), r[5])
            sid = by.get(source or "")
            out.append({"track_name": r[0], "artist_name": r[1], "album_name": r[2] or "",
                        "image_url": r[3], "duration_ms": int(r[4] or 0), "in_library": False,
                        "source": source or None, "source_id": str(sid) if sid else None})
    return out


def _playlist_artists(conn, names: Sequence[str]) -> Dict[int, Tuple[str, float]]:
    """library artist id -> (name, weight), the ones the playlist has most of first"""
    from core.text.normalize import artist_name_key
    rank = {artist_name_key(n): (n, 1.0 / (1.0 + i / 20.0)) for i, n in reversed(list(enumerate(names)))}
    rank.pop("", None)
    out: Dict[int, Tuple[str, float]] = {}
    keys = list(rank)
    for i in range(0, len(keys), 800):
        chunk = keys[i:i + 800]
        out.update((int(r[0]), rank[r[1]]) for r in conn.execute(
            f"SELECT id, name_key FROM lib2_artists WHERE name_key IN ({','.join('?' * len(chunk))})", chunk))
    return out


def suggest(database, playlist: Dict[str, Any], profile_id: int, limit: int = LIMIT, *, page: int = 0,
            allow: Optional[Callable[[List[int]], Set[int]]] = None) -> Dict[str, Any]:
    """{"tracks", "based_on", "from_listening", "more"}"""
    from core.discovery.blocked import BlockedArtists
    from core.metadata import normalize_image_url
    from core.playlists import user_playlists as UP
    from core.playlists.library_ids import library_ids
    from core.radio.smart import _artist_songs, rows_for, similar_names
    from core.text.normalize import artist_name_key

    rows = UP._stored_tracks(database, playlist["id"])
    artists = _seeds(rows)
    from_listening = False
    if not artists:
        # a new, empty playlist has no artists to start from: it showed no
        # suggestions at all (#2726). the artists you play most stand in
        artists = _listening_seeds(database, profile_id)
        from_listening = bool(artists)
        if not artists:
            return {"tracks": [], "based_on": [], "from_listening": False, "more": False}
    have = {UP.track_key(r) for r in rows}
    blocked = BlockedArtists.load(database, profile_id)
    skip = blocked.library_artist_ids()
    page = max(0, min(int(page or 0), MAX_PAGE))
    want = limit * (page + 1)

    recent = rows[-SEEDS:]
    title: Dict[int, str] = {}
    seeds: Dict[int, float] = {}
    for n, (row, tid) in enumerate(zip(recent, library_ids(database, recent), strict=True)):
        if tid:
            title[tid] = str(row["track_name"])
            seeds[tid] = 1.0 if n >= len(recent) - FRESH else 0.7
    sound: Dict[int, Dict[str, Any]] = {}
    if seeds:
        try:
            from core.analysis import sonic
            sound = {m["track_id"]: m for m in sonic.match(database, seeds, limit=600, per_artist=4,
                                                           skip_artists=skip, allow=allow) if m["score"] >= SOUND_MIN}
        except Exception as exc:  # noqa: BLE001 - no analysis yet: who made it still answers
            logger.debug("suggestions without the sonic index: %s", exc)

    with closing(database._get_connection()) as conn:
        mine = _playlist_artists(conn, artists)
        near = similar_names(conn, {a: w for a, (_n, w) in mine.items()}, profile_id)
        # the playlist's own artists count too, a little under a close neighbour
        for a, (name, w) in mine.items():
            key = artist_name_key(name)
            near[key] = max(near.get(key, (0.0, a)), (0.6 * w, a))
        close = sorted(near, key=lambda k: -near[k][0])[:120]
        ids: Dict[int, str] = {}
        for i in range(0, len(close), 800):
            chunk = close[i:i + 800]
            ids.update((int(r[0]), r[1]) for r in conn.execute(
                f"SELECT id, name_key FROM lib2_artists WHERE name_key IN ({','.join('?' * len(chunk))})", chunk))
        # which of an artist's songs: the same ones each time you look, others
        # for another playlist
        theirs = _artist_songs(conn, [a for a in ids if a not in skip], random.Random(int(playlist["id"])))
        if allow is not None:
            ok = allow(theirs)
            theirs = [t for t in theirs if t in ok]
        found = rows_for(conn, list(dict.fromkeys([*sound, *theirs])))
        pool = _pool_tracks(conn, near, profile_id)

    def like(key: str) -> Tuple[float, Optional[str]]:
        score, seed = near.get(key, (0.0, 0))
        name = mine.get(seed, ("", 0.0))[0]
        return score, (f"More from {name}" if artist_name_key(name) == key else f"Similar to {name}") if name else None

    scored: List[Tuple[float, Dict[str, Any]]] = []
    for tid, r in found.items():
        who, by = like(artist_name_key(r["artist"] or ""))
        heard = sound.get(tid)
        because = title.get(int(heard["because"])) if heard else None
        score = WHO * who + (SOUND * float(heard["score"]) if heard else 0.0)
        reason = f"Sounds like {because}" if because and SOUND * float(heard["score"]) >= WHO * who * 0.8 else by
        cover = normalize_image_url(r["image_url"]) if r.get("image_url") else None
        scored.append((score, {
            "track_name": r["title"], "artist_name": r["artist"], "album_name": r["album"] or "", "image_url": cover,
            "duration_ms": int(r["duration"] or 0), "in_library": True, "lib2_track_id": tid, "reason": reason}))
    scored.sort(key=lambda s: (-s[0], s[1]["lib2_track_id"]))
    owned = [t for _s, t in scored]
    blocked.prime({t["artist_name"] for t in pool})
    pool = [(like(artist_name_key(t["artist_name"] or "")), t) for t in pool]
    pool.sort(key=lambda p: -p[0][0])
    new = [{**t, "reason": by} for (_s, by), t in pool]

    out: List[Dict[str, Any]] = []
    per_artist: Counter = Counter()

    def fits(track) -> bool:
        key, artist = UP.track_key(track), track["artist_name"].casefold()
        # the allowance grows with the page, so going on brings new artists first
        if key in have or per_artist[artist] >= PER_ARTIST * (1 + len(out) // limit):
            return False
        if blocked.blocks_work(track) or (not track["in_library"] and blocked.blocks_genre(track, work=True)):
            return False
        have.add(key)
        per_artist[artist] += 1
        return True

    streams = [iter(owned), iter(new)]
    while len(out) <= want and streams:
        for stream in list(streams):
            track = next((t for t in stream if fits(t)), None)
            if track is None:
                streams.remove(stream)
            else:
                out.append(track)
    return {"tracks": out[limit * page:want], "based_on": artists[:SEED_ARTISTS],
            "from_listening": from_listening, "more": len(out) > want}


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
