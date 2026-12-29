"""measures the loudness of library files whose tags have none, in the
background, so every song can be levelled.

most of a library already has ReplayGain (SoulSync writes it on import, and
other taggers do too). those files are never measured: their tags are read
back and kept. the rest (a Lidarr import, a folder dropped in by hand) are
measured with ffmpeg ebur128, an album at a time so the album gets an album
gain too, and kept in lib2_track_analysis, the working copy.

analysis lives with the files when there's a standard for it: with "Apply
ReplayGain tags" on (post_processing.replaygain_enabled, the same switch the
import uses) a new measurement also goes into the file as ReplayGain tags (R128
for Opus). this worker measures and keeps; Re-tag writes (``write_through_retag``),
the one writer of a library file's tags, under its rules: its file lock, a
locked album (#2046), a hand-tagged file or any file on an album with one,
and the tags read back into the tag cache, as a rescan would. off, nothing is
written. turn the switch on later and what was measured while it was off goes
into the files too, from the db, without running ffmpeg again (#2408). a
file that already has ReplayGain is never written over.

an album downloaded song by song has a track gain in every file and no album
gain anywhere (#2961). those are visited too, last: the album's gain is worked
out from the track gains, no ffmpeg, and put next to them. it follows the
album when another song of it arrives; an album gain another tagger wrote
stays.

how it stays out of the way:
- one file at a time, ffmpeg on one thread under nice 19 / idle io
- a scan or a sync pauses it (core/background_pause), as it does the
  enrichment workers
- it walks the files by id with a cursor, so a 300k library is one cheap
  pass, then it sleeps; a failed file is tried 3 times, a day apart
- a song someone plays with no loudness jumps the queue (``bump``): its
  album is measured next, so the next play is levelled
- no ffmpeg, or 'loudness.measure_missing' off (Settings, "Measure loudness
  in the background"): nothing is measured. writing what's already measured
  needs neither, so it still happens with the ReplayGain switch on
"""

from __future__ import annotations

import collections
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.loudness_worker")

CONFIG_KEY = "loudness.measure_missing"
MAX_ATTEMPTS = 3
RETRY_AFTER_S = 24 * 3600
IDLE_SLEEP_S = 30 * 60
BETWEEN_FILES_S = 0.5
MEASURE_TIMEOUT_S = 600
WRITE_BATCH = 50

MeasureFn = Callable[[str], Dict[str, Any]]
WriteFn = Callable[..., bool]
WRITE_KEY = "post_processing.replaygain_enabled"


def _default_measure(path: str) -> Dict[str, Any]:
    from core.replaygain import measure_loudness
    return measure_loudness(path, timeout=MEASURE_TIMEOUT_S, low_priority=True)


def _default_resolve(stored: str) -> Optional[str]:
    from core.library2.paths import resolve_lib2_path
    return resolve_lib2_path(stored)


def _live_file_sql(f: str = "f") -> str:
    return (f"COALESCE({f}.file_state, 'active') NOT IN ('deleted', 'missing_confirmed') "
            f"AND COALESCE({f}.import_status, 'imported') = 'imported' AND {f}.track_id IS NOT NULL")


def _needs_sql(a: str = "a") -> str:
    """a file with nothing yet, or a failure due another go"""
    return (f"({a}.file_id IS NULL OR ({a}.source = 'failed' AND {a}.attempts < {MAX_ATTEMPTS} "
            f"AND COALESCE({a}.analyzed_at, 0) < :retry_before))")


def next_backlog_file(conn, after_id: int, now: Optional[float] = None, *,
                      skip: Any = None) -> Optional[Dict[str, Any]]:
    """the next file past ``after_id`` with no loudness anywhere: not in its
    tag cache, not measured. walks the primary key, so it's cheap. ``skip``:
    file ids to leave out"""
    import json

    from core.loudness import TABLE
    # Probe analysis before touching the track row or parsing tags.
    # SQLite evaluates CASE lazily even when it reorders WHERE terms.
    row = conn.execute(
        f"""SELECT f.id, f.track_id, f.path, t.album_id FROM lib2_track_files f
              LEFT JOIN {TABLE} a ON a.file_id = f.id
              CROSS JOIN lib2_tracks t ON t.id = f.track_id
             WHERE f.id > :after AND {_live_file_sql('f')}
               AND f.id NOT IN (SELECT value FROM json_each(:skip))
               AND CASE WHEN {_needs_sql('a')} THEN
                   json_extract(CASE WHEN json_valid(f.tags_json) THEN f.tags_json END,
                                '$.replaygain_track_gain') IS NULL ELSE 0 END
             ORDER BY f.id LIMIT 1""",
        {"after": int(after_id), "retry_before": (now or time.time()) - RETRY_AFTER_S,
         "skip": json.dumps(sorted(int(x) for x in skip or ()))}).fetchone()
    return dict(row) if row else None


