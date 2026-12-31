"""where everybody sits on the map of a library.

three steps, all worked out here so a browser only has to draw: who belongs
together (communities), each group laid out by itself as one island, and the
islands put side by side with related ones close. nothing shakes itself into
shape on the screen, and a map worked out again starts from the old one, so
it's still the map you know.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

TOO_BIG = 900           # an island with more artists than this is cut in smaller ones
TOO_SMALL = 6           # fewer than this isn't an island
STRANGERS = 900         # how many others one artist keeps away from in each round
GOLDEN = 2.399963229728653
ROOM = 1.36             # how much wider an island is than its artists laid edge to edge


# ── who belongs together ────────────────────────────────────────────────────

def communities(n: int, a: Any, b: Any, w: Any, *, resolution: float = 1.3, before: Any = None,
                seed: int = 7) -> Any:
    """a group number for each of ``n`` artists, the biggest group is 0
    (louvain: everybody moves to the neighbours they're closest to, then each
    group counts as one, until nobody moves). ``before`` holds the numbers of
    the last map (-1: new here), so a group stays that group"""
    rng = np.random.default_rng(seed)
    member = np.arange(n)
    ea, eb, ew = np.asarray(a, np.int64), np.asarray(b, np.int64), np.asarray(w, float)
    size = n
    first: Optional[List[int]] = None
    if before is not None:
        old = np.asarray(before, np.int64)
        fresh = old < 0
        first = np.where(fresh, old.max(initial=-1) + 1 + np.cumsum(fresh), old).tolist()
    while size:
        near: List[Dict[int, float]] = [{} for _ in range(size)]
        own = [0.0] * size
        for x, y, z in zip(ea.tolist(), eb.tolist(), ew.tolist(), strict=True):
            if x == y:
                own[x] += z
            else:
                near[x][y] = near[x].get(y, 0.0) + z
                near[y][x] = near[y].get(x, 0.0) + z
        degree = [sum(d.values()) + 2 * o for d, o in zip(near, own, strict=True)]
        total = sum(degree) or 1.0
        group = first if first is not None else list(range(size))
        started = first is not None
        first = None
        weight: Dict[int, float] = {}
        for i, g in enumerate(group):
            weight[g] = weight.get(g, 0.0) + degree[i]
        any_moved = _settle(rng, near, degree, total, group, weight, resolution)
        names = {g: k for k, g in enumerate(sorted(set(group)))}
        joined = np.array([names[g] for g in group], dtype=np.int64)
        member = joined[member]
        if len(names) == size or not (any_moved or started):
            break
        ea, eb = joined[ea], joined[eb]
        size = len(names)
        pair = np.minimum(ea, eb) * size + np.maximum(ea, eb)
        pairs, back = np.unique(pair, return_inverse=True)
        ew = np.bincount(back, ew)
        ea, eb = pairs // size, pairs % size
    return _by_size(member)


def _settle(rng: Any, near: List[Dict[int, float]], degree: List[float], total: float, group: List[int],
            weight: Dict[int, float], resolution: float) -> bool:
    any_moved = False
    for _ in range(12):
        moved = 0
        for i in rng.permutation(len(near)).tolist():
            if not near[i]:
                continue
            mine = group[i]
            links: Dict[int, float] = {}
            for j, z in near[i].items():
                links[group[j]] = links.get(group[j], 0.0) + z
            weight[mine] -= degree[i]
            pull = resolution * degree[i] / total
            best, gain = mine, links.get(mine, 0.0) - pull * weight[mine]
            for g, z in links.items():
                here = z - pull * weight[g]
                if here > gain + 1e-12:
                    best, gain = g, here
            weight[best] += degree[i]
            if best != mine:
                group[i] = best
                moved += 1
        any_moved = any_moved or moved > 0
        if moved < len(near) * .002:
            break
    return any_moved


def _by_size(member: Any) -> Any:
    if not len(member):
        return member
    order = np.argsort(-np.bincount(member), kind="stable")
    rank = np.empty(len(order), np.int64)
    rank[order] = np.arange(len(order))
    return rank[member]


def groups(n: int, a: Any, b: Any, w: Any, *, before: Any = None) -> Any:
    """the communities a map can show: none too big to find anybody in, and
    -1 for artists without company"""
    member = communities(n, a, b, w, before=before)
    if not n:
        return member
    for _ in range(4):
        # settled now, or the next map would still find something to move
        again = communities(n, a, b, w, before=member)
        same = (again == member).all()
        member = again
        if same:
            break
    for g in range(member.max() + 1):
        inside = np.flatnonzero(member == g)
        if len(inside) <= TOO_BIG:
            continue
        x, y, z = within(n, inside, a, b, w)
        parts = communities(len(inside), x, y, z, resolution=1.0 + len(inside) / TOO_BIG)
        small = np.bincount(parts)[parts] < TOO_SMALL * 2
        parts = np.where(small, 0, parts)
        member[inside[parts > 0]] = member.max() + parts[parts > 0]
    counts = np.bincount(member)
    member = np.where(counts[member] < TOO_SMALL, -1, member)
    kept = member >= 0
    if kept.any():
        member[kept] = _by_size(np.unique(member[kept], return_inverse=True)[1])
    return member


def within(n: int, inside: Any, a: Any, b: Any, w: Any) -> Tuple[Any, Any, Any]:
    """the links between these artists, by their place among them"""
    at = np.full(n, -1)
    at[inside] = np.arange(len(inside))
    both = (at[a] >= 0) & (at[b] >= 0)
    return at[a[both]], at[b[both]], w[both]


# ── one island ──────────────────────────────────────────────────────────────

def island(a: Any, b: Any, w: Any, size: Any, *, before: Any = None, seed: int = 7) -> Any:
    """places for one group around its own middle: linked ones pull, all of
    them push, and it's packed until nobody lies on anybody. with ``before``
    (their places on the last map, nan: new here) everybody stays put and the
    new ones come in beside their neighbours"""
    m = len(size)
    reach = float(np.sqrt((size ** 2).sum())) * ROOM
    turn = np.arange(m) * GOLDEN
    start = np.stack([np.cos(turn), np.sin(turn)], 1) * (np.sqrt((np.arange(m) + .5) / m) * reach)[:, None]
    if before is not None:
        old = ~np.isnan(before[:, 0])
        pos = np.where(old[:, None], before, start)
        _join(pos, old, a, b)
        return spread(pos, size * 1.12)
    if m < 3 or not len(a):
        # nothing to go by: the big ones in the middle, the others around them
        pos = np.empty((m, 2))
        pos[np.argsort(-size, kind="stable")] = start
        return _packed(pos, size)
    rounds = 140
    pos = start.astype(np.float32)
    rng = np.random.default_rng(seed)
    apart = reach / np.sqrt(m) * 1.1
    pull = (w / np.quantile(w, .9)).clip(.05, 1.5).astype(np.float32)
    held = np.sqrt(np.bincount(a, pull, m) + np.bincount(b, pull, m) + .5)
    for t in range(rounds):
        some = pos if m <= STRANGERS else pos[rng.integers(0, m, STRANGERS)]
        square = (pos ** 2).sum(1)[:, None] + (some ** 2).sum(1)[None] - 2 * (pos @ some.T)
        push = (apart * apart) / (np.maximum(square, 0) + .01 * apart * apart)
        move = (pos * push.sum(1)[:, None] - push @ some) * (.9 * m / len(some))
        d = pos[a] - pos[b]
        far = np.sqrt((d ** 2).sum(1))
        force = d * (pull * far / apart)[:, None]
        for axis in (0, 1):
            move[:, axis] += (np.bincount(b, force[:, axis], m) - np.bincount(a, force[:, axis], m)) / held * 1.6
        move -= pos * (.015 * np.sqrt(m))
        step = np.sqrt((move ** 2).sum(1)) + 1e-9
        cool = reach * .16 * (1 - t / rounds) + .02 * apart
        pos = (pos + move / step[:, None] * np.minimum(step, cool)[:, None]).astype(np.float32)
    linked = np.bincount(a, minlength=m) + np.bincount(b, minlength=m) > 0
    linked |= size > size.min() * 1.4               # a big one doesn't fit between the others
    pos = pos.astype(float)
    pos[linked] = _round(pos[linked], float(np.sqrt((size[linked] ** 2).sum())) * ROOM)
    pos[linked] = _packed(pos[linked], size[linked])
    _around(pos, size, linked)
    return pos - pos.mean(0)


def _join(pos: Any, old: Any, a: Any, b: Any) -> None:
    """somebody new starts among their neighbours who were here before"""
    where: Dict[int, List[int]] = {}
    for x, y in zip(a.tolist(), b.tolist(), strict=True):
        if old[x] and not old[y]:
            where.setdefault(y, []).append(x)
        elif old[y] and not old[x]:
            where.setdefault(x, []).append(y)
    for i, near in where.items():
        pos[i] = pos[near].mean(0) + (np.cos(i * GOLDEN) * .1, np.sin(i * GOLDEN) * .1)


def _round(pos: Any, reach: float) -> Any:
    """an even heap: how far out somebody sits goes mostly by their turn, so
    one stray doesn't make the island twice as wide"""
    m = len(pos)
    pos = pos - np.median(pos, 0)
    far = np.sqrt((pos ** 2).sum(1)) + 1e-6
    even = np.empty(m)
    even[np.argsort(far, kind="stable")] = np.sqrt((np.arange(m) + .5) / m) * reach
    return pos / far[:, None] * (even * .75 + far / far.max() * reach * .25)[:, None]


