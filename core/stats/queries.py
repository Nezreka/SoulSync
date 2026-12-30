"""Stats API query helpers.

Lifted from web_server.py /api/stats/* and /api/listening-stats/* routes.
Pure-ish functions: take dependencies as args, return data dicts/lists. Route
handlers stay in web_server.py and are responsible for request parsing,
jsonify, and error responses.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import traceback
from datetime import date, timedelta
from typing import Any, Callable, Optional

from core.i18n import tr
from core.listening_scope import (
    listening_owner,
    owner_key,
    play_duration_sql,
    range_before_sql,
    range_start_sql,
    stats_owner_clause,
    stats_view,
)

logger = logging.getLogger(__name__)

ImageUrlFixer = Callable[[Optional[str]], Optional[str]]


# The stats page shows names the media server reported for a play; the catalogue
# has to be found by name because there is no id in a listening-history row.
# Three things about doing that against Library v2 (docs §50.4.4.13, corrected
# in §50.4.4.22):
#
# **The id is the lib2 one.** Every id here is handed to the artist-detail
# link, and that route redirects `/artist-detail/library/<id>` into Library V2
# as `?artist=<id>` (ldp-01) — where the number is read as `lib2_artists.id`.
# §50.4.4.13 kept the legacy id because the page it knew resolved against the
# legacy table; that page is gone, so a legacy id there opens a different
# artist or none at all. A row without a legacy twin is therefore no longer a
# row without a link, and the ``ORDER BY`` prefers the canonical row (an alias
# member folds into it anyway) rather than a linked one.
#
# **Artists match on ``name_key``, not ``LOWER(name)``.** It is the indexed
# dedup key, and SQLite's ``lower()`` is ASCII-only — the old comparison missed
# every Cyrillic/Greek/Turkish name it was supposed to find (iss29-D13).
#
# **A path is a file row.** lib2 keeps paths and bitrate on
# ``lib2_track_files`` (ADR-03), so "has a playable file" is a join, and the
# stored path is returned as stored — resolving it to disk is the caller's job,
# as it was when the column lived on the track.
_ARTIST_BY_NAME_SQL = """
    SELECT image_url,
           json_extract(enrichment, '$.lastfm.listeners'),
           json_extract(enrichment, '$.lastfm.playcount'),
           soul_id,
           COALESCE(canonical_artist_id, id)
      FROM lib2_artists
     WHERE name_key = ?
     ORDER BY (canonical_artist_id IS NOT NULL), id
     LIMIT 1
"""

_ALBUM_BY_TITLE_SQL = """
    SELECT al.image_url, al.id, COALESCE(ar.canonical_artist_id, ar.id)
      FROM lib2_albums al
      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
     WHERE LOWER(al.title) = LOWER(?)
       AND al.image_url IS NOT NULL AND al.image_url != ''
     ORDER BY al.id
     LIMIT 1
"""

# INT-03: a play resolves on the TRACK's artist. Matching only the album's
# primary artist meant a Muse track on a Various Artists compilation could not
# be resolved from a listening event that correctly named Muse — the local file
# was there and the stats view could not find it. The album artist stays as the
# fallback it always was; it is simply no longer the only credit consulted.
#
# a play of a song by three names has all three in one line, "Ada, Bo, Cy", and
# no artist is called that: the song's own artist line is the match. without it
# such a song had no cover in your top songs and a tap on it did nothing.
_BY_THIS_ARTIST = """(ar.name_key = ? OR LOWER(t.track_artist) = LOWER(?)
            OR EXISTS (SELECT 1 FROM lib2_track_artists ta
                        JOIN lib2_artists credit ON credit.id = ta.artist_id
                       WHERE ta.track_id = t.id AND credit.name_key = ?))"""

_TRACK_BY_TITLE_AND_ARTIST_SQL = f"""
    SELECT al.image_url, t.id, COALESCE(ar.canonical_artist_id, ar.id), al.id
      FROM lib2_tracks t
      JOIN lib2_albums al ON al.id = t.album_id
      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
     WHERE LOWER(t.title) = LOWER(?) AND {_BY_THIS_ARTIST}
     ORDER BY (ar.name_key = ?) DESC, t.id
     LIMIT 1
"""

_PLAYABLE_TRACK_SQL = f"""
    SELECT t.id, t.title, f.path, f.bitrate, t.duration,
           ar.name, al.title, al.image_url,
           COALESCE(ar.canonical_artist_id, ar.id), al.id
      FROM lib2_tracks t
      JOIN lib2_albums al ON al.id = t.album_id
      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
      JOIN lib2_track_files f ON f.track_id = t.id
     WHERE LOWER(t.title) = LOWER(?)
       AND {_BY_THIS_ARTIST}
       AND f.path IS NOT NULL AND f.path != ''
       AND COALESCE(f.file_state, 'active') = 'active'
     ORDER BY (ar.name_key = ?) DESC, f.is_primary DESC, f.id
     LIMIT 1
