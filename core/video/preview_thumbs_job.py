"""the background job that makes video preview thumbnails
(core/video/preview_thumbs.py), library by library as each one says
(its preview_thumbs option: off, new, played, all). youtube videos follow
video_thumbs.youtube.

the order, looked at again before every video:
  1. a video someone just started (``bump``), when its library allows it
  2. videos added in the last two weeks, newest first
  3. titles people watch
  4. the rest, newest first
"new" counts from when the job first ran (video_thumbs.since), so turning
it on never sweeps an existing library by surprise.

it runs through the governor (core/background_work): a stream that needs the
machine pauses it mid-video. a file that fails is tried three times, a day
apart; a file with no room anywhere waits a day and is looked at again. a
video that already has thumbnails (jellyfin's, or ours from before) is
counted done, never made again. a file that can't be reached (a nas that's
off) isn't a failure: the next pass tries again, and a run of them, or of
failures, rests the job a while.
"""

from __future__ import annotations

import collections
import os
import threading
import time
from typing import Any, Dict, List, Optional

from core.background_work.live_counts import CAUGHT_UP
from database.video_database import FILE_LIBRARY_SQL
from utils.logging_config import get_logger

from core.background_work.proc import Cancelled

from . import preview_thumbs as PT

logger = get_logger("video.preview_thumbs_job")

SINCE_KEY = "video_thumbs.since"
YOUTUBE_KEY = "video_thumbs.youtube"
ENABLED_KEY = "video_thumbs.enabled"
MAX_ATTEMPTS = 3
RETRY_AFTER_S = 24 * 3600
BATCH = 300
UNREACHABLE_RETRY_S = 3600
UNREACHABLE_STREAK = 3
FAIL_STREAK = 5
REST_S = 600
REST_MAX_S = 6 * 3600


def _cfg(key: str, default: Any) -> Any:
    try:
        from core.settings import config_manager
        v = config_manager.get(key, default)
        return default if v in (None, "") else v
    except Exception:  # noqa: BLE001
        return default


def _set(key: str, value: Any) -> None:
    try:
        from core.settings import config_manager
        config_manager.set(key, value)
    except Exception:  # noqa: BLE001
        logger.debug("couldn't save %s", key, exc_info=True)


def _ts(v: Any) -> float:
    from datetime import datetime, timezone
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00").replace(" ", "T")).replace(
            tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def record_state(db: Any, name: str, size: int, status: str, *, location=None, nbytes=0,
                 error=None, clock=None) -> None:
    """one video_preview_thumbs row, with ThumbsJob._record's exact
    semantics (attempts increments only on the failed transition). the
    remote (Processync) path records through here too, so a worker's
    outcome and a local one are the same row."""
    now = (clock or time.time)()
    with db._get_connection() as conn:
        conn.execute(
            """INSERT INTO video_preview_thumbs (file_name, size_bytes, status, location, bytes, attempts,
                                                 error, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(file_name, size_bytes) DO UPDATE SET status = excluded.status,
                   location = excluded.location, bytes = excluded.bytes, error = excluded.error,
                   updated_at = excluded.updated_at,
                   attempts = CASE WHEN excluded.status = 'failed' THEN attempts + 1 ELSE attempts END""",
            (name, int(size), status, location, int(nbytes), 1 if status == "failed" else 0, error,
             now))
        conn.commit()


def claimed_media_ids() -> set:
    """media file ids a paired Processync worker holds a live
    thumbnails lease on (core/workers, in the music database). the same
    video is never thumbnailed in two places at once; workers are an
    accelerator, never a dependency: any trouble reading the claims
    reads as no claims."""
    try:
        from core.workers.store import claimed_media_ids as _claimed_media_ids
        return _claimed_media_ids("thumbnails")
    except Exception:  # noqa: BLE001
        return set()


