#!/usr/bin/env python3

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional, List, Callable, Dict
from datetime import datetime, timezone
import time

from database import get_database, MusicDatabase
from utils.logging_config import get_logger
from core.settings import config_manager

logger = get_logger("database_update_worker")

# set by the api layer: bumps the stall watchdog's clock. every worker beats
# into it (shared scan, own-library scans, the automation's run) without each
# place that builds one having to wire it (#2036)
heartbeat_sink = None

# the Navidrome album census (_navidrome_census_artists) at most this often
CENSUS_INTERVAL_SECONDS = 24 * 3600

# Jellyfin songs saved since the last quick update (_ChangedSongs): how many
# unknown ones one update reads, the next ones carry on with a bigger change
CHANGED_SONGS_PER_RUN = 5000
# and how far each update looks back before the one before it: an import that
# was still running then, a server whose clock is a little behind
CHANGED_SONGS_OVERLAP = 2 * 3600


# the hold api/database_admin takes for an update (core/background_pause)
_SCAN_HOLD = "database scan"


def _release_scan_hold() -> bool:
    """drop the update's hold on the background workers, if it holds one"""
    try:
        from core import background_pause
        if background_pause.holders().get(_SCAN_HOLD, 0) > 0:
            background_pause.release(_SCAN_HOLD)
            return True
    except Exception as exc:  # noqa: BLE001 - only an optimisation
        logger.debug("scan hold not released for the census: %s", exc)
    return False


def _retake_scan_hold() -> None:
    try:
        from core import background_pause
        background_pause.hold(_SCAN_HOLD)
    except Exception as exc:  # noqa: BLE001
        logger.debug("scan hold not taken back after the census: %s", exc)


# Fail-closed threshold for the mid-rescan fence below: when the
# is_library_scanning() probe raises (scan state unknown) and more than this
# many tracks look stale, the scan keeps them instead of deleting. Matches
# the "mass deletion" scale of the 50% guard (>100-track DBs).
_RESCAN_UNKNOWN_STALE_LIMIT = 100


class ListingUnavailable(Exception):
    """the server gave no answer for a listing (albums of an artist, tracks of
    an album). not the same as an empty answer, and the deep scan must never
    read it as one."""


def verified_listing(obj, name: str) -> list:
    """``obj.albums()`` / ``obj.tracks()`` with the failure kept visible.

    the jellyfin and navidrome wrappers answer ``[]`` for a failed request
    and for an empty listing alike; they expose ``<name>_verified()`` which
    returns ``(items, ok)`` so this can tell the two apart. plexapi raises on
    its own. an answer the wrapper could not vouch for becomes
    ListingUnavailable either way."""
    fetch = getattr(obj, f'{name}_verified', None)
    if callable(fetch):
        items, ok = fetch()
        if not ok:
            raise ListingUnavailable(f"{name} listing got no answer")
        return list(items or [])
    try:
        return list(getattr(obj, name)())
    except Exception as exc:
        raise ListingUnavailable(f"{name} listing failed: {exc}") from exc



# how long an album a scan could not map is left alone, unless it changes:
# a day, so a catalogue row that lands later (an import still in flight when
# the server saw the files) is mapped by the next day's scan at the latest
STUCK_ALBUM_HOURS = 24


class _StuckAlbums:
    """Navidrome albums an incremental scan queued and that came back the next
    time with songs still unmapped. A scan only maps server songs onto what
    the catalogue holds, so a folder the catalogue never imported, or a copy of
    another album's files, is "new" on every run: its artists (and every album
    of theirs) were processed again each hour, for minutes each time, with the
    repair jobs paused. Such an album counts as complete until its songs
    change, or for STUCK_ALBUM_HOURS. Kept in metadata; never raises."""

    def __init__(self, database, server_type, owner_profile_id=None):
        self.database = database
        self.key = f"{server_type}_stuck_albums" + (f":{owner_profile_id}" if owner_profile_id else "")
        self.now = time.time()
        self.queued_before: Dict[str, str] = {}
        self.stuck: Dict[str, list] = {}
        self.queued_now: Dict[str, list] = {}
        self.marked = 0
        try:
            state = json.loads(database.get_metadata(self.key) or "{}")
            # album id -> [fingerprint, when queued]; a bare fingerprint is
            # how the first version kept it
            self.queued_before = {
                aid: (entry if isinstance(entry, list) else [entry, self.now])
                for aid, entry in (state.get("queued") or {}).items()
                if not isinstance(entry, list)
                or self.now - float(entry[1]) < 2 * STUCK_ALBUM_HOURS * 3600}
            self.stuck = {aid: entry for aid, entry in (state.get("stuck") or {}).items()
                          if self.now - float(entry[1]) < STUCK_ALBUM_HOURS * 3600}
        except Exception as exc:  # noqa: BLE001 - a fresh start
            logger.debug("stuck albums not read: %s", exc)

    @staticmethod
    def _fingerprint(tracks) -> str:
        import hashlib
        ids = sorted(str(getattr(t, "ratingKey", "")) for t in tracks)
        return hashlib.blake2b("|".join(ids).encode(), digest_size=8).hexdigest()

    def still_stuck(self, album, tracks) -> bool:
        """True for an album to leave alone this run; otherwise it is noted as
        queued, to be judged by the next run"""
        try:
            album_id = str(getattr(album, "ratingKey", "") or "")
            if not album_id:
                return False
            fp = self._fingerprint(tracks)
            entry = self.stuck.get(album_id)
            if entry and entry[0] == fp:
                return True
            if (self.queued_before.get(album_id) or [None])[0] == fp:
                self.stuck[album_id] = [fp, self.now]
                self.marked += 1
                logger.info("Album '%s' still has unmapped songs after a scan took them; "
                            "not queued again until it changes or %d hours pass",
                            getattr(album, "title", album_id), STUCK_ALBUM_HOURS)
                return True
            self.queued_now[album_id] = [fp, self.now]
        except Exception as exc:  # noqa: BLE001 - queue it, as before
            logger.debug("stuck album check failed: %s", exc)
        return False

    def save(self) -> None:
        try:
            # an album this run did not reach (it stops after 25 complete
            # albums in a row) keeps its mark: dropped, the next run that
            # reached it took it for new and queued its artist again
            queued = {aid: entry for aid, entry in self.queued_before.items()
                      if aid not in self.stuck}
            queued.update(self.queued_now)
            self.database.set_metadata(self.key, json.dumps(
                {"queued": queued, "stuck": self.stuck}))
        except Exception as exc:  # noqa: BLE001
            logger.debug("stuck albums not saved: %s", exc)


class _ChangedSongs:
    """How far the quick updates have followed what Jellyfin changed.

    A Jellyfin song's id is made from the path of its file, so a file that was
    renamed or moved is a new item with a new id there. It keeps the date it
    was added on, so it is not among the recently added songs, and nothing but
    a full scan saw it: until then every playlist was sent the old id, which
    Jellyfin drops without a word.

    So every quick update asks for the ids of the songs saved since the one
    before it and reads those the library doesn't know. The first one asks for
    all of them, which finds what was renamed before this existed. A change
    bigger than one update takes (a whole library renamed) is finished by the
    next ones. Kept in metadata per library; ``save`` only after the songs
    were worked through, so a stopped or failed update looks again."""

    def __init__(self, database, server_type, library_id, owner_profile_id=None):
        self.database = database
        self.key = f"{server_type}_changed_songs" + (f":{owner_profile_id}" if owner_profile_id else "")
        self.library = str(library_id or "")
        self.now = time.time()
        self.since: Optional[float] = None   # None: every song of the library
        self.after = ""                      # the last id of an unfinished pass
        self.started = self.now
        self.next: Optional[dict] = None
        try:
            state = json.loads(database.get_metadata(self.key) or "{}")
            # another library, or another server: nothing of it was looked at
            if state and str(state.get("library") or "") == self.library:
                self.since = float(state["since"]) if state.get("since") else None
                self.after = str(state.get("after") or "")
                if self.after:
                    self.started = float(state.get("started") or self.now)
        except Exception as exc:  # noqa: BLE001 - look at everything again
            logger.debug("changed songs state not read: %s", exc)
            self.since, self.after, self.started = None, "", self.now

    def since_date(self) -> Optional[datetime]:
        return datetime.fromtimestamp(self.since, timezone.utc) if self.since else None

    def take(self, unknown) -> list:
        """the unknown ids this update reads, in id order"""
        left = sorted(i for i in unknown if i > self.after)
        batch, rest = left[:CHANGED_SONGS_PER_RUN], left[CHANGED_SONGS_PER_RUN:]
        if rest:
            logger.info("Jellyfin has %d more songs the library doesn't know; "
                        "the next updates read them", len(rest))
            self.next = {"since": self.since, "after": batch[-1], "started": self.started}
        else:
            self.next = {"since": self.started - CHANGED_SONGS_OVERLAP, "after": "", "started": 0}
        return batch

    def save(self) -> None:
        if self.next is None:
            return
        self.database.set_metadata(self.key, json.dumps({"library": self.library, **self.next}))


