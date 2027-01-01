"""the music analysis job: every song's bpm, key, waveform, mix points and
sonic fingerprint (core/analysis/features.py), in the background.

on by default: it only fills a few kb per song in the database. it runs
through the governor (core/background_work), so a stream that needs the
machine pauses it on the spot, mid-song.

the order, checked again before every song:
  1. songs someone just played (``bump``)
  2. songs added since it last looked, newest first
  3. songs people here have played, the latest first, then songs in their
     playlists: a big library takes weeks, and those are the ones a mix, a
     radio or a crossfade needs
  4. the rest of the library, newest to oldest

a song whose file was replaced (an upgrade, a better copy) is analyzed
again: its beat, mix points and waveform belong to the file.

bpm and key: a file's own tag wins when it's sane (tags agreed with the
providers' bpm 98% of the time on Boulder's library; the analysis 67%),
then the providers' bpm, then the analysis. both answers are kept with
where they came from.

tags in the files (music_analysis.write_tags): "new" (default) fills a
missing bpm or key into files added since the setting started, "all" into
every file, "off" none. only a missing tag is ever written (a bpm of 0 is a
missing one), never a hand tagged file or album. each write is in the log.

a song that fails is tried three times, a day apart. a file that can't be
reached (a nas that's off) isn't a failure: it's left for the next pass, and
a run of them, or of failures, rests the job a while instead of burning
through the library.
"""

from __future__ import annotations

import collections
import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.background_work.live_counts import CAUGHT_UP
from utils.logging_config import get_logger

logger = get_logger("analysis.worker")

JOB = "music-analysis"
ENABLED_KEY = "music_analysis.enabled"
WRITE_KEY = "music_analysis.write_tags"
WRITE_SINCE_KEY = "music_analysis.write_tags_since"
MAX_ATTEMPTS = 3
RETRY_AFTER_S = 24 * 3600
IDLE_SLEEP_S = 30 * 60
COUNTS_MAX_AGE_S = 45        # the live strip asks every few seconds: counting 300k rows isn't free
UNREACHABLE_RETRY_S = 3600   # a file that couldn't be reached is looked at again after this
UNREACHABLE_STREAK = 3       # this many unreachable in a row, their library folder gone too: rest
FAIL_STREAK = 5              # this many failures in a row: something's wrong, rest
REST_S = 600
REST_MAX_S = 6 * 3600
WANTED_EVERY_S = 1800        # how often the played and playlist songs are looked up again
WANTED_BATCH = 500


def _on(v: Any) -> bool:
    """a setting's switch: "false" and "off" are off"""
    if isinstance(v, str):
        return v.strip().lower() not in ("0", "false", "off", "no", "")
    return bool(v)


def _version() -> int:
    from core.analysis.features import FEATURE_VERSION
    return FEATURE_VERSION


def _live_file_sql(f: str = "f") -> str:
    # a file the library scan already found missing (suspected or confirmed)
    # is a known miss: asking for it again only told us what we knew, and
    # thousands of them read as a drive that was gone (Discord, Dec 17)
    return (f"COALESCE({f}.file_state, 'active') NOT IN ('deleted', 'missing_confirmed', 'missing_suspected') "
            f"AND COALESCE({f}.import_status, 'imported') = 'imported' AND {f}.track_id IS NOT NULL "
            f"AND COALESCE({f}.is_primary, 1) = 1")


def _replaced_sql(a: str = "a", f: str = "f") -> str:
    # what we know came from a file that isn't this song's any more. only one
    # copy of a song plays (is_primary); if two ever say they do, the one
    # analyzed stands, or they'd take turns for good
    return (f"({a}.file_id IS NOT NULL AND {a}.file_id <> {f}.id AND NOT EXISTS ("
            f"SELECT 1 FROM lib2_track_files old WHERE old.id = {a}.file_id "
            f"AND old.track_id = {a}.track_id AND {_live_file_sql('old')}))")


def _needs_sql(a: str = "a", f: str = "f") -> str:
    return (f"({a}.track_id IS NULL OR {_replaced_sql(a, f)} OR (COALESCE({a}.feature_version, 1) < :version "
            f"AND ({a}.error IS NULL OR ({a}.attempts < {MAX_ATTEMPTS} "
            f"AND {a}.analyzed_at < :retry_before))))")


