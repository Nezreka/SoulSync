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
- a renewed mix is a new one: songs of the last few rest, and the last one's
  artists wait their turn (the seeds are always in it). Blocking an artist or
  editing the recipe is no renewal: only what that changes is changed.
- a track that keeps failing to download (the wishlist retried it and gave
  up for now) is swapped for the first reserve track.

"Keep this one" freezes the current generation into a normal (mirrored)
playlist, which then syncs and downloads like any other.

Storage follows the discover daily mixes: the recipe lives in
``mix_recipes``, each generation's full track dicts in
discovery_curated_playlists under ``mix_recipe_<id>`` (render-ready, so the
Discover mix card and modal show it as they show a daily mix).

The artists around the seeds come from core/personalized/recipe_circle. When
discovery has too few songs by them (or in the genre), their best known ones
are looked up: a seed nobody here has heard of made a mix two songs long.

"Trending" means the discovery pool's most popular tracks matching the
recipe's genres and years, whoever brought them in (with no genres, the
most popular of the seeds' circle): there is no per-genre chart source to
ask.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Callable, Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Set, Tuple

from core.personalized import recipe_circle
from core.personalized.recipe_library import Library, Pool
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
MAX_SEEDS = 20
MAX_GENRES = 10
MAX_TAGS = 10               # tag filters, same style as genres
MAX_RELATED = 10            # related-artist names folded into the circle
MAX_SOUNDS = 5              # songs it should sound like
SOUND_POOL = 1500           # how many of the closest songs the filters choose from
PAST_MIXES = 4              # a song used in the last few mixes rests
_ARTISTS_AT_ONCE = 250
BEST_KNOWN = 5              # of an artist you haven't played, one of their this many best known
SONGS_EACH = 3              # of one artist from discovery: a snoozed one has a stand-in
ASK_AT_MOST = 30            # artists asked for their best known songs, for one mix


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
    # when it renews: weekdays (0 monday .. 6 sunday) for weekly, an hour
    # (0..23, the server's clock) for daily or weekly. none: as before
    weekdays: List[int] = field(default_factory=list)
    hour: Optional[int] = None
    # library songs it should sound like (track ids)
    sounds_like: List[int] = field(default_factory=list)
    # how fast, in beats a minute. only a song soulsync has listened to has one
    bpm_from: Optional[int] = None
    bpm_to: Optional[int] = None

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

        def bounded(v, lo, hi):
            try:
                n = int(v)
            except (TypeError, ValueError):
                return None
            return n if lo <= n <= hi else None
        sounds = [n for n in dict.fromkeys(bounded(v, 1, 2**62) for v in d.get('sounds_like') or []) if n]
        bpm_from, bpm_to = bounded(d.get('bpm_from'), 30, 300), bounded(d.get('bpm_to'), 30, 300)
        if bpm_from and bpm_to and bpm_from > bpm_to:
            bpm_from, bpm_to = bpm_to, bpm_from
        if not (seeds or genres or tags or related or self_contained or sounds or bpm_from or bpm_to):
            raise ValueError('a recipe needs seed artists, genres, tags, related artists, songs to sound like, '
                             'a tempo, recent listening or the charts')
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

        # one weekday is how it was saved before there could be several
        days = d.get('weekdays') if isinstance(d.get('weekdays'), list) else [d.get('weekday')]
        weekdays = sorted({n for n in (bounded(v, 0, 6) for v in days) if n is not None}) \
            if schedule == 'weekly' else []
        hour = bounded(d.get('hour'), 0, 23) if schedule in ('daily', 'weekly') else None
        return cls(name, seeds, genres, tags, related, year_from, year_to, mix,
                   max(MIN_LENGTH, min(MAX_LENGTH, length)), schedule,
                   _clean_names(d.get('exclude_tags'), MAX_EXCLUDE), bool(d.get('deep_cuts')),
                   weekdays, hour, sounds[:MAX_SOUNDS], bpm_from, bpm_to)

    def to_dict(self) -> Dict[str, Any]:
        return {'name': self.name, 'seeds': list(self.seeds), 'genres': list(self.genres),
                'tags': list(self.tags), 'related_artists': list(self.related_artists),
                'year_from': self.year_from, 'year_to': self.year_to, 'mix': dict(self.mix),
                'length': self.length, 'schedule': self.schedule,
                'exclude_tags': list(self.exclude_tags), 'deep_cuts': self.deep_cuts,
                # the first one, for an app that knows only one
                'weekday': self.weekdays[0] if self.weekdays else None,
                'weekdays': list(self.weekdays), 'hour': self.hour,
                'sounds_like': list(self.sounds_like), 'bpm_from': self.bpm_from, 'bpm_to': self.bpm_to}

    @property
    def led(self) -> bool:
        """it starts from somebody, so the artists around them count"""
        return bool(self.seeds or self.related_artists or self.sounds_like)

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
    was = get_recipe(database, profile_id, recipe_id) if recipe_id is not None else None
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
    if was and new_id:
        from core.personalized.recipe_playlist import renamed
        renamed(database, profile_id, new_id, was['recipe'].get('name'), recipe.name)
    return new_id


def delete_recipe(database, profile_id: int, recipe_id: int) -> bool:
    with database._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM mix_recipes WHERE id = ? AND profile_id = ?",
                    (int(recipe_id), profile_id))
        conn.commit()
        gone = cur.rowcount > 0
    if gone:
        # the playlist it renewed stays, as it is now
        from core.personalized.recipe_playlist import let_go
        let_go(database, profile_id, recipe_id)
        try:
            database.save_curated_playlist(_key(recipe_id), None, profile_id)
        except Exception as exc:  # noqa: BLE001 - a stale payload is harmless
            logger.debug("recipe payload clear failed: %s", exc)
    return gone


def _key(recipe_id: int) -> str:
    return f'mix_recipe_{int(recipe_id)}'


