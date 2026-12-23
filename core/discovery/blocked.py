"""Blocked artists never show up in discovery.

The blocklist (profile-scoped, core/blocklist) was only enforced where things
get acquired. Discovery surfaces either ignored it or read the legacy global
discovery blacklist unioned with every profile's blocks. This is the one
definition discovery uses: this profile's blocked artists, by name or by the
same-source id. The legacy list was copied into every profile's blocklist
once, and the discover page's blocked artists modal edits the blocklist now,
so the old table is only a rollback copy.

``hide_blocked`` filters a route's JSON by an explicit spec, so each surface
says which lists hold artists, which hold works (tracks/albums, judged by
their artists) and which are plain name lists. A work with any blocked
artist goes, same as the acquisition cascade.
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("discovery.blocked")

# item key -> blocklist source, for artist ids that name their source
_ARTIST_ID_KEYS = {
    'spotify_artist_id': 'spotify', 'spotify_id': 'spotify',
    'similar_artist_spotify_id': 'spotify',
    'itunes_artist_id': 'itunes', 'itunes_id': 'itunes',
    'similar_artist_itunes_id': 'itunes',
    'deezer_artist_id': 'deezer', 'deezer_id': 'deezer',
    'similar_artist_deezer_id': 'deezer',
    'musicbrainz_id': 'musicbrainz', 'mbid': 'musicbrainz',
}
_ARTIST_NAME_KEYS = ('artist_name', 'similar_artist_name', 'name')
_WORK_ARTIST_KEYS = ('artist_name', 'artist', 'album_artist', 'primary_artist')
_WORK_TITLE_KEYS = ('name', 'title', 'track_name', 'album_name', 'album')


def _norm(text: Any) -> str:
    return str(text or '').strip().casefold()


@dataclass
class BlockedArtists:
    """What discovery must not show this profile: blocked artists, and what
    it said "not now" to (core/discovery/feedback.py) until that expires.
    ``works`` holds not-now tracks and albums as (artist, title)."""
    names: frozenset = frozenset()
    ids: Dict[str, frozenset] = field(default_factory=dict)
    works: frozenset = frozenset()
    # blocked genres (normalized, core/discovery/genre_blocks), and the genres
    # of the artists in the payload being filtered (filled per response)
    genres: frozenset = frozenset()
    artist_genres: Dict[str, set] = field(default_factory=dict)
    # where an artist not primed is looked up (one indexed query, cached)
    database: Any = field(default=None, repr=False, compare=False)

    @property
    def is_empty(self) -> bool:
        return (not self.names and not any(self.ids.values()) and not self.works
                and not self.genres)

    @classmethod
    def load(cls, database, profile_id) -> 'BlockedArtists':
        names, ids = set(), {s: set() for s in ('spotify', 'itunes', 'deezer', 'musicbrainz')}
        try:
            for row in database.get_blocklist(profile_id or 1, entity_type='artist') or []:
                if row.get('name'):
                    names.add(_norm(row['name']))
                for source, col in (('spotify', 'spotify_id'), ('itunes', 'itunes_id'),
                                    ('deezer', 'deezer_id'), ('musicbrainz', 'musicbrainz_id')):
                    if row.get(col):
                        ids[source].add(str(row[col]))
        except Exception as exc:  # noqa: BLE001 - never take a page down
            logger.warning("blocklist read failed, serving unfiltered: %s", exc)
        from core.discovery.feedback import Taste
        from core.discovery.genre_blocks import blocked_terms
        taste = Taste.load(database, profile_id)
        names |= taste.snoozed_artists
        for source, snoozed in taste.snoozed_artist_ids.items():
            ids.setdefault(source, set()).update(snoozed)
        return cls(frozenset(names), {k: frozenset(v) for k, v in ids.items()},
                   taste.snoozed_works, blocked_terms(database, profile_id), {}, database)

    def fingerprint(self) -> str:
        """Changes whenever the blocks do: a stored generation keyed on it
        rebuilds after a block instead of showing the artist until its TTL."""
        import hashlib
        parts = sorted(self.names) + sorted(
            f"{source}:{i}" for source, ids in self.ids.items() for i in ids) + sorted(
            f"w:{a}>{t}" for a, t in self.works) + sorted(f"g:{g}" for g in self.genres)
        return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]

    def library_artist_ids(self) -> frozenset:
        """the library artists this covers, by id: what a surface that works
        in ids (the sonic index, a radio) leaves out"""
        if self.database is None or not (self.names or any(self.ids.values())):
            return frozenset()
        from core.text.normalize import artist_name_key
        wants = [("name_key", sorted({artist_name_key(n) for n in self.names} - {''})),
                 ("spotify_id", sorted(self.ids.get('spotify', ()))),
                 ("musicbrainz_id", sorted(self.ids.get('musicbrainz', ())))]
        found = set()
        try:
            with self.database._get_connection() as conn:
                for col, values in wants:
                    for i in range(0, len(values), 500):
                        chunk = values[i:i + 500]
                        found.update(r[0] for r in conn.execute(
                            f"SELECT id FROM lib2_artists WHERE {col} IN ({','.join('?' * len(chunk))})", chunk))
        except Exception as exc:  # noqa: BLE001 - never take a page down
            logger.warning("blocked artists' library ids unreadable: %s", exc)
        return frozenset(found)

    def blocks_name(self, name: Any) -> bool:
        return bool(name) and _norm(name) in self.names

    def blocks_id(self, source: Optional[str], artist_id: Any) -> bool:
        return bool(artist_id) and str(artist_id) in self.ids.get(source or '', ())

    def blocks_artist(self, item: Any) -> bool:
        """An item that IS an artist (a card, a station, a recommendation)."""
        if isinstance(item, str):
            return self.blocks_name(item)
        if not isinstance(item, dict):
            return False
        for key, source in _ARTIST_ID_KEYS.items():
            if self.blocks_id(source, item.get(key)):
                return True
        if item.get('source') in self.ids and self.blocks_id(item['source'], item.get('id')):
            return True
        return any(self.blocks_name(item.get(k)) for k in _ARTIST_NAME_KEYS)

    def blocks_work(self, item: Any) -> bool:
        """A track or album, judged by every artist it carries, or itself
        when it was set aside (a not-now album also hides its tracks)."""
        if not isinstance(item, dict):
            return False
        artists = list(_work_artists(item))
        for artist in artists:
            if self.blocks_artist(artist):
                return True
        if self.works:
            titles = {_norm(item.get(k)) for k in _WORK_TITLE_KEYS if isinstance(item.get(k), str)}
            album = item.get('album')
            if isinstance(album, dict) and isinstance(album.get('name'), str):
                titles.add(_norm(album['name']))
            titles.discard('')
            for artist in artists:
                if isinstance(artist, dict):
                    name = artist.get('artist_name') or artist.get('name')
                else:
                    name = artist
                if isinstance(name, str) and any((_norm(name), t) in self.works for t in titles):
                    return True
        return False


    def blocks_genre(self, item: Any, work: bool = False) -> bool:
        """An artist or a work of a blocked genre: its own genres, or its
        artists'. Music you own never goes (a genre block shapes what's
        suggested, not your library)."""
        if not self.genres or not isinstance(item, dict):
            return False
        from core.discovery.genre_blocks import is_owned, item_genres, matches
        if is_owned(item):
            return False
        genres = set(item_genres(item))
        for name in _item_artist_names(item, work):
            genres |= self.genres_of(name)
        return any(matches(term, g) for term in self.genres for g in genres)

    def genres_of(self, name: str) -> set:
        """An artist's genres: primed for the page, else looked up once."""
        key = name.casefold()
        if key not in self.artist_genres and self.database is not None:
            from core.discovery.genre_blocks import artist_genres
            try:
                self.artist_genres.update(artist_genres(self.database, [name]))
            except Exception as exc:  # noqa: BLE001 - unknown genres: not blocked
                logger.debug("artist genre lookup failed for %r: %s", name, exc)
            self.artist_genres.setdefault(key, set())
        return self.artist_genres.get(key, set())

    def prime(self, names: Iterable[str]) -> None:
        """Look up many artists' genres in one go (a page, a mix's pool)."""
        if not self.genres or self.database is None:
            return
        todo = [n for n in names if isinstance(n, str) and n.strip()
                and n.casefold() not in self.artist_genres]
        if not todo:
            return
        from core.discovery.genre_blocks import artist_genres
        try:
            self.artist_genres.update(artist_genres(self.database, todo))
        except Exception as exc:  # noqa: BLE001
            logger.debug("artist genre lookup failed: %s", exc)

    def hides(self, item: Any) -> bool:
        """A suggested track or album that must not be shown: a blocked or
        snoozed artist or work, or a blocked genre."""
        return self.blocks_work(item) or self.blocks_genre(item, work=True)


