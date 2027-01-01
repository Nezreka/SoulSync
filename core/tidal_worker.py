import re
import threading
import time
from core.acceleration import ratio as sequence_ratio
from typing import Any, Callable, Dict, Optional
from datetime import datetime, timedelta
from core.text.title_match import numbers_conflict
from utils.logging_config import get_logger
from utils.log_context import item_ident, with_job
from core.lookup_failures import watched
from database.music_database import MusicDatabase
from core.tidal_client import TidalClient
from core.worker_utils import bare_name, idle_backoff_seconds, interruptible_sleep
from core.item_clock import ItemClock
from core.library2.ours import Ours, said
from core.library2.worker_support import (
    MATCHED,
    honor_stored_match,
    match_artist,
    song_on_its_album,
)

logger = get_logger("tidal_worker")


def _parse_duration_to_ms(duration) -> Optional[int]:
    """Convert duration to milliseconds. Handles integer seconds and ISO-8601 strings (PT3M36S)."""
    if not duration:
        return None
    if isinstance(duration, (int, float)) and duration > 0:
        return int(duration * 1000)
    if isinstance(duration, str) and duration.startswith('PT'):
        total_seconds = 0
        hours_match = re.search(r'(\d+)H', duration)
        minutes_match = re.search(r'(\d+)M', duration)
        seconds_match = re.search(r'(\d+)S', duration)
        if hours_match:
            total_seconds += int(hours_match.group(1)) * 3600
        if minutes_match:
            total_seconds += int(minutes_match.group(1)) * 60
        if seconds_match:
            total_seconds += int(seconds_match.group(1))
        if total_seconds > 0:
            return total_seconds * 1000
    return None


