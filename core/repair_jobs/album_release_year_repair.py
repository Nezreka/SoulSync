"""Album Release Year Alignment: the files carry when each album first came out.

Reissues, remasters and modern digital drops carry their reissue year (2011
for Queen's "Jazz" instead of 1978). The original release date is a fact of
its own in the catalogue (``lib2_albums.original_release_date``, and a song's
own on a compilation, #2053): the fetcher (``core/library2/original_dates``,
and ``mb_reconcile`` when it matches the release group) stores it. Re-tag
writes it as ORIGINALDATE / ORIGINALYEAR.

This job asks the fetcher for the albums whose original date the library
does not know yet (scoped, the answer is stored and reused), then reports the
files whose tags are behind the library. An approved finding, or a run with
Dry Run off, hands those files to Re-tag's writer. The job sets no year of
its own and writes no tag itself.

The rule this job follows, and a new one has to: docs/library-v2-data-flow.md
(its checklist at the end) and docs/library-v2-job-map.md.
"""

from __future__ import annotations

from contextlib import closing
from typing import Any, Dict, List, Optional

from core.library2.maintenance_subjects import (
    active_album_subject_chunks, active_album_subjects, active_file_subject_chunks,
    active_file_subjects, subject_details,
)
# the fetcher's names, for the callers that knew them here
from core.library2.original_dates import (  # noqa: F401
    _fold_title, ensure_original_dates, extract_year, release_group_holding_tracks,
    release_group_is_compilation, release_track_original_dates, resolve_canonical_album_year,
    song_title, stored_answer, stored_release_is_refuted,
)
from core.repair_jobs import register_job
from core.repair_jobs.base import (
    JobContext, JobResult, RepairJob, drop_hand_tagged, file_path_in_scope, get_scope_entities,
    get_scope_file_paths,
)
from utils.logging_config import get_logger

logger = get_logger("repair_job.album_release_year_repair")

#: the tag fields the album's files get from Re-tag
DATE_FIELDS = ('original_date',)
#: snapshots one run may read again (never read, or read before they kept the date)
MAX_FILE_READS = 2000


def _album_tracks(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{'id': f['track_id'], 'file_id': f['file_id'], 'file_path': f['path'], 'title': f.get('title'),
             'tags_json': f.get('tags_json'), 'missing_tags_json': f.get('missing_tags_json')}
            for f in files]


def files_behind(conn, tracks: List[Dict[str, Any]], reads: Optional[list] = None) -> List[Dict[str, Any]]:
    """the album's files whose original date differs from the library's,
    Re-tag's own comparison on the stored snapshots: ``{'track', 'file',
    'library'}``"""
    from core.library2.retag import stored_differences
    from core.library2.tag_cache import stored_snapshot
    behind = []
    for track in tracks:
        snapshot = stored_snapshot(conn, track['file_id'], track.get('file_path'), track.get('tags_json'),
                                   missing_tags_json=track.get('missing_tags_json'),
                                   need='original_date', budget=reads)
        differs = stored_differences(conn, int(track['id']), snapshot, list(DATE_FIELDS)) if snapshot else {}
        if 'original_date' in differs:
            file_value, library = differs['original_date']
            behind.append({'track': track, 'file': file_value or None, 'library': library})
    return behind


def describe(behind: List[Dict[str, Any]]) -> List[str]:
    """what a finding says it changes"""
    years = sorted({str(b['library'])[:4] for b in behind})
    span = years[0] if len(years) == 1 else f'{years[0]} to {years[-1]}'
    have = sorted({str(b['file'])[:4] for b in behind if b['file']})
    now = f" (the files say {', '.join(have)})" if have else ' (the files have none)'
    return [f'{len(behind)} file(s) get the original release date {span}{now}',
            'Written by Library Re-tag as ORIGINALDATE / ORIGINALYEAR']