# ---- the pools -----------------------------------------------------------------

@lru_cache(maxsize=8192)
def _names_in(raw: str) -> FrozenSet[str]:
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = raw.split(',')
    return frozenset(_norm(g) for g in parsed if g) if isinstance(parsed, list) else frozenset({_norm(parsed)})


def _genre_names(raw: Any) -> FrozenSet[str]:
    if isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset(_norm(g) for g in raw if g)
    return _names_in(str(raw or ''))


def _genre_match(raw: Any, wanted: Sequence[str]) -> bool:
    if not wanted:
        return True
    names = _genre_names(raw)
    return any(_norm(w) in names or any(_norm(w) in n for n in names) for w in wanted)


def _tag_match(tags: Sequence[str], raw: Any) -> bool:
    """a track's tags are its genres: the tag filter matches the track or
    artist genre metadata, the same field the genre filter reads"""
    if not tags:
        return True
    names = _genre_names(raw)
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


def _in_tempo(bpm: Any, recipe: Recipe) -> bool:
    if recipe.bpm_from is None and recipe.bpm_to is None:
        return True
    if not bpm:
        return False
    # 175.4 is still 175
    return (recipe.bpm_from is None or bpm >= recipe.bpm_from) and (
        recipe.bpm_to is None or bpm < recipe.bpm_to + 1)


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


def _sound_artists(database, recipe: Recipe) -> List[str]:
    """whose songs it should sound like"""
    if not recipe.sounds_like:
        return []
    from core.radio.smart import rows_for
    with database._get_connection() as conn:
        rows = rows_for(conn, recipe.sounds_like)
    return list(dict.fromkeys(rows[t]['artist'] for t in recipe.sounds_like if t in rows and rows[t]['artist']))


class Around(NamedTuple):
    """who a recipe is about"""
    circle: List[str]                          # the seeds, then the artists around them, closest first
    owned: Set[str]                            # the artists with an album here
    because: Dict[str, recipe_circle.Near]     # why each one that isn't a seed is in it
    known: FrozenSet[str] = frozenset()        # who its genres are known for, when the tags here don't say


def _around(database, recipe: Recipe, lib: Library, pool: Pool, until: Optional[float] = None) -> Around:
    """Related artists, and the artists of the songs it should sound like, feed
    the same circle as the seeds: seeds in every respect but the label."""
    owned = {_norm(a.name) for a in lib.artists() if a.album}
    seeds = list(dict.fromkeys(_norm(s) for s in (
        *_related_names(database, [*recipe.seeds, *recipe.related_artists]), *_sound_artists(database, recipe)) if s))
    if seeds:
        near = recipe_circle.around(database, seeds, until)
        return Around([*seeds, *(a.name for a in near)], owned, {a.name: a for a in near})
    if recipe.genres:
        # "shoegaze" when the tags here say "alternative": who plays it is known elsewhere
        tagged = {_norm(a.name) for a in lib.artists() if _genre_match(a.genres, recipe.genres)}
        tagged |= {_norm(a.name) for a in pool.artists() if any(_genre_match(g, recipe.genres) for g in a.genres)}
        if len(tagged) < 2 * recipe.length:
            return Around([], owned, {}, frozenset(recipe_circle.known_for(recipe.genres, until)))
    return Around([], owned, {})


@dataclass
class Past:
    """what the mixes before this one used, newest first. those songs rest,
    and the artists of the last one wait until the others have had a turn:
    with the same best song by the same artists every week, a mix that renewed
    wasn't new"""
    songs: List[List[str]] = field(default_factory=list)
    artists: List[str] = field(default_factory=list)

    def __post_init__(self):
        self._songs = {s for one in self.songs for s in one}
        self._artists = set(self.artists)

    @classmethod
    def of(cls, payload: Any) -> 'Past':
        """what this mix was built to keep away from"""
        d = payload.get('past') if isinstance(payload, dict) else None
        d = d if isinstance(d, dict) else {}
        return cls([list(one) for one in d.get('songs') or [] if isinstance(one, list)],
                   [str(a) for a in d.get('artists') or []])

    @classmethod
    def after(cls, payload: Any) -> 'Past':
        """what the mix that comes after this one keeps away from"""
        tracks = [t for t in (payload or {}).get('tracks') or [] if isinstance(t, dict)]
        if not tracks:
            return cls.of(payload)
        return cls([[_song(_artist_of(t), t.get('name')) for t in tracks], *cls.of(payload).songs][:PAST_MIXES],
                   sorted({_norm(_artist_of(t)) for t in tracks}))

    def to_dict(self) -> Dict[str, Any]:
        return {'songs': self.songs, 'artists': self.artists}

    def has(self, artist: Any, title: Any) -> bool:
        return bool(self._songs) and _song(artist, title) in self._songs

    def had(self, artist: Any) -> bool:
        return _norm(artist) in self._artists


def _luck(rng: random.Random) -> Callable[[Any], float]:
    """a draw that goes by name: one artist more or less changes nothing for
    the others, where a shuffle would deal everybody again"""
    salt = rng.random()
    return lambda name: random.Random(f"{salt}:{name}").random()


def _song(artist: Any, title: Any) -> str:
    """a song whatever its version: last week's live take is still last week's song"""
    from core.personalized.daily_mixes import song_key
    return song_key(artist, title)


_ANOTHER_TAKE = re.compile(r"\b(?:instrumental|karaoke|a ?cappella|acapella|commentary|demo|voice memo|slowed|"
                           r"sped up|speed up|nightcore|rehearsal|alternate take|cover version|outtake)\b"
                           # "WE - Xcel Energy Center, St Paul, MN. Oct 03 2019"
                           r"| - .*(?:\b(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.? \d{1,2}\b"
                           r"|\b\d{1,2}/\d{1,2}/\d{2,4}\b)", re.I)