class ThumbsJob:
    def __init__(self, db: Any, *, resolve=None, make=None, gate=None, modes=None, clock=None):
        self.db = db
        self._resolve = resolve
        self._make = make
        self._gate = gate
        self._modes = modes
        self._clock = clock or time.time
        self.running = False
        self.paused = False
        self.waiting: Optional[str] = None
        self.current: Optional[Dict[str, Any]] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._bumped: "collections.OrderedDict[str, float]" = collections.OrderedDict()
        self._offset = 0
        self._top = 0
        self.stats = {"made": 0, "failed": 0, "skipped": 0, "bytes": 0, "started": time.time()}
        # (counts by status, fallback bytes): the live strip reads the last
        # ones and never waits on the count
        from core.background_work.live_counts import LiveCounts
        self._counts = LiveCounts(self._count_now, "video-thumbnails")
        self._unreachable: Dict[tuple, float] = {}  # (name, size) -> when it couldn't be reached
        self._miss_streak = 0
        self._fail_streak = 0
        self._rest_until = 0.0
        self._rest_why: Optional[str] = None

    # ── settings ──
    def enabled(self) -> bool:
        return str(_cfg(ENABLED_KEY, True)).lower() not in ("0", "false", "off", "no")

    def since(self) -> float:
        v = _cfg(SINCE_KEY, None)
        if v is None:
            v = self._clock()
            _set(SINCE_KEY, v)
        return float(v)

    def _library_modes(self) -> Dict[int, str]:
        if self._modes is not None:
            return self._modes()
        out = {}
        try:
            from core.video.markers.service import _libraries
            for lib in _libraries(self.db):
                out[int(lib["id"])] = (lib.get("options") or {}).get("preview_thumbs", "new")
        except Exception:  # noqa: BLE001
            logger.debug("library options unreadable", exc_info=True)
        return out

    def _main_library(self, kind: str) -> Optional[int]:
        try:
            from core.video.markers.service import library_for
            lib = library_for(self.db, kind, None)
            return int(lib["id"]) if lib else None
        except Exception:  # noqa: BLE001
            return None

    def mode_for(self, row: Dict[str, Any], modes: Dict[int, str]) -> str:
        if row.get("video_id"):
            v = str(_cfg(YOUTUBE_KEY, "new"))
            return v if v in ("off", "new", "played", "all") else "new"
        lib = row.get("library_id")
        if lib is None:
            lib = self._main_library("movie" if row.get("movie_id") else "show")
        return modes.get(int(lib), "new") if lib is not None else "new"

    # ── lifecycle ──
    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="video-thumbnails")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self.running = False

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False
        self._wake.set()

    def bump(self, local_path: str) -> None:
        """someone started this video: make its thumbnails next"""
        if not local_path:
            return
        with self._lock:
            self._bumped[str(local_path)] = self._clock()
            self._bumped.move_to_end(str(local_path), last=False)
            while len(self._bumped) > 100:
                self._bumped.popitem(last=True)
        self._wake.set()

    # ── the record ──
    def _states(self, keys: List[tuple]) -> Dict[tuple, Dict[str, Any]]:
        if not keys:
            return {}
        out = {}
        with self.db._get_connection() as conn:
            for i in range(0, len(keys), 400):
                chunk = keys[i:i + 400]
                marks = ",".join(["(?, ?)"] * len(chunk))
                args = [x for k in chunk for x in k]
                # Drive lookups from the small batch, via the composite PK.
                for r in conn.execute(
                        f"WITH wanted(name, size) AS (VALUES {marks}) "  # noqa: S608
                        "SELECT t.file_name, t.size_bytes, t.status, t.attempts, t.updated_at "
                        "FROM wanted w CROSS JOIN video_preview_thumbs t "
                        "WHERE t.file_name=w.name AND t.size_bytes=w.size", args):
                    out[(r["file_name"], int(r["size_bytes"]))] = dict(r)
        return out

    def _record(self, name: str, size: int, status: str, *, location=None, nbytes=0, error=None) -> None:
        record_state(self.db, name, size, status, location=location, nbytes=nbytes,
                     error=error, clock=self._clock)

    def fallback_used(self) -> int:
        with self.db._get_connection() as conn:
            r = conn.execute("SELECT COALESCE(SUM(bytes), 0) FROM video_preview_thumbs "
                             "WHERE status = 'done' AND location = 'data'").fetchone()
        return int(r[0] or 0)

    def _due(self, state: Optional[Dict[str, Any]], key: Optional[tuple] = None) -> bool:
        if key is not None and key in self._unreachable:
            if self._clock() - self._unreachable[key] < UNREACHABLE_RETRY_S:
                return False
            self._unreachable.pop(key, None)
        if not state:
            return True
        if state["status"] == "done":
            return False
        if state["status"] == "failed" and int(state.get("attempts") or 0) >= MAX_ATTEMPTS:
            return False
        return self._clock() - float(state.get("updated_at") or 0) >= RETRY_AFTER_S

    def still_wanted(self, row: Dict[str, Any]) -> bool:
        """the video being made still wants thumbnails: the job is on and not
        stopping, and its library (or youtube) wasn't switched off since it
        started. asked while ffmpeg runs, so a switch-off ends it (#2533)"""
        if self._stop.is_set() or not self.enabled():
            return False
        return self.mode_for(row, self._library_modes()) != "off"

    # ── the queue ──
    def _ordered(self, conn, offset: int, limit: int):
        return conn.execute(
            f"""SELECT f.id, f.relative_path, f.size_bytes, f.runtime_seconds, f.dynamic_range, f.added_at,
                      f.movie_id, f.episode_id, f.video_id,
                      {FILE_LIBRARY_SQL} AS library_id
                 FROM media_files f
                 LEFT JOIN movies m ON m.id = f.movie_id
                 LEFT JOIN episodes e ON e.id = f.episode_id
                 LEFT JOIN shows s ON s.id = e.show_id
                WHERE COALESCE(f.size_bytes, 0) > 0
                ORDER BY (f.added_at >= datetime('now', '-14 days')) DESC,
                         (COALESCE(m.play_count, s.watched_episodes, 0) > 0) DESC,
                         f.added_at DESC, f.id DESC
                LIMIT ? OFFSET ?""", (limit, int(offset)))

    def _rows(self, conn, offset: int) -> List[Dict[str, Any]]:
        return [dict(r) for r in self._ordered(conn, offset, BATCH)]

    def _pages(self, conn):
        # Cheap top-N for a ready queue. If a backlog is already done, sort
        # the rest only once and drain in batches, never across video work.
        offset = self._offset
        first = self._rows(conn, offset)
        if first:
            yield first
        if len(first) < BATCH:
            return
        cursor = self._ordered(conn, offset + BATCH, -1)
        try:
            while rows := cursor.fetchmany(BATCH):
                yield [dict(r) for r in rows]
        finally:
            cursor.close()

    def _wanted(self, row: Dict[str, Any], mode: str, since: float, played: bool) -> bool:
        if mode == "off":
            return False
        if mode == "all":
            return True
        if mode == "played" and played:
            return True
        return _ts(row.get("added_at")) >= since

    def _row_for_path(self, conn, local: str) -> Optional[Dict[str, Any]]:
        try:
            size = os.path.getsize(local)
        except OSError:
            return None
        name = os.path.basename(local)
        for r in conn.execute(
                f"""SELECT f.id, f.relative_path, f.size_bytes, f.runtime_seconds, f.dynamic_range, f.added_at,
                          f.movie_id, f.episode_id, f.video_id,
                          {FILE_LIBRARY_SQL} AS library_id
                     FROM media_files f
                     LEFT JOIN movies m ON m.id = f.movie_id
                     LEFT JOIN episodes e ON e.id = f.episode_id
                     LEFT JOIN shows s ON s.id = e.show_id
                    WHERE f.size_bytes = ?""", (size,)):
            if os.path.basename(str(r["relative_path"]).replace("\\", "/")).lower() == name.lower():
                return {**dict(r), "_local": local}
        return None

    def row(self, media_id: int) -> Optional[Dict[str, Any]]:
        """one video the way the queue hands it out (a youtube one too)"""
        with self.db._get_connection() as conn:
            r = conn.execute(
                f"""SELECT f.id, f.relative_path, f.size_bytes, f.runtime_seconds, f.dynamic_range, f.added_at,
                          f.movie_id, f.episode_id, f.video_id,
                          {FILE_LIBRARY_SQL} AS library_id
                     FROM media_files f
                     LEFT JOIN movies m ON m.id = f.movie_id
                     LEFT JOIN episodes e ON e.id = f.episode_id
                     LEFT JOIN shows s ON s.id = e.show_id
                    WHERE f.id = ?""", (int(media_id),)).fetchone()
        return dict(r) if r else None

    def next_item(self, *, exclude_ids: Any = None) -> Optional[Dict[str, Any]]:
        rows = self.next_items(exclude_ids=exclude_ids)
        return rows[0] if rows else None

    def next_items(self, *, exclude_ids: Any = None) -> List[Dict[str, Any]]:
        """what's next, best first: the video someone just started, else all
        that's due in the first stretch of the library with anything due"""
        modes = self._library_modes()
        since = self.since()
        skip = {int(x) for x in (exclude_ids or ())} | claimed_media_ids()
        with self.db._get_connection() as conn:
            # 1. a video someone started
            while True:
                with self._lock:
                    if not self._bumped:
                        break
                    path, _ = self._bumped.popitem(last=False)
                row = self._row_for_path(conn, path)
                if row is None or int(row["id"]) in skip:
                    continue
                key = (os.path.basename(path).lower(), int(row["size_bytes"]))
                if (self._wanted(row, self.mode_for(row, modes), since, played=True)
                        and self._due(self._states([key]).get(key), key)):
                    return [row]
            # 2-4. the library in its order; start over when something new arrived
            top = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM media_files").fetchone()[0])
            if top > self._top:
                self._top, self._offset = top, 0
            at = self._offset
            for rows in self._pages(conn):
                keys = [(os.path.basename(str(r["relative_path"]).replace("\\", "/")).lower(),
                         int(r["size_bytes"])) for r in rows]
                states = self._states(keys)
                due = [r for r, k in zip(rows, keys, strict=True) if int(r["id"]) not in skip
                       and self._wanted(r, self.mode_for(r, modes), since, played=False)
                       and self._due(states.get(k), k)]
                if due:
                    return due
                # not +=: two machines may be asking this at the same moment
                at += len(rows)
                self._offset = at
            # A later sweep must see retries and newly enabled libraries
            # even if the highest file ID has not changed.
            self._offset = 0
            return []

    # ── one video ──
    def room(self) -> Optional[str]:
        if self._gate is not None:
            return self._gate()
        try:
            from core.background_work import HEAVY, get_governor
            return get_governor().gate(PT.JOB, HEAVY)
        except Exception:  # noqa: BLE001
            return None

    def _local(self, row: Dict[str, Any]) -> Optional[str]:
        if row.get("_local"):
            return row["_local"]
        if self._resolve is not None:
            return self._resolve(row)
        try:
            from core.video.path_resolver import resolve_video_file_path, video_base_dirs
            return resolve_video_file_path(row["relative_path"], video_base_dirs(self.db),
                                           size_bytes=row.get("size_bytes"))
        except Exception:  # noqa: BLE001
            return None

    def _rest(self, why: str, seconds: float) -> None:
        self._rest_until = self._clock() + seconds
        self._rest_why = why

    def _unreachable_file(self, key: tuple) -> None:
        """not reachable from here right now: not the file's fault"""
        self._unreachable[key] = self._clock()
        self.stats["unreachable"] = self.stats.get("unreachable", 0) + 1
        self._miss_streak += 1
        if self._miss_streak >= UNREACHABLE_STREAK:
            self._miss_streak = 0
            self._rest("the video files aren't reachable right now", REST_S)

    def step(self) -> bool:
        if self._rest_until > self._clock():
            self.waiting = self._rest_why
            return False
        why = self.room()
        if why:
            self.waiting = why
            return False
        row = self.next_item()
        if row is None:
            self.waiting = CAUGHT_UP
            return False
        self.waiting = None
        name = os.path.basename(str(row["relative_path"]).replace("\\", "/")).lower()
        size = int(row["size_bytes"])
        local = self._local(row)
        if not local or not os.path.isfile(local):
            self._unreachable_file((name, size))
            return True
        self.current = {"file_id": row["id"], "movie_id": row.get("movie_id"),
                        "episode_id": row.get("episode_id"), "video_id": row.get("video_id"),
                        "name": os.path.basename(local), "since": self._clock()}
        try:
            from core.background_work import get_governor
            get_governor().note(PT.JOB, current=self.current)
        except Exception:  # noqa: BLE001, S110 - the strip is best effort
            pass
        try:
            have = PT.existing(local)
            if have is not None:  # jellyfin's, or ours from before: never made twice
                self._record(name, size, "done", location=have[1], nbytes=have[2])
                return True
            dest, where = PT.destination(local, row.get("runtime_seconds"), fallback_used=self.fallback_used(),
                                         size=size)
            if dest is None:
                self._record(name, size, "skipped", error=where)
                self.stats["skipped"] += 1
                return True
            made = (self._make or PT.generate)(local, dest, duration_s=row.get("runtime_seconds"),
                                               hdr=bool(row.get("dynamic_range")),
                                               keep_going=lambda: self.still_wanted(row))
            self._record(name, size, "done", location=where, nbytes=made.get("bytes", 0))
            self.stats["made"] += 1
            self.stats["bytes"] += int(made.get("bytes", 0))
            self._miss_streak = self._fail_streak = 0
        except Cancelled:  # switched off mid video (#2533): not a failure, nothing recorded
            logger.info("preview thumbnails for %s stopped: switched off", os.path.basename(local))
            self.stats["cancelled"] = self.stats.get("cancelled", 0) + 1
            return True
        except InterruptedError:  # the server is stopping: not the file's fault
            self._rest("the server is stopping", REST_S)
            return False
        except Exception as exc:  # noqa: BLE001 - one bad file never stops the job
            if not os.path.isfile(local):  # the drive went away mid video
                self._unreachable_file((name, size))
                return True
            logger.debug("preview thumbnails failed for %s: %s", local, exc)
            self._record(name, size, "failed", error=str(exc)[:300])
            self.stats["failed"] += 1
            self._fail_streak += 1
            if self._fail_streak % FAIL_STREAK == 0:
                rounds = self._fail_streak // FAIL_STREAK
                self._rest(f"{self._fail_streak} videos in a row failed, resting a while",
                           min(REST_MAX_S, REST_S * 2 ** (rounds - 1)))
        finally:
            self.current = None
        return True

    def _sleep(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _run(self) -> None:
        self._sleep(120)
        while not self._stop.is_set():
            try:
                from core.video import background_gate
                gated = background_gate.paused()
                if self.paused or not self.enabled() or gated:
                    # gated: nobody uses video and an admin paused it (#2523)
                    self.waiting = "paused" if (self.paused or gated) else "switched off"
                    self._sleep(30)
                    continue
                if self.step():
                    continue
                self._sleep(15 if self.waiting != "all caught up" else 1800)
            except Exception:  # noqa: BLE001 - the job never dies
                logger.exception("preview thumbnail loop")
                self._sleep(60)
        self.running = False

    def _count_now(self) -> tuple:
        with self.db._get_connection() as conn:
            counts = {r[0]: (int(r[1]), int(r[2] or 0)) for r in conn.execute(
                "SELECT status, COUNT(*), SUM(bytes) FROM video_preview_thumbs GROUP BY status")}
        return counts, self.fallback_used()

    def status(self, max_age: float = 0, counts: bool = True) -> Dict[str, Any]:
        """``max_age``: counts this many seconds old will do (the live strip
        asks every few seconds)"""
        got = self._counts.get(max_age) if counts else None
        elapsed = max(1.0, time.time() - self.stats["started"])
        if got is None:
            # still being counted (the live strip's first ask): no numbers yet
            done = done_bytes = failed = skipped = fallback = None
        else:
            counts, fallback = got
            done, done_bytes = counts.get("done", (0, 0))
            failed, skipped = counts.get("failed", (0, 0))[0], counts.get("skipped", (0, 0))[0]
        return {"enabled": self.enabled(), "running": self.running, "paused": self.paused,
                "waiting": self.waiting, "current": self.current,
                "done": done, "bytes": done_bytes,
                "failed": failed, "skipped": skipped,
                "fallback_bytes": fallback, "location": PT.location(),
                "per_hour": round(self.stats["made"] / elapsed * 3600, 1), "session": dict(self.stats)}


_job: Optional[ThumbsJob] = None


def get_job(db: Any = None) -> ThumbsJob:
    global _job
    if _job is None:
        if db is None:
            from api.video import get_video_db
            db = get_video_db()
        _job = ThumbsJob(db)
    return _job


def job_for(db: Any) -> ThumbsJob:
    """one to ask about the queue for a paired worker, never the running one:
    asking moves its place in the list and takes what someone just started
    out of its hands"""
    return ThumbsJob(db)


def running_job(db: Any) -> Optional[ThumbsJob]:
    """the job at work on this database, if there is one"""
    return _job if _job is not None and _job.db is db else None


def bump(local_path: Optional[str]) -> None:
    j = _job
    if j is not None and j.running and local_path:
        j.bump(local_path)