@register_job
class AlbumReleaseYearRepairJob(RepairJob):
    job_id = 'album_release_year_repair'
    outage_services = ('musicbrainz',)
    display_name = 'Album Release Year Alignment'
    description = 'Puts when each album first came out into its files (ORIGINALDATE / ORIGINALYEAR)'
    help_text = (
        'Reissues, remasters, or modern digital drops often carry their reissue year '
        '(e.g. 2011 instead of 1978 for Queen\'s "Jazz"), scattering albums across your chronology.\n\n'
        'The library keeps when each album first came out, asked of MusicBrainz (using stored MBIDs, '
        'commercial barcodes, or title matching, with shared rate limiting) and kept, so an album is '
        'only looked up again after a while. This job looks it up for the albums it is not known for '
        'yet, and reports the files whose ORIGINALDATE / ORIGINALYEAR tags are behind it. Applying a '
        'finding has Library Re-tag write them.\n\n'
        'Settings:\n'
        '- Dry Run: When enabled (default), reports without writing\n'
        '- Compilation Track Years: Off by default. When enabled, each song on a compilation or greatest hits '
        'album gets the year it first came out as its own original release date (Precious on The Best of '
        'Depeche Mode becomes 2005), read from the first release date MusicBrainz keeps for each recording on '
        'the album. The album keeps its own year. A song MusicBrainz has no date for is left as it is'
    )
    icon = 'repair-icon-consistency'
    default_enabled = False
    default_interval_hours = 168  # Weekly
    default_settings = {
        'dry_run': True,
        'compilation_track_years': False,
    }
    # the year itself is the album's date, which the library's own setting
    # decides; this job no longer sets it, renames folders, or picks the date
    retired_settings = ('update_date_tag', 'prefer_original_year', 'rename_folders')
    auto_fix = True
    supports_file_scope = True
    writes_library_files = True

    def _get_setting(self, context: JobContext, key: str, default: Any) -> Any:
        cfg = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {}) if context.config_manager else {}
        if isinstance(cfg, dict) and key in cfg:
            return cfg[key]
        return self.default_settings.get(key, default)

    def estimate_scope(self, context: JobContext) -> int:
        try:
            # the plan's light id query, not the whole list of subjects
            count = {'n': 0}
            chunks = active_album_subject_chunks(context.db, context.config_manager, chunk_albums=1,
                                                 on_plan=lambda n: count.update(n=n))
            next(chunks, None)
            chunks.close()
            return count['n']
        except Exception as e:
            logger.debug("estimate_scope query failed: %s", e)
            return 0

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        dry_run = bool(self._get_setting(context, 'dry_run', True))
        per_track = bool(self._get_setting(context, 'compilation_track_years', False))
        client = context.mb_client
        memo: Dict[Any, Any] = {}
        reads = [MAX_FILE_READS]
        # a chunk of whole albums at a time: every file's subject plus every
        # album's at once went past 14 GB on a 1.2M-file library. the albums
        # go in album order, a chunk at a time, each chunk by artist and title
        plan = {'total': 0}
        try:
            allowed, only = get_scope_file_paths(context), {}
            if allowed is not None:
                with closing(context.db._get_connection()) as conn:
                    only['only'] = {i for kind, i in get_scope_entities(context, conn) if kind == 'album'}
            counter = active_album_subject_chunks(context.db, context.config_manager, chunk_albums=1,
                                                  on_plan=lambda n: plan.update(total=n), **only)
            next(counter, None)
            counter.close()
            file_chunks = active_file_subject_chunks(
                context.db, context.config_manager, read=active_file_subjects,
                **({} if allowed is None else {'allowed_paths': allowed}))
        except Exception as e:  # noqa: BLE001
            logger.error("Release year subjects not read: %s", e, exc_info=True)
            result.errors += 1
            return result
        total = plan['total']
        files_by_album: Dict[int, List[Dict[str, Any]]] = {}

        def _albums():
            for chunk in file_chunks:
                files_by_album.clear()
                for subject in drop_hand_tagged(context, chunk):
                    files_by_album.setdefault(int(subject['album_id']), []).append(subject)
                if not files_by_album:
                    continue
                albums = [a for a in active_album_subjects(
                              context.db, context.config_manager,
                              id_range=(min(files_by_album), max(files_by_album)))
                          if int(a['album_id']) in files_by_album]
                albums.sort(key=lambda a: (str(a.get('artist_name') or '').casefold(),
                                           str(a.get('title') or '').casefold()))
                yield from albums

        if context.report_progress:
            mode = 'DRY RUN' if dry_run else 'LIVE'
            context.report_progress(phase=f'Checking original release dates of {total} albums ({mode})...',
                                    log_line=f'Starting scan in {mode} mode ({total} albums)',
                                    log_type='info', scanned=0, total=total)
        for idx, album in enumerate(_albums()):
            # and on any album while musicbrainz is paused, not 9 albums later
            if context.check_stop() or ((idx % 10 == 0 or context.waiting_on_outage())
                                        and context.wait_if_paused()):
                break
            result.scanned += 1
            album_id = int(album['album_id'])
            tracks = _album_tracks(files_by_album[album_id])
            try:
                with closing(context.db._get_connection()) as conn:
                    known = conn.execute('SELECT original_release_date FROM lib2_albums WHERE id=?',
                                         (album_id,)).fetchone()
                    if not (known and known[0]) or per_track:
                        if client is None and stored_answer(conn, album_id, per_track=per_track) is None:
                            client = self._client()
                            if client is None:
                                result.stopped_early = 'MusicBrainz is not available; retry this scan.'
                                break
                        ensure_original_dates(conn, album, tracks, client, per_track=per_track, memo=memo)
                    # the album is looked up whole, a run on one song writes that song
                    behind = files_behind(conn, [t for t in tracks if file_path_in_scope(t['file_path'], allowed)],
                                          reads)
                    conn.commit()
            except Exception as e:  # noqa: BLE001
                logger.warning("Original release date of album %s not checked: %s", album_id, e)
                result.errors += 1
                continue
            if not behind:
                continue
            if dry_run:
                self._file_finding(context, result, album, tracks, behind)
                continue
            outcome = apply_release_year(context, [b['track']['id'] for b in behind])
            if outcome.get('success'):
                result.auto_fixed += 1
            else:
                result.errors += 1
            if context.report_progress and (idx + 1) % 15 == 0:
                context.report_progress(scanned=idx + 1, total=total,
                                        phase=f"Checking original release dates ({idx + 1}/{total})...")
        return result

    @staticmethod
    def _client():
        try:
            from core.musicbrainz_client import MusicBrainzClient
            return MusicBrainzClient()
        except Exception as e:  # noqa: BLE001
            logger.warning("No MusicBrainzClient available for release year alignment: %s", e)
            return None

    def _file_finding(self, context, result, album, tracks, behind):
        if not context.create_finding:
            return
        album_id = int(album['album_id'])
        changes = describe(behind)
        inserted = context.create_finding(
            job_id=self.job_id, finding_type='album_release_year_mismatch', severity='info',
            entity_type='album', entity_id=f'lib2:{album_id}',
            file_path=str(tracks[0]['file_path']) if tracks else None,
            title=f"Original release date missing: {album.get('title')} by {album.get('artist_name')}",
            description='; '.join(changes),
            details={
                **subject_details({'album_id': album_id, 'artist_id': album.get('artist_id')}),
                'album_id': album_id, 'album_title': album.get('title'), 'artist_name': album.get('artist_name'),
                'original_dates': sorted({str(b['library']) for b in behind}), 'changes': changes,
                'tracks': [{'id': b['track']['id'], 'file_id': b['track']['file_id'],
                            'file_path': b['track']['file_path'], 'title': b['track']['title'],
                            'file_original_date': b['file'], 'original_date': b['library']} for b in behind],
            })
        if inserted:
            result.findings_created += 1
        else:
            result.findings_skipped_dedup += 1