def next_album_without_gain(conn, after_album_id: int) -> Optional[int]:
    """the next album past ``after_album_id`` whose songs all have a track gain
    and at least one has no album gain, in its tags or worked out here"""
    from core.loudness import TABLE
    # Only nullness matters here. A measurement answers that without
    # validating and parsing a potentially large tag blob twice per file.
    tag = "json_extract(CASE WHEN json_valid(f.tags_json) THEN f.tags_json END, '$.replaygain_{}_gain')"
    row = conn.execute(
        f"""SELECT t.album_id FROM lib2_tracks t
              JOIN lib2_track_files f ON f.track_id = t.id AND f.is_primary = 1
              LEFT JOIN {TABLE} a ON a.file_id = f.id AND a.source <> 'failed'
             WHERE t.album_id > ? AND {_live_file_sql('f')}
             GROUP BY t.album_id
            HAVING COUNT(DISTINCT t.id) > 1
               AND SUM(COALESCE(a.track_gain, {tag.format('track')}) IS NULL) = 0
               AND SUM(COALESCE(a.album_gain, {tag.format('album')}) IS NULL) > 0
             ORDER BY t.album_id LIMIT 1""", (int(after_album_id),)).fetchone()
    return int(row[0]) if row else None


def _same_gain(one: Optional[float], two: Optional[float]) -> bool:
    """equal but for what a tag rounds off (R128 counts in 1/256 dB)"""
    return one is not None and two is not None and abs(float(one) - float(two)) < 0.02


def _takes_album_gain(own: Optional[float], written: Optional[float], album_gain: Optional[float]) -> bool:
    """may this album gain go into a file that has ``own``? when it has none, or
    has the one SoulSync wrote (``written``) and the album has changed since"""
    if album_gain is None or _same_gain(own, album_gain):
        return False
    return own is None or _same_gain(own, written)


def album_files(conn, album_id: int) -> List[Dict[str, Any]]:
    """each track's primary file on the album, for its album gain"""
    tracks = conn.execute(
        "SELECT id, duration FROM lib2_tracks WHERE album_id = ? ORDER BY disc_number, track_number, id",
        (int(album_id),)).fetchall()
    if not tracks:
        return []
    from core.library2.track_files import primary_file_rows
    files = primary_file_rows(conn, [int(r["id"]) for r in tracks])
    out = []
    for r in tracks:
        f = files.get(int(r["id"]))
        if not f or not f.get("path") or f.get("file_state") == "missing_confirmed":
            continue
        if (f.get("import_status") or "imported") != "imported":
            continue
        out.append({"file_id": int(f["id"]), "track_id": int(r["id"]), "path": f["path"],
                    "duration_s": (r["duration"] or 0) / 1000.0, "tags_json": f.get("tags_json")})
    return out


def store_failure(conn, file_id: int, track_id: int, error: Any) -> None:
    """one file's failed measurement, kept the way measure_album keeps
    it: a 'failed' row, one more attempt, the error trimmed. does not
    commit. the remote (Processync) path lands its failures here too,
    so a worker's failure and a local one are the same row."""
    from core import loudness as L
    conn.execute(
        f"""INSERT INTO {L.TABLE} (file_id, track_id, analyzed_at, source, attempts, error)
            VALUES (?, ?, ?, 'failed', 1, ?)
            ON CONFLICT(file_id) DO UPDATE SET attempts = {L.TABLE}.attempts + 1,
                analyzed_at = excluded.analyzed_at, error = excluded.error, source = 'failed'""",
        (int(file_id), int(track_id), time.time(), str(error)[:300]))


# the files being measured right now, by whichever path measures them
# here (the local worker, through measure_album): a Processync feeder
# reads this so a song is never measured in two places at once
_measuring: set = set()


def busy_with() -> set:
    """the file ids this server is measuring right now, if any"""
    return set(_measuring)


def busy_album() -> Optional[int]:
    """the album this server is working through. it measures every song on it
    that lacks one, so none of them goes to another machine meanwhile"""
    return getattr(get_worker(), "current", None)


def keep_own_tags(db: Any, file_id: int, local: str) -> bool:
    """a file that carries ReplayGain its tag cache never got: its own numbers
    are kept and nothing is measured, the way measure_album does it"""
    from core import loudness as L
    tagged = _own_replaygain(local)
    if not tagged or tagged.get("track_gain") is None:
        return False
    with db._get_connection() as conn:
        L.remember_tags(conn, int(file_id), tagged, L.reference_lufs())
        conn.commit()
    return True