def _around(pos: Any, size: Any, linked: Any) -> None:
    """those nobody is linked to take the free spots nearest the middle, so
    they fill the bays and the shore instead of standing off in a ring"""
    loose = np.flatnonzero(~linked)
    if not len(loose):
        return
    loose = loose[np.argsort(size[loose], kind="stable")]
    step = float(size[loose].max()) * 2.24
    there, big = pos[linked], size[linked]
    reach = float((np.sqrt((there ** 2).sum(1)) + big).max()) + step * (2 + np.sqrt(len(loose)))
    across = np.arange(-reach, reach + step, step)
    x, y = np.meshgrid(across, across * .866)
    x = x + (np.arange(len(across)) % 2 * step / 2)[:, None]
    spots = np.stack([x.ravel(), y.ravel()], 1)
    spots = spots[np.argsort((spots ** 2).sum(1), kind="stable")]
    taken = 0
    for start in range(0, len(spots), 2048):
        some = spots[start:start + 2048]
        free = np.ones(len(some), bool)
        for at in range(0, len(there), 1024):
            d = ((some[:, None] - there[None, at:at + 1024]) ** 2).sum(2)
            free &= (d > (big[at:at + 1024] * 1.12 + step / 2) ** 2).all(1)
        some = some[free][:len(loose) - taken]
        pos[loose[taken:taken + len(some)]] = some
        taken += len(some)
        if taken == len(loose):
            return


