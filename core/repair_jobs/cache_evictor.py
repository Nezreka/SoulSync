"""Metadata Cache Maintenance Job — cleans expired, junk, and orphaned cache entries."""

import time

from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob
from utils.logging_config import get_logger

logger = get_logger("repair_job.cache_evictor")


@register_job
class CacheEvictorJob(RepairJob):
    job_id = 'cache_evictor'
    display_name = 'Cache Maintenance'
    description = 'Removes expired, junk, and orphaned metadata cache entries'
    help_text = (
        'Maintains the metadata cache that stores search results, album metadata, '
        'and cover art URLs from Spotify, iTunes, and Deezer.\n\n'
        'Runs four maintenance phases:\n'
        '1. TTL eviction — removes entries past their expiration date\n'
        '2. Junk cleanup — removes entries with empty or placeholder names (Unknown Artist, etc.)\n'
        '3. Orphan cleanup — removes search results pointing to deleted entities\n'
        '4. MusicBrainz cleanup — removes stale "not found" entries older than 30 days\n'
        '5. Capacity cap — trims a still-oversized cache to its row ceiling\n'
        '6. Database housekeeping — drops old rows from logs and caches that keep their own '
        'retention (never listening history or library rows), merges the search indexes once '
        'a day, and folds the write-ahead log back in\n\n'
        'Fully automatic — runs silently without creating findings. Safe to leave enabled.'
    )
    icon = 'repair-icon-cache'
    default_enabled = True
    default_interval_hours = 6
    default_settings = {}
    auto_fix = True

    def scan(self, context: JobContext) -> JobResult:
        # one cleanup at a time: a Clean up now run outside the worker and the
        # worker's own run never overlap (#2478)
        if not _scan_lock.acquire(blocking=False):
            logger.info("Cache cleanup already running: this run is skipped")
            return JobResult()
        try:
            return self._scan(context)
        finally:
            _scan_lock.release()

    def _scan(self, context: JobContext) -> JobResult:
        result = JobResult()

        cache = context.metadata_cache
        if not cache:
            logger.debug("No metadata cache available — skipping")
            return result

        # Phase 1: Evict expired entries (existing behavior)
        try:
            evicted = cache.evict_expired()
            result.auto_fixed += evicted
            result.scanned += evicted
            if evicted > 0:
                logger.info("Phase 1 — TTL eviction: removed %d expired entries", evicted)
        except Exception as e:
            logger.error("TTL eviction failed: %s", e, exc_info=True)
            result.errors += 1

        if context.check_stop():
            return result

        # Phase 2: Clean junk entities (empty/placeholder names)
        try:
            junk = cache.clean_junk_entities()
            result.auto_fixed += junk
            result.scanned += junk
            if junk > 0:
                logger.info("Phase 2 — junk cleanup: removed %d junk entries", junk)
        except Exception as e:
            logger.error("Junk cleanup failed: %s", e, exc_info=True)
            result.errors += 1

        if context.check_stop():
            return result

        # Phase 3: Clean orphaned search results
        try:
            orphans = cache.clean_orphaned_searches()
            result.auto_fixed += orphans
            result.scanned += orphans
            if orphans > 0:
                logger.info("Phase 3 — orphan cleanup: removed %d orphaned searches", orphans)
        except Exception as e:
            logger.error("Orphan cleanup failed: %s", e, exc_info=True)
            result.errors += 1

        if context.check_stop():
            return result

        # Phase 4: Clean stale MusicBrainz null results (failed lookups > 30 days)
        try:
            mb_nulls = cache.clean_stale_musicbrainz_nulls(max_age_days=30)
            result.auto_fixed += mb_nulls
            result.scanned += mb_nulls
            if mb_nulls > 0:
                logger.info("Phase 4 — MB null cleanup: removed %d stale null entries", mb_nulls)
        except Exception as e:
            logger.error("MB null cleanup failed: %s", e, exc_info=True)
            result.errors += 1

        if context.check_stop():
            return result

        # Phase 5: Hard capacity cap (LRU). Runs LAST so TTL/junk/orphan/null
        # rows are already gone; this only trims a still-oversized HEALTHY cache
        # down to the row ceiling — the bound TTL-only eviction never had (the
        # cache previously reached ~1.8M rows / 7.6 GB).
        try:
            over = cache.evict_over_capacity()
            result.auto_fixed += over
            result.scanned += over
            if over > 0:
                logger.info("Phase 5 — capacity cap: evicted %d LRU entries", over)
        except Exception as e:
            logger.error("Capacity eviction failed: %s", e, exc_info=True)
            result.errors += 1

        if context.check_stop():
            return result

        # Phase 6 (#2205): the database's own logs and caches, the search
        # indexes, and the wal. a big library's db grew to 47 GB with a 2.3 GB
        # wal and nothing here trimmed it
        try:
            self._housekeeping(context, result)
        except Exception as e:
            logger.error("Database housekeeping failed: %s", e, exc_info=True)
            result.errors += 1

        return result

    # the prune and the fts merge go over big tables and rewrite each search
    # index; once a day is plenty. the wal checkpoint runs every time
    HOUSEKEEPING_EVERY_SECONDS = 24 * 3600
    _last_housekeeping: dict = {}

    @staticmethod
    def _upgrade_running(db) -> bool:
        """upgrade work running right now (the import or its deferred passes),
        not a finished upgrade's leftovers, so housekeeping is never held off
        for good"""
        try:
            from core.library2.bootstrap import bootstrap_is_active
            from core.library2.migration_gate import local_migration_active
            return bool(local_migration_active() or bootstrap_is_active(db))
        except Exception:  # noqa: BLE001 - can't tell: the housekeeping as before
            return False

    def _housekeeping(self, context: JobContext, result: JobResult) -> None:
        if (getattr(context, 'scope', None) or {}).get('cache_only'):
            # a Clean up now run outside the worker (#2478): the cache only.
            # the prune, index rewrite and checkpoint wait for a worker run
            return
        from core import db_housekeeping
        db = context.db
        db_path = str(getattr(db, 'database_path', '') or '')
        if not db_path:
            return
        now = time.time()
        due = now - self._last_housekeeping.get(db_path, 0.0) >= self.HOUSEKEEPING_EVERY_SECONDS
        if (due or context.manual) and self._upgrade_running(db):
            # a library upgrade is writing: the cache is cleared, the big
            # prune and index rewrite wait for a run after it (#2478)
            logger.info("Phase 6 — database housekeeping skipped: a library upgrade is running")
            return
        if due or context.manual:
            CacheEvictorJob._last_housekeeping[db_path] = now
            conn = db._get_connection()
            try:
                pruned = db_housekeeping.prune(conn, should_stop=context.check_stop)
                removed = sum(pruned.values())
                result.auto_fixed += removed
                result.scanned += removed
                if pruned:
                    logger.info("Phase 6 — database housekeeping: pruned %s", pruned)
                if not context.check_stop():
                    db_housekeeping.optimize(conn)
            finally:
                conn.close()
        db_housekeeping.checkpoint(db_path)


