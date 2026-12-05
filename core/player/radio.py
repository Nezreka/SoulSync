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
    picked = picked[:count]
    info = _facts(conn, picked)
    tracks = [_row(i, info[i]) for i in picked if i in info]
    return {"kind": kind if tracks else "none", "seed": seed, "tracks": tracks}


def _row(track_id: int, f: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    f = f or {}
    return {"track_id": int(track_id), "title": f.get("title") or "", "artist": f.get("artist") or "",
            "duration_ms": int(f.get("duration_ms") or 0), "album_id": f.get("album_id"),
            "album": f.get("album"), "artist_id": f.get("artist_id")}


__all__ = ["track_radio", "MIN_SONIC", "MAX_COUNT"]
