"""Re-read audio files' real properties into ``lib2_track_files``.

The importer seeds file rows from the legacy DB, which only reliably knows
format+bitrate. "Refresh & Scan" calls this to probe each file on disk
(``core/imports/file_ops.probe_audio_quality`` — mutagen, ground truth) so
sample-rate/bit-depth-based quality targets (hi-res FLAC tiers) evaluate
against real values instead of format-based fallbacks.

The same pass refreshes the tag/gap cache through ``core.tag_writer``'s
canonical reader. Tag and quality probes are independent: failure of one must
not keep the other stale.

A path that no longer resolves is not automatically a deleted file. It is
first offered to the stale-index-path matcher (``core.library2.path_drift``)
scoped to exactly those rows: a rename that only reached the filesystem is
repointed and rescanned, an ambiguous folder is left for a human, and only
what survives becomes a missing observation.

Missing paths then advance only while their library root is known healthy:
one miss is suspected, two are confirmed — or one, when a person pressed
"Refresh & Scan" (``manual=True``). Unhealthy/unknown mounts defer the
transition, and a recovered path returns to active.

A confirmed miss makes a monitored track wanted again, the way Lidarr treats
a file deleted outside it. ``library.redownload_externally_deleted`` turns
that off: the deletion then counts as "don't download again" for a track left
without a file.
"""

from __future__ import annotations

import os
from contextlib import closing
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.scan")

ProgressCb = Optional[Callable[[str, int, int], None]]
MISSING_CONFIRMATION_SCANS = 2
#: A pass that loses at least this many files AND this share of everything it
#: looked at is treated as storage trouble, not as deletions: an NFS/SMB share
#: that dropped behind a mount point that still exists looks exactly like this,
#: and confirming it would queue the whole library for re-download.
MASS_MISSING_MIN = 50
MASS_MISSING_SHARE = 0.25
REDOWNLOAD_SETTING = "library.redownload_externally_deleted"


def _file_rows_in_scope(
    conn,
    *,
    album_ids: Optional[List[int]] = None,
    file_ids: Optional[List[int]] = None,
) -> Iterable[Any]:
    # Scope contract: None = whole library, [] = nothing. An empty scope must
    # never widen to a full-library scan (an artist without albums would
    # otherwise probe every file in the database).
    if album_ids is not None and file_ids is not None:
        raise ValueError("album_ids and file_ids are mutually exclusive")
    if file_ids is not None:
        if not file_ids:
            return []
        rows = []
        ids = list(dict.fromkeys(int(file_id) for file_id in file_ids))
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            rows.extend(conn.execute(
                f"""SELECT id, track_id, path, size, file_state, missing_scan_count, source
                      FROM lib2_track_files
                     WHERE id IN ({marks}) AND path IS NOT NULL AND path <> ''
                       AND COALESCE(file_state,'active')<>'deleted'""",
                chunk,
            ).fetchall())
        return rows
    if album_ids is not None:
        if not album_ids:
            return []
        # An artist or album scan runs over the library the caller is looking
        # at (#1199, E-14): the same album can have files in two of them, and
        # a "Refresh & Scan" in one must not observe -- or mark missing -- the
        # other's. Empty when nothing separates libraries.
        from core.library2.sql_util import owner_clause
        owner = owner_clause(column="tf.owner_profile_id")
        rows = []
        ids = list(dict.fromkeys(int(album_id) for album_id in album_ids))
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            rows.extend(conn.execute(
                f"""SELECT tf.id, tf.track_id, tf.path, tf.size, tf.file_state,
                             tf.missing_scan_count, tf.source
                      FROM lib2_track_files tf
                   JOIN lib2_tracks t ON t.id = tf.track_id
                   WHERE t.album_id IN ({marks}) AND tf.path IS NOT NULL AND tf.path <> ''
                     AND COALESCE(tf.file_state,'active')<>'deleted'{owner}""",
                chunk,
            ).fetchall())
        return rows
    # The caller builds the scan snapshot as it iterates. A fetchall here
    # would keep a second copy of every row until that snapshot is complete.
    return conn.execute(
        """SELECT id, track_id, path, size, file_state, missing_scan_count, source
             FROM lib2_track_files WHERE path IS NOT NULL AND path <> ''
              AND COALESCE(file_state,'active')<>'deleted'"""
    )