@lru_cache(maxsize=65536)
def is_second_choice(title: str, album: str, ms: int) -> bool:
    """a live take, a remix, an instrumental or a skit. any of them can be in
    a mix, but not when the same artist has the song itself"""
    from core.personalized.daily_mixes import is_filler
    from core.watchlist_scanner import is_live_version, is_remix_version
    return bool(is_filler(title, ms) or _ANOTHER_TAKE.search(title) or is_live_version(title, album)
                or is_remix_version(title))


def _genres_of(row: Dict[str, Any]) -> Any:
    """the artist's genres, the album's when the artist has none"""
    raw = row.get('artist_genres')
    return raw if raw and raw != '[]' else row.get('album_genres')


def _in_genres(recipe: Recipe, name: str, genres: Any, known: FrozenSet[str]) -> bool:
    return _genre_match(genres, recipe.genres) or name in known


def _row_fits(recipe: Recipe, r: Dict[str, Any], in_circle: set, by_sound: bool,
              known: FrozenSet[str] = frozenset()) -> bool:
    """one library song against the recipe's filters"""
    genres, name = _genres_of(r), _norm(r['artist'])
    if by_sound:
        fits = _genre_match(genres, recipe.genres)       # chosen by sound: a genre only narrows it
    elif recipe.led:
        fits = name in in_circle or bool(recipe.genres and _in_genres(recipe, name, genres, known))
    else:
        fits = _in_genres(recipe, name, genres, known)
    return (fits and _tag_match(recipe.tags, genres)
            and not _excluded(recipe, r['artist_genres']) and not _excluded(recipe, r['album_genres'])
            and _in_years(r['year'], recipe) and _in_tempo(r.get('bpm'), recipe))


def _artists_that_fit(recipe: Recipe, lib: Library, in_circle: set, only: Optional[set],
                      known: FrozenSet[str] = frozenset()) -> Dict[str, List[int]]:
    """the artists whose songs are worth reading: {name: ids}. one without
    genres of its own goes by its albums'"""
    verdict: Dict[Any, Tuple[bool, bool]] = {}
    out: Dict[str, List[int]] = {}
    for a in lib.artists():
        name = _norm(a.name)
        if not name or (only is not None and name not in only):
            continue
        circled = recipe.led and name in in_circle
        if a.genres and a.genres != '[]':
            if a.genres not in verdict:
                verdict[a.genres] = (
                    _genre_match(a.genres, recipe.genres) and bool(recipe.genres or not recipe.led),
                    _tag_match(recipe.tags, a.genres) and not _excluded(recipe, a.genres))
            by_genre, allowed = verdict[a.genres]
            fits = allowed and (circled or by_genre or name in known)
        elif circled or name in known or not a.album:
            fits = True            # only on somebody else's album: that one's genres say
        elif recipe.led and not recipe.genres:
            fits = False
        else:
            # any year is an album's year, so without a genre or a tag to match they all fit
            fits = not (recipe.genres or recipe.tags) or any(
                _genre_match(g, recipe.genres) and _tag_match(recipe.tags, g) for g in lib.album_genres().get(a.id, ()))
        if fits:
            out.setdefault(name, []).append(a.id)
    return out


def _by_sound(database, recipe: Recipe) -> Dict[int, float]:
    """{track id: how close} of the library songs that sound like the recipe's.
    {} when none does, or nothing has been listened to yet"""
    if not recipe.sounds_like:
        return {}
    try:
        from core.analysis import sonic
        from core.radio.smart import SOUND_MIN, analyse_missing
        analyse_missing(database, recipe.sounds_like, wait_s=60)
        return {m['track_id']: m['score'] for m in sonic.match(
            database, dict.fromkeys(recipe.sounds_like, 1.0), limit=SOUND_POOL, per_artist=4)
            if m['score'] >= SOUND_MIN}
    except Exception as exc:  # noqa: BLE001 - their artists still make a mix
        logger.debug("no sound match for the recipe: %s", exc)
        return {}


