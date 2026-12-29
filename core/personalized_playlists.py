#!/usr/bin/env python3

"""
Personalized Playlists Service - Creates Spotify-quality personalized playlists
from user's library and discovery pool
"""

from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime, timedelta
from collections import Counter
import random
import json
import threading
from core.library2.provider_ids import external_id_sql
from utils.logging_config import get_logger

logger = get_logger("personalized_playlists")


# "Do I already own this?" against Library v2 (docs §50.4.4.17).
#
# Legacy compared three plain columns. lib2 promotes only Spotify to a column of
# its own and keeps every other provider in ``external_ids``, so two thirds of
# this test became a JSON lookup. Written inline it would run ``json_extract``
# over the whole track table once per discovery candidate — and this filter runs
# *before* the LIMIT, so on a large library that is the whole table many times
# over. ``AS MATERIALIZED`` pins it to one pass: the JSON is unpacked once into
# a narrow three-column table the NOT EXISTS then scans.
#
# Ownership requires an active physical file; provenance alone must not hide a
# missing/provider track from discovery. The column-name asymmetry survives on the
# discovery side: ``discovery_pool.deezer_track_id``, not ``deezer_id``.
_OWNED_PROVIDER_IDS_SQL = """
                    SELECT t.spotify_id AS spotify_id,
                           json_extract(t.external_ids, '$.itunes') AS itunes_id,
                           json_extract(t.external_ids, '$.deezer') AS deezer_id
                    FROM lib2_tracks t
                    WHERE EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id
                                  AND f.file_state='active' AND TRIM(f.path)<>'')
                      AND (t.spotify_id IS NOT NULL OR t.external_ids NOT IN ('', '{}'))"""

# the provider ids of every track you own, which every discover shelf leaves
# out. building them walked the whole catalogue (~4s on a big library).
#
# they used to be kept in temp tables "per pooled connection", refilled after
# five minutes. the pool drops a connection's temp tables when it is handed
# back (database/connection_pool.py), so nothing was ever kept: every shelf of
# every page load rebuilt them, 7-60s each on a busy 319k-track library, five
# shelves at once (Nov 13 2026). what is kept now is the answer, once per
# process: the ids of the pool rows you already own. a connection gets them
# as one small temp table (~30ms) and the shelves leave those rows out.
_OWNED_IDS_TTL = 300.0
# a new file still rebuilds them, but not more than once a minute: during a
# download run every file moved the stamp and every shelf paid a ~4s rebuild
_OWNED_IDS_MIN_AGE = 60.0
# both limits assume a build of a few seconds. on a 1.2M-file library it reads
# for 70-260s, and the discover warmer asks every 25 minutes, so every sweep
# paid for a whole new walk. an answer is now kept for this many times what it
# cost, up to two hours; a quick build keeps the limits above.
_OWNED_IDS_COST_FACTOR = 60.0
_OWNED_IDS_MAX_KEEP = 7200.0
# a build slower than this isn't paid by somebody opening a page: they get the
# answer there is while a new one is made behind them, and it's kept on disk,
# so the first page after a restart has one too (#2816: 48s for hidden gems)
_OWNED_IDS_SLOW_S = 3.0

# the three id lists, as the old per-connection filter read them. a pool row
# is owned when any of its three ids is in the matching list.
_OWNED_BY_PROVIDER_ID = """
        NOT ((discovery_pool.spotify_track_id IS NULL OR discovery_pool.spotify_track_id NOT IN (
                  SELECT v FROM temp.owned_spotify))
         AND (discovery_pool.itunes_track_id IS NULL OR discovery_pool.itunes_track_id NOT IN (
                  SELECT v FROM temp.owned_itunes))
         AND (discovery_pool.deezer_track_id IS NULL OR discovery_pool.deezer_track_id NOT IN (
                  SELECT v FROM temp.owned_deezer)))"""

_owned_pool_guard = threading.Lock()
_owned_pool_builds: Dict[str, threading.Lock] = {}
# database file -> (stamp, built at, ids of owned pool rows in order)
_owned_pool_cache: Dict[str, Tuple[Any, float, Tuple[int, ...]]] = {}
# database file -> seconds the kept answer took to build
_owned_pool_cost: Dict[str, float] = {}


def clear_owned_pool_cache() -> None:
    with _owned_pool_guard:
        _owned_pool_cache.clear()
        _owned_pool_cost.clear()


def recency_weighted_genres(top, recent, genres_by_name, recent_share: float = 2 / 3):
    """[(genres, weight)] for the genre taste: each artist's share of your
    plays ever and of your plays this month, blended about two thirds recent
    (as the artist seeds are). no recent plays: the lifetime shares alone"""
    def shares(rows):
        total = float(sum((r.get('play_count') or 0) for r in rows)) or 0.0
        return {(r.get('name') or '').strip().lower(): (r.get('play_count') or 0) / total
                for r in rows if total and r.get('name')}
    ever, month = shares(top or []), shares(recent or [])
    w_recent = recent_share if month else 0.0
    weight = {n: (1 - w_recent) * ever.get(n, 0.0) + w_recent * month.get(n, 0.0)
              for n in set(ever) | set(month)}
    return [(genres_by_name.get(n, []), w) for n, w in weight.items() if w > 0]


def _owned_pool_stamp(conn) -> tuple:
    """Moves when a file is added or the pool gains rows."""
    return (conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0],
            conn.execute("SELECT MAX(id) FROM discovery_pool").fetchone()[0])


# a pool row's id, the index that finds the library track carrying it, and what
# that index is built on
_OWNED_LOOKUPS = (
    ('spotify_track_id', 'idx_lib2_tracks_spotify', 't.spotify_id'),
    ('itunes_track_id', 'idx_lib2_tracks_ext_itunes', external_id_sql('t.external_ids', 'itunes')),
    ('deezer_track_id', 'idx_lib2_tracks_ext_deezer', external_id_sql('t.external_ids', 'deezer')),
)


def _build_owned_pool_ids(conn) -> Tuple[int, ...]:
    """The ids of the discovery pool rows whose track is already owned.

    asked from the pool's side: each pool id is looked up in the index the
    library keeps for it. unpacking the ids of all 310k owned tracks first took
    6s of cpu, 17s from a cold disk, for the same answer this has in 1s"""
    import sqlite3
    owned: set = set()
    try:
        for column, index, expression in _OWNED_LOOKUPS:
            # TRIM: a bare text column would turn the expression index off.
            # INDEXED BY: without its index this reads the library once per
            # pool row, so that has to fail here instead. one json row, not a
            # row a track (#2816)
            packed = conn.execute(f"""
                SELECT json_group_array(p.id) FROM discovery_pool p
                 WHERE p.{column} IS NOT NULL
                   AND EXISTS (SELECT 1 FROM lib2_tracks t INDEXED BY {index}
                                WHERE {expression} = TRIM(p.{column})
                                  AND EXISTS (SELECT 1 FROM lib2_track_files f
                                               WHERE f.track_id = t.id AND f.file_state = 'active'
                                                 AND TRIM(f.path) <> ''))""").fetchone()[0]
            owned.update(json.loads(packed))
    except sqlite3.OperationalError as e:
        logger.debug("owned pool ids: an id index is missing, reading every track: %s", e)
        return _build_owned_pool_ids_by_reading_all(conn)
    return tuple(sorted(owned))


def _build_owned_pool_ids_by_reading_all(conn) -> Tuple[int, ...]:
    """the same for a library whose id indexes aren't there (yet)"""
    names = ('owned_spotify', 'owned_itunes', 'owned_deezer')
    try:
        conn.execute("DROP TABLE IF EXISTS temp.owned_all")
        conn.execute(f"CREATE TEMP TABLE owned_all AS {_OWNED_PROVIDER_IDS_SQL}")
        for name, column in zip(names, ('spotify_id', 'itunes_id', 'deezer_id'), strict=True):
            conn.execute(f"CREATE TEMP TABLE IF NOT EXISTS {name} (v PRIMARY KEY) WITHOUT ROWID")
            conn.execute(f"DELETE FROM temp.{name}")
            # sorted: in-order inserts into the key's b-tree are ~3x cheaper
            # than the catalogue's own order (0.7s against 2.2s for ~700k ids)
            conn.execute(f"INSERT OR IGNORE INTO temp.{name} "
                         f"SELECT DISTINCT {column} FROM temp.owned_all "
                         f"WHERE {column} IS NOT NULL ORDER BY {column}")
        return tuple(int(row[0]) for row in conn.execute(
            f"SELECT discovery_pool.id FROM discovery_pool WHERE {_OWNED_BY_PROVIDER_ID} "
            f"ORDER BY discovery_pool.id"))
    finally:
        for name in ('owned_all',) + names:
            conn.execute(f"DROP TABLE IF EXISTS temp.{name}")


