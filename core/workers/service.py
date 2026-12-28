"""the job exchange: what the server offers a worker, what a result
must look like, and how a finished job lands.

the feeder reads the same backlog the local analysis worker reads, in
the same order of wanting: songs someone just played or just added
first (the local worker's priority and wanted lists), then the plain
backlog newest-first. an item under a live lease, or the one the local
worker is on, is skipped, so a song is never analyzed in two places at
once.

a result lands through the local worker's own save path
(core/analysis/worker.py: choose + save, save_failure for failures).
there is no second writer for analysis rows: a worker's numbers are
validated, then saved exactly the way a local run's numbers are saved.
a result that fails validation is thrown away and the lease released;
the song is not blamed for a worker's bad arithmetic.
"""

from __future__ import annotations

import base64
import json
import math
import os
import sqlite3
import threading
import time
from contextlib import closing
from typing import Any, Iterator, Optional

from core.workers import store

JOB_VERSION = 1

# how many files this machine can't reach one ask walks past. they're left
# out of the next ones for a while, so a library full of stale records gives
# up its good songs a few asks later instead of never
_MAX_UNRESOLVABLE_SKIPS = 25
_REACH_AGAIN_S = 3600
_MAX_REMEMBERED = 20000
_out_of_reach: dict[int, float] = {}
_feeder_lock = threading.Lock()

# nothing to do is a walk over the whole library: not on every ask
_REST_S = 60
_caught_up: dict[str, Any] = {"db": None, "top": None, "until": 0.0}

# the workers a song is being looked for right now. a machine that stopped
# waiting asks again, and a second search next to the first slows both down
_looking: set[int] = set()


def master_enabled(config_manager) -> bool:
    """the workers.enabled switch. on unless the owner turned it off;
    off means no jobs are offered, heartbeats still answer."""
    if config_manager is None:
        return True
    value = config_manager.get("workers.enabled", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def analysis_on(config_manager) -> bool:
    """song analysis itself, and the music side it's for. switched off, it's
    off on every machine"""
    from core import sides
    from core.analysis.worker import ENABLED_KEY, _on
    if sides.is_off("music"):
        return False
    return config_manager is None or _on(config_manager.get(ENABLED_KEY, True))


def worker_global_enabled(config_manager, worker_row) -> bool:
    """the part of the gate every job type shares: the master switch,
    the worker's own switch, not revoked, and not inside a §10
    cooldown (a flagged worker hears 'off' on its heartbeat too, which
    is the truth: nothing will be offered until the flag passes)."""
    return bool(master_enabled(config_manager)
                and worker_row is not None
                and worker_row["revoked_at"] is None
                and int(worker_row["enabled"] or 0) == 1
                and not store.worker_flagged(worker_row, now=time.time()))


def type_config_enabled(config_manager, job_type: str) -> bool:
    """the per-type switch, workers.<type>.enabled (Settings > Devices
    > Workers). on unless the owner turned this kind of job off."""
    if config_manager is None:
        return True
    from core.analysis.worker import _on
    return _on(config_manager.get(f"workers.{job_type}.enabled", True))


def worker_effective_enabled(config_manager, worker_row) -> bool:
    """may this worker be offered work right now: song analysis on, the
    master switch, its own switch, not revoked, and not inside a §10 cooldown (a
    flagged worker hears 'off' on its heartbeat too, which is the
    truth: nothing will be offered until the flag passes)."""
    return bool(worker_global_enabled(config_manager, worker_row)
                and analysis_on(config_manager)
                and type_config_enabled(config_manager, store.JOB_ANALYSIS))


def loudness_on(config_manager) -> bool:
    """loudness measurement itself (loudness.measure_missing)"""
    from core.analysis.worker import _on
    if config_manager is None:
        return True
    return _on(config_manager.get("loudness.measure_missing", True))


def markers_on() -> bool:
    """the marker job itself, read the way the job reads it:
    MarkerJob.enabled() is on only for the exact stored "1" (an unset
    or empty setting defaults to "1" in the job's own reader)."""
    try:
        from core.video.markers.job import MarkerJob
        return MarkerJob(_video_db()).enabled()
    except Exception:  # noqa: BLE001 - unreadable reads as the default: on
        return True


def thumbs_on(config_manager) -> bool:
    """preview thumbnails itself (video_thumbs.enabled)"""
    from core.analysis.worker import _on
    if config_manager is None:
        return True
    return _on(config_manager.get("video_thumbs.enabled", True))


def type_effective_enabled(config_manager, worker_row, job_type: str) -> bool:
    """may this worker be offered this kind of job right now: the
    global gate, the per-type switch, and the subsystem's own switch."""
    if not worker_global_enabled(config_manager, worker_row):
        return False
    if not type_config_enabled(config_manager, job_type):
        return False
    if job_type == store.JOB_ANALYSIS:
        return analysis_on(config_manager)
    if job_type == store.JOB_LOUDNESS:
        return loudness_on(config_manager)
    if job_type == store.JOB_MARKERS:
        return markers_on()
    if job_type == store.JOB_THUMBNAILS:
        return thumbs_on(config_manager)
    return False


# ── the video database ────────────────────────────────────────────────
# worker rows live in the music database (the db every function here is
# handed); the video job types live in the video one. api/workers
# injects its getter at configure time; the fallback is the app's own.

_video_db_getter = None


def set_video_db_getter(getter) -> None:
    global _video_db_getter
    _video_db_getter = getter


def _video_db():
    if _video_db_getter is not None:
        return _video_db_getter()
    from api.video import get_video_db
    return get_video_db()


# ── the feeder ────────────────────────────────────────────────────────

def _candidates(db, *, now: float) -> Iterator[dict]:
    """backlog rows in offer order, looked up one at a time: most asks take
    the first. left out: what a worker holds, what the local worker is busy
    with (it goes down the same list) and what can't be reached. the wanted
    list comes first (just played, in a playlist), then the backlog, newest
    first and never from the top again."""
    from core.analysis import worker as analysis
    with _feeder_lock:
        for fid in [f for f, at in _out_of_reach.items() if at < now - _REACH_AGAIN_S]:
            _out_of_reach.pop(fid, None)
        taken = set(_out_of_reach)
    # Never suspend the generator holding a connection. Resolving the path
    # can block on a NAS. claim_job rechecks and expires leases atomically.
    with closing(db._get_connection()) as conn:
        if conn.execute("SELECT 1 FROM worker_jobs WHERE state='claimed' "
                        "AND lease_expires_at <= ? LIMIT 1", (now,)).fetchone():
            store.expire_leases(conn, now=now)
            conn.commit()
        taken.update(store.live_claimed_file_ids(conn, now=now))
        taken.update(analysis.busy_with())
        wanted = analysis.wanted_files(conn, skip=taken)
    for file_id in wanted:
        with closing(db._get_connection()) as conn:
            row = analysis.MusicAnalysisWorker._if_needed(conn, int(file_id))
        if row is not None:
            taken.add(int(row["id"]))
            yield row
    below = None
    while True:
        with closing(db._get_connection()) as conn:
            row = analysis.next_file(conn, below=below, skip=taken)
        if row is None:
            return
        below = int(row["id"])
        yield row


def offer_analysis_job(db, config_manager, worker_row, *, now: float) -> Optional[dict[str, Any]]:
    """lease the next analysis item to this worker, as a job document,
    or None when there is nothing it may have: the master switch off,
    the worker's own switch off, or the backlog empty/resolved."""
    if not worker_effective_enabled(config_manager, worker_row):
        return None
    from core.background_work.governor import playback_under_pressure
    if playback_under_pressure():
        return None
    worker_id = int(worker_row["id"])
    with closing(db._get_connection()) as conn:
        held = conn.execute("SELECT * FROM worker_jobs WHERE worker_id=? AND state='claimed' "
                            "AND lease_expires_at > ? LIMIT 1", (worker_id, now)).fetchone()
    if held is not None:  # §5.2: one at a time
        job = _hand_again(db, config_manager, held, now)
        if job is not None:
            return job
    with closing(db._get_connection()) as conn:
        # A paired worker already has the schema. Check the cheap idle
        # marker before walking history or taking any writer lock.
        top = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0]
        with _feeder_lock:
            if _caught_up["db"] is db and _caught_up["top"] == top and now < _caught_up["until"]:
                return None
    with _feeder_lock:
        if worker_id in _looking:
            return None
        _looking.add(worker_id)
    try:
        with closing(_candidates(db, now=now)) as rows:
            job, looked = _lease_first(db, config_manager, worker_row, rows, now)
    finally:
        with _feeder_lock:
            _looking.discard(worker_id)
    if job is None and not looked:
        with _feeder_lock:
            _caught_up.update(db=db, top=top, until=now + _REST_S)
    return job


