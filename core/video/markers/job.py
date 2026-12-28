"""the marker job: finds intros, credits and recaps in the background.

one file at a time, under nice/ionice with one ffmpeg thread. it waits
while a library scan runs or anything holds the background pause (a sync,
a music scan), and steps aside when a stream needs the machine (the
governor, core/background_work: a conversion on the cpu, a buffering player,
a busy cpu), paused mid-file on the spot. "When it runs" (``video_markers_when``):

  idle    (default) whenever the streams leave room
  night   the backlog only from 01:00 to 07:00; a "Find intros now", a
          first play or a file added in the last two days goes any time
          there's room
  always  even when a stream is converting (a big box)

the queue, best first: "Find intros now" and first plays, files added in
the last two weeks, shows and movies someone watches, then the newest.
each file is one step, written down as it goes (video_analysis_state), so a
restart carries on where it was; a file that fails three times is parked
with its error, never retried forever. after each file the season (or the
movie) is matched again and the .edl files of every file whose markers
changed are rewritten when its library allows it.

after a scan the job also re-reads the .edl files beside the library's
files (a stat each when nothing changed), so markers someone dropped in
by hand, or comskip's, show up.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.background_work.live_counts import CAUGHT_UP
from database.video_database import FILE_LIBRARY_SQL
from utils.logging_config import get_logger

from . import service, store

logger = get_logger("video.markers.job")

ENABLED = "video_markers_enabled"
WHEN = "video_markers_when"
SWEEP_AFTER = "video_markers_sidecar_sweep_after"
MAX_ATTEMPTS = 3
FIND_NOW = 100
FIRST_PLAY = 10


class MarkerJob:
    def __init__(self, db, *, ffmpeg=None, fpcalc=None, idle_check=None, busy_check=None, clock=None):
        self.db = db
        self._ffmpeg = ffmpeg
        self._fpcalc = fpcalc
        self._idle_check = idle_check
        self._busy_check = busy_check
        self._clock = clock or datetime.now
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.paused = False
        self.current: Optional[Dict[str, Any]] = None
        self.waiting: Optional[str] = None
        self.stats = {"done": 0, "failed": 0, "markers_changed": 0}
        self.last_error: Optional[str] = None
        # (counts by status, files, files with markers): the live strip reads
        # the last ones and never waits on the count
        from core.background_work.live_counts import LiveCounts
        self._counts = LiveCounts(self._count_now, "video-markers")

    # ── tools ────────────────────────────────────────────────────────────
    def ffmpeg(self) -> Optional[str]:
        if self._ffmpeg is not None:
            return self._ffmpeg or None
        from core.player.transcode import ffmpeg_path
        return ffmpeg_path()

    def fpcalc(self) -> Optional[str]:
        if self._fpcalc is not None:
            return self._fpcalc or None
        from .audio import fpcalc_path
        return fpcalc_path()

    # ── settings ─────────────────────────────────────────────────────────
    def _setting(self, key: str, default: str) -> str:
        try:
            v = self.db.get_setting(key)
        except Exception:  # noqa: BLE001
            v = None
        return str(v) if v not in (None, "") else default

    def enabled(self) -> bool:
        return self._setting(ENABLED, "1") == "1"

    def when(self) -> str:
        v = self._setting(WHEN, "idle")
        return v if v in ("idle", "night", "always") else "idle"

    # ── lifecycle ────────────────────────────────────────────────────────
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        try:
            n = store.recover(self.db)
            if n:
                logger.info("marker job: %d file(s) that were mid-analysis go back in the queue", n)
        except Exception:  # noqa: BLE001
            logger.debug("marker job recover failed", exc_info=True)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="video-markers", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False
        self._wake.set()

    def poke(self) -> None:
        """something new to do: look now instead of at the next tick"""
        self._wake.set()

    def _sleep(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                did = self.tick()
            except Exception:  # noqa: BLE001 - the loop never dies
                logger.exception("marker job tick failed")
                did = False
            self._sleep(2.0 if did else 30.0)

    # ── when to work ─────────────────────────────────────────────────────
    def busy(self) -> Optional[str]:
        """why it should wait now, or None"""
        if self._busy_check is not None:
            return self._busy_check()
        try:
            from core import background_pause
            if background_pause.holders():
                return "a scan or a sync is running"
        except Exception:  # noqa: BLE001
            pass
        try:
            from core.video.scanner import get_video_scanner
            if get_video_scanner(self.db).get_status().get("state") == "scanning":
                return "a library scan is running"
            from core.video import library_scan
            if any(v.get("state") in ("queued", "scanning", "reading") for v in library_scan.status().values()):
                return "a library scan is running"
        except Exception:  # noqa: BLE001
            pass
        return None

    def idle(self) -> bool:
        if self._idle_check is not None:
            return self._idle_check()
        try:
            from core.player import presence
            return not presence.everyone()
        except Exception:  # noqa: BLE001
            return True

    def room(self) -> Optional[str]:
        """why the machine has no room for this now, or None. the governor
        (core/background_work) watches the streams: one song or a direct play
        no longer stops a season's intros, a conversion on the cpu or a
        buffering player does. a test hands its own idle check instead"""
        if self._idle_check is not None:
            return None if self._idle_check() else "someone is watching"
        try:
            from core.background_work import HEAVY, get_governor
            return get_governor().gate("markers", HEAVY)
        except Exception:  # noqa: BLE001 - no governor: the old rule
            return None if self.idle() else "someone is watching"

    def _night(self) -> bool:
        h = self._clock().hour
        return 1 <= h < 7

    def only_urgent(self) -> bool:
        """"night" and it's day: the backlog waits, what someone asked for doesn't"""
        return self.when() == "night" and not self._night()

    # ── the queue ────────────────────────────────────────────────────────
    def _disabled_libraries(self) -> List[int]:
        return [lib["id"] for lib in service._libraries(self.db)
                if not (lib.get("options") or {}).get("markers", True)]

    def _main_ids(self) -> Dict[str, int]:
        out = {}
        for kind in ("movie", "show"):
            lib = service.library_for(self.db, kind, None)
            out[kind] = int(lib["id"]) if lib else -1
        return out

    def _claimed(self) -> set:
        """media file ids a paired Processync worker holds a live
        markers lease on (core/workers, in the music database). the
        same file is never analyzed in two places at once; workers are
        an accelerator, never a dependency: any trouble reading the
        claims reads as no claims."""
        try:
            from core.workers.store import live_claimed_media_ids
            from database.music_database import get_database
            with get_database()._get_connection() as conn:
                return live_claimed_media_ids(conn, "markers")
        except Exception:  # noqa: BLE001
            return set()

    def next_file(self, *, urgent_only: bool = False, exclude: Any = None) -> Optional[int]:
        files = self.next_files(1, urgent_only=urgent_only, exclude=exclude)
        return files[0] if files else None

    def next_files(self, limit: int, *, urgent_only: bool = False, exclude: Any = None) -> List[int]:
        """the head of the queue, best first"""
        off = self._disabled_libraries()
        main = self._main_ids()
        where_off = ""
        args: List[Any] = [store.ANALYZER_VERSION]
        skip = {int(x) for x in (exclude or ())} | self._claimed()
        where_skip = ""
        if skip:
            where_skip = " AND f.id NOT IN (SELECT value FROM json_each(?))"
        if off:
            # the file's own library (#2501): a 4K file of a movie that is
            # in Movies too follows Movies 4K's switch
            lib = FILE_LIBRARY_SQL[:-1]       # COALESCE(... , s.video_library_id
            where_off = (" AND " + lib + ", CASE WHEN f.movie_id "
                         "IS NOT NULL THEN ? ELSE ? END) NOT IN (%s)" % ",".join("?" * len(off)))
            args += [main["movie"], main["show"], *off]
        if skip:
            args.append(json.dumps(sorted(skip)))
        urgent = (" AND (COALESCE(st.priority, 0) > 0 OR f.added_at >= datetime('now', '-2 days'))"
                  if urgent_only else "")
        with store.connect(self.db) as conn:
            rows = conn.execute(
                "SELECT f.id FROM media_files f "  # noqa: S608
                "LEFT JOIN video_analysis_state st ON st.media_file_id = f.id AND st.task = 'markers' "
                "LEFT JOIN movies m ON m.id = f.movie_id "
                "LEFT JOIN episodes e ON e.id = f.episode_id "
                "LEFT JOIN shows s ON s.id = e.show_id "
                "WHERE f.video_id IS NULL AND (st.media_file_id IS NULL OR st.status = 'pending' "
                "OR (st.status = 'done' AND COALESCE(st.analyzer_version, 0) < ?))"
                + where_off + where_skip + urgent +
                " ORDER BY COALESCE(st.priority, 0) DESC, "
                "(f.added_at >= datetime('now', '-14 days')) DESC, "
                "(COALESCE(m.play_count, s.watched_episodes, 0) > 0) DESC, f.added_at DESC, f.id DESC "
                "LIMIT ?", [*args, int(limit)]).fetchall()
        return [int(r[0]) for r in rows]

    # ── one step ─────────────────────────────────────────────────────────
    def tick(self) -> bool:
        self.waiting = None
        if self.paused:
            self.waiting = "paused"
            return False
        if not self.enabled():
            self.waiting = "switched off"
            return False
        from core.video import background_gate
        if background_gate.paused():
            # nobody uses the video side and an admin paused it (#2523)
            self.waiting = "paused"
            return False
        why = self.busy()
        if why:
            self.waiting = why
            return False
        mode = self.when()
        if mode != "always":
            why = self.room()
            if why:
                self.waiting = why
                return False
        urgent_only = self.only_urgent()
        ffmpeg = self.ffmpeg()
        if not ffmpeg:
            self.waiting = "ffmpeg isn't installed"
            return False
        fid = self.next_file(urgent_only=urgent_only)
        if fid is None:
            if self.sweep_sidecars():
                return True
            self.waiting = "waiting for the night window" if urgent_only else CAUGHT_UP
            return False
        self.process(fid, ffmpeg)
        return True

    def process(self, file_id: int, ffmpeg: str) -> None:
        ctx = service.file_ctx(self.db, file_id)
        if ctx is None:
            store.mark(self.db, file_id, "markers", "failed", error="not a movie or episode file")
            return
        self.current = {"file_id": file_id, "kind": ctx.kind, "item_id": ctx.item_id,
                        "started": time.time()}
        opts = service.options_for(self.db, ctx)
        store.mark(self.db, file_id, "markers", "running", count_attempt=True)
        try:
            service.read_outside(self.db, ctx)
            result = service.reusable(self.db, ctx, opts)
            if result is None:
                result = service.analyze(self.db, ctx, ffmpeg, self.fpcalc(),
                                         recaps=bool(opts.get("markers_recaps")) and not ctx.is_movie,
                                         should_stop=self._stop.is_set)
            changed = service.finish_analysis(self.db, ctx, result)
            self.stats["done"] += 1
            self.stats["markers_changed"] += len(changed)
        except InterruptedError:
            store.mark(self.db, file_id, "markers", "pending")
        except Exception as e:  # noqa: BLE001 - one bad file never stops the job
            msg = str(e)[:300] or e.__class__.__name__
            self.last_error = msg
            # the attempt was already counted by the 'running' mark
            # above, so the park check reads it back, as before
            st = store.state(self.db, file_id) or {}
            parked = int(st.get("attempts") or 0) >= MAX_ATTEMPTS
            store.mark(self.db, file_id, "markers", "failed" if parked else "pending", error=msg)
            if not parked:
                with store.connect(self.db) as conn:
                    conn.execute("UPDATE video_analysis_state SET priority = -1 "
                                 "WHERE media_file_id = ? AND task = 'markers'", (file_id,))
            self.stats["failed"] += 1
            logger.info("marker analysis of file %s failed (%s)%s", file_id, msg,
                        "; parked" if parked else "")
        finally:
            self.current = None

    # ── .edl read-back after a scan ──────────────────────────────────────
    def after_scan(self) -> None:
        try:
            self.db.set_setting(SWEEP_AFTER, "0")
        except Exception:  # noqa: BLE001
            return
        self.poke()

    def sweep_sidecars(self, batch: int = 200) -> bool:
        """read the next batch of .edl files; False when there's no sweep due"""
        raw = self._setting(SWEEP_AFTER, "")
        if raw == "":
            return False
        try:
            after = int(raw)
        except ValueError:
            after = 0
        with store.connect(self.db) as conn:
            ids = [int(r[0]) for r in conn.execute(
                "SELECT id FROM media_files WHERE id > ? AND video_id IS NULL ORDER BY id LIMIT ?",
                (after, batch))]
        for fid in ids:
            if self._stop.is_set():
                break
            ctx = service.file_ctx(self.db, fid)
            if ctx is not None and ctx.local:
                try:
                    if service.read_sidecar(self.db, ctx):
                        service.write_sidecar(self.db, ctx)
                except Exception:  # noqa: BLE001
                    logger.debug("sidecar read-back failed for %s", fid, exc_info=True)
            after = fid
        self.db.set_setting(SWEEP_AFTER, str(after) if len(ids) == batch else "")
        return bool(ids)

    # ── what the UI shows ────────────────────────────────────────────────
    def _count_now(self) -> tuple:
        with store.connect(self.db) as conn:
            counts = {r[0]: int(r[1]) for r in conn.execute(
                "SELECT status, COUNT(*) FROM video_analysis_state WHERE task = 'markers' GROUP BY status")}
            total = int(conn.execute("SELECT COUNT(*) FROM media_files WHERE video_id IS NULL").fetchone()[0])
            with_markers = int(conn.execute(
                "SELECT COUNT(DISTINCT media_file_id) FROM video_segments").fetchone()[0])
        return counts, total, with_markers

    def status(self, max_age: float = 0, counts: bool = True) -> Dict[str, Any]:
        """``max_age``: counts this many seconds old will do (the live strip
        asks every few seconds)"""
        got = self._counts.get(max_age) if counts else None
        if got is None:
            # still being counted (the live strip's first ask): no numbers yet
            total = done = failed = queued = with_markers = None
        else:
            counts, total, with_markers = got
            done, failed = counts.get("done", 0), counts.get("failed", 0)
            queued = max(0, total - done - failed)
        return {"enabled": self.enabled(), "when": self.when(), "paused": self.paused,
                "running": bool(self._thread and self._thread.is_alive()),
                "current": self.current, "waiting": self.waiting,
                "files": total, "done": done, "failed": failed,
                "queued": queued,
                "with_markers": with_markers, "fpcalc": bool(self.fpcalc()),
                "last_error": self.last_error, "session": dict(self.stats)}


_job: Optional[MarkerJob] = None
_job_lock = threading.Lock()


def job_for(db) -> MarkerJob:
    """the running job when it reads this database, else one to ask. a paired
    worker's queue goes by its pause and its night hours"""
    running = _job
    return running if running is not None and running.db is db else MarkerJob(db)


def get_job(db=None) -> MarkerJob:
    global _job
    with _job_lock:
        if _job is None:
            if db is None:
                from api.video import get_video_db
                db = get_video_db()
            _job = MarkerJob(db)
        return _job


def peek_job() -> Optional[MarkerJob]:
    return _job
