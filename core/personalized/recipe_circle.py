"""Who is like the artists a mix starts from, and what to play by them.

The similar artists stored here cover the artists you watch and own. A mix can
start from anybody, so one we know too few about is looked up (the taste map on
this server first, then last.fm, listenbrainz and deezer, all remembered), and
the artists like those come
after the ones like the seed. A new artist nothing here has a song by is asked
for their best known ones: the mix was two songs long when the seed was new.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("personalized.recipe_circle")

FEW = 15             # fewer than this stored, and it's looked up
EACH = 40            # similar artists of one seed
THROUGH = 40         # how many of those are asked who THEY are like
FURTHER = 120        # and how many artists that may add
SECONDS = 8.0        # all the asking for one mix while somebody waits for it
PATIENT = 25.0       # and for one that's built in the background
AT_ONCE = 4
#: the test suite turns this off
ONLINE = True


def _norm(text: Any) -> str:
    return str(text or "").strip().casefold()


class Near(NamedTuple):
    name: str
    seed: str        # the one of yours they are like
    near: bool       # like the seed, not only like somebody who is


def ask(what: Callable[[str], Any], names: Sequence[str], until: Optional[float] = None) -> Dict[str, Any]:
    """{name: answer} for what came back by ``until`` (monotonic). a failure is no answer"""
    names = list(dict.fromkeys(n for n in names if n))
    until = until if until is not None else time.monotonic() + SECONDS
    if not ONLINE or not names or time.monotonic() >= until:
        return {}
    pool = ThreadPoolExecutor(max_workers=min(AT_ONCE, len(names)), thread_name_prefix="recipe-ask")

    def one(name: str) -> Any:
        return what(name) if time.monotonic() < until else None
    asked = {pool.submit(one, n): n for n in names}
    done, _late = wait(asked, timeout=max(0.0, until - time.monotonic()))
    pool.shutdown(wait=False, cancel_futures=True)
    out = {}
    for f in done:
        try:
            if f.result():
                out[asked[f]] = f.result()
        except Exception as exc:  # noqa: BLE001 - the others still answer
            logger.debug("lookup of %s failed: %s", asked[f], exc)
    return out


def _edges(conn, names: Sequence[str]) -> Dict[str, List[Tuple[int, str]]]:
    """{name: [(rank, similar artist), ...]} as stored, by any of the ids an
    artist goes by. who is like whom is the same for every profile"""
    ids: Dict[str, str] = {}
    asked = json.dumps([str(n).lower() for n in names])
    for sql in (
        "SELECT name, spotify_id, json_extract(external_ids, '$.itunes'), json_extract(external_ids, '$.deezer'), "
        "musicbrainz_id FROM lib2_artists WHERE LOWER(name) IN (SELECT value FROM json_each(?))",
        "SELECT similar_artist_name, similar_artist_spotify_id, similar_artist_itunes_id, similar_artist_deezer_id, "
        "similar_artist_musicbrainz_id FROM similar_artists WHERE profile_id IN (SELECT id FROM profiles) "
        "AND LOWER(similar_artist_name) IN (SELECT value FROM json_each(?))",
    ):
        for row in conn.execute(sql, (asked,)):
            for i in tuple(row)[1:]:
                if i:
                    ids.setdefault(str(i), _norm(row[0]))
    out: Dict[str, Dict[str, Tuple[int, str]]] = {}
    for source, name, rank in conn.execute(
            "SELECT source_artist_id, similar_artist_name, similarity_rank FROM similar_artists "
            "WHERE source_artist_id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(ids)),)):
        who, key, rank = ids.get(str(source)), _norm(name), int(rank or 99)
        if who and key and key != who:
            had = out.setdefault(who, {}).get(key)
            if had is None or rank < had[0]:
                out[who][key] = (rank, name)
    return {who: sorted(them.values()) for who, them in out.items()}


def _reverse(conn, name: str) -> List[str]:
    """the artists here who say they are like this one"""
    sources = [str(r[0]) for r in conn.execute(
        "SELECT source_artist_id FROM similar_artists WHERE profile_id IN (SELECT id FROM profiles) "
        "AND LOWER(similar_artist_name) = ? ORDER BY similarity_rank LIMIT 60", (str(name).lower(),))]
    if not sources:
        return []
    asked, named = json.dumps(sources), {}
    for column in ("spotify_id", "json_extract(external_ids, '$.itunes')", "json_extract(external_ids, '$.deezer')",
                   "musicbrainz_id"):
        for i, who in conn.execute(f"SELECT {column}, name FROM lib2_artists "
                                   f"WHERE {column} IN (SELECT value FROM json_each(?))", (asked,)):
            if i and who:
                named.setdefault(str(i), who)
    return list(dict.fromkeys(named[s] for s in sources if s in named))


def similar(database, seeds: Sequence[str], until: Optional[float] = None) -> Dict[str, List[str]]:
    """{seed: the artists like them, closest first}"""
    seeds = list(dict.fromkeys(_norm(s) for s in seeds if _norm(s)))
    if not seeds:
        return {}
    with database._get_connection() as conn:
        out = {who: [name for _rank, name in them] for who, them in _edges(conn, seeds).items()}
        few = [s for s in seeds if len(out.get(s, ())) < FEW]
        back = {s: _reverse(conn, s) for s in few}

    def look_up(name: str) -> List[str]:
        from core.lastfm_fallback import similar_artists
        return [r["name"] for r in similar_artists(name, limit=EACH)[0] if r.get("name")]
    from core.discovery import taste_map
    found = {s: them for s in few if len(them := taste_map.like(s, EACH)) >= FEW}
    found.update(ask(look_up, [s for s in few if s not in found], until))
    merged = {}
    for s in seeds:
        them: Dict[str, str] = {}
        for name in (*out.get(s, ()), *found.get(s, ()), *back.get(s, ())):
            if _norm(name) != s:
                them.setdefault(_norm(name), name)
        merged[s] = list(them.values())[:EACH]
    return merged


def around(database, seeds: Sequence[str], until: Optional[float] = None) -> List[Near]:
    """the artists around the seeds, closest first: the seeds take turns, so
    the third one's closest isn't behind forty of the first one's. then the
    artists like those"""
    like = similar(database, seeds, until)
    seen, near = {_norm(s) for s in seeds}, []
    for n in range(EACH):
        for seed, them in like.items():
            if n < len(them) and _norm(them[n]) not in seen:
                seen.add(_norm(them[n]))
                near.append(Near(_norm(them[n]), seed, True))
    first = near[:THROUGH]
    if not first:
        return near
    with database._get_connection() as conn:
        next_out = _edges(conn, [a.name for a in first])
    # only one that several of them are like: one link in the chain is how a
    # lo-fi beatmaker ended up around a metal band
    score: Dict[str, float] = {}
    links: Dict[str, int] = {}
    through: Dict[str, str] = {}
    for at, a in enumerate(first):
        for rank, further in next_out.get(a.name, ())[:EACH]:
            key = _norm(further)
            if key not in seen:
                score[key] = score.get(key, 0.0) + 1.0 / ((at + 5) * (rank + 5))
                links[key] = links.get(key, 0) + 1
                through.setdefault(key, a.seed)
    return near + [Near(n, through[n], False) for n in sorted(
        (n for n in score if links[n] > 1), key=lambda n: -score[n])[:FURTHER]]


def known_for(genres: Sequence[str], until: Optional[float] = None) -> List[str]:
    """who these genres are known for, when hardly anything here is tagged
    with them. the genres take turns"""
    def look_up(genre: str) -> List[str]:
        from core.lastfm_fallback import tag_top_artists
        return [r["name"] for r in tag_top_artists(genre, limit=EACH)[0] if r.get("name")]
    found = ask(look_up, genres, until)
    out: Dict[str, None] = {}
    for n in range(EACH):
        for genre in genres:
            them = found.get(genre) or ()
            if n < len(them):
                out.setdefault(_norm(them[n]))
    return list(out)


def best_known(names: Iterable[str], until: Optional[float] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{artist: their best known songs, in the shape a mix has them}"""
    from core.lastfm_fallback import deezer_top_songs
    return ask(deezer_top_songs, list(names), until)


__all__ = ["Near", "around", "best_known", "known_for", "similar"]