"""


def _drawing_stats(fn):
    """the function reads history for stats: a pile's taste-only plays (an
    imported history kept for mixes and recommendations) stay out."""
    import functools

    @functools.wraps(fn)
    def wrapper(database, *args, **kwargs):
        with stats_view(database):
            return fn(database, *args, **kwargs)
    return wrapper


def _name_key(name: Any) -> str:
    from core.library2.importer import normalize_name

    return normalize_name(str(name or ""))


def get_cached_stats(database, image_url_fixer: ImageUrlFixer, time_range: str,
                     profile_id: Optional[int] = None) -> dict:
    """Read pre-computed stats cache for a time range. Instant response.

    the cache for the pile profile_id reads (#1293)."""
    owner = listening_owner(database, profile_id)
    conn = database._get_connection()
    try:
        cursor = conn.cursor()

        cursor.execute("SELECT value FROM metadata WHERE key = ?", (owner_key(f'stats_cache_{time_range}', owner),))
        row = cursor.fetchone()
        data = json.loads(row[0]) if row and row[0] else {}

        cursor.execute("SELECT value FROM metadata WHERE key = ?", (owner_key('stats_cache_recent', owner),))
        row = cursor.fetchone()
        recent = json.loads(row[0]) if row and row[0] else []

        cursor.execute("SELECT value FROM metadata WHERE key = 'stats_cache_health'")
        row = cursor.fetchone()
        health = json.loads(row[0]) if row and row[0] else {}
    finally:
        conn.close()

    for item in (data.get('top_artists') or []) + (data.get('top_albums') or []) + (data.get('top_tracks') or []):
        if item.get('image_url'):
            item['image_url'] = image_url_fixer(item['image_url'])

    return {
        'cached': True,
        **data,
        'recent': recent,
        'health': health,
    }


@_drawing_stats
def get_year_in_listening(database, image_url_fixer: ImageUrlFixer,
                          profile_id: Optional[int] = None) -> dict:
    """The Year in Listening story — cached by the worker, computed on miss.

    The miss path is the one that matters: the worker rebuilds every 30
    minutes, so a fresh install (or one restarted five minutes ago) has no
    cache yet. Serving an empty year there would look exactly like "you have
    not listened to anything", which is the wrong answer and unrecoverable
    from the user's side. Computing it costs one pass over listening_history.
    """
    data = None
    owner = listening_owner(database, profile_id)
    conn = database._get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM metadata WHERE key = ?", (owner_key('stats_cache_year', owner),))
        row = cursor.fetchone()
        if row and row[0]:
            cached_payload = json.loads(row[0])
            # Rebuild once if a pre-upgrade cached payload lacks the enriched
            # sprint/decade/clock fields so users never wait 30 min on upgrade.
            if not cached_payload.get('has_data') or 'artist_sprint' in cached_payload:
                data = cached_payload
    except Exception as e:
        logger.debug("year cache read failed, computing live: %s", e)
    finally:
        conn.close()

    if not data:
        data = database.get_year_in_listening(profile_id=owner)
        # The cached copy was enriched by the worker; a live one has to earn
        # its artwork here or the story renders name-only on exactly the
        # installs that hit this path.
        try:
            from core.stats.enrich import enrich_stats_items
            enrich_stats_items(database, data)
        except Exception as e:
            logger.debug("year enrichment failed, serving unenriched: %s", e)
        data['cached'] = False
    else:
        data['cached'] = True

    for item in ((data.get('top_artists') or []) + (data.get('top_albums') or [])
                 + (data.get('top_tracks') or []) + (data.get('discoveries') or [])):
        if item.get('image_url'):
            item['image_url'] = image_url_fixer(item['image_url'])

    return data


def get_album_play_tracks(database, album_id, image_url_fixer: ImageUrlFixer) -> list[dict]:
    """An owned album's tracks, shaped for ``window.playTrackList``.

    Rows match what ``/api/library/radio`` returns because that is the shape
    ``npMapRadioTrack`` (media-player.js) maps — anything else silently drops
    out of the queue.

    Tracks with no active file row are EXCLUDED here rather than filtered in
    the player: a row the player would skip is not a track you own, and
    counting it would make "play album" look like it lost songs. One preferred
    file is selected per recording and the result follows album track order.
    """
    conn = None
    try:
        conn = database._get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT t.id, t.title,
                   COALESCE(NULLIF(t.track_artist, ''), ar.name), al.title,
                   f.path, f.bitrate,
                   COALESCE(ar.canonical_artist_id, ar.id), t.album_id,
                   al.image_url
            FROM lib2_tracks t
            JOIN lib2_albums al ON al.id = t.album_id
            JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            JOIN lib2_track_files f ON f.id = (
                SELECT preferred.id
                FROM lib2_track_files preferred
                WHERE preferred.track_id = t.id
                  AND preferred.path IS NOT NULL
                  AND TRIM(preferred.path) != ''
                  AND COALESCE(preferred.file_state, 'active') = 'active'
                ORDER BY preferred.is_primary DESC, preferred.id
                LIMIT 1
            )
            WHERE t.album_id = ?
            ORDER BY COALESCE(t.track_number, 999999), t.title
            """,
            (album_id,),
        )
        rows = cursor.fetchall()
    except Exception as e:
        logger.error("Error loading album tracks for %s: %s", album_id, e)
        return []
    finally:
        if conn:
            conn.close()

    return [
        {
            'id': r[0],
            'title': r[1],
            'artist': r[2],
            'album': r[3],
            'file_path': r[4],
            'bitrate': r[5],
            'artist_id': r[6],
            'album_id': r[7],
            'image_url': image_url_fixer(r[8]) if r[8] else None,
        }
        for r in rows
    ]


@_drawing_stats
def get_overview(database, time_range: str, profile_id: Optional[int] = None) -> dict:
    """Aggregate listening stats for a time range."""
    return database.get_listening_stats(time_range, profile_id=profile_id)


@_drawing_stats
def get_top_artists(database, image_url_fixer: ImageUrlFixer, time_range: str, limit: int,
                    profile_id: Optional[int] = None) -> list[dict]:
    """Top artists by play count, enriched with image / Last.fm stats / soul_id."""
    artists = database.get_top_artists(time_range, limit, profile_id=profile_id)

    for artist in artists:
        try:
            conn = database._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(_ARTIST_BY_NAME_SQL, (_name_key(artist['name']),))
                row = cursor.fetchone()
                if row:
                    artist['image_url'] = image_url_fixer(row[0]) if row[0] else None
                    artist['global_listeners'] = row[1]
                    artist['global_playcount'] = row[2]
                    artist['soul_id'] = row[3]
                    artist['id'] = row[4]
            finally:
                conn.close()
        except Exception as e:
            logger.debug("top artists enrich failed: %s", e)

    return artists


@_drawing_stats
def get_top_albums(database, image_url_fixer: ImageUrlFixer, time_range: str, limit: int,
                   profile_id: Optional[int] = None) -> list[dict]:
    """Top albums by play count, enriched with album thumb."""
    albums = database.get_top_albums(time_range, limit, profile_id=profile_id)

    for album in albums:
        try:
            conn = database._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(_ALBUM_BY_TITLE_SQL, (album['name'],))
                row = cursor.fetchone()
                if row:
                    album['image_url'] = image_url_fixer(row[0]) if row[0] else None
                    album['id'] = row[1]
                    album['artist_id'] = row[2]
            finally:
                conn.close()
        except Exception as e:
            logger.debug("top albums enrich failed: %s", e)

    return albums


@_drawing_stats
def get_top_tracks(database, image_url_fixer: ImageUrlFixer, time_range: str, limit: int,
                   profile_id: Optional[int] = None) -> list[dict]:
    """Top tracks by play count, enriched with album thumb."""
    tracks = database.get_top_tracks(time_range, limit, profile_id=profile_id)

    for track in tracks:
        try:
            conn = database._get_connection()
            try:
                cursor = conn.cursor()
                by = _name_key(track['artist'])
                cursor.execute(_TRACK_BY_TITLE_AND_ARTIST_SQL,
                               (track['name'], by, track['artist'], by, by))
                row = cursor.fetchone()
                if row:
                    track['image_url'] = image_url_fixer(row[0]) if row[0] else None
                    track['id'] = row[1]
                    track['artist_id'] = row[2]
                    track['album_id'] = row[3]      # neighbours on it play without a fade
            finally:
                conn.close()
        except Exception as e:
            logger.debug("top tracks enrich failed: %s", e)

    return tracks


@_drawing_stats
def get_timeline(database, time_range: str, granularity: str, profile_id: Optional[int] = None) -> Any:
    """Play count per time period for chart rendering."""
    return database.get_listening_timeline(time_range, granularity, profile_id=profile_id)


@_drawing_stats
def get_genres(database, time_range: str, profile_id: Optional[int] = None) -> Any:
    """Genre distribution by play count."""
    return database.get_genre_breakdown(time_range, profile_id=profile_id)


# The three whole-library reports read every live file, every owned track or
# (db storage) every page of the database file: 3 s, 9 s and 11 s on a 300k
# library (review 5 perf). A request must not wait on that, so each answers
# from its last result and a background thread works out a new one when that
# result is older than its max age, or the library's files changed since
# (lib2_song_search_state.files_version, which the file triggers bump). An
# answer that is being refreshed says ``refreshing: true`` so the page asks
# again; a fresh one is exactly the old payload. Nothing here writes.
REPORT_MAX_AGE = {
    "library_health": 300.0,
    "library_disk_usage": 300.0,
    # table sizes move slowly, and this one reads the whole database file
    "db_storage": 1800.0,
}
# a first request waits this long for the first result (a small library has it
# at once), then answers refreshing and lets the page ask again
REPORT_FIRST_WAIT = 0.5
# a files_version change starts a new pass at most this often. an import bumps
# the counter on every file, so without a gap every 3 s poll found the result
# stale and ran the whole-library pass again, back to back, for as long as the
# import ran (review 5 W3-TU-2). inside the gap the last result is the answer.
REPORT_VERSION_GAP = 60.0
# after a failed pass, wait this long before trying again. a pass that raised
# every time started a new thread on every poll and the page said "measuring"
# forever (review 5 W3-TU-2)
REPORT_RETRY_AFTER = 60.0
_report_lock = threading.Lock()
_reports: dict = {}       # key -> (computed_at, files_version, value)
_report_jobs: dict = {}   # key -> threading.Event, set when the job ends
_report_failed: dict = {}  # key -> monotonic time of the last failed pass


def _files_version(database) -> Optional[int]:
    try:
        from core.library2.song_search import song_count_version
        conn = database._get_connection()
        try:
            return song_count_version(conn)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - no counter: the max age alone decides
        return None


def _report(name: str, database, compute: Callable[[], Any], *, scoped: bool,
            versioned: bool, seed: Optional[Callable[[], Any]] = None) -> tuple[Any, bool, bool]:
    """(value, refreshing, failed). value is None only while the first result for this
    database is still being worked out and ``seed`` has nothing either.

    ``refreshing`` is true only while a pass is running, so a page polling on
    it stops once the pass ends, whether it stored a result or failed.
    ``failed`` says the last pass raised and no newer one is running."""
    path = getattr(database, "database_path", None)
    max_age = REPORT_MAX_AGE.get(name, 0.0)
    if path is None or max_age <= 0:
        return compute(), False, False
    scope = "any"
    if scoped:
        from core.library2.sql_util import ANY_OWNER, ambient_scope
        resolved = ambient_scope()
        scope = "any" if resolved is ANY_OWNER else repr(resolved)
    key = (name, str(path), scope)
    version = _files_version(database) if versioned else None
    now = time.perf_counter()
    start = False
    with _report_lock:
        hit = _reports.get(key)
        job = _report_jobs.get(key)
        if hit is not None and job is None:
            age = now - hit[0]
            # a moved counter only counts once the last pass is a gap old
            if age < max_age and (hit[1] == version or age < REPORT_VERSION_GAP):
                return hit[2], False, False
        failed_at = _report_failed.get(key)
        if job is None and failed_at is not None and now - failed_at < REPORT_RETRY_AFTER:
            # the last pass failed just now: answer what there is and let the
            # page stop asking, instead of failing again on every poll
            if hit is not None:
                return hit[2], False, True
            return _report_seed(seed, scope), False, True
        if job is None:
            job = threading.Event()
            _report_jobs[key] = job
            start = True
    if start:
        from core.library_scope import carrying_scope

        def _refresh():
            try:
                # the counter BEFORE the read: a write landing mid-read leaves
                # an older number behind, and the next request refreshes again
                at = _files_version(database) if versioned else None
                value = compute()
                with _report_lock:
                    _reports[key] = (time.perf_counter(), at, value)
                    _report_failed.pop(key, None)
            except Exception as exc:  # noqa: BLE001 - the old result stays
                logger.warning("stats report %s failed: %s", name, exc)
                with _report_lock:
                    _report_failed[key] = time.perf_counter()
            finally:
                with _report_lock:
                    _report_jobs.pop(key, None)
                job.set()

        threading.Thread(target=carrying_scope(_refresh), name=f"stats-report-{name}",
                         daemon=True).start()
    if hit is not None:
        return hit[2], True, False
    job.wait(REPORT_FIRST_WAIT)
    with _report_lock:
        hit = _reports.get(key)
    if job.is_set():
        if hit is not None:
            return hit[2], False, False
        # the first pass already failed: nothing is on the way
        return _report_seed(seed, scope), False, True
    return _report_seed(seed, scope), True, False


def _report_seed(seed: Optional[Callable[[], Any]], scope: str) -> Any:
    if seed is None or scope != "any":
        return None
    try:
        return seed()
    except Exception:  # noqa: BLE001 - no seed, the page asks again
        return None


def _as_payload(value: Any, refreshing: bool, pending: dict, failed: bool = False) -> dict:
    payload = dict(value) if isinstance(value, dict) else dict(pending)
    if refreshing:
        payload["refreshing"] = True
    if failed:
        # the page says it could not measure, not "no tracks" (review 5 W3-TU-2)
        payload["report_failed"] = True
    return payload


def _worker_health(database) -> Optional[dict]:
    """the health the listening-stats worker last stored, to show while the
    first live result is worked out."""
    conn = database._get_connection()
    try:
        row = conn.execute("SELECT value FROM metadata WHERE key = 'stats_cache_health'").fetchone()
    finally:
        conn.close()
    value = json.loads(row[0]) if row and row[0] else None
    return value if isinstance(value, dict) and value else None


def get_library_health(database) -> dict:
    """Library health metrics."""
    value, refreshing, failed = _report("library_health", database, database.get_library_health,
                                scoped=True, versioned=True,
                                seed=lambda: _worker_health(database))
    return _as_payload(value, refreshing, {}, failed)


def get_db_storage(database) -> dict:
    """Database storage breakdown by table."""
    value, refreshing, failed = _report("db_storage", database, database.get_db_storage_stats,
                                scoped=False, versioned=False)
    pending = {"tables": [], "total_file_size": 0, "method": "dbstat"}
    if value is None:
        try:
            import os
            pending["total_file_size"] = os.path.getsize(str(database.database_path))
        except Exception:  # noqa: BLE001, S110 - the size comes with the first result
            pass
    return _as_payload(value, refreshing, pending, failed)


def get_library_disk_usage(database) -> dict:
    """On-disk size of the library, with per-format breakdown.

    Backed by `tracks.file_size` populated during the deep scan from
    media-server-reported sizes (Plex MediaPart.size, Jellyfin
    MediaSources[].Size, Navidrome <song size="...">,
    SoulSync standalone os.path.getsize).
    """
    value, refreshing, failed = _report("library_disk_usage", database, database.get_library_disk_usage,
                                scoped=True, versioned=True)
    pending = {"total_bytes": 0, "tracks_with_size": 0, "tracks_without_size": 0,
               "by_format": {}, "has_data": False}
    return _as_payload(value, refreshing, pending, failed)


@_drawing_stats
def get_recent_tracks(database, limit: int, image_url_fixer: Optional[ImageUrlFixer] = None,
                      profile_id: Optional[int] = None,
                      album_cover: Optional[Callable[[int, Optional[str]], Optional[str]]] = None) -> list[dict]:
    """Recently played tracks from listening_history.

    Joins album art through lib2_track_id when the play was matched to a
    library track (the listening-stats worker sets it; media-server plays it
    couldn't match leave it NULL, and those rows come back with image_url
    None). Art passes through ``image_url_fixer`` because server-synced thumb
    URLs need auth and die in the browser — same treatment as resolve_track.
    ``album_cover(album id, stored url)`` goes first where the album is known.
    """
    scope = stats_owner_clause(listening_owner(database, profile_id), 'lh')
    conn = database._get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT lh.title, lh.artist, lh.album, lh.played_at, lh.duration_ms,
                   lh.server_source, al.image_url,
                   COALESCE(ar.canonical_artist_id, ar.id), al.id
            FROM listening_history lh
            -- Upstream's 50cd0aa4e added CAST(lh.db_track_id AS TEXT) here: its
            -- tracks.id is TEXT (plex rating keys) against an INTEGER history
            -- column, so sqlite gave the column numeric affinity and every
            -- history row scanned the whole table (54 s per dashboard load).
            -- The lib2 join cannot hit that: lib2_tracks.id and
            -- listening_history.lib2_track_id are both INTEGER, and
            -- idx_listening_lib2_track covers the history side. No CAST.
            LEFT JOIN lib2_tracks t ON t.id = lh.lib2_track_id
            LEFT JOIN lib2_albums al ON al.id = t.album_id
            LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE {scope}
            ORDER BY lh.played_at DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = cursor.fetchall()
    finally:
        conn.close()

    return [
        {
            'title': row[0],
            'artist': row[1],
            'album': row[2],
            'played_at': row[3],
            'duration_ms': row[4],
            'server_source': row[5],
            'image_url': (album_cover(row[8], row[6]) if album_cover and row[8]
                          else image_url_fixer(row[6]) if image_url_fixer and row[6] else row[6] or None),
            # The library artist PK when the play was matched — lets the
            # dashboard band jump straight to the artist page, no name lookup.
            'artist_db_id': row[7],
            'album_id': row[8],
        }
        for row in rows
    ]


@_drawing_stats
def get_listening_events(
    database,
    image_url_fixer: Optional[ImageUrlFixer],
    *,
    time_range: str,
    filter_type: str,
    date: Optional[str] = None,
    weekday: Optional[int] = None,
    hour: Optional[int] = None,
    limit: int = 100,
    profile_id: Optional[int] = None,
) -> dict:
    """Listening-history rows behind a clicked stats chart segment."""
    limit = max(1, min(int(limit or 100), 250))
    where = database._listening_time_filter(time_range, alias='lh',
                                            owner=listening_owner(database, profile_id))
    clauses: list[str] = []
    params: list[Any] = []
    title = tr('stats.server.listeningDetails')

    if filter_type == 'date':
        if not date:
            raise ValueError('date is required')
        if _is_month_bucket(date):
            # local month bounds, moved to utc so the played_at index still works
            clauses.append("lh.played_at >= datetime(? || '-01', 'utc')")
            clauses.append("lh.played_at < datetime(? || '-01', '+1 month', 'utc')")
            params.extend([date, date])
            title = date
        elif _is_day_bucket(date):
            clauses.append("lh.played_at >= datetime(?, 'utc')")
            clauses.append("lh.played_at < datetime(?, '+1 day', 'utc')")
            params.extend([date, date])
            title = date
        else:
            raise ValueError('date must be YYYY-MM-DD or YYYY-MM')
    elif filter_type == 'weekday_hour':
        if weekday is None or hour is None:
            raise ValueError('weekday and hour are required')
        weekday_i = int(weekday)
        hour_i = int(hour)
        if not (0 <= weekday_i <= 6 and 0 <= hour_i <= 23):
            raise ValueError('weekday/hour out of range')
        # local hours, like the clock it drills into (played_at is utc)
        clauses.append("CAST(strftime('%w', lh.played_at, 'localtime') AS INTEGER) = ?")
        clauses.append("CAST(strftime('%H', lh.played_at, 'localtime') AS INTEGER) = ?")
        params.extend([weekday_i, hour_i])
        title = tr('stats.server.weekdayHour',
                   day=tr(f'stats.server.weekday.{weekday_i}'),
                   hour=f'{hour_i:02d}:00')
    elif filter_type == 'hour':
        if hour is None:
            raise ValueError('hour is required')
        hour_i = int(hour)
        if not (0 <= hour_i <= 23):
            raise ValueError('hour out of range')
        clauses.append("CAST(strftime('%H', lh.played_at, 'localtime') AS INTEGER) = ?")
        params.append(hour_i)
        title = f"{hour_i:02d}:00"
    else:
        raise ValueError('unsupported filter type')

    if clauses:
        where = f"{where} AND {' AND '.join(clauses)}"

    conn = database._get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            WITH picked AS (
                SELECT lh.id
                FROM listening_history lh
                {where}
                ORDER BY lh.played_at DESC
                LIMIT ?
            )
            -- INT-02: `lib2_track_id` is the catalogue link. Both writers of
            -- the catalogue id — the media-server importer and the Last.fm one
            -- — fill that column; `db_track_id` is the media server's OWN id
            -- namespace. Joining the catalogue on it left every chart detail
            -- without cover, artist link and track link, and on a numeric
            -- collision pointed at somebody else's row. `get_recent_tracks`
            -- already reads the right column; this is the same contract.
            SELECT lh.title, lh.artist, lh.album, lh.played_at, lh.duration_ms,
                   lh.server_source, al.image_url,
                   COALESCE(ar.canonical_artist_id, ar.id), t.id AS db_track_id
            FROM picked
            JOIN listening_history lh ON lh.id = picked.id
            LEFT JOIN lib2_tracks t ON t.id = lh.lib2_track_id
            LEFT JOIN lib2_albums al ON al.id = t.album_id
            LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            ORDER BY lh.played_at DESC
            """,
            params + [limit + 1],
        )
        rows = cursor.fetchall()
        has_more = len(rows) > limit
        if has_more:
            rows = rows[:limit]
        total = len(rows)
    finally:
        conn.close()

    image_url_cache: dict[str, Optional[str]] = {}

    def _normalize_event_image(url: str | None) -> str | None:
        if not url:
            return None
        if not image_url_fixer:
            return url
        if url not in image_url_cache:
            image_url_cache[url] = image_url_fixer(url)
        return image_url_cache[url]

    items = [
        {
            'title': row[0],
            'artist': row[1],
            'album': row[2],
            'played_at': row[3],
            'duration_ms': row[4],
            'server_source': row[5],
            'image_url': _normalize_event_image(row[6]),
            'artist_db_id': row[7],
            'db_track_id': row[8],
        }
        for row in rows
    ]
    return {'title': title, 'total': total, 'limit': limit, 'has_more': has_more, 'items': items}


