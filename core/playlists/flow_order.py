"""the order a playlist's songs follow each other best in.

the shortest way through its songs by sound, key and tempo, starting from the
song it starts with now, an artist rarely twice in a row. a song the analysis
hasn't reached stays behind the song it's behind now, so nothing is thrown to
the end. every row keeps its place in the list, a song that's in twice too."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import numpy as np

MAX_SONGS = 3000             # the pairs of a longer list don't fit in reasonable memory
SAME_ARTIST = 0.35
BUDGET_S = 4.0


def _costs(idx: Any, rows: np.ndarray) -> np.ndarray:
    """how badly each song follows each other one. the same sums radio's order
    uses (sonic's nudge), done for every pair at once"""
    from core.analysis.sonic import camelot_compatible
    v = idx.vecs[rows]
    cost = 1.0 - v @ v.T
    # there are two dozen keys at most, so every pair of them is worked out once
    keys = [idx.camelot[int(r)] for r in rows]
    kinds = sorted({k for k in keys if k})
    if kinds:
        code = {k: i for i, k in enumerate(kinds)}
        fits = np.zeros((len(kinds) + 1, len(kinds) + 1), np.float32)
        for x, i in code.items():
            for y, j in code.items():
                fits[i, j] = camelot_compatible(x, y)
        key = np.array([code.get(k, len(kinds)) for k in keys])
        cost -= 0.10 * fits[key[:, None], key[None, :]]
    bpm = np.where(idx.bpm[rows] > 0, idx.bpm[rows], np.nan).astype(np.float32)
    with np.errstate(invalid="ignore"):
        gap = np.minimum.reduce([np.abs(bpm[None, :] * k - bpm[:, None]) for k in (1.0, 2.0, 0.5)])
    cost -= 0.06 * np.where(np.isfinite(gap), np.clip(1 - gap / 12.0, 0, 1), 0)
    artist = idx.artist[rows]
    cost += SAME_ARTIST * ((artist[:, None] == artist[None, :]) & (artist[:, None] != -1))
    # half time and double time aren't quite the same both ways
    return ((cost + cost.T) / 2).astype(np.float32)


def shortest_path(cost: np.ndarray, budget_s: float = BUDGET_S) -> List[int]:
    """a short way through every song from song 0: nearest next, then parts
    turned around while that makes it shorter"""
    n = len(cost)
    left = np.ones(n, bool)
    path = [0]
    left[0] = False
    for _ in range(n - 1):
        row = np.where(left, cost[path[-1]], np.inf)
        j = int(row.argmin())
        path.append(j)
        left[j] = False
    p = np.array(path)
    until = time.monotonic() + budget_s
    better = True
    while better and time.monotonic() < until:
        better = False
        for i in range(n - 2):
            # turning p[i+1..j] around swaps two joins (one at the very end)
            a, b = p[i], p[i + 1]
            ends = p[i + 2:]
            gain = cost[a, b] - cost[a, ends]
            gain[:-1] += cost[ends[:-1], ends[1:]] - cost[b, ends[1:]]
            k = int(gain.argmax())
            if gain[k] > 1e-4:
                j = i + 2 + k
                p[i + 1:j + 1] = p[i + 1:j + 1][::-1]
                better = True
    return p.tolist()


def path_cost(cost: np.ndarray, order: List[int]) -> float:
    p = np.asarray(order)
    return float(cost[p[:-1], p[1:]].mean()) if len(p) > 1 else 0.0


def order_positions(ids: List[Optional[int]], idx: Any) -> Dict[str, Any]:
    """{"order": positions (0-based) in their new order, "analysed", "total"}"""
    n = len(ids)
    known = [i for i, t in enumerate(ids) if t is not None and int(t) in idx.row]
    answer = {"order": list(range(n)), "analysed": len(known), "total": n, "changed": False}
    if len(known) < 3 or n > MAX_SONGS:
        return answer
    # each known song with the unknown ones that follow it now
    lead = list(range(known[0]))
    group = {k: list(range(k, nxt)) for k, nxt in zip(known, [*known[1:], n], strict=True)}
    cost = _costs(idx, np.array([idx.row[int(ids[k])] for k in known]))
    order = shortest_path(cost)
    if path_cost(cost, order) >= path_cost(cost, list(range(len(known)))) - 1e-6:
        return answer
    answer["order"] = lead + [i for o in order for i in group[known[o]]]
    answer["changed"] = True
    return answer


def order_ids(database, ids: List[int]) -> List[int]:
    """these library songs, each one after the song it follows best"""
    from core.analysis import sonic
    out = order_positions(list(ids), sonic.get_index(database))
    return [ids[i] for i in out["order"]]


def flow_order(database, playlist: Dict[str, Any]) -> Dict[str, Any]:
    """``order`` holds the playlist's 1-based positions, what the order route
    takes"""
    from core.analysis import sonic
    from core.playlists import user_playlists as UP
    from core.playlists.library_ids import library_ids
    rows = UP._stored_tracks(database, playlist["id"])
    if len(rows) > MAX_SONGS:
        return {"order": list(range(1, len(rows) + 1)), "analysed": 0, "total": len(rows), "changed": False,
                "too_long": True}
    out = order_positions(library_ids(database, rows), sonic.get_index(database))
    return {**out, "order": [i + 1 for i in out["order"]]}


__all__ = ["flow_order", "order_positions", "shortest_path"]
