"""
Discogs background enrichment worker.

Enriches library artists and albums with Discogs metadata:
- Artists: discogs_id, bio, members, genres, styles, URLs, images
- Albums: discogs_id, genres, styles, label, catalog number, country, community rating

Follows the exact same pattern as AudioDBWorker.
"""

import json
import threading
import time
from core.acceleration import ratio as sequence_ratio
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from core.text.title_match import numbers_conflict
from utils.logging_config import get_logger
from utils.log_context import item_ident, with_job
from database.music_database import MusicDatabase
from core.discogs_client import DiscogsClient, _discogs_album_kind, _tag_discogs_album_id
from core.lookup_failures import watch_lookup_failures
from core.library2.ours import Ours
from core.library2.worker_support import MATCHED, NO_STORED_ID, honor_stored_match, look_again, match_artist
from core.worker_utils import bare_name, interruptible_sleep
from core import outage
from core.item_clock import ItemClock

logger = get_logger("discogs_worker")

# Discogs exposes artists and releases, not recordings — there is no track
# endpoint to call.
_ENTITY_TYPES = ('artist', 'album')


def count_discogs_real_tracks(tracklist) -> int:
    """Count actual songs in a Discogs tracklist response.

    Discogs tracklists interleave real tracks with section headings
    (``type_=='heading'``), index markers (``type_=='index'``),
    and sub-tracks (``type_=='sub_track'``) that aren't themselves
    songs. We count anything that's explicitly typed as ``'track'`` OR
    has an empty/missing ``type_`` field — matching exactly what
    :meth:`core.discogs_client.DiscogsClient.get_album_tracks` itself
    treats as a real track (`type_ in ('track', '')`). Counting any
    narrower set silently disagrees with the repair job's fallback
    `_get_expected_total` path, which calls `get_album_tracks_for_source`
    under the hood and therefore uses the client's count.

    Reported by kettui on PR #374 — original filter only counted
    ``type_=='track'`` and undercounted releases where the discogs
    response left ``type_`` empty for some real tracks.
    """
    if not tracklist:
        return 0
    return sum(1 for t in tracklist if (t.get('type_') or '') in ('track', ''))


