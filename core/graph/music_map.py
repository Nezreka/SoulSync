"""the map of a library's artists, worked out once and kept.

``build`` reads the library, asks core.graph.neighbours who sounds like whom
and core.graph.atlas where everybody sits. it takes seconds, so nobody waits
for it twice: core.graph.kept_map holds the answer on disk and has it made
again in the background when the library changed.

there are two ways to lay the same artists out: by the company they keep
(``near``) and by genre (``genre``). and there's what's missing (``missing``):
for each island the artists who belong there and aren't in the library.
"""

from __future__ import annotations

import math
import time
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np

from core.graph import atlas
from core.graph.genres import RECORDS, places, voted
from core.graph.neighbours import Artist, Links, filed_under, fill_in, link, named_alike, on_the_taste_map
from core.graph.who import FAR_OFF, Who, describe, tags_of
from core.text.normalize import artist_name_key
from utils.logging_config import get_logger

logger = get_logger("graph.music_map")

#: goes up when what's kept can't be read as before, or would look wrong
VERSION = 1
POOL = 120              # missing artists worked out for each island
ASKED = 80              # how many of an island the taste map is asked about
Tell = Callable[[float], None]


# ── the library ─────────────────────────────────────────────────────────────

def read_library(conn: Any) -> Library:
    """the artists of the library in scope with a release of their own on
    disk: them, how many releases each has, and who has a picture. two rows
    with one name are one artist here, the row with more releases"""
    from core.library2.sql_util import owned_sql
    has_rollup = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'lib2_artist_rollup'").fetchone()
    count = "(SELECT album_count FROM lib2_artist_rollup r WHERE r.artist_id = a.id)" if has_rollup else "0"
    best: Dict[str, Tuple[int, Artist, bool]] = {}
    for row in conn.execute(
            "SELECT a.id, a.name, a.genres, a.spotify_id, a.musicbrainz_id, a.external_ids, "
            f"a.image_url IS NOT NULL AND a.image_url <> '', {count} FROM lib2_artists a "
            "WHERE a.canonical_artist_id IS NULL AND a.name IS NOT NULL AND a.name <> '' "
            f"AND {owned_sql('release_artist', 'a')} ORDER BY a.id"):
        artist = Artist(row[0], str(row[1]).strip(), tags_of(row[2]),
                        filed_under({"spotify_id": row[3], "musicbrainz_id": row[4], "external_ids": row[5]}), row[4])
        releases = int(row[7] or 0)
        if artist.key and (artist.key not in best or releases > best[artist.key][0]):
            best[artist.key] = (releases, artist, bool(row[6]))
    found = sorted(best.values(), key=lambda f: f[1].id)
    return [f[1] for f in found], [f[0] for f in found], [f[2] for f in found]


def signature(conn: Any, artists: Sequence[Artist], chart_name: str = "") -> Dict[str, Any]:
    """what the map was made from, to see later whether it still holds"""
    newest = conn.execute("SELECT MAX(id) FROM similar_artists").fetchone()[0]
    return {"artists": len(artists), "ids": _checksum(a.id for a in artists),
            "similar": int(newest or 0), "chart": chart_name}


def _checksum(ids: Iterable[int]) -> str:
    import hashlib
    return hashlib.sha1(",".join(map(str, ids)).encode()).hexdigest()[:16]


# ── putting it together ─────────────────────────────────────────────────────

def dot_sizes(charted: Any, known: int) -> Any:
    """how big somebody is drawn: how many people play them, on a scale where
    the hundredth still stands out from the thousandth"""
    fame = np.where(charted >= 0, 1 - np.log1p(np.maximum(charted, 0)) / math.log(max(known, 3)), 0).clip(0, 1)
    return .26 + 1.5 * fame ** 1.6


Library = Tuple[List[Artist], List[int], List[bool]]