class DatabaseUpdateWorker:
    """Map media-server identities onto imported Library-v2 rows."""
    
    def __init__(self, media_client, database_path: str = "database/music_library.db", full_refresh: bool = False, server_type: str = "plex", force_sequential: bool = False, owner_profile_id=None):
        # Force sequential processing for web server mode to avoid threading issues
        self.force_sequential = force_sequential
        # whose library this scan reads (#1199): None = the shared library,
        # every row it writes and every row it may call stale carries this
        self.owner_profile_id = owner_profile_id
        self.callbacks = {
            'progress_updated': [],
            'artist_processed': [],
            'finished': [],
            'error': [],
            'phase_changed': [],
        }
        
        # Support both old plex_client parameter and new media_client parameter for backward compatibility
        if hasattr(media_client, '__class__') and 'plex' in media_client.__class__.__name__.lower():
            self.media_client = media_client
            self.server_type = "plex"
            # Keep old attribute for backward compatibility
            self.plex_client = media_client
        else:
            self.media_client = media_client
            self.server_type = server_type
            # Keep old attribute for backward compatibility with existing code that expects it
            self.plex_client = media_client if server_type == "plex" else None
        
        self.database_path = database_path
        self.full_refresh = full_refresh
        self.should_stop = False

        # Track ids of rows newly INSERTED this run (not updates). The web
        # layer reads this to gap-fill embedded provider IDs for the new files
        # (auto-reconcile), so newly-added music contributes its
        # Spotify/MusicBrainz/etc. ids without a manual backfill.
        self._new_track_ids = set()

        # Ids this run wrote (inserted OR updated). The orphan sweep at the end
        # of the same run must not delete them: an album row goes in before its
        # tracks do, so a short track-list response leaves a REAL album with
        # zero tracks for a moment. Deleting it there loses the album for good -
        # the server stops calling it recently-added, so no later incremental
        # scan finds it again (#1216).
        self._touched_artist_ids = set()
        self._touched_album_ids = set()

        # Every server track id this run actually saw, whatever the scan
        # type. The superseded-row pass at the end folds a row the server no
        # longer lists into the live row for the same file (#1257).
        self._seen_track_ids = set()
        self._seen_credit_artist_ids = set()
        self._trashed_skipped = 0

        # scopes the deep scan asked about and got no answer for: an artist
        # whose album listing failed, an album whose track listing failed. a
        # missing answer is not "nothing there", and every row under one of
        # these is kept out of the stale set. one timed-out getAlbum used to
        # delete that album's rows, enrichment and all, on the weekly scan.
        self._unverified_artist_ids = set()
        self._unverified_album_ids = set()

        # Optional callback(worker) run as the FINAL scan phase, immediately
        # before the 'finished' signal — so the auto-reconcile is inside the
        # scan's running window (automations/UI treat it as a normal phase and
        # wait for it). Injected by the web layer (which owns path resolution).
        self.post_scan_hook = None

        # Statistics tracking
        self.processed_artists = 0
        self.processed_albums = 0
        self.processed_tracks = 0
        self.successful_operations = 0
        self.failed_operations = 0
        
        # Threading control - get from config or default to 5
        database_config = config_manager.get('database', {})
        base_max_workers = database_config.get('max_workers', 5)
        
        # Optimize worker count - the client says when it needs fewer
        # (Jellyfin caps at 3: bulk inserts from its cache lock the database).
        cap = self._scan_hints().get('max_workers_cap')
        self.max_workers = min(base_max_workers, cap) if cap else base_max_workers
        if cap and base_max_workers > cap:
            logger.info(f"Reducing worker count from {base_max_workers} to {self.max_workers} for {self.server_type} database safety")
            
        logger.info(f"Using {self.max_workers} worker threads for {self.server_type} database update")
        self.thread_lock = threading.Lock()
        
        # Database instance
        self.database: Optional[MusicDatabase] = None
    
    @staticmethod
    def _is_trashed(item) -> bool:
        """plex keeps a moved or deleted file's item around, marked
        ``deletedAt``, until the trash is emptied. plexapi does not surface
        the attribute, so read it off the raw element. a trashed item is not
        library content: writing it re-creates the row a reorganize just
        repointed, and that is where the doubled albums come from (#1257)."""
        if getattr(item, 'deletedAt', None):
            return True
        data = getattr(item, '_data', None)
        attrib = getattr(data, 'attrib', None)
        return bool(attrib and attrib.get('deletedAt'))

    def _log_trashed_skipped(self):
        """Say how many trashed server items this run ignored.

        Upstream pairs this with a pass that folds a re-ided file's old row
        into its live one (#1257). That pass is a legacy-mirror repair: it
        rewrites `tracks` rows keyed by server id, and one file appearing
        twice is a shape this catalogue cannot take — a file is a
        lib2_track_files row, its identity is the path and content hash, and
        a server re-id moves a mapping in lib2_media_server_mappings rather
        than minting a second track. So only the reporting half applies here.
        """
        if getattr(self, '_trashed_skipped', 0):
            logger.info(f"Skipped {self._trashed_skipped} trashed {self.server_type} items")

    def _beat(self) -> None:
        """Tell the stall watchdog this scan is working (#2036).

        Progress used to be reported once per artist. One artist with tens of
        thousands of tracks (Various Artists on a big library), or an
        incremental check walking hundreds of albums before it reports the
        first artist, went past the watchdog's five minutes while busy, and
        the scan was called stuck. The inner loops call this; it costs a clock
        read, and passes at most one beat a second on."""
        now = time.monotonic()
        if now - getattr(self, '_last_beat', 0.0) < 1.0:
            return
        self._last_beat = now
        sink = heartbeat_sink
        if sink is not None:
            try:
                sink()
            except Exception as e:
                logger.debug("scan heartbeat sink failed: %s", e)
        self._emit_signal('heartbeat')

    # the work after a scan beats for the watchdog this long at most: a step
    # that really hangs must still be noticed (#859)
    FINISH_BEAT_SECONDS = 2 * 3600

    def _owns_scan_hold(self) -> bool:
        """whether this run still owns the update's hold on the background
        workers. a run the stall watchdog gave up on does not: the watchdog
        released its hold, and a successor run may hold the same count. set
        by the caller (``scan_hold_current``); without one, as before."""
        current = getattr(self, 'scan_hold_current', None)
        if current is None:
            return True
        try:
            return bool(current())
        except Exception as e:  # noqa: BLE001 - unknown: keep the old behaviour
            logger.debug("scan hold ownership check failed: %s", e)
            return True

    def _lend_scan_hold(self) -> bool:
        """drop this run's hold for a stretch that writes nothing heavy"""
        return self._owns_scan_hold() and _release_scan_hold()

    def _take_back_scan_hold(self) -> None:
        """take the hold back after that stretch, unless the run was given up
        on meanwhile: its terminal callback is then ignored as superseded, so a
        hold taken now would never be released (Dec 23: the repair worker sat
        held for hours after a stalled update and its successor)"""
        if self._owns_scan_hold():
            _retake_scan_hold()
        else:
            logger.info("scan hold not taken back: this update was superseded")

    def _emit_signal(self, signal_name: str, *args):
        """Emit a signal through the callback registry."""
        if signal_name == 'error':
            # the run's history says why it failed (#2721)
            self._history_error = str(args[0]) if args else 'failed'
        for callback in self.callbacks.get(signal_name, []):
            try:
                callback(*args)
            except Exception as e:
                logger.error(f"Error in callback for {signal_name}: {e}")

    def _emit_finished(self, *args):
        """Run the post-scan hook, THEN announce completion.

        The scan itself stays mapping-only: it never creates catalogue rows or
        moves file ownership. The hook is the tail that reads the TAGS of the
        files this run newly mapped and gap-fills provider ids the catalogue
        does not have yet — no rows created, nothing moved, so it stays inside
        that rule.

        Order matters. While the hook runs the scan still reads as `running`,
        so automations polling for completion, the dashboard card and the Tools
        page all treat it as a normal phase and wait for it, instead of seeing
        `finished` and walking away mid-reconcile.

        Best-effort: a gap-fill is a nice-to-have, a scan finishing is not, so
        a broken hook never swallows the completion signal.
        """
        # the scan's own writes are done: the repair and loudness workers it
        # paused run during the reconciles and the ANALYZE that follow (5-15
        # minutes on a 1.2M-file library, after every update, roughly hourly).
        # taken back before 'finished', which the caller answers by releasing
        released = self._lend_scan_hold()
        # the reconciles and the ANALYZE below report no progress of their
        # own; with the disk busy they ran past the stall watchdog's 300 s
        # and it gave the update up while it was still working
        ticking = threading.Event()

        def _tick():
            ends = time.monotonic() + self.FINISH_BEAT_SECONDS
            while not ticking.wait(30) and time.monotonic() < ends:
                self._beat()

        ticker = threading.Thread(target=_tick, name="DBUpdateFinishBeat", daemon=True)
        ticker.start()
        try:
            if self.post_scan_hook:
                try:
                    self.post_scan_hook(self)
                except Exception as e:
                    logger.warning(f"post-scan hook failed (non-fatal): {e}")
            # a scan reshapes the library, so the planner's picture of it goes
            # stale. it only ever got refreshed after a one-time backfill, so new
            # indexes went unanalyzed and every title search walked the whole
            # tracks table. sampled, ~80 ms on 300k tracks.
            try:
                db = getattr(self, 'database', None)
                if db is not None and hasattr(db, 'refresh_planner_stats'):
                    db.refresh_planner_stats()
            except Exception as e:
                logger.warning(f"planner stats after scan failed (non-fatal): {e}")
            # what the scan changed is folded live in every search until the
            # index has it. it used to wait for somebody to search
            try:
                if getattr(self, 'database', None) is not None:
                    from core.library2.song_search import refresh_in_background
                    refresh_in_background(self.database)
            except Exception as e:
                logger.warning(f"songs search index after scan failed (non-fatal): {e}")
        finally:
            ticking.set()
            if released:
                self._take_back_scan_hold()
        self._emit_signal('finished', *args)


    def connect_callback(self, signal_name: str, callback: Callable):
        """Connect a callback for progress notifications."""
        self.callbacks.setdefault(signal_name, []).append(callback)
    
    def stop(self):
        """Stop the database update process"""
        self.should_stop = True
        
        # Clear media client cache when user stops scan to free memory
        if self._client_caches() and hasattr(self, 'media_client'):
            try:
                if hasattr(self.media_client, 'get_cache_stats'):
                    cache_stats = self.media_client.get_cache_stats()
                    freed_items = cache_stats.get('bulk_albums_cached', 0) + cache_stats.get('bulk_tracks_cached', 0)
                else:
                    freed_items = "unknown"
                self.media_client.clear_cache()
                logger.info(f"Cleared {self.server_type} cache after user stop - freed ~{freed_items} items from memory")
            except Exception as e:
                logger.warning(f"Could not clear {self.server_type} cache on stop: {e}")
    
    def _can_detach_server_mappings(self, candidate_count=None, *, identity_repair_ok=True):
        """Keep mappings when a stopped scan or transient server inventory is unsafe.

        A rescan observed anywhere in this run invalidates its inventory even
        if the server finishes before removal. Unknown scan status retains the
        existing allowance for a few stale tracks, but never clears a library.
        """
        if self.should_stop or not identity_repair_ok:
            return False
        if getattr(self, '_detach_blocked_by_rescan', False):
            return False
        if not hasattr(self.media_client, 'is_library_scanning'):
            return True
        try:
            scanning = bool(self.media_client.is_library_scanning())
        except Exception:
            scanning = None
        if scanning:
            self._detach_blocked_by_rescan = True
        safe = (scanning is False or
                (scanning is None and candidate_count is not None
                 and candidate_count <= _RESCAN_UNKNOWN_STALE_LIMIT))
        if not safe:
            logger.warning(
                "Keeping %s server mappings: its scan is active or its scan status is unknown",
                self.server_type.capitalize(),
            )
        return safe

    def run(self):
        """Main worker thread execution: a Quick Scan, or a Full Refresh"""
        self._with_history(
            lambda: 'full' if getattr(self, 'full_refresh', False) else 'quick', self._run_update)

    def run_deep_scan(self):
        """Deep scan: map all known content and detach stale server identities."""
        self._with_history(lambda: 'deep', self._run_deep_scan)

    def _with_history(self, kind_now, body) -> None:
        """run a scan and keep its history (core.library.scan_history): when
        each kind last finished for this server, and how the newest run went.
        a failed or stopped run leaves the last success where it was"""
        from core.library import scan_history

        self._history_error = None
        kind = kind_now()
        server = getattr(self, 'server_type', None)
        db = None
        try:
            db = get_database(self.database_path)
        except Exception as e:
            logger.debug("scan history: no database (%s)", e)
        started = scan_history.record_start(db, server, kind) if db is not None else None
        # a deep scan or full refresh keeps SoulSync's counts before and after,
        # for the server comparison (#2722)
        if db is not None and kind in ('deep', 'full'):
            from core.library.server_reconcile import snapshot_soulsync
            snapshot_soulsync(db, server, f'{kind}_before')
        outcome = 'failed'
        try:
            body()
            if self._history_error:
                outcome = 'failed'
            elif getattr(self, 'should_stop', False):
                outcome = 'stopped'
            else:
                outcome = 'success'
        finally:
            if db is not None and started is not None:
                ended_as = kind_now()
                if ended_as != kind:
                    # a quick scan on a near-empty library turns itself into a
                    # full refresh: the quick attempt ends there, the run is a
                    # full refresh from the same start
                    scan_history.record_end(db, server, kind, started, 'stopped',
                                            'became a Full Refresh')
                    scan_history.record_start(db, server, ended_as)
                scan_history.record_end(db, server, ended_as, started, outcome,
                                        self._history_error if outcome == 'failed' else None)
                if outcome == 'success' and ended_as in ('deep', 'full'):
                    from core.library.server_reconcile import snapshot_soulsync
                    snapshot_soulsync(db, server, f'{ended_as}_after')

    def _run_update(self):
        try:
            self._detach_blocked_by_rescan = False
            # Initialize database
            self.database = get_database(self.database_path)
            from core.library2.migration_gate import migration_required
            if migration_required(self.database):
                self._emit_signal('error', "Library upgrade in progress; media scan deferred")
                return
            self._can_detach_server_mappings(0)
            # mounts and library paths may have changed since the last scan
            from core.library.server_paths import reset as _reset_server_paths
            _reset_server_paths()

            if self.full_refresh:
                logger.info(
                    "Performing full database refresh for %s - existing mappings stay "
                    "live until the server read is verified",
                    self.server_type,
                )

                # The client names its preparing phase and reports progress
                # (Jellyfin: cache prep; Navidrome: connecting).
                self._announce_preparing()

                # A full refresh re-reads the whole server — stale listings
                # cached by earlier runs must not survive into it.
                self._clear_media_cache("before full refresh (full server re-read)")

                # For full refresh, get all artists
                artists_to_process = self._get_all_artists()
                if not artists_to_process:
                    # 5BILLION, round 4. An empty answer used to abort here
                    # unconditionally — which RETURNS BEFORE the stale-removal
                    # phase below, so "Refresh completes but doesn't remove the
                    # previous artists" was exactly what the code did. The three
                    # earlier fixes all went into run_deep_scan(); this path,
                    # which is what the Refresh button runs, still had the
                    # original behaviour.
                    #
                    # A VERIFIED empty library is a legitimate state (the user
                    # emptied it, or switched the selection to an empty one) and
                    # must fall through to removal. An UNVERIFIED empty is a
                    # failed fetch and must still abort — never delete a
                    # library's rows because the API had a bad minute.
                    if not getattr(self, '_artists_fetch_verified', False):
                        self._emit_signal(
                            'error',
                            f"Could not read {self.server_type}; existing server mappings were kept",
                        )
                        return
                    # A real empty library is destructive too: confirm it once
                    # more before detaching every recognition mapping.
                    self._emit_signal(
                        'phase_changed',
                        f"{self.server_type.title()} returned no artists — verifying...",
                    )
                    artists_to_process = self._get_all_artists()
                    if (not artists_to_process
                            and not getattr(self, '_artists_fetch_verified', False)):
                        self._emit_signal(
                            'error',
                            f"Could not verify empty {self.server_type} library; existing mappings were kept",
                        )
                        return
                logger.info(f"Full refresh: Found {len(artists_to_process)} artists in {self.server_type} library")
            else:
                logger.info("Performing smart incremental update - checking recently added content")
                # For incremental, use smart recent-first approach
                self._emit_signal('phase_changed', "Finding recently added content...")
                artists_to_process = self._get_artists_for_incremental_update()
                if not artists_to_process:
                    logger.info("No new content found - checking for duplicate cleanup")
                    # Still run duplicate merge even when no new content found
                    if self.database:
                        try:
                            merge_results = self.database.merge_duplicate_artists()
                            merged = merge_results.get('artists_merged', 0)
                            if merged > 0:
                                logger.info(f"Merged {merged} duplicate artists")
                        except Exception as e:
                            logger.warning(f"Could not merge duplicate artists: {e}")
                    # This early exit used to skip the end-of-run cache clear:
                    # the "nothing new" probe itself caches album/track listings
                    # on the singleton client, and that pre-import view then
                    # poisoned the NEXT deep scan (#torrent-album-missing).
                    self._clear_media_cache("after incremental (no new content)")
                    self._post_scan()
                    self._emit_finished(0, 0, 0, 0, 0)
                    return
                logger.info(f"Incremental update: Found {len(artists_to_process)} artists to process")
            
            # Phase 2: Process artists and their albums/tracks
            self._emit_signal('phase_changed', "Processing artists, albums, and tracks...")

            # FAST PATH: For Jellyfin track-based incremental, process new tracks directly
            if self.server_type == "jellyfin" and hasattr(self, '_jellyfin_new_tracks'):
                self._process_jellyfin_new_tracks_directly(artists_to_process)
            else:
                # Standard artist processing for Plex or full refresh
                logger.info(f"About to process {len(artists_to_process) if artists_to_process else 0} artists for {self.server_type}")
                self._process_all_artists(artists_to_process)
            
            # Record full refresh completion for tracking purposes
            if self.full_refresh and self.database:
                try:
                    self.database.record_full_refresh_completion()
                    logger.info("Full refresh completion recorded in database")
                except Exception as e:
                    logger.warning(f"Could not record full refresh completion: {e}")
            
            # Clear cache after EVERY run (was full-refresh-only): the client
            # is a process-wide singleton, so an incremental run's cached
            # album/track listings used to outlive it and poison the next
            # deep scan / full refresh with a pre-import view of the library
            # (#torrent-album-missing).
            if self._client_caches():
                try:
                    if hasattr(self.media_client, 'get_cache_stats'):
                        cache_stats = self.media_client.get_cache_stats()
                        freed_items = cache_stats.get('bulk_albums_cached', 0) + cache_stats.get('bulk_tracks_cached', 0)
                    else:
                        freed_items = "cache data"
                    self.media_client.clear_cache()
                    logger.info(f"Cleared {self.server_type} cache after scan - freed ~{freed_items} items from memory")
                except Exception as e:
                    logger.warning(f"Could not clear {self.server_type} cache: {e}")

            # the steps below report nothing while they run, so name each one.
            # a phase change is also a heartbeat, and a stall then says which
            # step it stopped in instead of the artist loop that already ended
            self._emit_signal('phase_changed', "Finishing up: checking server ids...")
            identity_repair_ok = self._post_scan()

            if (self.full_refresh and not artists_to_process
                    and getattr(self, '_artists_fetch_verified', False)
                    and self._can_detach_server_mappings(identity_repair_ok=identity_repair_ok)):
                logger.info("Full refresh: %s library verified empty twice; detaching mappings",
                            self.server_type)
                self.database.clear_server_data(
                    self.server_type, owner_profile_id=self.owner_profile_id)

            self._log_trashed_skipped()

            # Detect and remove content deleted from the media server
            # Only run on full refreshes — fetching the entire catalog on every
            # incremental scan is too expensive (especially for Plex) and unnecessary
            # since incremental scans add content, they don't detect removals.
            if self.full_refresh and self.database and identity_repair_ok:
                try:
                    removal_results = self._detect_and_remove_stale_content()
                    if removal_results:
                        r_artists = removal_results.get('artists_removed', 0)
                        r_albums = removal_results.get('albums_removed', 0)
                        r_tracks = removal_results.get('tracks_removed', 0)
                        if r_artists > 0 or r_albums > 0:
                            logger.info(f"Removal detection: {r_artists} artists, "
                                       f"{r_albums} albums, {r_tracks} tracks removed")
                except Exception as e:
                    logger.warning(f"Removal detection failed (non-fatal): {e}")

            # #1253: artists the server has no photo for used to get a url that
            # 404s, which also kept enrichment from ever filling a real one in.
            # a full refresh rewrites every artist so it heals on its own; an
            # incremental scan never revisits them, so sweep here. one
            # lightweight call, jellyfin/emby only (the client decides).
            if self.database:
                self._clear_phantom_artist_thumbs()

            # Cleanup orphaned records after incremental updates (catches fixed matches)
            if not self.full_refresh and self.database:
                self._emit_signal('phase_changed', "Finishing up: removing orphaned records...")
                try:
                    cleanup_results = self.database.cleanup_orphaned_records(
                        protected_artist_ids=self._touched_artist_ids,
                        protected_album_ids=self._touched_album_ids)
                    orphaned_artists = cleanup_results.get('orphaned_artists_removed', 0)
                    orphaned_albums = cleanup_results.get('orphaned_albums_removed', 0)

                    if orphaned_artists > 0 or orphaned_albums > 0:
                        logger.info(f"Cleanup complete: {orphaned_artists} orphaned artists, {orphaned_albums} orphaned albums removed")
                    else:
                        logger.debug("Cleanup complete: No orphaned records found")

                except Exception as e:
                    logger.warning(f"Could not cleanup orphaned records: {e}")

                # Merge any remaining duplicate artists (same name + server_source, different IDs)
                self._emit_signal('phase_changed', "Finishing up: merging duplicate artists...")
                try:
                    merge_results = self.database.merge_duplicate_artists()
                    merged = merge_results.get('artists_merged', 0)
                    if merged > 0:
                        logger.info(f"Merged {merged} duplicate artists")
                except Exception as e:
                    logger.warning(f"Could not merge duplicate artists: {e}")
            
            # Store removal counts as instance attributes for the web server to access
            removal = getattr(self, '_removal_results', None)
            self.removed_artists = removal.get('artists_removed', 0) if removal else 0
            self.removed_albums = removal.get('albums_removed', 0) if removal else 0
            self.removed_tracks = removal.get('tracks_removed', 0) if removal else 0

            # Emit final results
            self._emit_finished(
                self.processed_artists,
                self.processed_albums,
                self.processed_tracks,
                self.successful_operations,
                self.failed_operations
            )

            update_type = "Full refresh" if self.full_refresh else "Incremental update"
            logger.info(f"{update_type} completed: {self.processed_artists} artists, "
                       f"{self.processed_albums} albums, {self.processed_tracks} tracks processed")
            
        except Exception as e:
            logger.error(f"Database update failed: {str(e)}")
            self._emit_signal('error', f"Database update failed: {str(e)}")
    
    # ------------------------------------------------------------------
    # Server-specific behaviour comes from the client's hooks
    # (core.media_server.base), not from the server's name.
    # ------------------------------------------------------------------

    def _scan_hints(self) -> dict:
        hints = getattr(self.media_client, 'scan_hints', None)
        try:
            return dict(hints()) if callable(hints) else {}
        except Exception as exc:
            logger.debug("scan_hints failed for %s: %s", self.server_type, exc)
            return {}

    def _client_caches(self) -> bool:
        """Clients that keep per-artist album / per-album track listings on a
        process-wide singleton (Jellyfin, Navidrome) say so in scan_hints.
        A client without hooks falls back to the old name rule."""
        if callable(getattr(self.media_client, 'scan_hints', None)):
            return bool(self._scan_hints().get('caches_listings')) and callable(getattr(self.media_client, 'clear_cache', None))
        return self.server_type in ("jellyfin", "navidrome") and callable(getattr(self.media_client, 'clear_cache', None))

    def _announce_preparing(self, prefix: str = '') -> None:
        """Show the client's preparing phase and route its progress to the UI."""
        message = self._scan_hints().get('preparing_message')
        if message:
            self._emit_signal('phase_changed', f"{prefix}{message}")
        if hasattr(self.media_client, 'set_progress_callback'):
            self.media_client.set_progress_callback(lambda msg: self._emit_signal('phase_changed', msg))

    def _post_scan(self) -> bool:
        """The client's post-scan work (Navidrome: merge same-path rows a
        rescan rekeyed). Nothing for a client without the hook."""
        if not self.database or self.should_stop:
            return False
        hook = getattr(self.media_client, 'post_scan', None)
        if not callable(hook):
            return True
        try:
            return bool(hook(self.database))
        except Exception as exc:
            logger.warning("post_scan failed for %s: %s", self.server_type, exc)
            return False

    def _repair_navidrome_identities(self):
        """Kept for callers and tests; the work lives in NavidromeClient.post_scan."""
        return self._post_scan()

    def _run_deep_scan(self):
        try:
            self._detach_blocked_by_rescan = False
            # Initialize database
            self.database = get_database(self.database_path)
            from core.library2.migration_gate import migration_required
            if migration_required(self.database):
                self._emit_signal('error', "Library upgrade in progress; media scan deferred")
                return
            self._can_detach_server_mappings(0)
            # mounts and library paths may have changed since the last scan
            from core.library.server_paths import reset as _reset_server_paths
            _reset_server_paths()

            logger.info(f"Starting deep library scan for {self.server_type}")
            self._emit_signal('phase_changed', "Deep scan: Connecting to media server...")

            # Phase 1: the client's preparing phase (same as full refresh)
            self._announce_preparing(prefix="Deep scan: ")

            # A deep scan is a full re-read of the server — it must not trust
            # album/track listings cached by earlier (incremental) runs, or a
            # newly imported album is invisible to it (#torrent-album-missing).
            self._clear_media_cache("before deep scan (full server re-read)")

            # Fetch ALL artists from server (does NOT clear server data)
            artists = self._get_all_artists()
            if not artists:
                # A failed fetch must never look like an empty library — abort
                # exactly as before.
                if not getattr(self, '_artists_fetch_verified', False):
                    # the abort reason must reach app.log — 5BILLION's failing
                    # runs were invisible (only the UI toast carried the error)
                    logger.error(
                        "Deep scan aborted: artists fetch UNVERIFIED for %s "
                        "(connection/API failure, last API error: %r) — stale "
                        "removal skipped as a safety measure",
                        self.server_type,
                        getattr(self.media_client, 'last_api_error', None))
                    self._emit_signal('error', f"Deep scan: No artists found in {self.server_type} library")
                    return
                # The server ANSWERED with zero artists — e.g. the user switched
                # the library selection to an empty library (#stale-artists).
                # Confirm with a second fetch so a transient empty response
                # can't wipe a library, then fall through with an empty seen-set:
                # stale removal clears out what the old selection left behind.
                self._emit_signal('phase_changed', "Deep scan: Library returned no artists — verifying...")
                artists = self._get_all_artists()
                if not artists and not getattr(self, '_artists_fetch_verified', False):
                    logger.error(
                        "Deep scan aborted on re-verify: artists fetch UNVERIFIED for %s "
                        "(last API error: %r)", self.server_type,
                        getattr(self.media_client, 'last_api_error', None))
                    self._emit_signal('error', f"Deep scan: No artists found in {self.server_type} library")
                    return
                if not artists:
                    logger.info(f"Deep scan: {self.server_type} library verified empty (two answers) — "
                                f"existing {self.server_type} data will be removed as stale")
                    self._emit_signal('phase_changed', "Deep scan: Library is empty — removing stale data...")

            if artists:
                logger.info(f"Deep scan: Found {len(artists)} artists in {self.server_type} library")

            # Phase 2: Process all artists — skip existing tracks, collect seen IDs
            self._emit_signal('phase_changed', "Deep scan: Processing library content...")
            seen_track_ids = set()
            self._deep_scan_process_all_artists(artists, seen_track_ids)

            identity_repair_ok = self._repair_navidrome_identities()

            self._log_trashed_skipped()

            # Phase 3: Stale track removal
            self._emit_signal('phase_changed', "Deep scan: Checking for stale tracks...")
            # the library this scan is reading, not every library (#1199)
            db_track_ids = self.database.get_all_track_ids_for_server(
                self.server_type, owner_profile_id=self.owner_profile_id)
            stale = db_track_ids - seen_track_ids
            stale_removed = 0

            # a stopped scan never asked about the artists after the stop, so
            # their tracks are unscanned, not gone. before this the 50% guard
            # was the only thing between a Stop click and a hard delete of
            # everything past it.
            if stale and self.should_stop:
                logger.warning("Skipping stale removal: the scan was stopped before it saw every artist, "
                               "so %d unseen track(s) are unscanned, not gone", len(stale))
                self._emit_signal('phase_changed', "Deep scan: stopped early, keeping every unscanned track")
                stale = set()
            if stale and not identity_repair_ok:
                logger.warning("Skipping stale removal: Navidrome identity repair could not complete")
                stale = set()
            # rows under an artist or album whose listing got no answer are
            # fenced off: one timed-out getAlbum is not an album with no tracks
            if stale and (self._unverified_artist_ids or self._unverified_album_ids):
                fenced = self.database.get_track_ids_under_scopes(
                    self.server_type, self._unverified_artist_ids, self._unverified_album_ids)
                if fenced is None:
                    logger.warning("Skipping stale removal: could not fence off the rows under %d artist(s) / "
                                   "%d album(s) whose listings failed", len(self._unverified_artist_ids),
                                   len(self._unverified_album_ids))
                    stale = set()
                else:
                    kept = stale & fenced
                    if kept:
                        logger.warning("Deep scan: keeping %d track(s) under %d artist(s) / %d album(s) whose "
                                       "listing failed this run (unverified, not stale)", len(kept),
                                       len(self._unverified_artist_ids), len(self._unverified_album_ids))
                        self._emit_signal('phase_changed',
                                          f"Deep scan: {len(kept)} track(s) kept, their listing failed this run")
                    stale -= fenced
            if stale and not self._can_detach_server_mappings(
                    len(stale), identity_repair_ok=identity_repair_ok):
                self._emit_signal('phase_changed',
                                  "Deep scan: media server scan is not trusted, keeping every track")
                stale = set()
            if stale:
                # A fully-trusted scan may exceed the 50% threshold: the server
                # answered (verified fetch), every artist processed cleanly, and
                # the scan wasn't stopped mid-run. That's the "switched the
                # library selection to a smaller/empty library" case — the mass
                # staleness is real, not an API failure (#stale-artists).
                scan_trusted = (getattr(self, '_artists_fetch_verified', False)
                                and self.failed_operations == 0
                                and not self.should_stop)
                # Safety: if stale > 50% of DB count AND DB has >100 tracks, likely API failure
                if (len(stale) > len(db_track_ids) * 0.5 and len(db_track_ids) > 100
                        and not scan_trusted):
                    logger.warning(f"Deep scan safety: {len(stale)} stale tracks ({len(stale)}/{len(db_track_ids)} = "
                                   f"{len(stale)/len(db_track_ids)*100:.0f}%) exceeds 50% threshold — skipping removal")
                else:
                    if len(stale) > len(db_track_ids) * 0.5 and len(db_track_ids) > 100:
                        logger.info(f"Deep scan: removing {len(stale)}/{len(db_track_ids)} tracks — allowed because "
                                    f"the scan is fully trusted (server answered, no per-artist failures, not stopped)")
                    logger.info(f"Deep scan: Removing {len(stale)} stale tracks from database")
                    stale_removed = self.database.delete_stale_tracks(
                        stale, self.server_type,
                        owner_profile_id=self.owner_profile_id)

            if not artists and getattr(self, '_artists_fetch_verified', False):
                if self._can_detach_server_mappings(identity_repair_ok=identity_repair_ok):
                    self.database.clear_server_data(
                        self.server_type, owner_profile_id=self.owner_profile_id)
                else:
                    logger.warning(
                        "Skipping empty-library clear: %s scan is not trusted; keeping existing mappings",
                        self.server_type.capitalize(),
                    )

            # Phase 4: Cleanup
            self._emit_signal('phase_changed', "Deep scan: Cleaning up orphaned records...")
            try:
                cleanup_results = self.database.cleanup_orphaned_records(
                    protected_artist_ids=self._touched_artist_ids,
                    protected_album_ids=self._touched_album_ids)
                orphaned_artists = cleanup_results.get('orphaned_artists_removed', 0)
                orphaned_albums = cleanup_results.get('orphaned_albums_removed', 0)
                if orphaned_artists > 0 or orphaned_albums > 0:
                    logger.info(f"Deep scan cleanup: {orphaned_artists} orphaned artists, {orphaned_albums} orphaned albums removed")
            except Exception as e:
                logger.warning(f"Deep scan: Could not cleanup orphaned records: {e}")

            try:
                merge_results = self.database.merge_duplicate_artists()
                merged = merge_results.get('artists_merged', 0)
                if merged > 0:
                    logger.info(f"Deep scan: Merged {merged} duplicate artists")
            except Exception as e:
                logger.warning(f"Deep scan: Could not merge duplicate artists: {e}")

            # Clear media client cache
            if self.server_type in ["jellyfin", "navidrome"]:
                try:
                    self.media_client.clear_cache()
                    logger.info(f"Deep scan: Cleared {self.server_type} cache")
                except Exception as e:
                    logger.warning(f"Deep scan: Could not clear cache: {e}")

            # Store removal counts for the finished callback
            self.removed_artists = 0
            self.removed_albums = 0
            self.removed_tracks = stale_removed

            # the tools card said "last full refresh: 3 months ago" while this
            # ran every week and read the whole server (TheHomeGuy), so a
            # finished deep scan gets its own stamp, shown next to it
            if not self.should_stop:
                try:
                    from datetime import datetime as _dt_now
                    self.database.set_metadata('last_deep_scan', _dt_now.now().isoformat())
                except Exception as e:
                    logger.debug(f"Deep scan: could not stamp completion: {e}")

            # Phase 5: Emit finished signal
            logger.info(f"Deep scan completed: {self.processed_artists} artists, "
                        f"{self.processed_albums} albums, {self.processed_tracks} new tracks, "
                        f"{stale_removed} stale tracks removed")

            self._emit_finished(
                self.processed_artists,
                self.processed_albums,
                self.processed_tracks,
                self.successful_operations,
                self.failed_operations
            )

        except Exception as e:
            logger.error(f"Deep scan failed: {str(e)}")
            self._emit_signal('error', f"Deep scan failed: {str(e)}")

    def _deep_scan_process_all_artists(self, artists: List, seen_track_ids: set):
        """Process all artists sequentially for deep scan — skips existing tracks, collects seen IDs."""
        total_artists = len(artists)
        logger.info(f"Deep scan: Processing {total_artists} artists (sequential, skip-existing mode)")

        for _i, artist in enumerate(artists):
            if self.should_stop:
                break

            artist_name = getattr(artist, 'title', 'Unknown Artist')

            with self.thread_lock:
                self.processed_artists += 1
                progress_percent = (self.processed_artists / total_artists) * 100

            self._emit_signal('progress_updated',
                f"Deep scan: {artist_name}",
                self.processed_artists,
                total_artists,
                progress_percent
            )

            try:
                success, details, album_count, track_count = self._process_artist_with_content(
                    artist, skip_existing_tracks=True, seen_track_ids=seen_track_ids
                )

                with self.thread_lock:
                    if success:
                        self.successful_operations += 1
                    else:
                        self.failed_operations += 1
                    self.processed_albums += album_count
                    self.processed_tracks += track_count

                self._emit_signal('artist_processed', artist_name, success, details, album_count, track_count)

            except Exception as e:
                logger.error(f"Deep scan: Error processing artist {artist_name}: {e}")
                # never got a full look at this artist, so nothing under it is stale
                self._unverified_artist_ids.add(self._library_artist_id(getattr(artist, 'ratingKey', '')))
                with self.thread_lock:
                    self.failed_operations += 1
                self._emit_signal('artist_processed', artist_name, False, f"Error: {str(e)}", 0, 0)

    def _clear_media_cache(self, when: str) -> None:
        """Drop the media client's cached per-artist album / per-album track
        listings (jellyfin + navidrome keep them on a process-wide singleton).

        Scans that promise a full server re-read (deep scan, full refresh)
        MUST clear BEFORE fetching: the caches survive across scans, so an
        earlier incremental run leaves a pre-import view behind and a newly
        imported album silently never reaches the database — it then shows
        as MISSING even though the server has it (#torrent-album-missing)."""
        if not self._client_caches():
            return
        try:
            self.media_client.clear_cache()
            logger.info(f"Cleared {self.server_type} cache {when}")
        except Exception as e:
            logger.warning(f"Could not clear {self.server_type} cache {when}: {e}")

    def _get_all_artists(self) -> List:
        """Get all artists from media server library.

        Sets ``self._artists_fetch_verified``: True only when the server
        ANSWERED — connection up and the client call returned an actual list.
        That lets callers tell "the library is genuinely empty" (verified
        empty, e.g. after switching the library selection to an empty one)
        apart from "the fetch failed" (unverified), which must never trigger
        stale removal."""
        self._artists_fetch_verified = False
        try:
            if not self.media_client.ensure_connection():
                logger.error(f"Could not connect to {self.server_type} server — check URL, credentials, and network (Docker users: use container name or host.docker.internal instead of host IP)")
                return []

            logger.info(f"_get_all_artists: Calling media_client.get_all_artists() for {self.server_type}")
            artists = self.media_client.get_all_artists()
            logger.info(f"_get_all_artists: Received {len(artists) if artists else 0} artists from {self.server_type}")
            # Only an actual list counts as a verified answer — a client that
            # swallowed an error into None must stay untrusted. The real
            # clients additionally mark last_fetch_failed when they swallowed
            # an API failure into [] (they all do), so a failing artists
            # endpoint on a reachable server can never read as "empty library".
            self._artists_fetch_verified = (
                isinstance(artists, list)
                and not getattr(self.media_client, 'last_fetch_failed', False))
            return artists or []

        except Exception as e:
            logger.error(f"Error getting artists from {self.server_type}: {e}")
            return []
    
    def _get_artists_for_incremental_update(self) -> List:
        """Get artists that need processing for incremental update using smart early-stopping logic"""
        try:
            if not self.media_client.ensure_connection():
                logger.error(f"Could not connect to {self.server_type} server — check URL, credentials, and network (Docker users: use container name or host.docker.internal instead of host IP)")
                return []
            
            # Check for music library (Plex-specific check). Routes
            # through ``is_fully_configured`` so all-libraries mode (in
            # which ``music_library`` is None but ``_all_libraries_mode``
            # is True) counts as configured. Pre-fix this bailed out on
            # the bare music_library None check, silently aborting the
            # deep scan for any all-libraries-mode user.
            if self.server_type == "plex" and not self.media_client.is_fully_configured():
                logger.error("No music library configured in Plex")
                return []
            
            # Check if database has enough content for incremental updates (server-specific)
            try:
                # Get stats for the specific server we're updating
                # only whether there are a hundred: counting every one took
                # minutes on a large library, with the background jobs paused
                track_count = self.database.count_server_tracks_up_to(self.server_type, 100)

                if track_count < 100:  # Minimum threshold for meaningful incremental updates
                    logger.warning(f"Database has only {track_count} tracks - insufficient for incremental updates")
                    logger.info("Switching to full refresh mode (incremental updates require established database)")
                    # Switch to full refresh automatically
                    self.full_refresh = True
                    return self._get_all_artists()
                    
                logger.info("Database has an established library - proceeding with incremental update")
                
            except Exception as e:
                logger.warning(f"Could not check database state: {e} - defaulting to full refresh")
                self.full_refresh = True
                return self._get_all_artists()
            
            # Enhanced Strategy: Get both recently added AND recently updated content
            # This catches both new content and metadata corrections done on the server
            
            logger.info(f"Getting recently added and recently updated content from {self.server_type}...")
            
            # every client that reports its own progress, not only Jellyfin: the
            # standalone client walks the whole music folder here, and with
            # nobody listening a quick scan of a big library ran silent past
            # the stall watchdog (#2036)
            if hasattr(self.media_client, 'set_progress_callback'):
                self.media_client.set_progress_callback(
                    lambda msg: self._emit_signal('phase_changed', f"Incremental: {msg}"))
            if self.server_type == "jellyfin":
                pass
            elif self.server_type == "navidrome":
                # Navidrome doesn't need cache preparation for incremental updates
                logger.info("Navidrome incremental update: no caching needed")
            
            # PERFORMANCE BREAKTHROUGH: For Jellyfin, use track-based incremental (much faster)
            if self.server_type == "jellyfin":
                return self._get_artists_for_jellyfin_track_incremental_update()
            elif self.server_type == "navidrome":
                # Navidrome: simple approach - get all artists and check what's new in database
                return self._get_artists_for_navidrome_incremental_update()

            # Plex uses album-based approach (established and working)
            recent_albums = self._get_recent_albums_for_server()
            if not recent_albums:
                logger.info("No recently added albums found")
                return []
            
            # Sort albums by added date (newest first) - handle None dates properly
            try:
                def get_sort_date(album):
                    date_val = getattr(album, 'addedAt', None)
                    if date_val is None:
                        return 0  # Fallback for albums with no date
                    return date_val
                
                recent_albums.sort(key=get_sort_date, reverse=True)
                logger.info("Sorted albums by recently added date (newest first)")
            except Exception as e:
                logger.warning(f"Could not sort albums by date: {e}")
            
            # Extract artists from recent albums with early stopping logic
            artists_to_process = []
            processed_artist_ids = set()
            stopped_early = False
            
            logger.info("Checking artists from recent albums (with early stopping)...")
            
            # Debug: log the types of objects we're processing
            object_types = {}
            for item in recent_albums[:10]:  # Check first 10 items
                item_type = type(item).__name__
                object_types[item_type] = object_types.get(item_type, 0) + 1
            logger.info(f"Recent albums object types (first 10): {object_types}")
            
            if not recent_albums:
                logger.warning("No albums found to process - incremental update cannot proceed")
                return []
            
            # Improved approach: Album-level incremental update with smart stopping
            # Check entire albums at a time and use more robust stopping criteria
            albums_with_new_content = 0
            consecutive_complete_albums = 0
            processed_artist_ids = set()
            total_tracks_checked = 0
            self._other_track_ids = None  # read once, when a song asks for it
            
            for i, album in enumerate(recent_albums):
                if self.should_stop:
                    break
                
                try:
                    # Defensive check: ensure this is actually an album object
                    if not hasattr(album, 'tracks') or not hasattr(album, 'artist'):
                        logger.warning(f"Skipping invalid album object at index {i}: {type(album).__name__}")
                        continue
                    
                    album_title = getattr(album, 'title', f'Album_{i}')
                    album_has_new_tracks = False
                    missing_tracks_count = 0
                    unknown_ids = []
                    
                    # Check each individual track in this album
                    try:
                        tracks = list(album.tracks())
                        logger.debug(f"Checking {len(tracks)} tracks in album '{album_title}'")
                        
                        for track in tracks:
                            self._beat()
                            total_tracks_checked += 1
                            try:
                                # Handle both Plex (integer) and Jellyfin (string GUID) IDs
                                track_id = str(track.ratingKey)
                                track_title = getattr(track, 'title', 'Unknown Track')
                                
                                # Use server-aware track existence check
                                if hasattr(self.database, 'track_exists_by_server'):
                                    track_exists = self.database.track_exists_by_server(track_id, self.server_type)
                                else:
                                    # Fallback to generic check (works for string IDs)
                                    track_exists = self.database.track_exists(track_id)
                                
                                if not track_exists:
                                    unknown_ids.append(track_id)
                                    missing_tracks_count += 1
                                    album_has_new_tracks = True
                                    logger.debug(f"Track '{track_title}' is new - album needs processing")
                                else:
                                    logger.debug(f"Track '{track_title}' already exists")
                                    
                            except Exception as track_error:
                                logger.debug(f"Error checking individual track: {track_error}")
                                album_has_new_tracks = True  # Assume needs processing if can't check
                                missing_tracks_count += 1
                                continue
                        
                        # a song the server lists twice has one link, and the other
                        # copy is no new song: it queued its artist on every run
                        second_copies = (len(unknown_ids) == missing_tracks_count
                                         and self._are_second_copies(unknown_ids))
                        if second_copies:
                            album_has_new_tracks = False

                        # Evaluate album completion status
                        if album_has_new_tracks:
                            albums_with_new_content += 1
                            consecutive_complete_albums = 0  # Reset counter
                            logger.info(f"Album '{album_title}' has {missing_tracks_count} new tracks - needs processing")
                        else:
                            # Check if existing tracks have metadata changes (catches Plex corrections)
                            metadata_changed = self._check_for_metadata_changes(tracks)
                            if metadata_changed:
                                albums_with_new_content += 1
                                consecutive_complete_albums = 0  # Reset counter
                                logger.info(f"Album '{album_title}' has metadata changes - needs processing")
                                album_has_new_tracks = True  # Mark for artist processing
                            elif second_copies or self._named_differently(tracks):
                                # nothing to read again, and no step towards the stop
                                # either: such an album never was one. with enough of
                                # them the scan reads every album it was given, down to
                                # one from years ago that got a song (the song moves the
                                # album's updatedAt, never its addedAt). how far the
                                # scan looks is left as it was
                                consecutive_complete_albums = 0
                                logger.debug(f"Album '{album_title}' is named differently here or a second copy - nothing to read again")
                            else:
                                consecutive_complete_albums += 1
                                logger.debug(f"Album '{album_title}' is fully up-to-date (consecutive complete: {consecutive_complete_albums})")
                                
                                # Very conservative stopping criteria: 25 consecutive complete albums after metadata fixes
                                # This ensures we don't miss scattered updated content from manual corrections
                                if consecutive_complete_albums >= 25:
                                    logger.info(f"Found 25 consecutive complete albums - stopping incremental scan after checking {total_tracks_checked} tracks from {i+1} albums")
                                    stopped_early = True
                                    break
                            
                    except Exception as tracks_error:
                        logger.warning(f"Error getting tracks for album '{album_title}': {tracks_error}")
                        # Assume album needs processing if we can't check tracks
                        album_has_new_tracks = True
                        consecutive_complete_albums = 0  # Reset the correct variable
                    
                    # If album has new tracks, queue its artist for processing
                    if album_has_new_tracks:
                        try:
                            album_artist = album.artist()
                            if album_artist:
                                # Handle both Plex (integer) and Jellyfin (string GUID) artist IDs
                                artist_id = str(album_artist.ratingKey)
                                
                                # Skip if we've already queued this artist
                                if artist_id not in processed_artist_ids:
                                    processed_artist_ids.add(artist_id)
                                    artists_to_process.append(album_artist)
                                    logger.info(f"Added artist '{album_artist.title}' for processing (from album '{album_title}' with new tracks)")
                        except Exception as artist_error:
                            logger.warning(f"Error getting artist for album '{album_title}': {artist_error}")
                
                except Exception as e:
                    logger.warning(f"Error processing album at index {i} (type: {type(album).__name__}): {e}")
                    # Reset consecutive count on error to be safe
                    consecutive_complete_albums = 0
                    continue
            
            result_msg = f"Smart incremental scan result: {len(artists_to_process)} artists to process from {albums_with_new_content} albums with new content"
            if stopped_early:
                result_msg += " (stopped early after finding 25 consecutive complete albums)"
            else:
                result_msg += f" (checked all {total_tracks_checked} tracks from {len(recent_albums)} recent albums)"
            
            logger.info(f"Incremental scan stats: {len(recent_albums)} recent albums examined, {albums_with_new_content} needed processing")
            
            logger.info(result_msg)
            return artists_to_process
            
        except Exception as e:
            logger.error(f"Error in smart incremental update: {e}")
            # Fallback to empty list - user can try full refresh
            return []

    def _get_artists_for_navidrome_incremental_update(self) -> List:
        """Get artists for Navidrome incremental update using smart early-stopping logic like Plex/Jellyfin"""
        try:
            logger.info("Navidrome incremental: Getting recent albums and checking for new content...")

            # Get recent albums from Navidrome (use the generic method that calls Navidrome-specific logic)
            recent_albums = self._get_recent_albums_for_server()
            if not recent_albums:
                logger.info("No recent albums found - checking the album census")
                return self._navidrome_census_artists(set())

            logger.info(f"Found {len(recent_albums)} recent albums to check")

            # Sort albums by added date (newest first) - handle None dates properly
            try:
                def get_sort_date(album):
                    date_val = getattr(album, 'addedAt', None)
                    if date_val is None:
                        return 0  # Fallback for albums with no date
                    return date_val

                recent_albums.sort(key=get_sort_date, reverse=True)
                logger.info("Sorted albums by recently added date (newest first)")
            except Exception as e:
                logger.warning(f"Could not sort albums by date: {e}")

            # Extract artists from recent albums with early stopping logic (same as Plex/Jellyfin)
            artists_to_process = []
            processed_artist_ids = set()
            consecutive_complete_albums = 0
            total_tracks_checked = 0
            stuck = _StuckAlbums(self.database, self.server_type, getattr(self, 'owner_profile_id', None))

            logger.info("Checking artists from recent albums (with early stopping)...")

            for i, album in enumerate(recent_albums):
                if self.should_stop:
                    break

                try:
                    # Ensure this is actually an album object
                    if not hasattr(album, 'tracks'):
                        logger.warning(f"Skipping invalid album object at index {i}: {type(album).__name__}")
                        continue

                    album_title = getattr(album, 'title', f'Album_{i}')
                    album_has_new_tracks = False

                    # Check if album's tracks are already in database
                    try:
                        album_tracks = album.tracks()
                        total_tracks_checked += len(album_tracks)

                        for track in album_tracks:
                            self._beat()
                            if not self.database.track_exists_by_server(track.ratingKey, self.server_type):
                                album_has_new_tracks = True
                                break
                        # an album whose songs a scan already took and still
                        # left unmapped (files the catalogue never imported,
                        # a copy of another album's files) counts as complete
                        # until it changes: it queued its artist on every run
                        if album_has_new_tracks and stuck.still_stuck(album, album_tracks):
                            album_has_new_tracks = False
                        if album_has_new_tracks:
                            consecutive_complete_albums = 0  # Reset counter

                        # If no new tracks found, increment consecutive complete counter
                        if not album_has_new_tracks:
                            consecutive_complete_albums += 1
                            logger.debug(f"Album '{album_title}' is up-to-date (consecutive: {consecutive_complete_albums})")

                            # Early stopping after 25 consecutive complete albums (same as Plex/Jellyfin)
                            if consecutive_complete_albums >= 25:
                                logger.info(f"Found 25 consecutive complete albums - stopping incremental scan after checking {total_tracks_checked} tracks from {i+1} albums")
                                break

                    except Exception as tracks_error:
                        logger.warning(f"Error getting tracks for album '{album_title}': {tracks_error}")
                        # Assume album needs processing if we can't check tracks
                        album_has_new_tracks = True
                        consecutive_complete_albums = 0

                    # If album has new tracks, queue its artist for processing
                    if album_has_new_tracks:
                        try:
                            album_artist = album.artist()
                            if album_artist:
                                artist_id = str(album_artist.ratingKey)

                                # Skip if we've already queued this artist
                                if artist_id not in processed_artist_ids:
                                    processed_artist_ids.add(artist_id)
                                    artists_to_process.append(album_artist)
                                    logger.info(f"Added artist '{album_artist.title}' for processing (from album '{album_title}' with new tracks)")
                        except Exception as artist_error:
                            logger.warning(f"Error getting artist for album '{album_title}': {artist_error}")

                except Exception as e:
                    logger.warning(f"Error processing album at index {i}: {e}")
                    consecutive_complete_albums = 0  # Reset on error
                    continue

            stuck.save()
            artists_to_process.extend(self._navidrome_census_artists(processed_artist_ids))
            logger.info(f"Navidrome incremental complete: {len(artists_to_process)} artists need processing (checked {total_tracks_checked} tracks from {len(recent_albums)} recent albums)")
            return artists_to_process

        except Exception as e:
            logger.error(f"Error in Navidrome incremental update: {e}")
            return []
    
    def _navidrome_census_artists(self, already: set) -> List:
        """artists of the albums the newest-first pass can't see: ones we don't
        hold at all, or hold fewer songs of than Navidrome lists (see
        core/library/navidrome_census.py). never raises; a census that can't be
        read just leaves this run to the newest-first pass."""
        census_fn = getattr(self.media_client, 'get_album_census', None)
        if not callable(census_fn):
            return []
        try:
            # the whole album list is one request per 500 albums: on a
            # 250k-album library, up to two hours of Navidrome at full CPU,
            # and it ran on every hourly and post-import update. Once per
            # CENSUS_INTERVAL_SECONDS is enough to catch what the
            # newest-first pass can't see
            owner = f':{self.owner_profile_id}' if self.owner_profile_id else ''
            at_key = 'navidrome_census_at' + owner
            try:
                last = float(self.database.get_metadata(at_key) or 0)
            except (TypeError, ValueError):
                last = 0.0
            if time.time() - last < CENSUS_INTERVAL_SECONDS:
                logger.info("Navidrome census: read %.1f h ago, next one after %.0f h",
                            (time.time() - last) / 3600, CENSUS_INTERVAL_SECONDS / 3600)
                return []

            def _page(count):
                self._beat()
                if count % 10000 == 0:
                    self._emit_signal('phase_changed', f"Navidrome census: {count} albums read")
            # the census only reads Navidrome (one to three hours on a
            # 250k-album library): the repair and loudness workers the
            # update paused for its database writes run meanwhile
            released = self._lend_scan_hold()
            try:
                try:
                    census = census_fn(should_stop=lambda: self.should_stop, on_page=_page)
                except TypeError:  # a client without the hooks
                    census = census_fn()
            finally:
                if released:
                    self._take_back_scan_hold()
            if census is None:
                logger.info("Navidrome census: album list unreadable or stopped this run, skipping")
                return []
            self.database.set_metadata(at_key, str(time.time()))
            from core.library.navidrome_census import albums_to_sync
            key = 'navidrome_census_tried' + (f':{self.owner_profile_id}' if self.owner_profile_id else '')
            try:
                tried = json.loads(self.database.get_metadata(key) or '{}')
            except (TypeError, ValueError):
                tried = {}
            held = self.database.album_track_counts(self.server_type)
            picked, record = albums_to_sync(census, held, tried)
            self.database.set_metadata(key, json.dumps(record))
            artists = []
            for raw in picked:
                aid = str(raw.get('artistId') or '')
                if not aid or aid in already:
                    continue
                artist = self.media_client.get_artist_by_id(aid)
                if artist:
                    already.add(aid)
                    artists.append(artist)
            if picked:
                logger.info(f"Navidrome census: {len(picked)} album(s) of {len(census)} not fully in the "
                            f"database, {len(artists)} artist(s) to re-read")
            return artists
        except Exception as e:
            logger.warning(f"Navidrome census failed: {e}")
            return []

    def _get_artists_for_jellyfin_track_incremental_update(self) -> List:
        """FAST Jellyfin incremental update using recent tracks directly (no caching needed)"""
        try:
            logger.info("FAST Jellyfin incremental: getting recent tracks directly...")
            
            # Get recent tracks directly from Jellyfin
            all_recent_tracks = self.media_client.get_recently_added_tracks(5000)
            logger.info(f"Found {len(all_recent_tracks)} recently added tracks to check")

            # Check which tracks are actually new (FAST - database lookups only)
            new_tracks = []
            consecutive_existing_tracks = 0
            processed_artists = set()
            
            for i, track in enumerate(all_recent_tracks):
                try:
                    track_id = str(track.ratingKey)
                    
                    # Check if track exists in database
                    if hasattr(self.database, 'track_exists_by_server'):
                        track_exists = self.database.track_exists_by_server(track_id, self.server_type)
                    else:
                        track_exists = self.database.track_exists(track_id)
                    
                    if not track_exists:
                        new_tracks.append(track)
                        consecutive_existing_tracks = 0  # Reset counter
                        logger.debug(f"New track: {track.title}")
                    else:
                        consecutive_existing_tracks += 1
                        logger.debug(f"Track exists: {track.title}")
                    
                    # Early stopping: if we find 100 consecutive existing tracks, we're done
                    if consecutive_existing_tracks >= 100:
                        logger.info(f"Found 100 consecutive existing tracks - stopping after checking {i+1} tracks")
                        break
                        
                except Exception as e:
                    logger.debug(f"Error checking track {getattr(track, 'title', 'Unknown')}: {e}")
                    continue
            
            logger.info(f"Found {len(new_tracks)} genuinely new tracks (early stopped after {consecutive_existing_tracks} consecutive existing)")

            # what was renamed or moved keeps its old date and is never among
            # the recently added ones. no early stop here: these come in no
            # order, so a hundred known songs say nothing about the next one
            new_tracks.extend(self._changed_jellyfin_tracks({str(t.ratingKey) for t in new_tracks}))
            
            if not new_tracks:
                logger.info("All recent tracks already exist - database is up to date")
                self._changed_songs_done()
                return []
            
            # Store new tracks for direct processing (avoid slow artist->album->track lookups)
            self._jellyfin_new_tracks = new_tracks
            
            # Extract unique artists from new tracks (FAST - no additional API calls needed)
            artists_to_process = []
            for track in new_tracks:
                self._beat()
                try:
                    # Track already has artist info from the API call
                    track_artist = track.artist()  # This will make an API call, but only for new tracks
                    if track_artist:
                        artist_id = str(track_artist.ratingKey)
                        if artist_id not in processed_artists:
                            processed_artists.add(artist_id) 
                            artists_to_process.append(track_artist)
                            logger.info(f"Added artist '{track_artist.title}' (from new track '{track.title}')")
                except Exception as e:
                    logger.debug(f"Error getting artist for track {getattr(track, 'title', 'Unknown')}: {e}")
                    continue
            
            logger.info(f"FAST incremental complete: {len(artists_to_process)} artists need processing (from {len(new_tracks)} new tracks)")
            return artists_to_process
            
        except Exception as e:
            logger.error(f"Error in fast Jellyfin incremental update: {e}")
            return []
    
    def _changed_jellyfin_tracks(self, already) -> List:
        """the songs Jellyfin saved since the last quick update whose id the
        library doesn't know (see _ChangedSongs)"""
        self._changed_songs = None
        listing = getattr(self.media_client, 'get_track_ids_saved_since', None)
        if not callable(listing):
            return []

        def _page(count):
            self._beat()
            return not self.should_stop

        try:
            state = _ChangedSongs(self.database, self.server_type,
                                  getattr(self.media_client, 'music_library_id', None),
                                  self.owner_profile_id)
            if state.since is None and not state.after:
                self._emit_signal('phase_changed', "Looking for songs Jellyfin has under a new id (the whole library, this once)...")
            ids = listing(state.since_date(), on_page=_page)
            if ids is None:
                logger.info("Jellyfin gave no list of changed songs, the next update asks again")
                return []
            batch = state.take(self.database.server_track_ids_not_held(ids, self.server_type))
            tracks = self.media_client.get_tracks_by_ids(
                [i for i in batch if i not in already], on_page=_page) if batch else []
            if tracks is None:
                logger.info("Jellyfin didn't hand over the changed songs, the next update asks again")
                return []
            self._changed_songs = state
            if tracks:
                logger.info(f"Found {len(tracks)} changed songs the library doesn't know under their id")
            return tracks
        except Exception as e:
            logger.warning(f"Could not follow Jellyfin's changed songs: {e}")
            return []

    def _changed_songs_done(self) -> None:
        """the changed songs were worked through: the next update starts there"""
        state = getattr(self, '_changed_songs', None)
        self._changed_songs = None
        if state is None or self.should_stop:
            return
        try:
            state.save()
        except Exception as e:
            logger.debug("changed songs state not saved: %s", e)

    def _process_jellyfin_new_tracks_directly(self, artists_to_process):
        """Process new Jellyfin tracks directly without slow artist->album->track lookups"""
        try:
            new_tracks = getattr(self, '_jellyfin_new_tracks', [])
            if not new_tracks:
                logger.warning("No new tracks to process directly")
                return
                
            logger.info(f"FAST PROCESSING: Directly processing {len(new_tracks)} new tracks...")
            
            # Group tracks by album and artist for efficient processing
            tracks_by_album = {}
            albums_by_artist = {}
            
            for track in new_tracks:
                self._beat()
                try:
                    # Track already has album and artist IDs from API response
                    album_id = str(track._album_id) if track._album_id else "unknown"
                    artist_id = str(track._artist_ids[0]) if track._artist_ids else "unknown"
                    
                    if album_id not in tracks_by_album:
                        tracks_by_album[album_id] = []
                    tracks_by_album[album_id].append(track)
                    
                    if artist_id not in albums_by_artist:
                        albums_by_artist[artist_id] = set()
                    albums_by_artist[artist_id].add(album_id)
                    
                except Exception as e:
                    logger.debug(f"Error grouping track {getattr(track, 'title', 'Unknown')}: {e}")
                    continue
            
            total_processed_tracks = 0
            total_processed_albums = 0
            total_processed_artists = 0
            # an album comes up once for every artist on it. a song that was
            # recognised under one of them is not asked about again
            recognised = set()

            # Process each artist
            for artist in artists_to_process:
                if self.should_stop:
                    break
                    
                try:
                    artist_id = str(artist.ratingKey)
                    artist_name = getattr(artist, 'title', 'Unknown Artist')
                    
                    # Insert/update the artist
                    artist_success = self.database.insert_or_update_media_artist(artist, server_source=self.server_type)
                    if artist_success:
                        total_processed_artists += 1
                        self._touched_artist_ids.add(self._library_artist_id(artist_id))
                    
                    # Process albums for this artist  
                    artist_album_ids = albums_by_artist.get(artist_id, set())
                    for album_id in artist_album_ids:
                        if self.should_stop:
                            break
                            
                        try:
                            # Get album from the first track (they all have the same album)
                            album_tracks = tracks_by_album[album_id]
                            if album_tracks:
                                album = album_tracks[0].album()  # Get album object
                                if album:
                                    # Insert/update album
                                    album_success = self.database.insert_or_update_media_album(album, artist_id, server_source=self.server_type)
                                    if album_success:
                                        total_processed_albums += 1
                                        self._touched_album_ids.add(str(album_id))
                                    
                                    # Process all tracks in this album
                                    new_here = False
                                    for track in album_tracks:
                                        self._beat()
                                        if self.should_stop:
                                            break
                                        if str(track.ratingKey) in recognised:
                                            continue
                                        if self._is_trashed(track):
                                            self._trashed_skipped += 1
                                            continue

                                        try:
                                            self._seen_track_ids.add(str(track.ratingKey))
                                            track_success = self.database.insert_or_update_media_track(track, album_id, artist_id, server_source=self.server_type)
                                            if track_success:
                                                recognised.add(str(track.ratingKey))
                                                total_processed_tracks += 1
                                                # Newly MAPPED, not newly created: the row the
                                                # library just connected to the server. The
                                                # post-scan reconcile reads exactly these.
                                                if track_success == 'inserted':
                                                    self._new_track_ids.add(str(track.ratingKey))
                                                    new_here = True
                                                logger.debug(f"Processed new track: {track.title}")
                                        except Exception as e:
                                            logger.warning(f"Failed to process track '{getattr(track, 'title', 'Unknown')}': {e}")
                                    if new_here and not album_success and self._album_after_its_songs(
                                            album, artist, artist_known=artist_success):
                                        artist_success = True
                                        total_processed_albums += 1
                        except Exception as e:
                            logger.warning(f"Failed to process album {album_id}: {e}")
                    
                    # Emit progress for this artist
                    artist_albums = len(artist_album_ids)
                    artist_tracks = sum(len(tracks_by_album[aid]) for aid in artist_album_ids if aid in tracks_by_album)
                    self._emit_signal('artist_processed', artist_name, True, f"Processed {artist_albums} albums, {artist_tracks} tracks", artist_albums, artist_tracks)
                    
                except Exception as e:
                    logger.error(f"Error processing artist '{getattr(artist, 'title', 'Unknown')}': {e}")
                    self._emit_signal('artist_processed', getattr(artist, 'title', 'Unknown'), False, f"Error: {str(e)}", 0, 0)
            
            # Update totals
            with self.thread_lock:
                self.processed_artists += total_processed_artists
                self.processed_albums += total_processed_albums  
                self.processed_tracks += total_processed_tracks
                self.successful_operations += total_processed_artists  # Count successful artists
                
            logger.info(f"FAST PROCESSING COMPLETE: {total_processed_artists} artists, {total_processed_albums} albums, {total_processed_tracks} tracks")
            self._changed_songs_done()
            
            # Clean up
            delattr(self, '_jellyfin_new_tracks')
            
        except Exception as e:
            logger.error(f"Error in fast Jellyfin track processing: {e}")
    
    def _check_for_metadata_changes(self, media_tracks) -> bool:
        """Whether the server renamed any of these tracks since the last scan.

        The library keeps its own names, so a song the two spell differently
        differs forever: compared with the library, it was a change every hour
        and its artist was read again each time. What the server said when the
        song was last read is kept (``seen_names``); only a song without that
        is compared with the library, once."""
        from core.library2.media_server_sync import seen_names
        try:
            if not self.database or not media_tracks:
                return False
            
            changes_detected = 0
            for track in media_tracks:
                self._beat()
                try:
                    # Handle both Plex (integer) and Jellyfin (string GUID) IDs
                    track_id = str(track.ratingKey)
                    
                    # Get current data from database
                    db_track = self.database.get_track_by_server_id(track_id, self.server_type)
                    if not db_track:
                        continue  # Track doesn't exist in DB, not a metadata change
                    
                    now = seen_names(track)
                    if now is None:
                        continue
                    current_title, current_artist, current_album = json.loads(now)
                    seen = self.database.get_seen_track_names(track_id, self.server_type)
                    # the server names the album's artist, or the song's own credit
                    if (seen != now if seen is not None else
                            db_track.title != current_title
                            or current_artist not in (db_track.album_artist, db_track.artist_name)
                            or db_track.album_title != current_album):
                        logger.debug(
                            "Metadata change detected for track %s: title=%r→%r artist=%r→%r album=%r→%r",
                            track_id,
                            db_track.title,
                            current_title,
                            db_track.artist_name,
                            current_artist,
                            db_track.album_title,
                            current_album,
                        )
                        changes_detected += 1
                        
                except Exception as e:
                    logger.debug(f"Error checking metadata for track: {e}")
                    continue
            
            if changes_detected > 0:
                logger.info(f"Found {changes_detected} tracks with metadata changes")
                return True
                
            return False
            
        except Exception as e:
            logger.debug(f"Error checking for metadata changes: {e}")
            return False  # Assume no changes if we can't check
    
    def _named_differently(self, media_tracks) -> bool:
        """Whether the server names any of these tracks differently than the
        library does: the comparison that used to mean "changed". It queues
        nothing any more. Its other effect is kept: such an album is no step
        towards the stop at 25 albums with nothing new."""
        from core.library2.media_server_sync import seen_names
        for track in media_tracks or ():
            self._beat()
            try:
                db_track = self.database.get_track_by_server_id(str(track.ratingKey), self.server_type)
                now = seen_names(track)
                if db_track and now and [db_track.title, db_track.artist_name, db_track.album_title] != json.loads(now):
                    return True
            except Exception as e:
                logger.debug(f"Error comparing names for track: {e}")
        return False

    def _are_second_copies(self, track_ids) -> bool:
        """Whether each of these ids, linked to no song, is one a song had
        before, and the id it is linked by now is still on the server. If that
        one is gone, or the server can't say, the song counts as new: reading
        its artist moves the link to the copy that is left."""
        known_ids = getattr(self.media_client, '_known_ids', None)
        if not track_ids or not callable(known_ids):
            return False
        try:
            if self._other_track_ids is None:
                self._other_track_ids = self.database.get_other_track_ids(self.server_type)
            linked = {self._other_track_ids.get(i) for i in track_ids}
            if None in linked:
                return False
            there = known_ids(linked)
            return there is not None and linked <= there
        except Exception as e:
            logger.debug(f"Could not check for second copies: {e}")
            return False

    def _library_artist_id(self, artist_id):
        # Library v2 stores the server's native id: an own library's rows are
        # told apart by the mapping's server library (media_server_sync.
        # scan_library_id), not by a prefix. Prefixed, the deep-scan fences
        # and the removal diff never matched a stored id.
        from core.library_scope import native_jellyfin_artist_id
        return native_jellyfin_artist_id(artist_id)

    def _clear_phantom_artist_thumbs(self):
        """null the server-built photo url of every artist the server says has
        no image. non-fatal, and a client that can't answer is left alone."""
        getter = getattr(self.media_client, 'get_artist_ids_without_image', None)
        if not callable(getter):
            return
        try:
            without_image = getter()
            if not without_image:
                return
            cleared = self.database.clear_phantom_artist_thumbs(
                {self._library_artist_id(i) for i in without_image}, self.server_type)
            if cleared:
                logger.info(f"Cleared {cleared} phantom artist photo urls "
                            f"({self.server_type} has no image for them)")
        except Exception as e:
            logger.warning(f"Phantom artist photo sweep failed (non-fatal): {e}")

    def _detect_and_remove_stale_content(self):
        """Detect and remove content that was deleted from the media server.

        Compares the set of artist/album IDs in the database against what the
        media server currently reports. Any IDs in the database but NOT on the
        server are considered removed and are deleted.

        Includes safety checks to prevent accidental mass deletion if the server
        returns suspiciously few results.
        """
        self._emit_signal('phase_changed', "Checking for removed content...")

        # Check that the media client supports removal detection
        if not hasattr(self.media_client, 'get_all_artist_ids') or not hasattr(self.media_client, 'get_all_album_ids'):
            logger.info(f"Removal detection not supported for {self.server_type} — skipping")
            return None
        if not self._can_detach_server_mappings():
            return None

        # Fetch current IDs from the media server. The flag is deliberately
        # primed to failure before EACH call: clients that do not implement the
        # verification contract therefore remain conservative, while a client
        # that explicitly clears it may prove a genuinely empty catalogue.
        logger.info(f"Removal detection: fetching current IDs from {self.server_type}...")
        self._emit_signal('phase_changed', f"Fetching artist catalog from {self.server_type}...")
        self.media_client.last_fetch_failed = True
        server_artist_ids = self.media_client.get_all_artist_ids()
        artists_verified = not getattr(self.media_client, 'last_fetch_failed', True)
        self._emit_signal('phase_changed', f"Fetching album catalog from {self.server_type}...")
        self.media_client.last_fetch_failed = True
        server_album_ids = self.media_client.get_all_album_ids()
        albums_verified = not getattr(self.media_client, 'last_fetch_failed', True)

        # Both empty is destructive only when BOTH independent reads vouched
        # for that answer. An unverified empty is still treated as an outage.
        if not server_artist_ids and not server_album_ids:
            if not (artists_verified and albums_verified):
                logger.warning(
                    "SAFETY: Server returned zero artists AND zero albums, "
                    "unverified (artists_verified=%s albums_verified=%s) — "
                    "skipping removal detection",
                    artists_verified, albums_verified,
                )
                return None
            logger.info(
                "Removal detection: %s verified EMPTY — removing stale mappings",
                self.server_type,
            )

        # Get current DB counts for safety threshold
        try:
            db_stats = self.database.get_statistics_for_server(self.server_type, owner_profile_id=self.owner_profile_id)
            db_artist_count = db_stats.get('artists', 0)
            db_album_count = db_stats.get('albums', 0)
        except Exception:
            db_artist_count = 0
            db_album_count = 0

        # A verified empty may be checked; an unverified empty may not.
        check_artists = bool(server_artist_ids) or artists_verified
        check_albums = bool(server_album_ids) or albums_verified

        # Exempt only a whole, internally consistent verified-empty library
        # from the mass-shrink threshold. "No artists but some albums" is a
        # partial read, not a possible catalogue state.
        library_verified_empty = (
            artists_verified and albums_verified
            and not server_artist_ids and not server_album_ids
        )

        if check_artists and db_artist_count > 100 and not library_verified_empty:
            if len(server_artist_ids) < db_artist_count * 0.5:
                logger.warning(
                    f"SAFETY: Server reported {len(server_artist_ids)} artists but "
                    f"database has {db_artist_count} — skipping artist removal check")
                check_artists = False

        if check_albums and db_album_count > 100 and not library_verified_empty:
            if len(server_album_ids) < db_album_count * 0.5:
                logger.warning(
                    f"SAFETY: Server reported {len(server_album_ids)} albums but "
                    f"database has {db_album_count} — skipping album removal check")
                check_albums = False

        if not check_artists and not check_albums:
            logger.warning("SAFETY: Both artist and album checks disabled — "
                          "skipping removal detection")
            return None

        # Get stored IDs from database
        self._emit_signal('phase_changed', f"Comparing local database with {self.server_type}...")
        db_artist_ids = self.database.get_all_artist_ids_for_server(self.server_type, owner_profile_id=self.owner_profile_id) if check_artists else set()
        db_album_ids = self.database.get_all_album_ids_for_server(self.server_type, owner_profile_id=self.owner_profile_id) if check_albums else set()

        # Compute removal sets (only for types we have valid server data for)
        server_artist_ids = {self._library_artist_id(i) for i in server_artist_ids}
        removed_artist_ids = (db_artist_ids - server_artist_ids - self._seen_credit_artist_ids) if check_artists else set()
        removed_album_ids = (db_album_ids - server_album_ids) if check_albums else set()

        # Filter out albums that will already be cascade-deleted with their artist
        if removed_artist_ids and removed_album_ids:
            try:
                with self.database._get_connection() as conn:
                    cursor = conn.cursor()
                    artist_list = list(removed_artist_ids)
                    cascade_album_ids = set()
                    batch_size = 500
                    for i in range(0, len(artist_list), batch_size):
                        batch = artist_list[i:i + batch_size]
                        placeholders = ','.join('?' * len(batch))
                        # Both sets hold the SERVER's own ids, so the walk
                        # goes artist server_id -> catalogue row -> its albums
                        # -> their server ids.
                        cursor.execute(
                            f"SELECT am.server_id FROM lib2_media_server_mappings am "
                            f"JOIN lib2_albums al ON al.id=am.entity_id "
                            f"JOIN lib2_media_server_mappings arm "
                            f" ON arm.entity_type='artist' "
                            f"AND arm.entity_id=al.primary_artist_id "
                            f"AND arm.server_source=am.server_source "
                            f"WHERE am.entity_type='album' AND am.server_source=? "
                            f"AND arm.server_id IN ({placeholders})",
                            [self.server_type, *batch])
                        cascade_album_ids.update(row[0] for row in cursor.fetchall())
                    removed_album_ids -= cascade_album_ids
            except Exception as e:
                logger.debug("cascade album cleanup optimization: %s", e)

        if not removed_artist_ids and not removed_album_ids:
            logger.info("Removal detection: no stale content found")
            self._emit_signal('phase_changed', "No removed content detected")
            return {'artists_removed': 0, 'albums_removed': 0, 'tracks_removed': 0}

        logger.info(f"Removal detection: found {len(removed_artist_ids)} removed artists, "
                    f"{len(removed_album_ids)} removed albums")

        self._emit_signal('phase_changed',
                         f"Removing {len(removed_artist_ids)} artists, "
                         f"{len(removed_album_ids)} albums no longer on server...")

        if not self._can_detach_server_mappings():
            return None
        results = self.database.delete_removed_content(
            removed_artist_ids, removed_album_ids, self.server_type,
            owner_profile_id=self.owner_profile_id,
            # an album the server still lists survives its old artist's removal
            keep_album_ids=server_album_ids if check_albums else ())

        self._removal_results = results
        return results

    def _get_recent_albums_for_server(self) -> List:
        """Get recently added albums using server-specific methods"""
        try:
            if self.server_type == "plex":
                return self._get_recent_albums_plex()
            elif self.server_type == "jellyfin":
                return self._get_recent_albums_jellyfin()
            elif self.server_type == "navidrome":
                return self._get_recent_albums_navidrome()
            elif callable(getattr(self.media_client, 'get_recently_added_albums', None)):
                # music assistant and any later server: the contract method.
                # "unknown server type" made its quick scan find nothing (#2111)
                return self.media_client.get_recently_added_albums(400)
            else:
                logger.error(f"Unknown server type: {self.server_type}")
                return []
        except Exception as e:
            logger.error(f"Error getting recent albums for {self.server_type}: {e}")
            return []
    
    def _get_recent_albums_plex(self) -> List:
        """Get recently added and updated albums from Plex.

        Routes through ``PlexClient.get_recently_added_albums`` and
        ``get_recently_updated_albums`` so the all-libraries mode union
        works (pre-fix this reached ``self.media_client.music_library.X``
        directly which crashed when music_library is None in all-
        libraries mode).
        """
        all_recent_content = []

        try:
            # Get recently added albums (up to 400 to catch more recent content)
            recently_added = self.media_client.get_recently_added_albums(maxresults=400, libtype='album')
            if recently_added:
                all_recent_content.extend(recently_added)
                logger.info(f"Found {len(recently_added)} recently added albums")
            else:
                # Fallback to mixed-type recents.
                recently_added = self.media_client.get_recently_added_albums(maxresults=400, libtype=None)
                all_recent_content.extend(recently_added or [])
                logger.info(f"Found {len(recently_added or [])} recently added items (mixed types)")

            # Get recently updated albums (catches metadata corrections)
            try:
                recently_updated = self.media_client.get_recently_updated_albums(limit=400)
                # Remove duplicates (items that are both recently added and updated)
                added_keys = {getattr(item, 'ratingKey', None) for item in all_recent_content}
                unique_updated = [item for item in recently_updated if getattr(item, 'ratingKey', None) not in added_keys]
                all_recent_content.extend(unique_updated)
                logger.info(f"Found {len(unique_updated)} additional recently updated albums (after deduplication)")
            except Exception as e:
                logger.warning(f"Could not get recently updated content: {e}")
            
            # Filter to only get Album objects and convert Artist objects to their albums
            recent_albums = []
            artist_count = 0
            album_count = 0
            
            for item in all_recent_content:
                try:
                    if hasattr(item, 'tracks') and hasattr(item, 'artist'):
                        # This is an Album - add directly
                        recent_albums.append(item)
                        album_count += 1
                    elif hasattr(item, 'albums'):
                        # This is an Artist - get their albums
                        try:
                            artist_albums = list(item.albums())
                            if artist_albums:
                                recent_albums.extend(artist_albums)
                                artist_count += 1
                        except Exception as albums_error:
                            logger.warning(f"Error getting albums from artist '{getattr(item, 'title', 'Unknown')}': {albums_error}")
                except Exception as e:
                    logger.warning(f"Error processing recently added item: {e}")
                    continue
            
            logger.info(f"Processed {artist_count} artists → albums, {album_count} direct albums")
            return recent_albums
            
        except Exception as e:
            logger.error(f"Error getting recent Plex albums: {e}")
            return []
    
    def _get_recent_albums_jellyfin(self) -> List:
        """Get recently added and updated albums from Jellyfin"""
        try:
            all_recent_albums = []
            
            # Get recently added albums
            recently_added = self.media_client.get_recently_added_albums(400)
            all_recent_albums.extend(recently_added)
            logger.info(f"Found {len(recently_added)} recently added albums")
            
            # Get recently updated albums
            recently_updated = self.media_client.get_recently_updated_albums(400)
            # Remove duplicates
            added_ids = {album.ratingKey for album in all_recent_albums}
            unique_updated = [album for album in recently_updated if album.ratingKey not in added_ids]
            all_recent_albums.extend(unique_updated)
            logger.info(f"Found {len(unique_updated)} additional recently updated albums (after deduplication)")
            
            return all_recent_albums
            
        except Exception as e:
            logger.error(f"Error getting recent Jellyfin albums: {e}")
            return []

    def _get_recent_albums_navidrome(self) -> List:
        """Get recently added albums from Navidrome using getAlbumList2 API"""
        try:
            logger.info("Getting recent albums from Navidrome...")
            recent_albums = self.media_client.get_recently_added_albums(400)
            logger.info(f"Found {len(recent_albums)} recently added albums from Navidrome")
            return recent_albums
        except Exception as e:
            logger.error(f"Error getting recent Navidrome albums: {e}")
            return []

    def _process_all_artists(self, artists: List):
        """Process all artists and their albums/tracks using thread pool"""
        total_artists = len(artists)
        logger.info(f"Processing {total_artists} artists with progress tracking")
        
        def process_single_artist(artist):
            """Process a single artist and return results"""
            if self.should_stop:
                return None
            
            try:
                artist_name = getattr(artist, 'title', 'Unknown Artist')
                
                # Update progress
                with self.thread_lock:
                    self.processed_artists += 1
                    progress_percent = (self.processed_artists / total_artists) * 100
                
                self._emit_signal('progress_updated',
                    f"Processing {artist_name}",
                    self.processed_artists,
                    total_artists,
                    progress_percent
                )
                logger.debug(f"Progress: {self.processed_artists}/{total_artists} ({progress_percent:.1f}%) - {artist_name}")
                
                # Process the artist
                success, details, album_count, track_count = self._process_artist_with_content(artist)
                
                # Track statistics
                with self.thread_lock:
                    if success:
                        self.successful_operations += 1
                    else:
                        self.failed_operations += 1
                    
                    self.processed_albums += album_count
                    self.processed_tracks += track_count
                
                return (artist_name, success, details, album_count, track_count)
                
            except Exception as e:
                logger.error(f"Error processing artist {getattr(artist, 'title', 'Unknown')}: {e}")
                return (getattr(artist, 'title', 'Unknown'), False, f"Error: {str(e)}", 0, 0)
        
        # Process artists sequentially when requested (the web server uses this path).
        if self.force_sequential:
            # Sequential processing for web server mode
            for _i, artist in enumerate(artists):
                if self.should_stop:
                    break

                result = process_single_artist(artist)
                if result is None:  # Task was cancelled
                    continue

                artist_name, success, details, album_count, track_count = result

                # Emit progress signal
                self._emit_signal('artist_processed', artist_name, success, details, album_count, track_count)
        else:
            # Parallel processing for local/manual runs
            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                # Submit all tasks
                future_to_artist = {executor.submit(process_single_artist, artist): artist
                                  for artist in artists}

                # Process completed tasks as they finish
                for future in as_completed(future_to_artist):
                    if self.should_stop:
                        break

                    result = future.result()
                    if result is None:  # Task was cancelled
                        continue

                    artist_name, success, details, album_count, track_count = result

                    # Emit progress signal
                    self._emit_signal('artist_processed', artist_name, success, details, album_count, track_count)
    
    def _album_after_its_songs(self, album, artist, *, artist_known: bool) -> bool:
        """an album the library only just got from its songs, asked about again.
        before them there was no row for it, so what the server says about the
        album (its year above all) waited for the next scan (#3099)"""
        artist_id = str(artist.ratingKey)
        if not artist_known and self.database.insert_or_update_media_artist(
                artist, server_source=self.server_type):
            self._touched_artist_ids.add(self._library_artist_id(artist_id))
        if not self.database.insert_or_update_media_album(album, artist_id, server_source=self.server_type):
            return False
        self._touched_album_ids.add(str(album.ratingKey))
        return True

    def _process_artist_with_content(self, media_artist, skip_existing_tracks=False, seen_track_ids=None) -> tuple[bool, str, int, int]:
        """Process an artist and all their albums and tracks with optimized API usage.

        Args:
            skip_existing_tracks: If True, skip tracks already in the DB (deep scan mode)
            seen_track_ids: If provided, collect all server track IDs into this set (deep scan mode)
        """
        try:
            artist_name = getattr(media_artist, 'title', 'Unknown Artist')

            # 1. Insert/update the artist using server-agnostic method
            artist_id = str(media_artist.ratingKey)
            artist_success = self.database.insert_or_update_media_artist(media_artist, server_source=self.server_type)
            if artist_success:
                self._touched_artist_ids.add(self._library_artist_id(artist_id))
            # An unmapped artist/edition does not make its imported files
            # unknown. Inspect the tracks so exact file/recording evidence can
            # reconnect them without creating catalogue rows.

            # 2. Get all albums for this artist (cached from aggressive pre-population)
            try:
                albums = verified_listing(media_artist, 'albums')
            except ListingUnavailable as e:
                logger.warning(f"Could not get albums for artist '{artist_name}': {e}")
                if seen_track_ids is not None:
                    # deep scan: no answer means every track under this artist
                    # stays unverified. this used to return success with zero
                    # seen tracks, and the stale pass deleted all of them.
                    self._unverified_artist_ids.add(self._library_artist_id(artist_id))
                    return False, "Album listing failed, artist kept as-is", 0, 0
                return True, "Artist updated (no albums accessible)", 0, 0

            album_count = 0
            track_count = 0
            skipped_count = 0

            # 3. Process albums in smaller batches to reduce memory usage
            batch_size = 10  # Process 10 albums at a time
            for i in range(0, len(albums), batch_size):
                if self.should_stop:
                    break

                album_batch = albums[i:i + batch_size]

                for album in album_batch:
                    self._beat()
                    if self.should_stop:
                        break

                    try:
                        # Insert/update album using server-agnostic method
                        album_id = str(album.ratingKey)
                        album_success = self.database.insert_or_update_media_album(album, artist_id, server_source=self.server_type)
                        if album_success:
                            album_count += 1
                            self._touched_album_ids.add(album_id)

                        # 4. Process tracks in this album (cached from aggressive pre-population)
                        try:
                            try:
                                tracks = verified_listing(album, 'tracks')
                            except ListingUnavailable as e:
                                logger.warning(f"Could not get tracks for album '{getattr(album, 'title', 'Unknown')}': {e}")
                                if seen_track_ids is not None:
                                    # deep scan: the album answered nothing, so
                                    # its rows are unverified, not stale
                                    self._unverified_album_ids.add(album_id)
                                tracks = []

                            # Batch insert tracks for better database performance
                            track_batch = []
                            for track in tracks:
                                self._beat()
                                if self.should_stop:
                                    break
                                if self._is_trashed(track):
                                    self._trashed_skipped += 1
                                    continue
                                track_batch.append((track, album_id, artist_id))

                            # Process track batch
                            new_here = False
                            for track, alb_id, art_id in track_batch:
                                try:
                                    track_id_str = str(track.ratingKey)
                                    self._seen_track_ids.add(track_id_str)

                                    # Deep scan: collect all server track IDs
                                    if seen_track_ids is not None:
                                        seen_track_ids.add(track_id_str)

                                    # Always refresh the mapping/technical observations;
                                    # catalogue and file ownership stay import-controlled.
                                    is_existing = skip_existing_tracks and self.database.track_exists_by_server(track_id_str, self.server_type)
                                    track_success = self.database.insert_or_update_media_track(track, alb_id, art_id, server_source=self.server_type)
                                    if track_success:
                                        from core.library2.media_server_sync import track_artist_references
                                        credit_ids = {self._library_artist_id(ref[0]) for ref in track_artist_references(track)}
                                        self._seen_credit_artist_ids.update(credit_ids)
                                        self._touched_artist_ids.update(credit_ids)
                                    if track_success == 'inserted':
                                        self._new_track_ids.add(track_id_str)
                                        new_here = True
                                    if is_existing:
                                        skipped_count += 1
                                    elif track_success:
                                        track_count += 1
                                except Exception as e:
                                    logger.warning(f"Failed to process track '{getattr(track, 'title', 'Unknown')}': {e}")
                            if new_here and not album_success and self._album_after_its_songs(
                                    album, media_artist, artist_known=artist_success):
                                artist_success = True
                                album_count += 1

                        except Exception as e:
                            logger.warning(f"Could not get tracks for album '{getattr(album, 'title', 'Unknown')}': {e}")
                            if seen_track_ids is not None:
                                self._unverified_album_ids.add(album_id)

                    except Exception as e:
                        logger.warning(f"Failed to process album '{getattr(album, 'title', 'Unknown')}': {e}")
                        if seen_track_ids is not None:
                            self._unverified_album_ids.add(str(getattr(album, 'ratingKey', '')))

            if skip_existing_tracks:
                details = f"{album_count} albums, {track_count} newly mapped tracks ({skipped_count} existing updated)"
            else:
                details = f"Updated with {album_count} albums, {track_count} tracks"
            return True, details, album_count, track_count
            
        except Exception as e:
            logger.error(f"Error processing artist '{getattr(media_artist, 'title', 'Unknown')}': {e}")
            if seen_track_ids is not None:
                self._unverified_artist_ids.add(self._library_artist_id(getattr(media_artist, 'ratingKey', '')))
            return False, f"Processing error: {str(e)}", 0, 0

    def run_with_callback(self, completion_callback=None):
        """
        Run the database update with an optional completion callback.
        This is used by the web interface for automatic chaining of operations.
        """
        try:
            # Run the normal update process
            self.run()

            # Call completion callback if provided
            if completion_callback:
                try:
                    completion_callback()
                except Exception as e:
                    logger.error(f"Error in database update completion callback: {e}")

        except Exception as e:
            logger.error(f"Error in run_with_callback: {e}")