def _is_day_bucket(value: str) -> bool:
    return len(value) == 10 and value[4] == '-' and value[7] == '-'


def _is_month_bucket(value: str) -> bool:
    return len(value) == 7 and value[4] == '-'

def resolve_track(database, image_url_fixer: ImageUrlFixer, title: str, artist: str) -> Optional[dict]:
    """Resolve a track by title+artist to its file_path / metadata. Returns None if not found."""
    conn = database._get_connection()
    try:
        cursor = conn.cursor()
        artist_key = _name_key(artist)
        cursor.execute(
            _PLAYABLE_TRACK_SQL,
            (title.strip(), artist_key, artist.strip(), artist_key, artist_key))
        row = cursor.fetchone()
    finally:
        conn.close()

    if not row:
        return None

    return {
        'id': row[0],
        'title': row[1],
        'file_path': row[2],
        'bitrate': row[3],
        'duration': row[4],
        'artist_name': row[5],
        'album_title': row[6],
        'image_url': image_url_fixer(row[7]) if row[7] else None,
        'artist_id': row[8],
        'album_id': row[9],
        # The player takes the v2 ids by their own names (iss29-B08): its
        # "Go to artist" button then routes straight into the Library page
        # instead of going through the artist-detail redirect.
        'lib2_track_id': row[0],
        'lib2_artist_id': row[8],
    }


