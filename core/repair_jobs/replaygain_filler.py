"""ReplayGain Filler maintenance job (#437) — the loudness sibling of the Lyrics
and Cover Art fillers.

Post-processing applies ReplayGain to slskd/WebUI downloads, but content that
enters the library another way — Lidarr, the REST API, manual adds — never gets
it, and there was no way to (re)apply RG to existing tracks or fix the ones where
analysis failed (a recurring ask on #437).

This scans the library for tracks with no ReplayGain track-gain tag and creates a
finding for each. Applying a finding runs the same ffmpeg ebur128 analysis the
import pipeline uses and keeps the measurement in the library
(``loudness_worker.store_measurement``); Library Re-tag writes the RG tags into
a library file (``write_approved(['replaygain'])``: locks and hand-tagged files
respected). Only a file outside the library is written directly. No moves, no
re-matching. Why this road: docs/library-v2-data-flow.md.

Scan only READS tags (cheap); the expensive ffmpeg analysis happens on apply.
Requires ffmpeg (RG analysis can't run without it), so the scan no-ops when ffmpeg
isn't on PATH rather than surfacing findings that could never be applied.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from core.library.path_resolver import resolve_library_file_path
from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, scoped_file_subjects
from utils.logging_config import get_logger

logger = get_logger("repair_jobs.replaygain_filler")


def needs_replaygain(rg_tags: Optional[Dict[str, Any]]) -> bool:
    """Pure decision: does this track need ReplayGain written?

    True when the track-gain tag is absent or blank. ``rg_tags`` is the dict from
    ``core.replaygain.read_replaygain_tags`` (keys: track_gain, track_peak, …).
    A present track_gain — even "+0.00 dB" — counts as already-tagged.
    """
    if not rg_tags:
        return True
    val = rg_tags.get('track_gain')
    return val is None or str(val).strip() == ''


def _resolve(file_path: str, context: JobContext) -> Optional[str]:
    """Resolve a stored library path to one this process can read.

    MUST pass the context's transfer folder + config_manager — a bare
    ``resolve_library_file_path(path)`` has no base directories to suffix-walk,
    so for Docker/NAS users (whose DB paths are the MEDIA SERVER's view) every
    file silently resolved to None and the scan skipped the whole library
    (the same hole the Corrupt File Detector shipped with; #1000 follow-up)."""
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


@register_job
class ReplayGainFillerJob(RepairJob):
    job_id = 'replaygain_filler'
    display_name = 'ReplayGain Filler'
    description = 'Finds tracks with no ReplayGain tag and analyzes + writes loudness tags'
    help_text = (
        'Scans your library for tracks that have no ReplayGain track-gain tag — '
        'common for albums added by Lidarr, the REST API, or by hand, which skip '
        "the download post-processing where ReplayGain normally runs.\n\n"
        'A finding is created for each. Applying one runs the same ffmpeg loudness '
        'analysis (EBU R128) the import pipeline uses and writes the ReplayGain '
        'tags in place — no files are moved or renamed. This also lets you re-fill '
        'tracks where the original analysis failed. A track the background loudness '
        'check already measured is written from that measurement, without running '
        'ffmpeg again.\n\n'
        'Requires ffmpeg to be installed (the analysis cannot run without it).\n\n'
        'Settings (#1060): "target_lufs" sets the loudness target gains are written '
        'against (default -18, the ReplayGain 2.0 reference; try -14 if your player '
        'leaves the library too quiet — the SAME target is used by import-time '
        'analysis and the library page buttons, so everything stays consistent). '
        '"rescan_existing" also flags tracks that ALREADY have ReplayGain tags so '
        'they can be re-analyzed at the current target — turn it on after changing '
        'the target, approve the findings in batches, then turn it off.'
    )
    icon = 'repair-icon-replaygain'
    default_enabled = False
    default_interval_hours = 48
    default_settings = {
        # #1060 — loudness target written into gains (see get_target_lufs)
        'target_lufs': -18.0,
        # #1060 — also flag already-tagged tracks for re-analysis at the target
        'rescan_existing': False,
    }
    auto_fix = False
    supports_file_scope = True

    # Flood guard for rescan_existing: a whole library re-flag lands in batches
    # of this many findings per scan run (the cap is LOGGED, never silent).
    RESCAN_BATCH_LIMIT = 500

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()

        try:
            from core.replaygain import is_ffmpeg_available, read_replaygain_tags
        except Exception as e:
            logger.warning("[ReplayGain Filler] replaygain module unavailable: %s", e)
            return result
        if not is_ffmpeg_available():
            logger.info("[ReplayGain Filler] ffmpeg not available — skipping scan "
                        "(analysis cannot run without it)")
            return result

        cfgm = context.config_manager
        # '.settings.' segment: that's where the job-settings UI saves (see
        # set_job_settings) — get_config_key's flat path would miss it.
        rescan_existing = bool(cfgm.get(f'repair.jobs.{self.job_id}.settings.rescan_existing', False)) if cfgm else False
        rescan_capped = False
        rescan_flagged = 0

        rows = []
        native_subjects = {}
        try:
            from core.library2.maintenance_subjects import active_file_subjects

            for subject in scoped_file_subjects(context, active_file_subjects(
                context.db, context.config_manager,
            )):
                file_path = str(subject["path"])
                native_subjects[file_path] = subject
                rows.append((
                    f"lib2:{subject['track_id']}", subject["title"],
                    subject["artist_name"], file_path,
                ))
        except Exception as e:
            # G12-6: a run that checked nothing isn't a clean run (3.6.1
            # counted it and stopped)
            logger.error("[ReplayGain Filler] V2 subject enumeration failed: %s", e, exc_info=True)
            result.errors += 1
            return result
        # library tracks only, as in 3.6.1: v2 also tagged every audio file
        # on disk the library never imported

        total = len(rows)
        if context.update_progress:
            context.update_progress(0, total)
        if context.report_progress:
            context.report_progress(phase=f'Checking ReplayGain on {total} tracks...', total=total)

        for i, row in enumerate(rows):
            if context.check_stop():
                return result
            if i % 10 == 0 and context.wait_if_paused():
                return result

            track_id, title, artist_name, file_path = row[:4]
            result.scanned += 1

            subject = native_subjects.get(str(file_path))
            resolved = _resolve(file_path, context)
            if not resolved:
                # Can't read the file from here → can't analyze it on apply either.
                result.skipped += 1
                continue

            try:
                rg = read_replaygain_tags(resolved)
            except Exception as e:
                logger.debug("[ReplayGain Filler] tag read failed for '%s': %s", title, e)
                result.skipped += 1
                continue

            already_tagged = not needs_replaygain(rg)
            if already_tagged and not rescan_existing:
                result.skipped += 1
                if context.update_progress and (i + 1) % 25 == 0:
                    context.update_progress(i + 1, total)
                continue
            if already_tagged and rescan_capped:
                result.skipped += 1
                continue

            if context.report_progress:
                context.report_progress(
                    scanned=i + 1, total=total,
                    log_line=(f'Re-analyze at target: {title} — {artist_name or "Unknown"}'
                              if already_tagged else
                              f'No ReplayGain: {title} — {artist_name or "Unknown"}'),
                    log_type='info')

            if context.create_finding:
                try:
                    if already_tagged:
                        # #1060 rescan: distinct finding type so a prior resolved
                        # missing_replaygain finding can't dedup-block the re-tag.
                        current_gain = (rg or {}).get('track_gain')
                        details = {
                            'track_id': track_id,
                            'track_title': title,
                            'artist': artist_name,
                            'file_path': resolved,
                            'current_gain': current_gain,
                        }
                        if subject:
                            from core.library2.maintenance_subjects import subject_details

                            details.update(subject_details(subject))
                        inserted = context.create_finding(
                            job_id=self.job_id,
                            finding_type='replaygain_retag',
                            severity='info',
                            entity_type='track' if subject else 'file',
                            entity_id=str(track_id) if track_id is not None else None,
                            file_path=file_path,
                            title=f'Re-analyze ReplayGain: {title or "Unknown"}',
                            description=(f'"{title}" by {artist_name or "Unknown"} already has '
                                         f'ReplayGain ({current_gain or "unknown gain"}) — approving '
                                         're-analyzes it at your current loudness target.'),
                            details=details)
                        if inserted:
                            rescan_flagged += 1
                            if rescan_flagged >= self.RESCAN_BATCH_LIMIT:
                                rescan_capped = True
                                if context.report_progress:
                                    context.report_progress(
                                        log_line=(f'Re-analyze batch capped at {self.RESCAN_BATCH_LIMIT} '
                                                  'this run — run the job again for the next batch.'),
                                        log_type='warning')
                    else:
                        details = {
                            'track_id': track_id,
                            'track_title': title,
                            'artist': artist_name,
                            'file_path': resolved,
                        }
                        if subject:
                            from core.library2.maintenance_subjects import subject_details

                            details.update(subject_details(subject))
                        inserted = context.create_finding(
                            job_id=self.job_id,
                            finding_type='missing_replaygain',
                            severity='info',
                            entity_type='track' if subject else 'file',
                            entity_id=str(track_id) if track_id is not None else None,
                            file_path=file_path,
                            title=f'No ReplayGain: {title or "Unknown"}',
                            description=(f'"{title}" by {artist_name or "Unknown"} has no '
                                         'ReplayGain tag — loudness can be analyzed + written.'),
                            details=details)
                    if inserted:
                        result.findings_created += 1
                    else:
                        result.findings_skipped_dedup += 1
                except Exception as e:
                    logger.debug("[ReplayGain Filler] create finding failed for track %s: %s", track_id, e)
                    result.errors += 1

            if context.update_progress and (i + 1) % 10 == 0:
                context.update_progress(i + 1, total)

        if context.update_progress:
            context.update_progress(total, total)
        logger.info("[ReplayGain Filler] %d tracks checked, %d missing ReplayGain, %d skipped",
                    result.scanned, result.findings_created, result.skipped)
        return result

    def estimate_scope(self, context: JobContext) -> int:
        count = 0
        try:
            from core.library2.maintenance_subjects import count_active_files

            count += count_active_files(context.db, context.config_manager)
        except Exception as exc:
            logger.debug("Could not estimate indexed ReplayGain scope: %s", exc)
        return count
