"""looking somebody up, and who's like them.

everything here goes by name or id through an index: one artist costs a few
milliseconds, whatever the size of the library and the caches.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.graph.genres import genre_of, pick
from core.text.normalize import artist_name_key
from utils.logging_config import get_logger

logger = get_logger("graph.who")

SOURCES = ("spotify", "deezer", "itunes", "musicbrainz", "discogs")
#: a service's list and the taste map's each lose half their say after this many names
HALVES = 12.0
#: this much of the closest one's score is still a neighbour
FAR_OFF = .02

_SIMILAR_IDS = (("spotify", "similar_artist_spotify_id"), ("deezer", "similar_artist_deezer_id"),
                ("itunes", "similar_artist_itunes_id"), ("musicbrainz", "similar_artist_musicbrainz_id"))


@dataclass
class Who:
    name: str
    key: str = ""
    ids: Dict[str, str] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    image: Optional[str] = None
    #: their row in the library, when they have one
    artist: Optional[int] = None
    watched: bool = False
    #: the ids their similar artists are filed under
    filed: Tuple[str, ...] = ()
    #: their row in similar_artists, the quickest way to the rest of it
    row: Optional[int] = None
    #: their place on the taste map, -1 when it doesn't know them
    known: int = -1
    score: float = 0.0

    def __post_init__(self) -> None:
        self.key = self.key or artist_name_key(self.name)

    @property
    def genre(self) -> Optional[str]:
        return pick(self.tags)


def tags_of(raw: Any) -> List[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return [g.strip() for g in raw if isinstance(g, str) and g.strip()] if isinstance(raw, list) else []


def shown(url: Any) -> Optional[str]:
    """a picture's address, or None for the ways 'there is none' was saved"""
    text = str(url or "").strip()
    return text if text.startswith(("http://", "https://", "/")) else None


def _add(who: Who, *, ids: Mapping[str, Any], tags: Sequence[str] = (), image: Any = None) -> None:
    for source, value in ids.items():
        if value and source in SOURCES:
            who.ids.setdefault(source, str(value))
    who.tags = who.tags or list(tags)
    who.image = who.image or shown(image)


# ── one artist ──────────────────────────────────────────────────────────────

def look_up(conn: Any, name: Optional[str] = None, *, artist: Optional[int] = None, profile: int = 1,
            chart: Any = None) -> Optional[Who]:
    """who that is, from everything this server knows about the name: the
    library, the watchlist, what the services said before, the taste map.
    None: nobody here ever heard of them"""
    who = _in_the_library(conn, name, artist)
    if who is None and not (name and name.strip()):
        return None
    found = who is not None
    who = who or Who(str(name).strip())
    columns = ("spotify_artist_id", "deezer_artist_id", "itunes_artist_id", "musicbrainz_artist_id", "discogs_artist_id")
    row = conn.execute(f"SELECT id, artist_name, image_url, {', '.join(columns)} FROM watchlist_artists "
                       "WHERE profile_id = ? AND artist_name = ? COLLATE NOCASE LIMIT 1", (profile, who.name)).fetchone()
    if row is not None:
        _add(who, ids=dict(zip(SOURCES, row[3:], strict=True)), image=row[2])
        who.watched = True
        who.filed += (row[3] or row[5] or str(row[0]),)
        who.name = who.name if found else str(row[1])
        found = True
    cached = _in_the_cache(conn, who)
    if cached:
        who.name = who.name if found else cached
        found = True
    at = chart.find(who.name, who.ids.get("musicbrainz")) if chart is not None else None
    if at is not None:
        who.known = int(at)
        who.name = who.name if found else chart.names[at]
        who.ids.setdefault("musicbrainz", chart.mbid(at))
        found = True
    who.filed = tuple(dict.fromkeys(i for i in (*who.filed, who.ids.get("spotify"), who.ids.get("musicbrainz")) if i))
    return who if found else None