def measure_album(db: Any, album_id: int, *, extra_file_id: Optional[int] = None,
                  measure: Optional[MeasureFn] = None, resolve: Optional[Callable] = None,
                  reference: Optional[float] = None, should_stop: Callable[[], bool] = lambda: False,
                  pace: Callable[[], None] = lambda: None, write_tags: bool = False,
                  skip_file_ids: Optional[set] = None) -> Dict[str, int]:
    """measure what an album lacks, then give the album its album gain.

    ffmpeg runs with no connection held; each result is written in its own
    short transaction. ``write_tags``: what was measured here also goes into
    the files as ReplayGain tags, through Re-tag (see the module notes).
    returns counts."""
    import json

    from core import loudness as L
    from core.replaygain import read_replaygain_tags

    measure = measure or _default_measure
    resolve = resolve or _default_resolve
    ref = L.reference_lufs() if reference is None else reference
    stats = {"measured": 0, "from_tags": 0, "failed": 0, "album": 0}
    # what this pass measured: file_id -> track id
    fresh: Dict[int, int] = {}
    # files with their own track gain that could take the album's
    lacking: Dict[int, int] = {}

    with db._get_connection() as conn:
        files = album_files(conn, album_id)
        ids = [f["file_id"] for f in files]
        if extra_file_id is not None and int(extra_file_id) not in ids:
            row = conn.execute(
                "SELECT f.id, f.track_id, f.path, f.tags_json, t.duration FROM lib2_track_files f "
                "JOIN lib2_tracks t ON t.id = f.track_id WHERE f.id = ?", (int(extra_file_id),)).fetchone()
            if row and row["path"]:
                files.append({"file_id": int(row["id"]), "track_id": int(row["track_id"]), "path": row["path"],
                              "duration_s": (row["duration"] or 0) / 1000.0, "tags_json": row["tags_json"],
                              "not_on_album": True})
        known = L.for_files(conn, [f["file_id"] for f in files], reference=ref)
        failed_rows = {int(r[0]): int(r[1] or 0) for r in conn.execute(
            f"SELECT file_id, attempts FROM {L.TABLE} WHERE source = 'failed' AND file_id IN "
            f"(SELECT value FROM json_each(?))", (json.dumps([f["file_id"] for f in files]),))}

    # each file's integrated loudness, for the album's: measured, or worked
    # back from its track gain (loudness = reference - gain)
    lufs: Dict[int, float] = {}
    peaks: Dict[int, float] = {}
    for f in files:
        if should_stop():
            return stats
        fid = f["file_id"]
        if skip_file_ids and fid in skip_file_ids:
            continue  # a paired worker holds this one: never measured twice at once
        have = known.get(fid)
        if have and have.get("track_gain") is not None:
            lufs[fid] = float(have["reference_lufs"]) - float(have["track_gain"])
            if have.get("track_peak"):
                peaks[fid] = float(have["track_peak"])
            continue
        if failed_rows.get(fid, 0) >= MAX_ATTEMPTS:
            continue
        local = resolve(f["path"])
        if not local:
            continue  # not reachable from here right now: the next pass tries again
        # the file's own tags first (a tag cache that never filled): never
        # measure what's already there
        try:
            tagged = L.from_tags(read_replaygain_tags(local))
        except Exception:  # noqa: BLE001
            tagged = {}
        if tagged.get("track_gain") is not None:
            with db._get_connection() as conn:
                L.remember_tags(conn, fid, tagged, ref)
                conn.commit()
            stats["from_tags"] += 1
            lufs[fid] = ref - tagged["track_gain"]
            if tagged.get("track_peak"):
                peaks[fid] = tagged["track_peak"]
            continue
        _measuring.add(fid)
        try:
            result = measure(local)
            integrated = float(result["integrated_lufs"])
            tp_db = float(result.get("true_peak_db") if result.get("true_peak_db") is not None else 0.0)
        except InterruptedError:  # the server is stopping: not the file's fault
            return stats
        except Exception as e:  # noqa: BLE001 - kept as a failure, tried again later
            with db._get_connection() as conn:
                store_failure(conn, fid, f["track_id"], e)
                conn.commit()
            stats["failed"] += 1
            logger.debug("loudness: file %s couldn't be measured: %s", fid, e)
            pace()
            continue
        finally:
            _measuring.discard(fid)
        with db._get_connection() as conn:
            peak = store_measurement(conn, fid, f["track_id"], integrated, tp_db, ref)
            conn.commit()
        stats["measured"] += 1
        fresh[fid] = int(f["track_id"])
        lufs[fid] = integrated
        peaks[fid] = peak
        pace()

    stats.update(_finish_album(db, files, known, lufs, peaks, fresh, ref, write_tags))
    return stats