def next_file(conn, *, above: Optional[int] = None, below: Optional[int] = None,
              now: Optional[float] = None, skip: Any = None) -> Optional[Dict[str, Any]]:
    """the newest file needing analysis: past ``above`` (new arrivals) or
    under ``below`` (the backlog), leaving out ``skip`` (file ids). walks the
    primary key downward"""
    where = []
    params: Dict[str, Any] = {"version": _version(),
                              "retry_before": (now or time.time()) - RETRY_AFTER_S}
    if above is not None:
        where.append("f.id > :above")
        params["above"] = int(above)
    if below is not None:
        where.append("f.id < :below")
        params["below"] = int(below)
    if skip:
        where.append("f.id NOT IN (SELECT value FROM json_each(:skip))")
        params["skip"] = json.dumps(sorted(int(x) for x in skip))
    row = conn.execute(
        f"""SELECT f.id, f.track_id, f.path, f.tags_json, f.added_at FROM lib2_track_files f
              LEFT JOIN lib2_music_analysis a ON a.track_id = f.track_id
             WHERE {' AND '.join(where) or '1=1'} AND {_live_file_sql('f')} AND {_needs_sql('a')}
             ORDER BY f.id DESC LIMIT 1""", params).fetchone()
    return dict(row) if row else None


def wanted_files(conn, *, limit: Optional[int] = None, now: Optional[float] = None,
                 skip: Any = ()) -> List[int]:
    """files people here care about that still need analysis: what was played,
    the latest first, then what's in a playlist"""
    params = {"version": _version(), "retry_before": (now or time.time()) - RETRY_AFTER_S,
              "limit": int(limit or WANTED_BATCH), "skip": json.dumps(sorted(int(x) for x in skip))}
    limit = params["limit"]
    need = (f"{_live_file_sql('f')} AND {_needs_sql('a')} "
            "AND f.id NOT IN (SELECT value FROM json_each(:skip))")
    played = conn.execute(
        f"""SELECT f.id FROM (SELECT lib2_track_id AS track_id, MAX(played_at) AS last FROM listening_history
                               WHERE lib2_track_id IS NOT NULL GROUP BY lib2_track_id) h
              JOIN lib2_track_files f ON f.track_id = h.track_id
              LEFT JOIN lib2_music_analysis a ON a.track_id = h.track_id
             WHERE {need} ORDER BY h.last DESC LIMIT :limit""", params).fetchall()
    out = [int(r[0]) for r in played]
    if len(out) >= limit:
        return out
    # the playlist songs drive the join (CROSS JOIN keeps that order): for
    # ORDER BY f.id the planner walked every file of the library newest first
    # and looked each up among the playlist songs, 130-450 s on 1.2M files
    # (with no playlist tracks at all), every few minutes
    # a playlist's link is the server's id or the catalogue's, by who wrote it
    # (discovery/sync). read the wrong way it names some other song of the
    # library, which only has its turn early.
    # Keep songs on the outside of the join. Otherwise ORDER BY + LIMIT
    # can walk every file backwards when the playlist is already analysed.
    rows = conn.execute(
        f"""WITH links AS (SELECT DISTINCT CAST(json_extract(extra_data, '$.library_track_id') AS TEXT) AS link
                             FROM mirrored_playlist_tracks WHERE json_valid(extra_data)),
                 songs AS (SELECT t.id FROM links JOIN lib2_tracks t ON t.legacy_track_id = links.link
                           UNION SELECT t.id FROM links JOIN lib2_tracks t ON t.id = CAST(links.link AS INTEGER))
            SELECT f.id FROM songs CROSS JOIN lib2_track_files f ON f.track_id = songs.id
              LEFT JOIN lib2_music_analysis a ON a.track_id = songs.id
             WHERE {need} ORDER BY f.id DESC LIMIT :limit""", params).fetchall()
    known = set(out)
    out += [int(r[0]) for r in rows if int(r[0]) not in known]
    return out[:limit]


