"""Track Number Repair: the library's track and disc numbers, from the release.

The job's one competence is the numbering of a release in the catalogue. It
looks at albums where several tracks share one (disc, track) number, the
"every track says 01" pattern it exists for (3.6.1's anomaly gate), in the
library's own numbers or in the numbers the album's files carry (their stored
tag snapshots).

The truth is the release's tracklist, read from what the catalogue already
holds: the owning edition's track rows, or for an album without editions a
complete provider tracklist stored for a release id the album carries (the
tracklist fetcher, ``completeness.resolve_tracklist``, is asked once when
there is none yet). A track whose library number differs from it is healed in
the catalogue. A number a person set by hand wins and is never healed.

The files follow the catalogue and never through a codec of this job's: an
approved finding, or a run with Dry Run off (the job's promise is "the file
gets the number"), hands the track's files to Re-tag's writer for the number
fields and, with Reorganize files on, the album to the Reorganize queue
(``follow.follow_approved``). A file whose number is behind a library that is
already right is the same finding: there is nothing to heal, the files follow.

The rule this job follows, and a new one has to: docs/library-v2-data-flow.md
(its checklist at the end) and docs/library-v2-job-map.md.
"""

from __future__ import annotations

import re
from collections import Counter
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple

from core.library2 import locks
from core.library2.maintenance_subjects import (
    active_file_subjects, count_active_files, subject_details,
)
from core.repair_jobs import register_job
from core.repair_jobs.base import (
    JobContext, JobResult, RepairJob, drop_hand_tagged, get_scope_artist, scoped_file_subjects,
)
from utils.logging_config import get_logger

logger = get_logger("repair_job.track_number")

#: the tag fields a renumbered track's files get from Re-tag
NUMBER_FIELDS = ('track_number', 'disc_number', 'total_tracks', 'total_discs')

#: snapshots one run may fetch for files that were never read
MAX_FILE_READS = 2000

Slot = Tuple[int, int]   # (track, disc)