def apply_release_year(roots_context: Any, track_ids: List[Any]) -> Dict[str, Any]:
    """the files follow the library: Re-tag's writer for the original date"""
    from core.library2.retag import write_approved
    from core.repair_jobs.follow import follow_note
    stats = write_approved(roots_context.db, sorted({int(t) for t in track_ids}), list(DATE_FIELDS))
    if stats.get('failed'):
        return {'success': False, 'retryable': True,
                'error': f"{stats['failed']} file(s) not written: "
                         + '; '.join(str(e.get('error')) for e in stats.get('errors') or [])[:300]}
    if not stats.get('written'):
        return {'success': True, 'action': 'already_aligned',
                'message': 'The files already carry the library\'s original release date'}
    return {'success': True, 'action': 'aligned_release_year', 'fixed_files': int(stats['written']),
            'message': f"Original release date written to {stats['written']} file(s)"
                       + follow_note({'tags': stats})}


def apply_release_year_fix(worker: Any, album_id: int, details: Dict[str, Any]) -> Dict[str, Any]:
    """An approved finding: the files of the album that are behind the
    library now (worked out again; nothing is asked of MusicBrainz)."""
    with closing(worker.db._get_connection()) as conn:
        files = [dict(r) for r in conn.execute(
            "SELECT f.id AS file_id, f.track_id, f.path, f.tags_json, f.missing_tags_json, t.title"
            " FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
            " WHERE t.album_id=? AND COALESCE(f.file_state,'active')='active'", (int(album_id),))]
        if not files:
            return {'success': False, 'error': 'The album has no files left'}
        behind = files_behind(conn, _album_tracks(files), [0])
    if not behind:
        return {'success': True, 'action': 'already_aligned',
                'message': 'The files already carry the library\'s original release date'}
    return apply_release_year(worker, [b['track']['id'] for b in behind])


__all__ = [
    "AlbumReleaseYearRepairJob", "apply_release_year", "apply_release_year_fix", "extract_year",
    "files_behind", "release_track_original_dates", "resolve_canonical_album_year", "song_title",
]
