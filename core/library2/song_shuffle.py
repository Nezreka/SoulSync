"""shuffle without an end: every matching song once, a batch at a time.

a round is one order over all song ids made from a seed, and the caller keeps
how far into it it is. the server keeps nothing, and no song comes twice until
all of them have played.

the order is a permutation of the id range, so the next batch is a walk along
it: ids looked up by primary key, the ones that match kept. nothing sorts a
400k library. when next to nothing matches (a search, one letter) the walk
would pass most of the library for a batch, so the matches are listed once and
put in the same order instead: which way it went never shows in the answer.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Iterable, List, Optional, Set, Tuple

import numpy as np

WALK_MAX = 20_000      # ids looked at for one batch before the matches are listed instead
PLACES_MAX = 200_000   # and places passed, with a song in them or not: ``after`` says how big the range is
_STEP_MAX = 5_000
_ROUNDS = 4


class _Order:
    """the seeded order of the ids 0 .. 4**half - 1 (a feistel network, so
    every id has exactly one place, and the way back is as quick)"""

    def __init__(self, seed: str, half: int):
        self.half = np.uint64(half)
        self.mask = np.uint64((1 << half) - 1)
        self.size = 1 << (2 * half)
        digest = hashlib.blake2b(seed.encode("utf-8", "replace"), digest_size=8 * _ROUNDS).digest()
        self.keys = np.frombuffer(digest, dtype="<u8").astype(np.uint64)

    def _mix(self, part, key):
        with np.errstate(over="ignore"):
            v = (part + key) * np.uint64(0x9E3779B97F4A7C15)
            v ^= v >> np.uint64(32)
            v *= np.uint64(0xD6E8FEB86659FD93)
            return (v ^ (v >> np.uint64(29))) & self.mask

    def ids(self, places) -> np.ndarray:
        x = np.asarray(places, dtype=np.uint64)
        left, right = x >> self.half, x & self.mask
        for key in self.keys:
            left, right = right, left ^ self._mix(right, key)
        return ((left << self.half) | right).astype(np.int64)

    def places(self, ids) -> np.ndarray:
        x = np.asarray(ids, dtype=np.uint64)
        left, right = x >> self.half, x & self.mask
        for key in self.keys[::-1]:
            left, right = right ^ self._mix(left, key), left
        return ((left << self.half) | right).astype(np.int64)


def _where(after: str, top: int) -> Tuple[int, int]:
    """(half, place) out of ``after``. the size of the range is part of it: a
    song that arrives during a round must not move everyone else's place"""
    half, _, place = str(after or "").partition(".")
    if half.isdecimal() and place.isdecimal() and len(place) < 18 and 1 <= int(half[:3]) <= 24:
        return int(half), int(place)
    return max(1, (int(top).bit_length() + 1) // 2), 0


def next_songs(conn, *, seed: str, after: str = "", count: int = 100,
               allow: Optional[Callable[[Iterable[int]], Set[int]]] = None,
               search: str = "", letter: str = "all", dupes: bool = False, quality: str = "",
               artist_id: Optional[int] = None, profile_id: int = 1) -> Tuple[List[int], Optional[str]]:
    """the next ``count`` song ids of the round ``seed``, from ``after`` on
    ("" or "0" is the start), and where to go on: None when every match has
    been handed out. the filters are the songs list's own; ``allow`` answers
    which of some ids this profile may play"""
    from core.library2.queries import _SONG_FROM, song_filters

    count = max(1, min(int(count), 500))
    top = conn.execute("SELECT MAX(id) FROM lib2_tracks").fetchone()[0]
    if not top:
        return [], None
    half, place = _where(after, top)
    order = _Order(str(seed), half)
    where, params, listed = song_filters(
        conn, search=search, letter=letter, dupes=dupes, quality=quality, profile_id=profile_id)
    if artist_id:
        from core.library2.artist_aliases import resolve_alias_group
        params["artists"] = json.dumps(resolve_alias_group(conn, int(artist_id)))
        theirs = "(SELECT value FROM json_each(:artists))"
        where.append("t.id IN (SELECT theirs.id FROM lib2_albums their_al"
                     " JOIN lib2_tracks theirs ON theirs.album_id = their_al.id"
                     f" WHERE their_al.primary_artist_id IN {theirs}"
                     f" UNION SELECT track_id FROM lib2_track_artists WHERE artist_id IN {theirs})")
        listed = True
    sql = f"SELECT t.id {_SONG_FROM} WHERE {' AND '.join(where)}"
    picked: List[int] = []

    def take(ids: List[int], places: List[int]) -> Optional[int]:
        """keep the playable ones; the last one's place once there's enough"""
        ok = allow(ids) if allow and ids else set(ids)
        for tid, at in zip(ids, places, strict=True):
            if tid in ok:
                picked.append(tid)
                if len(picked) == count:
                    return at
        return None

    begin, looked, step = place, 0, max(500, 4 * count)
    while not listed and place < order.size:
        if looked >= WALK_MAX or place - begin >= PLACES_MAX:
            listed = True
            break
        places = np.arange(place, min(place + step, order.size))
        ids = order.ids(places)
        real = (ids > 0) & (ids <= int(top))
        ids, places = ids[real], places[real]
        have = {int(r[0]) for r in conn.execute(
            f"{sql} AND t.id IN (SELECT value FROM json_each(:walk))",
            {**params, "walk": json.dumps(ids.tolist())})}
        keep = [(int(t), int(p)) for t, p in zip(ids, places, strict=True) if int(t) in have]
        full = take([t for t, _ in keep], [p for _, p in keep])
        if full is not None:
            return picked, _go_on(order, half, full)
        looked += len(ids)
        place += step
        step = min(step * 2, _STEP_MAX)
    if not listed:
        return picked, None
    ids = np.array([r[0] for r in conn.execute(sql, params) if r[0] < order.size], dtype=np.int64)
    places = order.places(ids)
    ids, places = ids[places >= place], places[places >= place]
    by_place = np.argsort(places)
    for i in range(0, len(ids), 500):
        part = by_place[i:i + 500]
        full = take(ids[part].tolist(), places[part].tolist())
        if full is not None:
            return picked, _go_on(order, half, full)
    return picked, None


def _go_on(order: _Order, half: int, last: int) -> Optional[str]:
    return f"{half}.{last + 1}" if last + 1 < order.size else None


__all__ = ["next_songs"]