@register_job
class TrackNumberRepairJob(RepairJob):
    job_id = 'track_number_repair'
    display_name = 'Track Number Repair'
    description = "Corrects the library's track numbers from the release's tracklist; the files follow"
    help_text = (
        'Looks at albums where three or more tracks share one track number (the '
        '"every track says 01" problem), in the library or in the files\' tags, and '
        'compares the library\'s numbers with the release\'s tracklist: the edition the '
        'album is matched to, or a complete tracklist from a service for the release id '
        'the album carries.\n\n'
        'A finding shows the number the library has, the one the file has, and the one '
        'the release says. Applying it corrects the library and then hands the files '
        'to Library Re-tag (the number tags) and, with Reorganize files on, to Library '
        'Reorganize (the file name, after your folder template). A track number you set '
        'by hand is kept, hand-tagged files and locked albums are left alone.\n\n'
        'In dry run mode (default) the job only reports. With dry run off, a run applies '
        'what it finds the same way.\n\n'
        'Settings:\n'
        '- Anomaly threshold: How many tracks must share one number before an album is looked at\n'
        '- Title Similarity: How closely a track title must match the service\'s tracklist (0.0 - 1.0)\n'
        '- Reorganize files: Rename the files through Library Reorganize after the tags\n'
        '- Dry Run: When enabled, only reports issues'
    )
    icon = 'repair-icon-tracknumber'
    default_enabled = True
    default_interval_hours = 24
    default_settings = {
        'anomaly_threshold': 3,
        'title_similarity': 0.80,
        'reorganize_files': True,
        'dry_run': True,
    }
    auto_fix = True
    supports_file_scope = True
    writes_library_files = True

    def _get_settings(self, context: JobContext) -> dict:
        merged = self.default_settings.copy()
        if context.config_manager:
            merged.update(context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {}) or {})
        return merged

    def estimate_scope(self, context: JobContext) -> int:
        return count_active_files(context.db, context.config_manager)

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        settings = self._get_settings(context)
        threshold = max(2, int(settings.get('anomaly_threshold', 3) or 3))
        similarity = float(settings.get('title_similarity', 0.80))
        dry_run = bool(settings.get('dry_run', True))
        scope_artist = get_scope_artist(context)
        scope_key = scope_artist.casefold() if scope_artist else None
        # a chunk of whole albums at a time: every rule below is per album,
        # and the whole library's subjects at once don't fit on a big library
        from core.library2.maintenance_subjects import active_file_subject_chunks
        from core.repair_jobs.base import get_scope_file_paths
        allowed = get_scope_file_paths(context)
        if allowed is not None and not allowed:
            return result
        progress = {'total': None}
        reads = [MAX_FILE_READS]
        for everything in active_file_subject_chunks(
                context.db, context.config_manager, allowed_paths=allowed,
                on_plan=lambda files: progress.update(total=files), read=active_file_subjects,
                changes=getattr(context, "album_changes", None)):
            if self._scan_albums(context, everything, result, settings, threshold, similarity,
                                 dry_run, scope_key, reads, progress):
                return result
            # this chunk's albums are judged: a run cut short after this
            # point goes on from the next chunk
            changes = getattr(context, "album_changes", None)
            if changes is not None:
                changes.checked({s.get('album_id') for s in everything})
        return result

    def _scan_albums(self, context: JobContext, everything: List[Dict[str, Any]], result: JobResult,
                     settings: dict, threshold: int, similarity: float, dry_run: bool,
                     scope_key, reads: list, progress: dict) -> bool:
        """One chunk of whole albums; True when the run was stopped."""
        # one hand-tagged file keeps its whole album: renumbering the rest
        # against a service's tracklist would split the release the user typed
        kept = drop_hand_tagged(context, everything)
        kept_ids = {id(row) for row in kept}
        hand_albums = {int(row['album_id']) for row in everything if id(row) not in kept_ids}
        subjects = [
            row for row in scoped_file_subjects(context, kept)
            if int(row['album_id']) not in hand_albums
            and (not scope_key or str(row.get('artist_name') or '').casefold() == scope_key)
        ]
        by_album: Dict[int, List[Dict[str, Any]]] = {}
        for subject in subjects:
            by_album.setdefault(int(subject['album_id']), []).append(subject)
        if progress['total'] is None:
            total = len(subjects)
        else:
            total = progress['total']

        for album_id, files in by_album.items():
            if context.check_stop() or context.wait_if_paused():
                return True
            result.scanned += len(files)
            try:
                with closing(context.db._get_connection()) as conn:
                    # #2046: a reviewed album keeps its numbering; the lock
                    # remembers what it kept away
                    if locks.blocks('album', album_id, 'metadata', 'Track renumbering', conn=conn):
                        result.skipped += len(files)
                        continue
                    plans = album_plans(conn, album_id, files, threshold=threshold,
                                        similarity=similarity, config_manager=context.config_manager,
                                        reads=reads)
                    conn.commit()   # the snapshots fetched for never-read files
            except Exception as exc:  # noqa: BLE001
                logger.debug("Track numbering of album %s not checked: %s", album_id, exc)
                result.errors += 1
                continue
            if not plans:
                result.skipped += len(files)
                continue
            if not dry_run:
                self._apply_live(context, plans, settings, result)
                continue
            for plan in plans:
                self._file_finding(context, plan, result,
                                   reorganize=bool(settings.get('reorganize_files', True)))
            if context.update_progress:
                context.update_progress(result.scanned, max(total, result.scanned))
        return False

    def _file_finding(self, context: JobContext, plan: Dict[str, Any], result: JobResult, *,
                      reorganize: bool = True) -> None:
        subject = plan['subject']
        if not context.create_finding:
            return
        details = subject_details(subject)
        details.update(finding_details(plan, reorganize=reorganize))
        details.update({
            'track_id': f"lib2:{subject['track_id']}",
            'file_id': int(subject['file_id']),
            'title': subject.get('title'),
            'artist': subject.get('artist_name'),
            'artist_id': subject.get('artist_id'),
            'album': subject.get('album_title'),
            'album_thumb_url': subject.get('album_image'),
            'artist_thumb_url': subject.get('artist_image'),
        })
        inserted = context.create_finding(
            job_id=self.job_id,
            finding_type='track_number_mismatch',
            severity='warning',
            entity_type='track',
            entity_id=f"lib2:{subject['track_id']}",
            file_path=str(subject.get('path') or ''),
            title=f"Track number mismatch: {subject.get('title') or 'Unknown'}",
            description='\n'.join(details['changes']),
            details=details,
        )
        if inserted:
            result.findings_created += 1
        else:
            result.findings_skipped_dedup += 1

    def _apply_live(self, context: JobContext, plans: List[Dict[str, Any]], settings: dict,
                    result: JobResult) -> None:
        from core.repair_jobs.follow import follow_approved
        tracks = sorted({int(p['subject']['track_id']) for p in plans})
        try:
            with closing(context.db._get_connection()) as conn:
                for plan in plans:
                    if plan['heal']:
                        heal_numbering(conn, int(plan['subject']['track_id']), plan['target'])
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Track numbering heal failed: %s", exc)
            result.errors += 1
            return
        followed = follow_approved(context, tracks, NUMBER_FIELDS,
                                   reorganize=bool(settings.get('reorganize_files', True)),
                                   config_manager=context.config_manager)
        stats = followed.get('tags') or {}
        result.errors += int(stats.get('failed') or 0)
        result.auto_fixed += len(plans)
        if context.report_change:
            for plan in plans:
                subject = plan['subject']
                context.report_change(
                    finding_type='track_number_mismatch', action='fixed_track_number',
                    entity_type='track', entity_id=f"lib2:{subject['track_id']}",
                    file_path=str(subject.get('path') or ''),
                    details=finding_details(plan, reorganize=bool(settings.get('reorganize_files', True))))


