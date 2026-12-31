"""
Listening Stats Worker — polls the active media server for play history
and stores it in the local database for the Stats page.

Runs every 30 minutes (configurable). Detects the active server type
(Plex/Jellyfin/Navidrome) and calls the appropriate client methods.
"""

import json
from contextlib import closing
import threading
import time
from typing import Dict, Any

from utils.logging_config import get_logger
from core.listening_scope import SHARED_OWNER, owner_clause
from core.worker_utils import interruptible_sleep


def _name_key(name) -> str:
    """The catalogue's folded artist key (indexed, and not ASCII-only)."""
    from core.library2.importer import normalize_name

    return normalize_name(str(name or ''))

logger = get_logger("listening_stats_worker")


def _play_epoch(played_at):
    """a stored play time (utc) as unix seconds, None when unreadable"""
    from core.listening_import.dedup import canonical_played_at, _timestamp
    canonical = canonical_played_at(played_at)
    return _timestamp(canonical) if canonical else None

SHARED_SCOPE = owner_clause(SHARED_OWNER)


class ListeningStatsWorker:
    """Background worker that polls media servers for play data."""

    def __init__(self, database, config_manager, media_server_engine=None):
        """Initialize the worker.

        ``media_server_engine`` owns the per-server clients (Plex /
        Jellyfin / Navidrome). The worker resolves the active server's
        client through ``self._engine.client(name)`` instead of holding
        per-server kwargs.
        """
        self.db = database
        self.config_manager = config_manager
        self._engine = media_server_engine

        # Worker state
        self.running = False
        self.paused = False
        self.should_stop = False
        self.thread = None
        self.current_item = None
        self._stop_event = threading.Event()
        # set when a play just became scrobble-eligible: the loop flushes now
        # instead of waiting out scrobble_interval (which stays as the retry
        # backstop for a flush that failed)
        self._flush_event = threading.Event()

        # Stats
        self.stats = {
            'polls_completed': 0,
            'events_added': 0,
            'tracks_updated': 0,
            'errors': 0,
            'last_poll': None,
        }

        # Config
        self.poll_interval = 30 * 60  # 30 minutes default
        # Outbound scrobbles flush on their own cadence, independent of the
        # stats poll interval (and of the stats toggle entirely).
        self.scrobble_interval = 5 * 60  # 5 minutes
        # Recording-MBID enrichment of keyless plays runs on its own
        # cadence too (core.listening_import.mbid_enrichment): background
        # only, a bounded batch per pass, never in a request path.
        self.enrich_interval = 20 * 60  # 20 minutes
        # what the stored stats were made of, and when (_stats_due)
        self._stats_from = None
        self._stats_at = 0.0
        self._health_at = None

        logger.info("Listening stats worker initialized")

    def start(self):
        if self.running:
            return
        self.running = True
        self.should_stop = False
        self._stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        logger.info("Listening stats worker started")

    def stop(self):
        if not self.running:
            return
        self.should_stop = True
        self.running = False
        self._stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)
        logger.info("Listening stats worker stopped")

    def request_scrobble_flush(self):
        """A play just counted: send it now, on the worker thread (so two
        flushes never send the same rows), instead of at the next batch."""
        self._flush_event.set()

    def _sleep_or_flush(self, seconds):
        """Sleep up to ``seconds``; True when a flush was requested."""
        remaining = max(0.0, float(seconds))
        while remaining > 0 and not self._stop_event.is_set():
            step = min(0.5, remaining)
            if self._flush_event.wait(step):
                return True
            remaining -= step
        return self._flush_event.is_set()

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def get_stats(self) -> Dict[str, Any]:
        is_running = self.running and self.thread is not None and self.thread.is_alive()
        return {
            'enabled': True,
            'running': is_running and not self.paused,
            'paused': self.paused,
            'idle': is_running and not self.paused and self.current_item is None,
            'current_item': self.current_item,
            'stats': self.stats.copy(),
        }

    def _run(self):
        logger.info("Listening stats worker thread started")

        # Build cache from existing data immediately (before first poll). one a
        # previous run left serves the page meanwhile: the rebuild reads the
        # whole library, and at startup everything else waits for the disk
        if interruptible_sleep(self._stop_event, 5):
            return
        rebuild_at = None
        if self._stored_stats_cache():
            rebuild_at = time.monotonic() + self.REBUILD_AFTER_START_SECONDS
        else:
            self._build_initial_stats_cache()

        if self.should_stop:
            return

        # Wait before first poll
        if interruptible_sleep(self._stop_event, 10):
            return

        # Stats polling and scrobble flushing keep independent due-times: the
        # poll honors the user's configured interval, the flush runs every
        # scrobble_interval, and the loop wakes for whichever comes first.
        # Both start due immediately so a fresh start polls + flushes once.
        next_poll_at = time.monotonic()
        next_scrobble_at = time.monotonic()
        # Enrichment's first pass waits out the startup work (the stats
        # cache rebuild above reads the whole library); its cadence is
        # independent of both, and of the stats toggle — it is history
        # hygiene, not stats collection.
        next_enrich_at = time.monotonic() + 120

        while not self.should_stop:
            try:
                if self.paused:
                    interruptible_sleep(self._stop_event, 5)
                    continue

                now = time.monotonic()
                if rebuild_at is not None and now >= rebuild_at:
                    rebuild_at = None
                    self._build_initial_stats_cache()

                # Media-server history polling. This is the ONLY thing the
                # stats toggle gates.
                stats_enabled = self.config_manager.get('listening_stats.enabled', True)
                if stats_enabled:
                    # Update poll interval from config
                    self.poll_interval = self.config_manager.get('listening_stats.poll_interval', 30) * 60
                    if now >= next_poll_at:
                        self._poll()
                        self.stats['polls_completed'] += 1
                        self.stats['last_poll'] = time.strftime('%Y-%m-%d %H:%M:%S')
                        self.current_item = None
                        next_poll_at = now + self.poll_interval

                # Outbound scrobbling runs regardless of the stats toggle.
                # _scrobble_new_events self-gates on each service's own
                # scrobble_enabled + credentials, so with nothing configured
                # this is a cheap no-op.
                if self._flush_event.is_set():
                    self._flush_event.clear()
                    next_scrobble_at = now
                if now >= next_scrobble_at:
                    self.current_item = "Scrobbling to external services..."
                    self._scrobble_new_events()
                    self.current_item = None
                    next_scrobble_at = now + self.scrobble_interval

                # Recording-MBID enrichment of keyless plays, on its own
                # cadence like the scrobble flush. Self-limiting: fresh
                # ledger answers are pre-filtered in SQL and fresh
                # resolutions are batch-capped, so a pass only does
                # real work for tracks that need it.
                if now >= next_enrich_at:
                    self.current_item = "Linking plays to the library..."
                    self._link_old_plays()
                    self.current_item = None
                    if self._listening_ids_wanted():
                        self.current_item = "Resolving listening recording IDs..."
                        self._enrich_listening_mbids()
                        self.current_item = None
                    # a pass is minutes of lookups, so count from its end
                    next_enrich_at = time.monotonic() + self.enrich_interval

                # Sleep until the next due time. interruptible_sleep wakes
                # promptly on stop; the loop re-evaluates pause/due-times.
                now = time.monotonic()
                wake_in = min(next_scrobble_at, next_enrich_at) - now
                if stats_enabled:
                    wake_in = min(wake_in, next_poll_at - now)
                if rebuild_at is not None:
                    wake_in = min(wake_in, rebuild_at - now)
                self._sleep_or_flush(max(0, wake_in))

            except Exception as e:
                logger.error(f"Error in listening stats worker: {e}", exc_info=True)
                self.stats['errors'] += 1
                interruptible_sleep(self._stop_event, 60)

        self.current_item = None
        logger.info("Listening stats worker thread finished")

    #: how long a stored stats cache serves after a start before it is rebuilt
    REBUILD_AFTER_START_SECONDS = 900.0

    def _stored_stats_cache(self) -> bool:
        """whether a previous run left the stats page its numbers"""
        try:
            return bool(self.db.get_metadata('stats_cache_all'))
        except Exception as e:  # noqa: BLE001 - build one, as on a new install
            logger.debug(f"Stored stats cache not readable: {e}")
            return False

    def _build_initial_stats_cache(self):
        try:
            self._build_stats_cache()
            logger.info("Initial stats cache built from existing data")
        except Exception as e:
            logger.debug(f"Initial cache build skipped: {e}")

    _TAGGED_KEY = 'listening_plays_account_tagged_{server}'

    def _tag_old_plays_once(self, client, server):
        """rows recorded before plays kept their account don't say who played
        them, so they all sat in the shared pile. read the server's full
        history once and tag each row with its account; re-filing then moves
        them. plex only (the only server whose history names the account).
        retried next poll if it fails; never twice once done"""
        if server != 'plex':
            return
        key = self._TAGGED_KEY.format(server=server)
        try:
            if self.db.get_metadata(key):
                return
            history = client.get_play_history(limit=None)
            if not history:
                return
            tags = [(e['account_id'], e['track_id'], e['played_at']) for e in history
                    if e.get('account_id') and e.get('track_id') and e.get('played_at')]
            conn = self.db._get_connection()
            try:
                tagged = 0
                for account_id, track_id, played_at in tags:
                    cur = conn.execute(
                        "UPDATE listening_history SET server_account_id = ? "
                        "WHERE server_source = ? AND track_id = ? AND played_at = ? "
                        "AND server_account_id IS NULL",
                        (account_id, server, track_id, played_at))
                    tagged += cur.rowcount
                conn.commit()
            finally:
                conn.close()
            self.db.set_metadata(key, '1')
            logger.info(f"Tagged {tagged} earlier {server} plays with the account that played them")
        except Exception as e:
            logger.warning(f"Tagging earlier {server} plays by account failed, will retry: {e}")

    _RELINKED_KEY = 'listening_plays_relinked_at'
    _RELINK_EVERY_SECONDS = 86400

    def _link_old_plays(self):
        """a play is linked to its song while it's imported, so one imported
        before the song was in the library had no cover, length or genre for
        good. once a day the plays without a song are tried again (#3119)"""
        try:
            now = time.time()
            if now - float(self.db.get_metadata(self._RELINKED_KEY) or 0) < self._RELINK_EVERY_SECONDS:
                return
            from core.library2.title_match import link_plays, title_fold
            with closing(self.db._get_connection()) as conn:
                rows = conn.execute(
                    "SELECT id, title, artist FROM listening_history WHERE lib2_track_id IS NULL "
                    "AND title IS NOT NULL AND title != '' AND artist IS NOT NULL AND artist != ''").fetchall()
                found = link_plays(conn.cursor(), {(r[1], r[2]) for r in rows})
                links = [(found[key], r[0]) for r in rows
                         if (key := (title_fold(r[1]), _name_key(r[2]))) in found]
                for i in range(0, len(links), 500):     # short writes, others wait on the lock
                    with conn:
                        conn.executemany("UPDATE listening_history SET lib2_track_id = ? "
                                         "WHERE id = ? AND lib2_track_id IS NULL", links[i:i + 500])
            self.db.set_metadata(self._RELINKED_KEY, str(now))
            if links:
                logger.info(f"Linked {len(links)} earlier plays to songs in the library")
        except Exception as e:
            logger.warning(f"Linking earlier plays to the library failed, will retry: {e}")

    def _backfill_last_played_once(self):
        """the dates the play count poll cleared, back from the history (once)"""
        try:
            filled = self.db.backfill_last_played_from_history()
            if filled:
                logger.info(f"Restored last played for {filled} tracks from the listening history")
        except Exception as e:
            logger.warning(f"Restoring last played from history failed, will retry: {e}")

    _JELLYFIN_SEEDED_KEY = 'listening_jellyfin_seeded_{user}'
    _JELLYFIN_SEED_LIMIT = 5000

    def _jellyfin_history_by_user(self, client, history):
        """jellyfin answers history per user, and the app reads as one user.
        tag those plays with that user and add each linked profile's own
        user's plays, so a profile's plays land in its pile (Phonk_Ben_67:
        per-profile stats from jellyfin). a user read for the first time is
        read wider, so their pile doesn't start empty."""
        from core.listening_scope import JELLYFIN_OWNER_KEY
        app_user = getattr(client, 'user_id', None)
        if not app_user:
            return history
        app_user = str(app_user)
        try:
            self.db.set_metadata(JELLYFIN_OWNER_KEY, app_user)
        except Exception as e:  # noqa: BLE001 - the next poll records it
            logger.debug("could not record the jellyfin owner user: %s", e)
        out = [dict(e, account_id=app_user) for e in history or []]
        for user in self._linked_jellyfin_users(app_user):
            seeded_key = self._JELLYFIN_SEEDED_KEY.format(user=user)
            try:
                seeded = bool(self.db.get_metadata(seeded_key))
                plays = client.as_user(user).get_play_history(
                    limit=500 if seeded else self._JELLYFIN_SEED_LIMIT)
            except Exception as e:  # noqa: BLE001 - one user failing leaves the rest
                logger.warning(f"Reading jellyfin plays for user {user} failed: {e}")
                continue
            out.extend(dict(e, account_id=user) for e in plays or [])
            if not seeded:
                self.db.set_metadata(seeded_key, '1')
        return out

    def _link_events(self, events):
        """which song in the library each play is, one lookup for all of them"""
        id_map = self._resolve_db_track_ids_batch(events)
        from core.library2.title_match import title_fold
        for ev in events:
            title_l = title_fold(ev.get('title'))
            artist_l = _name_key((ev.get('artist') or '').strip())
            if title_l:
                ev['lib2_track_id'] = id_map.get((title_l, artist_l))

    # a server without the plugin is asked again after a day
    _REPORTING_ASK_AGAIN = 86400
    _reporting_not_before = 0.0

    def _read_playback_reporting(self, client):
        """jellyfin only knows a song's last play. its playback reporting
        plugin knows every one, also from before soulsync"""
        app_user = getattr(client, 'user_id', None)
        if not app_user or time.monotonic() < self._reporting_not_before:
            return
        from core.listening_import import jellyfin_reporting
        from core.listening_scope import media_account_owners
        self.current_item = "Reading Jellyfin's Playback Reporting..."
        try:
            added = jellyfin_reporting.read_all(
                self.db, client, [str(app_user), *self._linked_jellyfin_users(str(app_user))],
                media_account_owners(self.db, 'jellyfin'), link=self._link_events,
                # a play that wants to be scrobbled doesn't wait for old ones
                should_stop=lambda: self.should_stop or self.paused or self._flush_event.is_set())
            if added:
                self.stats['events_added'] += added
                logger.info(f"Playback Reporting knew {added} plays more")
        except jellyfin_reporting.NotInstalled:
            self._reporting_not_before = time.monotonic() + self._REPORTING_ASK_AGAIN
            logger.debug("jellyfin has no playback reporting plugin")
        except Exception as e:  # noqa: BLE001 - the next poll goes on where it was
            logger.warning(f"Reading Jellyfin's Playback Reporting failed, will retry: {e}")

    def _linked_jellyfin_users(self, app_user):
        """the jellyfin users profiles are linked to, other than the app's own."""
        conn = None
        try:
            conn = self.db._get_connection()
            cols = {r[1] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}
            if 'jellyfin_user_id' not in cols:
                return []
            rows = conn.execute(
                "SELECT DISTINCT jellyfin_user_id FROM profiles WHERE jellyfin_user_id IS NOT NULL "
                "AND jellyfin_user_id != '' AND jellyfin_user_id != ?", (app_user,)).fetchall()
            return [str(r[0]) for r in rows]
        except Exception as e:  # noqa: BLE001
            logger.debug("linked jellyfin users lookup failed: %s", e)
            return []
        finally:
            if conn is not None:
                conn.close()

    def _forget_jellyfin_owner(self):
        """not reading jellyfin: a jellyfin link owns no pile (its pile would
        get nothing)"""
        try:
            from core.listening_scope import JELLYFIN_OWNER_KEY
            if self.db.get_metadata(JELLYFIN_OWNER_KEY):
                self.db.set_metadata(JELLYFIN_OWNER_KEY, '')
        except Exception as e:  # noqa: BLE001
            logger.debug("could not clear the jellyfin owner user: %s", e)

    def _repair_history_once(self):
        try:
            from core.listening_import.history_repair import one_play_once, repair_once
            repair_once(self.db)
            one_play_once(self.db)
        except Exception as e:
            logger.warning(f"Listening history repair failed, will retry next poll: {e}")

    def _listening_ids_wanted(self):
        """only metasync reads these ids. somebody who isn't on it has no use
        for asking musicbrainz about their whole history."""
        from core.listening_import.mbid_enrichment import ASKED_KEY
        return bool(str(self.config_manager.get("metasync.node_url", "") or "").strip()
                    or self.db.get_metadata(ASKED_KEY))

    def _enrich_listening_mbids(self):
        """One recording-MBID enrichment pass over keyless shared-pile
        plays (core.listening_import.mbid_enrichment). A failure is a
        skipped pass, never a dead loop — the next cadence retries."""
        try:
            from core.listening_import.mbid_enrichment import enrich_once
            # a play that wants to be scrobbled doesn't wait for the lookups
            stats = enrich_once(self.db, should_stop=lambda: (
                self.should_stop or self.paused or self._flush_event.is_set()))
            if stats["unanswered"]:
                logger.info("Listening MBID enrichment: no answer for %s songs, trying again next time",
                            stats["unanswered"])
            if stats["resolved"] or stats["missed"]:
                logger.info(
                    "Listening MBID enrichment: %s resolved, %s no-match, "
                    "%s plays stamped (%s already cached)",
                    stats["resolved"], stats["missed"], stats["stamped"],
                    stats["cached"])
        except Exception as e:
            logger.warning(f"Listening MBID enrichment pass failed: {e}")

    def _poll(self):
        """Poll the active media server for play data."""
        active_server = self.config_manager.get_active_media_server()
        logger.info(f"Polling {active_server} for listening data...")
        self.current_item = f"Polling {active_server}..."

        # once: put every stored play on one clock and fold the last.fm /
        # listenbrainz copies of soulsync's own scrobbles back into their
        # plays. before this poll inserts, so new plays meet repaired rows
        self._repair_history_once()

        changed = 0
        client = self._engine.client(active_server) if self._engine else None
        # Only a server that declares play history contributes (the
        # standalone library and, for now, Music Assistant do not).
        from core.media_server.contract import Capability
        supports = getattr(self._engine, 'supports', None)
        has_history = (supports(active_server, Capability.PLAY_HISTORY) if callable(supports)
                       else active_server in ('plex', 'jellyfin', 'navidrome'))  # an engine stub without the query
        if not has_history:
            client = None

        if not client:
            logger.warning(f"No client available for active server: {active_server}")
            return

        # Step 1: Fetch play history
        self.current_item = f"Fetching play history from {active_server}..."
        try:
            history = client.get_play_history(limit=500)
        except Exception as e:
            logger.error(f"Failed to fetch play history from {active_server}: {e}")
            self.stats['errors'] += 1
            return
        if active_server == 'jellyfin':
            history = self._jellyfin_history_by_user(client, history)
        else:
            self._forget_jellyfin_owner()

        if history:
            # each play goes in the pile of whoever played it: the owner's
            # plays are the shared pile, a linked profile's are its own, an
            # account linked to nobody is kept but claimed by no one
            from core.listening_scope import media_account_owner, media_account_owners
            account_owners = media_account_owners(self.db, active_server)
            # Convert to DB format
            events = []
            for entry in history:
                if not entry.get('played_at'):
                    continue
                account_id = entry.get('account_id')
                events.append({
                    'track_id': entry.get('track_id', ''),
                    'title': entry.get('track_title', ''),
                    'artist': entry.get('artist', ''),
                    'album': entry.get('album', ''),
                    'played_at': entry.get('played_at'),
                    'duration_ms': entry.get('duration_ms', 0),
                    'server_source': active_server,
                    # no account (jellyfin, navidrome: the app's own account
                    # only) is the shared pile, as before (#1293)
                    'profile_id': media_account_owner(account_owners, account_id),
                    'server_account_id': account_id,
                    # db_track_id filled in below by a single batched lookup
                    'db_track_id': None,
                    # the server attests its own plays: scrobble-eligible
                    'scrobble_eligible': 1,
                })

            self._link_events(events)
            inserted = self.db.insert_listening_events(events)
            self.stats['events_added'] += inserted
            changed += inserted or 0
            logger.info(f"Inserted {inserted} new listening events (of {len(events)} total)")

        if active_server == 'jellyfin':
            self._read_playback_reporting(client)

        # plays recorded before accounts were kept: tag them once from the
        # server's full history, then re-file anything whose account's pile
        # changed (a profile linked or unlinked since)
        self._tag_old_plays_once(client, active_server)
        try:
            from core.listening_scope import reattribute_media_plays
            changed += reattribute_media_plays(self.db, active_server) or 0
            if active_server == 'jellyfin':
                from core.listening_import.jellyfin_reporting import SOURCE
                changed += reattribute_media_plays(self.db, active_server, written_as=SOURCE) or 0
        except Exception as e:
            logger.warning(f"Re-filing plays by account failed: {e}")

        # Step 2: Fetch play counts and record them per track
        self.current_item = f"Updating play counts from {active_server}..."
        try:
            server_counts = client.get_track_play_counts()
        except Exception as e:
            logger.error(f"Failed to fetch play counts from {active_server}: {e}")
            self.stats['errors'] += 1
            return

        if server_counts:
            # Map server track IDs to DB track IDs and update
            updates = self._map_play_counts_to_db(server_counts, active_server)
            if updates:
                written = self.db.update_track_play_counts(updates) or 0
                changed += written
                self.stats['tracks_updated'] += written
                logger.info(f"Play counts: {written} new of {len(updates)} songs")
        self._backfill_last_played_once()

        # Step 2b: Per-user curation signals (favourites / ratings / playlist
        # membership) for the Expired Download Cleaner.
        #
        # GATED, and that matters: this poll runs on virtually every install
        # (listening_stats.enabled defaults on), while the cleaner is an opt-in
        # repair job that ships disabled. Without the gate every user would pay
        # per-user server scans every 30 minutes to feed a feature they never
        # turned on. curation_sweep_due() also throttles to a few hours —
        # retention windows are weeks, so half-hourly freshness buys nothing.
        #
        # Wrapped so a curation failure can never take down play counts or
        # scrobbling, and a failed sweep deliberately leaves the previous
        # signals and stamp alone: that ages out and makes the cleaner keep
        # everything rather than delete it.
        try:
            from core.library.curation_sync import (
                curation_sweep_due,
                navidrome_user_credentials,
                sync_curation_signals,
            )
            if curation_sweep_due(self.config_manager, self.db):
                self.current_item = f"Reading curation signals from {active_server}..."
                per_user = {}
                if active_server == 'navidrome':
                    # Subsonic can only report one user's stars per credential.
                    per_user['navidrome'] = navidrome_user_credentials(self.db)
                sync_curation_signals(self.db, {active_server: client},
                                      user_credentials=per_user)
        except Exception as e:
            logger.warning(f"Curation signal sync failed for {active_server}: {e}")

        # Step 3: Pre-compute stats cache for all time ranges
        # (scrobbling moved out: it runs in _run() on its own cadence,
        # independent of the stats toggle.)
        if self._stats_due(changed):
            self.current_item = "Building stats cache..."
            self._build_stats_cache()

    #: with nothing new played the stored stats are only made again after this
    #: (songs you added or took away). library health never sooner than this
    STATS_KEEP_SECONDS = 3 * 3600.0

    def _stats_stamp(self):
        """what the stats are counted from: the plays, and today. None: can't tell"""
        try:
            with closing(self.db._get_connection()) as conn:
                plays = conn.execute("SELECT COUNT(*), MAX(id) FROM listening_history").fetchone()
            return plays[0], plays[1], time.strftime("%Y-%m-%d")
        except Exception as e:  # noqa: BLE001 - then they're made every time, as before
            logger.debug(f"Plays not countable: {e}")
            return None

    def _stats_due(self, changed) -> bool:
        """every half hour the whole library was read for the same numbers, all
        night long: minutes of disk each time, and whoever used it waited"""
        if changed or self._stats_from is None or time.monotonic() - self._stats_at >= self.STATS_KEEP_SECONDS:
            return True
        return self._stats_stamp() != self._stats_from

    def _build_stats_cache(self, owners=None):
        """Pre-compute stats for all time ranges, enrich with images/IDs, and store.

        one cache per pile (#1293). owners narrows it, a profile's own import
        only needs its own pile rebuilt."""
        from core.listening_scope import listening_owners
        try:
            # read first: a play that comes in meanwhile is one for next time
            before, whole = self._stats_stamp(), True
            for owner in (owners if owners is not None else listening_owners(self.db)):
                # one pile failing mustn't leave everyone else's stale
                try:
                    self._build_owner_stats_cache(owner)
                except Exception as e:
                    logger.error(f"Failed to build stats cache for pile {owner}: {e}")
                    whole = False

            if self._health_at is None or time.monotonic() - self._health_at >= self.STATS_KEEP_SECONDS:
                health = self.db.get_library_health()
                self._publish_stats([("stats_cache_health", json.dumps(health))])
                self._health_at = time.monotonic() if health else None

            if owners is None:
                self._stats_from, self._stats_at = before if whole else None, time.monotonic()
            logger.info("Stats cache rebuilt for all time ranges")
        except Exception as e:
            logger.error(f"Failed to build stats cache: {e}")

    def _build_owner_stats_cache(self, owner):
        """every cached stat for one pile. the shared pile keeps the old keys.

        drawn as stats, so plays the pile keeps for taste only stay out."""
        from core.listening_scope import stats_view
        with stats_view(self.db):
            self._build_owner_stats_cache_view(owner)

    def _publish_stats(self, entries):
        # Serialize before taking the writer lock. Retain unchanged pages and
        # their timestamps, publish the changed ranges together or none at all.
        with closing(self.db._get_connection()) as conn, conn:
            conn.executemany("""
                INSERT OR REPLACE INTO metadata (key, value)
                SELECT ?1, ?2 WHERE NOT EXISTS (
                    SELECT 1 FROM metadata WHERE key = ?1 AND value = ?2
                )
            """, entries)

    def _build_owner_stats_cache_view(self, owner):
        from core.listening_scope import STATS_CACHE_RANGES, owner_key, stats_owner_clause
        entries = []
        try:
            clocks = self.db.get_listening_clocks(profile_id=owner)
        except Exception:
            logger.warning("Could not batch listening clocks, using individual windows", exc_info=True)
            clocks = None
        for time_range in STATS_CACHE_RANGES:
            granularity = 'month' if time_range in ('12m', 'all') else 'day'
            cache = {
                'overview': self.db.get_listening_stats(time_range, profile_id=owner),
                # The same aggregate over the window immediately before this
                # one, so the page can say "vs last month" instead of
                # printing a total that stands alone. None for 'all' —
                # there is no period before everything, and the UI omits the
                # comparison rather than inventing a zero to beat.
                'previous': self.db.get_listening_stats_previous(time_range, profile_id=owner),
                'top_artists': self.db.get_top_artists(time_range, 25, profile_id=owner),
                'top_albums': self.db.get_top_albums(time_range, 25, profile_id=owner),
                'top_tracks': self.db.get_top_tracks(time_range, 25, profile_id=owner),
                'timeline': self.db.get_listening_timeline(time_range, granularity, profile_id=owner),
                'genres': self.db.get_genre_breakdown(time_range, profile_id=owner),
                # When you listen, and whether you keep listening — the
                # first stats that are about a person rather than a total.
                'clock': clocks[time_range] if clocks else self.db.get_listening_clock(time_range, profile_id=owner),
                'rhythm': self.db.get_listening_rhythm(time_range, profile_id=owner),
                # The one thing only SoulSync can answer: what you own
                # against what you actually play.
                'own_vs_play': self.db.get_genre_own_vs_play(time_range, profile_id=owner),
                'neglected': self.db.get_neglected_albums(),
            }

            # Enrich with images/IDs so the endpoint doesn't have to
            self._enrich_stats_items(cache)

            entries.append((owner_key(f'stats_cache_{time_range}', owner), json.dumps(cache)))

        with closing(self.db._get_connection()) as conn:
            rows = conn.execute(f"""
                SELECT title, artist, album, played_at, duration_ms
                FROM listening_history WHERE {stats_owner_clause(owner)}
                ORDER BY played_at DESC LIMIT 20
            """).fetchall()
        recent = [{'title': r[0], 'artist': r[1], 'album': r[2], 'played_at': r[3], 'duration_ms': r[4]}
                  for r in rows]
        entries.append((owner_key('stats_cache_recent', owner), json.dumps(recent)))

        # Year in Listening — cached ONCE, not per range. It is a fixed
        # period rather than a filter, so it has no business inside the
        # per-range loop: four identical copies under four keys would be
        # four chances for them to disagree after a partial rebuild.
        year = self.db.get_year_in_listening(profile_id=owner)
        # Same enrichment the per-range caches get. Without it the story
        # renders name-only — and this surface is carried by its artwork.
        self._enrich_stats_items(year)
        entries.append((owner_key('stats_cache_year', owner), json.dumps(year)))
        self._publish_stats(entries)

    def _enrich_stats_items(self, cache):
        """Delegates to the shared enricher — see core/stats/enrich.py.

        Kept as a method because it is part of this class's tested surface;
        the BODY moved so the Year in Listening endpoint can reuse it on its
        live-compute path."""
        from core.stats.enrich import enrich_stats_items
        enrich_stats_items(self.db, cache)

    def _scrobble_new_events(self):
        """Scrobble unscrobbled listening events to ListenBrainz and Last.fm.

        each pile goes to its own accounts. the shared pile goes to the
        admin's (Settings); a profile's own pile goes to the accounts that
        profile connected for scrobbling, from when it turned that on
        (Phonk_Ben_67). a profile's pile never reaches the admin's accounts:
        it is someone else's listening (#1293).

        only scrobble_eligible rows go out: media-server and import rows are
        eligible on insert (the source attests the play), while web-player
        rows become eligible only once the player reports the Last.fm
        threshold was reached. a 10s web-player log is a "play" for stats,
        not a scrobble."""
        try:
            lb_token = (self.config_manager.get('listenbrainz.token', '')
                        if self.config_manager.get('listenbrainz.scrobble_enabled', False) else '')
            lastfm = None
            if self.config_manager.get('lastfm.scrobble_enabled', False):
                session_key = self.config_manager.get('lastfm.session_key', '')
                if session_key:
                    lastfm = session_key
            self._scrobble_pile(SHARED_SCOPE, lb_token=lb_token or None, lb_base_url=None,
                                lastfm_session=lastfm, label='shared')
        except Exception as e:
            logger.error(f"Scrobble error: {e}")
        try:
            profiles = self.db.profiles_scrobbling()
        except Exception as e:  # noqa: BLE001 - the shared pile already went out
            logger.debug(f"Listing scrobbling profiles failed: {e}")
            profiles = []
        from core.listening_scope import listening_owner
        for prof in profiles:
            pid = prof['profile_id']
            # only a profile reading its own pile has plays that are its own
            if listening_owner(self.db, pid) != pid:
                continue
            try:
                self._scrobble_pile(
                    owner_clause(pid), lb_token=prof.get('listenbrainz_token'),
                    lb_base_url=prof.get('listenbrainz_base_url'),
                    lb_since=prof.get('listenbrainz_since'),
                    lastfm_session=prof.get('lastfm_session'), lastfm_since=prof.get('lastfm_since'),
                    label=f'profile {pid}')
            except Exception as e:  # noqa: BLE001 - one profile failing leaves the rest
                logger.error(f"Scrobble error for profile {pid}: {e}")

    def _unscrobbled(self, flag, scope, since, limit):
        conn = self.db._get_connection()
        try:
            sql = (f"SELECT id, title, artist, album, played_at, lib2_track_id FROM listening_history "
                   f"WHERE {flag} = 0 AND scrobble_eligible = 1 AND {scope}")
            params = []
            if since:
                sql += " AND played_at >= ?"
                params.append(since)
            sql += " ORDER BY played_at ASC LIMIT ?"
            params.append(limit)
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def _mark_scrobbled(self, flag, ids):
        if not ids:
            return
        conn = self.db._get_connection()
        try:
            placeholders = ','.join(['?'] * len(ids))
            conn.execute(f"UPDATE listening_history SET {flag} = 1 WHERE id IN ({placeholders})", list(ids))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _as_listens(rows, extras=None):
        extras = extras or {}
        out = []
        for r in rows:
            if not _play_epoch(r[4]):
                continue
            listen = {
                'artist': r[2] or '',
                'track': r[1] or '',
                'album': r[3] or '',
                # stored utc; the clients read a bare time as local
                'timestamp': _play_epoch(r[4]),
            }
            if extras.get(r[0]):
                listen['additional_info'] = extras[r[0]]
            out.append(listen)
        return out

    def _listen_ids(self, rows):
        """{history id: additional_info} for listenbrainz: the musicbrainz ids,
        isrc, length and track number of the library track each play is
        linked to. only when the play really is that track (its title and an
        artist agree): a wrong id would file the play under another song in
        the person's listenbrainz stats"""
        from core.library2.importer import normalize_name
        from core.library2.title_match import title_fold
        linked = {r[0]: r for r in rows if len(r) > 5 and r[5]}
        if not linked:
            return {}
        ids = sorted({int(r[5]) for r in linked.values()})
        meta = {}
        conn = self.db._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                marks = ','.join('?' * len(chunk))
                for row in conn.execute(
                        f"SELECT t.id, t.title, t.track_number, t.duration, t.isrc, t.musicbrainz_id, "
                        f"al.musicbrainz_id, al.musicbrainz_release_group_id, ar.name, ar.musicbrainz_id "
                        f"FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                        f"JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id IN ({marks})",
                        chunk).fetchall():
                    meta[int(row[0])] = {'title': row[1], 'number': row[2], 'duration': row[3], 'isrc': row[4],
                                         'recording': row[5], 'release': row[6], 'group': row[7],
                                         'artists': [(row[8], row[9])]}
                for tid, name, mbid in conn.execute(
                        f"SELECT ta.track_id, a.name, a.musicbrainz_id FROM lib2_track_artists ta "
                        f"JOIN lib2_artists a ON a.id = ta.artist_id WHERE ta.track_id IN ({marks}) "
                        f"ORDER BY ta.track_id, CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END, ta.position",
                        chunk).fetchall():
                    m = meta.get(int(tid))
                    if m is not None and (name, mbid) not in m['artists']:
                        m['artists'].append((name, mbid))
        except Exception as e:  # noqa: BLE001 - no ids is a plain listen, never a lost one
            logger.debug("listen ids lookup failed: %s", e)
            return {}
        finally:
            conn.close()
        out = {}
        for hid, r in linked.items():
            m = meta.get(int(r[5]))
            if not m or title_fold(m['title'] or '') != title_fold(r[1] or ''):
                continue
            played_by = normalize_name(r[2] or '')
            if not any(n and normalize_name(n) and normalize_name(n) in played_by for n, _ in m['artists']):
                continue
            info = {}
            if m['recording']:
                info['recording_mbid'] = str(m['recording'])
            if m['release']:
                info['release_mbid'] = str(m['release'])
            if m['group']:
                info['release_group_mbid'] = str(m['group'])
            artist_mbids = [str(mb) for _, mb in m['artists'] if mb]
            if artist_mbids:
                info['artist_mbids'] = artist_mbids
            if m['isrc']:
                info['isrc'] = str(m['isrc'])
            if m['duration']:
                info['duration_ms'] = int(m['duration'])
            if m['number']:
                info['tracknumber'] = int(m['number'])
            if info:
                out[hid] = info
        return out

    def _scrobble_pile(self, scope, *, lb_token=None, lb_base_url=None, lb_since=None,
                       lastfm_session=None, lastfm_since=None, label=''):
        """one pile's unscrobbled plays to the given accounts (either may be None)."""
        if lb_token:
            rows = self._unscrobbled('scrobbled_listenbrainz', scope, lb_since, 500)
            if rows:
                try:
                    from core.listenbrainz_client import ListenBrainzClient
                    # a profile on its own listenbrainz server names it; the admin's comes from config
                    lb_client = (ListenBrainzClient(token=lb_token, base_url=lb_base_url) if lb_base_url
                                 else ListenBrainzClient(token=lb_token))
                    listens = self._as_listens(rows, self._listen_ids(rows))
                    if lb_client.is_authenticated() and lb_client.submit_listens(listens):
                        self._mark_scrobbled('scrobbled_listenbrainz', [r[0] for r in rows])
                        logger.info(f"Scrobbled {len(rows)} events to ListenBrainz ({label})")
                except Exception as e:
                    logger.debug(f"ListenBrainz scrobble failed ({label}): {e}")

        if lastfm_session:
            api_key = self.config_manager.get('lastfm.api_key', '')
            api_secret = self.config_manager.get('lastfm.api_secret', '')
            if not (api_key and api_secret):
                return
            from core.lastfm_client import LASTFM_PRO_MESSAGE, key_rejection
            if key_rejection(api_key, writes=True):
                # pro only from 1 december 2026. the plays stay unscrobbled
                # (queued) and go out once the key works again; nothing is
                # posted until the remembered refusal runs out
                self._note_lastfm_scrobble('key_rejected', LASTFM_PRO_MESSAGE)
                return
            rows = self._unscrobbled('scrobbled_lastfm', scope, lastfm_since, 200)
            if rows:
                try:
                    from core.lastfm_client import LastFMClient
                    lfm_client = LastFMClient(api_key=api_key, api_secret=api_secret,
                                              session_key=lastfm_session)
                    done = []
                    # Process in batches of 50 (Last.fm limit)
                    for i in range(0, len(rows), 50):
                        batch = rows[i:i + 50]
                        if lfm_client.scrobble_tracks(self._as_listens(batch)):
                            done.extend(r[0] for r in batch)
                        elif key_rejection(api_key, writes=True):
                            # refused mid-run: stop, the rest stay queued
                            self._note_lastfm_scrobble('key_rejected', LASTFM_PRO_MESSAGE)
                            break
                    self._mark_scrobbled('scrobbled_lastfm', done)
                    if done:
                        self._note_lastfm_scrobble('ok', '')
                        logger.info(f"Scrobbled {len(done)} events to Last.fm ({label})")
                except Exception as e:
                    logger.debug(f"Last.fm scrobble failed ({label}): {e}")

    def _note_lastfm_scrobble(self, status, message):
        """the last.fm scrobble state get_stats shows ('ok', 'key_rejected')."""
        self.stats['lastfm_scrobble_status'] = status
        self.stats['lastfm_scrobble_message'] = message

    def _resolve_db_track_id(self, title, artist):
        """Try to match a server track to a local DB track by title+artist."""
        if not title:
            return None
        conn = None
        try:
            from core.library2.title_match import link_plays, title_fold
            conn = self.db._get_connection()
            # same fold as the batch resolver (review 5 R5-A-1)
            key = _name_key(artist)
            found = link_plays(conn.cursor(), [(title, artist)])
            return found.get((title_fold(title), key))
        except Exception:
            return None
        finally:
            if conn:
                conn.close()

    def _resolve_db_track_ids_batch(self, events):
        """Batch-resolve DB track IDs for a list of history events.

        Returns a dict ``{(title_fold, artist name_key): track_id}`` so callers
        can look up without another DB round-trip. Replaces the former N+1
        pattern of one SELECT per event (500 events = 500 queries).

        Uses row-value IN with chunking (400 pairs = 800 variables, well
        under SQLite's default limit). Case-insensitive matching is preserved.
        """
        from core.library2.title_match import link_plays

        pairs = set()
        for ev in events:
            title = (ev.get('title') or '').strip()
            artist = (ev.get('artist') or '').strip()
            if title:
                pairs.add((title, artist))

        result = {}
        if not pairs:
            return result

        conn = None
        try:
            conn = self.db._get_connection()
            # review 5 R5-A-1: the key was python's lower() against sqlite's
            # ascii-only LOWER(), so a title like 'LO QUE LE PASÓ A HAWAii'
            # never linked. one shared resolver folds both sides the same way;
            # the artist half stays on the indexed name_key (iss29-D13)
            result = link_plays(conn.cursor(), pairs)
        except Exception as e:
            logger.error(f"Error batch-resolving track IDs: {e}")
        finally:
            if conn:
                conn.close()

        return result

    def _map_play_counts_to_db(self, server_counts, server_source):
        """Map server track ids onto catalogue rows for play-count updates.

        The counts arrive keyed by the media server's own id. Library v2 keeps
        that identity in the server-scoped mapping table; the singular track
        columns are only an upgrade fallback.
        Rows the catalogue has not been told about yet are skipped, exactly as
        before.
        """
        if not server_counts:
            return []

        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()

            ids = [str(i) for i in server_counts.keys()]
            by_server_id = {}
            chunk_size = 500
            for i in range(0, len(ids), chunk_size):
                chunk = ids[i:i + chunk_size]
                placeholders = ','.join(['?'] * len(chunk))
                # Mapping first, snapshot only for what it does not answer. A
                # UNION has no defined row order — SQLite sorts it, so the lower
                # entity id won, not the authoritative row — and after a
                # re-match the stale snapshot is usually the older, lower id.
                # Play counts landed on the wrong track.
                cursor.execute(
                    f"SELECT m.server_id, m.entity_id FROM lib2_media_server_mappings m "
                    f"WHERE m.entity_type='track' AND m.server_source=? "
                    f"AND m.server_id IN ({placeholders})",
                    [server_source, *chunk],
                )
                for server_id, track_id in cursor.fetchall():
                    by_server_id[str(server_id)] = track_id
                cursor.execute(
                    f"SELECT t.server_id, t.id FROM lib2_tracks t "
                    f"WHERE t.server_source=? AND t.server_id IN ({placeholders})",
                    [server_source, *chunk],
                )
                for server_id, track_id in cursor.fetchall():
                    by_server_id.setdefault(str(server_id), track_id)

            return [
                {
                    'db_track_id': server_id,
                    'lib2_track_id': by_server_id[str(server_id)],
                    'play_count': play_count,
                    'last_played': None,  # Could be fetched separately
                }
                for server_id, play_count in server_counts.items()
                if str(server_id) in by_server_id
            ]
        except Exception as e:
            logger.error(f"Error mapping play counts: {e}")
            return []
        finally:
            if conn:
                conn.close()
