"""Find native duplicate candidates; files change only through approved review."""

from __future__ import annotations

import json
from contextlib import closing

from core.library2.catalogue_duplicates import auto_merge_proven, find_catalogue_duplicates
from core.library2.duplicate_review import (
    DEFAULT_SETTINGS, find_album_duplicates, find_duplicate_candidates,
)
from core.library2.maintenance_subjects import (
    active_file_subject_chunks, active_file_subjects, count_active_files,
)
from core.repair_jobs import register_job
from core.repair_jobs.base import (
    SCOPE_FILES, JobContext, JobResult, RepairJob, artist_scoped_subjects, compares_outside,
    file_path_in_scope, get_scope_file_paths,
)
from utils.logging_config import get_logger

logger = get_logger("repair_jobs.native_duplicate_detector")

# settings that are not part of a file review's fingerprint: the catalogue
# option, and the playlist rules (#2172), which apply reads live
_NOT_REVIEW_SETTINGS = frozenset({
    "auto_merge_catalogue", "playlists_that_never_protect", "move_playlist_entries"})

# A whole-library review holds what it compares of every file and compares
# every two files of an artist: on 1.2M files over 500M pairs. When it still
# held each file's full record, twice, that was about 6 GB of text alone, so
# the process ran out of memory long before a finding.
# Above this many files a run of the whole library looks for the copies inside
# each album, which is what nobody wants twice; a song's single, album and
# compilation copies are only compared in a run for one artist or selection.
MAX_LIBRARY_FILES = 400_000


def _compared_with(db, asked) -> tuple:
    """What a run on one album or song compares its files with: ``(their albums, the
    albums and the files of everybody credited on them)``. The other copy of a
    song sits on another album, so reading only the asked files finds none."""
    each = "(SELECT value FROM json_each(?))"
    with closing(db._get_connection()) as conn:
        songs = [row for row in conn.execute(
            "SELECT f.path, t.id, t.album_id FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id "
            "WHERE f.path IS NOT NULL AND f.path<>''") if file_path_in_scope(row[0], asked)]
        tracks, albums = (json.dumps(sorted({int(row[i]) for row in songs})) for i in (1, 2))
        # with their aliases, one artist on the page
        theirs = json.dumps([row[0] for row in conn.execute(
            "SELECT id FROM lib2_artists WHERE COALESCE(canonical_artist_id, id) IN ("
            " SELECT COALESCE(a.canonical_artist_id, a.id) FROM lib2_artists a WHERE a.id IN ("
            f"  SELECT artist_id FROM lib2_track_artists WHERE track_id IN {each}"
            f"  UNION SELECT artist_id FROM lib2_album_artists WHERE album_id IN {each}))", (tracks, albums))])
        on_albums = f"SELECT album_id FROM lib2_album_artists WHERE artist_id IN {each}"
        compared = sorted({int(row[0]) for row in conn.execute(on_albums, (theirs,))})
        files = [row[0] for row in conn.execute(SCOPE_FILES.format(
            what=f"(t.album_id IN ({on_albums}) OR t.id IN ("
                 f"SELECT track_id FROM lib2_track_artists WHERE artist_id IN {each}))"), (theirs, theirs))]
    return {int(row[2]) for row in songs}, compared, files


