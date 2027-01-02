"""Repair Jobs Registry — all available maintenance jobs for the Library Worker.

Adding a job or changing what one does: read docs/library-v2-data-flow.md
(the rule and its checklist) and docs/library-v2-job-map.md (which job owns
what) first. In short: a job finds its cases in the ``lib2_*`` catalogue, not
by opening files; it changes only the catalogue; tags and file names are
written by Library Re-tag and Library Reorganize alone, reached through
``follow.follow_approved`` (an approved finding) or
``RepairWorker.request_projection`` (a live run). A job never calls a tag
codec or a file mover of its own, and asks the existing kernel for a question
(artist credits, paths, user-visible values) instead of answering it again.
"""

import importlib

from core.repair_jobs.base import RepairJob, JobContext, JobResult
from utils.logging_config import get_logger

logger = get_logger("repair_jobs")

# Registry populated at import time by each job module
JOB_REGISTRY: dict[str, type[RepairJob]] = {}

# P3 invariant: a registered catalogue job reads Library v2.  Pure operational
# jobs may read the filesystem only; the old ``legacy``/``mixed`` bases are no
# longer valid registration choices.
REPAIR_DATA_BASES = frozenset({'lib2', 'filesystem'})
JOB_DATA_BASIS: dict[str, str] = {
    'track_number_repair': 'lib2',
    'cache_evictor': 'filesystem',
    'orphan_file_detector': 'lib2',
    'dead_file_cleaner': 'lib2',
    'acoustid_scanner': 'lib2',
    'missing_cover_art': 'lib2',
    'missing_lyrics': 'lib2',
    'mbid_mismatch_detector': 'lib2',
    'native_enrichment_sweep': 'lib2',
    'replaygain_filler': 'lib2',
    'streamed_aac_repair': 'lib2',
    'empty_folder_cleaner': 'filesystem',
    'metadata_gap_filler': 'lib2',
    'fake_lossless_detector': 'lib2',
    'lossy_converter': 'lib2',
    'album_tag_consistency': 'lib2',
    'use_file_tags': 'lib2',
    'one_genre': 'lib2',
    'compilation_origins': 'lib2',
    'artist_merge_review': 'lib2',
    'provider_id_check': 'lib2',
    'metadata_integrity': 'lib2',
    'live_commentary_cleaner': 'lib2',
    'short_preview_track': 'lib2',
    'skip_audit_cleanup': 'lib2',
    'monitored_discography_refresh': 'lib2',
    'album_catalogue_backfill': 'lib2',
    'album_completeness': 'lib2',
    'album_edition_review': 'lib2',
    'misfiled_song_repair': 'lib2',
    'native_duplicate_detector': 'lib2',
    'audio_corruption_detector': 'lib2',
    'monitoring_list_reconcile': 'lib2',
    'quality_info_backfill': 'lib2',
    'quality_profile_audit': 'lib2',
    'expired_download_cleaner': 'filesystem',
    # Reads the download history and each file's own tags (upstream eeb0167f3).
    'untagged_downloads': 'filesystem',
    'library_reorganize': 'lib2',
    'genre_cleanup': 'lib2',
    'genre_enrichment': 'lib2',
    'comma_artist_splitter': 'lib2',
    'path_drift_reconcile': 'lib2',
    # Reborn on the lib2 retag engine — the retired legacy job read the
    # albums/artists/tracks tables this branch removed.
    'library_retag': 'lib2',
    'suspect_album_tag_detector': 'lib2',
    'bpm_backfill': 'lib2',
    'artist_nfo_backfill': 'lib2',
    'album_release_year_repair': 'lib2',
    # Back on Library v2 (A03): identifies each placeholder track on its own.
    'unknown_artist_fixer': 'lib2',
}

# Exhaustive Library-v2 interoperability contract.  ``JOB_DATA_BASIS`` says
# where a job currently reads; this manifest says what a successful run/fix can
# change and therefore what the native Library-v2 lifecycle must reconcile. It
# deliberately lives next to the registry so adding a job without considering
# Library v2 fails at import time instead of silently shipping another stale
# cache/path/history boundary.
LIBRARY_V2_EFFECTS = frozenset({
    'none',          # operational/cache-only; no music-library state changes
    'observe',       # findings only; subjects still need lib2 identity links
    'metadata',      # artist/album/track catalogue fields or provider ids
    'tags',          # embedded tags / lyrics / ReplayGain / verification tag
    'artwork',       # embedded/sidecar/provider artwork and lib2 art cache
    'path',          # file rename/move
    'new_file',      # a new derivative/imported file may be created
    'delete',        # file or native catalogue row may be removed
    'wanted',        # wishlist/upgrade/monitor projection changes
    'discography',   # provider catalogue expansion/backfill
})

