"""
Universal Metadata Cache — caches all Spotify and iTunes API responses.

Stores full JSON responses alongside structured queryable fields for browsing.
Transparent to callers: check cache before API call, store after success.
"""

import json
import logging
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Optional, Dict, List, Tuple

from core.metadata.release_dates import discogs_release_date

logger = logging.getLogger(__name__)

_refresh_entities = ContextVar('metadata_refresh_entities', default=frozenset())


@contextmanager
def refresh_cached_entity(source, entity_type, entity_id):
    """Bypass one entity's cache for this provider call, retaining offline data.

    The existing client still stores a successful response normally. Failed
    requests never erase the old cache, and concurrent readers keep using it.
    """
    key = (str(source), str(entity_type), str(entity_id))
    token = _refresh_entities.set(_refresh_entities.get() | {key})
    try:
        yield
    finally:
        _refresh_entities.reset(token)


# ─── stale while revalidate ───────────────────────────────────────────
#
# an entity past its ttl used to be deleted on read, so the page that asked
# waited on the provider. for the entities below, an expired row is served at
# once and refreshed in the background instead (one thread, deduplicated,
# politely paced, bypassing the cache so the client stores the fresh answer).
# far past its ttl (STALE_GRACE x ttl) it's a miss as before, and so is any
# source or key with no refresher (spotify stays out: its rate bans make a
# background refresh a risk, not a help).

_REFRESHERS = {
    # (source, entity type): the client method that fetches and stores it
    ('deezer', 'track'): 'get_track_details',
    ('deezer', 'album'): 'get_album_metadata',
    ('deezer', 'artist'): 'get_artist_info',
    ('itunes', 'track'): 'get_track_details',
    ('itunes', 'album'): 'get_album',
    ('itunes', 'artist'): 'get_artist',
}
STALE_GRACE = 4
_REFRESH_PACE_S = 0.5
_REFRESH_QUEUE_MAX = 500

_refresh_lock = threading.Lock()
_refresh_pending: set = set()
_refresh_queue: "list" = []
_refresh_thread: Optional[threading.Thread] = None


def can_refresh(source: str, entity_type: str, entity_id: str) -> bool:
    """an expired row this cache can renew in the background (a plain id;
    composite keys like '<id>_tracks' aren't a client call)"""
    return (source, entity_type) in _REFRESHERS and str(entity_id).isdigit()


def _client(source):
    from core.metadata_service import get_client_for_source
    return get_client_for_source(source)


def _refresh_one(source: str, entity_type: str, entity_id: str) -> None:
    client = _client(source)
    method = getattr(client, _REFRESHERS[(source, entity_type)], None) if client else None
    if method is None:
        return
    with refresh_cached_entity(source, entity_type, entity_id):
        method(entity_id)


def _refresh_loop() -> None:
    global _refresh_thread
    while True:
        with _refresh_lock:
            if not _refresh_queue:
                _refresh_thread = None
                return
            key = _refresh_queue.pop(0)
        try:
            _refresh_one(*key)
        except Exception as exc:  # noqa: BLE001 - the stale row stays and is served
            logger.debug("background refresh of %s failed: %s", key, exc)
        finally:
            with _refresh_lock:
                _refresh_pending.discard(key)
        time.sleep(_REFRESH_PACE_S)


def schedule_refresh(source: str, entity_type: str, entity_id: str) -> bool:
    """queue a background renewal of one entity. False when it's already
    queued, the queue is full, or there's no refresher for it"""
    global _refresh_thread
    if not can_refresh(source, entity_type, entity_id):
        return False
    key = (str(source), str(entity_type), str(entity_id))
    with _refresh_lock:
        if key in _refresh_pending or len(_refresh_queue) >= _REFRESH_QUEUE_MAX:
            return False
        _refresh_pending.add(key)
        _refresh_queue.append(key)
        if _refresh_thread is None:
            _refresh_thread = threading.Thread(target=_refresh_loop, name="metadata-cache-refresh", daemon=True)
            _refresh_thread.start()
    return True


def _name_key(name) -> str:
    """The catalogue's own name fold — indexed on ``lib2_artists.name_key``."""
    from core.library2.importer import normalize_name

    return normalize_name(str(name or ""))


def _presence_key(title, artist) -> str:
    """``title|||artist``, folded the same way the search/library check folds it."""
    from core.wishlist.presence import presence_key

    return presence_key(title, artist)

# Hard ceiling on cached entity rows. TTL-only eviction has no upper bound, so
# heavy discovery/enrichment within the TTL window let this table reach ~1.8M
# rows / 7.6 GB (and helped bloat the main DB toward a corruption incident).
# Beyond this cap we evict least-recently-ACCESSED rows (LRU) — the data to do
# it (last_accessed_at) is already stored. Tunable via config; 0 disables.
_DEFAULT_MAX_CACHE_ENTITIES = 250_000


def entities_to_evict_for_capacity(total_rows: int, max_rows: int) -> int:
    """Pure decision: how many LRU rows to drop to bring the cache to ``max_rows``.

    Separated from SQL so it's unit-testable (mirrors core.db_integrity.
    prune_backups). ``max_rows <= 0`` means "no cap" -> never evict. Never
    returns negative.
    """
    if max_rows <= 0:
        return 0
    return max(0, total_rows - max_rows)


# Singleton
_cache_instance = None
_cache_lock = threading.Lock()


_backfill_done = False
_GENRE_BACKFILL_DELAY_SECONDS = 900.0

def get_metadata_cache():
    """Get or create the singleton MetadataCache instance."""
    global _cache_instance, _backfill_done
    if _cache_instance is None:
        with _cache_lock:
            if _cache_instance is None:
                _cache_instance = MetadataCache()
    # One-time backfill of Deezer album genres from stored raw_json
    if not _backfill_done:
        _backfill_done = True
        try:
            import threading
            # not at once: it reads every cached deezer album, and the first
            # minutes after a start everything else waits for the disk
            later = threading.Timer(_GENRE_BACKFILL_DELAY_SECONDS, _cache_instance.backfill_deezer_album_genres)
            later.daemon = True
            later.start()
        except Exception as e:
            logger.debug("start deezer genres backfill failed: %s", e)
    return _cache_instance


# a cache hit used to write its access stats before returning, so every hit
# waited on the write lock behind whatever else was writing (3.7s seen during a
# sync, Oct 31 2026). hits are counted here and written in one batch shortly
# after, off the read path. the stats only feed LRU eviction and the cache
# browser, both fine a few seconds behind.
_TOUCH_FLUSH_SECONDS = 15.0
# hit counts written per transaction by flush_touches
TOUCH_FLUSH_CHUNK = 200

# maintenance deletes pick their rows with a plain read, then delete them a
# chunk per transaction so other writers get the lock in between. one big
# delete held it for 15s+ while every enrichment worker queued (Nov 1 2026).
_MAINTENANCE_CHUNK = 200

# a commit alone lets nobody in: a writer that waits for the lock sleeps up to
# 100 ms between tries, and the next chunk had it again by then. on a slow disk
# (14 indexes per row) the chunks held it for minutes and other writers ran out
# of their 30 s. so a rest follows each chunk, as long as the chunk took, and a
# slow chunk makes the next ones smaller.
_CHUNK_TARGET_SECONDS = 0.5
# with the disk loaded one chunk of 25 rows (14 indexes, big json rows) held
# the lock 30 s+ and the waiting writers gave up: chunks go down to 5 rows
_CHUNK_MIN_ROWS = 5
_REST_MIN_SECONDS = 0.15
_REST_MAX_SECONDS = 5.0
# the first chunk of every delete is small and grows while chunks stay
# quick: starting at the full 500 held the lock 17 s on a loaded disk
# before the shrinking had a chance (six writers gave up, 26/12)
_CHUNK_START_ROWS = 25


