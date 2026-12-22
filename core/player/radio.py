"""a radio started from one song: what sounds like it, by artists like its
own, weighed by what this profile plays (core/radio/smart.py picks). a song
the analysis can't read still gets one from artists alone, and when even that
is thin, the artist's own songs, so the button never comes back empty.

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
    if len(picked) < MIN_SONIC:
        artist_id = (facts.get(seed_id) or {}).get("artist_id")
        extra: List[int] = []
        if artist_id:
            theirs = top_tracks(conn, int(artist_id), scope=scope, hide_explicit=hide_explicit, limit=50)
            have = {seed_id, *picked, *(int(x) for x in exclude), *(int(x) for x in recent)}
            extra = [int(t["track_id"]) for t in theirs if int(t["track_id"]) not in have]
            rng.shuffle(extra)
        picked, kind = picked + extra, "artist"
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
    analyse_missing(music_db, [from_id, to_id])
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
