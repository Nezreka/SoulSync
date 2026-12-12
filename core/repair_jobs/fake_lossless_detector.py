"""Fake Lossless Detector Job — detects FLAC/WAV files transcoded from lossy sources."""

import json
import os
import subprocess

from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob
from utils.logging_config import get_logger

logger = get_logger("repair_job.fake_lossless")

LOSSLESS_EXTENSIONS = {'.flac', '.wav', '.aiff', '.aif'}
_ffprobe_warned = False


@register_job
class FakeLosslessDetectorJob(RepairJob):
    job_id = 'fake_lossless_detector'
    display_name = 'Fake Lossless Detector'
    description = 'Detects FLAC/WAV files likely transcoded from lossy'
    help_text = (
        'Checks FLAC, WAV and AIFF files for the sign of a lossy source (like MP3 or '
        'AAC): music up to about 15 kHz and nothing at all above 19.5 kHz, where an '
        'encoder cuts off. It measures three parts of each song, skips quiet ones, and '
        'flags a file only when every part it could read says so, at any sample rate. '
        'It is the same check downloads go through on import.\n\n'
        'Files flagged as fake lossless are reported as findings. You may want to '
        're-download them from a better source or keep the lossy version.'
    )
    icon = 'repair-icon-lossless'
    default_enabled = False
    default_interval_hours = 168
    # the old 'spectral_cutoff_khz' setting measured nothing real (#2482):
    # a stored value is ignored
    default_settings: dict = {}
    auto_fix = False

    def scan(self, context: JobContext) -> JobResult:
        global _ffprobe_warned
        result = JobResult()

        # Check if ffprobe is available
        if not _is_ffprobe_available():
            if not _ffprobe_warned:
                logger.warning("ffprobe not found — Fake Lossless Detector requires ffmpeg/ffprobe to be installed")
                _ffprobe_warned = True
            return result

        # old findings close only on a scan that can measure their files again
        retire_unmeasured_findings(context.db)


        # Indexed subjects carry stable catalogue identity. Filesystem-only
        # subjects remain eligible too: spectral analysis does not require an
        # import, and dropping those files was a cutover regression.
        lossless_files = []
        native_subjects = {}
        try:
            from core.library2.maintenance_subjects import active_file_subjects
            from core.library2.paths import resolve_lib2_path

            for subject in active_file_subjects(
                context.db, context.config_manager,
            ):
                raw = str(subject["path"])
                if os.path.splitext(raw)[1].lower() not in LOSSLESS_EXTENSIONS:
                    continue
                resolved = raw if os.path.isfile(raw) else resolve_lib2_path(
                    raw, config_manager=context.config_manager)
                if not resolved or not os.path.isfile(resolved):
                    continue
                native_subjects[resolved] = subject
                lossless_files.append(resolved)
        except Exception as e:
            logger.warning("V2 subject enumeration failed: %s", e)
            result.errors += 1
        from core.repair_jobs.filesystem_subjects import filesystem_audio_files

        for resolved in filesystem_audio_files(
            context, extensions=LOSSLESS_EXTENSIONS,
        ):
            if resolved not in native_subjects and resolved not in lossless_files:
                lossless_files.append(resolved)

        total = len(lossless_files)
        if context.update_progress:
            context.update_progress(0, total)

        logger.info("Scanning %d lossless files for fakes", total)

        if context.report_progress:
            context.report_progress(phase=f'Analyzing {total} lossless files...', total=total)

        for i, fpath in enumerate(lossless_files):
            if context.check_stop():
                return result
            if i % 10 == 0 and context.wait_if_paused():
                return result

            result.scanned += 1
            fname = os.path.basename(fpath)

            if context.report_progress and i % 5 == 0:
                context.report_progress(
                    scanned=i + 1, total=total,
                    phase=f'Analyzing {i + 1} / {total}',
                    log_line=f'Analyzing: {fname}',
                    log_type='info'
                )

            try:
                analysis = _analyze_file(fpath)
                if not analysis:
                    result.skipped += 1
                    continue

                sample_rate = analysis.get('sample_rate', 44100)
                max_freq_khz = sample_rate / 2000  # Nyquist frequency in kHz
                reason = analysis.get('lossy_reason')

                if reason:
                    # Likely fake lossless
                    if context.report_progress:
                        context.report_progress(
                            log_line=f'Fake: {fname} — {reason}',
                            log_type='error'
                        )
                    if context.create_finding:
                        from core.imports.lossless_check import MID_BAND, TOP_FROM
                        finding_details = {
                            # what the check measured: music up to here, and
                            # nothing from there up (#2482: the old 'cutoff' was
                            # a filter setting, never a measurement)
                            'music_to_khz': MID_BAND[1] / 1000,
                            'silent_from_khz': TOP_FROM / 1000,
                            'reason': reason,
                            'sample_rate': sample_rate,
                            'nyquist_khz': round(max_freq_khz, 1),
                            'format': os.path.splitext(fpath)[1].lower().lstrip('.'),
                            'bit_depth': analysis.get('bit_depth'),
                            'bitrate': analysis.get('bitrate'),
                            'file_size': os.path.getsize(fpath),
                        }
                        subject = native_subjects.get(fpath)
                        if subject:
                            from core.library2.maintenance_subjects import subject_details

                            finding_details.update(subject_details(subject))
                        inserted = context.create_finding(
                            job_id=self.job_id,
                            finding_type='fake_lossless',
                            severity='warning',
                            entity_type='file',
                            # dd28-27: this used to pass the TRACK id under
                            # entity_type='file'. ``_resolve_links`` reads that
                            # id against lib2_track_files, and the two id spaces
                            # overlap, so it silently resolved to a completely
                            # unrelated file — the same identity bug class as
                            # T-12, one table over. Report-only today, but it
                            # becomes destructive the moment fake_lossless gets
                            # a fix handler, so it is named by its own id here.
                            entity_id=f"lib2:{subject['file_id']}" if subject else None,
                            file_path=fpath,
                            title=f'Possible fake lossless: {os.path.basename(fpath)}',
                            description=f'File may be transcoded from a lossy source: {reason}.',
                            details=finding_details
                        )
                        if inserted:
                            result.findings_created += 1
                        else:
                            result.findings_skipped_dedup += 1

            except Exception as e:
                logger.debug("Error analyzing %s: %s", os.path.basename(fpath), e)
                result.errors += 1

            if context.update_progress and (i + 1) % 5 == 0:
                context.update_progress(i + 1, total)

        if context.update_progress:
            context.update_progress(total, total)

        logger.info("Fake lossless scan: %d files checked, %d suspicious found",
                     result.scanned, result.findings_created)
        return result

    def _get_settings(self, context: JobContext) -> dict:
        if not context.config_manager:
            return self.default_settings.copy()
        cfg = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
        merged = self.default_settings.copy()
        merged.update(cfg)
        return merged

    def estimate_scope(self, context: JobContext) -> int:
        count = 0
        try:
            from core.library2.maintenance_subjects import active_file_subjects
            for subject in active_file_subjects(context.db, context.config_manager):
                raw = str(subject.get("path") or "")
                if os.path.splitext(raw)[1].lower() in LOSSLESS_EXTENSIONS:
                    count += 1
        except Exception as exc:
            logger.debug("Could not estimate indexed lossless scope: %s", exc)
        try:
            from core.repair_jobs.filesystem_subjects import filesystem_audio_files

            count += len(filesystem_audio_files(
                context, extensions=LOSSLESS_EXTENSIONS,
            ))
        except Exception as exc:
            logger.debug("Could not estimate filesystem lossless scope: %s", exc)
        return count