def build(conn: Any, *, library: Optional[Library] = None, profiles: Sequence[int] = (1,), chart: Any = None, before: Optional[Mapping[str, Any]] = None,
          tell: Tell = lambda part: None) -> Dict[str, Any]:
    """the whole map. ``before`` is the last one: what still fits stays where
    it was. ``tell`` hears how far along this is (0 to 1)"""
    started = time.monotonic()
    artists, releases, pictures = library or read_library(conn)
    n = len(artists)
    tell(.2)
    if not n:
        return {"v": VERSION, "built": int(time.time()), "artists": {"id": []}}
    named = named_alike(conn, artists, profiles)
    tell(.35)
    charted = on_the_taste_map(artists, chart)
    links = link(artists, named, chart, charted)
    tell(.45)
    own = _own_genres(conn, artists)
    genres, by_company = fill_in(own, links)
    size = dot_sizes(charted, len(chart) if chart is not None else 0)
    if chart is None:
        # nobody to say who's known: whoever fills more of the shelf
        size = .3 + .6 * (np.minimum(releases, 20) / 20) ** .6
    last = _last(before, artists)
    tell(.5)
    near = by_the_company(genres, size, links, last and last["near"], tell)
    into = places(genres)
    order = [g for g, _ in Counter(g for g in into if g).most_common()]
    by_genre = np.array([order.index(g) if g else len(order) for g in into], dtype=np.int64)
    at_genre = _lay(by_genre, size, links, last and last["genre"], tell, .7, .85)
    names = sorted({g for g in genres if g})
    index = {g: i for i, g in enumerate(names)}
    out: Dict[str, Any] = {
        "v": VERSION, "built": int(time.time()), "genres": names,
        "artists": {
            "id": [a.id for a in artists], "name": [a.name for a in artists],
            "genre": [index[g] if g else -1 for g in genres],
            "guess": [int(g) for g in by_company],
            "size": _short(size), "releases": releases, "pic": [int(p) for p in pictures],
            "known": [int(c) if c >= 0 else -1 for c in charted],
        },
        # "loose" is the island of those who fit nowhere, -1 when there are none
        "near": near,
        "genre": {**at_genre, "loose": len(order) if None in into else -1},
        "links": {"a": links.a.tolist(), "b": links.b.tolist(),
                  "w": np.round(links.w * 10).clip(1, 99).astype(int).tolist()},
    }
    name_islands(out)
    tell(1.0)
    logger.info("music map: %s artists, %s links, %s islands in %.1f s", n, len(links.a), len(near["islands"]),
                time.monotonic() - started)
    return out


def by_the_company(genres: Sequence[Optional[str]], size: Any, links: Links,
                   before: Optional[Mapping[str, Any]] = None, tell: Tell = lambda part: None) -> Dict[str, Any]:
    """who belongs together going by who sounds like whom, and where they all sit"""
    alone = atlas.groups(len(genres), links.a, links.b, links.w, before=before["start"] if before else None)
    group, loose = _join_by_genre(alone, genres)
    return {**_lay(group, size, links, before, tell, .55, .7), "loose": loose}


def _short(numbers: Any, places_: int = 2) -> List[float]:
    return np.round(numbers, places_).tolist()


def _own_genres(conn: Any, artists: Sequence[Artist]) -> List[Optional[str]]:
    """what each artist plays, going by their tags, what the services call
    them and what's on their albums"""
    albums: Dict[int, List[List[str]]] = defaultdict(list)
    for artist, raw in conn.execute("SELECT primary_artist_id, genres FROM lib2_albums "
                                    "WHERE genres IS NOT NULL AND genres NOT IN ('', '[]')"):
        albums[artist].append(tags_of(raw))
    return [voted(a.tags, _said_by_services(conn, a.name), albums.get(a.id, ())) for a in artists]


def _said_by_services(conn: Any, name: str) -> List[List[str]]:
    try:
        return [tags_of(raw) for (raw,) in conn.execute(
            "SELECT genres FROM metadata_cache_entities WHERE entity_type = 'artist' AND name = ? COLLATE NOCASE "
            "AND genres IS NOT NULL AND genres NOT IN ('', '[]') LIMIT 3", (name,))]
    except Exception as exc:  # noqa: BLE001 - no cache: the tags and albums say enough
        logger.debug("cached genres unreadable: %s", exc)
        return []


