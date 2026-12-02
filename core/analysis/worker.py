"""the music analysis job: every song's bpm, key, waveform, mix points and
sonic fingerprint (core/analysis/features.py), in the background.

on by default: it only fills a few kb per song in the database. it runs
through the governor (core/background_work), so a stream that needs the
machine pauses it on the spot, mid-song.

the order, checked again before every song:
  1. songs someone just played (``bump``)
  2. songs added since it last looked, newest first
  3. the rest of the library, newest to oldest

bpm and key: a file's own tag wins when it's sane (tags agreed with the
providers' bpm 98% of the time on Boulder's library; the analysis 67%),
then the providers' bpm, then the analysis. both answers are kept with
where they came from.

tags in the files (music_analysis.write_tags): "new" (default) fills a
missing bpm or key into files added since the setting started, "all" into
every file, "off" none. only a missing tag is ever written, never a hand
tagged file or album.

a song that fails is tried three times, a day apart.
"""

from __future__ import annotations

import collections
import threading
import time
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("analysis.worker")

JOB = "music-analysis"
ENABLED_KEY = "music_analysis.enabled"
WRITE_KEY = "music_analysis.write_tags"
WRITE_SINCE_KEY = "music_analysis.write_tags_since"
MAX_ATTEMPTS = 3
RETRY_AFTER_S = 24 * 3600
IDLE_SLEEP_S = 30 * 60


def _version() -> int:
    from core.analysis.features import FEATURE_VERSION
    return FEATURE_VERSION


def _live_file_sql(f: str = "f") -> str:
    return (f"COALESCE({f}.file_state, 'active') NOT IN ('deleted', 'missing_confirmed') "
            f"AND COALESCE({f}.import_status, 'imported') = 'imported' AND {f}.track_id IS NOT NULL "
            f"AND COALESCE({f}.is_primary, 1) = 1")


def _needs_sql(a: str = "a") -> str:
    return (f"({a}.track_id IS NULL OR (COALESCE({a}.feature_version, 1) < :version "
            f"AND ({a}.error IS NULL OR ({a}.attempts < {MAX_ATTEMPTS} "
            f"AND {a}.analyzed_at < :retry_before))))")