def trigger_listening_sync(worker) -> None:
    """Spawn a daemon thread that runs the worker's poll loop once.

    Caller is responsible for verifying worker is not None before calling.
    """
    def _do_sync():
        try:
            logger.info("[Stats Sync] Starting manual poll...")
            worker._poll()
            worker.stats['polls_completed'] += 1
            worker.stats['last_poll'] = time.strftime('%Y-%m-%d %H:%M:%S')
            logger.info("[Stats Sync] Manual poll completed")
        except Exception as e:
            logger.error(f"[Stats Sync] Manual poll failed: {e}")
            traceback.print_exc()
            logger.error(f"Manual stats sync failed: {e}")

    threading.Thread(target=_do_sync, daemon=True).start()


def get_listening_status(worker) -> dict:
    """Worker status dict. Returns disabled-state shape if worker is None."""
    if worker is None:
        return {
            'enabled': False,
            'running': False,
            'paused': False,
            'idle': False,
            'current_item': None,
            'stats': {},
        }
    return worker.get_stats()



_STREAK_FIRST_WINDOW_DAYS = 64


def _listening_streak(cursor, scope: str, today: date) -> int:
    """consecutive days with a play, counting back from today. a streak stays
    alive through today when yesterday has plays.

    only reads recent days. it used to pull the date of every play ever made
    to answer a question about the last few. the window doubles until the
    streak ends inside it, so a years-long streak still counts in full. the
    2 day margin covers the local day landing off the utc text the index
    range compares."""
    window = _STREAK_FIRST_WINDOW_DAYS
    while True:
        since = (today - timedelta(days=window + 2)).isoformat()
        cursor.execute(
            f"""SELECT DISTINCT date(lh.played_at, 'localtime')
                FROM listening_history lh
                WHERE lh.played_at >= ? AND {scope}""",
            (since,),
        )
        play_days = {row[0] for row in cursor.fetchall()}
        streak = 0
        day = today
        if day.isoformat() not in play_days:
            day -= timedelta(days=1)
        while day.isoformat() in play_days:
            streak += 1
            day -= timedelta(days=1)
        if day > today - timedelta(days=window):
            return streak
        # the streak ran to the window's edge, it may go further back
        cursor.execute(
            f"""SELECT 1 FROM listening_history lh
                WHERE lh.played_at < ? AND {scope} LIMIT 1""",
            (since,),
        )
        if cursor.fetchone() is None:
            return streak
        window *= 4