def _join_by_genre(group: Any, genres: Sequence[Optional[str]]) -> Tuple[Any, int]:
    """artists without company go to the island their genre is most at home
    on, and the rest get one of their own: the last. returns its number too,
    -1 when nobody's left over"""
    k = int(group.max(initial=-1)) + 1
    sizes = np.bincount(group[group >= 0], minlength=k)
    at_home: Dict[str, Counter] = defaultdict(Counter)
    for g, genre in zip(group.tolist(), genres, strict=True):
        if g >= 0 and genre:
            at_home[genre][g] += 1
    home = {genre: max(where, key=lambda g: (where[g] ** 1.5 / sizes[g], -g)) for genre, where in at_home.items()
            if max(where.values()) >= 3}
    joined = np.array([g if g >= 0 else home.get(genre or "", k)
                       for g, genre in zip(group.tolist(), genres, strict=True)], dtype=np.int64)
    return joined, (k if (joined == k).any() else -1)


def _lay(group: Any, size: Any, links: Links, before: Optional[Mapping[str, Any]], tell: Tell, low: float,
         high: float) -> Dict[str, Any]:
    """every island by itself, then side by side"""
    k = int(group.max(initial=-1)) + 1
    n = len(group)
    pos = np.zeros((n, 2))
    radius = np.zeros(k)
    match = _same_islands(group, k, before) if before else {}
    for g in range(k):
        inside = np.flatnonzero(group == g)
        a, b, w = atlas.within(n, inside, links.a, links.b, links.w)
        old = None
        if before and g in match:
            same = before["group"][inside] == match[g]
            if same.mean() > .7:
                old = np.where(same[:, None], before["pos"][inside] - before["middle"][match[g]], np.nan)
        at = atlas.island(a, b, w, size[inside], before=old, seed=g)
        pos[inside] = at
        radius[g] = (np.sqrt((at ** 2).sum(1)) + size[inside]).max() if len(inside) else 0
        tell(low + (high - low) * (g + 1) / k)
    middles = None
    if match:
        middles = np.full((k, 2), np.nan)
        for g, was in match.items():
            middles[g] = before["middle"][was]
    middle = atlas.world(radius, atlas.ties(k, group, links.a, links.b, links.w), before=middles)
    if k and middles is None:
        middle = middle - (middle.min(0) + middle.max(0)) / 2
    pos += middle[group]
    hues = _hues(k, match, before)
    return {"group": group.tolist(), "x": _short(pos[:, 0]), "y": _short(pos[:, 1]),
            "islands": [{"x": round(float(middle[g][0]), 2), "y": round(float(middle[g][1]), 2),
                         "r": round(float(radius[g]), 2), "hue": hues[g]} for g in range(k)]}


def _last(before: Optional[Mapping[str, Any]], artists: Sequence[Artist]) -> Optional[Dict[str, Any]]:
    """the last map read for these artists, or None when too little of it is left"""
    if not before or before.get("v") != VERSION or not before.get("artists", {}).get("id"):
        return None
    at = {artist: i for i, artist in enumerate(before["artists"]["id"])}
    was = np.array([at.get(a.id, -1) for a in artists])
    if (was >= 0).mean() < .8:
        return None
    out: Dict[str, Any] = {}
    for way in ("near", "genre"):
        old = before[way]
        middle = np.array([(i["x"], i["y"]) for i in old["islands"]]).reshape(-1, 2)
        pos = np.stack([np.asarray(old["x"]), np.asarray(old["y"])], 1)[was]
        out[way] = {"group": np.where(was >= 0, np.asarray(old["group"])[was], -1), "pos": pos, "middle": middle,
                    "hue": [i["hue"] for i in old["islands"]]}
        # those who fit nowhere: no company to start from
        out[way]["start"] = np.where(out[way]["group"] == old["loose"], -1, out[way]["group"])
    return out


