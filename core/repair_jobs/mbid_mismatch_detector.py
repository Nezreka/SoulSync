"""MBID Mismatch: the library's MusicBrainz ids, checked.

When a wrong recording id sits in a file, media servers like Navidrome look
the recording up and show its name instead of the file's title. When the files
of one album carry different release ids, Navidrome splits the album.

iss32-S01: the job was Nezreka's (87b39634a), retired with the legacy library
and brought back native. It read every file's tags, asked MusicBrainz about
every embedded id on every run, and stripped or rewrote the tags with its own
codec. Now it asks two questions of the catalogue, and the files follow it:

* **recording**: does the recording id the library holds for a track name
  this track? Asked of MusicBrainz once per track and id, through the
  recording fetcher (``mb_recordings``: the answer is stored and reused). An
  approved finding clears the id in the catalogue, and Re-tag's writer takes
  it out of the files (``write_approved(clear=...)``).
* **album**: do an album's files carry the library's release id? The files'
  stored tag snapshots are compared with the catalogue by Re-tag's own
  comparison (``retag.stored_differences``), for albums whose files disagree
  with each other (the split a media server shows). An approved finding hands
  the file to Re-tag's writer for that one tag. An album the library has no
  MusicBrainz release for is left alone: matching it is enrichment's.

The rule this job follows, and a new one has to: docs/library-v2-data-flow.md
(its checklist at the end) and docs/library-v2-job-map.md.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from contextlib import closing
from core.acceleration import ratio as sequence_ratio
from typing import Any, Dict, List, Optional

from core.musicbrainz_service import strip_featuring_credit
from core.repair_jobs import register_job
from core.repair_jobs.base import JobContext, JobResult, RepairJob, scoped_file_subjects
from core.text.title_match import base_title_before_dash
from utils.logging_config import get_logger

logger = get_logger("repair_job.mbid_mismatch")

RECORDING_TAG = 'MUSICBRAINZ_RECORDING_ID'
RELEASE_TAG = 'MUSICBRAINZ_RELEASE_ID'
TITLE_SIMILARITY_THRESHOLD = 0.55
#: how far apart the file and the recording may play and still be one
SAME_LENGTH_MS = 2000
#: snapshots one run may read again for files read before ids were kept
MAX_FILE_READS = 2000
#: waits before asking again about a recording MusicBrainz had no answer for
#: (it sheds load with a 503 many times an hour). after the last one the run
#: stops, as it did at the first failure: 11 tracks into a 500k one
SERVER_ISSUE_WAITS = (5, 30, 120, 300)
# recordings in a row musicbrainz never answers before a turn gives up: one
# alone is passed over, several mean musicbrainz itself is not answering
UNANSWERED_IN_A_ROW = 3


def _normalize(s):
    """Lowercase, strip whitespace and common suffixes for comparison."""
    if not s:
        return ''
    s = s.lower().strip()
    # Strip parentheticals like (Live), (Remastered), (feat. X)
    s = re.sub(r'\s*\(.*?\)\s*', ' ', s)
    # Strip brackets like [Deluxe Edition]
    s = re.sub(r'\s*\[.*?\]\s*', ' ', s)
    return ' '.join(s.split())


def _spellings(title, tail_goes=True):
    """the title, and the shorter ways MusicBrainz writes it: without
    "feat. X", without Spotify's " - From the series ..." (#3032)"""
    title = unicodedata.normalize('NFKC', title or '')     # full-width spaces and letters
    alone = strip_featuring_credit(title)
    forms = [title, alone] + ([base_title_before_dash(alone)] if tail_goes else [])
    return [form for form in dict.fromkeys(map(_normalize, forms)) if form]