JOB_LIBRARY_V2_EFFECTS: dict[str, frozenset[str]] = {
    'track_number_repair': frozenset({'metadata', 'tags', 'path'}),
    'cache_evictor': frozenset({'none'}),
    'orphan_file_detector': frozenset({'observe', 'path', 'new_file', 'delete'}),
    'dead_file_cleaner': frozenset({'observe', 'delete'}),
    'acoustid_scanner': frozenset({'observe', 'tags', 'metadata'}),
    'missing_cover_art': frozenset({'observe', 'metadata', 'tags', 'artwork'}),
    'missing_lyrics': frozenset({'observe', 'tags'}),
    # Checks the catalogue's MusicBrainz ids; a fix clears a wrong recording
    # id in the catalogue and has Re-tag take it out of (or put the library's
    # release id into) the files. Never moves, deletes or re-indexes a file.
    'mbid_mismatch_detector': frozenset({'observe', 'metadata', 'tags'}),
    # Writes provider ids, artwork and descriptive columns onto lib2
    # rows. Touches no file and changes nothing about what is wanted.
    'native_enrichment_sweep': frozenset({'metadata', 'artwork'}),
    'replaygain_filler': frozenset({'observe', 'tags'}),
    # rewrites the container in place, same path, every tag put back
    'streamed_aac_repair': frozenset({'observe', 'tags'}),
    'empty_folder_cleaner': frozenset({'none'}),
    'metadata_gap_filler': frozenset({'observe', 'metadata', 'tags'}),
    'fake_lossless_detector': frozenset({'observe', 'delete', 'wanted'}),
    'lossy_converter': frozenset({'observe', 'new_file', 'tags'}),
    # reads the stored snapshots; a fix has Re-tag write the library's album
    # tags. a release the library holds as several albums gets #2072's
    # unify tags (the majority's), no join in the library
    'album_tag_consistency': frozenset({'observe', 'metadata', 'tags'}),
    # reads tags, and an approved finding saves them as manual edits. no file is written
    'use_file_tags': frozenset({'observe', 'metadata'}),
    # an approved finding writes one genre into the album and its files (#3217)
    'one_genre': frozenset({'observe', 'metadata', 'tags'}),
    # an approved finding moves the tracks in the library; the files follow
    # through Re-tag and Reorganize
    'compilation_origins': frozenset({'observe', 'metadata', 'tags'}),
    # reads folders and tags; an approved finding moves albums between artist rows
    'artist_merge_review': frozenset({'observe', 'metadata'}),
    # compares stored artist ids with the provider's name; an approved
    # finding clears one id from the catalogue (#2786)
    'provider_id_check': frozenset({'observe', 'metadata'}),
    # compares the catalogue with the stored file tags and its own history; an
    # approved finding heals the catalogue, Re-tag and Reorganize see the files
    'metadata_integrity': frozenset({'observe', 'metadata'}),
    'live_commentary_cleaner': frozenset({'observe', 'delete', 'wanted'}),
    'short_preview_track': frozenset({'observe', 'delete', 'wanted'}),
    'skip_audit_cleanup': frozenset({'none'}),
    'monitored_discography_refresh': frozenset({'discography', 'wanted'}),
    'album_catalogue_backfill': frozenset({'metadata', 'artwork', 'discography', 'wanted'}),
    'album_edition_review': frozenset({'observe', 'metadata', 'wanted'}),
    'misfiled_song_repair': frozenset({'observe', 'metadata', 'tags', 'path', 'wanted'}),
    'album_completeness': frozenset({'metadata', 'artwork', 'discography', 'wanted'}),
    'native_duplicate_detector': frozenset({'observe', 'metadata', 'delete', 'wanted'}),
    'audio_corruption_detector': frozenset({'observe', 'delete', 'wanted'}),
    'monitoring_list_reconcile': frozenset({'wanted'}),
    # Only re-probes and fills already-NULL bitrate/sample_rate/bit_depth/
    # quality_tier columns on existing rows — a catalogue metadata update,
    # nothing file/wanted/artwork related.
    'quality_info_backfill': frozenset({'metadata'}),
    'quality_profile_audit': frozenset({'observe', 'metadata', 'wanted'}),
    'expired_download_cleaner': frozenset({'delete', 'wanted'}),
    # Writes only the missing title/artist/album tags back from the record.
    'untagged_downloads': frozenset({'observe', 'tags'}),
    'library_reorganize': frozenset({'observe', 'path'}),
    # Rewrites artists.genres / albums.genres to the kept (whitelisted) list.
    'genre_cleanup': frozenset({'observe', 'metadata'}),
    'genre_enrichment': frozenset({'observe', 'metadata'}),
    # Re-tags the affected files' embedded artist fields; the DB artist row
    # itself isn't touched by the fix.
    'comma_artist_splitter': frozenset({'observe', 'tags'}),
    # Repoints a stale index row at a file that is already on disk. 'path' is
    # the stored-path change; no file is ever moved, created or deleted.
    'path_drift_reconcile': frozenset({'observe', 'path'}),
    # Full-depth scan refreshes catalogue/artwork; apply writes selected tags.
    'library_retag': frozenset({'observe', 'metadata', 'artwork', 'tags'}),
    # Findings only; the fix is the Re-identify modal, which re-imports the
    # file through the normal pipeline.
    'suspect_album_tag_detector': frozenset({'observe'}),
    # Scan reports candidates; apply stores BPM and writes the selected file tag.
    'bpm_backfill': frozenset({'observe', 'metadata', 'tags'}),
    # Writes a new artist.nfo sidecar next to the music; no audio file or
    # catalogue row changes.
    'artist_nfo_backfill': frozenset({'new_file'}),
    # Asks the original-date fetcher (catalogue) for albums missing it; a fix
    # has Re-tag write ORIGINALDATE / ORIGINALYEAR into the files.
    'album_release_year_repair': frozenset({'observe', 'metadata', 'tags'}),
    # Re-files a track onto its artist/album rows and may correct its tags;
    # the file itself is moved by Library Reorganize.
    'unknown_artist_fixer': frozenset({'observe', 'metadata', 'tags', 'wanted'}),
}

