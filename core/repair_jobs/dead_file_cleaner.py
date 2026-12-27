"""Dead File Cleaner — native Library-v2 missing-lifecycle review."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, RunFiles, get_scope_file_paths
from utils.logging_config import get_logger

logger = get_logger("repair_job.dead_files")

# files per rescan call: Stop / Pause are honoured between them
_CHUNK = 500
# a large library: files per look at the disk, and looks at the same time
_LOOK_BATCH = 500
_LOOKERS = 4
# 3.6.1's guard: from this many files on, half of them unreachable at once is
# a mount or path-mapping problem, not that many deleted files
_GUARD_MIN_FILES = 25
_GUARD_SHARE = 0.5


UNREACHABLE_TYPE = "library_unreachable"


def _file_unreachable_finding(context, *, missing: int, checked: int, sample) -> None:
    """one finding that asks the question the guard can't answer: a dropped
    mount, or files deleted on purpose? (#2005: someone who emptied their
    library had no way to say so, and it never cleared.)"""
    if not context.create_finding:
        return
    context.create_finding(
        job_id="dead_file_cleaner",
        finding_type=UNREACHABLE_TYPE,
        severity="warning",
        entity_type="library",
        entity_id="unreachable",
        file_path=None,
        title=f"{missing} of {checked} files can't be reached",
        description=(
            "This many files missing at once is usually a disconnected drive or "
            "a path mapping, so nothing was marked missing. If you deleted them, "
            "say so here and they are cleared."
        ),
        # counts move from run to run; they are not what the finding is about
        details={"outage": {"unreachable": missing, "checked": checked,
                            "example_path": sample}},
    )


def _where(subject, *, db=None, config_manager=None, conn=None) -> dict:
    """where SoulSync looked for the file, and where the song is when another
    copy of it is on disk (core/library2/dead_file_twins): the finding says
    so, and its fix is "use the file that's there"."""
    from core.library2.dead_file_twins import find_live_twin, where_looked
    out = {"looked_at": where_looked(subject.get("path"), config_manager)}
    if conn is None or subject.get("file_id") is None:
        return out
    try:
        twin = find_live_twin(conn, int(subject["file_id"]))
    except Exception as exc:  # noqa: BLE001 - the finding stands without it
        logger.debug("dead file twin lookup failed for %s: %s", subject.get("file_id"), exc)
        twin = None
    if twin:
        out["live_twin"] = {"kind": twin["kind"], "path": twin["live_path"],
                            "track_id": twin["track_id"], "file_id": twin["file_id"]}
    return out


def file_dead_findings(create_finding, subjects, check_stop=None, *, db=None,
                       config_manager=None):
    """A Dead Files finding for each confirmed-missing file. Returns
    ``(created, already_listed)``.

    With ``db`` each finding also says where SoulSync looked and, when the
    same song is on disk under another record, where it is."""
    from contextlib import closing, nullcontext
    from core.library2.maintenance_subjects import subject_details

    created = skipped = 0
    # the where-it-looked detail is extra: a db that can't open a connection
    # (a stand-in) still gets its findings, just without it
    connect = getattr(db, "_get_connection", None)
    with (closing(connect()) if callable(connect) else nullcontext()) as conn:
        for subject in subjects:
            if check_stop and check_stop():
                break
            created_now = _dead_finding(create_finding, subject, subject_details,
                                        _where(subject, db=db, config_manager=config_manager,
                                               conn=conn))
            if created_now:
                created += 1
            else:
                skipped += 1
    return created, skipped


def _dead_finding(create_finding, subject, subject_details, where) -> bool:
    """one Dead Files finding: what is missing, where SoulSync looked, and
    where the song is when it is on disk under another record"""
    details = {
        "track_id": subject["track_id"],
        "artist_id": subject.get("artist_id"),
        "title": subject.get("title"),
        "artist": subject.get("artist_name"),
        "album": subject.get("album_title"),
        "original_path": subject.get("path"),
        "album_thumb_url": subject.get("album_image"),
        "artist_thumb_url": subject.get("artist_image"),
    }
    details.update(subject_details(subject))
    details.update(where)
    twin = where.get("live_twin")
    description = (
        f'"{subject.get("title") or "Unknown"}" by '
        f'{subject.get("artist_name") or "Unknown"} was missing '
        "during two healthy storage scans."
    )
    if twin:
        description += (
            " The same song is on disk at " + str(twin["path"]) + ": "
            + ("the track already has that file, this is an old record of it."
               if twin["kind"] == "same_track" else
               "a second record of it was made when it turned up there.")
            + " Use the file that's there to make them one.")
    return bool(create_finding(
        job_id="dead_file_cleaner",
        finding_type="dead_file",
        severity="warning",
        entity_type="track",
        entity_id=f"lib2:{subject['track_id']}",
        file_path=subject.get("path"),
        title=f"Missing file: {subject.get('title') or 'Unknown'}",
        description=description,
        details=details,
    ))


def confirm_unreachable_gone(db, config_manager, create_finding) -> dict:
    """The person's answer to an unreachable-library finding: the files are
    gone. Every file that still can't be reached is confirmed missing and
    listed under Dead Files. A file that is back is left alone."""
    from core.library2.maintenance_subjects import active_file_subjects
    from core.library2.paths import resolve_lib2_path
    from core.library2.scan import rescan_files

    def _gone(subject) -> bool:
        path = subject.get("path")
        resolved = resolve_lib2_path(path, config_manager=config_manager) if path else None
        return not resolved or not os.path.exists(resolved)

    waiting = [s for s in active_file_subjects(db, config_manager, include_missing=True)
               if (s.get("file_state") or "active") in ("active", "missing_suspected")
               and _gone(s)]
    if not waiting:
        return {"success": False,
                "error": "Every file can be reached now, so there is nothing to clear. "
                         "Dismiss this or run Dead File Cleaner again."}
    file_ids = [int(s["file_id"]) for s in waiting]
    confirmed = released = 0
    for start in range(0, len(file_ids), _CHUNK):
        stats = rescan_files(db, file_ids=file_ids[start:start + _CHUNK],
                             confirmed_gone=True, source="dead_file_cleaner")
        confirmed += int(stats.get("missing_confirmed") or 0)
        released += int(stats.get("released") or 0)
    wanted = set(file_ids)
    dead = [s for s in active_file_subjects(db, config_manager, include_missing=True)
            if s.get("file_state") == "missing_confirmed" and int(s["file_id"]) in wanted]
    file_dead_findings(create_finding, dead, db=db, config_manager=config_manager)
    noun = "file" if confirmed == 1 else "files"
    message = (f"{confirmed} {noun} marked missing. They are under Dead Files, "
               f"to download again or remove.")
    if released:
        message += f" {released} track{'s are' if released != 1 else ' is'} no longer wanted."
    logger.info("Dead file cleaner: %d files confirmed gone by hand (%d of %d asked)",
                confirmed, len(dead), len(file_ids))
    return {"success": True, "action": "confirmed_missing", "message": message,
            "confirmed": confirmed}


#: the last unreachable report logged, so a library that stays the same
#: says it once at WARNING and then quietly, not as an ERROR every run
_LAST_REPORT: dict = {}


def _unreachable_hint(context, paths: list) -> str:
    """what to check, from where the unreachable paths point.

    - their folders are there but the files are not: deleted or renamed
      outside SoulSync, nothing to map
    - they all sit under one folder that is not a library folder: the music
      moved (an old /app/Transfer) and the records never followed
    - otherwise the mapping / mount advice 3.6.1 gave"""
    from core.library2.paths import resolve_lib2_ancestor
    from core.repair_worker import _path_mapping_hint

    sample = paths[:50]
    if sample and all(resolve_lib2_ancestor(p, context.config_manager) for p in sample):
        return ("Their folders are there but the files are not, so they were most likely "
                "deleted or renamed outside SoulSync. If you deleted them, answer the "
                "finding on the Tools page to clear them.")
    try:
        navidrome = str(context.config_manager.get_active_media_server() or "").lower() \
            == "navidrome"
    except Exception:  # noqa: BLE001 - no server known: not navidrome
        navidrome = False
    prefix = "" if navidrome else _shared_prefix(sample)
    if prefix and not _under_library_folder(prefix, context.config_manager):
        return (f"They all sit under {prefix}, which is not one of your library folders. "
                f"If your music moved, add the new folder in Settings -> Library -> Music "
                f"Paths, then Tools -> Update File Locations points the records at it.")
    return ("That many at once is almost always a path-mapping or mount problem, "
            "not deleted files. " + _path_mapping_hint(context.config_manager))


def _shared_prefix(paths: list) -> str:
    """the folder every path starts with, two levels deep at most
    (/app/Transfer), or '' when they don't share one"""
    split = [[part for part in p.replace("\\", "/").split("/") if part] for p in paths if p]
    if not split:
        return ""
    common = []
    for parts in zip(*[s[:2] for s in split], strict=False):
        if len(set(parts)) != 1:
            break
        common.append(parts[0])
    if not common:
        return ""
    lead = "/" if paths[0].replace("\\", "/").startswith("/") else ""
    return lead + "/".join(common)


