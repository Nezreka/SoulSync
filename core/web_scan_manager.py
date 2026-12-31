#!/usr/bin/env python3

import json
import threading
import time
from typing import Optional
from utils.logging_config import get_logger

logger = get_logger("web_scan_manager")

class WebScanManager:
    """
    Web-specific media library scan manager with debouncing and callback support.
    Designed for Flask web server integration with automatic post-download scanning.

    Features:
    - Debounces multiple scan requests to prevent spam
    - Thread-safe operation with Flask
    - Works with Plex, Jellyfin, Navidrome, and SoulSync standalone
    - Scan completion callbacks for chained operations
    - Progress tracking and status reporting
    """

    def __init__(self, media_server_engine, delay_seconds: int = 60):
        """
        Initialize the web scan manager.

        Args:
            media_server_engine: MediaServerEngine that owns the per-server
                clients. Replaces the legacy ``media_clients`` dict — the
                manager now resolves the active server's client through
                ``self._engine.client(name)`` instead of a hand-keyed
                dict that drifted out of sync with the engine's source
                of truth.
            delay_seconds: Debounce delay in seconds (default 60s)
        """
        self.delay = delay_seconds
        self._engine = media_server_engine
        self._timer = None
        self._scan_in_progress = False
        self._downloads_during_scan = False
        self._lock = threading.Lock()
        self._scan_completion_callbacks = []
        self._scan_start_time = None
        self._max_scan_time = 1800  # 30 minutes maximum
        self._current_server_type = None
        self._scan_progress = {}
        self._last_scan_result = None
        self._completion_check_timer = None
        self._shutting_down = False
        # exact completion (#1899): a client that reports its own scan state
        # (Navidrome's getScanStatus) is read before the trigger and polled
        # after it, instead of waiting out the 5-minute floor
        self._scan_baseline = None
        self._seen_scanning = False
        # folder scans (#1978): a scan asked for only by finished downloads can
        # scan just the folders that changed. any other request in the same
        # window (a manual or scheduled scan) makes it a whole-library scan
        self._pending_downloads_only = True
        self._queued_downloads_only = True
        # folders a file moved away from, for the next folder scan
        self._left_folders = set()
        # folders finished downloads wrote a file into (note_written), and the
        # ones the scan running now was planned from
        self._written_folders = set()
        self._scan_written = frozenset()
        # folders SoulSync wrote new tags into, oldest first (note_tagged)
        self._tagged_folders = {}
        self._scan_tagged = ()
        # the folders above are kept across a restart; not read back yet
        self._folders_read = False
        # catalogue clock (utc) of the last scan's trigger. None until this
        # process has scanned once: downloads from before a restart may never
        # have been scanned, so the first scan is always the whole library
        self._last_trigger_utc = None
        self._roots_cache = {}
        self.last_scan_kind = None

        logger.info(f"WebScanManager initialized with {delay_seconds}s debounce delay")

    def _get_active_media_client(self):
        """Get the active media client through the engine."""
        try:
            from core.settings import config_manager
            active_server = config_manager.get_active_media_server()

            if not self._engine:
                logger.error("Web scan manager has no engine reference")
                return None, None

            client = self._engine.client(active_server)
            if client and hasattr(client, 'is_connected') and client.is_connected():
                return client, active_server
            logger.warning(f"{(active_server or 'unknown').title()} client not connected — scan skipped")
            return None, None

        except Exception as e:
            logger.error(f"Error determining active media server: {e}")
            return None, None

    def request_scan(self, reason: str = "Download completed", callback=None, scope: str = "full",
                     folders=()):
        """
        Request a library scan with smart debouncing logic.

        Args:
            reason: Optional reason for the scan request (for logging)
            callback: Optional callback function to call when scan completes
            scope: "downloads" when finished downloads ask for it, so only the
                folders that changed need scanning; "full" for anything else
            folders: changed folders the catalogue can't name (where a moved
                file was), scanned along with the ones it can

        Returns:
            dict: Scan request status and timing info
        """
        logger.info(f"Web scan requested - reason: {reason}")

        if folders:
            with self._lock:
                self._left_folders.update(folders)
            self._keep_folders()
        with self._lock:
            if self._shutting_down:
                logger.debug("Web scan request ignored during shutdown")
                return {
                    "status": "ignored",
                    "message": "Server is shutting down",
                    "delay_seconds": 0,
                    "reason": reason,
                }
            # Add callback if provided
            if callback and callback not in self._scan_completion_callbacks:
                self._scan_completion_callbacks.append(callback)

            downloads_only = scope == "downloads"
            if self._scan_in_progress:
                # Server is currently scanning - mark that we need another scan later
                self._queued_downloads_only = (self._queued_downloads_only if self._downloads_during_scan
                                               else True) and downloads_only
                self._downloads_during_scan = True
                logger.info(f"Web scan in progress - queueing follow-up scan ({reason})")
                return {
                    "status": "queued",
                    "message": "Scan already in progress, queued for later",
                    "estimated_delay": "after current scan completes"
                }

            self._pending_downloads_only = (self._pending_downloads_only if self._timer
                                            else True) and downloads_only
            now = time.time()
            wait = self.delay
            gap = self._min_gap_seconds() if self._pending_downloads_only else 0
            last_end = getattr(self, '_last_scan_end', None)
            if gap and last_end:
                wait = max(wait, int(last_end + gap - now))
            due = getattr(self, '_timer_due', None)
            if self._timer and gap and due and due - now >= self.delay:
                # already waiting out the gap: this request goes in with it
                # (resetting it would put the scan off with every download)
                logger.info(f"Web scan already due in {int(due - now)}s ({reason})")
                return {
                    "status": "scheduled",
                    "message": f"Scan scheduled to start in {int(due - now)} seconds",
                    "delay_seconds": int(due - now),
                    "reason": reason
                }
            # Cancel any existing timer and start a new one
            if self._timer:
                self._timer.cancel()
                logger.debug(f"Resetting web scan timer ({reason})")
            if wait > self.delay:
                logger.info(f"Web scan queued - will execute in {wait}s, the least time "
                            f"between scans ({reason})")
            elif not due:
                logger.info(f"Web scan queued - will execute in {wait}s ({reason})")

            # Start the debounce timer
            self._timer = threading.Timer(wait, self._execute_scan)
            self._timer.daemon = True
            self._timer_due = now + wait
            self._timer.start()

            return {
                "status": "scheduled",
                "message": f"Scan scheduled to start in {wait} seconds",
                "delay_seconds": wait,
                "reason": reason
            }

    def add_scan_completion_callback(self, callback):
        """
        Add a callback function to be called when scan completes.

        Args:
            callback: Function to call when scan completes
        """
        with self._lock:
            if callback not in self._scan_completion_callbacks:
                self._scan_completion_callbacks.append(callback)
                logger.info(f"Added web scan completion callback: {callback.__name__}")

    def remove_scan_completion_callback(self, callback):
        """Remove a previously registered callback."""
        with self._lock:
            if callback in self._scan_completion_callbacks:
                self._scan_completion_callbacks.remove(callback)
                logger.debug(f"Removed web scan completion callback: {callback.__name__}")

    def get_scan_status(self):
        """
        Get current scan status for web API responses.

        Returns:
            dict: Current scan status information
        """
        with self._lock:
            if self._scan_in_progress:
                elapsed_time = time.time() - self._scan_start_time if self._scan_start_time else 0
                return {
                    "status": "scanning",
                    "server_type": self._current_server_type,
                    "elapsed_seconds": int(elapsed_time),
                    "max_time_seconds": self._max_scan_time,
                    "progress": self._scan_progress.copy()
                }
            elif self._timer:
                return {
                    "status": "scheduled",
                    "server_type": None,
                    "delay_remaining": "unknown",
                    "progress": {}
                }
            else:
                return {
                    "status": "idle",
                    "server_type": None,
                    "progress": {},
                    "last_result": self._last_scan_result,
                }

    def _execute_scan(self):
        """Execute the actual media library scan"""
        self._read_folders()
        with self._lock:
            if self._shutting_down:
                logger.debug("Web scan execution skipped during shutdown")
                return
            if self._scan_in_progress:
                logger.warning("Web scan already in progress - skipping duplicate execution")
                return

            self._scan_in_progress = True
            self._downloads_during_scan = False
            downloads_only = self._pending_downloads_only
            self._pending_downloads_only = True
            left_folders, self._left_folders = self._left_folders, set()
            # a whole-library scan covers them too
            self._scan_written, self._written_folders = frozenset(self._written_folders), set()
            self._scan_tagged = ()
            since = self._last_trigger_utc or self._saved_trigger_utc()
            self._timer = None
            self._timer_due = None
            self._scan_start_time = time.time()
            self._scan_progress = {"status": "starting", "message": "Initializing scan"}
            self._last_scan_result = None

        # Get the active media client
        media_client, server_type = self._get_active_media_client()
        if not media_client:
            logger.error("No active media client available for web library scan")
            self._not_scanned(since, left_folders)
            return

        self._current_server_type = server_type
        logger.info(f"Starting {server_type.upper()} library scan via web interface...")

        try:
            # Update progress
            with self._lock:
                self._scan_progress = {
                    "status": "scanning",
                    "message": f"Triggering {server_type.upper()} library scan"
                }

            # a server that reports its own scan state: remember where it
            # stood, so a scan faster than one poll still reads as finished
            read_state = getattr(media_client, "get_scan_state", None)
            self._seen_scanning = False
            self._scan_baseline = None
            if callable(read_state):
                try:
                    self._scan_baseline = read_state() or {}
                except Exception as e:
                    logger.debug(f"Web scan: could not read the scan state before triggering ({e})")
                    self._scan_baseline = None
            if server_type == "music_assistant" and (
                not isinstance(self._scan_baseline, dict)
                or not self._scan_baseline.get("task_monitor")
            ):
                # Never send Music Assistant through generic success heuristics
                # when its pre-trigger task snapshot is unreadable.
                self._scan_baseline = {
                    "task_monitor": True,
                    "outcome": None,
                    "state_readable": False,
                }
            if not since and isinstance(self._scan_baseline, dict):
                # nothing kept yet: the server's own last scan says from when
                since = self._catalogue_time(self._scan_baseline.get("last_scan"))
            # nobody knows since when: the whole library once, from then on it's kept
            folders = (self._folder_scan_plan(media_client, server_type, since, left_folders)
                       if downloads_only and since else None)
            if folders == []:
                # downloads finished, but none wrote a file (already in the
                # library, or refused) and nothing new was added: a scan would
                # find nothing, and on a large library it costs hours
                logger.info("Downloads scan: nothing new was written since the last scan, not scanned")
                self.last_scan_kind = None
                with self._lock:
                    self._last_scan_result = {"status": "skipped", "outcome": "nothing_new",
                                              "server_type": server_type}
                    more, only_downloads = self._downloads_during_scan, self._queued_downloads_only
                    self._queued_downloads_only = True
                self._reset_scan_state(scanned=False)
                self._keep_folders()
                if more:
                    # asked for while this one was being planned
                    self.request_scan("Asked for while the last one was planned",
                                      scope="downloads" if only_downloads else "full")
                return
            self._last_trigger_utc = self._utc_now(margin_seconds=120)
            self._save_trigger_utc(self._last_trigger_utc)
            success = False
            if folders:
                success = media_client.trigger_folder_scan(folders)
                self.last_scan_kind = "folders" if success else None
                if not success:
                    logger.info("Folder scan refused, scanning the whole library instead")
            if not success:
                success = media_client.trigger_library_scan()
                self.last_scan_kind = "full"

            if success:
                logger.info(f"{server_type.upper()} library scan initiated successfully via web")
                with self._lock:
                    if self.last_scan_kind == "full" or not hasattr(media_client, "folder_scan_limit"):
                        # everything gets looked at, or updated_at names them
                        self._tagged_folders = {}
                    self._scan_progress = {
                        "status": "active",
                        "message": f"{server_type.upper()} is scanning library"
                    }

                self._keep_folders()
                # Start periodic completion checking
                self._start_periodic_completion_check()
            else:
                logger.error(f"Failed to initiate {server_type.upper()} library scan via web")
                with self._lock:
                    self._scan_progress = {
                        "status": "failed",
                        "message": f"Failed to start {server_type.upper()} scan"
                    }
                self._not_scanned(since, left_folders)

        except Exception as e:
            logger.error(f"Error during {server_type.upper()} library scan via web: {e}")
            with self._lock:
                self._scan_progress = {
                    "status": "error",
                    "message": f"Scan error: {str(e)}"
                }
            self._not_scanned(since, left_folders)

    def _not_scanned(self, since, left_folders):
        """the server didn't take this scan: the next one still has to cover
        what it was for, or a new album never shows up there"""
        with self._lock:
            self._last_trigger_utc = since
            self._left_folders |= left_folders
            self._written_folders |= self._scan_written
            self._scan_written = frozenset()
            self._tagged_folders = {**dict.fromkeys(self._scan_tagged), **self._tagged_folders}
            self._scan_tagged = ()
        self._save_trigger_utc(since)
        self._keep_folders()
        self._reset_scan_state(scanned=False)

    # when the last scan was triggered, kept across restarts: without it the
    # first scan after every restart covered the whole library (hours on a
    # large navidrome library), as nothing said which folders had changed
    TRIGGER_KEY = "web_scan_last_trigger_utc"

    def _saved_trigger_utc(self) -> Optional[str]:
        try:
            from database.music_database import get_database
            value = get_database().get_metadata(self.TRIGGER_KEY)
        except Exception:  # noqa: BLE001 - unknown: the whole library, as before
            return None
        return str(value) if value else None

    def _save_trigger_utc(self, value: Optional[str]) -> None:
        try:
            from database.music_database import get_database
            get_database().set_metadata(self.TRIGGER_KEY, value or "")
        except Exception as e:  # noqa: BLE001 - only the next restart scans more
            logger.debug(f"Web scan: could not keep the last trigger time ({e})")

    # the least time between the end of one scan and the start of the next
    # that only finished downloads asked for: they wait and go in together.
    # 0 (the default) keeps the plain 60 s debounce. a manual or scheduled
    # scan never waits for it
    MIN_GAP_KEY = "media_server.min_scan_interval_minutes"

    @classmethod
    def _min_gap_seconds(cls) -> int:
        try:
            from core.settings import config_manager
            minutes = int(config_manager.get(cls.MIN_GAP_KEY, 0) or 0)
        except Exception:  # noqa: BLE001 - unreadable: no wait
            return 0
        return max(0, min(minutes, 24 * 60)) * 60

    @staticmethod
    def _catalogue_time(iso: Optional[str], margin_seconds: int = 600) -> Optional[str]:
        """a server's ISO 8601 stamp on the catalogue's clock, less a margin
        for the two clocks; None when it can't be read"""
        if not iso or not isinstance(iso, str):
            return None
        try:
            from datetime import datetime, timedelta, timezone
            when = datetime.fromisoformat(iso.strip().replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            when = when.astimezone(timezone.utc) - timedelta(seconds=margin_seconds)
        except (TypeError, ValueError):
            return None
        return when.strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _utc_now(margin_seconds: int = 0) -> str:
        """the catalogue's clock ('YYYY-MM-DD HH:MM:SS', utc), less a margin
        so a file written while the scan was being triggered is caught next time"""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - margin_seconds))

    # more folders than any server takes in one go: the next scan is the whole
    # library then, and more names change nothing
    MANY_FOLDERS = 1000
    MANY_TAGGED = 20_000
    FOLDERS_KEY = "web_scan_folders"

    def _keep_folders(self) -> None:
        """the folders the next scan is for, kept across a restart: a replaced
        file can't be told from the catalogue afterwards"""
        with self._lock:
            waiting = {"written": sorted(self._written_folders), "left": sorted(self._left_folders),
                       "tagged": list(self._tagged_folders)}
        self._save_folders(json.dumps(waiting))

    def _saved_folders(self) -> Optional[str]:
        from database.music_database import get_database
        return get_database().get_metadata(self.FOLDERS_KEY)

    def _save_folders(self, value: str) -> None:
        try:
            from database.music_database import get_database
            get_database().set_metadata(self.FOLDERS_KEY, value)
        except Exception as e:  # noqa: BLE001 - only a restart before the next scan loses them
            logger.debug(f"Web scan: could not keep the folders to scan ({e})")

    def _read_folders(self) -> None:
        with self._lock:
            if self._folders_read:
                return
            self._folders_read = True
        try:
            kept = json.loads(self._saved_folders() or "{}")
            written, left, tagged = (
                [str(folder) for folder in kept.get(name) or ()] for name in ("written", "left", "tagged"))
        except Exception as e:  # noqa: BLE001 - nothing kept
            logger.debug(f"Web scan: no kept folders ({e})")
            return
        with self._lock:
            self._written_folders.update(written)
            self._left_folders.update(left)
            self._tagged_folders = {**dict.fromkeys(tagged), **self._tagged_folders}

    def note_tagged(self, path) -> None:
        """SoulSync wrote new tags into ``path``. A server that is only told
        about new files would never read them; its folder goes in with the next
        downloads scan while that has room"""
        text = str(path or "")
        folder = text[:max(text.rfind("/"), text.rfind("\\"))]
        with self._lock:
            if folder and folder not in self._tagged_folders and len(self._tagged_folders) < self.MANY_TAGGED:
                self._tagged_folders[folder] = None

    def note_left(self, path) -> None:
        """a finished download took the place of the file at ``path``, which is
        gone: the server only sees that when it looks at its folder"""
        text = str(path or "")
        folder = text[:max(text.rfind("/"), text.rfind("\\"))]
        with self._lock:
            if not folder or folder in self._left_folders or len(self._left_folders) > self.MANY_FOLDERS:
                return
            self._left_folders.add(folder)
        self._keep_folders()

    def note_written(self, path) -> None:
        """a finished download put a file at ``path``: its folder goes in the
        next downloads scan. The catalogue's updated_at can't say this alone:
        background work (tags, quality info) touches thousands of rows an
        hour without a file changing, and a plan from it alone grew past the
        folder limit, so downloads got whole-library scans"""
        text = str(path or "")
        folder = text[:max(text.rfind("/"), text.rfind("\\"))]
        with self._lock:
            if not folder or folder in self._written_folders or len(self._written_folders) > self.MANY_FOLDERS:
                return
            self._written_folders.add(folder)
        self._keep_folders()

    def _folder_scan_plan(self, media_client, server_type, since, left_folders=()):
        """the folders, as the server sees them, that changed since the last
        scan; None means scan the whole library (see core.library2.scan_paths)"""
        if server_type not in ("plex", "jellyfin", "navidrome") or not callable(
                getattr(media_client, "trigger_folder_scan", None)):
            return None
        try:
            from core.settings import config_manager
            if not config_manager.get("media_server.folder_scans", True):
                return None
            from contextlib import closing

            from core.library2 import scan_paths
            from database.music_database import get_database
            locations = media_client.get_music_library_locations() or []
            if not locations:
                return None
            with closing(get_database()._get_connection()) as conn:
                cached = self._roots_cache.get(server_type)
                if not cached or time.time() - cached[0] > 3600:
                    cached = (time.time(), scan_paths.learn_roots(
                        scan_paths.server_pairs(conn, server_type)))
                    self._roots_cache[server_type] = cached
                limit = int(getattr(media_client, "folder_scan_limit", scan_paths.MAX_FOLDERS))
                # a server whose whole-library scan costs hours (it says so with
                # its own folder_scan_limit): replaced files are heard of through
                # note_written, new records through added_at, and a downloads
                # scan with neither has nothing to scan
                costly = hasattr(media_client, "folder_scan_limit")
                plan = scan_paths.plan_folder_scan(conn, server_type, since, locations,
                                                   roots=cached[1] or None, also=left_folders,
                                                   max_folders=limit,
                                                   written=self._scan_written or None,
                                                   added_only=costly, empty_ok=costly)
                if costly and plan is not None and self._tagged_folders:
                    with self._lock:
                        waiting, self._tagged_folders = list(self._tagged_folders), {}
                    tagged, later = scan_paths.tagged_folders(
                        waiting, locations, cached[1] or None, limit - len(plan), planned=plan)
                    with self._lock:
                        self._tagged_folders = {**dict.fromkeys(later), **self._tagged_folders}
                    self._scan_tagged = tuple(waiting[:len(waiting) - len(later)])
                    plan = plan + tagged
                return plan
        except Exception as e:  # noqa: BLE001 - any doubt scans the whole library
            logger.debug(f"folder scan plan failed, scanning everything: {e}")
            return None

    EXACT_POLL_SECONDS = 10
    # a scan still running after the first 5 minutes is a long one: every
    # status read is a request the server answers (navidrome records the
    # player on each), so it is read once a minute
    LONG_SCAN_POLL_SECONDS = 60
    LONG_SCAN_AFTER_SECONDS = 300
    # a server that says it is still scanning is waited for up to this long;
    # the 30 minute cap only stands for servers that can't say
    EXACT_SCAN_CAP_SECONDS = 6 * 3600
    # and one that said so can miss this many reads in a row: it's busy, one
    # late answer doesn't mean it's done
    SCAN_READS_MISSED = 10

    @staticmethod
    def scan_finished(baseline, state, seen_scanning) -> bool:
        """Whether a server that reports its own scan state has finished the
        scan we triggered. ``baseline`` is its state read just before the
        trigger, ``state`` the latest read. Done means not scanning now, and
        either we watched it scan or its last-scan stamp moved past the
        baseline (a scan quicker than one poll). Never compares clocks across
        machines. An unreadable state is never done."""
        if not state or state.get("scanning"):
            return False
        if seen_scanning:
            return True
        last = state.get("last_scan")
        return bool(last) and last != (baseline or {}).get("last_scan")

    def _server_still_scanning(self) -> bool:
        """Ask the active media client whether its own library scan is still
        running. The probe is the source of truth for completion; the
        5-minute clock is only the fallback for clients without the probe.

        Returns True (still scanning) when the probe errors — an unknown scan
        state must not declare completion. The _max_scan_time timeout above
        stays the backstop so a broken probe can't stall completion forever.
        """
        server_type = self._current_server_type
        client = None
        try:
            if self._engine and server_type:
                client = self._engine.client(server_type)
        except Exception as e:
            logger.warning(f"Web scan completion check: could not resolve media client ({e})")
        probe = getattr(client, "is_library_scanning", None)
        if probe is None:
            # No probe on this client: fall back to the time heuristic.
            return False
        try:
            return bool(probe())
        except Exception as e:
            logger.warning(
                f"Web scan completion check: is_library_scanning() failed ({e}) — "
                "assuming still scanning")
            return True

    def _state_client(self):
        """The active client when it reports its own scan state, else None."""
        try:
            client = self._engine.client(self._current_server_type) if (
                self._engine and self._current_server_type) else None
        except Exception:
            return None
        return client if callable(getattr(client, "get_scan_state", None)) else None

    def _poll_seconds(self) -> int:
        if self._scan_baseline is not None and self._state_client():
            elapsed = time.time() - self._scan_start_time if self._scan_start_time else 0
            return (self.LONG_SCAN_POLL_SECONDS if elapsed > self.LONG_SCAN_AFTER_SECONDS
                    else self.EXACT_POLL_SECONDS)
        return 30

    def _exact_state_now(self) -> Optional[str]:
        """'scanning' or 'done' when the server reports its own scan state,
        None when it can't say (no such client, unreadable state, not picked
        up yet): then the 30 minute cap applies as before"""
        if self._scan_baseline is None:
            return None
        client = self._state_client()
        if client is None:
            return None
        try:
            state = client.get_scan_state()
        except Exception as e:
            logger.debug(f"Web scan: scan state unreadable ({e})")
            state = None
        if state is None and self._seen_scanning:
            self._reads_missed = getattr(self, '_reads_missed', 0) + 1
            return 'scanning' if self._reads_missed <= self.SCAN_READS_MISSED else None
        self._reads_missed = 0
        if state and state.get("scanning"):
            self._seen_scanning = True
            return 'scanning'
        if self.scan_finished(self._scan_baseline, state, self._seen_scanning):
            return 'done'
        return None

    def _read_task_monitor_state(self):
        if not (self._scan_baseline and self._scan_baseline.get("task_monitor")):
            return None
        client = self._state_client()
        if client is None:
            return None
        try:
            return client.get_scan_state()
        except Exception as e:
            logger.debug(f"Web scan: task monitor state unreadable ({e})")
            return None

    def _schedule_completion_poll(self, callback):
        if self._shutting_down:
            return
        timer = threading.Timer(self._poll_seconds(), callback)
        timer.daemon = True
        self._completion_check_timer = timer
        timer.start()

    def _exact_scan_done(self) -> bool:
        if self._scan_baseline is None:
            return False
        client = self._state_client()
        if client is None:
            return False
        try:
            state = client.get_scan_state()
        except Exception as e:
            logger.debug(f"Web scan: scan state unreadable ({e})")
            return False
        if state and state.get("scanning"):
            self._seen_scanning = True
        return self.scan_finished(self._scan_baseline, state, self._seen_scanning)

    def _start_periodic_completion_check(self):
        """Start periodic checking for scan completion"""
        def check_completion():
            try:
                if self._shutting_down:
                    logger.debug("Web scan completion check aborted during shutdown")
                    return
                # Music Assistant returns the exact task objects started by
                # music/sync. Their terminal states are authoritative; never
                # infer success from elapsed time, missing tasks, or API errors.
                if self._scan_baseline and self._scan_baseline.get("task_monitor"):
                    state = self._read_task_monitor_state()
                    outcome = state.get("outcome") if isinstance(state, dict) else None
                    if outcome == "success":
                        with self._lock:
                            self._scan_progress = {
                                "status": "completed",
                                "message": "Music Assistant scan completed successfully",
                            }
                        self._handle_scan_completion(outcome="success")
                        return
                    if outcome == "partial_success":
                        # the sync ran to the end with a few bad files, so the
                        # library did change: the database update still runs
                        with self._lock:
                            self._scan_progress = {
                                "status": "completed",
                                "message": "Music Assistant scan completed with some issues",
                            }
                        self._handle_scan_completion(outcome="partial_success")
                        return
                    if outcome in {"failed", "cancelled", "already_running", "unknown"}:
                        with self._lock:
                            self._scan_progress = {
                                "status": outcome,
                                "message": f"Music Assistant scan outcome: {outcome}",
                            }
                        self._handle_scan_completion(outcome=outcome)
                        return
                    elapsed_time = (
                        time.time() - self._scan_start_time
                        if self._scan_start_time else 0
                    )
                    if elapsed_time > self._max_scan_time:
                        logger.warning(
                            "Music Assistant scan monitoring timed out after %.0f seconds; "
                            "the outcome is unverified",
                            elapsed_time,
                        )
                        with self._lock:
                            self._scan_progress = {
                                "status": "timeout",
                                "message": "Music Assistant scan outcome could not be verified before timeout",
                            }
                        self._handle_scan_completion(outcome="timeout")
                        return
                    # pending/running and temporarily unreadable states keep
                    # polling, but the timeout is a failure state, never success.
                    self._schedule_completion_poll(check_completion)
                    return

                # Check for timeout. plex, jellyfin and navidrome have no
                # outcome to read, so the update after a long scan still runs.
                # a server that says it is still scanning (navidrome) is not
                # done at 30 minutes: on a large library its scans take up to
                # 3 hours, and taking one for done ran the completion work and
                # the follow-up scan against a server still busy scanning
                elapsed = time.time() - self._scan_start_time if self._scan_start_time else 0
                exact = (self._exact_state_now()
                         if self._scan_start_time and elapsed > self._max_scan_time else None)
                if exact == 'done':
                    logger.info(f"Web scan completion reported by the server after {elapsed:.0f} seconds")
                    with self._lock:
                        self._scan_progress = {
                            "status": "completed",
                            "message": "Scan completed successfully"
                        }
                    self._handle_scan_completion()
                    return
                if exact == 'scanning':
                    if elapsed <= self.EXACT_SCAN_CAP_SECONDS:
                        if not getattr(self, '_long_scan_noted', False):
                            self._long_scan_noted = True
                            logger.info(f"Web scan still running on the server after {elapsed:.0f} "
                                        "seconds: waiting for it to finish")
                        self._schedule_completion_poll(check_completion)
                        return
                    logger.warning(f"Web scan still running on the server after {elapsed:.0f} "
                                   "seconds: given up on, unverified")
                    with self._lock:
                        self._scan_progress = {
                            "status": "timeout",
                            "message": "Scan still running on the server - given up on",
                        }
                    self._handle_scan_completion(outcome="timeout")
                    return
                if self._scan_start_time and elapsed > self._max_scan_time:
                    logger.warning(f"Web scan timed out after {self._max_scan_time} seconds")
                    with self._lock:
                        self._scan_progress = {
                            "status": "timeout",
                            "message": "Scan timed out - assuming complete"
                        }
                    self._handle_scan_completion()
                    return

                # Exact path (#1899): a server that reports its own scan state
                # says when it's done, so a 20-second Navidrome scan doesn't
                # sit out the 5-minute floor below.
                if self._exact_scan_done():
                    elapsed_time = time.time() - self._scan_start_time if self._scan_start_time else 0
                    logger.info(f"Web scan completion reported by the server after {elapsed_time:.0f} seconds")
                    with self._lock:
                        self._scan_progress = {
                            "status": "completed",
                            "message": "Scan completed successfully"
                        }
                    self._handle_scan_completion()
                    return

                # Completion gate: the 5-minute mark only declares completion
                # after asking the server. is_library_scanning() is the source
                # of truth; the time heuristic is the fallback for clients
                # without the probe, and a failing probe means "still
                # scanning" (see _server_still_scanning).
                elapsed_time = time.time() - self._scan_start_time if self._scan_start_time else 0
                scan_done = False
                if elapsed_time >= 300:  # 5 minutes
                    if self._server_still_scanning():
                        logger.info(
                            f"Web scan still running on the server after {elapsed_time:.0f} seconds — waiting")
                    else:
                        scan_done = True
                if scan_done:
                    logger.info(f"Web scan completion confirmed after {elapsed_time:.0f} seconds")
                    with self._lock:
                        self._scan_progress = {
                            "status": "completed",
                            "message": "Scan completed successfully"
                        }
                    self._handle_scan_completion()
                else:
                    # Continue checking
                    if self._shutting_down:
                        return
                    timer = threading.Timer(self._poll_seconds(), check_completion)
                    timer.daemon = True
                    self._completion_check_timer = timer
                    timer.start()

            except Exception as e:
                logger.error(f"Error during web scan completion check: {e}")
                self._reset_scan_state()

        # First check after one poll interval
        timer = threading.Timer(self._poll_seconds(), check_completion)
        timer.daemon = True
        self._completion_check_timer = timer
        timer.start()

    def _handle_scan_completion(self, outcome="success"):
        """Finish a scan. completion callbacks (the database update) run only
        when the library changed: success, or music assistant's partial success."""
        with self._lock:
            if self._shutting_down:
                return
            server_type = self._current_server_type
            callbacks_to_call = (
                self._scan_completion_callbacks.copy()
                if outcome in ("success", "partial_success") else []
            )
            downloads_during_scan = self._downloads_during_scan

        if not server_type:
            logger.debug("Skipping web scan completion: no active server type")
            self._reset_scan_state()
            return

        messages = {
            "success": f"Web {server_type.upper()} library scan completed",
            "partial_success": f"Web {server_type.upper()} library scan partially completed",
            "failed": f"Web {server_type.upper()} library scan failed",
            "cancelled": f"Web {server_type.upper()} library scan was cancelled",
            "already_running": (f"Web {server_type.upper()} scan was already running before this "
                                "request, scanning again now that it finished"),
            "unknown": f"Web {server_type.upper()} library scan outcome is unknown",
            "timeout": f"Web {server_type.upper()} library scan timed out without a verified result",
        }
        logger.info(messages.get(outcome, f"Web {server_type.upper()} library scan ended: {outcome}"))
        self._last_scan_result = {
            "status": "completed" if outcome in ("success", "partial_success") else outcome,
            "outcome": outcome,
            "server_type": server_type,
        }

        for callback in callbacks_to_call:
            try:
                logger.info(f"Calling web scan completion callback: {callback.__name__}")
                callback()
            except Exception as e:
                logger.error(f"Error in web scan completion callback {callback.__name__}: {e}")

        self._reset_scan_state()

        # downloads that landed during the scan still need one, whatever this
        # scan's outcome. a sync that was already running swallowed our
        # request, so ask again now that it's done
        if downloads_during_scan:
            logger.info("Web scan follow-up needed for downloads during scan")
            queued_downloads_only = self._queued_downloads_only
            self._queued_downloads_only = True
            self.request_scan("Follow-up scan for downloads during previous scan",
                              scope="downloads" if queued_downloads_only else "full")
        elif outcome == "already_running":
            self.request_scan("Follow-up scan, the server was already scanning", scope="full")

    def _reset_scan_state(self, scanned=True):
        """Reset internal scan state. ``scanned``: the server really scanned, so
        the least time between scans counts from now"""
        with self._lock:
            self._scan_in_progress = False
            self._current_server_type = None
            self._scan_start_time = None
            self._scan_progress = {}
            self._scan_baseline = None
            self._seen_scanning = False
            self._long_scan_noted = False
            self._reads_missed = 0
            if scanned:
                self._last_scan_end = time.time()
            # Don't clear callbacks - they might be reused

    def shutdown(self):
        """Cancel any pending timers and stop scheduling new work."""
        self._read_folders()
        self._keep_folders()
        with self._lock:
            self._shutting_down = True
            self._scan_in_progress = False
            self._current_server_type = None
            self._scan_start_time = None
            self._scan_progress = {}

            if self._timer:
                self._timer.cancel()
                self._timer = None

            if self._completion_check_timer:
                self._completion_check_timer.cancel()
                self._completion_check_timer = None

            self._downloads_during_scan = False
            logger.info("WebScanManager shutdown - cancelled all pending timers")