def _delete_ids_in_chunks(conn, table: str, ids, *, clock=time.monotonic, sleep=time.sleep) -> int:
    cursor = conn.cursor()
    removed = start = 0
    size = min(_CHUNK_START_ROWS, _MAINTENANCE_CHUNK)
    while start < len(ids):
        chunk = list(ids[start:start + size])
        began = clock()
        cursor.execute(f"DELETE FROM {table} WHERE id IN ({','.join('?' * len(chunk))})", chunk)
        removed += max(cursor.rowcount, 0)
        conn.commit()
        took = clock() - began
        start += len(chunk)
        if took > _CHUNK_TARGET_SECONDS:
            size = max(_CHUNK_MIN_ROWS, size // 2)
        elif took < _CHUNK_TARGET_SECONDS / 4:
            size = min(_MAINTENANCE_CHUNK, size * 2)
        if start < len(ids):
            sleep(min(_REST_MAX_SECONDS, max(_REST_MIN_SECONDS, took)))
    return removed


# rows written per transaction by store_entities_bulk
BULK_STORE_CHUNK = 25

class MetadataCache:
    """Caches Spotify and iTunes API responses with structured fields + raw JSON."""

    def __init__(self):
        # Tables are created by MusicDatabase migration — we just use get_database()
        self._touch_lock = threading.Lock()
        self._touches: Dict[Tuple[str, int], int] = {}  # (table, row id) -> hits
        self._touch_timer: Optional[threading.Timer] = None

    def _touch(self, table: str, row_ids) -> None:
        """Count hits on these rows; they are written by ``flush_touches``."""
        with self._touch_lock:
            for row_id in row_ids:
                key = (table, int(row_id))
                self._touches[key] = self._touches.get(key, 0) + 1
            if self._touches and self._touch_timer is None:
                if _TOUCH_FLUSH_SECONDS <= 0:
                    flush_now = True
                else:
                    flush_now = False
                    timer = threading.Timer(_TOUCH_FLUSH_SECONDS, self.flush_touches)
                    timer.daemon = True
                    self._touch_timer = timer
                    timer.start()
            else:
                flush_now = False
        if flush_now:
            self.flush_touches()

    def flush_touches(self) -> None:
        """Write the counted hits in one transaction. A failed write keeps
        them for the next flush."""
        with self._touch_lock:
            pending, self._touches = self._touches, {}
            self._touch_timer = None
        if not pending:
            return
        by_table: Dict[str, List[Tuple[int, int]]] = {}
        for (table, row_id), hits in pending.items():
            by_table.setdefault(table, []).append((hits, row_id))
        # in chunks, each its own transaction: hits pile up while the disk is
        # busy, and one transaction over all of them held the write lock 20-30 s
        # (beside a large capacity eviction of the same table)
        written = set()
        try:
            conn = self._get_db()._get_connection()
            try:
                for table, rows in by_table.items():
                    for i in range(0, len(rows), TOUCH_FLUSH_CHUNK):
                        chunk = rows[i:i + TOUCH_FLUSH_CHUNK]
                        if written:
                            time.sleep(_REST_MIN_SECONDS)   # as between deletes: a waiting writer gets in
                        conn.executemany(
                            f"UPDATE {table} SET last_accessed_at = CURRENT_TIMESTAMP, "
                            "access_count = COALESCE(access_count, 0) + ? WHERE id = ?", chunk)
                        conn.commit()
                        written.update((table, row_id) for _hits, row_id in chunk)
            finally:
                conn.close()
        except Exception as e:
            logger.debug("Cache access stats write failed, keeping them: %s", e)
            with self._touch_lock:
                for key, hits in pending.items():
                    if key not in written:
                        self._touches[key] = self._touches.get(key, 0) + hits

    def _get_db(self):
        from database.music_database import get_database
        return get_database()

    @staticmethod
    def _is_transient_sqlite_io_error(exc: Exception) -> bool:
        return 'disk i/o error' in str(exc).lower()

    def _run_maintenance_write(self, label: str, operation, default: int = 0) -> int:
        """Run a maintenance write with one retry for transient SQLite I/O."""
        for attempt in range(2):
            try:
                db = self._get_db()
                conn = db._get_connection()
                try:
                    return operation(conn)
                finally:
                    conn.close()
            except Exception as e:
                if self._is_transient_sqlite_io_error(e) and attempt == 0:
                    logger.warning(
                        "%s hit transient SQLite disk I/O error; retrying once: %s",
                        label,
                        e,
                    )
                    time.sleep(0.25)
                    continue
                logger.error("%s error: %s", label, e)
                return default
        return default

    # ─── Entity Methods ───────────────────────────────────────────────

    def get_entity(self, source: str, entity_type: str, entity_id: str) -> Optional[dict]:
        """Look up a cached entity. Returns parsed raw_json dict on hit, None on miss."""
        if (str(source), str(entity_type), str(entity_id)) in _refresh_entities.get():
            return None
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, raw_json, updated_at, ttl_days FROM metadata_cache_entities
                    WHERE source = ? AND entity_type = ? AND entity_id = ?
                """, (source, entity_type, entity_id))
                row = cursor.fetchone()
                if row:
                    # past its ttl: served while it's renewed in the background
                    # when this cache can renew it, else a miss as before
                    try:
                        updated = datetime.fromisoformat(row['updated_at'])
                        age_days = (datetime.now() - updated).days
                        ttl = row['ttl_days'] or 30
                        if age_days > ttl:
                            if age_days <= ttl * STALE_GRACE and schedule_refresh(source, entity_type, entity_id):
                                self._touch('metadata_cache_entities', (row['id'],))
                                return json.loads(row['raw_json'])
                            if age_days <= ttl * STALE_GRACE and (str(source), str(entity_type), str(entity_id)) \
                                    in _refresh_pending:
                                # already being renewed: the old answer until then
                                return json.loads(row['raw_json'])
                            cursor.execute("DELETE FROM metadata_cache_entities WHERE id = ?", (row['id'],))
                            conn.commit()
                            return None
                    except (ValueError, TypeError):
                        pass

                    self._touch('metadata_cache_entities', (row['id'],))
                    return json.loads(row['raw_json'])
                return None
            finally:
                conn.close()
        except Exception as e:
            logger.debug(f"Cache lookup error ({source}/{entity_type}/{entity_id}): {e}")
            return None

    def get_genre_translation(self, whitelist_hash: str, normalized_source_genre: str) -> Optional[dict]:
        """Return and touch a persisted genre translation outcome."""
        try:
            db = self._get_db(); conn = db._get_connection()
            try:
                cur = conn.cursor()
                cur.execute("SELECT * FROM genre_translation_cache WHERE whitelist_hash=? AND normalized_source_genre=?",
                            (whitelist_hash, normalized_source_genre))
                row = cur.fetchone()
                if not row:
                    return None
                self._touch('genre_translation_cache', (row['id'],))
                return dict(row)
            finally:
                conn.close()
        except Exception as e:
            logger.debug("Genre translation cache lookup failed: %s", e)
            return None

    def store_genre_translation(self, whitelist_hash: str, source_genre: str,
                                normalized_source_genre: str, outcome: dict) -> None:
        try:
            db = self._get_db(); conn = db._get_connection()
            try:
                conn.execute("""INSERT INTO genre_translation_cache
                    (whitelist_hash,source_genre,normalized_source_genre,status,matched_genre,score,margin,candidates_json)
                    VALUES (?,?,?,?,?,?,?,?)
                    ON CONFLICT(whitelist_hash,normalized_source_genre) DO UPDATE SET
                    source_genre=excluded.source_genre,status=excluded.status,matched_genre=excluded.matched_genre,
                    score=excluded.score,margin=excluded.margin,candidates_json=excluded.candidates_json,
                    updated_at=CURRENT_TIMESTAMP,last_accessed_at=CURRENT_TIMESTAMP,access_count=genre_translation_cache.access_count+1""",
                    (whitelist_hash, source_genre, normalized_source_genre, outcome.get('status'),
                     outcome.get('matched_genre'), outcome.get('score'), outcome.get('margin'),
                     json.dumps(outcome.get('candidates', []))))
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.debug("Genre translation cache store failed: %s", e)

    # Names that indicate junk/placeholder data — should not be cached
    _JUNK_NAMES = frozenset({
        '', 'unknown', 'unknown artist', 'unknown album', 'unknown track',
        'untitled', 'none', 'n/a', 'null',
    })

    # Entity TYPES that hold a synthetic payload rather than a named entity:
    # an album's track list, an artist's discography. They have no 'name' of
    # their own, so the junk check below — which rejects a blank name — throws
    # every one of them away.
    #
    # The original guard exempted synthetic entries by entity_ID suffix
    # ('..._features', '..._tracks'), but no caller names them that way: the
    # Deezer resolver passes a bare album id with entity_type='album_tracks',
    # and the other two pass 'album_tracks_<id>' / 'explorer_disco_<name>'.
    # So the exemption matched nothing and these caches never stored a single
    # row — silently, at debug level. On a 1500-track Deezer playlist that is
    # ~1,000 album lookups repeated in full on EVERY load, which is most of
    # the multi-minute wait people report.
    _SYNTHETIC_ENTITY_TYPES = frozenset({'album_tracks', 'artist_discography'})

    def _is_synthetic_entity(self, entity_type: str, entity_id: str) -> bool:
        """True for cache rows that intentionally carry no entity name."""
        if entity_type in self._SYNTHETIC_ENTITY_TYPES:
            return True
        return bool(entity_id) and (
            entity_id.endswith('_features') or entity_id.endswith('_tracks'))

    def _is_junk_entity(self, fields: dict) -> bool:
        """Check if extracted fields represent junk/placeholder data."""
        name = (fields.get('name') or '').strip().lower()
        if name in self._JUNK_NAMES:
            return True
        # For tracks: reject if artist_name is junk (prevents caching "Song by Unknown Artist")
        artist_name = (fields.get('artist_name') or '').strip().lower()
        if artist_name and artist_name in self._JUNK_NAMES:
            return True
        return False

    def store_entity(self, source: str, entity_type: str, entity_id: str, raw_data: dict) -> None:
        """Store an entity in the cache. Extracts structured fields from raw_data."""
        if not entity_id or not raw_data:
            return
        try:
            fields = self._extract_fields(source, entity_type, raw_data)
            # Skip validation for synthetic cache entries — they have no name
            # to validate, so the junk check would reject all of them.
            if not self._is_synthetic_entity(entity_type, entity_id) and self._is_junk_entity(fields):
                logger.debug(f"Rejecting junk entity ({source}/{entity_type}/{entity_id}): name='{fields.get('name')}'")
                return
            raw_json = json.dumps(raw_data, default=str)
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT OR REPLACE INTO metadata_cache_entities
                    (source, entity_type, entity_id, name, image_url, external_urls,
                     genres, popularity, followers,
                     artist_name, artist_id, release_date, total_tracks, album_type, label,
                     album_name, album_id, duration_ms, track_number, disc_number, explicit, isrc, preview_url,
                     raw_json, updated_at, last_accessed_at, access_count)
                    VALUES (?, ?, ?, ?, ?, ?,
                            ?, ?, ?,
                            ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?, ?, ?, ?,
                            ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                            COALESCE((SELECT access_count FROM metadata_cache_entities
                                      WHERE source = ? AND entity_type = ? AND entity_id = ?), 0) + 1)
                """, (
                    source, entity_type, entity_id,
                    fields.get('name', ''),
                    fields.get('image_url'),
                    fields.get('external_urls'),
                    fields.get('genres'),
                    fields.get('popularity'),
                    fields.get('followers'),
                    fields.get('artist_name'),
                    fields.get('artist_id'),
                    fields.get('release_date'),
                    fields.get('total_tracks'),
                    fields.get('album_type'),
                    fields.get('label'),
                    fields.get('album_name'),
                    fields.get('album_id'),
                    fields.get('duration_ms'),
                    fields.get('track_number'),
                    fields.get('disc_number'),
                    fields.get('explicit'),
                    fields.get('isrc'),
                    fields.get('preview_url'),
                    raw_json,
                    source, entity_type, entity_id,
                ))
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.debug(f"Cache store error ({source}/{entity_type}/{entity_id}): {e}")

    def store_entities_bulk(self, source: str, entity_type: str, items: List[Tuple[str, dict]],
                            skip_if_exists: bool = False) -> None:
        """Store multiple entities at once. items = [(entity_id, raw_data), ...]

        Args:
            skip_if_exists: If True, don't overwrite existing entries. Use this for
                opportunistic caching of simplified data (e.g. from list endpoints)
                to avoid replacing richer data from detail endpoints.
        """
        if not items:
            return
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                # the rows are prepared and the skip checks read first, with no
                # write open: one transaction for the whole list (each REPLACE
                # touches 14 indexes on a large cache) held the write lock 7 s
                rows = []
                queued = set()
                for entity_id, raw_data in items:
                    if not entity_id or not raw_data:
                        continue

                    if skip_if_exists:
                        # written in this list already counts as existing
                        if entity_id in queued:
                            continue
                        cursor.execute("""
                            SELECT 1 FROM metadata_cache_entities
                            WHERE source = ? AND entity_type = ? AND entity_id = ?
                        """, (source, entity_type, entity_id))
                        if cursor.fetchone():
                            continue

                    fields = self._extract_fields(source, entity_type, raw_data)
                    if self._is_junk_entity(fields):
                        continue
                    queued.add(entity_id)
                    rows.append((
                        source, entity_type, entity_id,
                        fields.get('name', ''),
                        fields.get('image_url'),
                        fields.get('external_urls'),
                        fields.get('genres'),
                        fields.get('popularity'),
                        fields.get('followers'),
                        fields.get('artist_name'),
                        fields.get('artist_id'),
                        fields.get('release_date'),
                        fields.get('total_tracks'),
                        fields.get('album_type'),
                        fields.get('label'),
                        fields.get('album_name'),
                        fields.get('album_id'),
                        fields.get('duration_ms'),
                        fields.get('track_number'),
                        fields.get('disc_number'),
                        fields.get('explicit'),
                        fields.get('isrc'),
                        fields.get('preview_url'),
                        json.dumps(raw_data, default=str),
                        source, entity_type, entity_id,
                    ))
                # a cache needs no all-or-nothing list: a short transaction per
                # chunk lets the other writers in between
                for start in range(0, len(rows), BULK_STORE_CHUNK):
                    cursor.executemany("""
                        INSERT OR REPLACE INTO metadata_cache_entities
                        (source, entity_type, entity_id, name, image_url, external_urls,
                         genres, popularity, followers,
                         artist_name, artist_id, release_date, total_tracks, album_type, label,
                         album_name, album_id, duration_ms, track_number, disc_number, explicit, isrc, preview_url,
                         raw_json, updated_at, last_accessed_at, access_count)
                        VALUES (?, ?, ?, ?, ?, ?,
                                ?, ?, ?,
                                ?, ?, ?, ?, ?, ?,
                                ?, ?, ?, ?, ?, ?, ?, ?,
                                ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                                COALESCE((SELECT access_count FROM metadata_cache_entities
                                          WHERE source = ? AND entity_type = ? AND entity_id = ?), 0) + 1)
                    """, rows[start:start + BULK_STORE_CHUNK])
                    conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.debug(f"Cache bulk store error ({source}/{entity_type}): {e}")

    def get_entities_batch(self, source: str, entity_type: str,
                           entity_ids: List[str]) -> Tuple[Dict[str, dict], List[str]]:
        """Batch cache lookup. Returns (found_dict, missing_ids)."""
        found = {}
        missing = []
        if not entity_ids:
            return found, missing
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                # Batch query in chunks of 500 to avoid SQLite variable limit
                for i in range(0, len(entity_ids), 500):
                    chunk = entity_ids[i:i + 500]
                    placeholders = ','.join('?' * len(chunk))
                    cursor.execute(f"""
                        SELECT id, entity_id, raw_json FROM metadata_cache_entities
                        WHERE source = ? AND entity_type = ? AND entity_id IN ({placeholders})
                    """, [source, entity_type] + chunk)
                    hit_rows = []
                    for row in cursor.fetchall():
                        if (str(source), str(entity_type), str(row['entity_id'])) not in _refresh_entities.get():
                            found[row['entity_id']] = json.loads(row['raw_json'])
                            hit_rows.append(row['id'])
                    self._touch('metadata_cache_entities', hit_rows)
            finally:
                conn.close()
            missing = [eid for eid in entity_ids if eid not in found]
        except Exception as e:
            logger.debug(f"Cache batch lookup error: {e}")
            missing = entity_ids
        return found, missing

    # ─── Search Cache Methods ─────────────────────────────────────────

    def get_search_results(self, source: str, search_type: str,
                           query: str, limit: int) -> Optional[List[dict]]:
        """Look up cached search results. Returns list of raw_json dicts or None."""
        normalized = query.strip().lower()
        if not normalized:
            return None
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, result_ids, created_at FROM metadata_cache_searches
                    WHERE source = ? AND search_type = ? AND query_normalized = ? AND search_limit = ?
                """, (source, search_type, normalized, limit))
                row = cursor.fetchone()
                if not row:
                    return None

                # Check TTL (7 days for searches)
                try:
                    created = datetime.fromisoformat(row['created_at'])
                    age_days = (datetime.now() - created).days
                    if age_days > 7:
                        # Expired — delete and return miss
                        cursor.execute("DELETE FROM metadata_cache_searches WHERE id = ?", (row['id'],))
                        conn.commit()
                        return None
                except (ValueError, TypeError):
                    pass

                self._touch('metadata_cache_searches', (row['id'],))

                # Resolve entity IDs to full data via a single batched query
                # (chunked to stay below SQLite's default variable limit).
                result_ids = json.loads(row['result_ids'])
                if not result_ids:
                    return []

                raw_by_id: Dict[str, dict] = {}
                for i in range(0, len(result_ids), 500):
                    chunk = result_ids[i:i + 500]
                    placeholders = ','.join('?' * len(chunk))
                    cursor.execute(f"""
                        SELECT entity_id, raw_json FROM metadata_cache_entities
                        WHERE source = ? AND entity_type = ? AND entity_id IN ({placeholders})
                    """, [source, search_type, *chunk])
                    for erow in cursor.fetchall():
                        try:
                            raw_by_id[erow['entity_id']] = json.loads(erow['raw_json'])
                        except (ValueError, TypeError):
                            continue

                # Preserve the original result_ids ordering.
                results = [raw_by_id[eid] for eid in result_ids if eid in raw_by_id]

                # Only return if we found all (or most) entries — partial results are unreliable
                if len(results) >= len(result_ids) * 0.8:
                    return results
                return None
            finally:
                conn.close()
        except Exception as e:
            logger.debug(f"Search cache lookup error ({source}/{search_type}/{query}): {e}")
            return None

    def store_search_results(self, source: str, search_type: str, query: str,
                             limit: int, entity_ids: List[str]) -> None:
        """Store search result mapping. Individual entities should already be stored."""
        normalized = query.strip().lower()
        if not normalized or not entity_ids:
            return
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT OR REPLACE INTO metadata_cache_searches
                    (source, search_type, query_normalized, query_original, result_ids,
                     result_count, search_limit, last_accessed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """, (
                    source, search_type, normalized, query.strip(),
                    json.dumps(entity_ids), len(entity_ids), limit,
                ))
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.debug(f"Search cache store error ({source}/{search_type}/{query}): {e}")

    # ─── Browsing (for UI) ────────────────────────────────────────────

    def browse(self, entity_type: str, source: str = None, search: str = None,
               sort: str = 'last_accessed_at', sort_dir: str = 'desc',
               offset: int = 0, limit: int = 48) -> dict:
        """Paginated browse of cached entities for the UI."""
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()

                where_clauses = ['entity_type = ?']
                params = [entity_type]

                if source:
                    where_clauses.append('source = ?')
                    params.append(source)

                if search:
                    search_term = f'%{search}%'
                    where_clauses.append('(name LIKE ? OR artist_name LIKE ? OR album_name LIKE ?)')
                    params.extend([search_term, search_term, search_term])

                where_sql = ' AND '.join(where_clauses)

                # Count total
                cursor.execute(f"SELECT COUNT(*) as cnt FROM metadata_cache_entities WHERE {where_sql}", params)
                total = cursor.fetchone()['cnt']

                # Validate sort column
                valid_sorts = {'last_accessed_at', 'created_at', 'access_count', 'name', 'popularity', 'updated_at'}
                if sort not in valid_sorts:
                    sort = 'last_accessed_at'
                direction = 'ASC' if sort_dir == 'asc' else 'DESC'

                # Don't select raw_json — it's huge and only needed for detail view
                cursor.execute(f"""
                    SELECT id, source, entity_type, entity_id, name, image_url,
                           genres, popularity, followers,
                           artist_name, artist_id, release_date, total_tracks, album_type, label,
                           album_name, album_id, duration_ms, track_number, disc_number, explicit,
                           isrc, preview_url, external_urls,
                           created_at, updated_at, last_accessed_at, access_count
                    FROM metadata_cache_entities
                    WHERE {where_sql}
                    ORDER BY {sort} {direction}
                    LIMIT ? OFFSET ?
                """, params + [limit, offset])

                items = []
                for row in cursor.fetchall():
                    item = dict(row)
                    # Parse JSON fields for the UI
                    for json_field in ('genres', 'external_urls'):
                        if item.get(json_field):
                            try:
                                item[json_field] = json.loads(item[json_field])
                            except (json.JSONDecodeError, TypeError):
                                pass
                    items.append(item)

                return {'items': items, 'total': total, 'offset': offset, 'limit': limit}
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Cache browse error: {e}")
            return {'items': [], 'total': 0, 'offset': offset, 'limit': limit}

    def get_entity_detail(self, source: str, entity_type: str, entity_id: str) -> Optional[dict]:
        """Get full entity detail including parsed raw_json for the detail modal."""
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT * FROM metadata_cache_entities
                    WHERE source = ? AND entity_type = ? AND entity_id = ?
                """, (source, entity_type, entity_id))
                row = cursor.fetchone()
                if not row:
                    return None

                self._touch('metadata_cache_entities', (row['id'],))

                item = dict(row)
                # Parse JSON fields
                for json_field in ('genres', 'external_urls', 'raw_json'):
                    if item.get(json_field):
                        try:
                            item[json_field] = json.loads(item[json_field])
                        except (json.JSONDecodeError, TypeError):
                            pass
                return item
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Cache detail error: {e}")
            return None

    # ─── Stats ────────────────────────────────────────────────────────

    def get_stats(self) -> dict:
        """Get cache statistics for the dashboard tool card and modal stats bar."""
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()

                stats = {
                    'artists': {'spotify': 0, 'itunes': 0, 'deezer': 0, 'discogs': 0},
                    'albums': {'spotify': 0, 'itunes': 0, 'deezer': 0, 'discogs': 0},
                    'tracks': {'spotify': 0, 'itunes': 0, 'deezer': 0, 'discogs': 0},
                    'searches': 0,
                    'total_entries': 0,
                    'total_hits': 0,
                    'oldest': None,
                    'newest': None,
                }

                # Count by type and source — fast via idx_mce_stats covering index
                cursor.execute("""
                    SELECT entity_type, source, COUNT(*) as cnt, SUM(access_count) as hits
                    FROM metadata_cache_entities
                    GROUP BY entity_type, source
                """)
                type_key_map = {'artist': 'artists', 'album': 'albums', 'track': 'tracks'}
                for row in cursor.fetchall():
                    et = type_key_map.get(row['entity_type'])
                    src = row['source']
                    if et and et in stats and src in stats[et]:
                        stats[et][src] = row['cnt']
                    stats['total_entries'] += row['cnt']
                    stats['total_hits'] += (row['hits'] or 0)

                # Search count
                cursor.execute("SELECT COUNT(*) as cnt FROM metadata_cache_searches")
                stats['searches'] = cursor.fetchone()['cnt']

                # Oldest and newest: the first and the last row. an entry gets its id
                # and its created_at together and storing it again makes a new row, so
                # both run the same way. MIN and MAX read the whole table, raw_json
                # and all: 23 s on 250k entries
                cursor.execute("""
                    SELECT (SELECT created_at FROM metadata_cache_entities ORDER BY id LIMIT 1) AS oldest,
                           (SELECT created_at FROM metadata_cache_entities ORDER BY id DESC LIMIT 1) AS newest
                """)
                row = cursor.fetchone()
                if row:
                    stats['oldest'] = row['oldest']
                    stats['newest'] = row['newest']

                # MusicBrainz cache stats
                try:
                    cursor.execute("SELECT COUNT(*) as cnt FROM musicbrainz_cache")
                    stats['musicbrainz_total'] = cursor.fetchone()['cnt']
                    cursor.execute("SELECT COUNT(*) as cnt FROM musicbrainz_cache WHERE musicbrainz_id IS NULL")
                    stats['musicbrainz_failed'] = cursor.fetchone()['cnt']
                except Exception:
                    stats['musicbrainz_total'] = 0
                    stats['musicbrainz_failed'] = 0

                return stats
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Cache stats error: {e}")
            return {
                'artists': {'spotify': 0, 'itunes': 0, 'deezer': 0, 'discogs': 0},
                'albums': {'spotify': 0, 'itunes': 0, 'deezer': 0, 'discogs': 0},
                'tracks': {'spotify': 0, 'itunes': 0, 'deezer': 0, 'discogs': 0},
                'searches': 0, 'total_entries': 0, 'total_hits': 0,
                'oldest': None, 'newest': None,
            }

    # ─── Maintenance ──────────────────────────────────────────────────

    def evict_expired(self) -> int:
        """Delete entries that have exceeded their TTL. Returns count of evicted entries."""
        self.flush_touches()
        def _operation(conn):
            cursor = conn.cursor()

            # Entities
            # a row the cache renews in the background is kept through its
            # grace (STALE_GRACE x ttl), so a read can still serve it
            renewable = " OR ".join(f"(source = '{src}' AND entity_type = '{kind}')"
                                    for src, kind in _REFRESHERS)
            ids = [r[0] for r in cursor.execute(f"""
                SELECT id FROM metadata_cache_entities
                WHERE julianday('now') - julianday(updated_at) >
                      ttl_days * (CASE WHEN {renewable} THEN {STALE_GRACE} ELSE 1 END)
            """).fetchall()]  # noqa: S608 - fixed names
            entity_count = _delete_ids_in_chunks(conn, 'metadata_cache_entities', ids)

            # Searches
            ids = [r[0] for r in cursor.execute("""
                SELECT id FROM metadata_cache_searches
                WHERE julianday('now') - julianday(created_at) > ttl_days
            """).fetchall()]
            search_count = _delete_ids_in_chunks(conn, 'metadata_cache_searches', ids)
            total = entity_count + search_count
            if total > 0:
                logger.info(f"Evicted {total} expired cache entries ({entity_count} entities, {search_count} searches)")
            return total

        return self._run_maintenance_write("Cache eviction", _operation)

    def evict_over_capacity(self, max_rows: int = _DEFAULT_MAX_CACHE_ENTITIES) -> int:
        """Enforce a hard row ceiling: if the entity cache exceeds ``max_rows``,
        delete the least-recently-ACCESSED rows down to the cap (LRU). This is
        the bound TTL-only eviction lacked. Returns the count evicted.

        Runs AFTER evict_expired in the maintenance job, so TTL-expired and junk
        rows are already gone — this only trims a still-oversized healthy cache.
        """
        self.flush_touches()  # LRU order includes the hits not yet written
        def _operation(conn):
            cursor = conn.cursor()
            total = cursor.execute(
                "SELECT COUNT(*) FROM metadata_cache_entities"
            ).fetchone()[0]
            to_evict = entities_to_evict_for_capacity(total, max_rows)
            if to_evict <= 0:
                return 0
            # Delete the oldest-accessed rows. NULL last_accessed_at sorts first
            # (evicted earliest) — those were never touched since insert.
            ids = [r[0] for r in cursor.execute("""
                SELECT id FROM metadata_cache_entities
                ORDER BY last_accessed_at ASC
                LIMIT ?
            """, (to_evict,)).fetchall()]
            evicted = _delete_ids_in_chunks(conn, 'metadata_cache_entities', ids)
            if evicted > 0:
                logger.info(
                    "Cache over capacity (%d > %d) — evicted %d least-recently-used entities",
                    total, max_rows, evicted,
                )
            return evicted

        return self._run_maintenance_write("Cache capacity eviction", _operation)

    def clean_junk_entities(self) -> int:
        """Delete cached entities with empty/placeholder names."""
        def _operation(conn):
            cursor = conn.cursor()
            junk_names = "', '".join(self._JUNK_NAMES - {''})  # exclude empty, handled separately
            ids = [r[0] for r in cursor.execute(f"""
                SELECT id FROM metadata_cache_entities
                WHERE (name IS NULL
                   OR TRIM(name) = ''
                   OR LOWER(TRIM(name)) IN ('{junk_names}'))
                  AND entity_id NOT LIKE '%\\_features' ESCAPE '\\'
                  AND entity_id NOT LIKE '%\\_tracks' ESCAPE '\\'
            """).fetchall()]
            count = _delete_ids_in_chunks(conn, 'metadata_cache_entities', ids)
            if count > 0:
                logger.info(f"Cleaned {count} junk entities from cache")
            return count

        return self._run_maintenance_write("Junk cleanup", _operation)

    def clean_orphaned_searches(self) -> int:
        """Delete search results where <50% of referenced entities still exist."""
        def _operation(conn):
            cursor = conn.cursor()
            cursor.execute("SELECT id, source, search_type, result_ids FROM metadata_cache_searches")
            rows = cursor.fetchall()

            dead_ids = []
            for row in rows:
                try:
                    result_ids = json.loads(row['result_ids'] or '[]')
                except (json.JSONDecodeError, TypeError):
                    dead_ids.append(row['id'])
                    continue

                if not result_ids:
                    dead_ids.append(row['id'])
                    continue

                # Check how many referenced entities still exist
                placeholders = ','.join('?' * len(result_ids))
                cursor.execute(f"""
                    SELECT COUNT(*) FROM metadata_cache_entities
                    WHERE source = ? AND entity_type = ? AND entity_id IN ({placeholders})
                """, [row['source'], row['search_type']] + list(result_ids))
                found = cursor.fetchone()[0]

                if found < len(result_ids) * 0.5:
                    dead_ids.append(row['id'])

            if dead_ids:
                # Delete in chunks to stay under SQLite variable limit
                for i in range(0, len(dead_ids), 400):
                    chunk = dead_ids[i:i + 400]
                    placeholders = ','.join('?' * len(chunk))
                    cursor.execute(f"DELETE FROM metadata_cache_searches WHERE id IN ({placeholders})", chunk)
                conn.commit()

            count = len(dead_ids)
            if count > 0:
                logger.info(f"Cleaned {count} orphaned search results from cache")
            return count

        return self._run_maintenance_write("Orphan search cleanup", _operation)

    def clean_stale_musicbrainz_nulls(self, max_age_days: int = 30) -> int:
        """Delete MusicBrainz cache entries where lookup found nothing (null MBID) and age > max_age_days."""
        def _operation(conn):
            cursor = conn.cursor()
            cursor.execute("""
                DELETE FROM musicbrainz_cache
                WHERE musicbrainz_id IS NULL
                  AND julianday('now') - julianday(last_updated) > ?
            """, (max_age_days,))
            count = cursor.rowcount
            conn.commit()
            if count > 0:
                logger.info(f"Cleaned {count} stale MusicBrainz null entries (>{max_age_days} days)")
            return count

        return self._run_maintenance_write("MusicBrainz null cleanup", _operation)

    def get_health_stats(self) -> dict:
        """Return cache health statistics for the repair dashboard.
        Consolidated into fewer queries for faster modal open."""
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                stats = {}

                # every query here reads an index, never the table: a single
                # pass over the rows dragged each raw_json blob off disk and
                # took 33s on 340k cached entities. review 5 perf
                # Query 1: counts and hits per group, off idx_mce_stats
                cursor.execute("""
                    SELECT source, entity_type, COUNT(*) as cnt,
                           COALESCE(SUM(access_count), 0) as hits
                    FROM metadata_cache_entities GROUP BY source, entity_type
                """)
                by_source = {}
                by_type = {}
                total = 0
                total_hits = 0
                for r in cursor.fetchall():
                    by_source[r[0]] = by_source.get(r[0], 0) + r[2]
                    by_type[r[1]] = by_type.get(r[1], 0) + r[2]
                    total += r[2]
                    total_hits += r[3]

                # Query 2: junk names. the inner scan reads only idx_mce_name;
                # the few matches are then looked up by rowid for entity_id
                junk_names = "', '".join(self._JUNK_NAMES - {''})
                cursor.execute(f"""
                    SELECT COUNT(*) FROM metadata_cache_entities
                    WHERE id IN (
                        SELECT id FROM metadata_cache_entities
                        WHERE name IS NULL OR TRIM(name) = ''
                           OR LOWER(TRIM(name)) IN ('{junk_names}'))
                      AND entity_id NOT LIKE '%\\_features' ESCAPE '\\'
                      AND entity_id NOT LIKE '%\\_tracks' ESCAPE '\\'
                """)
                junk = cursor.fetchone()[0]

                # Query 3: ages, off idx_mce_age (updated_at, ttl_days)
                cursor.execute("""
                    SELECT
                        SUM(CASE WHEN julianday('now') - julianday(updated_at) > ttl_days - 1 THEN 1 ELSE 0 END) as exp_24h,
                        SUM(CASE WHEN julianday('now') - julianday(updated_at) > ttl_days - 7 THEN 1 ELSE 0 END) as exp_7d,
                        ROUND(AVG(julianday('now') - julianday(updated_at)), 1) as avg_age
                    FROM metadata_cache_entities
                """)
                row = cursor.fetchone()
                stats['total_entities'] = total
                stats['junk_entities'] = junk or 0
                stats['expiring_24h'] = row[0] or 0
                stats['expiring_7d'] = row[1] or 0
                stats['avg_age_days'] = row[2] or 0
                stats['total_access_hits'] = total_hits
                stats['by_source'] = by_source
                stats['by_type'] = by_type

                # Query 3: Search count
                cursor.execute("SELECT COUNT(*) FROM metadata_cache_searches")
                stats['total_searches'] = cursor.fetchone()[0]

                # Query 4: MusicBrainz stats (separate table)
                try:
                    cursor.execute("""
                        SELECT COUNT(*) as total,
                               SUM(CASE WHEN musicbrainz_id IS NULL THEN 1 ELSE 0 END) as failed
                        FROM musicbrainz_cache
                    """)
                    mb = cursor.fetchone()
                    stats['total_musicbrainz'] = mb[0] or 0
                    stats['stale_mb_nulls'] = mb[1] or 0
                except Exception:
                    stats['total_musicbrainz'] = 0
                    stats['stale_mb_nulls'] = 0

                return stats
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Cache health stats error: {e}")
            return {}

    def purge_artist_album_lists(self, source: str = 'spotify') -> int:
        """One-time repair: delete cached artist-ALBUM-LIST entries.

        Partial watchlist probes (limit=5, max_pages=1) used to be stored in
        the same unqualified ``<artist>_albums_<types>`` slot the artist
        detail page reads, so every watchlist artist's page showed only the
        newest handful of releases. The writer is fixed to skip truncated
        fetches; this clears the already-poisoned entries (30-day TTL would
        otherwise keep them for weeks). Lists rebuild lazily on the next
        artist-page visit. Returns the number of entries removed."""
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM metadata_cache_entities "
                    "WHERE source = ? AND entity_type = 'artist' "
                    "AND entity_id LIKE '%\\_albums\\_%' ESCAPE '\\'",
                    (source,),
                )
                count = cursor.rowcount
                conn.commit()
                return count
            finally:
                conn.close()
        except Exception as e:
            logger.debug("artist album-list purge failed: %s", e)
            return 0

    def clear(self, source: str = None, entity_type: str = None) -> int:
        """Clear cache entries. Optional filters by source and/or entity_type."""
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()

                # Clear entities
                where_parts = []
                params = []
                if source:
                    where_parts.append('source = ?')
                    params.append(source)
                if entity_type:
                    where_parts.append('entity_type = ?')
                    params.append(entity_type)

                if where_parts:
                    where_sql = ' AND '.join(where_parts)
                    cursor.execute(f"DELETE FROM metadata_cache_entities WHERE {where_sql}", params)
                else:
                    cursor.execute("DELETE FROM metadata_cache_entities")
                entity_count = cursor.rowcount

                # Clear searches (match source and entity_type → search_type)
                search_where = []
                search_params = []
                if source:
                    search_where.append('source = ?')
                    search_params.append(source)
                if entity_type:
                    search_where.append('search_type = ?')
                    search_params.append(entity_type)

                if search_where:
                    cursor.execute(f"DELETE FROM metadata_cache_searches WHERE {' AND '.join(search_where)}", search_params)
                else:
                    cursor.execute("DELETE FROM metadata_cache_searches")
                search_count = cursor.rowcount

                conn.commit()
                total = entity_count + search_count
                logger.info(f"Cleared {total} cache entries (source={source}, type={entity_type})")
                return total
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Cache clear error: {e}")
            return 0

    def clear_musicbrainz(self, failed_only: bool = False) -> int:
        """Clear MusicBrainz cache entries. If failed_only=True, only clears entries with NULL musicbrainz_id."""
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                if failed_only:
                    cursor.execute("DELETE FROM musicbrainz_cache WHERE musicbrainz_id IS NULL")
                else:
                    cursor.execute("DELETE FROM musicbrainz_cache")
                count = cursor.rowcount
                conn.commit()
                logger.info(f"Cleared {count} MusicBrainz cache entries (failed_only={failed_only})")
                return count
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"MusicBrainz cache clear error: {e}")
            return 0

    # ─── Field Extraction ─────────────────────────────────────────────

    def _extract_fields(self, source: str, entity_type: str, raw_data: dict) -> dict:
        """Extract structured queryable fields from a raw API response."""
        if source == 'spotify':
            return self._extract_spotify_fields(entity_type, raw_data)
        elif source == 'itunes':
            return self._extract_itunes_fields(entity_type, raw_data)
        elif source == 'deezer':
            return self._extract_deezer_fields(entity_type, raw_data)
        elif source == 'beatport':
            return self._extract_beatport_fields(entity_type, raw_data)
        elif source == 'discogs':
            return self._extract_discogs_fields(entity_type, raw_data)
        elif source == 'jiosaavn':
            return self._extract_jiosaavn_fields(entity_type, raw_data)
        return {'name': str(raw_data.get('name', raw_data.get('trackName', '')))}

    def _extract_spotify_fields(self, entity_type: str, data: dict) -> dict:
        """Extract fields from Spotify API response."""
        fields = {}

        if entity_type == 'artist':
            fields['name'] = data.get('name', '')
            fields['genres'] = json.dumps(data.get('genres', []))
            fields['popularity'] = data.get('popularity', 0)
            followers = data.get('followers')
            fields['followers'] = followers.get('total', 0) if isinstance(followers, dict) else 0
            images = data.get('images', [])
            fields['image_url'] = images[0]['url'] if images else None
            fields['external_urls'] = json.dumps(data.get('external_urls', {}))

        elif entity_type == 'album':
            fields['name'] = data.get('name', '')
            artists = data.get('artists', [])
            if artists:
                fields['artist_name'] = artists[0].get('name', '')
                fields['artist_id'] = artists[0].get('id', '')
            fields['release_date'] = data.get('release_date', '')
            fields['total_tracks'] = data.get('total_tracks', 0)
            fields['album_type'] = data.get('album_type', 'album')
            fields['label'] = data.get('label', '')
            images = data.get('images', [])
            fields['image_url'] = images[0]['url'] if images else None
            fields['genres'] = json.dumps(data.get('genres', []))
            fields['external_urls'] = json.dumps(data.get('external_urls', {}))

        elif entity_type == 'track':
            fields['name'] = data.get('name', '')
            artists = data.get('artists', [])
            if artists:
                fields['artist_name'] = artists[0].get('name', '')
                fields['artist_id'] = artists[0].get('id', '')
            album = data.get('album', {})
            fields['album_name'] = album.get('name', '')
            fields['album_id'] = album.get('id', '')
            album_images = album.get('images', [])
            fields['image_url'] = album_images[0]['url'] if album_images else None
            fields['duration_ms'] = data.get('duration_ms', 0)
            fields['track_number'] = data.get('track_number')
            fields['disc_number'] = data.get('disc_number', 1)
            fields['explicit'] = 1 if data.get('explicit') else 0
            fields['popularity'] = data.get('popularity', 0)
            ext_ids = data.get('external_ids', {})
            fields['isrc'] = ext_ids.get('isrc') if isinstance(ext_ids, dict) else None
            fields['preview_url'] = data.get('preview_url')
            fields['external_urls'] = json.dumps(data.get('external_urls', {}))

        return fields

    # Deezer genre_id → name mapping (from https://api.deezer.com/genre)
    _DEEZER_GENRE_MAP = {
        132: 'Pop', 116: 'Rap/Hip Hop', 122: 'Reggaeton', 152: 'Rock', 113: 'Dance',
        165: 'R&B', 85: 'Alternative', 186: 'Christian', 106: 'Electro', 466: 'Folk',
        144: 'Reggae', 129: 'Jazz', 84: 'Country', 67: 'Salsa', 173: 'Films/Games',
        98: 'Classical', 169: 'Soul & Funk', 2: 'African Music', 16: 'Asian Music',
        153: 'Blues', 75: 'Brazilian Music', 81: 'Indian Music', 95: 'Kids',
        65: 'Traditional Mexicano', 71: 'Cumbia',
        # 464 is METAL. It read 'Rap' here, so every album that fell back to this
        # map with genre 464 was filed as rap — checked against
        # api.deezer.com/genre with Accept-Language: en, which is the same list
        # this map was transcribed from. 73 and 174 are not in that list at all
        # any more; kept because an older album can still carry them.
        197: 'Latin Music', 73: 'Metal', 464: 'Metal', 174: 'Musicals',
    }

    def _extract_deezer_fields(self, entity_type: str, data: dict) -> dict:
        """Extract fields from Deezer API response."""
        fields = {}

        if entity_type == 'artist':
            fields['name'] = data.get('name', '')
            # Deezer artists don't have genres directly, but may have genre_id from search context
            genre_id = data.get('genre_id')
            if genre_id and genre_id in self._DEEZER_GENRE_MAP:
                fields['genres'] = json.dumps([self._DEEZER_GENRE_MAP[genre_id]])
            else:
                fields['genres'] = '[]'
            fields['popularity'] = 0
            fields['followers'] = data.get('nb_fan', 0)
            fields['image_url'] = data.get('picture_xl') or data.get('picture_big') or data.get('picture_medium')
            urls = {}
            if data.get('link'):
                urls['deezer'] = data['link']
            fields['external_urls'] = json.dumps(urls)

        elif entity_type == 'album':
            fields['name'] = data.get('title', '')
            artist = data.get('artist', {})
            fields['artist_name'] = artist.get('name', '') if isinstance(artist, dict) else ''
            fields['artist_id'] = str(artist.get('id', '')) if isinstance(artist, dict) else ''
            fields['release_date'] = data.get('release_date', '')
            fields['total_tracks'] = data.get('nb_tracks', 0)
            record_type = data.get('record_type', 'album')
            if record_type in ('compile', 'compilation'):
                fields['album_type'] = 'compilation'
            elif record_type in ('single', 'ep', 'album'):
                fields['album_type'] = record_type
            else:
                fields['album_type'] = 'album'
            fields['label'] = data.get('label', '')
            fields['image_url'] = data.get('cover_xl') or data.get('cover_big') or data.get('cover_medium')
            # Deezer full album response: genres in data.genres.data[].name
            # Deezer search response: genre_id (numeric) — map to name
            dz_genres = data.get('genres', {})
            if isinstance(dz_genres, dict):
                dz_genres = dz_genres.get('data', [])
            if isinstance(dz_genres, list) and dz_genres:
                fields['genres'] = json.dumps([g.get('name', '') for g in dz_genres if isinstance(g, dict) and g.get('name')])
            else:
                genre_id = data.get('genre_id')
                if genre_id and genre_id in self._DEEZER_GENRE_MAP:
                    fields['genres'] = json.dumps([self._DEEZER_GENRE_MAP[genre_id]])
            urls = {}
            if data.get('link'):
                urls['deezer'] = data['link']
            fields['external_urls'] = json.dumps(urls)

        elif entity_type == 'track':
            fields['name'] = data.get('title', '')
            artist = data.get('artist', {})
            fields['artist_name'] = artist.get('name', '') if isinstance(artist, dict) else ''
            fields['artist_id'] = str(artist.get('id', '')) if isinstance(artist, dict) else ''
            album = data.get('album', {})
            fields['album_name'] = album.get('title', '') if isinstance(album, dict) else ''
            fields['album_id'] = str(album.get('id', '')) if isinstance(album, dict) else ''
            fields['image_url'] = (album.get('cover_xl') or album.get('cover_big') or album.get('cover_medium')) if isinstance(album, dict) else None
            fields['duration_ms'] = data.get('duration', 0) * 1000
            fields['track_number'] = data.get('track_position')
            fields['disc_number'] = data.get('disk_number', 1)
            fields['explicit'] = 1 if data.get('explicit_lyrics') else 0
            fields['popularity'] = data.get('rank', 0)
            fields['isrc'] = data.get('isrc')
            fields['preview_url'] = data.get('preview')
            urls = {}
            if data.get('link'):
                urls['deezer'] = data['link']
            fields['external_urls'] = json.dumps(urls)

        return fields

    def _extract_itunes_fields(self, entity_type: str, data: dict) -> dict:
        """Extract fields from iTunes API response."""
        fields = {}

        def _upscale_artwork(url):
            """Convert iTunes 100x100 artwork to 600x600."""
            if url and '100x100' in url:
                return url.replace('100x100', '600x600')
            return url

        if entity_type == 'artist':
            fields['name'] = data.get('artistName', '')
            genre = data.get('primaryGenreName', '')
            fields['genres'] = json.dumps([genre] if genre else [])
            fields['popularity'] = 0
            fields['followers'] = 0
            fields['image_url'] = _upscale_artwork(data.get('artworkUrl100'))
            urls = {}
            if data.get('artistViewUrl'):
                urls['itunes'] = data['artistViewUrl']
            fields['external_urls'] = json.dumps(urls)

        elif entity_type == 'album':
            fields['name'] = data.get('collectionName', '')
            fields['artist_name'] = data.get('artistName', '')
            fields['artist_id'] = str(data.get('artistId', ''))
            fields['release_date'] = data.get('releaseDate', '')[:10] if data.get('releaseDate') else ''
            fields['total_tracks'] = data.get('trackCount', 0)
            from core.metadata.release_type import itunes_release_type
            fields['album_type'] = itunes_release_type(
                data.get('collectionName'), data.get('collectionType'),
                data.get('trackCount', 0))
            fields['image_url'] = _upscale_artwork(data.get('artworkUrl100'))
            urls = {}
            if data.get('collectionViewUrl'):
                urls['itunes'] = data['collectionViewUrl']
            fields['external_urls'] = json.dumps(urls)

        elif entity_type == 'track':
            fields['name'] = data.get('trackName', '')
            fields['artist_name'] = data.get('artistName', '')
            fields['artist_id'] = str(data.get('artistId', ''))
            fields['album_name'] = data.get('collectionName', '')
            fields['album_id'] = str(data.get('collectionId', ''))
            fields['image_url'] = _upscale_artwork(data.get('artworkUrl100'))
            fields['duration_ms'] = data.get('trackTimeMillis', 0)
            fields['track_number'] = data.get('trackNumber')
            fields['disc_number'] = data.get('discNumber', 1)
            fields['explicit'] = 1 if data.get('trackExplicitness') == 'explicit' else 0
            fields['preview_url'] = data.get('previewUrl')
            urls = {}
            if data.get('trackViewUrl'):
                urls['itunes'] = data['trackViewUrl']
            fields['external_urls'] = json.dumps(urls)

        return fields

    def _extract_discogs_fields(self, entity_type: str, data: dict) -> dict:
        """Extract fields from Discogs API response."""
        fields = {}

        # Discogs uses 'name' for artists, 'title' for releases/masters
        if entity_type == 'artist':
            fields['name'] = data.get('name', data.get('title', ''))
            fields['genres'] = json.dumps([])
            fields['popularity'] = 0
            fields['followers'] = 0
            # Images array — prefer primary type
            images = data.get('images', [])
            if images:
                primary = next((img for img in images if img.get('type') == 'primary'), None)
                fields['image_url'] = (primary or images[0]).get('uri')
            # Search results use cover_image/thumb — upscale from 150px to 600px
            if not fields.get('image_url'):
                img = data.get('cover_image') or data.get('thumb')
                if img and 'spacer.gif' not in img:
                    fields['image_url'] = img

        elif entity_type == 'album':
            # Handle "Artist - Title" format from search results
            raw_title = data.get('title', '')
            if data.get('artists'):
                fields['name'] = raw_title
                fields['artist_name'] = data['artists'][0].get('name', '')
            elif ' - ' in raw_title:
                parts = raw_title.split(' - ', 1)
                fields['artist_name'] = parts[0].strip()
                fields['name'] = parts[1].strip()
            else:
                fields['name'] = raw_title

            fields['release_date'] = discogs_release_date(data)
            tracklist = data.get('tracklist', [])
            fields['total_tracks'] = len(tracklist) if tracklist else 0
            fields['genres'] = json.dumps(data.get('genres', []))

            images = data.get('images', [])
            if images:
                primary = next((img for img in images if img.get('type') == 'primary'), None)
                fields['image_url'] = (primary or images[0]).get('uri')
            if not fields.get('image_url'):
                img = data.get('cover_image') or data.get('thumb')
                if img and 'spacer.gif' not in img:
                    fields['image_url'] = img

        return fields

    def _extract_jiosaavn_fields(self, entity_type: str, data: dict) -> dict:
        """Extract fields from JioSaavn API responses."""
        from core.jiosaavn_client import _artist_names, _best_image, _duration_ms, _popularity, _release_date

        fields: dict = {}
        urls = {}
        if data.get("url"):
            urls["jiosaavn"] = data["url"]
        fields["external_urls"] = json.dumps(urls)

        if entity_type == "artist":
            fields["name"] = data.get("name") or data.get("title") or ""
            fields["image_url"] = _best_image(data.get("image"))
            fields["genres"] = "[]"
            fields["popularity"] = 0
            fields["followers"] = 0
            return fields

        if entity_type == "album":
            artists = _artist_names(data.get("artists"))
            fields["name"] = data.get("name") or data.get("title") or ""
            fields["artist_name"] = artists[0] if artists else ""
            fields["release_date"] = _release_date(data.get("year"))
            fields["total_tracks"] = int(data.get("songCount") or 0)
            fields["album_type"] = data.get("type") or "album"
            fields["label"] = data.get("label") or ""
            fields["image_url"] = _best_image(data.get("image"))
            return fields

        if entity_type == "track":
            album = data.get("album") if isinstance(data.get("album"), dict) else {}
            artists = _artist_names(data.get("artists"))
            fields["name"] = data.get("name") or data.get("title") or ""
            fields["artist_name"] = artists[0] if artists else ""
            fields["album_name"] = album.get("name") or ""
            fields["album_id"] = str(album.get("id") or "")
            fields["image_url"] = _best_image(data.get("image"))
            fields["duration_ms"] = _duration_ms(data.get("duration"))
            fields["popularity"] = _popularity(data.get("playCount"))
            return fields

        return fields

    def _extract_beatport_fields(self, entity_type: str, data: dict) -> dict:
        """Extract fields from Beatport enriched track data."""
        fields = {}

        if entity_type == 'track':
            fields['name'] = data.get('title', '')
            fields['artist_name'] = data.get('artist', '')
            fields['album_name'] = data.get('release_name', '')
            fields['album_id'] = data.get('release_id', '')
            fields['image_url'] = data.get('release_image', '')
            fields['label'] = data.get('label', '')
            fields['release_date'] = data.get('release_date', '')
            # Beatport duration is in seconds, convert to ms
            duration = data.get('duration', 0)
            fields['duration_ms'] = int(duration) * 1000 if duration else 0
            fields['track_number'] = data.get('position')
            fields['genres'] = json.dumps([data['genre']]) if data.get('genre') else '[]'
            fields['isrc'] = data.get('isrc') or None
            urls = {}
            if data.get('url'):
                urls['beatport'] = data['url']
            fields['external_urls'] = json.dumps(urls)

        return fields

    # ─── Discovery Methods (mine cache for recommendations) ──────

    def get_undiscovered_albums(self, top_artist_names, library_album_keys, source=None, limit=20):
        """Find popular cached albums by user's top artists that aren't in their library."""
        if not top_artist_names:
            return []
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                placeholders = ','.join(['?'] * len(top_artist_names))
                params = [a.lower() for a in top_artist_names]
                source_filter = "AND source = ?" if source else ""
                if source:
                    params.append(source)
                cursor.execute(f"""
                    SELECT name, artist_name, image_url, popularity, release_date, label,
                           source, entity_id, album_type, total_tracks
                    FROM metadata_cache_entities
                    WHERE entity_type = 'album'
                      AND LOWER(artist_name) IN ({placeholders})
                      {source_filter}
                    ORDER BY COALESCE(popularity, 0) DESC, access_count DESC
                    LIMIT 200
                """, params)
                from core.wishlist.presence import album_presence_key
                results = []
                # the owned keys, then each album already on the shelf: three
                # pressings of one missing record are one suggestion (#2083)
                seen = set(library_album_keys)
                for row in cursor.fetchall():
                    key = album_presence_key(row['name'], row['artist_name'])
                    if key in seen:
                        continue
                    seen.add(key)
                    results.append(dict(row))
                    if len(results) >= limit:
                        break
                return self._with_art(cursor, results, 'album')
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Undiscovered albums error: {e}")
            return []

    def get_genre_new_releases(self, user_genres, source=None, sources=None, limit=20):
        """Find recently released cached albums matching user's genres."""
        if not user_genres:
            return []
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                genre_clauses = ' OR '.join(['genres LIKE ?' for _ in user_genres])
                params = [f'%{g}%' for g in user_genres]
                source_filter = ""
                if sources:
                    placeholders = ','.join(['?'] * len(sources))
                    source_filter = f"AND source IN ({placeholders})"
                    params.extend(sources)
                elif source:
                    source_filter = "AND source = ?"
                    params.append(source)
                cursor.execute(f"""
                    SELECT name, artist_name, image_url, popularity, release_date, genres,
                           source, entity_id, album_type, total_tracks
                    FROM metadata_cache_entities
                    WHERE entity_type = 'album'
                      AND release_date != '' AND release_date IS NOT NULL
                      AND release_date >= date('now', '-180 days')
                      AND ({genre_clauses})
                      {source_filter}
                    ORDER BY release_date DESC, COALESCE(popularity, 0) DESC
                    LIMIT ?
                """, params + [limit])
                return self._with_art(cursor, [dict(r) for r in cursor.fetchall()], 'album')
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Genre new releases error: {e}")
            return []

    def get_label_explorer(self, user_labels, source=None, limit=20):
        """Find popular cached albums from labels the user already has."""
        if not user_labels:
            return []
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                placeholders = ','.join(['?'] * len(user_labels))
                params = list(user_labels)
                source_filter = ""
                if source:
                    source_filter = "AND source = ?"
                    params.append(source)
                cursor.execute(f"""
                    SELECT name, artist_name, image_url, popularity, release_date, label,
                           source, entity_id, album_type, total_tracks
                    FROM metadata_cache_entities
                    WHERE entity_type = 'album'
                      AND label IN ({placeholders})
                      {source_filter}
                    ORDER BY COALESCE(popularity, 0) DESC, access_count DESC
                    LIMIT ?
                """, params + [limit])
                return self._with_art(cursor, [dict(r) for r in cursor.fetchall()], 'album')
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Label explorer error: {e}")
            return []

    @staticmethod
    def _with_art(cursor, rows, entity_type):
        """fill missing image_url from stored payloads (and, for artists, a
        same-named twin or the library thumb). art never fails a shelf."""
        try:
            from core.metadata.entity_art import fill_artist_photos, fill_from_payloads
            if entity_type == 'artist':
                fill_artist_photos(cursor, rows)
            else:
                fill_from_payloads(cursor, rows, entity_type)
        except Exception as e:  # noqa: BLE001
            logger.debug("art fill skipped for %s: %s", entity_type, e)
        return rows

    def get_deep_cuts(self, artist_names, source=None, popularity_cap=30, limit=20):
        """Find low-popularity tracks by the artists the user listens to."""
        if not artist_names:
            return []
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                placeholders = ','.join(['?'] * len(artist_names))
                params = [a.lower() for a in artist_names]
                source_filter = ""
                if source:
                    source_filter = "AND source = ?"
                    params.append(source)
                cursor.execute(f"""
                    SELECT name, artist_name, image_url, popularity, album_name,
                           source, entity_id, duration_ms, album_id
                    FROM metadata_cache_entities
                    WHERE entity_type = 'track'
                      AND LOWER(artist_name) IN ({placeholders})
                      AND (popularity IS NULL OR popularity <= ?)
                      {source_filter}
                    ORDER BY COALESCE(popularity, 50) ASC, access_count DESC
                    LIMIT ?
                """, params + [popularity_cap, limit])
                return self._with_art(cursor, [dict(r) for r in cursor.fetchall()], 'track')
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Deep cuts error: {e}")
            return []

    # A genre dive costs several `genres LIKE '%x%'` passes, and a LEADING
    # wildcard can't use an index — SQLite scans the whole entity cache every
    # time. On a big cache that's tens of seconds PER PILL CLICK, re-paid even
    # when you reopen the same genre. Genre membership barely moves (it only
    # changes as enrichment caches new entities), so the result is cached the
    # same way get_genre_explorer below caches its own scan.
    _genre_dive_cache = {}   # {(genre, sources, limits): (timestamp, payload)}
    _GENRE_DIVE_TTL = 900    # 15 minutes
    _GENRE_DIVE_MAX = 64     # bound the dict — one entry per genre browsed

    def get_genre_deep_dive(self, genre, source=None, sources=None, artist_limit=12, album_limit=20, track_limit=15):
        """Get artists, albums, and tracks for a genre. Albums don't have genres in Spotify,
        so we find artists with matching genres then fetch their cached albums and tracks."""
        if not genre:
            return {'artists': [], 'albums': [], 'tracks': []}
        import time as _time
        _key = (
            str(genre).strip().lower(),
            ','.join(sorted(sources)) if sources else (source or '_all'),
            int(artist_limit), int(album_limit), int(track_limit),
        )
        _hit = self._genre_dive_cache.get(_key)
        if _hit and (_time.time() - _hit[0]) < self._GENRE_DIVE_TTL:
            return _hit[1]
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()

                # Build source filter for allowed sources
                source_filter = ""
                source_params = []
                if sources:
                    placeholders = ','.join(['?'] * len(sources))
                    source_filter = f"AND source IN ({placeholders})"
                    source_params = list(sources)
                elif source:
                    source_filter = "AND source = ?"
                    source_params = [source]
                params = [f'%{genre}%'] + source_params
                # Fetch extra to allow dedup across sources
                cursor.execute(f"""
                    SELECT name, image_url, popularity, followers, entity_id, source, genres
                    FROM metadata_cache_entities
                    WHERE entity_type = 'artist'
                      AND genres LIKE ?
                      {source_filter}
                    ORDER BY COALESCE(followers, 0) DESC, COALESCE(popularity, 0) DESC
                    LIMIT ?
                """, params + [artist_limit * 3])
                # Deduplicate by name — prefer entry with image, then most followers
                seen_artists = {}
                for r in cursor.fetchall():
                    r = dict(r)
                    key = r['name'].lower().strip()
                    existing = seen_artists.get(key)
                    if not existing:
                        seen_artists[key] = r
                    elif not existing.get('image_url') and r.get('image_url'):
                        seen_artists[key] = r
                    elif (existing.get('followers') or 0) < (r.get('followers') or 0):
                        seen_artists[key] = r
                artists = list(seen_artists.values())[:artist_limit]

                # If not enough artists found (e.g. Deezer), find artists via album genres
                # Two-step: read artist names off the album entities, then look them up
                if len(artists) < artist_limit:
                    existing_names = {a['name'].lower() for a in artists}
                    album_params = [f'%{genre}%'] + source_params
                    # Step 1b: Get distinct artist names from genre-matching albums
                    cursor.execute(f"""
                        SELECT DISTINCT artist_name FROM metadata_cache_entities
                        WHERE entity_type = 'album' AND genres LIKE ?
                          {source_filter}
                        LIMIT 50
                    """, album_params)
                    album_artist_names = [r['artist_name'] for r in cursor.fetchall()
                                          if r['artist_name'] and r['artist_name'].lower() not in existing_names]

                    # Step 1c: Look up those artists by name (deduplicate across sources)
                    if album_artist_names:
                        name_ph = ','.join(['?'] * len(album_artist_names))
                        art_params = list(album_artist_names) + source_params
                        cursor.execute(f"""
                            SELECT name, image_url, popularity, followers, entity_id, source, genres
                            FROM metadata_cache_entities
                            WHERE entity_type = 'artist'
                              AND name COLLATE NOCASE IN ({name_ph})
                              {source_filter}
                            ORDER BY COALESCE(followers, 0) DESC
                            LIMIT ?
                        """, art_params + [(artist_limit - len(artists)) * 3])
                        for row in cursor.fetchall():
                            r = dict(row)
                            key = r['name'].lower()
                            if key not in existing_names:
                                existing_names.add(key)
                                artists.append(r)
                                if len(artists) >= artist_limit:
                                    break

                albums = []
                tracks = []
                original_names = [a['name'] for a in artists if a.get('name')]

                if original_names:
                    name_placeholders = ','.join(['?'] * len(original_names))

                    # Step 2: Find albums by those artists (COLLATE NOCASE on column leverages index)
                    album_params = list(original_names) + source_params
                    cursor.execute(f"""
                        SELECT name, artist_name, image_url, popularity, release_date, label,
                               source, entity_id, album_type, total_tracks, genres
                        FROM metadata_cache_entities
                        WHERE entity_type = 'album'
                          AND artist_name COLLATE NOCASE IN ({name_placeholders})
                          {source_filter}
                        ORDER BY COALESCE(popularity, 0) DESC, RANDOM()
                        LIMIT ?
                    """, album_params + [album_limit])
                    albums = [dict(r) for r in cursor.fetchall()]

                    # Step 3: Find tracks by those artists
                    track_params = list(original_names) + source_params
                    cursor.execute(f"""
                        SELECT name, artist_name, image_url, popularity, album_name,
                               source, entity_id, duration_ms, album_id
                        FROM metadata_cache_entities
                        WHERE entity_type = 'track'
                          AND artist_name COLLATE NOCASE IN ({name_placeholders})
                          {source_filter}
                        ORDER BY COALESCE(popularity, 0) DESC, RANDOM()
                        LIMIT ?
                    """, track_params + [track_limit])
                    tracks = [dict(r) for r in cursor.fetchall()]

                # Step 4: Find related genres from artist genres + ALL albums by these artists
                related_genres = {}
                genre_lower = genre.lower()

                # From artist genre data (Spotify/iTunes — multiple genres per artist)
                for artist in artists:
                    try:
                        artist_genres = json.loads(artist.get('genres', '[]'))
                        if isinstance(artist_genres, list):
                            for g in artist_genres:
                                g_lower = g.strip().lower()
                                if g_lower and g_lower != genre_lower:
                                    related_genres[g_lower] = related_genres.get(g_lower, 0) + 1
                    except (json.JSONDecodeError, TypeError):
                        pass

                # From ALL albums by these artists (not just the 20 we fetched)
                # This finds cross-genre artists (e.g., artist has Pop AND R&B albums)
                if original_names:
                    cursor.execute(f"""
                        SELECT DISTINCT genres FROM metadata_cache_entities
                        WHERE entity_type = 'album'
                          AND artist_name COLLATE NOCASE IN ({name_placeholders})
                          AND genres IS NOT NULL AND genres != '[]'
                          {source_filter}
                    """, list(original_names) + source_params)
                    for row in cursor.fetchall():
                        try:
                            parsed = json.loads(row['genres'])
                            if isinstance(parsed, list):
                                for g in parsed:
                                    g_lower = g.strip().lower()
                                    if g_lower and g_lower != genre_lower:
                                        related_genres[g_lower] = related_genres.get(g_lower, 0) + 1
                        except (json.JSONDecodeError, TypeError):
                            pass
                related = sorted(
                    [{'genre': g.title(), 'count': c} for g, c in related_genres.items()],
                    key=lambda x: x['count'], reverse=True
                )[:12]

                # Step 5: Check which albums are in the library (docs §50.4.4.16).
                # Owned means an active physical file; catalogue provenance
                # alone must not suppress a download on the discover page.
                #
                # The artist half is narrowed in SQL through the indexed
                # `name_key`; the title is compared in Python, because lib2 has
                # no folded title key and SQLite's `LOWER()` is ASCII-only — the
                # old `LOWER(al.title) = ?` left every non-Latin title
                # unmatched, so those albums were reported as not owned.
                if albums:
                    artist_keys = sorted({_name_key(a['artist_name']) for a in albums})
                    key_ph = ','.join(['?'] * len(artist_keys))
                    cursor.execute(f"""
                        SELECT al.title, ar.name
                        FROM lib2_albums al
                        JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                        WHERE ar.name_key IN ({key_ph})
                          AND EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f
                                      ON f.track_id=t.id WHERE t.album_id=al.id
                                      AND f.file_state='active' AND TRIM(f.path)<>'')
                    """, artist_keys)
                    lib_set = {_presence_key(r[0], r[1]) for r in cursor.fetchall()}
                    for album in albums:
                        album['in_library'] = _presence_key(
                            album['name'], album['artist_name']) in lib_set

                # Step 6: which artists are in the library, for the "In
                # Library" badge (the card links out by entity_id). An artist
                # with a release of their own on disk counts, the way the
                # media server's artist list did; a legacy id is no test, an
                # artist SoulSync imported itself never had one.
                if artists:
                    # any library: the dive is cached per genre, not per profile,
                    # same as the album check above
                    from core.library2.sql_util import ANY_OWNER, owned_sql
                    keys = [_name_key(a['name']) for a in artists]
                    lib_name_placeholders = ','.join(['?'] * len(keys))
                    try:
                        cursor.execute(f"""
                            SELECT ar.id, ar.name_key FROM lib2_artists ar
                            WHERE ar.name_key IN ({lib_name_placeholders})
                              AND {owned_sql('release_artist', 'ar', scope=ANY_OWNER)}
                        """, keys)
                        lib_id_map = {r['name_key']: r['id']
                                      for r in cursor.fetchall()}
                    except Exception:
                        lib_id_map = {}
                    for artist in artists:
                        artist['library_id'] = lib_id_map.get(_name_key(artist['name']))

                self._with_art(cursor, artists, 'artist')
                self._with_art(cursor, albums, 'album')
                self._with_art(cursor, tracks, 'track')
                _payload = {'artists': artists, 'albums': albums, 'tracks': tracks,
                            'related_genres': related}
                # Only successful dives are cached — a failure must be retried,
                # not remembered. Evict oldest first so the dict stays bounded.
                if len(self._genre_dive_cache) >= self._GENRE_DIVE_MAX:
                    try:
                        _oldest = min(self._genre_dive_cache.items(), key=lambda kv: kv[1][0])[0]
                        self._genre_dive_cache.pop(_oldest, None)
                    except ValueError:
                        self._genre_dive_cache.clear()
                self._genre_dive_cache[_key] = (_time.time(), _payload)
                return _payload
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Genre deep dive error: {e}")
            return {'artists': [], 'albums': [], 'tracks': []}

    _genre_explorer_cache = {}  # {source: (timestamp, results)}
    _GENRE_EXPLORER_TTL = 86400  # 24 hours

    def get_genre_explorer(self, user_genres_set, source=None, sources=None):
        """Aggregate genres from cached artists and albums, highlight unexplored ones."""
        import time
        cache_key = ','.join(sorted(sources)) if sources else (source or '_all')
        cached = self._genre_explorer_cache.get(cache_key)
        if cached:
            ts, raw_results = cached
            if time.time() - ts < self._GENRE_EXPLORER_TTL:
                user_lower = {g.lower() for g in user_genres_set} if user_genres_set else set()
                for r in raw_results:
                    r['explored'] = r['genre'].lower() in user_lower
                return raw_results
        try:
            db = self._get_db()
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                params = []
                source_filter = ""
                if sources:
                    placeholders = ','.join(['?'] * len(sources))
                    source_filter = f"AND source IN ({placeholders})"
                    params.extend(sources)
                elif source:
                    source_filter = "AND source = ?"
                    params.append(source)

                # Count unique artists per genre from both artist and album entities
                # Artists have genres directly; albums have genre_id-mapped genres + artist_name
                genre_artists = {}  # {genre_lower: set(artist_names)}

                # From artist entities
                cursor.execute(f"""
                    SELECT name, genres FROM metadata_cache_entities
                    WHERE entity_type = 'artist'
                      AND genres IS NOT NULL AND genres != '' AND genres != '[]'
                      {source_filter}
                """, params)
                for row in cursor.fetchall():
                    try:
                        parsed = json.loads(row['genres'])
                        if isinstance(parsed, list):
                            artist_key = (row['name'] or '').lower()
                            for g in parsed:
                                g_lower = g.strip().lower()
                                if g_lower:
                                    genre_artists.setdefault(g_lower, set()).add(artist_key)
                    except (json.JSONDecodeError, TypeError):
                        pass

                # From album entities (for Deezer where artists lack genres)
                cursor.execute(f"""
                    SELECT artist_name, genres FROM metadata_cache_entities
                    WHERE entity_type = 'album'
                      AND genres IS NOT NULL AND genres != '' AND genres != '[]'
                      {source_filter}
                """, params)
                for row in cursor.fetchall():
                    try:
                        parsed = json.loads(row['genres'])
                        if isinstance(parsed, list):
                            artist_key = (row['artist_name'] or '').lower()
                            if artist_key:
                                for g in parsed:
                                    g_lower = g.strip().lower()
                                    if g_lower:
                                        genre_artists.setdefault(g_lower, set()).add(artist_key)
                    except (json.JSONDecodeError, TypeError):
                        pass

                user_lower = {g.lower() for g in user_genres_set} if user_genres_set else set()
                results = []
                for genre, artists_set in sorted(genre_artists.items(), key=lambda x: len(x[1]), reverse=True)[:50]:
                    if len(artists_set) < 2:
                        continue  # Skip genres with only 1 artist
                    results.append({
                        'genre': genre.title(),
                        'artist_count': len(artists_set),
                        'explored': genre in user_lower,
                    })
                # Cache for subsequent requests
                self._genre_explorer_cache[cache_key] = (time.time(), results)
                return results
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Genre explorer error: {e}")
            return []

    #: the last metadata_cache_entities id the deezer genre backfill read. a
    #: row it found no genres in has none to find next boot either
    DEEZER_GENRE_BACKFILL_MARK = 'deezer_album_genre_backfill_last_id'

    def backfill_deezer_album_genres(self, wait=None):
        """Backfill: extract genres from raw_json for Deezer albums that have genres: '[]'.
        Deezer album API responses include genres in data.genres.data[].name but this wasn't
        extracted in earlier versions. This parses the stored raw_json and updates the genres field.

        #2613: it ran in full on every boot, during the library upgrade, and
        its two scans took 18s and 67s while every page waited. it now waits
        for the upgrade, reads only the rows added since the last run, and
        skips the artist pass when no album changed."""
        try:
            db = self._get_db()
            (wait or self._wait_for_library_upgrade)(db)
            try:
                since = int(db.get_metadata(self.DEEZER_GENRE_BACKFILL_MARK) or 0)
            except (TypeError, ValueError):
                since = 0
            conn = db._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, raw_json FROM metadata_cache_entities
                    WHERE id > ? AND source = 'deezer' AND entity_type = 'album'
                      AND (genres IS NULL OR genres = '' OR genres = '[]')
                      AND raw_json IS NOT NULL
                    ORDER BY id
                    LIMIT 50000
                """, (since,))
                updated = 0
                last_id = since
                for row in cursor.fetchall():
                    last_id = max(last_id, int(row['id']))
                    try:
                        raw = json.loads(row['raw_json'])
                        genre_names = []

                        # Try full genres object (from get_album responses)
                        dz_genres = raw.get('genres', {})
                        if isinstance(dz_genres, dict):
                            dz_genres = dz_genres.get('data', [])
                        if isinstance(dz_genres, list) and dz_genres:
                            genre_names = [g.get('name', '') for g in dz_genres if isinstance(g, dict) and g.get('name')]

                        # Fallback: genre_id from search responses
                        if not genre_names:
                            genre_id = raw.get('genre_id')
                            if genre_id and genre_id in self._DEEZER_GENRE_MAP:
                                genre_names = [self._DEEZER_GENRE_MAP[genre_id]]

                        if genre_names:
                            cursor.execute(
                                "UPDATE metadata_cache_entities SET genres = ? WHERE id = ?",
                                (json.dumps(genre_names), row['id'])
                            )
                            updated += 1
                    except Exception:
                        continue
                conn.commit()
                logger.info(f"Deezer album genre backfill: updated {updated} albums")
                if last_id > since:
                    db.set_metadata(self.DEEZER_GENRE_BACKFILL_MARK, str(last_id))
                if updated == 0 and since:
                    # no album got genres, so no artist has new ones to take
                    return 0

                # Phase 2: Propagate album genres to Deezer artist entities
                # Match by artist_name or artist_id on album entities that have genres
                artist_updated = 0
                cursor.execute("""
                    SELECT DISTINCT artist_name, artist_id, genres
                    FROM metadata_cache_entities
                    WHERE source = 'deezer' AND entity_type = 'album'
                      AND genres IS NOT NULL AND genres != '' AND genres != '[]'
                      AND (artist_name != '' OR artist_id != '')
                """)
                album_artists = {}  # {artist_identifier: set(genres)}
                for row in cursor.fetchall():
                    try:
                        names = json.loads(row['genres'])
                        if not isinstance(names, list):
                            continue
                        # Key by artist_name or artist_id
                        key_name = row['artist_name'] or ''
                        key_id = row['artist_id'] or ''
                        for key in [k for k in [key_name, key_id] if k]:
                            album_artists.setdefault(key, set()).update(names)
                    except Exception:
                        continue

                # Update artist entities that have empty genres
                cursor.execute("""
                    SELECT id, name, entity_id FROM metadata_cache_entities
                    WHERE source = 'deezer' AND entity_type = 'artist'
                      AND (genres IS NULL OR genres = '' OR genres = '[]')
                """)
                for row in cursor.fetchall():
                    genres = album_artists.get(row['name']) or album_artists.get(row['entity_id']) or set()
                    if genres:
                        cursor.execute(
                            "UPDATE metadata_cache_entities SET genres = ? WHERE id = ?",
                            (json.dumps(list(genres)), row['id'])
                        )
                        artist_updated += 1
                conn.commit()
                logger.info(f"Deezer artist genre backfill: updated {artist_updated} artists from album genres")

                return updated + artist_updated
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Deezer genre backfill error: {e}")
            return 0

    @staticmethod
    def _wait_for_library_upgrade(db, poll_seconds: float = 60.0) -> None:
        """hold a startup backfill while the library upgrade has the database"""
        import time
        try:
            from core.library2.migration_gate import migration_required
            while migration_required(db):
                time.sleep(poll_seconds)
        except Exception as e:  # noqa: BLE001 - an unknown state is not a reason to never run
            logger.debug("library upgrade check failed: %s", e)