def library_pool(database, recipe: Recipe, profile_id: int, circle: Sequence[str],
                 rng: random.Random, avoid_titles: Optional[set] = None,
                 only_artists: Optional[set] = None, *, lib: Optional[Library] = None,
                 past: Optional[Past] = None, skip_artist=lambda name: False,
                 need: Optional[int] = None, known: FrozenSet[str] = frozenset()) -> List[Dict[str, Any]]:
    """Owned tracks by the seeds' circle and/or in the genres, in the years,
    one per artist: their most played that hasn't been in a mix lately. With
    ``sounds_like`` the closest sounding songs that pass the filters instead
    (until soulsync has listened to them, those songs' artists and theirs).
    ``need`` stops the reading once that many artists have a song."""
    from core.metadata import normalize_image_url
    lib = lib or Library(database, profile_id, tempo=_wants_tempo(recipe))
    past = past or Past()
    in_circle, luck = set(circle), _luck(rng)
    seeds = {_norm(s) for s in (*recipe.seeds, *recipe.related_artists)}
    place = {a: i * (0.5 + luck(a)) for i, a in enumerate(circle)}

    def turn(name: str) -> tuple:
        """seeds first, then their circle, then the genre's: the closest
        first, give or take, and whoever was in the last mix after the rest"""
        tier = 0 if name in seeds else 1 if name in in_circle else 2
        return tier, tier > 0 and past.had(name), place[name] if tier < 2 else luck(name)

    def pick(name: str, rows: List[Dict[str, Any]], close: Dict[int, float]) -> Optional[Dict[str, Any]]:
        mine = [r for r in rows if not avoid_titles or _norm(r['title']) not in avoid_titles]
        mine = [r for r in mine if not past.has(name, r['title'])] or mine
        if not mine:
            return None
        if close:
            best = max(mine, key=lambda r: close[int(r['id'])])
        elif recipe.deep_cuts and len(mine) > 1:
            # not the one you always play: the least played, past the top
            rest = sorted(mine, key=lambda r: -r['plays'])[1:]
            best = min(rest, key=lambda r: (r['plays'], another_take(r), r.get('known') or 0, luck(r['id'])))
        elif any(r['plays'] for r in mine):
            best = max(mine, key=lambda r: (r['plays'], not another_take(r), luck(r['id'])))
        else:
            # never played: one of the songs everybody else plays
            songs = [r for r in mine if not another_take(r)] or mine
            known = sorted((r for r in songs if r.get('known')), key=lambda r: -r['known'])[:BEST_KNOWN]
            best = max(known or songs, key=lambda r: luck(r['id']))
        cover = normalize_image_url(best['cover']) if best['cover'] else None
        return {'name': best['title'], 'artists': [{'name': best['artist']}],
                'album': {'name': best['album'] or '', 'images': [{'url': cover}] if cover else []},
                'duration_ms': int(best['duration'] or 0), 'owned': True, 'library_track_id': int(best['id']),
                **({'by_sound': round(close[int(best['id'])], 2)} if close else {})}

    def another_take(r: Dict[str, Any]) -> bool:
        return is_second_choice(r['title'] or '', r['album'] or '', int(r['duration'] or 0))

    def grouped(rows: List[Dict[str, Any]], names=None) -> Dict[str, List[Dict[str, Any]]]:
        by: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            name = _norm(r['artist'])
            if (names is None or name in names) and not skip_artist(name) and _row_fits(
                    recipe, r, in_circle, names is None, known):
                by.setdefault(name, []).append(r)
        return by

    out: List[Dict[str, Any]] = []
    close = _by_sound(database, recipe)
    if close:
        by = grouped(lib.by_ids(close))
        if only_artists is not None:
            by = {n: rows for n, rows in by.items() if n in only_artists}
        # by how close they are, not by who: that's what was asked
        for name in sorted(by, key=lambda n: (past.had(n), -max(close[int(r['id'])] for r in by[n]))):
            song = pick(name, by[name], close)
            if song:
                out.append(song)
        return out
    fits = _artists_that_fit(recipe, lib, in_circle, only_artists, known)
    order = sorted((n for n in fits if not skip_artist(n)), key=turn)
    step = _ARTISTS_AT_ONCE if need is None else min(_ARTISTS_AT_ONCE, max(40, need + need // 4))
    for at in range(0, len(order), step):
        names = order[at:at + step]
        by = grouped(lib.by_artists(i for n in names for i in fits[n]), set(names))
        out += [song for song in (pick(n, by[n], {}) for n in names if n in by) if song]
        if need is not None and len(out) >= need:
            break
    return out


def _wants_tempo(recipe: Recipe) -> bool:
    return recipe.bpm_from is not None or recipe.bpm_to is not None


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
    # whose id that is, so it isn't searched for by name later
    if not track.get('source') and track['id'] and r.get('source') and str(
            r.get(f"{r['source']}_track_id") or '') == str(track['id']):
        track['source'] = r['source']
    track['owned'] = False
    return track


def _song_order(recipe: Recipe, past: Past, luck: Callable[[Any], float],
                name: str, songs: List[Dict[str, Any]], title: str) -> List[Dict[str, Any]]:
    """an artist's songs, the one to use first: one of their better known, or
    of their least known for deep cuts. a live take or a remix comes after
    the songs, and one you've had lately last"""
    def popularity(s) -> int:
        return s.get('popularity') or 0

    def another_take(s) -> bool:
        album = s.get('album_name') or (s['album'].get('name') if isinstance(s.get('album'), dict) else '')
        return is_second_choice(s[title] or '', album or '', int(s.get('duration_ms') or 0))
    if recipe.deep_cuts:
        songs = sorted(songs, key=lambda s: (popularity(s), luck(f"{name}|{s[title]}")))
    else:
        songs = sorted(songs, key=lambda s: -popularity(s))
        better = max(3, min(10, len(songs) // 2))
        songs = sorted(songs[:better], key=lambda s: luck(f"{name}|{s[title]}")) + songs[better:]
    return sorted(songs, key=lambda s: (past.has(name, s[title]), another_take(s)))


def _read_pool(pool: Pool, recipe: Recipe, order: Sequence[str], spelled: Dict[str, List[str]],
               fits: Callable[[Dict[str, Any]], bool], blocked, need: Optional[int],
               fresh: Callable[[Dict[str, Any]], bool]) -> Dict[str, List[Dict[str, Any]]]:
    """{artist: their songs that fit}, artist by artist in ``order``, until
    ``need`` of them have one you haven't had lately"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    step = _ARTISTS_AT_ONCE if need is None else min(_ARTISTS_AT_ONCE, max(40, need))
    for at in range(0, len(order), step):
        names = order[at:at + step]
        if blocked is not None:
            blocked.prime(names)
            names = [n for n in names if not blocked.blocks_genre({'artist_name': n})]
        for r in pool.by_artists(s for n in names for s in spelled[n]):
            if fits(r) and _in_years(r['release_date'], recipe):
                out.setdefault(_norm(r['artist_name']), []).append(r)
        if need is not None and sum(1 for songs in out.values() if any(map(fresh, songs))) >= need:
            break
    return out


def discovery_pool(database, recipe: Recipe, circle: Sequence[str], owned: set, pool: Pool,
                   rng: random.Random, past: Optional[Past] = None, *, known: FrozenSet[str] = frozenset(),
                   skip_artist=lambda name: False, blocked=None, need: Optional[int] = None,
                   until: Optional[float] = None) -> List[Dict[str, Any]]:
    """Songs you don't have by the artists around the seeds and/or in the
    genres or tags. The seeds' artists lead, the closest first, give or take;
    whoever was in the last mix comes after the others, and a song you've had
    after all of them. Too few of those artists in the pool, and the best
    known songs of the missing ones are asked for."""
    if _wants_tempo(recipe):
        return []              # nobody has listened to these: how fast they are isn't known
    in_circle, past, luck = set(circle), past or Past(), _luck(rng)
    place = {a: i * (0.5 + luck(a)) for i, a in enumerate(circle)}

    def wanted(name: str, genres: Any) -> bool:
        return (((recipe.led and name in in_circle)
                 or bool(recipe.genres) and _in_genres(recipe, name, genres, known)
                 or bool(recipe.tags) and _tag_match(recipe.tags, genres))
                and _tag_match(recipe.tags, genres) and not _excluded(recipe, genres))

    spelled: Dict[str, List[str]] = {}
    popular: Dict[str, int] = {}
    here = set()
    for a in pool.artists():
        name = _norm(a.name)
        here.add(name)
        if name and name not in owned and not skip_artist(name) and any(wanted(name, g) for g in a.genres):
            spelled.setdefault(name, []).append(a.name)
            popular[name] = max(popular.get(name, 0), a.popularity)

    def turn(name: str) -> tuple:
        if name in in_circle:
            return 0, past.had(name), place[name]
        # deep cuts: the lesser known artists first, give or take
        return 1, past.had(name), (popular.get(name, 0) if recipe.deep_cuts else 1) * (0.5 + luck(name))

    order = sorted(spelled, key=turn)
    songs = _read_pool(pool, recipe, order, spelled,
                       lambda r: wanted(_norm(r['artist_name']), r['artist_genres']), blocked, need,
                       lambda r: not past.has(r['artist_name'], r['track_name']))
    best = {n: _song_order(recipe, past, luck, n, rows, 'track_name')[:SONGS_EACH] for n, rows in songs.items()}
    asked = {} if need is None or recipe.year_from or recipe.year_to else _ask_for(
        database, recipe, [n for n in (*circle, *sorted(known, key=luck))
                           if n not in here and n not in owned and not skip_artist(n)],
        min(need, ASK_AT_MOST) - sum(1 for n in best if not recipe.led or n in in_circle), wanted, blocked, until)
    for n, tracks in asked.items():
        best[n] = _song_order(recipe, past, luck, n, tracks, 'name')[:SONGS_EACH]
    full = {int(r['id']): r for r in pool.with_data([r for n in best if n not in asked for r in best[n]])}

    out = []
    for n in sorted(best, key=turn):
        out += [dict(s, owned=False) if n in asked else _pool_track(full[int(s['id'])]) for s in best[n]]
    out.sort(key=lambda t: past.has(_artist_of(t), t.get('name')))
    return out


def _ask_for(database, recipe: Recipe, names: List[str], short: int, wanted: Callable[[str, Any], bool],
             blocked, until: Optional[float]) -> Dict[str, List[Dict[str, Any]]]:
    """{artist: their best known songs} for the first ``short`` of these
    artists that may be in the mix"""
    if short <= 0 or not names:
        return {}
    names = names[:4 * short]
    from core.discovery.genre_blocks import artist_genres
    try:
        genres = artist_genres(database, names) if recipe.tags or recipe.exclude_tags else {}
    except Exception as exc:  # noqa: BLE001 - then nothing is known of them
        logger.debug("artist genres unavailable: %s", exc)
        genres = {}
    if blocked is not None:
        blocked.prime(names)
        names = [n for n in names if not blocked.blocks_genre({'artist_name': n})]
    names = [n for n in names if wanted(n, sorted(genres.get(n, ())))]
    return recipe_circle.best_known(names[:short], until)


def trending_pool(recipe: Recipe, owned: set, pool: Pool, circle: Sequence[str] = (),
                  past: Optional[Past] = None, *, known: FrozenSet[str] = frozenset(),
                  skip_artist=lambda name: False, blocked=None, need: Optional[int] = None) -> List[Dict[str, Any]]:
    """The pool's most popular tracks in the genres and years, whoever
    brought them in. A recipe with no genres or tags has nothing to be
    popular IN but its seeds, so there it's the most popular of the seeds'
    circle. The ones you've had lately come after the others."""
    if _wants_tempo(recipe):
        return []
    in_circle, past = set(circle), past or Past()

    def wanted(name: str, genres: Any) -> bool:
        if not _tag_match(recipe.tags, genres) or _excluded(recipe, genres):
            return False
        if recipe.genres:
            return _in_genres(recipe, name, genres, known)
        return bool(recipe.tags) or name in in_circle

    spelled: Dict[str, List[str]] = {}
    popular: Dict[str, int] = {}
    for a in pool.artists():
        name = _norm(a.name)
        if name and name not in owned and not skip_artist(name) and any(wanted(name, g) for g in a.genres):
            spelled.setdefault(name, []).append(a.name)
            popular[name] = max(popular.get(name, 0), a.popularity)
    songs = _read_pool(pool, recipe, sorted(spelled, key=lambda n: -popular[n]), spelled,
                       lambda r: wanted(_norm(r['artist_name']), r['artist_genres']), blocked, need,
                       lambda r: not past.has(r['artist_name'], r['track_name']))

    def rank(r) -> tuple:
        return past.has(r['artist_name'], r['track_name']), -(r.get('popularity') or 0)
    best = [r for rows in songs.values() for r in sorted(rows, key=rank)[:SONGS_EACH]]
    return [_pool_track(r) for r in pool.with_data(sorted(best, key=rank))]


def _fits_recipe(recipe: Recipe, artist: str, genres: Any, circle: Sequence[str],
                 known: FrozenSet[str] = frozenset()) -> bool:
    """the recipe's own rule for a candidate: its circle, or its genres or
    tags (a recipe with none of them takes anything), never an excluded genre"""
    if _excluded(recipe, genres):
        return False
    if not (recipe.led or recipe.genres or recipe.tags):
        return True
    if recipe.led and _norm(artist) in set(circle):
        return True
    if recipe.genres and _in_genres(recipe, _norm(artist), genres, known):
        return _tag_match(recipe.tags, genres)
    return bool(recipe.tags) and _tag_match(recipe.tags, genres) and not recipe.genres


def new_releases_pool(recipe: Recipe, owned: set, pool: Pool, circle: Sequence[str],
                      today: Optional[str] = None, lib: Optional[Library] = None,
                      past: Optional[Past] = None, known: FrozenSet[str] = frozenset()) -> List[Dict[str, Any]]:
    """songs out in the last 60 days that fit the recipe, newest first, the
    ones you haven't had yet before the ones you have, and an artist's new
    song before their new live take of an old one: the discovery pool's,
    and the new albums of yours (your own artists' new music is what a
    release radar is for)"""
    from datetime import date as _date
    from core.metadata import normalize_image_url
    cutoff = ((_date.fromisoformat(today) if today else _local_day(_now()))
              - timedelta(days=NEW_RELEASE_DAYS)).isoformat()
    in_circle, past = set(circle), past or Past()
    # an owned artist counts when the recipe is about them (the circle); the
    # pool's copy of something you own would only be a repeat otherwise
    found = [] if _wants_tempo(recipe) else [
        r for r in pool.out_since(cutoff)
        if (_norm(r['artist_name']) not in owned or _norm(r['artist_name']) in in_circle)
        and _fits_recipe(recipe, r['artist_name'], r['artist_genres'], circle, known)]
    fit = [(str(r['release_date'])[:10], _pool_track(r)) for r in pool.with_data(found)]
    for r in lib.out_since(cutoff) if lib is not None else ():
        day = str(r.get('release_date') or '')[:10]
        if day < cutoff or not _fits_recipe(recipe, r['artist'], _genres_of(r), circle, known) \
                or not _in_tempo(r.get('bpm'), recipe):
            continue
        cover = normalize_image_url(r['cover']) if r.get('cover') else None
        fit.append((day, {'name': r['title'], 'artists': [{'name': r['artist']}],
                          'album': {'name': r['album'] or '', 'images': [{'url': cover}] if cover else []},
                          'duration_ms': int(r['duration'] or 0), 'owned': True, 'library_track_id': int(r['id'])}))
    by: Dict[str, List[Tuple[tuple, str, Dict[str, Any]]]] = {}
    for day, t in sorted(fit, key=lambda x: x[0], reverse=True):
        who = _artist_of(t)
        behind = (past.has(who, t.get('name')), is_second_choice(
            t.get('name') or '', (t.get('album') or {}).get('name') or '', int(t.get('duration_ms') or 0)))
        by.setdefault(_norm(who), []).append((behind, day, t))
    # the newest first, by the song each artist is in with
    lead = sorted((sorted(songs, key=lambda s: s[0]) for songs in by.values()), key=lambda s: s[0][1], reverse=True)
    lead.sort(key=lambda s: s[0][0][0])
    return [t for songs in lead for _behind, _day, t in songs[:SONGS_EACH]]


def recent_pool(database, recipe: Recipe, profile_id: int, circle: Sequence[str],
                rng: random.Random, *, lib: Optional[Library] = None, past: Optional[Past] = None,
                skip_artist=lambda name: False, known: FrozenSet[str] = frozenset(),
                need: Optional[int] = None) -> List[Dict[str, Any]]:
    """the artists you've played in the last 30 days, a song of theirs you
    own and haven't played lately: familiar, not a repeat"""
    from core.listening_scope import listening_owner, owner_clause
    scope = owner_clause(listening_owner(database, profile_id), 'lh')
    since = (_now() - timedelta(days=RECENT_DAYS)).strftime('%Y-%m-%d %H:%M:%S')
    with database._get_connection() as conn:
        cur = conn.cursor()
        from core.personalized.left_out import plays_from
        cur.execute(f"SELECT lh.lib2_track_id, COUNT(*) FROM {plays_from(conn)} lh "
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
                        avoid_titles=played_titles, only_artists=artists, lib=lib, past=past,
                        skip_artist=skip_artist, known=known, need=need)


def charts_pool(database, recipe: Recipe, profile_id: int, circle: Sequence[str],
                known: FrozenSet[str] = frozenset()) -> List[Dict[str, Any]]:
    """your country's song chart (core/discovery/charts), in chart order,
    the songs that fit the recipe"""
    if _wants_tempo(recipe):
        return []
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
        if not _fits_recipe(recipe, r['artist'], g, circle, known):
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


def _build_variant(database, variant: Recipe, profile_id: int, who: Around, lib: Library, pool: Pool,
                   rng: random.Random, skip_artist, blocked=None, past: Optional[Past] = None,
                   until: Optional[float] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """One generation attempt under one filter variant: pools in, mix and
    reserve out. The circle and the skip rules don't change between
    broadenings — only the filters do."""
    circle, owned, known = who.circle, who.owned, who.known
    # twice the length: other sources and the season take some of them
    limits = {'skip_artist': skip_artist, 'known': known, 'need': 2 * variant.length + variant.reserve_size}
    # a source is read only when the recipe gives it a share
    pools = {
        'library': lambda: library_pool(database, variant, profile_id, circle, rng, lib=lib, past=past, **limits),
        'discovery': lambda: discovery_pool(database, variant, circle, owned, pool, rng, past, blocked=blocked,
                                            until=until, **limits),
        'trending': lambda: trending_pool(variant, owned, pool, circle, past, blocked=blocked, **limits),
        'new_releases': lambda: new_releases_pool(variant, owned, pool, circle, lib=lib, past=past, known=known),
        'recent': lambda: recent_pool(database, variant, profile_id, circle, rng, lib=lib, past=past, **limits),
        'charts': lambda: charts_pool(database, variant, profile_id, circle, known),
    }
    pools = {k: read() for k, read in pools.items() if variant.mix.get(k, 0) > 0}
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
             seed: Optional[str] = None, past: Optional[Past] = None,
             patience: float = recipe_circle.PATIENT) -> Dict[str, Any]:
    from core.discovery.blocked import BlockedArtists
    from core.discovery.explain import explanation
    from core.discovery.feedback import Taste

    seed = seed or f"{_local_day(_now()).isoformat()}:{profile_id}:{recipe_id}"
    past = past or Past()
    lib = Library(database, profile_id, tempo=_wants_tempo(recipe))
    blocked = BlockedArtists.load(database, profile_id)
    taste = Taste.load(database, profile_id)
    pool = Pool(database, profile_id)
    until = time.monotonic() + patience
    who = _around(database, recipe, lib, pool, until)
    # a similar artist of a blocked genre stays out of the circle; a seed you
    # picked and an artist you own stay in (a genre block shapes suggestions)
    from_sound = _sound_artists(database, recipe)
    picked = {_norm(s) for s in (*recipe.seeds, *from_sound)}
    blocked.prime(who.circle)
    who = who._replace(circle=[a for a in who.circle if not blocked.blocks_name(a) and (
        a in picked or a in who.owned or not blocked.blocks_genre({'artist_name': a}))])
    skip_artist = lambda a: blocked.blocks_name(a) or taste.artist_factor(a) < 1.0  # noqa: E731

    def build(variant: Recipe):
        # the same draw for every attempt: relaxing a filter adds songs, it
        # doesn't deal again
        return _build_variant(database, variant, profile_id, who, lib, pool, random.Random(seed),
                              skip_artist, blocked, past, until)

    # progressively broaden when the filters leave the mix empty: widen the
    # years, drop the tags, drop the genres. a stage can also narrow — with
    # seeds, the genre filter was widening beyond the circle — so the mix
    # served is the fullest one found, and broadened names the relaxations
    # that produced it
    broadened: List[str] = []
    variant = recipe
    tracks, reserve = build(variant)
    best, best_reserve, best_broadened = tracks, reserve, []
    for stage, relax in _BROADENINGS:
        if best:
            break
        relaxed = relax(variant)
        if relaxed == variant:      # e.g. widening an unbounded year range
            continue
        variant = relaxed
        broadened.append(stage)
        tracks, reserve = build(variant)
        if len(tracks) > len(best):
            best, best_reserve, best_broadened = tracks, reserve, list(broadened)
    tracks, reserve, broadened = best, best_reserve, best_broadened

    spelled = {_norm(s): s for s in (*recipe.seeds, *recipe.related_artists, *from_sound)}
    for t in (*tracks, *reserve):
        t['why'] = _why(t, who.because, spelled)

    kind = 'listened' if recipe.led else 'genre'
    used = [s for s in SOURCES if s in recipe.mix]
    counts = {s: sum(1 for t in tracks if t.get('mix_source') == s) for s in used}
    total = sum(counts.values())
    why = explanation(kind, recipe.seeds or recipe.related_artists or from_sound or recipe.genres, None,
                      source_mix={s: counts[s] / total for s in used} if total else None)
    blocked_fp, taste_fp = blocked.fingerprint(), taste.fingerprint()
    return {
        'recipe_id': recipe_id, 'name': recipe.name, 'recipe': recipe.to_dict(),
        'tracks': tracks, 'reserve': reserve, 'explanation': why,
        'counts': counts, 'broadened': broadened,
        'generated_at': _now().isoformat(timespec='seconds'),
        'blocked': blocked_fp, 'taste': taste_fp, 'v': PAYLOAD_VERSION,
        'seed': seed, 'past': past.to_dict(),
    }


def _why(track: Dict[str, Any], because: Dict[str, recipe_circle.Near],
         spelled: Dict[str, str]) -> Dict[str, str]:
    """what put this song in the mix, for the line under it"""
    source, who = track.get('mix_source'), _norm(_artist_of(track))
    if source in ('charts', 'new_releases', 'recent'):
        return {'kind': source}
    if track.get('by_sound'):
        return {'kind': 'sound'}
    if who in spelled:
        return {'kind': 'seed'}
    if who in because:
        seed = because[who].seed
        return {'kind': 'similar' if because[who].near else 'further', 'to': spelled.get(seed, seed)}
    return {'kind': source or 'library'}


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
    return is_due(payload, recipe_row, now)


def is_due(payload: Dict[str, Any], recipe_row: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    """has its schedule come round? then the next mix is a new one"""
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
    due = last_due(now or _now(), shape.get('schedule'), shape.get('weekdays'), shape.get('hour'))
    if due is not None:
        return built < due
    if every == SCHEDULES['daily']:
        return _local_day(now or _now()) != _local_day(built)
    return age >= every


def last_due(now: datetime, schedule: Any, weekdays: Any, hour: Any) -> Optional[datetime]:
    """the latest moment a set day/hour schedule renewed at, by the server's
    clock: daily at ``hour``, weekly on each of ``weekdays`` (at ``hour``, else 6am).
    None when the schedule sets neither (renewal works as it always did).
    worked out in plain local time, then given that date's own offset, so a
    daylight saving change never moves it an hour"""
    if schedule == 'daily' and hour is not None:
        local = now.astimezone().replace(tzinfo=None)
        at = local.replace(hour=int(hour), minute=0, second=0, microsecond=0)
        if at > local:
            at -= timedelta(days=1)
        return _localise(at)
    if schedule == 'weekly' and weekdays:
        local = now.astimezone().replace(tzinfo=None)
        at = local.replace(hour=int(hour) if hour is not None else 6, minute=0, second=0, microsecond=0)
        if at > local:
            at -= timedelta(days=1)
        # the last of its days up to then
        return _localise(at - timedelta(days=min((at.weekday() - int(d)) % 7 for d in weekdays)))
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


def get_or_build(database, profile_id: int, recipe_id: int, force: bool = False,
                 seed: Optional[str] = None, patience: float = recipe_circle.PATIENT) -> Optional[Dict[str, Any]]:
    """The mix as it stands: renewed when its schedule says so (or the recipe,
    the blocks or the feedback changed), failing tracks swapped for reserve.
    ``seed`` builds it the way its preview was."""
    from core.personalized.recipe_playlist import renewed
    row = get_recipe(database, profile_id, recipe_id)
    if not row:
        return None
    recipe = Recipe.from_dict(row['recipe'])
    payload = stored(database, profile_id, recipe_id)
    redrawn = bool(seed) and isinstance(payload, dict) and payload.get('seed') != seed
    if force or redrawn or is_stale(payload, row, _fingerprints(database, profile_id)):
        kept = payload if isinstance(payload, dict) and payload.get('v') == PAYLOAD_VERSION else None
        if force or kept is None or is_due(kept, row):
            seed, past = _now().isoformat() if force else seed, Past.after(kept)
        else:
            # a block, a thumbs down or an edit isn't a new mix: it stays as
            # it was but for what that changes
            seed, past = seed or kept.get('seed'), Past.of(kept)
        payload = generate(database, profile_id, recipe_id, recipe, seed=seed, past=past, patience=patience)
        _store(database, profile_id, recipe_id, payload)
        renewed(database, profile_id, recipe_id, payload)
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
            renewed(database, profile_id, recipe_id, payload)
    return payload


def preview(database, profile_id: int, recipe: Recipe, recipe_id: Optional[int] = None,
            seed: Optional[str] = None) -> Dict[str, Any]:
    """the mix this recipe would make, without keeping any of it. editing one,
    it's what saving gives: its own songs but for what the edit changes"""
    kept = stored(database, profile_id, recipe_id) if recipe_id and get_recipe(
        database, profile_id, recipe_id) else None
    if isinstance(kept, dict) and kept.get('seed'):
        return generate(database, profile_id, recipe_id, recipe, seed=seed or kept['seed'], past=Past.of(kept),
                        patience=recipe_circle.SECONDS)
    return generate(database, profile_id, recipe_id or 0, recipe, seed=seed, patience=recipe_circle.SECONDS)


# a saved recipe is built on its own thread: a big library takes longer than
# the browser waits, and a save that looked failed was saved again as a copy.
# a quick build still answers with its songs
BUILD_WAIT = 4.0
_builds: Dict[Tuple[int, int], threading.Thread] = {}
_builds_lock = threading.Lock()
_build_slots = threading.Semaphore(2)


def build_soon(database, profile_id: int, recipe_id: int, seed: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """build a recipe, waiting BUILD_WAIT for it. None when it isn't done yet
    (is_building says so until it is) or couldn't be built"""
    thread, built = _start_build(database, profile_id, recipe_id, seed)
    thread.join(BUILD_WAIT)
    return built[0] if built else None


def current(database, profile_id: int, rows: Sequence[Dict[str, Any]]) -> Dict[int, Optional[Dict[str, Any]]]:
    """{recipe id: its mix as it stands}. the ones whose time has come are
    built side by side, and a slow one shows what it had until it's done:
    opening the page never waits for more than BUILD_WAIT, however many"""
    out: Dict[int, Optional[Dict[str, Any]]] = {}
    building = {}
    fingerprints = _fingerprints(database, profile_id)
    for row in rows:
        rid = int(row['id'])
        out[rid] = stored(database, profile_id, rid)
        try:
            if is_building(profile_id, rid):
                continue
            if is_stale(out[rid], row, fingerprints):
                building[rid] = _start_build(database, profile_id, rid)
            else:
                out[rid] = get_or_build(database, profile_id, rid)
        except Exception as exc:  # noqa: BLE001 - one bad recipe never hides the rest
            logger.warning("recipe %s failed to build: %s", rid, exc)
    until = time.monotonic() + BUILD_WAIT
    for rid, (thread, built) in building.items():
        thread.join(max(0.0, until - time.monotonic()))
        if built:
            out[rid] = built[0]
    return out


def _start_build(database, profile_id: int, recipe_id: int,
                 seed: Optional[str] = None) -> Tuple[threading.Thread, List[Optional[Dict[str, Any]]]]:
    from core.library_scope import carrying_scope
    key = (int(profile_id), int(recipe_id))
    built: List[Optional[Dict[str, Any]]] = []

    def run():
        try:
            with _build_slots:
                built.append(get_or_build(database, profile_id, recipe_id, seed=seed))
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
    return thread, built


def is_building(profile_id: int, recipe_id: int) -> bool:
    with _builds_lock:
        return (int(profile_id), int(recipe_id)) in _builds


def _store(database, profile_id: int, recipe_id: int, payload: Dict[str, Any]) -> None:
    try:
        database.save_curated_playlist(_key(recipe_id), payload, profile_id)
    except Exception as exc:  # noqa: BLE001 - served fresh, stored next time
        logger.warning("recipe mix save failed: %s", exc)


def keep(database, profile_id: int, recipe_id: int, name: Optional[str] = None) -> Optional[int]:
    """Freeze the current generation into a normal playlist. (one that renews
    with the recipe is core/personalized/recipe_playlist)"""
    from core.personalized.recipe_playlist import as_rows
    payload = get_or_build(database, profile_id, recipe_id)
    if not payload or not payload.get('tracks'):
        return None
    day = str(payload.get('generated_at') or '')[:10]
    title = (name or '').strip() or f"{payload.get('name')} ({day})"
    return database.mirror_playlist(
        source='soulsync_mix', source_playlist_id=f"recipe-{recipe_id}-{payload.get('generated_at')}",
        name=title, tracks=as_rows(payload['tracks']), profile_id=profile_id,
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
        region = C.profile_region(database, profile_id)
        country = 'the world' if region == C.WORLD else C.COUNTRIES.get(region, 'your country')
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
