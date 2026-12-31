"""
ListenBrainz Cache Manager
Handles caching of ListenBrainz playlists and tracks in local database
"""

import sqlite3
import json
from typing import List, Dict, Optional
from datetime import datetime
from pathlib import Path
from utils.logging_config import get_logger
from core import listenbrainz_neighbours
from core.listenbrainz_client import ListenBrainzClient
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = get_logger("listenbrainz_manager")

# a radio playlist names who picked its tracks: last.fm, or deezer's artist
# radio when last.fm refused the key (pro only from 1 december 2026)
RADIO_SOURCE_NAMES = {'lastfm': 'Last.fm', 'deezer': 'Deezer'}


def radio_playlist_title(seed_track: str, seed_artist: str, source: str = 'lastfm') -> str:
    return f"{RADIO_SOURCE_NAMES.get(source, 'Last.fm')} Radio: {seed_track} by {seed_artist}"


def _recording_mbid(track: Dict) -> Optional[str]:
    for identifier in track.get('identifier', []):
        if 'musicbrainz.org/recording/' in identifier:
            return identifier.split('/')[-1]
    return None


def _song_key(recording_mbid: Optional[str], title: str, artist: str):
    """what makes two playlist rows the same song: the recording, or the
    name when listenbrainz doesn't know the recording"""
    return recording_mbid or (title, artist)