# #2046: what a reviewed and locked album or artist means to each job. Every
# job declares it, the same way it declares its effects above, so a new job
# cannot ship without someone deciding whether a lock stops it.
#   a scope   the job changes that part of an album. a lock on that scope
#             keeps the job away: no finding, no fix.
#   'report'  the job reports damage (a missing or broken file). a locked
#             album is still reported; only a person can run the fix.
#   'none'    the job has no album or artist it could change.
JOB_LOCK_SCOPES = ('tags', 'artwork', 'metadata', 'files', 'match', 'upgrades',
                   'report', 'none')
JOB_LOCK_SCOPE: dict[str, str] = {
    'acoustid_scanner': 'match',
    'album_catalogue_backfill': 'metadata',
    # missing tracks of a reviewed album are still wanted: a lock keeps what
    # is there as it is, it does not stop the album being completed
    'album_completeness': 'none',
    'album_edition_review': 'match',
    'misfiled_song_repair': 'match',
    # the files' original release date tags, through Re-tag
    'album_release_year_repair': 'tags',
    'album_tag_consistency': 'tags',
    # whose albums are whose: a reviewed artist keeps what it holds
    'artist_merge_review': 'match',
    'provider_id_check': 'match',
    'metadata_integrity': 'metadata',
    'artist_nfo_backfill': 'files',
    'audio_corruption_detector': 'report',
    'bpm_backfill': 'tags',
    'cache_evictor': 'none',
    'comma_artist_splitter': 'tags',
    # it moves a reviewed album's songs onto other albums: which release a
    # song is on is what the match scope keeps
    'compilation_origins': 'match',
    'dead_file_cleaner': 'report',
    'empty_folder_cleaner': 'none',
    'expired_download_cleaner': 'none',
    'fake_lossless_detector': 'upgrades',
    'genre_cleanup': 'metadata',
    'genre_enrichment': 'metadata',
    'library_reorganize': 'files',
    'library_retag': 'tags',
    'live_commentary_cleaner': 'files',
    'lossy_converter': 'files',
    # clears a wrong id in the library; the files follow through Re-tag
    'mbid_mismatch_detector': 'metadata',
    'metadata_gap_filler': 'metadata',
    'missing_cover_art': 'artwork',
    'missing_lyrics': 'tags',
    'monitored_discography_refresh': 'none',
    'monitoring_list_reconcile': 'none',
    'native_duplicate_detector': 'files',
    'native_enrichment_sweep': 'metadata',
    'orphan_file_detector': 'none',
    'path_drift_reconcile': 'report',
    # re-measures bitrate and sample rate into the catalogue. nothing a person
    # reviewed changes
    'quality_info_backfill': 'none',
    'quality_profile_audit': 'upgrades',
    'replaygain_filler': 'tags',
    'short_preview_track': 'report',
    'skip_audit_cleanup': 'none',
    'streamed_aac_repair': 'report',
    'suspect_album_tag_detector': 'match',
    # renumbers the library's tracks; the files follow through Re-tag and
    # Reorganize, which ask the lock for tags and files themselves
    'track_number_repair': 'metadata',
    'unknown_artist_fixer': 'match',
    # an approved finding saves metadata the files name. a reviewed album keeps its own
    'use_file_tags': 'metadata',
    'one_genre': 'metadata',
    'untagged_downloads': 'tags',
}
# findings left by jobs that no longer run still have a fix
RETIRED_JOB_LOCK_SCOPE: dict[str, str] = {
    'quality_upgrade_scanner': 'upgrades',
    'quality_upgrade': 'upgrades',
    'quality_upgrade_scan': 'upgrades',
    'discography_backfill': 'none',
    'canonical_version_resolve': 'match',
    'duplicate_detector': 'files',
    'single_album_dedup': 'files',
}