def retire_unmeasured_findings(db) -> int:
    """close the open findings the old test filed (#2482): a 'cutoff' that
    was a filter setting, never a measurement, so a quiet intro was flagged.
    they carry detected_cutoff_khz and no reason; this run re-checks every
    file and files a measured finding for a real fake"""
    if db is None:
        return 0
    conn = None
    try:
        conn = db._get_connection()
        closed = conn.execute(
            "UPDATE repair_findings SET status = 'resolved', user_action = 'obsolete', "
            "resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
            "WHERE job_id = 'fake_lossless_detector' AND status = 'pending' "
            "AND finding_type = 'fake_lossless' "
            "AND json_extract(details_json, '$.detected_cutoff_khz') IS NOT NULL "
            "AND json_extract(details_json, '$.reason') IS NULL").rowcount or 0
        conn.commit()
        if closed:
            logger.info("Fake lossless: closed %d finding(s) from the old cutoff test", closed)
        return closed
    except Exception as exc:  # noqa: BLE001 - tidying old rows never fails a scan
        logger.debug("closing old fake lossless findings failed: %s", exc)
        return 0
    finally:
        if conn is not None:
            conn.close()


def _is_ffprobe_available() -> bool:
    """Check if ffprobe is available on PATH."""
    try:
        subprocess.run(
            ['ffprobe', '-version'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5
        )
        return True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _analyze_file(fpath: str) -> dict:
    """A lossless file's stream facts (ffprobe) and, under ``lossy_reason``,
    why it looks cut from a lossy file (core/imports/lossless_check), or None."""
    try:
        # Get basic stream info
        probe_cmd = [
            'ffprobe', '-v', 'quiet',
            '-print_format', 'json',
            '-show_streams',
            '-select_streams', 'a:0',
            fpath
        ]
        probe_result = subprocess.run(
            probe_cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30
        )
        if probe_result.returncode != 0:
            return None

        probe_data = json.loads(probe_result.stdout)
        streams = probe_data.get('streams', [])
        if not streams:
            return None

        stream = streams[0]
        sample_rate = int(stream.get('sample_rate', 44100))
        bit_depth = stream.get('bits_per_raw_sample') or stream.get('bits_per_sample')
        bitrate = stream.get('bit_rate')

        analysis = {
            'sample_rate': sample_rate,
            'bit_depth': int(bit_depth) if bit_depth else None,
            'bitrate': int(bitrate) if bitrate else None,
        }

        # the import's own check (#2482): three slices, quiet ones skipped,
        # files above 48 kHz measured at 44.1 kHz. the old test here read the
        # first 30 s through one gentle filter at 0.35 of the sample rate: a
        # quiet intro was flagged, and nothing at 48 kHz or above ever could be
        from core.imports.lossless_check import detect_lossy_transcode
        analysis['lossy_reason'] = detect_lossy_transcode(fpath)
        return analysis

    except (subprocess.TimeoutExpired, json.JSONDecodeError, Exception) as e:
        logger.debug("ffprobe/ffmpeg analysis failed for %s: %s", os.path.basename(fpath), e)
        return None
