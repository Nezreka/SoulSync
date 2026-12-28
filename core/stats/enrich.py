"""Attach images and IDs to cached stats result sets.

Lifted out of ``ListeningStatsWorker`` so the Year in Listening surface can use
the SAME enrichment. The year is cached by the worker but computed live on a
cache miss, and an enrichment that only existed on the worker meant the live
path returned rows with no artwork — a page that looks broken on exactly the
install (fresh, or just restarted) least able to explain why.
"""

from __future__ import annotations

import json

from utils.logging_config import get_logger

logger = get_logger("stats_enrich")

# Result-set keys holding ARTIST rows. `discoveries` is the year's
# newly-found artists; it wants the same image + id treatment as top_artists,
# because the surface makes those rows clickable through to artist detail.
ARTIST_LIST_KEYS = ('top_artists', 'discoveries')


def _name_key(name) -> str:
    """Return the same indexed, Unicode-aware artist key as Library v2."""
    from core.library2.importer import normalize_name

    return normalize_name(str(name or ''))


def _fold(text) -> str:
    """Python casefold. SQLite LOWER() folds A-Z only, so it is not a key."""
    return str(text or '').casefold()


def _sqlite_fold(text) -> str:
    """What SQLite LOWER() returns, so the LOWER() index can still be used."""
    from core.library2.title_match import sqlite_lower

    return sqlite_lower(text)


