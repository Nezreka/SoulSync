"""SoulSync — video library scanner.

The media SERVER (Plex/Jellyfin) is the source of truth, exactly like the music
side: we ask the server what it has and mirror it into video.db. This module is
server-agnostic — it consumes a "video media source" (duck-typed) that yields
normalized dicts, so it never touches a media-server SDK directly. The Plex /
Jellyfin adapters live in core/video/sources.py.

A source must provide:
    source.server_name -> 'plex' | 'jellyfin'
    source.iter_movies(incremental=False) -> iterable of normalized movie dicts
    source.iter_shows(incremental=False)  -> iterable of normalized show dicts

Scan MODES (mirroring the music side's full_refresh / incremental / deep_scan):
    'incremental' - only recently-added items from the server; upsert; no prune.
    'full'        - every item; upsert all (refresh metadata + add new); no prune.
    'deep'        - every item; upsert; PRUNE what the server no longer has.

ISOLATION: imports only video.db + shared infra; music never imports this.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from utils.logging_config import get_logger
from core.video.recycle import item_in_soulsync_folder, strip_soulsync_files

logger = get_logger("video_scanner")

VALID_MODES = ("incremental", "full", "deep")
# Which library to scan. Movies and TV are independent libraries, so a TV scan
# must never touch movies and vice-versa. 'all' (default) does both.
VALID_MEDIA_TYPES = ("all", "movie", "show")

# Incremental stops after this many consecutive already-known items (recent
# first), mirroring music's "25 consecutive complete albums" early-stop.
INCREMENTAL_STOP_AFTER = 25
# Below this library size, an incremental scan falls back to a full pass (music
# does the same when the DB is too small to be worth an incremental).
INCREMENTAL_MIN_LIBRARY = 50


class VideoLibraryScanner:
    """Reads the active media server and upserts movies/shows into video.db."""

    def __init__(self, db, pause_workers=None, resume_workers=None):
        self.db = db
        self._lock = threading.Lock()
        self._status = {"state": "idle"}
        self._thread = None
        self._cancel = False
        # held while one title is filed, and while the video server is changed:
        # nothing is filed under the old one once its rows moved (#3176)
        self._filing = threading.RLock()
        self._reading = None            # the server the running scan reads
        self._switches = 0
        self._now_on = None
        # Optional hooks: pause enrichment workers while a scan runs, resume after
        # (injected by get_video_scanner; left None in tests so no engine spins up).
        self._pause_workers = pause_workers
        self._resume_workers = resume_workers

    def get_status(self) -> dict:
        with self._lock:
            return dict(self._status)

    def _set(self, **kw) -> None:
        with self._lock:
            self._status.update(kw)

    def cancel(self) -> dict:
        """Request the running scan to stop after the current item."""
        with self._lock:
            if self._status.get("state") == "scanning":
                self._cancel = True
                self._status["phase"] = "cancelling"
                return {"status": "cancelling"}
        return {"status": "idle"}

    def server_changed(self, server: str, move=None):
        """the video server becomes ``server``. a scan still reading another one
        stops, and ``move()`` (its rows follow, the pick is saved) runs with
        nothing being filed. what ``move`` returns, comes back."""
        with self._filing:
            self._switches += 1
            self._now_on = server
            with self._lock:
                if self._status.get("state") == "scanning" and self._reading not in (None, server):
                    self._cancel = True
                    self._status["phase"] = "cancelling"
                    self._status["error"] = "Stopped: the video server was changed"
            return move() if move else None

    def _file(self, write, *args, **kw) -> bool:
        """one write of the running scan, unless it was stopped meanwhile"""
        with self._filing:
            if self._cancel:
                return False
            write(*args, **kw)
            return True

    @staticmethod
    def _norm_mode(mode) -> str:
        return mode if mode in VALID_MODES else "full"

    @staticmethod
    def _norm_media_type(media_type) -> str:
        """'movie'|'show'|'all', accepting the friendly aliases the UI/config use."""
        m = str(media_type or "all").lower()
        if m in ("movie", "movies", "film", "films"):
            return "movie"
        if m in ("show", "shows", "tv", "series", "episode", "episodes"):
            return "show"
        return "all"

    def request_scan(self, source_factory, mode: str = "full", media_type: str = "all") -> dict:
        """Kick off a background scan. ``source_factory()`` returns a media
        source (or None if no video-capable server is connected). ``media_type``
        limits it to one library ('movie' / 'show'); 'all' does both."""
        mode = self._norm_mode(mode)
        media_type = self._norm_media_type(media_type)
        with self._lock:
            if self._status.get("state") == "scanning":
                return {"status": "in_progress"}
            self._cancel = False
            self._status = {"state": "scanning", "phase": "starting", "mode": mode,
                            "media_type": media_type, "started_at": time.time(),
                            "percent": None, "movies": 0, "shows": 0, "episodes": 0}
        self._thread = threading.Thread(
            target=self._run, args=(source_factory, mode, media_type), daemon=True)
        self._thread.start()
        return {"status": "started", "mode": mode, "media_type": media_type}

    def scan_sync(self, source_factory, mode: str = "full", media_type: str = "all") -> dict:
        """Run a scan inline (used by tests / callers that want to block).

        ``media_type`` limits the scan to one library: 'movie' or 'show' (TV);
        'all' (default) does both. Because the scanner is a process singleton, a
        scan that starts while another is running returns ``state='in_progress'``
        without stomping the live one — the caller should skip."""
        mode = self._norm_mode(mode)
        media_type = self._norm_media_type(media_type)
        with self._lock:
            if self._status.get("state") == "scanning":
                return {"state": "in_progress", "phase": "a video scan is already running"}
            self._cancel = False
            self._status = {"state": "scanning", "phase": "starting", "mode": mode,
                            "media_type": media_type, "started_at": time.time(),
                            "percent": None, "movies": 0, "shows": 0, "episodes": 0}
        self._run(source_factory, mode, media_type)
        return self.get_status()

    def scan_library_sync(self, source_factory, media_type: str, library: str,
                          mode: str = "read") -> dict:
        """read ONE server library inline (core/video/library_scan.py).
        ``source_factory()`` returns a source restricted to that library.

        mode 'read' (a library just switched on): every item upserted,
        enrichment kept, nothing pruned. 'incremental', 'full' and 'deep' are
        the three scans run on one library by hand (#2655): the same as a
        whole scan, kept inside that library. a deep scan only removes rows
        whose files all sit in that library's own folders, so another
        library's titles are never marked missing."""
        media_type = self._norm_media_type(media_type)
        if media_type == "all":
            raise ValueError("a one-library scan reads movies or shows, not both")
        picked = mode if mode in ("incremental", "full", "deep") else None
        with self._lock:
            if self._status.get("state") == "scanning":
                return {"state": "in_progress", "phase": "a video scan is already running"}
            self._cancel = False
            self._status = {"state": "scanning", "phase": "starting", "mode": picked or "full",
                            "media_type": media_type, "library": library,
                            "started_at": time.time(), "percent": None,
                            "movies": 0, "shows": 0, "episodes": 0}
        self._run(source_factory, picked or "full", media_type, one_library=True,
                  by_hand=picked is not None)
        return self.get_status()

    @staticmethod
    def _show_counts(shows, episodes, anime=None) -> dict:
        """the show counts a status carries: while an anime library is usable
        (``anime`` = (shows, episodes) on the anime side), anime apart and
        shows / episodes without it"""
        if anime is None:
            return {"shows": shows, "episodes": episodes}
        return {"shows": shows - anime[0], "episodes": episodes - anime[1],
                "anime": anime[0], "anime_episodes": anime[1]}

    def _finish_cancelled(self, movies, shows, episodes, anime=None) -> None:
        self._set(state="cancelled", phase="cancelled", finished_at=time.time(),
                  movies=movies, **self._show_counts(shows, episodes, anime))
        logger.info("Video scan cancelled at %d movies, %d shows", movies, shows)

    def _pause_for_scan(self) -> bool:
        """Pause enrichment workers for the duration of the scan. Best-effort —
        a failure here must never abort the scan."""
        if not self._pause_workers:
            return False
        try:
            self._pause_workers()
            return True
        except Exception:
            logger.debug("video scan: pausing enrichment workers failed", exc_info=True)
            return False

    def _resume_after_scan(self) -> None:
        if not self._resume_workers:
            return
        try:
            self._resume_workers()
        except Exception:
            logger.debug("video scan: resuming enrichment workers failed", exc_info=True)

    def _run(self, source_factory, mode: str = "full", media_type: str = "all",
             one_library: bool = False, by_hand: bool = False) -> None:
        # Enrichment steps aside for the scan (all modes, both entry points), and
        # the finally guarantees it resumes on success, cancel, or error.
        paused = self._pause_for_scan()
        self._reading = None
        switches = self._switches
        try:
            source = source_factory()
            if source is None:
                self._set(state="error", phase="no video library",
                          error="No video library to scan: connect Plex or Jellyfin, or set your "
                                "Movies and TV folders")
                return
            server = source.server_name
            with self._filing:
                self._reading = server
                # changed while this one was still connecting to the old server
                if self._switches != switches and server != self._now_on:
                    self._cancel = True
                    self._set(error="Stopped: the video server was changed")
            problem = getattr(source, "scan_problem", None)
            problem = problem(media_type) if problem else None
            if problem:
                logger.warning("Video scan (%s) can't run: %s", mode, problem)
                self._set(state="error", phase="no library", error=problem)
                return
            incremental = mode == "incremental"
            # soulsync's own folders (core/video/disk_source.py) are not a
            # server: there is no "recently added" list to read newest first
            # and stop early on, and no dates worth trusting. its quick scan
            # walks every folder and reads the titles whose listing changed,
            # and what the walk no longer finds is gone, so every mode prunes
            # (a row only goes when its files really are gone from disk, and an
            # unreachable folder stopped the scan above).
            disk = server == "soulsync"
            if one_library and disk:
                self._set(state="error", phase="no library",
                          error="Standalone has no server libraries to read one at a time")
                return
            # one library read on its own never prunes: the others weren't read
            do_prune = (mode == "deep" or disk) and not one_library
            # one library scanned deep by hand (#2655): its removals are fenced
            # to that library's own folders, the way the server sees them
            within = None
            if one_library and by_hand and mode == "deep":
                try:
                    within = [str(f.get("server") or "") for f in (source.library_folders() or [])]
                    within = [w for w in within if w.strip()]
                except Exception:   # noqa: BLE001 - no folders known: nothing is removed
                    within = []
                do_prune = bool(within)
            # Movies and TV are independent libraries — scan only the requested
            # kind(s) so a TV scan never pulls in (or prunes) movies, and vice-versa.
            do_movies = media_type in ("all", "movie")
            do_shows = media_type in ("all", "show")
            # FULL = a clean reset (clobber enrichment-owned fields). Incremental/deep
            # PRESERVE them, so a routine re-scan never wipes the TMDB-backfilled
            # `status` the airing watchlist relies on. (Only an explicit full resets.)
            # (one library added on its own keeps it too: its titles may
            # already be in the library from another one)
            # a library read when it is switched on keeps enrichment; a full
            # scan of one library picked by hand is the clean reset it says
            preserve = mode != "full" or (one_library and not by_hand)

            # Incremental on a near-empty library is pointless — fall back to a
            # full pass so the first scan actually populates (music does this).
            # (this server's own rows: another server's library says nothing
            # about how much of this one has been read)
            if incremental and not disk and (
                    len(self.db.server_ids("movies", server)) + len(self.db.server_ids("shows", server))
            ) < INCREMENTAL_MIN_LIBRARY:
                incremental = False

            # Modified-since delta: on incremental, ask the server for only what it
            # changed since our last scan — so a re-match / metadata edit on an EXISTING
            # item propagates, not just brand-new adds. No baseline yet → the source
            # uses its recent-window fallback (and the movie loop keeps the early-stop).
            since = None
            if incremental and not disk:
                ts = self.db.get_setting("video_last_scan_at")
                if ts:
                    try:
                        since = datetime.fromtimestamp(float(ts))
                    except (ValueError, TypeError):
                        since = None
            scan_started = time.time()

            # Totals up front so the progress bar shows a REAL percentage
            # (movies + shows are the unit; episodes ride along under each show).
            total = 0
            # the server's own count of each library, on a read of the whole of
            # it: what a scan has to match before it may remove a lot (#2488)
            server_totals: dict = {}
            try:
                scoped_counts = getattr(source, "counts_for_scan", None)
                if disk and scoped_counts:
                    c = scoped_counts(movies=do_movies, shows=do_shows)
                else:
                    c = source.counts(incremental=incremental) or {}
                total = (int(c.get("movies", 0) or 0) if do_movies else 0) + \
                        (int(c.get("shows", 0) or 0) if do_shows else 0)
                if not incremental and not disk:
                    server_totals = {k: int(c[k]) for k in ("movies", "shows") if c.get(k) is not None}
            except Exception:
                logger.debug("video scan: counts() unavailable; progress will be indeterminate")
            processed = 0
            prune_report: dict = {}
            failed = {"movies": 0, "shows": 0}

            def trusted(kind: str, read: int) -> bool:
                """a big removal is real when the server's own count of the
                library matches what this scan read, and none of it failed"""
                want = server_totals.get(kind)
                return want is not None and failed[kind] == 0 and read >= want and not self._cancel

            def pct():
                return round(processed / total * 100) if total else None

            # the server shortcuts below (re-upsert a known id, stop after a run
            # of known ones) are for a newest-first server read, never the disk
            quick = incremental and not disk
            known_movies = self.db.server_ids("movies", server) if (quick and do_movies) else set()
            known_shows = self.db.server_ids("shows", server) if (quick and do_shows) else set()
            known_eps = self.db.server_ids("episodes", server) if (quick and do_shows) else set()

            from core.background_work.governor import yield_scan_batch

            # ── Movies ── (skipped entirely on a TV-only scan)
            seen_movies: set[str] = set()
            movie_paths: set[str] = set()
            movies = 0
            removed_m = 0
            if do_movies:
                self._set(phase="scanning movies", total=total, percent=pct())
                consec = 0
                stream = source.iter_movies(incremental=incremental, since=since)
                for position, item in enumerate(stream):
                    if position and position % 64 == 0:
                        yield_scan_batch()
                    if self._cancel:
                        return self._finish_cancelled(movies, 0, 0)
                    sid = str(item["server_id"])
                    # a recycled title the media server indexed (#2526): never media
                    if item_in_soulsync_folder(item):
                        continue
                    # a kept movie whose old copy also sits in the bin: only the real file
                    item = strip_soulsync_files(item)
                    # the same file listed again under another id (two server
                    # libraries over one folder): one movie, one card (#2642)
                    paths = _file_paths(item)
                    if paths and paths <= movie_paths:
                        continue
                    movie_paths |= paths
                    # Known already: re-upsert it anyway (don't skip) so a metadata
                    # change on an existing movie — e.g. a Plex re-match that fixed a bad
                    # title — actually propagates. In DELTA mode the source already
                    # returned only what changed since last scan, so process them all. In
                    # the recent-window fallback (no baseline) we keep the count-based
                    # early-stop. Either way a re-upsert isn't tallied as a NEW movie.
                    if quick and sid in known_movies:
                        # on the server: what release_held needs (an incremental never prunes)
                        seen_movies.add(sid)
                        try:
                            if not self._file(self.db.upsert_movie, server, item, preserve_enrichment=preserve):
                                return self._finish_cancelled(movies, 0, 0)
                        except Exception:
                            logger.exception("video scan: re-upsert movie %s", sid)
                        if since is None:
                            consec += 1
                            if consec >= INCREMENTAL_STOP_AFTER:
                                break
                        continue
                    consec = 0
                    try:
                        if not self._file(self.db.upsert_movie, server, item, preserve_enrichment=preserve):
                            return self._finish_cancelled(movies, 0, 0)
                    except Exception:
                        logger.exception("video scan: skipping movie %s", sid)
                        failed["movies"] += 1
                        continue
                    seen_movies.add(sid)
                    movies += 1
                    processed += 1
                    if movies % 10 == 0:
                        self._set(movies=movies, percent=pct())
                self._set(movies=movies, percent=pct())
                if self._cancel:
                    return self._finish_cancelled(movies, 0, 0)
                # the disk walk passed every title, read or not: none of them is gone
                seen_movies |= {str(i) for i in getattr(source, "walked", lambda _t: set())("movies")}
                # a title a held removal waits on that the server has again stays (#2488)
                self.db.release_held("movies", server, seen_movies)
                # Prune ONLY on a deep scan, and only when we actually saw items —
                # so a transient empty response can never wipe the library. The prune
                # runs AFTER the bar fills, and a big cleanup (many orphaned rows +
                # cascades) takes a few seconds — surface a phase so the UI shows
                # "cleaning up", not a stuck 100%.
                if do_prune and seen_movies:
                    self._set(phase="cleaning up removed movies", percent=pct())
                if do_prune and seen_movies:
                    prune_report["movies"] = self.db.prune_missing_report(
                        "movies", server, seen_movies, trusted=trusted("movies", movies), within=within)
                    removed_m = prune_report["movies"]["removed"]

            # ── Shows ── (skipped entirely on a movie-only scan)
            seen_shows: set[str] = set()
            show_paths: set[str] = set()
            shows = 0
            episodes = 0
            removed_s = 0
            # while an anime library is usable anime is counted apart: each
            # show by its row as it is filed, then again once the scan has
            # stamped which library each show's files sit in
            anime_on = do_shows and self.db.anime_side_on()
            filed: dict[str, int] = {}          # server id -> episodes, for that recount
            anime = [0, 0] if anime_on else None
            if do_shows:
                self._set(phase="scanning shows")
                consec = 0
                stream = source.iter_shows(incremental=incremental, since=since)
                for position, show in enumerate(stream):
                    if position and position % 64 == 0:
                        yield_scan_batch()
                    if self._cancel:
                        return self._finish_cancelled(movies, shows, episodes, anime)
                    sid = str(show["server_id"])
                    # the "Ss Recycle" show of #2526: soulsync's own bin, never a show
                    if item_in_soulsync_folder(show):
                        continue
                    # episodes (or copies) that are only in the bin aren't the show's
                    show = strip_soulsync_files(show)
                    # the same folder listed again under another id (two server
                    # libraries over one folder): one show, one card (#2855)
                    paths = _show_file_paths(show)
                    if paths and paths <= show_paths:
                        continue
                    show_paths |= paths
                    # In DELTA mode the source only returned shows that changed since the
                    # last scan, so re-upsert every one (apply the change). Only the
                    # recent-window fallback uses the 'skip fully-present + early-stop'
                    # optimisation below.
                    if quick and since is None:
                        # A known show is 'complete' only when we already have EVERY
                        # episode. Skip only fully-present shows, and stop after a run.
                        ep_ids = [str(e.get("server_id")) for s in show.get("seasons", [])
                                  for e in s.get("episodes", []) if e.get("server_id")]
                        complete = sid in known_shows and all(eid in known_eps for eid in ep_ids)
                        if complete:
                            seen_shows.add(sid)
                            consec += 1
                            if consec >= INCREMENTAL_STOP_AFTER:
                                break
                            continue
                    consec = 0
                    try:
                        if not self._file(self.db.upsert_show_tree, server, show, preserve_enrichment=preserve):
                            return self._finish_cancelled(movies, shows, episodes, anime)
                    except Exception:
                        logger.exception("video scan: skipping show %s", sid)
                        failed["shows"] += 1
                        continue
                    seen_shows.add(sid)
                    shows += 1
                    eps = sum(len(s.get("episodes", [])) for s in show.get("seasons", []))
                    episodes += eps
                    if anime is not None:
                        filed[sid] = eps
                        if self.db.anime_side_server_ids(server, [sid]):
                            anime[0] += 1
                            anime[1] += eps
                    processed += 1
                    self._set(**self._show_counts(shows, episodes, anime), percent=pct())
                if self._cancel:
                    return self._finish_cancelled(movies, shows, episodes, anime)
                seen_shows |= {str(i) for i in getattr(source, "walked", lambda _t: set())("shows")}
                self.db.release_held("shows", server, seen_shows)
                # Final prune (the one that delays "done" on a deep scan) — show it.
                if do_prune and seen_shows:
                    self._set(phase="cleaning up removed shows", percent=100)
                if do_prune and seen_shows:
                    prune_report["shows"] = self.db.prune_missing_report(
                        "shows", server, seen_shows, trusted=trusted("shows", shows), within=within)
                    removed_s = prune_report["shows"]["removed"]

            # Profiles linked to their own Plex account get their own watch state
            # (#1941): the scan above read the server account's. Same libraries,
            # same window: an incremental reads what was viewed since the last
            # scan, anything else reads it all.
            if server == "plex":
                self._set(phase="reading members' watch state")
                try:
                    from core.video.member_watch import sync_member_watch_state
                    sync_member_watch_state(self.db, source,
                                            since=since if incremental else None,
                                            media_type=media_type)
                except Exception:   # noqa: BLE001 - never fails the scan itself
                    logger.exception("video scan: member watch state pass failed")

            # Record the scan baseline (its START time, so a change made mid-scan is
            # caught next run) — the next incremental deltas from here. Only when the
            # whole library was read (all media types), so a movie-only scan can't
            # advance the baseline past unseen show changes.
            # (never once the server was changed: the new one's first quick scan
            # would read only what changed since, and leave it mostly empty)
            if media_type == "all":
                try:
                    if not self._file(self.db.set_setting, "video_last_scan_at", str(scan_started)):
                        return self._finish_cancelled(movies, shows, episodes, anime)
                except Exception:
                    logger.debug("video scan: could not persist last-scan baseline", exc_info=True)

            # which video library (#2029) each title's files sit in, by folder
            try:
                from core.video.libraries import attribute_files
                attribute_files(self.db)
            except Exception:   # noqa: BLE001 - never fails the scan itself
                logger.exception("video scan: library attribution failed")
            if anime is not None and filed:
                on_side = self.db.anime_side_server_ids(server, list(filed))
                anime = [len(on_side), sum(filed[sid] for sid in on_side)]

            # home videos (core/video/home_videos.py) are read on their own
            # thread after a whole-library scan: never matched, so never in
            # the rows above
            if media_type == "all":
                try:
                    from core.video import home_videos
                    home_videos.scan_async(self.db)
                except Exception:   # noqa: BLE001 - never fails the scan itself
                    logger.debug("video scan: home videos not started", exc_info=True)

            # plex and jellyfin as one library (core/video/server_links.py):
            # the other server is read on its own thread once this scan's rows
            # are in. off unless linking is switched on.
            try:
                if not one_library:   # the next whole scan links what one library added
                    from core.video import server_links
                    server_links.run_async(self.db, incremental=incremental, since=since)
            except Exception:   # noqa: BLE001 - never fails the scan itself
                logger.debug("video scan: server link pass not started", exc_info=True)

            # one file, two movie cards (#2642): a server that listed it twice,
            # or soulsync's own row the server never took over
            if do_movies:
                try:
                    twins = self.db.movies_sharing_a_file(server)
                    if twins:
                        n = self.db.drop_title_rows("movie", twins)
                        logger.info("video scan: forgot %d movie row(s) holding a file another row has", n)
                except Exception:   # noqa: BLE001 - never fails the scan itself
                    logger.debug("video scan: duplicate movie cleanup failed", exc_info=True)
            if do_shows:
                try:
                    twins = self.db.shows_sharing_a_file(server)
                    if twins:
                        n = self.db.drop_title_rows("show", twins)
                        logger.info("video scan: forgot %d show row(s) whose files another row has", n)
                except Exception:   # noqa: BLE001 - never fails the scan itself
                    logger.debug("video scan: duplicate show cleanup failed", exc_info=True)
                # a copy the server still lists at a path its file moved away
                # from (#2663): no copy at all, while the moved one is there
                try:
                    from core.video.stale_copies import forget_stale_movies
                    forget_stale_movies(self.db, server)
                except Exception:   # noqa: BLE001 - never fails the scan itself
                    logger.debug("video scan: moved-away copy check failed", exc_info=True)

            # rows a media server made out of soulsync's own folders, from
            # before the bin was hidden: forgotten (rows only, the recycled
            # files stay in the bin and can still be restored) (#2526)
            try:
                bins = self.db.titles_in_soulsync_folders()
                for kind in ("movie", "show"):
                    if bins.get(kind):
                        n = self.db.drop_title_rows(kind, bins[kind])
                        logger.info("video scan: forgot %d %s row(s) that were soulsync's own "
                                    "recycle/staging folders", n, kind)
                # and single copies of kept titles that point into the bin
                files = self.db.drop_files_in_soulsync_folders()
                if files:
                    logger.info("video scan: forgot %d file row(s) inside soulsync's own folders", files)
            except Exception:   # noqa: BLE001 - never fails the scan itself
                logger.debug("video scan: bin row cleanup failed", exc_info=True)

            # stream folders (#2565): matched against the library just read, so
            # a title the scan brought in picks up its .strm or link
            try:
                from core.settings import config_manager
                from core.video import stream_links
                roots = stream_links.stream_paths(config_manager.get)
                if roots:
                    stream_links.scan(self.db, roots)
            except Exception:   # noqa: BLE001 - never fails the scan itself
                logger.debug("video scan: stream folders not read", exc_info=True)

            # what reconciling found, removed and kept, and why it kept any (#2488)
            self._set(state="done", phase="complete", finished_at=time.time(),
                      movies=movies, **self._show_counts(shows, episodes, anime), percent=100,
                      removed=removed_m + removed_s,
                      kept=sum(r.get("kept", 0) for r in prune_report.values()),
                      prune=prune_report)
            logger.info("Video scan (%s) complete: %d movies, %d shows, %d episodes (%d pruned)",
                        mode, movies, shows, episodes, removed_m + removed_s)
        except Exception as e:  # noqa: BLE001 - report any failure to the UI
            logger.exception("Video library scan failed")
            self._set(state="error", phase="failed", error=str(e))
        finally:
            # the library manager's summed-up rows describe the library the
            # scan just changed underneath them
            try:
                from core.video import library_manager
                # the old rows keep answering while each side is summed again
                # in the background: the open page never waits on a cold build
                library_manager.expire()
            except Exception:   # noqa: BLE001 - a stale page is not a failed scan
                logger.debug("library manager not told about the scan", exc_info=True)
            # your library's folders: a library just read can bring a new
            # folder and new files to count, so the next look asks again
            try:
                from core.video import drive_map
                drive_map.forget_server_folders()
            except Exception:   # noqa: BLE001
                logger.debug("drive map folders not cleared", exc_info=True)
            # skip markers: the .edl files beside the videos are read back
            # (a stat each when nothing changed), and new files join the queue
            try:
                from core.video.markers.job import peek_job
                job = peek_job()
                if job is not None:
                    job.after_scan()
            except Exception:   # noqa: BLE001
                logger.debug("marker job not told about the scan", exc_info=True)
            if paused:
                self._resume_after_scan()


# Module-level singleton, bound to the (single) video DB.
_scanner = None
_scanner_lock = threading.Lock()


def _file_paths(item: dict) -> set:
    """the full paths of a scanned movie's files"""
    out = set()
    for f in (item.get("files") or ([item["file"]] if item.get("file") else [])):
        p = (f.get("relative_path") or f.get("path")) if isinstance(f, dict) else f
        if p:
            out.add(str(p))
    return out


def _show_file_paths(item: dict) -> set:
    """the full paths of a scanned show's episode files"""
    out = set()
    for se in item.get("seasons") or []:
        for ep in se.get("episodes") or []:
            out |= _file_paths(ep)
    return out


def _engine_pause_for_scan() -> None:
    from core.video.enrichment.engine import get_video_enrichment_engine
    get_video_enrichment_engine().pause_for_scan()


def _engine_resume_after_scan() -> None:
    from core.video.enrichment.engine import get_video_enrichment_engine
    get_video_enrichment_engine().resume_after_scan()


def peek_video_scanner():
    """the scanner when there is one; None: nothing was ever scanned"""
    return _scanner


def get_video_scanner(db) -> VideoLibraryScanner:
    global _scanner
    if _scanner is None:
        with _scanner_lock:
            if _scanner is None:
                _scanner = VideoLibraryScanner(
                    db, pause_workers=_engine_pause_for_scan,
                    resume_workers=_engine_resume_after_scan)
    return _scanner