def _same_islands(group: Any, k: int, before: Mapping[str, Any]) -> Dict[int, int]:
    """which island of the last map each one is, by who's on it"""
    shared = Counter((g, was) for g, was in zip(group.tolist(), before["group"].tolist(), strict=True) if was >= 0)
    match: Dict[int, int] = {}
    for (g, was), _n in shared.most_common():
        if g not in match and was not in match.values():
            match[g] = was
    return {g: was for g, was in match.items() if g < k}


def _hues(k: int, match: Mapping[int, int], before: Optional[Mapping[str, Any]]) -> List[int]:
    """a colour number for each island. one that was here before keeps its own"""
    kept = {g: before["hue"][was] for g, was in match.items()} if before else {}
    free = (h for h in range(10_000) if h not in set(kept.values()))
    return [kept[g] if g in kept else next(free) for g in range(k)]


def name_islands(found: Dict[str, Any], ways: Sequence[str] = ("near", "genre"), *, least: float = 0) -> None:
    """what each island is called: its genre, and who to know it by. a genre
    counts by how known its artists are and by how much more of it there is
    here than elsewhere. done again whenever artists are taken off a map, so
    a label never names somebody who isn't shown. ``least`` is the part of
    them who have to be called that: with fewer it has no genre"""
    artists, names = found["artists"], found["genres"]
    size = np.asarray(artists["size"], dtype=float)
    weight = size ** 2
    genre = np.asarray(artists["genre"], dtype=np.int64)
    known = genre >= 0
    overall = np.bincount(genre[known], weight[known], minlength=len(names)) / max(weight[known].sum(), 1e-9)
    for way in ways:
        group = np.asarray(found[way]["group"], dtype=np.int64)
        for g, island in enumerate(found[way]["islands"]):
            inside = np.flatnonzero(group == g)
            island["n"] = len(inside)
            island["top"] = inside[np.argsort(-size[inside], kind="stable")[:3]].tolist()
            tagged = inside[genre[inside] >= 0]
            island["genre"] = None
            island.pop("also", None)
            if len(tagged) and len(names) and g != found[way]["loose"]:
                share = np.bincount(genre[tagged], weight[tagged], minlength=len(names)) / weight[tagged].sum()
                if way == "genre":
                    share = np.bincount(genre[tagged], minlength=len(names)) / len(tagged)
                    island["genre"] = names[int(share.argmax())]
                    continue
                more = share * np.log1p(share / np.maximum(overall, 1e-9))
                for i, name in enumerate(names):
                    if name == "Electronic":
                        more[i] /= 2            # says little about anybody
                    elif name in RECORDS or share[i] < .2:
                        more[i] *= .1
                first = int(more.argmax())
                island["genre"] = names[first]
                # half a scene plays something else: it's called by both
                count = np.bincount(genre[tagged], minlength=len(names)).astype(float)
                if count[first] < len(inside) * least:
                    island["genre"] = None
                    continue
                here, count[first] = count[first], 0
                second = int(count.argmax())
                if count[second] >= max(here * .4, len(inside) * .17) and names[second] not in RECORDS:
                    island["also"] = names[second]


# ── what's missing ──────────────────────────────────────────────────────────