def _under_library_folder(prefix: str, config_manager) -> bool:
    try:
        from core.library.path_resolver import library_base_dirs
        bases = [os.path.abspath(b) for b in library_base_dirs(config_manager)]
    except Exception as exc:  # noqa: BLE001 - no roots known: can't say it is outside
        logger.debug("library folders unavailable: %s", exc)
        return True
    if not bases:
        return True
    folder = os.path.abspath(prefix)
    return any(folder == b or folder.startswith(b.rstrip(os.sep) + os.sep)
               or b.startswith(folder.rstrip(os.sep) + os.sep) for b in bases)


def _unreachable_report(context, *, missing: int, checked: int, paths: list) -> str:
    """Say why a run with most of the library out of reach found nothing,
    the way 3.6.1 did: how many, one example path, and what to check.
    Nothing has been written when this runs: the guard looks first."""
    sample = paths[0] if paths else None
    hint = _unreachable_hint(context, paths)
    reason = (f"{missing} of {checked} files point to paths SoulSync can't reach. "
              f"Nothing was marked missing. Example path: {sample or 'unknown'}. {hint}")
    key = (missing, checked, sample)
    level = logger.info if _LAST_REPORT.get("key") == key else logger.warning
    _LAST_REPORT["key"] = key
    level("Dead file scan: %s", reason)
    if context.report_progress:
        context.report_progress(phase="Stopped: too many unreachable paths",
                                log_line=reason, log_type="warning")
    _file_unreachable_finding(context, missing=missing, checked=checked, sample=sample)
    return reason


