"""Metadata Gap Filler Job — finds tracks missing key metadata and locates it from APIs."""

import json
from typing import Any, Dict, List, Optional

from core.library2.maintenance_subjects import subject_details
from core.library2.maintenance_subjects import active_file_subject_chunks, active_file_subjects
from core.metadata_service import get_client_for_source, get_primary_source, get_source_priority
from core.repair_jobs import register_job
from core.repair_jobs.base import (
    JobContext, JobResult, RepairJob, artist_scoped_subjects, drop_hand_tagged_albums, get_scope_artist,
    get_scope_file_paths, scoped_file_subjects,
)
from utils.logging_config import get_logger

logger = get_logger("repair_job.metadata_gap")


@register_job
class MetadataGapFillerJob(RepairJob):
    job_id = 'metadata_gap_filler'
    display_name = 'Metadata Gap Filler'
    description = 'Finds tracks missing ISRC or MusicBrainz IDs and locates them'
    help_text = (
        'Searches for tracks in your library that are missing important metadata identifiers: '
        'ISRC codes and MusicBrainz recording IDs. These identifiers are used for accurate '
        'matching, scrobbling, and enrichment.\n\n'
        'For each track with gaps, the job queries MusicBrainz by title and artist to find '
        'the correct IDs. Results are reported as findings for your review.\n\n'
        'Settings:\n'
        '- Fill ISRC: Look up missing ISRC codes\n'
        '- Fill MusicBrainz ID: Look up missing MusicBrainz recording IDs'
    )
    icon = 'repair-icon-metadata'
    default_enabled = False
    default_interval_hours = 72
    default_settings = {
        'fill_isrc': True,
        'fill_musicbrainz_id': True,
    }
    auto_fix = False
    supports_file_scope = True
    supports_artist_scope = True

    def scan(self, context: JobContext) -> JobResult:
        # These three are already imported at module scope. Re-importing them
        # here rebound the names locally, which silently made the module-level
        # ones impossible to substitute — a test that swapped the source
        # priority or the client factory was overridden by the real thing and
        # went out to the live provider instead.
        result = JobResult()
        settings = self._get_settings(context)
        fill_isrc = settings.get("fill_isrc", True)
        fill_mb_id = settings.get("fill_musicbrainz_id", True)
        if not (fill_isrc or fill_mb_id):
            return result
        source_priority = list(get_source_priority(get_primary_source()))
        scope_artist = get_scope_artist(context)
        scope_key = scope_artist.casefold() if scope_artist else None

        cursor_key = (
            f"repair.metadata_gap.cursor:{int(bool(fill_isrc))}:"
            f"{int(bool(fill_mb_id))}:{scope_key or '*'}"
        )
        # a run on single files (one album, one song) starts at the first of
        # them and leaves the library's own walk where it was
        single = scope_key is None and get_scope_file_paths(context) is not None
        cursor = 0 if single else _gap_cursor(context, cursor_key)
        # a run works one page past the cursor (or from the start once it
        # wrapped). a library-wide run reads only the albums of that page
        page = None
        if scope_key is None and not single:
            page = _next_gap_page(context, cursor, fill_isrc, fill_mb_id)
            if page == [] and cursor:
                page = _next_gap_page(context, 0, fill_isrc, fill_mb_id)
        if page is None:
            page = self._page_from_every_file(context, cursor, fill_isrc, fill_mb_id)
        work = page
        total = len(work)

        for index, subject in enumerate(work):
            if context.check_stop() or (index % 20 == 0 and context.wait_if_paused()):
                return result
            if context.update_progress and index % 10 == 0:
                context.update_progress(index, total)
            result.scanned += 1
            source_ids = dict(subject.get("track_source_ids") or {})
            order = list(source_priority)
            order.extend(sorted(set(source_ids) - set(order)))
            found: Dict[str, Any] = {}
            resolved_source = None
            resolved_track_id = None

            if fill_isrc and not subject.get("isrc"):
                for source in order:
                    provider_id = source_ids.get(source)
                    if not provider_id:
                        continue
                    try:
                        client = get_client_for_source(source)
                        getter = getattr(client, "get_track_details", None) if client else None
                        if not callable(getter):
                            continue
                        # 3.6.1 paced these at half a second: up to a batch
                        # of back-to-back detail calls is how a Spotify
                        # rate-limit ban starts
                        if context.sleep_or_stop(0.5):
                            return result
                        try:
                            payload = getter(provider_id, allow_fallback=False)
                        except TypeError:
                            payload = getter(provider_id)
                        value = _extract_isrc(payload)
                        if value:
                            found["isrc"] = value
                            resolved_source = source
                            resolved_track_id = provider_id
                            break
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("%s ISRC lookup failed: %s", source, exc)

            if fill_mb_id and not source_ids.get("musicbrainz") and context.mb_client:
                try:
                    rows = context.mb_client.search_recording(
                        subject.get("title"),
                        artist_name=subject.get("artist_name"),
                        limit=1,
                    )
                    if rows and rows[0].get("id"):
                        found["musicbrainz_recording_id"] = rows[0]["id"]
                except Exception as exc:  # noqa: BLE001
                    logger.debug("MusicBrainz recording lookup failed: %s", exc)

            if not found:
                result.skipped += 1
                continue
            details = {
                "track_id": f"lib2:{subject['track_id']}",
                "title": subject.get("title"),
                "artist": subject.get("artist_name"),
                "artist_id": subject.get("artist_id"),
                "album": subject.get("album_title"),
                "track_ids": source_ids,
                "resolved_source": resolved_source,
                "resolved_track_id": resolved_track_id,
                "found_fields": found,
                "album_thumb_url": subject.get("album_image"),
                "artist_thumb_url": subject.get("artist_image"),
            }
            details.update(subject_details(subject))
            if context.create_finding:
                inserted = context.create_finding(
                    job_id=self.job_id,
                    finding_type="metadata_gap",
                    severity="info",
                    entity_type="track",
                    entity_id=f"lib2:{subject['track_id']}",
                    file_path=subject.get("path"),
                    title=f"Missing metadata: {subject.get('title') or 'Unknown'}",
                    description=(
                        f'Found {", ".join(found)} for "{subject.get("title")}" '
                        f'by {subject.get("artist_name") or "Unknown"}.'
                    ),
                    details=details,
                )
                if inserted:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
        if context.update_progress:
            context.update_progress(total, total)
        if work and not single:
            _gap_cursor(context, cursor_key, int(work[-1]["track_id"]))
        return result

    @staticmethod
    def _page_from_every_file(context: JobContext, cursor: int,
                              fill_isrc: bool, fill_mb_id: bool) -> List[Dict[str, Any]]:
        """the page of a scoped run, or of a database that can't be asked for
        the gaps: every file is read, and only the tracks that can land on a
        page are kept (the whole library's gaps as subjects didn't fit on a
        big library). a chunk of whole albums at a time holds every file of a
        track, so the primary-file choice sees what the single read saw"""
        after: Dict[int, Dict[str, Any]] = {}
        first: Dict[int, Dict[str, Any]] = {}
        for everything in active_file_subject_chunks(
                context.db, context.config_manager, read=active_file_subjects):
            subjects = _gap_subjects(context, everything, fill_isrc, fill_mb_id)
            for track_id, subject in subjects.items():
                if track_id > cursor:
                    after[track_id] = subject
                first[track_id] = subject
            for kept in (after, first):
                if len(kept) > _METADATA_GAP_BATCH:
                    for track_id in sorted(kept)[_METADATA_GAP_BATCH:]:
                        del kept[track_id]
        return [after[t] for t in sorted(after)] or [first[t] for t in sorted(first)]

    def _get_settings(self, context: JobContext) -> dict:
        if not context.config_manager:
            return self.default_settings.copy()
        cfg = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
        merged = self.default_settings.copy()
        merged.update(cfg)
        return merged

    def estimate_scope(self, context: JobContext) -> int:
        try:
            track_ids = set()
            for everything in active_file_subject_chunks(
                    context.db, context.config_manager, read=active_file_subjects):
                for subject in drop_hand_tagged_albums(
                        context, scoped_file_subjects(context, everything), everything):
                    ids = subject.get("track_source_ids") or {}
                    if not subject.get("isrc") or not ids.get("musicbrainz"):
                        track_ids.add(int(subject["track_id"]))
            return len(track_ids)
        except Exception:
            return 0