def _finish_album(db: Any, files: List[Dict[str, Any]], known: Dict[int, Any],
                  lufs: Dict[int, float], peaks: Dict[int, float], fresh: Dict[int, int],
                  ref: float, write_tags: bool) -> Dict[str, int]:
    """the album tail measure_album and a remote measurement share: the
    album's gain, once every track on it is known, and the optional
    ReplayGain write-back. a file whose tags carry an album gain keeps
    its own (tags first, in core.loudness)"""
    import json

    from core import loudness as L
    stats: Dict[str, int] = {"album": 0}
    lacking: Dict[int, int] = {}
    on_album = [f for f in files if not f.get("not_on_album")]
    album_gain = album_peak = None
    if len(on_album) > 1 and all(f["file_id"] in lufs for f in on_album):
        album_lufs = L.album_loudness([lufs[f["file_id"]] for f in on_album],
                                      [f["duration_s"] for f in on_album])
        if album_lufs is not None:
            album_gain = round(ref - album_lufs, 2)
            album_peak = max((peaks[f["file_id"]] for f in on_album if f["file_id"] in peaks), default=None)
            with db._get_connection() as conn:
                for f in on_album:
                    cur = conn.execute(
                        f"""UPDATE {L.TABLE} SET album_gain = ?, album_peak = ?, reference_lufs = ?
                             WHERE file_id = ? AND source IN ('measured', 'tags')
                               AND COALESCE(reference_lufs, ?) = ?""",
                        (album_gain, album_peak, ref, f["file_id"], ref, ref))
                    if not cur.rowcount and (known.get(f["file_id"]) or {}).get("album_gain") is None:
                        # tagged in the tag cache only: keep the album numbers beside it
                        have = known.get(f["file_id"]) or {}
                        L.remember_tags(conn, f["file_id"], {
                            "track_gain": have.get("track_gain"), "track_peak": have.get("track_peak"),
                            "album_gain": album_gain, "album_peak": album_peak}, ref)
                    stats["album"] += 1
                written = {int(r[0]): r[1] for r in conn.execute(
                    f"SELECT file_id, album_written FROM {L.TABLE} WHERE file_id IN "
                    f"(SELECT value FROM json_each(?))", (json.dumps([f["file_id"] for f in on_album]),))}
                conn.commit()
            for f in on_album:
                tags = _tag_cache(f)
                if tags["track_gain"] is not None and _takes_album_gain(
                        tags["album_gain"], written.get(f["file_id"]), album_gain):
                    lacking[f["file_id"]] = int(f["track_id"])
    if write_tags and (fresh or lacking):
        # after the album gain is stored: Re-tag writes what the db holds
        stats["written"] = write_through_retag(db, {**lacking, **fresh})
    return stats


def land_remote_measurement(db: Any, file_id: int, track_id: int, integrated: float,
                            tp_db: float, *, reference: Optional[float] = None,
                            write_tags: bool = False) -> Dict[str, int]:
    """a paired worker's measurement of one file, landed exactly as a
    local one is: store_measurement, then the same album-completion and
    write-back tail measure_album runs (_finish_album), so the two
    paths cannot drift. the worker's numbers carry no gains: the track
    gain is derived here from the reference, like a local run's."""
    from core import loudness as L
    ref = L.reference_lufs() if reference is None else reference
    with db._get_connection() as conn:
        row = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?",
                           (int(track_id),)).fetchone()
        album_id = int(row[0]) if row and row[0] is not None else None
        peak = store_measurement(conn, int(file_id), int(track_id), float(integrated),
                                 float(tp_db), ref)
        conn.commit()
    stats: Dict[str, int] = {"measured": 1, "album": 0}
    if album_id is None:
        return stats
    with db._get_connection() as conn:
        files = album_files(conn, album_id)
        ids = [f["file_id"] for f in files]
        if int(file_id) not in ids:
            row = conn.execute(
                "SELECT f.id, f.track_id, f.path, f.tags_json, t.duration FROM lib2_track_files f "
                "JOIN lib2_tracks t ON t.id = f.track_id WHERE f.id = ?", (int(file_id),)).fetchone()
            if row and row["path"]:
                files.append({"file_id": int(row["id"]), "track_id": int(row["track_id"]),
                              "path": row["path"],
                              "duration_s": (row["duration"] or 0) / 1000.0,
                              "tags_json": row["tags_json"], "not_on_album": True})
        known = L.for_files(conn, [f["file_id"] for f in files], reference=ref)
    lufs: Dict[int, float] = {}
    peaks: Dict[int, float] = {}
    for f in files:
        fid = int(f["file_id"])
        if fid == int(file_id):
            lufs[fid] = float(integrated)
            peaks[fid] = peak
            continue
        have = known.get(fid)
        if have and have.get("track_gain") is not None:
            lufs[fid] = float(have["reference_lufs"]) - float(have["track_gain"])
            if have.get("track_peak"):
                peaks[fid] = float(have["track_peak"])
    stats.update(_finish_album(db, files, known, lufs, peaks,
                                {int(file_id): int(track_id)}, ref, write_tags))
    return stats


