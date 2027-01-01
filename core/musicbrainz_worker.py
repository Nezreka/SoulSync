import json
import threading
import time
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
from utils.logging_config import get_logger
from utils.log_context import item_ident, with_job
from database.music_database import MusicDatabase
from core.musicbrainz_service import MusicBrainzService
from core.worker_utils import interruptible_sleep
from core import outage
from core.lookup_failures import was_down, watched
from core.library2.worker_support import match_artist
from core.item_clock import ItemClock

logger = get_logger("musicbrainz_worker")


def track_match_artists(track_artist, library_artist):
    """artist names to try for a track's recording match, in order: the track's
    own credit, then the library (album) artist. one entry when they're the
    same, so a normal album asks exactly what it always did."""
    own = str(track_artist or '').strip()
    library = str(library_artist or '').strip()
    if not own or own.casefold() == library.casefold():
        # same artist, keep the library's spelling so its mbid pin still works
        return [library_artist]
    return [own, library_artist] if library else [own]


def library_song(conn, track_id) -> Dict[str, Any]:
    """what the library knows of a song that tells its recording apart.

    Upstream (#1509, #1608): the length of the song on disk gates the recording
    match, the same one Metadata Check holds it to (docs/library-v2-data-flow.md,
    whose.its_recording). the catalogue's is often a source's, rounded: what fits
    that and not the file came off and back on. the artist the track itself is
    credited to is asked before the album's (a soundtrack's singer); #1705: its
    stored ISRC feeds the exact-identifier rung."""
    row = conn.execute(
        "SELECT (SELECT ar.name FROM lib2_track_artists ta "
        "   JOIN lib2_artists ar ON ar.id = ta.artist_id "
        "  WHERE ta.track_id = t.id "
        "  ORDER BY CASE WHEN ta.role = 'primary' THEN 0 ELSE 1 END, "
        "           ta.position, ta.artist_id LIMIT 1), t.isrc "
        "FROM lib2_tracks t WHERE t.id = ?", (track_id,)).fetchone()
    if not row:
        return {}
    from core.library2.whose import held_song
    held = held_song(conn, track_id)
    return {'track_artist': row[0], 'isrc': row[1], 'duration': held.length or None if held else None}