def find_missing(conn: Any, found: Mapping[str, Any], *, library: Optional[Library] = None,
                 profiles: Sequence[int] = (1,), chart: Any = None, pool: int = POOL) -> Dict[str, Any]:
    """for each island (by company) the artists who belong there and aren't in
    the library: who the services and the taste map name for the ones who
    are, the more of them the better"""
    ids = found["artists"]["id"]
    if not ids:
        return {"v": VERSION, "islands": []}
    artists, _releases, _pictures = library or read_library(conn)
    place = {artist: i for i, artist in enumerate(ids)}
    artists = [a for a in artists if a.id in place]
    at = [place[a.id] for a in artists]
    group = np.asarray(found["near"]["group"])
    size = np.asarray(found["artists"]["size"], dtype=float)
    mine = {a.key for a in artists} | other_names(conn)
    wants: List[Dict[str, Dict[str, Any]]] = [{} for _ in found["near"]["islands"]]
    for i, rows in named_alike(conn, artists, profiles).items():
        here = wants[group[at[i]]]
        for rank, (row, name) in enumerate(rows):
            key = artist_name_key(name)
            if not key or key in mine:
                continue
            who = here.setdefault(key, {"name": name, "row": row, "score": 0.0, "by": Counter()})
            points = 1 / (1 + rank / 12)
            who["score"] += points
            who["by"][at[i]] += points
    if chart is not None:
        _ask_the_chart(chart, artists, at, group, size, mine, wants)
    out = []
    everybody: List[Tuple[Dict[str, Any], Who]] = []
    for here in wants:
        # somebody only one artist leads to is a guess; the more agree the better
        best = sorted(here.items(), key=lambda kv: (-kv[1]["score"] * (1 + .35 * (len(kv[1]["by"]) - 1)), kv[0]))[:pool]
        out.append([])
        for key, one in best:
            who = Who(one["name"], key, {"musicbrainz": one["mbid"]} if one.get("mbid") else {}, row=one.get("row"))
            out[-1].append({"name": who.name, "key": key, "score": round(one["score"], 2),
                            "by": [i for i, _ in one["by"].most_common(6)]})
            everybody.append((out[-1][-1], who))
    describe(conn, [who for _one, who in everybody], chart)
    genres = [found["genres"][g] if g >= 0 else None for g in found["artists"]["genre"]]
    for one, who in everybody:
        genre = who.genre
        if not genre:
            near = Counter(genres[i] for i in one["by"] if genres[i])
            genre = near.most_common(1)[0][0] if near else None
        one.update(image=who.image, ids=who.ids, tags=who.tags[:5], genre=genre, known=who.known)
    return {"v": VERSION, "built": found["built"], "islands": out}


def _ask_the_chart(chart: Any, artists: Sequence[Artist], at: Sequence[int], group: Any, size: Any, mine: Set[str],
                   wants: List[Dict[str, Dict[str, Any]]]) -> None:
    charted = on_the_taste_map(artists, chart)
    have = [int(c) for c in charted if c >= 0]
    where = {int(c): at[i] for i, c in enumerate(charted) if c >= 0}
    for g, here in enumerate(wants):
        inside = [int(c) for i, c in enumerate(charted) if c >= 0 and group[at[i]] == g]
        inside = sorted(inside, key=lambda c: -size[where[c]])[:ASKED]
        if not inside:
            continue
        picks = chart.around({c: 1.0 for c in inside}, POOL, leave_out=have, adventurous=.5)
        top = picks[0].score if picks else 0
        for turn, found in enumerate(picks):
            key = artist_name_key(found.name)
            if not key or key in mine or found.score < top * FAR_OFF:
                continue
            who = here.setdefault(key, {"name": found.name, "score": 0.0, "by": Counter()})
            who["mbid"] = found.mbid
            points = 3 * (1 - turn / len(picks))
            who["score"] += points
            because = chart.find(found.because)
            if because in where:
                who["by"][where[because]] += points


def other_names(conn: Any) -> Set[str]:
    """the other spellings the library knows its artists by"""
    return {artist_name_key(str(name)) for (name,) in conn.execute(
        "SELECT name FROM lib2_artists WHERE canonical_artist_id IS NOT NULL AND name IS NOT NULL")} - {""}