def _in_the_library(conn: Any, name: Optional[str], artist: Optional[int]) -> Optional[Who]:
    from core.graph.neighbours import filed_under
    from core.library2.importer import normalize_name
    from core.library2.provider_ids import parse_external_ids
    columns = "id, name, image_url, genres, spotify_id, musicbrainz_id, external_ids, canonical_artist_id"
    if artist is not None:
        row = conn.execute(f"SELECT {columns} FROM lib2_artists WHERE id = ?", (artist,)).fetchone()
    else:
        key = normalize_name(str(name or ""))
        row = conn.execute(f"SELECT {columns} FROM lib2_artists WHERE name_key = ? "
                           "ORDER BY canonical_artist_id IS NOT NULL, id LIMIT 1", (key,)).fetchone() if key else None
    if row is not None and row[7] is not None:          # another spelling of somebody
        row = conn.execute(f"SELECT {columns} FROM lib2_artists WHERE id = ?", (row[7],)).fetchone()
    if row is None:
        return None
    ids = {**parse_external_ids(row[6]), "spotify": row[4], "musicbrainz": row[5]}
    who = Who(str(row[1]), artist=int(row[0]),
              filed=filed_under({"spotify_id": row[4], "musicbrainz_id": row[5], "external_ids": row[6]}))
    _add(who, ids=ids, tags=tags_of(row[3]), image=row[2])
    return who


def _in_the_cache(conn: Any, who: Who) -> Optional[str]:
    """what a service said about somebody of that name. returns how it spells them"""
    rows = _cached(conn, "SELECT source, entity_id, image_url, genres, name FROM metadata_cache_entities "
                         "WHERE entity_type = 'artist' AND name = ? COLLATE NOCASE LIMIT 8", (who.name,))
    for source, entity, image, genres, _name in rows:
        _add(who, ids={source: entity}, tags=tags_of(genres), image=image if str(image or "").startswith("http") else None)
    return str(rows[0][4]) if rows else None


def _cached(conn: Any, sql: str, args: Sequence[Any]) -> List[Any]:
    try:
        return conn.execute(sql, args).fetchall()
    except Exception as exc:  # noqa: BLE001 - no cache: they stay without a picture
        logger.debug("metadata cache unreadable: %s", exc)
        return []


# ── who's like them ─────────────────────────────────────────────────────────

def similar_to(conn: Any, who: Who, *, profiles: Iterable[int] = (1,), chart: Any = None, limit: int = 30,
               adventurous: float = .4) -> List[Who]:
    """the closest first: whoever the services and the taste map both name,
    then whoever one of them does. only names, ``describe`` fills in the rest"""
    out: Dict[str, Who] = {}
    if who.filed:
        rows: List[Any] = []
        for profile in dict.fromkeys(profiles):
            rows += conn.execute(
                "SELECT similar_artist_name, MIN(id), MIN(similarity_rank) FROM similar_artists WHERE profile_id = ? "
                f"AND source_artist_id IN ({','.join('?' * len(who.filed))}) GROUP BY similar_artist_name",
                (profile, *who.filed)).fetchall()
        rows.sort(key=lambda r: (r[2] or 99, r[1]))
        for turn, (name, row, _rank) in enumerate(rows):
            key = artist_name_key(str(name or ""))
            if key and key != who.key:
                one = out.setdefault(key, Who(str(name), key, row=row))
                one.score = max(one.score, 1 / (1 + turn / HALVES))
    if chart is not None and who.known >= 0:
        picks = chart.around({who.known: 1.0}, limit, adventurous=adventurous)
        for turn, pick_ in enumerate(picks):
            key = artist_name_key(pick_.name)
            if key and key != who.key and pick_.score >= picks[0].score * FAR_OFF:
                one = out.setdefault(key, Who(pick_.name, key))
                one.ids.setdefault("musicbrainz", pick_.mbid)
                one.score += 1 / (1 + turn / HALVES)
    return sorted(out.values(), key=lambda w: (-w.score, w.key))[:limit]