def _hand_again(db, config_manager, held, now: float) -> Optional[dict[str, Any]]:
    """the job this worker holds, once more. it only asks when it has nothing
    to do, so the answer that gave it this one never arrived (finding it took
    longer than the machine waits) or it was started again. it used to hear
    "nothing" until the lease ran out, and where every answer is that slow it
    never got a song at all. None when the file is gone: the lease is given up"""
    local = resolve_job_input(db, config_manager, held)
    if local and store.extend_lease(db, held["id"], int(held["worker_id"]), now=now):
        return _document(held["id"], held["file_id"], held["track_id"], local)
    store.finish_job(db, held["id"], int(held["worker_id"]), state="expired",
                     error="the file is gone", now=now)
    return None


def _document(job_id: str, file_id: int, track_id: int, local: str) -> dict[str, Any]:
    from core.analysis.features import FEATURE_VERSION
    try:
        size = os.path.getsize(local)
    except OSError:
        size = None
    return {
        "job_id": job_id,
        "type": store.JOB_ANALYSIS,
        "version": JOB_VERSION,
        "lease_seconds": store.LEASE_SECONDS,
        "item": {"file_id": int(file_id), "track_id": int(track_id)},
        "input": {"url": f"/api/workers/jobs/{job_id}/input", "size_bytes": size},
        "params": {"feature_version": FEATURE_VERSION},
    }


def _lease_first(db, config_manager, worker_row, rows, now: float) -> tuple[Optional[dict[str, Any]], bool]:
    """(the job for the first row whose file is there, whether there was
    anything at all to look at)"""
    from core.library2.paths import resolve_lib2_path
    skipped, looked = 0, False
    for row in rows:
        looked = True
        local = resolve_lib2_path(row["path"], config_manager)
        if not local:
            with _feeder_lock:
                if len(_out_of_reach) < _MAX_REMEMBERED:
                    _out_of_reach[int(row["id"])] = now
            skipped += 1
            if skipped > _MAX_UNRESOLVABLE_SKIPS:
                return None, True
            continue
        job_id = store.claim_job(
            db, worker_id=int(worker_row["id"]), job_type=store.JOB_ANALYSIS,
            file_id=int(row["id"]), track_id=int(row["track_id"]), now=now)
        if job_id is None:
            if store.live_job_for_worker(db, int(worker_row["id"]), now=now) is not None:
                return None, True  # it got a song meanwhile, so no other one will do either
            continue  # another worker won this one in the meantime
        return _document(job_id, row["id"], row["track_id"], local), True
    return None, looked


def resolve_job_input(db, config_manager, job_row) -> Optional[str]:
    """the local path a job's input bytes live at, or None. music types
    resolve a lib2 file; video types resolve a media_files row through
    the markers service's own resolver."""
    if _job_type(job_row) in (store.JOB_MARKERS, store.JOB_THUMBNAILS):
        from core.video.markers import service as markers_service
        ctx = markers_service.file_ctx(_video_db(), int(job_row["media_file_id"]))
        return ctx.local if ctx is not None else None
    from core.library2.paths import resolve_lib2_path
    with db._get_connection() as conn:
        row = conn.execute("SELECT path FROM lib2_track_files WHERE id = ?",
                           (int(job_row["file_id"]),)).fetchone()
    if row is None:
        return None
    return resolve_lib2_path(row[0], config_manager)


def _job_type(job_row) -> str:
    try:
        return str(job_row["job_type"] or store.JOB_ANALYSIS)
    except (IndexError, KeyError, TypeError):
        return store.JOB_ANALYSIS


def _job_params(job_row) -> dict:
    try:
        raw = job_row["params_json"]
    except (IndexError, KeyError, TypeError):
        raw = None
    if not raw:
        return {}
    try:
        out = json.loads(raw)
        return out if isinstance(out, dict) else {}
    except (TypeError, ValueError):
        return {}


# ── result validation ─────────────────────────────────────────────────

class InvalidResult(ValueError):
    """a result the server will not save, with the reason in words."""


def _number(result: dict, key: str, *, low: float, high: float) -> float:
    value = result.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidResult(f"{key} is missing or not a number")
    value = float(value)
    if not math.isfinite(value) or not (low <= value <= high):
        raise InvalidResult(f"{key} is out of range")
    return value


def _number_list(result: dict, key: str, *, shortest: int, longest: int) -> list[float]:
    value = result.get(key)
    if not isinstance(value, list) or not (shortest <= len(value) <= longest):
        raise InvalidResult(f"{key} is missing or the wrong length")
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) \
                or not math.isfinite(float(item)):
            raise InvalidResult(f"{key} holds a value that is not a number")
        out.append(float(item))
    return out


# the largest magnitude a float32 holds; save() casts the vector to
# '<f4', so a value past this would land in the embedding blob as inf
_FLOAT32_MAX = 3.4028234663852886e+38


def _feature_vector(result: dict) -> list[float]:
    """the fingerprint itself, held to the consumer contract exactly:
    FEATURE_DIM values (core/analysis/features.py), each finite as a
    float32. anything else is not a version-3 fingerprint — a shorter
    vector would break the sonic index build for the whole library
    (its matrix stacks every stored blob), and a float64-finite value
    that overflows float32 would be stored as inf."""
    from core.analysis.features import FEATURE_DIM
    value = result.get("features")
    if not isinstance(value, list) or len(value) != FEATURE_DIM:
        raise InvalidResult(
            f"features must be exactly {FEATURE_DIM} values at this feature version")
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise InvalidResult("features holds a value that is not a number")
        item = float(item)
        if not math.isfinite(item) or abs(item) > _FLOAT32_MAX:
            raise InvalidResult("features holds a value a float32 cannot hold")
        out.append(item)
    return out