def _next_to(db_file: str):
    from types import SimpleNamespace
    return SimpleNamespace(database_path=db_file)


def _owned_ids_from_disk(db_file: str):
    """the answer from before a restart. used at once, and built again"""
    import time as _time
    from core.discovery import shelf_store
    kept = shelf_store.load(_next_to(db_file), "owned_pool", db_file)
    if not isinstance(kept, list) or len(kept) != 2:
        return None
    hit = (None, _time.monotonic() - _OWNED_IDS_MAX_KEEP - 1, tuple(int(i) for i in kept[1]))
    with _owned_pool_guard:
        _owned_pool_cost.setdefault(db_file, float(kept[0]))
        return _owned_pool_cache.setdefault(db_file, hit)


def _build_and_keep(conn, db_file: str, stamp: Any) -> Tuple[Any, float, Tuple[int, ...]]:
    import time as _time
    started = _time.monotonic()
    ids = _build_owned_pool_ids(conn)
    cost = _owned_pool_cost[db_file] = _time.monotonic() - started
    hit = _owned_pool_cache[db_file] = (stamp, _time.monotonic(), ids)
    if cost > _OWNED_IDS_SLOW_S:
        from core.discovery import shelf_store
        shelf_store.save(_next_to(db_file), "owned_pool", db_file, [cost, list(ids)])
    return hit


def _build_behind(db_file: str, building: threading.Lock) -> None:
    """a new answer on a connection of its own. one at a time"""
    def run() -> None:
        import sqlite3
        from contextlib import closing
        if not building.acquire(blocking=False):
            return
        try:
            with closing(sqlite3.connect(db_file, timeout=30)) as conn:
                _build_and_keep(conn, db_file, _owned_pool_stamp(conn))
        except Exception as e:  # noqa: BLE001 - the old answer stays, the next page asks again
            logger.debug("owned pool ids weren't rebuilt: %s", e)
        finally:
            building.release()
    if not building.locked():
        threading.Thread(target=run, name="owned-pool-ids", daemon=True).start()


def _owned_pool_ids(conn) -> Tuple[Any, Tuple[int, ...]]:
    """(build token, ids): from the process cache while it is fresh, else
    built once however many shelves ask at the same moment."""
    import time as _time
    db_file = str(conn.execute("PRAGMA database_list").fetchone()[2] or "")
    if not db_file:  # an in-memory database is its connection: nothing to share
        return object(), _build_owned_pool_ids(conn)
    stamp = _owned_pool_stamp(conn)

    def fresh(hit):
        age = _time.monotonic() - hit[1]
        earned = min(_OWNED_IDS_MAX_KEEP, _OWNED_IDS_COST_FACTOR * _owned_pool_cost.get(db_file, 0.0))
        return (age < max(_OWNED_IDS_TTL, earned)
                and (hit[0] == stamp or age < max(_OWNED_IDS_MIN_AGE, earned)))

    hit = _owned_pool_cache.get(db_file) or _owned_ids_from_disk(db_file)
    if hit is not None and fresh(hit):
        return hit[1], hit[2]
    with _owned_pool_guard:
        building = _owned_pool_builds.setdefault(db_file, threading.Lock())
    from core.discovery.warm_refresh import refreshing
    if hit is not None and _owned_pool_cost.get(db_file, 0.0) > _OWNED_IDS_SLOW_S and not refreshing():
        _build_behind(db_file, building)
        return hit[1], hit[2]
    # one build at a time. while it runs, a shelf that has an older answer
    # uses it; only the very first ask has to wait
    if not building.acquire(blocking=hit is None):
        return hit[1], hit[2]
    try:
        hit = _owned_pool_cache.get(db_file)
        if hit is not None and fresh(hit):
            return hit[1], hit[2]
        hit = _build_and_keep(conn, db_file, stamp)
        return hit[1], hit[2]
    finally:
        building.release()


