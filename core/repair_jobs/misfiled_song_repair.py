"""Suggest moves when stored file tags identify an empty slot on another release."""

from collections import Counter
from contextlib import closing

from core.library2.track_slot_move import SlotMoveError, _validate, apply_slot_move
from core.repair_jobs import register_job
from core.repair_jobs.base import JobResult, RepairJob


def candidates(conn):
    rows = conn.execute("""
        WITH tagged AS (
            SELECT f.track_id,
                   CASE WHEN json_valid(f.tags_json) THEN json_extract(
                       f.tags_json, '$.source_ids.MUSICBRAINZ_RELEASE_ID'
                   ) END AS release_id
              FROM lib2_track_files f
             WHERE f.owner_profile_id IS NULL AND f.file_state = 'active'
               AND f.import_status = 'imported' AND f.path <> ''
        )
        SELECT DISTINCT s.id AS source_id, t.id AS target_id, t.title,
               old.title AS source_album, destination.title AS target_album
          FROM tagged f
          JOIN lib2_tracks s ON s.id = f.track_id
          JOIN lib2_albums old ON old.id = s.album_id
          JOIN lib2_albums destination ON LOWER(destination.musicbrainz_id) = LOWER(f.release_id)
          JOIN lib2_tracks t ON t.album_id = destination.id AND t.musicbrainz_id = s.musicbrainz_id
         WHERE destination.id <> old.id
           AND LOWER(COALESCE(old.musicbrainz_id, '')) <> LOWER(f.release_id)
           AND length(f.release_id) = 36 AND length(s.musicbrainz_id) = 36
           AND NOT EXISTS (
               SELECT 1 FROM lib2_track_files other
                WHERE other.track_id = s.id AND other.path <> ''
                  AND COALESCE(other.file_state, 'active') NOT IN ('deleted', 'missing_confirmed')
                  AND (other.owner_profile_id IS NOT NULL OR other.file_state <> 'active'
                       OR other.import_status <> 'imported'))
           AND NOT EXISTS (
               SELECT 1 FROM tagged other
                WHERE other.track_id = s.id
                  AND LOWER(COALESCE(other.release_id, '')) <> LOWER(f.release_id))
           AND NOT EXISTS (
               SELECT 1 FROM lib2_track_files occupied
                WHERE occupied.track_id = t.id AND occupied.path <> ''
                  AND COALESCE(occupied.file_state, 'active') NOT IN ('deleted', 'missing_confirmed'))
         ORDER BY s.id, t.id
    """).fetchall()
    sources = Counter(row['source_id'] for row in rows)
    targets = Counter(row['target_id'] for row in rows)
    return [dict(row) for row in rows
            if sources[row['source_id']] == targets[row['target_id']] == 1]


@register_job
class MisfiledSongRepairJob(RepairJob):
    job_id = 'misfiled_song_repair'
    display_name = 'Misfiled Song Repair'
    description = 'Scans for songs whose stored release tags point to an empty track slot.'
    help_text = (
        'Checks MusicBrainz release tags and recording IDs in the shared library. '
        'Unambiguous matches appear in Findings for individual approval.'
    )
    default_enabled = False
    auto_fix = False

    def scan(self, context):
        result = JobResult()
        with closing(context.db._get_connection()) as conn:
            matches = candidates(conn)
        for match in matches:
            if context.check_stop() or context.wait_if_paused():
                break
            result.scanned += 1
            if context.update_progress:
                context.update_progress(result.scanned, len(matches))
            with closing(context.db._get_connection()) as conn:
                try:
                    _validate(conn, match['source_id'], match['target_id'])
                except SlotMoveError:
                    result.skipped += 1
                    continue
            if context.create_finding:
                created = context.create_finding(
                    job_id=self.job_id, finding_type=self.job_id, severity='info',
                    entity_type='track', entity_id=f"lib2:{match['source_id']}",
                    file_path=None, title=f"Misfiled song · {match['title']}",
                    description=(f"Move from “{match['source_album']}” into an empty slot "
                                 f"on “{match['target_album']}”. The stored file release tag "
                                 "and catalogue recording ID agree with the destination."),
                    details=match,
                )
                if created:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
        return result


def apply_suggestion(db, config_manager, entity_type, entity_id, details):
    if not details.get('_explicit_single_fix'):
        return {'success': False, 'error': 'Approve this move on the individual finding'}
    if entity_type != 'track' or entity_id != f"lib2:{details.get('source_id')}":
        return {'success': False, 'error': 'Finding does not match the source track'}
    pair = (details.get('source_id'), details.get('target_id'))
    def validate(conn):
        if not any((row['source_id'], row['target_id']) == pair for row in candidates(conn)):
            raise SlotMoveError('This move is no longer supported by the library', 409)
    try:
        return apply_slot_move(db, *pair, config_manager=config_manager,
                               validate_suggestion=validate)
    except SlotMoveError as exc:
        return {'success': False, 'error': str(exc)}