def validate_result(result: Any, embedding_b64: Any) -> dict[str, Any]:
    """the shape MusicAnalysisWorker.save() trusts, checked before any
    of it is believed: the same fields the local analyzer produces, in
    ranges a real song can produce. returns the result untouched; the
    embedding blob is checked for size against the feature vector (the
    saved blob is rebuilt server-side from the vector itself)."""
    from core.analysis.features import FEATURE_VERSION, normalize_key
    if not isinstance(result, dict):
        raise InvalidResult("the result is not an object")
    if result.get("feature_version") != FEATURE_VERSION:
        raise InvalidResult("the feature version does not match this server")
    duration = _number(result, "duration_s", low=0.0, high=7 * 24 * 3600.0)
    if duration <= 0:
        raise InvalidResult("duration_s is out of range")
    _number(result, "peak_db", low=-120.0, high=24.0)
    for key in ("leading_silence_s", "trailing_silence_s", "mix_in_s", "mix_out_s"):
        _number(result, key, low=0.0, high=duration + 60.0)
    bpm = result.get("bpm")
    if bpm is not None:
        _number(result, "bpm", low=20.0, high=400.0)
    # the confidences ride into save() unchecked by choose(): a word
    # or an object here would land in a REAL column as text, or blow
    # the save up and strand the job. a confidence is a number 0..1.
    for key in ("bpm_confidence", "key_confidence"):
        if result.get(key) is not None:
            _number(result, key, low=0.0, high=1.0)
    key = result.get("key")
    if key is not None and (not isinstance(key, str) or not normalize_key(key)):
        raise InvalidResult("key is not a key this server knows")
    # the waveform is byte peaks: envelope() scales each bucket's rms
    # to 0..255, so a peak outside that is not a waveform this analyzer
    # produces, whatever its length
    wave = _number_list(result, "waveform", shortest=10, longest=1000)
    if any(v < 0.0 or v > 255.0 for v in wave):
        raise InvalidResult("waveform holds a peak outside 0..255")
    features = _feature_vector(result)
    if not isinstance(embedding_b64, str) or not embedding_b64:
        raise InvalidResult("the embedding is missing")
    try:
        blob = base64.b64decode(embedding_b64, validate=True)
    except Exception:  # noqa: BLE001
        raise InvalidResult("the embedding is not base64") from None
    if len(blob) != 4 * len(features):
        raise InvalidResult("the embedding does not match the feature vector")
    return result


# ── landing a result / a failure ──────────────────────────────────────

def _write_tags(db, config_manager, file_row, track_id: int, tags: dict, chosen: dict) -> bool:
    """a missing bpm or key goes into the file by the same rules, and the
    same setting, as after a local run. the file is this server's to write"""
    from core.analysis import worker as analysis
    from core.library2.paths import resolve_lib2_path
    local = resolve_lib2_path(file_row["path"], config_manager)
    if not local:
        return False
    here = analysis.get_worker() or analysis.MusicAnalysisWorker(db, config_manager)
    row = {"id": file_row["id"], "track_id": track_id, "path": file_row["path"], "added_at": file_row["added_at"]}
    return bool(here._maybe_write(row, local, tags, chosen))


def record_result(db, worker_row, job_row, body: dict, *, now: float, config_manager=None) -> None:
    """save one finished job, dispatched by its type. each type's
    recorder raises InvalidResult for a body the server will not save;
    in that case the lease is released and the item untouched."""
    job_type = _job_type(job_row)
    if job_type == store.JOB_LOUDNESS:
        return _record_loudness_result(db, worker_row, job_row, body, now=now,
                                       config_manager=config_manager)
    if job_type == store.JOB_MARKERS:
        return _record_markers_result(db, worker_row, job_row, body, now=now,
                                      config_manager=config_manager)
    if job_type == store.JOB_THUMBNAILS:
        return _record_thumbnails_result(db, worker_row, job_row, body, now=now,
                                         config_manager=config_manager)
    return _record_analysis_result(db, worker_row, job_row, body, now=now,
                                   config_manager=config_manager)


def _record_analysis_result(db, worker_row, job_row, body: dict, *, now: float, config_manager=None) -> None:
    """save one finished analysis. raises InvalidResult for a body the
    server will not save; in that case the lease is released and the
    song untouched. no failure mode here may strand the job in
    'claimed' or surface as a 500: a body that cannot be saved is a
    refused result, answered 400 like any other bad result."""
    from core.analysis import worker as analysis
    try:
        result = validate_result(body.get("analysis"), body.get("embedding_b64"))
    except InvalidResult:
        store.finish_job(db, job_row["id"], int(worker_row["id"]),
                         state="expired", error="result failed validation", now=now)
        # §10: a result that does not check out counts against the worker
        store.note_worker_strike(db, int(worker_row["id"]), now=now)
        raise
    file_id, track_id = int(job_row["file_id"]), int(job_row["track_id"])
    try:
        with db._get_connection() as conn:
            row = conn.execute(
                "SELECT id, path, added_at, tags_json FROM lib2_track_files WHERE id = ?",
                (file_id,)).fetchone()
            prow = conn.execute("SELECT bpm FROM lib2_tracks WHERE id = ?",
                                (track_id,)).fetchone()
        tags: dict = {}
        if row is not None and row["tags_json"]:
            try:
                tags = json.loads(row["tags_json"]) or {}
            except (TypeError, ValueError):
                tags = {}
        chosen = analysis.choose(result, tags, prow[0] if prow else None)
        written = row is not None and _write_tags(db, config_manager, row, track_id, tags, chosen)
        with db._get_connection() as conn:
            analysis.save(conn, track_id, file_id, result, chosen, tags_written=written)
            conn.commit()
    except Exception:  # noqa: BLE001 - the save rolled back; release and refuse
        store.finish_job(db, job_row["id"], int(worker_row["id"]),
                         state="expired", error="result could not be saved", now=now)
        raise InvalidResult("the result could not be saved") from None
    analysis._invalidate_index()
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="done", error=None, now=now)


def record_failure(db, worker_row, job_row, error: str, *, now: float) -> None:
    """a job the worker could not finish, dispatched by its type. a
    yield ('yielded: ...') is the worker standing aside for its own
    user: the lease is released and the item keeps its attempts, for
    every type. anything else goes through the same attempt
    bookkeeping a local failure of that type gets."""
    if str(error or "").startswith("yielded"):
        if _job_type(job_row) == store.JOB_THUMBNAILS:
            discard_staged(job_row["id"])
        store.finish_job(db, job_row["id"], int(worker_row["id"]),
                         state="expired", error=str(error)[:500], now=now)
        return
    job_type = _job_type(job_row)
    if job_type == store.JOB_LOUDNESS:
        return _record_loudness_failure(db, worker_row, job_row, error, now=now)
    if job_type == store.JOB_MARKERS:
        return _record_markers_failure(db, worker_row, job_row, error, now=now)
    if job_type == store.JOB_THUMBNAILS:
        return _record_thumbnails_failure(db, worker_row, job_row, error, now=now)
    return _record_analysis_failure(db, worker_row, job_row, error, now=now)