def _persist_missing_observation(
    database, file_id: int, *, root_healthy: bool, allow_confirm: bool = True,
    force_confirm: bool = False, conn=None,
) -> tuple:
    """Persist one missing-path observation in a short transaction.

    Returns ``(state, changed)`` — the lifecycle state the row ended up in and
    whether that differs from the state it had. ``(None, False)`` when the
    observation was deferred. The two are not the same question: a scan of a
    library with two long-gone files should keep reporting two missing files,
    but only the scan that *first* concluded it may hand the track to
    acquisition.

    ``conn`` lets the caller supply a connection it owns.  The transaction stays
    exactly as short -- one ``commit()`` per observation -- but the scan loop no
    longer pays ``sqlite3.connect`` + a full schema parse per file.  That is
    ~3.8 ms on this project's 700-object schema, i.e. ~19 minutes of pure
    connection setup on a 300k-file rescan (perf-audit PERF-10).

    ``allow_confirm=False`` caps the row at ``missing_suspected`` no matter how
    many misses it has: pathdrift25-01: a stale *filename* leaves the parent
    directory perfectly healthy, so the miss looks credible and the row used to
    reach ``missing_confirmed`` while the song sat in that very folder under a
    slightly different name.  The miss is still counted — once the reconcile
    candidate disappears, the next scan confirms immediately.

    ``force_confirm`` skips the two-scan wait.  That wait protects the
    *unattended* scan, where a share that is briefly away must not flip half a
    library to missing; it is not a service to a person standing in front of
    the "Refresh & Scan" button, who asked a direct question and expects this
    pass to answer it.
    """
    if not root_healthy:
        return None, False
    from core.library2.track_files import set_file_state

    owned = conn is None
    conn = database._get_connection() if owned else conn
    try:
        row = conn.execute(
            "SELECT file_state, missing_scan_count FROM lib2_track_files WHERE id=?",
            (int(file_id),),
        ).fetchone()
        if not row or row["file_state"] not in (
            "active", "missing_suspected", "missing_confirmed"
        ):
            return None, False
        previous = row["file_state"]
        misses = int(row["missing_scan_count"] or 0) + 1
        confirmed = allow_confirm and (
            force_confirm or misses >= MISSING_CONFIRMATION_SCANS
        )
        state = "missing_confirmed" if confirmed else "missing_suspected"
        conn.execute(
            """UPDATE lib2_track_files
                  SET missing_scan_count=?,
                      missing_since=COALESCE(missing_since, CURRENT_TIMESTAMP),
                      updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",
            (misses, int(file_id)),
        )
        set_file_state(conn, int(file_id), state)
        conn.commit()
        return state, state != previous
    finally:
        if owned:
            conn.close()


def _persist_verification_observation(conn, file_id: int, file_tags: Dict[str, Any],
                                      current: Any = ...) -> bool:
    """Adopt the file's own ``SOULSYNC_VERIFICATION`` tag into the catalogue.

    Every file the download pipeline finalizes gets this tag written
    (``core/imports/pipeline._persist_verification_status``) precisely so the
    information survives a DB reset and travels with the file. The rescan
    already reads it — dropping it left ``lib2_track_files.verification_status``
    NULL for everything imported outside the autolink callback, so the UI had
    nothing to show (issues.md T-09).

    This is an *observation*, not a new judgement:

    - an unknown tag value is ignored (never invent a fifth state);
    - a file without the tag never clears a status the catalogue already has;
    - ``human_verified`` is a person's decision and outranks any machine
      state stamped into the file, so it is never overwritten.

    ``current`` is the stored status when the caller already read it. Returns
    whether it wrote.
    """
    from core.matching.verification_status import ALL_STATUSES, HUMAN_VERIFIED

    status = str(file_tags.get("verification_status") or "").strip()
    if status not in ALL_STATUSES:
        return False
    if current is not ...:
        if (current or "") in (status, HUMAN_VERIFIED):
            return False  # read first: a no-op update still takes the write lock
    cur = conn.execute(
        """UPDATE lib2_track_files
              SET verification_status=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND COALESCE(verification_status,'') NOT IN (?, ?)""",
        (status, int(file_id), status, HUMAN_VERIFIED),
    )
    return cur.rowcount > 0


#: the quality columns a probe measures, in the order they're compared
_QUALITY_COLUMNS = ("format", "bitrate", "sample_rate", "bit_depth", "size", "quality_tier")


def _persist_present_observation(
    database,
    file_id: int,
    *,
    file_tags: Dict[str, Any],
    quality: Any = None,
    size: Optional[int] = None,
    tier: Optional[str] = None,
    conn=None,
    source='scan',
    duration_ms: Optional[int] = None,
) -> Dict[str, bool]:
    """Persist one completed file observation in a short transaction.

    Returns ``{"updated": ..., "recovered": ...}``: whether anything about the
    file changed in the catalogue, and whether it came back from a missing
    state.

    everything is read before the first write, and a column is only written
    when its value changes. a rescan of a file nobody touched writes nothing
    and takes no write lock (an UPDATE that matches nothing still takes it).

    See ``_persist_missing_observation`` for why ``conn`` exists (PERF-10).
    """
    from core.library2.tag_cache import persist_tag_cache_changed
    from core.library2.track_files import set_file_state
    from core.library2.validation import warm_finding_links

    owned = conn is None
    conn = database._get_connection() if owned else conn
    try:
        row = conn.execute(
            "SELECT file_state, missing_scan_count, missing_since, verification_status, "
            "tags_json, missing_tags_json, metadata_gaps_json, "
            f"{', '.join(_QUALITY_COLUMNS)} FROM lib2_track_files WHERE id=?", (int(file_id),)
        ).fetchone()
        if not row:
            return {"updated": False, "recovered": False}
        row = dict(row)
        changed = False
        recovered = row["file_state"] in ("missing_suspected", "missing_confirmed")
        reset_missing = int(row["missing_scan_count"] or 0) != 0 or row["missing_since"] is not None
        # The tag writer warms finding links before its first write. Only
        # warm here too if an earlier state change can take the lock.
        if recovered or reset_missing:
            warm_finding_links(conn)
        if recovered:
            set_file_state(conn, int(file_id), "active")
            changed = True
        if reset_missing:
            conn.execute(
                "UPDATE lib2_track_files SET missing_scan_count=0, missing_since=NULL WHERE id=?",
                (int(file_id),),
            )
            changed = True
        stored = None if changed else (row["tags_json"], row["missing_tags_json"], row["metadata_gaps_json"])
        changed |= persist_tag_cache_changed(conn, int(file_id), file_tags, source=source, stored=stored)[1]
        changed |= _persist_verification_observation(conn, int(file_id), file_tags,
                                                     row["verification_status"])
        if quality is not None:
            # same as the old COALESCE update: a measurement the probe didn't
            # get keeps what was there, the tier is always the new one
            new = {
                "format": quality.format, "bitrate": quality.bitrate,
                "sample_rate": quality.sample_rate, "bit_depth": quality.bit_depth,
                "size": size,
            }
            want = {k: (row[k] if v is None else v) for k, v in new.items()}
            want["quality_tier"] = tier
            if any(want[k] != row[k] for k in _QUALITY_COLUMNS):
                conn.execute(
                    f"UPDATE lib2_track_files SET {', '.join(f'{k}=?' for k in _QUALITY_COLUMNS)}, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (*[want[k] for k in _QUALITY_COLUMNS], int(file_id)),
                )
                changed = True
        elif size is not None and size != row["size"]:
            conn.execute('UPDATE lib2_track_files SET size=? WHERE id=?', (size, int(file_id)))
            changed = True
        if duration_ms and duration_ms > 0:
            # #2465: only an empty length is filled; a catalogue's own stays
            cur = conn.execute(
                "UPDATE lib2_tracks SET duration=?, updated_at=CURRENT_TIMESTAMP"
                " WHERE id=(SELECT track_id FROM lib2_track_files WHERE id=?)"
                " AND (duration IS NULL OR duration <= 0)",
                (int(duration_ms), int(file_id)),
            )
            changed |= bool(cur.rowcount)
        conn.commit()
        return {"updated": changed, "recovered": recovered}
    finally:
        if owned:
            conn.close()


def rescan_files(
    database,
    *,
    album_ids: Optional[List[int]] = None,
    file_ids: Optional[List[int]] = None,
    progress: ProgressCb = None,
    manual: bool = False,
    source='scan',
    on_presence_change: Optional[Callable[[List[int]], None]] = None,
    confirmed_gone: bool = False,
    outage_guard: bool = True,
    confirm_missing: bool = True,
) -> Dict[str, int]:
    """Probe the files in scope and persist their measured audio properties.

    ``album_ids=None`` and ``file_ids=None`` scan the whole library; an empty
    supplied list scans nothing.  The two scopes are mutually exclusive.  The
    file-id scope is used by repair/change bridges so one ReplayGain or lyrics
    approval never turns into a full-library probe.

    ``on_presence_change`` receives the track ids whose availability actually
    changed — a file confirmed gone, one that came back. Acquisition is exactly
    the consumer of that event, so a caller can mirror the wanted projection
    for those tracks immediately instead of waiting for the hourly reconcile to
    rediscover it. Never called with an empty list.

    ``manual=True`` marks a scan a person asked for by pressing "Refresh &
    Scan".  Two things then differ from the unattended sweep: an unambiguous
    stale index path is repaired instead of merely reported, and a credible
    miss is confirmed on this pass instead of on the next one.  Both are
    deliberate — see ``_reconcile_drifted_paths`` and
    ``_persist_missing_observation``.

    ``confirmed_gone=True`` is a person answering the question the outage
    guards cannot: "most of the library is unreachable" is a dropped mount or
    a library deleted on purpose, and only they know which (#2005). A file
    that still does not resolve is confirmed missing on this pass, whatever
    the share of the library and whatever its root looks like. A file that is
    there is still read as there, and a rename is still repointed first.

    ``outage_guard=False`` is for a caller that already judged the whole set
    before scanning it in pieces (Dead File Cleaner looks at every file, read
    only, before its first write). The share-of-the-batch outage test is then
    the wrong question: it sees one 500-file piece, and a run of deleted
    files that sit next to each other in the catalogue (one artist, one
    import) is far more than a quarter of that piece while being 4% of the
    library (#2216). Every miss still needs its own root to be reachable
    (``missing_path_root_is_healthy``), so an unmounted drive still advances
    nothing.

    ``confirm_missing=False`` caps a miss at ``missing_suspected``: the folder
    watcher reads a folder every time it changes, and two of its passes a
    minute apart are not the two scans the confirmation waits for. The next
    library scan confirms.

    Returns a stats dict: ``scanned`` for files that were there, ``updated``
    for the ones whose catalogue row changed (an unchanged file writes nothing),
    ``missing`` for paths that did not resolve, ``path_drift``/``path_repointed``
    for renames spotted and repaired, ``missing_suspected``/``missing_confirmed``
    for lifecycle transitions written, and ``recovered`` for files that came
    back.  ``paths_relocated`` appears when records followed a music library
    folder that moved (``core.library2.path_repoint``).  ``released`` appears when ``library.redownload_externally_deleted``
    is off and counts the tracks that are no longer wanted.  Never raises for individual files — a broken file just stays on its
    imported values.

    Stored paths are the legacy DB's (often the media server's) view of the
    filesystem, so each one goes through the shared resolver — on path-mapped
    setups the raw path never exists here and a raw ``os.path.exists`` check
    would report the whole library "missing".
    """
    stats = {
        "scanned": 0, "updated": 0, "missing": 0, "path_drift": 0,
        "path_repointed": 0, "missing_suspected": 0, "missing_confirmed": 0,
        "recovered": 0, "moved_records": 0,
    }
    from core.library.path_resolver import is_deleted_quarantine_path

    with closing(database._get_connection()) as conn:
        # Finish the snapshot and close the connection before any file I/O.
        rows = [
            dict(row)
            for row in _file_rows_in_scope(
                conn, album_ids=album_ids, file_ids=file_ids,
            )
            if not is_deleted_quarantine_path(row["path"])
        ]
        # #2465: the tracks the import never gave a length, read on this same
        # snapshot (no extra connection) before any file is opened
        need_length = _tracks_without_length(conn, (row.get("track_id") for row in rows))
        for row in rows:
            row["_needs_length"] = row.get("track_id") in need_length

    del need_length
    total = len(rows)
    presence: List[int] = []
    confirmed: List[int] = []
    _rescan_loop(database, rows, total, progress=progress, stats=stats,
                 manual=manual or confirmed_gone, presence=presence, source=source,
                 confirmed=confirmed, confirmed_gone=confirmed_gone,
                 outage_guard=outage_guard, confirm_missing=confirm_missing)
    if confirmed and not _redownload_externally_deleted():
        # Before the presence consumer: it mirrors the wanted projection, so
        # it has to see the track already released.
        try:
            stats["released"] = release_externally_deleted(database, confirmed)
        except Exception as exc:  # noqa: BLE001
            logger.error("releasing externally deleted tracks failed: %s",
                         exc, exc_info=True)
    logger.info(
        "Library file rescan: %(scanned)d probed, %(updated)d updated, "
        "%(missing)d paths absent, %(path_repointed)d repointed, "
        "%(missing_confirmed)d confirmed missing, %(recovered)d recovered, "
        "%(moved_records)d old records of moved files settled",
        stats,
    )
    if presence and on_presence_change:
        # Deliberately after the log line and outside every write path: a
        # consumer that raises must not turn a completed scan into a failure.
        try:
            on_presence_change(sorted(set(presence)))
        except Exception as exc:  # noqa: BLE001
            logger.error("presence-change consumer failed: %s", exc, exc_info=True)
    return stats


#: How many files' observations are buffered before one connection flushes them.
#: Opening a connection costs a full parse of this project's ~700-object schema
#: (measured 3.8 ms), so a per-file connection spent ~19 minutes on connection
#: setup alone in a 300k-file rescan (perf-audit PERF-10).  Buffering keeps that
#: cost amortised WITHOUT holding a connection open across the file I/O, which
#: is the invariant `test_rescan_closes_snapshot_connection_before_file_io`
#: exists to protect: probing a file is slow and unpredictable (network mounts,
#: mutagen), and a connection open across it pins the WAL.
_OBSERVATION_FLUSH_BATCH = 100


def _flush_observations(database, pending, stats, presence=None,
                        confirmed=None) -> None:
    """Apply one buffered batch on a single connection, then close it.

    Each observation still commits on its own, so the write lock is held for
    exactly as long as it was per file — only the connection is shared.

    ``presence`` collects the tracks whose *availability* changed in this
    batch — a file confirmed gone, or one that came back. That is precisely
    the event acquisition cares about, and reporting it is what lets a scan
    hand its result straight to the wanted/Wishlist mirror instead of leaving
    it for the hourly reconcile to notice.

    ``confirmed`` collects the file ids this batch moved to
    ``missing_confirmed``.
    """
    if not pending:
        return
    touched: List[int] = []
    with closing(database._get_connection()) as conn:
        for kind, track_id, payload in pending:
            if kind == "missing":
                state, changed = _persist_missing_observation(
                    database, conn=conn, **payload)
                if state:
                    touched.append(int(payload["file_id"]))
                if state:
                    stats[state] = stats.get(state, 0) + 1
                if changed and state == "missing_confirmed":
                    if presence is not None and track_id:
                        presence.append(int(track_id))
                    if confirmed is not None:
                        confirmed.append(int(payload["file_id"]))
                continue
            outcome = _persist_present_observation(database, conn=conn, **payload)
            if outcome["updated"] or outcome["recovered"]:
                touched.append(int(payload["file_id"]))
            if outcome["updated"]:
                stats["updated"] += 1
            if outcome["recovered"]:
                stats["recovered"] += 1
                if presence is not None and track_id:
                    presence.append(int(track_id))
    if touched:
        # only what changed: open pages refetch for every id they're told about
        from core.library2.validation import notify_changes
        notify_changes(touched)
    pending.clear()


def _rescan_loop(database, rows, total, *, progress, stats, manual: bool = False,
                 presence=None, source='scan', confirmed=None,
                 confirmed_gone: bool = False, outage_guard: bool = True,
                 confirm_missing: bool = True) -> None:
    """The per-file body of :func:`rescan_files`, in three ordered phases.

    The order is the behaviour, not an implementation detail:

    1. probe everything that resolves — that is the actual refresh;
    2. give every path that did *not* resolve one chance to be a rename
       rather than a deletion;
    3. only what survives both becomes a missing observation.

    Reversing 2 and 3 is what made a renamed song walk towards
    ``missing_confirmed`` and into the redownload queue.

    File I/O happens with **no** database connection open; the resulting
    observations are buffered and flushed in batches (see
    ``_OBSERVATION_FLUSH_BATCH``).
    """
    relocated: List[Dict[str, Any]] = []
    unresolved = _probe_rows(database, rows, total, progress=progress, stats=stats,
                             presence=presence, source=source, relocated=relocated)
    if relocated:
        # the file was found, but not where the record says: the music
        # library folder moved (Storm: /app/Transfer -> /music). the record
        # follows, under the same rules as Tools > Update File Locations
        from core.library2.path_repoint import repoint_scanned
        moved = repoint_scanned(database, relocated)
        if moved:
            stats["paths_relocated"] = stats.get("paths_relocated", 0) + len(moved)
        # found by a fallback, under another album folder or file name (a
        # rename outside SoulSync, a server's made-up path): the record names
        # the file it found from now on (path_drift.follow_found_paths)
        from core.library2.path_drift import follow_found_paths, found_by_fallback
        followed = follow_found_paths(database, [
            row for row in relocated if int(row["id"]) not in moved
            and found_by_fallback(row["path"], row.get("_found"))])
        if followed:
            stats["path_repointed"] += len(followed)
    if not unresolved:
        return
    repointed, ambiguous, still_missing = _reconcile_drifted_paths(
        database, unresolved, stats=stats, repair=manual,
    )
    if repointed:
        # A repointed row is an ordinary present file now: it must get the same
        # size/quality/tag refresh as every other one, or "Refresh & Scan"
        # would fix the path and leave the metadata stale until the next run.
        _probe_rows(database, repointed, len(repointed), progress=None, stats=stats,
                    presence=presence, source=source)
    _observe_missing(database, still_missing, stats=stats, manual=manual,
                     ambiguous=ambiguous, presence=presence, confirmed=confirmed,
                     confirmed_gone=confirmed_gone, outage_guard=outage_guard,
                     confirm_missing=confirm_missing)


def _probe_rows(database, rows, total, *, progress, stats,
                presence=None, source='scan', relocated=None) -> List[Dict[str, Any]]:
    """Phase 1: measure every file that resolves; return the ones that do not.

    ``relocated`` collects the rows that resolved somewhere other than their
    stored path, for the file-location pass."""
    from core.imports.file_ops import probe_audio_quality
    from core.library2.paths import resolve_lib2_path
    from core.library2.status import quality_tier
    from core.library2.tag_cache import read_tag_snapshot

    pending: list = []
    unresolved: List[Dict[str, Any]] = []
    from core.background_work.governor import yield_scan_batch
    for i, row in enumerate(rows):
        if i and i % 64 == 0:
            yield_scan_batch()
        if progress and i % 25 == 0:
            progress("scan", i, total)
        if len(pending) >= _OBSERVATION_FLUSH_BATCH:
            _flush_observations(database, pending, stats, presence)
        path = resolve_lib2_path(row["path"])
        if not path:
            unresolved.append(row)
            continue
        if relocated is not None and path != row["path"]:
            row["_found"] = path
            relocated.append(row)

        stats["scanned"] += 1
        file_tags = read_tag_snapshot(path)
        # #2465: only a track with no length is measured, so a scan of a
        # library that has them costs nothing extra
        duration_ms = None
        if row.get("_needs_length"):
            from core.audio_length import file_length_ms
            duration_ms = file_length_ms(path)
        try:
            quality = probe_audio_quality(path)
        except Exception as e:  # noqa: BLE001
            logger.debug("probe failed (%s): %s", path, e)
            quality = None
        try:
            size = os.path.getsize(path)
        except OSError:
            size = None
        tier = None
        if quality is not None:
            tier = quality_tier(quality.format, quality.bitrate, quality.bit_depth)
        pending.append(("present", row.get("track_id"), {
            "file_id": row["id"],
            "file_tags": file_tags,
            "quality": quality,
            "size": size,
            "tier": tier,
            "source": source,
            "duration_ms": duration_ms,
        }))
    _flush_observations(database, pending, stats, presence)
    return unresolved


def _tracks_without_length(conn, track_ids) -> set:
    """The tracks among ``track_ids`` with no length yet."""
    ids = sorted({int(t) for t in track_ids if t})
    if not ids:
        return set()
    found: set = set()
    try:
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            found.update(r[0] for r in conn.execute(
                f"SELECT id FROM lib2_tracks WHERE id IN ({marks})"
                " AND (duration IS NULL OR duration <= 0)", chunk))
    except Exception as exc:  # noqa: BLE001 - a length is never worth failing a scan
        logger.debug("track length lookup failed: %s", exc)
    return found


def _reconcile_drifted_paths(database, rows, *, stats, repair: bool):
    """Phase 2: ask whether an unresolvable path is a rename, not a deletion.

    "The file is not where the index says" and "the file is gone" are
    different statements, and the catalogue cannot tell them apart on its own:
    a naming-template change, a manual rename, or a reorganize that reached
    only one index all look exactly like a deletion. So the stale-index-path
    matcher gets asked first, scoped to precisely these rows — one directory
    listing per affected folder, shared across the rows in it.

    Only a single unambiguous candidate is ever applied, and only for a scan a
    person triggered; the index is repointed, no file is moved, renamed or
    deleted. Several plausible files stay ``ambiguous`` and are kept out of
    ``missing_confirmed`` for the Stale Index Paths tool to resolve, because
    handing one track's file to another is the one failure this must never
    create.

    Returns ``(repointed_rows, ambiguous_file_ids, still_missing_rows)``.
    """
    from core.library2.path_drift import apply_path_drift_fix, scan_path_drift

    file_ids = [int(row["id"]) for row in rows]
    try:
        report = scan_path_drift(database, file_ids=file_ids, limit=len(file_ids))
    except Exception as exc:  # noqa: BLE001 — a drift probe must never abort a scan
        logger.error("path drift scan failed during rescan: %s", exc, exc_info=True)
        return [], set(), rows

    proposals = {
        int(entry["file_id"]): entry for entry in report.get("proposals", [])
    }
    ambiguous = {
        int(entry["file_id"]) for entry in report.get("unresolved", [])
        if entry.get("status") == "ambiguous"
    }
    stats["path_drift"] += len(proposals) + len(ambiguous)

    if not repair:
        # Report-only mode keeps the pre-existing contract: an unambiguous
        # proposal is still evidence the song is there, so the row must not be
        # confirmed missing behind the user's back.
        return [], ambiguous | set(proposals), rows

    repointed: List[Dict[str, Any]] = []
    for row in rows:
        entry = proposals.get(int(row["id"]))
        if not entry:
            continue
        result = apply_path_drift_fix(
            database, int(row["id"]), entry["candidate_path"],
        )
        if result.get("success"):
            stats["path_repointed"] += 1
            repointed.append({**row, "path": result["path"]})
        else:
            # Someone changed the file between proposal and apply. Not an
            # error: the row simply stays unresolved and is protected from
            # confirmation this pass.
            logger.debug("path drift apply skipped (file %s): %s",
                         row["id"], result.get("error"))
            ambiguous.add(int(row["id"]))

    done = {int(row["id"]) for row in repointed}
    return repointed, ambiguous, [r for r in rows if int(r["id"]) not in done]


def _made_up_server_path(row) -> bool:
    """A relative path from Navidrome: built from the tags
    (``Artist/Album/01-02 - Title.mp3``) while the player's "Report Real
    Path" is off, never a place on disk. Its absence says nothing about the
    song, so an unattended scan must not confirm it gone and have the song
    downloaded again."""
    path = str(row.get("path") or "")
    return row.get("source") == "navidrome" and not path.startswith(("/", "\\")) \
        and path[1:2] != ":"


def _observe_missing(database, rows, *, stats, manual: bool, ambiguous,
                     presence=None, confirmed=None, confirmed_gone: bool = False,
                     outage_guard: bool = True, confirm_missing: bool = True) -> None:
    """Phase 3: what survived the drift check is genuinely absent."""
    from core.library2.paths import missing_path_root_is_healthy

    # a record of where a file used to be, when the same file is on disk
    # under another record: settled now, not after the two-scan wait, and
    # never handed on as "this song is gone" (core/library2/moved_file_records).
    #
    # BEFORE the outage check, and not counted by it (#2289). a settled record
    # needs its twin present on disk, which is exactly what an outage can't
    # show, so settling is safe whatever the numbers. it used to run only when
    # the outage check passed: a library that had been moved between mounts a
    # few times (681 records for 124 songs) had most of its records absent,
    # read as "storage is away" on every scan, and the old records were never
    # settled. the duplicate and re-tag jobs went on reading all of them.
    if rows:
        try:
            from core.library2.moved_file_records import settle_absent_rows
            settled = settle_absent_rows(database, rows)
        except Exception as exc:  # noqa: BLE001 - the ordinary lifecycle still runs
            logger.error("moved-file settle failed during rescan: %s", exc, exc_info=True)
            settled = {}
        if settled:
            stats["moved_records"] = stats.get("moved_records", 0) + len(settled)
            stats["missing"] += len(settled)
            rows = [row for row in rows if int(row["id"]) not in settled]
    if rows:
        # the same song is on disk under another track of the same album
        # (a new server id adopted it as a second track) or the track has
        # another live file: the record is settled onto it, one clear twin
        # only, never on a drive that is away (core/library2/dead_file_twins)
        try:
            from core.library2.dead_file_twins import settle_unambiguous
            # confirmed_gone: a person said the folder is gone on purpose
            # (#2827, a removed library folder), so its root being away is
            # the expected state, not an outage. the twin still has to be
            # on disk to be folded onto
            twins = settle_unambiguous(
                database, rows,
                root_healthy=(lambda _path: True) if confirmed_gone else None)
        except Exception as exc:  # noqa: BLE001 - the ordinary lifecycle still runs
            logger.error("dead-file twin settle failed during rescan: %s", exc, exc_info=True)
            twins = {}
        if twins:
            stats["dead_twins_settled"] = stats.get("dead_twins_settled", 0) + len(twins)
            stats["missing"] += len(twins)
            rows = [row for row in rows if int(row["id"]) not in twins]

    # a file already confirmed missing is a known miss, not news of an outage:
    # a library someone emptied and confirmed would otherwise read as a
    # dropped mount on every scan after it (#2005)
    fresh = sum(1 for row in rows if row.get("file_state") != "missing_confirmed")
    mass = (not confirmed_gone and outage_guard and fresh >= MASS_MISSING_MIN
            and fresh > MASS_MISSING_SHARE * (stats["scanned"] + len(rows)))
    if mass:
        stats["mass_missing_deferred"] = len(rows)
        logger.warning(
            "Library scan: %d of %d files unreachable at once - treating it as "
            "a storage outage, no file is marked missing", len(rows),
            stats["scanned"] + len(rows))
    pending: list = []
    for row in rows:
        stats["missing"] += 1
        # pathdrift25-01: "unresolvable" and "gone" are not the same thing, and
        # neither is "gone" and "the storage is away". Only a reachable root
        # makes absence credible; on an unmounted library nothing advances.
        pending.append(("missing", row.get("track_id"), {
            "file_id": row["id"],
            "root_healthy": confirmed_gone or (
                not mass and missing_path_root_is_healthy(row["path"])),
            "allow_confirm": (confirm_missing or confirmed_gone)
                             and int(row["id"]) not in ambiguous
                             and (manual or not _made_up_server_path(row)),
            "force_confirm": bool(manual),
        }))
        if len(pending) >= _OBSERVATION_FLUSH_BATCH:
            _flush_observations(database, pending, stats, presence, confirmed)
    _flush_observations(database, pending, stats, presence, confirmed)


def _redownload_externally_deleted() -> bool:
    try:
        from core.settings import config_manager
        return bool(config_manager.get(REDOWNLOAD_SETTING, True))
    except Exception:  # noqa: BLE001 - unreadable config keeps the default
        return True


def release_externally_deleted(database, file_ids: List[int]) -> int:
    """Stop wanting the tracks whose files were deleted outside SoulSync.

    Only a track left without a live file in the same library counts: a FLAC
    deleted next to a kept MP3 is a quality question, not a deletion of the
    song. The rule is the one the removal dialog's "Don't download again"
    writes, an explicit per-track unmonitor, so an album or artist toggle
    later does not bring the track back on its own.

    Returns the number of tracks released.
    """
    from core.library2 import ADMIN_PROFILE_ID
    from core.library2.monitor_rules import PROVENANCE_USER, record_rule
    from core.library2.wanted import recompute_wanted

    ids = sorted({int(file_id) for file_id in file_ids})
    if not ids:
        return 0
    released = 0
    with closing(database._get_connection()) as conn:
        by_profile: Dict[int, set] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            for row in conn.execute(
                f"""SELECT f.track_id, f.owner_profile_id
                      FROM lib2_track_files f
                     WHERE f.id IN ({marks}) AND f.file_state='missing_confirmed'
                       AND NOT EXISTS (
                           SELECT 1 FROM lib2_track_files o
                            WHERE o.track_id = f.track_id AND o.id <> f.id
                              AND o.owner_profile_id IS f.owner_profile_id
                              AND o.path IS NOT NULL AND TRIM(o.path) <> ''
                              AND COALESCE(o.file_state,'active') = 'active')""",
                chunk,
            ):
                owner = row["owner_profile_id"]
                profile_id = int(owner) if owner is not None else ADMIN_PROFILE_ID
                by_profile.setdefault(profile_id, set()).add(int(row["track_id"]))
        for profile_id, track_set in by_profile.items():
            track_ids = sorted(track_set)
            if profile_id == ADMIN_PROFILE_ID:
                # The monitored column is the shared library's flag only.
                for start in range(0, len(track_ids), 500):
                    chunk = track_ids[start:start + 500]
                    marks = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"UPDATE lib2_tracks SET monitored=0, updated_at=CURRENT_TIMESTAMP "
                        f"WHERE id IN ({marks}) AND monitored=1", chunk)
            for track_id in track_ids:
                record_rule(conn, "track", track_id, False, PROVENANCE_USER,
                            profile_id=profile_id)
            recompute_wanted(conn, profile_id=profile_id, track_ids=track_ids)
            released += len(track_ids)
        conn.commit()
    if released:
        logger.info("Library scan: %d track(s) deleted outside SoulSync "
                    "will not be downloaded again", released)
    return released


__all__ = ["MISSING_CONFIRMATION_SCANS", "release_externally_deleted", "rescan_files"]