def _tags(tags_json: Any) -> Dict[str, Any]:
    if isinstance(tags_json, dict):
        return tags_json
    try:
        d = json.loads(tags_json or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def choose(result: Dict[str, Any], tags: Dict[str, Any], provider_bpm: Optional[float]) -> Dict[str, Any]:
    """the bpm and key to keep, and where each came from"""
    from core.analysis.features import CAMELOT, normalize_key
    out: Dict[str, Any] = {}
    bpm, source, conf = None, None, None
    try:
        tag_bpm = float(str(_first(tags.get("bpm")) or "").strip() or "nan")
    except ValueError:
        tag_bpm = float("nan")
    if 30.0 <= tag_bpm <= 300.0:
        bpm, source, conf = round(tag_bpm, 1), "tag", 1.0
    elif provider_bpm and 30.0 <= float(provider_bpm) <= 300.0:
        bpm, source, conf = round(float(provider_bpm), 1), "metadata", 0.95
    elif result.get("bpm"):
        bpm, source, conf = result["bpm"], "analysis", result.get("bpm_confidence")
    key_tag = None
    for k in ("initialkey", "key", "tkey"):
        key_tag = normalize_key(_first(tags.get(k)))
        if key_tag:
            break
    if key_tag:
        key, ksource, kconf = key_tag, "tag", 1.0
    else:
        key, ksource, kconf = result.get("key"), "analysis", result.get("key_confidence")
    out.update(bpm=bpm, bpm_source=source, bpm_confidence=conf,
               key=key, key_source=ksource if key else None, key_confidence=kconf,
               camelot=CAMELOT.get(key) if key else None)
    return out


def save(conn, track_id: int, file_id: int, result: Dict[str, Any], chosen: Dict[str, Any],
         tags_written: bool = False) -> None:
    import numpy as np
    now = time.time()
    conn.execute(
        """INSERT INTO lib2_music_analysis
               (track_id, file_id, duration_s, bpm, musical_key, camelot, peak_db,
                leading_silence_s, trailing_silence_s, mix_in_s, mix_out_s, waveform_json, analyzed_at,
                bpm_source, bpm_confidence, key_source, key_confidence, analysis_bpm, analysis_key,
                feature_version, attempts, error, tags_written)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?)
           ON CONFLICT(track_id) DO UPDATE SET
               file_id = excluded.file_id, duration_s = excluded.duration_s, bpm = excluded.bpm,
               musical_key = excluded.musical_key, camelot = excluded.camelot, peak_db = excluded.peak_db,
               leading_silence_s = excluded.leading_silence_s, trailing_silence_s = excluded.trailing_silence_s,
               mix_in_s = excluded.mix_in_s, mix_out_s = excluded.mix_out_s,
               waveform_json = excluded.waveform_json, analyzed_at = excluded.analyzed_at,
               bpm_source = excluded.bpm_source, bpm_confidence = excluded.bpm_confidence,
               key_source = excluded.key_source, key_confidence = excluded.key_confidence,
               analysis_bpm = excluded.analysis_bpm, analysis_key = excluded.analysis_key,
               feature_version = excluded.feature_version, attempts = 0, error = NULL,
               tags_written = excluded.tags_written""",
        (int(track_id), int(file_id), result["duration_s"], chosen["bpm"], chosen["key"], chosen["camelot"],
         result["peak_db"], result["leading_silence_s"], result["trailing_silence_s"], result["mix_in_s"],
         result["mix_out_s"], json.dumps(result["waveform"]), now, chosen["bpm_source"],
         chosen["bpm_confidence"], chosen["key_source"], chosen["key_confidence"], result.get("bpm"),
         result.get("key"), result["feature_version"], 1 if tags_written else 0))
    blob = np.asarray(result["features"], dtype="<f4").tobytes()
    conn.execute(
        """INSERT INTO sonic_embeddings (track_id, vector_json, bpm, camelot, updated_at, vector_blob, feature_version)
           VALUES (?, '[]', ?, ?, ?, ?, ?)
           ON CONFLICT(track_id) DO UPDATE SET vector_json = '[]', bpm = excluded.bpm,
               camelot = excluded.camelot, updated_at = excluded.updated_at,
               vector_blob = excluded.vector_blob, feature_version = excluded.feature_version""",
        (int(track_id), chosen["bpm"], chosen["camelot"], now, blob, result["feature_version"]))


def save_failure(conn, track_id: int, file_id: int, error: str) -> None:
    conn.execute(
        """INSERT INTO lib2_music_analysis (track_id, file_id, analyzed_at, attempts, error)
           VALUES (?, ?, ?, 1, ?)
           ON CONFLICT(track_id) DO UPDATE SET
               attempts = CASE WHEN file_id IS NULL OR file_id = excluded.file_id THEN attempts + 1 ELSE 1 END,
               file_id = excluded.file_id, analyzed_at = excluded.analyzed_at, error = excluded.error,
               feature_version = CASE WHEN file_id IS NULL OR file_id = excluded.file_id
                                      THEN feature_version ELSE 0 END""",
        (int(track_id), int(file_id), time.time(), str(error)[:300]))


class MusicAnalysisWorker:
    def __init__(self, db: Any, config_manager: Any = None, *,
                 analyze: Optional[Callable[[str], Dict[str, Any]]] = None,
                 resolve: Optional[Callable[[str], Optional[str]]] = None,
                 write_tags: Optional[Callable[..., bool]] = None,
                 gate: Optional[Callable[[], Optional[str]]] = None,
                 root_healthy: Optional[Callable[[str], bool]] = None):
        self.db = db
        self.config_manager = config_manager
        self._analyze = analyze
        self._resolve = resolve
        self._write = write_tags
        self._gate = gate
        self._root_healthy = root_healthy
        self.running = False
        self.paused = False
        self.waiting: Optional[str] = None
        self.current: Optional[Dict[str, Any]] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._priority: "collections.OrderedDict[int, int]" = collections.OrderedDict()
        self._seen_up_to: Optional[int] = None   # new arrivals are past this
        self._cursor: Optional[int] = None       # the backlog walks down from here
        self._wanted: "collections.deque[int]" = collections.deque()   # played, then in playlists
        self._wanted_at = 0.0
        self._more_wanted = False                # the last look filled a whole batch
        self.stats = {"analyzed": 0, "failed": 0, "tags_written": 0, "unreachable": 0,
                      "missing": 0, "started": time.time()}
        self._unreachable: Dict[int, float] = {}  # file id -> when it couldn't be reached
        self._miss_streak = 0
        self._fail_streak = 0
        self._rest_until = 0.0
        self._rest_why: Optional[str] = None
        # (done, failed, total): the live strip reads the last ones and never
        # waits on the count (core/background_work/live_counts)
        from core.background_work.live_counts import LiveCounts
        self._counts = LiveCounts(self._count_now, "song-analysis")

    # ── settings ──
    def _get(self, key: str, default: Any) -> Any:
        try:
            return self.config_manager.get(key, default) if self.config_manager else default
        except Exception:  # noqa: BLE001
            return default

    def enabled(self) -> bool:
        return _on(self._get(ENABLED_KEY, True))

    def write_mode(self) -> str:
        v = str(self._get(WRITE_KEY, "new") or "new")
        return v if v in ("off", "new", "all") else "new"

    def _write_since(self) -> float:
        v = self._get(WRITE_SINCE_KEY, None)
        if not v:
            v = time.time()
            try:
                self.config_manager.set(WRITE_SINCE_KEY, v)
            except Exception:  # noqa: BLE001
                logger.debug("couldn't keep when tag writing started", exc_info=True)
        return float(v)

    # ── lifecycle ──
    def start(self) -> None:
        if self.running:
            return
        from core.analysis.music_analysis import ensure_tables
        ensure_tables(self.db)
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="music-analysis")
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

    def bump(self, track_id: int, file_id: int) -> None:
        """someone played it: it's next"""
        with self._lock:
            self._priority[int(file_id)] = int(track_id)
            self._priority.move_to_end(int(file_id), last=False)
            while len(self._priority) > 200:
                self._priority.popitem(last=True)
        self._wake.set()

    # ── one step ──
    def room(self) -> Optional[str]:
        if self._gate is not None:
            return self._gate()
        try:
            from core.analysis import isolated
            from core.background_work import HEAVY, get_governor
            return get_governor().gate(JOB, HEAVY) or isolated.no_room()
        except Exception:  # noqa: BLE001
            return None

    def _skip(self) -> list:
        """files that couldn't be reached lately"""
        now = time.time()
        for fid, at in list(self._unreachable.items()):
            if now - at >= UNREACHABLE_RETRY_S:
                self._unreachable.pop(fid, None)
        return list(self._unreachable)

    def _claimed(self) -> set:
        """file ids a paired Processync worker holds a live lease on
        (core/workers). the same song is never analyzed in two places
        at once; when a lease lapses the song is simply this worker's
        again. workers are an accelerator, never a dependency: any
        trouble reading the claims reads as no claims."""
        try:
            from core.workers.store import live_claimed_file_ids
            with self.db._get_connection() as conn:
                return live_claimed_file_ids(conn)
        except Exception:  # noqa: BLE001
            return set()

    def _pick(self, conn) -> Optional[Dict[str, Any]]:
        claimed = self._claimed()
        skip = self._skip() + [fid for fid in claimed]
        with self._lock:
            held = []
            while self._priority:
                fid, _tid = self._priority.popitem(last=False)
                if fid in claimed:
                    held.append((fid, _tid))
                    continue
                row = self._if_needed(conn, fid)
                if row:
                    for hfid, htid in held:
                        self._priority[hfid] = htid
                    return row
            for hfid, htid in held:
                self._priority[hfid] = htid
        if self._seen_up_to is None:
            top = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0] or 0
            self._seen_up_to = int(top)
            self._cursor = int(top) + 1
        fresh = next_file(conn, above=self._seen_up_to, skip=skip)
        if fresh:
            return fresh
        top = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0] or 0
        self._seen_up_to = max(self._seen_up_to, int(top))
        row = self._pick_wanted(conn, set(skip))
        if row:
            return row
        row = next_file(conn, below=self._cursor, skip=skip)
        if row:
            self._cursor = int(row["id"])
        else:
            # the bottom: next pass walks from the top again, for a failure
            # that's due another go or a file that came back
            self._cursor = self._seen_up_to + 1
        return row

    @staticmethod
    def _if_needed(conn, file_id: int) -> Optional[Dict[str, Any]]:
        row = conn.execute(
            f"""SELECT f.id, f.track_id, f.path, f.tags_json, f.added_at FROM lib2_track_files f
                  LEFT JOIN lib2_music_analysis a ON a.track_id = f.track_id
                 WHERE f.id = :fid AND {_live_file_sql('f')} AND {_needs_sql('a')}""",
            {"fid": int(file_id), "version": _version(), "retry_before": time.time() - RETRY_AFTER_S}
        ).fetchone()
        return dict(row) if row else None

    def _pick_wanted(self, conn, skip: set) -> Optional[Dict[str, Any]]:
        """the next song people play or keep in a playlist, looked up a batch
        at a time"""
        now = time.time()
        if now - self._wanted_at >= WANTED_EVERY_S or (self._more_wanted and not self._wanted):
            self._wanted_at = now
            try:
                found = wanted_files(conn, skip=skip)
            except Exception:  # noqa: BLE001 - the rest of the library still gets its turn
                logger.debug("couldn't look up the played songs", exc_info=True)
                found = []
            self._wanted = collections.deque(found)
            self._more_wanted = len(found) >= WANTED_BATCH
        while self._wanted:
            fid = self._wanted.popleft()
            row = None if fid in skip else self._if_needed(conn, fid)
            if row:
                return row
        return None

    def _rest(self, why: str, seconds: float) -> None:
        self._rest_until = time.time() + seconds
        self._rest_why = why

    def _drive_there(self, stored: Any) -> bool:
        """whether the library folder this file lives under can be seen: its
        own folder, a folder above it inside a library root, or every
        declared root mounted (``missing_path_root_is_healthy``, the rule the
        library scan judges a miss by)"""
        try:
            if self._root_healthy is not None:
                return bool(self._root_healthy(str(stored or "")))
            from core.library2.paths import missing_path_root_is_healthy
            return bool(missing_path_root_is_healthy(str(stored or "")))
        except Exception:  # noqa: BLE001 - can't tell: treat it as the drive, rest
            logger.debug("library folder check failed for %s", stored, exc_info=True)
            return False

    def _unreachable_file(self, row: Dict[str, Any]) -> None:
        """not reachable from here right now: not the file's fault, the next
        pass tries again.

        one missing file is just skipped. only files whose library folder is
        gone too count towards resting: three missing files in a row used to
        park the job for good on a library with a few thousand stale records
        (renamed outside SoulSync, a made-up server path), saying the drive
        was gone while it was right there"""
        self._unreachable[int(row["id"])] = time.time()
        if self._drive_there(row.get("path")):
            self.stats["missing"] += 1
            self._miss_streak = 0
            return
        self.stats["unreachable"] += 1
        self._miss_streak += 1
        if self._miss_streak >= UNREACHABLE_STREAK:
            self._miss_streak = 0
            self._rest("the music files aren't reachable right now", REST_S)

    def step(self) -> bool:
        """analyze one song. False when there was nothing to do or no room"""
        if self._rest_until > time.time():
            self.waiting = self._rest_why
            return False
        why = self.room()
        if why:
            self.waiting = why
            return False
        with self.db._get_connection() as conn:
            row = self._pick(conn)
            provider = None
            if row:
                r = conn.execute("SELECT bpm FROM lib2_tracks WHERE id = ?", (int(row["track_id"]),)).fetchone()
                provider = r[0] if r else None
        if not row:
            self.waiting = CAUGHT_UP
            return False
        self.waiting = None
        self.current = {"track_id": int(row["track_id"]), "file_id": int(row["id"]), "since": time.time()}
        try:
            from core.background_work import get_governor
            get_governor().note(JOB, current=self.current)
        except Exception:  # noqa: BLE001, S110 - the strip is best effort
            pass
        resolve = self._resolve or _default_resolve
        local = resolve(row["path"])
        if not local:
            self._unreachable_file(row)
            self.current = None
            return True
        try:
            from core.library_scope import library_scope
            with library_scope(None):
                result = (self._analyze or _default_analyze)(local)
            tags = _tags(row.get("tags_json"))
            chosen = choose(result, tags, provider)
            written = self._maybe_write(row, local, tags, chosen)
            with self.db._get_connection() as conn:
                save(conn, row["track_id"], row["id"], result, chosen, written)
                conn.commit()
            self.stats["analyzed"] += 1
            if written:
                self.stats["tags_written"] += 1
            self._miss_streak = self._fail_streak = 0
            _invalidate_index()
        except InterruptedError as exc:
            # the server is stopping, it was paused for too long, there's no
            # memory for it: not the song's fault
            self._rest(str(exc) or "the server is stopping", REST_S)
            return False
        except Exception as exc:  # noqa: BLE001 - one bad song never stops the job
            if not resolve(row["path"]):  # the drive went away mid song
                self._unreachable_file(row)
                return True
            logger.debug("music analysis failed for track %s: %s", row["track_id"], exc)
            with self.db._get_connection() as conn:
                save_failure(conn, row["track_id"], row["id"], f"{type(exc).__name__}: {exc}")
                conn.commit()
            self.stats["failed"] += 1
            self._fail_streak += 1
            if self._fail_streak % FAIL_STREAK == 0:
                # every song failing: ffmpeg gone, a broken drive. rest longer each time
                rounds = self._fail_streak // FAIL_STREAK
                self._rest(f"{self._fail_streak} songs in a row failed, resting a while",
                           min(REST_MAX_S, REST_S * 2 ** (rounds - 1)))
        finally:
            self.current = None
        return True

    def _maybe_write(self, row: Dict[str, Any], local: str, tags: Dict[str, Any],
                     chosen: Dict[str, Any]) -> bool:
        """fill a missing bpm or key into the file, when the setting allows"""
        mode = self.write_mode()
        if mode == "off":
            return False
        if mode == "new":
            since = self._write_since()
            added = _ts(row.get("added_at"))
            if added is None or added < since:
                return False
        # "0" is no tempo, and a file without one takes the provider's bpm the
        # library already shows, not only our own guess (#2954)
        from core.library2.tag_cache import plausible_bpm
        need_bpm = (chosen.get("bpm_source") in ("analysis", "metadata")
                    and plausible_bpm(_first(tags.get("bpm"))) is None)
        need_key = chosen.get("key_source") == "analysis" and not any(
            _first(tags.get(k)) for k in ("initialkey", "key", "tkey"))
        if not (need_bpm or need_key):
            return False
        # only a confident answer goes into a file
        bpm = chosen["bpm"] if need_bpm and (chosen.get("bpm_confidence") or 0) >= 0.5 else None
        key = chosen["key"] if need_key and (chosen.get("key_confidence") or 0) >= 0.5 else None
        if not bpm and not key:
            return False
        try:
            from core.metadata.common import get_file_lock
            from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
            if is_hand_tagged_path(row["path"], hand_tagged_path_keys(self.db)):
                return False
            from core.library2.validation import album_is_hand_tagged
            with self.db._get_connection() as conn:
                if album_is_hand_tagged(conn, int(row["track_id"])):
                    return False
            write = self._write
            if write is None:
                from core.analysis.music_analysis import write_bpm_key_tags as write
            with get_file_lock(local):
                ok = write(local, bpm, key)
            if not ok:
                return False
            from core.library2.tag_cache import read_and_persist_tag_cache
            with self.db._get_connection() as conn:
                read_and_persist_tag_cache(conn, int(row["id"]), local)
                conn.commit()
            logger.info("Song analysis filled %s in %s",
                        " and ".join(([f"BPM {int(round(bpm))}"] if bpm else []) + ([f"key {key}"] if key else [])),
                        row["path"])
            return True
        except Exception as exc:  # noqa: BLE001 - the db keeps it either way
            logger.debug("couldn't write bpm/key into %s: %s", local, exc)
            return False

    def _sleep(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _run(self) -> None:
        self._sleep(90)  # let the server finish starting
        while not self._stop.is_set():
            try:
                if self.paused or not self.enabled():
                    self.waiting = "paused" if self.paused else "switched off"
                    self._sleep(30)
                    continue
                if self.step():
                    continue
                self._sleep(15 if self.waiting != "all caught up" else IDLE_SLEEP_S)
            except Exception:  # noqa: BLE001 - the job never dies
                logger.exception("music analysis loop")
                self._sleep(60)
        self.running = False

    def _count(self, max_age: float) -> Optional[tuple]:
        """(done, failed, total): full counts over the library. max_age > 0
        (the live strip): the last ones at once, None before the first"""
        return self._counts.get(max_age)

    def _count_now(self) -> tuple:
        from core.analysis.music_analysis import ensure_tables
        ensure_tables(self.db)
        with self.db._get_connection() as conn:
            done = conn.execute("SELECT COUNT(*) FROM lib2_music_analysis WHERE feature_version >= ? "
                                "AND error IS NULL", (_version(),)).fetchone()[0]
            failed = conn.execute("SELECT COUNT(*) FROM lib2_music_analysis WHERE error IS NOT NULL "
                                  f"AND attempts >= {MAX_ATTEMPTS}").fetchone()[0]
            total = conn.execute(f"SELECT COUNT(*) FROM lib2_track_files f WHERE {_live_file_sql('f')}"
                                 ).fetchone()[0]
        return int(done), int(failed), int(total)

    def status(self, max_age: float = 0, counts: bool = True) -> Dict[str, Any]:
        """``max_age``: counts this many seconds old will do. ``counts=False``: the
        job's state alone, no counting (the live strip asks that first)"""
        got = self._count(max_age) if counts else None
        elapsed = max(1.0, time.time() - self.stats["started"])
        rate = self.stats["analyzed"] / elapsed * 3600  # songs an hour this session
        if got is None:
            # still being counted (the live strip's first ask): no numbers yet
            done = failed = total = left = None
        else:
            done, failed, total = (int(x) for x in got)
            left = max(0, total - done - failed)
        return {"enabled": self.enabled(), "running": self.running, "paused": self.paused,
                "waiting": self.waiting, "current": self.current, "done": done,
                "failed": failed, "total": total, "left": left,
                "per_hour": round(rate, 1), "eta_s": int(left / rate * 3600) if rate > 0 and left else None,
                "write_tags": self.write_mode(), "session": dict(self.stats)}


def _ts(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    from datetime import datetime, timezone
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _default_resolve(stored: str) -> Optional[str]:
    from core.library2.paths import resolve_lib2_path
    return resolve_lib2_path(stored)


def _default_analyze(path: str) -> Dict[str, Any]:
    # in its own process: a crash, a hang or runaway memory fails only this
    # song, and the governor pauses it like any ffmpeg (core/analysis/isolated.py)
    from core.analysis import isolated
    return isolated.analyze(path)


def _invalidate_index() -> None:
    try:
        from core.analysis import sonic
        sonic.mark_stale()
    except Exception:  # noqa: BLE001, S110 - the index rebuilds on its timer anyway
        pass


_worker: Optional[MusicAnalysisWorker] = None


def busy_with() -> set:
    """the file being analyzed here right now, if any"""
    now = getattr(get_worker(), "current", None)
    return {int(now["file_id"])} if now else set()


def get_worker() -> Optional[MusicAnalysisWorker]:
    return _worker


def start_worker(db: Any, config_manager: Any = None) -> MusicAnalysisWorker:
    global _worker
    if _worker is None:
        _worker = MusicAnalysisWorker(db, config_manager)
        from core.library2.migration_gate import defer_or_start
        defer_or_start(_worker, db)
    return _worker


# a person is waiting on the answer (the app gives up after 30 s, and two
# songs may be asked for): a short limit, and not paused by the governor,
# which holds the background job when the server is busy
ON_DEMAND_TIMEOUT_S = 12.0


def _analyze_on_demand(path: str) -> Dict[str, Any]:
    from core.analysis import isolated
    return isolated.analyze(path, governed=False, timeout=ON_DEMAND_TIMEOUT_S)


def analyze_now(db: Any, track_id: int, *, analyze: Optional[Callable[[str], Dict[str, Any]]] = None,
                resolve: Optional[Callable[[str], Optional[str]]] = None) -> bool:
    """analyze one song right away, when someone asks for a sonic adventure
    or a radio from it and the background job hasn't reached it (it works
    through a big library over weeks). the same isolated analysis and the same
    save as the job, nothing written into the file; the fingerprint joins the
    live index at once. False when it can't (analysis off, no live file, the
    file unreachable, the analysis failed): the caller says why"""
    from core.analysis import sonic
    w = _worker
    if w is not None and not w.enabled():
        return False
    try:
        with db._get_connection() as conn:
            row = conn.execute(
                f"SELECT f.id, f.track_id, f.path, f.tags_json FROM lib2_track_files f "
                f"WHERE f.track_id = ? AND {_live_file_sql('f')} ORDER BY f.id LIMIT 1",
                (int(track_id),)).fetchone()
            provider = conn.execute("SELECT bpm FROM lib2_tracks WHERE id = ?", (int(track_id),)).fetchone()
        if not row:
            return False
        row = dict(row)
        local = (resolve or _default_resolve)(row["path"])
        if not local:
            return False
        from core.library_scope import library_scope
        with library_scope(None):
            result = (analyze or _analyze_on_demand)(local)
        chosen = choose(result, _tags(row.get("tags_json")), provider[0] if provider else None)
        with db._get_connection() as conn:
            save(conn, row["track_id"], row["id"], result, chosen, False)
            conn.commit()
        sonic.add_to_index(db, int(track_id), result["features"], bpm=chosen.get("bpm"),
                           camelot=chosen.get("camelot"))
        _invalidate_index()
        return True
    except Exception as exc:  # noqa: BLE001 - the answer says it couldn't, nothing breaks
        logger.debug("on-demand analysis of track %s failed: %s", track_id, exc)
        return False


def bump(track_id: Any, file_id: Any) -> None:
    """a song was played: analyze it next if it isn't yet"""
    w = _worker
    if w is None or not w.running or not track_id or not file_id:
        return
    try:
        w.bump(int(track_id), int(file_id))
    except (TypeError, ValueError):
        pass
