import json
import re
import threading
from core.acceleration import ratio as sequence_ratio
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from core.text.title_match import numbers_conflict
from utils.logging_config import get_logger
from utils.log_context import item_ident, with_job
from core.lookup_failures import watched
from database.music_database import MusicDatabase
from core.bandcamp_client import BandcampClient, search_blocked
from core.worker_utils import interruptible_sleep
from core.library2.ours import Ours, said
from core.library2.worker_support import MATCHED, NO_STORED_ID, honor_stored_match
from core.item_clock import ItemClock

logger = get_logger("bandcamp_worker")

# Bandcamp's band/label pages carry too little structured data for an artist
# pass; releases and their tracks are the whole surface.
_ENTITY_TYPES = ('album', 'track')


class BandcampWorker:
    """Background worker for enriching library albums and tracks with
    Bandcamp metadata.

    Album+track (unlike Last.fm/Genius, which also enrich artists) —
    Bandcamp's band/label pages don't carry enough structured data to be
    worth a separate artist enrichment pass, but releases (albums) are
    Bandcamp's primary unit: a release's JSON-LD carries the full tracklist
    plus tags/label/credits in a single fetch, richer than any individual
    track page. Keyless: BandcampClient uses Bandcamp's own public search +
    release-page endpoints, no API token.

    Which match it may take: docs/library-v2-data-flow.md, "Is this really it?".
    """

    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()

    def __init__(self, database: MusicDatabase):
        self.db = database
        self.client = BandcampClient()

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
        self.name_similarity_threshold = 0.75

        logger.info("Bandcamp background worker initialized")

    def start(self):
        """Start the background worker"""
        if self.running:
            logger.warning("Worker already running")
            return

        self.running = True
        self.should_stop = False
        self._stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        logger.info("Bandcamp background worker started")

    def stop(self):
        """Stop the background worker"""
        if not self.running:
            return

        logger.info("Stopping Bandcamp worker...")
        self.should_stop = True
        self.running = False
        self._stop_event.set()

        if self.thread:
            self.thread.join(timeout=1)

        logger.info("Bandcamp worker stopped")

    def pause(self):
        """Pause the worker"""
        if not self.running:
            logger.warning("Worker not running, cannot pause")
            return
        self.paused = True
        logger.info("Bandcamp worker paused")

    def resume(self):
        """Resume the worker"""
        if not self.running:
            logger.warning("Worker not running, start it first")
            return
        self.paused = False
        logger.info("Bandcamp worker resumed")

    def get_stats(self) -> Dict[str, Any]:
        """Get current statistics"""
        from core.metadata.registry import is_source_enabled

        self.stats['pending'] = self._count_pending_items()
        progress = self._get_progress_breakdown()
        is_actually_running = self.running and (self.thread is not None and self.thread.is_alive())
        is_idle = is_actually_running and not self.paused and self.stats['pending'] == 0 and self.current_item is None

        return {
            'enabled': is_source_enabled('bandcamp'),
            'running': is_actually_running and not self.paused,
            'paused': self.paused,
            'blocked': search_blocked(),
            'idle': is_idle,
            'authenticated': True,  # keyless — always "authenticated"
            'current_item': self.current_item,
            'stats': self.stats.copy(),
            'progress': progress
        }

    def _run(self):
        """Main worker loop"""
        logger.info("Bandcamp worker thread started")

        while not self.should_stop:
            try:
                if self.paused:
                    interruptible_sleep(self._stop_event, 1)
                    continue

                # Bandcamp is an opt-in experimental source (see
                # core.metadata.registry.EXPERIMENTAL_SOURCES). This worker is
                # started unconditionally at app startup like the other
                # enrichment workers, but stays idle unless the setting is on
                # — checked live so toggling it in Settings takes effect
                # immediately, with no restart required.
                from core.metadata.registry import is_source_enabled
                if not is_source_enabled('bandcamp'):
                    interruptible_sleep(self._stop_event, 30)
                    continue

                if search_blocked():
                    # Bandcamp is answering with a bot check page; an item
                    # tried now would be written off as not found
                    interruptible_sleep(self._stop_event, 60)
                    continue

                self.current_item = None
                item = self._get_next_item()

                if not item:
                    logger.debug("No pending items, sleeping...")
                    interruptible_sleep(self._stop_event, 10)
                    continue

                self.current_item = item
                if item.get('id') is None:
                    logger.warning(f"Skipping {item.get('type', 'item')} with NULL id: {item.get('name', '?')}")
                    continue

                self._process_item(item)

                # Bandcamp rate limiting is conservative (1s/call) + a release-page fetch per match
                interruptible_sleep(self._stop_event, 1)

            except Exception as e:
                logger.error(f"Error in worker loop: {e}")
                interruptible_sleep(self._stop_event, 5)

        logger.info("Bandcamp worker thread finished")

    def _get_next_item(self) -> Optional[Dict[str, Any]]:
        """Get next album or track to process from the Library-v2 catalogue.

        Priority, retry window and the pinned-group override all live in
        ``core.library2.worker_queue`` — the same rules every enrichment worker
        uses (docs §32.3.1 stage 2). Albums come before tracks: matching the
        containing album first captures the full tracklist's Bandcamp URLs in one
        fetch, so by the time a track is picked up it can often reuse an
        already-matched sibling instead of triggering its own search. Bandcamp has
        no artist pass, so artists are never offered.
        """
        conn = None
        try:
            from core.library2.worker_queue import next_pending
            from core.worker_utils import read_enrichment_priority

            conn = self.db._get_connection()
            _prio = read_enrichment_priority('bandcamp')
            return next_pending(
                conn, 'bandcamp',
                retry_after_days=self.retry_days,
                pinned=_prio if _prio in _ENTITY_TYPES else None,
                entity_types=_ENTITY_TYPES,
            )
        except Exception as e:
            logger.error(f"Error getting next item: {e}")
            return None
        finally:
            if conn:
                conn.close()

    def _normalize_name(self, name: str) -> str:
        """Normalize name for comparison"""
        name = name.lower().strip()
        name = re.sub(r'\s*\(.*?\)\s*', ' ', name)
        name = re.sub(r'\s*\[.*?\]\s*', ' ', name)
        name = re.sub(r'\s+[-–—]\s+.*$', '', name)
        name = re.sub(r'\s*feat\.?\s+.*$', '', name)
        name = re.sub(r'[^\w\s]', '', name)
        name = re.sub(r'\s+', ' ', name).strip()
        return name

    def _name_matches(self, query_name: str, result_name: str) -> bool:
        """Check if result name matches our query with fuzzy matching"""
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

    @with_job("bandcamp", item_ident)
    @watched
    def _process_item(self, item: Dict[str, Any]):
        """Process a single item (album or track)"""
        try:
            item_type = item['type']
            item_id = item['id']
            item_name = item['name']

            logger.debug(f"Processing {item_type} #{item_id}: {item_name}")

            if item_type in _ENTITY_TYPES:
                self._process_entity(item_type, item_id, item_name, item.get('artist', ''))

        except Exception as e:
            logger.error(f"Error processing {item['type']} #{item['id']}: {e}")
            self.stats['errors'] += 1
            try:
                self._mark_status(item['type'], item['id'], 'error')
            except Exception as e2:
                logger.error(f"Error updating item status: {e2}")

    def _release_to_result(self, release: Dict[str, Any], stored_url: str, fallback_title: str) -> Dict[str, Any]:
        """Shape a get_release_metadata() release into the dict _update_entity
        expects. The release page carries no numeric id, so id stays None and
        _update_entity's merge preserves any previously-recorded id."""
        return {
            'id': None,
            'url': release.get('url') or stored_url,
            'title': release.get('title', fallback_title),
            'artist': release.get('artist'),
            'duration_ms': release.get('duration_ms'),
            'tags': release.get('tags') or [],
            'label': release.get('label'),
            'release_date': release.get('release_date'),
            'total_tracks': release.get('total_tracks'),
        }

    def _release(self, url: str) -> Optional[Dict[str, Any]]:
        """a release page. Bandcamp has no id to look anything up by: what is
        stored is the url, and only that says which page it is"""
        release = self.client.get_release_metadata(url) if url else None
        return {**release, 'id': url} if release else None

    def _process_entity(self, entity_type: str, entity_id: int, name: str, artist_name: str):
        """Refresh the album or song from its stored url, or find the one that is the library's."""
        ours = (Ours.album if entity_type == 'album' else Ours.song)(
            self.db, entity_id, 'bandcamp', songs=lambda url: (self._release(url) or {}).get('tracks'))
        stored = honor_stored_match(
            self.db, entity_type=entity_type, entity_id=entity_id, service='bandcamp', fetch=self._release,
            on_match=lambda _id, url, release: self._update_entity(
                entity_type, entity_id, self._release_to_result(release, url, '')),
            log_prefix='Bandcamp', ours=ours)
        if stored != NO_STORED_ID:
            if stored == MATCHED:
                self.stats['matched'] += 1
            return
        search = self.client.search_album if entity_type == 'album' else self.client.search_track
        result = search(artist_name, name)
        if not result and search_blocked():
            return   # not an answer: the item stays pending for later
        if result and ours.pick(name, [{**result, 'id': result.get('url')}], lambda title: self._name_matches(name, title)):
            self._update_entity(entity_type, entity_id, result)
            self.stats['matched'] += 1
            logger.info(f"Matched {entity_type} '{name}' -> Bandcamp URL: {result.get('url')}")
        else:
            self._mark_status(entity_type, entity_id, 'not_found')
            self.stats['not_found'] += 1
            logger.debug(f"No confident Bandcamp match for {entity_type} '{name}'")

    def _update_entity(self, entity_type: str, entity_id: int, result: Dict[str, Any]):
        """Store Bandcamp metadata for an album or track"""
        conn = None
        try:
            conn = self.db._get_connection()

            bandcamp_id = str(result.get('id')) if result.get('id') else None
            bandcamp_url = result.get('url')
            tags = result.get('tags') or []
            label = result.get('label')

            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment
            from core.library2.worker_support import set_expected_track_count

            # The numeric id is merged rather than overwritten: the "already
            # matched, re-fetch from the stored URL" path above
            # (_process_album/_process_track) has no id to report and passes
            # result['id']=None, which would otherwise null out a
            # previously-recorded id on every re-enrichment pass — silently
            # breaking anything that keys off it (the per-track match chip, the
            # artist enrichment coverage percentage) even though the item is still
            # matched. write_provider_enrichment drops empty keys, so an absent id
            # leaves the stored one alone.
            backfill = {}
            if entity_type == 'album':
                # Feed the shared album columns the peer workers write, so a
                # Bandcamp match enriches the album's real metadata — not just its
                # own namespace. The release JSON-LD already carries all of this in
                # the one fetch. Backfill-only, so we never clobber a value another
                # source or the user set. Albums only: tracks have no album-level
                # columns. Bandcamp's hotlink-protected art is served via
                # image_cache, so image_url is deliberately left alone.
                if label:
                    backfill['label'] = label
                if result.get('release_date'):
                    backfill['release_date'] = result['release_date']
                if tags:
                    from core.genre_filter import filter_genres
                    from core.settings import config_manager as _cfg
                    genre_names = filter_genres(list(tags), _cfg)
                    if genre_names:
                        backfill['genres'] = json.dumps(genre_names)

            write_provider_enrichment(
                conn, entity_type=entity_type, entity_id=entity_id,
                service='bandcamp',
                payload={**(said(result, bandcamp_url) if entity_type == 'track' else {}),
                         'id': bandcamp_id, 'tags': tags or None, 'label': label},
                provider_id=bandcamp_url,
                backfill=backfill or None,
            )
            if entity_type == 'album':
                # Expected track count for the Album Completeness repair job.
                set_expected_track_count(
                    conn, entity_id, result.get('total_tracks'),
                    source='bandcamp', provider_id=bandcamp_url,
                )
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='bandcamp', status='matched')
            conn.commit()

        except Exception as e:
            logger.error(f"Error updating {entity_type} #{entity_id} with Bandcamp data: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _mark_status(self, entity_type: str, entity_id: int, status: str):
        """Record the outcome of an attempt in the provider ledger.

        Replaces the legacy `bandcamp_match_status`/`_last_attempted` column pair.
        Both `not_found` and `error` become due again after the retry
        window; a source-wide outage is handled by the worker's own backoff
        before an attempt is ever recorded, so it cannot become a tight loop.
        """
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt

            conn = self.db._get_connection()
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='bandcamp', status=status)
            conn.commit()
        except Exception as e:
            logger.error(f"Error marking {entity_type} #{entity_id} status: {e}")
        finally:
            if conn:
                conn.close()

    def _count_pending_items(self) -> int:
        """Count how many albums + tracks still need processing"""
        conn = None
        try:
            from core.library2.worker_queue import pending_count

            conn = self.db._get_connection()
            return pending_count(conn, 'bandcamp', retry_after_days=self.retry_days,
                                 entity_types=_ENTITY_TYPES)
        except Exception as e:
            logger.error(f"Error counting pending items: {e}")
            return 0
        finally:
            if conn:
                conn.close()

    def _get_progress_breakdown(self) -> Dict[str, Dict[str, int]]:
        """Get progress breakdown by entity type"""
        conn = None
        try:
            from core.library2.worker_queue import progress_breakdown

            conn = self.db._get_connection()
            return progress_breakdown(conn, 'bandcamp', entity_types=_ENTITY_TYPES)
        except Exception as e:
            logger.error(f"Error getting progress breakdown: {e}")
            return {}
        finally:
            if conn:
                conn.close()