def _item_artist_names(item: dict, work: bool = False) -> Iterable[str]:
    """Every artist name an item names: itself (an artist card) or its
    artists (a track or album, whose own name is its title)."""
    if not work:
        for key in _ARTIST_NAME_KEYS:
            if isinstance(item.get(key), str) and item.get(key).strip():
                yield item[key]
        return
    for artist in _work_artists(item):
        if isinstance(artist, str):
            yield artist
        elif isinstance(artist, dict):
            name = artist.get('artist_name') or artist.get('name')
            if isinstance(name, str) and name.strip():
                yield name


def payload_artist_names(payload: Any, spec: Dict[str, str]) -> List[str]:
    """The artist names in the lists ``spec`` filters: the ones whose genres
    a genre block needs."""
    names: List[str] = []
    if not isinstance(payload, dict):
        return names
    for path, kind in spec.items():
        if kind == NAMES:
            continue
        for container, key, _owner in _walk(payload, path.split('.')):
            for item in container.get(key) or []:
                if isinstance(item, dict):
                    names.extend(_item_artist_names(item, kind == WORKS))
    return names


def prime_genres(blocked: 'BlockedArtists', payload: Any, spec: Dict[str, str]) -> None:
    """Look up the genres of the payload's artists, for a profile with
    blocked genres (indexed queries for the names on the page)."""
    if blocked.genres:
        blocked.prime(payload_artist_names(payload, spec))


