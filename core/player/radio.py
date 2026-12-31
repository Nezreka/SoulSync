"""a radio started from one song, or from an album, an artist or a playlist:
what sounds like it, by artists like its own, weighed by what this profile
plays (core/radio/smart.py picks). a song the analysis can't read still gets
one from artists alone, and when even that is thin, the artist's own songs,
so the button never comes back empty.

every song is one this profile may play (its own library, explicit hidden
when the profile hides it). the seed comes back on its own, not in the
list: the app keeps it playing and queues the radio after it, or plays it
first when the radio starts from a song that isn't playing.
"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Sequence

from core.radio.smart import analyse_missing
from utils.logging_config import get_logger

logger = get_logger("player.radio")

# below this many sonic matches the radio leans on the artist instead
MIN_SONIC = 8
MAX_COUNT = 100

# what a radio starts from besides a song
SETS = ("album", "artist", "playlist")
ARTIST_TOP = 20              # an artist is their most played songs
ADVENTURE_WAIT_S = 20.0      # for the two ends to be listened to, when nobody has yet


def track_radio(conn, music_db: Any, seed_id: int, *, scope: Any, hide_explicit: bool,
                count: int = 50, recent: Sequence[int] = (), exclude: Sequence[int] = (),
                profile_id: int = 1, rng: Optional[random.Random] = None) -> Dict[str, Any]:
    """{"kind": "sonic" | "artist" | "none", "seed": row or None, "tracks": [rows]}.
    rows are shaped like the artist top tracks (core/player/playlists.top_tracks)
    plus ``artist_id``, so the app reads both with one decoder. for a radio
    that's already going, ``recent`` is what just played (newest first) and
    ``exclude`` what's in the queue"""
    from core.player.playlists import _facts, playable_ids, top_tracks
    count = max(1, min(int(count or 50), MAX_COUNT))
    seed_id = int(seed_id)
    rng = rng or random.Random()

    def allow(ids):
        return playable_ids(conn, ids, scope=scope, hide_explicit=hide_explicit)

    facts = _facts(conn, [seed_id])
    seed = _row(seed_id, facts[seed_id]) if seed_id in facts and allow([seed_id]) else None
    picked: List[int] = []
    sounds = False
    if seed:
        analyse_missing(music_db, [seed_id])
        try:
            from core.analysis import sonic
            from core.radio import smart
            sounds = sonic.in_index(music_db, seed_id)
            picked = [int(r["id"]) for r in smart.pick(
                music_db, [*recent, seed_id] if recent else [seed_id], limit=count, exclude=exclude,
                anchor=seed_id, profile_id=profile_id, allow=allow, rng=rng)]
        except Exception as exc:  # noqa: BLE001 - the artist's own songs still answer
            logger.warning("radio pick failed: %s", exc)
    kind = "sonic" if sounds else "artist"
    if seed:
        picked = _with_plugins(conn, music_db, [seed], picked, allow, profile_id=profile_id,
                               skip={seed_id, *(int(x) for x in exclude), *(int(x) for x in recent)})
    if len(picked) < MIN_SONIC:
        artist_id = (facts.get(seed_id) or {}).get("artist_id")
        extra: List[int] = []
        if artist_id:
            theirs = top_tracks(conn, int(artist_id), scope=scope, hide_explicit=hide_explicit, limit=50)
            have = {seed_id, *picked, *(int(x) for x in exclude), *(int(x) for x in recent)}
            extra = [int(t["track_id"]) for t in theirs if int(t["track_id"]) not in have]
            rng.shuffle(extra)
        picked, kind = picked + extra, "artist"
    return _answer(conn, kind, seed_id, seed, picked, count)


def _with_plugins(conn, music_db: Any, seeds: List[Dict[str, Any]], picked: List[int], allow, *, profile_id: int,
                  skip: set) -> List[int]:
    """every third song is one a plugin would play, for as long as it has some"""
    try:
        from core.library_scope import current_library_scope
        from core.plugins import places
        from core.subsonic.library import Library
        library = Library(conn, db_key="plugins", scope=current_library_scope(), hide_explicit=False)
        theirs = places.radio(music_db, profile_id, [
            {k: seed[k] for k in ("title", "artist", "album", "duration_ms")} for seed in seeds], library.find_tracks)
    except Exception as exc:  # noqa: BLE001 - a radio without them is still one
        logger.warning("plugins had nothing for the radio: %s", exc)
        return picked
    if not theirs:
        return picked
    from core.discovery.blocked import BlockedArtists
    from core.player.playlists import _facts
    may, about = allow(theirs), _facts(conn, theirs)
    blocked = BlockedArtists.load(music_db, profile_id).library_artist_ids()
    more = [i for i in theirs if i in may and i not in skip and about.get(i, {}).get("artist_id") not in blocked]
    out: List[int] = []
    rest = [i for i in picked if i not in set(more)]
    while rest or more:
        out += rest[:2]
        rest = rest[2:]
        if more:
            out.append(more.pop(0))
    return out