def _record_analysis_failure(db, worker_row, job_row, error: str, *, now: float) -> None:
    file_id, track_id = int(job_row["file_id"]), int(job_row["track_id"])
    from core.analysis import worker as analysis
    with db._get_connection() as conn:
        analysis.save_failure(conn, track_id, file_id,
                              str(error or "worker failed")[:500])
        conn.commit()
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="failed", error=str(error or "worker failed"), now=now)
    # §10: a failed job counts against the worker alongside results
    # that fail validation; enough of them and offers stop for a while
    store.note_worker_strike(db, int(worker_row["id"]), now=now)


def now_s() -> float:
    return time.time()


# ══ Phase 2: loudness, markers, thumbnails ════════════════════════════
#
# the same exchange, three more kinds of work. each feeder reads the
# backlog its local subsystem reads, with that subsystem's own needs
# logic; each result lands through that subsystem's own writers; each
# failure goes through that subsystem's own attempt bookkeeping. an
# item under a live lease of the same type, or the one the local
# subsystem is busy with, is skipped: nothing is done twice at once,
# and a claim of one type never blocks another type's item space.

_loudness_out_of_reach: dict[int, float] = {}
_media_out_of_reach: dict[tuple, float] = {}


def _media_unreachable(job_type: str, media_id: int, now: float) -> bool:
    at = _media_out_of_reach.get((job_type, int(media_id)))
    return at is not None and at >= now - _REACH_AGAIN_S


def _note_media_unreachable(job_type: str, media_id: int, now: float) -> None:
    if len(_media_out_of_reach) < _MAX_REMEMBERED:
        _media_out_of_reach[(job_type, int(media_id))] = now


def _job_doc(job_id: str, job_type: str, item: dict, size, params: dict) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "type": job_type,
        "version": JOB_VERSION,
        "lease_seconds": store.LEASE_SECONDS,
        "item": item,
        "input": {"url": f"/api/workers/jobs/{job_id}/input", "size_bytes": size},
        "params": params,
    }


def offer_job(db, config_manager, worker_row, job_type: str, *, now: float) -> Optional[dict[str, Any]]:
    """lease the next item of one type to this worker, or None."""
    if job_type == store.JOB_ANALYSIS:
        return offer_analysis_job(db, config_manager, worker_row, now=now)
    if job_type == store.JOB_LOUDNESS:
        return offer_loudness_job(db, config_manager, worker_row, now=now)
    if job_type == store.JOB_MARKERS:
        return offer_markers_job(db, config_manager, worker_row, now=now)
    if job_type == store.JOB_THUMBNAILS:
        return offer_thumbnails_job(db, config_manager, worker_row, now=now)
    return None


# ── loudness ──────────────────────────────────────────────────────────

def offer_loudness_job(db, config_manager, worker_row, *, now: float) -> Optional[dict[str, Any]]:
    """lease the next file that needs measuring (the loudness worker's
    own backlog walk, next_backlog_file), skipping what a worker
    holds, what the local worker is measuring, and what can't be
    reached from here."""
    if not type_effective_enabled(config_manager, worker_row, store.JOB_LOUDNESS):
        return None
    if store.live_job_for_worker(db, int(worker_row["id"]), now=now) is not None:
        return None
    from core import loudness as L
    from core.library2 import loudness_worker as lw
    from core.library2.paths import resolve_lib2_path
    for fid in [f for f, at in _loudness_out_of_reach.items() if at < now - _REACH_AGAIN_S]:
        _loudness_out_of_reach.pop(fid, None)
    with db._get_connection() as conn:
        store.expire_leases(conn, now=now)
        conn.commit()
        taken = (store.live_claimed_file_ids(conn, now=now, job_type=store.JOB_LOUDNESS)
                 | lw.busy_with() | set(_loudness_out_of_reach))
    skipped = 0
    after = 0
    for _ in range(1000):
        with db._get_connection() as conn:
            row = lw.next_backlog_file(conn, after, now)
            path = None
            if row is not None:
                prow = conn.execute("SELECT path FROM lib2_track_files WHERE id = ?",
                                    (int(row["id"]),)).fetchone()
                path = prow[0] if prow else None
        if row is None:
            return None
        after = int(row["id"])
        if int(row["id"]) in taken:
            continue
        local = resolve_lib2_path(path, config_manager) if path else None
        if not local:
            if len(_loudness_out_of_reach) < _MAX_REMEMBERED:
                _loudness_out_of_reach[int(row["id"])] = now
            skipped += 1
            if skipped > _MAX_UNRESOLVABLE_SKIPS:
                return None
            continue
        job_id = store.claim_job(
            db, worker_id=int(worker_row["id"]), job_type=store.JOB_LOUDNESS,
            file_id=int(row["id"]), track_id=int(row["track_id"]),
            params={"analyzer_version": L.ANALYZER_VERSION}, now=now)
        if job_id is None:
            continue
        try:
            size = os.path.getsize(local)
        except OSError:
            size = None
        return _job_doc(job_id, store.JOB_LOUDNESS,
                        {"file_id": int(row["id"]), "track_id": int(row["track_id"])},
                        size, {"analyzer_version": L.ANALYZER_VERSION})
    return None


def _refuse_result(db, worker_row, job_row, now: float, words: str):
    """the invalid-result pattern, every type: the lease is released,
    the item untouched, and the worker takes a §10 strike."""
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="expired", error="result failed validation", now=now)
    store.note_worker_strike(db, int(worker_row["id"]), now=now)
    raise InvalidResult(words)


def _record_loudness_result(db, worker_row, job_row, body: dict, *, now: float,
                            config_manager=None) -> None:
    from core import loudness as L
    from core.library2 import loudness_worker as lw
    data = body.get("loudness") if isinstance(body, dict) else None
    try:
        if not isinstance(data, dict):
            raise InvalidResult("the loudness result is missing")
        if data.get("analyzer_version") != L.ANALYZER_VERSION:
            raise InvalidResult("the analyzer version does not match this server")
        # reject only nonsense: a legitimately quiet file measures far
        # below the old -70/-30 floors (a classical track peaking at
        # -40 dB is a measurement, not a bad result). silence still
        # routes to failure bookkeeping below, as the local measurer
        # treats it
        integrated = _number(data, "integrated_lufs", low=-99.0, high=0.0)
        true_peak = _number(data, "true_peak_db", low=-99.0, high=3.0)
    except InvalidResult as e:
        _refuse_result(db, worker_row, job_row, now, str(e))
    if integrated <= -69.0:
        # silence is a failure, not a measurement (the local measurer
        # raises on it): the file's attempts count, no row lands
        _record_loudness_failure(db, worker_row, job_row, "the audio is silent", now=now)
        return
    try:
        lw.land_remote_measurement(
            db, int(job_row["file_id"]), int(job_row["track_id"]), integrated, true_peak,
            write_tags=lw.writes_on(config_manager))
    except Exception:  # noqa: BLE001 - the save rolled back; release and refuse
        store.finish_job(db, job_row["id"], int(worker_row["id"]),
                         state="expired", error="result could not be saved", now=now)
        raise InvalidResult("the result could not be saved") from None
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="done", error=None, now=now)