@register_job
class NativeDuplicateDetectorJob(RepairJob):
    job_id = "native_duplicate_detector"
    display_name = "Duplicate Detector"
    description = "Reviews duplicate catalogue releases and native files, including fileless wishes"
    help_text = (
        "Finds duplicate candidates independently of confirmed recording links. "
        "Title/artist similarity and download filenames are review evidence only. "
        "Catalogue duplicates are also checked before any files exist. Select a surviving "
        "release group in the Finding; both provider editions and all audio files stay. "
        "Incomplete tracklists, conflicting identities, active downloads and manual "
        "choices require resolution before a merge.\n\n"
        "Two releases are proven to be one when at least two trusted release IDs agree and "
        "none conflicts, or when one provider lists the same recordings in the same order for "
        "both, whatever release IDs it sells them under. Equal titles and lengths prove nothing: "
        "a clean and an explicit album have them too. auto_merge_catalogue (off by default) "
        "merges the proven pairs by itself; Review Merge all does it once.\n\n"
        "After approval, Keep Best recommends a playlist copy first, then a manual "
        "file pick, then the native quality ranking; between two copies of the same "
        "quality the album's copy is kept over the single's. You may pick an exact file. "
        "Weak matches require explicit confirmation of the same recording.\n\n"
        "Redundant files move through the delete journal into recoverable quarantine. "
        "Intentional companion formats, shared files, playlists, manual metadata, "
        "hand tags, pins and profile ownership are protected.\n\n"
        "Playlists (your media server's): a copy in a playlist is kept, unless every "
        "playlist it is in also holds the kept copy, so removing it loses no entry. "
        "Playlists That Never Protect lists playlists (names, one per ';') that never keep "
        "a copy, such as a smart playlist of unsorted files. With Move Playlist Entries on, "
        "Keep Best points the removed copy's playlist entries at the kept copy first, in "
        "the same place, so no playlist breaks; you can also choose this on each finding. "
        "Smart and read-only playlists are never written, so a copy in one stays.\n\n"
        "Settings: title_similarity and artist_similarity (0–1); ignore_cross_album "
        "limits candidates to the same native album."
    )
    icon = "repair-icon-duplicate"
    data_basis = "lib2"
    library_v2_effects = frozenset({"observe", "metadata", "delete", "wanted"})
    default_enabled = False
    default_interval_hours = 168
    default_settings = {**DEFAULT_SETTINGS, "auto_merge_catalogue": False,
                        # #2172: read live at apply time, not part of a review
                        "playlists_that_never_protect": "", "move_playlist_entries": False}
    auto_fix = False
    supports_file_scope = True
    supports_artist_scope = True
    writes_library_files = True

    @staticmethod
    def _too_many_files(context: JobContext) -> int:
        """The library's file count when this run would review all of it and
        that is more than one pass can hold, else 0."""
        if context.scope_artist_name() or get_scope_file_paths(context) is not None:
            return 0
        files = count_active_files(context.db, context.config_manager)
        return files if files > MAX_LIBRARY_FILES else 0

    @staticmethod
    def _counted(context, result, done, planned, groups):
        result.scanned += done
        if context.update_progress and planned:
            context.update_progress(min(result.scanned, planned[0]), planned[0])
        return groups

    def estimate_scope(self, context: JobContext) -> int:
        if files := self._too_many_files(context):
            return files
        # a count, never a read: which files are an artist's takes one, so a
        # name alone is unknown
        paths = get_scope_file_paths(context)
        if paths is not None:
            return len(paths)
        return 0 if context.scope_artist_name() else count_active_files(context.db, context.config_manager)

    def _retire_unproduced(self, context: JobContext, produced: dict) -> int:
        """close the pending reviews a whole-library pass didn't file again
        (#2890): a pair filed again under the other copy, or a group whose
        copies changed, left the old review pending forever, and it could
        never be applied. ``produced`` is each group's file ids and the track
        the pass filed it under. only after a pass over everything that ran
        to its end"""
        import json
        from contextlib import closing

        closed = 0
        try:
            with closing(context.db._get_connection()) as conn:
                rows = conn.execute(
                    "SELECT id, details_json, entity_id FROM repair_findings WHERE job_id=? "
                    "AND finding_type='native_duplicate_tracks' AND status='pending'",
                    (self.job_id,)).fetchall()
                for row in rows:
                    try:
                        tracks = (json.loads(row[1] or "{}") or {}).get("tracks") or []
                        ids = frozenset(int(t["file_id"]) for t in tracks)
                    except (TypeError, ValueError, KeyError):
                        continue
                    if not ids or produced.get(ids) == str(row[2]):
                        continue
                    conn.execute(
                        "UPDATE repair_findings SET status='resolved', user_action='obsolete', "
                        "resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (row[0],))
                    closed += 1
                conn.commit()
        except Exception as exc:  # noqa: BLE001 - a review left open is not a failed scan
            logger.debug("Duplicate review: old reviews not closed: %s", exc)
        if closed:
            logger.info("Duplicate review: closed %d review(s) a full pass no longer finds", closed)
        return closed

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        if context.check_stop() or context.wait_if_paused():
            return result
        large = bool(self._too_many_files(context))
        settings = {**self.default_settings, **(context.config_manager.get(
            f"repair.jobs.{self.job_id}.settings", {}) or {})} if context.config_manager else self.default_settings.copy()
        # the run's own copy: an artist's run puts the files it covers in it
        scope = None if context.scope is None else dict(context.scope)
        artist = context.scope_artist_name()
        name_only = bool(artist) and get_scope_file_paths(context) is None
        # a run on one album or one song
        asked = get_scope_file_paths(context) if compares_outside(context) else None
        asked_albums, compared = set(), None
        if asked is not None:
            asked_albums, compared, scope["file_paths"] = _compared_with(context.db, asked)
        total = 0

        def begin(files: int):
            nonlocal total
            total = files
            if context.report_progress:
                context.report_progress(phase="Looking for copies inside each album..." if large else
                                        f"Reviewing {total} native files for duplicates...", total=total)
            if context.update_progress and not large:
                context.update_progress(0, total)

        def on_files(files: list):
            # the review's own read is the only one: nothing here may keep it
            if artist:
                scope["file_paths"] = [f["path"] for f in files]
            begin(len(files))

        try:
            if large:
                begin(0)
            elif name_only:
                paths = []
                for chunk in active_file_subject_chunks(context.db, context.config_manager,
                                                        read=active_file_subjects):
                    paths.extend([s["path"] for s in artist_scoped_subjects(context, chunk)])
                    del chunk  # before the next one is read, not after
                scope["file_paths"] = paths
                begin(len(paths))
            membership = context.playlist_membership() if context.playlist_membership else None
            # A context map is server-ID keyed. The active server identifies
            # its namespace; native track/file IDs are never lookup keys.
            from core.library.playlist_membership import _active_server_and_client
            server, _ = _active_server_and_client()
            # File reviews fingerprint their settings; catalogue options are not theirs.
            file_settings = {k: v for k, v in settings.items() if k not in _NOT_REVIEW_SETTINGS}
            # never wait_if_paused in the catalogue merge: it holds a write
            # transaction while it asks. Only there does a pause end the run;
            # everywhere else the job waits it out (a library scan pauses the
            # jobs every hour, and the review was over before it began)
            stop = context.stop_or_paused
            candidates = [] if large else find_duplicate_candidates(
                context.db, context.config_manager, settings=file_settings, scope=scope,
                playlist_membership=membership, server_source=server, check_stop=context.check_stop,
                on_files=None if name_only else on_files,
            )
            if context.check_stop():
                return result
            release_scope = context.scope if asked is None else None
            release_candidates = [
                c for c in find_catalogue_duplicates(context.db, scope=release_scope,
                                                     check_stop=context.check_stop, album_ids=compared)
                if asked is None or not asked_albums.isdisjoint(a["id"] for a in c["albums"])]
            reviewed_catalogue = len(release_candidates)
            merged_catalogue = False
            if settings.get("auto_merge_catalogue") is True:
                if context.wait_if_paused():
                    return result
                applied = auto_merge_proven(context.db, scope=release_scope, check_stop=stop,
                                            candidates=release_candidates)
                if stop():
                    if not context.check_stop():
                        result.stopped_early = "Paused while it merged release duplicates. Run it again for the rest."
                    return result
                release_candidates = applied["candidates"]
                result.auto_fixed += applied["merged"]
                merged_catalogue = applied["merged"] > 0
            for candidate in release_candidates:
                if context.check_stop() or context.wait_if_paused():
                    return result
                keeper = next(a for a in candidate["albums"] if a["id"] == candidate["recommended_album_id"])
                if context.create_finding:
                    created = context.create_finding(
                        job_id=self.job_id, finding_type="native_duplicate_releases", severity="info",
                        entity_type="album", entity_id=f"lib2:{keeper['id']}", file_path=None,
                        title=f"Release duplicate: {keeper['title']} by {keeper['artist_name']}",
                        description="Compare these catalogue entries and select the release group to keep. "
                                    "Provider editions and physical files are preserved.", details=candidate)
                    if created:
                        result.findings_created += 1
                    else:
                        result.findings_skipped_dedup += 1
            result.scanned = total + reviewed_catalogue
            if merged_catalogue and not large:
                candidates = find_duplicate_candidates(
                    context.db, context.config_manager, settings=file_settings, scope=scope,
                    playlist_membership=membership, server_source=server, check_stop=context.check_stop)
            if large:
                planned = []
                candidates = (c for done, groups in find_album_duplicates(
                    context.db, context.config_manager, settings=file_settings,
                    playlist_membership=membership, server_source=server, check_stop=context.check_stop,
                    on_plan=planned.append)
                    for c in self._counted(context, result, done, planned, groups))
            produced = {}
            for candidate in candidates:
                if context.check_stop() or context.wait_if_paused():
                    return result
                if asked is not None and not any(file_path_in_scope(f["path"], asked) for f in candidate["tracks"]):
                    continue
                keeper = next(f for f in candidate["tracks"] if f["file_id"] == candidate["recommended_file_id"])
                produced[frozenset(int(f["file_id"]) for f in candidate["tracks"])] = f'lib2:{keeper["track_id"]}'
                if not context.create_finding:
                    continue
                created = context.create_finding(
                    job_id=self.job_id, finding_type="native_duplicate_tracks", severity="info",
                    entity_type="track", entity_id=f"lib2:{keeper['track_id']}", file_path=keeper["path"],
                    title=f"Duplicate: {keeper['title']} by {keeper['artist_name']}",
                    description=(f"{candidate['count']} copies to review; redundant files are recoverable. "
                                 + ("Confirm the same recording before Keep Best." if candidate["requires_recording_confirmation"]
                                    else "Keep Best requires approval.")),
                    details=candidate,
                )
                if created:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
            # above the limit the pass only looked inside each album: what it
            # didn't file again may still be a pair across two of them
            if not scope and not large and context.create_finding and not context.check_stop():
                self._retire_unproduced(context, produced)
            if context.update_progress and not large:
                context.update_progress(total, total)
        except Exception as exc:
            logger.warning("Native duplicate review failed: %s", exc)
            result.errors += 1
        return result