class TidalWorker:
    """Background worker for enriching library artists, albums, and tracks with Tidal metadata

    Which match it may take: docs/library-v2-data-flow.md, "Is this really it?".
    """

    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()

    def __init__(self, database: MusicDatabase, client: TidalClient = None):
        self.db = database
        self.client = client or TidalClient()

        # Worker state
        self.running = False
        self.paused = False
        self.should_stop = False
        self.thread = None
        self._stop_event = threading.Event()

        # Current item being processed (for UI tooltip)
        self.current_item = None

        # Consecutive empty-queue polls, drives idle_backoff_seconds()
        self._empty_streak = 0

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

        logger.info("Tidal background worker initialized")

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
        logger.info("Tidal background worker started")

    def stop(self):
        """Stop the background worker"""
        if not self.running:
            return

        logger.info("Stopping Tidal worker...")
        self.should_stop = True
        self.running = False
        self._stop_event.set()

        if self.thread:
            self.thread.join(timeout=1)

        logger.info("Tidal worker stopped")

    def pause(self):
        """Pause the worker"""
        if not self.running:
            logger.warning("Worker not running, cannot pause")
            return
        self.paused = True
        logger.info("Tidal worker paused")

    def resume(self):
        """Resume the worker"""
        if not self.running:
            logger.warning("Worker not running, start it first")
            return
        self.paused = False
        logger.info("Tidal worker resumed")

    def get_stats(self) -> Dict[str, Any]:
        """Get current statistics"""
        self.stats['pending'] = self._count_pending_items()

        progress = self._get_progress_breakdown()

        is_actually_running = self.running and (self.thread is not None and self.thread.is_alive())
        is_idle = is_actually_running and not self.paused and self.stats['pending'] == 0 and self.current_item is None

        authenticated = False
        try:
            authenticated = self.client.is_authenticated()
        except Exception as e:
            logger.debug("tidal auth status check: %s", e)

        return {
            'enabled': True,
            'running': is_actually_running and not self.paused,
            'paused': self.paused,
            'idle': is_idle,
            'authenticated': authenticated,
            'current_item': self.current_item,
            'stats': self.stats.copy(),
            'progress': progress
        }

    def _run(self):
        """Main worker loop"""
        logger.info("Tidal worker thread started")

        while not self.should_stop:
            try:
                if self.paused:
                    interruptible_sleep(self._stop_event, 1)
                    continue

                # Auth guard: sleep if not authenticated
                try:
                    if not self.client.is_authenticated():
                        self.current_item = None
                        interruptible_sleep(self._stop_event, 30)
                        continue
                except Exception:
                    interruptible_sleep(self._stop_event, 30)
                    continue

                self.current_item = None

                item = self._get_next_item()

                if not item:
                    logger.debug("No pending items, sleeping...")
                    interruptible_sleep(self._stop_event, idle_backoff_seconds(self._empty_streak))
                    self._empty_streak += 1
                    continue

                self._empty_streak = 0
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

                interruptible_sleep(self._stop_event, 2)

            except Exception as e:
                logger.error(f"Error in worker loop: {e}")
                interruptible_sleep(self._stop_event, 5)

        logger.info("Tidal worker thread finished")

    def _get_next_item(self) -> Optional[Dict[str, Any]]:
        """Get next item to process from the Library-v2 catalogue.

        Priority, retry window and the pinned-group override all live in
        ``core.library2.worker_queue`` — the same rules every enrichment worker uses
        (docs §32.3.1 stage 2).
        """
        conn = None
        try:
            from core.library2.worker_queue import next_pending
            from core.worker_utils import read_enrichment_priority

            conn = self.db._get_connection()
            return next_pending(
                conn, 'tidal',
                retry_after_days=self.retry_days,
                pinned=read_enrichment_priority('tidal') or None,
            )

        except Exception as e:
            logger.error(f"Error getting next item: {e}")
            return None
        finally:
            if conn:
                conn.close()

    def _normalize_name(self, name: str) -> str:
        return bare_name(name)

    def _name_matches(self, query_name: str, result_name: str) -> bool:
        """Check if Tidal result name matches our query with fuzzy matching"""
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

    @with_job("tidal", item_ident)
    @watched
    def _process_item(self, item: Dict[str, Any]):
        """Process a single item (artist, album, or track)"""
        try:
            item_type = item['type']
            item_id = item['id']
            item_name = item['name']

            logger.debug(f"Processing {item_type} #{item_id}: {item_name}")

            if item_type == 'artist':
                self._process_artist(item_id, item_name)
            elif item_type == 'album':
                self._process_album(item_id, item_name, item.get('artist', ''), item)
            elif item_type == 'track':
                self._process_track(item_id, item_name, item.get('artist', ''), item)

        except Exception as e:
            error_str = str(e).lower()
            if '429' in error_str or 'rate limit' in error_str:
                # Rate limit — don't mark as error, back off then retry
                logger.warning(f"Rate limited while processing {item['type']} #{item['id']}, backing off 30s")
                interruptible_sleep(self._stop_event, 30)
                return
            logger.error(f"Error processing {item['type']} #{item['id']}: {e}")
            self.stats['errors'] += 1
            try:
                self._mark_status(item['type'], item['id'], 'error')
            except Exception as e2:
                logger.error(f"Error updating item status: {e2}")

    def _get_existing_id(self, entity_type: str, entity_id: int) -> Optional[str]:
        """The Tidal id already stored for this entity, if any."""
        conn = None
        try:
            from core.library2.worker_support import stored_provider_id

            conn = self.db._get_connection()
            return stored_provider_id(conn, entity_type, entity_id, 'tidal')
        except Exception:
            return None
        finally:
            if conn:
                conn.close()

    def _process_artist(self, artist_id: int, artist_name: str):
        """Process an artist: search Tidal, verify, store metadata"""
        match_artist(self, 'tidal', artist_id, artist_name, read=self.client.get_artist,
                     search=self.client.search_artists)

    def _refresh_album_via_stored_id(self, album_id, stored_id, full_album_dict):
        """Issue #501 callback. Stored ID exists → fetched full Tidal
        album → call ``_update_album`` with the dict in both arg slots
        (search-result and full-data shapes overlap on the fields we
        need)."""
        self._update_album(album_id, full_album_dict, full_album_dict)

    def _refresh_track_via_stored_id(self, track_id, stored_id, full_track_dict):
        """Issue #501 callback for tracks — same pattern as albums."""
        self._update_track(track_id, full_track_dict, full_track_dict)

    def _process_album(self, album_id: int, album_name: str, artist_name: str, item: Dict[str, Any]):
        """Process an album: search Tidal, keep the one that is ours, store its metadata"""
        ours = Ours.album(self.db, album_id, 'tidal', songs=self._tracklist)
        # Issue #501: honor manual matches. Pre-fix this just marked
        # status='matched' without refreshing metadata. Now goes
        # through the full refresh path via the stored ID.
        _stored = honor_stored_match(
            self.db, entity_type='album', entity_id=album_id,
            service='tidal',
            fetch=self.client.get_album,
            on_match=self._refresh_album_via_stored_id,
            log_prefix='Tidal',
            ours=ours,
        )
        if _stored:
            # L2-005: a stored ID the source could not confirm right now is
            # NOT released to a fuzzy name search below — a transient provider
            # failure is not evidence that the ID is wrong, and searching
            # overwrote deliberately chosen matches with whatever came back.
            if _stored == MATCHED:
                self.stats['matched'] += 1
            return

        result = ours.pick(album_name, self.client.find_albums(artist_name, album_name),
                           lambda title: self._name_matches(album_name, title))
        if result is None:
            self._mark_status('album', album_id, 'not_found')
            self.stats['not_found'] += 1
            logger.debug(f"No match for album '{album_name}'")
            return
        self._update_album(album_id, result, result)
        self.stats['matched'] += 1
        logger.info(f"Matched album '{album_name}' -> Tidal ID: {result.get('id')}")

    def _tracklist(self, tidal_album_id: Any) -> list:
        """the songs of a Tidal album, kept for the last albums: every song of
        an album asks for them"""
        cache, key = self.__dict__.setdefault('_tracklists', {}), str(tidal_album_id)
        if key not in cache:
            tracks = self.client.get_album_tracks(key) or []
            if len(cache) >= 64:
                cache.clear()
            cache[key] = tracks
        return cache[key]

    def _track_from_matched_album(self, ours: Ours, track_name: str,
                                  fits: Callable[[str], bool]) -> Optional[Dict[str, Any]]:
        """the song on the release its album is matched to, asked before
        anything else (#2456)"""
        best = song_on_its_album(self.db, ours, track_name, fits)
        if best is None:
            return None
        full_track = self.client.get_track(best.id)
        if full_track is None:
            raise RuntimeError(f"Tidal has track {best.id} on its album but no details of it")
        return full_track

    def _process_track(self, track_id: int, track_name: str, artist_name: str, item: Dict[str, Any]):
        """Process a track: find the one that is ours, store its metadata"""
        ours = Ours.song(self.db, track_id, 'tidal', songs=self._tracklist)
        # Issue #501: honor manual matches.
        _stored = honor_stored_match(
            self.db, entity_type='track', entity_id=track_id,
            service='tidal',
            fetch=self.client.get_track,
            on_match=self._refresh_track_via_stored_id,
            log_prefix='Tidal',
            ours=ours,
        )
        if _stored:
            # L2-005: a stored ID the source could not confirm right now is
            # NOT released to a fuzzy name search below — a transient provider
            # failure is not evidence that the ID is wrong, and searching
            # overwrote deliberately chosen matches with whatever came back.
            if _stored == MATCHED:
                self.stats['matched'] += 1
            return

        def fits(title: str) -> bool:
            return self._name_matches(track_name, title)

        # the album it is on first, then the isrc its file carries (one
        # request), a search last
        result = (self._track_from_matched_album(ours, track_name, fits)
                  or ours.pick(track_name, [hit for code in sorted(ours.codes)
                                            for hit in self.client.tracks_by_isrc(code)], fits)
                  or ours.pick(track_name, self.client.find_tracks(artist_name, track_name), fits))
        if result is None:
            self._mark_status('track', track_id, 'not_found')
            self.stats['not_found'] += 1
            logger.debug(f"No match for track '{track_name}'")
            return
        self._update_track(track_id, result, result)
        self.stats['matched'] += 1
        logger.info(f"Matched track '{track_name}' -> Tidal ID: {result.get('id')}")

    @staticmethod
    def _text(value) -> Optional[str]:
        """Label and copyright arrive as a string or as a JSON:API named object."""
        if isinstance(value, dict):
            value = value.get('name') or value.get('text')
        return str(value) if value not in (None, '') else None

    @staticmethod
    def _artist_image(data: Dict[str, Any],
                      full_data: Optional[Dict[str, Any]]) -> Optional[str]:
        """Tidal exposes artwork four different ways depending on the endpoint:
        a sized ``picture`` array, a bare ``picture`` string, JSON:API
        ``imageLinks``, or ``image``. Largest first where there is a choice."""
        if full_data:
            pictures = full_data.get('picture', [])
            if isinstance(pictures, list) and pictures:
                for size in ('1080x1080', '750x750', '480x480', '320x320'):
                    for pic in pictures:
                        if isinstance(pic, dict) and size in pic.get('url', ''):
                            return pic['url']
                first = pictures[0]
                return first.get('url') if isinstance(first, dict) else str(first)
            if isinstance(pictures, str) and pictures:
                return pictures
            for link in full_data.get('imageLinks', []) or []:
                if isinstance(link, dict) and link.get('href'):
                    return link['href']
        candidate = data.get('picture') or data.get('image') or ''
        if isinstance(candidate, list) and candidate:
            first = candidate[0]
            return first.get('url') if isinstance(first, dict) else str(first)
        return candidate or None

    @staticmethod
    def _album_image(data: Dict[str, Any]) -> Optional[str]:
        cover = data.get('cover') or data.get('image') or ''
        if isinstance(cover, list) and cover:
            first = cover[0]
            return first.get('url') if isinstance(first, dict) else str(first)
        if isinstance(cover, str) and cover:
            return cover
        for link in data.get('imageLinks', []) or []:
            if isinstance(link, dict) and link.get('href'):
                return link['href']
        return None

    def _update_artist(self, artist_id: int, data: Dict[str, Any],
                       full_data: Optional[Dict[str, Any]] = None):
        """Store Tidal metadata for an artist"""
        self._write('artist', artist_id, data.get('id'),
                    backfill={'image_url': self._artist_image(data, full_data or data)})

    def _update_album(self, album_id: int, search_data: Dict[str, Any],
                      full_data: Optional[Dict[str, Any]]):
        """Store Tidal metadata for an album"""
        data = full_data or search_data
        backfill = {'image_url': self._album_image(data),
                    'label': self._text(data.get('label')),
                    'upc': str(data.get('upc') or data.get('barcodeId') or '') or None}
        explicit = data.get('explicit')
        if explicit is not None:
            backfill['explicit'] = 1 if explicit else 0
        num_tracks = data.get('numberOfTracks', data.get('numberOfItems'))
        if isinstance(num_tracks, int) and num_tracks > 0:
            backfill['track_count'] = num_tracks
        # lib2_albums.duration (ms) fills while empty, as 3.6.1 filled
        # albums.duration; copyright has no album column and stays in the payload
        duration_ms = _parse_duration_to_ms(data.get('duration'))
        if duration_ms:
            backfill['duration'] = duration_ms
        payload = {'duration_ms': duration_ms,
                   'copyright': self._text(data.get('copyright'))}
        self._write('album', album_id, search_data.get('id'),
                    backfill=backfill, payload=payload)

    def _update_track(self, track_id: int, search_data: Dict[str, Any],
                      full_data: Optional[Dict[str, Any]]):
        """Store Tidal metadata for a track"""
        data = full_data or search_data
        backfill = {'copyright': self._text(data.get('copyright')),
                    'duration': _parse_duration_to_ms(data.get('duration'))}
        explicit = data.get('explicit')
        if explicit is not None:
            backfill['explicit'] = 1 if explicit else 0
        isrc = data.get('isrc')
        if isinstance(isrc, dict):
            isrc = isrc.get('value') or isrc.get('id')
        if isinstance(isrc, str) and isrc:
            backfill['isrc'] = isrc
        self._write('track', track_id, search_data.get('id'), backfill=backfill,
                    payload=said(data, search_data.get('id')),
                    artists=data.get('artists'))

    def _write(self, entity_type: str, entity_id: int, provider_id,
               backfill: Optional[Dict[str, Any]] = None,
               payload: Optional[Dict[str, Any]] = None,
               artists: Optional[list] = None):
        """One write path for all three entity types (docs §32.3.1 stage 2).

        Everything outside Tidal's own id is backfill — artwork, label, genres and
        the rest are shared with better sources and with the user's own choice. The
        old code committed the id first and then backfilled in a second transaction
        so a bad value could not lose the match; write_provider_enrichment simply
        skips an empty value, which needs no second commit.
        """
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt
            from core.library2.provider_writes import write_provider_enrichment

            conn = self.db._get_connection()
            write_provider_enrichment(
                conn, entity_type=entity_type, entity_id=entity_id,
                service='tidal',
                payload=payload,
                provider_id=str(provider_id) if provider_id else None,
                backfill={k: v for k, v in (backfill or {}).items() if v is not None}
                or None,
            )
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='tidal', status='matched')
            conn.commit()
        except Exception as e:
            logger.error(f"Error updating {entity_type} #{entity_id} with Tidal data: {e}")
            raise
        finally:
            if conn:
                conn.close()
        if entity_type == 'track' and provider_id:
            # every artist Tidal credits on it: the evidence the credit
            # decisions read (Split Artists' confirmation among them)
            from core.library2.provider_credits import keep_match_credits
            keep_match_credits(self.db, 'track', entity_id, 'tidal', str(provider_id), artists)

    def _mark_status(self, entity_type: str, entity_id: int, status: str):
        """Record the outcome of an attempt in the provider ledger.

        Replaces the legacy `tidal_match_status`/`_last_attempted` column pair.
        Both `not_found` and `error` become due again after the retry
        window; a source-wide outage is handled by the worker's own backoff
        before an attempt is ever recorded, so it cannot become a tight loop.
        """
        conn = None
        try:
            from core.library2.provider_attempts import record_attempt

            conn = self.db._get_connection()
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service='tidal', status=status)
            conn.commit()
        except Exception as e:
            logger.error(f"Error marking {entity_type} #{entity_id} status: {e}")
        finally:
            if conn:
                conn.close()

    def _count_pending_items(self) -> int:
        conn = None
        try:
            from core.library2.worker_queue import pending_count

            conn = self.db._get_connection()
            return pending_count(conn, 'tidal', retry_after_days=self.retry_days)
        except Exception as e:
            logger.error(f"Error counting pending items: {e}")
            return 0
        finally:
            if conn:
                conn.close()

    def _get_progress_breakdown(self) -> Dict[str, Dict[str, int]]:
        conn = None
        try:
            from core.library2.worker_queue import progress_breakdown

            conn = self.db._get_connection()
            return progress_breakdown(conn, 'tidal')
        except Exception as e:
            logger.error(f"Error getting progress breakdown: {e}")
            return {}
        finally:
            if conn:
                conn.close()