# ── Clean up now, while the repair worker can't take it (#2478) ─────────────
# during a library upgrade the repair worker is either not started yet or
# held quiet, and a queued run waits for the upgrade to finish. clearing the
# metadata cache never touches the catalogue, so the button runs it here, in
# its own short thread: phases 1-5 now, the database housekeeping still
# waits for upgrade work to end (_housekeeping skips it)
import threading as _threading

_direct_lock = _threading.Lock()
_direct_thread = None
_scan_lock = _threading.Lock()


def worker_cannot_take_it(worker) -> bool:
    """Clean up now runs outside the repair worker only when the worker can't
    take it soon: none yet, not started (it waits for a pending upgrade at
    startup), or held while upgrade work actually runs. a worker held by a
    scan or a playlist sync takes the queued run when that ends"""
    if worker is None or not getattr(worker, 'running', False):
        return True
    if not getattr(worker, '_held', False):
        return False
    try:
        from core.library2.bootstrap import bootstrap_is_active
        from core.library2.migration_gate import local_migration_active
        return bool(local_migration_active() or bootstrap_is_active(getattr(worker, 'db', None)))
    except Exception:  # noqa: BLE001 - can't tell: queue it as before
        return False


def run_cleanup_now(db, *, metadata_cache=None, config_manager=None) -> bool:
    """start the cleanup in a background thread; False when one is running"""
    global _direct_thread
    with _direct_lock:
        if (_direct_thread is not None and _direct_thread.is_alive()) or _scan_lock.locked():
            return False
        if metadata_cache is None:
            from core.metadata.cache import get_metadata_cache
            metadata_cache = get_metadata_cache()
        context = JobContext(db=db, transfer_folder='', config_manager=config_manager,
                             metadata_cache=metadata_cache, manual=True,
                             scope={'cache_only': True})

        def _run():
            try:
                result = CacheEvictorJob().scan(context)
                logger.info("Clean up now (direct): removed %d cache entries", result.auto_fixed)
            except Exception:  # noqa: BLE001 - a cleanup that fails is logged, nothing else
                logger.exception("Clean up now (direct) failed")

        _direct_thread = _threading.Thread(target=_run, name='cache-cleanup-now', daemon=True)
        _direct_thread.start()
        return True