# ======================================================================
# The numbering a release gives its tracks
# ======================================================================

def _leading_int(value: Any) -> Optional[int]:
    """5, "5", "5/12" -> 5; anything else -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    match = re.match(r"\s*(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def _has_anomaly(slots: List[Slot], threshold: int) -> bool:
    """Keyed on (disc, track), like 3.6.1 (#1009): a flat multi-disc album
    repeats each number once per disc and is not anomalous."""
    counts = Counter(slots)
    return any(count >= threshold for count in counts.values())


def _stored_slot(conn, subject: Dict[str, Any], reads: List[int]) -> Optional[Slot]:
    """(track, disc) as the file's stored tag snapshot says. A file never read
    is read once through the snapshot fetcher, while the run's budget lasts."""
    from core.library2.tag_cache import stored_snapshot
    tags = stored_snapshot(conn, subject['file_id'], subject.get('path'), subject.get('tags_json'),
                           missing_tags_json=subject.get('missing_tags_json'), budget=reads)
    track = _leading_int(tags.get('track_number'))
    if track is None:
        return None
    return track, _leading_int(tags.get('disc_number')) or 1


def _edition_tracklists(
    conn: Any, album_id: int,
) -> tuple[Dict[int, list[Dict[str, Any]]], Dict[int, list[int]]]:
    """Complete edition lists and membership, retaining empty/incomplete editions.

    Their presence prevents falling back to a release-group tracklist. Membership
    includes incomplete editions too, so ambiguity never becomes a guess.
    """
    rows = conn.execute(
        """SELECT e.id AS edition_id, e.track_count AS expected_count,
                  rt.track_id AS lib2_track_id,
                  COALESCE(rt.title_override, t.title) AS name,
                  rt.track_number,
                  COALESCE(rt.disc_number, 1) AS disc_number
             FROM lib2_release_editions e
             LEFT JOIN lib2_release_tracks rt ON e.id = rt.release_edition_id
             LEFT JOIN lib2_tracks t ON t.id = rt.track_id
            WHERE e.release_group_id = ?
            ORDER BY rt.release_edition_id, COALESCE(rt.disc_number, 1),
                     rt.track_number, rt.id""",
        (int(album_id),),
    ).fetchall()
    by_edition: Dict[int, list[Dict[str, Any]]] = {}
    of_track: Dict[int, list[int]] = {}
    expected = {}
    for row in rows:
        entry = dict(row)
        edition_id = int(entry.pop("edition_id"))
        expected[edition_id] = entry.pop("expected_count")
        by_edition.setdefault(edition_id, []).append(entry)
        if entry.get("lib2_track_id") is not None:
            of_track.setdefault(int(entry["lib2_track_id"]), []).append(edition_id)
    for edition_id, tracks in by_edition.items():
        if (any(t.get('lib2_track_id') is None for t in tracks)
                or not _complete_tracklist(tracks, expected[edition_id])):
            by_edition[edition_id] = []
    return by_edition, of_track


def _complete_tracklist(tracks, expected):
    """A known total and every numbered slot are required before counting rows."""
    if not expected or len(tracks) != expected:
        return False
    by_disc = {}
    for track in tracks:
        by_disc.setdefault(track.get('disc_number') or 1, []).append(track.get('track_number'))
    return (set(by_disc) == set(range(1, len(by_disc) + 1))
            and all(set(numbers) == set(range(1, len(numbers) + 1)) for numbers in by_disc.values()))


def _stored_tracklist(conn, album_id: int) -> List[Dict[str, Any]]:
    """the album's complete provider tracklist, stored for a release id the
    album carries (a search result is a guess about which release it is)"""
    from core.library2.completeness import (
        _album_tracklist_context, _from_a_known_release_id, _snapshot_tracks,
    )
    from core.library2.provider_snapshots import get_latest_provider_snapshot
    context = _album_tracklist_context(conn, album_id)
    if context is None:
        return []
    snapshot = get_latest_provider_snapshot(conn, entity_type='album', entity_id=album_id,
                                            scope='tracklist')
    tracks = _snapshot_tracks(snapshot, context[1])
    if not tracks or not _from_a_known_release_id(context[2], snapshot.provider,
                                                    snapshot.provider_entity_id):
        return []
    out = []
    for track in tracks:
        number = _leading_int(track.get('track_number'))
        if number is None:
            return []   # an unnumbered entry: not a tracklist to number by
        out.append({'title': track.get('title') or track.get('name') or '',
                    'track_number': number,
                    'disc_number': _leading_int(track.get('disc_number')) or 1})
    return out


def _match_titles(rows: List[Dict[str, Any]], entries: List[Dict[str, Any]],
                  similarity: float) -> Dict[int, Slot]:
    """each catalogue track to the one tracklist entry that is the same
    recording (``dedup_title_key``), else the one clearly most like it. An
    entry two tracks claim is nobody's: a guess is worse than no number."""
    from core.library2.importer import dedup_title_key, normalize_name
    from core.text.fold import title_similarity
    keys = [dedup_title_key(e['title']) for e in entries]
    claims: Dict[int, List[int]] = {}
    for row in rows:
        own = dedup_title_key(row['title'])
        exact = [i for i, key in enumerate(keys) if key and key == own]
        if len(exact) > 1:
            # the song twice, once with a guest: the title as written (#2950)
            written = normalize_name(row['title'] or '')
            exact = [i for i in exact if normalize_name(entries[i]['title']) == written] or exact
        if len(exact) == 1:
            claims.setdefault(exact[0], []).append(int(row['id']))
            continue
        if exact:
            continue
        scores = sorted(((title_similarity(str(row['title'] or ''), e['title']), i)
                         for i, e in enumerate(entries)), reverse=True)
        if scores and scores[0][0] >= similarity and (len(scores) == 1 or scores[1][0] < scores[0][0]):
            claims.setdefault(scores[0][1], []).append(int(row['id']))
    return {ids[0]: (entries[i]['track_number'], entries[i]['disc_number'])
            for i, ids in claims.items() if len(ids) == 1}


def release_numbering(conn, album_id: int, *, similarity: float = 0.80) -> Dict[int, Slot]:
    """``{track_id: (track, disc)}``: the position the release gives each
    track of the album, from evidence only. The owning edition's row when the
    track belongs to exactly one complete edition; for an album without
    editions, the stored provider tracklist by title. A track nothing places
    is left out."""
    tracks = [dict(r) for r in conn.execute(
        'SELECT id, title, track_number, COALESCE(disc_number, 1) AS disc_number'
        ' FROM lib2_tracks WHERE album_id=? ORDER BY id', (int(album_id),))]
    editions, membership = _edition_tracklists(conn, album_id)
    if editions:
        plan = {}
        for track in tracks:
            owning = membership.get(int(track['id'])) or []
            if len(owning) != 1:
                continue
            entry = next((e for e in editions.get(owning[0]) or []
                          if e.get('lib2_track_id') == track['id']), None)
            if entry and entry.get('track_number'):
                plan[int(track['id'])] = (int(entry['track_number']), int(entry['disc_number'] or 1))
        return plan
    entries = _stored_tracklist(conn, album_id)
    return _match_titles(tracks, entries, similarity) if entries else {}


def _number_overrides(conn, track_ids: List[int]) -> Dict[int, Slot]:
    """the numbers a person set by hand, ``{track_id: (track, disc)}``"""
    from core.library2.metadata_overrides import get_field_overrides_many
    out = {}
    rows = {int(r[0]): (r[1], r[2] or 1) for r in conn.execute(
        f"SELECT id, track_number, COALESCE(disc_number, 1) FROM lib2_tracks"
        f" WHERE id IN ({','.join('?' for _ in track_ids)})", track_ids)}
    for track_id, fields in get_field_overrides_many(conn, entity_type='track',
                                                     entity_ids=track_ids).items():
        if 'track_number' in fields or 'disc_number' in fields:
            track, disc = rows.get(int(track_id), (None, 1))
            if 'track_number' in fields:
                track = _leading_int(fields['track_number'].value)
            if 'disc_number' in fields:
                disc = _leading_int(fields['disc_number'].value) or 1
            if track:
                out[int(track_id)] = (int(track), int(disc))
    return out


def album_plans(conn, album_id: int, files: List[Dict[str, Any]], *, threshold: int,
                similarity: float, config_manager: Any = None,
                reads: Optional[List[int]] = None, gate: bool = True) -> List[Dict[str, Any]]:
    """what is wrong with one album's numbering, one plan per file subject:
    ``{'subject', 'target', 'library', 'file', 'heal', 'behind', 'discs'}``,
    for the files whose library number or file number is off. Empty when the
    album shows no anomaly, or nothing places its tracks. Without ``gate`` (an
    approved finding is past it) every placed file has a plan."""
    reads = reads if reads is not None else [MAX_FILE_READS]
    rows = {int(r['id']): dict(r) for r in conn.execute(
        'SELECT id, title, track_number, COALESCE(disc_number, 1) AS disc_number'
        ' FROM lib2_tracks WHERE album_id=?', (int(album_id),))}
    library_slots = [(int(r['disc_number']), int(r['track_number']))
                     for r in rows.values() if r['track_number']]
    stored = {int(f['file_id']): _stored_slot(conn, f, reads) for f in files}
    file_slots = [(slot[1], slot[0]) for slot in stored.values() if slot]
    library_anomaly = _has_anomaly(library_slots, threshold)
    if gate and not library_anomaly and not _has_anomaly(file_slots, threshold):
        return []
    numbering = release_numbering(conn, album_id, similarity=similarity)
    if library_anomaly and not numbering:
        # the scoped fetch a healer may ask for: the release's tracklist,
        # stored as a provider snapshot, then read again
        try:
            from core.library2.completeness import resolve_tracklist
            resolve_tracklist(config_manager, conn, album_id)
        except Exception as exc:  # noqa: BLE001 - no tracklist, no renumbering
            logger.debug("Tracklist for album %s not fetched: %s", album_id, exc)
        numbering = release_numbering(conn, album_id, similarity=similarity)
    manual = _number_overrides(conn, list(rows))
    targets: Dict[int, Slot] = {}
    for track_id, row in rows.items():
        if track_id in manual:
            targets[track_id] = manual[track_id]
        elif track_id in numbering:
            targets[track_id] = numbering[track_id]
        elif not library_anomaly and row['track_number']:
            # the library's numbers hold up: they are what the files follow
            targets[track_id] = (int(row['track_number']), int(row['disc_number']))
    discs = len({slot[1] for slot in targets.values()}) or 1
    plans = []
    for subject in files:
        track_id = int(subject['track_id'])
        target = targets.get(track_id)
        row = rows.get(track_id)
        if target is None or row is None:
            continue
        library = (row['track_number'], int(row['disc_number']))
        heal = track_id not in manual and library != target
        file_slot = stored.get(int(subject['file_id']))
        file_behind = bool(file_slot) and (file_slot[0] != target[0]
                                           or (discs > 1 and file_slot[1] != target[1]))
        if heal or file_behind or not gate:
            plans.append({'subject': subject, 'target': target, 'library': library,
                          'file': file_slot, 'heal': heal, 'behind': file_behind,
                          'discs': discs})
    return plans


def finding_details(plan: Dict[str, Any], *, reorganize: bool = True) -> Dict[str, Any]:
    """what a finding carries and says: the three numbers and the change,
    and what happens to the file's name (Reorganize files)"""
    target, library, file_slot = plan['target'], plan['library'], plan['file']
    multi = plan['discs'] > 1

    def show(slot):
        if not slot or slot[0] is None:
            return 'none'
        return f"{slot[0]} (disc {slot[1]})" if multi else str(slot[0])

    changes = []
    if plan['heal']:
        changes.append(f"Library: track {show(library)} -> {show(target)} (the release's tracklist)")
    if file_slot and file_slot != target:
        changes.append(f"File: track {show(file_slot)} -> {show(target)}")
    if reorganize:
        changes.append('File name: follows your folder template (Library Reorganize)')
    details = {
        'current_track_num': library[0],
        'file_track_num': file_slot[0] if file_slot else None,
        'correct_track_num': target[0],
        'heal': bool(plan['heal']),
        'reorganize_files': bool(reorganize),
        'changes': changes,
    }
    if multi:
        details.update(disc_number=target[1], total_discs=plan['discs'])
    return details


def heal_numbering(conn, track_id: int, target: Slot) -> bool:
    """the catalogue half of a renumbering. does not commit"""
    cursor = conn.execute(
        'UPDATE lib2_tracks SET track_number=?, disc_number=?, updated_at=CURRENT_TIMESTAMP'
        ' WHERE id=? AND (COALESCE(track_number, -1)<>? OR COALESCE(disc_number, 1)<>?)',
        (int(target[0]), int(target[1]), int(track_id), int(target[0]), int(target[1])))
    return bool(cursor.rowcount)


def apply_track_number_fix(db: Any, track_id: int, details: Dict[str, Any], *,
                           settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """An approved finding's catalogue half: the plan is worked out again
    from the catalogue as it is now and must still say what the finding
    showed. Returns a fix result; the caller hands the files on
    (``follow.follow_approved``)."""
    settings = settings or {}
    threshold = max(2, int(settings.get('anomaly_threshold', 3) or 3))
    similarity = float(settings.get('title_similarity', 0.80))
    with closing(db._get_connection()) as conn:
        row = conn.execute('SELECT album_id FROM lib2_tracks WHERE id=?', (int(track_id),)).fetchone()
        if row is None:
            return {'success': False, 'error': 'Library track no longer exists'}
        files = [dict(r) for r in conn.execute(
            "SELECT f.id AS file_id, f.track_id, f.path, f.tags_json, f.missing_tags_json"
            " FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
            " WHERE t.album_id=? AND COALESCE(f.file_state,'active')='active'", (int(row[0]),))]
        plans = [p for p in album_plans(conn, int(row[0]), files, threshold=threshold,
                                        similarity=similarity, reads=[0], gate=False)
                 if int(p['subject']['track_id']) == int(track_id)]
        target = plans[0]['target'] if plans else None
        wanted = (details.get('correct_track_num'), details.get('disc_number') or 1)
        if target is None or (_leading_int(wanted[0]), _leading_int(wanted[1]) or 1) != target:
            return {'success': False, 'retryable': True,
                    'error': 'Release numbering changed; rerun Track Number Repair before applying this finding.'}
        if not any(p['heal'] or p['behind'] for p in plans):
            return {'success': True, 'action': 'already_numbered',
                    'message': 'The track and its file already carry the release\'s number'}
        healed = any(p['heal'] for p in plans) and heal_numbering(conn, int(track_id), target)
        conn.commit()
    return {'success': True, 'action': 'fixed_track_number', 'healed': bool(healed),
            'message': f'Track number {target[0]}' + (' in the library' if healed else '')}


__all__ = [
    "NUMBER_FIELDS", "TrackNumberRepairJob", "album_plans", "apply_track_number_fix",
    "finding_details", "heal_numbering", "release_numbering",
]