def set_songs(conn, music_db: Any, kind: str, ref: int, *, scope: Any, hide_explicit: bool,
              profile_id: int = 1) -> List[int]:
    """the songs of an album, an artist (their most played) or a playlist
    this profile may play. [] when there are none, or it isn't its playlist"""
    from core.player.playlists import detail, playable_ids, top_tracks
    if kind == "artist":
        return [int(t["track_id"]) for t in top_tracks(conn, int(ref), scope=scope, hide_explicit=hide_explicit,
                                                       limit=ARTIST_TOP)]
    if kind == "playlist":
        found = detail(music_db, profile_id, int(ref), scope=scope, hide_explicit=hide_explicit)
        ids = [s["track_id"] for s in (found or {}).get("songs", []) if s["track_id"] is not None]
        return [int(i) for i in dict.fromkeys(ids)]
    ids = [int(r[0]) for r in conn.execute("SELECT id FROM lib2_tracks WHERE album_id = ? ORDER BY id", (int(ref),))]
    allowed = playable_ids(conn, ids, scope=scope, hide_explicit=hide_explicit)
    return [i for i in ids if i in allowed]


def set_radio(conn, music_db: Any, kind: str, ref: int, *, scope: Any, hide_explicit: bool,
              count: int = 50, profile_id: int = 1, rng: Optional[random.Random] = None) -> Dict[str, Any]:
    """``track_radio``'s answer for one of ``SETS``: "seed" is one of its
    songs, the one the radio opens with, another one each time"""
    from core.player.playlists import _facts, playable_ids, top_tracks
    from core.radio import smart
    count = max(1, min(int(count or 50), MAX_COUNT))
    rng = rng or random.Random()
    songs = set_songs(conn, music_db, kind, ref, scope=scope, hide_explicit=hide_explicit, profile_id=profile_id)
    if kind == "playlist" and songs:
        from core.discovery.blocked import BlockedArtists
        skip = BlockedArtists.load(music_db, profile_id).library_artist_ids()
        if skip:
            by = _facts(conn, songs)
            songs = [i for i in songs if by.get(i, {}).get("artist_id") not in skip]
    if not songs:
        return {"kind": "none", "seed": None, "tracks": []}
    seeds = rng.sample(songs, min(len(songs), smart.SET_SEEDS))
    analyse_missing(music_db, seeds)
    picked: List[int] = []
    sounds = False
    try:
        from core.analysis import sonic
        sounds = any(sonic.in_index(music_db, t) for t in seeds)
        picked = [int(r["id"]) for r in smart.pick(
            music_db, seeds, limit=count, profile_id=profile_id, rng=rng, even=True,
            allow=lambda ids: playable_ids(conn, ids, scope=scope, hide_explicit=hide_explicit))]
    except Exception as exc:  # noqa: BLE001 - its own songs still answer
        logger.warning("radio pick failed: %s", exc)
    first = seeds[0]
    info = _facts(conn, seeds)
    picked = _with_plugins(conn, music_db, [_row(i, info[i]) for i in seeds if i in info], picked,
                           lambda ids: playable_ids(conn, ids, scope=scope, hide_explicit=hide_explicit),
                           profile_id=profile_id, skip=set(seeds))
    if len(picked) < MIN_SONIC:
        extra = [i for i in songs if i != first]
        artist_id = (info.get(first) or {}).get("artist_id")
        if artist_id:
            extra += [int(t["track_id"]) for t in top_tracks(conn, int(artist_id), scope=scope,
                                                             hide_explicit=hide_explicit, limit=50)]
        extra = [i for i in dict.fromkeys(extra) if i != first and i not in picked]
        rng.shuffle(extra)
        picked = picked + extra
    return _answer(conn, "sonic" if sounds else "artist", first, _row(first, info[first]), picked, count)