def on_the_shore(found: Mapping[str, Any], islands: Sequence[Sequence[Mapping[str, Any]]], *,
                 each: Callable[[int], int]) -> Dict[str, Any]:
    """the missing ones around their islands, everybody on the side of the
    artists who lead to them, and the islands moved apart to make room"""
    near = found["near"]
    x, y = np.asarray(near["x"]), np.asarray(near["y"])
    old = np.array([(i["x"], i["y"]) for i in near["islands"]]).reshape(-1, 2)
    size = .8
    out: List[Dict[str, Any]] = []
    around, reach = [], []
    for g, island in enumerate(near["islands"]):
        some = list(islands[g][:each(island["n"])]) if g < len(islands) else []
        angle = np.zeros(len(some))
        for i, who in enumerate(some):
            by = [b for b in who["by"] if b < len(x)]
            if by:
                angle[i] = math.atan2(float(y[by].mean() - old[g][1]), float(x[by].mean() - old[g][0]))
            else:
                angle[i] = i * atlas.GOLDEN
        places_, far = atlas.shore(angle, size, island["r"])
        around.append((some, places_))
        reach.append(far)
    middle = old
    if len(old) > 1:
        wider = float(np.sum(reach) / max(np.sum([i["r"] for i in near["islands"]]), 1e-9))
        middle = atlas.world(np.array(reach), np.zeros((len(old), len(old))), before=old * max(wider, 1.0))
    for g, (some, places_) in enumerate(around):
        for who, at in zip(some, places_, strict=True):
            out.append({**who, "island": g, "x": round(float(middle[g][0] + at[0]), 2),
                        "y": round(float(middle[g][1] + at[1]), 2)})
    return {"artists": out, "size": size,
            "islands": [{"x": round(float(m[0]), 2), "y": round(float(m[1]), 2), "r": round(float(r), 2)}
                        for m, r in zip(middle, reach, strict=True)]}


# ── for one person ──────────────────────────────────────────────────────────

def only(found: Mapping[str, Any], seen: Set[int]) -> Dict[str, Any]:
    """the map with just these artists on it, for a profile that isn't shown
    everything. islands that end up empty go, and the labels are made again"""
    ids = found["artists"]["id"]
    keep = [i for i, artist in enumerate(ids) if artist in seen]
    at = {i: k for k, i in enumerate(keep)}
    out = {**found, "artists": {key: [column[i] for i in keep] for key, column in found["artists"].items()}}
    pairs = [(at[a], at[b], w) for a, b, w in zip(found["links"]["a"], found["links"]["b"], found["links"]["w"],
                                                  strict=True) if a in at and b in at]
    out["links"] = {"a": [p[0] for p in pairs], "b": [p[1] for p in pairs], "w": [p[2] for p in pairs]}
    for way in ("near", "genre"):
        was = found[way]
        group = [was["group"][i] for i in keep]
        left = sorted(set(group))
        now = {g: k for k, g in enumerate(left)}
        out[way] = {"group": [now[g] for g in group], "x": [was["x"][i] for i in keep], "y": [was["y"][i] for i in keep],
                    "islands": [dict(was["islands"][g]) for g in left], "loose": now.get(was["loose"], -1)}
    used = sorted({g for g in out["artists"]["genre"] if g >= 0})
    renamed = {g: k for k, g in enumerate(used)}
    out["genres"] = [found["genres"][g] for g in used]
    out["artists"]["genre"] = [renamed.get(g, -1) for g in out["artists"]["genre"]]
    name_islands(out)
    return out


def only_missing(found: Mapping[str, Any], islands: Sequence[Sequence[Mapping[str, Any]]], seen: Set[int],
                 ) -> List[List[Dict[str, Any]]]:
    """the missing ones for ``only(found, seen)``: islands and artists have
    other numbers there, and somebody only hidden artists lead to isn't shown"""
    keep = [i for i, artist in enumerate(found["artists"]["id"]) if artist in seen]
    at = {i: k for k, i in enumerate(keep)}
    out = []
    for g in sorted({found["near"]["group"][i] for i in keep}):
        here = [{**who, "by": [at[b] for b in who["by"] if b in at]} for who in (islands[g] if g < len(islands) else ())]
        out.append([who for who in here if who["by"]])
    return out


__all__ = ["VERSION", "build", "by_the_company", "dot_sizes", "find_missing", "name_islands", "on_the_shore", "only",
           "only_missing", "other_names", "read_library", "signature"]