def _tag_cache(file: Dict[str, Any]) -> Dict[str, Optional[float]]:
    import json

    from core import loudness as L
    try:
        tags = json.loads(file.get("tags_json") or "{}")
    except (TypeError, ValueError):
        tags = {}
    return L.from_tags(tags if isinstance(tags, dict) else {})


def _peak_db(linear: Optional[float]) -> Optional[float]:
    import math
    if linear is None or linear <= 0:
        return None
    return 20.0 * math.log10(linear)


def store_measurement(conn, file_id: int, track_id: int, integrated: float, tp_db: float,
                      reference: float) -> float:
    """one file's ffmpeg measurement, kept as the library's: the row Re-tag
    writes ReplayGain from (``write_stored``). returns the linear peak. does
    not commit"""
    from core import loudness as L
    peak = round(10 ** (float(tp_db) / 20.0), 6)
    conn.execute(
        f"""INSERT INTO {L.TABLE} (file_id, track_id, analyzer_version, analyzed_at, integrated_lufs,
                                   true_peak_db, track_gain, track_peak, reference_lufs, source,
                                   attempts, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'measured', 0, NULL)
            ON CONFLICT(file_id) DO UPDATE SET analyzer_version = excluded.analyzer_version,
                analyzed_at = excluded.analyzed_at, integrated_lufs = excluded.integrated_lufs,
                true_peak_db = excluded.true_peak_db, track_gain = excluded.track_gain,
                track_peak = excluded.track_peak, reference_lufs = excluded.reference_lufs,
                source = 'measured', error = NULL""",
        (int(file_id), int(track_id), L.ANALYZER_VERSION, time.time(), float(integrated), float(tp_db),
         round(float(reference) - float(integrated), 2), peak, float(reference)))
    return peak


def write_through_retag(db: Any, file_tracks: Dict[int, int]) -> int:
    """the ReplayGain stored for these files (``{file id: track id}``) goes
    into them through Re-tag, the one writer of a library file's tags: its
    file lock, a locked album (#2046), hand-tagged files, the path resolver,
    and the tags read back into the tag cache. Re-tag writes it with "Apply
    ReplayGain tags" on and never over a file's own. returns how many files
    got it"""
    if not file_tracks:
        return 0
    from core.library2.retag import write_approved
    stats = write_approved(db, sorted({int(t) for t in file_tracks.values()}), [],
                           file_ids=sorted(int(f) for f in file_tracks))
    return int(stats.get("replaygain") or 0)


def _write_file(db: Any, fid: int, local: str, stored: str, track_id: int, gain: Optional[float],
                tp_db: Optional[float], album_gain: Optional[float], album_peak_db: Optional[float], *,
                keys=None, write: Optional[WriteFn] = None) -> bool:
    """one file's ReplayGain in, then its tags read back into the tag cache.
    a hand-tagged file, or one on a hand-tagged album, is left alone. ``gain``
    None: only the album's goes in, next to the file's own track gain"""
    from core.loudness import TABLE
    from core.metadata.common import get_file_lock
    from core.replaygain import write_album_gain
    from core.repair_jobs.base import is_hand_tagged_path

    if write is None:
        from core.replaygain import write_replaygain_tags as write
    if is_hand_tagged_path(stored, keys) or is_hand_tagged_path(local, keys):
        return False
    try:
        from core.library2.validation import album_is_hand_tagged
        with db._get_connection() as conn:
            if album_is_hand_tagged(conn, int(track_id)):
                return False
        with get_file_lock(local):
            ok = (write_album_gain(local, album_gain, album_peak_db) if gain is None
                  else write(local, gain, tp_db, album_gain, album_peak_db))
        if ok is False:
            logger.debug("loudness: couldn't write replaygain into file %s", fid)
            return False
        # the file's tags now carry it: read them back, as a rescan would
        from core.library2.tag_cache import read_and_persist_tag_cache
        with db._get_connection() as conn:
            read_and_persist_tag_cache(conn, fid, local)
            if album_gain is not None:
                conn.execute(f"UPDATE {TABLE} SET album_written = ? WHERE file_id = ?", (album_gain, fid))
            conn.commit()
        return True
    except Exception as e:  # noqa: BLE001 - the db keeps the measurement either way
        logger.debug("loudness: writing replaygain into file %s failed: %s", fid, e)
        return False


# ── what was measured while writing was off (#2408) ──────────────────────

def writes_on(config_manager: Any = None) -> bool:
    """the "Apply ReplayGain tags" switch: SoulSync's loudness goes into files"""
    try:
        if config_manager is None:
            from core.settings import config_manager
        return bool(config_manager.get(WRITE_KEY, False))
    except Exception:  # noqa: BLE001
        return False