def _ensure_owned_ids(conn) -> None:
    """Fill temp.owned_pool on this connection with the ids of the discovery
    pool rows the library already has."""
    token, ids = _owned_pool_ids(conn)
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS owned_pool (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS owned_pool_version (token)")
    current = conn.execute("SELECT token FROM temp.owned_pool_version").fetchone()
    if current is not None and current[0] == token:
        return  # a connection that was not handed back in between
    conn.execute("DELETE FROM temp.owned_pool")
    conn.executemany("INSERT OR IGNORE INTO temp.owned_pool VALUES (?)", ((i,) for i in ids))
    conn.execute("DELETE FROM temp.owned_pool_version")
    if isinstance(token, float):
        conn.execute("INSERT INTO temp.owned_pool_version VALUES (?)", (token,))


def _blocklist_profile() -> int:
    """Whose blocks apply: the request's profile, or the background override.
    Blocks are per profile, so one profile's block never thins another's mix."""
    try:
        from core.profile_context import get_current_profile_id
        return get_current_profile_id() or 1
    except Exception:  # noqa: BLE001 - no flask, no profile context
        return 1


# taste signals per (database, profile): they move with your listening, not by
# the minute, and discover builds a fresh service per request
_TASTE_TTL = 1800
_taste_signal_cache: Dict[Tuple[Any, int], Tuple[float, Any]] = {}


def rank_library_genres(rows) -> List[Tuple[str, int]]:
    """(genres_value, weight) rows -> [(genre, total_weight)], biggest first.

    genres_value is a json array or a comma list. names count case-blind so
    "House" and "house" are one genre, the first spelling seen is the label.
    """
    totals: Counter = Counter()
    labels: Dict[str, str] = {}
    for raw, weight in rows:
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
            names = parsed if isinstance(parsed, list) else [parsed]
        except (ValueError, TypeError):
            names = str(raw).split(',')
        for name in names:
            label = str(name or '').strip()
            if not label:
                continue
            key = label.lower()
            labels.setdefault(key, label)
            totals[key] += int(weight or 1)
    return [(labels[key], count) for key, count in totals.most_common()]


class PersonalizedPlaylistsService:
    """Service for generating personalized playlists from library and discovery pool"""

    # Genre consolidation mapping - maps specific Spotify genres to broad parent categories
    GENRE_MAPPING = {
        'Electronic/Dance': [
            'house', 'techno', 'trance', 'edm', 'electro', 'dubstep', 'drum and bass',
            'breakbeat', 'jungle', 'dnb', 'bass', 'garage', 'uk garage', 'future bass',
            'trap', 'hardstyle', 'hardcore', 'rave', 'dance', 'electronic', 'electronica',
            'synth', 'downtempo', 'chillwave', 'vaporwave', 'synthwave', 'idm', 'glitch'
        ],
        'Hip Hop/Rap': [
            'hip hop', 'rap', 'trap', 'drill', 'grime', 'boom bap', 'underground hip hop',
            'conscious hip hop', 'gangsta rap', 'southern hip hop', 'east coast', 'west coast',
            'crunk', 'hyphy', 'cloud rap', 'emo rap', 'mumble rap'
        ],
        'Rock': [
            'rock', 'alternative rock', 'indie rock', 'garage rock', 'post-punk', 'punk',
            'hard rock', 'psychedelic rock', 'progressive rock', 'art rock', 'glam rock',
            'blues rock', 'southern rock', 'surf rock', 'rockabilly', 'grunge', 'shoegaze',
            'noise rock', 'post-rock', 'math rock', 'emo', 'screamo'
        ],
        'Pop': [
            'pop', 'dance pop', 'electropop', 'synth pop', 'indie pop', 'chamber pop',
            'art pop', 'baroque pop', 'dream pop', 'power pop', 'bubblegum pop', 'k-pop',
            'j-pop', 'hyperpop', 'pop rock', 'teen pop'
        ],
        'R&B/Soul': [
            'r&b', 'soul', 'neo soul', 'contemporary r&b', 'alternative r&b', 'funk',
            'disco', 'motown', 'northern soul', 'quiet storm', 'new jack swing'
        ],
        'Jazz': [
            'jazz', 'bebop', 'cool jazz', 'hard bop', 'modal jazz', 'free jazz',
            'fusion', 'jazz fusion', 'smooth jazz', 'contemporary jazz', 'latin jazz',
            'afro-cuban jazz', 'swing', 'big band', 'ragtime', 'dixieland'
        ],
        'Classical': [
            'classical', 'baroque', 'romantic', 'contemporary classical', 'minimalism',
            'opera', 'orchestral', 'chamber music', 'choral', 'renaissance', 'medieval'
        ],
        'Metal': [
            'metal', 'heavy metal', 'thrash metal', 'death metal', 'black metal',
            'doom metal', 'power metal', 'progressive metal', 'metalcore', 'deathcore',
            'djent', 'nu metal', 'industrial metal', 'symphonic metal', 'gothic metal'
        ],
        'Country': [
            'country', 'bluegrass', 'americana', 'outlaw country', 'country rock',
            'alt-country', 'contemporary country', 'traditional country', 'honky tonk',
            'western', 'nashville sound'
        ],
        'Folk/Indie': [
            'folk', 'indie folk', 'folk rock', 'freak folk', 'anti-folk', 'singer-songwriter',
            'acoustic', 'indie', 'lo-fi', 'bedroom pop', 'slowcore', 'sadcore'
        ],
        'Latin': [
            'latin', 'reggaeton', 'salsa', 'bachata', 'merengue', 'cumbia', 'banda',
            'regional mexican', 'mariachi', 'ranchera', 'corrido', 'latin pop',
            'latin trap', 'urbano latino', 'bossa nova', 'samba', 'tango'
        ],
        'Reggae/Dancehall': [
            'reggae', 'dancehall', 'dub', 'roots reggae', 'ska', 'rocksteady',
            'lovers rock', 'reggae fusion'
        ],
        'World': [
            'afrobeat', 'afropop', 'african', 'world', 'worldbeat', 'ethnic',
            'traditional', 'folk music', 'celtic', 'klezmer', 'flamenco', 'fado',
            'indian classical', 'raga', 'qawwali', 'k-indie', 'j-indie'
        ],
        'Alternative': [
            'alternative', 'experimental', 'avant-garde', 'noise', 'ambient',
            'industrial', 'new wave', 'no wave', 'gothic', 'darkwave', 'coldwave',
            'witch house', 'trip hop', 'downtempo'
        ],
        'Blues': [
            'blues', 'delta blues', 'chicago blues', 'electric blues', 'blues rock',
            'rhythm and blues', 'soul blues', 'gospel blues'
        ],
        'Funk/Disco': [
            'funk', 'disco', 'p-funk', 'boogie', 'electro-funk', 'g-funk'
        ]
    }

    def __init__(self, database, spotify_client=None):
        self.database = database
        self.spotify_client = spotify_client
        # every playlist this service draws is a fresh draw; tests seed it
        self.rng = random.Random()
        self._taste_cache: Dict[int, Tuple[Dict[str, float], Dict[str, float]]] = {}

    def _taste_signals(self) -> Tuple[Dict[str, float], Dict[str, float]]:
        """(genre profile, artist affinity) for the current profile, read once
        per service. fail-soft: no signals means every track weighs the same,
        which is the old random draw."""
        pid = _blocklist_profile()
        if pid in self._taste_cache:
            return self._taste_cache[pid]
        import time as _time
        shared_key = (getattr(self.database, 'database_path', None) or id(self.database), pid)
        hit = _taste_signal_cache.get(shared_key)
        if hit and hit[0] > _time.time():
            self._taste_cache[pid] = hit[1]
            return hit[1]
        from core.discovery.listening_recommendations import build_recency_weighted_seeds
        from core.personalized.daily_mixes import _seed_edges
        from core.personalized.taste_draw import artist_affinity
        genres = self.genre_taste_profile(pid)
        artists: Dict[str, float] = {}
        try:
            top = self.database.get_top_artists('all', 200, profile_id=pid, taste=True) or []
            recent = self.database.get_top_artists('30d', 200, profile_id=pid, taste=True) or []
            from core.discovery.favorite_seeds import favorite_artist_units
            seeds = build_recency_weighted_seeds(
                top, {a['name']: a.get('play_count', 0) for a in recent},
                favorites=favorite_artist_units(self.database, pid))
            similars, _owned = _seed_edges(
                self.database, [str(s['name']).strip().lower() for s in seeds], pid)
            artists = artist_affinity(seeds, similars)
        except Exception as e:  # noqa: BLE001 - the genre signal still works
            logger.debug(f"artist affinity read failed: {e}")
        self._taste_cache[pid] = (genres, artists)
        _taste_signal_cache[shared_key] = (_time.time() + _TASTE_TTL, (genres, artists))
        return genres, artists

    NEAR_ARTISTS = 800        # how many of your nearest artists seed the candidates

    def _candidates(self, *, source: str, fetch_limit: int, extra_where: str = "",
                    extra_params: tuple = (), extra_columns: tuple = ()) -> List[Dict]:
        """the pool slice a playlist draws from: about two thirds from the
        artists nearest what you play, a third from anywhere so a stranger can
        still turn up. a plain random slice of a 145k pool was three quarters
        strangers, and no weighting can make a playlist out of that.

        one pass over the pool for ids and a near flag, then only the chosen
        rows are loaded: every filter here reads whole pool rows (track json
        and all), so each extra pass is a full scan (~17s through wsl)."""
        from core.personalized.taste_draw import nearest
        columns = tuple(dict.fromkeys(('artist_genres',) + tuple(extra_columns)))
        _genres, artists = self._taste_signals()
        near_names = nearest(artists, self.NEAR_ARTISTS)
        profile = _blocklist_profile()
        near_sql = (f"LOWER(artist_name) IN ({','.join('?' * len(near_names))})"
                    if near_names else "0")
        try:
            with self.database._get_connection() as conn:
                _ensure_owned_ids(conn)
                # one row, not one per pool entry: sqlite3 takes the GIL back
                # for every row it hands to Python, and next to busy threads
                # each take waits for the switch interval. 15.5k (id, near)
                # rows took 185-370 s live, the same pairs as one JSON array
                # 25 ms. same pairs, same order (rng.sample depends on it)
                packed = conn.execute(
                    f"""SELECT json_group_array(json_array(id, {near_sql})) FROM discovery_pool
                        {self._POOL_WHERE}
                          {self._OWNED_CLAUSE}
                          {extra_where}""",
                    tuple(near_names) + (source, profile, profile) + tuple(extra_params),
                ).fetchone()
                ids = json.loads(packed[0]) if packed and packed[0] else []
        except Exception as e:
            logger.error(f"Error drawing pool candidates (source={source}): {e}")
            return []
        near = [r[0] for r in ids if r[1]]
        far = [r[0] for r in ids if not r[1]]
        take_near = min(len(near), fetch_limit * 2 // 3 if far else fetch_limit)
        chosen = self.rng.sample(near, take_near)
        chosen += self.rng.sample(far, min(len(far), fetch_limit - take_near))
        return self._rows_by_ids(chosen, source, columns)

    def _rows_by_ids(self, ids: List[Any], source: str, extra_columns: tuple = ()) -> List[Dict]:
        """pool rows by primary key, in the order asked"""
        if not ids:
            return []
        columns = self._STANDARD_DISCOVERY_COLUMNS + ('id',) + tuple(extra_columns)
        from database.packed_rows import packed_dicts
        by_id: Dict[Any, Dict] = {}
        with self.database._get_connection() as conn:
            for i in range(0, len(ids), 900):
                chunk = ids[i:i + 900]
                # one json row a chunk, not a row a track (#2816)
                for row in packed_dicts(
                        conn, f"SELECT {', '.join(columns)} FROM discovery_pool "
                              f"WHERE id IN ({','.join('?' * len(chunk))})", chunk):
                    by_id[row['id']] = self._build_track_dict(row, source)
        return [by_id[i] for i in ids if i in by_id]

    def _taste_ordered(self, tracks: List[Dict], boost=None,
                       genre_profile: Optional[Dict[str, float]] = None,
                       power: float = 2.0) -> List[Dict]:
        """the candidates as a taste-weighted draw, junk and duplicate versions
        out. boost(track) multiplies a kind's own lean in (popularity for
        popular picks). squared by default: in a pool that's mostly strangers
        a linear tilt still reads as random. shuffle passes 1, gentler."""
        from core.personalized.taste_draw import draw, taste_weight
        genres, artists = self._taste_signals()
        if genre_profile is not None:
            genres = genre_profile
        # what you asked for more or less of, the artist and the kind of music
        from core.discovery.feedback import Taste
        taste = Taste.load(self.database, _blocklist_profile())

        def weight(t):
            w = taste_weight(t, genres, artists) ** power
            if not taste.is_empty:
                w *= taste.artist_factor(t.get('artist_name'))
                w *= taste.genre_factor(t.get('_artist_genres_raw'), t.get('artist_name'))
            return w * boost(t) if boost else w
        return draw(tracks, weight, self.rng)

    def _get_active_source(self) -> str:
        """the music source the pool is read for: the one in use, or, when this
        profile's pool has nothing from that one, the one it was filled from.

        signed out of spotify you're on deezer until you sign in again, and a
        pool full of spotify songs showed nothing at all (#3061)."""
        from core.metadata_service import get_primary_source
        active = get_primary_source()
        try:
            with self.database._get_connection() as conn:
                row = conn.execute(
                    """SELECT source FROM discovery_pool WHERE profile_id = ?
                       GROUP BY source ORDER BY source = ? DESC, COUNT(*) DESC LIMIT 1""",
                    (_blocklist_profile(), active)).fetchone()
            return row[0] if row else active
        except Exception as e:  # noqa: BLE001 - the pool reads say what's wrong
            logger.debug(f"pool source check failed: {e}")
            return active

    def _get_popularity_thresholds(self, source: str) -> Tuple[Optional[int], Optional[int]]:
        """Return (popular_min, hidden_max) thresholds for the given source.

        Either value can be None to skip that filter for that source.

        - Spotify: 60 / 40 (the existing 0-100 popularity scale)
        - Deezer:  60 / 50 (ALSO 0-100 — the discovery pool SYNTHESIZES deezer popularity to a
          0-100 score at scan time, capped at 100; it is NOT Deezer's raw rank. The old
          500000/100000 rank thresholds matched nothing, so Popular Picks came back empty for
          deezer users while Hidden Gems' < 100000 caught the whole pool.)
        - iTunes / others: None / None (no popularity data; fall back to no
          threshold filter, just diversity-on-random)

        Sources are normalized lowercase so 'Spotify'/'spotify' both match.
        """
        normalized = (source or '').lower()
        if normalized == 'spotify':
            return 60, 40
        if normalized == 'deezer':
            return 60, 50
        # iTunes, hydrabase, anything else — no usable popularity data
        return None, None

    # Standard column set returned by every discovery_pool selector.
    # Callers can request additional columns via the `extra_columns` parameter
    # of `_select_discovery_tracks` (e.g. `release_date`, `artist_genres`).
    _STANDARD_DISCOVERY_COLUMNS: Tuple[str, ...] = (
        'spotify_track_id',
        'itunes_track_id',
        'deezer_track_id',
        'track_name',
        'artist_name',
        'album_name',
        'album_cover_url',
        'duration_ms',
        'popularity',
        'track_data_json',
        'source',
    )

    # The pool rows the library already has, by row id (_ensure_owned_ids, run
    # on the connection first). They are worked out once per process from three
    # uncorrelated NOT IN lists, one per id space, instead of one OR'd
    # correlated NOT EXISTS: SQLite cannot index the OR'd subquery and scans
    # every owned row for every discovery_pool row, which pins the CPU for
    # minutes on large pools (issue #1350).
    _OWNED_CLAUSE = """
                  AND discovery_pool.id NOT IN (SELECT id FROM temp.owned_pool)"""

    # the gate every pool read shares: this source, this profile's pool, a
    # usable id, no artist this profile blocked. params: (source, profile, profile)
    _POOL_WHERE = """
                WHERE source = ?
                  AND discovery_pool.profile_id = ?
                  AND (spotify_track_id IS NOT NULL OR itunes_track_id IS NOT NULL OR deezer_track_id IS NOT NULL)
                  AND LOWER(artist_name) NOT IN (SELECT LOWER(name) FROM blocklist WHERE entity_type='artist' AND profile_id = ?)"""

    def _select_discovery_tracks(
        self,
        *,
        source: str,
        extra_where: str = "",
        extra_params: tuple = (),
        order_by: str = "RANDOM()",
        fetch_limit: int,
        extra_columns: tuple = (),
        exclude_owned: bool = True,
    ) -> List[Dict]:
        """
        Shared selector for discovery_pool playlist methods.

        Builds and runs a SELECT against `discovery_pool` with a baked-in
        ID-validity gate so callers cannot accidentally return rows with no
        usable source IDs (which would fail downstream when the user clicks
        download).

        The WHERE clause always includes:
            source = ?
            AND profile_id = (this profile, the pool is per profile)
            AND (spotify_track_id IS NOT NULL OR itunes_track_id IS NOT NULL OR deezer_track_id IS NOT NULL)
            AND LOWER(artist_name) NOT IN
                (this profile's blocked artists, by name)

        When `exclude_owned=True` (default) the WHERE additionally excludes
        any discovery_pool row whose IDs already match a row in the local
        `tracks` table — i.e. tracks the user already has in their library.
        Without this filter, Discovery / Hidden Gems / Popular Picks etc.
        would happily surface tracks the user owns. Note the column-name
        asymmetry: `tracks.deezer_id` ↔ `discovery_pool.deezer_track_id`.

        The ID gate is mandatory and not opt-out by design — if a future
        method needs to skip it, that's a design discussion, not a flag.

        Callers compose additional filters via `extra_where` (a SQL fragment
        beginning with "AND ...") and `extra_params` (positional bindings for
        any `?` placeholders inside `extra_where`).

        Diversity filtering is the caller's responsibility — apply
        `_apply_diversity_filter` to the returned list if needed.

        Args:
            source: discovery_pool.source value to filter on.
            extra_where: optional SQL fragment appended to the WHERE clause.
                Must start with "AND " if non-empty.
            extra_params: positional bindings for `?` placeholders in
                `extra_where`.
            order_by: ORDER BY expression, used as-is (e.g. "RANDOM()",
                "popularity DESC, RANDOM()").
            fetch_limit: LIMIT applied to the query. Callers that intend to
                run a diversity filter should over-fetch (e.g. `limit * 3`).
            extra_columns: additional columns to SELECT beyond
                `_STANDARD_DISCOVERY_COLUMNS` (e.g. `('release_date',)`).
            exclude_owned: when True (default), filter out discovery rows
                whose IDs match any row in the local `tracks` table.

        Returns:
            List of track dicts via `_build_track_dict`. Returns `[]` on any
            error (logged at error level).
        """
        try:
            columns = self._STANDARD_DISCOVERY_COLUMNS + tuple(extra_columns)
            select_cols = ",\n                        ".join(columns)

            owned_clause = self._OWNED_CLAUSE if exclude_owned else ""

            # the pool is per profile: profile 2's hidden gems came out of
            # everyone's pool before
            profile = _blocklist_profile()
            query = f"""
                SELECT
                        {select_cols}
                FROM discovery_pool
                {self._POOL_WHERE}
                  {owned_clause}
                  {extra_where}
                ORDER BY {order_by}
                LIMIT ?
            """
            params = (source, profile, profile) + tuple(extra_params) + (fetch_limit,)

            with self.database._get_connection() as conn:
                if exclude_owned:
                    _ensure_owned_ids(conn)
                cursor = conn.cursor()
                cursor.execute(query, params)
                rows = cursor.fetchall()

            return [self._build_track_dict(row, source) for row in rows]

        except Exception as e:
            logger.error(f"Error in _select_discovery_tracks (source={source}): {e}")
            return []

    def _apply_diversity_filter(
        self,
        tracks: List[Dict],
        *,
        max_per_album: int,
        max_per_artist: int,
        limit: int,
    ) -> List[Dict]:
        """
        Apply per-album / per-artist diversity caps to a track list.

        Iterates `tracks` in order, accepting each only if its album count
        is still under `max_per_album` AND its artist count is still under
        `max_per_artist`. Stops once `limit` tracks have been accepted.

        Returns a new list, already trimmed to at most `limit` items.
        Holiday songs out of season go first (#2332), before the limit,
        so the playlist still fills.
        """
        from core.holiday_music import filter_tracks
        tracks = filter_tracks(tracks, database=self.database)
        tracks_by_album: Dict[str, int] = {}
        tracks_by_artist: Dict[str, int] = {}
        diverse_tracks: List[Dict] = []

        for track in tracks:
            album = track['album_name']
            artist = track['artist_name']

            album_count = tracks_by_album.get(album, 0)
            artist_count = tracks_by_artist.get(artist, 0)

            if album_count < max_per_album and artist_count < max_per_artist:
                diverse_tracks.append(track)
                tracks_by_album[album] = album_count + 1
                tracks_by_artist[artist] = artist_count + 1

                if len(diverse_tracks) >= limit:
                    break

        from core.personalized.taste_draw import spread
        return spread(diverse_tracks)

    def _compute_adaptive_diversity_limits(
        self,
        tracks: List[Dict],
        *,
        relaxed: bool = False,
    ) -> Tuple[int, int]:
        """
        Pick (max_per_album, max_per_artist) caps based on artist variety.

        Mirrors the step-functions previously inlined in the decade and
        genre playlist methods. With more unique artists we can be strict;
        with fewer we relax to still hit the requested track count.

        When `relaxed=True` (used for genre playlists), the moderate and
        low bands use looser caps and an extra "very limited" tier kicks
        in below 5 unique artists.

        Args:
            tracks: candidate track list to inspect.
            relaxed: True to apply the looser genre-playlist limits.

        Returns:
            Tuple of (max_per_album, max_per_artist).
        """
        unique_artists = len(set(t['artist_name'] for t in tracks))

        # plenty of artists: a tilted draw piles onto your nearest ones up to
        # the cap, so the cap is what keeps it a playlist (five bob dylan
        # songs in the first fourteen of a decade)
        if unique_artists >= 40:
            return 2, 3

        if relaxed:
            # Genre playlist tiers
            if unique_artists >= 20:
                return 3, 5
            if unique_artists >= 10:
                return 4, 10
            if unique_artists >= 5:
                return 6, 15
            return 8, 25

        # Decade-style strict tiers
        if unique_artists >= 20:
            return 3, 5
        if unique_artists >= 10:
            return 4, 8
        return 5, 12

    def _build_track_dict(self, row, source: str) -> Dict:
        """Build a standardized track dictionary from a database row.

        If the row carries the optional `artist_genres` column (selected via
        `_select_discovery_tracks(extra_columns=('artist_genres',))`), the raw
        JSON string is passed through under `_artist_genres_raw` so callers
        can run Python-side genre matching without re-querying the row.
        """
        # Convert sqlite3.Row to dict if needed (Row objects don't support .get())
        if hasattr(row, 'keys'):
            row = dict(row)

        track_data = row.get('track_data_json')
        if isinstance(track_data, str):
            try:
                track_data = json.loads(track_data)
            except:
                track_data = None

        result = {
            'track_id': row.get('spotify_track_id') or row.get('itunes_track_id') or row.get('deezer_track_id'),
            'spotify_track_id': row.get('spotify_track_id'),
            'itunes_track_id': row.get('itunes_track_id'),
            'deezer_track_id': row.get('deezer_track_id'),
            'track_name': row.get('track_name', 'Unknown'),
            'artist_name': row.get('artist_name', 'Unknown'),
            'album_name': row.get('album_name', 'Unknown'),
            'album_cover_url': row.get('album_cover_url'),
            'duration_ms': row.get('duration_ms', 0),
            'popularity': row.get('popularity', 0),
            'track_data_json': track_data,
            'source': source,
        }

        # Pass through optional extra columns under underscore-prefixed keys
        # so callers that requested them via `extra_columns` can use them
        # without having to re-query.
        if 'artist_genres' in row:
            result['_artist_genres_raw'] = row.get('artist_genres')
        if 'release_date' in row:
            result['_release_date'] = row.get('release_date')

        return result

    @staticmethod
    def get_parent_genre(spotify_genre: str) -> str:
        """
        Map a specific Spotify genre to its parent category.
        Returns the parent genre or 'Other' if no match found.
        """
        spotify_genre_lower = spotify_genre.lower()

        for parent_genre, keywords in PersonalizedPlaylistsService.GENRE_MAPPING.items():
            for keyword in keywords:
                if keyword in spotify_genre_lower:
                    return parent_genre

        return 'Other'

    def get_decade_playlist(self, decade: int, limit: int = 100, source: str = None) -> List[Dict]:
        """
        Get tracks from a specific decade from discovery pool with diversity filtering.

        Args:
            decade: Decade year (e.g., 2020 for 2020s, 2010 for 2010s)
            limit: Maximum tracks to return
            source: Optional source filter ('spotify' or 'itunes'), auto-detects if not provided
        """
        start_year = decade
        end_year = decade + 9
        active_source = source or self._get_active_source()

        # Over-fetch 10x for diversity filtering headroom.
        all_tracks = self._candidates(
            source=active_source,
            extra_where=(
                "AND release_date IS NOT NULL "
                "AND CAST(SUBSTR(release_date, 1, 4) AS INTEGER) BETWEEN ? AND ?"
            ),
            extra_params=(start_year, end_year),
            fetch_limit=limit * 10,
            extra_columns=('release_date',),
        )

        if not all_tracks:
            logger.warning(f"No tracks found for {decade}s")
            return []

        # the decade as you'd hear it, not a random tenth of it
        all_tracks = self._taste_ordered(all_tracks)

        diverse_tracks = self._decade_cut(all_tracks, limit)

        logger.info(f"Found {len(diverse_tracks)} tracks from {decade}s in discovery pool (adaptive diversity)")
        return diverse_tracks

    def _decade_cut(self, tracks: List[Dict], limit: int) -> List[Dict]:
        """what of a decade's songs goes in its mix"""
        max_per_album, max_per_artist = self._compute_adaptive_diversity_limits(tracks)
        return self._apply_diversity_filter(
            tracks, max_per_album=max_per_album, max_per_artist=max_per_artist, limit=limit)

    # idx_discovery_pool_decades covers this: without it every pool row is read
    # in full to get at its release date (6.9s live)
    DECADE_COUNTS_SQL = f"""
        SELECT (CAST(SUBSTR(release_date, 1, 4) AS INTEGER) / 10) * 10 AS decade, COUNT(*) AS n
        FROM discovery_pool
        {_POOL_WHERE}
        {_OWNED_CLAUSE}
          AND release_date IS NOT NULL
          AND CAST(SUBSTR(release_date, 1, 4) AS INTEGER) BETWEEN 1950 AND 2029
        GROUP BY decade
        HAVING n >= ?
        ORDER BY decade"""

    def decade_counts(self, min_tracks: int = 10, source: str = None) -> List[Tuple[int, int]]:
        """(decade, songs), 1950 to 2020, for the decades with at least
        min_tracks. the songs a mix draws from and no others: the shelf used to
        count every source and what you own, and its card opened empty (#3061)."""
        source = source or self._get_active_source()
        profile = _blocklist_profile()
        with self.database._get_connection() as conn:
            _ensure_owned_ids(conn)
            return [(int(r[0]), int(r[1])) for r in conn.execute(
                self.DECADE_COUNTS_SQL, (source, profile, profile, min_tracks)).fetchall()]

    def decade_cards(self, limit: int = 50) -> List[Dict]:
        """the decades with how many songs their mix opens with"""
        source = self._get_active_source()
        cards = []
        for decade, songs in self.decade_counts(source=source):
            size = min(songs, limit)
            if songs < limit * 6:
                # few enough that one artist or album can be most of them, and
                # a mix only takes so many of each
                size = len(self._decade_cut(self._select_discovery_tracks(
                    source=source,
                    extra_where=("AND release_date IS NOT NULL "
                                 "AND CAST(SUBSTR(release_date, 1, 4) AS INTEGER) BETWEEN ? AND ?"),
                    extra_params=(decade, decade + 9), fetch_limit=songs), limit))
            if size:
                cards.append({'year': decade, 'track_count': size})
        return cards

    def available_decades(self, min_tracks: int = 10, source: str = None) -> List[int]:
        """the decades there is a mix for, oldest first. a decade with nothing
        built an empty time machine. fail-soft -> []."""
        try:
            return [decade for decade, _n in self.decade_counts(min_tracks, source)]
        except Exception as e:  # noqa: BLE001 - the picker falls back
            logger.debug(f"available decades failed: {e}")
            return []

    def get_available_genres(self, source: str = None) -> List[Dict]:
        """
        Get list of consolidated parent genres with track counts from discovery pool.
        Uses cached artist genres from database (populated during discovery scan).
        Consolidates specific Spotify genres into broader parent categories.
        """
        try:
            # Determine active source if not specified
            active_source = source or self._get_active_source()

            with self.database._get_connection() as conn:
                cursor = conn.cursor()

                # Get all tracks with genres from discovery pool, filtered by source
                cursor.execute("""
                    SELECT artist_genres
                    FROM discovery_pool
                    WHERE artist_genres IS NOT NULL AND source = ? AND profile_id = ?
                """, (active_source, _blocklist_profile()))
                rows = cursor.fetchall()

                if not rows:
                    logger.warning(f"No genres found in discovery pool for source {active_source}")
                    return []

                # Count tracks per PARENT genre (consolidated)
                parent_genre_track_count = {}  # {parent_genre: count}

                for row in rows:
                    try:
                        artist_genres_json = row[0]
                        if artist_genres_json:
                            genres = json.loads(artist_genres_json)
                            # Map each Spotify genre to parent and count tracks
                            mapped_parents = set()  # Use set to avoid double-counting per track
                            for genre in genres:
                                parent_genre = self.get_parent_genre(genre)
                                mapped_parents.add(parent_genre)

                            # Add this track to all parent genres
                            for parent_genre in mapped_parents:
                                parent_genre_track_count[parent_genre] = parent_genre_track_count.get(parent_genre, 0) + 1
                    except Exception as e:
                        logger.debug(f"Error parsing genres JSON: {e}")
                        continue

                # Filter genres with at least 10 tracks and sort by count
                # Exclude 'Other' category
                available_genres = [
                    {'name': genre, 'track_count': count}
                    for genre, count in parent_genre_track_count.items()
                    if count >= 10 and genre != 'Other'
                ]
                available_genres.sort(key=lambda x: x['track_count'], reverse=True)

                logger.info(f"Found {len(available_genres)} consolidated genres with 10+ tracks")
                return available_genres[:20]  # Top 20 parent genres

        except Exception as e:
            logger.error(f"Error getting available genres: {e}")
            return []

    def get_genre_playlist(self, genre: str, limit: int = 50, source: str = None) -> List[Dict]:
        """
        Get tracks from a specific genre with diversity filtering.
        Uses cached artist genres from database (populated during discovery scan).
        Supports both parent genres (e.g., "Electronic/Dance") and specific genres (e.g., "house").

        The keyword match is pushed into SQL as an OR-chain of LIKE clauses
        on `artist_genres`, so we no longer have to over-fetch the entire
        pool to filter Python-side. SQLite's LIKE is case-insensitive for
        ASCII, matching the previous case-insensitive Python comparison.
        """
        active_source = source or self._get_active_source()

        # Build keyword list: parent genre expands to all child keywords;
        # specific genre uses its own name for partial matching.
        if genre in self.GENRE_MAPPING:
            search_keywords = [k.lower() for k in self.GENRE_MAPPING[genre]]
            logger.info(f"Matching parent genre '{genre}' with {len(search_keywords)} child keywords")
        else:
            search_keywords = [genre.lower()]
            logger.info(f"Matching specific genre '{genre}' with partial matching")

        # Build the SQL keyword OR-chain. One LIKE per keyword, all OR'd
        # together inside a single parenthesized clause so the surrounding
        # AND structure isn't broken.
        like_clauses = " OR ".join(["artist_genres LIKE ?"] * len(search_keywords))
        like_params = tuple(f"%{k}%" for k in search_keywords)

        # Over-fetch 10x for diversity filter headroom — the SQL filter
        # has already narrowed to genre matches, so this is bounded.
        all_tracks = self._candidates(
            source=active_source,
            extra_where=f"AND artist_genres IS NOT NULL AND ({like_clauses})",
            extra_params=like_params,
            fetch_limit=limit * 10,
        )

        if not all_tracks:
            logger.warning(f"No tracks found for genre: {genre}")
            return []

        all_tracks = self._taste_ordered(all_tracks)

        max_per_album, max_per_artist = self._compute_adaptive_diversity_limits(all_tracks, relaxed=True)
        unique_artists = len(set(t['artist_name'] for t in all_tracks))
        logger.info(
            f"Genre '{genre}' has {unique_artists} artists, {len(all_tracks)} total tracks - "
            f"limits: {max_per_album}/album, {max_per_artist}/artist"
        )

        diverse_tracks = self._apply_diversity_filter(
            all_tracks,
            max_per_album=max_per_album,
            max_per_artist=max_per_artist,
            limit=limit,
        )

        logger.info(f"Found {len(diverse_tracks)} tracks for genre '{genre}'")
        return diverse_tracks

    # ========================================
    # DISCOVERY POOL PLAYLISTS
    # ========================================

    def get_popular_picks(self, limit: int = 50) -> List[Dict]:
        """Get high popularity tracks from discovery pool with diversity (max 2 per album, 3 per artist).

        Popularity threshold is source-aware via `_get_popularity_thresholds`
        — sources without a usable popularity scale (iTunes / Hydrabase)
        skip the threshold filter and fall back to RANDOM + diversity only.
        """
        active_source = self._get_active_source()
        popular_min, _ = self._get_popularity_thresholds(active_source)

        if popular_min is not None:
            extra_where = "AND popularity >= ?"
            extra_params: tuple = (popular_min,)
        else:
            extra_where = ""
            extra_params = ()

        # a wide random slice of the popular band, then a draw leaning on
        # popularity AND your taste. "popularity DESC" picked from thousands
        # of tracks tied at the top, so the list was mozart and a zelda
        # soundtrack for someone who plays synthwave
        all_tracks = self._candidates(
            source=active_source,
            extra_where=extra_where,
            extra_params=extra_params,
            fetch_limit=limit * 12,
        )
        all_tracks = self._taste_ordered(
            all_tracks, boost=lambda t: (max(int(t.get('popularity') or 0), 1) / 100.0) ** 2)

        diverse_tracks = self._apply_diversity_filter(
            all_tracks,
            max_per_album=2,
            max_per_artist=3,
            limit=limit,
        )

        logger.info(f"Popular Picks ({active_source}): selected {len(diverse_tracks)} tracks with diversity")
        return diverse_tracks

    def genre_taste_profile(self, profile_id: Optional[int] = None) -> Dict[str, float]:
        """{genre_lower: 0..1} from the genres of your top-played artists,
        weighted by plays. what hidden gems ranks by, on discover and in the
        synced playlist alike. fail-soft -> {} (no boost, never a penalty)."""
        try:
            from core.discovery.listening_recommendations import build_genre_taste_profile
            pid = profile_id if profile_id is not None else _blocklist_profile()
            top = self.database.get_top_artists('all', 300, profile_id=pid, taste=True) or []
            # this month counts for more than its share of a lifetime: a genre
            # you moved into lately leads, the way the artist seeds do
            recent = self.database.get_top_artists('30d', 100, profile_id=pid, taste=True) or []
            names = [t.get('name') for t in list(top) + list(recent) if t.get('name')]
            genres_by_name = self.database.get_artist_genres_by_name(list(dict.fromkeys(names))) or {}
            return build_genre_taste_profile(recency_weighted_genres(top, recent, genres_by_name))
        except Exception as e:  # noqa: BLE001 - ranking is a nicety
            logger.debug(f"genre taste profile failed: {e}")
            return {}

    def get_hidden_gems(self, limit: int = 50, taste_profile: Optional[Dict[str, float]] = None) -> List[Dict]:
        """Get low-popularity (underground/indie) tracks from discovery pool with diversity.

        Mirrors Popular Picks' diversity caps (2 per album, 3 per artist)
        since both are curated-feel sections. Popularity threshold is
        source-aware — iTunes/Hydrabase fall back to RANDOM + diversity
        only.

        Candidates are a taste-weighted draw (artist closeness to your
        library + genre affinity) BEFORE the diversity cut: "best obscure",
        not "random obscure", and still a fresh set every refresh. A passed
        ``taste_profile`` ({genre: 0..1}) stands in for the profile's own.
        """
        active_source = self._get_active_source()
        _, hidden_max = self._get_popularity_thresholds(active_source)

        if hidden_max is not None:
            extra_where = "AND popularity < ?"
            extra_params: tuple = (hidden_max,)
        else:
            extra_where = ""
            extra_params = ()

        all_tracks = self._candidates(
            source=active_source,
            extra_where=extra_where,
            extra_params=extra_params,
            fetch_limit=limit * 12,
        )
        all_tracks = self._taste_ordered(all_tracks, genre_profile=taste_profile or None)

        diverse_tracks = self._apply_diversity_filter(
            all_tracks,
            max_per_album=2,
            max_per_artist=3,
            limit=limit,
        )

        logger.info(f"Hidden Gems ({active_source}): selected {len(diverse_tracks)} tracks with diversity")
        return diverse_tracks

    def get_discovery_shuffle(self, limit: int = 50) -> List[Dict]:
        """
        Get random tracks from discovery pool - pure exploration.

        Different every time you call it! Tighter diversity than Popular
        Picks / Hidden Gems (2 per album, 2 per artist) since shuffle
        should feel maximally varied.
        """
        active_source = self._get_active_source()

        # still a shuffle, only a gentle tilt toward your corner of the pool
        all_tracks = self._candidates(source=active_source, fetch_limit=limit * 8)
        all_tracks = self._taste_ordered(all_tracks, power=1.0)

        diverse_tracks = self._apply_diversity_filter(
            all_tracks,
            max_per_album=2,
            max_per_artist=2,
            limit=limit,
        )

        logger.info(f"Discovery Shuffle ({active_source}): selected {len(diverse_tracks)} tracks with diversity")
        return diverse_tracks

    # ========================================
    # DAILY MIX (HYBRID PLAYLISTS)
    # ========================================

    def get_top_genres_from_library(self, limit: int = 5) -> List[Tuple[str, int]]:
        """
        Get top genres from user's library by track count.

        Returns: List of (genre_name, track_count) tuples
        """
        try:
            # Get all genres from library tracks
            with self.database._get_connection() as conn:
                cursor = conn.cursor()

                # lib2 keeps genres on the release, not the recording: a track
                # inherits its album's list, which is where the importer and
                # every provider worker write it (docs §50.4.4.17).
                # Weighted by how many of your tracks each album holds.
                cursor.execute("""
                    SELECT al.genres AS genres, COUNT(t.id) AS weight
                    FROM lib2_albums al
                    JOIN lib2_tracks t ON t.album_id = al.id
                    WHERE al.genres IS NOT NULL AND al.genres NOT IN ('', '[]')
                      AND EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id
                                  AND f.file_state='active' AND TRIM(f.path)<>'')
                    GROUP BY al.id
                """)

                ranked = rank_library_genres(
                    (row['genres'], row['weight']) for row in cursor.fetchall())
                if ranked:
                    return ranked[:limit]

                # no album carries genres yet: the artists' genres, weighted by
                # how many of your tracks they have. Jumping straight to artist
                # names made get_genre_playlist search the discovery pool for a
                # *genre* called "Louis Armstrong": every Daily Mix came back
                # empty.
                cursor.execute("""
                    SELECT ar.genres AS genres, COUNT(t.id) AS weight
                    FROM lib2_tracks t
                    JOIN lib2_albums al ON al.id = t.album_id
                    JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE ar.genres IS NOT NULL AND ar.genres NOT IN ('', '[]')
                      AND EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id
                                  AND f.file_state='active' AND TRIM(f.path)<>'')
                    GROUP BY ar.id
                """)
                ranked = rank_library_genres(
                    (row['genres'], row['weight']) for row in cursor.fetchall())
                if ranked:
                    return ranked[:limit]

                # last resort, no genre data anywhere: artist names as categories
                logger.warning("No genre data in library - using top artists as categories")
                cursor.execute("""
                    SELECT ar.name AS name, COUNT(*) AS count
                    FROM lib2_tracks t
                    JOIN lib2_albums al ON al.id = t.album_id
                    JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE ar.name IS NOT NULL AND ar.name != ''
                      AND EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id
                                  AND f.file_state='active' AND TRIM(f.path)<>'')
                    GROUP BY ar.name
                    ORDER BY count DESC
                    LIMIT ?
                """, (limit,))
                return [(row['name'], row['count']) for row in cursor.fetchall()]

        except Exception as e:
            logger.error(f"Error getting top genres: {e}")
            return []

    def create_daily_mix(self, genre_or_artist: str, mix_number: int = 1) -> Dict[str, Any]:
        """
        Create a Daily Mix playlist - hybrid of library + discovery pool.

        Strategy:
        - 50% tracks from user's library matching genre/artist
        - 50% tracks from discovery pool matching genre/artist

        Args:
            genre_or_artist: Genre name or artist name to base mix on
            mix_number: Mix number (1, 2, 3, etc.)

        Returns:
            Dict with playlist metadata and tracks
        """
        try:
            logger.info(f"Creating Daily Mix #{mix_number} for: {genre_or_artist}")

            mix_size = 50
            library_portion = mix_size // 2  # 25 tracks
            discovery_portion = mix_size - library_portion  # 25 tracks

            # Get tracks from library
            library_tracks = self._get_library_tracks_by_category(genre_or_artist, library_portion)

            # Get tracks from discovery pool
            discovery_tracks = self._get_discovery_tracks_by_category(genre_or_artist, discovery_portion)

            # Combine and shuffle
            all_tracks = library_tracks + discovery_tracks
            random.shuffle(all_tracks)

            return {
                'mix_number': mix_number,
                'name': f"Daily Mix {mix_number}",
                'description': f"{genre_or_artist} mix",
                'category': genre_or_artist,
                'track_count': len(all_tracks),
                'tracks': all_tracks
            }

        except Exception as e:
            logger.error(f"Error creating daily mix: {e}")
            return {
                'mix_number': mix_number,
                'name': f"Daily Mix {mix_number}",
                'description': 'Mix',
                'category': genre_or_artist,
                'track_count': 0,
                'tracks': []
            }

    def _get_library_tracks_by_category(self, category: str, limit: int) -> List[Dict]:
        """Library tracks intentionally excluded from daily mixes.

        The legacy ambition was 50% library + 50% discovery, but the
        ``tracks`` table doesn't carry source IDs (no
        ``spotify_track_id`` / ``itunes_track_id`` / ``deezer_track_id``
        column) — so library rows can't flow through the same
        sync / wishlist pipeline that discovery tracks do. Returning
        them here would produce un-syncable, un-downloadable phantom
        entries.

        Returns ``[]`` so callers compose with ``_get_discovery_tracks_by_category``
        for a discovery-only mix. A future PR can backfill source IDs
        into library rows and lift this restriction.
        """
        return []

    def _get_discovery_tracks_by_category(self, category: str, limit: int) -> List[Dict]:
        """Get tracks from discovery pool matching genre or artist"""
        # Determine active source
        active_source = self._get_active_source()

        try:
            with self.database._get_connection() as conn:
                cursor = conn.cursor()

                cursor.execute("""
                    SELECT
                        spotify_track_id,
                        itunes_track_id,
                        track_name,
                        artist_name,
                        album_name,
                        album_cover_url,
                        duration_ms,
                        popularity,
                        track_data_json,
                        source
                    FROM discovery_pool
                    WHERE (artist_name LIKE ? OR track_name LIKE ?) AND source = ?
                      AND LOWER(artist_name) NOT IN (SELECT LOWER(name) FROM blocklist WHERE entity_type='artist' AND profile_id = ?)
                    ORDER BY RANDOM()
                    LIMIT ?
                """, (f'%{category}%', f'%{category}%', active_source, _blocklist_profile(), limit))

                rows = cursor.fetchall()
                return [self._build_track_dict(row, active_source) for row in rows]

        except Exception as e:
            logger.error(f"Error getting discovery tracks by category: {e}")
            return []

    def get_all_daily_mixes(self, max_mixes: int = 4) -> List[Dict]:
        """
        Generate multiple Daily Mix playlists based on top genres/artists.

        Args:
            max_mixes: Maximum number of mixes to generate (default: 4)

        Returns:
            List of daily mix dictionaries
        """
        try:
            # Get top categories (genres or artists)
            top_categories = self.get_top_genres_from_library(limit=max_mixes)

            if not top_categories:
                logger.warning("No categories found for Daily Mixes")
                return []

            daily_mixes = []
            for i, (category, _count) in enumerate(top_categories, 1):
                mix = self.create_daily_mix(category, mix_number=i)
                if mix['track_count'] > 0:
                    daily_mixes.append(mix)

            logger.info(f"Created {len(daily_mixes)} Daily Mixes")
            return daily_mixes

        except Exception as e:
            logger.error(f"Error getting all daily mixes: {e}")
            return []

    # ========================================
    # BUILD A PLAYLIST (CUSTOM GENERATOR)
    # ========================================

    def build_custom_playlist(self, seed_artist_ids: List[str], playlist_size: int = 50) -> Dict[str, Any]:
        """
        Build a custom playlist from seed artists.

        Process:
        1. Get similar artists for each seed artist (max 25 total)
        2. Get albums from those similar artists
        3. Select 20 random albums
        4. Build the playlist out of those albums' tracks (max 50)

        Args:
            seed_artist_ids: List of 1-5 artist IDs (Spotify or iTunes)
            playlist_size: Maximum tracks in final playlist (default: 50)

        Returns:
            Dict with playlist metadata and tracks
        """
        try:
            if not seed_artist_ids or len(seed_artist_ids) > 5:
                logger.error(f"Invalid seed artists count: {len(seed_artist_ids)}")
                return {'tracks': [], 'error': 'Must provide 1-5 seed artists'}

            active_source = self._get_active_source()
            use_spotify = (active_source == 'spotify') and self.spotify_client and self.spotify_client.sp
            logger.info(f"Building custom playlist from {len(seed_artist_ids)} seed artists (source: {active_source})")

            # Step 1: Get similar artists for each seed
            all_similar_artists = []
            seen_artist_ids = set(seed_artist_ids)

            for seed_artist_id in seed_artist_ids:
                try:
                    # Try database first (cached from MusicMap/watchlist scans)
                    db_results = []
                    with self.database._get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute("""
                            SELECT similar_artist_spotify_id, similar_artist_itunes_id,
                                   similar_artist_deezer_id, similar_artist_musicbrainz_id,
                                   similar_artist_name
                            FROM similar_artists
                            WHERE source_artist_id = ?
                            ORDER BY similarity_rank ASC
                            LIMIT 10
                        """, (seed_artist_id,))
                        db_results = cursor.fetchall()

                    if db_results:
                        source_id_col = {
                            'spotify': 'similar_artist_spotify_id',
                            'itunes': 'similar_artist_itunes_id',
                            'deezer': 'similar_artist_deezer_id',
                            'musicbrainz': 'similar_artist_musicbrainz_id',
                        }.get(active_source, 'similar_artist_itunes_id')
                        for row in db_results:
                            r = dict(row)
                            artist_id = r.get(source_id_col) or r.get('similar_artist_spotify_id') or r.get('similar_artist_itunes_id')
                            artist_name = r['similar_artist_name']
                            if artist_id and artist_id not in seen_artist_ids:
                                all_similar_artists.append({'id': artist_id, 'name': artist_name})
                                seen_artist_ids.add(artist_id)
                                if len(all_similar_artists) >= 25:
                                    break
                    elif self.spotify_client and self.spotify_client.sp:
                        # Fallback: fetch related artists from Spotify API (no Deezer/iTunes equivalent)
                        logger.info(f"No cached similar artists for {seed_artist_id}, trying Spotify related artists API")
                        try:
                            related = self.spotify_client.sp.artist_related_artists(seed_artist_id)
                            if related and 'artists' in related:
                                for artist in related['artists'][:10]:
                                    artist_id = artist['id']
                                    if artist_id not in seen_artist_ids:
                                        all_similar_artists.append({'id': artist_id, 'name': artist['name']})
                                        seen_artist_ids.add(artist_id)
                                        if len(all_similar_artists) >= 25:
                                            break
                        except Exception as e2:
                            logger.warning(f"Spotify related artists fallback failed for {seed_artist_id}: {e2}")

                    if len(all_similar_artists) >= 25:
                        break

                except Exception as e:
                    logger.warning(f"Error getting similar artists for {seed_artist_id}: {e}")
                    continue

            logger.info(f"Found {len(all_similar_artists)} similar artists")

            # Always include seed artists alongside similar artists
            # so the playlist has tracks from both the selected and discovered artists
            artists_for_albums = [{'id': sid, 'name': '', 'is_seed': True} for sid in seed_artist_ids]
            for sa in all_similar_artists[:22]:  # Cap similar to leave room for seeds
                artists_for_albums.append({**sa, 'is_seed': False})

            # Step 2: Get albums from seed + similar artists
            all_albums = []
            if use_spotify:
                for artist in artists_for_albums:
                    try:
                        albums = self.spotify_client.get_artist_albums(
                            artist['id'],
                            album_type='album,single',
                            limit=10
                        )
                        if albums:
                            all_albums.extend(albums)
                        import time
                        time.sleep(0.3)
                    except Exception as e:
                        logger.warning(f"Error getting albums for {artist.get('name', artist['id'])}: {e}")
                        continue
            else:
                from core.metadata_service import get_primary_client
                itunes = get_primary_client()
                for artist in artists_for_albums:
                    try:
                        albums = itunes.get_artist_albums(artist['id'], limit=10)
                        if albums:
                            all_albums.extend(albums)
                        import time
                        time.sleep(0.3)
                    except Exception as e:
                        logger.warning(f"Error getting albums for {artist.get('name', artist['id'])}: {e}")
                        continue

            logger.info(f"Found {len(all_albums)} total albums")

            if not all_albums:
                return {'tracks': [], 'error': 'No albums found for the selected artists'}

            # Step 3: Select 20 random albums
            random.shuffle(all_albums)
            selected_albums = all_albums[:20]

            logger.info(f"Selected {len(selected_albums)} random albums")

            # Step 4: Build the playlist out of those albums' tracks
            all_tracks = []
            if use_spotify:
                for album in selected_albums:
                    try:
                        album_data = self.spotify_client.get_album(album.id)
                        if album_data and 'tracks' in album_data:
                            tracks = album_data['tracks'].get('items', [])
                            for track in tracks:
                                if track['id']:
                                    all_tracks.append({
                                        'spotify_track_id': track['id'],
                                        'track_name': track['name'],
                                        'artist_name': ', '.join([a['name'] for a in track.get('artists', [])]),
                                        'album_name': album_data.get('name', 'Unknown'),
                                        'album_cover_url': album_data.get('images', [{}])[0].get('url') if album_data.get('images') else None,
                                        'duration_ms': track.get('duration_ms', 0),
                                        'popularity': album_data.get('popularity', 0),
                                        'id': track['id'],
                                        'name': track['name'],
                                        'artists': [a['name'] for a in track.get('artists', [])],
                                        'album': {
                                            'name': album_data.get('name', 'Unknown'),
                                            'images': album_data.get('images', [])
                                        }
                                    })
                        import time
                        time.sleep(0.3)
                    except Exception as e:
                        logger.warning(f"Error getting tracks from album: {e}")
                        continue
            else:
                from core.metadata_service import get_primary_client
                itunes = get_primary_client()
                # S8: these track ids come from the active (non-Spotify)
                # source — label them with the provider-correct key instead
                # of mislabeling them as spotify_track_id. The generic 'id'
                # is preserved for consumers that don't care about the source.
                track_id_key = {
                    'itunes': 'itunes_track_id',
                    'deezer': 'deezer_track_id',
                }.get(active_source, 'spotify_track_id')
                for album in selected_albums:
                    try:
                        album_data = itunes.get_album(album.id, include_tracks=True)
                        if album_data and 'tracks' in album_data:
                            tracks = album_data['tracks'].get('items', [])
                            album_name = album_data.get('name', 'Unknown')
                            album_images = album_data.get('images', [])
                            album_cover = album_images[0].get('url') if album_images else None
                            for track in tracks:
                                track_id = track.get('id', '')
                                if track_id:
                                    # iTunes artists are [{'name': '...'}] dicts
                                    track_artists = track.get('artists', [])
                                    artist_names = [a['name'] for a in track_artists] if isinstance(track_artists, list) and track_artists and isinstance(track_artists[0], dict) else (track_artists if isinstance(track_artists, list) else [])
                                    all_tracks.append({
                                        track_id_key: track_id,
                                        'track_name': track.get('name', ''),
                                        'artist_name': ', '.join(artist_names) if artist_names else 'Unknown',
                                        'album_name': album_name,
                                        'album_cover_url': album_cover,
                                        'duration_ms': track.get('duration_ms', 0),
                                        'popularity': 0,
                                        'id': track_id,
                                        'name': track.get('name', ''),
                                        'artists': artist_names,
                                        'album': {
                                            'name': album_name,
                                            'images': album_images
                                        }
                                    })
                        import time
                        time.sleep(0.3)
                    except Exception as e:
                        logger.warning(f"Error getting tracks from album: {e}")
                        continue

            logger.info(f"Collected {len(all_tracks)} total tracks")

            if not all_tracks:
                return {'tracks': [], 'error': 'No tracks found'}

            # Shuffle and limit to playlist_size
            random.shuffle(all_tracks)
            final_tracks = all_tracks[:playlist_size]

            logger.info(f"Built custom playlist with {len(final_tracks)} tracks")

            return {
                'name': 'Custom Playlist',
                'description': f'Built from {len(seed_artist_ids)} seed artists',
                'track_count': len(final_tracks),
                'tracks': final_tracks,
                'metadata': {
                    'total_tracks': len(final_tracks),
                    'similar_artists_count': len(all_similar_artists),
                    'albums_count': len(selected_albums)
                }
            }

        except Exception as e:
            logger.error(f"Error building custom playlist: {e}")
            import traceback
            traceback.print_exc()
            return {'tracks': [], 'error': str(e)}


# Singleton instance
_personalized_playlists_instance = None

def get_personalized_playlists_service(database, spotify_client=None):
    """Get the global personalized playlists service instance"""
    global _personalized_playlists_instance
    if _personalized_playlists_instance is None:
        _personalized_playlists_instance = PersonalizedPlaylistsService(database, spotify_client)
    return _personalized_playlists_instance