def _packed(pos: Any, size: Any) -> Any:
    pos = spread(pos, size * 1.12)
    return pos - pos.mean(0)


def spread(pos: Any, size: Any, rounds: int = 90) -> Any:
    """nobody lies on anybody: near ones push each other until they fit"""
    n = len(pos)
    if n < 2:
        return pos
    cell = float(size.max()) * 2
    for _ in range(rounds):
        square = np.floor(pos / cell).astype(np.int64)
        square -= square.min(0)
        wide = int(square[:, 0].max()) + 3
        key = (square[:, 1] + 1) * wide + square[:, 0] + 1
        order = np.argsort(key, kind="stable")
        keys = key[order]
        move = np.zeros_like(pos)
        touching = 0
        for step in (0, 1, wide - 1, wide, wide + 1):
            low = np.searchsorted(keys, keys + step, "left")
            count = np.searchsorted(keys, keys + step, "right") - low
            i = np.repeat(np.arange(n), count)
            j = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(low, count)
            if step == 0:
                i, j = i[j > i], j[j > i]
            i, j = order[i], order[j]
            d = pos[i] - pos[j]
            far = np.sqrt((d ** 2).sum(1)) + 1e-6
            need = size[i] + size[j] - far
            hit = need > cell * .004            # as good as fits: they may stay
            i, j, d, far, need = i[hit], j[hit], d[hit], far[hit], need[hit]
            touching += len(i)
            push = d / far[:, None] * (need * .5)[:, None]
            for axis in (0, 1):
                move[:, axis] += np.bincount(i, push[:, axis], n) - np.bincount(j, push[:, axis], n)
        pos = pos + move * .7
        if touching < n * .01:
            break
    return pos


