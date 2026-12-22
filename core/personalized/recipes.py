"""Renewable mixes (plan phase 7): daily mixes as recipes you keep.

A recipe says what a mix is made of: seed artists and/or genres, tags and
related artists as extra filters and sources, a year
range, how much comes from the library, the discovery pool and what's
trending, how long it is, and how often it renews. Each generation follows
the same rules:

- one song per artist.
- a source that comes up short hands its share to the others, so the mix
  reaches its length whenever the pools can fill it.
- when the filters leave the mix empty, they broaden in order — the year
  range widens, then the tag filter drops, then the genre filter drops —
  and the generation serves the fullest mix found and records which
  broadenings produced it.
- a reserve is kept: the next best tracks, still one per artist and none by
  an artist already in the mix.
- a track that keeps failing to download (the wishlist retried it and gave
  up for now) is swapped for the first reserve track.

"Keep this one" freezes the current generation into a normal (mirrored)
playlist, which then syncs and downloads like any other.

Storage follows the discover daily mixes: the recipe lives in
``mix_recipes``, each generation's full track dicts in
discovery_curated_playlists under ``mix_recipe_<id>`` (render-ready, so the
Discover mix card and modal show it as they show a daily mix).

"Trending" means the discovery pool's most popular tracks matching the
recipe's genres and years, whoever brought them in (with no genres, the
most popular of the seeds' circle): there is no per-genre chart source to
ask.
"""

from __future__ import annotations

import json
import random
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("personalized.recipes")

SOURCES = ('library', 'discovery', 'trending', 'new_releases', 'recent', 'charts')
# the newer sources (new releases, recent listening, your country's chart)
# start at nothing: a recipe saved before them builds exactly as it did
DEFAULT_MIX = {'library': 0.6, 'discovery': 0.3, 'trending': 0.1}
NEW_RELEASE_DAYS = 60
RECENT_DAYS = 30
MAX_EXCLUDE = 10
# daily renews when the local day turns over, not on age: built at 11pm it was
# still yesterday's mix at 6pm the next day
EMPTY_RETRY = timedelta(hours=3)
SCHEDULES = {'daily': timedelta(hours=20), 'weekly': timedelta(days=6, hours=20), 'manual': None}
MIN_LENGTH, MAX_LENGTH = 10, 100
RESERVE_SHARE = 0.25          # reserve size, as a share of the length
FAILING_RETRIES = 2           # the wishlist gave up on it this many times
PAYLOAD_VERSION = 1
MAX_SEEDS = 10
MAX_GENRES = 10
MAX_TAGS = 10               # tag filters, same style as genres
MAX_RELATED = 10            # related-artist names folded into the circle


def _norm(text: Any) -> str:
    return str(text or '').strip().casefold()


def _clean_names(values: Any, cap: int) -> List[str]:
    out, seen = [], set()
    for v in values or []:
        name = str(v or '').strip()
        if name and _norm(name) not in seen:
            seen.add(_norm(name))
            out.append(name)
    return out[:cap]


def _year(value: Any) -> Optional[int]:
    try:
        y = int(value)
    except (TypeError, ValueError):
        return None
    return y if 1900 <= y <= 2100 else None


@dataclass
class Recipe:
    name: str
    seeds: List[str] = field(default_factory=list)
    genres: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    related_artists: List[str] = field(default_factory=list)
    year_from: Optional[int] = None
    year_to: Optional[int] = None
    mix: Dict[str, float] = field(default_factory=lambda: dict(DEFAULT_MIX))
    length: int = 40
    schedule: str = 'weekly'
    # never these (whole words: "metal" takes "black metal"); never relaxed
    exclude_tags: List[str] = field(default_factory=list)
    # the songs an artist isn't known for: least played from the library,
    # least popular from discovery
    deep_cuts: bool = False
    # when it renews: a weekday (0 monday .. 6 sunday) for weekly, an hour
    # (0..23, the server's clock) for daily or weekly. None: as before
    weekday: Optional[int] = None
    hour: Optional[int] = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> 'Recipe':
        """Clamp and clean whatever a form sent. Raises ValueError when it
        can't be a recipe: no name, or nothing to build from."""
        name = str((d or {}).get('name') or '').strip()[:80]
        if not name:
            raise ValueError('a recipe needs a name')
        seeds = _clean_names(d.get('seeds'), MAX_SEEDS)
        genres = _clean_names(d.get('genres'), MAX_GENRES)
        tags = _clean_names(d.get('tags'), MAX_TAGS)
        related = _clean_names(d.get('related_artists'), MAX_RELATED)
        raw_mix = d.get('mix') if isinstance(d.get('mix'), dict) else {}
        # recent listening and the charts are a whole recipe on their own
        self_contained = any(float(raw_mix.get(k) or 0) > 0 for k in ('recent', 'charts'))
        if not seeds and not genres and not tags and not related and not self_contained:
            raise ValueError('a recipe needs seed artists, genres, tags, related artists, '
                             'recent listening or the charts')
        year_from, year_to = _year(d.get('year_from')), _year(d.get('year_to'))
        if year_from and year_to and year_from > year_to:
            year_from, year_to = year_to, year_from
        mix = {}
        for src in SOURCES:
            try:
                mix[src] = max(0.0, float(raw_mix.get(src, DEFAULT_MIX.get(src, 0) if not raw_mix else 0)))
            except (TypeError, ValueError):
                mix[src] = 0.0
        total = sum(mix.values())
        mix = {k: round(v / total, 4) for k, v in mix.items()} if total else dict(DEFAULT_MIX)
        # the first three always, a newer source only when it has a share:
        # a recipe that doesn't use them keeps its shape exactly
        mix = {k: v for k, v in mix.items() if k in DEFAULT_MIX or v > 0}
        try:
            length = int(d.get('length') or 40)
        except (TypeError, ValueError):
            length = 40
        schedule = d.get('schedule') if d.get('schedule') in SCHEDULES else 'weekly'

        def bounded(v, lo, hi):
            try:
                n = int(v)
            except (TypeError, ValueError):
                return None
            return n if lo <= n <= hi else None
        weekday = bounded(d.get('weekday'), 0, 6) if schedule == 'weekly' else None
        hour = bounded(d.get('hour'), 0, 23) if schedule in ('daily', 'weekly') else None
        return cls(name, seeds, genres, tags, related, year_from, year_to, mix,
                   max(MIN_LENGTH, min(MAX_LENGTH, length)), schedule,
                   _clean_names(d.get('exclude_tags'), MAX_EXCLUDE), bool(d.get('deep_cuts')),
                   weekday, hour)

    def to_dict(self) -> Dict[str, Any]:
        return {'name': self.name, 'seeds': list(self.seeds), 'genres': list(self.genres),
                'tags': list(self.tags), 'related_artists': list(self.related_artists),
                'year_from': self.year_from, 'year_to': self.year_to, 'mix': dict(self.mix),
                'length': self.length, 'schedule': self.schedule,
                'exclude_tags': list(self.exclude_tags), 'deep_cuts': self.deep_cuts,
                'weekday': self.weekday, 'hour': self.hour}

    @property
    def reserve_size(self) -> int:
        return max(3, round(self.length * RESERVE_SHARE))


