"""a radio started from one song: the songs that sound like it.

plexamp's track radio, from the sonic index the music analysis job builds
(core/analysis/sonic.py). a song the analysis hasn't reached yet (it works
through a big library over days) still gets a radio: the artist's own songs
and the songs they're credited on, so the button never comes back empty.

every song is one this profile may play (its own library, explicit hidden
when the profile hides it). the seed comes back on its own, not in the
list: the app keeps it playing and queues the radio after it, or plays it
first when the radio starts from a song that isn't playing.
"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional

# below this many sonic matches the radio leans on the artist instead
MIN_SONIC = 8
MAX_COUNT = 100


# at most this many songs analysed on the spot per request: a few seconds each
ON_DEMAND_MAX = 2


def _analyse_missing(music_db: Any, ids: List[int]) -> None:
    """the songs a request starts from (and ends on) that the background
    analysis hasn't reached yet are analysed right now, so a radio or a sonic
    adventure works from any song, not only the few percent a big library has
    analysed so far. a failure leaves the old answer (artist radio, "not
    analysed yet")"""
    try:
        from core.analysis import sonic
        from core.analysis.worker import analyze_now
    except Exception:  # noqa: BLE001 - no analysis on this install
        return
    for tid in ids[:ON_DEMAND_MAX]:
        try:
            if not sonic.in_index(music_db, tid):
                analyze_now(music_db, int(tid))
        except Exception:  # noqa: BLE001
            continue


def track_radio(conn, music_db: Any, seed_id: int, *, scope: Any, hide_explicit: bool,
                count: int = 50, rng: Optional[random.Random] = None) -> Dict[str, Any]:
    """{"kind": "sonic" | "artist" | "none", "seed": row or None, "tracks": [rows]}.
    rows are shaped like the artist top tracks (core/player/playlists.top_tracks)
    plus ``artist_id``, so the app reads both with one decoder"""
    from core.player.playlists import _facts, playable_ids, top_tracks
    count = max(1, min(int(count or 50), MAX_COUNT))
    seed_id = int(seed_id)
    rng = rng or random.Random()

    sonic_ids: List[int] = []
    if playable_ids(conn, [seed_id], scope=scope, hide_explicit=hide_explicit):
        _analyse_missing(music_db, [seed_id])
    try:
        from core.analysis import sonic
        sonic_ids = [int(r["track_id"]) for r in sonic.similar_tracks(music_db, seed_id, limit=MAX_COUNT)]
    except Exception:  # noqa: BLE001 - no analysis yet is the normal case on a new server
        sonic_ids = []
    allowed = playable_ids(conn, [seed_id, *sonic_ids], scope=scope, hide_explicit=hide_explicit)
    facts = _facts(conn, [seed_id])
    seed = _row(seed_id, facts.get(seed_id)) if seed_id in allowed and seed_id in facts else None

    picked = [i for i in sonic_ids if i in allowed and i != seed_id]
    kind = "sonic"
    if len(picked) < MIN_SONIC:
        artist_id = (facts.get(seed_id) or {}).get("artist_id")
        extra: List[int] = []
        if artist_id:
            theirs = top_tracks(conn, int(artist_id), scope=scope, hide_explicit=hide_explicit, limit=50)
            extra = [int(t["track_id"]) for t in theirs if int(t["track_id"]) != seed_id]
            rng.shuffle(extra)
        merged = picked + [i for i in extra if i not in set(picked)]
        kind = "sonic" if len(picked) >= MIN_SONIC else ("artist" if merged else "none")
        picked = merged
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
              steps: int = 12) -> Dict[str, Any]:
    """plexamp's sonic adventure: a path of songs from one to another, each
    step the song nearest the point that far along (core/analysis/sonic).
    {"kind": "adventure" | "none", "reason": why none, "tracks": [rows]} with
    both ends included. only songs this profile may play; a step it may not
    play is left out, so a kids profile gets a shorter path, never a refused
    song. "reason" is "not_analysed" when the analysis hasn't reached one of
    the two songs yet, "not_playable" when one of them isn't this profile's"""
    from core.player.playlists import _facts, playable_ids
    from_id, to_id = int(from_id), int(to_id)
    steps = max(3, min(int(steps or 12), 30))
    ends = playable_ids(conn, [from_id, to_id], scope=scope, hide_explicit=hide_explicit)
    if from_id not in ends or to_id not in ends or from_id == to_id:
        return {"kind": "none", "reason": "not_playable", "tracks": []}
    _analyse_missing(music_db, [from_id, to_id])
    try:
        from core.analysis import sonic
        path = [int(p["track_id"]) for p in sonic.sonic_adventure(music_db, from_id, to_id, steps=steps)]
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