# ── around an island ────────────────────────────────────────────────────────

def shore(angle: Any, size: float, radius: float) -> Tuple[Any, float]:
    """places around an island for things that aren't on it, each as near as
    can be to where it wants to be (``angle``), the first ones closest in.
    returns the places and how far out they reach"""
    n = len(angle)
    pos = np.zeros((n, 2))
    at, out = 0, radius + size * 1.6
    while at < n:
        room = max(1, int(2 * np.pi * out / (size * 2.5)))
        some = np.arange(at, min(n, at + room))
        order = some[np.argsort(angle[some] % (2 * np.pi), kind="stable")]
        # as many as fit stand evenly; fewer keep their own direction and
        # only move over for each other
        wanted = angle[order] % (2 * np.pi)
        least = 2 * np.pi / room
        turn = _make_room(wanted, least)
        pos[order] = np.stack([np.cos(turn), np.sin(turn)], 1) * out
        at += len(some)
        out += size * 2.3
    return pos, (out - size * 1.3 if n else radius)


def _make_room(wanted: Any, least: float) -> Any:
    """directions around a circle, sorted, moved as little as possible until
    each two are ``least`` apart"""
    n = len(wanted)
    if n < 2:
        return wanted
    turn = wanted.astype(float).copy()
    for _ in range(200):
        gap = np.diff(np.append(turn, turn[0] + 2 * np.pi))
        short = np.maximum(least - gap, 0) / 2
        if short.max() < least * .02:
            break
        turn += np.roll(short, 1) - short
    else:
        turn = turn[0] + np.arange(n) * 2 * np.pi / n
    return turn


# ── the islands together ────────────────────────────────────────────────────

def world(radius: Any, ties: Any, *, gap: float = 2.2, before: Any = None) -> Any:
    """the middle of each island: related ones side by side, none on another.
    ``ties[i, j]`` says how much holds i and j together. with ``before`` (nan:
    a new island) the old ones only move over when they'd touch"""
    k = len(radius)
    if k < 2:
        return np.zeros((k, 2))
    turn = np.arange(k) * GOLDEN
    pos = np.stack([np.cos(turn), np.sin(turn)], 1) * (np.sqrt(np.cumsum(radius ** 2)) * 1.1)[:, None]
    pos[0] = 0
    pull = ties / np.maximum(np.outer(radius, radius) ** 2, 1e-9) ** .5
    np.fill_diagonal(pull, 0)
    top = np.sort(pull, axis=None)[-max(2, min(k * 3, k * (k - 1)))]
    pull = (pull / (top + 1e-12)).clip(0, 1)
    rounds, tie, middle = 900, .06, .012
    want = radius[:, None] + radius[None] + gap
    if before is not None:
        old = ~np.isnan(before[:, 0])
        pos[old] = before[old]
        for i in np.flatnonzero(~old):
            friend = int(np.where(old, pull[i], -1).argmax())
            out = pos[friend] / (np.sqrt((pos[friend] ** 2).sum()) + 1e-6)
            pos[i] = pos[friend] + (out if out.any() else np.array([1.0, 0.0])) * want[i, friend]
        rounds, tie, middle = 400, .0, .0
    for t in range(rounds):
        d = pos[:, None] - pos[None]
        far = np.sqrt((d ** 2).sum(2)) + 1e-6
        over = np.maximum(want - far, 0)
        np.fill_diagonal(over, 0)
        if before is not None and over.max(initial=0) < .01:
            break
        cool = 1 - t / rounds
        out = ((over / far * .5 - pull * np.maximum(far - want, 0) / far * tie * cool)[:, :, None] * d).sum(1)
        pos = pos + out - pos * (middle * cool)
    return pos


def ties(k: int, group: Any, a: Any, b: Any, w: Any) -> Any:
    """how much links every two groups"""
    both = (group[a] >= 0) & (group[b] >= 0)
    out = np.zeros((k, k))
    np.add.at(out, (group[a[both]], group[b[both]]), w[both])
    out = out + out.T
    np.fill_diagonal(out, 0)
    return out


__all__ = ["communities", "groups", "island", "shore", "spread", "ties", "within", "world"]
