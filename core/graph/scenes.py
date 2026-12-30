"""the smaller maps: your watchlist, one genre, and outward from one artist.

each is worked out here down to where everybody sits, in one shape, so the
page has one way to draw them all. an artist somebody blocked is left out
before anything is placed: no hole, and no link that leads nowhere.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from core.graph import atlas, music_map
from core.graph.genres import OTHER, genre_of
from core.graph.neighbours import Links, _taste, fill_in
from core.graph.who import SOURCES, Who, describe, look_up, mark_owned, similar_to, watched_names

Hides = Callable[[Who], bool]
#: the genre the map of the library gave its artists, by their id
Told = Mapping[int, str]
NOTHING: Told = {}

SIMILAR = 20            # similar artists for each one you watch, at most
EVERYBODY = 4000        # and on the whole map
FIRST_RING = 30
SECOND_RING = 12        # for each of the first
AT_ONCE = 1200          # artists of a genre on the map before "more"
LOOSELY = .3


def _nobody(_who: Who) -> bool:
    return False


# ── the shape every map has ─────────────────────────────────────────────────

def _scene(kind: str, people: Sequence[Who], roles: Sequence[str], genres: Sequence[Optional[str]], links: Links,
           size: Any, laid: Mapping[str, Any], **more: Any) -> Dict[str, Any]:
    names = sorted({g for g in genres if g})
    at = {g: i for i, g in enumerate(names)}
    found = {
        "genres": names, "artists": {"size": np.round(size, 2).tolist(), "genre": [at[g] if g else -1 for g in genres]},
        "near": dict(laid),
    }
    # inside one genre most have no closer tag: a few old school ones don't name a group
    music_map.name_islands(found, ("near",), least=.25 if kind == "genre" else 0)
    near = found["near"]
    return {
        "state": "ready", "kind": kind, "genres": names,
        "artists": [
            {"key": w.key, "name": w.name, "x": x, "y": y, "size": s, "group": g, "genre": at[genre] if genre else -1,
             "role": role, "id": w.artist, "watched": w.watched, "known": w.known, "pic": w.image, "ids": w.ids,
             "tags": w.tags[:5]}
            for w, role, genre, x, y, s, g in zip(people, roles, genres, near["x"], near["y"],
                                                  found["artists"]["size"], near["group"], strict=True)],
        "islands": near["islands"], "loose": near["loose"],
        "links": {"a": links.a.tolist(), "b": links.b.tolist(),
                  "w": np.round(links.w * 10).clip(1, 99).astype(int).tolist()},
        **more,
    }


def _links(pairs: Mapping[Tuple[int, int], float]) -> Links:
    if not pairs:
        return Links(np.zeros(0, int), np.zeros(0, int), np.zeros(0))
    ends = np.array(list(pairs), dtype=np.int64)
    return Links(ends[:, 0], ends[:, 1], np.array(list(pairs.values()), dtype=float))


def _pair(i: int, j: int) -> Tuple[int, int]:
    return (i, j) if i < j else (j, i)


def _genres(people: Sequence[Who], told: Told) -> List[Optional[str]]:
    return [(told.get(w.artist) if w.artist else None) or w.genre for w in people]


def _known(people: Sequence[Who]) -> Any:
    return np.array([w.known for w in people], dtype=np.int64)


# ── your watchlist ──────────────────────────────────────────────────────────

def watched(conn: Any, profile: int) -> List[Who]:
    """everybody on this profile's watchlist, once"""
    out: Dict[str, Who] = {}
    columns = ("spotify_artist_id", "deezer_artist_id", "itunes_artist_id", "musicbrainz_artist_id", "discogs_artist_id")
    for row in conn.execute(f"SELECT id, artist_name, image_url, {', '.join(columns)} FROM watchlist_artists "
                            "WHERE profile_id = ? AND artist_name IS NOT NULL ORDER BY id", (profile,)):
        ids = {source: str(value) for source, value in zip(SOURCES, row[3:], strict=True) if value}
        who = Who(str(row[1]).strip(), ids=ids, image=row[2], watched=True)
        # the scanner files their similar artists under the first of these it has
        who.filed = tuple(dict.fromkeys(
            i for i in (row[3] or row[5] or str(row[0]), ids.get("spotify"), ids.get("musicbrainz")) if i))
        if who.key:
            out.setdefault(who.key, who)
    return list(out.values())