def _unreachable_paths(context: JobContext, subjects: list):
    """the stored paths of these files that can't be reached, read only (no
    state is written). None when the run was stopped while looking."""
    from core.library2.paths import resolve_lib2_path
    unreachable = []
    for index, subject in enumerate(subjects):
        if index % 500 == 0 and (context.check_stop() or context.wait_if_paused()):
            return None
        path = subject.get("path")
        resolved = resolve_lib2_path(path, config_manager=context.config_manager) if path else None
        if not resolved or not os.path.exists(resolved):
            unreachable.append(path or "")
    return unreachable


def _absent(rows: list, config_manager) -> set:
    """the file ids of ``rows`` (``(path, id, state)`` in path order) that are
    not on disk. Each folder is listed once: a look per file, in the order the
    files were added, went back and forth over the disks at 80 files a second"""
    from core.library2.paths import remembered_roots, resolve_lib2_path

    absent, folder, names = set(), None, set()
    with remembered_roots():
        for path, file_id, _state in rows:
            head, name = os.path.split(path)
            if head == folder and name in names:
                continue
            found = resolve_lib2_path(path, config_manager=config_manager)
            if not found or not os.path.exists(found):
                absent.add(file_id)
            elif head != folder and os.path.basename(found) == name:
                try:
                    folder, names = head, set(os.listdir(os.path.dirname(found)))
                except OSError:
                    folder, names = None, set()
    return absent


