import json
import re
import threading
import time
from core.acceleration import ratio as sequence_ratio
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from core.text.title_match import numbers_conflict
from utils.logging_config import get_logger
from utils.log_context import item_ident, with_job
from database.music_database import MusicDatabase
from core.genius_client import GeniusClient, as_record
from core.lookup_failures import watch_lookup_failures
from core.library2.ours import Ours, said
from core.library2.worker_support import MATCHED, NO_STORED_ID, honor_stored_match, look_again, match_artist
from core.settings import config_manager
from core.worker_utils import interruptible_sleep
from core.item_clock import ItemClock

logger = get_logger("genius_worker")


class GeniusWorker:
    """Background worker for enriching library artists and tracks with Genius metadata.

    Enriches:
      - Artists: Genius ID, description, alternate names, image
      - Tracks: Genius ID, lyrics, description, song art URL
    Note: Genius is song/artist-focused — album enrichment is minimal (ID only from song data).

    Which match it may take: docs/library-v2-data-flow.md, "Is this really it?".
    """

    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()
    _ask_again = False  # after a new token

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
        self.name_similarity_threshold = 0.75  # Slightly lower — Genius titles often include featured artists

        logger.info("Genius background worker initialized")

    def _init_client(self):
        """Initialize or reinitialize the Genius client from config"""
        access_token = config_manager.get('genius.access_token', '')
        had = getattr(self, 'client', None)
        self.client = GeniusClient(access_token=access_token)
        self._ask_again = self._ask_again or bool(had is not None and access_token
                                                  and access_token != had.access_token)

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
        logger.info("Genius background worker started")

    def stop(self):
        """Stop the background worker"""
        if not self.running:
            return

        logger.info("Stopping Genius worker...")
        self.should_stop = True
        self.running = False
        self._stop_event.set()

        if self.thread:
            self.thread.join(timeout=1)

        logger.info("Genius worker stopped")

    def pause(self):
        """Pause the worker"""
        if not self.running:
            logger.warning("Worker not running, cannot pause")
            return
        self.paused = True
        logger.info("Genius worker paused")

    def resume(self):
        """Resume the worker"""
        if not self.running:
            logger.warning("Worker not running, start it first")
            return
        self.paused = False
        logger.info("Genius worker resumed")

    def get_stats(self) -> Dict[str, Any]:
        """Get current statistics"""
        self.stats['pending'] = self._count_pending_items()
        progress = self._get_progress_breakdown()
        is_actually_running = self.running and (self.thread is not None and self.thread.is_alive())
        is_idle = is_actually_running and not self.paused and self.stats['pending'] == 0 and self.current_item is None

        return {
            'enabled': True,
            'running': is_actually_running and not self.paused,
            'paused': self.paused,
            'idle': is_idle,
            'authenticated': bool(self.client and self.client.access_token),
            'current_item': self.current_item,
            'stats': self.stats.copy(),
            'progress': progress
        }

    def _run(self):
        """Main worker loop"""
        logger.info("Genius worker thread started")

        while not self.should_stop:
            try:
                if self.paused:
                    interruptible_sleep(self._stop_event, 1)
                    continue

                # Check if access token is configured
                if not self.client.access_token:
                    self._init_client()
                    if not self.client.access_token:
                        interruptible_sleep(self._stop_event, 30)
                        continue

                self.current_item = None
                if self._ask_again:
                    self._ask_again = False
                    look_again(self, 'genius')
                item = self._get_next_item()

                if not item:
                    logger.debug("No pending items, sleeping...")
                    interruptible_sleep(self._stop_event, 10)
                    continue

                self.current_item = item
                # Guard: skip items with None/NULL IDs to prevent infinite enrichment loops
                item_id = item.get('id') or item.get('artist_id') or item.get('album_id')
                if item_id is None:
                    logger.warning(f"Skipping {item.get('type', 'unknown')} with NULL id: {item.get('name', '?')} — marking as error")
                    try:
                        itype = item.get('type', '')
                        table = 'artists' if 'artist' in itype else ('albums' if 'album' in itype else 'tracks')
                        # Can't mark status without an ID — just skip
                    except Exception as e:
                        logger.debug("null-id item type lookup: %s", e)
                    continue

                self._process_item(item)

                # Genius rate limiting is conservative (500ms per call) + lyrics scraping
                interruptible_sleep(self._stop_event, 1)

            except Exception as e:
                logger.error(f"Error in worker loop: {e}")
                interruptible_sleep(self._stop_event, 5)

        logger.info("Genius worker thread finished")

    def _get_next_item(self) -> Optional[Dict[str, Any]]:
        """Get next item to process from the Library-v2 catalogue.

        Genius is artist+track focused — there are no album endpoints, so albums
        are excluded rather than attempted and marked. Priority, retry window and
        the pinned-group override come from ``core.library2.worker_queue``
        (docs §32.3.1 stage 2).
        """
        conn = None
        try:
            from core.library2.worker_queue import next_pending
            from core.worker_utils import read_enrichment_priority

            pinned = read_enrichment_priority('genius')
            conn = self.db._get_connection()
            return next_pending(
                conn, 'genius',
                entity_types=('artist', 'track'),
                retry_after_days=self.retry_days,
                pinned=pinned if pinned in ('artist', 'track') else None,
            )
        except Exception as e:
            logger.error(f"Error getting next item: {e}")
            return None
        finally:
            if conn:
                conn.close()

    def _normalize_name(self, name: str) -> str:
        """Normalize provider titles before fuzzy comparison."""
        name = (name or '').lower().strip()
        name = re.sub(r'\s*\(.*?\)\s*', ' ', name)
        name = re.sub(r'\s*\[.*?\]\s*', ' ', name)  # Also strip brackets (Genius uses these)
        name = re.sub(r'\s+[-–—]\s+.*$', '', name)
        name = re.sub(r'\s*feat\.?\s+.*$', '', name)  # Strip featuring
        name = re.sub(r'[^\w\s]', '', name)
        return re.sub(r'\s+', ' ', name).strip()

    def _name_matches(self, query_name: str, result_name: str) -> bool:
        """Match names without treating two normalized-empty titles as equal."""
        # names that differ by a number are other releases: 'Group Therapy 702'
        # scored 0.94 of 701 and its ids landed on 701's rows (#2134)
        if numbers_conflict(query_name or '', result_name or ''):
            return False
        norm_query = self._normalize_name(query_name)
        norm_result = self._normalize_name(result_name)
        if not norm_query or not norm_result:
            raw_query = (query_name or '').strip().lower()
            raw_result = (result_name or '').strip().lower()
            return bool(raw_query) and raw_query == raw_result
        similarity = sequence_ratio(norm_query, norm_result)
        logger.debug(
            "Name similarity: '%s' vs '%s' = %.2f",
            query_name,
            result_name,
            similarity,
        )
        return similarity >= self.name_similarity_threshold

    @with_job("genius", item_ident)
    def _process_item(self, item: Dict[str, Any]):
        """Process a single item (artist or track)"""
        try:
            item_type = item['type']
            item_id = item['id']
            item_name = item['name']

            logger.debug(f"Processing {item_type} #{item_id}: {item_name}")

            # a refused token is no "not found" (provider_attempts)
            with watch_lookup_failures():
                if item_type == 'artist':
                    self._process_artist(item_id, item_name)
                elif item_type == 'track':
                    self._process_track(item_id, item_name, item.get('artist', ''))

        except Exception as e:
            logger.error(f"Error processing {item['type']} #{item['id']}: {e}")
            self.stats['errors'] += 1
            try:
                self._mark_status(item['type'], item['id'], 'error')
            except Exception as e2:
                logger.error(f"Error updating item status: {e2}")

    @staticmethod
    def _usable_id(value: Any) -> Optional[int]:
        """a stored Genius id as the number the api takes, or None.

        ids arrive as ints, digit strings, raw bytes, and (#2600) as the
        text of a bytes value, "b'9793834'": something once wrote str() of
        a bytes tag value. that text is the same id written down wrong, so
        it is read back exactly; anything else that isn't digits is refused,
        never guessed at."""
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value if value > 0 else None
        if isinstance(value, (bytes, bytearray)):
            value = bytes(value).decode("ascii", "ignore")
        text = str(value or "").strip()
        m = re.fullmatch(r"b(['\"])(\d+)\1", text)
        if m:
            text = m.group(2)
        return int(text) if text.isdigit() and int(text) > 0 else None

    def _by_id(self, get: Any, its_id: Any) -> Optional[Dict[str, Any]]:
        """what Genius has under a stored id. one that isn't a number raises:
        that is recorded like any failed lookup, or the row would be the next
        one again a second later, forever (#2600)"""
        usable = self._usable_id(its_id)
        if usable is None:
            raise ValueError(f"Genius id {its_id!r} isn't a number")
        return get(usable)

    def _process_artist(self, artist_id: int, artist_name: str):
        match_artist(self, 'genius', artist_id, artist_name,
                     read=lambda its_id: self._by_id(self.client.get_artist, its_id),
                     search=lambda name: self.client.search_artists(name, limit=10))

    def _process_track(self, track_id: int, track_name: str, artist_name: str):
        """Find the song on Genius that is the library's, store it with its lyrics."""
        ours = Ours.song(self.db, track_id, 'genius')

        def read(its_id: Any) -> Optional[Dict[str, Any]]:
            return as_record(self._by_id(self.client.get_song, its_id))

        stored = honor_stored_match(
            self.db, entity_type='track', entity_id=track_id, service='genius', fetch=read,
            on_match=lambda _track_id, _its_id, song: self._store_song(track_id, song),
            log_prefix='Genius', ours=ours)
        if stored != NO_STORED_ID:
            self.stats['matched' if stored == MATCHED else 'errors'] += 1
            return
        hits = [as_record(hit.get('result')) for hit in
                self.client.search(f"{artist_name} {track_name}", per_page=5) or ()]
        found = ours.pick(track_name, [hit for hit in hits if hit],
                          lambda title: self._name_matches(track_name, title))
        if not found:
            self._mark_status('track', track_id, 'not_found')
            self.stats['not_found'] += 1
            logger.debug(f"No match for track '{track_name}'")
            return
        song = read(found['id'])
        if song is None:
            self._mark_status('track', track_id, 'error')
            self.stats['errors'] += 1
            logger.warning(f"Track '{track_name}' matched but full details unavailable, will retry")
            return
        self._store_song(track_id, song)
        self.stats['matched'] += 1
        logger.info(f"Matched track '{track_name}' -> Genius ID: {song.get('id')}")

    def _store_song(self, track_id: int, song: Dict[str, Any]):
        lyrics = None
        if song.get('url'):
            try:
                lyrics = self.client.get_lyrics(song['url'])
            except Exception as e:  # noqa: BLE001 - the match is worth keeping without them
                logger.debug("genius lyrics scrape: %s", e)
        self._update_track(track_id, song, lyrics)

    def _update_artist(self, artist_id: int, data: Dict[str, Any]):
        """Store Genius metadata for an artist"""
        conn = None
        try:
            conn = self.db._get_connection()

            genius_id = str(self._usable_id(data.get('id')) or '')
            description = self.client.extract_description(data.get('description'))
            image_url = data.get('image_url')
            genius_url = data.get('url')

            # Alternate names
            alt_names = data.get('alternate_names', [])
            alt_names_json = json.dumps(alt_names) if alt_names else None

            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment

            write_provider_enrichment(
                conn, entity_type='artist', entity_id=artist_id, service='genius',
                payload={
                    'description': description,
                    'alt_names': alt_names or None,
                    'url': genius_url,
                },
                provider_id=genius_id or None,
                # Genius artwork is a fallback, exactly as before.
                backfill={'image_url': image_url} if image_url else None,
            )
            record_attempt(conn, entity_type='artist', entity_id=artist_id,
                           service='genius', status='matched')
            conn.commit()

        except Exception as e:
            logger.error(f"Error updating artist #{artist_id} with Genius data: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _update_track(self, track_id: int, data: Dict[str, Any], lyrics: Optional[str]):
        """Store Genius metadata for a track"""
        conn = None
        try:
            conn = self.db._get_connection()

            genius_id = str(self._usable_id(data.get('id')) or '')
            description = self.client.extract_description(data.get('description'))

            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment

            write_provider_enrichment(
                conn, entity_type='track', entity_id=track_id, service='genius',
                payload={**said(as_record(data), genius_id), 'description': description, 'url': data.get('url')},
                provider_id=genius_id or None,
                # Lyrics are not a fallback: a fresh fetch is the newer truth.
                # A failed fetch passes None and leaves what is stored alone.
                columns={'genius_lyrics': lyrics},
            )
            record_attempt(conn, entity_type='track', entity_id=track_id,
                           service='genius', status='matched')
            conn.commit()

        except Exception as e:
            logger.error(f"Error updating track #{track_id} with Genius data: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _mark_status(self, entity_type: str, entity_id: int, status: str):
        """Record the outcome of an attempt in the provider ledger."""
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt

            conn = self.db._get_connection()
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='genius', status=status)
            conn.commit()
        except Exception as e:
            logger.error(f"Error marking {entity_type} #{entity_id} status: {e}")
        finally:
            if conn:
                conn.close()

    def _count_pending_items(self) -> int:
        """Count how many items still need processing (artists + tracks only)"""
        conn = None
        try:
            from core.library2.worker_queue import pending_count

            conn = self.db._get_connection()
            return pending_count(conn, 'genius', entity_types=('artist', 'track'),
                                 retry_after_days=self.retry_days)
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
            return progress_breakdown(conn, 'genius',
                                      entity_types=('artist', 'track'))
        except Exception as e:
            logger.error(f"Error getting progress breakdown: {e}")
            return {}
        finally:
            if conn:
                conn.close()