def _record_loudness_failure(db, worker_row, job_row, error: str, *, now: float) -> None:
    from core.library2 import loudness_worker as lw
    with db._get_connection() as conn:
        lw.store_failure(conn, int(job_row["file_id"]), int(job_row["track_id"]),
                         str(error or "worker failed"))
        conn.commit()
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="failed", error=str(error or "worker failed"), now=now)
    store.note_worker_strike(db, int(worker_row["id"]), now=now)


# ── markers ───────────────────────────────────────────────────────────

def markers_required_algo() -> str:
    """the fingerprint algorithm this server's prints are made with:
    chromaprint when fpcalc is here, soulsync's own otherwise. prints
    of different algorithms never compare, so a job pins this."""
    from core.video.markers.audio import fpcalc_path
    return "chromaprint" if fpcalc_path() else "soulsync"


def _worker_capabilities(worker_row) -> dict:
    try:
        raw = worker_row["capabilities_json"]
    except (IndexError, KeyError, TypeError):
        raw = None
    if not raw:
        return {}
    try:
        out = json.loads(raw)
        return out if isinstance(out, dict) else {}
    except (TypeError, ValueError):
        return {}


def offer_markers_job(db, config_manager, worker_row, *, now: float) -> Optional[dict[str, Any]]:
    """lease the next file the marker job wants (MarkerJob.next_file,
    which itself skips live markers claims), pinning this server's
    fingerprint algorithm. when the server requires chromaprint, only
    a worker that says it has fpcalc is offered one."""
    if not type_effective_enabled(config_manager, worker_row, store.JOB_MARKERS):
        return None
    if store.live_job_for_worker(db, int(worker_row["id"]), now=now) is not None:
        return None
    algo = markers_required_algo()
    if algo == "chromaprint" and _worker_capabilities(worker_row).get("fpcalc") is not True:
        return None
    from core.video.markers import service as markers_service
    from core.video.markers import store as markers_store
    from core.video.markers.job import MarkerJob
    vdb = _video_db()
    job = MarkerJob(vdb)
    tried: set = set()
    skipped = 0
    for _ in range(_MAX_UNRESOLVABLE_SKIPS + 1):
        fid = job.next_file(exclude=tried)
        if fid is None:
            return None
        if _media_unreachable(store.JOB_MARKERS, fid, now):
            tried.add(fid)
            continue
        ctx = markers_service.file_ctx(vdb, fid)
        if ctx is None or not ctx.local:
            _note_media_unreachable(store.JOB_MARKERS, fid, now)
            tried.add(fid)
            skipped += 1
            if skipped > _MAX_UNRESOLVABLE_SKIPS:
                return None
            continue
        opts = markers_service.options_for(vdb, ctx)
        params = {"algo": algo,
                  "recaps": bool(opts.get("markers_recaps")) and not ctx.is_movie,
                  # the worker's visual credits scan picks its span by
                  # kind: a movie's tail is scanned over min(900s, 40%),
                  # an episode's over min(420s, 40%)
                  "is_movie": bool(ctx.is_movie),
                  "analyzer_version": markers_store.ANALYZER_VERSION}
        job_id = store.claim_job(
            db, worker_id=int(worker_row["id"]), job_type=store.JOB_MARKERS,
            media_file_id=fid, params=params, now=now)
        if job_id is None:
            tried.add(fid)
            continue
        size = ctx.size
        if size is None:
            try:
                size = os.path.getsize(ctx.local)
            except OSError:
                size = None
        return _job_doc(job_id, store.JOB_MARKERS, {"media_file_id": int(fid)}, size, params)
    return None


def _decode_print_blob(value: Any, dtype: str, max_items: int, key: str):
    import numpy as np
    if not isinstance(value, str) or not value:
        raise InvalidResult(f"{key} is missing")
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception:  # noqa: BLE001
        raise InvalidResult(f"{key} is not base64") from None
    itemsize = 4 if dtype == "<u4" else 1
    if not raw or len(raw) % itemsize or len(raw) // itemsize > max_items:
        raise InvalidResult(f"{key} is the wrong size")
    return np.frombuffer(raw, dtype=dtype).copy()