def stored_measurement(conn, file_id: int, reference: float) -> Optional[Dict[str, Any]]:
    """what SoulSync measured for this file with ffmpeg, ready to write:
    {track_gain, track_peak_db, album_gain, album_peak_db} against
    ``reference``. None when it was never measured here (gains read off the
    file's own tags don't count, and a file that changed since lost its row)"""
    from core import loudness as L
    try:
        row = conn.execute(
            f"SELECT integrated_lufs, true_peak_db, track_gain, track_peak, album_gain, album_peak, "
            f"reference_lufs, source FROM {L.TABLE} "
            f"WHERE file_id = ? AND source = 'measured' AND integrated_lufs IS NOT NULL",
            (int(file_id),)).fetchone()
    except Exception:  # noqa: BLE001 - no table yet
        return None
    if not row:
        return None
    shifted = L._row_values(row, reference) or {}
    tp_db = row["true_peak_db"]
    if tp_db is None:
        tp_db = _peak_db(row["track_peak"])
    album_gain = shifted.get("album_gain")
    return {"track_gain": round(reference - float(row["integrated_lufs"]), 2),
            "track_peak_db": float(tp_db) if tp_db is not None else 0.0,
            "album_gain": album_gain,
            "album_peak_db": _peak_db(row["album_peak"]) if album_gain is not None else None}


def _own_replaygain(local: str) -> Optional[Dict[str, Optional[float]]]:
    """what the file itself says, None when it can't be read"""
    from core import loudness as L
    from core.replaygain import read_replaygain_tags
    try:
        return L.from_tags(read_replaygain_tags(local))
    except Exception:  # noqa: BLE001 - can't read it, so don't write into it either
        return None


def _stored_album_gain(conn, file_id: int, reference: float) -> Optional[Dict[str, Any]]:
    """the album gain worked out for a file, and the one SoulSync wrote into it"""
    from core import loudness as L
    try:
        row = conn.execute(
            f"SELECT track_gain, track_peak, album_gain, album_peak, album_written, reference_lufs, source "
            f"FROM {L.TABLE} WHERE file_id = ?", (int(file_id),)).fetchone()
    except Exception:  # noqa: BLE001 - no table yet
        return None
    values = L._row_values(row, reference)
    if not values or values["album_gain"] is None:
        return None
    return {"gain": values["album_gain"], "peak_db": _peak_db(values["album_peak"]), "written": row["album_written"]}


def write_stored(db: Any, file_id: int, track_id: int, stored_path: str, *, local: Optional[str] = None,
                 resolve: Optional[Callable] = None, reference: Optional[float] = None, keys=None,
                 write: Optional[WriteFn] = None, replace: bool = False) -> bool:
    """put what's already measured for a file into it as ReplayGain, no
    ffmpeg: Re-tag's ReplayGain step, under its file lock. never a file that
    already has ReplayGain (its own tags win, like everywhere else) unless
    ``replace`` (the user approved this write), a hand-tagged file, or one
    on a hand-tagged album. a file with a track gain and no album gain gets
    the album's (#2961). True when it was written"""
    from core import loudness as L
    local = local or (resolve or _default_resolve)(stored_path)
    if not local:
        return False
    ref = L.reference_lufs() if reference is None else reference
    with db._get_connection() as conn:
        have = stored_measurement(conn, file_id, ref)
        album = _stored_album_gain(conn, file_id, ref)
    if not have and not album:
        return False
    if keys is None:
        from core.repair_jobs.base import hand_tagged_path_keys
        keys = hand_tagged_path_keys(db)
    own = _own_replaygain(local)
    if not have or (not replace and (own is None or own["track_gain"] is not None)):
        if (own and album and own["track_gain"] is not None
                and _takes_album_gain(own["album_gain"], album["written"], album["gain"])
                and _write_file(db, int(file_id), local, stored_path, int(track_id), None, None,
                                album["gain"], album["peak_db"], keys=keys)):
            return True
        # the tag cache missed it: catch it up so it leaves the queue
        try:
            from core.library2.tag_cache import read_and_persist_tag_cache
            with db._get_connection() as conn:
                read_and_persist_tag_cache(conn, int(file_id), local)
                conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.debug("loudness: tag cache catch up for file %s failed: %s", file_id, e)
        return False
    return _write_file(db, int(file_id), local, stored_path, int(track_id), have["track_gain"],
                       have["track_peak_db"], have["album_gain"], have["album_peak_db"],
                       keys=keys, write=write)