def next_file(conn, *, above: Optional[int] = None, below: Optional[int] = None,
              now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """the newest file needing analysis: past ``above`` (new arrivals) or
    under ``below`` (the backlog). walks the primary key downward"""
    where = []
    params: Dict[str, Any] = {"version": _version(),
                              "retry_before": (now or time.time()) - RETRY_AFTER_S}
    if above is not None:
        where.append("f.id > :above")
        params["above"] = int(above)
    if below is not None:
        where.append("f.id < :below")
        params["below"] = int(below)
    row = conn.execute(
        f"""SELECT f.id, f.track_id, f.path, f.tags_json, f.added_at FROM lib2_track_files f
              LEFT JOIN lib2_music_analysis a ON a.track_id = f.track_id
             WHERE {' AND '.join(where) or '1=1'} AND {_live_file_sql('f')} AND {_needs_sql('a')}
             ORDER BY f.id DESC LIMIT 1""", params).fetchone()
    return dict(row) if row else None


def _tags(tags_json: Any) -> Dict[str, Any]:
    import json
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
    import json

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
           ON CONFLICT(track_id) DO UPDATE SET file_id = excluded.file_id,
               analyzed_at = excluded.analyzed_at, attempts = attempts + 1, error = excluded.error""",
        (int(track_id), int(file_id), time.time(), str(error)[:300]))


class MusicAnalysisWorker:
    def __init__(self, db: Any, config_manager: Any = None, *,
                 analyze: Optional[Callable[[str], Dict[str, Any]]] = None,
                 resolve: Optional[Callable[[str], Optional[str]]] = None,
                 write_tags: Optional[Callable[..., bool]] = None,
                 gate: Optional[Callable[[], Optional[str]]] = None):
        self.db = db
        self.config_manager = config_manager
        self._analyze = analyze
        self._resolve = resolve
        self._write = write_tags
        self._gate = gate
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
        self.stats = {"analyzed": 0, "failed": 0, "tags_written": 0, "started": time.time()}

    # ── settings ──
    def _get(self, key: str, default: Any) -> Any:
        try:
            return self.config_manager.get(key, default) if self.config_manager else default
        except Exception:  # noqa: BLE001
            return default

    def enabled(self) -> bool:
        return bool(self._get(ENABLED_KEY, True))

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
            from core.background_work import HEAVY, get_governor
            return get_governor().gate(JOB, HEAVY)
        except Exception:  # noqa: BLE001
            return None

    def _pick(self, conn) -> Optional[Dict[str, Any]]:
        with self._lock:
            while self._priority:
                fid, _tid = self._priority.popitem(last=False)
                row = conn.execute(
                    f"""SELECT f.id, f.track_id, f.path, f.tags_json, f.added_at FROM lib2_track_files f
                          LEFT JOIN lib2_music_analysis a ON a.track_id = f.track_id
                         WHERE f.id = :fid AND {_live_file_sql('f')} AND {_needs_sql('a')}""",
                    {"fid": fid, "version": _version(), "retry_before": time.time() - RETRY_AFTER_S}
                ).fetchone()
                if row:
                    return dict(row)
        if self._seen_up_to is None:
            top = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0] or 0
            self._seen_up_to = int(top)
            self._cursor = int(top) + 1
        fresh = next_file(conn, above=self._seen_up_to)
        if fresh:
            return fresh
        top = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0] or 0
        self._seen_up_to = max(self._seen_up_to, int(top))
        row = next_file(conn, below=self._cursor)
        if row:
            self._cursor = int(row["id"])
        return row

    def step(self) -> bool:
        """analyze one song. False when there was nothing to do or no room"""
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
            self.waiting = "all caught up"
            return False
        self.waiting = None
        self.current = {"track_id": int(row["track_id"]), "file_id": int(row["id"]), "since": time.time()}
        try:
            from core.background_work import get_governor
            get_governor().note(JOB, current=self.current)
        except Exception:  # noqa: BLE001, S110 - the strip is best effort
            pass
        resolve = self._resolve or _default_resolve
        local = resolve(row["path"]) or row["path"]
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
            _invalidate_index()
        except Exception as exc:  # noqa: BLE001 - one bad song never stops the job
            logger.debug("music analysis failed for track %s: %s", row["track_id"], exc)
            with self.db._get_connection() as conn:
                save_failure(conn, row["track_id"], row["id"], f"{type(exc).__name__}: {exc}")
                conn.commit()
            self.stats["failed"] += 1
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
        need_bpm = chosen.get("bpm_source") == "analysis" and not _first(tags.get("bpm"))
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

    def status(self) -> Dict[str, Any]:
        from core.analysis.music_analysis import ensure_tables
        ensure_tables(self.db)
        with self.db._get_connection() as conn:
            done = conn.execute("SELECT COUNT(*) FROM lib2_music_analysis WHERE feature_version >= ? "
                                "AND error IS NULL", (_version(),)).fetchone()[0]
            failed = conn.execute("SELECT COUNT(*) FROM lib2_music_analysis WHERE error IS NOT NULL "
                                  f"AND attempts >= {MAX_ATTEMPTS}").fetchone()[0]
            total = conn.execute(f"SELECT COUNT(*) FROM lib2_track_files f WHERE {_live_file_sql('f')}"
                                 ).fetchone()[0]
        elapsed = max(1.0, time.time() - self.stats["started"])
        rate = self.stats["analyzed"] / elapsed * 3600  # songs an hour this session
        left = max(0, int(total) - int(done) - int(failed))
        return {"enabled": self.enabled(), "running": self.running, "paused": self.paused,
                "waiting": self.waiting, "current": self.current, "done": int(done),
                "failed": int(failed), "total": int(total), "left": left,
                "per_hour": round(rate, 1), "eta_s": int(left / rate * 3600) if rate > 0 else None,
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
    from core.analysis.features import analyze
    return analyze(path)


def _invalidate_index() -> None:
    try:
        from core.analysis import sonic
        sonic.mark_stale()
    except Exception:  # noqa: BLE001, S110 - the index rebuilds on its timer anyway
        pass


_worker: Optional[MusicAnalysisWorker] = None


def get_worker() -> Optional[MusicAnalysisWorker]:
    return _worker


def start_worker(db: Any, config_manager: Any = None) -> MusicAnalysisWorker:
    global _worker
    if _worker is None:
        _worker = MusicAnalysisWorker(db, config_manager)
        from core.library2.migration_gate import defer_or_start
        defer_or_start(_worker, db)
    return _worker


def bump(track_id: Any, file_id: Any) -> None:
    """a song was played: analyze it next if it isn't yet"""
    w = _worker
    if w is None or not w.running or not track_id or not file_id:
        return
    try:
        w.bump(int(track_id), int(file_id))
    except (TypeError, ValueError):
        pass