def enrich_stats_items(db, cache):
    """Add image URLs, IDs, and Last.fm data to cached stats items.

    Previously ran one SELECT per artist / album / track entry. Now each
    of the three lists is resolved with a single batched IN query so
    cache rebuilds scale with the number of result sets, not with the
    number of items in them.
    """
    # Every artist-shaped list in one pass, so a discovery and a top artist
    # can never resolve to different images for the same name.
    top_artists = [row for key in ARTIST_LIST_KEYS for row in (cache.get(key) or [])]
    top_albums = cache.get('top_albums') or []
    top_tracks = cache.get('top_tracks') or []

    if not (top_artists or top_albums or top_tracks):
        return

    # Normalize image URLs HERE, at cache-build time, not on every /api/stats/cached
    # read. normalize_image_url registers each URL in the image cache (a SQLite write
    # under a lock) — doing that per-request made the "instant" stats endpoint take ~20s
    # on HDD-backed installs (#935). Done once per background rebuild it's off the hot path,
    # and the read just returns the already-browser-safe URLs.
    from core.metadata import normalize_image_url as _fix_image

    conn = None
    try:
        conn = db._get_connection()
        cursor = conn.cursor()

        # ---- artist-shaped rows: match by Library v2's normalized key ----
        if top_artists:
            unique_names = {_name_key(a.get('name')) for a in top_artists
                            if a.get('name')}
            artist_rows = {}
            if unique_names:
                name_list = list(unique_names)
                chunk = 500
                for i in range(0, len(name_list), chunk):
                    sub = name_list[i:i + chunk]
                    placeholders = ','.join(['?'] * len(sub))
                    cursor.execute(
                        f"""
                        SELECT name_key, image_url,
                               COALESCE(canonical_artist_id, id),
                               json_extract(enrichment, '$.lastfm.listeners'),
                               json_extract(enrichment, '$.lastfm.playcount'),
                               soul_id
                        FROM lib2_artists
                        WHERE name_key IN ({placeholders})
                        ORDER BY (canonical_artist_id IS NOT NULL), id
                        """,
                        sub,
                    )
                    for row in cursor.fetchall():
                        # Keep first match per lowered name (LIMIT 1 equiv).
                        artist_rows.setdefault(row[0], row)

            for artist in top_artists:
                key = _name_key(artist.get('name'))
                r = artist_rows.get(key)
                if r:
                    artist['image_url'] = _fix_image(r[1]) or None
                    artist['id'] = r[2]
                    artist['global_listeners'] = r[3]
                    artist['global_playcount'] = r[4]
                    artist['soul_id'] = r[5]

        # ---- top_albums: indexed LOWER() probe, then casefold ----
        # SQLite LOWER() folds A-Z only. The probe uses that fold so the
        # index still answers an ASCII title and a Cyrillic title whose case
        # already matches the row. The result is keyed by Python casefold,
        # and a Cyrillic title the probe missed is read back through the
        # artist's name_key.
        if top_albums:
            titles = [a.get('name') or '' for a in top_albums]
            unique_titles = {_sqlite_fold(t) for t in titles if t}
            album_rows = {}
            if unique_titles:
                title_list = list(unique_titles)
                chunk = 500
                for i in range(0, len(title_list), chunk):
                    sub = title_list[i:i + chunk]
                    placeholders = ','.join(['?'] * len(sub))
                    cursor.execute(
                        f"""
                        SELECT al.title, al.image_url, al.id,
                               COALESCE(ar.canonical_artist_id, ar.id), ar.name_key
                        FROM lib2_albums al
                        JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                        WHERE LOWER(al.title) IN ({placeholders})
                        """,
                        sub,
                    )
                    for row in cursor.fetchall():
                        album_rows.setdefault(_fold(row[0]), row)
                        # two albums called "Greatest Hits": the artist's own
                        album_rows.setdefault((_fold(row[0]), row[4]), row)
            missing_album_artists = sorted({
                _name_key(a.get('artist') or a.get('artist_name'))
                for a in top_albums
                if a.get('name') and not str(a.get('name')).isascii()
                and _fold(a.get('name')) not in album_rows
                and (a.get('artist') or a.get('artist_name'))
            })
            if missing_album_artists:
                placeholders = ','.join(['?'] * len(missing_album_artists))
                cursor.execute(
                    f"""
                    SELECT al.title, al.image_url, al.id,
                           COALESCE(ar.canonical_artist_id, ar.id)
                    FROM lib2_albums al
                    JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE ar.name_key IN ({placeholders})
                    """,
                    missing_album_artists,
                )
                for row in cursor.fetchall():
                    album_rows.setdefault(_fold(row[0]), row)

            for album in top_albums:
                title = _fold(album.get('name'))
                by = _name_key(album.get('artist') or album.get('artist_name'))
                r = album_rows.get((title, by)) or album_rows.get(title)
                if r:
                    album['image_url'] = _fix_image(r[1]) or None
                    album['id'] = r[2]
                    album['artist_id'] = r[3]

        # ---- top_tracks: (sqlite title fold, artist name_key) ----
        if top_tracks:
            pairs = set()
            for t in top_tracks:
                name = _sqlite_fold(t.get('name') or '')
                artist = _name_key(t.get('artist'))
                if name:
                    pairs.add((name, artist))
            track_rows = {}
            if pairs:
                pair_list = list(pairs)
                chunk = 500
                for i in range(0, len(pair_list), chunk):
                    sub = pair_list[i:i + chunk]
                    placeholders = ','.join(['(?,?)'] * len(sub))
                    flat = [v for pair in sub for v in pair]
                    cursor.execute(
                        f"""
                        SELECT t.title, ar.name_key,
                               al.image_url, t.id,
                               COALESCE(ar.canonical_artist_id, ar.id), al.id
                        FROM lib2_tracks t
                        JOIN lib2_albums al ON al.id = t.album_id
                        JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                        WHERE (LOWER(t.title), ar.name_key) IN ({placeholders})
                        """,
                        flat,
                    )
                    for row in cursor.fetchall():
                        track_rows.setdefault((_fold(row[0]), row[1]), row)
            missing_track_artists = sorted({
                _name_key(t.get('artist'))
                for t in top_tracks
                if t.get('name') and not str(t.get('name')).isascii()
                and (_fold(t.get('name')), _name_key(t.get('artist'))) not in track_rows
                and t.get('artist')
            })
            if missing_track_artists:
                placeholders = ','.join(['?'] * len(missing_track_artists))
                cursor.execute(
                    f"""
                    SELECT t.title, ar.name_key,
                           al.image_url, t.id,
                           COALESCE(ar.canonical_artist_id, ar.id), al.id
                    FROM lib2_tracks t
                    JOIN lib2_albums al ON al.id = t.album_id
                    JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE ar.name_key IN ({placeholders})
                    """,
                    missing_track_artists,
                )
                for row in cursor.fetchall():
                    track_rows.setdefault((_fold(row[0]), row[1]), row)

            # a song by several names ("Ada, Bo") or on a sampler: the artist
            # of the album isn't who the play names, the song's own line is
            others = sorted({
                _sqlite_fold(t.get('name')) for t in top_tracks
                if t.get('name') and t.get('artist')
                and (_fold(t.get('name')), _name_key(t.get('artist'))) not in track_rows
            })
            by_credit = {}
            for i in range(0, len(others), 500):
                sub = others[i:i + 500]
                cursor.execute(
                    f"""
                    SELECT t.title, t.track_artist,
                           al.image_url, t.id,
                           COALESCE(ar.canonical_artist_id, ar.id), al.id,
                           (SELECT json_group_array(credit.name_key) FROM lib2_track_artists ta
                              JOIN lib2_artists credit ON credit.id = ta.artist_id
                             WHERE ta.track_id = t.id)
                    FROM lib2_tracks t
                    JOIN lib2_albums al ON al.id = t.album_id
                    JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE LOWER(t.title) IN ({','.join(['?'] * len(sub))})
                    ORDER BY t.id
                    """,
                    sub,
                )
                for row in cursor.fetchall():
                    for who in (_name_key(row[1]), *json.loads(row[6] or '[]')):
                        if who:
                            by_credit.setdefault((_fold(row[0]), who), row)

            for track in top_tracks:
                key = (_fold(track.get('name')), _name_key(track.get('artist')))
                r = track_rows.get(key) or by_credit.get(key)
                if r:
                    track['image_url'] = _fix_image(r[2]) or None
                    track['id'] = r[3]
                    track['artist_id'] = r[4]
                    track['album_id'] = r[5]
    except Exception as e:
        logger.error(f"Error enriching stats items: {e}")
    finally:
        if conn:
            conn.close()