def _validate_visual(value: Any, *, duration: float, is_movie: bool) -> Optional[dict]:
    """the shape visual.find_credits produces, or None (no credits
    found is a real answer), held to what the local scan actually
    guarantees (core/video/markers/visual.py: find_credits, sharpen) —
    no tighter, but no looser either: an out-of-file span here becomes
    a credits segment skipping the whole file in the season matcher."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise InvalidResult("the visual result is not an object")
    if not set(value) <= {"start", "end", "confidence", "post_credits", "sharpened"}:
        raise InvalidResult("the visual result holds keys the scan never produces")
    out = dict(value)
    for key in ("start", "end"):
        v = out.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise InvalidResult(f"the visual result's {key} is not a number")
        out[key] = float(v)
    start, end = out["start"], out["end"]
    # the scan's end of file is max(the probed duration, the last
    # frame it decoded) and it decodes 5 s past the span it was asked
    # for, so a real end can sit a little past the probed duration
    if not (0.0 <= start < end <= duration + 5.0):
        raise InvalidResult("the visual result's span is outside the file")
    # find_credits only reports credits starting in the tail: at or
    # after 60% of the file for a movie, 55% for an episode. the
    # sharpen pass may then move the start up to 10 s earlier, so the
    # floor carries that much slack and no more.
    floor = duration * (0.6 if is_movie else 0.55) - 10.0
    if start < floor:
        raise InvalidResult("the visual result's credits start before the tail")
    # the credits block find_credits accepts is at least min_len long
    # (30 s movie, 15 s episode), less the same sharpen slack
    if end - start < (30.0 if is_movie else 15.0) - 10.0:
        raise InvalidResult("the visual result's credits span is too short")
    # the scan always reports a confidence, and its own arithmetic
    # puts it in [0.55, 0.9]: 0.55 plus a share for the credits'
    # length, capped at 0.9. a result without one, or outside that
    # range, is not one the scan produced
    c = out.get("confidence")
    if isinstance(c, bool) or not isinstance(c, (int, float)) \
            or not math.isfinite(float(c)) or not (0.55 <= float(c) <= 0.9):
        raise InvalidResult("the visual result's confidence is out of range")
    out["confidence"] = float(c)
    post = out.get("post_credits")
    if post is not None:
        if (not isinstance(post, list) or len(post) != 2
                or any(isinstance(x, bool) or not isinstance(x, (int, float))
                       or not math.isfinite(float(x)) for x in post)):
            raise InvalidResult("the visual result's post_credits is not a span")
        out["post_credits"] = [float(post[0]), float(post[1])]
        post_start, post_end = out["post_credits"]
        # in both branches that emit it, find_credits sets the visual
        # end to post_credits[0] exactly: the credits run to the scene
        # after them, and the scene runs from there to post_credits[1]
        # (the later block's start, or the end of file). a post_credits
        # detached from the visual end is fabricated — and believed, it
        # becomes the credits segment's end in detect.credits. the
        # end-of-file tolerance above applies to post_credits[1] too:
        # in one branch it IS that end of file
        if abs(post_start - end) > 1.0:
            raise InvalidResult(
                "the visual result's post_credits does not start where its credits end")
        if not (end < post_end <= duration + 5.0) or not (post_start < post_end):
            raise InvalidResult("the visual result's post_credits is outside the file")
    else:
        # no post-credits scene: the scan's end is the end of the file
        # itself, so it lands at the probed duration give or take the
        # probe's own slack — never well before it
        if not (duration - 2.0 <= end <= duration + 5.0):
            raise InvalidResult("the visual result's end is not the end of the file")
    if "sharpened" in out and not isinstance(out["sharpened"], bool):
        raise InvalidResult("the visual result's sharpened is not a flag")
    return out


def _validate_markers_result(body: Any, job_row, ctx) -> tuple[dict, dict]:
    """(the state result, {region: Print}) a markers result carries,
    checked against the job's pinned algorithm and the server's own
    knowledge of the file before any of it is believed."""
    from core.video.markers import audio
    if not isinstance(body, dict) or not isinstance(body.get("markers"), dict):
        raise InvalidResult("the markers result is missing")
    data = body["markers"]
    pinned = _job_params(job_row).get("algo")
    if data.get("algo") != pinned or pinned not in ("chromaprint", "soulsync"):
        raise InvalidResult("the result's algorithm is not the job's pinned one")
    duration = _number(data, "duration", low=0.0, high=7 * 24 * 3600.0)
    if duration <= 0:
        raise InvalidResult("duration is out of range")
    if ctx is not None and ctx.runtime:
        if abs(duration - float(ctx.runtime)) > max(5.0, float(ctx.runtime) * 0.05):
            raise InvalidResult("duration does not match the file this server knows")
    prints_in = data.get("prints")
    if not isinstance(prints_in, dict):
        raise InvalidResult("the prints are missing")
    params = _job_params(job_row)
    is_movie = bool(params.get("is_movie", ctx.is_movie if ctx is not None else False))
    recaps = bool(params.get("recaps")) and not is_movie
    # which prints a result carries is the local analyze()'s own shape
    # (core/video/markers/service.py: analyze): a movie is visual only;
    # an episode always has head and tail, and a body only when recaps
    # was pinned in the job's params
    if is_movie:
        if any(prints_in.get(region) is not None for region in ("head", "tail", "body")):
            raise InvalidResult("a movie's result carries no prints")
    else:
        if prints_in.get("head") is None or prints_in.get("tail") is None:
            raise InvalidResult("an episode's result must carry head and tail prints")
        if recaps and prints_in.get("body") is None:
            raise InvalidResult("a recaps job's result must carry a body print")
        if not recaps and prints_in.get("body") is not None:
            raise InvalidResult("the result carries a body print recaps was not asked for")
    prints: dict = {}
    for region in ("head", "tail", "body"):
        entry = prints_in.get(region)
        if entry is None:
            continue
        if not isinstance(entry, dict):
            raise InvalidResult(f"the {region} print is not an object")
        fp = _decode_print_blob(entry.get("fp_b64"), "<u4", 400_000, f"the {region} print")
        env = None
        if region != "body":
            env = _decode_print_blob(entry.get("env_b64"), "u1", 120_000,
                                     f"the {region} envelope")
        offset = entry.get("offset")
        if isinstance(offset, bool) or not isinstance(offset, (int, float)) \
                or not math.isfinite(float(offset)) or not (0.0 <= float(offset) <= duration):
            raise InvalidResult(f"the {region} print's offset is out of range")
        want_offset, window = _print_window(region, duration)
        if abs(float(offset) - want_offset) > 1.0:
            raise InvalidResult(f"the {region} print's offset is not where the scan puts it")
        _check_print_size(region, fp, env, window)
        prints[region] = audio.Print(fp.astype("uint32", copy=False), float(offset),
                                     audio.STEP, str(pinned), env)
    visual = _validate_visual(data.get("visual"), duration=duration, is_movie=is_movie)
    result = {"duration": round(duration, 3), "algo": str(pinned), "visual": visual}
    return result, prints


def _print_window(region: str, duration: float) -> tuple[float, float]:
    """(offset, decoded seconds) of one region, exactly as the local
    analyze() decodes it: the head from 0 over the head window plus
    150 s, the tail over the last min(420 s, 25%), the body (recaps)
    over the whole file from 0."""
    from core.video.markers import edl
    if region == "head":
        return 0.0, min(duration, edl.head_window(duration) + 150.0)
    if region == "tail":
        length = min(420.0, duration * 0.25)
        return max(0.0, duration - length), length
    return 0.0, duration


def _check_print_size(region: str, fp, env, window: float) -> None:
    """a print's item counts tied to its decoded window: one fp item
    per STEP of sound, one envelope value per 1/75 s. the tolerance is
    ±10% plus a small slack for the fingerprint windows at the edges
    (chromaprint and soulsync's own both step at STEP; neither emits
    an item for a part-window at the very end)."""
    from core.video.markers.audio import ENV_HZ, STEP
    want_fp = window / STEP
    if abs(len(fp) - want_fp) > 0.10 * want_fp + 8:
        raise InvalidResult(f"the {region} print's length does not match its window")
    if region != "body":
        want_env = window * ENV_HZ
        if env is None or abs(len(env) - want_env) > 0.10 * want_env + ENV_HZ:
            raise InvalidResult(f"the {region} envelope's length does not match its window")


def _record_markers_result(db, worker_row, job_row, body: dict, *, now: float,
                           config_manager=None) -> None:
    from core.video.markers import service as markers_service
    vdb = _video_db()
    media_id = int(job_row["media_file_id"])
    ctx = markers_service.file_ctx(vdb, media_id)
    try:
        if ctx is None:
            raise InvalidResult("that file is not on this server anymore")
        result, prints = _validate_markers_result(body, job_row, ctx)
    except InvalidResult as e:
        _refuse_result(db, worker_row, job_row, now, str(e))
    try:
        markers_service.land_remote_analysis(vdb, ctx, result, prints)
    except Exception:  # noqa: BLE001 - the landing rolled back; release and refuse
        store.finish_job(db, job_row["id"], int(worker_row["id"]),
                         state="expired", error="result could not be saved", now=now)
        raise InvalidResult("the result could not be saved") from None
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="done", error=None, now=now)


def _record_markers_failure(db, worker_row, job_row, error: str, *, now: float) -> None:
    from core.video.markers import store as markers_store
    markers_store.note_failure(_video_db(), int(job_row["media_file_id"]),
                               str(error or "worker failed"),
                               max_attempts=3)
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="failed", error=str(error or "worker failed"), now=now)
    store.note_worker_strike(db, int(worker_row["id"]), now=now)


# ── thumbnails ────────────────────────────────────────────────────────

SHEET_NAME_MAX_BYTES = 32 * 1024 * 1024
SHEET_JOB_MAX_BYTES = 128 * 1024 * 1024

import re as _re
_SHEET_NAME = _re.compile(r"^\d+\.jpg$")


def staging_dir(job_id: str):
    """where one thumbnails job's sheets wait for their result: a
    per-job folder under the thumbnails fallback root, cleaned up
    whichever way the job ends."""
    from pathlib import Path

    from core.video import preview_thumbs as PT
    return Path(PT.fallback_root()) / "worker-staging" / str(job_id)


def discard_staged(job_id: str) -> None:
    import shutil
    shutil.rmtree(staging_dir(job_id), ignore_errors=True)


class SheetTooLarge(InvalidResult):
    """a sheet upload past a size cap. unlike a malformed upload —
    which refuses only itself — a cap violation refuses the job's
    whole staged set (the caller discards it)."""


def sweep_staging(db, *, now: float) -> None:
    """remove the staged sheet folders of jobs that are no longer
    live: lease expiry and revocation end jobs at the store layer,
    which knows nothing of the filesystem, so the staging area is
    swept here — called from the claim route and after a revocation.
    liveness is read, never written: a job counts as live only while
    its lease is unexpired, the same time-based rule the claim layer
    uses, so this sweep never does the store's expiry work itself."""
    import shutil
    root = staging_dir("sweep").parent
    if not root.is_dir():
        return
    with db._get_connection() as conn:
        live = {str(r[0]) for r in conn.execute(
            "SELECT id FROM worker_jobs WHERE state = 'claimed'"
            " AND job_type = ? AND lease_expires_at > ?",
            (store.JOB_THUMBNAILS, now))}
    for child in root.iterdir():
        if child.is_dir() and child.name not in live:
            shutil.rmtree(child, ignore_errors=True)