def describe(conn: Any, people: Sequence[Who], chart: Any = None, *, ask_the_cache: bool = True) -> None:
    """picture, genres and ids. their own row in similar_artists has nearly
    all of it; the metadata cache knows most of the others"""
    rows = {who.row: who for who in people if who.row}
    columns = ", ".join(column for _source, column in _SIMILAR_IDS)
    wanted = list(rows)
    for start in range(0, len(wanted), 500):
        some = wanted[start:start + 500]
        for row in conn.execute(f"SELECT id, image_url, genres, {columns} FROM similar_artists "
                                f"WHERE id IN ({','.join('?' * len(some))})", some):
            _add(rows[row[0]], ids={source: value for (source, _c), value in zip(_SIMILAR_IDS, row[3:], strict=True)},
                 tags=tags_of(row[2]), image=row[1])
    for who in people:
        if ask_the_cache and (not who.image or not who.tags or not any(s != "musicbrainz" for s in who.ids)):
            _in_the_cache(conn, who)
        if chart is not None and who.known < 0:
            at = chart.find(who.name, who.ids.get("musicbrainz"))
            who.known = -1 if at is None else int(at)


def mark_owned(conn: Any, people: Sequence[Who]) -> None:
    """which of them the library in scope has music of: sets ``artist``, and
    what the library knows about them where nobody else did"""
    from core.library2.importer import normalize_name
    from core.library2.sql_util import owned_sql
    by_key: Dict[str, List[Who]] = {}
    for who in people:
        if key := normalize_name(who.name):
            by_key.setdefault(key, []).append(who)
    keys = list(by_key)
    for start in range(0, len(keys), 400):
        some = keys[start:start + 400]
        for key, artist, genres, image in conn.execute(
                "SELECT a.name_key, a.id, a.genres, a.image_url FROM lib2_artists a WHERE a.canonical_artist_id IS NULL "
                f"AND a.name_key IN ({','.join('?' * len(some))}) AND {owned_sql('release_artist', 'a')} "
                "ORDER BY a.id DESC", some):
            for who in by_key[key]:
                who.artist = int(artist)
                _add(who, ids={}, tags=tags_of(genres), image=image)


def watched_names(conn: Any, profile: int) -> set[str]:
    """the names on this profile's watchlist, folded"""
    return {artist_name_key(str(name)) for (name,) in conn.execute(
        "SELECT artist_name FROM watchlist_artists WHERE profile_id = ?", (profile,)) if name} - {""}


def watched_as(conn: Any, profile: int, who: Who) -> Optional[Tuple[str, str]]:
    """(source, id) for the watchlist: the one it has them under, or the best
    one to add them with. None when nobody gave them an id"""
    row = conn.execute("SELECT spotify_artist_id, deezer_artist_id, itunes_artist_id, musicbrainz_artist_id, "
                       "discogs_artist_id FROM watchlist_artists WHERE profile_id = ? AND artist_name = ? COLLATE NOCASE "
                       "LIMIT 1", (profile, who.name)).fetchone() if who.watched else None
    for source, value in zip(SOURCES, row if row is not None else [who.ids.get(s) for s in SOURCES], strict=True):
        if value:
            return source, str(value)
    return None


# ── pictures ────────────────────────────────────────────────────────────────

def picture_of(conn: Any, name: str) -> Optional[str]:
    """a picture for a name, from what the services said before: their photo,
    or the cover of one of their albums"""
    who = Who(name)
    _in_the_cache(conn, who)
    if who.image:
        return who.image
    if who.ids.get("deezer"):
        return deezer_picture(who.ids["deezer"])
    rows = _cached(conn, "SELECT image_url FROM metadata_cache_entities WHERE entity_type = 'album' "
                         "AND artist_name = ? COLLATE NOCASE AND image_url LIKE 'http%' LIMIT 1", (name,))
    return rows[0][0] if rows else None


def deezer_picture(artist_id: Any) -> str:
    return f"https://api.deezer.com/artist/{artist_id}/image?size=big"


__all__ = ["FAR_OFF", "Who", "deezer_picture", "describe", "genre_of", "look_up", "mark_owned", "picture_of", "shown",
           "similar_to", "tags_of", "watched_as", "watched_names"]