def _title_matches(file_title, mb_title, threshold=TITLE_SIMILARITY_THRESHOLD):
    """Check if two titles are similar enough to be the same track."""
    if not _normalize(file_title) or not _normalize(mb_title):
        return True  # Can't compare, assume OK
    # two tails can name two songs: "Suite - Prelude", "Suite - Gigue"
    one_tail = not all(' - ' in strip_featuring_credit(t) for t in (file_title, mb_title))
    return any(a == b or sequence_ratio(a, b) >= threshold
               for a in _spellings(file_title, one_tail) for b in _spellings(mb_title, one_tail))


def _foreign_to(a, b):
    """one title in Latin letters, the other in another script: a ratio of
    their letters says nothing ("Yoru ni Kakeru", 夜に駆ける)"""
    def latin(text):
        letters = [c for c in str(text or '') if c.isalpha()]
        return None if not letters else \
            sum(unicodedata.name(c, '').startswith('LATIN') for c in letters) * 2 > len(letters)
    return None not in (latin(a), latin(b)) and latin(a) != latin(b)


def _names_the_track(subject, answer, threshold=TITLE_SIMILARITY_THRESHOLD):
    """whether the recording is this track. a title nothing like it is still
    the same recording when it plays exactly as long and is by the same artist,
    or is only written in another script: the fix takes the id away without
    anybody looking, so a title alone is not enough to call it wrong"""
    title, mb_title = subject.get('title'), answer.get('title')
    if _title_matches(title, mb_title, threshold):
        return True
    try:
        off = abs(int(subject.get('duration') or 0) - int(answer.get('length') or 0))
        known = bool(subject.get('duration')) and bool(answer.get('length'))
    except (TypeError, ValueError):
        return False
    if not known or off > SAME_LENGTH_MS:
        return False
    return _foreign_to(title, mb_title) or _title_matches(
        subject.get('artist_name') or '?', answer.get('artist') or '!', 0.85)


def _native_subjects(context: JobContext):
    """Every indexed Library-v2 file of this run's scope."""
    from core.library2.maintenance_subjects import active_file_subjects

    return scoped_file_subjects(context, active_file_subjects(context.db, context.config_manager))


def _native_subject_chunks(context: JobContext, on_plan=None):
    """``_native_subjects`` one chunk of whole albums at a time: the
    whole-library list did not fit in memory on a big library, so the run
    was killed before it finished. Every album is whole in its chunk, so the
    per-album release check sees the files it saw before."""
    from core.library2 import maintenance_subjects
    from core.repair_jobs.base import get_scope_file_paths

    allowed = get_scope_file_paths(context)
    if allowed is not None and not allowed:
        yield []
        return
    for everything in maintenance_subjects.active_file_subject_chunks(
            context.db, context.config_manager, allowed_paths=allowed, on_plan=on_plan,
            read=maintenance_subjects.active_file_subjects,
            changes=getattr(context, 'album_changes', None)):
        yield scoped_file_subjects(context, everything)


def _snapshot_with_ids(conn, subject: Dict[str, Any], reads: List[int]) -> Dict[str, Any]:
    """the file's stored tag snapshot, read again once (while the run's
    budget lasts) when it was stored before snapshots kept the ids"""
    from core.library2.tag_cache import stored_snapshot
    return stored_snapshot(conn, subject['file_id'], subject.get('path'), subject.get('tags_json'),
                           missing_tags_json=subject.get('missing_tags_json'),
                           need='source_ids', budget=reads)