def save_result_file(job_row, name: str, data: bytes) -> int:
    """stage one uploaded sheet for a thumbnails job. raises
    SheetTooLarge past the per-file (32 MB) or per-job (128 MB) cap
    and InvalidResult for a name that is not a sheet name. returns the
    staged size."""
    if not _SHEET_NAME.match(str(name or "")):
        raise InvalidResult("that is not a sheet name")
    if len(data) > SHEET_NAME_MAX_BYTES:
        raise SheetTooLarge("that sheet is over the size limit")
    folder = staging_dir(job_row["id"])
    folder.mkdir(parents=True, exist_ok=True)
    total = sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
    target = folder / str(name)
    if target.exists():
        total -= target.stat().st_size
    if total + len(data) > SHEET_JOB_MAX_BYTES:
        raise SheetTooLarge("the job's sheets are over the size limit")
    target.write_bytes(data)
    # the cap check above raced any other upload of this job landing
    # at the same moment: recount now that this sheet is on disk, and
    # pull it back out if the set went over — the count on disk is
    # the truth both writers can see
    total = sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
    if total > SHEET_JOB_MAX_BYTES:
        target.unlink(missing_ok=True)
        raise SheetTooLarge("the job's sheets are over the size limit")
    return len(data)


def offer_thumbnails_job(db, config_manager, worker_row, *, now: float) -> Optional[dict[str, Any]]:
    """lease the next video the thumbnails job wants (ThumbsJob's own
    picker, which itself skips live thumbnails claims), skipping ones
    that already have a set, can't be reached, or have nowhere to go."""
    if not type_effective_enabled(config_manager, worker_row, store.JOB_THUMBNAILS):
        return None
    if store.live_job_for_worker(db, int(worker_row["id"]), now=now) is not None:
        return None
    from core.video import preview_thumbs as PT
    from core.video.preview_thumbs_job import ThumbsJob
    vdb = _video_db()
    job = ThumbsJob(vdb)
    tried: set = set()
    for _ in range(_MAX_UNRESOLVABLE_SKIPS + 1):
        row = job.next_item(exclude_ids=tried)
        if row is None:
            return None
        media_id = int(row["id"])
        if _media_unreachable(store.JOB_THUMBNAILS, media_id, now):
            tried.add(media_id)
            continue
        local = job._local(row)
        if not local or not os.path.isfile(local):
            _note_media_unreachable(store.JOB_THUMBNAILS, media_id, now)
            tried.add(media_id)
            continue
        if PT.existing(local) is not None:
            tried.add(media_id)  # a usable set already: never regenerated
            continue
        dest, _where = PT.destination(local, row.get("runtime_seconds"),
                                      fallback_used=job.fallback_used(),
                                      size=int(row["size_bytes"]))
        if dest is None:
            tried.add(media_id)
            continue
        params = {"duration_s": float(row.get("runtime_seconds") or 0),
                  "hdr": bool(row.get("dynamic_range")),
                  "width": PT.WIDTH, "cols": PT.COLS, "rows": PT.ROWS,
                  "interval_s": PT.INTERVAL_S}
        job_id = store.claim_job(
            db, worker_id=int(worker_row["id"]), job_type=store.JOB_THUMBNAILS,
            media_file_id=media_id, params=params, now=now)
        if job_id is None:
            tried.add(media_id)
            continue
        return _job_doc(job_id, store.JOB_THUMBNAILS, {"media_file_id": media_id},
                        int(row["size_bytes"]), params)
    return None


def _thumbs_row(vdb, media_id: int):
    with vdb._get_connection() as conn:
        return conn.execute(
            "SELECT relative_path, size_bytes, runtime_seconds FROM media_files "
            "WHERE id = ?", (int(media_id),)).fetchone()