def next_unwritten(conn, after_id: int, limit: int = WRITE_BATCH) -> List[Dict[str, Any]]:
    """files whose tags still lack what is known here, past ``after_id``: all
    ReplayGain of a measured one, or the album gain worked out next to a
    file's own track gain. walks the analysis table's key"""
    from core.loudness import TABLE
    try:
        rows = conn.execute(
            f"""SELECT a.file_id, f.track_id, f.path FROM {TABLE} a
                  JOIN lib2_track_files f ON f.id = a.file_id
                 WHERE a.file_id > ? AND {_live_file_sql('f')} AND f.path IS NOT NULL
                   AND CASE WHEN json_extract(CASE WHEN json_valid(f.tags_json) THEN f.tags_json END,
                                              '$.replaygain_track_gain') IS NULL
                            THEN a.source = 'measured' AND a.integrated_lufs IS NOT NULL
                            ELSE a.source <> 'failed' AND a.album_gain IS NOT NULL
                                 AND json_extract(f.tags_json, '$.replaygain_album_gain') IS NULL END
                 ORDER BY a.file_id LIMIT ?""", (int(after_id), int(limit))).fetchall()
    except Exception as e:  # noqa: BLE001 - no table yet
        logger.debug("loudness: unwritten walk failed: %s", e)
        return []
    return [dict(r) for r in rows]