# ---- the pure part: pools in, a mix out --------------------------------------------

def _artist_of(track: Dict[str, Any]) -> str:
    artists = track.get('artists')
    if isinstance(artists, list) and artists:
        first = artists[0]
        return first.get('name', '') if isinstance(first, dict) else str(first)
    return str(track.get('artist_name') or '')


def quotas(recipe: Recipe) -> Dict[str, int]:
    """Each source's share of the length, summing exactly to it."""
    sources = [s for s in SOURCES if s in recipe.mix]
    raw = {s: recipe.mix.get(s, 0.0) * recipe.length for s in sources}
    out = {s: int(v) for s, v in raw.items()}
    # largest remainders get the leftover slots
    for s in sorted(sources, key=lambda s: raw[s] - out[s], reverse=True):
        if sum(out.values()) >= recipe.length:
            break
        if recipe.mix.get(s, 0) > 0:
            out[s] += 1
    return out


def build_mix(pools: Dict[str, Sequence[Dict[str, Any]]], recipe: Recipe,
              skip_artist=lambda name: False) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(mix, reserve) from ranked pools. One song per artist across the whole
    mix; a short source hands its share to the others, biggest share first;
    the reserve is what's left, still one per artist. ``skip_artist`` drops
    artists that must not appear (blocked, not now, less like this)."""
    used: set = set()
    cursor = {s: 0 for s in SOURCES}
    picked: Dict[str, List[Dict[str, Any]]] = {s: [] for s in SOURCES}

    def take(source: str) -> Optional[Dict[str, Any]]:
        pool = pools.get(source) or []
        while cursor[source] < len(pool):
            track = pool[cursor[source]]
            cursor[source] += 1
            artist = _norm(_artist_of(track))
            if not artist or artist in used or skip_artist(artist):
                continue
            used.add(artist)
            return dict(track, mix_source=source)
        return None

    want = quotas(recipe)
    for source in SOURCES:
        while len(picked[source]) < want.get(source, 0):
            t = take(source)
            if t is None:
                break
            picked[source].append(t)
    # shortfall: the others fill it, the biggest share first. a source set to
    # nothing gives nothing: "no trending" means none, not "none unless short"
    order = [s for s in sorted(SOURCES, key=lambda s: recipe.mix.get(s, 0), reverse=True)
             if recipe.mix.get(s, 0) > 0]
    missing = recipe.length - sum(len(v) for v in picked.values())
    for source in order:
        while missing > 0:
            t = take(source)
            if t is None:
                break
            picked[source].append(t)
            missing -= 1

    mix = _weave(picked, order)
    reserve: List[Dict[str, Any]] = []
    for source in order:
        while len(reserve) < recipe.reserve_size:
            t = take(source)
            if t is None:
                break
            reserve.append(t)
    return mix, reserve


def _weave(picked: Dict[str, List[Dict[str, Any]]], order: Sequence[str]) -> List[Dict[str, Any]]:
    """Spread the sources through the mix instead of playing them in blocks:
    each next slot goes to the source furthest behind its share."""
    total = sum(len(v) for v in picked.values())
    if not total:
        return []
    idx = {s: 0 for s in order}
    out = []
    for n in range(1, total + 1):
        best = None
        for s in order:
            if idx[s] >= len(picked[s]):
                continue
            behind = len(picked[s]) * n / total - idx[s]
            if best is None or behind > best[0]:
                best = (behind, s)
        s = best[1]
        out.append(picked[s][idx[s]])
        idx[s] += 1
    return out


def replace_failing(tracks: List[Dict[str, Any]], reserve: List[Dict[str, Any]],
                    failing) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """Swap every track ``failing(track)`` says won't download for the first
    reserve track by an artist not already in the mix. Same slot, so the
    order holds. Returns (tracks, reserve, replaced)."""
    tracks, reserve = list(tracks), list(reserve)
    replaced = 0
    for i, track in enumerate(tracks):
        if not failing(track):
            continue
        present = {_norm(_artist_of(t)) for j, t in enumerate(tracks) if j != i}
        for k, cand in enumerate(reserve):
            if _norm(_artist_of(cand)) not in present:
                tracks[i] = reserve.pop(k)
                replaced += 1
                break
    return tracks, reserve, replaced


# ---- storage -------------------------------------------------------------------

def _row(r) -> Dict[str, Any]:
    row = dict(r)
    try:
        row['recipe'] = json.loads(row.pop('recipe_json') or '{}')
    except (TypeError, ValueError):
        row['recipe'] = {}
    return row


def list_recipes(database, profile_id: int) -> List[Dict[str, Any]]:
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, recipe_json, created_at, updated_at FROM mix_recipes "
                    "WHERE profile_id = ? ORDER BY id", (profile_id,))
        return [_row(r) for r in cur.fetchall()]


def get_recipe(database, profile_id: int, recipe_id: int) -> Optional[Dict[str, Any]]:
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, recipe_json, created_at, updated_at FROM mix_recipes "
                    "WHERE id = ? AND profile_id = ?", (int(recipe_id), profile_id))
        r = cur.fetchone()
        return _row(r) if r else None


def save_recipe(database, profile_id: int, recipe: Recipe,
                recipe_id: Optional[int] = None) -> Optional[int]:
    body = json.dumps(recipe.to_dict())
    with database._get_connection() as conn:
        cur = conn.cursor()
        if recipe_id is None:
            cur.execute("INSERT INTO mix_recipes (profile_id, recipe_json) VALUES (?, ?)",
                        (profile_id, body))
            new_id = cur.lastrowid
        else:
            cur.execute("UPDATE mix_recipes SET recipe_json = ?, updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ? AND profile_id = ?", (body, int(recipe_id), profile_id))
            new_id = int(recipe_id) if cur.rowcount else None
        conn.commit()
    return new_id


def delete_recipe(database, profile_id: int, recipe_id: int) -> bool:
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM mix_recipes WHERE id = ? AND profile_id = ?",
                    (int(recipe_id), profile_id))
        conn.commit()
        gone = cur.rowcount > 0
    if gone:
        try:
            database.save_curated_playlist(_key(recipe_id), None, profile_id)
        except Exception as exc:  # noqa: BLE001 - a stale payload is harmless
            logger.debug("recipe payload clear failed: %s", exc)
    return gone


def _key(recipe_id: int) -> str:
    return f'mix_recipe_{int(recipe_id)}'


# ---- the pools -----------------------------------------------------------------

def _genre_match(raw: Any, wanted: Sequence[str]) -> bool:
    if not wanted:
        return True
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        parsed = str(raw or '').split(',')
    names = {_norm(g) for g in (parsed or []) if g} if isinstance(parsed, list) else {_norm(parsed)}
    return any(_norm(w) in names or any(_norm(w) in n for n in names) for w in wanted)


def _tag_match(tags: Sequence[str], raw: Any) -> bool:
    """a track's tags are its genres: the tag filter matches the track or
    artist genre metadata, the same field the genre filter reads"""
    if not tags:
        return True
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        parsed = str(raw or '').split(',')
    names = {_norm(g) for g in (parsed or []) if g} if isinstance(parsed, list) else {_norm(parsed)}
    return any(_norm(t) in names for t in tags)


def _excluded(recipe: Recipe, raw: Any) -> bool:
    """genres the recipe never wants, whole words (core/discovery/genre_blocks):
    excluding "metal" takes "black metal" too, never "metalcore"
    """
    if not recipe.exclude_tags:
        return False
    from core.discovery.genre_blocks import genre_list, matches, normalize
    have = {normalize(g) for g in genre_list(raw)} - {''}
    return any(matches(normalize(x), g) for x in recipe.exclude_tags for g in have)


def _in_years(year: Any, recipe: Recipe) -> bool:
    y = _year(str(year or '')[:4])
    if recipe.year_from is None and recipe.year_to is None:
        return True
    if y is None:
        return False
    return (recipe.year_from is None or y >= recipe.year_from) and (
        recipe.year_to is None or y <= recipe.year_to)


def _related_names(database, related: Sequence[str]) -> List[str]:
    """Related artists are names, but a value matching a local artist ID
    (spotify/itunes/deezer/musicbrainz) resolves to that artist's name so it
    feeds the seed circle. Unknown values stay names; there is no remote
    lookup — an ID nobody here knows is just a name that matches nothing."""
    names = [str(r or '').strip() for r in related or []]
    names = [n for n in names if n]
    if not names:
        return []
    found: Dict[str, str] = {}
    try:
        with database._get_connection() as conn:
            cur = conn.cursor()
            # Library v2: spotify and musicbrainz have columns, the rest live
            # in external_ids
            id_cols = ('spotify_id', "json_extract(external_ids, '$.itunes')",
                       "json_extract(external_ids, '$.deezer')", 'musicbrainz_id')
            for col in id_cols:
                cur.execute(f"SELECT {col}, name FROM lib2_artists WHERE {col} IN "
                            f"({','.join('?' * len(names))})", names)
                for id_val, name in cur.fetchall():
                    if id_val and name:
                        found.setdefault(str(id_val), name)
    except Exception as exc:  # noqa: BLE001 - unresolvable means names
        logger.debug("related-artist id resolution failed: %s", exc)
    return [found.get(n, n) for n in names]


def _circle(database, recipe: Recipe, profile_id: int) -> Tuple[List[str], set]:
    """The seeds and the artists similar to them, and the library's names.
    Related artists feed the same circle as seeds: seeds in every respect
    but the label."""
    from core.personalized.daily_mixes import _seed_edges
    seeds = [_norm(s) for s in list(recipe.seeds) + _related_names(database, recipe.related_artists)]
    if not seeds:
        similars, owned = _seed_edges(database, [], profile_id)
        return [], owned
    similars, owned = _seed_edges(database, seeds, profile_id)
    circle = list(seeds)
    for s in seeds:
        for sim in similars.get(s) or []:
            nm = _norm(sim.get('name'))
            if nm and nm not in circle:
                circle.append(nm)
    return circle, owned


_LIBRARY_ROWS: Dict[Tuple[int, str, int], Tuple[float, List[Dict[str, Any]]]] = {}
_LIBRARY_ROWS_FOR_S = 120


def _library_rows(database, profile_id: int) -> List[Dict[str, Any]]:
    """every owned track with its artist, album and this profile's plays.
    a big library takes seconds to read, so one read serves every pool and
    every recipe built in the next two minutes"""
    import time as _time
    key = (id(database), str(getattr(database, 'database_path', '')), int(profile_id))
    hit = _LIBRARY_ROWS.get(key)
    if hit and _time.monotonic() - hit[0] < _LIBRARY_ROWS_FOR_S:
        return hit[1]
    from core.library2.sql_util import owned_sql
    from core.listening_scope import listening_owner, owner_clause
    # your own plays only: another person's listening never orders your mix
    scope = owner_clause(listening_owner(database, profile_id), 'lh')
    with database._get_connection() as conn:
        cur = conn.cursor()
        # Library v2: the track's first credit, else the album's artist. Plays
        # are the history rows linked to the catalogue track (indexed), not a
        # name match against every play.
        cur.execute(
            "SELECT t.title, t.duration, COALESCE(credited.name, ar.name) AS artist, "
            "COALESCE(credited.genres, ar.genres) AS artist_genres, "
            "al.title AS album, al.year, al.release_date, al.genres AS album_genres, "
            "COALESCE(al.image_url, ar.image_url) AS cover, "
            f"(SELECT COUNT(*) FROM listening_history lh WHERE lh.lib2_track_id = t.id AND {scope}) AS plays "
            "FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
            "JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            "LEFT JOIN lib2_artists credited ON credited.id = ("
            " SELECT ta.artist_id FROM lib2_track_artists ta WHERE ta.track_id = t.id"
            " ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END, ta.position, ta.artist_id"
            " LIMIT 1) "
            f"WHERE {owned_sql('track', 't')}")
        rows = [dict(r) for r in cur.fetchall()]
    if len(_LIBRARY_ROWS) > 16:
        _LIBRARY_ROWS.clear()
    _LIBRARY_ROWS[key] = (_time.monotonic(), rows)
    return rows


def library_pool(database, recipe: Recipe, profile_id: int, circle: Sequence[str],
                 rng: random.Random, avoid_titles: Optional[set] = None,
                 only_artists: Optional[set] = None) -> List[Dict[str, Any]]:
    """Owned tracks by the seeds' circle and/or in the genres, in the years;
    most-played first per artist, artists shuffled for the day."""
    from core.metadata import normalize_image_url
    rows = _library_rows(database, profile_id)
    in_circle = set(circle)
    has_seeds = bool(recipe.seeds or recipe.related_artists)
    by_artist: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        artist = _norm(r['artist'])
        if has_seeds and artist not in in_circle and not (
                recipe.genres and _genre_match(r['artist_genres'] or r['album_genres'], recipe.genres)):
            continue
        if not has_seeds and not _genre_match(r['artist_genres'] or r['album_genres'], recipe.genres):
            continue
        if not _tag_match(recipe.tags, r['artist_genres'] or r['album_genres']):
            continue
        if _excluded(recipe, r['artist_genres']) or _excluded(recipe, r['album_genres']):
            continue
        if not _in_years(r['year'], recipe):
            continue
        cover = normalize_image_url(r['cover']) if r['cover'] else None
        by_artist.setdefault(artist, []).append({
            'name': r['title'], 'artists': [{'name': r['artist']}],
            'album': {'name': r['album'] or '', 'images': [{'url': cover}] if cover else []},
            'duration_ms': int(r['duration'] or 0), 'owned': True, '_plays': r['plays'] or 0})
    artists = list(by_artist)
    rng.shuffle(artists)
    # seeds first, then their circle, then genre matches
    rank = {a: i for i, a in enumerate(circle)}
    artists.sort(key=lambda a: rank.get(a, len(rank)))
    out = []
    for a in artists:
        if only_artists is not None and a not in only_artists:
            continue
        mine = [t for t in by_artist[a] if not avoid_titles or _norm(t['name']) not in avoid_titles]
        if not mine:
            continue
        if recipe.deep_cuts and len(mine) > 1:
            # not the one you always play: the least played, past the top
            ordered = sorted(mine, key=lambda t: -t['_plays'])[1:]
            best = min(ordered, key=lambda t: (t['_plays'], rng.random()))
        else:
            best = sorted(mine, key=lambda t: -t['_plays'])[0]
        best.pop('_plays', None)
        out.append(best)
    return out


def _pool_rows(database, profile_id: int) -> List[Dict[str, Any]]:
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT track_name, artist_name, album_name, album_cover_url, duration_ms, "
                    "popularity, release_date, artist_genres, track_data_json, "
                    "spotify_track_id, deezer_track_id, itunes_track_id "
                    "FROM discovery_pool WHERE profile_id = ?", (profile_id,))
        return [dict(r) for r in cur.fetchall()]


def _pool_track(r: Dict[str, Any]) -> Dict[str, Any]:
    track = None
    if r.get('track_data_json'):
        try:
            track = json.loads(r['track_data_json'])
        except (TypeError, ValueError):
            track = None
    # an empty or partial blob would make a nameless track: rebuild from columns
    if not isinstance(track, dict) or not track.get('name') or not track.get('artists'):
        track = {'name': r['track_name'], 'artists': [{'name': r['artist_name']}],
                 'album': {'name': r['album_name'] or '',
                           'images': [{'url': r['album_cover_url']}] if r['album_cover_url'] else []},
                 'duration_ms': r['duration_ms'] or 0}
    track = dict(track)
    track.setdefault('id', r.get('spotify_track_id') or r.get('deezer_track_id') or r.get('itunes_track_id'))
    track['owned'] = False
    return track


def discovery_pool(database, recipe: Recipe, profile_id: int, circle: Sequence[str],
                   owned: set, rows: List[Dict[str, Any]], rng: random.Random) -> List[Dict[str, Any]]:
    """Unowned tracks by the seeds' similar artists and/or in the genres or tags."""
    in_circle = set(circle)
    has_seeds = bool(recipe.seeds or recipe.related_artists)
    fit = [r for r in rows if _norm(r['artist_name']) not in owned
           and ((has_seeds and _norm(r['artist_name']) in in_circle)
                or (recipe.genres and _genre_match(r['artist_genres'], recipe.genres))
                or (recipe.tags and _tag_match(recipe.tags, r['artist_genres'])))
           and _tag_match(recipe.tags, r['artist_genres'])
           and not _excluded(recipe, r['artist_genres'])
           and _in_years(r['release_date'], recipe)]
    rng.shuffle(fit)
    rank = {a: i for i, a in enumerate(circle)}
    if recipe.deep_cuts:
        # the circle still leads; within it, the less popular first
        fit.sort(key=lambda r: (rank.get(_norm(r['artist_name']), len(rank)), r.get('popularity') or 0))
    else:
        fit.sort(key=lambda r: rank.get(_norm(r['artist_name']), len(rank)))
    return [_pool_track(r) for r in fit]