def job_lock_scope(job_id) -> str:
    """The lock scope of a job id, live or retired. A job nobody declared is
    treated as a report: a locked album's findings then need a person."""
    key = str(job_id or '')
    return JOB_LOCK_SCOPE.get(key) or RETIRED_JOB_LOCK_SCOPE.get(key) or 'report'


# Jobs deliberately retired after their function moved to a native Library-v2
# engine (P2 consolidation). Listed explicitly so the worker can prune their
# leftover pending findings deterministically — never inferred from "not in
# registry", which would also hit jobs that merely failed to import.
RETIRED_JOB_IDS = frozenset({
    'quality_upgrade_scanner',
    'quality_upgrade',
    'discography_backfill',
    'duplicate_detector',
    # NOT 'library_reorganize': unlike the other entries here, nothing native
    # regenerates its 'path_mismatch' findings (core.library2.maintenance_sync
    # .sync_repair_change only mirrors lib2 file/path state under this same
    # job_id, it never calls create_finding). Pruning this one on every worker
    # start silently deletes pending admin-review findings with no
    # replacement — see docs/library-overhaul-branch-review-2026-07-19.md A2.
    'single_album_dedup',
    'canonical_version_resolve',
    'lib2_mirror_reconcile',
    'lib2_wishlist_reconcile',
    # Stable P1/P2 identities renamed neutrally at the P3 boundary.
    'lib2_upgrade_scan',
    'lib2_skips_cleanup',
    'lib2_discography_refresh',
    # Retired because `monitoring_list_reconcile` already queued every upgrade
    # candidate on its own hourly pass, whether this job ran or not. Its review
    # half was defeated by exactly that, so there was no configuration in which
    # both jobs made sense at once.
    'quality_upgrade_scan',
})

# Read-only compatibility for saved settings/automation references.  Runtime
# registration and API responses expose only the neutral identities.
JOB_ID_MIGRATIONS = {
    # Stable pre-V2 ids remain accepted by saved automations/API callers.
    # The quality-upgrade lineage has no live successor to migrate INTO:
    # queueing upgrades is not a job any more, it is what the wanted
    # projection does continuously. Their saved configs go inert rather than
    # being folded into an unrelated job's enabled/interval.
    'discography_backfill': 'monitored_discography_refresh',
    'canonical_version_resolve': 'album_edition_review',
    'duplicate_detector': 'native_duplicate_detector',
    # 3.6.1's Single/Album Dedup: the native detector keeps the album's copy
    # over the single's, so this is its successor too (its settings keys,
    # title/artist similarity, are the detector's own)
    'single_album_dedup': 'native_duplicate_detector',
    'lib2_skips_cleanup': 'skip_audit_cleanup',
    'lib2_discography_refresh': 'monitored_discography_refresh',
    # The two transitional jobs return as one neutral, complete invariant
    # repair (pending outbox + Artist/Watchlist + Track/Wishlist).
    'lib2_mirror_reconcile': 'monitoring_list_reconcile',
    'lib2_wishlist_reconcile': 'monitoring_list_reconcile',
}

# These retired jobs produced review findings whose replacement must be
# approved by the user. Keep their pending rows and service them through the
# compatibility fix handlers; only implementation identities with a fully
# regenerating replacement may be pruned at startup.
PRESERVED_RETIRED_FINDING_IDS = frozenset({
    'quality_upgrade_scanner',
    'quality_upgrade',
    # Nothing regenerates a `quality_below_cutoff` finding any more, so the
    # ones already sitting in the queue are the last of their kind. They stay
    # approvable through `_fix_quality_below_cutoff` instead of being pruned
    # out from under a user who was midway through reviewing them.
    'quality_upgrade_scan',
    'discography_backfill',
    'canonical_version_resolve',
    'duplicate_detector',
})

_imports_done = False