class LoudnessWorker:
    """the daemon loop. pause()/resume()/paused like the enrichment workers,
    so background_pause can hold it for a scan"""

    def __init__(self, db: Any, config_manager: Any = None, *, measure: Optional[MeasureFn] = None,
                 resolve: Optional[Callable] = None, ffmpeg_ok: Optional[Callable[[], bool]] = None):
        self.db = db
        self.config_manager = config_manager
        self._measure = measure
        self._resolve = resolve
        self._ffmpeg_ok = ffmpeg_ok
        self.running = False
        self.paused = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._priority: "collections.OrderedDict[int, Optional[int]]" = collections.OrderedDict()
        self._cursor = 0
        self._songs_walked = False
        self._album_cursor = 0
        self._write_cursor = 0
        self._write_idle_until = 0.0
        self.current: Optional[int] = None
        # why it isn't measuring right now (said in the live strip), or None
        self.waiting: Optional[str] = None
        self.stats = {"measured": 0, "from_tags": 0, "failed": 0, "albums": 0, "written": 0}

    # ── lifecycle ──
    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="loudness-worker")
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

    def bump(self, album_id: Optional[int], file_id: Optional[int] = None) -> None:
        """a song with no loudness was played: its album is next"""
        if album_id is None:
            return
        with self._lock:
            self._priority[int(album_id)] = file_id
            self._priority.move_to_end(int(album_id), last=False)
            while len(self._priority) > 200:
                self._priority.popitem(last=True)
        self._wake.set()

    def status(self) -> Dict[str, Any]:
        return {"running": self.running, "paused": self.paused, "enabled": self._enabled(),
                "current_album": self.current, "cursor": self._cursor, "waiting": self.waiting,
                **self.stats}

    def _room(self) -> Optional[str]:
        """the governor's word (core/background_work): a busy cpu or a scan
        waits it; a song playing doesn't"""
        try:
            from core.background_work import MEDIUM, get_governor
            return get_governor().gate("loudness", MEDIUM)
        except Exception:  # noqa: BLE001 - no governor: background_pause still holds it
            return None

    # ── the loop ──
    def _enabled(self) -> bool:
        try:
            return bool(self.config_manager.get(CONFIG_KEY, True)) if self.config_manager else True
        except Exception:  # noqa: BLE001
            return True

    def _write_tags(self) -> bool:
        """the import's "Apply ReplayGain tags" switch: off unless turned on"""
        try:
            return bool(self.config_manager.get(WRITE_KEY, False)) if self.config_manager else False
        except Exception:  # noqa: BLE001
            return False

    def _write_back(self) -> int:
        """files measured while the ReplayGain switch was off get the stored
        numbers now, no ffmpeg. returns how many files it looked at (0: none
        left, so the loop moves on to measuring)"""
        if time.time() < self._write_idle_until:
            return 0
        with self.db._get_connection() as conn:
            rows = next_unwritten(conn, self._write_cursor)
        if not rows:
            # all caught up: look again after the next idle stretch
            self._write_cursor = 0
            self._write_idle_until = time.time() + IDLE_SLEEP_S
            return 0
        from core.library_scope import library_scope
        seen = 0
        with library_scope(None):
            for row in rows:
                if self._stop.is_set() or self.paused:
                    break
                self._write_cursor = int(row["file_id"])
                seen += 1
                if write_through_retag(self.db, {int(row["file_id"]): int(row["track_id"])}):
                    self.stats["written"] += 1
                self._stop.wait(BETWEEN_FILES_S)
        return seen

    def _have_ffmpeg(self) -> bool:
        if self._ffmpeg_ok is not None:
            return self._ffmpeg_ok()
        from core.replaygain import is_ffmpeg_available
        return is_ffmpeg_available()

    def _sleep(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _claimed(self) -> set:
        """file ids a paired Processync worker holds a live loudness
        lease on (core/workers). the same song is never measured in two
        places at once; workers are an accelerator, never a dependency:
        any trouble reading the claims reads as no claims."""
        try:
            from core.workers.store import live_claimed_file_ids
            with self.db._get_connection() as conn:
                return live_claimed_file_ids(conn, job_type="loudness")
        except Exception:  # noqa: BLE001
            return set()

    def _next(self):
        with self._lock:
            if self._priority:
                return self._priority.popitem(last=False)
        claimed = self._claimed()
        with self.db._get_connection() as conn:
            if not self._songs_walked:
                row = next_backlog_file(conn, self._cursor, skip=claimed)
                if row is not None:
                    self._cursor = int(row["id"])
                    return int(row["album_id"]), int(row["id"])
                self._songs_walked = True
            # every song has its own gain: now the albums without one. the
            # look that found no more songs isn't repeated for each of them
            album_id = next_album_without_gain(conn, self._album_cursor)
            if album_id is not None:
                self._album_cursor = album_id
                return album_id, None
        # the whole library walked: the next look starts over (new files, retries)
        self._cursor = self._album_cursor = 0
        self._songs_walked = False
        return None

    def _run(self) -> None:
        # let the server finish starting before the first ffmpeg
        self._sleep(60)
        ffmpeg_checked = None
        while not self._stop.is_set():
            try:
                if self.paused:
                    self.waiting = "paused"
                    self._sleep(30)
                    continue
                # writing what's already measured needs no ffmpeg, so it
                # runs with the measuring switched off too
                if self._write_tags() and self._write_back():
                    continue
                if not self._enabled():
                    self.waiting = "switched off"
                    self._sleep(30)
                    continue
                why = self._room()
                if why:
                    self.waiting = why
                    self._sleep(15)
                    continue
                self.waiting = None
                if ffmpeg_checked is None:
                    ffmpeg_checked = self._have_ffmpeg()
                if not ffmpeg_checked:
                    logger.info("loudness: no ffmpeg here, so songs without ReplayGain aren't measured")
                    self._sleep(IDLE_SLEEP_S * 12)
                    ffmpeg_checked = None
                    continue
                job = self._next()
                if job is None:
                    self._sleep(IDLE_SLEEP_S)
                    continue
                album_id, file_id = job
                self.current = album_id
                # every profile's files: a background job reads the whole library
                from core.library_scope import library_scope
                with library_scope(None):
                    out = measure_album(self.db, album_id, extra_file_id=file_id, measure=self._measure,
                                        resolve=self._resolve,
                                        should_stop=lambda: self._stop.is_set() or self.paused,
                                        pace=lambda: self._stop.wait(BETWEEN_FILES_S),
                                        write_tags=self._write_tags(),
                                        skip_file_ids=self._claimed())
                self.current = None
                self.stats["albums"] += 1
                for k in ("measured", "from_tags", "failed", "written"):
                    self.stats[k] += out.get(k, 0)
                self._stop.wait(BETWEEN_FILES_S)
            except Exception:  # noqa: BLE001 - a bad album never stops the worker
                logger.exception("loudness worker: an album failed")
                self.current = None
                self._sleep(60)
        self.running = False


_worker: Optional[LoudnessWorker] = None


def get_worker() -> Optional[LoudnessWorker]:
    return _worker


def start_worker(db: Any, config_manager: Any = None) -> LoudnessWorker:
    """made once at server start; deferred past a library upgrade like the others"""
    global _worker
    if _worker is None:
        _worker = LoudnessWorker(db, config_manager)
        from core.library2.migration_gate import defer_or_start
        defer_or_start(_worker, db)
    return _worker


def bump_track(conn, track_id: int, file_id: Optional[int]) -> None:
    """a played song with no loudness: measure its album next (no-op when
    the worker isn't running)"""
    worker = _worker
    if worker is None or not worker.running:
        return
    try:
        row = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (int(track_id),)).fetchone()
        if row:
            worker.bump(int(row[0]), file_id)
    except Exception as e:  # noqa: BLE001
        logger.debug("loudness bump failed: %s", e)


__all__ = ["LoudnessWorker", "album_files", "bump_track", "busy_album", "busy_with", "get_worker",
           "keep_own_tags", "land_remote_measurement", "measure_album",
           "next_album_without_gain", "next_backlog_file", "next_unwritten", "start_worker", "stored_measurement",
           "store_failure", "store_measurement", "write_stored", "write_through_retag", "writes_on"]
