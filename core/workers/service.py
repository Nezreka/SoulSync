"""the job exchange: what the server offers a worker, what a result
must look like, and how a finished job lands.

the feeder reads the same backlog the local analysis worker reads, in
the same order of wanting: songs someone just played or just added
first (the local worker's priority and wanted lists), then the plain
backlog newest-first. an item under a live lease is skipped, so a song
is never analyzed in two places at once.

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
import time
from typing import Any, Optional

from core.workers import store

JOB_VERSION = 1

# how many backlog candidates to walk past when their files cannot be
# resolved on this machine before concluding there is nothing to offer
_MAX_UNRESOLVABLE_SKIPS = 25


def master_enabled(config_manager) -> bool:
    """the workers.enabled switch. on unless the owner turned it off;
    off means no jobs are offered, heartbeats still answer."""
    if config_manager is None:
        return True
    value = config_manager.get("workers.enabled", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def worker_effective_enabled(config_manager, worker_row) -> bool:
    return bool(master_enabled(config_manager)
                and worker_row is not None
                and worker_row["revoked_at"] is None
                and int(worker_row["enabled"] or 0) == 1)


# ── the feeder ────────────────────────────────────────────────────────

def _candidate_rows(db, *, now: float) -> list[sqlite3.Row]:
    """backlog rows in offer order, live-claimed items left out. the
    wanted list comes first (just played, just added); the plain
    backlog behind it is walked newest-first, far enough that a few
    files this machine cannot resolve do not hide the rest."""
    from core.analysis.worker import MusicAnalysisWorker
    with db._get_connection() as conn:
        store.expire_leases(conn, now=now)
        claimed = store.live_claimed_file_ids(conn)
        rows: list[sqlite3.Row] = []
        seen: set[int] = set(claimed)
        for file_id in MusicAnalysisWorker.wanted_files(conn, skip=claimed):
            row = MusicAnalysisWorker._if_needed(conn, int(file_id))
            if row is not None and int(row["id"]) not in seen:
                seen.add(int(row["id"]))
                rows.append(row)
        for _ in range(_MAX_UNRESOLVABLE_SKIPS + 2):
            row = MusicAnalysisWorker.next_file(conn, skip=seen)
            if row is None:
                break
            seen.add(int(row["id"]))
            rows.append(row)
        return rows


def offer_analysis_job(db, config_manager, worker_row, *, now: float) -> Optional[dict[str, Any]]:
    """lease the next analysis item to this worker, as a job document,
    or None when there is nothing it may have: the master switch off,
    the worker's own switch off, or the backlog empty/resolved."""
    if not worker_effective_enabled(config_manager, worker_row):
        return None
    from core.library2.paths import resolve_lib2_path
    skipped = 0
    for row in _candidate_rows(db, now=now):
        local = resolve_lib2_path(row["file_path"], config_manager)
        if not local:
            skipped += 1
            if skipped > _MAX_UNRESOLVABLE_SKIPS:
                return None
            continue
        job_id = store.claim_job(
            db, worker_id=int(worker_row["id"]), job_type=store.JOB_ANALYSIS,
            file_id=int(row["id"]), track_id=int(row["track_id"]), now=now)
        if job_id is None:
            continue  # another worker won this one in the meantime
        try:
            size = os.path.getsize(local)
        except OSError:
            size = None
        from core.analysis.features import FEATURE_VERSION
        return {
            "job_id": job_id,
            "type": store.JOB_ANALYSIS,
            "version": JOB_VERSION,
            "lease_seconds": store.LEASE_SECONDS,
            "item": {"file_id": int(row["id"]), "track_id": int(row["track_id"])},
            "input": {"url": f"/api/workers/jobs/{job_id}/input",
                      "size_bytes": size},
            "params": {"feature_version": FEATURE_VERSION},
        }
    return None


def resolve_job_input(db, config_manager, job_row) -> Optional[str]:
    """the local path a job's input bytes live at, or None."""
    from core.library2.paths import resolve_lib2_path
    with db._get_connection() as conn:
        row = conn.execute("SELECT file_path FROM lib2_track_files WHERE id = ?",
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
    key = result.get("key")
    if key is not None and (not isinstance(key, str) or not normalize_key(key)):
        raise InvalidResult("key is not a key this server knows")
    _number_list(result, "waveform", shortest=10, longest=1000)
    features = _number_list(result, "features", shortest=8, longest=4096)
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

def record_result(db, worker_row, job_row, body: dict, *, now: float) -> None:
    """save one finished analysis. raises InvalidResult for a body the
    server will not save; in that case the lease is released and the
    song untouched."""
    from core.analysis.worker import MusicAnalysisWorker
    try:
        result = validate_result(body.get("analysis"), body.get("embedding_b64"))
    except InvalidResult:
        store.finish_job(db, job_row["id"], int(worker_row["id"]),
                         state="expired", error="result failed validation", now=now)
        raise
    file_id, track_id = int(job_row["file_id"]), int(job_row["track_id"])
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT tags_json FROM lib2_track_files WHERE id = ?", (file_id,)).fetchone()
        tags: dict = {}
        if row is not None and row[0]:
            try:
                tags = json.loads(row[0]) or {}
            except (TypeError, ValueError):
                tags = {}
        prow = conn.execute("SELECT bpm FROM lib2_tracks WHERE id = ?",
                            (track_id,)).fetchone()
        provider_bpm = prow[0] if prow else None
        chosen = MusicAnalysisWorker.choose(result, tags, provider_bpm)
        # workers never write tags into files; the server-side writer
        # owns that decision exactly as it does for local runs
        MusicAnalysisWorker.save(conn, track_id, file_id, result, chosen,
                                 tags_written=False)
        conn.commit()
    MusicAnalysisWorker._invalidate_index()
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
    from core.analysis.worker import MusicAnalysisWorker
    with db._get_connection() as conn:
        MusicAnalysisWorker.save_failure(conn, track_id, file_id,
                                         str(error or "worker failed")[:500])
        conn.commit()
    store.finish_job(db, job_row["id"], int(worker_row["id"]),
                     state="failed", error=str(error or "worker failed"), now=now)


def now_s() -> float:
    return time.time()
