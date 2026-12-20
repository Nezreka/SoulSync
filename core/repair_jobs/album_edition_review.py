"""Findings-only bulk edition review over native owned file subjects."""

from functools import partial

from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, artist_scoped_subjects
from utils.logging_config import get_logger

logger = get_logger("repair_job.album_edition_review")


# in a sweep of the whole library, one or two songs of a release are not an
# album whose edition is worth choosing (the same rule as Album Completeness)
MIN_OWNED_TRACKS = 3


@register_job
class AlbumEditionReviewJob(RepairJob):
    job_id = 'album_edition_review'
    display_name = 'Album Edition Review'
    description = 'Suggests the release edition that best matches your owned tracks.'
    help_text = (
        'Compares track count, durations and titles using the existing canonical '
        'release scorer. Only tracks with active imported files count as owned; '
        'extra formats do not inflate the track count. Uses exact provider release '
        'IDs and available edition-bound snapshots. Partial candidates are not '
        'treated as complete releases.\n\n'
        'Always creates Findings, including when old dry_run=false settings were '
        'saved. Applying a reviewed suggestion uses the normal manual edition pin. '
        'Existing manual pins and hand-tagged albums are protected. Opt-in because '
        'uncached candidates require provider requests.'
    )
    icon = 'repair-icon-tracknumber'
    default_enabled = False
    default_interval_hours = 168
    default_settings = {'min_score': 0.5, 'source_selection': 'active_preferred'}
    setting_options = {'source_selection': ['active_preferred', 'active_only', 'best_fit']}
    auto_fix = False
    # 3.6.1's canonical resolve pinned live with dry_run off; this job only
    # ever files findings, so the carried-over switch would do nothing
    retired_settings = ('dry_run',)
    supports_artist_scope = True
    runs_in_slices = True

    def _subjects(self, context):
        from core.library2.maintenance_subjects import active_file_subjects
        rows = active_file_subjects(context.db, context.config_manager)
        # The scope picks releases; the fit always weighs every owned track.
        albums = {r['album_id'] for r in artist_scoped_subjects(context, rows)}
        return [r for r in rows if r['album_id'] in albums]

    def estimate_scope(self, context):
        return len({row['album_id'] for row in self._subjects(context)})

    def scan(self, context: JobContext) -> JobResult:
        from core.library2.edition_review import fetch_alternative_releases, propose_album_edition
        from core.metadata.canonical_resolver import ArtistAlbumLists
        result = JobResult()
        settings = dict(self.default_settings)
        if context.config_manager:
            raw = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
            if isinstance(raw, dict):
                settings.update(raw)
        alternates = partial(fetch_alternative_releases, list_artist_albums=ArtistAlbumLists())
        changes = getattr(context, 'album_changes', None)
        if changes is None:
            subjects = self._subjects(context)
            total = len({row['album_id'] for row in subjects})
            self._review(context, result, settings, subjects, total, propose_album_edition, alternates)
            return result
        # the whole library, a few albums at a time: every file's subject at
        # once is 14 GB on a 1.2M-file library
        from core.library2.maintenance_subjects import active_file_subject_chunks, active_file_subjects
        total = changes.album_count or changes.total_albums
        for subjects in active_file_subject_chunks(
                context.db, context.config_manager, chunk_files=500,
                read=active_file_subjects, changes=changes):
            done = self._review(context, result, settings, subjects, total,
                                propose_album_edition, alternates, sweep=True)
            changes.checked(done)
            if context.check_stop():
                break
            if context.slice_over():
                result.end_slice()
                break
        return result

    def _review(self, context, result, settings, subjects, total, propose_album_edition, alternates, sweep=False):
        """propose an edition for each album of ``subjects``; the ids it got through"""
        from core.library2.edition_review import describe_edition_proposal
        by_album = {}
        for row in subjects:
            by_album.setdefault(row['album_id'], []).append(row)
        done = []
        for album_id in sorted(by_album):
            if context.check_stop() or context.wait_if_paused():
                break
            files = by_album[album_id]
            if sweep and len({f['track_id'] for f in files}) < MIN_OWNED_TRACKS:
                result.skipped += 1
                done.append(album_id)
                continue
            try:
                proposal = propose_album_edition(
                    context.db, context.config_manager, album_id,
                    mode=settings.get('source_selection', 'active_preferred'),
                    min_score=settings.get('min_score', 0.5), file_subjects=files,
                    fetch_alternates=alternates)
                if proposal and sweep and self._already_used(proposal):
                    proposal = None
                if proposal and context.create_finding:
                    created = context.create_finding(
                        job_id=self.job_id, finding_type='canonical_version', severity='info',
                        entity_type='album', entity_id=f'lib2:{album_id}',
                        file_path=files[0].get('path'),
                        title=f"Review edition: {proposal['artist_name']} — {proposal['album_title']}",
                        description=describe_edition_proposal(proposal),
                        details=proposal)
                    if created:
                        result.findings_created += 1
                    else:
                        result.findings_skipped_dedup += 1
                else:
                    result.skipped += 1
            except Exception as exc:  # noqa: BLE001
                # G11-7: 3.6.1 said which album and why
                logger.warning("Edition review failed for album %s: %s", album_id, exc, exc_info=True)
                result.errors += 1
            else:
                done.append(album_id)
            result.scanned += 1
            if context.update_progress:
                context.update_progress(result.scanned, total)
        return done

    @staticmethod
    def _already_used(proposal) -> bool:
        """the first choice among the releases the album is linked to: what it
        uses today, so there is nothing to review"""
        linked = proposal.get('observed_release_ids') or {}
        source = proposal.get('source')
        if str(linked.get(source) or '') != str(proposal.get('album_id')):
            return False
        better = [c for c in proposal.get('candidates') or [] if c.get('source') != source]
        return not better