def register_job(cls: type[RepairJob]) -> type[RepairJob]:
    """Decorator to register a RepairJob subclass."""
    # Retired modules remain importable during the rollback window and for
    # focused algorithm tests, but importing one must never re-introduce its
    # superseded job identity into the runtime registry.
    if cls.job_id in RETIRED_JOB_IDS:
        return cls
    basis = JOB_DATA_BASIS.get(cls.job_id)
    if basis not in REPAIR_DATA_BASES:
        raise ValueError(f"Repair job {cls.job_id!r} has no valid data-basis declaration")
    effects = JOB_LIBRARY_V2_EFFECTS.get(cls.job_id)
    if not effects or not effects.issubset(LIBRARY_V2_EFFECTS):
        raise ValueError(
            f"Repair job {cls.job_id!r} has no valid Library effects declaration"
        )
    if 'none' in effects and len(effects) != 1:
        raise ValueError(
            f"Repair job {cls.job_id!r} mixes the 'none' Library effect with mutations"
        )
    lock_scope = JOB_LOCK_SCOPE.get(cls.job_id)
    if lock_scope not in JOB_LOCK_SCOPES:
        raise ValueError(
            f"Repair job {cls.job_id!r} does not say what a locked album means to it "
            f"(JOB_LOCK_SCOPE)"
        )
    cls.data_basis = basis
    cls.library_v2_effects = effects
    cls.lock_scope = lock_scope
    JOB_REGISTRY[cls.job_id] = cls
    return cls


def get_all_jobs() -> dict[str, type[RepairJob]]:
    """Return the full job registry. Ensures all job modules are imported."""
    _import_all_jobs()
    return JOB_REGISTRY


_JOB_MODULES = [
    'core.repair_jobs.native_duplicate_detector',
    'core.repair_jobs.album_edition_review',
    'core.repair_jobs.misfiled_song_repair',
    'core.repair_jobs.track_number_repair',
    'core.repair_jobs.cache_evictor',
    'core.repair_jobs.orphan_file_detector',
    'core.repair_jobs.quality_info_backfill',
    'core.repair_jobs.quality_profile_audit',
    'core.repair_jobs.dead_file_cleaner',
    'core.repair_jobs.acoustid_scanner',
    'core.repair_jobs.missing_cover_art',
    'core.repair_jobs.mbid_mismatch_detector',
    'core.repair_jobs.native_enrichment_sweep',
    'core.repair_jobs.missing_lyrics',
    'core.repair_jobs.replaygain_filler',
    'core.repair_jobs.streamed_aac_repair',
    'core.repair_jobs.empty_folder_cleaner',
    'core.repair_jobs.metadata_gap_filler',
    'core.repair_jobs.fake_lossless_detector',
    'core.repair_jobs.lossy_converter',
    'core.repair_jobs.album_tag_consistency',
    'core.repair_jobs.use_file_tags',
    'core.repair_jobs.one_genre',
    'core.repair_jobs.compilation_origins',
    'core.repair_jobs.artist_merge_review',
    'core.repair_jobs.provider_id_check',
    'core.repair_jobs.metadata_integrity',
    'core.repair_jobs.live_commentary_cleaner',
    'core.repair_jobs.short_preview_track',
    'core.repair_jobs.audio_corruption_detector',
    'core.repair_jobs.genre_cleanup',
    'core.repair_jobs.genre_enrichment',
    'core.repair_jobs.comma_artist_splitter',
    'core.repair_jobs.lib2_skips_cleanup',
    'core.repair_jobs.lib2_discography_refresh',
    'core.repair_jobs.album_catalogue_backfill',
    'core.repair_jobs.album_completeness',
    'core.repair_jobs.monitoring_list_reconcile',
    'core.repair_jobs.expired_download_cleaner',
    'core.repair_jobs.library_reorganize',
    'core.repair_jobs.library_retag',
    'core.repair_jobs.path_drift_reconcile',
    'core.repair_jobs.suspect_album_tag',
    'core.repair_jobs.bpm_backfill',
    'core.repair_jobs.artist_nfo_backfill',
    'core.repair_jobs.album_release_year_repair',
    'core.repair_jobs.unknown_artist_recovery',
    'core.repair_jobs.untagged_downloads',
]


def _import_all_jobs():
    """Import all job modules to trigger registration.

    Each module is imported individually so that a failure in one
    does not prevent the others from loading.
    """
    global _imports_done
    if _imports_done:
        return
    _imports_done = True

    for module_name in _JOB_MODULES:
        try:
            importlib.import_module(module_name)
        except Exception as e:
            logger.error("Failed to import job module %s: %s", module_name, e)
