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


def worker_effective_enabled(config_manager, worker_row) -> bool:
    """may this worker be offered work right now: song analysis on, the
    master switch, its own switch, not revoked, and not inside a §10 cooldown (a
    flagged worker hears 'off' on its heartbeat too, which is the
    truth: nothing will be offered until the flag passes)."""
    return bool(master_enabled(config_manager)
                and analysis_on(config_manager)
                and worker_row is not None
                and worker_row["revoked_at"] is None
                and int(worker_row["enabled"] or 0) == 1
                and not store.worker_flagged(worker_row, now=time.time()))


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
    """the local path a job's input bytes live at, or None."""
    from core.library2.paths import resolve_lib2_path
    with db._get_connection() as conn:
        row = conn.execute("SELECT path FROM lib2_track_files WHERE id = ?",
                           (int(job_row["file_id"]),)).fetchone()
    if row is None:
        return None
    return resolve_lib2_path(row[0], config_manager)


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
    """a job the worker could not finish. a yield ('yielded: ...') is
    the worker standing aside for its own user: the lease is released
    and the song keeps its attempts, the remote shape of the local
    worker's 'the user is at the machine' pause. anything else goes
    through the same attempt bookkeeping a local failure gets."""
    file_id, track_id = int(job_row["file_id"]), int(job_row["track_id"])
    if str(error or "").startswith("yielded"):
        store.finish_job(db, job_row["id"], int(worker_row["id"]),
                         state="expired", error=str(error)[:500], now=now)
        return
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