def _record_thumbnails_result(db, worker_row, job_row, body: dict, *, now: float,
                              config_manager=None) -> None:
    import hashlib
    import shutil
    from pathlib import Path

    from core.video import preview_thumbs as PT
    from core.video.markers import service as markers_service
    from core.video.preview_thumbs_job import ThumbsJob, record_state
    vdb = _video_db()
    media_id = int(job_row["media_file_id"])
    job_id = str(job_row["id"])
    data = body.get("thumbnails") if isinstance(body, dict) else None
    folder = staging_dir(job_id)
    params = _job_params(job_row)
    try:
        if not isinstance(data, dict):
            raise InvalidResult("the thumbnails result is missing")
        sheets = data.get("sheets")
        if not isinstance(sheets, list) or not sheets:
            raise InvalidResult("the thumbnails result names no sheets")
        manifest: dict = {}
        for entry in sheets:
            if not isinstance(entry, dict) or not _SHEET_NAME.match(str(entry.get("name") or "")):
                raise InvalidResult("a sheet name does not check out")
            if str(entry["name"]) in manifest:
                raise InvalidResult("the result names a sheet twice")
            size = entry.get("size_bytes")
            digest = entry.get("sha256")
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0 \
                    or not isinstance(digest, str) or len(digest) != 64:
                raise InvalidResult("a sheet's size or hash does not check out")
            manifest[str(entry["name"])] = (int(size), digest.lower())
        # the duration the worker measured on the same file the job
        # pinned: finite, positive, and in agreement with the pin
        # (within 2 s or 1%, whichever is larger). a NaN or an Inf
        # here used to sail through and blow the landing up as a 500
        # with the job stranded in 'claimed'
        duration = data.get("duration_s")
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) \
                or not math.isfinite(float(duration)) or float(duration) <= 0:
            raise InvalidResult("duration_s does not check out")
        duration = float(duration)
        pinned_duration = params.get("duration_s")
        if isinstance(pinned_duration, (int, float)) and not isinstance(pinned_duration, bool) \
                and float(pinned_duration) > 0 \
                and abs(duration - float(pinned_duration)) > max(2.0, float(pinned_duration) * 0.01):
            raise InvalidResult("duration_s does not match the job's pinned duration")
        # the set itself, against the job's pinned geometry: exactly
        # the contiguous sheets preview_thumbs' own math expects
        n_sheets, cols, rows, width = _expected_sheets(params, duration)
        if set(manifest) != {f"{i}.jpg" for i in range(n_sheets)}:
            raise InvalidResult("the sheets are not the set the job's geometry makes")
        staged = {p.name: p for p in folder.iterdir() if p.is_file()} if folder.is_dir() else {}
        if set(staged) != set(manifest):
            raise InvalidResult("the staged sheets do not match the result")
        total = 0
        heights: set = set()
        for name, (size, digest) in manifest.items():
            blob = staged[name].read_bytes()
            if len(blob) != size or hashlib.sha256(blob).hexdigest() != digest:
                raise InvalidResult("a sheet's bytes do not match its hash")
            if blob[:3] != b"\xff\xd8\xff":
                raise InvalidResult("a sheet is not a jpeg")
            _check_sheet_geometry(staged[name], width, cols, rows, heights)
            total += size
        if len(heights) != 1:
            raise InvalidResult("the sheets do not agree on a height")
        if data.get("total_bytes") != total:
            raise InvalidResult("the total does not match the sheets")
    except InvalidResult as e:
        discard_staged(job_id)
        _refuse_result(db, worker_row, job_row, now, str(e))
    ctx = markers_service.file_ctx(vdb, media_id)
    row = _thumbs_row(vdb, media_id)
    if ctx is None or row is None or not ctx.local:
        discard_staged(job_id)
        _refuse_result(db, worker_row, job_row, now, "that file is not on this server anymore")
    name = os.path.basename(str(row["relative_path"]).replace("\\", "/")).lower()
    tmp = None
    try:
        # a set that appeared while the job was out (the local job
        # made it, or Jellyfin's was dropped in) is never overwritten:
        # the item is recorded done the way the local pre-check
        # records it, and the staged sheets go away
        have = PT.existing(ctx.local)
        if have is not None:
            record_state(vdb, name, int(row["size_bytes"]), "done",
                         location=have[1], nbytes=have[2])
            discard_staged(job_id)
            store.finish_job(db, job_id, int(worker_row["id"]),
                             state="done", error=None, now=now)
            return
        dest, where = PT.destination(ctx.local, duration,
                                     fallback_used=ThumbsJob(vdb).fallback_used(),
                                     size=int(row["size_bytes"]))
        if dest is None:
            # nowhere to put them is not the worker's fault: the item
            # is recorded skipped, as the local job records it, and
            # the staged sheets go away
            record_state(vdb, name, int(row["size_bytes"]), "skipped", error=where)
            discard_staged(job_id)
            store.finish_job(db, job_id, int(worker_row["id"]),
                             state="expired", error=f"no room for thumbnails: {where}",
                             now=now)
            return
        tmp = dest.with_name(dest.name + ".part")
        sheet_dir = tmp / f"{PT.WIDTH} - {PT.COLS}x{PT.ROWS}"
        try:
            shutil.rmtree(tmp, ignore_errors=True)
            sheet_dir.mkdir(parents=True, exist_ok=True)
            for sheet_name in manifest:
                shutil.copyfile(folder / sheet_name, sheet_dir / sheet_name)
            PT.install_sheets(dest, sheet_dir, tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        record_state(vdb, name, int(row["size_bytes"]), "done", location=where, nbytes=total)
    except InvalidResult:
        raise
    except Exception:  # noqa: BLE001 - a landing failure is a clean refusal, never a 500
        discard_staged(job_id)
        store.finish_job(db, job_id, int(worker_row["id"]),
                         state="expired", error="result could not be saved", now=now)
        raise InvalidResult("the result could not be saved") from None
    discard_staged(job_id)
    store.finish_job(db, job_id, int(worker_row["id"]),
                     state="done", error=None, now=now)


def _expected_sheets(params: dict, duration: float) -> tuple[int, int, int, int]:
    """(sheet count, cols, rows, tile width) for a thumbnails job:
    preview_thumbs' own picture count (estimate_bytes: one picture
    per interval plus the first frame) tiled cols x rows to a sheet.
    the count comes from the job's pinned duration when there is one
    — that is the geometry the worker was asked to make."""
    from core.video import preview_thumbs as PT
    interval = float(params.get("interval_s") or PT.INTERVAL_S)
    cols = int(params.get("cols") or PT.COLS)
    rows = int(params.get("rows") or PT.ROWS)
    width = int(params.get("width") or PT.WIDTH)
    pinned = params.get("duration_s")
    span = float(pinned) if isinstance(pinned, (int, float)) \
        and not isinstance(pinned, bool) and float(pinned) > 0 else duration
    pictures = max(1, int(span // interval) + 1)
    return -(-pictures // (cols * rows)), cols, rows, width


def _check_sheet_geometry(path, width: int, cols: int, rows: int, heights: set) -> None:
    """one staged sheet as the local generator makes them: a JPEG
    exactly width*cols across, its height (the same for every sheet,
    gathered in ``heights``) a whole number of tile rows, each tile a
    real picture's height. the generator scales the stream to the
    tile width (chapter_thumbs' scale=320:-2), so a tile is the
    stream's own aspect at that width — the media row carries no
    usable dimensions to pin it from (media_files keeps only a
    bucketed aspect label and a bucketed resolution), so the check
    is the sanity bound a real stream's tile lands inside: a strip
    sheet of 1 px tiles is not one the generator can make."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            if im.format != "JPEG":
                raise InvalidResult("a sheet is not a jpeg")
            w, h = im.size
    except InvalidResult:
        raise
    except Exception:  # noqa: BLE001 - unreadable as an image
        raise InvalidResult("a sheet does not open as an image") from None
    if w != width * cols:
        raise InvalidResult("a sheet is not the width the job's geometry makes")
    if h % rows:
        raise InvalidResult("a sheet's height is not a whole number of tile rows")
    if not (16 <= h // rows <= 1024):
        raise InvalidResult("a sheet's tile height is not one the generator makes")
    heights.add(h)


def _record_thumbnails_failure(db, worker_row, job_row, error: str, *, now: float) -> None:
    from core.video.preview_thumbs_job import record_state
    discard_staged(job_row["id"])
    vdb = _video_db()
    row = _thumbs_row(vdb, int(job_row["media_file_id"]))
    if row is not None:
        name = os.path.basename(str(row["relative_path"]).replace("\\", "/")).lower()
        record_state(vdb, name, int(row["size_bytes"]), "failed",
                     error=str(error or "worker failed")[:300])
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="failed", error=str(error or "worker failed"), now=now)
    store.note_worker_strike(db, int(worker_row["id"]), now=now)
