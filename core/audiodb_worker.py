import json
import threading
import time
from contextlib import closing
from core.acceleration import ratio as sequence_ratio
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from core.text.title_match import numbers_conflict
from utils.logging_config import get_logger
from utils.log_context import item_ident, with_job
from core.lookup_failures import watched
from database.music_database import MusicDatabase
from core.audiodb_client import AudioDBClient, as_record
from core.library2.ours import Ours, said
from core.library2.worker_support import MATCHED, NO_STORED_ID, honor_stored_match, match_artist, stored_provider_id
from core.worker_utils import bare_name, interruptible_sleep
from core import outage
from core.item_clock import ItemClock

logger = get_logger("audiodb_worker")


class AudioDBWorker:
    """Background worker for enriching library artists, albums, and tracks with AudioDB metadata

    Which match it may take: docs/library-v2-data-flow.md, "Is this really it?".
    """

    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()

    def __init__(self, database: MusicDatabase):
        self.db = database
        self.client = AudioDBClient()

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

        logger.info("AudioDB background worker initialized")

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
        logger.info("AudioDB background worker started")

    def stop(self):
        """Stop the background worker"""
        if not self.running:
            return

        logger.info("Stopping AudioDB worker...")
        self.should_stop = True
        self.running = False
        self._stop_event.set()

        if self.thread:
            self.thread.join(timeout=1)

        logger.info("AudioDB worker stopped")

    def pause(self):
        """Pause the worker"""
        if not self.running:
            logger.warning("Worker not running, cannot pause")
            return

        self.paused = True
        logger.info("AudioDB worker paused")

    def resume(self):
        """Resume the worker"""
        if not self.running:
            logger.warning("Worker not running, start it first")
            return

        self.paused = False
        logger.info("AudioDB worker resumed")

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
            'current_item': self.current_item,
            'stats': self.stats.copy(),
            'progress': progress
        }

    def _run(self):
        """Main worker loop"""
        logger.info("AudioDB worker thread started")

        while not self.should_stop:
            try:
                if self.paused:
                    interruptible_sleep(self._stop_event, 1)
                    continue

                # audiodb is paused for an outage: its calls fail at once and every
                # item would read as not found. wait it out
                if outage.blocked('audiodb'):
                    self.current_item = None
                    interruptible_sleep(self._stop_event, 2)
                    continue

                self.current_item = None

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
                        logger.debug("null id table resolve failed: %s", e)
                    continue


                self._process_item(item)

                interruptible_sleep(self._stop_event, 2)

            except Exception as e:
                logger.error(f"Error in worker loop: {e}")
                interruptible_sleep(self._stop_event, 5)

        logger.info("AudioDB worker thread finished")

    # AudioDB retries 'error' alongside 'not_found'. Issue #553 marks transient
    # AudioDB outages (timeouts, 500s) instead of leaving the row NULL, and without
    # this those rows would stay errored forever.
    _RETRY_STATUSES = ('error', 'not_found')

    def _get_next_item(self) -> Optional[Dict[str, Any]]:
        """Get next item to process from the Library-v2 catalogue.

        Priority, retry window and the pinned-group override all live in
        ``core.library2.worker_queue`` — the same rules every enrichment worker
        uses (docs §32.3.1 stage 2).
        """
        conn = None
        try:
            from core.library2.worker_queue import next_pending
            from core.worker_utils import read_enrichment_priority

            conn = self.db._get_connection()
            return next_pending(
                conn, 'audiodb',
                retry_after_days=self.retry_days,
                pinned=read_enrichment_priority('audiodb') or None,
                retry_statuses=self._RETRY_STATUSES,
            )

        except Exception as e:
            logger.error(f"Error getting next item: {e}")
            return None
        finally:
            if conn:
                conn.close()

    def _normalize_name(self, name: str) -> str:
        return bare_name(name)

    def _artists_found(self, artist_id: int, name: str) -> list:
        """the artist of our MusicBrainz id, AudioDB keeps those. without one
        the search's best, unless it is another MusicBrainz artist"""
        with closing(self.db._get_connection()) as conn:
            mbid = stored_provider_id(conn, 'artist', artist_id, 'musicbrainz')
        found = self.client.lookup_artist_by_mbid(mbid) if mbid else None
        if not found:
            found = self.client.search_artist(name)
            if mbid and found and (found.get('strMusicBrainzID') or mbid).lower() != mbid.lower():
                found = None
        return [{**found, 'id': found.get('idArtist'), 'name': found.get('strArtist')}] if found else []

    def _name_matches(self, query_name: str, result_name: str) -> bool:
        """Check if AudioDB result name matches our query with fuzzy matching"""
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
        logger.debug(f"Name similarity: '{query_name}' vs '{result_name}' = {similarity:.2f}")
        return similarity >= self.name_similarity_threshold

    @with_job("audiodb", item_ident)
    @watched
    def _process_item(self, item: Dict[str, Any]):
        """Process a single item (artist, album, or track).
        If the entity already has an audiodb_id (e.g. from manual match),
        uses it for direct lookup instead of searching by name."""
        try:
            item_type = item['type']
            item_id = item['id']
            item_name = item['name']

            logger.debug(f"Processing {item_type} #{item_id}: {item_name}")

            if item_type == 'artist':
                match_artist(self, 'audiodb', item_id, item_name, whole=True, read=self.client.lookup_artist_by_id,
                             search=lambda name: self._artists_found(item_id, name))
                return

            of_album = item_type == 'album'
            look_up = self.client.lookup_album_by_id if of_album else self.client.lookup_track_by_id
            search = self.client.search_album if of_album else self.client.search_track
            update = self._update_album if of_album else self._update_track
            ours = (Ours.album if of_album else Ours.song)(self.db, item_id, 'audiodb')
            # a stored id is refreshed, not searched over. a timeout is an
            # error with a retry window, or the row comes up on every tick (#553)
            stored = honor_stored_match(
                self.db, entity_type=item_type, entity_id=item_id, service='audiodb',
                fetch=lambda its_id: as_record(look_up(its_id)),
                on_match=lambda entity_id, _its_id, data: update(entity_id, data),
                log_prefix='AudioDB', ours=ours)
            if stored != NO_STORED_ID:
                self.stats['matched' if stored == MATCHED else 'errors'] += 1
                return
            result = as_record(search(item.get('artist', ''), item_name))
            if ours.pick(item_name, [result] if result else [],
                         lambda title: self._name_matches(item_name, title)):
                update(item_id, result)
                self.stats['matched'] += 1
                logger.info(f"Matched {item_type} '{item_name}' -> AudioDB ID: {result['id']}")
            else:
                self._mark_status(item_type, item_id, 'not_found')
                self.stats['not_found'] += 1
                logger.debug(f"No match for {item_type} '{item_name}'")

        except Exception as e:
            logger.error(f"Error processing {item['type']} #{item['id']}: {e}")
            self.stats['errors'] += 1
            try:
                self._mark_status(item['type'], item['id'], 'error')
            except Exception as e2:
                logger.error(f"Error updating item status: {e2}")

    def _update_artist(self, artist_id: int, data: Dict[str, Any]):
        """Store AudioDB metadata for an artist using generic column names"""
        self._write('artist', artist_id, data.get('idArtist'), data, {
            'style': data.get('strStyle'),
            'mood': data.get('strMood'),
            'label': data.get('strLabel'),
            'banner_url': data.get('strArtistBanner'),
        }, image=data.get('strArtistThumb'),
            # the artist page's bio when last.fm has none (core.library2.artist_about)
            payload={'bio': (data.get('strBiographyEN') or '').strip() or None})

    def _update_album(self, album_id: int, data: Dict[str, Any]):
        """Store AudioDB metadata for an album using generic column names"""
        self._write('album', album_id, data.get('idAlbum'), data, {
            'style': data.get('strStyle'),
            'mood': data.get('strMood'),
        }, image=data.get('strAlbumThumb'))

    def _update_track(self, track_id: int, data: Dict[str, Any]):
        """Store AudioDB metadata for a track using generic column names"""
        # Tracks carry no artwork or genre columns of their own.
        self._write('track', track_id, data.get('idTrack'), data, {
            'style': data.get('strStyle'),
            'mood': data.get('strMood'),
        }, payload=said(as_record(data), data.get('idTrack')))

    def _write(self, entity_type: str, entity_id: int, provider_id,
               data: Dict[str, Any], columns: Dict[str, Any],
               image: Optional[str] = None,
               payload: Optional[Dict[str, Any]] = None):
        """One write path for all three entity types (docs §32.3.1 stage 2).

        ``columns`` are written outright: style/mood/label/banner_url carry no
        service in their names, but AudioDB is their only writer, so a fresh fetch
        is the newer truth. Artwork and genres are backfilled instead — they are
        shared with better sources and with the user's own choice.
        """
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment

            conn = self.db._get_connection()

            backfill = {}
            if image:
                backfill['image_url'] = image
            genre = data.get('strGenre')
            if genre and entity_type != 'track':
                from core.genre_filter import filter_genres
                from core.settings import config_manager as _cfg
                _filtered = filter_genres([genre], _cfg)
                if _filtered:
                    backfill['genres'] = json.dumps(_filtered)

            write_provider_enrichment(
                conn, entity_type=entity_type, entity_id=entity_id,
                service='audiodb',
                payload=payload,
                provider_id=provider_id,
                columns=columns,
                backfill=backfill or None,
            )
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='audiodb', status='matched')
            conn.commit()

        except Exception as e:
            logger.error(
                f"Error updating {entity_type} #{entity_id} with AudioDB data: {e}")
            raise
        finally:
            if conn:
                conn.close()

    def _mark_status(self, entity_type: str, entity_id: int, status: str):
        """Record the outcome of an attempt in the provider ledger.

        Replaces the legacy `audiodb_match_status`/`_last_attempted` column pair.
        Both `not_found` and `error` become due again after the retry window here —
        see `_RETRY_STATUSES`.
        """
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt

            conn = self.db._get_connection()
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='audiodb', status=status)
            conn.commit()
        except Exception as e:
            logger.error(f"Error marking {entity_type} #{entity_id} status: {e}")
        finally:
            if conn:
                conn.close()

    def _count_pending_items(self) -> int:
        """Count how many items still need processing"""
        conn = None
        try:
            from core.library2.worker_queue import pending_count

            conn = self.db._get_connection()
            return pending_count(conn, 'audiodb', retry_after_days=self.retry_days,
                                 retry_statuses=self._RETRY_STATUSES)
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
            return progress_breakdown(conn, 'audiodb')
        except Exception as e:
            logger.error(f"Error getting progress breakdown: {e}")
            return {}
        finally:
            if conn:
                conn.close()
