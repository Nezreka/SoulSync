"""who sounds like whom, among the artists of one library.

two sources, both here already: the similar artists the services named (the
``similar_artists`` table, filed under one of the artist's own ids), and the
taste map, which knows who is played by the same people. the table alone leaves
half a library without a neighbour until the worker has asked about everybody.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from core.graph.genres import BROAD, parent_of
from core.text.normalize import artist_name_key

NEAREST = 8             # neighbours the taste map gives each artist
CLOSE = 0.55            # less alike than this and they aren't neighbours
AT_ONCE = 4_000_000     # how many pairs are compared at a time: 60 MB, whatever the library
RANK_HALVES = 12.0      # the 13th name on a service's list counts half the first


@dataclass
class Artist:
    id: int
    name: str
    tags: List[str] = field(default_factory=list)
    #: the ids its similar artists can be filed under
    filed: Tuple[str, ...] = ()
    mbid: Optional[str] = None
    key: str = ""

    def __post_init__(self) -> None:
        self.key = self.key or artist_name_key(self.name)


@dataclass
class Links:
    """undirected, each pair once: ``a[i]`` and ``b[i]`` are neighbours, ``w[i]`` how much"""
    a: Any
    b: Any
    w: Any


def filed_under(row: Any) -> Tuple[str, ...]:
    """the ids an artist's neighbours may be saved under: the one the worker
    picks, and the two that can't be mixed up. a deezer and an itunes id are
    both plain numbers, so a second numeric one could be somebody else's"""
    from core.similar_artists_worker import pick_source_artist_id
    picked = pick_source_artist_id(row)
    ids = [picked, row.get("spotify_id"), row.get("musicbrainz_id")]
    return tuple(dict.fromkeys(str(i) for i in ids if i))


def named_alike(conn: Any, artists: Sequence[Artist], profiles: Iterable[int]) -> Dict[int, List[Tuple[int, str]]]:
    """artist's place in ``artists`` -> the (row id, name) pairs filed under it, best first.

    the table's own unique key holds all three columns, so this never opens
    the rows themselves: half a second for 350,000 of them, not half a minute.
    """
    owner: Dict[str, int] = {}
    for i, artist in enumerate(artists):
        for filed in artist.filed:
            owner.setdefault(filed, i)
    out: Dict[int, List[Tuple[int, str]]] = defaultdict(list)
    for profile in dict.fromkeys(profiles):
        for source, name, row in conn.execute(
                "SELECT source_artist_id, similar_artist_name, id FROM similar_artists WHERE profile_id = ?",
                (profile,)):
            i = owner.get(source)
            if i is not None and name:
                out[i].append((row, name))
    for rows in out.values():
        rows.sort()
    return out


def on_the_taste_map(artists: Sequence[Artist], chart: Any) -> Any:
    """each artist's place in the taste map, -1 when it doesn't know them"""
    if chart is None:
        return np.full(len(artists), -1)
    found = (chart.find(a.name, a.mbid) for a in artists)
    return np.array([-1 if at is None else at for at in found], dtype=np.int64)


def link(artists: Sequence[Artist], named: Dict[int, List[Tuple[int, str]]], chart: Any = None,
         charted: Any = None) -> Links:
    """the pairs of ``artists`` that are neighbours"""
    n = len(artists)
    at: Dict[str, int] = {}
    for i, artist in enumerate(artists):
        at.setdefault(artist.key, i)
    pairs: Dict[Tuple[int, int], float] = defaultdict(float)
    for i, rows in named.items():
        for rank, (_row, name) in enumerate(rows):
            j = at.get(artist_name_key(name))
            if j is not None and j != i:
                pairs[(i, j) if i < j else (j, i)] += 1 / (1 + rank / RANK_HALVES)
    if chart is not None:
        charted = on_the_taste_map(artists, chart) if charted is None else charted
        known = np.flatnonzero(charted >= 0)
        _taste(pairs, known, chart.vectors[charted[known]])
    if not pairs:
        return Links(np.zeros(0, int), np.zeros(0, int), np.zeros(0))
    ends = np.array(list(pairs), dtype=np.int64)
    links = Links(ends[:, 0], ends[:, 1], np.array(list(pairs.values())))
    assert links.b.max() < n
    return links


def _taste(pairs: Dict[Tuple[int, int], float], known: Any, vectors: Any, *, close: float = CLOSE) -> None:
    k = min(NEAREST, len(known) - 1)
    if k < 1:
        return
    step = max(64, AT_ONCE // len(known))
    for start in range(0, len(known), step):
        near = vectors[start:start + step] @ vectors.T
        rows = np.arange(len(near))
        near[rows, start + rows] = -1
        best = np.argpartition(-near, k - 1, axis=1)[:, :k]
        for x, columns in enumerate(best):
            i = int(known[start + x])
            for y in columns:
                alike = float(near[x, y])
                if alike > close:
                    j = int(known[y])
                    pairs[(i, j) if i < j else (j, i)] += alike ** 4 * .8


def fill_in(genres: Sequence[Optional[str]], links: Links, *, rounds: int = 3) -> Tuple[List[Optional[str]], List[bool]]:
    """each artist's genre with the company they keep taken into account: one
    for the artists nobody tagged, a closer one for a broad tag, and another
    one where a service is plainly wrong (it says Alanis Morissette is New
    Age, and not one of her twenty neighbours is). returns the genres and
    which of them come from the company"""
    out = list(genres)
    guessed = [False] * len(out)
    near: List[List[Tuple[int, float]]] = [[] for _ in out]
    for a, b, w in zip(links.a.tolist(), links.b.tolist(), links.w.tolist(), strict=True):
        near[a].append((b, w))
        near[b].append((a, w))
    for turn in range(rounds):
        found: Dict[int, str] = {}
        for i, own in enumerate(out):
            if own is None or not turn:
                genre = _by_company(own, [(out[j], w) for j, w in near[i] if out[j]])
                if genre and genre != own:
                    found[i] = genre
        for i, genre in found.items():
            out[i], guessed[i] = genre, True
        if not found:
            break
    return out, guessed


def _by_company(own: Optional[str], company: Sequence[Tuple[Optional[str], float]]) -> Optional[str]:
    votes: Dict[str, float] = defaultdict(float)
    voters: Dict[str, int] = defaultdict(int)
    for genre, w in company:
        if genre:
            votes[genre] += w
            voters[genre] += 1
    if not votes:
        return None
    everybody = sum(votes.values())

    def most(among: Iterable[str], share: float, least: int) -> Optional[str]:
        best = max(among, key=lambda g: (votes[g], g), default=None)
        return best if best and voters[best] >= least and votes[best] >= everybody * share else None

    if own is None:
        return most(votes, .3, 2)
    family = [g for g in votes if parent_of(g) == parent_of(own)]
    if len(company) >= 6 and sum(votes[g] for g in family) < everybody * .12:
        # "Electronic" is what a service says about anything with a computer
        # in it: no reason to take a tag away
        return most([g for g in votes if g != "Electronic"], .25, 3)
    if own in BROAD:
        return most([g for g in family if g not in BROAD], .5, 4)
    return None


__all__ = ["Artist", "Links", "filed_under", "fill_in", "link", "named_alike", "on_the_taste_map"]