class ListenBrainzManager:
    """Manages caching of ListenBrainz data in local database"""

    def __init__(self, db_path: str, profile_id: int = 1, token: str = None, base_url: str = None):
        self.db_path = db_path
        self.profile_id = profile_id
        self.client = ListenBrainzClient(token=token, base_url=base_url)
        self._ensure_tables()

    def _ensure_tables(self):
        """Ensure ListenBrainz tables exist in the database"""
        conn = self._get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS listenbrainz_playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_mbid TEXT NOT NULL,
                title TEXT NOT NULL,
                creator TEXT,
                playlist_type TEXT NOT NULL,
                track_count INTEGER DEFAULT 0,
                annotation_data TEXT,
                profile_id INTEGER DEFAULT 1,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                cached_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(playlist_mbid, profile_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS listenbrainz_tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_id INTEGER NOT NULL,
                position INTEGER NOT NULL,
                track_name TEXT NOT NULL,
                artist_name TEXT NOT NULL,
                album_name TEXT NOT NULL,
                duration_ms INTEGER DEFAULT 0,
                recording_mbid TEXT,
                release_mbid TEXT,
                album_cover_url TEXT,
                additional_metadata TEXT,
                FOREIGN KEY (playlist_id) REFERENCES listenbrainz_playlists (id) ON DELETE CASCADE,
                UNIQUE(playlist_id, position)
            )
        """)
        # when listenbrainz made the playlist: two of a series can share a
        # title (this week's and "last week's" exploration, #2291)
        cursor.execute("PRAGMA table_info(listenbrainz_playlists)")
        if "source_created" not in {r[1] for r in cursor.fetchall()}:
            try:
                cursor.execute("ALTER TABLE listenbrainz_playlists ADD COLUMN source_created TEXT")
            except sqlite3.OperationalError as e:
                # discover asks for several shelves at once: another request
                # added it between the look and here
                if "duplicate column" not in str(e).lower():
                    conn.close()
                    raise
        conn.commit()
        conn.close()

    def _get_db_connection(self):
        """Get database connection. It waits for the write lock as long as the
        rest of the app does, sqlite3's own default is 5 s"""
        return sqlite3.connect(self.db_path, timeout=30.0)

    def update_all_playlists(self) -> Dict:
        """
        Update all ListenBrainz playlists (created_for, user, collaborative)
        Returns summary of updates
        """
        if not self.client.is_authenticated():
            logger.warning("ListenBrainz not authenticated, skipping update")
            return {
                "success": False,
                "error": "Not authenticated"
            }

        logger.info("Starting ListenBrainz playlists update...")

        summary = {
            "created_for": {"updated": 0, "skipped": 0, "new": 0},
            "user": {"updated": 0, "skipped": 0, "new": 0},
            "collaborative": {"updated": 0, "skipped": 0, "new": 0}
        }

        # Fetch all playlist types
        playlist_types = [
            ("created_for", self.client.get_playlists_created_for_user),
            ("user", self.client.get_user_playlists),
            ("collaborative", self.client.get_collaborative_playlists)
        ]

        for playlist_type, fetch_func in playlist_types:
            try:
                playlists = fetch_func()
                logger.info(f"Fetched {len(playlists)} {playlist_type} playlists")

                for playlist in playlists:
                    result = self._update_playlist(playlist, playlist_type)
                    if result == "updated":
                        summary[playlist_type]["updated"] += 1
                    elif result == "skipped":
                        summary[playlist_type]["skipped"] += 1
                    elif result == "new":
                        summary[playlist_type]["new"] += 1

            except Exception as e:
                logger.error(f"Error updating {playlist_type} playlists: {e}")

        # and one listenbrainz doesn't make: what listeners like you play
        try:
            summary["neighbours"] = {"updated": 0, "skipped": 0, "new": 0}
            summary["neighbours"][listenbrainz_neighbours.update(self)] += 1
        except Exception as e:
            logger.error(f"Error updating the music neighbours: {e}")

        # Cleanup old playlists (keep only 4 most recent per type)
        self._cleanup_old_playlists()

        logger.info(f"ListenBrainz update complete: {summary}")
        return {
            "success": True,
            "summary": summary
        }

    def refresh_playlist(self, playlist_mbid: str) -> Dict:
        """Targeted single-playlist refresh.

        Reads the cached ``playlist_type`` for the MBID, refetches the
        playlist from ListenBrainz, runs the result through
        ``_update_playlist`` (the same upsert path ``update_all_playlists``
        uses). Faster than ``update_all_playlists`` when only one
        playlist needs refreshing (no per-type list pulls, no cleanup
        sweep, no rolling-series re-walk) — the original API was wired
        up as the only entry-point even though most callers refresh
        exactly one playlist.

        Returns
        -------
        Dict with ``success`` (bool), ``result`` ("updated"/"skipped"/"new")
        on success, or ``error`` (str) on failure. Caller is expected
        to log + surface any failure — the manager does NOT silently
        swallow exceptions.
        """
        if not self.client.is_authenticated():
            logger.warning("ListenBrainz not authenticated, skipping refresh")
            return {"success": False, "error": "Not authenticated"}

        if not playlist_mbid:
            return {"success": False, "error": "No playlist_mbid provided"}

        if playlist_mbid == listenbrainz_neighbours.PLAYLIST_ID:
            return {"success": True, "result": listenbrainz_neighbours.update(self),
                    "playlist_mbid": playlist_mbid, "playlist_type": listenbrainz_neighbours.TYPE}

        conn = self._get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT playlist_type FROM listenbrainz_playlists
                WHERE playlist_mbid = ? AND profile_id = ?
                """,
                (playlist_mbid, self.profile_id),
            )
            row = cursor.fetchone()
        finally:
            conn.close()

        # ``user`` is the safest default when the playlist isn't in
        # cache yet — it maps to the simplest insert path in
        # ``_update_playlist`` without triggering created-for-specific
        # cleanup logic.
        playlist_type = row[0] if row else "user"

        logger.info(
            f"Refreshing single LB playlist {playlist_mbid} (type={playlist_type})"
        )

        full_playlist = self.client.get_playlist_details(playlist_mbid)
        if not full_playlist:
            logger.warning(f"LB returned no data for playlist {playlist_mbid}")
            return {"success": False, "error": "Playlist not found upstream"}

        result = self._update_playlist(full_playlist, playlist_type)
        return {
            "success": True,
            "result": result,
            "playlist_mbid": playlist_mbid,
            "playlist_type": playlist_type,
        }

    def sync_created_for_index(self) -> Dict:
        """Cache any created-for playlist LB has that we don't have yet.

        One list call, plus a detail fetch per genuinely new MBID —
        already-cached playlists are left alone (``refresh_playlist``
        owns those). Rolling-series refreshes call this before
        resolving their latest member: new weekly / yearly periods
        otherwise only enter the cache via ``update_all_playlists``,
        whose only scheduled caller is the watchlist auto-scan, and
        that returns early when the watchlist is empty — freezing the
        rolling mirrors on whatever period was cached last.

        Returns
        -------
        Dict with ``success`` (bool) and ``new`` (int) on success, or
        ``error`` (str) on failure.
        """
        if not self.client.is_authenticated():
            return {"success": False, "error": "Not authenticated"}

        playlists = self.client.get_playlists_created_for_user()

        conn = self._get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT playlist_mbid FROM listenbrainz_playlists WHERE profile_id = ?",
                (self.profile_id,),
            )
            cached = {row[0] for row in cursor.fetchall()}
        finally:
            conn.close()

        new = 0
        for playlist in playlists:
            meta = playlist.get('playlist', playlist)
            mbid = meta.get('identifier', '').split('/')[-1]
            if not mbid or mbid in cached:
                continue
            if self._update_playlist(playlist, "created_for") == "new":
                new += 1

        if new:
            logger.info(f"Cached {new} new created-for ListenBrainz playlist(s)")
            self._cleanup_old_playlists()

        return {"success": True, "new": new}

    def _update_playlist(self, playlist_data: Dict, playlist_type: str) -> str:
        """
        Update a single playlist. Returns 'updated', 'skipped', or 'new'
        Implements smart comparison to avoid unnecessary updates
        """
        # Extract playlist metadata
        playlist = playlist_data.get('playlist', playlist_data)
        playlist_mbid = playlist.get('identifier', '').split('/')[-1]

        if not playlist_mbid:
            logger.warning("Playlist missing MBID, skipping")
            return "skipped"

        title = playlist.get('title', 'Untitled')
        creator = playlist.get('creator', 'ListenBrainz')

        # Check if playlist has tracks - if not, fetch full details
        tracks = playlist.get('track', [])
        if not tracks:
            logger.debug(f"Fetching full details for playlist '{title}'...")
            full_playlist = self.client.get_playlist_details(playlist_mbid)
            if not full_playlist:
                # a failed fetch, not an empty playlist: keep the songs we have
                # (one we don't have yet is picked up by the next update)
                logger.warning(f"No details for playlist '{title}', keeping what is cached")
                return "skipped"
            playlist = full_playlist.get('playlist', full_playlist)
            tracks = playlist.get('track', [])

        track_count = len(tracks)

        # Check if playlist exists in database
        conn = self._get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id, track_count, last_updated
            FROM listenbrainz_playlists
            WHERE playlist_mbid = ? AND profile_id = ?
        """, (playlist_mbid, self.profile_id))

        existing = cursor.fetchone()

        # Smart comparison: check if update is needed
        if existing:
            db_id, db_track_count, last_updated = existing

            # skip when it holds the same songs in the same order. the count
            # alone missed one song swapped for another
            cursor.execute("""
                SELECT recording_mbid, track_name, artist_name FROM listenbrainz_tracks
                WHERE playlist_id = ? ORDER BY position
            """, (db_id,))
            cached = [_song_key(*row) for row in cursor.fetchall()]
            incoming = [_song_key(_recording_mbid(t), t.get('title', 'Unknown Track'),
                                  t.get('creator', 'Unknown Artist')) for t in tracks]
            if db_track_count == track_count and cached == incoming:
                logger.debug(f"Playlist '{title}' unchanged, skipping")
                # Even on the skip path, make sure the rolling-series
                # mirror placeholder exists — otherwise users whose LB
                # cache never has "changed" updates would never see the
                # rolling Auto-Sync entries appear.
                self._ensure_rolling_series_mirror(cursor, title)
                conn.commit()
                conn.close()
                return "skipped"

            logger.info(f"Playlist '{title}' changed ({db_track_count} → {track_count} tracks), updating...")
        else:
            logger.info(f"New playlist '{title}', adding to database...")
        conn.close()

        # the covers come from the network, up to 3 s each. they are fetched
        # before the first write: from there on nobody else can write to the
        # music database, and that used to last until the last cover was in
        rows = self._track_rows(tracks) if tracks else []
        return self._store_playlist(playlist, playlist_mbid, playlist_type, title, creator, rows)

    def _store_playlist(self, playlist: Dict, playlist_mbid: str, playlist_type: str,
                        title: str, creator: str, rows: List[Dict]) -> str:
        """Write a playlist and its tracks in one short transaction. Returns
        'updated' or 'new'."""
        conn = self._get_db_connection()
        try:
            cursor = conn.cursor()
            # the lock first, then the look: two shelves can ask for the same new
            # playlist at once, and the second one updates what the first stored
            cursor.execute("BEGIN IMMEDIATE")
            cursor.execute("""
                SELECT id FROM listenbrainz_playlists
                WHERE playlist_mbid = ? AND profile_id = ?
            """, (playlist_mbid, self.profile_id))
            existing = cursor.fetchone()

            if existing:
                playlist_id = existing[0]
                cursor.execute("DELETE FROM listenbrainz_tracks WHERE playlist_id = ?", (playlist_id,))
                cursor.execute("""
                    UPDATE listenbrainz_playlists
                    SET title = ?, creator = ?, track_count = ?, source_created = ?,
                        annotation_data = ?, last_updated = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (title, creator, len(rows), _source_created(playlist),
                      json.dumps(playlist.get('annotation', {})), playlist_id))
                result_type = "updated"
            else:
                cursor.execute("""
                    INSERT INTO listenbrainz_playlists
                    (playlist_mbid, title, creator, playlist_type, track_count, annotation_data, profile_id,
                     source_created)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    playlist_mbid,
                    title,
                    creator,
                    playlist_type,
                    len(rows),
                    json.dumps(playlist.get('annotation', {})),
                    self.profile_id,
                    _source_created(playlist),
                ))
                playlist_id = cursor.lastrowid
                result_type = "new"

            cursor.executemany("""
                INSERT INTO listenbrainz_tracks
                (playlist_id, position, track_name, artist_name, album_name,
                 duration_ms, recording_mbid, release_mbid, album_cover_url, additional_metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [(
                playlist_id,
                row['position'],
                row['track_name'],
                row['artist_name'],
                row['album_name'],
                row['duration_ms'],
                row['recording_mbid'],
                row['release_mbid'],
                row['album_cover_url'],
                row['additional_metadata'],
            ) for row in rows])

            # Ensure a rolling-series mirror row exists for known LB series
            # (Daily Jams / Weekly Jams / Weekly Exploration / Top Discoveries / Top
            # Missed Recordings). The Auto-Sync sidebar then surfaces the
            # rolling entry as schedulable even before the user has
            # explicitly discovered any per-period card — first scheduled
            # refresh fills tracks via the LB adapter's synthetic-id
            # resolution.
            self._ensure_rolling_series_mirror(cursor, title)
            conn.commit()
            return result_type
        finally:
            conn.close()

    def _ensure_rolling_mirrors_from_cache(self, cursor):
        """Walk every cached LB playlist row + ensure its rolling
        series mirror exists. Catch-all that runs regardless of which
        ``_update_playlist`` paths fired (skipped vs updated vs new).

        Cheap — one SELECT + per-row helper call, helper is
        idempotent INSERT OR IGNORE."""
        try:
            cursor.execute(
                """
                SELECT DISTINCT title FROM listenbrainz_playlists
                WHERE profile_id = ?
                """,
                (self.profile_id,),
            )
            titles = [row[0] for row in cursor.fetchall() if row[0]]
            for title in titles:
                self._ensure_rolling_series_mirror(cursor, title)
        except Exception as exc:
            logger.debug(f"Bulk rolling-mirror ensure skipped: {exc}")

    def _ensure_rolling_series_mirror(self, cursor, playlist_title: str):
        """Upsert a placeholder ``mirrored_playlists`` row for the
        rolling series this title belongs to.

        Idempotent — uses ``INSERT OR IGNORE``, so existing rolling
        mirrors (which may already have discovered tracks) are not
        touched. No-op for non-series titles (Last.fm radios,
        user-created playlists, collaborative playlists)."""
        try:
            # Defer import to avoid a top-level dependency loop — the
            # series detector lives in core.playlists which itself
            # transitively imports manager-flavor helpers.
            from core.playlists.lb_series import detect_series
            match = detect_series(playlist_title or "")
            if match is None:
                return
            # the user deleted this one: it stays deleted (#2590). it came
            # back after every refresh, auto-refresh job on or off
            from database.music_database import mirror_was_dismissed
            if mirror_was_dismissed(cursor, match.source_for_mirror, match.series_id, self.profile_id):
                return
            cursor.execute(
                """
                INSERT OR IGNORE INTO mirrored_playlists
                    (source, source_playlist_id, name, description, owner, image_url, track_count, profile_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (
                    match.source_for_mirror,
                    match.series_id,
                    match.canonical_name,
                    "Rolling ListenBrainz series — refresh resolves to the latest period automatically.",
                    "ListenBrainz",
                    "",
                    0,
                    self.profile_id,
                ),
            )
            if cursor.rowcount:
                logger.info(
                    f"Pre-created rolling mirror placeholder '{match.canonical_name}' "
                    f"(series id: {match.series_id})"
                )
        except Exception as exc:
            logger.debug(f"Rolling-series mirror ensure skipped: {exc}")

    def _track_rows(self, tracks: List[Dict]) -> List[Dict]:
        """
        A playlist's tracks as they are stored, cover art URLs fetched in
        parallel. This waits on the network: never with a transaction open.
        """
        logger.info(f"Caching {len(tracks)} tracks with cover art...")

        # First pass: extract track data
        track_data_list = []
        for idx, track in enumerate(tracks):
            recording_mbid = _recording_mbid(track)

            # Get extension data
            extension = track.get('extension', {})
            mb_data = extension.get('https://musicbrainz.org/doc/jspf#track', {})

            # Extract release MBID for cover art
            release_mbid = None
            additional_metadata = mb_data.get('additional_metadata', {})
            if 'caa_release_mbid' in additional_metadata:
                release_mbid = additional_metadata['caa_release_mbid']

            track_data = {
                'position': idx,
                'track_name': track.get('title', 'Unknown Track'),
                'artist_name': track.get('creator', 'Unknown Artist'),
                'album_name': track.get('album', 'Unknown Album'),
                'duration_ms': track.get('duration', 0),
                'recording_mbid': recording_mbid,
                'release_mbid': release_mbid,
                'album_cover_url': None,  # Will be fetched
                'additional_metadata': json.dumps(mb_data)
            }

            track_data_list.append(track_data)

        # Second pass: fetch cover art in parallel
        self._fetch_cover_art_parallel(track_data_list)

        return track_data_list

    def _fetch_cover_art_parallel(self, track_data_list: List[Dict]):
        """Fetch cover art URLs in parallel using threading"""
        def fetch_single_cover(track_data):
            """Fetch cover art for a single track"""
            release_mbid = track_data.get('release_mbid')
            if not release_mbid:
                return None

            try:
                url = f"https://coverartarchive.org/release/{release_mbid}"
                response = requests.get(url, timeout=3)

                if response.status_code == 200:
                    data = response.json()
                    images = data.get('images', [])

                    # Get front cover
                    for img in images:
                        if img.get('front'):
                            return img.get('thumbnails', {}).get('small') or img.get('image')

                    # Fallback to first image
                    if images:
                        return images[0].get('thumbnails', {}).get('small') or images[0].get('image')
            except Exception as e:
                logger.debug("cover-art fetch: %s", e)

            return None

        # Fetch up to 10 covers at a time
        with ThreadPoolExecutor(max_workers=10) as executor:
            future_to_idx = {
                executor.submit(fetch_single_cover, track): idx
                for idx, track in enumerate(track_data_list)
            }

            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                try:
                    cover_url = future.result()
                    if cover_url:
                        track_data_list[idx]['album_cover_url'] = cover_url
                except Exception as e:
                    logger.debug(f"Error fetching cover for track {idx}: {e}")

        covers_found = sum(1 for t in track_data_list if t.get('album_cover_url'))
        logger.info(f"Fetched {covers_found}/{len(track_data_list)} cover art URLs")

    def _cleanup_per_period_series_mirrors(self, cursor):
        """Delete mirrored_playlists rows that belong to a rotating LB
        series but were created under the per-period MBID instead of
        the new synthetic series id.

        Background: pre-Phase-1c.2.1 the auto-mirror hook keyed mirrors
        by the per-week (or per-year) MBID, so users accumulated one
        mirror per period. The new flow collapses them into a single
        rolling mirror per series. This sweeper removes the legacy
        per-period rows so the Mirrored / Auto-Sync UIs only show the
        consolidated rolling mirror. Idempotent — only matches titles
        that were once per-period."""
        # Each pattern's WHERE clause matches per-period titles
        # ("Weekly Jams for X, week of YYYY-MM-DD ...") but NOT the
        # canonical rolling-mirror titles ("ListenBrainz Weekly Jams").
        per_period_title_patterns = [
            ('listenbrainz', 'Weekly Jams for %, week of %'),
            ('listenbrainz', 'Weekly Exploration for %, week of %'),
            # a day's own mirror (#2076): the date is spelled out so the rolling
            # mirror's name, "ListenBrainz Daily Jams", is never a match
            ('listenbrainz', 'Daily Jams for %, ____-__-__%'),
            ('listenbrainz', 'Top Discoveries of % for %'),
            ('listenbrainz', 'Top Missed Recordings of % for %'),
        ]
        try:
            total = 0
            for source, like in per_period_title_patterns:
                cursor.execute(
                    """
                    SELECT id FROM mirrored_playlists
                    WHERE source = ? AND name LIKE ?
                    """,
                    (source, like),
                )
                mirror_ids = [row[0] for row in cursor.fetchall()]
                if not mirror_ids:
                    continue
                ph = ','.join('?' * len(mirror_ids))
                cursor.execute(
                    f"DELETE FROM mirrored_playlist_tracks WHERE playlist_id IN ({ph})",
                    mirror_ids,
                )
                cursor.execute(
                    f"DELETE FROM mirrored_playlists WHERE id IN ({ph})",
                    mirror_ids,
                )
                # #1455: cascade the Auto-Sync board's schedule automations too,
                # so the dashboard Sync band doesn't render ghost rows for the
                # removed mirrors. The legacy-mirror SELECT is not
                # profile-scoped, so match the mirror delete's scope (all).
                from database.music_database import MusicDatabase

                for _mid in mirror_ids:
                    MusicDatabase._delete_auto_sync_automations_for_playlist(
                        cursor, int(_mid), profile_id=None
                    )
                total += len(mirror_ids)
            if total:
                logger.info(
                    f"Removed {total} legacy per-period LB series mirrors "
                    "(consolidated into rolling series mirrors)"
                )
        except Exception as exc:
            logger.debug(f"Per-period series mirror cleanup skipped: {exc}")

    def _retag_misrouted_lastfm_radio_mirrors(self, cursor):
        """Re-tag mirrored_playlists rows that should be 'lastfm' but
        were inserted as 'listenbrainz'.

        Backfill for the Phase 1c.1 bug where the auto-mirror helper
        hardcoded ``source='listenbrainz'`` regardless of playlist
        origin. Last.fm Radio playlists carry a consistent
        "Last.fm Radio: <seed>" title prefix from
        ``save_lastfm_radio_playlist``, so any mirror row matching
        that prefix should sit under the Last.fm group instead of
        the ListenBrainz one. Idempotent — only updates rows that
        are still misrouted."""
        try:
            cursor.execute(
                """
                UPDATE mirrored_playlists
                SET source = 'lastfm'
                WHERE source = 'listenbrainz'
                  AND name LIKE 'Last.fm Radio:%'
                """
            )
            if cursor.rowcount:
                logger.info(
                    f"Re-tagged {cursor.rowcount} Last.fm Radio mirror rows "
                    "from source='listenbrainz' to source='lastfm'"
                )
        except Exception as exc:
            logger.debug(f"Last.fm radio mirror retag skipped: {exc}")

    def _cleanup_old_playlists(self):
        """Remove old playlists, keeping only the 25 most recent per type"""
        conn = self._get_db_connection()
        cursor = conn.cursor()

        # One-shot backfill for legacy misrouting (see method docstring).
        self._retag_misrouted_lastfm_radio_mirrors(cursor)
        # Consolidate legacy per-week / per-year LB series mirrors into
        # the new rolling series mirrors (Phase 1c.2.1).
        self._cleanup_per_period_series_mirrors(cursor)
        # Safety net: ensure rolling mirror placeholders exist for every
        # series with at least one cached LB playlist row. Catches the
        # case where every ``_update_playlist`` call took the "skipped"
        # short-circuit (unchanged track count) and so the ensure-hook
        # in the per-playlist path never fired on first run after the
        # rolling feature shipped.
        self._ensure_rolling_mirrors_from_cache(cursor)

        # For each playlist type, keep only the N most recent.
        # Last.fm radios are per-seed-track snapshots that don't update
        # on the Last.fm side — capping the cache (and via the cascade
        # below, the matching mirror rows) keeps the Mirrored tab from
        # accumulating one row per random seed track the user ever
        # picked. 10 is the user-facing limit.
        playlist_type_limits = {
            'created_for': 25,
            'user': 25,
            'collaborative': 25,
            'lastfm_radio': 10,
        }

        for playlist_type, keep_count in playlist_type_limits.items():
            try:
                # Get IDs of playlists to delete (all except keep_count most recent)
                cursor.execute("""
                    SELECT id, playlist_mbid FROM listenbrainz_playlists
                    WHERE playlist_type = ? AND profile_id = ?
                    ORDER BY last_updated DESC
                    LIMIT -1 OFFSET ?
                """, (playlist_type, self.profile_id, keep_count))

                stale_rows = cursor.fetchall()
                old_playlist_ids = [row[0] for row in stale_rows]
                old_mbids = [row[1] for row in stale_rows if row[1]]

                if old_playlist_ids:
                    # Delete tracks for old playlists
                    placeholders = ','.join('?' * len(old_playlist_ids))
                    cursor.execute(f"DELETE FROM listenbrainz_tracks WHERE playlist_id IN ({placeholders})", old_playlist_ids)

                    # Delete old playlists
                    cursor.execute(f"DELETE FROM listenbrainz_playlists WHERE id IN ({placeholders})", old_playlist_ids)

                    logger.info(f"Removed {len(old_playlist_ids)} old {playlist_type} playlists")

                # Cascade delete: matching mirrored_playlists rows go too.
                # LB Weekly Jams / Weekly Exploration get new MBIDs every
                # week — without this, the user accumulates dead mirror
                # rows that point at LB playlists the cache already pruned.
                # Downloaded tracks stay in the library; only the mirror
                # row + its track refs are removed.
                if old_mbids:
                    mirror_source = (
                        'lastfm' if playlist_type == 'lastfm_radio' else 'listenbrainz'
                    )
                    self._cascade_delete_mirrored_for_mbids(cursor, old_mbids, mirror_source)

            except Exception as e:
                logger.error(f"Error cleaning up {playlist_type} playlists: {e}")

        conn.commit()
        conn.close()

    def _cascade_delete_mirrored_for_mbids(self, cursor, mbids, source):
        """Delete mirrored_playlists rows whose source_playlist_id matches
        any of ``mbids`` for this profile + source.

        Runs on the same cursor as the caller so the cleanup lands in
        the same transaction. Silent on failure (cleanup is best-effort
        — losing the cache-prune-mirror link in rare edge cases is
        preferable to crashing the LB update loop)."""
        if not mbids:
            return
        try:
            placeholders = ','.join('?' * len(mbids))
            # Find matching mirror IDs first so we can delete tracks +
            # row in two well-defined steps. ``mirrored_playlist_tracks``
            # has no ON DELETE CASCADE constraint enforced unless PRAGMA
            # foreign_keys is on, so do it explicitly.
            cursor.execute(
                f"""
                SELECT id FROM mirrored_playlists
                WHERE source = ? AND profile_id = ?
                  AND source_playlist_id IN ({placeholders})
                """,
                (source, self.profile_id, *mbids),
            )
            mirror_ids = [row[0] for row in cursor.fetchall()]
            if not mirror_ids:
                return
            mid_ph = ','.join('?' * len(mirror_ids))
            cursor.execute(
                f"DELETE FROM mirrored_playlist_tracks WHERE playlist_id IN ({mid_ph})",
                mirror_ids,
            )
            cursor.execute(
                f"DELETE FROM mirrored_playlists WHERE id IN ({mid_ph})",
                mirror_ids,
            )
            # #1455: cascade the Auto-Sync board's schedule automations too, so
            # the dashboard Sync band doesn't render ghost rows for the pruned
            # mirrors. Scoped to this profile like the mirror delete above.
            from database.music_database import MusicDatabase

            for _mid in mirror_ids:
                MusicDatabase._delete_auto_sync_automations_for_playlist(
                    cursor, int(_mid), profile_id=self.profile_id
                )
            logger.info(
                f"Cascade-removed {len(mirror_ids)} stale {source} mirrored playlists"
            )
        except Exception as exc:
            logger.warning(f"Cascade delete of mirrored {source} rows failed: {exc}")

    def save_lastfm_radio_playlist(self, seed_track: str, seed_artist: str, similar_tracks: List[Dict],
                                   source: str = 'lastfm') -> str:
        """
        Persist a Last.fm similar-tracks playlist to the DB under playlist_type='lastfm_radio'.

        Uses a deterministic playlist_mbid derived from the seed so re-generating the same
        seed upserts (refreshes) rather than creating duplicates.

        Args:
            seed_track:     The seed track title.
            seed_artist:    The seed artist name.
            similar_tracks: List of dicts with {name, artist, match, mbid} from LastFMClient.get_similar_tracks().
            source:         who gave the similar tracks ('lastfm', or 'deezer' when Last.fm
                            refused the key); the title and creator name it.

        Returns:
            The playlist_mbid string.
        """
        import hashlib
        mbid_hash = hashlib.md5(f"{seed_artist.lower()}:{seed_track.lower()}".encode()).hexdigest()[:12]
        playlist_mbid = f"lastfm_radio_{mbid_hash}"
        creator = RADIO_SOURCE_NAMES.get(source, 'Last.fm')
        title = radio_playlist_title(seed_track, seed_artist, source)
        track_count = len(similar_tracks)

        conn = self._get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("""
                SELECT id FROM listenbrainz_playlists
                WHERE playlist_mbid = ? AND profile_id = ?
            """, (playlist_mbid, self.profile_id))
            existing = cursor.fetchone()

            if existing:
                playlist_id = existing[0]
                # Delete old tracks so we can re-insert fresh ones
                cursor.execute("DELETE FROM listenbrainz_tracks WHERE playlist_id = ?", (playlist_id,))
                cursor.execute("""
                    UPDATE listenbrainz_playlists
                    SET title = ?, creator = ?, track_count = ?, last_updated = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (title, creator, track_count, playlist_id))
                logger.info(f"Updated Last.fm radio playlist '{title}' ({track_count} tracks)")
            else:
                cursor.execute("""
                    INSERT INTO listenbrainz_playlists
                    (playlist_mbid, title, creator, playlist_type, track_count, annotation_data, profile_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (playlist_mbid, title, creator, 'lastfm_radio', track_count,
                      json.dumps({'track_count': track_count}), self.profile_id))
                playlist_id = cursor.lastrowid
                logger.info(f"Saved new Last.fm radio playlist '{title}' ({track_count} tracks)")

            # Insert tracks
            for idx, t in enumerate(similar_tracks):
                cursor.execute("""
                    INSERT OR REPLACE INTO listenbrainz_tracks
                    (playlist_id, position, track_name, artist_name, album_name,
                     duration_ms, recording_mbid, release_mbid, album_cover_url, additional_metadata)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    playlist_id, idx,
                    t.get('name', ''),
                    t.get('artist', ''),
                    '',          # album unknown at this stage
                    0,           # duration unknown
                    t.get('mbid', '') or '',
                    '',
                    None,
                    '{}',
                ))

            conn.commit()
        except Exception as e:
            conn.rollback()
            logger.error(f"Error saving Last.fm radio playlist: {e}")
            raise
        finally:
            conn.close()

        return playlist_mbid

    def has_cached_playlists(self) -> bool:
        """Check if there are any cached playlists in the database"""
        conn = self._get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM listenbrainz_playlists WHERE profile_id = ?", (self.profile_id,))
        count = cursor.fetchone()[0]
        conn.close()
        return count > 0

    def get_cached_playlists(self, playlist_type: str) -> List[Dict]:
        """Get cached playlists of a specific type from database (up to 25 most recent)"""
        conn = self._get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id, playlist_mbid, title, creator, track_count, annotation_data, last_updated
            FROM listenbrainz_playlists
            WHERE playlist_type = ? AND profile_id = ?
            ORDER BY last_updated DESC
            LIMIT 25
        """, (playlist_type, self.profile_id))

        playlists = []
        for row in cursor.fetchall():
            playlists.append({
                "id": row[0],
                "playlist_mbid": row[1],
                "title": row[2],
                "creator": row[3],
                "track_count": row[4],
                "annotation": json.loads(row[5]) if row[5] else {},
                "last_updated": row[6]
            })

        conn.close()
        return playlists

    def get_playlist_type(self, playlist_mbid: str) -> str:
        """Get the playlist_type for a cached playlist, or None if not found"""
        conn = self._get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT playlist_type FROM listenbrainz_playlists WHERE playlist_mbid = ? AND profile_id = ?",
            (playlist_mbid, self.profile_id)
        )
        row = cursor.fetchone()
        conn.close()
        return row[0] if row else None

    def delete_cached_playlist(self, playlist_mbid: str):
        """Delete a cached playlist and its tracks (CASCADE handles tracks via FK)"""
        conn = self._get_db_connection()
        cursor = conn.cursor()

        # Figure out the source flavor before deleting the row — the
        # cascade below needs to know whether the matching mirror is
        # ``source='listenbrainz'`` or ``source='lastfm'``.
        playlist_type = ''
        try:
            cursor.execute(
                "SELECT playlist_type FROM listenbrainz_playlists WHERE playlist_mbid = ? AND profile_id = ?",
                (playlist_mbid, self.profile_id),
            )
            row = cursor.fetchone()
            playlist_type = row[0] if row else ''
        except Exception:  # noqa: S110 — best-effort lookup, delete proceeds either way
            pass

        # Delete tracks first (SQLite FK CASCADE requires PRAGMA foreign_keys=ON)
        cursor.execute("""
            DELETE FROM listenbrainz_tracks WHERE playlist_id IN (
                SELECT id FROM listenbrainz_playlists WHERE playlist_mbid = ? AND profile_id = ?
            )
        """, (playlist_mbid, self.profile_id))
        cursor.execute(
            "DELETE FROM listenbrainz_playlists WHERE playlist_mbid = ? AND profile_id = ?",
            (playlist_mbid, self.profile_id)
        )

        # Cascade the delete into mirrored_playlists so the user's
        # Mirrored tab doesn't accumulate dead LB rows.
        mirror_source = 'lastfm' if playlist_type == 'lastfm_radio' else 'listenbrainz'
        self._cascade_delete_mirrored_for_mbids(cursor, [playlist_mbid], mirror_source)

        conn.commit()
        conn.close()

    def get_cached_tracks(self, playlist_mbid: str) -> List[Dict]:
        """Get cached tracks for a playlist from database"""
        conn = self._get_db_connection()
        cursor = conn.cursor()

        # Get playlist ID (scoped to this profile)
        cursor.execute("""
            SELECT id FROM listenbrainz_playlists WHERE playlist_mbid = ? AND profile_id = ?
        """, (playlist_mbid, self.profile_id))

        playlist_row = cursor.fetchone()
        if not playlist_row:
            conn.close()
            return []

        playlist_id = playlist_row[0]

        # Get tracks
        cursor.execute("""
            SELECT track_name, artist_name, album_name, duration_ms,
                   recording_mbid, release_mbid, album_cover_url, additional_metadata
            FROM listenbrainz_tracks
            WHERE playlist_id = ?
            ORDER BY position ASC
        """, (playlist_id,))

        tracks = []
        for row in cursor.fetchall():
            tracks.append({
                "track_name": row[0],
                "artist_name": row[1],
                "album_name": row[2],
                "duration_ms": row[3],
                "mbid": row[4],  # recording_mbid
                "release_mbid": row[5],
                "album_cover_url": row[6],
                "additional_metadata": json.loads(row[7]) if row[7] else {}
            })

        conn.close()
        return tracks



def _source_created(playlist: dict):
    """when listenbrainz made the playlist (the jspf date), or None"""
    created = playlist.get('date') or playlist.get('created')
    return str(created) if created else None