def _answer(conn, kind: str, seed_id: int, seed: Optional[Dict[str, Any]], picked: List[int],
            count: int) -> Dict[str, Any]:
    from core.player.playlists import _facts
    info = _facts(conn, picked + [seed_id])
    # one song once: a library with the same song on two releases (an album
    # and its deluxe, a single and the album) had both copies in the radio,
    # and the seed's own other copy right after it
    picked = _distinct(picked, info, skip={_song_key(info.get(seed_id))})[:count]
    tracks = [_row(i, info[i]) for i in picked if i in info]
    return {"kind": kind if tracks else "none", "seed": seed, "tracks": tracks}


def _song_key(f: Optional[Dict[str, Any]]) -> tuple:
    f = f or {}
    return (" ".join(str(f.get("title") or "").casefold().split()),
            " ".join(str(f.get("artist") or "").casefold().split()))


def _distinct(ids: List[int], info: Dict[int, Dict[str, Any]], *, skip=()) -> List[int]:
    """``ids`` with a song that's already there (same title and artist) left
    out, first copy kept"""
    seen = {k for k in skip if k and k[0]}
    out: List[int] = []
    for i in ids:
        f = info.get(i)
        if f is None:
            continue
        k = _song_key(f)
        if k[0] and k in seen:
            continue
        seen.add(k)
        out.append(i)
    return out


def adventure(conn, music_db: Any, from_id: int, to_id: int, *, scope: Any, hide_explicit: bool,
              steps: int = 12, avoid: Sequence[int] = (), profile_id: int = 1) -> Dict[str, Any]:
    """plexamp's sonic adventure: a path of songs from one to another, each
    step the song nearest the point that far along (core/analysis/sonic).
    {"kind": "adventure" | "none", "reason": why none, "tracks": [rows]} with
    both ends included. only songs this profile may play, and the path is
    planned with those, so a kids profile gets a whole one. "reason" is
    "not_analysed" when the analysis hasn't reached one of the two songs yet,
    "not_playable" when one of them isn't this profile's.
    ``avoid`` is the songs of an earlier try, for another way there"""
    from core.player.playlists import _facts, playable_ids
    from_id, to_id = int(from_id), int(to_id)
    steps = max(3, min(int(steps or 12), 30))
    ends = playable_ids(conn, [from_id, to_id], scope=scope, hide_explicit=hide_explicit)
    if from_id not in ends or to_id not in ends or from_id == to_id:
        return {"kind": "none", "reason": "not_playable", "tracks": []}
    # there's no way between two songs without knowing how both sound
    analyse_missing(music_db, [from_id, to_id], wait_s=ADVENTURE_WAIT_S)
    try:
        from core.analysis import sonic
        from core.discovery.blocked import BlockedArtists
        path = [int(p["track_id"]) for p in sonic.sonic_adventure(
            music_db, from_id, to_id, steps=steps, avoid=avoid,
            allow=lambda ids: playable_ids(conn, ids, scope=scope, hide_explicit=hide_explicit),
            skip_artists=BlockedArtists.load(music_db, profile_id).library_artist_ids())]
    except Exception:  # noqa: BLE001 - no analysis tables yet reads as not analysed
        path = []
    if not path:
        return {"kind": "none", "reason": "not_analysed", "tracks": []}
    allowed = playable_ids(conn, path, scope=scope, hide_explicit=hide_explicit)
    kept: List[int] = []
    for i in path:
        if i in allowed and i not in kept:
            kept.append(i)
    info = _facts(conn, kept)
    # one song once, the destination last: two copies of one song (an album
    # and its deluxe) sat in the path twice
    end = [to_id] if to_id in kept else []
    middle = _distinct([i for i in kept if i != to_id], info, skip={_song_key(info.get(to_id))})
    kept = middle + end
    return {"kind": "adventure", "reason": None, "tracks": [_row(i, info[i]) for i in kept if i in info]}


def _row(track_id: int, f: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    f = f or {}
    return {"track_id": int(track_id), "title": f.get("title") or "", "artist": f.get("artist") or "",
            "duration_ms": int(f.get("duration_ms") or 0), "album_id": f.get("album_id"),
            "album": f.get("album"), "artist_id": f.get("artist_id")}


__all__ = ["track_radio", "adventure", "MIN_SONIC", "MAX_COUNT"]