class DiscogsWorker:
    """Background worker for enriching library artists and albums with Discogs metadata.

    Which match it may take: docs/library-v2-data-flow.md, "Is this really it?".
    """

    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()
    _ask_again = ''  # 'all' or 'refused' after a new token

    def __init__(self, database: MusicDatabase):
        self.db = database
        self._init_client()

        # Worker state
        self.running = False
        self.paused = False
        self.should_stop = False
        self.thread = None
        self._stop_event = threading.Event()

        # Current item being processed (for UI tooltip)
        self.current_item = None

        # Statistics
        self.stats = {
            'matched': 0,
            'not_found': 0,
            'pending': 0,
            'errors': 0
        }

        # Retry configuration
        self.retry_days = 30

        # Name matching threshold
        self.name_similarity_threshold = 0.80

        logger.info(f"Discogs background worker initialized (authenticated: {self.client.is_authenticated()})")

    def _init_client(self):
        """Initialize or reinitialize the Discogs client from config"""
        had = getattr(self, 'client', None)
        client = DiscogsClient()
        if had is not None and client.token == had.token:
            return  # another setting was saved
        self.client = client
        if had is not None and client.token:
            # every search without a token came back empty (#3185)
            self._ask_again = 'all' if not had.token else 'refused'

    def start(self):
        """Start the background worker."""
        if self.running:
            logger.warning("Discogs worker already running")
            return

        self.running = True
        self.should_stop = False
        self._stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        logger.info("Discogs background worker started")

    def stop(self):
        """Stop the background worker."""
        if not self.running:
            return
        logger.info("Stopping Discogs worker...")
        self.should_stop = True
        self.running = False
        self._stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)
        logger.info("Discogs worker stopped")

    def pause(self):
        """Pause the worker."""
        if not self.running:
            return
        self.paused = True
        logger.info("Discogs worker paused")

    def resume(self):
        """Resume the worker."""
        if not self.running:
            return
        self.paused = False
        logger.info("Discogs worker resumed")

    def get_stats(self) -> Dict[str, Any]:
        """Get current statistics."""
        self.stats['pending'] = self._count_pending_items()
        is_actually_running = self.running and (self.thread is not None and self.thread.is_alive())
        is_idle = is_actually_running and not self.paused and self.stats['pending'] == 0 and self.current_item is None

        return {
            'enabled': True,
            'running': is_actually_running and not self.paused,
            'paused': self.paused,
            'idle': is_idle,
            'current_item': self.current_item,
            'stats': self.stats.copy(),
        }

    def _run(self):
        """Main worker loop."""
        logger.info("Discogs worker thread started")

        while not self.should_stop:
            try:
                if self.paused:
                    interruptible_sleep(self._stop_event, 1)
                    continue

                # discogs is paused for an outage: its calls fail at once and every
                # item would read as not found. wait it out
                if outage.blocked('discogs'):
                    self.current_item = None
                    interruptible_sleep(self._stop_event, 2)
                    continue

                self.current_item = None
                if self._ask_again:
                    wanted, self._ask_again = self._ask_again, ''
                    look_again(self, 'discogs', not_found=wanted == 'all')
                item = self._get_next_item()

                if not item:
                    interruptible_sleep(self._stop_event, 10)
                    continue

                self.current_item = item.get('name', '')

                # Guard: skip items with None/NULL IDs
                item_id = item.get('id')
                if item_id is None:
                    logger.warning(f"Skipping {item.get('type', 'unknown')} with NULL id")
                    continue

                self._process_item(item)
                interruptible_sleep(self._stop_event, 2)

            except Exception as e:
                logger.error(f"Error in Discogs worker loop: {e}")
                interruptible_sleep(self._stop_event, 5)

        logger.info("Discogs worker thread finished")

    def _get_next_item(self) -> Optional[Dict[str, Any]]:
        """Get next item to process from the Library-v2 catalogue.

        Priority, retry window and the pinned-group override all live in
        ``core.library2.worker_queue`` — the same rules every enrichment worker
        uses (docs §32.3.1 stage 2). Discogs has no track endpoint, so tracks are
        never offered: attempting them would mark every one ``not_found`` and
        count that as progress.
        """
        conn = None
        try:
            from core.library2.worker_queue import next_pending
            from core.worker_utils import read_enrichment_priority

            conn = self.db._get_connection()
            _prio = read_enrichment_priority('discogs')
            return next_pending(
                conn, 'discogs',
                retry_after_days=self.retry_days,
                pinned=_prio if _prio in _ENTITY_TYPES else None,
                entity_types=_ENTITY_TYPES,
            )
        except Exception as e:
            logger.error(f"Error getting next Discogs item: {e}")
            return None
        finally:
            if conn:
                conn.close()

    def _count_pending_items(self) -> int:
        """Count items still needing Discogs enrichment."""
        conn = None
        try:
            from core.library2.worker_queue import pending_count

            conn = self.db._get_connection()
            return pending_count(conn, 'discogs', retry_after_days=self.retry_days,
                                 entity_types=_ENTITY_TYPES)
        except Exception:
            return 0
        finally:
            if conn:
                conn.close()

    def _normalize_name(self, name: str) -> str:
        return bare_name(name)

    def _name_matches(self, query_name: str, result_name: str) -> bool:
        """Check if Discogs result name matches our query with fuzzy matching."""
        # names that differ by a number are other releases: 'Group Therapy 702'
        # scored 0.94 of 701 and its ids landed on 701's rows (#2134)
        if numbers_conflict(query_name or '', result_name or ''):
            return False
        norm_query = self._normalize_name(query_name)
        norm_result = self._normalize_name(result_name)
        if not norm_query or not norm_result:
            # Titles that normalize to NOTHING ("(Intro)", "[Skit]", "!!!",
            # "...") would compare at SequenceMatcher ratio 1.0 against any
            # other such title — fall back to exact raw comparison instead.
            raw_q = (query_name or '').strip().lower()
            raw_r = (result_name or '').strip().lower()
            return bool(raw_q) and raw_q == raw_r
        similarity = sequence_ratio(norm_query, norm_result)
        return similarity >= self.name_similarity_threshold

    @with_job("discogs", item_ident)
    def _process_item(self, item: Dict[str, Any]):
        """Process a single artist or album."""
        try:
            item_type = item['type']
            item_id = item['id']
            item_name = item['name']

            logger.debug(f"Processing {item_type} #{item_id}: {item_name}")

            # a refused search is no "not found" (provider_attempts)
            with watch_lookup_failures():
                if item_type == 'artist':
                    self._process_artist(item_id, item_name)
                elif item_type == 'album':
                    self._process_album(item_id, item_name, item.get('artist', ''))

        except Exception as e:
            logger.error(f"Error processing {item.get('type')} #{item.get('id')}: {e}")
            self.stats['errors'] += 1
            try:
                self._mark_status(item['type'], item['id'], 'error')
            except Exception as e:
                logger.debug("mark item status error failed: %s", e)

    def _process_artist(self, artist_id, artist_name: str):
        """Find the artist's page on Discogs and store what is on it."""
        match_artist(self, 'discogs', artist_id, artist_name, client=self.client, read=self.client._fetch_and_cache_artist,
                     search=lambda name: self.client.search_artists(name, limit=5))

    def _release(self, release_id: Any) -> Optional[Dict[str, Any]]:
        """a full release as ``core.library2.ours`` reads it. a search card can
        lack credits or have them run together"""
        from core.discogs_client import Album
        data = self.client._fetch_and_cache_album(release_id)
        if not data:
            return None
        album = Album.from_discogs_release(data)
        credited = album.artists if data.get('artists') or data.get('artist') else []
        return {'id': str(release_id), 'title': album.name, 'artists': credited, 'data': data}

    def _tracklist(self, release_id: Any) -> list:
        from core.discogs_client import Track
        data = self.client._fetch_and_cache_album(release_id) or {}
        # credited to the release where the song itself names nobody
        return [Track.from_discogs_track(song, data) for song in data.get('tracklist') or []
                if isinstance(song, dict) and song.get('type_', 'track') == 'track']

    def _process_album(self, album_id, album_name: str, artist_name: str):
        """Find the release on Discogs that is the library's album and store it."""
        ours = Ours.album(self.db, album_id, 'discogs', songs=self._tracklist)
        stored = honor_stored_match(
            self.db, entity_type='album', entity_id=album_id, service='discogs', fetch=self._release,
            on_match=lambda _album_id, _its_id, release: self._update_album(album_id, release['data']),
            log_prefix='Discogs', ours=ours)
        if stored != NO_STORED_ID:
            self.stats['matched' if stored == MATCHED else 'errors'] += 1
            return

        def fits(title: str) -> bool:
            return self._name_matches(album_name, title)

        query = f"{artist_name} {album_name}" if artist_name else album_name
        for card in self.client.search_albums(query, limit=5) or ():
            release = self._release(card.id) if fits(card.name) else None
            if release and ours.pick(album_name, [release], fits):
                self._update_album(album_id, release['data'])
                self.stats['matched'] += 1
                logger.info(f"Matched album '{album_name}' -> Discogs ID: {card.id}")
                return
        self._mark_status('album', album_id, 'not_found')
        self.stats['not_found'] += 1
        logger.debug(f"No confident match for album '{album_name}'")

    def _update_artist(self, artist_id, data: Dict[str, Any]):
        """Store Discogs metadata for an artist."""
        conn = None
        try:
            conn = self.db._get_connection()

            discogs_id = str(data.get('id', ''))
            bio = data.get('profile', '')
            members = [m.get('name', '') for m in data.get('members', [])] or None
            urls = data.get('urls') or None

            # Get image
            image_url = None
            images = data.get('images', [])
            if images:
                primary = next((img for img in images if img.get('type') == 'primary'), None)
                image_url = (primary or images[0]).get('uri')

            # Library v2 is the catalogue (docs §32.3.1 stage 2). The payload keys
            # are the mirror's own declaration for Discogs, so a natively written
            # row is indistinguishable from a mirrored one.
            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment

            backfill = {}
            if bio:
                backfill['summary'] = bio
            if image_url:
                backfill['image_url'] = image_url
            write_provider_enrichment(
                conn, entity_type='artist', entity_id=artist_id, service='discogs',
                payload={'bio': bio or None, 'members': members, 'urls': urls},
                provider_id=discogs_id,
                backfill=backfill or None,
            )
            record_attempt(conn, entity_type='artist', entity_id=artist_id,
                           service='discogs', status='matched')
            conn.commit()

        except Exception as e:
            logger.error(f"Error updating artist #{artist_id} with Discogs data: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _update_album(self, album_id, data: Dict[str, Any]):
        """Store Discogs metadata for an album."""
        conn = None
        try:
            conn = self.db._get_connection()

            # Tag the ID with its Discogs type so later re-fetches hit the right
            # endpoint (master vs release share one numeric space).
            discogs_id = _tag_discogs_album_id(data.get('id', ''), _discogs_album_kind(data))
            genres = data.get('genres') or None
            styles = data.get('styles') or None
            labels = data.get('labels', [])
            label = labels[0].get('name', '') if labels else ''
            catno = labels[0].get('catno', '') if labels else ''
            country = data.get('country', '')

            # Community rating
            community = data.get('community', {})
            rating = community.get('rating', {})
            rating_avg = rating.get('average', 0)
            rating_count = rating.get('count', 0)

            # Image
            image_url = None
            images = data.get('images', [])
            if images:
                primary = next((img for img in images if img.get('type') == 'primary'), None)
                image_url = (primary or images[0]).get('uri')

            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment
            from core.library2.worker_support import set_expected_track_count

            backfill = {}
            if image_url:
                backfill['image_url'] = image_url
            if genres:
                from core.genre_filter import filter_genres
                from core.settings import config_manager as _cfg
                _filtered = filter_genres(list(genres), _cfg)
                if _filtered:
                    backfill['genres'] = json.dumps(_filtered)
            write_provider_enrichment(
                conn, entity_type='album', entity_id=album_id, service='discogs',
                payload={
                    'genres': genres, 'styles': styles,
                    'label': label or None, 'catno': catno or None,
                    'country': country or None,
                    'rating': rating_avg or None,
                    'rating_count': rating_count or None,
                },
                provider_id=discogs_id,
                backfill=backfill or None,
            )

            # Cache the authoritative expected track count for the Album
            # Completeness repair job. See `count_discogs_real_tracks`
            # for why we accept both `type_ == 'track'` and empty `type_`
            # (kettui's PR #374 review — narrower filter undercounted).
            set_expected_track_count(
                conn, album_id, count_discogs_real_tracks(data.get('tracklist')),
                source='discogs', provider_id=discogs_id,
            )

            record_attempt(conn, entity_type='album', entity_id=album_id,
                           service='discogs', status='matched')
            conn.commit()

        except Exception as e:
            logger.error(f"Error updating album #{album_id} with Discogs data: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _mark_status(self, entity_type: str, entity_id, status: str):
        """Record the outcome of an attempt in the provider ledger.

        Replaces the legacy `discogs_match_status`/`_last_attempted` column pair.
        Both `not_found` and `error` become due again after the retry
        window; a source-wide outage is handled by the worker's own backoff
        before an attempt is ever recorded, so it cannot become a tight loop.
        """
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt

            conn = self.db._get_connection()
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='discogs', status=status)
            conn.commit()
        except Exception as e:
            logger.error(f"Error marking {entity_type} #{entity_id} status: {e}")
        finally:
            if conn:
                conn.close()