def _library_artist_picture(cursor, name) -> Optional[str]:
    """SoulSync's own artwork route for the library artist of that name, or
    None. The route serves the cached picture, so nothing here is fetched."""
    if not name:
        return None
    try:
        from core.library2.artist_lookup import artist_ids_named
        row = artist_ids_named(cursor, name, where="COALESCE(image_url, '') <> ''")[:1] or None
    except Exception:  # noqa: BLE001 - no catalogue yet
        return None
    return f"/api/library/v2/artwork/artist/{int(row[0])}" if row else None


def _library_album_cover(cursor, title) -> Optional[str]:
    """SoulSync's own artwork route for a library album of that title, or None."""
    if not title:
        return None
    try:
        cursor.execute(
            "SELECT id FROM lib2_albums WHERE title = ? COLLATE NOCASE "
            "AND COALESCE(image_url, '') <> '' ORDER BY id LIMIT 1", (str(title),))
        row = cursor.fetchone()
    except Exception:  # noqa: BLE001 - no catalogue yet
        return None
    return f"/api/library/v2/artwork/album/{int(row[0])}" if row else None


@_drawing_stats
def get_weekly_digest(database, profile_id: Optional[int] = None) -> dict:
    """This-week listening digest for the dashboard banner.

    Today and the 6 days before it, the stats page's own 7d range
    (listening_scope.range_start_sql), so the banner can never disagree with
    it about what "this week" means. (played_at is stored utc; the
    day buckets below read it with 'localtime', the day the user actually
    listened.)

    Owner-scoped throughout: a profile only ever sees its own pile.

    Returns totals, the top artist, new discoveries (distinct artists whose
    first-ever play falls inside the window), the listening streak in days,
    the ISO date range, and 7 daily hour buckets oldest-first for the banner
    chart. ``tracks_played`` is 0 when there is nothing to show — the banner
    renders nothing in that case (the calm-page rule).
    """
    owner = listening_owner(database, profile_id)
    scope = stats_owner_clause(owner, 'lh')
    week_start = range_start_sql('7d')
    before_from, before_to = range_before_sql('7d') or ('', '')
    window = f"lh.played_at >= {week_start}"
    # the + keeps sqlite off idx_listening_artist. "artist IS NOT NULL" reads
    # as a range on that index, so without it sqlite walked every play ever
    # made through the artist index just to find this week's. 23 s on 150k
    # plays, 8 ms reading the week off the played_at index instead.
    artist_present = "+lh.artist IS NOT NULL AND TRIM(lh.artist) <> ''"

    conn = database._get_connection()
    try:
        cursor = conn.cursor()

        cursor.execute(
            f"""SELECT COUNT(*), COALESCE(SUM({play_duration_sql('lh')}), 0)
                FROM listening_history lh WHERE {window} AND {scope}"""
        )
        total_row = cursor.fetchone()

        cursor.execute(
            f"""SELECT lh.artist, COUNT(*) AS c
                FROM listening_history lh
                WHERE {window} AND {scope} AND {artist_present}
                GROUP BY +lh.artist ORDER BY c DESC, lh.artist ASC LIMIT 1"""
        )
        top_row = cursor.fetchone()

        # a discovery is an artist played this week and never before it. take
        # this week's artists off the played_at index, then ask the artist
        # index once each whether an older play exists. grouping the whole
        # history by artist to find each one's first play read every row.
        cursor.execute(
            f"""WITH week AS MATERIALIZED (
                    SELECT lh.artist AS artist FROM listening_history lh
                    WHERE {window} AND {scope} AND {artist_present}
                    GROUP BY +lh.artist
                )
                SELECT COUNT(*) FROM week
                WHERE NOT EXISTS (
                    SELECT 1 FROM listening_history o
                    WHERE o.artist = week.artist AND {stats_owner_clause(owner, 'o')}
                      AND +o.played_at < {week_start}
                )"""
        )
        discoveries = cursor.fetchone()[0] or 0

        cursor.execute(
            f"""SELECT date(lh.played_at, 'localtime') AS d, COALESCE(SUM({play_duration_sql('lh')}), 0),
                       COUNT(*)
                FROM listening_history lh
                WHERE {window} AND {scope}
                GROUP BY d"""
        )
        day_rows = cursor.fetchall()
        day_ms = {row[0]: row[1] for row in day_rows}
        day_plays = {row[0]: row[2] for row in day_rows}

        # the week before this one, for "more than last week". the same
        # played_at index, the next seven days back
        cursor.execute(
            f"""SELECT COALESCE(SUM({play_duration_sql('lh')}), 0)
                FROM listening_history lh
                WHERE lh.played_at >= {before_from}
                  AND lh.played_at < {before_to} AND {scope}"""
        )
        previous_ms = cursor.fetchone()[0] or 0

        # the album each day was mostly made of, and the week's three
        album_present = "+lh.album IS NOT NULL AND TRIM(lh.album) <> ''"
        cursor.execute(
            f"""SELECT date(lh.played_at, 'localtime') AS d, lh.album, COUNT(*) AS c
                FROM listening_history lh
                WHERE {window} AND {scope} AND {album_present}
                GROUP BY d, LOWER(lh.album) ORDER BY d ASC, c DESC, lh.album ASC"""
        )
        day_album: dict = {}
        for day_key, album_name, _count in cursor.fetchall():
            day_album.setdefault(day_key, album_name)
        cursor.execute(
            f"""SELECT lh.album, lh.artist, COUNT(*) AS c
                FROM listening_history lh
                WHERE {window} AND {scope} AND {album_present}
                GROUP BY LOWER(lh.album), LOWER(COALESCE(lh.artist, ''))
                ORDER BY c DESC, lh.album ASC LIMIT 3"""
        )
        repeat_rows = cursor.fetchall()
        covers: dict = {}
        for title in {*day_album.values(), *(row[0] for row in repeat_rows)}:
            covers[title] = _library_album_cover(cursor, title)
        on_repeat = [{'name': row[0], 'artist': row[1], 'play_count': row[2],
                      'image_url': covers.get(row[0])} for row in repeat_rows]

        today = date.today()
        streak = _listening_streak(cursor, scope, today)
        # while the connection is open: asked after the close it found nothing
        top_artist_image = _library_artist_picture(cursor, top_row[0] if top_row else None)
    finally:
        conn.close()

    daily = []
    for back in range(6, -1, -1):
        day = today - timedelta(days=back)
        key = day.isoformat()
        daily.append({
            'date': key,
            'day': 'mtwtfss'[day.weekday()],
            'hours': round((day_ms.get(key) or 0) / 3_600_000, 1),
            'tracks': day_plays.get(key) or 0,
            # the album played most that day, and its cover when the library has one
            'album': day_album.get(key),
            'cover': covers.get(day_album.get(key)) if day_album.get(key) else None,
        })

    return {
        'tracks_played': total_row[0] or 0,
        'time_ms': total_row[1] or 0,
        'top_artist': top_row[0] if top_row else None,
        # the library's own picture of that artist, when it holds one
        'top_artist_image': top_artist_image,
        'discoveries': discoveries,
        'streak_days': streak,
        'start_date': (today - timedelta(days=6)).isoformat(),
        'end_date': today.isoformat(),
        'daily': daily,
        'previous_time_ms': previous_ms,
        'on_repeat': on_repeat,
    }
