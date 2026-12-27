"""Corrupt File Detector maintenance job (#1000).

Some tracks in a library can be physically damaged — the file plays with
skips/mutes or won't decode at all. Causes range from a bad slskd source to a
dying disk to an interrupted/in-place tag rewrite. Damaged FLACs are frame-level
corrupt: no amount of re-tagging fixes them; the audio data itself is gone, so
the only cure is a fresh download.

This scans library FLAC files and DECODE-TESTS each one — preferring ``flac -t``
(which also verifies the STREAMINFO MD5, exactly what a user runs by hand), and
falling back to a full ffmpeg decode. Any file that fails to decode cleanly is
surfaced as a finding.

Approving a finding (repair_worker._fix_corrupt_audio) moves the corrupt file to
the deleted-files quarantine, drops its DB row so the track goes missing, and
re-adds it to the Wishlist so the real version downloads again — same delete+re-download payload as the preview-clip
tool. The scan itself ONLY creates findings; nothing is deleted or wishlisted
without the user approving (auto_fix is off), and findings can be fixed in bulk or
one at a time from the findings list like every other job.

Decode-testing is real work (it decodes the whole file), so this is opt-in and
respects stop/pause per file. The optional ``only_modified_within_days`` setting
narrows the scan to recently-touched files for a fast, targeted pass.

Passing files are remembered by size and mtime (``audio_integrity_checks``), so a
later run only decodes what changed, what failed, or what has not been re-tested
for ``recheck_after_days``. Decodes run on ``workers`` threads; findings,
progress and every database write stay on the scanning thread.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Dict, Iterable, Optional, Tuple

from core.library.path_resolver import resolve_library_file_path
from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, RunFiles, scoped_file_subjects
from utils.logging_config import get_logger

logger = get_logger("repair_jobs.audio_corruption")

# FLAC only for now: it's the format the damage was reported on and the one
# `flac -t` can MD5-verify. Other formats would need a looser ffmpeg-only check.
_CORRUPT_CHECK_EXTS = {'.flac'}
_DECODE_TIMEOUT_S = 600


def _resolve(file_path: str, context: JobContext) -> Optional[str]:
    """Resolve a stored library path to one this process can read.

    MUST pass the context's transfer folder + config_manager — a bare
    ``resolve_library_file_path(path)`` has no base directories to suffix-walk,
    so for Docker/NAS users (whose DB paths are the MEDIA SERVER's view) every
    single file silently resolved to None and the whole scan was skips (#1000
    follow-up: '6741 FLAC files decode-tested, 0 corrupt, 6741 skipped' in 0.1s)."""
    if not file_path:
        return None
    resolved = resolve_library_file_path(
        file_path,
        transfer_folder=context.transfer_folder,
        config_manager=context.config_manager,
    )
    if not resolved and os.path.isfile(file_path):
        resolved = file_path
    return resolved


def _first_error_line(text: Optional[str]) -> str:
    for line in (text or '').splitlines():
        line = line.strip()
        if line:
            return line[:200]
    return ''


# "Got error code 0:FLAC__STREAM_DECODER_ERROR_STATUS_LOST_SYNC after processing
# 4010344 samples"
_GAVE_UP_RE = re.compile(r'after processing (\d+) samples')


def _clock(seconds: float) -> str:
    return f'{int(seconds) // 60}:{int(seconds) % 60:02d}'


def _where_it_gave_up(path: str, said: str) -> Tuple[Optional[float], str]:
    """(seconds of the song after the spot ``flac -t`` gave up at, that spot in
    words), (None, '') when it named none or the file doesn't say how long it is"""
    spot = _GAVE_UP_RE.search(said or '')
    if not spot:
        return None, ''
    try:
        from mutagen.flac import FLAC
        info = FLAC(path).info
        total, rate = int(info.total_samples or 0), int(info.sample_rate or 0)
    except Exception as e:  # noqa: BLE001 - a header this broken has no length
        logger.debug("[Corrupt File Detector] no length for %s: %s", path, e)
        return None, ''
    if total <= 0 or rate <= 0:
        return None, ''
    done = min(int(spot.group(1)), total)
    return (total - done) / rate, f'at {_clock(done / rate)} of {_clock(total / rate)}'


def check_flac_integrity(path: str) -> Tuple[bool, str]:
    """Decode-test a FLAC. Returns (ok, reason).

    ``ok=True`` → decoded clean (or we couldn't run a test, in which case we
    NEVER flag — a false positive here leads to a delete). ``ok=False`` → real
    corruption, with a short reason. Prefers ``flac -t`` (verifies the STREAMINFO
    MD5); falls back to a full ffmpeg decode.
    """
    flac_bin = shutil.which('flac')
    if flac_bin:
        try:
            proc = subprocess.run([flac_bin, '-t', '-s', path],
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=_DECODE_TIMEOUT_S)
        except (subprocess.TimeoutExpired, OSError):
            return True, ''  # our own failure — don't flag a good file
        if proc.returncode == 0:
            return True, ''
        left_s, where = _where_it_gave_up(path, proc.stderr)
        # the whole song came out and only the last frame or something behind it
        # is off. the import takes such a file, and telling people to download
        # it again never ended: every copy of that rip has it (#3029)
        from core.imports.decode_check import AUDIBLE_S
        if left_s is not None and left_s <= AUDIBLE_S:
            logger.info("[Corrupt File Detector] %s plays to its end, only the last %.2fs is damaged",
                        os.path.basename(path), left_s)
            return True, ''
        reason = _first_error_line(proc.stderr) or 'flac -t reported errors'
        return False, f'{reason} ({where})' if where else reason

    ffmpeg_bin = shutil.which('ffmpeg')
    if ffmpeg_bin:
        try:
            proc = subprocess.run(
                [ffmpeg_bin, '-v', 'error', '-nostdin', '-i', path, '-f', 'null', '-'],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=_DECODE_TIMEOUT_S)
        except (subprocess.TimeoutExpired, OSError):
            return True, ''
        err = (proc.stderr or '').strip()
        if proc.returncode != 0 or err:
            return False, _first_error_line(err) or 'ffmpeg decode errors'
        return True, ''

    # No decoder available → can't test → never flag.
    return True, ''


def _file_identity(path: str):
    """``(size, mtime_ns)`` of ``path``, or ``None`` when it is not there."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_size, stat.st_mtime_ns)


def _whole_library(context: JobContext) -> bool:
    """True when this run saw every library file (``base.whole_library_run``,
    shared with the other jobs that remember answers)."""
    from core.repair_jobs.base import whole_library_run
    return whole_library_run(context)


def _decoder_available() -> bool:
    return bool(shutil.which('flac') or shutil.which('ffmpeg'))


class _IntegrityMemory:
    """Which files passed a decode test, and as what (size, mtime_ns).

    Its own small table, created on first use, so it needs nothing from the
    music database's migrations. Keyed on the RESOLVED path: the one that was
    actually decoded. Failures are never remembered; a damaged file is tested
    again every run until it is replaced. Any database problem disables the
    memory for the run instead of failing the scan.
    """

    def __init__(self, conn):
        self._conn = conn
        # Buffered and written in one short transaction per flush: holding a
        # write transaction open across dozens of decodes would lock the
        # music database for everything else SoulSync is doing.
        self._passed = []
        self._forgotten = []

    @classmethod
    def open(cls, db) -> Optional['_IntegrityMemory']:
        try:
            conn = db._get_connection()
            conn.execute("""
                CREATE TABLE IF NOT EXISTS audio_integrity_checks (
                    path TEXT PRIMARY KEY,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    checked_at REAL NOT NULL
                )
            """)
            conn.commit()
            return cls(conn)
        except Exception as e:
            logger.debug("[Corrupt File Detector] no result memory this run: %s", e)
            return None

    def load(self) -> Dict[str, Tuple[int, int, float]]:
        try:
            return {row[0]: (row[1], row[2], row[3]) for row in self._conn.execute(
                "SELECT path, size, mtime_ns, checked_at FROM audio_integrity_checks")}
        except Exception as e:
            logger.debug("[Corrupt File Detector] could not read result memory: %s", e)
            return {}

    def passed(self, path: str, identity: Tuple[int, int]) -> None:
        self._passed.append((path, identity[0], identity[1], time.time()))

    def forget(self, path: str) -> None:
        self._forgotten.append((path,))

    def prune(self, keep: Iterable[str], known: Iterable[str]) -> int:
        gone = [(path,) for path in set(known) - set(keep)]
        self._forgotten.extend(gone)
        return len(gone)

    def commit(self) -> None:
        if not (self._passed or self._forgotten):
            return
        try:
            with self._conn:
                if self._passed:
                    self._conn.executemany(
                        "INSERT OR REPLACE INTO audio_integrity_checks "
                        "(path, size, mtime_ns, checked_at) VALUES (?, ?, ?, ?)", self._passed)
                if self._forgotten:
                    self._conn.executemany(
                        "DELETE FROM audio_integrity_checks WHERE path = ?", self._forgotten)
        except Exception as e:
            logger.debug("[Corrupt File Detector] could not save result memory: %s", e)
        self._passed, self._forgotten = [], []

    def close(self) -> None:
        self.commit()
        try:
            self._conn.close()
        except Exception as exc:
            logger.debug("[Corrupt File Detector] error closing result memory: %s", exc)


@register_job
class AudioCorruptionDetectorJob(RepairJob):
    job_id = 'audio_corruption_detector'
    display_name = 'Corrupt File Detector'
    description = 'Decode-tests library FLAC files and flags damaged ones to re-download'
    help_text = (
        'Scans your library and DECODE-TESTS each FLAC file to find ones that are '
        'physically damaged — audio that skips, mutes, or fails to decode. Damage '
        'can come from a bad download source, a failing disk, or an interrupted tag '
        'write. It uses `flac -t` when available (which also verifies the file\'s MD5 '
        'signature, the same check you\'d run by hand) and falls back to a full ffmpeg '
        'decode.\n\n'
        'A finding is created for each damaged file. Frame-corrupt audio cannot be '
        'repaired by re-tagging — the data itself is gone — so approving a finding '
        'moves the file to the deleted-files folder (restorable until retention clears '
        'it), marks the track missing, and re-adds it to your Wishlist so the real '
        'version downloads again. You can fix findings one at a time or in bulk.\n\n'
        'This is opt-in and does real work (it decodes every file). Files that pass '
        'are remembered, so later runs only decode files that are new, changed, '
        'failed before, or have not been re-tested in a while.\n\n'
        'Requires the flac or ffmpeg binary to run the decode test.\n\n'
        'Settings:\n'
        '  - only_modified_within_days: only test files modified in the last N days '
        '(0 = test everything).\n'
        '  - recheck_after_days: re-test an unchanged file that passed once it is this '
        'many days old (0 = re-test every file every run).\n'
        '  - workers: how many files to decode at once (1-8).'
    )
    icon = 'repair-icon-lossless'
    default_enabled = False
    default_interval_hours = 168  # weekly
    default_settings = {
        'only_modified_within_days': 0,
        'recheck_after_days': 30,
        'workers': 2,
    }
    setting_options: dict = {}
    auto_fix = False
    supports_file_scope = True

    def _setting_int(self, context: JobContext, key: str, default: int) -> int:
        """A numeric setting. The Tools page saves job settings as one dict under
        ``repair.jobs.<id>.settings``; this job used to read only the flat
        ``repair.jobs.<id>.<key>``, so a value set in the UI never applied.
        Both are read, the dict first."""
        cm = getattr(context, 'config_manager', None)
        if cm is None:
            return default
        saved = cm.get(self.get_config_key('settings'), {})
        value = saved.get(key) if isinstance(saved, dict) else None
        if value is None:
            value = cm.get(self.get_config_key(key), None)
        try:
            return default if value is None else int(value)
        except (TypeError, ValueError):
            return default

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()

        if not _decoder_available():
            logger.info("[Corrupt File Detector] neither flac nor ffmpeg on PATH — "
                        "skipping (a decode test can't run without one)")
            return result

        within_days = self._setting_int(context, 'only_modified_within_days', 0)
        cutoff_mtime = (time.time() - within_days * 86400) if within_days > 0 else None

        from core.library2.maintenance_subjects import active_file_subjects
        from core.repair_jobs.filesystem_subjects import filesystem_audio_files

        # FLAC only, so progress reflects the real work-list
        files = RunFiles(context, active_file_subjects, extensions=_CORRUPT_CHECK_EXTS)
        loose = filesystem_audio_files(context, extensions=_CORRUPT_CHECK_EXTS)

        def rows():
            for subject in files:
                yield {
                    'id': f"lib2:{subject['track_id']}",
                    'title': subject['title'],
                    'artist_name': subject['artist_name'],
                    'album_title': subject['album_title'],
                    'file_path': str(subject["path"]),
                    'subject': subject,
                }
            if files.failed is not None:
                # 3.6.1 counted this as an error. the loose files still get
                # their test, but the run never saw the catalogue, so it isn't
                # a full pass
                logger.error("[Corrupt File Detector] V2 subject enumeration failed: %s",
                             files.failed, exc_info=files.failed)
                result.errors += 1
            for file_path in loose:
                yield {
                    'id': None,
                    'title': os.path.splitext(os.path.basename(file_path))[0],
                    'artist_name': None,
                    'album_title': os.path.basename(os.path.dirname(file_path)),
                    'file_path': file_path,
                    'subject': None,
                }

        total = files.total + len(loose)
        if context.update_progress:
            context.update_progress(0, total)
        if context.report_progress:
            context.report_progress(phase=f'Decode-testing {total} FLAC files...', total=total)

        recheck_days = max(0, self._setting_int(context, 'recheck_after_days', 30))
        workers = min(8, max(1, self._setting_int(context, 'workers', 2)))
        memory = _IntegrityMemory.open(context.db)
        try:
            return self._scan_files(context, result, rows(), total, cutoff_mtime,
                                    recheck_days, workers, memory, files)
        finally:
            if memory:
                memory.close()

    def _scan_files(self, context, result, rows, total, cutoff_mtime,
                    recheck_days, workers, memory, files) -> JobResult:
        remembered_rows = memory.load() if memory else {}

        unresolved = outside_window = remembered = 0
        tested = corrupt = done = since_commit = 0
        stopped = False
        seen_paths = set()
        now = time.time()

        def to_decode():
            """resolve and stat each file as the pool gets to it: the ones that
            need a decode. a list of them all held every song's details for as
            long as the decodes ran, days on a big library"""
            nonlocal unresolved, outside_window, remembered, done, stopped
            for row in rows:
                if context.check_stop():
                    stopped = True
                    return
                result.scanned += 1
                resolved = _resolve(row['file_path'], context)
                identity = _file_identity(resolved) if resolved else None
                if identity is not None:
                    seen_paths.add(resolved)
                    known = remembered_rows.get(resolved)
                    # Optional "recently modified only" narrowing — cheap stat, big speedup.
                    if cutoff_mtime is not None and identity[1] / 1e9 < cutoff_mtime:
                        outside_window += 1
                    elif (recheck_days and known and (known[0], known[1]) == identity
                            and now - known[2] < recheck_days * 86400):
                        remembered += 1
                    else:
                        yield row, resolved, identity
                        continue
                elif not resolved:
                    unresolved += 1
                result.skipped += 1
                done += 1
                if done % 200 == 0:
                    if context.update_progress:
                        context.update_progress(done, total)
                    if context.report_progress:
                        context.report_progress(
                            phase=f'Decode-testing {done}/{total} ({remembered} passed recently)...',
                            scanned=done, total=total)

        # Only the tests run on the pool; everything they report is handled
        # here, on this thread.
        pending = {}
        queue = to_decode()
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='flac-test') as pool:
            def top_up():
                while len(pending) < workers * 2:
                    item = next(queue, None)
                    if item is None:
                        return
                    pending[pool.submit(check_flac_integrity, item[1])] = item

            top_up()
            while pending:
                finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    row, resolved, identity_before = pending.pop(future)
                    done += 1
                    tested += 1
                    since_commit += 1
                    corrupt += self._handle_verdict(context, result, memory, row, resolved,
                                                    identity_before, future, done, total)
                if memory and since_commit >= 50:
                    memory.commit()
                    since_commit = 0
                if context.check_stop() or context.wait_if_paused():
                    stopped = True
                    for future in pending:
                        future.cancel()  # the ones not started yet
                    break
                top_up()
        # a stop: the pool waited for the decodes already running, and any that
        # finished before the stop was seen; keep those so the next run does
        # not decode the same files again
        for future, (row, resolved, identity_before) in pending.items():
            if future.done() and not future.cancelled():
                done += 1
                tested += 1
                corrupt += self._handle_verdict(context, result, memory, row, resolved,
                                                identity_before, future, done, total)

        # A full pass saw every library FLAC, so remembered files it did not see
        # have left the library. Not when paths failed to resolve: an unmounted
        # library "sees" nothing, and forgetting everything would cost a full
        # re-decode of a library that never changed.
        # Nor when the run saw one library or one artist: the files it did not
        # see are still there.
        if (memory and not stopped and cutoff_mtime is None and unresolved * 100 <= total
                and files.failed is None and _whole_library(context)):
            memory.prune(seen_paths, remembered_rows)
        if stopped:
            return result

        if context.update_progress:
            context.update_progress(total, total)
        # An honest summary: 'decode-tested' means DECODED, not merely seen —
        # the old line reported every skip as tested, which hid the path-
        # resolution failure completely ('6741 decode-tested ... in 0.1s').
        logger.info(
            "[Corrupt File Detector] %d of %d FLAC files decode-tested, %d corrupt "
            "(%d new findings), %d passed recently, %d path-unresolved, "
            "%d outside the modified window",
            tested, total, corrupt, result.findings_created, remembered, unresolved,
            outside_window)
        if total and unresolved == total:
            # Every single path failed to resolve — that's a mapping problem,
            # not a healthy library. Say so where the user is looking.
            msg = ("No library paths could be resolved to readable files — the DB "
                   "stores your media server's paths. Check Settings → Library → "
                   "Music Paths (or your Docker mounts) so SoulSync can reach them.")
            logger.warning("[Corrupt File Detector] %s", msg)
            if context.report_progress:
                context.report_progress(phase='No library paths resolved',
                                        log_line=msg, log_type='error')
        return result

    def _handle_verdict(self, context, result, memory, row, resolved,
                        identity_before, future, done, total) -> bool:
        """Record one decode verdict. True when the file is corrupt."""
        title = row['title'] or 'Unknown'
        artist = row['artist_name'] or 'Unknown'
        if context.report_progress:
            context.report_progress(
                scanned=done, total=total,
                phase=f'Decode-testing {done}/{total}...',
                log_line=f'{artist} — {title}', log_type='info')
        if context.update_progress and done % 5 == 0:
            context.update_progress(done, total)
        try:
            ok, reason = future.result()
        except Exception as e:
            logger.debug("[Corrupt File Detector] decode test errored for %s: %s",
                         os.path.basename(resolved), e)
            result.errors += 1
            return False

        # A decode verdict only means something if the bytes under it held
        # still. The scan walks the library while the import pipeline is
        # still moving files into it, and a cross-device move is
        # copy-then-delete — so `flac -t` reading a half-written FLAC
        # reports exactly what a genuinely damaged one does. The finding was
        # then written against a path that had already moved on.
        identity_after = _file_identity(resolved)
        if identity_after is None or identity_after != identity_before:
            # Moved, replaced or still growing under the test — not evidence.
            logger.debug(
                "[Corrupt File Detector] %s changed during the decode test "
                "(%s -> %s) — not flagging",
                os.path.basename(resolved), identity_before, identity_after)
            result.skipped += 1
            if context.report_progress:
                context.report_progress(
                    log_line=(f'Skipped {artist} — {title}: the file changed '
                              f'while it was being tested'), log_type='info')
            return False

        if ok:
            if memory:
                memory.passed(resolved, identity_after)
            return False
        if memory:
            memory.forget(resolved)

        if context.report_progress:
            context.report_progress(
                log_line=f'Corrupt: {artist} — {title} ({reason})', log_type='error')

        if context.create_finding:
            try:
                subject = row.get('subject')
                finding_details = {
                    'track_id': row['id'],
                    'title': row['title'],
                    'artist': row['artist_name'],
                    'album': row['album_title'],
                    'reason': reason,
                    'original_path': row['file_path'],
                }
                if subject:
                    from core.library2.maintenance_subjects import subject_details

                    finding_details.update(subject_details(subject))
                inserted = context.create_finding(
                    job_id=self.job_id,
                    finding_type='corrupt_audio',
                    severity='error',
                    entity_type='track' if subject else 'file',
                    entity_id=str(row['id']) if row['id'] is not None else None,
                    file_path=row['file_path'],
                    title=f'Corrupt file: {artist} - {title}',
                    # The walk reaches audio the catalogue does not know, and
                    # those findings have no track to put back on the
                    # wishlist. Promising a re-download there was a promise
                    # the fix could not keep.
                    description=(
                        f'"{title}" by {artist} failed a decode test '
                        f'({reason}). The audio is damaged and can\'t be repaired by '
                        're-tagging — approve to move it to the deleted-files folder and '
                        're-download the real version.'
                        if subject else
                        f'This file failed a decode test ({reason}). The audio is '
                        'damaged and can\'t be repaired by re-tagging. It is not in '
                        'your library, so approve to move it to the deleted-files '
                        'folder — nothing will be queued to replace it.'),
                    details=finding_details)
                if inserted:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
            except Exception as e:
                logger.debug("[Corrupt File Detector] create finding failed for track %s: %s",
                             row['id'], e)
                result.errors += 1
        return True

    def estimate_scope(self, context: JobContext) -> int:
        count = 0
        try:
            from core.library2.maintenance_subjects import active_file_subjects

            count += sum(
                1 for subject in scoped_file_subjects(context, active_file_subjects(
                    context.db, context.config_manager,
                )) if str(subject.get("path") or "").lower().endswith(".flac")
            )
        except Exception as exc:
            logger.debug("Could not estimate indexed FLAC scope: %s", exc)
        try:
            from core.repair_jobs.filesystem_subjects import filesystem_audio_files

            count += len(filesystem_audio_files(
                context, extensions=_CORRUPT_CHECK_EXTS,
            ))
        except Exception as exc:
            logger.debug("Could not estimate filesystem FLAC scope: %s", exc)
        return count