def _extract_isrc(track_data):
    """Extract ISRC from a track detail payload."""
    if not track_data or not isinstance(track_data, dict):
        return None

    external_ids = track_data.get('external_ids')
    if isinstance(external_ids, dict):
        isrc = external_ids.get('isrc')
        if isrc:
            return isrc

    isrc = track_data.get('isrc')
    if isrc:
        return isrc

    raw_data = track_data.get('raw_data')
    if isinstance(raw_data, dict):
        external_ids = raw_data.get('external_ids')
        if isinstance(external_ids, dict) and external_ids.get('isrc'):
            return external_ids['isrc']
        if raw_data.get('isrc'):
            return raw_data['isrc']

    return None


def _track_row_priority(row, column_index, source_priority):
    """Sort rows by the first source track ID available in priority order."""
    source_columns = {
        'spotify': 'spotify_track_id',
        'itunes': 'itunes_track_id',
        'deezer': 'deezer_track_id',
    }

    for idx, source in enumerate(source_priority):
        column_name = source_columns.get(source)
        if not column_name:
            continue
        column_pos = column_index.get(column_name)
        if column_pos is not None and row[column_pos]:
            return idx

    return len(source_priority)

_METADATA_GAP_BATCH = 500


def _gap_subjects(context: JobContext, everything: List[Dict[str, Any]],
                  fill_isrc: bool, fill_mb_id: bool) -> Dict[int, Dict[str, Any]]:
    """the tracks of these whole albums that miss an id, by track id"""
    subjects: Dict[int, Dict[str, Any]] = {}
    # an artist run takes the artist page's files (its aliases and the
    # songs it guests on); an exact lead-credit name check dropped both
    # one hand-tagged file protects its whole album (3.6.1's album lock):
    # the user typed that release, its other tracks get no service ids
    for subject in drop_hand_tagged_albums(
            context, artist_scoped_subjects(context, everything), everything):
        track_id = int(subject["track_id"])
        if track_id in subjects and not subject.get("is_primary"):
            continue
        missing_isrc = fill_isrc and not str(subject.get("isrc") or "").strip()
        missing_mbid = fill_mb_id and not str(
            (subject.get("track_source_ids") or {}).get("musicbrainz") or ""
        ).strip()
        if missing_isrc or missing_mbid:
            subjects[track_id] = subject
    return subjects