def trending_pool(recipe: Recipe, owned: set, rows: List[Dict[str, Any]],
                  circle: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """The pool's most popular tracks in the genres and years, whoever
    brought them in. A recipe with no genres or tags has nothing to be
    popular IN but its seeds, so there it's the most popular of the seeds'
    circle."""
    in_circle = set(circle)

    def fits(r) -> bool:
        if recipe.genres:
            return _genre_match(r['artist_genres'], recipe.genres)
        if recipe.tags:
            return _tag_match(recipe.tags, r['artist_genres'])
        return _norm(r['artist_name']) in in_circle

    fit = [r for r in rows if _norm(r['artist_name']) not in owned and fits(r)
           and _tag_match(recipe.tags, r['artist_genres'])
           and not _excluded(recipe, r['artist_genres'])
           and _in_years(r['release_date'], recipe)]
    fit.sort(key=lambda r: -(r.get('popularity') or 0))
    return [_pool_track(r) for r in fit]


def _fits_recipe(recipe: Recipe, artist: str, genres: Any, circle: Sequence[str]) -> bool:
    """the recipe's own rule for a candidate: its circle, or its genres or
    tags (a recipe with none of them takes anything), never an excluded genre"""
    if _excluded(recipe, genres):
        return False
    has_filter = bool(recipe.seeds or recipe.related_artists or recipe.genres or recipe.tags)
    if not has_filter:
        return True
    if (recipe.seeds or recipe.related_artists) and _norm(artist) in set(circle):
        return True
    if recipe.genres and _genre_match(genres, recipe.genres):
        return _tag_match(recipe.tags, genres)
    return bool(recipe.tags) and _tag_match(recipe.tags, genres) and not recipe.genres


def new_releases_pool(recipe: Recipe, owned: set, rows: List[Dict[str, Any]], circle: Sequence[str],
                      today: Optional[str] = None,
                      library: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """songs out in the last 60 days that fit the recipe, newest first: the
    discovery pool's, and the new albums of yours (your own artists' new
    music is what a release radar is for)"""
    from datetime import date as _date
    from core.metadata import normalize_image_url
    cutoff = ((_date.fromisoformat(today) if today else _local_day(_now()))
              - timedelta(days=NEW_RELEASE_DAYS)).isoformat()
    in_circle = set(circle)
    # an owned artist counts when the recipe is about them (the circle); the
    # pool's copy of something you own would only be a repeat otherwise
    fit = [(str(r.get('release_date') or '')[:10], _pool_track(r)) for r in rows
           if str(r.get('release_date') or '')[:10] >= cutoff
           and (_norm(r['artist_name']) not in owned or _norm(r['artist_name']) in in_circle)
           and _fits_recipe(recipe, r['artist_name'], r['artist_genres'], circle)]
    for r in library or ():
        day = str(r.get('release_date') or '')[:10]
        if day < cutoff or not _fits_recipe(recipe, r['artist'], r['artist_genres'] or r['album_genres'], circle):
            continue
        cover = normalize_image_url(r['cover']) if r.get('cover') else None
        fit.append((day, {'name': r['title'], 'artists': [{'name': r['artist']}],
                          'album': {'name': r['album'] or '', 'images': [{'url': cover}] if cover else []},
                          'duration_ms': int(r['duration'] or 0), 'owned': True}))
    fit.sort(key=lambda x: x[0], reverse=True)
    return [t for _d, t in fit]


def recent_pool(database, recipe: Recipe, profile_id: int, circle: Sequence[str],
                rng: random.Random) -> List[Dict[str, Any]]:
    """the artists you've played in the last 30 days, a song of theirs you
    own and haven't played lately: familiar, not a repeat"""
    from core.listening_scope import listening_owner, owner_clause
    scope = owner_clause(listening_owner(database, profile_id), 'lh')
    since = (_now() - timedelta(days=RECENT_DAYS)).strftime('%Y-%m-%d %H:%M:%S')
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT lh.lib2_track_id, COUNT(*) FROM listening_history lh "
                    f"WHERE lh.played_at >= ? AND lh.lib2_track_id IS NOT NULL AND {scope} "
                    f"GROUP BY lh.lib2_track_id", (since,))
        lately = {int(r[0]): int(r[1]) for r in cur.fetchall()}
    if not lately:
        return []
    with database._get_connection() as conn:
        cur = conn.cursor()
        marks = ','.join('?' * len(lately))
        cur.execute("SELECT DISTINCT COALESCE(credited.name, ar.name) FROM lib2_tracks t "
                    "JOIN lib2_albums al ON al.id = t.album_id JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                    "LEFT JOIN lib2_artists credited ON credited.id = (SELECT ta.artist_id FROM lib2_track_artists ta "
                    " WHERE ta.track_id = t.id ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END, ta.position "
                    " LIMIT 1) "
                    f"WHERE t.id IN ({marks})", list(lately))
        artists = {_norm(r[0]) for r in cur.fetchall() if r[0]}
        cur.execute(f"SELECT title FROM lib2_tracks WHERE id IN ({marks})", list(lately))
        played_titles = {_norm(r[0]) for r in cur.fetchall()}
    # for the recent artists, the song of theirs you play most that you
    # haven't played lately
    return library_pool(database, replace(recipe, deep_cuts=False), profile_id, circle, rng,
                        avoid_titles=played_titles, only_artists=artists)


def charts_pool(database, recipe: Recipe, profile_id: int, circle: Sequence[str]) -> List[Dict[str, Any]]:
    """your country's song chart (core/discovery/charts), in chart order,
    the songs that fit the recipe"""
    try:
        from core.discovery import charts as C
        from core.discovery.genre_blocks import artist_genres
        region = C.profile_region(database, profile_id)
        with database._get_connection() as conn:
            rows = C.read(conn, region, 'songs')['rows']
        if rows:
            C.refresh_if_stale(database, region, 'songs')
        else:
            # no snapshot yet (a fresh install): fetch it now, this is already
            # a build, so the mix isn't stored empty for the day
            C.refresh(database, region, 'songs')
            with database._get_connection() as conn:
                rows = C.read(conn, region, 'songs')['rows']
        if not rows:
            return []
        genres = artist_genres(database, [r['artist'] for r in rows]) \
            if (recipe.genres or recipe.tags or recipe.exclude_tags) else {}
    except Exception as exc:  # noqa: BLE001 - no chart, no chart songs
        logger.debug("charts pool unavailable: %s", exc)
        return []
    out = []
    for r in rows:
        g = sorted(genres.get(_norm(r['artist']), set()))
        if not _fits_recipe(recipe, r['artist'], g, circle):
            continue
        out.append({'name': r['title'], 'artists': [{'name': r['artist']}],
                    'album': {'name': r.get('album') or '', 'images': [{'url': r['image']}] if r.get('image') else []},
                    'id': r.get('deezer_id'), 'owned': bool(r.get('owned')), 'chart_rank': r['rank']})
    return out


# ---- a generation ----------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _local_day(moment: datetime):
    """the calendar day it is (or was) where the server is"""
    return moment.astimezone().date()


def _fingerprints(database, profile_id: int) -> Tuple[str, str]:
    from core.discovery.blocked import BlockedArtists
    from core.discovery.feedback import Taste
    return (BlockedArtists.load(database, profile_id).fingerprint(),
            Taste.load(database, profile_id).fingerprint())


def _widen_years(recipe: Recipe) -> Recipe:
    """One broadening step: the year range grows by its own span on each
    side (a one-sided bound grows outward by that much)."""
    lo = recipe.year_from if recipe.year_from is not None else 1900
    hi = recipe.year_to if recipe.year_to is not None else 2100
    step = max(5, hi - lo)
    return replace(
        recipe,
        year_from=None if recipe.year_from is None else max(1900, lo - step),
        year_to=None if recipe.year_to is None else min(2100, hi + step))


# broadenings, in the order a short generation relaxes them
_BROADENINGS = (
    ('year_range', _widen_years),
    ('tags', lambda r: replace(r, tags=[])),
    ('genres', lambda r: replace(r, genres=[])),
)


def _build_variant(database, variant: Recipe, profile_id: int, circle: Sequence[str],
                   owned: set, rows: List[Dict[str, Any]], rng: random.Random,
                   skip_artist, blocked=None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """One generation attempt under one filter variant: pools in, mix and
    reserve out. The circle and the skip rules don't change between
    broadenings — only the filters do."""
    pools = {
        'library': library_pool(database, variant, profile_id, circle, rng),
        'discovery': discovery_pool(database, variant, profile_id, circle, owned, rows, rng),
        'trending': trending_pool(variant, owned, rows, circle),
    }
    # the newer sources are read only when the recipe gives them a share
    if variant.mix.get('new_releases', 0) > 0:
        pools['new_releases'] = new_releases_pool(variant, owned, rows, circle,
                                                  library=_library_rows(database, profile_id))
    if variant.mix.get('recent', 0) > 0:
        pools['recent'] = recent_pool(database, variant, profile_id, circle, rng)
    if variant.mix.get('charts', 0) > 0:
        pools['charts'] = charts_pool(database, variant, profile_id, circle)
    # #2332: holiday songs only in season, before the mix is cut to size. a
    # recipe that asks for christmas by genre or tag gets it
    from core.holiday_music import filter_tracks, genres_say_holiday
    asked = [*(getattr(variant, 'genres', None) or []), *(getattr(variant, 'tags', None) or [])]
    if not genres_say_holiday(asked):
        pools = {k: filter_tracks(v, database=database) for k, v in pools.items()}
    # blocked genres and snoozed songs leave every suggested pool before the
    # mix is cut, so the reserve fills their place (your own library and
    # recent listening are yours: a genre block never takes them)
    if blocked is not None:
        suggested = [k for k in pools if k not in _OWN_POOLS]
        # the pools' artists' genres in one lookup, not one per track
        blocked.prime({_artist_of(t) for k in suggested for t in pools[k] if _artist_of(t)})
        pools = {k: (v if k in _OWN_POOLS else [t for t in v if not blocked.hides(t)])
                 for k, v in pools.items()}
    return build_mix(pools, variant, skip_artist=skip_artist)


_OWN_POOLS = ('library', 'recent')


def generate(database, profile_id: int, recipe_id: int, recipe: Recipe,
             seed: Optional[str] = None) -> Dict[str, Any]:
    from core.discovery.blocked import BlockedArtists
    from core.discovery.explain import explanation
    from core.discovery.feedback import Taste

    rng = random.Random(seed or f"{_local_day(_now()).isoformat()}:{profile_id}:{recipe_id}")
    blocked = BlockedArtists.load(database, profile_id)
    taste = Taste.load(database, profile_id)
    circle, owned = _circle(database, recipe, profile_id)
    # a similar artist of a blocked genre stays out of the circle; a seed you
    # picked and an artist you own stay in (a genre block shapes suggestions)
    picked = {_norm(s) for s in recipe.seeds}
    circle = [a for a in circle if not blocked.blocks_name(a) and (
        a in picked or a in owned or not blocked.blocks_genre({'artist_name': a}))]
    rows = _pool_rows(database, profile_id)
    skip_artist = lambda a: blocked.blocks_name(a) or taste.artist_factor(a) < 1.0  # noqa: E731

    # progressively broaden when the filters leave the mix empty: widen the
    # years, drop the tags, drop the genres. a stage can also narrow — with
    # seeds, the genre filter was widening beyond the circle — so the mix
    # served is the fullest one found, and broadened names the relaxations
    # that produced it
    broadened: List[str] = []
    variant = recipe
    tracks, reserve = _build_variant(
        database, variant, profile_id, circle, owned, rows, rng, skip_artist, blocked)
    best, best_reserve, best_broadened = tracks, reserve, []
    for stage, relax in _BROADENINGS:
        if best:
            break
        relaxed = relax(variant)
        if relaxed == variant:      # e.g. widening an unbounded year range
            continue
        variant = relaxed
        broadened.append(stage)
        tracks, reserve = _build_variant(
            database, variant, profile_id, circle, owned, rows, rng, skip_artist, blocked)
        if len(tracks) > len(best):
            best, best_reserve, best_broadened = tracks, reserve, list(broadened)
    tracks, reserve, broadened = best, best_reserve, best_broadened

    kind = 'listened' if (recipe.seeds or recipe.related_artists) else 'genre'
    used = [s for s in SOURCES if s in recipe.mix]
    counts = {s: sum(1 for t in tracks if t.get('mix_source') == s) for s in used}
    total = sum(counts.values())
    why = explanation(kind, recipe.seeds or recipe.related_artists or recipe.genres, None,
                      source_mix={s: counts[s] / total for s in used} if total else None)
    blocked_fp, taste_fp = blocked.fingerprint(), taste.fingerprint()
    return {
        'recipe_id': recipe_id, 'name': recipe.name, 'recipe': recipe.to_dict(),
        'tracks': tracks, 'reserve': reserve, 'explanation': why,
        'counts': counts, 'broadened': broadened,
        'generated_at': _now().isoformat(timespec='seconds'),
        'blocked': blocked_fp, 'taste': taste_fp, 'v': PAYLOAD_VERSION,
    }


def _failing_ids(database, profile_id: int) -> set:
    """Track ids the wishlist has retried and given up on for now."""
    try:
        with database._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT spotify_track_id FROM wishlist_tracks "
                        "WHERE retry_count >= ? AND profile_id = ?",
                        (FAILING_RETRIES, profile_id))
            return {str(r[0]) for r in cur.fetchall() if r[0]}
    except Exception as exc:  # noqa: BLE001 - unknown means not failing
        logger.debug("wishlist failure read failed: %s", exc)
        return set()


def _track_ids(track: Dict[str, Any]) -> set:
    ids = {track.get('id'), track.get('spotify_track_id'), track.get('deezer_track_id'),
           track.get('itunes_track_id')}
    return {str(i) for i in ids if i}


def _recipe_shape(d: Any) -> Dict[str, Any]:
    """A stored recipe dict run through the current shape, so a recipe saved
    before new optional fields existed compares equal to its defaults
    instead of looking edited on every read."""
    try:
        return Recipe.from_dict(d or {}).to_dict()
    except (ValueError, AttributeError, TypeError):
        return d if isinstance(d, dict) else {}


def is_stale(payload: Any, recipe_row: Dict[str, Any], fingerprints: Tuple[str, str],
             now: Optional[datetime] = None) -> bool:
    if not isinstance(payload, dict) or payload.get('v') != PAYLOAD_VERSION:
        return True
    if (payload.get('blocked'), payload.get('taste')) != fingerprints:
        return True
    if _recipe_shape(payload.get('recipe')) != _recipe_shape(recipe_row.get('recipe')):
        return True            # the recipe was edited
    shape = _recipe_shape(recipe_row.get('recipe'))
    every = SCHEDULES.get(shape.get('schedule'))
    if every is None:
        return False           # manual: only a refresh renews it
    try:
        built = datetime.fromisoformat(payload.get('generated_at', ''))
        age = (now or _now()) - built
    except (TypeError, ValueError):
        return True
    if not payload.get('tracks') and age >= EMPTY_RETRY:
        return True            # came out empty (no chart yet, a source down): try again soon
    due = last_due(now or _now(), shape.get('schedule'), shape.get('weekday'), shape.get('hour'))
    if due is not None:
        return built < due
    if every == SCHEDULES['daily']:
        return _local_day(now or _now()) != _local_day(built)
    return age >= every


def last_due(now: datetime, schedule: Any, weekday: Any, hour: Any) -> Optional[datetime]:
    """the latest moment a set day/hour schedule renewed at, by the server's
    clock: daily at ``hour``, weekly on ``weekday`` (at ``hour``, else 6am).
    None when the schedule sets neither (renewal works as it always did).
    worked out in plain local time, then given that date's own offset, so a
    daylight saving change never moves it an hour"""
    if schedule == 'daily' and hour is not None:
        local = now.astimezone().replace(tzinfo=None)
        at = local.replace(hour=int(hour), minute=0, second=0, microsecond=0)
        if at > local:
            at -= timedelta(days=1)
        return _localise(at)
    if schedule == 'weekly' and weekday is not None:
        local = now.astimezone().replace(tzinfo=None)
        at = local.replace(hour=int(hour) if hour is not None else 6, minute=0, second=0, microsecond=0)
        at -= timedelta(days=(local.weekday() - int(weekday)) % 7)
        if at > local:
            at -= timedelta(days=7)
        return _localise(at)
    return None


def _localise(naive: datetime) -> datetime:
    """a plain local time as an aware one, with the offset in force that day"""
    import time as _time
    return datetime.fromtimestamp(_time.mktime(naive.timetuple())).astimezone()


def stored(database, profile_id: int, recipe_id: int) -> Optional[Dict[str, Any]]:
    """the last mix built, however old"""
    try:
        return database.get_curated_playlist(_key(recipe_id), profile_id)
    except Exception as exc:  # noqa: BLE001
        logger.debug("recipe payload unreadable: %s", exc)
        return None


def get_or_build(database, profile_id: int, recipe_id: int, force: bool = False) -> Optional[Dict[str, Any]]:
    """The mix as it stands: renewed when its schedule says so (or the recipe,
    the blocks or the feedback changed), failing tracks swapped for reserve."""
    row = get_recipe(database, profile_id, recipe_id)
    if not row:
        return None
    recipe = Recipe.from_dict(row['recipe'])
    payload = stored(database, profile_id, recipe_id)
    if force or is_stale(payload, row, _fingerprints(database, profile_id)):
        payload = generate(database, profile_id, recipe_id, recipe,
                           seed=_now().isoformat() if force else None)
        _store(database, profile_id, recipe_id, payload)
        return payload
    failing = _failing_ids(database, profile_id)
    if failing:
        tracks, reserve, n = replace_failing(
            payload.get('tracks') or [], payload.get('reserve') or [],
            lambda t: bool(_track_ids(t) & failing))
        if n:
            payload = dict(payload, tracks=tracks, reserve=reserve,
                           replaced=int(payload.get('replaced') or 0) + n)
            _store(database, profile_id, recipe_id, payload)
    return payload


# a saved recipe is built on its own thread: a big library takes longer than
# the browser waits, and a save that looked failed was saved again as a copy.
# a quick build still answers with its songs
BUILD_WAIT = 4.0
_builds: Dict[Tuple[int, int], threading.Thread] = {}
_builds_lock = threading.Lock()


def build_soon(database, profile_id: int, recipe_id: int) -> Optional[Dict[str, Any]]:
    """build a recipe, waiting BUILD_WAIT for it. None when it isn't done yet
    (is_building says so until it is) or couldn't be built"""
    from core.library_scope import carrying_scope
    key = (int(profile_id), int(recipe_id))
    built: List[Optional[Dict[str, Any]]] = []

    def run():
        try:
            built.append(get_or_build(database, profile_id, recipe_id))
        except Exception as exc:  # noqa: BLE001 - it is saved; the list tries again
            logger.warning("recipe %s failed to build: %s", recipe_id, exc)
        finally:
            with _builds_lock:
                # an edit since then has its own build going
                if _builds.get(key) is threading.current_thread():
                    del _builds[key]

    thread = threading.Thread(target=carrying_scope(run), name=f"recipe-build-{recipe_id}", daemon=True)
    with _builds_lock:
        _builds[key] = thread
    thread.start()
    thread.join(BUILD_WAIT)
    return built[0] if built else None


def is_building(profile_id: int, recipe_id: int) -> bool:
    with _builds_lock:
        return (int(profile_id), int(recipe_id)) in _builds


def _store(database, profile_id: int, recipe_id: int, payload: Dict[str, Any]) -> None:
    try:
        database.save_curated_playlist(_key(recipe_id), payload, profile_id)
    except Exception as exc:  # noqa: BLE001 - served fresh, stored next time
        logger.warning("recipe mix save failed: %s", exc)


def keep(database, profile_id: int, recipe_id: int, name: Optional[str] = None) -> Optional[int]:
    """Freeze the current generation into a normal playlist."""
    payload = get_or_build(database, profile_id, recipe_id)
    if not payload or not payload.get('tracks'):
        return None
    day = str(payload.get('generated_at') or '')[:10]
    title = (name or '').strip() or f"{payload.get('name')} ({day})"
    return database.mirror_playlist(
        source='soulsync_mix', source_playlist_id=f"recipe-{recipe_id}-{payload.get('generated_at')}",
        name=title, tracks=payload['tracks'], profile_id=profile_id,
        description=f"Kept from the {payload.get('name')} mix")


# ---- starter recipes ----------------------------------------------------------------

def starters(database, profile_id: int) -> List[Dict[str, Any]]:
    """one-tap recipes filled in from your own listening: your most played
    artists of the last 90 days and their genres, not empty presets. each
    is a recipe dict (from_dict accepts it) with a line saying what it does;
    one that has nothing to start from yet is left out"""
    from collections import Counter

    from core.listening_scope import listening_owner
    from core.personalized.for_you import _top_artists
    since = (_now() - timedelta(days=90)).strftime('%Y-%m-%d %H:%M:%S')
    try:
        with database._get_connection() as conn:
            top = _top_artists(conn, listening_owner(database, profile_id), since, 12)
    except Exception as exc:  # noqa: BLE001 - nothing listened: the chart starter still works
        logger.debug("starter top artists unavailable: %s", exc)
        top = []
    genres: List[str] = []
    if top:
        try:
            from core.discovery.genre_blocks import artist_genres
            counts: Counter = Counter()
            for gs in artist_genres(database, top).values():
                counts.update(gs)
            genres = [g.title() for g, _ in counts.most_common(3)]
        except Exception as exc:  # noqa: BLE001
            logger.debug("starter genres unavailable: %s", exc)
    out: List[Dict[str, Any]] = []
    if top:
        out += [
            {'key': 'discover-weekly', 'line': f"New to you, around {', '.join(top[:3])}",
             'recipe': {'name': 'Discover weekly', 'seeds': top[:5], 'length': 40, 'schedule': 'weekly',
                        'weekday': 0, 'hour': 6, 'mix': {'discovery': 0.7, 'trending': 0.1, 'library': 0.2}}},
            {'key': 'release-radar', 'line': 'What your artists and their like put out lately',
             'recipe': {'name': 'Release radar', 'seeds': top[:8], 'length': 30, 'schedule': 'weekly',
                        'weekday': 4, 'hour': 9, 'mix': {'new_releases': 0.8, 'discovery': 0.2}}},
            {'key': 'deep-cuts', 'line': 'The songs your favourites aren’t known for',
             'recipe': {'name': 'Deep cuts', 'seeds': top[:5], 'length': 30, 'schedule': 'weekly',
                        'deep_cuts': True, 'mix': {'library': 0.8, 'discovery': 0.2}}},
            {'key': 'recent-favourites', 'line': 'Artists you’ve been playing, songs you haven’t lately',
             'recipe': {'name': 'Recent favourites', 'length': 30, 'schedule': 'daily', 'hour': 7,
                        'mix': {'recent': 0.8, 'library': 0.2}}},
        ]
    if genres:
        out.append({'key': 'library-blend', 'line': f"Your own {', '.join(genres)}",
                    'recipe': {'name': 'Library blend', 'genres': genres, 'length': 50, 'schedule': 'daily',
                               'mix': {'library': 1.0}}})
    try:
        from core.discovery import charts as C
        country = C.COUNTRIES.get(C.profile_region(database, profile_id), 'your country')
    except Exception:  # noqa: BLE001
        country = 'your country'
    out.append({'key': 'top-charts', 'line': f"What {country} plays most, kept fresh",
                'recipe': {'name': f"Top in {country}", 'length': 40, 'schedule': 'daily',
                           'mix': {'charts': 1.0}}})
    # each must be a valid recipe as sent
    valid = []
    for s in out:
        try:
            Recipe.from_dict(s['recipe'])
            valid.append(s)
        except ValueError:
            continue
    return valid