def match_song(service, song: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the MusicBrainz recording of a library song (``name``, ``artist`` and what
    ``library_song`` says), None when none is it for certain. everybody who wants
    a song's recording id asks here."""
    # The artist pass runs before tracks (priority 1), so the
    # catalogue usually already holds this artist's MBID — pass
    # it in so the recording match is gated on the known identity
    # (#1509) instead of trusting the printed credit text. The
    # track's own duration (ms) feeds the length gate the same
    # way. Both are best-effort: None falls back to the old
    # name-only behaviour.
    #
    # the track's own artist goes first. on a soundtrack the library
    # artist is the album's (lin-manuel miranda), the recording is
    # credited to the singer, so asking by the album artist finds
    # nothing (#1608). the album artist is still the fallback.
    for artist_name in track_match_artists(song.get('track_artist'), song.get('artist')):
        result = service.match_recording(
            song['name'], artist_name,
            artist_mbid=service._artist_row_mbid(artist_name),
            duration_ms=song.get('duration'),
            # #1705: the track's stored ISRC, when an earlier
            # source pass recorded one — the exact-identifier
            # rung inside match_recording.
            isrc=song.get('isrc'))
        if result and result.get('mbid'):
            return result
    return None


def _first_name(artists) -> str:
    """The first artist name from a Spotify-shaped artists list
    ([{'name': ...}] or [str]), or ''."""
    if not isinstance(artists, list) or not artists:
        return ''
    first = artists[0]
    if isinstance(first, dict):
        return str(first.get('name') or '').strip()
    return str(first or '').strip()


# keys a wishlist row's track data may already carry a release group under
# (MusicBrainz-sourced adds); taken as-is before any search
WISHLIST_RG_KEYS = ('musicbrainz_release_group_id', 'musicbrainz_releasegroup_id', 'release_group_mbid')


def wishlist_album_query(track_data) -> Dict[str, str]:
    """What to match a wishlist row's album by: {'album', 'artist',
    'release_group'}. The album's own artist wins over the track's (a
    feature on a compilation is still that compilation); release_group is
    set only when the row already carries one."""
    if isinstance(track_data, str):
        try:
            track_data = json.loads(track_data)
        except (ValueError, TypeError):
            track_data = {}
    if not isinstance(track_data, dict):
        track_data = {}
    album = track_data.get('album')
    album_name = (album.get('name') if isinstance(album, dict) else album) or ''
    album_artist = _first_name(album.get('artists')) if isinstance(album, dict) else ''
    known = ''
    for key in WISHLIST_RG_KEYS:
        value = track_data.get(key)
        if isinstance(value, str) and len(value.strip()) == 36:
            known = value.strip().lower()
            break
    return {
        'album': str(album_name).strip(),
        'artist': album_artist or _first_name(track_data.get('artists')),
        'release_group': known,
    }


def _album_titles_of_wishlist(conn, album: str, artist: str) -> list:
    """The track titles the wishlist holds for this album, any profile."""
    titles = []
    for name, data in conn.execute(
            "SELECT json_extract(spotify_data, '$.name'), spotify_data FROM wishlist_tracks"
            " WHERE json_extract(spotify_data, '$.album.name') = ?", (album,)):
        query = wishlist_album_query(data)
        if query['artist'].casefold() == (artist or '').casefold() and name:
            titles.append(name)
    return titles


def forget_unasked(db) -> int:
    """songs and albums marked "not found" while MusicBrainz was down are asked
    again (#3213). every real miss is in the lookup cache, these never got that
    far. once per library: from now on the two are told apart when they happen"""
    done = "musicbrainz_unasked_released"
    if db.get_preference(done):
        return 0
    conn = db._get_connection()
    try:
        rows = [row[0] for entity, table, kind in (("track", "lib2_tracks", "recording"),
                                                   ("album", "lib2_albums", "release"))
                for row in conn.execute(
                    "SELECT a.rowid FROM lib2_provider_attempts a"
                    f" JOIN {table} e ON e.id = a.entity_id"
                    " WHERE a.entity_type = ? AND a.service = 'musicbrainz' AND a.status = 'not_found'"
                    " AND a.last_attempted_at > datetime('now', '-30 days')"
                    " AND NOT EXISTS (SELECT 1 FROM musicbrainz_cache c"
                    "                  WHERE c.entity_type = ? AND c.entity_name = e.title)",
                    (entity, kind))]
        for start in range(0, len(rows), 500):
            some = rows[start:start + 500]
            conn.execute("DELETE FROM lib2_provider_attempts WHERE status = 'not_found'"
                         f" AND rowid IN ({','.join('?' for _ in some)})", some)
            conn.commit()
    finally:
        conn.close()
    db.set_preference(done, "1")
    if rows:
        from core.library2.worker_queue import invalidate_pending_cache
        invalidate_pending_cache()
        logger.info("%d songs and albums MusicBrainz was never really asked about are looked up again", len(rows))
    return len(rows)


class MusicBrainzWorker:
    """Background worker for enriching library with MusicBrainz IDs

    Which match it may take: docs/library-v2-data-flow.md, "Is this really it?".
    """

    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()

    def __init__(self, database: MusicDatabase, app_name: str = "SoulSync", app_version: str = "1.0", contact_email: str = ""):
        self.db = database
        self.mb_service = MusicBrainzService(database, app_name, app_version, contact_email)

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

        # (album, artist) -> (time, (group, unread)): the rows of one wishlist
        # album share one track-list check (_match_wishlist_album)
        self._wishlist_verdicts: Dict[tuple, tuple] = {}
        # wishlist answers whose save failed: saved again next pass (#2601)
        self._unsaved_wishlist: Dict[Any, tuple] = {}

        # Retry configuration
        self.retry_days = 30  # Retry 'not_found' items after 30 days

        logger.info("MusicBrainz background worker initialized")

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
        logger.info("MusicBrainz background worker started")

    def stop(self):
        """Stop the background worker"""
        if not self.running:
            return

        logger.info("Stopping MusicBrainz worker...")
        self.should_stop = True
        self.running = False
        self._stop_event.set()

        if self.thread:
            self.thread.join(timeout=1)

        logger.info("Music Brainz worker stopped")

    def pause(self):
        """Pause the worker"""
        if not self.running:
            logger.warning("Worker not running, cannot pause")
            return

        self.paused = True
        logger.info("MusicBrainz worker paused")

    def resume(self):
        """Resume the worker"""
        if not self.running:
            logger.warning("Worker not running, start it first")
            return

        self.paused = False
        logger.info("MusicBrainz worker resumed")

    def get_stats(self) -> Dict[str, Any]:
        """Get current statistics"""
        # Update pending count
        self.stats['pending'] = self._count_pending_items()

        # Get progress breakdown by entity type
        progress = self._get_progress_breakdown()

        # Check if thread is actually alive (in case it crashed)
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
        logger.info("MusicBrainz worker thread started")
        try:
            forget_unasked(self.db)
        except Exception as e:  # noqa: BLE001 - tried again at the next start
            logger.warning("Misses from an outage not looked through: %s", e)

        while not self.should_stop:
            try:
                # Check if paused
                if self.paused:
                    interruptible_sleep(self._stop_event, 1)
                    continue

                # musicbrainz is paused for an outage: its calls fail at once and every
                # item would read as not found. wait it out
                if outage.blocked('musicbrainz'):
                    self.current_item = None
                    interruptible_sleep(self._stop_event, 2)
                    continue

                # Clear previous item before getting next
                self.current_item = None

                # Get next item to process
                item = self._get_next_item()

                if not item:
                    # No more items - sleep for a bit
                    logger.debug("No pending items, sleeping...")
                    interruptible_sleep(self._stop_event, 10)
                    continue

                # Set current item for UI tracking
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


                # Process the item
                self._process_item(item)
                self._wait_while_down()

                # MusicBrainzClient paces HTTP requests centrally; no extra
                # per-item delay for mirrors or cache hits is needed.

            except Exception as e:
                logger.error(f"Error in worker loop: {e}")
                interruptible_sleep(self._stop_event, 5)  # Back off on errors

        logger.info("MusicBrainz worker thread finished")

    _unanswered = 0  # items in a row MusicBrainz had no answer for

    def _wait_while_down(self) -> None:
        """a 503 is its "slow down" too, so it never counts for the breaker, and
        an outage that answers with them ran the whole queue dry (#3213). a few
        items in a row without an answer and the rest waits, longer every time"""
        if self._unanswered < 3:
            return
        seconds = min(900, 30 * 2 ** (self._unanswered - 3))
        logger.info("MusicBrainz isn't answering, next try in %d seconds", seconds)
        self.current_item = None
        interruptible_sleep(self._stop_event, seconds)

    def _release_group_item(self, conn, retry_before=None) -> Optional[Dict[str, Any]]:
        """An owned album with a release id but no group, then a wishlist row
        without one (upstream 9c06ffd5b). ``retry_before`` picks the ones that
        found nothing and are due again instead of the never-asked ones."""
        from core.library2.sql_util import ANY_OWNER, owned_sql
        owned = owned_sql('album', 'al', scope=ANY_OWNER)
        if retry_before is None:
            row = conn.execute(
                "SELECT al.id, al.title, al.musicbrainz_id FROM lib2_albums al"
                " WHERE COALESCE(al.musicbrainz_id, '') <> '' AND al.musicbrainz_release_group_id IS NULL"
                f" AND al.musicbrainz_release_group_attempted IS NULL AND {owned}"
                " ORDER BY al.id LIMIT 1").fetchone()
        else:
            row = conn.execute(
                "SELECT al.id, al.title, al.musicbrainz_id FROM lib2_albums al"
                " WHERE COALESCE(al.musicbrainz_id, '') <> '' AND al.musicbrainz_release_group_id IS NULL"
                f" AND al.musicbrainz_release_group_attempted < ? AND {owned}"
                " ORDER BY al.musicbrainz_release_group_attempted LIMIT 1", (retry_before,)).fetchone()
        if row:
            return {'type': 'album_group', 'id': row[0], 'name': row[1], 'release_id': row[2]}
        if retry_before is None:
            row = conn.execute("SELECT id, spotify_data FROM wishlist_tracks"
                               " WHERE musicbrainz_match_status IS NULL ORDER BY id LIMIT 1").fetchone()
        else:
            row = conn.execute("SELECT id, spotify_data FROM wishlist_tracks"
                               " WHERE musicbrainz_last_attempted <"
                               " CASE musicbrainz_match_status WHEN 'not_found' THEN ? WHEN 'error' THEN ? END"
                               " ORDER BY musicbrainz_last_attempted LIMIT 1",
                               (retry_before, datetime.now() - MusicBrainzService.ASK_SOON)).fetchone()
        if row:
            query = wishlist_album_query(row[1])
            return {'type': 'wishlist', 'id': row[0], 'name': query['album'], **query}
        return None

    def _group_types_item(self, conn) -> Optional[Dict[str, Any]]:
        """An album that has its release group but not what kind of release
        that is (#2055). Walked once by id: one MusicBrainz has no answer for
        is passed over until the next start, not asked again every loop."""
        row = conn.execute(
            "SELECT al.id, al.title, al.musicbrainz_release_group_id FROM lib2_albums al"
            " WHERE al.id > ? AND COALESCE(al.musicbrainz_release_group_id, '') <> ''"
            " AND al.release_group_types IS NULL ORDER BY al.id LIMIT 1",
            (getattr(self, '_group_types_after', 0),)).fetchone()
        if not row:
            return None
        self._group_types_after = int(row[0])
        return {'type': 'album_types', 'id': row[0], 'name': row[1], 'group_id': row[2]}

    def _album_track_titles(self, album_id) -> list:
        """The album's own track titles, for checking a same-titled release
        against when none was found under its artist (#2071)."""
        conn = None
        try:
            conn = self.db._get_connection()
            return [row[0] for row in conn.execute(
                "SELECT title FROM lib2_tracks WHERE album_id = ? AND COALESCE(title, '') <> ''",
                (album_id,))]
        except Exception as exc:
            logger.debug("Track titles for album %s unavailable: %s", album_id, exc)
            return []
        finally:
            if conn:
                conn.close()

    def _get_next_item(self) -> Optional[Dict[str, Any]]:
        """Get next item to process from priority queue"""
        conn = None
        try:
            from core.library2.worker_queue import next_pending
            from core.worker_utils import read_enrichment_priority

            conn = self.db._get_connection()
            # upstream 9c06ffd5b: release groups for owned albums that have a
            # release id, and for wishlist rows -- first-time asks ahead of the
            # catalogue queue, retries once it is empty
            item = self._release_group_item(conn)
            if item:
                return item
            item = next_pending(
                conn, 'musicbrainz',
                retry_after_days=self.retry_days,
                pinned=read_enrichment_priority('musicbrainz') or None,
            )
            if item and item.get('type') == 'track':
                item.update(library_song(conn, item['id']))
            return (item
                    or self._release_group_item(
                        conn, retry_before=datetime.now() - timedelta(days=self.retry_days))
                    # last of all: nothing waits on it but how a page is drawn
                    or self._group_types_item(conn))

        except Exception as e:
            logger.error(f"Error getting next item: {e}")
            return None
        finally:
            if conn:
                conn.close()

    def _get_existing_id(self, entity_type: str, entity_id: int) -> Optional[str]:
        """The MBID already stored for this entity, if any.

        Legacy needed a per-entity column map (musicbrainz_id /
        musicbrainz_release_id / musicbrainz_recording_id) and an early bug queried
        all three as `musicbrainz_id`, so the check silently failed for albums and
        tracks. lib2 keeps the mbid under one name on every entity, which removes the
        map and the class of bug with it.
        """
        conn = None
        try:
            from core.library2.worker_support import stored_provider_id

            conn = self.db._get_connection()
            return stored_provider_id(conn, entity_type, entity_id, 'musicbrainz')
        except Exception:
            return None
        finally:
            if conn:
                conn.close()

    def _mark_status(self, entity_type: str, entity_id: Any, status: str):
        """an artist nobody was found for, or who couldn't be asked for"""
        self.mb_service.update_artist_mbid(entity_id, None, status)

    def _update_artist(self, artist_id: Any, data: Dict[str, Any]):
        """The artist's id, and with it their other spellings (kanji, cyrillic,
        #442) so a download credited in another script is recognised without
        asking each time. Asked once, an answer that fails costs only them."""
        self.mb_service.update_artist_mbid(artist_id, data['id'], 'matched')
        logger.info(f"Matched artist #{artist_id} → MBID: {data['id']}")
        try:
            if self._artist_aliases_empty(artist_id):
                aliases = self.mb_service.fetch_artist_aliases(data['id'])
                if aliases:
                    self.mb_service.update_artist_aliases(artist_id, aliases)
                    logger.debug("Stored %d aliases for artist #%s", len(aliases), artist_id)
        except Exception as e:  # noqa: BLE001
            logger.debug("Aliases of artist #%s not stored: %s", artist_id, e)

    def _artist_aliases_empty(self, artist_id: Any) -> bool:
        """Whether ``lib2_artists.aliases`` for this row is empty.

        Used by the existing-MBID backfill path to skip the MB call when aliases are
        already populated, so re-scan cycles after the backfill are no-ops.
        Defensive: returns True on any error so the backfill still happens — a
        redundant MB call is cheaper than missing the backfill entirely.
        """
        conn = None
        try:
            conn = self.db._get_connection()
            row = conn.execute(
                "SELECT aliases FROM lib2_artists WHERE id = ? LIMIT 1",
                (artist_id,)).fetchone()
            if not row:
                return False  # Row doesn't exist — nothing to backfill
            value = row[0]
            return value is None or value == '' or value == '[]'
        except Exception:
            return True
        finally:
            if conn:
                conn.close()

    def _match_wishlist_album(self, item: Dict[str, Any]):
        """(release group, unread) for a wishlist row's album.

        The album is matched by title and artist, then checked against the
        wishlist's own track titles: a band's self-titled records share title
        and artist, and a record too new for MusicBrainz would otherwise get an
        older namesake's group, and with it the wrong download. ``unread``:
        the track list could not be fetched, so nothing was decided. Sibling
        rows of one album share the answer for an hour.
        """
        album, artist = item['album'], item.get('artist') or ''
        key = (album.casefold(), artist.casefold())
        verdicts = self._wishlist_verdicts
        cached = verdicts.get(key)
        if cached and time.time() - cached[0] < 3600:
            return cached[1]
        try:
            conn = self.db._get_connection()
            try:
                titles = _album_titles_of_wishlist(conn, album, artist)
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001 - the check is a guard, not the match
            logger.debug(f"Wishlist titles for '{album}' not read: {e}")
            titles = []
        checkable = len({t.strip().casefold() for t in titles} - {''}) >= 2
        result = self.mb_service.match_release(album, artist or None,
                                               track_titles=titles if checkable else None)
        group, unread = None, False
        if result and result.get('mbid'):
            carries = (self.mb_service.release_carries_tracks(result['mbid'], titles)
                       if checkable else True)
            if carries is False:
                # the best-scored namesake is not it: one of the others may be
                try:
                    other = self.mb_service.release_carrying_wishlist_tracks(
                        album, artist or None, titles, skip=(result['mbid'],))
                except Exception as exc:  # noqa: BLE001 - a lookup failure is "ask later"
                    logger.debug(f"Wishlist album '{album}': other releases not read: {exc}")
                    carries = None
                else:
                    if other and other.get('id'):
                        result = {'mbid': other['id'],
                                  'release_group_mbid': self.mb_service.release_group_of(other)}
                        carries = True
            if carries is None:
                unread = True
            elif carries:
                group = (result.get('release_group_mbid')
                         or self.mb_service.lookup_release_group(result['mbid']))
            else:
                logger.info(f"Wishlist album '{album}' by '{artist}': MusicBrainz release "
                            f"{result['mbid']} has other tracks, not matched")
        if group is None and was_down():
            unread = True
        if not unread:
            if len(verdicts) > 500:
                verdicts.clear()
            verdicts[key] = (time.time(), (group, unread))
        return group, unread

    def _nothing_found(self) -> None:
        """a miss, or nobody there to ask: the ledger keeps the two apart
        (provider_attempts.record_attempt), so does the count"""
        self.stats['errors' if was_down() else 'not_found'] += 1

    @with_job("musicbrainz", item_ident)
    @watched
    def _process_item(self, item: Dict[str, Any]):
        """Process a single item (artist, album, or track)"""
        try:
            item_type = item['type']
            item_id = item['id']
            item_name = item['name']

            logger.debug(f"Processing {item_type} #{item_id}: {item_name}")

            if item_type == 'artist':
                match_artist(self, 'musicbrainz', item_id, item_name, client=self.mb_service,
                             read=lambda mbid: {'id': mbid}, search=self.mb_service.artists_found,
                             answers=self.mb_service.answers_to)
                return

            # Preserve existing manual matches
            existing_id = self._get_existing_id(item_type, item_id)
            if existing_id:
                logger.debug(f"Preserving existing MusicBrainz ID for {item_type} '{item_name}': {existing_id}")
                # Mark as matched so this row is not re-selected forever when
                # match_status is NULL but the MBID is already populated.
                try:
                    if item_type == 'album':
                        self.mb_service.update_album_mbid(item_id, existing_id, 'matched')
                    elif item_type == 'track':
                        self.mb_service.update_track_mbid(item_id, existing_id, 'matched')
                except Exception as mark_err:
                    logger.error(f"Error marking {item_type} #{item_id} matched: {mark_err}")
                return

            if item_type == 'album':
                artist_name = item.get('artist')
                result = self.mb_service.match_release(
                    item_name, artist_name, track_titles=self._album_track_titles(item_id))
                if result and result.get('mbid'):
                    self.mb_service.update_album_mbid(
                        item_id, result['mbid'], 'matched',
                        release_group_mbid=result.get('release_group_mbid'))
                    self.stats['matched'] += 1
                    logger.info(f"Matched album '{item_name}' → MBID: {result['mbid']}")
                else:
                    self.mb_service.update_album_mbid(item_id, None, 'not_found')
                    self._nothing_found()
                    logger.debug(f"No match for album '{item_name}'")

            elif item_type == 'album_types':
                # #2055: what kind of release the group is, for albums whose
                # group was found before that was kept
                types = self.mb_service.lookup_release_group_types(item['group_id'])
                if types is not None:
                    self.mb_service.update_album_release_group_types(item_id, item['group_id'], types)
                    self.stats['matched'] += 1
                else:
                    self.stats['not_found'] += 1

            elif item_type == 'album_group':
                group, types = self.mb_service.lookup_release_group_and_types(item['release_id'])
                self.mb_service.update_album_release_group(item_id, group, unanswered=not group and was_down())
                if group and types is not None:
                    self.mb_service.update_album_release_group_types(item_id, group, types)
                if group:
                    self.stats['matched'] += 1
                    logger.debug(f"Album '{item_name}' → release group {group}")
                else:
                    self.stats['not_found'] += 1

            elif item_type == 'wishlist':
                # a result whose save failed last time is saved again as it
                # is: musicbrainz isn't asked twice for an answer already had
                held = self._unsaved_wishlist.pop(item_id, None) if hasattr(self, '_unsaved_wishlist') else None
                if held is not None:
                    group, status = held
                else:
                    group = item.get('release_group') or None
                    unread = False
                    if not group and item.get('album'):
                        group, unread = self._match_wishlist_album(item)
                    # unread: the track list could not be read, ask again
                    # later rather than calling the album unknown
                    status = 'matched' if group else ('error' if unread else 'not_found')
                self._save_wishlist_result(item_id, item_name, group, status)

            elif item_type == 'track':
                result = match_song(self.mb_service, item)
                if result:
                    self.mb_service.update_track_mbid(
                        item_id, result['mbid'], 'matched',
                        recording_disambiguation=result.get('recording_disambiguation'))
                    # every artist MusicBrainz credits on the recording: the
                    # credit evidence (the search hit carries it; a cached
                    # match is fetched by id)
                    from core.library2.provider_credits import keep_match_credits
                    keep_match_credits(self.db, 'track', item_id, 'musicbrainz', result['mbid'],
                                       artists=result.get('artist_credit'))
                    self.stats['matched'] += 1
                    logger.info(f"Matched track '{item_name}' → MBID: {result['mbid']}")
                else:
                    self.mb_service.update_track_mbid(item_id, None, 'not_found')
                    self._nothing_found()
                    logger.debug(f"No match for track '{item_name}'")

        except Exception as e:
            logger.error(f"Error processing {item['type']} #{item['id']}: {e}")
            self.stats['errors'] += 1

            # Mark as error in database
            try:
                if item['type'] == 'artist':
                    self.mb_service.update_artist_mbid(item['id'], None, 'error')
                elif item['type'] == 'album':
                    self.mb_service.update_album_mbid(item['id'], None, 'error')
                elif item['type'] == 'album_types':
                    pass  # passed over until the next start (_group_types_item)
                elif item['type'] == 'album_group':
                    self.mb_service.update_album_release_group(item['id'], None, unanswered=True)
                elif item['type'] == 'wishlist':
                    self.mb_service.update_wishlist_release_group(item['id'], None, 'error')
                elif item['type'] == 'track':
                    self.mb_service.update_track_mbid(item['id'], None, 'error')
            except Exception as e2:
                logger.error(f"Error updating item status: {e2}")
        finally:
            self._unanswered = self._unanswered + 1 if was_down() else 0

    _UNSAVED_PAUSE_S = 5

    def _save_wishlist_result(self, item_id, item_name, group, status):
        """store a wishlist row's answer, and only call it matched once it is
        saved (#2601: "Matched" was logged right after the write failed with
        database is locked). an answer that couldn't be saved is held and
        saved again on the next pass, after a short pause so a busy database
        isn't asked again at once; the row stays unmarked meanwhile, so
        nothing is lost or called done"""
        if not self.mb_service.update_wishlist_release_group(item_id, group, status):
            if not hasattr(self, '_unsaved_wishlist'):
                self._unsaved_wishlist = {}
            self._unsaved_wishlist[item_id] = (group, status)
            self.stats['errors'] += 1
            logger.warning("Wishlist album '%s': %s, but the database was busy and it wasn't saved. "
                           "Saving it again shortly.",
                           item_name, f"release group {group}" if group else status.replace('_', ' '))
            interruptible_sleep(self._stop_event, self._UNSAVED_PAUSE_S)
            return False
        if status == 'matched':
            self.stats['matched'] += 1
            logger.info(f"Matched wishlist album '{item_name}' → release group {group}")
        elif status == 'error':
            self.stats['errors'] += 1
        else:
            self.stats['not_found'] += 1
            logger.debug(f"No release group for wishlist album '{item_name}'")
        return True

    def _count_pending_items(self) -> int:
        """Count how many items still need processing"""
        conn = None
        try:
            from core.library2.worker_queue import pending_count

            conn = self.db._get_connection()
            from core.library2.sql_util import ANY_OWNER, owned_sql
            # the same two selections _release_group_item asks first
            groups = conn.execute(
                "SELECT (SELECT COUNT(*) FROM lib2_albums al WHERE COALESCE(al.musicbrainz_id, '') <> ''"
                " AND al.musicbrainz_release_group_id IS NULL"
                " AND al.musicbrainz_release_group_attempted IS NULL AND "
                + owned_sql('album', 'al', scope=ANY_OWNER) + ")"
                " + (SELECT COUNT(*) FROM wishlist_tracks WHERE musicbrainz_match_status IS NULL)"
            ).fetchone()[0]
            # and the albums still to be asked what kind of release they are
            kinds = conn.execute(
                "SELECT COUNT(*) FROM lib2_albums al WHERE al.id > ?"
                " AND COALESCE(al.musicbrainz_release_group_id, '') <> ''"
                " AND al.release_group_types IS NULL",
                (getattr(self, '_group_types_after', 0),)).fetchone()[0]
            return pending_count(conn, 'musicbrainz',
                                 retry_after_days=self.retry_days) + int(groups or 0) + int(kinds or 0)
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
            return progress_breakdown(conn, 'musicbrainz')
        except Exception as e:
            logger.error(f"Error getting progress breakdown: {e}")
            return {}
        finally:
            if conn:
                conn.close()