def _work_artists(item: dict) -> Iterable[Any]:
    for key in _WORK_ARTIST_KEYS:
        value = item.get(key)
        if isinstance(value, (str, dict)) and value:
            yield value
    for key in ('artists', 'album_artists'):
        value = item.get(key)
        if isinstance(value, list):
            yield from (v for v in value if v)
    album = item.get('album')
    if isinstance(album, dict):
        for artist in album.get('artists') or []:
            if artist:
                yield artist
    for key in ('spotify_artist_id', 'itunes_artist_id', 'deezer_artist_id'):
        if item.get(key):
            yield {key: item[key]}


# ---- payload filtering -----------------------------------------------------

ARTISTS, WORKS, NAMES, GRAPH = 'artists', 'works', 'names', 'graph'


def _hide_graph(payload: dict, key: str, blocked: BlockedArtists) -> int:
    """An artist map: drop blocked nodes and every edge touching them. The
    center is whoever the person asked to explore, so it stays."""
    nodes = payload.get(key)
    if not isinstance(nodes, list):
        return 0
    gone = {n.get('id') for n in nodes
            if isinstance(n, dict) and n.get('type') != 'center'
            and (blocked.blocks_artist(n) or blocked.blocks_genre(n))}
    if not gone:
        return 0
    payload[key] = [n for n in nodes if not (isinstance(n, dict) and n.get('id') in gone)]
    edges = payload.get('edges')
    if isinstance(edges, list):
        payload['edges'] = [e for e in edges if not (
            isinstance(e, dict) and (e.get('source') in gone or e.get('target') in gone))]
    return len(gone)


def _walk(node: Any, path: List[str], owner=None) -> List[Tuple[Any, Any, Any]]:
    """(container, key, owner) for every list the path reaches. ``owner`` is
    the (dict, key) of the list the container sits in, when it sits in one."""
    if not path:
        return []
    head, rest = path[0], path[1:]
    many = head.endswith('[]')
    key = head[:-2] if many else head
    if not isinstance(node, dict) or key not in node:
        return []
    if not rest:
        return [(node, key, owner)]
    child = node[key]
    if many and isinstance(child, list):
        out = []
        for t in child:
            out.extend(_walk(t, rest, (node, key)))
        return out
    return _walk(child, rest, owner)


def _holiday_path(path: str, kind: str) -> bool:
    """#2332: a generated track list (a path ending in tracks) also loses
    holiday songs out of season. album lists and saved items are what you
    own or asked for, so they stay"""
    return kind == WORKS and path.split('.')[-1].rstrip('[]') == 'tracks'