@register_job
class DeadFileCleanerJob(RepairJob):
    job_id = "dead_file_cleaner"
    display_name = "Dead File Cleaner"
    description = "Confirms indexed files that are no longer reachable"
    help_text = (
        "Runs the Library's storage-health-aware file scan. The first healthy "
        "miss is recorded as 'checking missing'; only a second consecutive "
        "healthy miss creates a review finding. An unavailable storage root "
        "never creates a destructive finding. Approve a finding to remove the "
        "stale file reference or re-queue a monitored track."
    )
    icon = "repair-icon-deadfile"
    default_enabled = True
    default_interval_hours = 24
    # 3.6.1's guard settings: from this many files on, this share unreachable
    # at once is a mount or mapping problem
    default_settings = {'max_unresolved_fraction': _GUARD_SHARE,
                        'min_tracks_for_guard': _GUARD_MIN_FILES}
    auto_fix = False
    supports_file_scope = True

    def _guard_settings(self, context: JobContext):
        """The saved guard values, the 3.6.1 defaults when absent or garbage."""
        saved = {}
        try:
            raw = context.config_manager.get(self.get_config_key('settings'), {}) \
                if context.config_manager else {}
            saved = raw if isinstance(raw, dict) else {}
        except Exception as e:  # noqa: BLE001
            logger.debug("dead file cleaner settings not read: %s", e)
        try:
            share = float(saved.get('max_unresolved_fraction', _GUARD_SHARE))
            share = share if 0 < share <= 1 else _GUARD_SHARE
        except (TypeError, ValueError):
            share = _GUARD_SHARE
        try:
            minimum = int(saved.get('min_tracks_for_guard', _GUARD_MIN_FILES))
            minimum = minimum if minimum >= 0 else _GUARD_MIN_FILES
        except (TypeError, ValueError):
            minimum = _GUARD_MIN_FILES
        return share, minimum

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        try:
            from core.library2.maintenance_subjects import LibraryTooLarge, refuse_whole_read
            from core.library2.scan import rescan_files

            if get_scope_file_paths(context) is None:
                refuse_whole_read(context.db)
            # what this needs of each file, never every song's details at once
            before = [{"file_id": int(s["file_id"]), "path": s.get("path"), "file_state": s.get("file_state")}
                      for s in self._files(context)]
            if not before:
                return result
            file_ids = [subject["file_id"] for subject in before]
            # in chunks, so Stop and Pause work and the run shows progress, as
            # 3.6.1's did: one rescan_files call over the whole library ran to
            # the end with neither, however long it took
            total_files = len(file_ids)
            if context.report_progress:
                context.report_progress(phase=f'Checking {total_files} files...', total=total_files)
            # 3.6.1's guard, before anything is written: look first (read
            # only), and stop when too much of the set is out of reach. the
            # rescan below marks files missing as it goes, so a guard after
            # it only described what had already happened
            # (only files live now: one already marked missing is a known
            # miss waiting for review, not a sign of an outage)
            share, minimum = self._guard_settings(context)
            live = [s for s in before
                    if (s.get("file_state") or "active") == "active"]
            unreachable = _unreachable_paths(context, live)
            if unreachable is None:
                return result
            if len(live) >= minimum and live and len(unreachable) >= len(live) * share:
                result.stopped_early = _unreachable_report(
                    context, missing=len(unreachable), checked=len(live),
                    paths=[p for p in unreachable if p])
                return result
            for start in range(0, total_files, _CHUNK):
                if context.check_stop() or context.wait_if_paused():
                    return result
                # the share test above was over the whole set; the scan's own
                # test would see one chunk, where a run of deleted files next
                # to each other (168 of 3748, all in one chunk) reads as an
                # outage and nothing is ever marked (#2216). each miss still
                # needs its own library folder reachable to count
                scan = rescan_files(context.db, file_ids=file_ids[start:start + _CHUNK],
                                    outage_guard=False)
                result.scanned += int(scan.get("scanned") or 0)
                done = min(start + _CHUNK, total_files)
                if context.update_progress:
                    context.update_progress(done, total_files)
                if context.report_progress:
                    context.report_progress(scanned=done, total=total_files)
            confirmed = [s for s in self._files(context) if s.get("file_state") == "missing_confirmed"]
        except LibraryTooLarge:
            try:
                return self._scan_by_path(context, result)
            except Exception as exc:  # noqa: BLE001
                logger.error("Native dead-file scan failed: %s", exc, exc_info=True)
                result.errors += 1
                return result
        except Exception as exc:  # noqa: BLE001
            logger.error("Native dead-file scan failed: %s", exc, exc_info=True)
            result.errors += 1
            return result

        if context.update_progress:
            context.update_progress(total_files, total_files)
        if context.create_finding:
            created, skipped = file_dead_findings(
                context.create_finding, confirmed, check_stop=context.check_stop,
                db=context.db, config_manager=context.config_manager)
            result.findings_created += created
            result.findings_skipped_dedup += skipped
        return result

    @staticmethod
    def _files(context: JobContext):
        """this run's files one by one, the missing ones too"""
        from core.library2.maintenance_subjects import active_file_subjects

        files = RunFiles(context, active_file_subjects, include_missing=True)
        yield from files
        if files.failed is not None:
            raise files.failed

    def _scan_by_path(self, context: JobContext, result: JobResult) -> JobResult:
        """The same scan for a library whose records do not fit in memory:
        every path is looked at first (read only), and only the files that
        are not there, or were already waiting for a second look, are handed
        to the rescan that marks them."""
        from core.library2.maintenance_subjects import active_file_subjects, indexed_file_states
        from core.library2.scan import _made_up_server_path, rescan_files

        share, minimum = self._guard_settings(context)
        gone, again, confirmed, look_at, live = [], [], [], [], 0
        for file_id, path, state, source in indexed_file_states(context.db):
            if state == "missing_confirmed":
                confirmed.append(file_id)
            elif state == "active" or not _made_up_server_path({"path": path, "source": source}):
                # (a waiting made-up path was never a place on disk: no scan can settle it)
                look_at.append((path, file_id, state))
        look_at.sort()
        total = len(look_at)
        if context.report_progress:
            context.report_progress(phase=f'Checking {total} files...', total=total)
        batches = [look_at[i:i + _LOOK_BATCH] for i in range(0, total, _LOOK_BATCH)]
        with ThreadPoolExecutor(_LOOKERS, thread_name_prefix="dead-files") as pool:
            for start in range(0, len(batches), _LOOKERS):
                if context.check_stop() or context.wait_if_paused():
                    return result
                window = batches[start:start + _LOOKERS]
                for batch, absent in zip(window, pool.map(
                        lambda rows: _absent(rows, context.config_manager), window), strict=True):
                    for path, file_id, state in batch:
                        if state != "active":
                            again.append(file_id)
                            continue
                        live += 1
                        if file_id in absent:
                            gone.append((file_id, path))
                    result.scanned += len(batch)
                if context.update_progress:
                    context.update_progress(result.scanned, total)
        del look_at, batches
        if live and live >= minimum and len(gone) >= live * share:
            result.stopped_early = _unreachable_report(
                context, missing=len(gone), checked=live, paths=[p for _i, p in gone[:1000]])
            return result

        def allowed(ids):
            # the jobs' own rules on what a run may touch (locked albums)
            return [s for start in range(0, len(ids), _CHUNK) for s in active_file_subjects(
                context.db, context.config_manager, include_missing=True,
                file_ids=ids[start:start + _CHUNK])]

        look = [int(s["file_id"]) for s in allowed([i for i, _p in gone] + again)]
        for start in range(0, len(look), _CHUNK):
            if context.check_stop() or context.wait_if_paused():
                return result
            rescan_files(context.db, file_ids=look[start:start + _CHUNK], outage_guard=False)
        dead = [s for s in allowed(confirmed + look) if s.get("file_state") == "missing_confirmed"]
        logger.info("Dead file scan: %d of %d files not found, %d confirmed missing",
                    len(gone), live, len(dead))
        if context.create_finding:
            created, skipped = file_dead_findings(
                context.create_finding, dead, check_stop=context.check_stop)
            result.findings_created += created
            result.findings_skipped_dedup += skipped
        if context.update_progress:
            context.update_progress(total, total)
        return result

    def estimate_scope(self, context: JobContext) -> int:
        try:
            from core.library2.maintenance_subjects import active_file_subjects

            return RunFiles(context, active_file_subjects, include_missing=True).total
        except Exception:
            return 0