@register_job
class MbidMismatchDetectorJob(RepairJob):
    job_id = 'mbid_mismatch_detector'
    outage_services = ('musicbrainz',)
    display_name = 'MBID Mismatch Detector'
    description = "Finds wrong MusicBrainz ids in the library that cause media server mismatches"
    help_text = (
        'Checks the MusicBrainz recording id the library holds for each track against '
        'MusicBrainz: when the id points to another song, media servers like Navidrome '
        'show that song\'s name instead of the file\'s title. Each id is asked once and '
        'the answer is kept, so later runs only ask about new ids.\n\n'
        'Applying the finding removes the wrong id from the library, and Library Re-tag '
        'takes it out of the files, so the media server falls back to their title and '
        'artist tags.\n\n'
        'A second pass looks at albums whose files carry different MusicBrainz release ids, '
        'which makes Navidrome split one album into several, and lists the files whose id '
        'is not the library\'s. Applying it has Library Re-tag write the library\'s release '
        'id into them. An album the library has no MusicBrainz release for is left alone.\n\n'
        'Requests to MusicBrainz are rate-limited.'
    )
    icon = 'repair-icon-mbid'
    default_enabled = False
    default_interval_hours = 168  # weekly
    default_settings = {
        'similarity_threshold': 0.55,
    }
    auto_fix = False
    supports_file_scope = True
    runs_in_slices = True

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        planned = []
        parts = _native_subject_chunks(context, on_plan=planned.append)
        try:
            subjects = next(parts, [])
        except Exception as e:
            logger.error("V2 subject enumeration failed: %s", e, exc_info=True)
            result.errors += 1
            return result
        settings = (context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
                    if context.config_manager else {}) or {}
        threshold = float(settings.get('similarity_threshold', TITLE_SIMILARITY_THRESHOLD))
        # the chunks' file count (the scoped ones are counted as they come);
        # the single read's own length when there was no plan
        total = planned[0] if planned and planned[0] is not None else len(subjects)
        if context.update_progress:
            context.update_progress(0, total)
        if context.report_progress:
            context.report_progress(phase=f'Checking the MusicBrainz ids of {total} tracks...', total=total)
        # one run's state across the chunks: the recordings already asked,
        # how far the walk is, the file reads left, and whether the recording
        # half has stopped (as the single walk stopped it, for good)
        run = {'seen': set(), 'done': 0, 'total': total, 'off': False}
        reads = [MAX_FILE_READS]
        walked = 0
        changes = getattr(context, 'album_changes', None)
        while True:
            walked += len(subjects)
            if not run['off']:
                run['off'] = self._scan_recordings(context, result, subjects, threshold, run)
            if context.check_stop():
                break
            if not result.unfinished:
                self._scan_album_releases(context, result, subjects, reads)
            if context.check_stop():
                break
            if changes is not None and (not run['off'] or result.unfinished):
                # an album with a recording musicbrainz never answered isn't
                # judged in this pass: the next run looks at it again, not
                # each turn of this one
                changes.leave_out(run.pop('unanswered_albums', ()))
            if changes is not None and not run['off']:
                changes.checked({s['album_id'] for s in subjects if s.get('album_id') is not None})
            if run['off'] and context.slice_ends is not None:
                return result   # a later turn goes on with these albums
            if context.slice_over():
                result.end_slice()
                return result
            try:
                subjects = next(parts)
            except StopIteration:
                total = walked
                break
            except Exception as e:  # noqa: BLE001
                logger.error("V2 subject enumeration failed: %s", e, exc_info=True)
                result.errors += 1
                break
        if context.update_progress:
            context.update_progress(total, total)
        if context.report_progress:
            context.report_progress(
                scanned=total, total=total,
                phase=('Partial — retry unverified MBIDs' if result.stopped_early or run.get('passed_over')
                       else 'Complete'),
                log_line=f'{result.findings_created} finding(s); {result.errors} verification errors',
                log_type='success' if result.findings_created == 0 and result.errors == 0 else 'warning')
        return result

    def _scan_recordings(self, context, result, subjects, threshold, run=None):
        """the library's recording id of each track, against what MusicBrainz
        says. True when it stopped early: the rest of the run asks no more"""
        from core.library2.mb_recordings import NoAnswer, fetch_recording, recording_answer
        if run is None:
            run = {'seen': set(), 'done': 0, 'total': len(subjects)}
        seen = run['seen']
        client = context.mb_client or run.get('client')
        if self._ask_in_batches(context, subjects, threshold, run, client, result):
            return True
        client = client or run.get('client')
        for subject in subjects:
            i = run['done']
            run['done'] = i + 1
            if context.check_stop():
                return True
            # a turn can end between tracks: with musicbrainz shedding load a
            # chunk takes hours. its albums are not marked checked, so the
            # next turn walks them again, from the answers stored so far
            if context.slice_over():
                result.end_slice()
                return True
            # and on any item while musicbrainz is paused, not 99 items later
            if (i % 100 == 0 or context.waiting_on_outage()) and context.wait_if_paused():
                return True
            if context.update_progress and (i + 1) % 50 == 0:
                context.update_progress(i + 1, run['total'])
            track_id = subject.get('track_id')
            mbid = str(subject.get('musicbrainz_recording_id') or '').strip()
            result.scanned += 1
            if not mbid or track_id in seen:
                continue
            seen.add(track_id)
            if client is None:
                try:
                    from core.musicbrainz_client import MusicBrainzClient
                    client = MusicBrainzClient()
                    run['client'] = client
                except Exception as e:  # noqa: BLE001
                    logger.warning("MusicBrainz client not available: %s", e)
                    result.errors += 1
                    result.stopped_early = 'MusicBrainz client not available — cannot verify MBIDs'
                    return True
            try:
                for wait in (*SERVER_ISSUE_WAITS, None):
                    try:
                        with closing(context.db._get_connection()) as conn:
                            answer = recording_answer(conn, int(track_id), mbid, client)
                            if answer.get('found') and 'length' not in answer \
                                    and not _names_the_track(subject, answer, threshold):
                                # stored before the length was kept, and about to be called wrong
                                answer = fetch_recording(conn, int(track_id), mbid, client)
                            conn.commit()
                        break
                    except NoAnswer as exc:
                        if wait is None or 'server issue' not in str(exc):
                            raise
                        logger.info("MusicBrainz gave no answer, asking again in %ss: %s", wait, exc)
                        if context.sleep_or_stop(wait) or context.wait_if_paused():
                            return True
            except NoAnswer as exc:
                result.errors += 1
                # one recording musicbrainz never answers stopped every turn
                # at the same track, and the next turn walked the same chunk
                # to it again: it is passed over (its album stays unchecked)
                # unless several in a row go unanswered. the run isn't
                # "stopped early" for it, or the worker starts it again every
                # half hour for as long as musicbrainz has no answer
                run['unanswered'] = run.get('unanswered', 0) + 1 if 'server issue' in str(exc) else 0
                stops = run['unanswered'] >= UNANSWERED_IN_A_ROW
                if stops:
                    result.stopped_early = f'{exc} Verification is incomplete; retry this scan.'
                if context.report_progress:
                    context.report_progress(log_line=result.stopped_early or f'{exc} Passed over: {subject.get("title")}',
                                            log_type='warning')
                if stops:
                    return True
                run['passed_over'] = run.get('passed_over', 0) + 1
                if subject.get('album_id') is not None:
                    run.setdefault('unanswered_albums', set()).add(subject['album_id'])
                logger.info("No answer for the MusicBrainz id of track %s: passed over, "
                            "its album is checked again next run", track_id)
                continue
            run['unanswered'] = 0
            title = subject.get('title')
            if not answer.get('found'):
                self._recording_finding(context, result, subject, mbid, '[MBID not found]', '[Unknown]',
                                        'MBID does not exist in MusicBrainz')
            elif not _names_the_track(subject, answer, threshold):
                self._recording_finding(
                    context, result, subject, mbid, answer.get('title'), answer.get('artist'),
                    f'MBID points to "{answer.get("title")}" by {answer.get("artist")}, expected "{title}"')

    def _ask_in_batches(self, context, subjects, threshold, run, client, result=None):
        """store MusicBrainz's answer for the ids that fit their track, a
        hundred per request, so the walk after it only asks by itself about
        the ones that don't. True when the run must stop. A failed or empty
        batch is no loss: those ids are asked one by one, as before"""
        from core.library2.mb_recordings import BATCH, NoAnswer, fetch_matching, stored_recording
        if run.get('no_batches'):
            return False
        waiting, tracks = {}, {}
        with closing(context.db._get_connection()) as conn:
            for subject in subjects:
                track_id = subject.get('track_id')
                mbid = str(subject.get('musicbrainz_recording_id') or '').strip()
                if mbid and track_id not in run['seen'] and track_id not in waiting \
                        and stored_recording(conn, int(track_id), mbid) is None:
                    waiting[track_id], tracks[track_id] = mbid, subject
        if waiting and client is None:
            try:
                from core.musicbrainz_client import MusicBrainzClient
                client = run['client'] = MusicBrainzClient()
            except Exception:  # noqa: BLE001 - the walk says it, and stops
                return False
        if not callable(getattr(client, 'get_recordings', None)):
            return False
        ids = list(waiting)
        for start in range(0, len(ids), BATCH):
            if context.check_stop() or context.wait_if_paused():
                return True
            if result is not None and context.slice_over():
                result.end_slice()
                return True
            asked = {track_id: waiting[track_id] for track_id in ids[start:start + BATCH]}
            if len(asked) < 3:
                break   # a couple of ids are as quickly asked by themselves
            for wait in (*SERVER_ISSUE_WAITS[:3], None):
                try:
                    with closing(context.db._get_connection()) as conn:
                        known = fetch_matching(
                            conn, asked, client,
                            lambda track_id, answer: _names_the_track(
                                tracks[track_id], answer, threshold))
                        conn.commit()
                    if not known and len(asked) >= 20:
                        # a mirror without the search index
                        run['no_batches'] = True
                        return False
                    break
                except NoAnswer as exc:
                    if wait is None:
                        # every batch after it would wait as long, minutes
                        # each, with the other jobs queued behind
                        logger.info("MusicBrainz refuses batches for now: asking one by one")
                        return False
                    logger.info("MusicBrainz gave no answer for %d ids, asking again in %ss: %s",
                                len(asked), wait, exc)
                    if context.sleep_or_stop(wait):
                        return True
        return False

    def _scan_album_releases(self, context, result, subjects, reads=None):
        """files of one album whose release ids disagree: the ones that are
        not the library's. ``reads``: the run's file reads left, shared by
        its chunks"""
        from core.library2.retag import stored_differences
        by_album = defaultdict(list)
        for subject in subjects:
            if subject.get('album_id'):
                by_album[subject['album_id']].append(subject)
        if reads is None:
            reads = [MAX_FILE_READS]
        if context.report_progress:
            context.report_progress(
                phase=f'Checking album MBID consistency across {len(by_album)} albums...', log_type='info')
        for album_id, entries in by_album.items():
            if context.check_stop():
                return
            if len(entries) < 2:
                continue
            try:
                with closing(context.db._get_connection()) as conn:
                    snapshots = [(s, _snapshot_with_ids(conn, s, reads)) for s in entries]
                    conn.commit()
                    held = {(snap.get('source_ids') or {}).get(RELEASE_TAG) for _s, snap in snapshots}
                    held.discard(None)
                    held.discard('')
                    if len(held) < 2:
                        continue   # one id or none: nothing a media server splits on
                    behind = []
                    for subject, snapshot in snapshots:
                        if not (snapshot.get('source_ids') or {}).get(RELEASE_TAG):
                            continue   # a file without the id is Album Tag Consistency's
                        differs = stored_differences(conn, int(subject['track_id']), snapshot, [RELEASE_TAG])
                        if RELEASE_TAG in differs:
                            behind.append((subject, *differs[RELEASE_TAG]))
            except Exception as exc:  # noqa: BLE001
                logger.debug("album %s not checked: %s", album_id, exc)
                result.errors += 1
                continue
            for subject, file_id, library_id in behind:
                self._album_finding(context, result, subject, file_id, library_id, len(entries))

    @staticmethod
    def _identity(subject):
        return {
            'track_id': f"lib2:{subject.get('track_id')}",
            'title': subject.get('title'),
            'artist': subject.get('artist_name'),
            'album': subject.get('album_title'),
            'file_path': str(subject.get('path') or ''),
            'album_thumb_url': subject.get('album_image') or None,
            'artist_thumb_url': subject.get('artist_image') or subject.get('artist_thumb') or None,
            'artist_id': subject.get('artist_id'),
        }

    def _create(self, context, result, subject, **finding):
        if not context.create_finding:
            return
        try:
            inserted = context.create_finding(
                job_id=self.job_id, severity='warning', entity_type='track',
                entity_id=f"lib2:{subject.get('track_id')}", file_path=str(subject.get('path') or ''),
                **finding)
            if inserted:
                result.findings_created += 1
            else:
                result.findings_skipped_dedup += 1
        except Exception as e:  # noqa: BLE001
            logger.debug("Error creating MBID finding for %s: %s", subject.get('track_id'), e)
            result.errors += 1

    def _recording_finding(self, context, result, subject, mbid, mb_title, mb_artist, reason):
        title = subject.get('title')
        if context.report_progress:
            context.report_progress(log_line=f'Mismatch: "{title}" has MBID for "{mb_title}"', log_type='error')
        self._create(
            context, result, subject, finding_type='mbid_mismatch',
            title=f'MBID mismatch: {title or "Unknown"}',
            description=(f'The library holds a MusicBrainz recording id for "{title}" by '
                         f'{subject.get("artist_name") or "Unknown"} that points to "{mb_title}" by '
                         f'{mb_artist}. Media servers like Navidrome then show the wrong track name.'),
            details={**self._identity(subject), 'mbid': mbid, 'mb_title': mb_title,
                     'mb_artist': mb_artist, 'reason': reason})

    def _album_finding(self, context, result, subject, file_mbid, library_mbid, total):
        title = subject.get('title')
        self._create(
            context, result, subject, finding_type='album_mbid_mismatch',
            title=f'Album MBID mismatch: {title or "Unknown"}',
            description=(f'Track "{title}" by {subject.get("artist_name") or "Unknown"} on album '
                         f'"{subject.get("album_title") or "Unknown"}" carries another MusicBrainz '
                         'Album Id than the library holds for the album, and than other files of it. '
                         'This causes media servers like Navidrome to split the album.'),
            details={**self._identity(subject), 'wrong_mbid': file_mbid, 'library_mbid': library_mbid,
                     'total_tracks_with_mbid': total,
                     'reason': f'the library holds {library_mbid}; this file carries {file_mbid}'})

    def estimate_scope(self, context: JobContext) -> int:
        try:
            return sum(len(chunk) for chunk in _native_subject_chunks(context))
        except Exception:
            return 0


def apply_recording_fix(db, track_id: Optional[int], details: Dict[str, Any]) -> Dict[str, Any]:
    """the catalogue half of a wrong recording id: cleared while it still
    holds the id the finding names. The file follows through Re-tag."""
    mbid = str(details.get('mbid') or '')
    if track_id is None or not mbid:
        return {'success': False, 'error': 'The finding names no library track or id'}
    cleared = bool(db.clear_track_recording_mbid_if_matches(track_id, mbid))
    return {'success': True, 'action': 'removed_mbid', 'cleared': cleared,
            'message': (f'Removed wrong MBID ({mbid[:8]}…) from '
                        f'"{details.get("title", "unknown")}" — was pointing to '
                        f'"{details.get("mb_title", "unknown")}"')}


__all__ = ["MbidMismatchDetectorJob", "RECORDING_TAG", "RELEASE_TAG", "apply_recording_fix"]