def hide_blocked(payload: Any, spec: Dict[str, str], blocked: BlockedArtists,
                 holiday: Any = None) -> int:
    """Filter ``payload`` in place. ``spec`` maps dotted paths (``[]`` marks
    a list to descend into) to ARTISTS / WORKS / NAMES. Returns how many
    entries were removed. Deeper paths run first, so a section's tracks are
    filtered before the section itself is judged.

    A section or mix whose tracks (a WORKS list) were ALL blocked goes too,
    rather than rendering as a heading over nothing. An emptied name list
    (a station's "with") is not the station's content, so the station stays,
    and a list that was already empty stays: that isn't the block's doing."""
    # holiday: a core.holiday_music.Policy, or None for no holiday check
    holiday_off = holiday is None or holiday.allows_holiday
    if not isinstance(payload, dict) or (blocked.is_empty and holiday_off):
        return 0
    removed = 0
    top_level_removed = 0
    for path, kind in sorted(spec.items(), key=lambda kv: -kv[0].count('.')):
        if kind == GRAPH:
            gone = _hide_graph(payload, path, blocked)
            removed += gone
            top_level_removed += gone
            continue
        test: Callable[[Any], bool] = {
            ARTISTS: lambda i: blocked.blocks_artist(i) or blocked.blocks_genre(i),
            WORKS: blocked.hides,
            NAMES: blocked.blocks_artist,  # plain names, or {name, id} dicts
        }[kind]
        if not holiday_off and _holiday_path(path, kind):
            work_test = test

            def test(item: Any, _blocks=work_test) -> bool:
                return _blocks(item) or holiday.is_holiday(item)
        emptied = []
        for container, key, owner in _walk(payload, path.split('.')):
            items = container.get(key)
            if not isinstance(items, list):
                continue
            kept = [i for i in items if not test(i)]
            removed += len(items) - len(kept)
            if container is payload:
                top_level_removed += len(items) - len(kept)
            container[key] = kept
            if kind == WORKS and items and not kept and owner is not None:
                emptied.append((owner, container))
        for (owner_dict, owner_key), dead in emptied:
            siblings = owner_dict.get(owner_key)
            if isinstance(siblings, list) and any(x is dead for x in siblings):
                owner_dict[owner_key] = [x for x in siblings if x is not dead]
                removed += 1
                if owner_dict is payload:
                    top_level_removed += 1
    # a payload's count is of its top-level list, not of names inside items
    if top_level_removed and isinstance(payload.get('count'), int):
        payload['count'] = max(0, payload['count'] - top_level_removed)
    return removed


def hide_blocked_in_response(spec: Dict[str, str], holiday: bool = True):
    """Decorator for a Flask view that returns jsonify(...): drop blocked
    artists from the listed paths for the current profile, and holiday songs
    out of season from its track lists (#2332). holiday=False is for a view
    that serves holiday music on purpose (the Christmas playlist)."""
    def decorate(view):
        @functools.wraps(view)
        def wrapper(*args, **kwargs):
            response = view(*args, **kwargs)
            try:
                return _filter_response(response, spec, holiday)
            except Exception as exc:  # noqa: BLE001 - the page matters more
                logger.warning("blocked-artist filter skipped for %s, serving unfiltered: %s",
                               view.__name__, exc)
                return response
        # the marker alone can't prove the filter is the OUTERMOST wrapper
        # (functools.wraps copies __dict__ outward), so the guard test
        # identifies the filter by its code object instead
        wrapper.hides_blocked_artists = True
        return wrapper
    return decorate


def _holiday_policy(spec):
    if not any(_holiday_path(path, kind) for path, kind in spec.items()):
        return None
    try:
        from core.holiday_music import policy
        found = policy()
    except Exception as exc:  # noqa: BLE001 - no policy, no holiday check
        logger.debug("holiday policy unreadable: %s", exc)
        return None
    return None if found.allows_holiday else found


def _filter_response(response, spec, holiday=True):
    status = 200
    body = response
    if isinstance(response, tuple):
        body = response[0]
        status = response[1] if len(response) > 1 and isinstance(response[1], int) else 200
    if status != 200 or not getattr(body, 'is_json', False):
        return response
    from core.profile_context import get_current_profile_id
    from database.music_database import get_database

    blocked = BlockedArtists.load(get_database(), get_current_profile_id())
    season = _holiday_policy(spec) if holiday else None
    if blocked.is_empty and season is None:
        return response
    payload = body.get_json(silent=True)
    prime_genres(blocked, payload, spec)
    if hide_blocked(payload, spec, blocked, season):
        body.set_data(json.dumps(payload))
    return response