def watchlist_mark(conn: Any, profile: int) -> str:
    """changes whenever the watchlist or what's known about it does"""
    rows = conn.execute("SELECT COUNT(*), MAX(id), SUM(id) FROM watchlist_artists WHERE profile_id = ?",
                        (profile,)).fetchone()
    newest = conn.execute("SELECT MAX(id) FROM similar_artists").fetchone()[0]
    # the worker adds rows all day. a few more names are no reason to draw it again
    return f"{tuple(rows)}:{(newest or 0) // 2000}"


def watchlist(conn: Any, profile: int, *, chart: Any = None, hides: Hides = _nobody, told: Told = NOTHING,
              tell: Callable[[float], None] = lambda part: None) -> Dict[str, Any]:
    """who you watch, and who's like them"""
    mine = watched(conn, profile)
    if not mine:
        return {"state": "empty", "kind": "watchlist"}
    describe(conn, mine, chart)
    tell(.15)
    each = max(3, min(SIMILAR, EVERYBODY // len(mine)))
    at = {w.key: i for i, w in enumerate(mine)}
    people = list(mine)
    pairs: Dict[Tuple[int, int], float] = {}
    for turn, who in enumerate(mine):
        for near in similar_to(conn, who, profiles=(1, profile), chart=chart, limit=each):
            if near.key not in at:
                if hides(near):
                    continue
                at[near.key] = len(people)
                people.append(near)
            ends = _pair(at[who.key], at[near.key])
            if ends[0] != ends[1]:
                pairs[ends] = max(pairs.get(ends, 0), near.score)
        tell(.15 + .45 * (turn + 1) / len(mine))
    fresh = people[len(mine):]
    describe(conn, fresh, chart, ask_the_cache=len(fresh) <= 1500)
    gone = {i for i in range(len(mine), len(people)) if hides(people[i])}       # a blocked genre shows only now
    if gone:
        people, pairs = _without(people, pairs, gone)
    mark_owned(conn, people)
    links = _links(pairs)
    genres, _guessed = fill_in(_genres(people, told), links)
    known = music_map.dot_sizes(_known(people), len(chart) if chart is not None else 0)
    size = np.where([w.watched for w in people], np.maximum(known, .9) + .35, known * .7 + .2)
    tell(.7)
    laid = music_map.by_the_company(genres, size, links)
    return _scene("watchlist", people, ["watched" if w.watched else "like" for w in people], genres, links, size, laid,
                  watched=len(mine))


def _without(people: List[Who], pairs: Mapping[Tuple[int, int], float], gone: Iterable[int],
             ) -> Tuple[List[Who], Dict[Tuple[int, int], float]]:
    out = set(gone)
    now = {i: k for k, i in enumerate(i for i in range(len(people)) if i not in out)}
    return [people[i] for i in now], {(now[a], now[b]): w for (a, b), w in pairs.items() if a in now and b in now}


# ── outward from one artist ─────────────────────────────────────────────────

def explore(conn: Any, center: Who, *, profile: int = 1, chart: Any = None, hides: Hides = _nobody,
            told: Told = NOTHING) -> Dict[str, Any]:
    """one artist in the middle, who's like them around, and behind each of
    those the ones they lead on to"""
    first = [w for w in similar_to(conn, center, profiles=(1, profile), chart=chart, limit=FIRST_RING + 10)
             if not hides(w)][:FIRST_RING]
    if not first:
        return {"state": "empty", "kind": "explore", "name": center.name}
    describe(conn, first, chart)
    first = [w for w in first if not hides(w)]
    people = [center, *first]
    at = {w.key: i for i, w in enumerate(people)}
    parent = [-1] + [0] * len(first)
    pairs = {(0, i): 1 + w.score for i, w in enumerate(first, 1)}
    for i, who in enumerate(first, 1):
        # only the ids that can't be somebody else's: a deezer and an itunes id are both plain numbers
        who.filed = tuple(v for s, v in who.ids.items() if s in ("spotify", "musicbrainz"))
        new = 0
        for near in similar_to(conn, who, profiles=(1, profile), chart=chart, limit=SECOND_RING * 3):
            j = at.get(near.key)
            if j is None:
                if new >= SECOND_RING or hides(near):
                    continue
                j = at[near.key] = len(people)
                people.append(near)
                parent.append(i)
                new += 1
            if j != i and j != 0:
                pairs[_pair(i, j)] = max(pairs.get(_pair(i, j), 0), near.score)
    second = people[len(first) + 1:]
    describe(conn, second, chart)
    gone = {i for i in range(len(first) + 1, len(people)) if hides(people[i])}
    if gone:
        parent = [p for i, p in enumerate(parent) if i not in gone]
        people, pairs = _without(people, pairs, gone)
    mark_owned(conn, people)
    names = watched_names(conn, profile)
    for who in people:
        who.watched = who.key in names
    links = _links(pairs)
    genres, _guessed = fill_in(_genres(people, told), links)
    for i, p in enumerate(parent):
        genres[i] = genres[i] or (genres[p] if p >= 0 else None)    # nobody knows: the colour of the branch
    known = music_map.dot_sizes(_known(people), len(chart) if chart is not None else 0)
    size = np.array([3.0 if i == 0 else 1.5 if p == 0 else .55 + .3 * float(known[i])
                     for i, p in enumerate(parent)])
    x, y = _rings(parent, size, links, genres)
    order = [g for g, _n in Counter(g or OTHER for g in genres).most_common()]
    group = [order.index(g or OTHER) for g in genres]
    laid = {"group": group, "x": np.round(x, 2).tolist(), "y": np.round(y, 2).tolist(), "loose": -1,
            "islands": [{"x": 0, "y": 0, "r": 0, "hue": i} for i in range(len(order))]}
    roles = ["center" if i == 0 else "ring1" if p == 0 else "ring2" for i, p in enumerate(parent)]
    return _scene("explore", people, roles, genres, links, size, laid, name=center.name)


def _rings(parent: Sequence[int], size: Any, links: Links, genres: Sequence[Optional[str]]) -> Tuple[Any, Any]:
    """the middle, a circle around it, and behind each of those a fan of who
    they lead to. neighbours on the circle are the ones with most in common"""
    n = len(parent)
    x, y = np.zeros(n), np.zeros(n)
    first = [i for i, p in enumerate(parent) if p == 0]
    kids = {i: [j for j, p in enumerate(parent) if p == i] for i in first}
    alike: Dict[Tuple[int, int], float] = Counter()
    owner = {j: i for i, some in kids.items() for j in some} | {i: i for i in first}
    for a, b, w in zip(links.a.tolist(), links.b.tolist(), links.w.tolist(), strict=True):
        i, j = owner.get(a), owner.get(b)
        if i is not None and j is not None and i != j:
            alike[_pair(i, j)] += w
    round_: List[int] = []
    left = list(first)
    while left:
        last = round_[-1] if round_ else None
        nxt = left[0] if last is None else max(
            left, key=lambda i: (alike.get(_pair(last, i), 0) + (.8 if genres[i] and genres[i] == genres[last] else 0),
                                 -i))
        round_.append(nxt)
        left.remove(nxt)
    share = np.array([3.5 + len(kids[i]) ** .7 for i in round_])
    wide = share / share.sum() * 2 * math.pi
    middles = np.cumsum(wide) - wide / 2 - math.pi / 2 - wide[0] / 2
    # with many of them every other one steps back, so the circle stays small and the faces big
    room = 2 * float(size[first].max()) + .5
    back = np.arange(len(round_)) % 2 * room * .9 if len(round_) > 8 else np.zeros(len(round_))
    inner = float(size[0] + size[first].max()) + 1.6
    while True:
        reach = inner + back
        at = np.stack([reach * np.cos(middles), reach * np.sin(middles)], axis=1)
        apart = np.linalg.norm(at[:, None] - at[None], axis=2) + np.eye(len(at)) * room
        if apart.min() >= room * .999:
            break
        inner *= 1.05
    x[round_], y[round_] = at[:, 0], at[:, 1]
    step = 2 * float(max((size[j] for some in kids.values() for j in some), default=.5)) + .35
    for i, angle, middle in zip(round_, wide.tolist(), middles.tolist(), strict=True):
        far, todo = float(reach.max() + size[i]) + step * .9, sorted(kids[i], key=lambda j: -size[j])
        while todo:
            fit = max(1, int((far * angle - step * .5) // step))
            row, todo = todo[:fit], todo[fit:]
            for k, j in enumerate(row):
                a = middle + (k - (len(row) - 1) / 2) * step / far
                x[j], y[j] = far * math.cos(a), far * math.sin(a)
            far += step
    return x, y


# ── one genre ───────────────────────────────────────────────────────────────

def genre_people(rows: Sequence[Mapping[str, Any]]) -> List[Who]:
    return [Who(r["name"], r["key"], dict(r.get("ids") or {}), list(r.get("tags") or ()), r.get("pic"),
                known=int(r.get("known", -1))) for r in rows]


def genre(conn: Any, name: str, people: List[Who], *, profile: int = 1, chart: Any = None, hides: Hides = _nobody,
          most: int = AT_ONCE, tell: Callable[[float], None] = lambda part: None) -> Dict[str, Any]:
    """everybody here who plays ``name``, best known first, and yours
    whatever their place. they stand with who they sound like"""
    names = watched_names(conn, profile)
    people = [w for w in people if not hides(w) or w.artist]
    mark_owned(conn, people)
    for who in people:
        who.watched = who.key in names
    total = len(people)
    mine = sum(1 for w in people if w.artist or w.watched)
    if not people:
        return {"state": "empty", "kind": "genre", "name": name}
    order = sorted(range(total), key=lambda i: (not (people[i].artist or people[i].watched), i))
    keep = sorted(order[:most])
    people = [people[i] for i in keep]
    tell(.3)
    pairs: Dict[Tuple[int, int], float] = defaultdict(float)
    known = _known(people)
    if chart is not None:
        on = np.flatnonzero(known >= 0)
        if len(on) > 1:
            # among artists of one genre "nearest" is enough, they all have something in common
            _taste(pairs, on, chart.vectors[known[on]], close=LOOSELY)
    links = _links(pairs)
    tell(.45)
    sizes = music_map.dot_sizes(known, len(chart) if chart is not None else 0)
    size = np.where([bool(w.artist or w.watched) for w in people], sizes + .25, sizes)
    # what sets one corner of a genre apart is a closer tag than its own
    closer = [_closer(w.tags, name) for w in people]
    laid = music_map.by_the_company(closer, size, links, tell=tell)
    return _scene("genre", people, ["mine" if w.artist else "like" for w in people], closer, links, size, laid,
                  name=name, total=total, mine=mine)


def _closer(tags: Sequence[str], genre_: str) -> Optional[str]:
    """the first tag that says more than the genre's own name"""
    own = set(_words(genre_)) | _SAME.get(genre_, set()) | {"music", "and", "n"}
    for tag in tags:
        text = " ".join(tag.split())
        if "/" not in text and genre_of(text) == genre_ and set(_words(text)) - own:
            return text.title() if text.islower() else text
    return None


#: other words for the genre itself: "Rap" isn't a corner of hip-hop
_SAME = {"Hip-Hop": {"rap", "hiphop"}, "Drum & Bass": {"dnb", "drumnbass"}, "R&B": {"rnb"}, "Synthwave": {"retrowave"},
         "K-Pop": {"kpop", "korean"}, "J-Pop": {"jpop", "japanese"}, "Lo-fi": {"lofi", "chillhop"}}


def _words(text: str) -> List[str]:
    return re.findall(r"\w+", text.casefold())


__all__ = ["AT_ONCE", "explore", "genre", "genre_people", "look_up", "watched", "watchlist", "watchlist_mark"]