def _next_gap_page(context: JobContext, cursor: int,
                   fill_isrc: bool, fill_mb_id: bool) -> Optional[List[Dict[str, Any]]]:
    """the first page of tracks with a gap past ``cursor``, reading only their
    albums. the job read every file of the library to pick its 500 tracks:
    half an hour a page on a 1.2M-file library. None when the database can't
    be asked this way.

    the query only narrows down: an empty column can still have its id in the
    provider map, and locks or hand tags can drop an album, so each candidate
    gets the same check as before and more are asked for when a page is short."""
    from core.library2.sql_util import owner_clause
    empty = [f"TRIM(COALESCE(t.{column},''))=''"
             for column, wanted in (("isrc", fill_isrc), ("musicbrainz_id", fill_mb_id)) if wanted]
    page: List[Dict[str, Any]] = []
    limit = _METADATA_GAP_BATCH * 2
    while len(page) < _METADATA_GAP_BATCH:
        if context.check_stop():
            return page
        try:
            conn = context.db._get_connection()
            try:
                rows = conn.execute(
                    f"""SELECT t.id, t.album_id FROM lib2_tracks t
                         WHERE t.id>? AND ({' OR '.join(empty)})
                           AND EXISTS (SELECT 1 FROM lib2_track_files f
                                        WHERE f.track_id=t.id AND f.path<>''
                                          AND COALESCE(f.file_state,'active')='active'
                                          {owner_clause(column="f.owner_profile_id")})
                         ORDER BY t.id LIMIT ?""", (cursor, limit)).fetchall()
                albums = sorted({int(row[1]) for row in rows if row[1] is not None})
                files = [int(row[0]) for row in conn.execute(
                    """SELECT f.id FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id
                        WHERE t.album_id IN (SELECT value FROM json_each(?))""",
                    (json.dumps(albums),))]
            finally:
                # a pooled connection goes back to the pool; a caller's own one
                # may be shared with the read that follows
                from database.connection_pool import PooledConnection
                if isinstance(conn, PooledConnection):
                    conn.close()
        except Exception as exc:  # noqa: BLE001 - no native tables: the full read
            logger.debug("metadata gap page query failed: %s", exc)
            return None
        if not rows:
            break
        last = int(rows[-1][0])
        everything = active_file_subjects(context.db, context.config_manager, file_ids=files)
        subjects = _gap_subjects(context, everything, fill_isrc, fill_mb_id)
        # the albums also hold tracks past the last candidate: theirs is a
        # later page, with the candidates between them
        page.extend(subjects[t] for t in sorted(subjects) if cursor < t <= last)
        if len(rows) < limit:
            break
        cursor = last
    return page[:_METADATA_GAP_BATCH]


def _gap_cursor(context: JobContext, key: str, value: int | None = None) -> int:
    """Read or persist the bounded metadata-gap scan cursor."""
    try:
        with context.db._get_connection() as conn:
            if value is None:
                row = conn.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
                return int(row[0]) if row else 0
            conn.execute(
                "INSERT OR REPLACE INTO metadata(key,value,updated_at) "
                "VALUES(?,?,CURRENT_TIMESTAMP)", (key, str(value)),
            )
            conn.commit()
    except Exception:  # Cursor persistence must not disable the repair tool.
        return 0
    return value or 0
