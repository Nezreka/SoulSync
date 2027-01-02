"""Library Maintenance Worker — multi-job background daemon.

Rotates through registered repair jobs (track number repair, AcoustID scanner,
duplicate detection, etc.) based on staleness-priority scheduling. Each job
is independently configurable and can be enabled/disabled by the user.

The worker is deactivated by default — the user must explicitly enable it.
"""

import json
import hashlib
import os
import re
import shutil
import sys
import sqlite3
import threading
import time
import uuid
from collections import deque
from core.acceleration import ratio as sequence_ratio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.metadata_service import (
    get_album_tracks_for_source,
    get_source_priority,
    get_primary_source,
)
from core.library.path_resolver import resolve_library_file_path
from core.library2.duplicate_review import NEEDS_YOU_SQL as _NEEDS_YOU_SQL
from core.repair_fix_kinds import (
    AUTO_FIX_CONFIG_KEY, DESTRUCTIVE as FIX_DESTRUCTIVE, FIX_CHOICES, MUSIC_FIX_NATURE,
    DIRECTION_WORDS as FIX_DIRECTION_WORDS, OPPOSITE_DIRECTIONS as FIX_OPPOSITES,
    IS_A_GUESS_SQL, LEFT_FOR_YOU_SQL, RETAG_ONLY_DIFFERS_SQL,
    auto_fix_on, can_switch as can_switch_auto_fix,
    clean_auto_fix_choices, is_safe_flags, load_auto_fix_choices, music_nature,
    nature_flags,
)
from core.repair_jobs import get_all_jobs
from core.repair_jobs.base import JobContext, JobResult, RepairJob
from core import repair_i18n
from utils.logging_config import get_logger
from utils.log_context import with_job

logger = get_logger("repair_worker")

# dd28-30: how many in-scan mutations may sit unsynced before the Library-v2
# bridge is drained. Small enough that a process death costs at most this many
# rescans/history entries, large enough not to open a connection per file.
_CHANGE_SYNC_BATCH = 25
#: How many flushes a failing change is retried across before it is dropped.
_CHANGE_SYNC_MAX_ATTEMPTS = 3
#: A claim older than this is treated as abandoned (process died mid-fix).
_FIX_CLAIM_TIMEOUT_MINUTES = 30

# repair_job_runs kept per job: the newest RUN_HISTORY_KEEP runs, and every
# run from the last RUN_HISTORY_DAYS days
RUN_HISTORY_KEEP = 100
RUN_HISTORY_DAYS = 30
# what a run said while it ran: its last lines, on the newest runs of each job
RUN_LOG_LINES = 200
RUN_LOG_KEEP = 20

# Consecutive transient LRCLib failures after which a background bulk
# fix stops early instead of grinding through a whole lyrics backlog
# against a service that is refusing (#1879; mirrors the Lyrics Filler
# scan's MAX_CONSECUTIVE_UNKNOWN).
MAX_CONSECUTIVE_LRCLIB_TRANSIENT = 5

_LRCLIB_TRANSIENT_MARKERS = ('rate-limited', 'server error', 'timed out',
                             'Could not reach', 'busy (', 'not available')


def _is_lrclib_transient_error(error) -> bool:
    """True when a fix error is an LRCLib TRANSIENT failure reason (the
    tri-state reasons core.lyrics_client produces: rate-limited / server
    error / timeout / unreachable / busy), as opposed to a definitive
    answer like "no longer available"."""
    if not isinstance(error, str) or 'LRCLib' not in error:
        return False
    return any(marker in error for marker in _LRCLIB_TRANSIENT_MARKERS)


def _is_lrclib_definitive_error(error) -> bool:
    """True when a fix error is a DEFINITIVE LRCLib answer: the service
    responded — the lyrics are absent ("no longer available") or the
    query was permanently rejected — as opposed to a transient failure
    or a purely local error (missing file, write failure), which says
    nothing about LRCLib at all."""
    if not isinstance(error, str):
        return False
    if 'no longer available' in error:
        return True
    return error.startswith('LRCLib') and not _is_lrclib_transient_error(error)

AUDIO_EXTENSIONS = {'.mp3', '.flac', '.ogg', '.opus', '.m4a', '.aac', '.wav', '.wma', '.aiff', '.aif'}

# How long a RESOLVED finding keeps suppressing its own recurrence. See
# RepairWorker._within_recurrence_grace for why the window exists at all.
RESOLVED_RECURRENCE_GRACE_DAYS = 7

# Fixing these MOVES OR DELETES files, or throws away a copy the user may
# still want. Membership is judged by a type's DEFAULT action — the one a
# bulk run takes when nobody chose anything — not by its worst-case action.
# The UI never one-clicks these: they go through the preview + confirm path,
# and "Fix all safe" skips them entirely.
# Finding types whose subject IS a path that is not there. The sweep below runs
# right after the scan that raised them, scoped to that same job, so without this
# exclusion both would be retired the instant they were created and their jobs
# would report "N findings created" over an empty list.
#
#   dead_file    names the missing file of a track that still has a catalogue row
#   empty_folder names a directory that is empty by definition
_ABSENCE_IS_THE_FINDING = frozenset({'dead_file', 'empty_folder'})

# a selection of finding ids as ONE bound parameter. a placeholder per id
# broke past SQLite's variable limit (32766) on a big library, which is how
# many findings a library-wide job can leave
_JSON_IDS = "SELECT value FROM json_each(?)"


def _json_ids(ids) -> str:
    return json.dumps([int(i) for i in ids])


def _retag_difference_flags(settings) -> tuple:
    """the two switches that decide which tag differences are filed as faults"""
    settings = settings if isinstance(settings, dict) else {}
    return (settings.get('flag_genre_differences') is True,
            settings.get('flag_year_differences') is True)


# what a run nobody looks at takes (core/repair_fix_kinds.py says why). see
# RepairWorker._fix_library_retag for the re-tags
_NOT_A_GUESS = f"NOT {IS_A_GUESS_SQL}"
_RETAG_HAS_A_BLANK = f"NOT {RETAG_ONLY_DIFFERS_SQL}"


# #2046: what a bulk fix answers for a finding on something reviewed and locked
LOCKED_FIX_MESSAGE = ('This {what} is locked, so a bulk fix left it alone. '
                      'Fix it from the finding itself, or unlock it.')

# the types whose fix deletes files or moves them to the deleted-files
# folder. what each one does lives in core/repair_fix_kinds.py, the one table
# of what every fix does (#2789)
DESTRUCTIVE_FINDING_TYPES = frozenset(
    t for t, nature in MUSIC_FIX_NATURE.items() if nature == FIX_DESTRUCTIVE)

# Display metadata for every finding type the jobs can emit. The UI used to
# keep its own copy of this (20 types) while the backend had 29 handlers, so
# nine working fixes had no button and two dead-end types had one that could
# never succeed. Served by /api/repair/finding-types; the client copy is now
# only an offline fallback.
#   verb: the button label — say what will HAPPEN, not "Fix"
#   dry_run_capable: the owning job supports a dry-run/preview mode
FINDING_TYPE_META = {
    'dead_file':                {'label': 'Dead Files', 'verb': 'Re-download or remove'},   # it asks which (#2505)
    'library_unreachable':      {'label': 'Unreachable Library', 'verb': 'They are gone',
                                 'confirm': ('Every file that still cannot be reached is marked missing '
                                             'and listed under Dead Files. Cancel if a drive is '
                                             'disconnected.')},
    'orphan_file':              {'label': 'Orphan Files', 'verb': 'Review & Move'},
    'track_number_mismatch':    {'label': 'Track Number Mismatch', 'verb': 'Apply'},
    'missing_cover_art':        {'label': 'Missing Cover Art', 'verb': 'Apply Art'},
    'missing_artist_art':       {'label': 'Missing Artist Photo', 'verb': 'Apply Photo'},
    'missing_lyrics':           {'label': 'Missing Lyrics', 'verb': 'Apply Lyrics'},
    'missing_replaygain':       {'label': 'Missing ReplayGain', 'verb': 'Apply RG'},
    'replaygain_retag':         {'label': 'ReplayGain Retag', 'verb': 'Apply RG'},
    'zero_length_mp4':          {'label': 'Shows 0:00', 'verb': 'Fix length'},
    'untagged_download':        {'label': 'Untagged Downloads', 'verb': 'Write Tags'},
    'empty_folder':             {'label': 'Empty Folders', 'verb': 'Delete Folder'},
    'expired_download':         {'label': 'Expired Downloads', 'verb': 'Delete'},
    'metadata_gap':             {'label': 'Metadata Gaps', 'verb': 'Auto-Fill'},
    'bpm_backfill':             {'label': 'Missing BPM', 'verb': 'Apply BPM'},
    'duplicate_tracks':         {'label': 'Duplicate Tracks', 'verb': 'Keep Best'},
    'native_duplicate_tracks':  {'label': 'Duplicate Tracks', 'verb': 'Keep Best',
                                'confirm': 'Redundant files move to recoverable quarantine; protected copies stay. Weak matches need individual recording confirmation.'},
    'native_duplicate_releases': {'label': 'Duplicate Releases', 'verb': 'Review Merge',
                                  'confirm': 'Merges every pair proven to be one release into the recommended entry. '
                                             'Provider editions and all files stay. The rest stays open for you.'},
    'single_album_redundant':   {'label': 'Redundant Singles', 'verb': 'Remove Single'},
    'mbid_mismatch':            {'label': 'MBID Mismatch', 'verb': 'Apply Tags'},
    'album_mbid_mismatch':      {'label': 'Album MBID Mismatch', 'verb': 'Apply Tags'},
    'album_tag_inconsistency':  {'label': 'Album Tag Drift', 'verb': 'Unify Tags'},
    'artist_merge_made':        {'label': 'Merged Automatically', 'verb': 'Undo Merge',
                                 'confirm': 'The merged artist comes back with its albums, credits and ids, and the two are never merged again.'},
    'artist_merge_doubt':       {'label': 'Same Artist?', 'verb': 'Merge Artists',
                                 'confirm': 'The two become one artist. The merge is recorded and can be undone from Artist Merge Review.'},
    'provider_id_mismatch':     {'label': 'Wrong Provider ID', 'verb': 'Remove ID',
                                 'confirm': 'The id comes off this artist, the same as Unmatch, and goes to the library artist of the provider\'s name when there is one without an id from that provider. Nothing on disk is touched.'},
    'artist_merged_by_mistake': {'label': 'Merged by Mistake', 'verb': 'Split Artists',
                                 'confirm': 'The listed albums move to an artist of the other name. Nothing on disk is touched.'},
    'compilation_track_origin': {'label': 'Compilation Songs', 'verb': 'Move to Original Albums',
                                 'confirm': 'The listed songs are retagged and filed under their original albums. The compilation keeps the rest, or goes if nothing is left.'},
    'file_tags_differ':         {'label': 'File Tags Differ', 'verb': 'Use File Tags',
                                 'confirm': 'The Library takes these values from the files, as manual edits. No file is changed.'},
    'album_genre_differs':      {'label': 'Two Genres', 'verb': 'Use New Genre',
                                 'confirm': 'The Library and every file of the album get the new genre. Undo on the finding puts both back.'},
    'incomplete_album':         {'label': 'Incomplete Albums', 'verb': 'Fill Album'},
    'path_mismatch':            {'label': 'Path Mismatch', 'verb': 'Reorganize'},
    'missing_lossy_copy':       {'label': 'Missing Lossy Copy', 'verb': 'Convert'},
    'unwanted_content':         {'label': 'Unwanted Content', 'verb': 'Remove'},
    'unknown_artist':           {'label': 'Unknown Artist', 'verb': 'Identify'},
    'suspect_album_tag':        {'label': 'Suspect Album Tags', 'verb': 'Re-identify'},
    'acoustid_mismatch':        {'label': 'AcoustID Mismatch', 'verb': 'Re-tag'},
    'quality_upgrade':          {'label': 'Quality Upgrades', 'verb': 'Upgrade'},
    'quality_upgrade_review':   {'label': 'Quality Upgrade Review', 'verb': 'Wishlist & Upgrade'},
    'quality_format_not_targeted': {'label': 'Format Not in Profile', 'verb': 'Leave As-is'},
    'quality_unknown':          {'label': 'Quality Unknown', 'verb': 'Leave As-is'},
    'missing_discography_track':{'label': 'Missing Discography', 'verb': 'Add to Wishlist'},
    'library_retag':            {'label': 'Library Re-tag', 'verb': 'Apply Tags'},
    'short_preview_track':      {'label': 'Preview Clips', 'verb': 'Re-download'},
    'corrupt_audio':            {'label': 'Corrupt Audio', 'verb': 'Re-download',
                                 'confirm': ('The damaged files move to the deleted-files folder, where they '
                                             'can be restored until retention clears them, and the tracks '
                                             'are re-downloaded.')},
    'fake_lossless':            {'label': 'Fake Lossless', 'verb': 'Re-download',
                                 'confirm': ('The transcoded files move to the deleted-files folder, where '
                                             'they can be restored until retention clears them, and the '
                                             'tracks are downloaded again under their quality profile.')},
    'canonical_version':        {'label': 'Canonical Version', 'verb': 'Pin Version'},
    'misfiled_song_repair': {'label': 'Misfiled Song', 'verb': 'Move Song'},
    'wrong_recording': {'label': 'Another Recording', 'verb': 'Put Right'},
    'changed_release_facts': {'label': "Another Release's Facts", 'verb': 'Put Back'},
    'mass_metadata_change': {'label': 'Mass Change', 'verb': 'Take Back'},
    'genre_cleanup':            {'label': 'Genre Cleanup', 'verb': 'Clean Genres'},
    'comma_artist_split':       {'label': 'Combined Artists', 'verb': 'Split Artists'},
    # Emitted, but no handler exists — the UI must show review-only, never a
    # button that can only fail.
    'album_needs_enrichment':   {'label': 'Needs Enrichment', 'verb': None},
    'album_release_year_mismatch': {'label': 'Album Release Year Mismatch', 'verb': 'Fix Release Year'},
}


# Which family each job belongs to, and the order the families are shown in.
#
# Thirty jobs rendered as thirty identical stacked cards is a wall: no order,
# no organisation, and no way to answer "what looks after my files" without
# reading every title. Grouped, the page has a shape.
#
# ONE table on purpose. The alternative — a `category` attribute on each of
# the 29 job classes — spreads the taxonomy across 29 files where nobody can
# see whether it still hangs together. A job missing from here lands in the
# trailing bucket, which is visible rather than silent.
JOB_CATEGORY_ORDER = [
    'Files & storage',
    'Audio quality',
    'Tags & metadata',
    'Artwork & lyrics',
    'Collection gaps',
    'System',
    'Other',
]

JOB_CATEGORY_FALLBACK = 'Other'

JOB_CATEGORIES = {
    # Anything whose fix moves, converts or removes a file on disk.
    'orphan_file_detector': 'Files & storage',
    'dead_file_cleaner': 'Files & storage',
    'empty_folder_cleaner': 'Files & storage',
    'expired_download_cleaner': 'Files & storage',
    'library_reorganize': 'Files & storage',
    'path_drift_reconcile': 'Files & storage',
    'lossy_converter': 'Files & storage',
    'live_commentary_cleaner': 'Files & storage',
    # Is the audio itself what it claims to be, and good enough.
    'audio_corruption_detector': 'Audio quality',
    'fake_lossless_detector': 'Audio quality',
    'acoustid_scanner': 'Audio quality',
    'quality_info_backfill': 'Audio quality',
    'quality_profile_audit': 'Audio quality',
    'short_preview_track': 'Audio quality',
    'replaygain_filler': 'Audio quality',
    'streamed_aac_repair': 'Audio quality',
    # What is written on and about the tracks.
    'untagged_downloads': 'Tags & metadata',
    'track_number_repair': 'Tags & metadata',
    'album_tag_consistency': 'Tags & metadata',
    'use_file_tags': 'Tags & metadata',
    'one_genre': 'Tags & metadata',
    'compilation_origins': 'Tags & metadata',
    'artist_merge_review': 'Tags & metadata',
    'library_retag': 'Tags & metadata',
    'mbid_mismatch_detector': 'Tags & metadata',
    'provider_id_check': 'Tags & metadata',
    'metadata_integrity': 'Tags & metadata',
    'genre_cleanup': 'Tags & metadata',
    'genre_enrichment': 'Tags & metadata',
    'comma_artist_splitter': 'Tags & metadata',
    'suspect_album_tag_detector': 'Tags & metadata',
    'metadata_gap_filler': 'Tags & metadata',
    'native_enrichment_sweep': 'Tags & metadata',
    'unknown_artist_fixer': 'Tags & metadata',
    'bpm_backfill': 'Tags & metadata',
    'artist_nfo_backfill': 'Tags & metadata',
    'album_release_year_repair': 'Tags & metadata',
    'missing_cover_art': 'Artwork & lyrics',
    'missing_lyrics': 'Artwork & lyrics',
    # Filling gaps in what you own, rather than repairing what you have.
    'monitored_discography_refresh': 'Collection gaps',
    'album_catalogue_backfill': 'Collection gaps',
    'album_completeness': 'Collection gaps',
    'album_edition_review': 'Tags & metadata',
    'misfiled_song_repair': 'Tags & metadata',
    'native_duplicate_detector': 'Files & storage',
    'cache_evictor': 'System',
    'skip_audit_cleanup': 'System',
    'monitoring_list_reconcile': 'System',
}


def _findings_library_clause() -> str:
    """The findings of the library the caller has selected (#1199, E-14).

    A finding has no owner of its own, but it names a file, and a file belongs
    to the library whose folder holds it (core.library2.library_roots). A
    finding without a file, or under no known folder, is the shared library's.
    Empty when nothing separates libraries, or the caller looks at all of them.
    """
    try:
        from core.library2.sql_util import ANY_OWNER, ambient_scope
        scope = ambient_scope()
    except Exception:  # noqa: BLE001 - unreadable scope filters nothing
        return ""
    if scope is ANY_OWNER or scope is None:
        return ""
    owner_of = ("(SELECT r.profile_id FROM lib2_library_roots r"
                " WHERE substr(file_path, 1, length(r.prefix)) = r.prefix"
                " ORDER BY length(r.prefix) DESC LIMIT 1)")
    owner = "IS NULL" if scope == "shared" else f"= {int(scope)}"
    by_path = (f"COALESCE({owner_of}, 0) = 0" if scope == "shared"
               else f"{owner_of} = {int(scope)}")
    # album / artist findings name no file (completeness, tag consistency,
    # discography, genres...). they used to count as the shared library's,
    # so a profile with its own library never saw its albums' findings.
    # place them by their lib2 entity: shown where it has a file, or
    # everywhere when it has none yet. the cast is on the finding's id, the
    # catalogue side stays on its index
    entity = "CAST(substr(entity_id, 6) AS INTEGER)"
    live = "COALESCE(ef.file_state,'active') = 'active'"
    files_of = {
        "track": f"FROM lib2_track_files ef WHERE ef.track_id = {entity} AND {live}",
        "album": (f"FROM lib2_tracks et JOIN lib2_track_files ef ON ef.track_id = et.id"
                  f" WHERE et.album_id = {entity} AND {live}"),
        "artist": (f"FROM lib2_albums ea JOIN lib2_tracks et ON et.album_id = ea.id"
                   f" JOIN lib2_track_files ef ON ef.track_id = et.id"
                   f" WHERE ea.primary_artist_id = {entity} AND {live}"),
    }
    by_entity = " ".join(
        f"WHEN '{kind}' THEN (EXISTS (SELECT 1 {sql} AND ef.owner_profile_id {owner})"
        f" OR NOT EXISTS (SELECT 1 {sql}))"
        for kind, sql in files_of.items())
    return (f"(CASE WHEN COALESCE(file_path, '') <> '' THEN {by_path}"
            f" WHEN entity_id LIKE 'lib2:%' THEN (CASE entity_type {by_entity} ELSE "
            f"{'1' if scope == 'shared' else '0'} END)"
            f" ELSE {'1' if scope == 'shared' else '0'} END)")


def _findings_about_clause(kind: str, entity_id: int) -> tuple:
    """The findings about one artist, album or song (its catalogue id): its
    own, those on its songs or albums, and those that name it in their details.

    A list of ids instead of one OR: a big library has 260,000 findings with
    half a GB of details, and an OR reads every one of them. A song's finding
    only names its own song, so of the closed ones just the others are read."""
    i = int(entity_id)
    each = "SELECT id FROM repair_findings WHERE"
    albums = "SELECT album_id FROM lib2_album_artists WHERE artist_id=?" if kind == "artist" else "SELECT ?"
    songs = "SELECT ?" if kind == "track" else f"SELECT id FROM lib2_tracks WHERE album_id IN ({albums})"
    if kind == "artist":
        songs += " UNION SELECT track_id FROM lib2_track_artists WHERE artist_id=?"
    parts = [(f"{each} entity_type=? AND entity_id=?", [kind, f"lib2:{i}"]),
             (f"{each} entity_type='track' AND entity_id IN (SELECT 'lib2:' || id FROM lib2_tracks WHERE id IN ({songs}))",
              [i, i] if kind == "artist" else [i])]
    if kind == "artist":
        parts.append((f"{each} entity_type='album' AND entity_id IN (SELECT 'lib2:' || album_id FROM ({albums}))", [i]))
    parts += [(f"{each} {which} AND instr(details_json, ?) AND EXISTS (SELECT 1 FROM json_each("
               "CASE WHEN json_valid(details_json) THEN details_json ELSE '{}' END,"
               f" '$.library_v2.{kind}_ids') WHERE value=?)", [str(i), i])
              for which in ("status='pending'", "entity_type IN ('artist', 'album', 'file')")]
    return f"id IN ({' UNION '.join(sql for sql, _ in parts)})", [value for _, given in parts for value in given]


def job_category(job_id: str) -> str:
    """The family a job belongs to. Unknown jobs are grouped, not hidden."""
    return JOB_CATEGORIES.get(job_id, JOB_CATEGORY_FALLBACK)


def _album_fill_artist_names_match(expected_artist: str, candidate_artist: str) -> bool:
    """Strict artist gate for Album Completeness auto-fill.

    Auto-fill moves/copies files into an existing album, so artist identity
    must outrank album/title similarity. Use the alias-aware matcher when it
    is available, then fall back to conservative normalized similarity.

    The alias matcher splits only the CANDIDATE side of a combined credit,
    so a duo album artist ("John Lennon & Yoko Ono") never matched its own
    members' solo credits. Split the expected side too and retry each
    member: a track credited to one member of the credited duo is that
    album artist's track.

    Split members match on EXACT normalized equality only, never the
    fuzzy 0.82: a member name is a weaker claim than the full credit,
    so a near-name must not carry it — a duo album wrongly matched to
    a member's solo release must not pass the wrong-release check
    because a member's name is close to the track's artist ("Beyond"
    the band vs "Beyonder"). Exactness cannot help when the names are
    literally identical (a track by an artist actually called
    "Beyond" on an Above & Beyond album reads as the album's own);
    that collision is indistinguishable from a real member credit.
    """
    if _album_fill_artist_names_match_direct(expected_artist, candidate_artist):
        return True
    try:
        from core.matching.artist_aliases import split_artist_credit
        parts = split_artist_credit(expected_artist or '')
    except Exception:
        parts = []
    expected_norm = (expected_artist or '').strip().lower()
    candidate_norm = _album_fill_normalized_name(candidate_artist)
    if not candidate_norm:
        return False
    return any(
        len(part) >= 2 and part.lower() != expected_norm
        and _album_fill_normalized_name(part) == candidate_norm
        for part in parts)


def _album_fill_normalized_name(name: str) -> str:
    """The matching engine's cleaned form of a name, for exact compares."""
    try:
        from core.matching_engine import MusicMatchingEngine
        return MusicMatchingEngine().clean_artist(name or '')
    except Exception:
        return (name or '').strip().lower()


def _album_fill_artist_names_match_direct(expected_artist: str, candidate_artist: str) -> bool:
    """One expected name against one candidate credit (which the alias
    matcher itself splits). See `_album_fill_artist_names_match`."""
    expected = (expected_artist or '').strip()
    candidate = (candidate_artist or '').strip()
    if not expected or not candidate:
        return False

    try:
        from core.matching.artist_aliases import artist_names_match
        matched, score = artist_names_match(expected, candidate, threshold=0.82)
        if matched:
            return True
        if score < 0.82:
            return False
    except Exception as alias_err:
        logger.debug("artist_names_match unavailable, using fallback: %s", alias_err)

    try:
        from core.matching_engine import MusicMatchingEngine
        engine = MusicMatchingEngine()
        expected_norm = engine.clean_artist(expected)
        candidate_norm = engine.clean_artist(candidate)
    except Exception:
        expected_norm = expected.lower()
        candidate_norm = candidate.lower()

    if not expected_norm or not candidate_norm:
        return False
    return expected_norm == candidate_norm or sequence_ratio(expected_norm, candidate_norm) >= 0.82


def _album_fill_target_artist_allows_track(album_artist: str, track_artists: List[str]) -> bool:
    """Return whether a source track can be auto-filled into an album artist.

    Compilation-style album artists are allowed to contain varied track
    artists. Normal albums require at least one source track artist to match
    the target album artist before any local candidate is considered.
    """
    album_artist = (album_artist or '').strip()
    if not album_artist:
        return False

    from core.imports.compilation import is_various_artists_name
    if is_various_artists_name(album_artist) or album_artist.casefold() == 'soundtrack':
        return True

    source_artists = [str(a).strip() for a in (track_artists or []) if str(a or '').strip()]
    if not source_artists:
        return True

    return any(_album_fill_artist_names_match(album_artist, artist) for artist in source_artists)


def _split_acoustid_credit(credit: str) -> List[str]:
    """Split an AcoustID artist credit into individual contributor names.

    Reuses the matching layer's credit splitter so the AcoustID retag
    path tags multi-artist tracks the same way the post-download
    enrichment pipeline does (comma / ampersand / feat. / etc).
    Returns ``[credit]`` for single-artist credits — the writer's
    ``len > 1`` check is what gates whether the multi-value tag gets
    written.
    """
    try:
        from core.matching.artist_aliases import split_artist_credit
        return split_artist_credit(credit)
    except Exception:
        return [credit] if credit else []


def _acoustid_lead_artist(conn, credit: str, credited: List[str]) -> str:
    """The artist an accepted fingerprint files under (#2609).

    The whole credit when the library knows it ("Iron & Wine", a band whose
    name has an ampersand) or when nothing better is known. Otherwise the
    first credited name the library already has ("€URO TRA$H & Almanac" goes
    to €URO TRA$H), so a collaboration never becomes an artist of its own.
    """
    def known(name: str) -> bool:
        if not name:
            return False
        try:
            return conn.execute(
                "SELECT 1 FROM lib2_artists WHERE LOWER(name)=LOWER(?) LIMIT 1",
                (name,)).fetchone() is not None
        except Exception:  # noqa: BLE001 - unknown is the safe answer
            return False

    if len(credited) < 2 or known(credit):
        return credit
    for name in credited:
        if known(name):
            return name
    return credit


def _resolve_file_path(file_path, transfer_folder, download_folder=None,
                       config_manager=None, plex_client=None):
    """Resolve a stored DB path to an actual file on disk.

    Thin wrapper around ``core.library.path_resolver.resolve_library_file_path``
    that preserves the legacy signature used by every caller in this module
    and the repair-job modules. The shared resolver also probes the
    user-configured ``library.music_paths`` and Plex-reported library
    locations — which is what fixes the Album Completeness Auto-Fill
    failure on Docker setups (issue #476). Pre-existing call sites that
    don't pass ``config_manager`` keep the old transfer+download-only
    behavior; sites that pass it in pick up the wider search automatically.
    """
    return resolve_library_file_path(
        file_path,
        transfer_folder=transfer_folder,
        download_folder=download_folder,
        config_manager=config_manager,
        plex_client=plex_client,
    )


def _lib2_id(entity_id) -> Optional[int]:
    """Native Library-v2 finding subjects use ``lib2:<row_id>`` entity ids so
    they can never collide with legacy integer ids. Returns the row id, or
    None for legacy subjects."""
    text = str(entity_id or '')
    if not text.startswith('lib2:'):
        return None
    try:
        value = int(text.split(':', 1)[1])
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


# The finding types whose fix used to have a legacy twin, and so now refuses a
# bare-integer subject (see ``_stale_legacy_subject``);
# ``_prune_stale_legacy_findings`` drops the pending ones so a scan can raise
# them again. Types absent here never grew that fork: either their fix touches
# no catalogue at all, or their subject was never a row id — ``empty_folder``
# names a directory and ``expired_download`` a download.
NATIVE_SUBJECT_FINDING_TYPES = frozenset({
    'acoustid_mismatch',
    'album_release_year_mismatch',
    'bpm_backfill',
    'comma_artist_split',
    'corrupt_audio',
    'dead_file',
    'fake_lossless',
    'metadata_gap',
    'missing_cover_art',
    'genre_cleanup',
    'genre_enrichment',
    'library_retag',
    'path_mismatch',
    'short_preview_track',
    'track_number_mismatch',
    'unknown_artist',
    'unwanted_content',
})


# an album of the review gained or lost an id since the scan: it can never be
# applied as reviewed, so it closes and the next run files it as it is now
_RELEASES_CHANGED = ('These albums changed since the scan, so this review is closed. '
                     'Album Tag Consistency files it again on its next run if it still holds')


def _stale_legacy_subject(entity_id) -> Optional[Dict[str, Any]]:
    """Refuse a finding that names a legacy row, or None to carry on.

    Every job with a catalogue subject emits ``lib2:<id>``; a bare integer is a
    legacy back-reference by contract (T-12). Such a finding can only be one
    persisted *before* its job moved to native subjects — applying it would
    mutate the legacy twin of a track whose real row is in ``lib2_tracks``.
    ``_prune_stale_legacy_findings`` drops these at startup so the next scan can
    raise them again against the right subject; this guard covers the one
    already on screen.

    An **absent** id is not stale here: a finding about a file the catalogue
    does not hold has none, and its own fix says what it can do.
    """
    if not entity_id or _lib2_id(entity_id) is not None:
        return None
    return {
        'success': False,
        'stale_subject': True,
        'error': ('This finding predates the Library and can no longer be '
                  'applied — re-run the job scan to raise it again'),
    }


def _path_mapping_hint(config_manager) -> str:
    try:
        active = config_manager.get_active_media_server()
    except Exception:
        active = None
    if str(active or '').lower() == 'navidrome':
        return (
            'Navidrome may be reporting virtual paths. Enable "Report Real Path" '
            'for the SoulSync player, then run a full database refresh.'
        )
    return 'Check Settings -> Library -> Music Paths so SoulSync can map this path.'


# details that change without the problem changing: a rescan's size and
# bitrate, ids enrichment adds, a provider's art url or a replaygain read.
_VOLATILE_FINDING_KEYS = frozenset({
    'dedup_file', 'provider_ids', 'file_size', 'current_gain', 'outage',
    'found_artwork_url', 'artist_thumb_url', 'found_artist_url',
    '_dedup_fingerprint', '_file_identity',
})


def _stable_finding_payload(details) -> dict:
    """the fields of a finding's details that say what the problem is."""
    return {k: v for k, v in dict(details or {}).items() if k not in _VOLATILE_FINDING_KEYS}


def _acoustid_identity(details, entity_id) -> dict:
    """#2853: an AcoustID mismatch is this file (the path, plus its inode
    added by the caller) holding something other than this expected track.
    what AcoustID answered (the candidate, its score, the similarities) moves
    between lookups and is not a new problem"""
    return {"acoustid_expected_track": str(entity_id or "")}


# finding types whose identity is a few stable facts, not their details
_FINDING_IDENTITY = {
    'acoustid_mismatch': _acoustid_identity,
}



# how many of a type's newest open rows are read for its covers, and how many
# distinct covers the inbox row shows
_GROUP_ART_SAMPLE = 24
_GROUP_ART_SHOWN = 4

def _art_row_id(value) -> Optional[int]:
    """A Library v2 row id out of a finding: 12, '12' or 'lib2:12'."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or '').strip()
    if text.startswith('lib2:'):
        text = text[5:]
    return int(text) if text.isdigit() and int(text) > 0 else None


def _finding_art_refs(item: dict) -> dict:
    """What one finding says about its artwork: the urls it carries, and the
    Library v2 album / track it is about. Only ids the finding marks as
    Library v2 are read; a bare number may be an old library's row."""
    details = item.get('details') if isinstance(item.get('details'), dict) else {}
    validation = details.get('validation') if isinstance(details.get('validation'), dict) else {}
    reference = validation.get('reference') if isinstance(validation.get('reference'), dict) else {}
    native = details.get('library_v2') if isinstance(details.get('library_v2'), dict) else {}
    entity_id = item.get('entity_id')
    prefixed = entity_id if str(entity_id or '').startswith('lib2:') else None
    album_marked = details.get('album_id') if str(details.get('album_id') or '').startswith('lib2:') else None
    return {
        'album_url': details.get('album_thumb_url') or reference.get('thumb_url') or None,
        'artist_url': details.get('artist_thumb_url') or None,
        'found_url': details.get('found_artwork_url') or None,
        'album_id': (_art_row_id(native.get('album_id')) or _art_row_id(validation.get('album_id'))
                     or _art_row_id(details.get('lib2_album_id')) or _art_row_id(album_marked)
                     or (_art_row_id(prefixed) if item.get('entity_type') == 'album' else None)),
        'track_id': (_art_row_id(native.get('track_id')) or _art_row_id(validation.get('track_id'))
                     or (_art_row_id(prefixed) if item.get('entity_type') == 'track' else None)),
        'album': str(details.get('album_title') or details.get('album') or reference.get('album_title') or '').strip(),
        'artist': str(details.get('artist') or details.get('artist_name') or reference.get('artist_name') or '').strip(),
    }


def attach_finding_art(conn, items: List[dict]) -> None:
    """Give each finding the cover and artist picture to show beside it, as
    ``album_thumb_url`` / ``artist_thumb_url`` on the row.

    Most jobs store no picture on a finding. The catalogue has one, so it is
    looked up here: by the finding's Library v2 album or track, then by
    artist and album name. A handful of queries for the page, never one per
    row. A lookup that fails leaves the row without a picture.
    """
    refs = [_finding_art_refs(item) for item in items]

    def _in(query: str, values) -> list:
        values = sorted(set(values))
        rows = []
        for start in range(0, len(values), 500):
            chunk = values[start:start + 500]
            rows += conn.execute(query % ','.join('?' * len(chunk)), chunk).fetchall()
        return rows

    try:
        need_album = [r for r in refs if not r['album_id'] and r['track_id']]
        if need_album:
            album_of = dict(_in("SELECT id, album_id FROM lib2_tracks WHERE id IN (%s)",
                                [r['track_id'] for r in need_album]))
            for r in need_album:
                r['album_id'] = album_of.get(r['track_id'])

        # by name, for a finding that names an album but no Library v2 row
        named = [r for r in refs if not r['album_id'] and r['album'] and r['artist']]
        if named:
            artist_ids: Dict[str, list] = {}
            for artist_id, name in _in("SELECT id, name FROM lib2_artists WHERE name IN (%s)",
                                       [r['artist'] for r in named]):
                artist_ids.setdefault(name, []).append(artist_id)
            by_pair = {}
            wanted = {(r['artist'], r['album']) for r in named}
            name_of = {aid: name for name, ids in artist_ids.items() for aid in ids}
            if name_of:
                for album_id, artist_id, title in _in(
                        "SELECT id, primary_artist_id, title FROM lib2_albums "
                        "WHERE primary_artist_id IN (%s)", list(name_of)):
                    pair = (name_of[artist_id], title)
                    if pair in wanted:
                        by_pair.setdefault(pair, album_id)
            for r in named:
                r['album_id'] = by_pair.get((r['artist'], r['album']))

        albums = {}
        album_ids = [r['album_id'] for r in refs if r['album_id']]
        if album_ids:
            albums = {row[0]: (row[1], row[2]) for row in _in(
                "SELECT id, image_url, primary_artist_id FROM lib2_albums WHERE id IN (%s)", album_ids)}
        artists = {}
        artist_wanted = [albums[r['album_id']][1] for r in refs
                         if not r['artist_url'] and r['album_id'] in albums and albums[r['album_id']][1]]
        if artist_wanted:
            artists = dict(_in("SELECT id, image_url FROM lib2_artists WHERE id IN (%s)", artist_wanted))
    except Exception as e:  # noqa: BLE001 - a picture is not worth the page
        logger.debug("Finding artwork lookup failed: %s", e)
        albums, artists = {}, {}

    for item, r in zip(items, refs, strict=True):
        album_row = albums.get(r['album_id']) if r['album_id'] else None
        album_url = r['album_url'] or (album_row[0] if album_row else None) or r['found_url']
        artist_url = r['artist_url'] or (artists.get(album_row[1]) if album_row else None)
        if album_url:
            item['album_thumb_url'] = album_url
        if artist_url:
            item['artist_thumb_url'] = artist_url


def _retag_preview_rows(details: dict, tags: Optional[dict]) -> Optional[list]:
    """The tags one re-tag finding would change: what the file holds now and
    what the library would write. None when it cannot be worked out."""
    from core.library2 import retag
    rows = []
    stored = details.get('diff')
    if stored:
        # the job compared the file itself and kept both sides. a difference
        # the settings leave alone is shown only if it will be written (#2476)
        quiet = retag.quiet_fields(details)
        diff = [d for d in stored if d.get('changed')
                and ('artist' if d.get('file_key') == 'artists' else d.get('file_key')) not in quiet]
    else:
        validation = details.get('validation') or {}
        reference = validation.get('reference')
        options = retag.scan_finding_options(details)
        if not tags or not reference or not options:
            return None
        diff = [d for d in retag._policy_diff(tags, reference, options) if d.get('changed')]
        if (validation.get('checks') or {}).get('artwork_sidecar') == 'missing':
            rows.append({'key': 'cover_sidecar', 'label': 'Folder cover', 'before': '', 'after': 'cover.jpg'})
    for item in diff:
        key = item.get('file_key') or ''
        if key == 'cover_art':
            rows.append({'key': key, 'label': 'Cover Art',
                         'before': 'embedded' if item.get('file_value') == 'Embedded' else '',
                         'after': 'library cover'})
            continue
        row = {'key': key, 'label': item.get('field') or key,
               'before': item.get('file_value') or '', 'after': item.get('db_value') or ''}
        if item.get('manual'):
            row['manual'] = True
            row['provider_value'] = item.get('provider_value') or ''
        rows.append(row)
    return rows


#: why a re-tag can't write track numbers yet. the Tools page offers
#: Re-identify beside any error that names it, so keep the word in.
RETAG_NEEDS_EDITION = (
    "More than one edition of this release is on record, so the track number can't be "
    "trusted yet. Pick the release this track is from with Re-identify, then apply again."
)

#: the album has no cover and no source offers one. names the way out.
#: the action that lets a bulk run replace tags a file already has. without it
#: a bulk run over the tag scan's findings only fills blank tags
RETAG_REPLACE_ACTION = 'replace_differences'
#: a Library Re-tag finding answered the other way: the Library takes the file's tags (#2794)
USE_FILE_TAGS_ACTION = 'use_file_tags'
#: a Dead File answered with "use the file that's there": the record follows
#: the file on disk, or folds into the live copy of the same song
DEAD_FILE_USE_LIVE_ACTION = 'use_live_file'

RETAG_ONLY_QUIET = (
    "The only differences here are ones your Library Re-tag settings leave alone "
    "(Flag Year or Genre Differences is off), so there's nothing to write."
)
RETAG_DIFFERS_REVIEW = (
    "This file's tags differ from the library's. Fix All only fills blank tags, so this "
    "one waits for you: open it to see both values, then apply or dismiss it."
)

SPLIT_NEEDS_CONFIRMATION = (
    "No provider confirms this split, so Fix all leaves it alone. Check the artists, "
    "then use this finding's own button: Split Artists, One artist or Edit split."
)

RETAG_NO_COVER_FOUND = (
    "No cover art was found for this album on any source. Open the album in the Library "
    "and pick one with Change Cover."
)

RETAG_KEEPS_FILE_COVER = (
    "No source has a cover for this album. The library keeps showing the one in the file."
)

RETAG_COVER_NOT_ASKED = (
    "A cover source did not answer, so nobody knows yet if there is a cover for this album. "
    "Try again later."
)


def attach_finding_locks(conn, items: List[dict]) -> None:
    """#2046: mark each open finding on a reviewed and locked album or artist
    with ``locked``, read live so it follows the lock, not the day the finding
    was filed."""
    try:
        from core.library2 import locks
        from core.repair_jobs import job_lock_scope

        if not locks.lock_map(conn):
            return
        for item in items:
            if item.get('status') != 'pending':
                continue
            held = locks.finding_lock(
                conn, job_lock_scope(item.get('job_id')), item.get('entity_type'),
                item.get('entity_id'), item.get('file_path'), item.get('details'))
            if held:
                item['locked'] = {'entity_type': held[0], 'entity_id': held[1]}
    except Exception as e:
        logger.debug("finding locks not attached: %s", e)


def attach_retag_preview(conn, items: List[dict]) -> None:
    """Give each open re-tag finding ``preview``: every tag Apply Tags would
    change, with the value in the file beside the value the library holds.

    A finding the tag scan files stores only which checks failed. The file's
    own values are in the tag cache, so the two are put side by side here,
    with the same diff the write uses. One query for the page. A row that
    cannot be worked out is left without a preview.
    """
    wanted = [item for item in items
              if item.get('finding_type') == 'library_retag' and item.get('status') == 'pending'
              and isinstance(item.get('details'), dict)]
    if not wanted:
        return
    cached = {}
    file_ids = sorted({int(fid) for item in wanted
                       for fid in [(item['details'].get('validation') or {}).get('file_id')]
                       if fid and not item['details'].get('diff')})
    try:
        from core.library2.validation import _cached_reader_tags
        for start in range(0, len(file_ids), 500):
            chunk = file_ids[start:start + 500]
            for row in conn.execute(
                    f"SELECT id, tags_json FROM lib2_track_files WHERE id IN ({','.join('?' for _ in chunk)})",
                    chunk):
                snapshot = json.loads(row[1] or '{}')
                if snapshot:
                    cached[int(row[0])] = _cached_reader_tags(snapshot)
    except Exception as exc:  # noqa: BLE001 - a preview never fails the list
        logger.debug("re-tag preview: tag cache read failed: %s", exc)
    for item in wanted:
        details = item['details']
        try:
            rows = _retag_preview_rows(
                details, cached.get(int((details.get('validation') or {}).get('file_id') or 0)))
        except Exception as exc:  # noqa: BLE001
            logger.debug("re-tag preview failed for finding %s: %s", item.get('id'), exc)
            rows = None
        if rows is not None:
            item['preview'] = rows


# the worker the app runs, for code outside a job that hands work to one (a
# healer asking Retag / Reorganize to look at what it changed). None until a
# worker exists; tests construct their own.
_ACTIVE_WORKER: Optional["RepairWorker"] = None


def active_repair_worker() -> Optional["RepairWorker"]:
    """the running app's repair worker, or None"""
    return _ACTIVE_WORKER


# the projection writers a healer can hand its changes to: they compare the
# files with the committed catalogue and act by their own settings (findings
# by default, writing only when the user turned that on), manual tags and
# locks included. A healer never writes tags or moves files itself.
PROJECTION_JOBS = {"retag": "library_retag", "reorganize": "library_reorganize"}
# the one job that splits a combined artist; everything else asks it
SPLIT_JOB = "comma_artist_splitter"


def request_artist_split(artist_ids, *, reason: str = "") -> bool:
    """:meth:`RepairWorker.request_split` on the app's worker, for code that
    is not a repair job (enrichment, the import). False without a worker."""
    worker = active_repair_worker()
    return worker.request_split(artist_ids, reason=reason) if worker is not None else False


_PROJECTION_NAMES = {"retag": "Re-tag", "reorganize": "Reorganize"}


def split_projection(config_manager: Any) -> Dict[str, bool]:
    """Split Artists' Request Re-tag / Request Reorganize (both on by
    default). Every heal of a combined artist asks by them: the finding's
    fix and the settle after an import."""
    settings = {}
    if config_manager is not None:
        settings = config_manager.get('repair.jobs.comma_artist_splitter.settings', {}) or {}
    return {"retag": settings.get("request_retag", True) is not False,
            "reorganize": settings.get("request_reorganize", True) is not False}


def _projection_note(projected: dict) -> str:
    """what a heal's projection request did, for the fix's message"""
    files = projected.get("files") or 0
    if not files:
        return ""
    queued = " and ".join(_PROJECTION_NAMES[k] for k in projected.get("queued") or ())
    off = " and ".join(_PROJECTION_NAMES[k] for k in projected.get("off") or ())
    note = f"; {queued} will check {files} file(s)" if queued else ""
    if off:
        one = " and " not in off
        note += (f"; {off} {'is' if one else 'are'} switched off, the files follow once "
                 f"{'it runs' if one else 'they run'}")
    return note


def _merge_scope(existing: Optional[dict], new: Optional[dict], queued: bool) -> Optional[dict]:
    """the scope a queued run takes when it is asked for again before it
    starts. a waiting library-wide run already covers everything; two file
    lists of the same library are one run over both; anything else is the
    newest request, as before"""
    if queued and existing is None:
        return None
    if not new:
        return None
    lists, flags = ("file_paths", "artist_ids"), ("findings_only", "compare_outside")

    def only_lists(scope: dict) -> bool:
        keys = set(scope or ()) - {"library", *flags}
        return bool(keys) and keys <= set(lists)

    if (queued and existing and "file_paths" in existing and "file_paths" in new
            and only_lists(existing) != only_lists(new) and existing.get("library") == new.get("library")):
        # an artist's run lists its files too: one run over them and the
        # others. without the artist, a job reading that would skip the others
        existing, new = ({k: v for k, v in scope.items() if k not in ("artist_id", "artist_name")}
                         for scope in (existing, new))
    if queued and existing and not only_lists(existing) and only_lists(new):
        # a run already waiting over a whole library, or one a user scoped to
        # an artist, is not narrowed by a request: it keeps its own scope
        # (a whole-library run covers the request's files anyway)
        return existing
    if (queued and existing and only_lists(existing) and only_lists(new)
            and existing.get("library") == new.get("library")):
        # files and artists asked for before it starts: one run over all of
        # them, a file scope and an artist request side by side included
        merged = dict(existing)
        merged.update({flag: True for flag in flags if new.get(flag)})
        for key in lists:
            if key in existing or key in new:
                merged[key] = sorted({*existing.get(key, ()), *new.get(key, ())})
        return merged
    return new


def attach_keep_best_needs(items: list) -> None:
    """#2179: an open duplicate finding a bulk Keep Best can't act on by
    itself says so on the row: ``needs_you`` holds why, and why with moving
    playlist entries on (empty there when moving settles it)"""
    from core.library2.duplicate_review import keep_best_blockers
    for item in items:
        if item.get('finding_type') != 'native_duplicate_tracks' or item.get('status') != 'pending':
            continue
        reasons = keep_best_blockers(item.get('details'))
        if reasons:
            item['needs_you'] = {'reasons': reasons,
                                 'with_move': keep_best_blockers(item.get('details'), move=True)}


def _duplicate_fix_action(action) -> tuple:
    """a Keep Best action: 'keep_best' or 'file-<id>', then any of
    ':confirmed' (the same recording, confirmed) and ':move' / ':nomove'
    (#2172: move playlist entries to the kept copy, or not; neither follows
    the job setting). (keeper file id or None, confirmed, move or None)"""
    base, *flags = str(action or '').split(':')
    flags = set(flags)
    if not flags <= {'confirmed', 'move', 'nomove'}:
        raise ValueError('Choose Keep Best or an exact native file from this review')
    confirmed = 'confirmed' in flags or base == 'keep_best_confirmed'
    move = True if 'move' in flags else False if 'nomove' in flags else None
    if base.startswith('file-'):
        return int(base.removeprefix('file-')), confirmed, move
    if base in {'keep_best', 'keep_best_confirmed'}:
        return None, confirmed, move
    raise ValueError('Choose Keep Best or an exact native file from this review')


#: a cover Apply Art can take, in words (#2202)
_COVER_PICK_WORDS = {
    'library': "the library's cover",
    'folder': "the album folder's cover",
    'files': 'the cover inside the audio files',
    'found': 'the found cover',
}



def _is_lock_error(error) -> bool:
    """sqlite says "database is locked" or "database table is locked"."""
    return isinstance(error, sqlite3.OperationalError) and "locked" in str(error).lower()


def _findings_put_back():
    """the file -> finding map reads the pending count only now and then;
    a finding put back to pending must be seen at once"""
    try:
        from core.library2.validation import forget_pending_count
        forget_pending_count()
    except Exception:  # noqa: BLE001, S110 - the map counts again within 30 s anyway
        pass


#: one release repair at a time: a job ending on the side lane asks for one
#: while the worker's own idle pass may be at it
_REHOME_TURN = threading.Lock()


def _finding_album(details):
    """the library album a finding's file belongs to, or None"""
    album = (details.get('library_v2') or {}).get('album_id')
    try:
        return int(album) if album is not None else None
    except (TypeError, ValueError):
        return None


def _heard_same_artist(details):
    try:
        return float(details.get('artist_similarity') or 0) >= 0.9
    except (TypeError, ValueError):
        return False


class RepairWorker:
    """Multi-job background maintenance worker.

    Rotates through enabled repair jobs using staleness-priority scheduling.
    Deactivated by default — user must enable via the management modal.
    """

    #: a job's end waits for the release repair: an idle pass at it gives way
    _rehome_wanted = False

    def __init__(self, database, transfer_folder: str = None):
        self.db = database
        self.transfer_folder = transfer_folder or './Transfer'

        # Worker state
        self.running = False
        self.enabled = False  # Master toggle (replaces 'paused')
        # a library scan or a playlist sync holding the worker quiet
        # (core/background_pause). in memory only: pause() saves the master
        # toggle to config, and a restart mid-hold left repair switched off
        self._held = False
        self.should_stop = False
        self._stop_event = threading.Event()
        # Per-job cancel: stopping ONE running job without tearing down the whole
        # worker. Set by stop_current_job(), cleared at the start of each _run_job,
        # and OR'd into the job's check_stop() so its scan loop unwinds (issue #970).
        self._cancel_current_job = threading.Event()
        self.thread = None

        # Current job being executed
        self._current_job_id = None
        self._current_job_name = None
        self._current_progress = {'scanned': 0, 'total': 0, 'percent': 0}

        # Aggregate stats for the current scan cycle
        self.stats = {
            'scanned': 0,
            'repaired': 0,
            'skipped': 0,
            'errors': 0,
            'pending': 0,
        }

        # Job instances (instantiated once)
        self._jobs: Dict[str, RepairJob] = {}

        # Per-batch folder queues (for post-download scanning)
        self._batch_folders: Dict[str, set] = {}
        self._batch_folders_lock = threading.Lock()

        # Forced job queue (for "Run Now" button — processed by main loop)
        self._force_run_queue: List[str] = []
        # job id -> runs in a row that failed on a locked database
        self._lock_retries: Dict[str, int] = {}
        # passes cut by the end of their turn: {job_id: (monotonic time to go
        # on from, the pass's AlbumChanges or None)}
        self._unfinished: Dict[str, Tuple[float, Any]] = {}
        self._unfinished_loaded = False
        # {job id: {release pair: finding ids}} while a job runs
        self._release_pairs: Optional[Dict[str, Dict[str, list]]] = None
        self._force_run_lock = threading.Lock()
        # the jobs that can run next to the others (core/repair_side_lane)
        self._side_lane = None
        # Optional per-run scope for user-triggered runs (job_id -> scope dict,
        # e.g. {'artist_name': ...}); consumed by _run_job, never persisted.
        self._force_run_scopes: Dict[str, dict] = {}
        # queued runs whose safe fixes are applied once the scan ends (#2761:
        # an automation's "apply safe fixes after the scan")
        self._fix_safe_after: set = set()
        # queued runs another job asked for (request_projection /
        # request_split): they wait out the maintenance pause and are no
        # manual runs. A Run Now click on the same job makes it one again.
        self._background_runs: set = set()
        # queued by an automation timer, not by a person: a long pass kept
        # waiting goes before these (_overdue_pass_first)
        self._scheduled_runs: set = set()
        # the runs that were queued when an overdue pass ended its turn: all of
        # them go before the next overdue pass (_overdue_pass_first)
        self._queue_owed: set = set()

        # Automation-engine emit hook (set by web_server to engine.emit).
        # Fire-and-forget: repair events power the 'Maintenance Finding
        # Raised' / 'Maintenance Scan Done' music triggers, same as the
        # video repair worker's publish() bridge. None = no engine, no-op.
        self._event_emit = None

        # Background bulk fix ("Fix All" at library scale runs on its own
        # thread so the HTTP request that starts it returns immediately)
        self._bulk_fix_thread = None
        self._bulk_fix_lock = threading.Lock()
        self._bulk_fix_stop_event = threading.Event()
        self._bulk_fix_state: Dict[str, Any] = {'running': False}

        # Config manager (set externally after init)
        self._config_manager = None

        # Rich progress callbacks (set by web_server.py)
        self._on_job_start = None    # (job_id, display_name) -> None
        self._on_job_progress = None # (job_id, **kwargs) -> None
        self._on_job_finish = None   # (job_id, status, result) -> None

        # Lazy client accessors
        self._itunes_client = None
        self._mb_client = None
        self._acoustid_client = None
        self._metadata_cache = None

        # Metadata enhancement callback (injected from web_server.py)
        self._enhance_file_metadata = None

        logger.info("Repair worker initialized (transfer_folder=%s)", self.transfer_folder)

    # ------------------------------------------------------------------
    # Config manager
    # ------------------------------------------------------------------
    def register_progress_callbacks(self, on_start, on_progress, on_finish):
        """Register callbacks for rich per-job progress reporting.

        Args:
            on_start: (job_id, display_name) called when a job begins
            on_progress: (job_id, **kwargs) called for incremental updates
            on_finish: (job_id, status, result) called when a job ends
        """
        self._on_job_start = on_start
        self._on_job_progress = on_progress
        self._on_job_finish = on_finish

    def set_config_manager(self, config_manager):
        """Set the config manager for persisting job settings."""
        self._config_manager = config_manager
        # Load master enabled state
        if config_manager:
            self.enabled = config_manager.get('repair.master_enabled', True)
            self._migrate_legacy_job_configs(config_manager)

    @staticmethod
    def _merge_migrated_configs(configs: List[dict], existing: Optional[dict],
                                *, force_review: bool = False) -> dict:
        """Merge old job configs without silently weakening automation.

        Activation is the union of the old jobs, the shortest positive
        interval wins, and settings merge in the caller's stable priority
        order. Explicit fields already stored under the new id always win.
        """
        valid = [dict(cfg) for cfg in configs if isinstance(cfg, dict)]
        current = dict(existing) if isinstance(existing, dict) else {}
        merged: dict = {}
        if valid:
            merged['enabled'] = any(bool(cfg.get('enabled', False)) for cfg in valid)
            intervals = []
            for cfg in valid:
                try:
                    value = float(cfg.get('interval_hours'))
                    if value > 0:
                        intervals.append(value)
                except (TypeError, ValueError):
                    pass
            if intervals:
                shortest = min(intervals)
                merged['interval_hours'] = int(shortest) if shortest.is_integer() else shortest
        settings: dict = {}
        for cfg in valid:
            if isinstance(cfg.get('settings'), dict):
                settings.update(cfg['settings'])
        if isinstance(current.get('settings'), dict):
            settings.update(current['settings'])
        if force_review and 'mode' not in (current.get('settings') or {}):
            settings['mode'] = 'review'
        if settings:
            merged['settings'] = settings
        for key in ('enabled', 'interval_hours'):
            if key in current:
                merged[key] = current[key]
        return merged

    def _migrate_legacy_job_configs(self, config_manager) -> None:
        """Migrate stable pre-V2 repair identities once, without deleting them."""
        # The quality-upgrade lineage (quality_upgrade → quality_upgrade_scanner
        # → quality_upgrade_scan) ends here: queueing an upgrade is not a job
        # any more, it is what the wanted projection does continuously. There
        # is nothing to migrate those saved configs INTO, and folding them into
        # an unrelated job would let a long-disabled quality scanner switch it
        # off. They are left in place, inert.
        disc_old = config_manager.get('repair.jobs.discography_backfill', None)
        disc_new = config_manager.get('repair.jobs.monitored_discography_refresh', None)
        if isinstance(disc_old, dict):
            # The old job was review-first. Preserve that contract explicitly;
            # the native job's review mode creates album-level findings and
            # only materializes/wishlists after approval.
            merged = self._merge_migrated_configs(
                [disc_old], disc_new, force_review=True)
            settings = merged.setdefault('settings', {})
            settings.setdefault('migration_source', 'discography_backfill')
            # the old job walked every library artist, not only the watchlist.
            # its per-run limit, owned-tracks floor and release filters carry
            # over under the same keys
            settings.setdefault('artists', 'library')
            config_manager.set('repair.jobs.monitored_discography_refresh', merged)

        # P3 implementation-prefix renames are lossless one-to-one copies.
        from core.repair_jobs import JOB_ID_MIGRATIONS
        for old_id, new_id in JOB_ID_MIGRATIONS.items():
            if old_id == 'discography_backfill':
                continue
            old_cfg = config_manager.get(f'repair.jobs.{old_id}', None)
            new_cfg = config_manager.get(f'repair.jobs.{new_id}', None)
            if new_cfg is None and isinstance(old_cfg, dict):
                config_manager.set(f'repair.jobs.{new_id}', old_cfg)

        # Two retired jobs share one successor. The copy above takes the first
        # one's config; a second retired job that was switched ON still has to
        # switch the successor on, once, without touching its settings (a
        # Single/Album Dedup user must not end up with no dedup at all). The
        # marker keeps a later "off" from being undone on the next start.
        for old_id, new_id in JOB_ID_MIGRATIONS.items():
            old_cfg = config_manager.get(f'repair.jobs.{old_id}', None)
            if not isinstance(old_cfg, dict) or not old_cfg.get('enabled'):
                continue
            marker = f'repair.job_migrations.{old_id}_enabled_carried_to'
            if config_manager.get(marker, None):
                continue
            new_cfg = config_manager.get(f'repair.jobs.{new_id}', None)
            if isinstance(new_cfg, dict) and not new_cfg.get('enabled'):
                config_manager.set(f'repair.jobs.{new_id}', {**new_cfg, 'enabled': True})
                self._enable_successor_schedule(new_id, None)
                logger.info("Repair job %s was on at 3.6.1: its successor %s is switched on",
                            old_id, new_id)
            config_manager.set(marker, new_id)

        # 3.6.1's weekly Quality Check flagged every library track below its
        # profile, wishlisted or not. Library v2's review of exactly that is
        # quality_profile_audit, and it ships off: someone who had the check
        # on lost it with no notice. switch the audit on once for them, with
        # their interval. only ever on: a scanner that was off changes nothing.
        marker = 'repair.job_migrations.quality_check_carried_to_audit'
        if not config_manager.get(marker, None):
            for old_id in ('quality_upgrade_scanner', 'quality_upgrade_scan', 'quality_upgrade'):
                old_cfg = config_manager.get(f'repair.jobs.{old_id}', None)
                if isinstance(old_cfg, dict) and old_cfg.get('enabled'):
                    audit = config_manager.get('repair.jobs.quality_profile_audit', None)
                    audit = dict(audit) if isinstance(audit, dict) else {}
                    if not audit.get('enabled'):
                        audit['enabled'] = True
                        if old_cfg.get('interval_hours') and not audit.get('interval_hours'):
                            audit['interval_hours'] = old_cfg['interval_hours']
                        config_manager.set('repair.jobs.quality_profile_audit', audit)
                        self._enable_successor_schedule('quality_profile_audit',
                                                        old_cfg.get('interval_hours'))
                        logger.info("Quality Check (%s) was on at 3.6.1: Quality Profile "
                                    "Audit is switched on in its place", old_id)
                    break
            config_manager.set(marker, 'quality_profile_audit')

    def _enable_successor_schedule(self, job_id, interval_hours):
        """Switch on the successor's system schedule row, not only its config.

        The rows are seeded before this migration runs, from the config as it
        was (off). Config alone never scheduled anything (the worker is
        drain-only), and the next start's toggle reconcile read the off row as
        the newer intent and switched the config back off: a weekly Quality
        Check user still got no review. The engine attaches later in startup,
        so the row is scheduled from the next start on."""
        try:
            import json as _json
            from core.automation.migrate_repair_jobs import _find_system_automation
            auto = _find_system_automation(self.db, 1, job_id)
            if not auto:
                return
            changes = {"enabled": 1}
            try:
                hours = float(interval_hours) if interval_hours else None
            except (TypeError, ValueError):
                hours = None
            if hours and hours > 0:
                changes["trigger_config"] = _json.dumps({"interval": hours, "unit": "hours"})
            self.db.update_automation(auto["id"], **changes)
            engine = getattr(self, "_automation_engine", None)
            if engine is not None:
                engine.schedule_automation(auto["id"])
        except Exception as exc:  # noqa: BLE001 - the config switch already happened
            logger.debug("successor schedule for %s not switched on: %s", job_id, exc)

    def set_metadata_enhancer(self, enhance_fn):
        """Inject the metadata enhancement function from web_server.py.

        This is _enhance_file_metadata(file_path, context, artist, album_info)
        which handles full tag writing, source ID embedding, cover art, etc.
        """
        self._enhance_file_metadata = enhance_fn

    # ------------------------------------------------------------------
    # Lazy client accessors
    # ------------------------------------------------------------------
    @property
    def spotify_client(self):
        try:
            from core.metadata_service import get_client_for_source
            return get_client_for_source('spotify')
        except Exception as e:
            logger.error("Failed to resolve shared Spotify client: %s", e)
            return None

    @property
    def itunes_client(self):
        if self._itunes_client is None:
            try:
                from core.metadata_service import get_primary_client
                self._itunes_client = get_primary_client()
            except Exception as e:
                logger.error("Failed to initialize fallback metadata client: %s", e)
        return self._itunes_client

    @property
    def mb_client(self):
        if self._mb_client is None:
            try:
                from core.musicbrainz_client import MusicBrainzClient
                self._mb_client = MusicBrainzClient()
            except Exception as e:
                logger.error("Failed to initialize MusicBrainzClient: %s", e)
        return self._mb_client

    @property
    def acoustid_client(self):
        if self._acoustid_client is None:
            try:
                from core.acoustid_client import AcoustIDClient
                self._acoustid_client = AcoustIDClient()
            except Exception as e:
                logger.error("Failed to initialize AcoustIDClient: %s", e)
        return self._acoustid_client

    def refresh_acoustid_config(self):
        """Refresh AcoustID client configuration after settings update."""
        if self._acoustid_client is not None:
            try:
                self._acoustid_client.refresh_config()
            except Exception as e:
                logger.debug("Failed to refresh AcoustID client config: %s", e)

    @property
    def metadata_cache(self):
        if self._metadata_cache is None:
            try:
                from core.metadata.cache import get_metadata_cache
                self._metadata_cache = get_metadata_cache()
            except Exception as e:
                logger.error("Failed to get metadata cache: %s", e)
        return self._metadata_cache

    # ------------------------------------------------------------------
    # Job registry
    # ------------------------------------------------------------------
    def _ensure_jobs_loaded(self):
        """Load job instances from the registry."""
        if self._jobs:
            return
        registry = get_all_jobs()
        for job_id, job_cls in registry.items():
            try:
                self._jobs[job_id] = job_cls()
            except Exception as e:
                logger.error("Failed to instantiate job %s: %s", job_id, e)

    # at most this many automatic re-downloads after one run: a bad threshold
    # or a broken fingerprint service shows up as a handful, not a library
    CLEAR_REDOWNLOADS_PER_RUN = 25
    # one that failed is first in line again, and would keep the others from
    # ever getting a turn: it waits for a person, and is tried again after this
    CLEAR_RETRY_AFTER_S = 7 * 86400

    def _redownload_clear_cases(self, job_id: str) -> int:
        """With the AcoustID job's "Auto Redownload Clear" on, re-download the
        pending findings that are clearly another song by the same artist, by
        today's thresholds (the wrong file goes to the deleted-files folder,
        as the Re-download button does). Off by default. Never raises."""
        try:
            settings = self.get_job_config(job_id).get('settings') or {}
            if not settings.get('auto_redownload_clear'):
                return 0
            from core.repair_jobs.acoustid_scanner import clear_rule_from, is_clear_case
            rule = clear_rule_from(settings)
            conn = self.db._get_connection()
            try:
                rows = conn.execute(
                    "SELECT id, details_json, file_path FROM repair_findings WHERE job_id=?"
                    " AND finding_type='acoustid_mismatch' AND status='pending' ORDER BY id",
                    (job_id,)).fetchall()
            finally:
                conn.close()
            picked = []
            parsed = []
            for fid, raw, finding_path in (tuple(r) for r in rows):
                try:
                    d = json.loads(raw or '{}')
                except (TypeError, ValueError):
                    continue
                d['_finding_path'] = finding_path
                parsed.append((fid, d))
            # several songs of one album each heard as another song of the
            # same artist is the album's fingerprints being off in AcoustID
            # (a live album filed a track over), not wrong files: the
            # re-download was heard the same way and quarantined
            same_artist_by_album: dict = {}
            for _fid, d in parsed:
                album = _finding_album(d)
                if album is not None and _heard_same_artist(d):
                    same_artist_by_album[album] = same_artist_by_album.get(album, 0) + 1
            for fid, d in parsed:
                album = _finding_album(d)
                if album is not None and same_artist_by_album.get(album, 0) >= 2:
                    continue
                if is_clear_case(rule, fingerprint=d.get('fingerprint_score'),
                                 title_sim=d.get('title_similarity'),
                                 artist_sim=d.get('artist_similarity'),
                                 ambiguous=bool(d.get('ambiguous')),
                                 force_imported=bool(d.get('force_imported')),
                                 expected_title=d.get('expected_title') or '',
                                 heard_title=d.get('acoustid_title') or '',
                                 expected_artist=d.get('expected_artist') or '',
                                 heard_artist=d.get('acoustid_artist') or ''):
                    picked.append((fid, d))
            # the cap is per day, not per run: a pass is many 45 min turns
            log_key = f'repair.jobs.{job_id}.auto_redownload_log'
            now = time.time()
            done_today = [t for t in (self._config_manager.get(log_key, []) or [])
                          if isinstance(t, (int, float)) and now - t < 86400] \
                if self._config_manager else []
            allowance = max(self.CLEAR_REDOWNLOADS_PER_RUN - len(done_today), 0)
            failed_key = f'repair.jobs.{job_id}.auto_redownload_failed'
            failed = {str(k): t for k, t in dict(
                (self._config_manager.get(failed_key, {}) if self._config_manager else {}) or {}).items()
                if isinstance(t, (int, float)) and now - t < self.CLEAR_RETRY_AFTER_S}
            picked = [(fid, d) for fid, d in picked if str(fid) not in failed]
            from core.repair_jobs.base import is_hand_tagged_path
            # strict here: a hand-tag list that cannot be read stops the step
            # (the except below) rather than counting as "nothing hand-tagged"
            hand_tagged = self._hand_tag_keys_strict() if picked else set()
            fixed = refused = 0
            for fid, d in picked:
                if self.should_stop or fixed >= allowance:
                    break
                why = self._clear_case_stale(d, hand_tagged, is_hand_tagged_path)
                if why:
                    logger.info("AcoustID auto re-download: finding %s left for you: %s", fid, why)
                    continue
                # the attempt counts against the day, done or not: a fix that
                # removed the file and then failed still removed it
                done_today.append(now)
                if self._config_manager:
                    self._config_manager.set(log_key, done_today)
                original = self._clear_case_original_path(d)
                outcome = self.fix_finding(fid, fix_action='redownload')
                if outcome.get('success'):
                    fixed += 1
                    logger.info('AcoustID auto re-download: "%s" by %s was "%s" (finding %s)',
                                d.get('expected_title'), d.get('expected_artist'),
                                d.get('acoustid_title'), fid)
                    self._watch_clear_redownload(fid, d, original)
                elif outcome.get('locked') or outcome.get('skipped_by_design'):
                    # a locked album, or a fix that says it is a person's: nothing
                    # was touched, so the day keeps its turn and the next one goes
                    refused += 1
                    done_today.pop()
                    if self._config_manager:
                        self._config_manager.set(log_key, done_today)
                else:
                    failed[str(fid)] = now
                    if self._config_manager:
                        self._config_manager.set(failed_key, failed)
                    logger.warning("AcoustID auto re-download of finding %s failed: %s "
                                   "(the rest wait for the next run)", fid, outcome.get('error'))
                    break
            if refused:
                logger.info("AcoustID auto re-download: %d clear findings are locked or need you", refused)
            if fixed >= allowance and len(picked) > fixed:
                logger.info("AcoustID auto re-download: daily limit of %d reached, the other clear "
                            "findings wait", self.CLEAR_REDOWNLOADS_PER_RUN)
            return fixed
        except Exception as exc:  # noqa: BLE001 - the findings stay for a person
            logger.warning("AcoustID auto re-download skipped: %s", exc, exc_info=True)
            return 0

    def _clear_case_original_path(self, details) -> str:
        """the file on disk the re-download is about to move, as the
        deleted-files folder will record it"""
        path = details.get('_finding_path') or ''
        if not path or os.path.isfile(path):
            return path
        try:
            from core.library2.paths import resolve_lib2_path
            return resolve_lib2_path(path, config_manager=self._config_manager) or path
        except Exception:  # noqa: BLE001
            return path

    def _watch_clear_redownload(self, finding_id, details, original_path) -> None:
        """write the re-download down: if the new download is heard as the
        same other song, the original comes back (acoustid_redownload_watch)"""
        try:
            from core.repair_jobs import acoustid_redownload_watch
            track_id = (details.get('library_v2') or {}).get('track_id')
            try:
                track_id = int(track_id) if track_id is not None else None
            except (TypeError, ValueError):
                track_id = None
            transfer = getattr(self, 'transfer_folder', '') or ''
            conn = self.db._get_connection()
            try:
                acoustid_redownload_watch.record(
                    conn, finding_id=int(finding_id), track_id=track_id,
                    expected_title=details.get('expected_title') or '',
                    expected_artist=details.get('expected_artist') or '',
                    heard_title=details.get('acoustid_title') or '',
                    original_path=original_path or '', transfer_folder=transfer)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - the re-download itself went through
            logger.warning("AcoustID auto re-download of finding %s not watched: %s",
                           finding_id, exc)

    def _clear_case_stale(self, details, hand_tagged, is_hand_tagged_path):
        """why a clear finding must wait for a person now, or '' when the
        file is still the one the scan judged and nobody vouched for it"""
        file_id = ((details.get('library_v2') or {}).get('file_id')
                   or (details.get('dedup_file') or {}).get('id'))
        if not file_id:
            return 'no file id on the finding'
        conn = self.db._get_connection()
        try:
            row = conn.execute(
                "SELECT path, size, COALESCE(file_state,'active'), COALESCE(verification_status,'')"
                " FROM lib2_track_files WHERE id=?", (int(file_id),)).fetchone()
        finally:
            conn.close()
        if row is None:
            return 'the file row is gone'
        path, size, state, verified = tuple(row)
        if state != 'active':
            return f'the file is {state}'
        if verified in ('human_verified', 'force_imported'):
            return f'the file is {verified}'
        if is_hand_tagged_path(path, hand_tagged):
            return 'the file is hand-tagged'
        seen = details.get('dedup_file') or {}
        if seen.get('size') and size and int(seen['size']) != int(size):
            return 'the file changed since the scan'
        # the file the fix removes is the finding's path: it must be the very
        # file of the row (paths can be written for different mounts), on
        # disk, at the size the scan read
        from core.library2.paths import resolve_lib2_path
        on_disk = resolve_lib2_path(details.get('_finding_path') or '', config_manager=self._config_manager)
        of_row = resolve_lib2_path(path or '', config_manager=self._config_manager)
        if not on_disk or not of_row or os.path.realpath(on_disk) != os.path.realpath(of_row):
            return 'the finding and the library no longer point at the same file'
        if seen.get('size') and os.path.getsize(on_disk) != int(seen['size']):
            return 'the file on disk changed since the scan'
        if is_hand_tagged_path(on_disk, hand_tagged):
            return 'the file is hand-tagged'
        return ''

    def _hand_tag_keys_strict(self) -> set:
        """the hand-tagged path keys, raising when they cannot be read (a
        missing table is an install without hand tags): a list nobody could
        read isn't an empty one, and this decides about removing files"""
        conn = self.db._get_connection()
        try:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                                " AND name='manual_metadata_files'").fetchone():
                return set()
            return {row[0] for row in conn.execute("SELECT path_key FROM manual_metadata_files")}
        finally:
            conn.close()

    def get_job_config(self, job_id: str) -> dict:
        """Get the full config for a specific job."""
        self._ensure_jobs_loaded()
        job = self._jobs.get(job_id)
        if not job:
            return {}

        defaults = {
            'enabled': job.default_enabled,
            'interval_hours': job.default_interval_hours,
            'settings': job.default_settings.copy(),
        }

        if self._config_manager:
            cfg = self._config_manager.get(f'repair.jobs.{job_id}', {})
            if isinstance(cfg, dict):
                defaults['enabled'] = cfg.get('enabled', defaults['enabled'])
                defaults['interval_hours'] = cfg.get('interval_hours', defaults['interval_hours'])
                if 'settings' in cfg and isinstance(cfg['settings'], dict):
                    defaults['settings'].update(cfg['settings'])
                    if job_id == 'library_retag':
                        from core.library2.retag import retag_options
                        try:
                            policy = retag_options(cfg['settings'])
                            defaults['settings'].update({key: policy[key] for key in job.default_settings})
                        except ValueError:
                            pass  # Keep invalid settings visible; the scan reports the error.
        for key in getattr(job, 'retired_settings', ()) or ():
            defaults['settings'].pop(key, None)

        return defaults

    def stop_current_job(self, job_id: str) -> dict:
        """Stop a running or queued job without touching the rest of the worker.

        A RUNNING job's next ``context.check_stop()`` returns True (jobs poll this
        in their scan loops), so it unwinds and records its partial result. A job
        that is only QUEUED (Run Now not yet picked up) is dropped from the queue.
        Returns ``{stopped, was_running, dequeued}`` so the caller can report back.
        """
        was_running = False
        dequeued = False
        if self._current_job_id == job_id:
            self._cancel_current_job.set()
            was_running = True
            logger.info("Stop requested for running job %s", job_id)
        lane = getattr(self, '_side_lane', None)
        if lane is not None and lane._current_job_id == job_id:
            lane._cancel_current_job.set()
            was_running = True
            logger.info("Stop requested for running job %s", job_id)
        with self._force_run_lock:
            if job_id in self._force_run_queue:
                self._force_run_queue = [j for j in self._force_run_queue if j != job_id]
                dequeued = True
                logger.info("Removed queued job %s from the run queue", job_id)
        return {'stopped': was_running or dequeued, 'was_running': was_running, 'dequeued': dequeued}

    def set_job_enabled(self, job_id: str, enabled: bool, bridge: bool = True):
        """Enable or disable a specific job. bridge=False when the automation
        row was the one flipped and already holds the new state."""
        if self._config_manager:
            self._config_manager.set(f'repair.jobs.{job_id}.enabled', enabled)
        # #1289 item 12: bridge to the system automation row so the engine's
        # scheduler honors the toggle. The row's enabled flag is the source of
        # truth for scheduling; the legacy config remains for the worker's
        # respect_enabled check on manual/Run Now paths.
        if bridge:
            try:
                from core.automation.migrate_repair_jobs import set_system_job_enabled
                set_system_job_enabled(self.db, getattr(self, '_automation_engine', None),
                                       job_id, enabled)
            except Exception as e:
                logger.debug("Could not bridge job toggle to automation for %s: %s", job_id, e)
        # Turning a job OFF must also stop it if it's mid-run — otherwise the toggle
        # only affects the NEXT scheduled run and the current scan keeps going (#970).
        if not enabled:
            self.stop_current_job(job_id)

    def set_job_settings(self, job_id: str, interval_hours: int = None, settings: dict = None):
        """Update job interval and/or settings."""
        if not self._config_manager:
            return
        if interval_hours is not None:
            self._config_manager.set(f'repair.jobs.{job_id}.interval_hours', interval_hours)
        if settings is not None:
            if not isinstance(settings, dict):
                settings = {}
            current = self._config_manager.get(f'repair.jobs.{job_id}.settings', {})
            flags_before = _retag_difference_flags(current) if job_id == 'library_retag' else None
            if isinstance(current, dict):
                current.update(settings)
            else:
                current = settings
            # a retired legacy switch the save left out: the user answered
            # with the switch the page shows, and the stale value must not
            # override it (see RepairJob.retired_settings)
            self._ensure_jobs_loaded()
            job = self._jobs.get(job_id)
            for key in getattr(job, 'retired_settings', ()) or ():
                if key not in settings:
                    current.pop(key, None)
            if job_id == 'genre_enrichment':
                defaults = self._jobs.get(job_id).default_settings if self._jobs.get(job_id) else {
                    'max_genres': 5, 'include_artists': True, 'include_albums': True, 'allow_live_calls': False}
                value = current.get('max_genres')
                current['max_genres'] = value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 20 else defaults['max_genres']
                for key in ('include_artists', 'include_albums', 'allow_live_calls'):
                    if not isinstance(current.get(key), bool): current[key] = defaults[key]
            self._config_manager.set(f'repair.jobs.{job_id}.settings', current)
            if flags_before is not None and _retag_difference_flags(current) != flags_before:
                self._recheck_retag_findings()

    def _recheck_retag_findings(self) -> None:
        """Which differences count as faults just changed: re-check the open
        tag findings against it now, from the cached tags, off the request.

        Turning one off closes what it had filed. Turning one on files
        nothing by itself: that takes the next read of each file.
        """
        def run():
            try:
                from core.library2.validation import settle_scan_findings
                stats = settle_scan_findings(self.db, self._config_manager,
                                             should_stop=lambda: self.should_stop)
                logger.info("tag findings re-checked after a re-tag setting change: %s", stats)
            except Exception as exc:  # noqa: BLE001 - the next start runs the same pass
                logger.warning("tag findings not re-checked after a setting change: %s", exc)
        threading.Thread(target=run, daemon=True, name='retag-findings-recheck').start()

    def get_all_job_info(self) -> List[dict]:
        """Get info for all jobs (for API response).

        Includes ``pending_findings_count`` per job so the job-card
        badge can show CURRENT pending state instead of the
        ``last_run.findings_created`` historical scan count. Without
        this, a scan that creates 372 findings + a subsequent bulk-
        fix that resolves all of them leaves the badge displaying
        "372 findings" while the Findings tab Pending filter shows 0
        — confusing UX flagged on the Library Maintenance page.
        """
        self._ensure_jobs_loaded()

        # Single query → per-job pending count dict. O(1) lookup per
        # job instead of N round trips.
        pending_by_job = self._get_pending_count_by_job()

        # #1289 item 12: single scan of system automations for all jobs
        # (not N+1). Maps job_id -> (automation_id, interval_hours, next_run).
        auto_by_job = self._get_system_automations_by_job()

        jobs_info = []
        running = {lane._current_job_id for lane in self._running_now()}
        for job_id, job in self._jobs.items():
            config = self.get_job_config(job_id)
            last_run = self._get_last_run(job_id)

            # Prefer the automation's schedule; fall back to legacy config
            # if the migration hasn't run yet.
            auto = auto_by_job.get(job_id)
            if auto:
                interval_hours = auto["interval_hours"]
                automation_id = auto["automation_id"]
                next_run = auto["next_run"]
            else:
                interval_hours = config['interval_hours']
                automation_id = None
                next_run = None
                if last_run and config['enabled']:
                    last_dt = datetime.fromisoformat(last_run['finished_at']) if last_run.get('finished_at') else None
                    if last_dt:
                        next_dt = last_dt + timedelta(hours=config['interval_hours'])
                        next_run = next_dt.isoformat()

            jobs_info.append({
                'job_id': job_id,
                # the person-read text follows the request's language; the ids
                # and the stored values stay raw (core/repair_i18n.py)
                'display_name': repair_i18n.job_name(job_id, job),
                'description': repair_i18n.job_description(job_id, job),
                'help_text': repair_i18n.job_help(job_id, job),
                'icon': job.icon,
                'library_v2_effects': sorted(job.library_v2_effects),
                # The family this job is filed under. Served rather than
                # guessed client-side, so a new job cannot quietly acquire a
                # different grouping in the UI than it has here.
                'category': job_category(job_id),
                'auto_fix': job.auto_fix,
                'enabled': config['enabled'],
                'interval_hours': interval_hours,
                'settings': repair_i18n.localized_settings(config['settings']),
                'default_settings': repair_i18n.localized_settings(job.default_settings.copy()),
                # Per-setting choice lists so the UI can render a dropdown
                # instead of a free-text box (e.g. canonical source_selection).
                'setting_options': dict(getattr(job, 'setting_options', {}) or {}),
                # Whether this job MOVES or REWRITES real library files when it
                # runs live (dry_run off). The UI shows its strongest dry-run
                # warning on exactly these jobs — finding-only jobs get a
                # lighter note.
                'writes_library_files': bool(getattr(job, 'writes_library_files', False)),
                # can it run on one artist, album or song (run_job_now)
                'supports_file_scope': bool(getattr(job, 'supports_file_scope', False)),
                'last_run': last_run,
                'next_run': next_run,
                'is_running': job_id in running,
                'pending_findings_count': pending_by_job.get(job_id, 0),
                # #1289 item 12: the system automation row driving this job's
                # schedule (if the migration has run). The Tools UI edits the
                # automation's trigger instead of the legacy interval_hours.
                'automation_id': automation_id,
            })
        return jobs_info

    def _get_system_automations_by_job(self) -> dict:
        """Single scan of system automations, keyed by job_id.

        Returns {job_id: {'automation_id': int, 'interval_hours': float,
        'next_run': str|None}}. Used by get_all_job_info to avoid N+1 queries.
        the scan itself is shared with the video side (system_job_schedules).
        """
        try:
            from core.automation.migrate_repair_jobs import system_job_schedules
        except Exception as e:
            logger.debug("Could not scan system automations: %s", e)
            return {}
        return system_job_schedules(self.db, "run_repair_job", 1)

    def _get_pending_count_by_job(self) -> dict:
        """Return ``{job_id: pending_count}`` for every job that has
        any pending findings. Single SQL aggregation."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                SELECT job_id, COUNT(*) FROM repair_findings
                WHERE status = 'pending'
                GROUP BY job_id
            """)
            return {row[0]: row[1] for row in cursor.fetchall()}
        except Exception as e:
            logger.debug("Error counting pending findings per job: %s", e)
            return {}
        finally:
            if conn:
                conn.close()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self):
        global _ACTIVE_WORKER
        if self.running:
            logger.warning("Repair worker already running")
            return
        # the app's worker is the one that runs; one a job or a test builds
        # for a fix never takes requests from the rest of the process
        _ACTIVE_WORKER = self
        self._prune_retired_job_findings()
        self._prune_stale_legacy_findings()
        self.running = True
        self.should_stop = False
        self._stop_event.clear()
        # Before the loop picks anything: close out runs a previous process
        # left mid-scan, or their NULL finished_at reads as "never run".
        self._heal_stuck_runs()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        from core.repair_side_lane import SideLane
        self._side_lane = SideLane(self)
        self._side_lane.start()
        logger.info("Repair worker started")

    def _prune_retired_job_findings(self):
        """Drop pending findings of explicitly retired jobs (their function
        moved to a native Library-v2 engine; the native scan regenerates
        anything still relevant). Resolved/dismissed history is kept."""
        try:
            from core.repair_jobs import (
                PRESERVED_RETIRED_FINDING_IDS,
                RETIRED_JOB_IDS,
            )
            prune_ids = RETIRED_JOB_IDS - PRESERVED_RETIRED_FINDING_IDS
            if not prune_ids:
                return
            conn = self.db._get_connection()
            try:
                from core.library2.review_migration import preserve_legacy_reviews
                preserve_legacy_reviews(conn)
                marks = ','.join('?' for _ in prune_ids)
                cursor = conn.execute(
                    f"DELETE FROM repair_findings WHERE status = 'pending' "
                    f"AND job_id IN ({marks})",
                    tuple(sorted(prune_ids)),
                )
                if cursor.rowcount:
                    logger.info("Pruned %d pending findings of retired jobs",
                                cursor.rowcount)
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.debug("Retired-findings prune skipped: %s", e)

    @staticmethod
    def _has_legacy_subject(conn, where: str, types: tuple) -> bool:
        """whether any pending finding names a legacy row, asked of the index
        on the subject. by type and status it read every pending finding, a
        million of them, and the whole startup stood behind it for minutes"""
        kinds = [None]
        while True:
            row = conn.execute("SELECT MIN(entity_type) FROM repair_findings WHERE entity_type > ?",
                               (kinds[-1] or '',)).fetchone()
            if row[0] is None:
                break
            kinds.append(row[0])
        kinds.append('')
        # 'lib2;' is the first text after everything that starts with 'lib2:'
        return any(
            conn.execute(
                f"SELECT 1 FROM repair_findings INDEXED BY idx_rf_entity "
                f"WHERE entity_type IS ? AND {span} AND {where} LIMIT 1", (kind, *types)).fetchone()
            for kind in kinds
            for span in ("entity_id > '' AND entity_id < 'lib2:'", "entity_id >= 'lib2;'"))

    def _prune_stale_legacy_findings(self):
        """Drop pending findings that name a legacy row instead of a lib2 one.

        These predate their job's move to native subjects. The fix handlers
        refuse them (``_stale_legacy_subject``), so left alone they would sit in
        the list forever with a button that cannot work. The next scan raises
        the same problem against the right subject; resolved/dismissed history
        is kept, exactly as for retired jobs.
        """
        try:
            conn = self.db._get_connection()
            try:
                marks = ','.join('?' for _ in NATIVE_SUBJECT_FINDING_TYPES)
                legacy_subject = (
                    f"status = 'pending' AND finding_type IN ({marks}) "
                    f"AND entity_id IS NOT NULL AND entity_id <> '' "
                    f"AND entity_id NOT LIKE 'lib2:%'")
                # Track Number Repair's old folder scan named files, not
                # tracks; its findings wrote tags and renamed files itself.
                # The healer raises them again against the track
                file_subject = ("status = 'pending' AND finding_type = 'track_number_mismatch' "
                                "AND COALESCE(entity_id, '') = ''")
                types = tuple(sorted(NATIVE_SUBJECT_FINDING_TYPES))
                pruned = 0
                # look with a plain read first: a DELETE takes the write lock
                # before it searches, and on a large findings table that search
                # ran at every startup with the lock held (79 s once, behind the
                # startup writers) to delete nothing
                for where, params, held in (
                        (legacy_subject, types, self._has_legacy_subject(conn, legacy_subject, types)),
                        (file_subject, (), conn.execute(
                            f"SELECT 1 FROM repair_findings WHERE {file_subject} LIMIT 1").fetchone())):
                    if not held:
                        continue
                    pruned += conn.execute(f"DELETE FROM repair_findings WHERE {where}",
                                           params).rowcount
                if pruned:
                    logger.info(
                        "Pruned %d pending findings whose subject predates "
                        "the Library upgrade", pruned)
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.debug("Stale-subject findings prune skipped: %s", e)

    def stop(self):
        if not self.running:
            return
        logger.info("Stopping repair worker...")
        self.should_stop = True
        self.running = False
        self._stop_event.set()
        self._bulk_fix_stop_event.set()  # halt a background Fix All too
        if self.thread:
            self.thread.join(timeout=2)
        lane = getattr(self, '_side_lane', None)
        if lane is not None and lane.thread:
            lane.thread.join(timeout=2)
        logger.info("Repair worker stopped")

    def runs_beside(self, job_id: str) -> bool:
        """whether this job runs in the side lane, with the settings it has"""
        job = self._jobs.get(job_id)
        try:
            return bool(job and job.runs_beside((self.get_job_config(job_id) or {}).get('settings') or {}))
        except Exception as exc:  # noqa: BLE001 - one at a time, as ever
            logger.debug("side lane check for %s skipped: %s", job_id, exc)
            return False

    def _mine(self, job_id: str) -> bool:
        """whether this lane runs the job"""
        return getattr(self, '_side_lane', None) is None or not self.runs_beside(job_id)

    def _take_queued(self) -> Optional[tuple]:
        """``(job id, background, scope)`` of this lane's next queued run"""
        with self._force_run_lock:
            # a run another job asked for waits while maintenance
            # is paused; a Run Now click does not
            for job_id in list(self._force_run_queue):
                background = job_id in self._background_runs
                if (background and not self.enabled) or not self._mine(job_id):
                    continue
                self._force_run_queue.remove(job_id)
                self._background_runs.discard(job_id)
                getattr(self, '_scheduled_runs', set()).discard(job_id)
                getattr(self, '_queue_owed', set()).discard(job_id)
                return job_id, background, self._force_run_scopes.pop(job_id, None)
        return None

    def _sync_master(self) -> bool:
        """the switch the automation engine gates scheduled jobs on, which is
        also the automations page's music toggle. the tools page showed its
        own saved copy, so flipping it on in automations left tools saying
        "disabled" while jobs ran (#2113). read it from where it lives."""
        try:
            raw = self.db.get_metadata('automation_master_music_enabled')
        except Exception as e:  # noqa: BLE001 - keep the last known state
            logger.debug("Could not read the automations master: %s", e)
            raw = None
        if raw is not None and str(raw).strip() != '':
            self.enabled = str(raw).strip().lower() in ('1', 'true', 'yes', 'on')
        return self.enabled

    def toggle(self) -> bool:
        """Toggle master enabled state. Returns new state."""
        self.set_enabled(not self._sync_master())
        logger.info("Repair worker %s", "enabled" if self.enabled else "disabled")
        return self.enabled

    def set_enabled(self, enabled: bool):
        """Set master enabled state."""
        self.enabled = enabled
        if self._config_manager:
            self._config_manager.set('repair.master_enabled', enabled)
        # #1289 item 12: bridge to the automation engine's metadata so
        # pause()/resume() (which call this) keep stopping scheduled jobs.
        try:
            self.db.set_metadata('automation_master_music_enabled',
                                 '1' if enabled else '0')
        except Exception as e:
            logger.debug("Could not bridge master toggle to engine metadata: %s", e)

    def hold_for_foreground(self):
        """Start no job and pause the running one at its next batch, without
        touching the saved master toggle. Applies to Run Now jobs too: the
        quality backfill is queued that way and probed 300k files through a
        sync."""
        self._held = True

    def release_foreground(self):
        self._held = False

    # Backward compatibility
    def pause(self):
        self.set_enabled(False)

    def resume(self):
        self.set_enabled(True)

    @property
    def paused(self):
        return not self.enabled

    @paused.setter
    def paused(self, value):
        self.enabled = not value

    # ------------------------------------------------------------------
    # Current item (backward compat for WebSocket tooltip)
    # ------------------------------------------------------------------
    @property
    def current_item(self):
        for lane in self._running_now():
            return {
                'type': 'job',
                'name': repair_i18n.job_name(lane._current_job_id,
                                            self._jobs.get(lane._current_job_id),
                                            fallback=lane._current_job_name or lane._current_job_id),
                'job_id': lane._current_job_id,
            }
        return None

    def _running_now(self) -> list:
        """the lanes with a job running, the main one first"""
        return [lane for lane in (self, getattr(self, '_side_lane', None))
                if lane is not None and lane._current_job_id]

    @current_item.setter
    def current_item(self, value):
        # Backward compat — ignore direct sets
        pass

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------
    def get_stats(self) -> Dict[str, Any]:
        self._sync_master()
        is_actually_running = self.running and (self.thread is not None and self.thread.is_alive())
        is_idle = (
            is_actually_running
            and self.enabled
            and not self._running_now()
        )

        # Get pending findings count
        findings_pending = self._get_findings_count('pending')

        result = {
            'enabled': self.enabled,
            'running': is_actually_running and self.enabled,
            'paused': not self.enabled,  # backward compat
            'idle': is_idle,
            'current_item': self.current_item,
            'current_job': None,
            'findings_pending': findings_pending,
            'stats': self.stats.copy(),
            'progress': self._get_progress(),
        }

        jobs: List[Dict[str, Any]] = [{
            'job_id': lane._current_job_id,
            'display_name': repair_i18n.job_name(
                lane._current_job_id, self._jobs.get(lane._current_job_id),
                fallback=lane._current_job_name),
            'progress': lane._current_progress.copy(),
            'started_at': getattr(lane, '_current_job_started', None),
        } for lane in self._running_now()]
        # every running job; current_job is the first, for whoever shows one
        result['running_jobs'] = jobs
        if jobs:
            result['current_job'] = jobs[0]
            job_progress: Dict[str, Any] = jobs[0]['progress']
            # Include per-job progress in the overall progress for tooltip display
            if job_progress.get('total', 0) > 0:
                result['progress']['current_job'] = {
                    'scanned': job_progress.get('scanned', 0),
                    'total': job_progress.get('total', 0),
                    'percent': job_progress.get('percent', 0),
                }

        return result

    def _get_progress(self) -> Dict[str, Any]:
        total = self.stats['scanned'] + self.stats['pending']
        percent = round(self.stats['scanned'] / total * 100) if total > 0 else 0
        return {
            'tracks': {
                'total': total,
                'checked': self.stats['scanned'],
                'repaired': self.stats['repaired'],
                'ok': self.stats['scanned'] - self.stats['repaired'] - self.stats['skipped'] - self.stats['errors'],
                'skipped': self.stats['skipped'],
                'percent': percent,
            }
        }

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def _run(self):
        # #1289 item 12: the worker no longer picks jobs by staleness —
        # scheduling lives in the automation engine now. This loop is a pure
        # executor: it drains the force-run queue (Run Now clicks + automation
        # triggers) and sleeps otherwise.
        logger.info("Repair worker thread started")
        self._ensure_jobs_loaded()

        while not self._stop_event.is_set():
            try:
                # a scan or a sync holds the worker quiet; queued jobs wait
                if self._held:
                    if self._sleep_or_stop(1):
                        break
                    continue

                # a long pass kept waiting an hour goes before the scheduled
                # runs: the hourly ones (catalogue backfill, wishlist
                # reconcile) take 15-40 min each with musicbrainz shedding
                # load, so the queue was never empty and the passes never
                # got a turn (3+ hours)
                if self._overdue_pass_first():
                    if self._sleep_or_stop(2):
                        break
                    continue

                # Check force-run queue even when disabled (user explicitly requested)
                queued = self._take_queued()
                if queued:
                    forced_job, background, run_scope = queued
                    self._run_job(forced_job, forced=True, background=background,
                                  run_scope=run_scope)
                    with self._force_run_lock:
                        fix_safe = forced_job in self._fix_safe_after
                        self._fix_safe_after.discard(forced_job)
                    if fix_safe:
                        self._apply_safe_after_scan(forced_job)
                    if self._sleep_or_stop(2):
                        break
                    continue

                # Nothing queued — sleep until the next check or a wakeup.
                # Automation timers queue jobs via run_job_now(); there is no
                # staleness picker anymore.
                self._current_job_id = None
                self._current_job_name = None
                # idle: heal newly observed track-lead split releases before
                # filling blank tags or draining follow-up projection runs
                self._maybe_rehome_releases()
                # idle: fill the blank tags the open tag findings point at,
                # a small batch every few minutes (core/library2/tag_fill)
                self._maybe_fill_tags()
                self._maybe_queue_findings_followups()
                if self._maybe_continue_pass():
                    continue
                if self._sleep_or_stop(5):
                    break

            except Exception as e:
                logger.error("Error in repair worker loop: %s", e, exc_info=True)
                self._current_job_id = None
                self._current_job_name = None
                if self._sleep_or_stop(30):
                    break

        logger.info("Repair worker thread finished")

    @staticmethod
    def _written_by(job_id: str, run_id: Optional[int]):
        """what this run changes in the catalogue has its name on it"""
        from core.library2.field_history import written_by
        return written_by(f'repair:{job_id}', f'repair:{run_id}' if run_id else None)

    @with_job("repair", lambda self, job_id, *a, **k: job_id)
    def _run_job(self, job_id: str, forced: bool = False, background: bool = False,
                 run_scope: Optional[dict] = None):
        """Execute a single job and record the run.

        When forced=True, the user explicitly triggered this via "Run Now" —
        the job runs even if the master worker is paused, and wait_if_paused()
        does not block.
        """
        job = self._jobs.get(job_id)
        if not job:
            return

        logger.info("Starting job: %s (%s)", job.display_name, job_id)

        self._current_job_id = job_id
        self._current_job_name = job.display_name
        # the tasks view reads how long this run has gone (core/tasks.py)
        self._current_job_started = time.time()
        self._current_progress = {'scanned': 0, 'total': 0, 'percent': 0}
        self._cancel_current_job.clear()   # fresh per run — a prior stop must not leak here

        # Re-read transfer path — prefer config_manager (same source as web_server)
        if self._config_manager:
            raw = self._config_manager.get('soulseek.transfer_path', './Transfer')
        else:
            raw = self._get_transfer_path_from_db()
        self.transfer_folder = self._resolve_path(raw)

        # Notify rich progress system
        if self._on_job_start:
            try:
                self._on_job_start(job_id, job.display_name)
            except Exception as e:
                logger.debug("on_job_start callback failed: %s", e)

        # Record job start
        run_id = self._record_job_start(job_id)

        # Build report_progress callback for this job
        said: deque = deque(maxlen=RUN_LOG_LINES)

        def _report_progress(**kwargs):
            if kwargs.get('log_line'):
                said.append(str(kwargs['log_line'])[:500])
            if self._on_job_progress:
                try:
                    self._on_job_progress(job_id, **kwargs)
                except Exception as e:
                    logger.debug("on_job_progress callback failed: %s", e)

        # Build context
        reported_changes: List[dict] = []
        seen_changes: set = set()
        sync_errors = [0]

        def _flush_reported_changes():
            """Push buffered in-scan mutations into the Library-v2 bridge.

            dd28-30: this used to run ONCE, after the whole scan. A large
            auto-fix run (e.g. track numbers with dry_run False) had already
            committed its file mutations and DB writes, so a process death
            before the end lost the rescan, tag-cache/artwork invalidation and
            history for the entire run — with no record that anything was
            pending. ``fix_finding`` (the single-fix path) always got this
            right. Flushing in batches bounds the loss to the current batch.
            """
            if not reported_changes:
                return
            batch = list(reported_changes)
            reported_changes.clear()
            from core.library2.maintenance_sync import sync_repair_change

            for change in batch:
                dedup_key = (
                    change.get('finding_type'), change.get('action'),
                    change.get('entity_type'), str(change.get('entity_id')),
                    str(change.get('file_path')),
                )
                if dedup_key in seen_changes:
                    continue
                # The try/except is INSIDE the loop on purpose. Wrapping the
                # whole loop meant one transient failure -- `database is
                # locked` being the obvious one -- aborted every remaining
                # change in the batch. Their files had already been mutated on
                # disk, but nothing rescanned them, invalidated their artwork
                # or wrote their history, the buffer was already cleared so
                # there was no retry anchor, and the run reported exactly ONE
                # error for all of them.
                try:
                    sync_repair_change(
                        self.db,
                        self._config_manager,
                        job_id=job_id,
                        finding_type=change.get('finding_type'),
                        action=change.get('action') or 'auto_fixed',
                        entity_type=change.get('entity_type'),
                        entity_id=change.get('entity_id'),
                        file_path=change.get('file_path'),
                        details=change.get('details'),
                        result=change.get('result'),
                    )
                except Exception as e:
                    logger.error(
                        "Library post-job sync failed for %s (%s %s): %s",
                        job_id, change.get('finding_type'),
                        change.get('entity_id'), e, exc_info=True,
                    )
                    sync_errors[0] += 1
                    # Hand it back so the next flush retries it -- not marked
                    # seen, so the retry is not deduped away. Bounded, because
                    # a permanently broken change would otherwise be retried
                    # (and logged with a traceback) on every later flush.
                    attempts = int(change.get('_sync_attempts') or 0) + 1
                    if attempts < _CHANGE_SYNC_MAX_ATTEMPTS:
                        change['_sync_attempts'] = attempts
                        reported_changes.append(change)
                    else:
                        seen_changes.add(dedup_key)
                    continue
                seen_changes.add(dedup_key)

        def _report_change(**change):
            """Collect successful in-scan mutations for the post-job bridge.

            Jobs report only after their own file/DB write succeeded, so the
            buffer can be drained mid-scan without writing into a job's own
            open transaction.
            """
            if isinstance(change, dict):
                reported_changes.append(dict(change))
                if len(reported_changes) >= _CHANGE_SYNC_BATCH:
                    _flush_reported_changes()

        context = JobContext(
            db=self.db,
            transfer_folder=self.transfer_folder,
            config_manager=self._config_manager,
            scope=run_scope,
            manual=bool(forced) and not background,
            spotify_client=self.spotify_client,
            itunes_client=self.itunes_client,
            mb_client=self.mb_client,
            acoustid_client=self.acoustid_client,
            metadata_cache=self.metadata_cache,
            create_finding=self._create_finding,
            should_stop=lambda: self.should_stop or self._cancel_current_job.is_set(),
            stop_event=self._stop_event,
            is_paused=((lambda: self._held) if forced and not background
                       else (lambda: not self.enabled or self._held)),
            # update_progress feeds the Tools page; report_progress feeds
            # the notification centre's card. They were two separate calls a
            # job had to remember to make BOTH of, and three jobs only ever
            # made the first — so Library Re-tag showed a live count on one
            # screen and a bar frozen at 0% on the other (#1231). Reporting
            # one now feeds the other, so a job cannot tell them different
            # stories and a new job gets a working bar for free.
            update_progress=lambda scanned, total: self._update_progress(
                scanned, total, report=_report_progress),
            report_progress=_report_progress,
            report_change=_report_change,
            outage_services=tuple(getattr(job, 'outage_services', ()) or ()),
        )
        # a whole-library run of a job that judges albums from their rows
        # reads only the albums changed since its last run, with a whole pass
        # every full_pass_days (30): hours less per run on a big library
        try:
            from core.library2.album_changes import changes_for_run
            kept = None
            if not any(k != 'library' for k in (run_scope or {})):
                kept = self._unfinished.pop(job_id, (0.0, None))[1]
            if kept is not None and time.monotonic() - kept.created < self.KEEP_PASS_SECONDS:
                context.album_changes = kept.left()
            else:
                context.album_changes = changes_for_run(
                    self.db, self._config_manager, job_id, run_scope)
            if context.album_changes is not None and getattr(job, 'runs_in_slices', False):
                context.slice_ends = time.monotonic() + self.SLICE_SECONDS
        except Exception as exc:  # noqa: BLE001 - a whole pass, as before
            logger.warning("change check for %s skipped: %s", job_id, exc)
            context.album_changes = None
        # a job that finds its own work again on every run (it only picks
        # what is still missing) can take turns without an album memory
        if (context.slice_ends is None and getattr(job, 'resumes_by_itself', False)
                and not any(k != 'library' for k in (run_scope or {}))):
            context.slice_ends = time.monotonic() + self.SLICE_SECONDS
        if context.album_changes is not None:
            _report_progress(phase=('Whole library' if context.album_changes.full else
                                    f'Changed albums only: {context.album_changes.album_count}'
                                    f' of {context.album_changes.total_albums}'),
                             log_line=context.album_changes.reason, log_type='info')

        start_time = time.time()
        result = JobResult()
        run_status = 'completed'
        run_error = None

        # The dialog Boulder promised on Discord, enforced where it protects
        # every caller (UI, automations, Run Now alike): a job that moves or
        # rewrites library files may not run LIVE against a library this
        # process cannot see. Dry runs still work — findings are reviewable.
        if getattr(job, 'writes_library_files', False) and self._job_runs_live(job):
            ok, detail = self.library_visibility_preflight()
            if not ok:
                logger.error("%s refused to run live: %s", job.display_name, detail)
                _report_progress(phase='Refused — library not visible',
                                 log_line=detail, log_type='error')
                result.errors += 1
                run_status = 'failed'
                run_error = detail[:500]

        try:
            if run_status != 'failed':
                # E-14: a run started by hand covers the library it was started
                # in (the API puts it on the scope); a scheduled run covers
                # every library -- explicitly, because the request-less default
                # would be the shared one only.
                from core.library_scope import library_scope
                from core.library2 import locks
                # #2046: a job is automation however it was started, and it
                # says its name so a locked album can show what was kept away
                with library_scope((run_scope or {}).get('library')), \
                        self._written_by(job_id, run_id), \
                        locks.automation(), \
                        locks.doing(job.display_name, scope=getattr(job, 'lock_scope', None)):
                    self._release_pairs = {}
                    result = job.scan(context)
        except Exception as e:
            logger.error("Job %s failed: %s", job_id, e, exc_info=True)
            result.errors += 1
            run_status = 'failed'
            run_error = f"{type(e).__name__}: {e}"[:500]
            self._requeue_after_lock(job_id, e, context, run_scope)
        else:
            self._lock_retries.pop(job_id, None)
        self._release_pairs = None

        # A user-requested stop is not a failure — record it as its own state
        # so history can say "you stopped this" instead of implying a crash.
        if run_status == 'completed' and self._cancel_current_job.is_set():
            run_status = 'cancelled'
        # the worker itself was stopped (master switch off, shutdown) while the
        # job ran. every job's check_stop() sees that flag and returns what it
        # has, so the run reads as finished unless it is marked here, once,
        # instead of in each job. not 'cancelled': nobody stopped this job.
        if run_status == 'completed' and self.should_stop:
            run_status = 'stopped'
            run_error = 'Repair worker stopped before the job finished'
        # the job quit on its own before the end. not a crash and not done:
        # say so, with the job's reason, instead of a clean 'completed'
        if run_status == 'completed' and getattr(result, 'stopped_early', ''):
            run_status = 'stopped'
            run_error = str(result.stopped_early)[:500]
            if context.slice_ends is not None:
                # a service that stopped answering is asked again later
                wait = 0.0 if getattr(result, 'unfinished', False) else self.RETRY_PASS_SECONDS
                self._unfinished[job_id] = (time.monotonic() + wait, context.album_changes)

        # Optional Library-v2 interoperability pass. The callee repeats the
        # strict feature gate; failures are counted because the underlying
        # mutation succeeded but its Library-v2 view did not converge.
        with self._written_by(job_id, run_id):
            _flush_reported_changes()
        result.errors += sync_errors[0]

        # A completed sweep is the moment we know the library's real state, so
        # it is also the moment to close findings whose file has since gone.
        # Skipped after a failure or a user stop: a partial view is not evidence.
        if run_status == 'completed' and context.album_changes is not None:
            context.album_changes.record_run()
        if run_status == 'completed':
            # a scoped run (a few files after an import, one artist) is not a
            # sweep: it checks only its own files' findings. it used to walk
            # every pending finding of the job on disk, 45k for Re-tag, and a
            # three-file run held the queue for over half an hour
            scoped = {k: v for k, v in (run_scope or {}).items() if k != 'library'}
            if not scoped:
                self.retire_vanished_findings(job_id)
            elif scoped.get('file_paths'):
                self.retire_vanished_findings(job_id, only_paths=scoped['file_paths'])
            if job_id == 'orphan_file_detector':
                self.retire_tracked_orphan_findings()
            elif job_id == 'dead_file_cleaner':
                self.retire_resolved_dead_file_findings()
                self.retire_unreachable_finding()
            # If this job persisted newly read tag snapshots (e.g. Library
            # Re-tag discovering albumartist = Various Artists or a duo name
            # on a track-lead split album), heal the catalogue before finish
            # notifications or _apply_safe_after_scan see stale findings.
            if (self._maybe_rehome_releases(force=True) or {}).get('files_followed_up'):
                self._maybe_queue_findings_followups()
        # a turn that ended counts too: a first pass takes days of turns
        # whole-library runs only: a run for some files or one artist never
        # re-downloads anything outside what it was asked to look at
        if job_id == 'acoustid_scanner' and run_status in ('completed', 'stopped') \
                and not self.should_stop \
                and not any(k != 'library' for k in (run_scope or {})):
            result.auto_fixed += self._redownload_clear_cases(job_id)

        duration = time.time() - start_time

        # Update aggregate stats
        self.stats['scanned'] += result.scanned
        self.stats['repaired'] += result.auto_fixed
        self.stats['skipped'] += result.skipped
        self.stats['errors'] += result.errors

        # Record job completion
        self._record_job_finish(run_id, job_id, result, duration,
                                status=run_status, error_text=run_error, log=list(said))

        _emit = getattr(self, '_event_emit', None)
        if _emit:
            try:      # 'Maintenance Scan Done' automation trigger
                _emit('music_repair_scan_completed', {
                    'job_id': job_id, 'job_name': job.display_name,
                    'status': 'error' if result.errors > 0 and result.auto_fixed == 0 else 'finished',
                    'scanned': result.scanned,
                    'findings_created': result.findings_created,
                    'run_status': run_status,
                    'errors': result.errors})
            except Exception:   # noqa: BLE001 - events never disturb the scan
                logger.debug("repair scan event emit failed", exc_info=True)

        # Notify rich progress system of completion
        if self._on_job_finish:
            try:
                status = 'error' if result.errors > 0 and result.auto_fixed == 0 else 'finished'
                self._on_job_finish(job_id, status, result)
            except Exception as e:
                logger.debug("on_job_finish callback failed: %s", e)

        logger.info(
            "Job %s complete: scanned=%d fixed=%d findings=%d errors=%d (%.1fs)",
            job_id, result.scanned, result.auto_fixed,
            result.findings_created, result.errors, duration
        )

        self._current_job_id = None
        self._current_job_name = None
        self._current_progress = {'scanned': 0, 'total': 0, 'percent': 0}

    # a long pass works this long, then lets whatever is queued run first
    SLICE_SECONDS = 45 * 60
    RETRY_PASS_SECONDS = 30 * 60
    # the library's signatures a pass goes on with, before they are read again
    KEEP_PASS_SECONDS = 24 * 3600

    def _load_unfinished_passes(self) -> None:
        """the passes a restart cut short, from what they recorded"""
        conn = self.db._get_connection()
        try:
            rows = conn.execute("SELECT job_id FROM lib2_job_passes WHERE pass_started_at IS NOT NULL"
                                " AND (last_full_at IS NULL OR pass_started_at > last_full_at)").fetchall()
        except sqlite3.OperationalError:
            rows = []   # no pass was ever recorded
        finally:
            conn.close()
        for (job_id,) in (tuple(r) for r in rows):
            if getattr(self._jobs.get(job_id), 'runs_in_slices', False):
                self._unfinished.setdefault(job_id, (time.monotonic() + 300, None))
        # a job that takes turns on its own checkpoint (AcoustID) says itself
        # whether a restart cut its pass; without this it waited for its next
        # scheduled run, a day later
        for job_id, job in list(self._jobs.items()):
            left = getattr(job, 'pass_left_unfinished', None)
            if callable(left) and getattr(job, 'resumes_by_itself', False):
                try:
                    if left(self._config_manager):
                        self._unfinished.setdefault(job_id, (time.monotonic() + 300, None))
                except Exception as exc:  # noqa: BLE001 - it waits for its schedule
                    logger.debug("unfinished pass check for %s failed: %s", job_id, exc)
        self._order_unfinished_by_last_turn()

    def _order_unfinished_by_last_turn(self) -> None:
        """the passes a restart cut short take turns from the one that waited
        longest: in load order the same pass went first after every restart
        and the last one (AcoustID) never got a turn. Never raises."""
        if len(self._unfinished) < 2:
            return
        try:
            conn = self.db._get_connection()
            try:
                ids = list(self._unfinished)
                marks = ','.join('?' * len(ids))
                last = dict(conn.execute(
                    f"SELECT job_id, MAX(started_at) FROM repair_job_runs"  # noqa: S608
                    f" WHERE job_id IN ({marks}) GROUP BY job_id", ids).fetchall())
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - load order stands
            logger.debug("ordering unfinished passes failed: %s", exc)
            return
        ordered = sorted(self._unfinished.items(), key=lambda kv: str(last.get(kv[0]) or ''))
        self._unfinished.clear()
        self._unfinished.update(ordered)

    # how long a long pass may wait for its turn behind scheduled runs
    OVERDUE_PASS_SECONDS = 60 * 60

    def _overdue_pass(self) -> Optional[str]:
        """this lane's long pass that has been due for an hour, if any"""
        now = time.monotonic()
        for job_id, (when, _changes) in list(self._unfinished.items()):
            if when <= now - self.OVERDUE_PASS_SECONDS and self._mine(job_id):
                return job_id
        return None

    def _overdue_pass_first(self) -> bool:
        """give an overdue pass its turn ahead of the queued scheduled runs.
        A Run Now someone asked for still goes first, and every run queued
        when a pass ends its turn goes before the next one: a pass works 45
        minutes, so with three of them one had always waited its hour again
        and no scheduled run ever started. One run per pass was not enough
        either: short runs took that turn and the hourly ones still waited
        over 3 hours. Never raises."""
        try:
            if not self.enabled or self._held or self.db is None:
                return False
            if not self._unfinished_loaded:
                # a queue that never empties after a restart must still see
                # the passes the restart cut short
                self._unfinished_loaded = True
                self._load_unfinished_passes()
            if self._overdue_pass() is None:
                return False
            with self._force_run_lock:
                waiting = [j for j in self._force_run_queue if self._mine(j)]
                asked = [j for j in waiting
                         if j not in self._background_runs
                         and j not in getattr(self, '_scheduled_runs', ())]
                # a run taken since is owed no more
                owed = {j for j in getattr(self, '_queue_owed', ()) if j in waiting}
            self._queue_owed = owed
            if asked or owed:
                return False
            job_id = self._overdue_pass()
            logger.info("Long pass %s waited over %d min: its turn before the "
                        "scheduled runs", job_id, self.OVERDUE_PASS_SECONDS // 60)
            ran = self._maybe_continue_pass(only=job_id)
            if ran:
                # what waits now goes before the next pass; what is queued
                # later goes in the round after
                with self._force_run_lock:
                    self._queue_owed = {j for j in self._force_run_queue if self._mine(j)}
            return ran
        except Exception as exc:  # noqa: BLE001 - the queue goes on as before
            logger.debug("overdue pass check skipped: %s", exc)
            return False

    def _maybe_continue_pass(self, only: Optional[str] = None) -> bool:
        """Give the next unfinished long pass another turn. Runs on the worker
        thread when nothing is queued; the passes take turns. Never raises."""
        try:
            if not self.enabled or self._held or self.db is None:
                return False
            if not self._unfinished_loaded:
                self._unfinished_loaded = True
                self._load_unfinished_passes()
            now = time.monotonic()
            for job_id, (when, _changes) in list(self._unfinished.items()):
                if when > now or not self._mine(job_id) or (only and job_id != only):
                    continue
                if not self.get_job_config(job_id).get('enabled', False):
                    self._unfinished.pop(job_id, None)
                    continue
                self._run_job(job_id, forced=True, background=True)
                return True
        except Exception as exc:  # noqa: BLE001 - the next tick tries again
            logger.warning("Going on with a long pass failed: %s", exc, exc_info=True)
        return False

    def _maybe_fill_tags(self, *, force: bool = False) -> Optional[dict]:
        """One pass of the blank-tag fill queue, when it is due.

        Runs on the worker thread between jobs, so it never runs beside a job
        or a library scan (``_held``), and only while the worker is on. It
        gives way the moment a job is queued. Never raises."""
        now = time.monotonic()
        if getattr(self, '_tag_fill_next', None) is None:
            # not in the rush of a start: the first pass a couple of minutes in
            self._tag_fill_next = now + 120
        if not force and now < self._tag_fill_next:
            return None
        from core.library2 import tag_fill
        self._tag_fill_next = now + tag_fill.QUEUE_INTERVAL_SECONDS
        if not self.enabled or self._held or self.db is None:
            return None

        def stop() -> bool:
            with self._force_run_lock:
                queued = bool(self._force_run_queue)
            return self._stop_event.is_set() or self._held or not self.enabled or queued

        try:
            from core.library2 import one_genre
            one_genre.follow(self.db, self._config_manager, should_stop=stop)
            return tag_fill.drain(self.db, self._config_manager, should_stop=stop)
        except Exception as exc:  # noqa: BLE001 - the next pass tries again
            logger.warning("Fill empty tags pass failed: %s", exc, exc_info=True)
            return None

    def _maybe_rehome_releases(self, *, force: bool = False) -> Optional[dict]:
        """The release healer at runtime: tag snapshots and tracklists keep
        arriving while the app runs, and a release filed under the wrong
        artist waited for a restart while Re-tag filed findings about it. Two
        index reads when nothing changed.

        On its own (once a minute) it runs only while the worker is on, asks
        the providers of albums still waiting for one, and gives way the
        moment a job is queued, like ``_maybe_fill_tags``. With ``force``,
        right after a job, it asks nobody and runs to its end: that job's safe
        fixes are applied next and must not see the findings it settles. It
        never runs beside the start's own passes. Never raises."""
        now = time.monotonic()
        if getattr(self, '_rehome_next', None) is None:
            # not in the rush of a start: the start's pass goes first
            self._rehome_next = now + 120
        if not force and now < self._rehome_next:
            return None
        self._rehome_next = now + 60
        if self._held or self.db is None or not (force or self.enabled):
            return None
        from core.library2.migration_gate import local_migration_active

        def stop() -> bool:
            if self._stop_event.is_set() or self._held or local_migration_active():
                return True
            if force:
                return False
            with self._force_run_lock:
                return bool(self._force_run_queue) or not self.enabled or self._rehome_wanted

        if force:
            self._rehome_wanted = True   # the idle pass may be asking a slow provider
        if not _REHOME_TURN.acquire(blocking=force):
            return None
        self._rehome_wanted = False
        try:
            from core.library2.bootstrap import _rehome_track_lead_releases
            from core.library2.release_credit import MAX_LOOKUPS
            if local_migration_active():
                return None
            conn = self.db._get_connection()
            try:
                stats = _rehome_track_lead_releases(
                    self.db, conn, changed_only=True, lookups=0 if force else MAX_LOOKUPS, should_stop=stop)
            finally:
                conn.close()
            if stats.get('files_followed_up'):
                self._followups_next = 0.0   # hand the files on now, not in a minute
                _findings_put_back()
            return stats
        except Exception as exc:  # noqa: BLE001 - the next tick tries again
            logger.warning("Release artist repair failed: %s", exc)
            return None
        finally:
            _REHOME_TURN.release()

    def _maybe_queue_findings_followups(self) -> int:
        """Files a library repair changed the catalogue under (#2229), handed
        to their jobs as a findings-only run: what the file now says wrong
        shows up to apply, nothing is rewritten or moved on its own. Checked
        once a minute while idle. Never raises."""
        now = time.monotonic()
        if now < getattr(self, '_followups_next', 0.0):
            return 0
        self._followups_next = now + 60
        if self._held or self.db is None:
            return 0
        queued = 0
        try:
            from core.library2.various_artists_guard import take_findings_followups
            conn = self.db._get_connection()
            try:
                waiting = take_findings_followups(conn)
                conn.commit()
            finally:
                conn.close()
            for job_id, paths in waiting.items():
                if self.run_job_now(job_id, scope={'file_paths': paths, 'findings_only': True}):
                    queued += 1
        except Exception as exc:  # noqa: BLE001 - the next tick tries again
            logger.warning("Queueing follow-up findings failed: %s", exc)
        return queued

    def request_tag_fill(self) -> None:
        """Run the blank-tag fill on the next idle tick instead of waiting
        for its interval (the Tools page's Fill now)."""
        self._tag_fill_next = 0.0

    def _sleep_or_stop(self, seconds: float, step: float = 0.2) -> bool:
        """Sleep in small chunks so shutdown interrupts quickly."""
        if seconds <= 0:
            return self._stop_event.is_set()
        remaining = seconds
        while remaining > 0 and not self._stop_event.is_set():
            chunk = min(step, remaining)
            self._stop_event.wait(chunk)
            remaining -= chunk
        return self._stop_event.is_set()

    # a job that resumes where it was (album_changes) and failed only because
    # another writer held the database past the busy timeout is queued again,
    # this many times in a row at most. On a big library a scan's ANALYZE or a
    # progress pass held the write lock for minutes, and an hours-long whole
    # pass failed at "database is locked" and waited for its next interval.
    LOCK_RETRIES = 3

    def _requeue_after_lock(self, job_id, error, context, run_scope) -> bool:
        if not _is_lock_error(error) or getattr(context, 'album_changes', None) is None:
            self._lock_retries.pop(job_id, None)
            return False
        tries = self._lock_retries.get(job_id, 0) + 1
        if tries > self.LOCK_RETRIES:
            logger.warning("Job %s failed on a locked database %d times in a row; "
                           "not queued again", job_id, tries - 1)
            self._lock_retries.pop(job_id, None)
            return False
        self._lock_retries[job_id] = tries
        logger.warning("Job %s failed on a locked database; queued again (%d of %d), "
                       "it goes on from its last finished chunk", job_id, tries, self.LOCK_RETRIES)
        try:
            return bool(self.run_job_now(job_id, scope=run_scope, background=True))
        except Exception as exc:  # noqa: BLE001 - the next interval runs it
            logger.debug("requeue of %s failed: %s", job_id, exc)
            return False

    def run_job_now(self, job_id: str, scope: Optional[dict] = None,
                    respect_enabled: bool = False, background: bool = False,
                    then_fix_safe: bool = False, scheduled: bool = False) -> bool:
        """Queue a job for immediate execution by the main worker loop.

        Uses a thread-safe queue instead of spawning a separate thread
        to avoid race conditions with the main loop's _run_job().

        ``scope`` (e.g. ``{'artist_name': 'Drake'}``) narrows the run for jobs
        that declare ``supports_artist_scope``; others ignore it and run
        library-wide as always.

        A ``file_paths`` scope is REFUSED (``ValueError``) for a job that does
        not declare ``supports_file_scope``. Silently widening it to the whole
        library is how "run Library Reorganize for this artist" came to move
        every file in the library while the API answered ``scope_files: 180``.

        Returns True when the job is queued (or already waiting), the same
        contract as the video worker's run_job_now. it never returned
        ANYTHING, so the quality-check automation read None as "library
        worker unavailable" on every run while the scan it triggered ran
        fine behind its back (#1192).

        respect_enabled is for NON-HUMAN callers. a person clicking Run Now
        means it, toggle or not, so that stays the default. an automation is
        different: wishx turned Quality Upgrade Finder off to free up
        resources and it kept running anyway, because his import automation
        force-queued it on every scan. a weekly job ran 12 times in two days
        (#1207). the toggle is the user's statement about resources, so a
        background trigger has to honour it.
        """
        from core.repair_jobs import JOB_ID_MIGRATIONS

        job_id = JOB_ID_MIGRATIONS.get(job_id, job_id)
        self._ensure_jobs_loaded()
        if job_id not in self._jobs:
            logger.warning("Unknown job: %s", job_id)
            return False

        if scope and "artist_ids" in scope and not getattr(
                self._jobs[job_id], "supports_artist_id_scope", False):
            raise ValueError(
                f"{getattr(self._jobs[job_id], 'display_name', job_id)} cannot be "
                "scoped to artists by id")
        if scope and "file_paths" in scope:
            job = self._jobs[job_id]
            if not getattr(job, "supports_file_scope", False):
                raise ValueError(
                    f"{getattr(job, 'display_name', job_id)} cannot be scoped to "
                    "one artist, album or song — it would run library-wide. Run it "
                    "from Library Health & Repair instead."
                )

        if respect_enabled:
            try:
                if not self.get_job_config(job_id).get('enabled', True):
                    logger.info("Job %s is disabled, not running it for a background trigger", job_id)
                    return False
            except Exception:
                # config unreadable, fall through and run. refusing on a bad
                # read would silently stop scheduled work.
                logger.debug("Could not read config for %s, allowing the run", job_id, exc_info=True)

        with self._force_run_lock:
            queued = job_id in self._force_run_queue
            asked_for = queued and job_id not in self._background_runs \
                and job_id not in getattr(self, '_scheduled_runs', ())
            merged = _merge_scope(self._force_run_scopes.get(job_id), scope, queued)
            if merged:
                self._force_run_scopes[job_id] = merged
            else:
                self._force_run_scopes.pop(job_id, None)
            if not background:
                self._background_runs.discard(job_id)
            elif not queued:
                self._background_runs.add(job_id)
            marked = getattr(self, '_scheduled_runs', None)
            if marked is None:
                marked = self._scheduled_runs = set()
            if scheduled and not asked_for:
                marked.add(job_id)
            elif not scheduled and not background:
                marked.discard(job_id)
            if then_fix_safe:
                self._fix_safe_after.add(job_id)
            if job_id not in self._force_run_queue:
                self._force_run_queue.append(job_id)
                logger.info("Job %s queued for immediate run%s", job_id,
                            f" (scope: {scope})" if scope else "")
        return True

    def _apply_safe_after_scan(self, job_id: str, *, wait_seconds: float = 20.0,
                               attempts: int = 30) -> None:
        """#2761: the job's fixes that fix themselves, the same set Fix all
        safe runs (#2789: data and tags by default, a download or file type
        only when switched on, never a decision or a destructive type), once
        its scan is done. one bulk fix runs at a
        time: a run already going is waited for (up to ten minutes), never
        a failure"""
        def run():
            for _ in range(max(1, attempts)):
                res = self.start_bulk_fix(job_id=job_id, safe_only=True)
                if res.get('started'):
                    logger.info("Applying %s safe fix(es) for %s after its scan", res.get('total'), job_id)
                    return
                if not res.get('already_running'):
                    logger.info("No safe fixes to apply for %s after its scan (%s)",
                                job_id, res.get('error') or 'nothing pending')
                    return
                if self._sleep_or_stop(wait_seconds):
                    return
            logger.info("Safe fixes for %s skipped: another bulk fix kept running", job_id)

        threading.Thread(target=run, name=f"repair-fix-safe-{job_id}", daemon=True).start()

    def request_projection(self, track_ids, *, retag: bool = True, reorganize: bool = True,
                           reason: str = "") -> Dict[str, Any]:
        """Hand a healer's catalogue changes to the projection writers.

        Queues Retag and / or Reorganize scoped to the active files of
        ``track_ids``. Each runs in its own mode: by default it files
        findings for the files that no longer match the catalogue, and
        writes only when the user switched its automatic mode on; manual
        tags, locks and history are its business, not the healer's. A job
        the user switched off is not run (#1207), and a request waits out
        the maintenance pause; ``off`` names the jobs that were not asked.
        Returns what was queued.
        Never raises: the catalogue change stands either way, and the
        jobs' own schedules catch up later."""
        out: Dict[str, Any] = {"files": 0, "queued": [], "off": []}
        ids = sorted({int(t) for t in track_ids or ()})
        if not ids or not (retag or reorganize):
            return out
        conn = None
        try:
            conn = self.db._get_connection()
            marks = ",".join("?" for _ in ids)
            paths = sorted({str(r[0]) for r in conn.execute(
                f"SELECT path FROM lib2_track_files WHERE track_id IN ({marks}) "
                "AND path IS NOT NULL AND TRIM(path)<>'' "
                "AND COALESCE(file_state,'active')='active'", ids).fetchall()})
        except Exception as exc:  # noqa: BLE001 - see docstring
            logger.debug("projection scope for %d track(s) unreadable: %s", len(ids), exc)
            return out
        finally:
            if conn is not None:
                conn.close()
        out["files"] = len(paths)
        if not paths:
            return out
        for kind, wanted in (("retag", retag), ("reorganize", reorganize)):
            if not wanted:
                continue
            try:
                if self.run_job_now(PROJECTION_JOBS[kind], scope={"file_paths": paths},
                                    respect_enabled=True, background=True):
                    out["queued"].append(kind)
                else:
                    out["off"].append(kind)
            except Exception as exc:  # noqa: BLE001 - see docstring
                logger.debug("%s not requested: %s", kind, exc)
        if out["queued"]:
            logger.info("%s: %s requested for %d file(s)", reason or "catalogue change",
                        " and ".join(out["queued"]), len(paths))
        return out

    def request_split(self, artist_ids, *, reason: str = "") -> bool:
        """Hand combined-artist candidates to Split Artists, the one job that
        splits an artist: it decides with the credit kernel, asks the credit
        fetcher for evidence, confirms, heals and requests Re-tag /
        Reorganize, all by its own settings (dry run: findings). No other
        job splits; one that meets a name reading as a list asks here.
        Switched off, it is not run (#1207); the request waits out the
        maintenance pause. Returns whether a run was queued. Never raises."""
        ids = sorted({int(a) for a in artist_ids or () if str(a).strip().lstrip("-").isdigit()})
        if not ids:
            return False
        try:
            queued = self.run_job_now(SPLIT_JOB, scope={"artist_ids": ids},
                                      respect_enabled=True, background=True)
        except Exception as exc:  # noqa: BLE001 - see docstring
            logger.debug("split not requested: %s", exc)
            return False
        if queued:
            logger.info("%s: Split Artists requested for %d artist(s)",
                        reason or "combined artist", len(ids))
        return bool(queued)

    def _update_progress(self, scanned: int, total: int, report=None):
        """Callback for jobs to report progress.

        ``report`` is the same job's rich callback. Forwarding here means a job
        that calls update_progress in its loop gets the notification card moving
        too, without having to remember a second call — which is exactly what
        three jobs forgot (#1231).
        """
        percent = round(scanned / total * 100) if total > 0 else 0
        self._current_progress = {
            'scanned': scanned,
            'total': total,
            'percent': percent,
        }
        if report is not None:
            try:
                report(scanned=scanned, total=total)
            except Exception as e:
                # Progress reporting must never be able to fail a job.
                logger.debug("progress forward failed: %s", e)

    # ------------------------------------------------------------------
    # Findings
    # ------------------------------------------------------------------
    @staticmethod
    def _has_column(cursor, table: str, column: str) -> bool:
        """Is ``column`` present on ``table``?

        Columns added after a table shipped can be absent on a database the
        migration has not reached yet (or in a test that builds the old
        shape). Statements that name them must ASK rather than assume — the
        surrounding handlers turn a raise into "no findings" / "no run
        recorded", which reads as good news and is the worst possible lie.
        """
        try:
            cursor.execute(f"PRAGMA table_info({table})")
            return any(row[1] == column for row in cursor.fetchall())
        except Exception:
            return False

    def _within_recurrence_grace(self, resolved_at) -> bool:
        """Is a resolved finding recent enough that re-raising it would be noise?

        A fix often lands asynchronously — a re-download is queued, a wishlist
        entry is added, a retag waits on the next media-server scan — so the
        very next sweep would legitimately still see the problem and re-raise
        the row the user just cleared. The grace window covers that gap; past
        it, a problem that is STILL there is real news and deserves a fresh
        pending row.

        Unparseable or missing timestamps count as INSIDE the window: the
        conservative direction is silence, not a flood of re-raised findings
        on the first scan after an upgrade.
        """
        if not resolved_at:
            return True
        try:
            dt = datetime.fromisoformat(str(resolved_at))
        except (TypeError, ValueError):
            return True
        if dt.tzinfo is None:      # SQLite CURRENT_TIMESTAMP is naive UTC
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - dt).total_seconds() / 86400
        return age_days < RESOLVED_RECURRENCE_GRACE_DAYS

    def _job_label(self, job_id: str) -> str:
        job = (getattr(self, '_jobs', None) or {}).get(job_id)
        return getattr(job, 'display_name', '') or str(job_id).replace('_', ' ').title()

    def _finding_is_locked_away(self, conn, job_id, entity_type, entity_id,
                                file_path, details) -> bool:
        """True when the finding's job changes something its album or artist
        has locked. Remembered, so the album can show what was kept away."""
        try:
            from core.library2 import locks
            from core.repair_jobs import job_lock_scope

            scope = job_lock_scope(job_id)
            if scope not in locks.SCOPES:
                return False
            held = locks.finding_lock(conn, scope, entity_type, entity_id, file_path, details)
            if not held:
                return False
            with locks.automation(), locks.doing(self._job_label(job_id)):
                locks.blocks(held[0], held[1], held[2], self._job_label(job_id), conn=conn)
            return True
        except Exception as e:
            logger.debug("lock check for a finding skipped: %s", e)
            return False

    def _known_release_pairs(self, cursor, job_id: str) -> Optional[Dict[str, list]]:
        """{pair: finding ids} of the release pairs ``job_id`` filed before,
        read once per run; None outside a run. The pair is inside the details,
        so looking for one read every other pair's details too (112 MB for 2,500
        pairs), again for each pair of the run. Only ids are kept: what became
        of a finding is still read when its pair comes up."""
        pairs = getattr(self, '_release_pairs', None)
        if pairs is None:
            return None
        if job_id not in pairs:
            known: Dict[str, list] = {}
            for finding_id, pair in cursor.execute("""
                    SELECT id, CASE WHEN json_valid(details_json)
                                    THEN json_extract(details_json,'$.pair_key') END
                    FROM repair_findings
                    WHERE +job_id=? AND finding_type='native_duplicate_releases'
                """, (job_id,)).fetchall():
                if pair is not None:
                    known.setdefault(pair, []).append(finding_id)
            pairs[job_id] = known
        return pairs[job_id]

    def _create_finding(self, job_id: str, finding_type: str, severity: str,
                        entity_type: str, entity_id: str, file_path: str,
                        title: str, description: str, details: dict = None,
                        supersede: bool = False) -> bool:
        """Create a repair finding in the database.

        Recurrence contract (the dedup used to be "any row in pending,
        resolved OR dismissed suppresses forever", which meant a problem you
        acted on could never be reported again even when it came BACK, and a
        pending row's snapshot could never be refreshed):

          * pending row exists   → REFRESH it in place (severity, title,
            description, details) and report no new finding. Acting on a
            weeks-stale snapshot was its own class of bug.
          * dismissed row exists → stay silent for the same fingerprint.
            Dismiss means "never tell me about this exact problem again"; a
            replaced file or changed repair target is a different problem.
          * resolved row exists  → silent inside the grace window
            (``_within_recurrence_grace``), a NEW pending row after it. The
            resolved row is left alone as history.
          * ``supersede=True``   → the caller KNOWS the world changed (e.g. a
            quality profile was edited) and asks for the finding to be raised
            again regardless. Replaces the raw DELETEs two jobs used to run
            against this table behind the worker's back.

        Returns:
            True  — a NEW pending row was inserted.
            False — refreshed / suppressed / DB error. Callers only increment
                    ``findings_created`` on True, so the badge and scan log
                    report REAL new findings.
        """
        # a file in a read-only library folder: a fix that changes it can never
        # be applied (core/library/read_only.py), so it isn't raised
        try:
            from core.library.read_only import skips_finding
            if skips_finding(finding_type, file_path):
                return False
        except Exception as e:  # noqa: BLE001 - the guard still refuses the write
            logger.debug("read-only finding check failed: %s", e)
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()

            # #2046: a job that would change something a person reviewed and
            # locked files nothing about it. A job that reports damage still
            # does; its fix then waits for a person (see fix_finding).
            if self._finding_is_locked_away(conn, job_id, entity_type, entity_id,
                                            file_path, details):
                return False

            enriched_details = details or {}
            try:
                from core.library2.maintenance_sync import annotate_finding_details

                enriched_details = annotate_finding_details(
                    self.db,
                    self._config_manager,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    file_path=file_path,
                    details=enriched_details,
                )
            except Exception as e:
                # Finding creation remains fail-open: a bridge problem must not
                # hide the repair issue itself.
                logger.debug("Library finding annotation skipped: %s", e)

            # what changes on its own (a rescan's size and bitrate, a provider
            # id enrichment adds, a provider's art url, a replaygain read) is
            # not a new problem: hashing it brought dismissed findings back
            # after any tag write or enrichment pass. 3.6.1 never did.
            full_payload = dict(enriched_details)
            fingerprint_payload = _stable_finding_payload(enriched_details)
            if finding_type == 'native_duplicate_releases' and enriched_details.get('pair_key'):
                # One release pair is one decision; its catalogue rows change
                # in the background and must not undo a dismissal.
                fingerprint_payload = {'pair_key': enriched_details['pair_key']}
            identity_of = _FINDING_IDENTITY.get(finding_type)
            if identity_of is not None:
                fingerprint_payload = identity_of(enriched_details, entity_id)
            # "a new file may surface a dismissed finding again": a new file
            # is a new inode (an import moves a replacement into place). size
            # and mtime change on every in-place tag write, so with them a
            # ReplayGain, lyrics or BPM pass on the same file brought every
            # dismissed finding back. the size/mtime form is still accepted
            # below for rows dismissed before this. the device number is left
            # out (#2677): zfs and other per-mount filesystems hand the same
            # dataset a new one on every mount, which brought every dismissal
            # back after a reboot. the path is already the lookup key
            legacy_payloads = []
            file_identity = None
            if file_path and os.path.isfile(file_path):
                try:
                    stat = os.stat(file_path)
                    file_identity = {"ino": stat.st_ino}
                    # rows dismissed under the earlier fingerprints still match
                    legacy_payloads.append({**full_payload, "_file_stat": {
                        "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}})
                    legacy_payloads.append({**full_payload, "_file_stat": {
                        "ino": stat.st_ino, "dev": stat.st_dev}})
                    legacy_payloads.append({**full_payload, "_file_stat": dict(file_identity)})
                    fingerprint_payload["_file_stat"] = dict(file_identity)
                except OSError:
                    pass

            def _fingerprint(payload):
                return hashlib.sha256(
                    json.dumps(
                        payload, sort_keys=True, separators=(',', ':'),
                        default=str,
                    ).encode('utf-8')
                ).hexdigest()
            dedup_fingerprint = _fingerprint(fingerprint_payload)
            same_fingerprints = {dedup_fingerprint}
            for legacy_payload in legacy_payloads:
                same_fingerprints.add(_fingerprint(legacy_payload))
            enriched_details = dict(enriched_details)
            enriched_details["_dedup_fingerprint"] = dedup_fingerprint
            if file_identity is not None:
                enriched_details["_file_identity"] = file_identity

            def _same_problem(old: dict, old_entity_id=None) -> bool:
                """the stored row and this one describe the same problem,
                judged on the stable fields only. a row stored before this
                rule is judged the same way from its details; the file
                identity counts only when the stored row recorded one."""
                if finding_type == 'native_duplicate_releases' and enriched_details.get('pair_key'):
                    return old.get('pair_key') == enriched_details.get('pair_key')
                if identity_of is not None:
                    # a row dismissed under the old full-details fingerprint
                    # is judged by the same few facts (#2853)
                    mine = identity_of(enriched_details, entity_id)
                    theirs = identity_of(old, entity_id if old_entity_id is None else old_entity_id)
                else:
                    mine = _stable_finding_payload(enriched_details)
                    theirs = _stable_finding_payload(old)
                if finding_type == 'expired_download':
                    # G08-3: its catalogue links were wrong (a history id read
                    # as a track id); a dismissal made under them still holds
                    for side in (mine, theirs):
                        side.pop('library_v2', None)
                        side.pop('library_owner_id', None)
                old_identity = old.get('_file_identity')
                if isinstance(old_identity, dict):
                    # a row stored with the device number is judged on the
                    # inode alone, so a remount does not undo it (#2677)
                    theirs["_file_stat"] = {"ino": old_identity.get("ino")}
                    if file_identity is not None:
                        mine["_file_stat"] = dict(file_identity)
                return _fingerprint(mine) == _fingerprint(theirs)

            def _dismissal_holds(row) -> bool:
                try:
                    details = json.loads(row[3] or "{}")
                except (TypeError, ValueError):
                    details = {}
                fingerprint = details.get("_dedup_fingerprint")
                return (not fingerprint or fingerprint in same_fingerprints
                        or _same_problem(details, row[4] if len(row) > 4 else None))

            # A file finding is keyed by its concrete path, not merely by its
            # parent track: multiple active files for one track are independent
            # repair subjects. Prefer a pending row when history also exists so
            # its snapshot is refreshed in place.
            if file_path is not None:
                cursor.execute("""
                    SELECT id, status, resolved_at, details_json, entity_id, user_action
                    FROM repair_findings
                    WHERE job_id=? AND finding_type=?
                      AND status IN ('pending','resolved','dismissed')
                      AND file_path=?
                    ORDER BY CASE status WHEN 'pending' THEN 0
                                         WHEN 'dismissed' THEN 1 ELSE 2 END,
                             id DESC
                """, (job_id, finding_type, file_path))
            else:
                subject_clause, subject_params = " AND entity_type=? AND entity_id=?", (entity_type, entity_id)
                if finding_type == 'native_duplicate_releases' and enriched_details.get('pair_key'):
                    # The same release pair remains one review even when a new
                    # file changes which member is recommended as the survivor.
                    subject_clause = " AND entity_type=? AND CASE WHEN json_valid(details_json) THEN json_extract(details_json,'$.pair_key') END=?"
                    subject_params = (entity_type, enriched_details['pair_key'])
                    known = self._known_release_pairs(cursor, job_id)
                    if known is not None:
                        ids = known.get(enriched_details['pair_key'], [])
                        subject_clause = f" AND entity_type=? AND id IN ({','.join('?' * len(ids))})"
                        subject_params = (entity_type, *ids)
                elif finding_type == 'comma_artist_split' and enriched_details.get('combined_name'):
                    # One combined credit is one finding. Two of them can share
                    # the first artist id ("A, B" and "A, C" on A's tracks), and
                    # keyed on the entity alone the second overwrote the first.
                    subject_clause = (" AND entity_type=? AND entity_id=? AND CASE WHEN json_valid(details_json)"
                                      " THEN json_extract(details_json,'$.combined_name') END=?")
                    subject_params = (entity_type, entity_id, enriched_details['combined_name'])
                # + keeps sqlite off the path and status indexes: "no path" and
                # "pending" are hundreds of thousands of rows on a big library,
                # and it read every one of them for each finding
                cursor.execute(f"""
                    SELECT id, status, resolved_at, details_json, entity_id, user_action
                    FROM repair_findings
                    WHERE job_id=? AND finding_type=?
                      AND +status IN ('pending','resolved','dismissed')
                      AND +file_path IS NULL{subject_clause}
                    ORDER BY CASE status WHEN 'pending' THEN 0
                                         WHEN 'dismissed' THEN 1 ELSE 2 END,
                             id DESC
                """, (job_id, finding_type, *subject_params))
            previous_rows = cursor.fetchall()

            def _identity(row) -> dict:
                try:
                    found = json.loads(row[3] or "{}").get("_file_identity")
                except (TypeError, ValueError, AttributeError):
                    return {}
                return found if isinstance(found, dict) else {}

            def _refiled_by_a_remount(pending, rows) -> bool:
                """the pending row is a dismissed one filed again only because
                the device number moved: same inode, same problem"""
                mine = _identity(pending)
                if "dev" not in mine:
                    return False
                for row in rows:
                    theirs = _identity(row)
                    if (row[1] == "dismissed" and "dev" in theirs
                            and theirs.get("ino") == mine.get("ino")
                            and theirs.get("dev") != mine.get("dev")
                            and _dismissal_holds(row)):
                        return True
                return False
            for previous in previous_rows:
                # Some lightweight tests deliberately use sqlite's default
                # tuple rows; production connections use sqlite.Row. Keep the
                # lifecycle boundary valid for both connection shapes.
                existing_id = previous[0]
                existing_status = previous[1]
                resolved_at = previous[2]
                if existing_status == "pending":
                    # a pending row filed again beside a dismissal of the same
                    # problem (a remount before #2677 did this) goes back to
                    # dismissed instead of waiting for a second dismissal
                    refiled = (not supersede and file_path is not None
                               and _refiled_by_a_remount(previous, previous_rows))
                    cursor.execute(f"""
                        UPDATE repair_findings
                        SET severity=?, title=?, description=?, details_json=?,
                            last_error=NULL, updated_at=CURRENT_TIMESTAMP
                            {", status='dismissed', resolved_at=CURRENT_TIMESTAMP" if refiled else ""}
                        WHERE id=?
                    """, (
                        severity, title, description,
                        json.dumps(enriched_details) if enriched_details else '{}',
                        existing_id,
                    ))
                    if finding_type in ('native_duplicate_releases', 'native_duplicate_tracks'):
                        # the file may stand under another song now: filed under
                        # the old one, the scan closed the review it had just
                        # refreshed (#3038)
                        cursor.execute("UPDATE repair_findings SET entity_id=? WHERE id=?", (entity_id, existing_id))
                    conn.commit()
                    from core.library2.validation import notify_changes
                    notify_changes()
                    return False
                if supersede:
                    continue
                try:
                    old_details = json.loads(previous[3] or "{}")
                except (TypeError, ValueError):
                    old_details = {}
                old_fingerprint = old_details.get("_dedup_fingerprint")
                if existing_status == "dismissed":
                    # Old rows without a fingerprint retain the conservative
                    # historical meaning of a permanent dismissal. Once both
                    # sides are fingerprinted, only the exact dismissed
                    # snapshot is suppressed; a new file/target may surface.
                    if _dismissal_holds(previous):
                        return False
                    continue
                # closed because it was out of date, never fixed: the problem is
                # still there, so it is filed again (#3038). closed because the
                # file was read and is right now: nothing is on its way that the
                # grace would wait for, what is found after that is new (#3214)
                if len(previous) > 5 and previous[5] in ('obsolete', 'validated'):
                    continue
                # A replaced file or changed target is new information and may
                # surface immediately. An unchanged (or pre-fingerprint)
                # resolved finding observes dev's recurrence grace, then may
                # become pending again if the problem truly returned.
                if (not old_fingerprint or old_fingerprint in same_fingerprints
                        or _same_problem(old_details, previous[4])) \
                        and self._within_recurrence_grace(resolved_at):
                    return False

            cursor.execute("""
                INSERT INTO repair_findings
                    (job_id, finding_type, severity, status, entity_type, entity_id,
                     file_path, title, description, details_json)
                VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)
            """, (
                job_id, finding_type, severity, entity_type, entity_id,
                file_path, title, description,
                json.dumps(enriched_details) if enriched_details else '{}'
            ))
            conn.commit()
            if finding_type == 'native_duplicate_releases' and enriched_details.get('pair_key'):
                known = (getattr(self, '_release_pairs', None) or {}).get(job_id)
                if known is not None:
                    known.setdefault(enriched_details['pair_key'], []).append(cursor.lastrowid)
            # getattr, not attribute access: tests build workers via __new__
            from core.library2.validation import notify_changes
            notify_changes()
            # (no __init__), and the emit must NEVER break a finding write.
            _emit = getattr(self, '_event_emit', None)
            if _emit:
                try:      # 'Maintenance Finding Raised' automation trigger
                    _emit('music_repair_finding_created', {
                        'job_id': job_id, 'finding_type': finding_type,
                        'severity': severity or 'info', 'title': title or ''})
                except Exception:   # noqa: BLE001 - events never disturb the scan
                    logger.debug("repair finding event emit failed", exc_info=True)
            return True
        except Exception as e:
            logger.debug("Error creating finding: %s", e)
            return False
        finally:
            if conn:
                conn.close()

    # Sort keys the inbox offers. Severity-first is the triage default; a flat
    # newest-first list buries three corrupt files under four hundred missing
    # lyrics. Whitelisted rather than interpolated — this lands in ORDER BY.
    # How bad a file actually is, as a number, straight off the finding.
    #
    # Severity cannot answer this: the quality scanner only ever emits
    # 'warning' (broken audio) or 'info' (below profile), so EVERY upgradeable
    # track tied at 'info' and the sort fell through to created_at. That is why
    # sorting by severity handed back 320, then 192, then 256 - it was showing
    # scan order and calling it severity.
    #
    # This is AudioQuality.tier_score() transcribed into SQL, branch for branch,
    # and a test asserts the two order an identical set identically. tier_score
    # has TWO branches and an earlier flat formula here matched neither: lossless
    # (flac/wav) scores on sample rate and bit depth and ignores bitrate, while
    # everything else scores on bitrate capped at 320kbps. Inventing a second
    # definition of "better audio" put ALAC on the wrong side of FLAC and sent
    # DSD to the top of the list.
    #
    # Computed from current_format/current_bitrate, which every quality finding
    # has already stored, so old findings sort correctly without a rescan.
    _QUALITY_SCORE_SQL = (
        "(CASE WHEN lower(COALESCE(json_extract(details_json, '$.current_format'), '')) "
        "        IN ('flac', 'alac', 'wav') THEN "
        "   (CASE lower(json_extract(details_json, '$.current_format')) "
        "      WHEN 'flac' THEN 100 WHEN 'alac' THEN 98 ELSE 95 END) "
        "   + MIN(COALESCE(json_extract(details_json, '$.current_sample_rate'), 44100) "
        "         / 192000.0, 1.0) * 20 "
        "   + MAX(COALESCE(json_extract(details_json, '$.current_bit_depth'), 16) - 16, 0) "
        "         / 8.0 * 10 "
        "ELSE "
        "   (CASE lower(COALESCE(json_extract(details_json, '$.current_format'), '')) "
        "      WHEN 'dsf' THEN 102 WHEN 'ogg' THEN 70 "
        "      WHEN 'opus' THEN 65 WHEN 'aac' THEN 60 WHEN 'mp3' THEN 50 "
        "      WHEN 'wma' THEN 30 ELSE 10 END) "
        "   + MIN(COALESCE(json_extract(details_json, '$.current_bitrate'), 0) / 320.0, 1.0) * 10 "
        "END)"
    )

    _FINDING_SORTS = {
        'newest': 'created_at DESC',
        'oldest': 'created_at ASC',
        # Severity still leads - a broken file outranks a merely-lossy one - but
        # within a band the worst quality now comes first instead of scan order.
        'severity': ("CASE severity WHEN 'error' THEN 0 WHEN 'warning' THEN 1 "
                     "ELSE 2 END, " + _QUALITY_SCORE_SQL + " ASC, created_at DESC"),
        # Worst audio first, ignoring severity entirely. What someone working
        # through an upgrade backlog actually wants: fix the 128s before the 320s.
        'quality': (_QUALITY_SCORE_SQL + " ASC, created_at DESC"),
        'quality_desc': (_QUALITY_SCORE_SQL + " DESC, created_at DESC"),
        'path': 'file_path IS NULL, file_path ASC, created_at DESC',
        # #2179: duplicates a bulk Keep Best can't act on by itself first
        'needs_you': f"CASE WHEN {_NEEDS_YOU_SQL} THEN 0 ELSE 1 END, created_at DESC",
    }

    @staticmethod
    def _findings_filter(job_id: str = None, status: str = None,
                         severity: str = None, finding_type: str = None,
                         q: str = None, group_by: str = None,
                         group_artist=None, group_album=None, finding_ids=None, about=None,
                         raised=None, closed=None):
        """Build the WHERE clause shared by listing and clearing findings.

        This is ONE function on purpose. "Clear findings matching current
        filters" used to build its own clause supporting only job_id and
        status, so a user who narrowed by severity or typed in the search box
        and hit Clear destroyed every finding the WIDER filter matched — the
        button deleted rows that were never on screen (#1142). Two hand-rolled
        clauses for one concept will drift again; a caller that forgets an
        argument here degrades to a broader match, so new filters must be
        added in this one place and passed by both callers.

        Returns ``(where_sql, params)`` — ``where_sql`` is '' when unfiltered.
        """
        where_parts = []
        params = []

        if finding_ids is not None:
            where_parts.append(f"id IN ({_JSON_IDS})")
            params.append(_json_ids(finding_ids))
        if job_id:
            where_parts.append("job_id = ?")
            params.append(job_id)
        if status:
            where_parts.append("status = ?")
            params.append(status)
        if severity:
            where_parts.append("severity = ?")
            params.append(severity)
        if finding_type:
            where_parts.append("finding_type = ?")
            params.append(finding_type)
        if q and str(q).strip():
            needle = f"%{str(q).strip()}%"
            # details_json too: a duplicate group is titled after ONE member,
            # so the other copies' names lived only in details and the
            # search box could not see them
            where_parts.append("(title LIKE ? OR file_path LIKE ? OR details_json LIKE ?)")
            params.extend([needle, needle, needle])
        if group_by:
            group_sql, group_params = RepairWorker._group_member_clause(
                group_by, group_artist, group_album)
            where_parts.append(group_sql)
            params.extend(group_params)
        if about:
            about_sql, about_params = _findings_about_clause(*about)
            where_parts.append(about_sql)
            params.extend(about_params)
        if raised:
            where_parts.append("created_at BETWEEN ? AND ?")
            params.extend(raised)
        if closed:
            where_parts.append("status <> 'pending' AND resolved_at BETWEEN ? AND ?")
            params.extend(closed)
        library = _findings_library_clause()
        if library:
            where_parts.append(library)

        where = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        return where, params

    def get_findings(self, job_id: str = None, status: str = None,
                     severity: str = None, page: int = 0, limit: int = 50,
                     finding_type: str = None, sort: str = None,
                     q: str = None, group_by: str = None,
                     group_artist=None, group_album=None,
                     finding_ids: List[int] = None, about: tuple = None,
                     raised: tuple = None, closed: tuple = None) -> dict:
        """Get paginated findings with optional filters.

        ``finding_type`` is what the grouped inbox pages through: one type at
        a time, so the user acts on a coherent set instead of a flat list
        that interleaves "delete this file" with "add cover art". ``q``
        searches title and path — with thousands of rows, "where is that one
        album" had no answer but paging. ``about``: ``(kind, catalogue id)``
        of one artist, album or track. ``raised`` and ``closed``: ``(from, to)``
        when it was filed, or closed.
        """
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()

            where, params = self._findings_filter(
                job_id=job_id, status=status, severity=severity,
                finding_type=finding_type, q=q, group_by=group_by,
                group_artist=group_artist, group_album=group_album,
                finding_ids=finding_ids, about=about, raised=raised, closed=closed)
            order_by = self._FINDING_SORTS.get(sort or 'newest',
                                               self._FINDING_SORTS['newest'])

            # Count total
            cursor.execute(f"SELECT COUNT(*) FROM repair_findings {where}", params)
            total = cursor.fetchone()[0]

            # last_error arrived after this table shipped. Selecting it blindly
            # would raise on a database the migration hasn't reached, and the
            # handler below turns ANY raise into an empty page — i.e. one
            # missing column would tell the user their library is spotless.
            # Ask, then substitute a NULL so the row shape never changes.
            error_col = 'last_error' if self._has_column(
                cursor, 'repair_findings', 'last_error') else 'NULL'

            # Fetch page
            offset = page * limit
            cursor.execute(f"""
                SELECT id, job_id, finding_type, severity, status, entity_type,
                       entity_id, file_path, title, description, details_json,
                       user_action, resolved_at, created_at, updated_at, {error_col}
                FROM repair_findings
                {where}
                ORDER BY {order_by}
                LIMIT ? OFFSET ?
            """, params + [limit, offset])

            items = []
            for row in cursor.fetchall():
                # One unreadable details_json must not cost the whole page. This
                # loop used to json.loads() straight into the dict, so a single
                # malformed row raised and the outer handler returned an EMPTY
                # page — the user saw "All Clear" over findings that were really
                # there, or an error they could neither read nor act on. Degrade
                # the one row instead, and say which id was bad.
                try:
                    details = json.loads(row[10]) if row[10] else {}
                    if not isinstance(details, dict):
                        raise ValueError(f"details_json is {type(details).__name__}, not an object")
                except Exception as exc:  # noqa: BLE001 - one row, not the page
                    logger.warning(
                        "Finding %s has unreadable details_json (%s); showing it without details",
                        row[0], exc)
                    details = {'_details_error': str(exc)}

                items.append({
                    'id': row[0],
                    'job_id': row[1],
                    'finding_type': row[2],
                    'severity': row[3],
                    'status': row[4],
                    'entity_type': row[5],
                    'entity_id': row[6],
                    'file_path': row[7],
                    'title': row[8],
                    'description': row[9],
                    'details': details,
                    'user_action': row[11],
                    'resolved_at': row[12],
                    'created_at': row[13],
                    'updated_at': row[14],
                    # Why the last fix attempt failed. A finding that refuses
                    # to fix used to sit pending with the reason living only
                    # in a log line and a capped in-memory bulk list.
                    'last_error': row[15],
                })

            attach_finding_art(conn, items)
            attach_retag_preview(conn, items)
            attach_finding_locks(conn, items)
            attach_keep_best_needs(items)
            return {'items': items, 'total': total, 'page': page, 'limit': limit}

        except Exception as e:
            logger.error("Error fetching findings: %s", e, exc_info=True)
            return {'items': [], 'total': 0, 'page': page, 'limit': limit}
        finally:
            if conn:
                conn.close()

    # Which details field names the album / artist for a grouped view. Only
    # the quality jobs write these today, so a type that has never heard of an
    # album simply produces no groups rather than one giant "Unknown" bucket.
    # Jobs did not agree on a spelling: 'artist' (34 uses), 'artist_name' (7)
    # and 'expected_artist' (2); 'album' (29), 'album_title' (15), 'album_name'
    # (1). Reading only the quality scanner's pair would have made this view
    # quality-only by accident, when fourteen job types record the same thing.
    _ARTIST_KEY = ("COALESCE(json_extract(details_json, '$.expected_artist'), "
                   "json_extract(details_json, '$.artist'), "
                   "json_extract(details_json, '$.artist_name'))")
    _ALBUM_KEY = ("COALESCE(json_extract(details_json, '$.album_title'), "
                  "json_extract(details_json, '$.album'), "
                  "json_extract(details_json, '$.album_name'))")

    _GROUP_KEYS = {
        'album': (_ARTIST_KEY, _ALBUM_KEY),
        'artist': (_ARTIST_KEY, "NULL"),
    }

    @classmethod
    def _group_member_clause(cls, group_by, artist, album):
        """The rows of ONE album (or artist) group, by the grid's own key.

        the album tray used to search the group's title as a substring and,
        when its own rows were not in the first 100 hits, showed and fixed
        the unrelated ones (review 5 W3-TU-1). this is the same expression
        the grid groups by, so the tray and the grid agree by construction.
        a group that can't be named exactly matches nothing.
        """
        artist = '' if artist is None else str(artist)
        album = '' if album is None else str(album)
        if group_by not in cls._GROUP_KEYS or not artist or (
                group_by == 'album' and not album):
            return "0", []
        artist_expr, album_expr = cls._GROUP_KEYS[group_by]
        # cast the json side: a numeric title ("1989") comes back as a number
        # and must still equal the string the client sends
        sql = f"CAST({artist_expr} AS TEXT) = ?"
        params = [artist]
        if group_by == 'album':
            sql += f" AND CAST({album_expr} AS TEXT) = ?"
            params.append(album)
        return f"({sql})", params

    def album_group_action(self, action: str, group_by: str, artist, album,
                           finding_ids: List[int] = None, job_id: str = None,
                           finding_type: str = None) -> dict:
        """Fix or dismiss the pending findings of one album (or artist) group.

        the server guard behind the tray's Resolve Album / Dismiss All: an id
        the client sends that is not in this group is refused here, whatever
        the client listed (review 5 W3-TU-1). ``finding_ids`` narrows to the
        rows the tray showed; None means the whole group.
        """
        if action not in ('fix', 'dismiss'):
            raise ValueError(f"unknown album action {action!r}")
        where, params = self._findings_filter(
            job_id=job_id, status='pending', finding_type=finding_type,
            group_by=group_by, group_artist=artist, group_album=album)
        requested = None
        if finding_ids is not None:
            requested = {int(i) for i in finding_ids}
            where += f" AND id IN ({_JSON_IDS})"
            params = params + [_json_ids(requested)]
        conn = None
        try:
            conn = self.db._get_connection()
            ids = [row[0] for row in conn.execute(
                f"SELECT id FROM repair_findings {where} ORDER BY id", params)]
        finally:
            if conn:
                conn.close()
        refused = len(requested - set(ids)) if requested is not None else 0
        if refused:
            logger.warning("Album action %s on %r / %r refused %d finding(s) "
                           "outside the group", action, artist, album, refused)
        result = {'action': action, 'total': len(ids), 'refused': refused}
        # never hand an empty list on: bulk_fix_findings reads that as "no
        # id filter" and would fix every pending finding
        if not ids:
            if action == 'fix':
                result.update({'fixed': 0, 'failed': 0, 'skipped': 0,
                               'other_artist_skipped': 0, 'errors': []})
            else:
                result['updated'] = 0
            return result
        if action == 'dismiss':
            result['updated'] = self.bulk_update_findings(ids, 'dismiss')
            return result
        fixed = self.bulk_fix_findings(finding_ids=ids)
        result.update({k: fixed.get(k, 0) for k in
                       ('fixed', 'failed', 'skipped', 'other_artist_skipped')})
        result['errors'] = fixed.get('errors', [])
        if fixed.get('error'):
            result['error'] = fixed['error']
        return result

    def ids_in_view(self, finding_ids, *, job_id: str = None, status: str = None,
                    severity: str = None, finding_type: str = None, q: str = None,
                    group_by: str = None, group_artist=None, group_album=None) -> List[int]:
        """The ids out of ``finding_ids`` that the view the client describes
        actually lists: the library picked in the header plus every filter.

        Fix Selected and Dismiss Selected send what they listed; this is the
        server's check that each id is still one of those rows, so a stale or
        wrong selection can't reach another library, type, job or album
        (review 5 W3-TT).
        """
        wanted = []
        for fid in finding_ids or []:
            try:
                wanted.append(int(fid))
            except (TypeError, ValueError):
                continue
        if not wanted:
            return []
        where, params = self._findings_filter(
            job_id=job_id, status=status, severity=severity,
            finding_type=finding_type, q=q, group_by=group_by,
            group_artist=group_artist, group_album=group_album, finding_ids=wanted)
        conn = None
        try:
            conn = self.db._get_connection()
            return [row[0] for row in conn.execute(
                f"SELECT id FROM repair_findings {where} ORDER BY id", params)]
        finally:
            if conn:
                conn.close()

    #: get_finding_albums answers, kept until the findings change
    _ALBUMS_CACHE_SECONDS = 300.0
    _ALBUMS_CACHE_SIZE = 16

    def _findings_fingerprint(self):
        """Cheap to read, and different after any finding is filed, fixed,
        dismissed or cleared: the count per status and the newest id, both
        answered from an index. None when it cannot be read."""
        conn = None
        try:
            conn = self.db._get_connection()
            counts = tuple(sorted(tuple(row) for row in conn.execute(
                "SELECT status, COUNT(*) FROM repair_findings GROUP BY status")))
            newest = conn.execute("SELECT MAX(id) FROM repair_findings").fetchone()[0]
            return counts, newest
        except Exception as e:  # noqa: BLE001 - no fingerprint, no cache
            logger.debug("findings fingerprint unavailable: %s", e)
            return None
        finally:
            if conn:
                conn.close()

    def get_finding_albums(self, group_by: str = 'album', job_id: str = None,
                           status: str = 'pending', finding_type: str = None,
                           q: str = None, limit: int = 200) -> List[dict]:
        """:meth:`_group_finding_albums`, answered from memory while the
        findings have not changed.

        The grouping reads the artist and album out of every matching row's
        json, so on 83k open findings it took 19 seconds, and the Tools page
        asks for it on every visit (the album shelf). A failed fix changes a
        row without changing the fingerprint, so an answer is also dropped
        after five minutes.
        """
        fingerprint = self._findings_fingerprint()
        key = (group_by, job_id, status, finding_type, q, int(limit or 0), _findings_library_clause())
        cache = self.__dict__.setdefault('_albums_cache', {})
        hit = cache.get(key)
        if (hit and fingerprint is not None and hit[0] == fingerprint
                and time.time() - hit[1] < self._ALBUMS_CACHE_SECONDS):
            return [dict(group) for group in hit[2]]
        groups = self._group_finding_albums(group_by=group_by, job_id=job_id, status=status,
                                            finding_type=finding_type, q=q, limit=limit)
        if fingerprint is not None:
            if len(cache) >= self._ALBUMS_CACHE_SIZE:
                cache.pop(min(cache, key=lambda k: cache[k][1]), None)
            cache[key] = (fingerprint, time.time(), [dict(group) for group in groups])
        return groups

    def _group_finding_albums(self, group_by: str = 'album', job_id: str = None,
                              status: str = 'pending', finding_type: str = None,
                              q: str = None, limit: int = 200) -> List[dict]:
        """Findings folded to one row per ALBUM (or per ARTIST), with artwork.

        A flat list of 40,000 upgradeable tracks is not reviewable. Nobody
        decides one track at a time whether to re-acquire it; they decide per
        album ("re-rip this one properly") or per artist ("everything by them
        is a bad rip"). This returns that unit, with the counts and the artwork
        already on the finding, so the UI never has to fan out per row.

        Ordered worst-audio-first: the album carrying the lowest-quality file
        leads, because that is the one most worth fixing. Ties break on size,
        so a 12-track 128kbps album outranks a single stray.

        Rows with no album/artist recorded are dropped rather than collected
        into an "Unknown" pile - they would be the biggest group on the page
        and mean nothing.
        """
        artist_expr, album_expr = self._GROUP_KEYS.get(
            group_by, self._GROUP_KEYS['album'])
        where, params = self._findings_filter(
            job_id=job_id, status=status, finding_type=finding_type, q=q)
        # the group key itself must exist, or the row is not groupable
        guard = f"{artist_expr} IS NOT NULL AND {artist_expr} <> ''"
        if group_by == 'album':
            guard += f" AND {album_expr} IS NOT NULL AND {album_expr} <> ''"
        where = f"{where} AND {guard}" if where else f"WHERE {guard}"

        score = self._QUALITY_SCORE_SQL
        conn = None
        try:
            conn = self.db._get_connection()
            has_error_col = self._has_column(conn.cursor(), 'repair_findings', 'last_error')
            error_count_expr = "SUM(CASE WHEN last_error IS NOT NULL AND last_error != '' THEN 1 ELSE 0 END)" if has_error_col else "0"
            rows = conn.execute(f"""
                SELECT {artist_expr}                        AS artist,
                       {album_expr}                         AS album,
                       COUNT(*)                             AS count,
                       MIN({score})                         AS worst_score,
                       MAX({score})                         AS best_score,
                       MIN(printf('%012.4f', {score}) || '|' ||
                           COALESCE(json_extract(details_json, '$.current_quality'), ''))
                                                            AS _worst_label,
                       MAX(printf('%012.4f', {score}) || '|' ||
                           COALESCE(json_extract(details_json, '$.current_quality'), ''))
                                                            AS _best_label,
                       MAX(json_extract(details_json, '$.album_thumb_url'))  AS album_thumb_url,
                       MAX(json_extract(details_json, '$.artist_thumb_url')) AS artist_thumb_url,
                       MAX(json_extract(details_json, '$.artist_id'))        AS artist_id,
                       GROUP_CONCAT(DISTINCT finding_type)  AS finding_types_raw,
                       {error_count_expr}                   AS error_count,
                       MIN(created_at)                      AS first_seen,
                       MAX(created_at)                      AS last_seen
                FROM repair_findings
                {where}
                GROUP BY artist, album
                ORDER BY worst_score ASC, count DESC, artist ASC
                LIMIT ?
            """, (*params, max(1, int(limit)))).fetchall()
        except Exception as e:
            logger.error("Error grouping findings by %s: %s", group_by, e, exc_info=True)
            return []
        finally:
            if conn:
                conn.close()

        out = []
        for r in rows:
            d = dict(r)
            # The label the user reads comes from the worst member, resolved
            # separately so the SQL stays a pure aggregate.
            d['group_by'] = group_by
            d['key'] = f"{d.get('artist') or ''}\u0000{d.get('album') or ''}"
            # printf-padded so the string MIN/MAX above order numerically; the
            # label rides along so the worst member names itself without a
            # second query per group.
            for src, dest in (('_worst_label', 'worst_quality'),
                              ('_best_label', 'best_quality')):
                raw_label = d.pop(src, None) or ''
                d[dest] = raw_label.split('|', 1)[1] if '|' in raw_label else ''
            d['finding_types'] = [t.strip() for t in (d.pop('finding_types_raw', '') or '').split(',') if t.strip()]
            d['error_count'] = int(d.get('error_count') or 0)
            out.append(d)

        # Artwork the findings did not carry: the catalogue's, by name
        # (Library v2 keeps it on lib2_albums / lib2_artists.image_url).
        for key, table, thumb in (('album', 'lib2_albums', 'album_thumb_url'),
                                  ('artist', 'lib2_artists', 'artist_thumb_url')):
            missing = sorted({d[key] for d in out if not d.get(thumb) and d.get(key)})
            if not missing:
                continue
            conn = None
            try:
                conn = self.db._get_connection()
                name_col = 'title' if table == 'lib2_albums' else 'name'
                art: Dict[str, str] = {}
                for start in range(0, len(missing), 500):
                    chunk = missing[start:start + 500]
                    for name, url in conn.execute(
                            f"SELECT {name_col}, image_url FROM {table} "
                            f"WHERE {name_col} IN ({','.join('?' * len(chunk))}) "
                            f"AND image_url IS NOT NULL AND image_url != ''", chunk):
                        art.setdefault(name, url)
                for d in out:
                    if not d.get(thumb) and d.get(key) in art:
                        d[thumb] = art[d[key]]
            except Exception as e:
                logger.debug("Failed to enrich %s thumbnails for findings: %s", key, e)
            finally:
                if conn:
                    conn.close()
        return out

    def get_finding_groups(self, job_id: str = None, severity: str = None) -> List[dict]:
        """One row per finding TYPE — the unit the inbox works in.

        The flat list made a user page 30-at-a-time through thousands of rows
        with no way to see that 90% of them were one boring, safe, one-click
        type. Grouping is what turns "3,000 findings" into "four decisions".

        Counts every status in one GROUP BY (the type/status index carries
        it), so a group can show what is left AND what has already been dealt
        with without a second round trip.

        ``job_id`` / ``severity`` are the inbox's filters: the row's count is
        what its Fix all / Dismiss all / Reopen all act on, and those take the
        same filters (review 5 W3-TT).
        """
        # the library picked in the header, like the list and the badges:
        # the row's "Fix all (N)" / "Dismiss all" count was every library's
        # (review 5 W3-TT-1)
        library = _findings_library_clause() or "1"
        narrow, narrow_params = "", []
        if job_id:
            narrow += " AND job_id = ?"
            narrow_params.append(job_id)
        if severity:
            narrow += " AND severity = ?"
            narrow_params.append(severity)
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute(f"""
                SELECT finding_type, status, severity, COUNT(*), MAX(created_at)
                FROM repair_findings
                WHERE {library}{narrow}
                GROUP BY finding_type, status, severity
            """, narrow_params)
            rows = cursor.fetchall()

            # Which jobs feed each type — a group shows its source without
            # the user having to cross-reference the jobs list.
            cursor.execute(
                f"SELECT DISTINCT finding_type, job_id FROM repair_findings "
                f"WHERE {library}{narrow}", narrow_params)
            jobs_by_type: Dict[str, set] = {}
            for finding_type, job_id in cursor.fetchall():
                jobs_by_type.setdefault(finding_type, set()).add(job_id)

            # How many PENDING rows would overwrite a value someone set by
            # hand. "Apply everything" and "apply everything except my own
            # edits" are two different requests, and the bulk prompt has to
            # let the user tell them apart BEFORE clicking — which it cannot
            # do if the client has to walk every finding's diff to find out.
            # Restricted to pending because that is all a bulk apply touches.
            def open_by_type(index: str, which: str) -> Dict[str, int]:
                # the partial index holds exactly these rows. named, because the
                # planner would rather walk every open row by status and parse
                # its json (17 seconds on 83k); without the index, asked plainly
                for hint in (f"INDEXED BY {index} ", ""):
                    try:
                        cursor.execute(
                            f"SELECT finding_type, COUNT(*) FROM repair_findings {hint}"
                            f"WHERE status = 'pending' AND {which} AND {library}{narrow} "
                            "GROUP BY finding_type", narrow_params)
                        return {row[0]: row[1] for row in cursor.fetchall()}
                    except Exception as e:  # noqa: BLE001 - a count is not worth a 500
                        logger.debug("%s count unavailable: %s", index, e)
                return {}

            manual_by_type = open_by_type(
                "idx_rf_manual_conflict", "json_extract(details_json, '$.has_manual_conflict') = 1")
            # and how many Fix all safe leaves alone: its button counted them (#3085)
            left_by_type = open_by_type("idx_rf_left_for_you", LEFT_FOR_YOU_SQL)

            # a few covers per type, off its newest open rows, so a row in
            # the inbox shows what it is about and not only a number
            art_by_type: Dict[str, list] = {}
            try:
                for finding_type in sorted({row[0] for row in rows if row[1] == 'pending'}):
                    cursor.execute(
                        "SELECT entity_type, entity_id, details_json FROM repair_findings "
                        f"WHERE finding_type = ? AND status = 'pending' AND {library}{narrow} "
                        "ORDER BY id DESC LIMIT ?",
                        [finding_type] + narrow_params + [_GROUP_ART_SAMPLE])
                    sample = []
                    for entity_type, entity_id, raw in cursor.fetchall():
                        try:
                            details = json.loads(raw) if raw else {}
                        except Exception:  # noqa: BLE001 - one unreadable row
                            details = {}
                        sample.append({'entity_type': entity_type, 'entity_id': entity_id,
                                       'details': details if isinstance(details, dict) else {}})
                    attach_finding_art(conn, sample)
                    seen: list = []
                    for item in sample:
                        url = item.get('album_thumb_url') or item.get('artist_thumb_url')
                        if url and url not in seen:
                            seen.append(url)
                    art_by_type[finding_type] = seen[:_GROUP_ART_SHOWN]
            except Exception as e:  # noqa: BLE001 - covers are not worth a 500
                logger.debug("group artwork unavailable: %s", e)
        except Exception as e:
            logger.error("Error grouping findings: %s", e, exc_info=True)
            return []
        finally:
            if conn:
                conn.close()

        rank = {'error': 0, 'warning': 1, 'info': 2}
        groups: Dict[str, dict] = {}
        for finding_type, status, severity, count, last_seen in rows:
            group = groups.setdefault(finding_type, {
                'finding_type': finding_type,
                'pending': 0, 'resolved': 0, 'dismissed': 0, 'auto_fixed': 0,
                'total': 0, 'manual_conflicts': 0,
                'severity_max': 'info', 'last_seen': None, 'job_ids': [],
                'severities': {},
            })
            # auto_fixed is its own STATUS, not a flavour of resolved — leaving
            # it out of the buckets made the inbox render an empty group for
            # every finding the worker had already dealt with itself.
            if status in ('pending', 'resolved', 'dismissed', 'auto_fixed'):
                group[status] += count
            group['total'] += count
            # rows per status per severity, so the inbox's severity filter can
            # ask "does this type have warnings in this status". severity_max
            # alone hid resolved errors and pending warnings under an error
            # (review 5 R5-L-3)
            by_sev = group['severities'].setdefault(status or 'pending', {})
            sev_key = severity or 'info'
            by_sev[sev_key] = by_sev.get(sev_key, 0) + count
            # Severity of the group = the worst PENDING row in it. A cleared
            # error must not keep a group flagged red forever.
            if status == 'pending' and rank.get(severity, 2) < rank.get(group['severity_max'], 2):
                group['severity_max'] = severity or 'info'
            if last_seen and (group['last_seen'] is None or last_seen > group['last_seen']):
                group['last_seen'] = last_seen

        if groups.get('native_duplicate_tracks', {}).get('pending'):
            # #2179: how many open duplicates a Keep Best all leaves for a person
            # counted in sql: the groups load often, and parsing every
            # finding's details here would grow with the library
            groups['native_duplicate_tracks']['needs_you'] = self._needs_you_count(
                job_id=job_id, severity=severity)
        for finding_type, group in groups.items():
            group['job_ids'] = sorted(jobs_by_type.get(finding_type, ()))
            group['manual_conflicts'] = manual_by_type.get(finding_type, 0)
            if left_by_type.get(finding_type):
                group['needs_you'] = left_by_type[finding_type]
            group['art'] = art_by_type.get(finding_type, [])

        # Worst first, then biggest — the order you would actually work in.
        return sorted(
            groups.values(),
            key=lambda g: (rank.get(g['severity_max'], 2), -g['pending'], g['finding_type']),
        )

    def _save_applied(self, finding_id: int, changes: list) -> None:
        """Keep what a fix changed on the finding: each value before and after.

        This is the row's history, and what Undo puts back. json_set, because
        the tag scan rewrites this same details column while a fix is running
        and a read-then-write here would drop one side.
        """
        conn = None
        try:
            conn = self.db._get_connection()
            conn.execute(
                "UPDATE repair_findings SET details_json = json_set("
                "json_remove(COALESCE(details_json, '{}'), '$.undone'), '$.applied', json(?)) WHERE id = ?",
                (json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'changes': changes}), finding_id))
            conn.commit()
        except Exception as e:  # noqa: BLE001 - the fix itself already succeeded
            logger.warning("Could not record what finding %s changed: %s", finding_id, e)
        finally:
            if conn:
                conn.close()

    def undo_finding(self, finding_id: int) -> dict:
        """Put back the tags a fix changed, and reopen the finding.

        Works from the before values the fix recorded. A cover that was
        embedded stays: the old picture was not kept. A tag that was empty
        before is removed again where the writer can; the rest are named in
        ``kept``.
        """
        conn = None
        try:
            conn = self.db._get_connection()
            row = conn.execute(
                "SELECT status, entity_id, details_json FROM repair_findings WHERE id = ?",
                (finding_id,)).fetchone()
        finally:
            if conn:
                conn.close()
        if not row:
            return {'success': False, 'error': 'Finding not found'}
        status, entity_id, details_json = row[0], row[1], row[2]
        details = json.loads(details_json) if details_json else {}
        changes = (details.get('applied') or {}).get('changes') or []
        # what the library's album said before goes back after the files (#3217)
        albums = [c['library'] for c in changes if c.get('library')]
        changes = [c for c in changes if not c.get('library')]
        # 'pending' too: a bulk fill leaves the finding open for what differs
        if status not in ('resolved', 'pending') or not (changes or albums):
            return {'success': False, 'error': 'Nothing recorded to undo for this finding'}

        from core.library2.retag import _persist_file_tags
        from core.library2.tag_cache import read_tag_snapshot
        from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
        from core.tag_writer import restore_tag_fields
        # resolve every file first: a half-undone track is worse than none
        targets = []
        for change in changes:
            resolved, _ = self._resolve_finding_path(entity_id, change.get('path'))
            if not resolved or not os.path.exists(resolved):
                return {'success': False,
                        'error': f"File no longer on disk: {os.path.basename(change.get('path') or '')}"}
            keys = hand_tagged_path_keys(self.db)
            if is_hand_tagged_path(change.get('path'), keys) or is_hand_tagged_path(resolved, keys):
                return {'success': False, 'error': 'This file is hand-tagged now, so its tags were left alone'}
            targets.append((change, resolved))
        restored, kept, cover_left = [], [], False
        for change, resolved in targets:
            before = {f['key']: f.get('before_values', f.get('before'))
                      for f in change.get('fields') or [] if f.get('key')}
            cover_left = cover_left or bool(change.get('cover'))
            if not before:
                continue
            result = restore_tag_fields(resolved, before)
            if not result.get('success'):
                return {'success': False, 'retryable': True,
                        'error': result.get('error') or 'The old tags could not be written back'}
            restored.extend(result.get('restored_fields') or [])
            kept.extend(result.get('kept_fields') or [])
        for album in albums:
            from core.library2 import one_genre
            one_genre.take_back(self.db, album)
            restored.append('genre')
        conn = None
        try:
            conn = self.db._get_connection()
            conn.execute(
                "UPDATE repair_findings SET status = 'pending', user_action = NULL, resolved_at = NULL, "
                "last_error = NULL, updated_at = CURRENT_TIMESTAMP, details_json = json_set("
                "json_remove(COALESCE(details_json, '{}'), '$.applied'), '$.undone', json(?)) WHERE id = ?",
                (json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'kept': sorted(set(kept)),
                             'cover_left': cover_left}), finding_id))
            conn.commit()
            _findings_put_back()
        finally:
            if conn:
                conn.close()
        for change, resolved in targets:
            if change.get('file_id'):
                try:
                    _persist_file_tags(self.db, int(change['file_id']), read_tag_snapshot(resolved),
                                       self._config_manager)
                except Exception as e:  # noqa: BLE001 - the tags are back; the cache catches up on the next scan
                    logger.debug("tag cache refresh after undo failed for %s: %s", resolved, e)
        return {'success': True, 'restored': sorted(set(restored)), 'kept': sorted(set(kept)),
                'cover_left': cover_left}

    def reopen_finding(self, finding_id: int) -> bool:
        """Put a resolved/dismissed finding back to pending.

        The undo half of dismiss. Dismiss is permanent by design (the dedup
        never raises that finding again), which is only safe to offer freely
        if it can be taken back. Clears resolved_at so the recurrence grace
        does not then suppress the very row we just revived.
        """
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE repair_findings
                SET status = 'pending', user_action = NULL, resolved_at = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status IN ('resolved', 'dismissed')
            """, (finding_id,))
            conn.commit()
            _findings_put_back()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("Error reopening finding %s: %s", finding_id, e)
            return False
        finally:
            if conn:
                conn.close()

    def reopen_findings_bulk(self, job_id: str = None, finding_type: str = None,
                             severity: str = None) -> int:
        """Reopen all dismissed findings, optionally filtered.

        The bulk undo for dismiss — e.g. reopening 10k+ dismissed BPM
        findings at once. Only touches dismissed rows; resolved findings
        represent completed work and are never reopened in bulk.
        Returns the number of findings reopened. ``severity`` is the inbox's
        severity filter: reopen only what the row counted (review 5 W3-TT).
        """
        # Guard against empty-string filters silently becoming unfiltered
        if job_id == "" or finding_type == "" or severity == "":
            logger.warning("Bulk reopen called with empty filter, refusing")
            return 0
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            query = """
                UPDATE repair_findings
                SET status = 'pending', user_action = NULL, resolved_at = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE status = 'dismissed'
            """
            params = []
            if job_id:
                query += " AND job_id = ?"
                params.append(job_id)
            if finding_type:
                query += " AND finding_type = ?"
                params.append(finding_type)
            if severity:
                query += " AND severity = ?"
                params.append(severity)
            # only the library picked in the header (review 5 W3-TT-1)
            library = _findings_library_clause()
            if library:
                query += f" AND {library}"
            cursor.execute(query, params)
            conn.commit()
            _findings_put_back()
            count = cursor.rowcount
            logger.info("Reopened %d dismissed findings (job_id=%s, finding_type=%s)",
                        count, job_id, finding_type)
            return count
        except Exception as e:
            logger.error("Error bulk reopening findings: %s", e)
            return 0
        finally:
            if conn:
                conn.close()

    def library_visibility_preflight(self, sample_size: int = 200) -> tuple:
        """Can this process actually SEE the library the catalogue describes?

        Samples stored track paths and resolves them the same way every repair
        job does. When almost none resolve, the catalogue and the filesystem are
        different worlds — Navidrome with "Report Real Path" off, or a Docker
        mount that isn't there — and a LIVE file-writing job must not run: it
        would rearrange (or quarantine) a library it is blind to. Same idea as
        the dead-file cleaner's mass-false-positive guard, applied BEFORE a job
        that moves files instead of after one that only reports.

        Returns ``(ok, detail)``. Errs on the side of running: an unreadable DB
        or a tiny library never blocks a job the user asked for.
        """
        try:
            conn = self.db._get_connection()
            try:
                # The native catalogue, not legacy `tracks`: that table is empty
                # on this branch, so the sample came back with zero rows, fell
                # under the floor below and returned "visible" every time —
                # a guard that can never fire is not a guard.
                rows = conn.execute(
                    "SELECT path AS file_path FROM lib2_track_files "
                    "WHERE path IS NOT NULL AND path != '' "
                    "AND COALESCE(file_state, 'active') = 'active' "
                    "ORDER BY RANDOM() LIMIT ?",
                    (int(sample_size),)).fetchall()
            finally:
                conn.close()
        except Exception as e:
            logger.debug("Visibility preflight skipped (db read failed): %s", e)
            return True, ''
        # Below this size a poor resolve rate can be real (a hand-broken library),
        # and the stakes are small anyway. Mirrors the dead-file cleaner's floor.
        if len(rows) < 25:
            return True, ''
        download_folder = None
        if self._config_manager:
            download_folder = self._config_manager.get('soulseek.download_path', '')
        resolved = 0
        for row in rows:
            raw = row['file_path'] if not isinstance(row, tuple) else row[0]
            hit = _resolve_file_path(raw, self.transfer_folder, download_folder,
                                     config_manager=self._config_manager)
            if hit and os.path.exists(hit):
                resolved += 1
        fraction = resolved / len(rows)
        if fraction >= 0.5:
            return True, ''
        # `_path_mapping_hint` lives in this module here; the dead-file cleaner's
        # copy went with its rewrite onto the native scan.
        return False, (
            f"Refused to run live: only {resolved} of {len(rows)} sampled tracks "
            f"resolve to files on disk, so SoulSync cannot see the library the "
            f"catalogue describes and a live run would move or rewrite the wrong "
            f"files. Fix the path mapping, run a deep scan, then try again. "
            f"{_path_mapping_hint(self._config_manager)}"
        )

    def _job_runs_live(self, job) -> bool:
        """Whether this job's next run will WRITE (dry_run off, or Re-tag's auto_apply on)."""
        try:
            settings = (self.get_job_config(job.job_id) or {}).get('settings') or {}
            if 'auto_apply' in settings:
                return settings['auto_apply'] is True and settings.get('dry_run') is not True
            return not settings.get('dry_run', True)
        except Exception:
            return False

    #: what the metadata history can take back, or nothing at all
    _TAKEN_BACK = frozenset({'none', 'observe', 'metadata', 'artwork'})

    def changes_without_asking(self, job_id: str) -> List[str]:
        """What a run of this job, as it is set now, changes without filing a
        finding first and nothing can simply take back (``library_v2_effects``
        words: files, tags, what is wanted). Empty: it files findings, or only
        corrects SoulSync's own data."""
        self._ensure_jobs_loaded()
        job = self._jobs.get(job_id)
        if job is None:
            return []
        settings = self.get_job_config(job_id).get('settings') or {}
        if 'dry_run' in settings or 'auto_apply' in settings:
            alone = self._job_runs_live(job)
        else:
            alone = job.auto_fix or any(
                settings.get(key) is True for key in ('save_directly', 'auto_merge_catalogue'))
        return sorted(job.library_v2_effects - self._TAKEN_BACK) if alone else []

    def retire_vanished_findings(self, job_id: str, only_paths=None) -> int:
        """Close this job's pending findings whose file is no longer on disk.

        A finding carries its own snapshot of a path, and nothing ever closed one
        after the file moved, was replaced or was deleted. The stale snapshot
        stayed in the list with a Fix button that could only fail — reported as
        Corrupt Audio findings naming files that no longer existed by the time
        the user looked.

        The trap a sweep like this has to avoid is retiring findings because THIS
        process cannot see the library. A Docker install whose catalogue holds
        the media server's paths ("/music/…") resolves nothing locally, and a
        naive "the file is not there" test would wipe every finding it has. So a
        finding is retired only when its CONTAINING FOLDER is right there and the
        file is not: the folder is the proof that we are looking at the real
        library and the file really did go away.

        ``only_paths`` limits it to the findings of those files (a scoped run).

        Returns the number retired. Best-effort — a maintenance sweep must never
        be the reason a scan reports failure.
        """
        conn = None
        retired = 0
        try:
            conn = self.db._get_connection()
            marks = ','.join('?' for _ in _ABSENCE_IS_THE_FINDING)
            sql = ("SELECT id, file_path FROM repair_findings "
                   "WHERE job_id = ? AND status = 'pending' "
                   "AND file_path IS NOT NULL AND file_path <> '' "
                   f"AND finding_type NOT IN ({marks})")
            params = [job_id, *sorted(_ABSENCE_IS_THE_FINDING)]
            if only_paths is not None:
                paths = sorted({str(p) for p in only_paths if p})
                rows = []
                for i in range(0, len(paths), 500):
                    part = paths[i:i + 500]
                    rows.extend(conn.execute(
                        sql + f" AND file_path IN ({','.join('?' for _ in part)})",
                        (*params, *part)).fetchall())
            else:
                rows = conn.execute(sql, params).fetchall()
            download_folder = None
            if self._config_manager:
                download_folder = self._config_manager.get('soulseek.download_path', '')
            # how a stored root maps to the disk is learned once and tried first
            # (as Re-tag itself does): each finding went through the resolver's
            # whole walk, 3+ hours for 940k of them after a Re-tag pass. a
            # remembered root only ever proves that a file is there; one it
            # does not find still gets the full search
            from core.library2.paths import _remember, _remembered, remembered_roots
            gone = []
            with remembered_roots():
                for row in rows:
                    if getattr(self, 'should_stop', False):
                        break      # each finding is judged alone: what is known so far holds
                    raw = row['file_path'] if not isinstance(row, tuple) else row[1]
                    finding_id = row['id'] if not isinstance(row, tuple) else row[0]
                    if _remembered(raw):
                        continue
                    found = _resolve_file_path(
                        raw, self.transfer_folder, download_folder,
                        config_manager=self._config_manager)
                    resolved = found or raw
                    if os.path.exists(resolved):
                        # exists(), not isfile(): a finding may legitimately name a
                        # DIRECTORY, and isfile() of one is False.
                        if found:
                            _remember(raw, found)
                        continue
                    parent = os.path.dirname(resolved)
                    if not parent or not os.path.isdir(parent):
                        continue      # the library itself is out of reach from here
                    gone.append(finding_id)
            for start in range(0, len(gone), 500):
                part = gone[start:start + 500]
                conn.executemany(
                    "UPDATE repair_findings SET status = 'resolved', "
                    "user_action = 'obsolete', resolved_at = CURRENT_TIMESTAMP, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    [(finding_id,) for finding_id in part])
                conn.commit()
                retired += len(part)
            if retired:
                logger.info("[%s] Retired %d finding(s) whose file is gone",
                            job_id, retired)
        except Exception as e:
            logger.debug("Vanished-findings sweep skipped for %s: %s", job_id, e)
        finally:
            if conn:
                conn.close()
        return retired

    def retire_tracked_orphan_findings(self) -> int:
        """Close pending orphan findings whose files were imported after detection.

        A completed scan reports only *new* orphans; it does not otherwise
        reconcile existing findings. Read the current catalogue here so a scan
        that finds zero orphans can retire its stale pending rows.
        """
        from core.repair_jobs.orphan_file_detector import (
            ALBUM_AND_NAME, is_tracked_path, known_file_suffixes,
        )

        try:
            suffixes = known_file_suffixes(self.db, ALBUM_AND_NAME)
            conn = self.db._get_connection()
            try:
                rows = conn.execute(
                    "SELECT id, file_path FROM repair_findings "
                    "WHERE job_id = 'orphan_file_detector' "
                    "AND finding_type = 'orphan_file' AND status = 'pending' "
                    "AND file_path IS NOT NULL AND file_path != ''"
                ).fetchall()
                tracked = [row[0] for row in rows
                           if os.path.isfile(row[1])
                           and is_tracked_path(row[1], suffixes)]
                if tracked:
                    conn.executemany(
                        "UPDATE repair_findings SET status = 'resolved', "
                        "user_action = 'already_tracked', resolved_at = CURRENT_TIMESTAMP, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ? AND status = 'pending'",
                        ((finding_id,) for finding_id in tracked),
                    )
                    conn.commit()
                    logger.info("Retired %d orphan finding(s) now tracked in the database",
                                len(tracked))
                return len(tracked)
            finally:
                conn.close()
        except Exception as e:
            logger.error("Could not reconcile tracked orphan findings: %s", e, exc_info=True)
            return 0

    def retire_unreachable_finding(self) -> int:
        """A Dead File Cleaner run that finished saw the library: the
        "files can't be reached" question it asked earlier is answered."""
        conn = None
        try:
            conn = self.db._get_connection()
            retired = conn.execute(
                "UPDATE repair_findings SET status = 'resolved', user_action = 'obsolete', "
                "resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                "WHERE job_id = 'dead_file_cleaner' AND finding_type = 'library_unreachable' "
                "AND status = 'pending'").rowcount
            if retired:
                conn.commit()
            return int(retired or 0)
        except Exception as e:
            logger.debug("Unreachable-library retire skipped: %s", e)
            return 0
        finally:
            if conn:
                conn.close()

    def _fix_library_unreachable(self, entity_type, entity_id, file_path, details):
        """#2005: the user says the unreachable files are deleted, not on a
        dropped mount. Confirm them missing and list them under Dead Files."""
        from core.repair_jobs.dead_file_cleaner import confirm_unreachable_gone
        return confirm_unreachable_gone(self.db, self._config_manager, self._create_finding)

    def retire_resolved_dead_file_findings(self) -> int:
        """Close pending dead_file findings that no longer describe a dead file.

        `retire_vanished_findings` skips `dead_file` because the absence is the
        finding. That left two kinds of finding that nothing ever closed: the
        track's row was deleted after the scan (a duplicate clean-up, a library
        refresh, a Fix on another finding), or the file is back or was never
        really gone (a re-download, a moved mount, a fixed path mapping).
        Either way the finding stayed pending with a Fix that deletes a row or
        re-downloads a track that is fine.

        Both tests are positive evidence: the catalogue track is gone, its
        file row at that path is no longer `missing_confirmed` (a rescan found
        it, a delete retired it, a repoint moved it), or the resolver the Dead
        File Cleaner itself flags with now finds the file. A library this
        process cannot see proves neither, so it retires nothing.
        Returns the number retired.
        """
        conn = None
        retired = 0
        try:
            conn = self.db._get_connection()
            rows = conn.execute(
                "SELECT id, entity_id, file_path FROM repair_findings "
                "WHERE job_id = 'dead_file_cleaner' AND finding_type = 'dead_file' "
                "AND status = 'pending'"
            ).fetchall()
            download_folder = None
            if self._config_manager:
                download_folder = self._config_manager.get('soulseek.download_path', '')
            done = []
            for finding_id, entity_id, file_path in (tuple(r) for r in rows):
                track_id = _lib2_id(entity_id)
                if track_id and (conn.execute(
                        "SELECT 1 FROM lib2_tracks WHERE id = ?", (track_id,)).fetchone() is None
                        or (file_path and conn.execute(
                            "SELECT 1 FROM lib2_track_files WHERE track_id = ? AND path = ? "
                            "AND file_state = 'missing_confirmed'",
                            (track_id, file_path)).fetchone() is None)):
                    done.append(finding_id)
                    continue
                if file_path and _resolve_file_path(
                        file_path, self.transfer_folder, download_folder,
                        config_manager=self._config_manager):
                    done.append(finding_id)
            for finding_id in done:
                conn.execute(
                    "UPDATE repair_findings SET status = 'resolved', "
                    "user_action = 'obsolete', resolved_at = CURRENT_TIMESTAMP, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'pending'",
                    (finding_id,),
                )
                retired += 1
            if retired:
                conn.commit()
                logger.info("[dead_file_cleaner] Retired %d dead-file finding(s) whose "
                            "track is gone or whose file is back", retired)
        except Exception as e:
            logger.debug("Dead-file retire sweep skipped: %s", e)
        finally:
            if conn:
                conn.close()
        return retired

    def resolve_finding(self, finding_id: int, action: str = None) -> bool:
        """Resolve a finding with an optional action."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE repair_findings
                SET status = 'resolved', user_action = ?, resolved_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (action, finding_id))
            conn.commit()
            from core.library2.validation import notify_changes
            notify_changes()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("Error resolving finding %s: %s", finding_id, e)
            return False
        finally:
            if conn:
                conn.close()

    def _locked_fix_refusal(self, job_id, entity_type, entity_id, file_path, details):
        """The answer a bulk fix gets for a finding on a locked album or
        artist, or None when nothing is locked."""
        try:
            from contextlib import closing
            from core.library2 import locks
            from core.repair_jobs import job_lock_scope

            with closing(self.db._get_connection()) as conn:
                held = locks.finding_lock(conn, job_lock_scope(job_id), entity_type,
                                          entity_id, file_path, details)
                if not held:
                    return None
                with locks.automation():
                    locks.blocks(held[0], held[1], held[2], self._job_label(job_id), conn=conn)
        except Exception as e:
            logger.debug("lock check for a fix skipped: %s", e)
            return None
        return {'success': False, 'locked': True, 'error': LOCKED_FIX_MESSAGE.format(what=held[0])}

    def fix_finding(self, finding_id: int, fix_action: str = None, explicit: bool = False,
                    unattended: bool = False) -> dict:
        """Execute the appropriate fix action for a finding, then mark it resolved.

        Args:
            finding_id: ID of the finding to fix
            fix_action: Optional action override (e.g. 'staging' or 'delete' for orphan files)
            explicit: True ONLY for a fix of the one finding in front of
                the user (their click on that finding's own Fix button,
                declared by the single-fix API route). It defaults to
                False on purpose: the incomplete-album fixer relies on it
                before wishlisting other artists' tracks from a
                compilation or soundtrack, so any caller that forgets
                the flag — a new bulk loop, an automation — gets the
                gated behavior, never the explicit one.
            unattended: the run fixes by itself (Fix all safe, the
                automation's "apply fixes when the scan ends", #2789). a
                fixer that could delete or move as a side effect skips that
                leg: what fixes itself never deletes.
        """
        # Refresh transfer folder from config before each fix — same logic as _run_next_job
        if self._config_manager:
            raw = self._config_manager.get('soulseek.transfer_path', './Transfer')
            self.transfer_folder = self._resolve_path(raw)

        conn = None
        claimed = False
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            # Claim the finding ATOMICALLY before running its handler. Reading
            # the row as pending and only transitioning it after the handler
            # returned left a window in which a background "Fix All" and a
            # user's single Fix click could both execute the same fix -- two
            # ffmpeg transcodes writing one output path, and a duplicate file
            # row from the SELECT/INSERT race in _link_new_output_file.
            # `status` deliberately stays 'pending' (see the fix_claimed_at
            # migration); a claim older than the timeout is treated as
            # abandoned so a crash mid-fix cannot wedge the row forever.
            cursor.execute(
                """UPDATE repair_findings
                      SET fix_claimed_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND status = 'pending'
                      AND (fix_claimed_at IS NULL
                           OR fix_claimed_at < datetime('now', ?))""",
                (finding_id, f'-{_FIX_CLAIM_TIMEOUT_MINUTES} minutes'),
            )
            if cursor.rowcount != 1:
                conn.commit()
                return {
                    'success': False,
                    'error': 'Finding not found, already resolved, or being fixed',
                }
            cursor.execute("""
                SELECT id, job_id, finding_type, entity_type, entity_id,
                       file_path, details_json
                FROM repair_findings WHERE id = ?
            """, (finding_id,))
            row = cursor.fetchone()
            conn.commit()
            if not row:
                return {'success': False, 'error': 'Finding not found or already resolved'}

            fid, job_id, finding_type, entity_type, entity_id, file_path, details_json = row
            details = json.loads(details_json) if details_json else {}
            conn.close()
            conn = None
            claimed = True

            # Pass fix_action through to handler via details
            if fix_action:
                details['_fix_action'] = fix_action

            # How this fix was asked for, stamped fresh on every run: the
            # flag lives only in this in-memory copy of the details, never
            # in the stored finding, so a finding row cannot carry an
            # explicit request from one run into a later bulk run.
            details['_explicit_single_fix'] = bool(explicit)
            details['_unattended'] = bool(unattended) and not explicit
            # which finding a move came from, for its journal row (#2829).
            # in memory only, like the two flags above
            details['_finding_id'] = fid

            # review 4 R4-C-4: an expired-download finding filed before G08-3
            # says 'track' with a download-history id; read as a track, the
            # bridge recomputed whichever unrelated song carries that id
            if finding_type == 'expired_download' and entity_type == 'track':
                entity_type = 'download'

            # #2046: a bulk run never fixes something a person reviewed and
            # locked. The finding stays open and says why; the same fix asked
            # for on the finding itself goes through.
            from core.library2 import locks
            from core.library2.field_history import written_by
            locked_result = None if explicit else self._locked_fix_refusal(
                job_id, entity_type, entity_id, file_path, details)
            if locked_result is not None:
                result = locked_result
            else:
                with (locks.user_action() if explicit else locks.automation()), \
                        written_by(f'repair:{job_id}', f'finding:{fid}'), \
                        locks.doing(self._job_label(job_id)):
                    # Dispatch fix by finding type
                    result = self._execute_fix(finding_type, entity_type, entity_id,
                                               file_path, details)
            # what the fix changed stays on the row, not in the reply
            changes = result.pop('changes', None)

            if result.get('success') and finding_type in FIX_OPPOSITES:
                # the other direction's open findings for these files were
                # judged against what this just changed: applied later they
                # would undo it. they settle as obsolete; the next run of
                # their job files them again if they still hold
                self._settle_opposite_tag_findings(finding_type, entity_id)
            if result.get('success'):
                try:
                    from core.library2.maintenance_sync import sync_repair_change

                    result['library_v2_sync'] = sync_repair_change(
                        self.db,
                        self._config_manager,
                        job_id=job_id,
                        finding_type=finding_type,
                        action=result.get('action', 'auto_fix'),
                        entity_type=entity_type,
                        entity_id=entity_id,
                        file_path=file_path,
                        details=details,
                        result=result,
                    )
                except Exception as sync_error:
                    logger.error(
                        "Finding %s applied but Library sync failed: %s",
                        finding_id, sync_error, exc_info=True,
                    )
                    result['library_v2_sync'] = {
                        'enabled': True,
                        'reason': 'error',
                        'error': str(sync_error),
                    }
                sync_state = result.get('library_v2_sync') or {}
                if sync_state.get('reason') == 'error':
                    # The physical mutation happened, but the catalogue is not
                    # converged. Keep the finding as the durable retry anchor.
                    result['success'] = False
                    result['error'] = (
                        'Repair applied, but Library sync failed; finding '
                        'left pending for retry'
                    )
                    result['retryable'] = True
                else:
                    # issues.md T-02: a repair that landed on disk but reached
                    # no catalogue row is NOT a full success. It stays resolved
                    # (some jobs legitimately have no lib2 subject, e.g. the
                    # empty-folder cleaner), but the caller must be able to
                    # tell "converged" from "file changed, catalogue untouched"
                    # instead of reading a bare success and assuming both.
                    if sync_state.get('converged') is False:
                        result['library_v2_converged'] = False
                        logger.warning(
                            "Finding %s (%s/%s) applied without a Library "
                            "subject (%s) — catalogue snapshots not refreshed",
                            finding_id, job_id, finding_type,
                            sync_state.get('reason'),
                        )
                    from core.library2.validation import verify_finding_change
                    verified = verify_finding_change(self.db, finding_type, entity_type, entity_id, file_path, details, self._config_manager)
                    if verified is False and result.get('left_for_review'):
                        # a bulk run filled the blank tags and left the ones
                        # that differ. the finding stays open for those, with
                        # no error on it, and what was written is kept so it
                        # can be shown and undone like any other fix
                        result['partial'] = True
                        self._set_finding_error(finding_id, None)
                        if changes:
                            self._save_applied(finding_id, changes)
                    elif verified is False:
                        # say what is still wrong when the fix knows, and put
                        # it in the log either way ("logs show nothing")
                        reason = result.pop('incomplete_reason', None)
                        result.update(success=False, error=reason or
                                      'Repair is incomplete or could not be verified; finding remains pending')
                        logger.warning("Finding %s (%s) applied but did not pass its own check: %s",
                                       finding_id, finding_type, result['error'])
                        self._set_finding_error(finding_id, result['error'])
                    else:
                        self.resolve_finding(finding_id, action=result.get('action', 'auto_fix'))
                        self._set_finding_error(finding_id, None)
                        if changes:
                            self._save_applied(finding_id, changes)
            elif result.get('stale'):
                # A finding about a vanished file can never succeed on retry.
                # Retire it; the next scan will raise a fresh finding for the
                # new path if the underlying issue still exists (#1143).
                self.resolve_finding(finding_id, action='obsolete')
                self._set_finding_error(finding_id, result.get('error'))
            else:
                # Keep the reason ON the row: the finding stays pending, and
                # without this the user is left with a row that silently
                # refuses to fix and no way to learn why.
                self._set_finding_error(finding_id, result.get('error'))

            return result

        except Exception as e:
            logger.error("Error fixing finding %s: %s", finding_id, e, exc_info=True)
            # keep the reason on the row, or the UI shows a finding that
            # won't fix and no reason why (#2624)
            try:
                self._set_finding_error(finding_id, str(e))
            except Exception as set_err:  # noqa: BLE001
                logger.debug("finding %s error not saved: %s", finding_id, set_err)
            return {'success': False, 'error': str(e)}
        finally:
            if conn:
                conn.close()
            # Release the claim on every path that leaves the row pending --
            # a failed fix, a sync error, or an exception. resolve_finding
            # already moved the row off `pending` in the success paths, so
            # clearing it there is a harmless no-op rather than a special case.
            if claimed:
                self._release_fix_claim(finding_id)

    def _release_fix_claim(self, finding_id: int) -> None:
        """Clear the in-progress marker set by :meth:`fix_finding`."""
        conn = None
        try:
            conn = self.db._get_connection()
            conn.execute(
                "UPDATE repair_findings SET fix_claimed_at = NULL WHERE id = ?",
                (finding_id,),
            )
            conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.debug("Could not release fix claim on %s: %s", finding_id, e)
        finally:
            if conn:
                conn.close()

    def _set_finding_error(self, finding_id: int, error: Optional[str]) -> None:
        """Record (or clear) why a finding's last fix attempt failed."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE repair_findings SET last_error = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (str(error)[:500] if error else None, finding_id))
            conn.commit()
        except Exception as e:
            logger.debug("Could not record fix error for finding %s: %s", finding_id, e)
        finally:
            if conn:
                conn.close()

    def get_finding_type_catalog(self) -> List[dict]:
        """Every finding type the system knows, with how the UI should treat it.

        One source of truth for fixability. The client kept its own list of 20
        types while this process had 29 handlers, so nine working fixes had no
        button (reachable only by a blanket Fix All) and two types that can
        NEVER be fixed still showed one. ``job_ids`` comes from the findings
        actually on record, so it reflects this install rather than a guess.
        """
        handlers = self._fix_handlers()
        jobs_by_type: Dict[str, List[str]] = {}
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT DISTINCT finding_type, job_id FROM repair_findings")
            for finding_type, job_id in cursor.fetchall():
                jobs_by_type.setdefault(finding_type, []).append(job_id)
        except Exception as e:
            logger.debug("Could not resolve job ids for finding types: %s", e)
        finally:
            if conn:
                conn.close()

        # Union of what we have metadata for, what we can fix, and what is
        # actually on record — a type missing from the meta table must still
        # be listed rather than vanish from the UI.
        slugs = set(FINDING_TYPE_META) | set(handlers) | set(jobs_by_type)
        choices = load_auto_fix_choices(getattr(self, '_config_manager', None))
        catalog = []
        for slug in sorted(slugs):
            meta = FINDING_TYPE_META.get(slug, {})
            fixable = slug in handlers
            # #2789: what approving does, and whether it fixes itself. a type
            # with no fix has no nature: there is nothing to approve
            nature = music_nature(slug) if fixable else None
            flags = nature_flags(nature)
            catalog.append({
                'type': slug,
                # text the person reads follows the request's language; `type`
                # and the flags stay raw for the code that branches on them
                'label': repair_i18n.finding_label(slug, meta),
                'verb': repair_i18n.finding_verb(slug, meta) if fixable else None,
                'fixable': fixable,
                **flags,
                'nature': nature,
                'safe': is_safe_flags(fixable, flags),
                'auto_fix': fixable and auto_fix_on(slug, choices),
                'auto_fix_default': fixable and auto_fix_on(slug, {}),
                'auto_fix_switch': fixable and can_switch_auto_fix(slug),
                # which way the fix goes, and the type that goes the other way:
                # only one of the two may fix itself
                **({'direction': FIX_DIRECTION_WORDS[slug]} if slug in FIX_DIRECTION_WORDS else {}),
                **({'auto_fix_opposite': FIX_OPPOSITES[slug]} if slug in FIX_OPPOSITES else {}),
                'job_ids': sorted(jobs_by_type.get(slug, [])),
                # the answers the fix takes as fix_action, where it asks one
                **({'choices': FIX_CHOICES[slug]} if fixable and slug in FIX_CHOICES else {}),
                # What the bulk-fix confirmation says for this type, where the
                # generic "moves or deletes files ... cannot be undone" is wrong.
                **({'confirm': repair_i18n.finding_confirm(slug, meta)} if meta.get('confirm') else {}),
            })
        return catalog

    def auto_fix_types(self) -> set:
        """#2789: the fixable types that fix themselves, by the person's
        switches or their defaults. what "Fix all safe" and the automation's
        "apply fixes when the scan ends" both run (``safe_only``); never a
        decision or a destructive type"""
        choices = load_auto_fix_choices(getattr(self, '_config_manager', None))
        return {t for t in self._fix_handlers() if auto_fix_on(t, choices)}

    def set_auto_fix(self, finding_type: str, on: bool) -> dict:
        """switch one type's "Fix automatically". only the types a person may
        switch are stored; a switch back to the default is dropped, so a
        default changed later still reaches them"""
        if finding_type not in self._fix_handlers():
            return {'success': False, 'error': f'No fix for finding type: {finding_type}'}
        if not can_switch_auto_fix(finding_type):
            return {'success': False, 'error': 'This one always waits for you: it decides '
                                              'something or removes files'}
        if not self._config_manager:
            return {'success': False, 'error': 'Settings are not available'}
        choices = load_auto_fix_choices(self._config_manager)

        def store(slug, value):
            if bool(value) == auto_fix_on(slug, {}):
                choices.pop(slug, None)
            else:
                choices[slug] = bool(value)

        other = FIX_OPPOSITES.get(finding_type)
        was_on = bool(other) and auto_fix_on(other, choices)
        store(finding_type, on)
        reply = {'success': True, 'type': finding_type, 'auto_fix': bool(on)}
        if on and other and can_switch_auto_fix(other):
            # the two directions would undo each other on every run: one only
            choices[other] = False
            if not auto_fix_on(other, {}):
                choices.pop(other, None)
            if was_on:
                label = repair_i18n.finding_label(other, FINDING_TYPE_META.get(other))
                reply['turned_off'] = other
                reply['note'] = repair_i18n.auto_fix_opposite_note(label)
        self._config_manager.set(AUTO_FIX_CONFIG_KEY, clean_auto_fix_choices(choices))
        return reply

    def _fix_handlers(self) -> dict:
        """Single source of truth for finding_type → fix handler.

        ``bulk_fix_findings`` derives its fixable-type set from these keys —
        it used to keep a second hardcoded tuple that silently fell behind
        (genre_cleanup / replaygain_retag findings matched Fix All's count
        but were skipped by the fix loop, so "Fixed 0 of N").

        A new handler follows docs/library-v2-data-flow.md: it changes the
        catalogue, commits, and hands the files on (``follow.follow_approved``
        or ``_follow_tags``), never through a tag codec or a file move of its
        own. The few that still write files are listed there under "Existing
        migration boundary", each with the reason; it is not a pattern to copy.
        """
        return {
            'dead_file': self._fix_dead_file,
            'library_unreachable': self._fix_library_unreachable,
            'orphan_file': self._fix_orphan_file,
            'track_number_mismatch': self._fix_track_number,
            'missing_cover_art': self._fix_missing_cover_art,
            'missing_artist_art': self._fix_missing_artist_art,
            'missing_lyrics': self._fix_missing_lyrics,
            # iss32-S01: restored with the job. Without these two the findings
            # would be visible and unfixable.
            'mbid_mismatch': self._fix_mbid_mismatch,
            'album_mbid_mismatch': self._fix_album_mbid_mismatch,
            'missing_replaygain': self._fix_missing_replaygain,
            'replaygain_retag': self._fix_missing_replaygain,   # #1060 — same analyze+write
            'zero_length_mp4': self._fix_zero_length_mp4,
            'untagged_download': self._fix_untagged_download,
            'expired_download': self._fix_expired_download,
            'empty_folder': self._fix_empty_folder,
            'metadata_gap': self._fix_metadata_gap,
            'album_tag_inconsistency': self._fix_album_tag_inconsistency,
            'file_tags_differ': self._fix_file_tags_differ,
            'album_genre_differs': self._fix_album_genre_differs,
            'compilation_track_origin': self._fix_compilation_track_origin,
            'artist_merge_made': self._fix_artist_merge_made,
            'artist_merge_doubt': self._fix_artist_merge_doubt,
            'provider_id_mismatch': self._fix_provider_id_mismatch,
            'artist_merged_by_mistake': self._fix_artist_merged_by_mistake,
            'path_mismatch': self._fix_path_mismatch,
            'missing_lossy_copy': self._fix_missing_lossy_copy,
            'unwanted_content': self._fix_unwanted_content,
            'acoustid_mismatch': self._fix_acoustid_mismatch,
            'quality_below_cutoff': self._fix_quality_below_cutoff,
            'quality_upgrade_review': self._fix_quality_profile_audit,
            'quality_format_not_targeted': self._fix_quality_profile_audit,
            'quality_unknown': self._fix_quality_profile_audit,
            'quality_upgrade': self._fix_legacy_quality_upgrade,
            'missing_discography_track': self._fix_legacy_discography_track,
            'missing_discography_release': self._fix_discography_release,
            'incomplete_album': self._fix_incomplete_album,
            'short_preview_track': self._fix_short_preview_track,
            'corrupt_audio': self._fix_corrupt_audio,
            'fake_lossless': self._fix_fake_lossless,
            'library_retag': self._fix_library_retag,
            'native_duplicate_tracks': self._fix_native_duplicate_review,
            'native_duplicate_releases': self._fix_native_catalogue_duplicate,
            'canonical_version': self._fix_canonical_version,
            'misfiled_song_repair': self._fix_misfiled_song,
            'wrong_recording': self._fix_metadata_integrity,
            'changed_release_facts': self._fix_metadata_integrity,
            'mass_metadata_change': self._fix_metadata_integrity,
            'genre_cleanup': self._fix_genre_cleanup,
            'genre_enrichment': self._fix_genre_enrichment,
            'comma_artist_split': self._fix_comma_artist_split,
            'stale_index_path': self._fix_stale_index_path,
            'suspect_album_tag': self._fix_suspect_album_tag,
            'bpm_backfill': self._fix_metadata_gap,
            'album_release_year_mismatch': self._fix_album_release_year_mismatch,
            'unknown_artist': self._fix_unknown_artist,
        }

    def _execute_fix(self, finding_type: str, entity_type: str, entity_id: str,
                     file_path: str, details: dict) -> dict:
        """Route a fix to the correct handler based on finding_type."""
        handler = self._fix_handlers().get(finding_type)
        if not handler:
            return {'success': False, 'error': f'No fix available for finding type: {finding_type}'}
        return handler(entity_type, entity_id, file_path, details)

    def _fix_native_catalogue_duplicate(self, entity_type, entity_id, file_path, details):
        from core.library2.catalogue_duplicates import SCHEMA, merge_catalogue_duplicate
        try:
            if (entity_type != 'album' or not str(entity_id or '').startswith('lib2:')
                    or details.get('schema') != SCHEMA):
                raise ValueError('A native release-duplicate review is required')
            native_id = int(str(entity_id).split(':', 1)[1])
            if native_id not in {int(a['album_id']) for a in details['albums']}:
                raise ValueError('Finding subject is outside this review')
            action = str(details.get('_fix_action') or '')
            if action == 'merge-proven':
                # many at once: nobody looked at this pair, so only one the
                # catalogue proves today, whatever the finding was filed with
                from core.library2.catalogue_duplicates import find_catalogue_duplicates
                now = find_catalogue_duplicates(self.db, album_ids=sorted(int(a['album_id']) for a in details['albums']))
                if not now or not now[0]['auto_merge_eligible']:
                    return {'success': False, 'skipped_by_design': True, 'needs_you': 'unproven_release',
                            'error': 'Not proven to be one release. Review it on its own.'}
                return merge_catalogue_duplicate(self.db, now[0], now[0]['recommended_album_id'], automatic=True)
            if not action.startswith('merge-'):
                raise ValueError('Select the release group to keep in the individual review')
            keeper = int(action.removeprefix('merge-'))
        except (KeyError, TypeError, ValueError) as exc:
            return {'success': False, 'error': str(exc)}
        return merge_catalogue_duplicate(self.db, details, keeper)

    def _fix_native_duplicate_review(self, entity_type, entity_id, file_path, details):
        """Approved native Keep Best; never interpret legacy IDs as file IDs."""
        from core.library2.duplicate_review import REVIEW_SCHEMA, apply_keep_best

        if (details.get('schema') != REVIEW_SCHEMA or entity_type != 'track'
                or not str(entity_id or '').startswith('lib2:')):
            return {'success': False, 'error': 'Native duplicate review required; legacy IDs cannot be applied'}
        try:
            native_id = int(str(entity_id).split(':', 1)[1])
            members = details.get('tracks') or []
            if native_id not in {int(row['track_id']) for row in members}:
                raise ValueError('Finding subject is not in this native duplicate review')
            keeper, confirm_recording, move = _duplicate_fix_action(details.get('_fix_action'))
        except (KeyError, TypeError, ValueError) as exc:
            return {'success': False, 'error': str(exc)}
        # #2179: in a bulk run a Keep Best that removes nothing is not a fix.
        # it resolved the finding like a dismiss; now it stays open, marked
        # with why, and the run counts it as needing you. a Keep Best on the
        # finding itself showed its plan first, so it still settles it
        bulk = not details.get('_explicit_single_fix')
        result = apply_keep_best(
            self.db, details, config_manager=self._config_manager,
            transfer_folder=self.transfer_folder, approved=True, keep_file_id=keeper,
            confirm_recording=confirm_recording, move_playlist_entries=move,
            require_removal=bulk,
        )
        if bulk and result.get('needs_you'):
            result['skipped_by_design'] = True
        return result

    def duplicate_finding_preview(self, finding_id: int, action: str = '') -> Optional[dict]:
        """#2172: what Keep Best would do for one duplicate finding, changing
        nothing. ``action`` is the same string a fix sends"""
        from core.library2.duplicate_review import preview_keep_best
        details = self._finding_details(finding_id, 'native_duplicate_tracks')
        if details is None:
            return None
        try:
            keeper, confirm_recording, move = _duplicate_fix_action(action or 'keep_best')
        except (TypeError, ValueError) as exc:
            return {'success': False, 'error': str(exc)}
        return preview_keep_best(
            self.db, details, config_manager=self._config_manager, keep_file_id=keeper,
            confirm_recording=confirm_recording, move_playlist_entries=move)

    def _needs_you_count(self, job_id: str = None, severity: str = None) -> int:
        """#2179: open duplicates a Keep Best all leaves for a person, by the
        sql twin of keep_best_blockers. 0 when it can't be read"""
        where = ["status = 'pending'", _NEEDS_YOU_SQL]
        params: List[Any] = []
        if job_id:
            where.append("job_id = ?")
            params.append(job_id)
        if severity:
            where.append("severity = ?")
            params.append(severity)
        library = _findings_library_clause()
        if library:
            where.append(library)
        conn = None
        try:
            conn = self.db._get_connection()
            row = conn.execute(
                f"SELECT COUNT(*) FROM repair_findings WHERE {' AND '.join(where)}",
                params).fetchone()
            return int(row[0] or 0) if row else 0
        except Exception as e:  # noqa: BLE001 - a count is not worth a 500
            logger.debug("Keep Best needs-you count unavailable: %s", e)
            return 0
        finally:
            if conn:
                conn.close()

    def keep_best_summary(self, job_id: str = None, severity: str = None,
                          finding_ids: List[int] = None) -> Optional[dict]:
        """#2179: what a bulk Keep Best over the open duplicate findings (in
        this view, or these ids) would do before it runs: how many go
        through, how many need you and why, with moving playlist entries off
        and on. None when they could not be read"""
        from core.library2.duplicate_review import keep_best_summary
        where = ["status = 'pending'", "finding_type = 'native_duplicate_tracks'"]
        params: List[Any] = []
        if job_id:
            where.append("job_id = ?")
            params.append(job_id)
        if severity:
            where.append("severity = ?")
            params.append(severity)
        if finding_ids:
            where.append(f"id IN ({_JSON_IDS})")
            params.append(_json_ids(finding_ids))
        library = _findings_library_clause()
        if library:
            where.append(library)
        conn = None
        try:
            conn = self.db._get_connection()
            rows = conn.execute(
                f"SELECT details_json FROM repair_findings WHERE {' AND '.join(where)}",
                params).fetchall()
        except Exception as e:  # noqa: BLE001 - a count is not worth a 500
            logger.debug("Keep Best summary unavailable: %s", e)
            return None
        finally:
            if conn:
                conn.close()
        details = []
        for (raw,) in rows:
            try:
                value = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                value = {}
            details.append(value if isinstance(value, dict) else {})
        return keep_best_summary(details)

    def _fix_suspect_album_tag(self, entity_type, entity_id, file_path, details):
        """A suspect album tag is fixed by picking the right release, which
        only the Re-identify modal does: it searches, the user picks, and
        /api/reidentify/apply re-files the file. A bulk fix has nothing to
        pick with, so it says where to go.

        Upstream's handler also took a ``source:track_id`` fix action and
        called the re-identify helpers directly — with signatures they do not
        have, so it could only fail. Nothing sends that action; it is not
        carried over."""
        # skipped by design: a Fix All can never do these, so it doesn't count
        # them as failed on every run (#2624)
        return {
            'success': False,
            'skipped_by_design': True,
            'error': 'Please use the Re-identify button to select the target album release.',
        }

    def _fix_stale_index_path(self, entity_type, entity_id, file_path, details):
        """pathdrift25-01 — repoint one index row at the file it describes.

        Index-only: the proposal named a file that is already on disk, so this
        moves nothing. Ambiguous findings carry no proposal and stay
        unfixable on purpose — the operator resolves those by renaming or by
        re-running the scan, never by the worker guessing."""
        file_id = _lib2_id(entity_id)
        if file_id is None:
            return {'success': False, 'error': 'Finding has no Library file id'}
        proposed = str((details or {}).get('proposed_path') or '').strip()
        if not proposed:
            return {'success': False,
                    'error': 'Finding is ambiguous — no single file was proposed'}
        from core.library2.path_drift import apply_path_drift_fix

        result = apply_path_drift_fix(
            self.db, file_id, proposed, config_manager=self._config_manager,
        )
        if result.get('success'):
            logger.info("Stale index path repointed: file %s -> %s",
                        file_id, result.get('path'))
            return {
                'success': True,
                'action': 'path_repointed',
                'message': f'Index now points at {os.path.basename(proposed)}',
                'library_v2_path': result.get('path'),
            }
        return result

    def _fix_genre_cleanup(self, entity_type, entity_id, file_path, details):
        """#1057 — rewrite a stored genre list to only its whitelisted genres.

        Removal-only: stores exactly the ``kept_genres`` the finding showed the
        user; never invents or substitutes. An all-off-whitelist entity ends up
        with NULL (no genres) — strict means strict, and the finding said so."""
        kept = details.get('kept_genres')
        if not isinstance(kept, list):
            return {'success': False, 'error': 'Finding has no kept_genres list'}
        # T-11: native findings name a lib2 row. The native columns are
        # NOT NULL DEFAULT '[]', so "no genres left" is an empty list there,
        # not the legacy NULL.
        native_id = _lib2_id(entity_id)
        if native_id is None:
            return _stale_legacy_subject(entity_id) or {
                'success': False, 'error': 'Finding has no Library entity id'}
        table = {'artist': 'lib2_artists', 'album': 'lib2_albums'}.get(entity_type)
        row_id, value = native_id, json.dumps(kept)
        if table is None:
            return {'success': False, 'error': f'Unsupported entity type: {entity_type}'}
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            # locked: the next server scan or provider refresh must not put
            # back what the cleanup removed (upstream 8f97aafbb)
            cursor.execute(f"UPDATE {table} SET genres = ?, genres_locked = 1 WHERE id = ?", (value, row_id))  # noqa: S608 - table from fixed map
            if cursor.rowcount == 0:
                conn.commit()
                return {'success': False, 'error': f'{entity_type} {entity_id} no longer exists'}
            conn.commit()
            removed = details.get('removed_genres') or []
            logger.info("Genre cleanup: %s %s — removed %d off-whitelist genre(s)",
                        entity_type, entity_id, len(removed))
            return {'success': True, 'action': 'genres_cleaned'}
        except Exception as e:
            logger.error("Genre cleanup fix failed for %s %s: %s", entity_type, entity_id, e)
            return {'success': False, 'error': str(e)}
        finally:
            if conn:
                conn.close()

    def _fix_genre_enrichment(self, entity_type, entity_id, file_path, details):
        """Merge scanned additions with current genres without deleting anything."""
        additions = details.get('added_genres')
        table = {'artist': 'lib2_artists', 'album': 'lib2_albums'}.get(entity_type)
        if not isinstance(additions, list) or table is None:
            return {'success': False, 'error': 'Invalid genre enrichment finding'}
        # #2552: an ambiguous genre needs the user to say which one they meant.
        # 'genre:<name>' adds that one, only if the finding offered it.
        # 'keep' closes the finding with nothing changed
        action = str(details.get('_fix_action') or '')
        if action == 'keep':
            return {'success': True, 'action': 'genres_kept'}
        if action.startswith('genre:'):
            from core.genre_filter import _normalize_for_match as _gnorm
            want = _gnorm(action[len('genre:'):])
            offered = {}
            for item in details.get('ambiguous_genres') or []:
                for cand in (item.get('candidates') or []) if isinstance(item, dict) else []:
                    offered.setdefault(_gnorm(cand), cand)
            for cand in additions:
                offered.setdefault(_gnorm(cand), cand)
            if not want or want not in offered:
                return {'success': False, 'error': "That genre isn't one this finding offered"}
            additions = [offered[want]]
        elif not additions:
            return {'success': False, 'error': 'Pick which genre this one is, or keep it as it is',
                    'needs_pick': True}
        native_id = _lib2_id(entity_id)
        if native_id is None:
            return _stale_legacy_subject(entity_id) or {
                'success': False, 'error': 'Finding has no Library entity id'}
        conn = None
        try:
            conn = self.db._get_connection(); cur = conn.cursor()
            cur.execute(f"SELECT genres FROM {table} WHERE id = ?", (native_id,))
            row = cur.fetchone()
            if not row:
                conn.close(); return {'success': False, 'error': f'{entity_type} {entity_id} no longer exists'}
            from core.metadata.genre_enrichment import parse_values
            from core.genre_filter import _normalize_for_match
            current = parse_values(row[0]); seen = {_normalize_for_match(g) for g in current}
            for genre in additions:
                if genre and _normalize_for_match(genre) not in seen:
                    current.append(genre); seen.add(_normalize_for_match(genre))
            cur.execute(f"UPDATE {table} SET genres = ?, genres_locked = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (json.dumps(current), native_id))
            conn.commit(); conn.close()
            return {'success': True, 'action': 'genres_applied'}
        except Exception as e:
            logger.error("Genre enrichment fix failed for %s %s: %s", entity_type, entity_id, e)
            try:
                conn.close()
            except Exception as close_err:   # noqa: BLE001 — the real error is already logged above
                logger.debug("Genre enrichment: connection close failed: %s", close_err)
            return {'success': False, 'error': str(e)}

    def _fix_comma_artist_split(self, entity_type, entity_id, file_path, details):
        """Heal the selected catalogue credits, commit, then use scoped retag.

        No direct tag codec or save here. A failed tag projection leaves the
        catalogue healed and the finding retryable. File paths in older
        findings are resolved through the catalogue, never arbitrary writes.
        """
        if (_lib2_id(entity_id) is None and not details.get('library_v2_native')
                and not (details.get('library_v2') or {}).get('track_ids')):
            return _stale_legacy_subject(entity_id) or {
                'success': False, 'error': 'Finding has no Library subject'}
        parts = details.get('split_artists')
        combined = details.get('combined_name') or details.get('artist_name')
        if not isinstance(parts, list) or len(parts) < 2 or not combined:
            return {'success': False, 'error': 'Finding has no split_artists list'}
        parts = [str(p).strip() for p in parts if str(p).strip()]
        if len(parts) < 2:
            return {'success': False, 'error': 'Finding has no split_artists list'}
        # #2150: the user corrects the finding. "keep_whole" says the whole
        # credit is one artist, "split:A; B" is their own split of it. a name
        # they join is remembered, so no splitter takes it apart again.
        from core.repair_jobs.comma_artist_splitter import custom_split_parts
        action = str(details.get('_fix_action') or '')
        if action == 'keep_whole' or action.startswith('split:'):
            if action == 'keep_whole':
                parts, joined = [combined.strip()], [combined.strip()]
            else:
                try:
                    parts, joined = custom_split_parts(combined, action[len('split:'):])
                except ValueError as e:
                    return {'success': False, 'error': str(e)}
            if joined:
                from core.imports.collab_artist import remember_kept_whole_names
                try:
                    remember_kept_whole_names(joined, self._config_manager)
                except Exception as e:  # noqa: BLE001 - said once, nothing written yet
                    logger.error("Could not save keep-whole names %s: %s", joined, e)
                    return {'success': False, 'error': 'Could not save the name, nothing was changed'}
            if len(parts) < 2:
                return {'success': True, 'action': 'kept_whole',
                        'message': f'"{parts[0]}" stays one artist and won\'t be split again'}
        else:
            if details.get('needs_confirmation') and not details.get('_explicit_single_fix'):
                # names alone proposed it: only the user's own click splits it
                return {'success': False, 'skipped_by_design': True,
                        'error': SPLIT_NEEDS_CONFIRMATION}
            broken = self._comma_split_breaks_a_name(combined, parts)
            if broken:
                # filed before the name was known as one artist (an older
                # scan made "K", "DA" out of "K/DA"): never write fragments
                return {'success': False, 'error': (
                    f'"{broken}" is one artist. Run Split Artists again for a fresh split, '
                    f'or edit the split')}

        from contextlib import closing
        from core.library2.native_enrich import heal_combined_artist, split_confirmed

        wanted = split_projection(self._config_manager)
        if details.get('_unattended'):
            # #2789: a split that fixes by itself only heals the catalogue and
            # asks Re-tag; it never queues Reorganize, which could move files
            wanted = {**wanted, 'reorganize': False}
        try:
            with closing(self.db._get_connection()) as conn:
                artist_id = self._comma_split_artist(conn, entity_id, details, combined)
                if artist_id is None:
                    # no artist row carries the combined name any more: the
                    # catalogue is split already (an older finding read the
                    # tags). what is left is the files, Re-tag's to compare
                    track_ids = self._comma_split_tracks(conn, entity_id, details)
                    projected = self.request_projection(
                        track_ids, retag=wanted['retag'], reorganize=False,
                        reason=f'Split Artists "{combined}"')
                    return {'success': True, 'action': 'catalogue_already_split', 'fixed': 0,
                            'projection': projected,
                            'message': ('The library already credits these artists separately'
                                        + _projection_note(projected))}
                if (not action.startswith('split:') and not details.get('_explicit_single_fix')
                        and not split_confirmed(conn, artist_id, parts)):
                    return {'success': False, 'skipped_by_design': True,
                            'error': SPLIT_NEEDS_CONFIRMATION}
                healed = heal_combined_artist(
                    conn, artist_id, parts, lead=details.get('primary_artist'),
                    reason='Split Artists')
                if healed is None:
                    return {'success': False, 'stale': True,
                            'error': f'"{combined}" no longer splits into these artists'}
                if healed.get('refused'):
                    why = ('a name you set by hand' if healed['refused'] == 'manual'
                           else 'a metadata lock')
                    return {'success': False, 'healing': healed,
                            'error': f'"{combined}" is protected by {why}; nothing was changed'}
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            logger.error('Artist split failed: %s', exc)
            return {'success': False, 'error': str(exc)}
        # the catalogue change stands; the projection writers check the files
        projected = self.request_projection(
            healed['track_ids'], **wanted, reason=f'Split Artists "{combined}"')
        return {'success': True, 'action': 'artists_split', 'catalogue_healed': True,
                'fixed': len(healed['track_ids']), 'healing': healed, 'projection': projected,
                'message': (f'"{combined}" split into {len(healed["component_ids"])} artists'
                            + _projection_note(projected))}

    def _comma_split_artist(self, conn, entity_id, details, combined):
        """the catalogue artist a split finding is about: the finding's own
        artist, else an artist it names, while it still carries the combined
        name. None when no row does any more."""
        from core.matching.artist_credit import name_key
        candidates = []
        native_id = _lib2_id(entity_id)
        if native_id is not None and str(entity_id).startswith('lib2:') and \
                (details.get('library_v2_native') or details.get('db_artist_id')):
            candidates.append(native_id)
        linked = details.get('library_v2') or {}
        for value in [details.get('db_artist_id'), *(linked.get('artist_ids') or [])]:
            try:
                candidates.append(int(value))
            except (TypeError, ValueError):
                pass
        want = name_key(combined)
        for artist_id in candidates:
            # the row itself, never its canonical artist: a combined row a
            # heal left as an alias of the lead must not point the split at
            # the lead (Alpha healed as "Alpha & Beta")
            row = conn.execute(
                "SELECT id, name FROM lib2_artists WHERE id=? AND canonical_artist_id IS NULL",
                (artist_id,)).fetchone()
            if row and name_key(row[1]) == want:
                return int(row[0])
        row = conn.execute(
            "SELECT id FROM lib2_artists WHERE canonical_artist_id IS NULL "
            "AND LOWER(TRIM(name)) = LOWER(TRIM(?)) ORDER BY id LIMIT 1", (combined,)).fetchone()
        return int(row[0]) if row else None

    def _comma_split_tracks(self, conn, entity_id, details):
        """the tracks an older split finding named: its track / file ids, its
        file paths"""
        linked = details.get('library_v2') or {}
        tracks = {int(t) for t in linked.get('track_ids') or [] if str(t).isdigit()}
        file_ids = [int(f) for f in linked.get('file_ids') or [] if str(f).isdigit()]
        paths = [f.get('file_path') if isinstance(f, dict) else f
                 for f in (details.get('all_files') or details.get('files') or [])]
        for column, values in (('id', file_ids), ('path', [p for p in paths if p])):
            if values:
                marks = ','.join('?' for _ in values)
                tracks |= {int(r[0]) for r in conn.execute(
                    f"SELECT track_id FROM lib2_track_files WHERE {column} IN ({marks})", values)}
        return sorted(tracks)

    def _comma_split_breaks_a_name(self, combined, parts):
        """the first name in ``combined`` that is one artist (kept whole by
        the user, or identified in the library) but that ``parts`` breaks
        up. '' when the split leaves every such name whole (#2150)."""
        from core.library2.artist_lookup import credit_knowledge
        from core.matching.artist_credit import known_act_keys, name_key as _key, split_names

        keys = known_act_keys(self._config_manager)
        conn = None
        try:
            conn = self.db._get_connection()

            whole = _key(combined)
            is_act = credit_knowledge(conn)["is_act"]

            def _known(name):
                if _key(name) in keys:
                    return True
                # the combined artist's own row vouches for nothing: its id may
                # be one it picked up by name ("Øneheart, Malek"), and the scan
                # already weighed it (the album's artist inside the name wins)
                return _key(name) != whole and is_act(name)

            have = {_key(p) for p in parts}
            for name in split_names(combined, known=_known):
                if _key(name) not in have and _known(name):
                    return name
        except Exception as e:  # noqa: BLE001 - the scan already checked, don't block on this
            logger.debug("split check failed for %r: %s", combined, e)
        finally:
            if conn is not None:
                conn.close()
        return ''

    def _fix_misfiled_song(self, entity_type, entity_id, file_path, details):
        from core.repair_jobs.misfiled_song_repair import apply_suggestion
        return apply_suggestion(self.db, self._config_manager, entity_type, entity_id, details)

    def _fix_metadata_integrity(self, entity_type, entity_id, file_path, details):
        """Heal the catalogue; the projection jobs look at the files after."""
        from core.repair_jobs.metadata_integrity import apply
        out = apply(self.db, entity_type, entity_id, details)
        if out.get('tracks'):
            out['projection'] = self.request_projection(out['tracks'], reason='Metadata Check')
            out['message'] += _projection_note(out['projection'])
        return out

    def _fix_canonical_version(self, entity_type, entity_id, file_path, details):
        """Apply an approved native edition review through the manual pin contract."""
        from core.library2.edition_review import apply_edition_proposal
        return apply_edition_proposal(self.db, entity_id, details)

    def _fix_expired_download(self, entity_type, entity_id, file_path, details):
        """Apply an expired-origin finding through the cleaner's safe helper."""
        from core.repair_jobs.expired_download_cleaner import delete_origin_download

        entry = {
            'id': details.get('history_id') or entity_id,
            'file_path': details.get('file_path') or file_path,
        }
        if not entry['id']:
            return {'success': False, 'error': 'No history id in finding'}
        if details.get('rotated_out'):
            # a rotating playlist's song can come back before the finding is
            # approved (#2039). ask again before the file goes
            from core.repair_jobs.expired_download_cleaner import rotation_still_due
            if not rotation_still_due(self.db, self._config_manager, entry['id']):
                return {
                    'success': False,
                    'action': 'deleted_expired',
                    'error': ('Not deleted: this song is back in its playlist or is '
                              'kept now (played, favourited or in another playlist). '
                              'Dismiss this finding.'),
                }
        outcome = delete_origin_download(self.db, entry, self._config_manager)
        if outcome.get('error'):
            return {
                'success': False,
                'action': 'deleted_expired',
                'error': f"Could not delete file: {outcome['error']}",
            }
        verb = (
            'deleted file + entry' if outcome.get('file_deleted')
            else 'removed entry (file already gone)'
        )
        return {
            'success': True,
            'action': 'deleted_expired',
            'message': f'Expired download — {verb}',
        }

    @staticmethod
    def _legacy_quality_track_data(entity_id, details) -> Optional[dict]:
        """Rebuild a wishlist-ready payload from a migrated finding's details.

        Most preserved pre-V2 quality findings carry ``matched_track_data``,
        but the flag-only Quality Check scanner never pre-searched a match —
        those findings only ever knew the title and artist read off the file,
        and applying one failed with "No matched track in finding" every
        single time (reported twice upstream). The legacy row the finding
        names is no help either: a full refresh renumbered every legacy track
        id, and Library v2 is the catalogue now — so the details are the only
        source left.

        Both detail vocabularies are read, because the two producers
        disagreed: the scanner wrote ``expected_*``, the upgrade job wrote
        ``track_title``/``artist``. Reading only one set left the other's
        findings unresolvable.
        """
        details = details or {}

        def _pick(*keys, default=None):
            for key in keys:
                value = details.get(key)
                if value not in (None, ''):
                    return value
            return default

        track_name = _pick('track_title', 'expected_title', 'title')
        artist_name = _pick('artist', 'expected_artist', 'artist_name')
        if not track_name or not artist_name:
            # A wishlist entry built from "Unknown - Unknown" would search for
            # nothing and sit there forever, so refuse rather than queue
            # garbage.
            logger.warning(
                "Legacy quality finding %s has no usable track identity", entity_id)
            return None

        album_title = _pick('album_title', 'album', default='')
        source_id = _pick('spotify_track_id', 'itunes_track_id', 'deezer_id')
        if source_id:
            wishlist_id = str(source_id)
        elif entity_id:
            wishlist_id = f"redownload_{entity_id}"
        else:
            # entity_id is None for a file the old scanner could not match to a
            # track row. A literal "redownload_None" would make every such
            # finding share one wishlist row — the second would be deduped away
            # and silently never downloaded.
            seed = f"{artist_name}|{track_name}|{_pick('file_path', default='')}"
            wishlist_id = f"redownload_{hashlib.sha1(seed.encode('utf-8')).hexdigest()[:16]}"

        album_thumb = _pick('album_thumb_url', 'album_thumb')
        spotify_track_id = details.get('spotify_track_id')
        return {
            'id': wishlist_id,
            'name': track_name,
            'artists': [{'name': artist_name}],
            'album': {
                'name': album_title or track_name,
                'id': _pick('spotify_album_id', default='') or '',
                'release_date': str(_pick('year', 'release_date', default='') or ''),
                'images': [{'url': album_thumb}] if album_thumb else [],
                'album_type': _pick('record_type', default='album'),
                'total_tracks': _pick('track_count', default=0),
                'artists': [{'name': artist_name}],
            },
            'duration_ms': _pick('duration_ms', 'duration', default=0),
            'track_number': _pick('track_number', default=1),
            'disc_number': _pick('disc_number', default=1),
            'explicit': False,
            'external_urls': {},
            'popularity': 0,
            'preview_url': None,
            'uri': f"spotify:track:{spotify_track_id}" if spotify_track_id else '',
            'is_local': False,
        }

    def _delete_quality_finding_file(self, entity_id, file_path):
        """A quality finding's Delete: the low-quality file goes, through the
        same journaled delete as the library page (into the deleted-files
        folder, restorable), and its library row with it. 3.6.1 deleted it;
        the v2 port quietly wishlisted the track instead."""
        from core.library2.file_delete import (
            FileDeleteError, delete_entity_files, preview_entity_files)
        from contextlib import closing
        from core.library.deleted_quarantine import quarantine_mover
        track_id = _lib2_id(entity_id)
        with closing(self.db._get_connection()) as conn:
            if track_id is None and file_path:
                row = conn.execute(
                    "SELECT track_id FROM lib2_track_files WHERE path=? "
                    "AND COALESCE(file_state,'active')<>'deleted' LIMIT 1", (file_path,)).fetchone()
                track_id = int(row[0]) if row else None
            if track_id is None:
                return {'success': False, 'error': 'The file is no longer in the library'}
            album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()
            files = [int(r[0]) for r in conn.execute(
                "SELECT id FROM lib2_track_files WHERE track_id=? AND COALESCE(file_state,'active')<>'deleted' "
                "AND (? IS NULL OR path=?)", (track_id, file_path, file_path))]
        if not album or not files:
            return {'success': False, 'error': 'The file is no longer in the library'}
        try:
            preview = preview_entity_files(self.db, entity='albums', entity_id=int(album[0]), file_ids=files)
            if not preview.get('deletable_count'):
                reasons = {f.get('reason') for f in preview.get('files') or [] if f.get('reason')}
                return {'success': False, 'error': 'The file could not be deleted safely'
                        + (f" ({', '.join(sorted(reasons))})" if reasons else '')}
            delete_entity_files(
                self.db, entity='albums', entity_id=int(album[0]),
                preview_token=preview.get('preview_token'), file_ids=files, actor='user',
                unlink=quarantine_mover(self.transfer_folder, 'quality_delete'), mode='quarantine')
        except FileDeleteError as exc:
            return {'success': False, 'error': str(exc)}
        return {'success': True, 'action': 'deleted_file',
                'message': f'Deleted low-quality file: {os.path.basename(file_path or "")}'}

    @staticmethod
    def _owner_profile(details, track_data=None):
        """#1504: the library's owner, whose wishlist the track goes on."""
        for source in (details or {}, track_data or {}):
            try:
                value = int(source.get('owner_profile_id') or 0)
            except (TypeError, ValueError, AttributeError):
                value = 0
            if value > 0:
                return value
        return 1

    def _wishlist_add(self, **kwargs):
        """add_to_wishlist_detailed when the database has it (it tells a track
        that was already queued from a refusal), else the plain add."""
        detailed = getattr(self.db, 'add_to_wishlist_detailed', None)
        if callable(detailed):
            return detailed(**kwargs)
        return {'status': 'created'} if self.db.add_to_wishlist(**kwargs) else {'status': 'rejected'}

    def _wishlist_outcome_result(self, outcome):
        """3.6.1 answered success for a track that was already queued."""
        status = (outcome or {}).get('status')
        if status == 'created':
            return {'success': True, 'action': 'added_to_wishlist'}
        if (outcome or {}).get('applied') or status in ('updated', 'satisfied', 'skipped'):
            return {'success': True, 'action': 'already_wishlisted'}
        return {'success': False, 'error': (outcome or {}).get('reason') or 'Track could not be added'}

    def _fix_legacy_quality_upgrade(self, entity_type, entity_id, file_path, details):
        """Approve a preserved pre-V2 quality finding: queue the better copy,
        or (Delete) remove the low-quality file."""
        action = str(details.get('_fix_action') or '')
        if action == 'delete':
            return self._delete_quality_finding_file(entity_id, file_path)
        if (not action or action.startswith('scheduled_quality_upgrade:')) and details.get('quality_issue') in ('format_not_in_profile', 'format_not_targeted'):
            return {'success': True, 'action': 'ignored', 'message': 'Format not targeted by profile; file left as-is'}
        track_data = (details.get('matched_track_data') or details.get('track_data')
                      or self._legacy_quality_track_data(entity_id, details))
        if not track_data:
            return {
                'success': False,
                'error': 'Legacy quality finding has no reusable track payload; rerun the native review scan',
            }
        try:
            outcome = self._wishlist_add(
                spotify_track_data=track_data,
                failure_reason='Quality upgrade (migrated review finding)',
                source_type='repair',
                source_info={
                    'job': 'quality_upgrade_scan',
                    'legacy_job': details.get('job_id') or 'quality_upgrade',
                    'original_file_path': file_path,
                },
                quality_profile_id=details.get('quality_profile_id'),
                profile_id=self._owner_profile(details, track_data),
            )
            return self._wishlist_outcome_result(outcome)
        except Exception as exc:
            return {'success': False, 'error': str(exc)}

    def _fix_legacy_discography_track(self, entity_type, entity_id, file_path, details):
        """Approve a preserved pre-V2 discography finding."""
        track_data = details.get('track_data')
        if not track_data:
            return {'success': False, 'error': 'Legacy discography finding has no track payload'}
        try:
            outcome = self._wishlist_add(
                spotify_track_data=track_data,
                failure_reason='Discography backfill (migrated review finding)',
                source_type='repair',
                source_info={
                    'job': 'monitored_discography_refresh',
                    'legacy_job': 'discography_backfill',
                    'artist': details.get('artist_name', ''),
                },
                profile_id=self._owner_profile(details, track_data),
            )
            return self._wishlist_outcome_result(outcome)
        except Exception as exc:
            return {'success': False, 'error': str(exc)}

    def _fix_incomplete_album(self, entity_type, entity_id, file_path, details):
        """Approve an Album Completeness review finding: monitor exactly the
        missing tracks it listed, through the same projection as the Monitor
        button, so Wanted and the Wishlist take it from there."""
        album_id = _lib2_id(entity_id)
        details = details or {}
        try:
            track_ids = [int(t) for t in details.get('track_ids') or []]
            guests = [int(t) for t in details.get('guest_track_ids') or []]
            profile_id = int(details.get('profile_id') or 1)
        except (TypeError, ValueError):
            track_ids, guests, profile_id = [], [], 1
        # other artists' songs only when this one finding was fixed on its own:
        # a bulk fix must not pull every artist on a compilation in (3.6.1)
        if details.get('_explicit_single_fix'):
            track_ids = track_ids + [t for t in guests if t not in track_ids]
        elif guests and not track_ids:
            return {'success': False, 'error': "Only other artists' songs are missing here; "
                                               'fix this finding on its own to add them'}
        if album_id is None or not track_ids:
            return {'success': False, 'error': 'Nothing to fill on this finding; rerun Album Completeness'}
        from core.library2.monitor_rules import (
            PROVENANCE_USER, explicitly_unmonitored_track_ids, record_rules)
        from core.library2.mirror_outbox import drain, enqueue_projected_tracks
        from core.library2.wanted import recompute_wanted
        conn = self.db._get_connection()
        try:
            marks = ','.join('?' for _ in track_ids)
            live = [int(r[0]) for r in conn.execute(
                f"SELECT id FROM lib2_tracks WHERE album_id=? AND id IN ({marks})",
                (album_id, *track_ids))]
            # a track unmonitored by hand since the scan keeps the user's no
            # (review 5 R5-I-1)
            vetoed = explicitly_unmonitored_track_ids(conn, live, profile_id=profile_id)
            live = [t for t in live if t not in vetoed]
            if not live:
                return {'success': False, 'error': 'Those tracks are no longer on this album; rerun Album Completeness'}
            record_rules(conn, 'track', live, True, PROVENANCE_USER, profile_id=profile_id)
            if profile_id == 1:
                conn.executemany('UPDATE lib2_tracks SET monitored=1 WHERE id=?', [(t,) for t in live])
            recompute_wanted(conn, profile_id=profile_id, track_ids=live)
            outbox_ids = enqueue_projected_tracks(conn, live, profile_id=profile_id, user_initiated=True)
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            return {'success': False, 'error': str(exc)}
        finally:
            conn.close()
        drain(self.db, ids=outbox_ids)
        return {'success': True, 'action': 'monitored_missing',
                'message': f'Monitoring {len(live)} missing track{"s" if len(live) != 1 else ""}'}

    def _fix_discography_release(self, entity_type, entity_id, file_path, details):
        """Approve a native review-mode monitor-new-items release."""
        album_id = details.get('lib2_album_id') or _lib2_id(entity_id)
        if album_id is None:
            return {'success': False, 'error': 'Not a Library album finding'}
        try:
            from core.library2 import ADMIN_PROFILE_ID
            from core.library2.discography import approve_release
            # a back catalogue finding names the library that holds the
            # artist (#1504); a new-release finding is the admin's as before
            # the Fix click is a person asking for this release: its own kind
            # (a live album) and the edition preference do not keep it out (#2082)
            mirrored = approve_release(
                self.db, self._config_manager, int(album_id),
                profile_id=int(details.get('owner_profile_id') or ADMIN_PROFILE_ID),
                requested=True,
            )
        except LookupError as exc:
            return {'success': False, 'error': str(exc)}
        except Exception as exc:
            return {'success': False, 'error': str(exc)}
        return {
            'success': True,
            'action': 'approved_new_release',
            'mirrored_tracks': mirrored,
        }

    def _fix_quality_profile_audit(self, entity_type, entity_id, file_path, details):
        """Revalidate a reviewed native file before opting its track into monitoring."""
        if details.get('quality_issue') != 'below_cutoff':
            return {'success': True, 'action': 'ignored', 'message': 'Review the file or profile; no replacement queued'}
        tid = _lib2_id(entity_id)
        if tid is None:
            return {'success': False, 'error': 'Not a Library track finding'}
        from core.library_scope import library_scope
        from core.library2.quality_eval import effective_track_profile, probe_profile_file, quality_issue
        from core.library2.track_files import primary_file_row
        from core.library2.monitor_rules import record_rule, PROVENANCE_USER
        from core.library2.wanted import recompute_wanted, track_is_wanted
        from core.library2.mirror_outbox import enqueue_projected_tracks, drain, upgrade_opted_in

        conn = self.db._get_connection()
        try:
            # Keep live owner/profile/monitor validation and intent creation
            # in one writer transaction; a scheduled action cannot overwrite
            # an unmonitor decision made between its selection and this fix.
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute("SELECT * FROM lib2_track_files WHERE id=? AND track_id=? AND COALESCE(file_state,'active')='active'",
                               (details.get('lib2_file_id'), tid)).fetchone()
            if not row or row['path'] != file_path:
                return {'success': False, 'error': 'The reviewed file is no longer active; rerun the audit'}
            owner = int(row['owner_profile_id'] or 1)
            action = str(details.get('_fix_action') or '')
            scheduled = action.startswith('scheduled_quality_upgrade:')
            if scheduled and int(action.split(':', 1)[1]) != owner:
                return {'success': False, 'error': 'Scheduled upgrade belongs to another library'}
            if row['owner_profile_id'] != details.get('owner_profile_id'):
                return {'success': False, 'error': 'The file now belongs to a different library; rerun the audit'}
            with library_scope(owner if owner != 1 else 'shared'):
                primary = primary_file_row(conn, tid, scoped=True)
                if not primary or primary['id'] != row['id']:
                    return {'success': False, 'error': 'The primary file changed; rerun the audit'}
                from core.library2.manual_skips import active_skip_paths
                from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
                # any profile's override, as the audit itself (review 5 R5-I-2)
                if (row['path'] in active_skip_paths(conn, ('quality', 'bit_depth'), profile_id=None)
                        or is_hand_tagged_path(row['path'], hand_tagged_path_keys(self.db))):
                    return {'success': True, 'action': 'ignored', 'message': 'A manual quality choice protects this file'}
                profile = effective_track_profile(conn, tid)
                if scheduled and profile.get('upgrade_policy') not in ('until_cutoff', 'until_top'):
                    return {'success': False, 'error': 'The live profile no longer permits scheduled cutoff upgrades'}
                observed, measured = probe_profile_file(dict(row), self._config_manager)
                if quality_issue(observed, profile) != 'below_cutoff':
                    return {'success': True, 'action': 'no_longer_candidate', 'message': 'The live file/profile no longer requests an upgrade'}
                recompute_wanted(conn, profile_id=owner, track_ids=[tid])
                if not track_is_wanted(conn, tid, profile_id=owner):
                    if scheduled:
                        return {'success': False, 'error': 'Track is no longer monitored; proposal left for manual review'}
                    record_rule(conn, 'track', tid, True, PROVENANCE_USER, profile_id=owner)
                elif scheduled and not upgrade_opted_in(conn, tid, owner):
                    # wanted only because the upgrade imported it: the baseline
                    # gate holds that off the wishlist and the next reconcile
                    # would take it off again. the automation on an
                    # until-cutoff profile is the person asking, so say so.
                    record_rule(conn, 'track', tid, True, PROVENANCE_USER, profile_id=owner)
                # The audit never writes facts. Approval persists this fresh
                # measurement so the shared mirror cannot decide on stale facts.
                conn.execute("UPDATE lib2_track_files SET format=?, bitrate=?, sample_rate=?, bit_depth=? WHERE id=?",
                             (measured.format, measured.bitrate, measured.sample_rate, measured.bit_depth, row['id']))
                recompute_wanted(conn, profile_id=owner, track_ids=[tid])
                outbox_ids = enqueue_projected_tracks(
                    conn, [tid], profile_id=owner, user_initiated=not scheduled,
                )
                conn.commit()
            drain(self.db, ids=outbox_ids)
            if not outbox_ids:
                return {'success': False, 'error': 'No upgrade could be queued'}
            marks = ','.join('?' for _ in outbox_ids)
            done = conn.execute(f"SELECT COUNT(*) FROM lib2_mirror_outbox WHERE id IN ({marks}) AND status='done'",
                                outbox_ids).fetchone()[0]
            if done != len(outbox_ids):
                return {'success': False, 'error': 'Upgrade mirror is pending; retry after Library Maintenance recovers'}
            for outbox in conn.execute(f"SELECT op, payload FROM lib2_mirror_outbox WHERE id IN ({marks})", outbox_ids):
                data = json.loads(outbox['payload'])
                if outbox['op'] != 'wishlist_add' or not conn.execute(
                    "SELECT 1 FROM wishlist_tracks WHERE spotify_track_id=? AND profile_id=?",
                    (data['key'], owner),
                ).fetchone():
                    return {'success': False, 'error': 'The Wishlist did not accept this upgrade; review acquisition exclusions'}
            return {'success': True, 'action': 'queued_upgrade', 'message': 'Track monitored and upgrade queued'}
        except Exception as exc:
            conn.rollback()
            return {'success': False, 'error': str(exc)}
        finally:
            conn.close()

    def _fix_quality_below_cutoff(self, entity_type, entity_id, file_path, details):
        """Approve a native quality-review finding: queue the upgrade search
        for this one Library-v2 track — the per-track equivalent of the scan's
        'automatic' mode."""
        native_track_id = _lib2_id(entity_id)
        if native_track_id is None:
            return {'success': False, 'error': 'Not a Library track finding'}
        conn = None
        try:
            from core.library2 import ADMIN_PROFILE_ID
            from core.library2.library_roots import load_roots, owner_for_path
            from core.library2.wishlist_mirror import mirror_projected_tracks_wishlist

            conn = self.db._get_connection()
            # the finding's file decides whose upgrade it is (#1199): a file in
            # Kim's folder goes onto Kim's wishlist, into Kim's library
            _known, owner = owner_for_path(load_roots(conn), file_path)
            if owner:
                from core.library2.wanted import recompute_wanted
                recompute_wanted(conn, profile_id=owner, track_ids=[native_track_id])
            queued = mirror_projected_tracks_wishlist(
                self.db, conn, [native_track_id], profile_id=owner or ADMIN_PROFILE_ID,
            )
        except Exception as e:
            logger.error("quality_below_cutoff fix failed for %s: %s", entity_id, e)
            return {'success': False, 'error': str(e)}
        finally:
            if conn:
                conn.close()
        if queued:
            return {'success': True, 'action': 'queued_upgrade',
                    'message': 'Queued the upgrade search'}
        return {'success': True, 'action': 'already_queued',
                'message': 'Upgrade already queued (or no longer a candidate)'}

    def _other_usable_lib2_files(self, track_id, excluded_path) -> list:
        """Live file rows of a track other than the one being removed (dd28-32)."""
        conn = None
        try:
            conn = self.db._get_connection()
            rows = conn.execute(
                """SELECT id, path FROM lib2_track_files
                    WHERE track_id=? AND path IS NOT NULL AND path <> ''
                      AND COALESCE(file_state,'active')
                          NOT IN ('missing_confirmed','deleted')""",
                (int(track_id),),
            ).fetchall()
        except Exception as exc:  # noqa: BLE001 - never block the fix on this
            logger.debug("multi-file check failed for track %s: %s", track_id, exc)
            return []
        finally:
            if conn:
                conn.close()
        target = os.path.normcase(os.path.normpath(str(excluded_path or ''))) \
            if excluded_path else ''
        others = []
        for row in rows:
            stored = os.path.normcase(os.path.normpath(str(row['path'])))
            if target and stored == target:
                continue
            others.append(row['id'])
        return others

    def _fix_dead_file(self, entity_type, entity_id, file_path, details):
        """Fix a dead file reference. Action depends on details['_fix_action']:
           'redownload' (default) — add to wishlist + remove DB entry
           'remove' — just remove the dead DB entry without re-downloading
        """
        if not entity_id:
            return {'success': False, 'error': 'No track ID associated with this finding'}

        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale

        fix_action = details.get('_fix_action', 'redownload')
        if fix_action == DEAD_FILE_USE_LIVE_ACTION:
            return self._dead_file_use_live(details)
        # A finding is a snapshot. If the file is on disk now, Fix would drop
        # a reference or re-download a track that is fine, so say so instead.
        download_folder = (self._config_manager.get('soulseek.download_path', '')
                           if self._config_manager else None)
        if file_path and _resolve_file_path(
                file_path, self.transfer_folder, download_folder,
                config_manager=self._config_manager):
            return {'success': False,
                    'error': 'The file is on disk now, so this finding is out of date. '
                             'Nothing was changed; dismiss it or rescan.'}
        native_track_id = _lib2_id(entity_id)
        row = self._load_lib2_redownload_row(native_track_id)
        if not row:
            return {'success': False, 'error': 'Track not found in the Library'}
        title = row.get('title') or details.get('title') or 'Unknown'
        # dd28-32: 'remove' means "drop this dead FILE reference", but the
        # repair_intent below unmonitors the whole TRACK with user
        # provenance. With a second intact file (an MP3 next to a missing
        # FLAC) that silently un-wanted a track the user still owns and
        # still wants upgraded. ADR-03: a file-semantic finding is about a
        # file — only the LAST file leaving makes it a track decision.
        other_files = self._other_usable_lib2_files(
            native_track_id, file_path or details.get('file_path'),
        )
        payload = {
            'success': True,
            'action': 'removed' if fix_action == 'remove' else 'redownload',
            'message': (
                f'"{title}" is out of your library. Nothing will be downloaded.'
                if fix_action == 'remove'
                else f'Queued "{title}" for re-download'
            ),
            'library_v2_file_deleted': True,
        }
        if fix_action != 'remove':
            payload['repair_intent'] = 'redownload'
        elif not other_files:
            payload['repair_intent'] = 'remove'
        else:
            payload['message'] = (
                f'The missing copy of "{title}" is gone from your library. '
                f'The track keeps its other file.'
            )
        return payload

    def _settle_opposite_tag_findings(self, finding_type, entity_id) -> int:
        """Settle the open findings of the other tag direction that cover the
        files a fix just changed (OPPOSITE_DIRECTIONS). Library Re-tag is per
        track, File Tags Differ per album: a track's re-tag settles its
        album's File Tags Differ finding, an album's Use File Tags settles the
        re-tag findings of its tracks. Index-backed (idx_rf_entity). Returns
        how many were settled; never raises."""
        other = FIX_OPPOSITES.get(finding_type)
        native = _lib2_id(entity_id)
        if not other or native is None:
            return 0
        conn = None
        try:
            conn = self.db._get_connection()
            if finding_type == 'library_retag':
                row = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (native,)).fetchone()
                entities = [('album', f'lib2:{row[0]}')] if row and row[0] is not None else []
            else:
                entities = [('track', f'lib2:{r[0]}') for r in conn.execute(
                    "SELECT id FROM lib2_tracks WHERE album_id=?", (native,))]
            settled = 0
            for start in range(0, len(entities), 400):
                part = entities[start:start + 400]
                kind = part[0][0]
                ids = [e[1] for e in part]
                cur = conn.execute(
                    "UPDATE repair_findings SET status='resolved', user_action='obsolete', "
                    "resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP "
                    f"WHERE entity_type=? AND entity_id IN ({','.join('?' * len(ids))}) "
                    # unary plus: stay on idx_rf_entity (see
                    # _retire_stale_retag_findings), not every pending finding
                    "AND +finding_type=? AND +status='pending'", (kind, *ids, other))
                settled += cur.rowcount or 0
            conn.commit()
            if settled:
                logger.info("%s applied on %s: %d open %s finding(s) settled, they went the "
                            "other way", finding_type, entity_id, settled, other)
            return settled
        except Exception as exc:  # noqa: BLE001 - the fix itself already landed
            logger.debug("settling opposite tag findings failed: %s", exc)
            return 0
        finally:
            if conn:
                conn.close()

    def _dead_file_use_live(self, details):
        """"Use the file that's there": the record points at its file when a
        fallback finds it, or folds into the live copy of the same song
        (core/library2/dead_file_twins). Nothing on disk is touched and
        nothing is downloaded."""
        linked = (details or {}).get('library_v2') or {}
        file_id = linked.get('file_id') or ((details or {}).get('dedup_file') or {}).get('id')
        if file_id in (None, ''):
            return {'success': False, 'error': 'This finding names no file record. Run Dead File '
                                               'Cleaner again to list it with one.'}
        from core.library2.dead_file_twins import use_live_file
        return use_live_file(self.db, int(file_id))

    def _load_lib2_redownload_row(self, native_track_id: int) -> Optional[Dict[str, Any]]:
        """Load the redownload payload fields for a native Library-v2 track in
        the same shape the legacy ``tracks`` SELECT produces, so the preview/
        corrupt delete+rewishlist handlers work identically for both."""
        conn = None
        try:
            conn = self.db._get_connection()
            row = conn.execute("""
                SELECT t.id, t.title, t.track_number, t.duration, t.isrc,
                       t.spotify_id AS spotify_track_id,
                       t.external_ids AS external_ids,
                       ar.name AS artist_name,
                       ar.spotify_id AS spotify_artist_id,
                       al.title AS album_title,
                       al.spotify_id AS spotify_album_id,
                       al.album_type AS record_type,
                       al.track_count, al.year,
                       al.image_url AS album_thumb
                FROM lib2_tracks t
                JOIN lib2_albums al ON al.id = t.album_id
                LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                WHERE t.id = ?
            """, (native_track_id,)).fetchone()
            if row is None:
                return None
            payload = dict(row)
            external = {}
            try:
                parsed = json.loads(payload.pop('external_ids', None) or '{}')
                if isinstance(parsed, dict):
                    external = parsed
            except (TypeError, ValueError):
                pass
            payload['itunes_track_id'] = external.get('itunes')
            payload['deezer_id'] = external.get('deezer')
            payload.setdefault('bitrate', None)
            return payload
        finally:
            if conn:
                conn.close()

    def _delete_journal_subject(self, paths: List[str]) -> Tuple[str, int]:
        """Which entity a maintenance delete is filed against in the journal.

        The History feed queries ``lib2_file_delete_operations`` by
        artist/album id, so an operation filed against nothing would be a
        journal entry the user can never find. The album that owns the file is
        the natural home; a file the catalogue does not know (an orphan) has
        none, and is filed against ``files``/0 rather than dropped.
        """
        candidates = [p for p in paths if p]
        if candidates:
            conn = None
            try:
                conn = self.db._get_connection()
                marks = ','.join('?' for _ in candidates)
                row = conn.execute(
                    f"""SELECT t.album_id
                          FROM lib2_track_files tf
                          JOIN lib2_tracks t ON t.id = tf.track_id
                         WHERE tf.path IN ({marks})
                         LIMIT 1""",
                    candidates,
                ).fetchone()
                if row and row[0]:
                    return 'albums', int(row[0])
            except Exception as exc:  # noqa: BLE001 - journalling must not block the fix
                logger.debug("could not resolve delete subject for %s: %s", candidates, exc)
            finally:
                if conn:
                    conn.close()
        return 'files', 0

    def _remove_native_repair_file(self, file_path: str, details: dict,
                                   *, reason: str = 'maintenance',
                                   quarantine: bool = True) -> dict:
        """Physically remove one reviewed native file; DB lifecycle follows
        through ``sync_repair_change`` after this handler succeeds.

        The unlink goes through the ADR-05 journal
        (:func:`core.library2.file_delete.delete_files_journaled`), the same
        one the Library-v2 delete dialog writes to. Before that, a maintenance
        delete was a bare ``os.remove``: nothing in the album's History said it
        happened, and a crash mid-run left no record to recover from. ``reason``
        becomes the journal's actor (``repair:<reason>``), which is how the
        History tells an unattended delete from one a person clicked.

        Every repair delete goes to the deleted-files folder (restorable until
        retention clears it), as Lidarr's recycle bin does; ``quarantine=False``
        is the explicit opt-out for a caller that must unlink.
        """
        target = file_path or details.get('original_path') or details.get('file_path')
        if not target:
            return {'success': True, 'deleted_file': False}
        from core.library2.paths import (
            missing_path_root_is_healthy, resolve_lib2_path,
        )

        resolved = target if os.path.isfile(target) else resolve_lib2_path(
            target, config_manager=self._config_manager,
        )
        if not resolved or not os.path.exists(resolved):
            # dd28-19: reporting success here made every caller announce
            # ``library_v2_file_deleted: True``; ``sync_repair_change`` then set
            # file_state='deleted' and flipped monitoring/wishlist. On an
            # unmounted NAS or a path-mapping miss, confirming one of these
            # findings therefore "deleted" a file that still exists on disk and
            # queued a redownload of it. ``dead_file_cleaner`` guards against
            # exactly this with a root-health check; the DELETING fixes did not.
            if not missing_path_root_is_healthy(
                resolved or target, self._config_manager,
            ):
                return {
                    'success': False,
                    'error': (
                        'Storage for this file is not reachable right now — '
                        'refusing to record it as deleted. '
                        + _path_mapping_hint(self._config_manager)
                    ),
                }
            return {'success': True, 'deleted_file': False}
        # iss29-E04: only delete a RESOLVER-GUESSED path when it sits inside a
        # configured library root. The suffix walk tries the transfer folder
        # first and imports use the same Artist/Album layout, so a finding on a
        # library file that has since moved could otherwise resolve onto a
        # freshly downloaded replacement and destroy it.
        from core.library2.file_delete import fuzzy_resolved_path_is_deletable

        if not fuzzy_resolved_path_is_deletable(
            target, resolved, self._config_manager,
        ):
            return {
                'success': False,
                'error': (
                    'The file at the recorded path is gone and the only match '
                    'found lies outside your library folders — refusing to '
                    'delete it. Re-scan the library so the catalogue points at '
                    'the real file.'
                ),
            }
        from core.library.deleted_quarantine import quarantine_mover
        from core.library2.file_delete import delete_files_journaled

        entity_type, entity_id = self._delete_journal_subject([target, resolved])
        try:
            outcome = delete_files_journaled(
                self.db,
                targets=[{'path': resolved, 'stored_path': target}],
                entity_type=entity_type,
                entity_id=entity_id,
                actor=f'repair:{reason}',
                config_manager=self._config_manager,
                **({'unlink': quarantine_mover(self.transfer_folder, reason),
                    'mode': 'quarantine'} if quarantine else {}),
                # Containment for this path was already decided, one line
                # above, by the rule that knows whether the resolver guessed.
                # Re-applying the dialog's stricter rule here would silently
                # stop deleting for every library whose folders are not listed
                # in `library.music_paths` — a behaviour change hiding inside
                # a bookkeeping change.
                require_library_root=False,
            )
        except Exception as exc:  # noqa: BLE001 - surface as a fix failure
            return {'success': False, 'error': f'Could not delete file: {exc}'}
        if not outcome.get('deleted'):
            failure = (outcome.get('failed') or [{}])[0]
            return {
                'success': False,
                'error': f"Could not delete file: {failure.get('error') or 'unknown error'}",
            }
        return {'success': True, 'deleted_file': True, 'resolved_path': resolved,
                'delete_operation_id': outcome.get('operation_id')}

    def _fix_library_retag(self, entity_type, entity_id, file_path, details):
        """Write the library's metadata into one file's tags.

        The engine does the work — the same one the Re-tag dialog calls, so a
        finding and a preview can never disagree about what would be written.
        What this handler owns is the DECISION the finding carries: a field a
        person set by hand keeps its value unless they release it, and
        ``fix_action='overwrite_manual'`` is how that release travels from the
        row (or from the bulk "apply everything, including the hand-set ones"
        choice) into the write.
        """
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale
        native_track_id = _lib2_id(entity_id)
        if native_track_id is None:
            return {'success': False,
                    'error': 'No Library track associated with this finding'}
        if details.get('_fix_action') == USE_FILE_TAGS_ACTION:
            # #2794: the other direction. the file is right, the Library
            # follows it. reads the file, never writes it
            return self._retag_use_file_tags(native_track_id, details)
        if file_path:
            from core.library2.paths import missing_path_root_is_healthy
            resolved, _ = self._resolve_finding_path(entity_id, file_path)
            if not os.path.exists(resolved) and missing_path_root_is_healthy(resolved, self._config_manager):
                # stale=True: the reviewed file is gone, so `fix_finding`
                # retires the row instead of failing it on every retry (#1143).
                return {'success': False, 'stale': True,
                        'error': f'File no longer on disk: {os.path.basename(file_path)}'}
        validation = details.get('validation') or {}
        from core.library2 import retag
        options = retag.retag_options(details['retag_options']) if details.get('retag_options') is not None else None
        left_for_review = []
        if options is not None and 'fields' not in options and details.get('diff'):
            # the Re-tag job stores its options in every finding it files, and
            # they carry no field list: the rows it showed still leave out a
            # difference the settings leave alone (#2476, #2955)
            quiet = retag.stored_diff_options(details)
            if quiet is not None:
                if not quiet['fields']:
                    return {'success': False, 'skipped_by_design': True, 'error': RETAG_ONLY_QUIET}
                options = {**options, 'fields': quiet['fields']}
        if options is None and details.get('diff'):
            # filed by the Re-tag job with the rows it showed: a difference the
            # settings leave alone (Flag Year Differences off) is not written,
            # the same rule as below (#2476)
            options = retag.stored_diff_options(details)
            if options is not None and not options['fields']:
                return {'success': False, 'skipped_by_design': True, 'error': RETAG_ONLY_QUIET}
        elif options is None:
            # filed by the tag scan: it writes the fields it flagged, never
            # the whole tag set (scan_finding_options)
            #
            # and a bulk run only fills. replacing a tag the file already has
            # throws the file's value away, and on one library the pile was
            # 49k genres and 13k years the catalogue had no better claim to.
            # that is for the person looking at the finding, or a run that
            # asked for it by name
            replaces = (bool(details.get('_explicit_single_fix'))
                        or details.get('_fix_action') == RETAG_REPLACE_ACTION)
            options = retag.scan_finding_options(details, fill_only=not replaces)
            if not replaces and options is not None:
                parts = retag.scan_finding_parts(details)
                left_for_review = parts['replace']
                if not parts['fill']:
                    return {'success': False, 'skipped_by_design': True, 'error': RETAG_DIFFERS_REVIEW}
        selected = options.get('fields') if options else None
        numbers = {'track_number', 'disc_number', 'total_tracks', 'total_discs', 'track_count'}
        writes_numbers = selected is None or bool(set(selected) & numbers)
        numbers_held = False
        if writes_numbers and validation.get('checks', {}).get('edition') == 'unknown':
            # more than one edition of this release is on record and the track
            # sits at a different number on each, so its number can't be
            # written yet. that used to refuse the whole fix, album and artist
            # tags included, and point at a Re-identify nobody could find
            # (#2043). what doesn't depend on the edition is written; only a
            # finding that is about nothing but the numbers has to wait
            rest = [f for f in (selected or []) if f not in numbers]
            if not rest:
                return {'success': False, 'error': RETAG_NEEDS_EDITION}
            options = {**options, 'fields': rest}
            selected = rest
            numbers_held = True
        release = details.get('_fix_action') == 'overwrite_manual'
        cover_enabled = (options is None or options['cover_art'] != 'skip') and (selected is None or 'cover_art' in selected)
        no_cover_found = False
        cover_not_asked = False
        only_cover = selected is not None and set(selected) <= {'cover_art'}

        try:
            # A finding's path and hand-tag status may have changed since scan.
            # Validate before fetching artwork or performing any file-side effect.
            if file_path:
                allowed = retag.repair_field_protection(self.db, file_path, {'_retag': True}, track_id=native_track_id,
                    file_id=validation.get('file_id'))
                if not allowed:
                    return {'success': True, 'action': 'preserved_hand_tags', 'message': 'Hand-tagged file preserved'}
            if cover_enabled and validation.get('checks', {}).get('artwork_database') == 'missing':
                from contextlib import closing
                from core.library2 import no_cover
                from core.library2.provider_adapters import fetch_artwork_url
                from core.lookup_failures import watch_lookup_failures
                reference = validation.get('reference') or {}
                with closing(self.db._get_connection()) as conn:
                    known_empty = (not details.get('_explicit_single_fix')
                                   and no_cover.nobody_has_one(conn, validation.get('album_id')))
                art = None
                if not known_empty:
                    # one album is one question, however many of its files
                    # have a finding. a person asking for this one asks again
                    with watch_lookup_failures() as health:
                        art = fetch_artwork_url('album', artist_name=reference.get('artist_name') or '',
                                                album_title=reference.get('album_title') or '',
                                                source_ids=self._album_art_ids(validation.get('album_id')))
                    cover_not_asked = not art and health.count > 0
                    if not art and not cover_not_asked:
                        no_cover.remember(self.db, validation['album_id'])
                if art:
                    conn = self.db._get_connection()
                    try:
                        conn.execute("UPDATE lib2_albums SET image_url=? WHERE id=? AND COALESCE(art_locked,0)=0",
                                     (art.url, validation['album_id']))
                        conn.commit()
                    finally:
                        conn.close()
                else:
                    # the album has no cover and no source has one. the fix
                    # used to write nothing, fail its own check and answer
                    # "Repair is incomplete or could not be verified", with
                    # nothing in the log to say why. it goes on: another file
                    # of the album may have a cover this one can take, and its
                    # own can go to the folder. stopping here left a finding
                    # about nothing but the cover open for good (#2890)
                    no_cover_found = True
                    logger.warning("Library re-tag: no cover art found on any source for %s - %s (%s)",
                                   reference.get('artist_name') or '?', reference.get('album_title') or '?',
                                   entity_id)
            stats = retag.write_tags(
                self.db, [native_track_id],
                embed_cover=cover_enabled and bool(validation or options), overwrite_manual=release,
                protect_hand_tagged=True,
                file_ids=(details.get('file_ids') or ([validation['file_id']] if validation.get('file_id') else None)),
                options=options, lyrics_value=details.get('lyrics_value'),
                record_changes=True,
            )
            if stats.get('failed'):
                failure = (stats.get('errors') or [{}])[0]
                return {'success': False, 'error': failure.get('error') or 'Some tags could not be written', 'retryable': True}
            if cover_enabled and validation.get('checks', {}).get('artwork_sidecar') == 'missing':
                from core.metadata.art_apply import apply_art_to_album_files
                resolved, _ = self._resolve_finding_path(entity_id, file_path)
                reference = validation.get('reference') or {}
                apply_art_to_album_files([resolved], {'album': reference.get('album_title'), 'artist': reference.get('artist_name')},
                                         {'album_name': reference.get('album_title'), 'album_image_url': reference.get('thumb_url')})
                from core.library2.scan import rescan_files
                rescan_files(self.db, file_ids=[validation['file_id']])
        except retag.FileOwnershipChanged as exc:
            # the file belongs to another track now: this finding can never
            # apply. retire it, the next scan files one for the file's
            # current track if it still needs one (#2624)
            logger.info("Library re-tag finding for %s is stale: %s", entity_id, exc)
            return {'success': False, 'stale': True, 'error': str(exc)}
        except Exception as exc:  # noqa: BLE001 - surface as a fix failure
            logger.error("Library re-tag apply failed for %s: %s",
                         entity_id, exc, exc_info=True)
            return {'success': False, 'error': str(exc)}
        if not stats.get('written') and not ((validation or options) and stats.get('skipped') and not stats.get('failed')):
            failure = (stats.get('errors') or [{}])[0]
            return {
                'success': False,
                'error': failure.get('error') or 'No tags were written',
            }
        kept = [] if release else (details.get('manual_fields') or [])
        message = 'Wrote the library\'s tags to the file'
        if kept:
            # Say what was NOT written. A silent skip is how the user ends up
            # believing a field was applied when their own value won.
            message += f" (kept your {', '.join(kept)})"
        elif release and details.get('manual_fields'):
            message += f" (overwrote your {', '.join(details['manual_fields'])})"
        if numbers_held:
            message += ('. Track numbers were left as they are: pick this track\'s release with '
                        'Re-identify and they can be written too')
        result = {'success': True, 'action': 'applied_tags', 'message': message,
                  'changes': stats.get('changes') or []}
        if left_for_review:
            # the blanks are filled; what differs is still the finding
            result['left_for_review'] = left_for_review
            result['message'] = ('Filled the blank tags. ' + ', '.join(
                f.replace('_', ' ') for f in left_for_review) +
                (' differs' if len(left_for_review) == 1 else ' differ') +
                ' from the library and ' + ('was' if len(left_for_review) == 1 else 'were') +
                ' left for you to review')
        if no_cover_found:
            # the tags were written; the cover is what keeps the finding open
            result['incomplete_reason'] = RETAG_NO_COVER_FOUND
            if only_cover and not numbers_held and not stats.get('written'):
                own = validation['checks'].get('cover')
                if cover_not_asked and own == 'missing':
                    return {'success': False, 'error': RETAG_COVER_NOT_ASKED, 'retryable': True}
                result['message'] = RETAG_KEEPS_FILE_COVER if own == 'correct' else RETAG_NO_COVER_FOUND
        return result

    def _album_art_ids(self, album_id) -> dict:
        """the ids an album is known by, so a cover is looked up by its exact
        release before anyone searches by name."""
        try:
            conn = self.db._get_connection()
            try:
                row = conn.execute(
                    "SELECT spotify_id, musicbrainz_id, external_ids FROM lib2_albums WHERE id=?",
                    (int(album_id),)).fetchone()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - the name search still runs
            logger.debug("album ids not read for cover lookup: %s", exc)
            return {}
        if not row:
            return {}
        try:
            ids = json.loads(row[2] or '{}')
        except (TypeError, ValueError):
            ids = {}
        ids = {str(k): str(v) for k, v in (ids if isinstance(ids, dict) else {}).items() if v}
        if row[0]:
            ids.setdefault('spotify', str(row[0]))
        if row[1]:
            ids.setdefault('musicbrainz', str(row[1]))
        ids.pop('lastfm', None)
        return ids

    def _fix_uncatalogued_bad_file(self, file_path, details, *, reason: str,
                                   noun: str, quarantine: bool = True) -> dict:
        """Apply a delete-and-re-download finding that names a FILE, not a track.

        The corruption detector walks the library folders as well as the
        catalogue, so it raises findings with ``entity_type='file'`` and no
        ``entity_id`` — audio sitting in the transfer tree that no ``lib2``
        row points at. Both handlers below used to refuse those outright
        ("No track ID associated with this finding"), which left the row
        pending forever, retried by every "fix all", and — worse — put the
        #1143 retire-on-vanished path out of reach, so a finding naming a file
        that had long since moved or been quarantined could never be closed.

        For a file nothing references, deleting it IS the whole fix: there is
        no track to put back on the wishlist, so the promise is what has to
        go, not the button.
        """
        target = file_path or details.get('original_path') or details.get('file_path')
        if not target:
            return {'success': False,
                    'error': 'No track ID or file path associated with this finding'}
        from core.library2.paths import (
            missing_path_root_is_healthy, resolve_lib2_path,
        )

        resolved = target if os.path.isfile(target) else (
            resolve_lib2_path(target, config_manager=self._config_manager) or target
        )
        if not os.path.exists(resolved):
            if not missing_path_root_is_healthy(resolved, self._config_manager):
                # A folder we cannot see is a mount we cannot see. Retiring the
                # finding here would throw away the only record of the problem.
                return {
                    'success': False,
                    'error': (
                        'Storage for this file is not reachable right now — '
                        'refusing to close this finding. '
                        + _path_mapping_hint(self._config_manager)
                    ),
                    'retryable': True,
                }
            # stale=True: no retry can ever succeed, so `fix_finding` retires
            # the row as obsolete instead of leaving it pending (#1143).
            return {'success': False, 'stale': True,
                    'error': f'File no longer on disk: {os.path.basename(target)}'}
        removed = self._remove_native_repair_file(
            target, details, reason=reason, quarantine=quarantine)
        if not removed.get('success'):
            return removed
        done = (f'Moved the {noun} to the deleted folder' if quarantine
                else f'Deleted the {noun}')
        return {
            'success': True,
            'action': 'deleted_file',
            'message': (f'{done}. It is not in your library, so nothing was '
                        'queued to replace it.'),
        }

    def _fix_short_preview_track(self, entity_type, entity_id, file_path, details):
        """Approve a preview-clip finding: delete the ~30s preview file, drop its DB row, and
        re-add the track to the wishlist (full payload) so the real version downloads. Mirrors
        the dead-file 'redownload' payload + the acoustid-mismatch file delete. (Tools #937-adj)
        """
        if not entity_id:
            return self._fix_uncatalogued_bad_file(
                file_path, details, reason='short_preview_track',
                noun='preview clip')
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale
        native_track_id = _lib2_id(entity_id)
        row = self._load_lib2_redownload_row(native_track_id)
        if not row:
            return {'success': False, 'error': 'Track not found in the Library'}
        removed = self._remove_native_repair_file(file_path, details, reason='short_preview_track')
        if not removed.get('success'):
            return removed
        title = row.get('title') or details.get('title') or 'Unknown'
        return {
            'success': True,
            'action': 'redownload',
            'message': (
                f'Deleted preview clip and queued "{title}" for full download'
                if removed.get('deleted_file')
                else f'Queued "{title}" for full download (file already gone)'
            ),
            'library_v2_file_deleted': True,
            'repair_intent': 'redownload',
        }

    def _fix_corrupt_audio(self, entity_type, entity_id, file_path, details):
        """Approve a corrupt-file finding: move the damaged file to the deleted-files
        quarantine and queue the track again so the real version downloads.
        Frame-corrupt audio can't be repaired by re-tagging — the data is gone — so a
        fresh download is the only cure (#1000).

        Quarantined rather than deleted: until a replacement has actually arrived,
        the damaged copy is still the only one, and it can be restored from the
        deleted-files manager if the re-download never succeeds.
        """
        if not entity_id:
            return self._fix_uncatalogued_bad_file(
                file_path, details, reason='corrupt_audio', noun='corrupt file',
                quarantine=True)
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale
        native_track_id = _lib2_id(entity_id)
        row = self._load_lib2_redownload_row(native_track_id)
        if not row:
            return {'success': False, 'error': 'Track not found in the Library'}
        removed = self._remove_native_repair_file(
            file_path, details, reason='corrupt_audio', quarantine=True)
        if not removed.get('success'):
            return removed
        title = row.get('title') or details.get('title') or 'Unknown'
        return {
            'success': True,
            'action': 'redownload',
            'message': (
                f'Moved the corrupt file to the deleted folder and queued "{title}" for download'
                if removed.get('deleted_file')
                else f'Queued "{title}" for download (file already gone)'
            ),
            'library_v2_file_deleted': True,
            'repair_intent': 'redownload',
        }

    def _fix_fake_lossless(self, entity_type, entity_id, file_path, details):
        """Approve a fake-lossless finding. ``details['_fix_action']``:
           'redownload' (default) — move the transcode to the deleted-files
               quarantine and want the track again, so a real lossless copy
               downloads under its quality profile
           'delete' — quarantine it without a replacement; the track is
               unmonitored once no other usable file is left

        Upstream keeps the fake file and adds a wishlist row. Here the wanted
        projection reads the file's claimed format — exactly what a transcode
        lies about — so a track with the fake FLAC stays satisfied until the
        file leaves the catalogue. Quarantined, not deleted: until a real copy
        arrives the transcode is the only playable one, and it can be restored
        from the deleted-files manager.

        The subject is the FILE, ``lib2:<file id>`` (dd28-27); its track comes
        from that row.
        """
        fix_action = str(details.get('_fix_action') or 'redownload')
        if fix_action not in ('redownload', 'delete'):
            return {'success': False,
                    'error': f'Unknown action for a fake lossless file: {fix_action}'}
        if not entity_id:
            if fix_action != 'delete':
                # A file the catalogue does not know names no track to want
                # again. Quarantining it under "Re-download" would remove
                # playable audio and replace it with nothing.
                return {'success': False,
                        'error': ('This file is not in your library, so there is '
                                  'nothing to re-download. Delete it, or import it first.')}
            return self._fix_uncatalogued_bad_file(
                file_path, details, reason='fake_lossless',
                noun='fake lossless file', quarantine=True)
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale
        file_id = _lib2_id(entity_id)
        recorded = ((details.get('library_v2') or {}).get('file_id'))
        if recorded not in (None, '') and str(recorded) != str(file_id):
            return {'success': False, 'stale_subject': True,
                    'error': ('This finding names a different file than it was '
                              'raised for — re-run the scan')}
        conn = None
        try:
            conn = self.db._get_connection()
            file_row = conn.execute(
                "SELECT track_id, path FROM lib2_track_files WHERE id=? "
                "AND COALESCE(file_state,'active') NOT IN ('missing_confirmed','deleted')",
                (file_id,),
            ).fetchone()
        finally:
            if conn:
                conn.close()
        if not file_row or file_row['track_id'] is None:
            return {'success': False, 'stale': True,
                    'error': 'The file is no longer in the library'}
        track_id = int(file_row['track_id'])
        row = self._load_lib2_redownload_row(track_id)
        if not row:
            return {'success': False, 'error': 'Track not found in the Library'}
        # The catalogue path, not the scan's resolved one: the journal files
        # the move under the album that owns this path.
        removed = self._remove_native_repair_file(
            file_row['path'] or file_path, details, reason='fake_lossless',
            quarantine=True)
        if not removed.get('success'):
            return removed
        title = row.get('title') or details.get('title') or 'Unknown'
        moved = ('Moved the fake lossless file to the deleted folder'
                 if removed.get('deleted_file') else 'The fake lossless file was already gone')
        others = self._other_usable_lib2_files(track_id, file_row['path'])
        payload = {'success': True, 'library_v2_file_deleted': True}
        if fix_action == 'redownload':
            payload.update(
                action='redownload',
                message=(f'{moved}; "{title}" keeps its other file, so its quality '
                         f'profile decides whether a lossless copy is still wanted'
                         if others else f'{moved} and queued "{title}" for download'),
                repair_intent='redownload',
            )
        else:
            payload.update(action='deleted_file', message=f'{moved}; nothing was queued')
            if not others:
                payload['repair_intent'] = 'remove'
        return payload

    def _fix_orphan_file(self, entity_type, entity_id, file_path, details):
        """Handle an orphan file — move to staging or delete based on user choice.

        The fix_action is passed via details['_fix_action']:
          'staging' — move file to the staging folder for import
          'delete'  — delete file from disk
          'delete_confirmed' — delete, after the user saw the library track
                               that shares its filename
          'index'   — add it to the library where it is, identity from its
                      own tags (#2794). Only a file in a music library
                      folder; nothing on disk is moved or written
        If no action specified, returns an error asking the user to choose.
        """
        fix_action = details.get('_fix_action', '')
        confirmed = fix_action == 'delete_confirmed'
        if confirmed:
            fix_action = 'delete'
        if fix_action not in ('staging', 'delete', 'index'):
            return {'success': False, 'error': 'Please choose an action: move to staging or delete',
                    'needs_action': True}

        if not file_path:
            return {'success': False, 'error': 'No file path associated with this finding'}

        try:
            # Resolve path in case of cross-environment mismatch
            download_folder = None
            if self._config_manager:
                download_folder = self._config_manager.get('soulseek.download_path', '')
            resolved = _resolve_file_path(file_path, self.transfer_folder, download_folder, config_manager=self._config_manager) or file_path

            if not os.path.exists(resolved):
                return {'success': True, 'action': 'already_gone',
                        'message': 'File was already removed'}

            # The file may have entered the catalogue since the finding was
            # raised. Fail closed if the DB cannot be read: neither action may
            # move or delete a file whose current status is unknown.
            from core.repair_jobs.orphan_file_detector import (
                is_tracked_path, same_name_library_paths, tracked_suffixes_for,
            )
            try:
                # only the tracked files with this file's name are read: the
                # whole catalogue, once per finding, made a bulk fix take hours
                suffixes = tracked_suffixes_for(self.db, resolved)
            except Exception as e:
                logger.error("Could not recheck orphan file against tracks: %s", e,
                             exc_info=True)
                return {'success': False, 'error':
                        'Could not verify whether this file is now tracked; no file was changed'}
            if is_tracked_path(resolved, suffixes):
                return {'success': True, 'action': 'already_tracked',
                        'message': 'File is now tracked in the library; no file was changed'}
            # a library track with the same filename in another album may be
            # this song or a different one. staging keeps the file so it goes
            # ahead. a delete shows the user that track and waits for a yes:
            # refusing both with no way past left these stuck for good.
            if fix_action == 'delete' and not confirmed and is_tracked_path(resolved, suffixes, min_depth=1):
                try:
                    library_paths = same_name_library_paths(self.db, resolved)
                except Exception as e:
                    logger.debug("same-name library lookup failed: %s", e)
                    library_paths = []
                return {'success': False, 'needs_confirm': True, 'library_paths': library_paths,
                        'error': 'A library track has the same filename in another folder. '
                                 'Check it is the same song before deleting this file.'}

            if fix_action == 'index':
                return self._index_orphan_in_place(resolved)

            if fix_action == 'staging':
                # Move to staging folder
                staging_path = './Staging'
                if self._config_manager:
                    staging_path = self._config_manager.get('import.staging_path', './Staging')
                staging_path = self._resolve_path(staging_path)
                os.makedirs(staging_path, exist_ok=True)

                dest = os.path.join(staging_path, os.path.basename(resolved))
                # Avoid overwriting existing files in staging
                if os.path.exists(dest):
                    base, ext = os.path.splitext(os.path.basename(resolved))
                    counter = 1
                    while os.path.exists(dest):
                        dest = os.path.join(staging_path, f"{base} ({counter}){ext}")
                        counter += 1

                import shutil
                shutil.move(resolved, dest)

                # Clean up empty parent directories
                self._cleanup_empty_parents(resolved)

                # Nudge the auto-import worker so the file doesn't sit in
                # staging until the next poll cycle. When auto-import is
                # disabled the worker isn't running and this is a safe
                # no-op — the message below says so honestly instead of
                # promising an import that will never come (Specialmed:
                # "moved to staging... not automatically added to the
                # database... ss wants to redownload the track").
                self._trigger_auto_import_scan()
                auto_import_on = bool(
                    self._config_manager
                    and self._config_manager.get('auto_import.enabled', False)
                )
                if auto_import_on:
                    message = 'Moved to staging folder — auto-import will pick it up'
                else:
                    message = ('Moved to staging folder. Auto-import is off, so it '
                               'will NOT be imported automatically — import it from '
                               'the Import page, or enable auto-import in Settings.')

                return {'success': True, 'action': 'moved_to_staging',
                        'message': message}

            elif fix_action == 'delete':
                # Journalled like every other physical delete. An orphan has no
                # catalogue row, so `_delete_journal_subject` files it under
                # `files`/0 — a record with no owner still beats no record.
                from core.library2.file_delete import delete_files_journaled

                entity_type_, entity_id_ = self._delete_journal_subject([file_path, resolved])
                outcome = delete_files_journaled(
                    self.db,
                    targets=[{'path': resolved, 'stored_path': file_path}],
                    entity_type=entity_type_,
                    entity_id=entity_id_,
                    actor='repair:orphan_file',
                    config_manager=self._config_manager,
                    # An orphan legitimately lives outside the music roots —
                    # the transfer folder is where most of them are found.
                    require_library_root=False,
                )
                if not outcome.get('deleted'):
                    failure = (outcome.get('failed') or [{}])[0]
                    return {'success': False,
                            'error': f"Failed to handle orphan file: "
                                     f"{failure.get('error') or 'unknown error'}"}
                self._cleanup_empty_parents(resolved)
                return {'success': True, 'action': 'deleted_file',
                        'message': 'Deleted orphan file from disk',
                        'delete_operation_id': outcome.get('operation_id')}

        except OSError as e:
            return {'success': False, 'error': f'Failed to handle orphan file: {e}'}

    def _protected_root_dirs(self):
        """Configured roots that must never be auto-removed as 'empty'.

        The transfer folder plus everything ``protected_root_dirs()`` knows
        (staging / download / transfer from settings) — issue #976 / the
        Specialmed report: a staging folder nested under the transfer folder
        (UnRaid single-share) was rmdir'd when a repair fix emptied it.
        All paths in canonical ``config_root_path`` form, normpath'd.
        """
        try:
            from core.imports.file_ops import protected_root_dirs
            roots = {os.path.normpath(p) for p in protected_root_dirs() if p}
        except Exception:
            roots = set()
        roots.add(os.path.normpath(self.transfer_folder))
        return roots

    def _trigger_auto_import_scan(self):
        """Nudge the auto-import worker to scan the staging folder now.

        Best effort: the worker handle lives in ``api.import_routes`` (deferred
        import — the repair worker must not depend on the API layer at module
        load). ``trigger_scan()`` on a non-running worker is a safe no-op, so
        this never starts background processing the user didn't ask for; it
        only shortens the wait when the worker is actually running.
        """
        try:
            from api.import_routes import auto_import_worker
        except Exception as e:
            logger.debug("Could not reach auto-import worker: %s", e)
            return
        try:
            if auto_import_worker is not None:
                auto_import_worker.trigger_scan()
        except Exception as e:
            logger.debug("Could not trigger auto-import scan: %s", e)

    def _cleanup_empty_parents(self, file_path):
        """Remove empty parent directories up to 3 levels.

        Never removes the transfer folder or any configured root (staging /
        download / transfer) — even when nested and empty.
        """
        try:
            protected = self._protected_root_dirs()
            parent = os.path.dirname(file_path)
            for _ in range(3):
                if (parent and os.path.isdir(parent)
                        and os.path.normpath(parent) not in protected
                        and not os.listdir(parent)):
                    os.rmdir(parent)
                    parent = os.path.dirname(parent)
                else:
                    break
        except OSError:
            pass

    def _fix_track_number(self, entity_type, entity_id, file_path, details):
        """Renumber a track from its release's tracklist: the catalogue first,
        then its files follow by the approved road (Re-tag's writer for the
        number tags, the Reorganize queue for the file name)."""
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale
        track_id = _lib2_id(entity_id)
        if track_id is None:
            # the old folder scan named files, not tracks
            return {'success': False,
                    'error': 'This finding is from the old folder scan; run Track Number Repair again'}
        from core.repair_jobs.follow import follow_approved, follow_note
        from core.repair_jobs.track_number_repair import NUMBER_FIELDS, apply_track_number_fix
        settings = (self._config_manager.get('repair.jobs.track_number_repair.settings', {})
                    if self._config_manager else {}) or {}
        result = apply_track_number_fix(self.db, track_id, details or {}, settings=settings)
        if not result.get('success') or result.get('action') != 'fixed_track_number':
            return result
        followed = follow_approved(self, [track_id], NUMBER_FIELDS,
                                   reorganize=bool(settings.get('reorganize_files', True)),
                                   config_manager=self._config_manager)
        tags = followed.get('tags') or {}
        if tags.get('failed'):
            return {'success': False, 'retryable': True,
                    'error': f"{result['message']}; " + '; '.join(
                        str(e.get('error')) for e in tags.get('errors') or [])[:300]}
        if 'reorganize' in followed:
            result['reorganize'] = followed['reorganize']
        result['message'] = f"{result['message']}{follow_note(followed)}"
        return result

    def _record_lossy_replacement(self, entity_id, file_path, new_db_path,
                                  *, resolved=None, file_id=None,
                                  acquired_quality=None,
                                  retention_transforms=None,
                                  primary_manual=False) -> None:
        """The profile replaced the source — name the derivative that survived.

        The old write addressed the legacy row by the finding's entity id,
        which for every finding ``lossy_converter`` can produce is ``lib2:<n>``:
        it matched nothing and reported nothing, so the catalogue kept pointing
        at the FLAC that had just been removed.
        """
        from core.quality.model import AudioQuality
        from core.quality.retention import quality_json, transforms_json

        try:
            acquired_json = quality_json(
                AudioQuality.from_dict(acquired_quality)
                if isinstance(acquired_quality, dict) else acquired_quality
            )
        except (AttributeError, TypeError, ValueError):
            acquired_json = None
        retention_json = transforms_json(retention_transforms)
        native_track_id = _lib2_id(entity_id)
        conn = self.db._get_connection()
        try:
            if file_id:
                cursor = conn.execute(
                    """UPDATE lib2_track_files
                          SET path=?, file_state='active', file_role='derivative',
                              primary_manual=?,
                              derived_from_file_id=NULL,
                              acquired_quality_json=COALESCE(?, acquired_quality_json),
                              retention_json=COALESCE(?, retention_json),
                              updated_at=CURRENT_TIMESTAMP
                        WHERE id=?""",
                    (new_db_path, int(bool(primary_manual)), acquired_json,
                     retention_json, int(file_id)),
                )
            elif native_track_id is not None:
                cursor = conn.execute(
                    """UPDATE lib2_track_files
                          SET path=?, file_state='active', file_role='derivative',
                              primary_manual=?,
                              derived_from_file_id=NULL,
                              acquired_quality_json=COALESCE(?, acquired_quality_json),
                              retention_json=COALESCE(?, retention_json),
                              updated_at=CURRENT_TIMESTAMP
                        WHERE track_id=? AND path IN (?,?)""",
                    (new_db_path, int(bool(primary_manual)), acquired_json,
                     retention_json, native_track_id,
                     file_path, resolved or file_path),
                )
            else:
                cursor = conn.execute(
                    """UPDATE lib2_track_files
                          SET path=?, file_state='active', file_role='derivative',
                              primary_manual=?,
                              derived_from_file_id=NULL,
                              acquired_quality_json=COALESCE(?, acquired_quality_json),
                              retention_json=COALESCE(?, retention_json),
                              updated_at=CURRENT_TIMESTAMP
                        WHERE path IN (?,?)""",
                    (new_db_path, int(bool(primary_manual)), acquired_json,
                     retention_json,
                     file_path, resolved or file_path),
                )
            if cursor.rowcount != 1:
                raise RuntimeError("lossy replacement did not resolve exactly one file row")
            from core.library2.track_files import notify_file_moved
            notify_file_moved(conn, resolved or file_path, new_db_path, track_id=native_track_id)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _art_lock_column(cursor, table: str) -> bool:
        """Return whether an older/test schema already has ``art_locked``."""
        try:
            cursor.execute(f"PRAGMA table_info({table})")
            return any(row[1] == 'art_locked' for row in cursor.fetchall())
        except Exception:
            return False

    def _fix_artist_art(self, album_id, details):
        """Apply the found ARTIST image to the album's artist (DB thumb only —
        artist art has no per-file embed). Pache711: independently applyable
        from the album art on the same finding."""
        artist_url = details.get('found_artist_url')
        if not artist_url:
            return {'success': False, 'error': 'No artist image found in finding details'}
        stale = _stale_legacy_subject(album_id)
        if stale:
            return stale
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            native_album_id = _lib2_id(album_id)
            has_lock = self._art_lock_column(cursor, 'lib2_artists')
            cursor.execute(
                "UPDATE lib2_artists SET image_url = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = (SELECT primary_artist_id FROM lib2_albums WHERE id = ?)"
                + (" AND COALESCE(art_locked, 0) = 0" if has_lock else ""),
                (artist_url, native_album_id))
            conn.commit()
            if cursor.rowcount == 0:
                if has_lock:
                    cursor.execute(
                        "SELECT COALESCE(art_locked, 0) FROM lib2_artists "
                        "WHERE id = (SELECT primary_artist_id FROM lib2_albums WHERE id = ?)",
                        (native_album_id,))
                    row = cursor.fetchone()
                    if row is not None and row[0]:
                        return {'success': True, 'action': 'kept_chosen_artist_art',
                                'message': 'Kept your chosen artist photo'}
                return {'success': False, 'error': 'Artist not found for this album'}
        finally:
            if conn:
                conn.close()
        return {'success': True, 'action': 'applied_artist_art',
                'message': 'Applied artist image'}

    def _fix_missing_artist_art(self, entity_type, entity_id, file_path, details):
        """Apply a found photo directly to a lib2_artists row (Phase 12)."""
        artist_url = (details or {}).get('found_artist_url')
        if not artist_url:
            return {'success': False, 'error': 'No artist image found in finding details'}
        raw_id = (details or {}).get('artist_id') or entity_id
        native_artist_id = _lib2_id(raw_id) if not isinstance(raw_id, int) else int(raw_id)
        if native_artist_id is None:
            try:
                native_artist_id = int(str(raw_id).replace('lib2:', ''))
            except (TypeError, ValueError):
                return {'success': False, 'error': 'No artist ID associated with this finding'}
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            has_lock = self._art_lock_column(cursor, 'lib2_artists')
            cursor.execute(
                "UPDATE lib2_artists SET image_url = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?" + (" AND COALESCE(art_locked, 0) = 0" if has_lock else ""),
                (artist_url, native_artist_id),
            )
            conn.commit()
            if cursor.rowcount == 0:
                if has_lock:
                    row = cursor.execute(
                        "SELECT COALESCE(art_locked, 0) FROM lib2_artists WHERE id = ?",
                        (native_artist_id,),
                    ).fetchone()
                    if row is not None and row[0]:
                        return {
                            'success': True,
                            'action': 'kept_chosen_artist_art',
                            'message': 'Kept your chosen artist photo',
                        }
                return {'success': False, 'error': 'Artist not found in database'}
        finally:
            if conn:
                conn.close()
        return {
            'success': True,
            'action': 'applied_artist_art',
            'message': 'Applied artist image',
        }

    def _finding_details(self, finding_id: int, finding_type: str) -> Optional[dict]:
        conn = None
        try:
            conn = self.db._get_connection()
            row = conn.execute(
                "SELECT details_json FROM repair_findings WHERE id = ? AND finding_type = ?",
                (int(finding_id), finding_type)).fetchone()
        finally:
            if conn:
                conn.close()
        if row is None:
            return None
        try:
            return json.loads(row[0] or '{}') or {}
        except (TypeError, ValueError):
            return {}

    def cover_finding_state(self, finding_id: int) -> Optional[dict]:
        """#2169: a cover finding's three places as they are now, the found
        cover, and what Apply Art would do in each"""
        details = self._finding_details(finding_id, 'missing_cover_art')
        if details is None:
            return None
        from core.repair_jobs.cover_art_state import cover_state
        return cover_state(self.db, self._config_manager, finding_id, details)

    def cover_finding_image(self, finding_id: int, place: str) -> Optional[bytes]:
        details = self._finding_details(finding_id, 'missing_cover_art')
        if details is None:
            return None
        from core.repair_jobs.cover_art_state import cover_image
        return cover_image(self.db, self._config_manager, details, place)

    def _cover_for_apply(self, album_id, wanted, found_url):
        """#2202: the cover Apply Art writes, as (pick, bytes): the tile the
        user picked, else the best there is, the library's own first, then
        the folder's, the files', and a found one. (None, None) when there
        is none to read"""
        from core.repair_jobs.cover_art_state import PICKS, pick_bytes
        for pick in ([wanted] if wanted else PICKS):
            try:
                data = pick_bytes(self.db, self._config_manager, int(album_id), pick, found_url)
            except Exception as e:  # noqa: BLE001 - one unreadable cover, try the next
                logger.debug("cover %s for album %s not read: %s", pick, album_id, e)
                data = None
            if data:
                return pick, data
        return None, None

    def _fix_missing_cover_art(self, entity_type, entity_id, file_path, details):
        """Apply a cover. ``_fix_action`` selects the target (Pache711):
        'album' (default — DB thumb + embed into files + cover.jpg), 'artist'
        (the artist's DB image), or 'both'. 'album:<pick>' (#2202) uses the
        cover of one tile of the finding: library, folder, files or found."""
        # #2202: 'album:<pick>' applies the cover of one tile: library,
        # folder, files or found. plain 'album' takes the best there is
        target, _, wanted = str(details.get('_fix_action') or 'album').strip().lower().partition(':')
        if target not in ('album', 'artist', 'both'):
            target = 'album'
        from core.repair_jobs.cover_art_state import PICKS
        if wanted not in PICKS:
            wanted = ''

        album_id = details.get('album_id') or entity_id
        if not album_id:
            return {'success': False, 'error': 'No album ID associated with this finding'}
        stale = _stale_legacy_subject(album_id)
        if stale:
            return stale

        # Artist-only path: nothing to do with album files.
        if target == 'artist':
            return self._fix_artist_art(album_id, details)

        artist_result = None
        if target == 'both':
            artist_result = self._fix_artist_art(album_id, details)

        artwork_url = details.get('found_artwork_url')
        native_album_id = _lib2_id(album_id)
        # #2202: Apply Art writes the picked cover, or the best one the album
        # already has: the library's, the folder's, the files'. a found url
        # is only one of them. it used to be required, so a library cover
        # that only had to reach the folder said "No artwork URL found"
        picked, cover_bytes = (self._cover_for_apply(native_album_id, wanted, artwork_url)
                               if native_album_id is not None else (None, None))
        # a found link that answered 404/410 (the #2383 heal marks it, and
        # so does the read just above) is no cover: storing it put the dead
        # link back right after the heal cleared it, and the two undid each
        # other on every Fix All (#2624)
        from core.library2.artwork import _gone_urls
        found_gone = bool(artwork_url) and artwork_url in _gone_urls
        if cover_bytes is None and (not artwork_url or found_gone):
            # 'both' but no album art — report the artist outcome if that ran.
            if artist_result is not None:
                return artist_result
            if found_gone and not wanted:
                # what this was filed for is gone, so no retry can apply it:
                # it retires, and the next scan looks again (#2890)
                return {'success': False, 'stale': True, 'error': (
                    'The cover a source had when this was found no longer loads, and there is '
                    'no other cover to copy. Use Change cover to pick one')}
            if wanted:
                return {'success': False, 'error': (
                    f"{_COVER_PICK_WORDS[wanted].capitalize()} could not be read any more. "
                    "Rescan the album, or use Change cover to pick one")}
            return {'success': False, 'error': (
                'There is no cover to copy: none in the library, the audio files or the '
                'album folder, and no source had one. Use Change cover to pick one')}

        conn = None
        track_paths = []
        album_title = details.get('album_title')
        artist_name = details.get('artist')
        mbid = details.get('musicbrainz_release_id')
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            has_lock = self._art_lock_column(cursor, 'lib2_albums')
            cursor.execute(
                "SELECT image_url, %s FROM lib2_albums WHERE id = ?"
                % ("COALESCE(art_locked, 0)" if has_lock else "0"),
                (native_album_id,))
            existing = cursor.fetchone()
            if existing is None:
                return {'success': False, 'error': 'Album not found in database'}

            library_has = bool((existing[0] or '').strip())
            locked = bool(existing[1]) and library_has
            # the default pick tries the library's cover first: passing over
            # it to a found one means its saved link no longer loads
            library_dead = library_has and picked == 'found' and not wanted and not locked
            if picked == 'found' and wanted == 'found' and library_has:
                # the user picked the found cover over the library's own:
                # it replaces it, the same as Change cover does
                from core.library2.artwork import apply_manual_artwork
                if apply_manual_artwork(self.db, conn, 'album', native_album_id, artwork_url,
                                        profile_id=int(details.get('library_owner_id') or 1)):
                    conn.commit()
                else:
                    conn.rollback()
                    return {'success': False, 'error': 'The found cover could not be saved to the library'}
            elif locked:
                # A manual pick outranks a repair/provider candidate.
                logger.info(
                    "[repair] album %s art is locked — keeping the chosen cover",
                    native_album_id,
                )
            elif artwork_url and picked in ('found', None) and (not library_has or library_dead):
                # only when the library has no cover, or one that no longer
                # loads (#2202): a finding for a file with no embedded art
                # replaced the album's cover with the provider's (a 360px
                # discogs image over a good one). judged now, not at scan
                # time: a cover saved since then is kept
                cursor.execute(
                    "UPDATE lib2_albums SET image_url = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (artwork_url, native_album_id))
                conn.commit()
                if library_dead:
                    from core.library2.artwork import invalidate_artwork
                    invalidate_artwork(self.db, 'album', native_album_id)
            if picked not in ('library', 'found'):
                # the files' or the folder's cover fills the files and the
                # folder; the library keeps what it has. the check after the
                # fix judges only those
                details['found_artwork_url'] = None
                details['db_missing'] = not library_has
            cursor.execute("""
                SELECT al.title, ar.name, al.musicbrainz_id
                FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                WHERE al.id = ?
            """, (native_album_id,))
            meta_row = cursor.fetchone()
            if meta_row:
                album_title = album_title or meta_row[0]
                artist_name = artist_name or meta_row[1]
                mbid = mbid or meta_row[2]
            linked = details.get('library_v2') or {}
            selected_ids = linked.get('file_ids') or ([linked['file_id']] if linked.get('file_id') else [])
            if 'library_owner_id' in details:
                owners = [details['library_owner_id']]
            elif file_path:
                owners = [r[0] for r in cursor.execute(
                    "SELECT DISTINCT owner_profile_id FROM lib2_track_files WHERE path=?", (file_path,))]
            elif selected_ids:
                owners = [r[0] for r in cursor.execute(
                    "SELECT DISTINCT owner_profile_id FROM lib2_track_files WHERE id IN (%s)"
                    % ','.join('?' for _ in selected_ids), selected_ids)]
            else:
                from core.library_scope import current_library_scope, owner_for_scope
                owners = [owner_for_scope(current_library_scope())]
            owner_sql = ' OR '.join('f.owner_profile_id IS ?' for _ in owners) or '0'
            cursor.execute("""
                SELECT f.path FROM lib2_track_files f
                JOIN lib2_tracks t ON t.id = f.track_id
                WHERE t.album_id = ? AND f.path IS NOT NULL AND f.path != ''
                  AND COALESCE(f.file_state,'active') = 'active'
                  AND (%s)
            """ % owner_sql, (native_album_id, *owners))
            track_paths = [r[0] for r in cursor.fetchall()]
        finally:
            if conn:
                conn.close()

        # Resolve container/host path mismatches, keep only files that exist.
        download_folder = self._config_manager.get('soulseek.download_path', '') if self._config_manager else None
        resolved = []
        folder_there = False
        for p in track_paths:
            if native_album_id is not None:
                from core.library2.paths import resolve_lib2_path
                rp = resolve_lib2_path(p, config_manager=self._config_manager) or p
            else:
                rp = _resolve_file_path(p, self.transfer_folder, download_folder, config_manager=self._config_manager) or p
            if os.path.isfile(rp):
                resolved.append(rp)
            elif os.path.isdir(os.path.dirname(rp)):
                folder_there = True

        if not resolved and folder_there:
            # #1701: the album's folder is right here but its files aren't, so
            # they moved after the scan. calling that a success wrote nothing to
            # disk and hid it, same folder rule as retire_vanished_findings.
            return {'success': False, 'stale': True,
                    'error': "Cover saved to the library, but the album's files moved "
                             "since the scan so none were written. The next scan picks it up"}

        if not resolved:
            # Media-server-only album (no local files): DB thumbnail is all we can set.
            msg = 'Applied cover art to album (database only — no local files found)'
            if artist_result is not None and artist_result.get('success'):
                msg += ' + applied artist image'
            return {'success': True, 'action': 'applied_cover_art', 'message': msg}

        # #2169/#2202: the files and the folder get one cover, the one picked
        # on the finding (read above). a lookup by the art order here could
        # embed another
        from core.metadata.art_apply import apply_art_to_album_files
        metadata = {
            'artist': artist_name, 'album_artist': artist_name,
            'album': album_title, 'album_art_url': artwork_url,
            'musicbrainz_release_id': mbid,
        }
        album_info = {
            'album_name': album_title, 'album_image_url': artwork_url,
            'musicbrainz_release_id': mbid,
        }
        # Use the RESOLVED file's directory — NOT details['album_folder'], which
        # is the raw DB path (e.g. Jellyfin's /data/music) and frequently does
        # NOT exist inside the SoulSync container (only the resolved /app/...
        # path does). Passing the raw folder made os.path.isdir() fail in
        # apply_art_to_album_files, silently skipping the cover.jpg write while
        # embedding (which uses the resolved paths) still worked — Sokhi's
        # "embeds art but never writes cover.jpgs".
        # dd28-33: an album is not always one folder — CD1/CD2 and separate
        # edition folders are ordinary. Writing only into the FIRST file's
        # directory left every other folder permanently without a sidecar, and
        # because the finding is per release group it never came back to say
        # so. Group the resolved files by directory and write one sidecar per
        # folder; embedding is per file either way.
        by_folder: dict = {}
        for path in resolved:
            by_folder.setdefault(os.path.dirname(path), []).append(path)
        art_result = {}
        for folder, folder_files in sorted(by_folder.items()):
            folder_result = apply_art_to_album_files(
                folder_files, metadata, album_info, folder=folder, image_bytes=cover_bytes,
            )
            if not art_result:
                art_result = dict(folder_result)
                continue
            for key in ('embedded', 'skipped', 'failed'):
                art_result[key] = art_result.get(key, 0) + folder_result.get(key, 0)
            art_result['cover_written'] = (
                art_result.get('cover_written') or folder_result.get('cover_written')
            )
            art_result['read_only_fs'] = (
                art_result.get('read_only_fs') or folder_result.get('read_only_fs')
            )

        embedded = art_result.get('embedded', 0)
        if art_result.get('read_only_fs'):
            # The music folder is genuinely read-only at the OS level (the
            # write raised EROFS). Most common cause is a docker ':ro' volume,
            # but it can also be a read-only host mount (NFS/SMB exported ro),
            # a mergerfs/union read-only branch, or the library mounted from
            # another container as read-only — chmod can't change any of these.
            return {'success': False, 'action': 'applied_cover_art',
                    'error': ('Your music folder is READ-ONLY — the container cannot '
                              'write to it (chmod cannot change this). Check that the '
                              "volume isn't mapped ':ro', and that the underlying host "
                              'mount (NFS/SMB/mergerfs) is read-write, then recreate the '
                              'container. (Database thumbnail was still updated.)'),
                    'art_result': art_result}
        skipped = art_result.get('skipped', 0)
        failed = art_result.get('failed', 0)
        cover_written = art_result.get('cover_written')

        wrote_parts = []
        if embedded:
            wrote_parts.append(f'embedded into {embedded}/{len(resolved)} file(s)')
        if cover_written:
            wrote_parts.append('wrote cover.jpg')

        if wrote_parts:
            msg = f'Applied {_COVER_PICK_WORDS.get(picked, "the cover")}: ' + ' + '.join(wrote_parts)
        elif failed:
            # Real per-file write failures that were NOT a read-only mount
            # (genuine EROFS is handled above) — almost always file/folder
            # permissions or a locked file.
            msg = (f'Updated database thumbnail, but could not write art to '
                   f'{failed} file(s) — check file/folder permissions')
        elif skipped and art_result.get('embedding_off'):
            # nothing was looked at: embedding is switched off in settings
            msg = ('Embedding cover art is off in Settings, so no file was changed. '
                   'Database thumbnail updated')
        elif skipped:
            # Every file already had embedded art and no new cover.jpg was
            # needed — nothing to do, NOT a failure. This is the case that made
            # the old "(read-only?)" message fire on perfectly writable
            # libraries (Boulder on Windows, Sokhi): the files were simply
            # already arted, so embedded==0 and cover_written==False.
            msg = f'Cover art already present on all {skipped} file(s) — database thumbnail updated'
        else:
            # No file art applied and nothing found to write.
            msg = 'Updated database thumbnail (no file artwork was applied)'
        if artist_result is not None and artist_result.get('success'):
            msg += ' + applied artist image'
        return {'success': True, 'action': 'applied_cover_art', 'message': msg, 'art_result': art_result}

    def _resolve_finding_path(self, entity_id, raw_path):
        """Resolve a finding's stored path the same way its scan did.

        Native (``lib2:<id>``) findings must resolve through ``resolve_lib2_path``
        — the same resolver the Lyrics Filler/ReplayGain Filler scans use to
        confirm a file exists — not the generic/legacy ``_resolve_file_path``.
        The two can disagree (mount/container mapping), which is exactly what
        produced a false "File not found on disk" for a file Library v2 could
        still play (docs §79, LV2-LYRICS-01). Returns ``(resolved_path, native_track_id)``.
        """
        native_track_id = _lib2_id(entity_id)
        if native_track_id is not None:
            from core.library2.paths import resolve_lib2_path
            resolved = resolve_lib2_path(raw_path, config_manager=self._config_manager) or raw_path
        else:
            download_folder = self._config_manager.get('soulseek.download_path', '') if self._config_manager else None
            resolved = _resolve_file_path(raw_path, self.transfer_folder, download_folder,
                                          config_manager=self._config_manager) or raw_path
        return resolved, native_track_id

    def _refresh_lib2_tag_cache(self, details, resolved_path):
        """Re-read a native file's tags right after an apply that changed them,
        so the tags/lyrics/ReplayGain badges reflect the write immediately
        instead of waiting for the next Refresh & Scan (docs §79, LV2-LYRICS-01
        acceptance criterion 3). ``details['library_v2']['file_id']`` is set by
        ``subject_details()`` for native findings and by the legacy-finding
        convergence sync — a finding without it is a no-op, not an error."""
        file_id = (details.get('library_v2') or {}).get('file_id')
        if not file_id:
            return
        try:
            from core.library2.tag_cache import read_and_persist_tag_cache
            conn = self.db._get_connection()
            try:
                read_and_persist_tag_cache(conn, int(file_id), resolved_path)
                conn.commit()
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001
            logger.debug("Failed to refresh lib2 tag cache for file %s: %s", file_id, e)

    def _fix_mbid_mismatch(self, entity_type, entity_id, file_path, details):
        """A wrong recording id: cleared in the catalogue (while it still holds
        the id the finding names), then Re-tag's writer takes it out of the
        track's files, so a media server falls back to their title and artist.
        """
        from core.repair_jobs.mbid_mismatch_detector import RECORDING_TAG, apply_recording_fix
        track_id = _lib2_id(entity_id)
        result = apply_recording_fix(self.db, track_id, details or {})
        if not result.get('success'):
            return result
        return self._follow_tags(result, track_id, [RECORDING_TAG], clear=[RECORDING_TAG])

    def _fix_album_mbid_mismatch(self, entity_type, entity_id, file_path, details):
        """A file of an album carrying another release id than the library
        holds: Re-tag's writer puts the library's into that file. Only the
        file the finding names; the album's others already agree."""
        from core.repair_jobs.mbid_mismatch_detector import RELEASE_TAG
        track_id = _lib2_id(entity_id)
        if track_id is None:
            return {'success': False, 'error': 'The finding names no library track'}
        return self._follow_tags(
            {'success': True, 'action': 'rewrote_album_mbid',
             'message': (f'Album MBID on "{details.get("title", "track")}" set to the library\'s '
                         f'({str(details.get("library_mbid") or "")[:8]}…)')},
            track_id, [RELEASE_TAG])

    def _follow_tags(self, result, track_id, fields, *, clear=()):
        """the approved road for a tag-only fix: Re-tag's writer for exactly
        ``fields`` of the track's files. A write that failed is the fix's
        failure; the catalogue half stands and the fix can be retried."""
        from core.library2.retag import write_approved
        from core.repair_jobs.follow import follow_note
        stats = write_approved(self.db, [int(track_id)], list(fields), clear=clear)
        if stats.get('failed'):
            return {'success': False, 'retryable': True,
                    'error': '; '.join(str(e.get('error')) for e in stats.get('errors') or [])[:300]
                             or 'Tag write failed'}
        result['message'] = f"{result.get('message')}{follow_note({'tags': stats})}"
        return result

    def _fix_missing_lyrics(self, entity_type, entity_id, file_path, details):
        """Apply a missing-lyrics finding: fetch + write the .lrc sidecar and
        embed the lyrics, via the same LyricsClient the import pipeline uses."""
        raw_path = details.get('file_path') or file_path
        if not raw_path:
            return {'success': False, 'error': 'No file path in finding'}
        resolved, native_track_id = self._resolve_finding_path(entity_id, raw_path)
        if not os.path.isfile(resolved):
            # stale=True: the file is gone, so no retry can ever succeed. Marks
            # the finding obsolete instead of leaving it pending forever (#1143).
            return {'success': False, 'stale': True,
                    'error': f'File not found on disk: {os.path.basename(raw_path)}'}
        if details.get('source') == 'whisper':
            try:
                from core import whisper_lyrics

                gen = whisper_lyrics.generate_lyrics_for_file(
                    resolved,
                    config_manager=self._config_manager,
                    embed=True,
                    background=not bool(details.get('_explicit_single_fix')),
                )
            except Exception as e:
                logger.error("Whisper lyrics fix failed for %s: %s", os.path.basename(raw_path), e)
                return {'success': False, 'error': str(e)}
            if not gen.get('success'):
                return {
                    'success': False,
                    'error': gen.get('error') or 'Whisper transcription failed',
                }
            if native_track_id is not None:
                self._refresh_lib2_tag_cache(details, resolved)
            model = gen.get('model') or ''
            suffix = f' ({model})' if model else ''
            return {
                'success': True,
                'action': 'applied_lyrics',
                'message': f'Generated synced lyrics with Whisper{suffix} (.lrc) + embedded',
            }

        try:
            from core.lyrics_client import lyrics_client
            duration = details.get('duration')
            # Prefer the detailed variant (#1879): it distinguishes a
            # definitive "LRCLib has no lyrics" from a transient failure
            # (429/503/timeout), whose real reason is surfaced instead of
            # the old misleading "no longer available?" text. The finding
            # stays pending either way, so a later run can retry.
            detailed = getattr(lyrics_client, 'create_lrc_file_detailed', None)
            if callable(detailed):
                ok, fetch_reason = detailed(
                    resolved,
                    details.get('track_title') or '',
                    details.get('artist') or '',
                    album_name=details.get('album_title'),
                    duration_seconds=int(duration) if duration else None,
                )
            else:
                ok = lyrics_client.create_lrc_file(
                    resolved,
                    details.get('track_title') or '',
                    details.get('artist') or '',
                    album_name=details.get('album_title'),
                    duration_seconds=int(duration) if duration else None,
                )
                fetch_reason = None
        except Exception as e:
            logger.error("Lyrics fix failed for %s: %s", os.path.basename(raw_path), e)
            return {'success': False, 'error': str(e)}
        if not ok:
            if fetch_reason:
                # Transient/permanent fetch failure — report the real
                # reason (e.g. "LRCLib rate-limited (429) — retry later").
                return {'success': False, 'error': fetch_reason}
            # Lyrics vanished between scan and apply (rare) — report, don't crash.
            return {'success': False, 'error': 'Could not fetch lyrics (no longer available?)'}
        if native_track_id is not None:
            self._refresh_lib2_tag_cache(details, resolved)
        return {'success': True, 'action': 'applied_lyrics', 'message': 'Wrote lyrics (.lrc) + embedded'}

    def _fix_missing_replaygain(self, entity_type, entity_id, file_path, details):
        """Apply a missing-ReplayGain finding: run the same ffmpeg ebur128 loudness
        analysis the import pipeline uses and write the RG tags in place (#437).
        A library file gets it through Re-tag (``_replaygain_through_retag``);
        the direct write below is for a file the library doesn't hold."""
        raw_path = details.get('file_path') or file_path
        if not raw_path:
            return {'success': False, 'error': 'No file path in finding'}
        resolved, native_track_id = self._resolve_finding_path(entity_id, raw_path)
        if not os.path.isfile(resolved):
            # stale=True: the file is gone, so no retry can ever succeed. Marks
            # the finding obsolete instead of leaving it pending forever (#1143).
            return {'success': False, 'stale': True,
                    'error': f'File not found on disk: {os.path.basename(raw_path)}'}
        file_id, track_id = self._finding_library_file(details, raw_path, resolved)
        if file_id and (native_track_id or track_id):
            return self._replaygain_through_retag(native_track_id or track_id, file_id, resolved)
        try:
            from core.replaygain import (analyze_track, write_replaygain_tags,
                                         is_ffmpeg_available, get_target_lufs)
            target = get_target_lufs(self._config_manager)
            if not is_ffmpeg_available():
                return {'success': False, 'error': 'ffmpeg not available — cannot analyze ReplayGain'}
            lufs, peak_dbfs = analyze_track(resolved)
            # same formula as the import pipeline; target honours #1060's setting
            gain_db = target - lufs
            ok = write_replaygain_tags(resolved, gain_db, peak_dbfs)
        except Exception as e:
            logger.error("ReplayGain fix failed for %s: %s", os.path.basename(raw_path), e)
            return {'success': False, 'error': str(e)}
        if not ok:
            return {'success': False, 'error': 'Could not write ReplayGain tags'}
        if native_track_id is not None:
            self._refresh_lib2_tag_cache(details, resolved)
        return {'success': True, 'action': 'applied_replaygain',
                'message': f'Wrote ReplayGain ({gain_db:+.2f} dB)'}

    def _finding_library_file(self, details, raw_path, resolved):
        """``(file id, track id)`` of the library file a finding is about: its
        ``library_v2`` file id, or the active file at its path. ``(None, None)``
        when the library holds none"""
        file_id = (details.get('library_v2') or {}).get('file_id')
        try:
            conn = self.db._get_connection()
            try:
                row = (conn.execute("SELECT id, track_id FROM lib2_track_files WHERE id = ?",
                                    (int(file_id),)).fetchone() if file_id else
                       conn.execute("SELECT id, track_id FROM lib2_track_files WHERE path IN (?, ?) "
                                    "AND COALESCE(file_state, 'active') = 'active' LIMIT 1",
                                    (raw_path, resolved)).fetchone())
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001 - no library file to name
            logger.debug("library file lookup failed for %s: %s", os.path.basename(raw_path), e)
            return None, None
        if not row:
            return None, None
        return int(row[0]), (int(row[1]) if row[1] is not None else None)

    def _replaygain_through_retag(self, track_id, file_id, resolved):
        """a library file's ReplayGain: what the loudness check measured, or a
        measurement taken now and kept the same way, then written by Re-tag,
        the one writer of a library file's tags (its file lock, a locked
        album, hand-tagged files), over the file's own ReplayGain: that is
        what the finding offered (#1060 re-analyses at a new target)"""
        from core.library2 import loudness_worker as loud
        from core.library2.retag import write_approved
        from core.replaygain import analyze_track, get_target_lufs, is_ffmpeg_available
        target = get_target_lufs(self._config_manager)
        try:
            conn = self.db._get_connection()
            try:
                have = loud.stored_measurement(conn, int(file_id), target)
                if not have:
                    # #2408: nothing measured yet. one ffmpeg run, kept as
                    # the library's like the background check's
                    if not is_ffmpeg_available():
                        return {'success': False, 'error': 'ffmpeg not available — cannot analyze ReplayGain'}
                    lufs, peak_dbfs = analyze_track(resolved)
                    loud.store_measurement(conn, int(file_id), int(track_id), lufs, peak_dbfs, target)
                    conn.commit()
                    have = loud.stored_measurement(conn, int(file_id), target)
            finally:
                conn.close()
            stats = write_approved(self.db, [int(track_id)], ['replaygain'], file_ids=[int(file_id)])
        except Exception as e:
            logger.error("ReplayGain fix failed for %s: %s", os.path.basename(resolved), e)
            return {'success': False, 'error': str(e)}
        if not stats.get('replaygain'):
            if stats.get('locked'):
                return {'success': False, 'error': 'The album is locked for tag writes'}
            if stats.get('hand_tagged'):
                return {'success': False, 'error': 'The file is hand-tagged, so its tags are yours'}
            errors = stats.get('errors') or []
            return {'success': False, 'error': (errors[0].get('error') if errors else None)
                    or 'Could not write ReplayGain tags'}
        gain_db = (have or {}).get('track_gain') or 0.0
        return {'success': True, 'action': 'applied_replaygain',
                'message': f'Wrote ReplayGain ({gain_db:+.2f} dB)'}

    def _fix_zero_length_mp4(self, entity_type, entity_id, file_path, details):
        """Remux an AAC file that reads no length into a plain MP4 and put its
        tags back (Skowl). The audio is copied, not re-encoded."""
        raw_path = details.get('file_path') or file_path
        if not raw_path:
            return {'success': False, 'error': 'No file path in finding'}
        resolved, native_track_id = self._resolve_finding_path(entity_id, raw_path)
        if not os.path.isfile(resolved):
            return {'success': False, 'stale': True,
                    'error': f'File not found on disk: {os.path.basename(raw_path)}'}
        from core.downloads.mp4_remux import reads_zero_length, repair_streamed_mp4
        from core.repair_jobs.streamed_aac_repair import ffmpeg_path
        if not reads_zero_length(resolved):
            return {'success': True, 'action': 'fixed_length', 'message': 'Already reads its length'}
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            return {'success': False, 'error': 'ffmpeg not available, cannot fix the file'}
        if not repair_streamed_mp4(resolved, ffmpeg):
            return {'success': False, 'error': 'Could not fix the file, it was left as it was'}
        if native_track_id is not None:
            self._refresh_lib2_tag_cache(details, resolved)
        return {'success': True, 'action': 'fixed_length',
                'message': 'Fixed the length, tags kept'}

    def _fix_untagged_download(self, entity_type, entity_id, file_path, details):
        """write title/artist/album back from the download record. only the
        fields the file is missing, so a tag fixed by hand since the scan stays."""
        raw_path = details.get('file_path') or file_path
        if not raw_path:
            return {'success': False, 'error': 'No file path in finding'}
        download_folder = self._config_manager.get('soulseek.download_path', '') if self._config_manager else None
        resolved = _resolve_file_path(raw_path, self.transfer_folder, download_folder,
                                      config_manager=self._config_manager) or raw_path
        if not os.path.isfile(resolved):
            return {'success': False, 'stale': True,
                    'error': f'File not found on disk: {os.path.basename(raw_path)}'}
        from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
        keys = hand_tagged_path_keys(self.db)
        if is_hand_tagged_path(raw_path, keys) or is_hand_tagged_path(resolved, keys):
            return {'success': False, 'error': 'Hand-tagged file: its tags are left as they are'}
        from core.repair_jobs.untagged_downloads import missing_core_fields
        from core.tag_writer import read_file_tags, write_tags_to_file
        current = read_file_tags(resolved)
        missing = missing_core_fields(current)
        if not missing:
            return {'success': True, 'action': 'already_tagged',
                    'message': 'File already has its title, artist and album'}
        data = {}
        if 'title' in missing and details.get('track_title'):
            data['title'] = details['track_title']
        if 'artist' in missing and details.get('artist'):
            # track_artist: artist_name would also rewrite the album artist,
            # which this file is not missing
            data['track_artist'] = details['artist']
        if 'album' in missing and details.get('album_title'):
            data['album_title'] = details['album_title']
        if not current.get('track_number') and details.get('track_number'):
            data['track_number'] = details['track_number']
        if not data:
            return {'success': False, 'error': 'The download record has nothing to write'}
        result = write_tags_to_file(resolved, data, embed_cover=False)
        if not result.get('success'):
            return {'success': False, 'error': result.get('error') or 'Could not write tags'}
        written = result.get('written_fields') or []
        # the Library-v2 copy of this file shows the new tags right away
        try:
            conn = self.db._get_connection()
            try:
                row = conn.execute(
                    "SELECT id FROM lib2_track_files WHERE path IN (?, ?) AND file_state = 'active' LIMIT 1",
                    (raw_path, resolved)).fetchone()
            finally:
                conn.close()
            if row:
                self._refresh_lib2_tag_cache({'library_v2': {'file_id': row[0]}}, resolved)
        except Exception as exc:  # noqa: BLE001 - the tags are written; the cache catches up on scan
            logger.debug("tag cache refresh after untagged fix skipped: %s", exc)
        return {'success': True, 'action': 'wrote_tags',
                'message': f"Wrote {', '.join(written)}"}

    def _fix_empty_folder(self, entity_type, entity_id, file_path, details):
        """Apply an empty-folder finding: re-check the folder is still empty/junk-
        only (anything that gained a real file since the scan is left alone), then
        remove it. The library root + symlinked dirs are refused."""
        from core.repair_jobs.empty_folder_cleaner import remove_empty_folder
        raw = details.get('folder_path') or file_path
        if not raw:
            return {'success': False, 'error': 'No folder path in finding'}
        resolved = self._resolve_path(raw) if hasattr(self, '_resolve_path') else raw
        res = remove_empty_folder(
            resolved,
            junk_files=details.get('junk_files') or [],
            remove_junk=bool(details.get('remove_junk', True)),
            remove_disposable=bool(details.get('remove_disposable', False)),
            root=self.transfer_folder,
            listdir=os.listdir, isdir=os.path.isdir, islink=os.path.islink,
            remove_file=os.remove, rmdir=os.rmdir,
        )
        if not res.get('removed'):
            return {'success': False, 'error': res.get('error') or 'Could not remove folder'}
        _name = os.path.basename(resolved.rstrip('/\\')) or resolved
        return {'success': True, 'action': 'removed_empty_folder',
                'message': f'Removed empty folder: {_name}'}

    def _write_approved_bpm(self, track_id, file_id, bpm_source=None):
        """put an applied bpm into the file too (it only ever reached the
        database, so players and media servers never saw it), through
        Re-tag's own writer: the effective value, only the bpm field, hand-
        tagged files and locks as Re-tag treats them. returns a note for the
        message.

        the deezer.tags.bpm / beatport.tags.bpm settings gate provider bpm
        only. locally analysed bpm always writes: the backfill is an explicit
        user action to fix bpm.
        """
        if bpm_source in ('deezer', 'beatport'):
            if self._config_manager and self._config_manager.get(f'{bpm_source}.tags.bpm', True) is False:
                return ' (BPM tags are off in settings, file not changed)'
        if not file_id:
            return ''
        from core.library2.retag import write_approved
        stats = write_approved(self.db, [int(track_id)], ['bpm'], file_ids=[int(file_id)])
        if stats.get('written'):
            return ', written to the file'
        if stats.get('hand_tagged'):
            return ' (hand-tagged file preserved, saved in SoulSync only)'
        errors = [str(e.get('error') or '') for e in stats.get('errors') or []]
        if any(e.startswith('File not found on disk') for e in errors):
            return ' (file not reachable, saved in SoulSync only)'
        if stats.get('failed'):
            logger.warning("BPM tag not written for track %s: %s", track_id, errors)
            raise ValueError(next((e for e in errors if e), 'BPM tag could not be written'))
        if stats.get('locked'):
            return ' (album locked, saved in SoulSync only)'
        return ''

    def _fix_metadata_gap(self, entity_type, entity_id, file_path, details):
        """Apply found metadata fields to the track."""
        found_fields = details.get('found_fields')
        if not found_fields or not isinstance(found_fields, dict):
            return {'success': False, 'error': 'No metadata fields found in finding details'}
        if not entity_id:
            return {'success': False, 'error': 'No track ID associated with this finding'}
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale

        native_track_id = _lib2_id(entity_id)
        native_columns = {
            'isrc': 'isrc',
            'musicbrainz_recording_id': 'musicbrainz_id',
            'spotify_track_id': 'spotify_id',
            'bpm': 'bpm', 'tempo': 'bpm',
            'explicit': 'explicit',
            'style': 'style', 'mood': 'mood',
        }
        native_updates = {}
        for key, value in found_fields.items():
            column = native_columns.get(key.lower())
            if column:
                native_updates[column] = value
        if not native_updates:
            return {'success': False, 'error': 'No applicable metadata fields to update'}
        reviewed_file_id = None
        conn = None
        try:
            conn = self.db._get_connection()
            if 'bpm' in native_updates and file_path:
                from core.library2.sql_util import owner_clause
                files = [(int(r[0]), r[1]) for r in conn.execute(
                    "SELECT f.id, f.path FROM lib2_track_files f WHERE f.track_id=? "
                    "AND COALESCE(f.file_state,'active')='active' "
                    f"{owner_clause(column='f.owner_profile_id')}", (native_track_id,))]
                # The reviewed file must still belong to this track/library.
                # The shared resolver allows the same container/host mapping
                # used by playback; an unrelated finding path is refused.
                path_key = os.path.normcase(os.path.abspath(file_path))
                reviewed_file_id = next((fid for fid, p in files if p and
                                         os.path.normcase(os.path.abspath(p)) == path_key), None)
                if reviewed_file_id is None:
                    download_folder = self._config_manager.get('soulseek.download_path', '') if self._config_manager else ''
                    resolved = _resolve_file_path(file_path, self.transfer_folder, download_folder, config_manager=self._config_manager)
                    reviewed_file_id = next((fid for fid, p in files if p and resolved and _resolve_file_path(
                        p, self.transfer_folder, download_folder, config_manager=self._config_manager) == resolved), None)
                if reviewed_file_id is None:
                    return {'success': False, 'error': 'The reviewed file no longer belongs to this track/library; rerun the job'}
            row = conn.execute("SELECT isrc, musicbrainz_id FROM lib2_tracks WHERE id = ?",
                               (native_track_id,)).fetchone()
            if row is None:
                return {'success': False, 'error': 'Library track no longer exists'}
            # a gap is filled, an id that came since the scan is not replaced
            for column in ('isrc', 'musicbrainz_id'):
                if str(row[column] or '').strip():
                    native_updates.pop(column, None)
            if not native_updates:
                return {'success': True, 'action': 'already_filled',
                        'message': 'The track got its ids since the scan'}
            columns = {column: value for column, value in native_updates.items() if column != 'musicbrainz_id'}
            if columns:
                conn.execute(
                    f"UPDATE lib2_tracks SET {', '.join(f'{column} = ?' for column in columns)}, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (*columns.values(), native_track_id),
                )
            if 'musicbrainz_id' in native_updates:
                from core.library2.match_status import set_library_v2_match
                set_library_v2_match(conn, 'track', native_track_id, 'musicbrainz', native_updates['musicbrainz_id'],
                                     actor='metadata_gap_filler', origin='automatic')
            conn.commit()
        finally:
            if conn:
                conn.close()
        message = f'Applied metadata: {", ".join(native_updates)}'
        if 'bpm' in native_updates:
            try:
                message += self._write_approved_bpm(native_track_id, reviewed_file_id,
                                                    details.get('bpm_source'))
            except ValueError as exc:
                return {'success': False, 'error': str(exc), 'retryable': True}
        return {'success': True, 'action': 'applied_metadata', 'message': message}

    def _fix_unwanted_content(self, entity_type, entity_id, file_path, details):
        """Remove unwanted content (live, commentary, interview, spoken word) from library."""
        track_info = details.get('track', {})
        track_id = track_info.get('id') or entity_id
        track_path = track_info.get('file_path') or file_path
        type_label = details.get('type_label', 'Unwanted')

        if not track_id:
            return {'success': False, 'error': 'No track ID to remove'}
        stale = _stale_legacy_subject(track_id)
        if stale:
            return stale
        album_files = details.get('album_files')
        if isinstance(album_files, list) and album_files:
            # scope "albums": the finding names every file of the album, and
            # the catalogue retires exactly those (details.library_v2.file_ids)
            deleted = 0
            for entry in album_files:
                path = (entry or {}).get('file_path')
                if not path:
                    continue
                removed = self._remove_native_repair_file(
                    path, {**details, 'file_path': path}, reason='unwanted_content')
                if not removed.get('success'):
                    return {**removed, 'error': (
                        f"{removed.get('error') or 'Could not remove a file'}"
                        f" ({deleted} of {len(album_files)} removed, the rest left in place)")}
                deleted += 1 if removed.get('deleted_file') else 0
            return {
                'success': True,
                'action': 'removed_content',
                'message': f'{type_label} album removed from the Library ({deleted} file(s) deleted)',
                'library_v2_file_deleted': True,
                'repair_intent': 'remove',
            }
        removed = self._remove_native_repair_file(track_path, details, reason='unwanted_content')
        if not removed.get('success'):
            return removed
        return {
            'success': True,
            'action': 'removed_content',
            'message': (
                f'{type_label} track removed from the Library'
                + (' (file deleted)' if removed.get('deleted_file') else '')
            ),
            'library_v2_file_deleted': True,
            'repair_intent': 'remove',
        }

    @staticmethod
    def _acoustid_candidate(details, idx):
        """``(title, artist)`` of candidate ``idx`` on an acoustid finding, or None.

        New findings carry structured ``candidates_detail``; findings written
        before that only have the display labels ('"Title" by Artist'), which
        parse back losslessly because the title is always quoted whole.
        """
        detail = details.get('candidates_detail') or []
        if 0 <= idx < len(detail):
            entry = detail[idx] or {}
            title = (entry.get('title') or '').strip()
            artist = (entry.get('artist') or '').strip()
            if title:
                return title, artist
        labels = details.get('candidates') or []
        if 0 <= idx < len(labels):
            import re as _re
            m = _re.match(r'^"(?P<title>.*)" by (?P<artist>.*)$', str(labels[idx]))
            if m and m.group('title').strip():
                return m.group('title').strip(), m.group('artist').strip()
        return None

    def _fix_acoustid_mismatch(self, entity_type, entity_id, file_path, details):
        """Fix an AcoustID mismatch. Actions:
           'retag': Update DB title/artist to match the actual audio content
           'redownload': Add the expected (correct) track to wishlist and delete the wrong file
           'delete': Just delete the wrong file and DB record

        There is no default (#2609 #2610 #2611). A fingerprint also matches a
        sample, a shared beat or an instrumental (a G-Unit freestyle over The
        Game's "Hot Shit", ARTBAT's "Walking" over "Walking on Thin Ice"), and
        a Fix All that retagged on its own wrote those guesses into the files
        and filed them under other artists. Every finding needs a person's
        pick; a bulk run leaves them for one.
        """
        fix_action = details.get('_fix_action')
        if not fix_action:
            return {
                'success': False,
                'skipped_by_design': True,
                'needs_you': 'acoustid_pick',
                'error': ('A fingerprint can match a sample or a shared beat, so this one needs '
                          'you: open it and pick Retag, Re-download or Delete.'),
            }
        track_id = entity_id
        stale = _stale_legacy_subject(track_id)
        if stale:
            return stale

        # 'retag:<n>' / 'relocate:<n>' — the user PICKED candidate n of an
        # ambiguous fingerprint in the fix dialog (Discord request: the finding
        # names the possible recordings, so let me choose one instead of only
        # offering manual/redownload/delete). Same composite-string convention
        # the duplicate keeper uses ('track-42').
        _chosen = None
        if isinstance(fix_action, str) and ':' in fix_action:
            _base, _, _idx = fix_action.partition(':')
            if _base in ('retag', 'relocate') and _idx.isdigit():
                fix_action = _base
                _chosen = self._acoustid_candidate(details, int(_idx))
                if _chosen is None:
                    return {'success': False,
                            'error': 'That candidate is not on this finding any more — '
                                     'refresh and pick again.'}
                # From here the ordinary retag/relocate path runs with the
                # user's chosen recording as the answer.
                details = dict(details)
                details['acoustid_title'] = _chosen[0]
                details['acoustid_artist'] = _chosen[1]

        # #1132: an ambiguous fingerprint has no single answer — its
        # `acoustid_title`/`acoustid_artist` are one arbitrary pick from several
        # equally-scored recordings. Both the retag and relocate paths below
        # WRITE those values (into the DB, and into the file's tags), which is
        # how a wrong suggestion becomes wrong data. Deleting or re-downloading
        # is still fine: those act on "this file is wrong", which the scan did
        # establish. A user's explicit pick above IS the single answer.
        if details.get('ambiguous') and _chosen is None and fix_action in ('retag', 'relocate'):
            cands = details.get('candidates') or []
            return {
                'success': False,
                # needs a person's pick, not a failure: Fix All counted 27 of
                # these as failed every run (#2890)
                'skipped_by_design': True,
                'error': (
                    'This fingerprint matches several different recordings, so there '
                    'is no single correct title to apply'
                    + (' (%s)' % '; '.join(cands[:3]) if cands else '')
                    + '. Pick one of them in the fix dialog, or use Re-download / Delete.'
                ),
            }

        native_track_id = _lib2_id(track_id)
        if fix_action in {'delete', 'redownload'}:
            removed = self._remove_native_repair_file(file_path, details, reason='acoustid_mismatch')
            if not removed.get('success'):
                return removed
            expected = details.get('expected_title') or 'track'
            return {
                'success': True,
                'action': 'redownload' if fix_action == 'redownload' else 'deleted',
                'message': (
                    f'Queued "{expected}" for re-download and removed wrong file'
                    if fix_action == 'redownload'
                    else 'Removed wrong audio file'
                ),
                'library_v2_file_deleted': True,
                'repair_intent': (
                    'redownload' if fix_action == 'redownload' else 'remove'
                ),
            }
        if fix_action == 'relocate':
            from core.library2.paths import resolve_lib2_path
            from core.imports.file_ops import safe_move_file
            from core.repair_jobs.relocate import relocate_mismatch_to_staging
            from core.tag_writer import write_tags_to_file

            resolved = resolve_lib2_path(
                file_path, config_manager=self._config_manager,
            ) if file_path else None
            if not resolved or not os.path.isfile(resolved):
                return {'success': False, 'error': f'File not found: {file_path}'}
            staging = self._resolve_path(
                self._config_manager.get('import.staging_path', './Staging')
                if self._config_manager else './Staging'
            )
            os.makedirs(staging, exist_ok=True)
            updates = {'title': details.get('acoustid_title') or ''}
            if details.get('acoustid_artist'):
                # track_artist, not artist_name: the writer puts artist_name
                # into album artist, and the file lands in staging with its
                # album tag intact — a compilation track would split off its
                # album (#1289).
                updates['track_artist'] = details['acoustid_artist']
                updates['artists_list'] = _split_acoustid_credit(
                    details['acoustid_artist'])
            # Upstream #1504: the staged file carries its library's owner, so
            # auto-import files the corrected copy back into that library and
            # not into the shared one.
            owner = None
            try:
                from core.library2.library_roots import load_roots, owner_for_path
                conn = self.db._get_connection()
                try:
                    _known, owner = owner_for_path(load_roots(conn), file_path)
                finally:
                    conn.close()
            except Exception as exc:  # noqa: BLE001 - shared is the safe default
                logger.debug("relocate owner lookup failed: %s", exc)
            try:
                destination = relocate_mismatch_to_staging(
                    resolved, staging, updates,
                    write_tags=write_tags_to_file,
                    move_file=safe_move_file,
                    drop_db_row=lambda: None,
                    exists=os.path.exists,
                    owner_profile_id=owner,
                )
            except Exception as exc:
                return {'success': False, 'error': f'Relocate failed: {exc}'}
            return {
                'success': True,
                'action': 'relocated',
                'message': f'Moved to staging for re-import: {os.path.basename(destination)}',
                'library_v2_file_deleted': True,
            }

        # Retag means accepting the fingerprinted recording. Re-home the
        # file onto a native identity for that recording instead of
        # overwriting the expected track's canonical provider metadata.
        actual_title = str(details.get('acoustid_title') or '').strip()
        actual_artist = str(details.get('acoustid_artist') or '').strip()
        if not actual_title or not actual_artist:
            return {'success': False, 'error': 'AcoustID title/artist missing'}
        conn = self.db._get_connection()
        try:
            from core.library2.autolink import (
                find_or_create_album,
                find_or_create_artist,
                find_or_create_track,
            )
            # the lead of the credit, never the whole credit: "€URO TRA$H &
            # Almanac" became an artist of its own with one single (#2609). the
            # full credit still goes into the file's artist tag below
            credited = _split_acoustid_credit(actual_artist)
            lead_artist = _acoustid_lead_artist(conn, actual_artist, credited)
            artist_id = find_or_create_artist(conn, lead_artist, source='acoustid')
            # the file stays on the album it's in (#2890): a single named
            # after the song had no cover anywhere, gathered unrelated
            # tracklists, and Path Mismatch then moved the file out of its
            # album folder. the album's own track when it lists the song
            # ("Jacob and the Stone" is Minari's track 2), else the song joins
            # the album at the file's place
            current = conn.execute(
                "SELECT album_id, track_number FROM lib2_tracks WHERE id=?",
                (native_track_id,)).fetchone() if native_track_id else None
            if current is not None and current[0] is not None:
                album_id = int(current[0])
            else:
                album_id = find_or_create_album(
                    conn,
                    artist_id,
                    details.get('actual_album_title') or actual_title,
                    album_type='single',
                    source='acoustid',
                )
            actual_track_id = find_or_create_track(
                conn,
                album_id,
                artist_id,
                actual_title,
                track_number=(details.get('track_number')
                              or (current[1] if current is not None else None) or 1),
            )
            if len(credited) > 1:
                # the track keeps the whole credit the fingerprint named
                conn.execute(
                    "UPDATE lib2_tracks SET track_artist=COALESCE(NULLIF(track_artist,''), ?) "
                    "WHERE id=?", (actual_artist, actual_track_id))
            file_ids = [int(value) for value in
                        (details.get('library_v2') or {}).get('file_ids') or []]
            if file_ids:
                marks = ','.join('?' for _ in file_ids)
                conn.execute(
                    f"UPDATE lib2_track_files SET track_id=?, updated_at=CURRENT_TIMESTAMP "
                    f"WHERE id IN ({marks})",
                    (actual_track_id, *file_ids),
                )
            else:
                file_ids = [int(r[0]) for r in conn.execute(
                    "SELECT id FROM lib2_track_files WHERE track_id=? AND path=?",
                    (native_track_id, file_path))]
                conn.execute(
                    "UPDATE lib2_track_files SET track_id=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE track_id=? AND path=?",
                    (actual_track_id, native_track_id, file_path),
                )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            return {'success': False, 'error': f'Library re-home failed: {exc}'}
        finally:
            conn.close()
        # dd28-20: re-homing the file leaves the ORIGINAL (expected) track
        # with no file at all. `acoustid_scanner`'s declared effects are
        # {observe,tags,metadata} — no 'wanted' — and 'retagged' is neither
        # a delete action nor sets repair_intent, so nothing ever called
        # recompute_wanted. The emptied track was never projected as
        # missing: the album read as complete while one of its tracks had
        # no file. Say so in the result so the sync bridge reprojects.
        emptied_track = native_track_id
        if file_ids:
            # the user accepted the recording for this file: its title and
            # artist go into the file through Re-tag's writer. the artist
            # field only, never album artist: the file stays in its album
            # folder, and a compilation track would split off its album on
            # the next server scan (#1289)
            try:
                from core.library2.retag import write_approved
                written = write_approved(self.db, [int(actual_track_id)],
                                         ['title', 'artist', 'artists'], file_ids=file_ids)
                if written.get('failed'):
                    logger.warning('Native AcoustID retag write failed: %s', written.get('errors'))
            except Exception as exc:  # noqa: BLE001 - the catalogue re-home stands
                logger.warning('Native AcoustID retag write failed: %s', exc)
        return {
            'success': True,
            'action': 'retagged',
            'message': f'Re-homed file as "{actual_title}" by {actual_artist}',
            'library_v2_rehomed_track_id': actual_track_id,
            # dd28-20: forces the wanted reprojection the effect set does
            # not imply, so the now-fileless original track is projected as
            # missing instead of the album silently reading as complete.
            'library_v2_recompute_wanted': True,
            'library_v2_emptied_track_id': emptied_track,
        }

    def _fix_album_tag_inconsistency(self, entity_type, entity_id, file_path, details):
        """Files of an album that differ from the library: Re-tag's writer
        puts the library's album tags into them. A release filed once per
        performer is filed as one first (``_fix_folder_split``); one the
        library holds as several albums of an artist keeps #2072's fix
        (``_fix_server_split_tags``)."""
        if details.get('folder_split'):
            return self._fix_folder_split(details)
        if details.get('server_split'):
            return self._fix_server_split_tags(entity_type, entity_id, file_path, details)
        if details.get('sibling_fill'):
            return self._fix_release_id_gap(details)
        from core.repair_jobs.album_tag_consistency import RETAG_FIELDS
        from core.repair_jobs.follow import follow_approved, follow_note
        inconsistencies = details.get('inconsistencies', [])
        tracks = details.get('tracks', [])
        if not inconsistencies or not tracks:
            return {'success': False, 'error': 'No inconsistency data in finding'}
        fields = sorted({RETAG_FIELDS[i['field']] for i in inconsistencies if i.get('field') in RETAG_FIELDS})
        track_ids = sorted({t for t in (_lib2_id(info.get('track_id') or info.get('id')) for info in tracks)
                            if t is not None})
        if not track_ids:
            return {'success': False, 'error': 'Native track identity missing; rerun the consistency scan'}
        followed = follow_approved(self, track_ids, fields, reorganize=False,
                                   config_manager=self._config_manager)
        stats = followed.get('tags') or {}
        if stats.get('failed'):
            return {'success': False, 'retryable': True,
                    'error': f"{stats['failed']} file(s) not written: "
                             + '; '.join(str(e.get('error')) for e in stats.get('errors') or [])[:300]}
        if not stats.get('written'):
            return {'success': True, 'action': 'already_consistent',
                    'message': 'The files already carry the library\'s album tags'}
        return {'success': True, 'action': 'normalized_tags',
                'message': f"Wrote the library's {', '.join(fields)} into {stats['written']} file(s)"
                           + follow_note(followed)}

    def _fix_folder_split(self, details):
        """A release filed once per performer (#2072): filed under its one
        artist in the library, then Re-tag's writer puts what the library says
        into the files, so no later run writes the performers back. The
        folders are Reorganize's own finding: this run moves no file."""
        from core.library2.autolink import _adopt_release_mbid
        from core.library2.release_artist_repair import file_under
        from core.library2.various_artists_guard import queue_findings_followup
        from core.repair_jobs.album_tag_consistency import RETAG_FIELDS, split_catalogue_state
        from core.repair_jobs.follow import follow_approved, follow_note
        values = {i.get('field'): i.get('canonical') for i in details.get('inconsistencies') or []}
        owner = details.get('owner') or {'name': values.get('albumartist')}
        album_ids = details.get('album_ids') or []
        if not owner.get('name') or not album_ids:
            return {'success': False, 'error': 'No inconsistency data in finding'}
        conn = self.db._get_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            try:
                state = split_catalogue_state(conn, album_ids)
            except ValueError as exc:
                # an album of the split is gone: nothing left to repair (#2624)
                return {'success': False, 'stale': True, 'error': str(exc)}
            if state != details.get('split_catalogue_state'):
                return {'success': False, 'stale': True, 'error': _RELEASES_CHANGED}
            track_ids = file_under(conn, album_ids, owner)
            if values.get('musicbrainz_albumid'):
                # the release id the finding showed, where the library has none
                for album_id in {r[0] for r in conn.execute(
                        'SELECT DISTINCT album_id FROM lib2_tracks WHERE id IN (SELECT value FROM json_each(?))',
                        (json.dumps(track_ids),))}:
                    _adopt_release_mbid(conn, album_id, values['musicbrainz_albumid'])
            queue_findings_followup(conn, track_ids, reason='release_back_under_album_artist')
            conn.commit()
        except ValueError as exc:
            return {'success': False, 'retryable': True, 'error': str(exc)}
        finally:
            conn.rollback()
            conn.close()
        followed = follow_approved(self, track_ids, sorted(RETAG_FIELDS[f] for f in values if f in RETAG_FIELDS),
                                   reorganize=False, config_manager=self._config_manager)
        return {'success': True, 'action': 'normalized_tags',
                'message': f"Filed under {owner['name']}, {(followed.get('tags') or {}).get('written', 0)} "
                           f"file(s) written{follow_note(followed)}",
                'library_v2_recompute_wanted': True}

    def _fix_release_id_gap(self, details):
        """An album whose tracks agree on a MusicBrainz release id that some of
        them lack (jojo5568): the tracks without one take the album-level tags
        of the tracks that have it. Read from the files again here, so a file
        written or an edition added since the scan is judged as it is now."""
        from core.album_consistency import fill_missing_album_ids
        from core.metadata.common import get_file_lock
        from core.library2.paths import resolve_lib2_path

        def _resolved(infos):
            out = {}
            for info in infos or []:
                stored = info.get('file_path') or ''
                path = resolve_lib2_path(stored, config_manager=self._config_manager) if stored else None
                if not path and stored and os.path.isfile(stored):
                    path = stored
                if path and os.path.exists(path):
                    out[path] = info
            return out

        targets = _resolved(details.get('tracks'))
        donors = _resolved(details.get('donor_tracks'))
        if not targets:
            return {'success': False, 'stale': True, 'error': 'The tracks without a release id are gone; rerun the scan'}
        if not donors:
            return {'success': False, 'stale': True, 'error': 'No track of the album carries a release id any more; rerun the scan'}
        outcome = fill_missing_album_ids(list(targets), donor_paths=list(donors), file_lock_fn=get_file_lock)
        if outcome.get('written'):
            from core.library2.tag_cache import fetch_tag_snapshot
            conn = self.db._get_connection()
            try:
                for path, info in targets.items():
                    if info.get('file_id'):
                        try:
                            fetch_tag_snapshot(conn, int(info['file_id']), path)
                        except Exception as e:  # noqa: BLE001 - the next scan reads it
                            logger.debug("snapshot refresh of %s failed: %s", path, e)
                conn.commit()
            finally:
                conn.close()
        if outcome.get('errors'):
            return {'success': False, 'retryable': True,
                    'error': f"{outcome['errors']} file(s) not written; {outcome.get('written', 0)} written"}
        if outcome.get('ambiguous'):
            return {'success': False, 'error': 'The album\'s tracks now carry different release ids; '
                                               'pick the edition with Re-identify'}
        if not outcome.get('written'):
            return {'success': True, 'action': 'already_consistent',
                    'message': 'Every track already carries a release id'}
        return {'success': True, 'action': 'normalized_tags',
                'message': f"Gave {outcome['written']} track(s) the album's release id "
                           f"{(outcome.get('release_mbids') or [''])[0]}"}

    def _fix_server_split_tags(self, entity_type, entity_id, file_path, details):
        """A release the library holds as several albums of one artist (#2072):
        the files of all of them get the same album tags (the majority's), so
        a media server shows one album. Unchanged from #2072 and the one tag write
        left outside Re-tag: the library still holds several albums, so
        Re-tag has nothing to write here. Settling it in the library (which
        release they are) is its own change."""
        inconsistencies = details.get('inconsistencies', [])
        tracks = details.get('tracks', [])
        if not inconsistencies or not tracks:
            return {'success': False, 'error': 'No inconsistency data in finding'}

        from mutagen import File as MutagenFile
        from core.tag_writer import read_tag_field, write_tag_fields
        from core.library2.retag import repair_field_protection

        # Build field → canonical value map
        canonical_map = {inc['field']: inc['canonical'] for inc in inconsistencies}

        if details.get('server_split'):
            from core.repair_jobs.album_tag_consistency import split_catalogue_state
            conn = self.db._get_connection()
            try:
                try:
                    state = split_catalogue_state(conn, details.get('album_ids') or [])
                except ValueError as exc:
                    # an album of the split is gone: nothing left to repair (#2624)
                    return {'success': False, 'stale': True, 'error': str(exc)}
                if state != details.get('split_catalogue_state'):
                    return {'success': False, 'stale': True, 'error': _RELEASES_CHANGED}
            finally:
                conn.close()

        fixed_files = 0
        errors = 0
        changes = []

        for track_info in tracks:
            track_file = track_info.get('file_path', '')
            if not track_file:
                continue

            download_folder = None
            if self._config_manager:
                download_folder = self._config_manager.get('soulseek.download_path', '')
            resolved = _resolve_file_path(track_file, self.transfer_folder, download_folder, config_manager=self._config_manager)
            if not resolved and details.get('library_v2_native'):
                from core.library2.paths import resolve_lib2_path
                resolved = resolve_lib2_path(track_file, config_manager=self._config_manager)
            if not resolved and os.path.isfile(track_file):
                resolved = track_file
            if not resolved or not os.path.exists(resolved):
                # Deleted or moved since the scan: the rest of the album still
                # gets unified, as on dev; a rescan reports the file anew.
                continue

            try:
                audio = MutagenFile(resolved, easy=False)
                if audio is None:
                    continue
                track_id = _lib2_id(track_info.get('track_id') or track_info.get('id'))
                if details.get('library_v2_native') and track_id is None:
                    raise ValueError('Native track identity missing; rerun the consistency scan')
                allowed = repair_field_protection(self.db, track_file, canonical_map,
                    track_id=track_id, file_id=track_info.get('file_id'))
                if track_id is not None and _lib2_id(entity_id) is not None:
                    conn = self.db._get_connection()
                    try:
                        member = conn.execute('SELECT album_id FROM lib2_tracks WHERE id=?', (track_id,)).fetchone()
                        expected_album = track_info.get('album_id') if details.get('server_split') else _lib2_id(entity_id)
                        if member is None or member[0] != expected_album:
                            raise ValueError('Track no longer belongs to the reviewed album')
                        if 'owner_profile_id' in track_info and track_info.get('file_id'):
                            owner = conn.execute('SELECT owner_profile_id FROM lib2_track_files WHERE id=?', (track_info['file_id'],)).fetchone()
                            if owner is None or owner[0] != track_info['owner_profile_id']:
                                raise ValueError('Reviewed file library owner changed')
                    finally:
                        conn.close()
                selected = {}
                file_changes = []
                for field, canonical in allowed.items():
                    current = read_tag_field(audio, field)
                    # an empty tag is a mismatch too: navidrome keys on the
                    # release id, so a file without one splits off exactly
                    # like a file with the wrong one
                    if (current or '') != canonical:
                        selected[field] = canonical
                        file_changes.append(f'{field}: "{current or "(missing)"}" → "{canonical}" in {os.path.basename(resolved)}')
                if selected:
                    saved = write_tag_fields(resolved, selected, track_id=track_id)
                    if not saved.get('success'):
                        raise ValueError(saved.get('error') or 'Tag save failed')
                    fixed_files += 1
                    changes.extend(file_changes)
            except Exception as e:
                logger.error(f"Error fixing tag consistency for {resolved}: {e}")
                errors += 1

        if errors:
            return {'success': False, 'error': f'Failed to fix {errors} file(s); {fixed_files} written',
                    'written': fixed_files, 'retryable': True}
        if fixed_files > 0:
            return {
                'success': True,
                'action': 'normalized_tags',
                'message': f'Fixed {fixed_files} file(s): {"; ".join(changes[:3])}{"..." if len(changes) > 3 else ""}',
            }
        else:
            return {'success': True, 'action': 'already_consistent', 'message': 'All tags already consistent'}

    def _fix_unknown_artist(self, entity_type, entity_id, file_path, details):
        """File a placeholder track under the artist the finding identified (A03)."""
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale
        track_id = _lib2_id(entity_id)
        if track_id is None:
            return {'success': False, 'error': 'No track in finding'}
        from core.repair_jobs.follow import follow_note
        from core.repair_jobs.unknown_artist_recovery import (
            apply_unknown_artist_fix, follow_refiled_track, refile_folder_album)
        settings = (self._config_manager.get('repair.jobs.unknown_artist_fixer.settings', {})
                    if self._config_manager else {}) or {}
        if entity_type == 'album':
            return refile_folder_album(self, track_id, details or {}, settings,
                                       config_manager=self._config_manager)
        result = apply_unknown_artist_fix(self.db, track_id, details or {})
        if result.get('success'):
            # the catalogue is fixed; the files follow by their owners
            followed = follow_refiled_track(
                self, result.get('library_v2_rehomed_track_id'), settings,
                config_manager=self._config_manager)
            if 'reorganize' in followed:
                result['reorganize'] = followed['reorganize']
            result['message'] = f"{result.get('message')}{follow_note(followed)}"
        return result

    def _artist_merge_change(self, change):
        """Run one change to who is who on a single connection, committed whole."""
        from core.library2.artist_merges import MergeUndoError
        conn = self.db._get_connection()
        try:
            out = change(conn)
            conn.commit()
            try:
                from core.enrichment.unmatched import invalidate_unmatched_snapshots
                invalidate_unmatched_snapshots(universe=True)
            except Exception as exc:  # noqa: BLE001
                logger.debug("unmatched snapshots not dropped after an artist change: %s", exc)
            return out
        except MergeUndoError as exc:
            conn.rollback()
            return {'success': False, 'error': str(exc)}
        finally:
            conn.close()

    def _fix_artist_merge_made(self, entity_type, entity_id, file_path, details):
        """Undo a merge the duplicate repair made (#2073)."""
        merge_id = (details or {}).get('merge_id')
        if not merge_id:
            return {'success': False, 'error': 'No merge in finding'}

        def change(conn):
            from core.library2 import artist_merges
            done = artist_merges.undo(conn, int(merge_id))
            return {'success': True, 'action': 'merge_undone',
                    'message': f"{done['name']} is its own artist again, with {done['albums']} album(s) back"}
        return self._artist_merge_change(change)

    def _fix_provider_id_mismatch(self, entity_type, entity_id, file_path, details):
        """Take a provider id off the artist the provider doesn't call by
        that name (#2786), and give it to the library artist it names."""
        details = details or {}
        artist_id = _lib2_id(entity_id) or details.get('artist_id')
        provider, provider_id = details.get('provider'), details.get('provider_id')
        if not artist_id or not provider or not provider_id:
            return {'success': False, 'error': 'No id in finding'}

        def change(conn):
            from core.library2.artist_id_names import remove_provider_id
            from core.library2.artist_merges import MergeUndoError
            try:
                done = remove_provider_id(conn, int(artist_id), str(provider), str(provider_id),
                                          move_to=details.get('other_artist_id'))
            except LookupError as exc:
                raise MergeUndoError(str(exc)) from exc
            moved = (f", now on {details.get('other_artist_name')}" if done['moved_to'] else '')
            return {'success': True, 'action': 'provider_id_removed',
                    'message': f"{provider} id {provider_id} taken off {details.get('artist_name')}{moved}"}
        return self._artist_merge_change(change)

    def _fix_artist_merge_doubt(self, entity_type, entity_id, file_path, details):
        """Merge a pair the repair left for a person to decide (#2073)."""
        ids = [int(i) for i in (details or {}).get('artist_ids') or []]
        if len(ids) != 2:
            return {'success': False, 'error': 'No pair in finding'}

        def change(conn):
            from core.library2 import dedup_repair
            from core.library2.artist_merges import MergeUndoError
            rows = [conn.execute(
                "SELECT id, name, spotify_id, musicbrainz_id, external_ids, image_url, "
                "canonical_artist_id FROM lib2_artists WHERE id=?", (i,)).fetchone() for i in ids]
            if any(row is None for row in rows):
                raise MergeUndoError('One of the two artists no longer exists')
            # the one with more albums keeps its name and page; on a tie the
            # better known one: a name from the primary source, with ids, over
            # the catalogue's romanised one that came with a heart (#2868)
            count = lambda row: conn.execute(  # noqa: E731
                "SELECT COUNT(*) FROM lib2_albums WHERE primary_artist_id=?", (row['id'],)).fetchone()[0]

            def known(row) -> int:
                try:
                    ext = json.loads(row['external_ids'] or '{}') or {}
                except (TypeError, ValueError):
                    ext = {}
                extra = sum(1 for v in ext.values() if v) if isinstance(ext, dict) else 0
                return bool(row['spotify_id']) + bool(row['musicbrainz_id']) + extra
            survivor, duplicate = sorted(rows, key=lambda row: (
                f"keep:{row['id']}" != keep, -count(row), -known(row), row['id']))
            moved.extend(r[0] for r in conn.execute(
                "SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                "WHERE al.primary_artist_id=?", (duplicate['id'],)))
            dedup_repair._merge_artist(conn.cursor(), survivor, duplicate, 'by hand')
            return {'success': True, 'action': 'artists_merged',
                    'message': f"{duplicate['name']} merged into {survivor['name']}"}
        # the name to keep, picked in the dialog ("keep:<artist id>")
        keep, moved = str((details or {}).get('_fix_action') or ''), []
        out = self._artist_merge_change(change)
        if out.get('success') and moved:
            # the files still say the old name in their tags and folder, and a
            # media server reading them kept showing two artists (#2923)
            asked = self.request_projection(moved, reason='artists merged').get('queued') or []
            names = [{'retag': 'Library Re-tag', 'reorganize': 'Library Reorganize'}[k] for k in asked]
            if names:
                out['message'] += f"; {' and '.join(names)} will look at the moved albums"
        return out

    def _fix_artist_merged_by_mistake(self, entity_type, entity_id, file_path, details):
        """Give the albums of a wrongly merged artist back to an artist of
        their own name (#2073): the repair for a merge nothing recorded."""
        details = details or {}
        artist_id = _lib2_id(entity_id) or details.get('artist_id')
        if not artist_id or not details.get('other_name') or not details.get('album_ids'):
            return {'success': False, 'error': 'No albums to move in finding'}

        def change(conn):
            from core.library2 import artist_merges
            done = artist_merges.split(conn, int(artist_id), details['other_name'], details['album_ids'])
            return {'success': True, 'action': 'artists_split',
                    'message': f"{done['albums']} album(s) moved to {done['name']}"}
        return self._artist_merge_change(change)

    def _fix_compilation_track_origin(self, entity_type, entity_id, file_path, details):
        """File a compilation's songs under their original albums (#2077):
        the library first, then the files follow. Each song is checked again
        first: still on the reviewed album, its file still where it was, not
        hand-tagged, no title typed in by hand in the way.

        The move is Use File Tags' (``tags_to_library.apply``), handed the
        reviewed values instead of the file's: the song is filed on its
        original album under the same artist (an artist's own compilation is
        all the job handles), created when the library has none. Then Re-tag's
        writer puts the album, date and numbers into the files, and the
        Reorganize queue files them."""
        album_id = _lib2_id(entity_id)
        moves = (details or {}).get('moves') or []
        if album_id is None or not moves:
            return {'success': False, 'error': 'No songs to move in finding'}
        from core.library2 import tags_to_library
        from core.library2.paths import resolve_lib2_path
        from core.library2.retag import repair_field_protection
        from core.repair_jobs.follow import follow_approved, follow_note
        from core.tag_writer import read_file_tags

        from core.library2.importer import release_title_key
        moved_ids, skipped, targets, filed_before = [], 0, {}, []
        for move in moves:
            to = move.get('to') or {}
            track_id = _lib2_id(move.get('track_id'))
            track_file = move.get('file_path') or ''
            if track_id is None or not track_file or not to.get('album_title'):
                skipped += 1
                continue
            conn = self.db._get_connection()
            try:
                member = conn.execute('SELECT album_id FROM lib2_tracks WHERE id=?', (track_id,)).fetchone()
                # where the song's file is filed now (a move may re-home it
                # onto another track row and leave this one behind)
                now = conn.execute(
                    'SELECT t.id, t.album_id, al.title FROM lib2_track_files f'
                    ' JOIN lib2_tracks t ON t.id = f.track_id JOIN lib2_albums al ON al.id = t.album_id'
                    ' WHERE f.id=?', (move.get('file_id') or 0,)).fetchone()
            finally:
                conn.close()
            if (now is not None and now[1] != album_id
                    and release_title_key(now[2] or '') == release_title_key(to['album_title'])):
                # filed by an earlier apply whose file write failed: the
                # library half is done, the files still follow it
                filed_before.append(int(now[0]))
                continue
            if member is None or member[0] != album_id:
                skipped += 1   # moved or removed since the scan
                continue
            fields = {
                'album': to['album_title'], 'year': to.get('date') or to.get('year'),
                'track_number': to.get('track_number'), 'disc_number': to.get('disc_number'),
            }
            fields = {k: v for k, v in fields.items() if v not in (None, '')}
            # a value the Library took from a file tag earlier (Use File
            # Tags) is not in the way: the move below takes these the same
            # way (#2084). An edit typed in by hand still is
            allowed = repair_field_protection(self.db, track_file, fields,
                                              track_id=track_id, file_id=move.get('file_id'),
                                              follows_file_tags=True)
            # the album is the move: without it nothing else changes either
            if 'album' not in allowed:
                skipped += 1
                continue
            resolved = resolve_lib2_path(track_file, config_manager=self._config_manager) or track_file
            if not resolved or not os.path.exists(resolved):
                skipped += 1
                continue
            targets[os.path.normcase(os.path.realpath(resolved))] = allowed
            moved_ids.append(track_id)

        if not moved_ids and not filed_before:
            return {'success': True, 'action': 'nothing_to_change',
                    'message': 'None of the songs could be moved: they changed since the scan, or are hand-tagged'}

        def reviewed_tags(path):
            """the file's own tags, with the reviewed album, date and numbers
            in place of the compilation's: what the move files the song by"""
            tags = read_file_tags(path)
            wanted = targets.get(os.path.normcase(os.path.realpath(path)))
            if wanted and not tags.get('error'):
                tags = {**tags, **wanted}
            return tags

        done, now_ids = {}, list(filed_before)
        if moved_ids:
            self._undo_compilation_rename(album_id, moves)
            # never a rename: with one song of the compilation in the library,
            # "every song names another album" renamed the whole compilation and
            # filed nothing (#2084)
            done = tags_to_library.apply(
                self.db, moved_ids, profile_id=int((details or {}).get('library_owner_id') or 1),
                read_tags=reviewed_tags, allow_rename=False)
            # an album made by that move was typed after the one the track left,
            # a compilation. it is what MusicBrainz says it is, and takes its ids
            conn = self.db._get_connection()
            try:
                for moved in moves:
                    to = moved.get('to') or {}
                    if _lib2_id(moved.get('track_id')) not in moved_ids:
                        continue
                    # where the file is now: the move may have re-homed it onto another track row
                    row = conn.execute(
                        'SELECT t.id, t.album_id FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id '
                        'WHERE f.id=?', (moved.get('file_id') or 0,)).fetchone()
                    if row is None or row[1] == album_id:
                        continue
                    now_ids.append(int(row[0]))
                    if to.get('kind') in ('album', 'ep', 'single'):
                        conn.execute(
                            "UPDATE lib2_albums SET album_type=?, updated_at=CURRENT_TIMESTAMP "
                            "WHERE id=? AND album_type='compilation'", (to['kind'], row[1]))
                    if to.get('release_id'):
                        conn.execute(
                            "UPDATE lib2_albums SET musicbrainz_id=? "
                            "WHERE id=? AND COALESCE(musicbrainz_id,'')=''", (to['release_id'], row[1]))
                    if to.get('release_group_id'):
                        conn.execute(
                            "UPDATE lib2_albums SET musicbrainz_release_group_id=? "
                            "WHERE id=? AND COALESCE(musicbrainz_release_group_id,'')=''",
                            (to['release_group_id'], row[1]))
                conn.commit()
            finally:
                conn.close()
        # the library is right now: the files follow it
        followed = follow_approved(
            self, now_ids, ['album', 'album_artist', 'year', 'track_number', 'disc_number',
                            'total_tracks', 'total_discs', 'MUSICBRAINZ_RELEASE_ID'],
            config_manager=self._config_manager) if now_ids else {}
        tags = followed.get('tags') or {}
        failed = len(done.get('failed') or []) + int(tags.get('failed') or 0)
        if failed:
            return {'success': False, 'retryable': True,
                    'error': f'{failed} song(s) could not be moved or written; {int(done.get("moved") or 0)} moved'}
        message = f"{int(done.get('moved') or 0)} song(s) filed under their original albums"
        if filed_before:
            message += f', {len(filed_before)} filed before'
        if skipped:
            message += f', {skipped} left where they were'
        return {'success': True, 'action': 'moved_to_original_albums', 'message': message + follow_note(followed)}

    def _undo_compilation_rename(self, album_id, moves):
        """A compilation that an earlier run renamed to one of its songs'
        original albums (#2084) gets its own title back, or the move below
        sees a song that is already "on" the album it is going to."""
        from core.library2.importer import release_title_key
        from core.library2.metadata_overrides import get_field_overrides
        from core.library2.tags_to_library import FILE_TAGS_REASON
        targets = {release_title_key((m.get('to') or {}).get('album_title') or '') for m in moves}
        conn = self.db._get_connection()
        try:
            held = get_field_overrides(conn, entity_type='release_group', entity_id=int(album_id)).get('title')
            if (held is None or (getattr(held, 'reason', None) or '') != FILE_TAGS_REASON
                    or release_title_key(str(getattr(held, 'value', '') or '')) not in targets):
                return
            conn.execute(
                "DELETE FROM lib2_metadata_overrides WHERE entity_type='release_group' "
                "AND entity_id=? AND field_name='title'", (int(album_id),))
            conn.commit()
            logger.info("compilation %s: title taken from a song's file tag put back", album_id)
        except Exception as exc:  # noqa: BLE001 - the move still runs; it reports what it could not do
            logger.warning("compilation %s: renamed title not put back: %s", album_id, exc)
        finally:
            conn.close()

    def _orphan_library_folder(self, path):
        """True when ``path`` sits in a music library folder: the library's
        own folders (the transfer folder, a profile's own library) or
        Settings > Library > music paths. A download or staging folder is
        not one: a file there is imported, never adopted where it lies."""
        from core.library2.library_roots import load_roots, owner_for_path
        candidates = {os.path.abspath(path), path}
        conn = self.db._get_connection()
        try:
            roots = load_roots(conn)
        finally:
            conn.close()
        if any(owner_for_path(roots, c)[0] for c in candidates):
            return True
        extra = []
        if self._config_manager:
            extra = self._config_manager.get('library.music_paths', []) or []
        if isinstance(extra, str):
            extra = [extra]
        real = os.path.normcase(os.path.realpath(path))
        for root in extra:
            base = os.path.normcase(os.path.realpath(str(root or '')))
            if not str(root or '').strip():
                continue
            try:
                if os.path.commonpath([real, base]) == base:
                    return True
            except ValueError:
                continue
        return False

    def _index_orphan_in_place(self, resolved):
        """Orphan Files' "Add to library" (#2794): a file in a library folder
        the catalogue lacks is indexed where it is, with the identity its own
        tags give (album artist, artist, album, title, numbers, release id),
        through the same writer a library scan uses. No match, no move, no tag
        written: for a library someone tags in Picard."""
        if not self._orphan_library_folder(resolved):
            return {'success': False, 'error': (
                'Only a file in a music library folder can be added where it is. '
                'Move it to staging to import it instead.')}
        from core.library2.media_server_sync import adopt_scanned_file
        conn = self.db._get_connection()
        try:
            added = adopt_scanned_file(conn.cursor(), resolved, None, 'orphan_index')
            conn.commit()
        finally:
            conn.close()
        if not added:
            return {'success': False, 'error': (
                'The file could not be added from its tags: it has no artist and title '
                'tags and its folders do not name them, or it is not playable audio.')}
        return {'success': True, 'action': 'indexed_in_place',
                'message': 'Added to the library from its own tags. The file was not moved or changed.'}

    def _retag_use_file_tags(self, track_id, details):
        """A Library Re-tag finding answered with "Use file tags" (#2794): the
        Library takes the file's title, track and disc number, album, year and
        genre, saved as manual edits so enrichment doesn't put the old value
        back (``tags_to_library``, the album menu's Use file tags). No tag is
        written. Artist names are not taken, so a finding about an artist
        stays open; dismissing it is how the file's artist is kept."""
        from core.library2 import tags_to_library
        done = tags_to_library.apply(
            self.db, [int(track_id)], profile_id=int((details or {}).get('library_owner_id') or 1),
            allow_rename=False)
        failed = done.get('failed') or []
        if failed:
            return {'success': False, 'retryable': True,
                    'error': 'The Library could not take the file\'s tags'}
        parts = []
        if done.get('albums_changed'):
            parts.append('album details updated')
        if done.get('tracks_changed'):
            parts.append('track updated')
        if done.get('moved'):
            parts.append('track moved to the album its tag names')
        if not parts:
            return {'success': False, 'error': (
                'The Library already says what the file says for the fields it takes '
                '(title, numbers, album, year, genre). Artist names are left alone: '
                'dismiss this finding to keep the file as it is.')}
        return {'success': True, 'action': 'used_file_tags',
                'message': ', '.join(parts).capitalize() + ' from the file. The file was not changed.'}

    def _fix_file_tags_differ(self, entity_type, entity_id, file_path, details):
        """The Library takes what the album's files say (#2074): the album
        menu's Use file tags, run from a finding. The plan is worked out again
        from the files as they are now, not from what the scan saw. The job is
        newer than the legacy ids, so there is no stale finding to turn away:
        anything that is not a Library album is simply not an album."""
        album_id = _lib2_id(entity_id)
        if album_id is None:
            return {'success': False, 'error': 'No album in finding'}
        from core.library2 import retag, tags_to_library
        conn = self.db._get_connection()
        try:
            track_ids = retag.album_track_ids(conn, album_id)
        finally:
            conn.close()
        if track_ids is None:
            return {'success': False, 'error': 'Album no longer exists'}
        if not track_ids:
            return {'success': True, 'action': 'nothing_to_change',
                    'message': 'The album has no files left to read'}
        done = tags_to_library.apply(
            self.db, track_ids, profile_id=int((details or {}).get('library_owner_id') or 1), like_retag=True)
        failed = done.get('failed') or []
        parts = []
        if done.get('albums_renamed'):
            parts.append('album renamed')
        if done.get('albums_changed'):
            parts.append('album details updated')
        if done.get('tracks_changed'):
            parts.append(f"{done['tracks_changed']} track(s) updated")
        if done.get('moved'):
            parts.append(f"{done['moved']} track(s) moved")
        if failed:
            return {'success': False, 'retryable': True,
                    'error': f"{len(failed)} track(s) could not be changed"
                             + (f" ({', '.join(parts)})" if parts else '')}
        if not parts:
            return {'success': True, 'action': 'already_matching',
                    'message': 'The Library already says what the files say'}
        return {'success': True, 'action': 'used_file_tags', 'message': ', '.join(parts).capitalize()}

    def _fix_album_genre_differs(self, entity_type, entity_id, file_path, details):
        """One genre for the album and its files (#3217): the one the finding
        showed. What both said before is kept on the finding for Undo."""
        album_id = _lib2_id(entity_id)
        if album_id is None:
            return {'success': False, 'error': 'No album in finding'}
        genres = [str(g) for g in details.get('new_genres') or [] if str(g).strip()]
        if not genres:
            return {'success': False, 'error': 'Finding has no genre to write'}
        from core.library2 import one_genre, retag
        conn = self.db._get_connection()
        try:
            track_ids = retag.album_track_ids(conn, album_id)
            by_hand = one_genre.chosen_by_hand(conn, album_id)
        finally:
            conn.close()
        if by_hand:
            return {'success': False, 'skipped_by_design': True,
                    'error': "You set this album's genre yourself since, so it was left alone"}
        done = one_genre.put(self.db, album_id, track_ids, genres, details.get('by'))
        if done.get('error'):
            return {'success': False, 'retryable': True, 'error': done['error']}
        written, failed = int(done.get('written') or 0), int(done.get('failed') or 0)
        before = ', '.join(one_genre.genre_names(done['library']['genres']))
        changes = [{'library': done['library'], 'path': '',
                    'fields': [{'key': 'genre', 'label': 'Genre', 'before': before, 'after': ', '.join(genres)}]},
                   *(done.get('changes') or [])]
        message = f"{', '.join(genres)}: the album and {written} file(s)"
        if failed:
            message += f". {failed} file(s) could not be written and keep theirs"
        return {'success': True, 'action': 'one_genre', 'message': message, 'changes': changes}

    def _fix_album_release_year_mismatch(self, entity_type, entity_id, file_path, details):
        """The album's files that are behind the library's original release
        date get it through Re-tag's writer."""
        from core.repair_jobs.album_release_year_repair import apply_release_year_fix
        # The album is the finding's subject. An upstream finding names a
        # legacy album id, which would be some other row in lib2_albums.
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale
        album_id = _lib2_id(entity_id)
        if not album_id:
            return {'success': False, 'error': 'Missing album_id in finding details'}
        return apply_release_year_fix(self, album_id, details or {})

    # --- Album Completeness Auto-Fill ---

    @staticmethod
    def _quality_score(file_path, bitrate):
        """Return numeric quality score from file extension + bitrate.

        Lossless formats (FLAC/WAV/ALAC/AIFF) → 9999.
        Lossy → bitrate value (e.g. 320 for MP3-320).
        """
        ext = os.path.splitext(file_path or '')[1].lstrip('.').upper() if file_path else ''
        if ext in ('FLAC', 'WAV', 'ALAC', 'AIFF', 'AIF'):
            return 9999
        br = bitrate or 0
        try:
            return int(str(br).replace('k', '').replace('K', '').strip())
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _detect_filename_pattern(file_paths):
        """Detect naming convention from existing track filenames.

        Returns a format string like '{num:02d} - {title}' or '{num} {title}'.
        """
        patterns_found = {'dash': 0, 'dot': 0, 'space': 0, 'none': 0}
        zero_padded = 0
        total = 0

        for fp in file_paths:
            if not fp:
                continue
            basename = os.path.splitext(os.path.basename(fp))[0]
            total += 1
            # Check for leading number patterns
            m = re.match(r'^(\d+)\s*[-–—]\s*(.+)', basename)
            if m:
                patterns_found['dash'] += 1
                if m.group(1).startswith('0'):
                    zero_padded += 1
                continue
            m = re.match(r'^(\d+)\.\s*(.+)', basename)
            if m:
                patterns_found['dot'] += 1
                if m.group(1).startswith('0'):
                    zero_padded += 1
                continue
            m = re.match(r'^(\d+)\s+(.+)', basename)
            if m:
                patterns_found['space'] += 1
                if m.group(1).startswith('0'):
                    zero_padded += 1
                continue
            patterns_found['none'] += 1

        pad = zero_padded > total / 2 if total else True
        num_fmt = '{num:02d}' if pad else '{num}'

        best = max(patterns_found, key=patterns_found.get)
        if best == 'dash':
            return num_fmt + ' - {title}'
        elif best == 'dot':
            return num_fmt + '. {title}'
        elif best == 'space':
            return num_fmt + ' {title}'
        # Default
        return '{num:02d} - {title}'

    def _build_unresolvable_album_folder_error(self, attempt, sample_db_path):
        """Render a diagnostic error string for the Album Completeness
        "couldn't find existing track on disk" failure mode.

        Pre-fix this returned a flat
            "Could not determine album folder from existing tracks"
        which left users (especially Navidrome / Jellyfin Docker setups
        where the resolver can't auto-discover library mounts) with no
        way to know what to fix. The new message names the active media
        server, shows one sample DB-recorded path, and lists the base
        directories the resolver actually probed.

        Args:
            attempt: ``ResolveAttempt`` from the last resolver call.
                May be ``None`` if no attempt was recorded (defensive).
            sample_db_path: One example ``tracks.file_path`` value from
                the album. Helps the user see what their media server is
                reporting so they know what to mount / configure.
        """
        active_server = 'unknown'
        if self._config_manager is not None:
            try:
                getter = getattr(self._config_manager, 'get_active_media_server', None)
                if callable(getter):
                    active_server = getter() or 'unknown'
                else:
                    active_server = self._config_manager.get('active_media_server', 'unknown') or 'unknown'
            except Exception as e:
                logger.debug("active media server lookup failed: %s", e)

        lines = [
            "Could not find any existing track from this album on disk.",
            f"Active media server: {active_server}.",
        ]
        if sample_db_path:
            lines.append(f"Example DB-recorded path: {sample_db_path}")
        if attempt is not None:
            if attempt.base_dirs_tried:
                joined = ', '.join(attempt.base_dirs_tried)
                lines.append(f"Probed base directories: {joined}")
            else:
                lines.append("No base directories were available to probe.")
        if str(active_server).lower() == 'navidrome':
            lines.append(
                'Navidrome users: open Profile → Players → SoulSync and enable '
                '"Report Real Path", then run a full database refresh in SoulSync.'
            )
        lines.append(
            "Fix: Settings → Library → Music Paths → add the path where "
            "this container can read your library files."
        )
        return ' '.join(lines)

    def _path_mismatch_check(self, entity_id, details, src, dst) -> dict:
        """#2829: may this saved move run now? ``{'result': reply}`` when not
        (or when there is nothing to move), else ``{'src_root', 'dst_root'}``.

        1. the destination is inside a folder SoulSync files music into.
        2. a file only leaves its library folder for another one when the
           run says so (``fix_action='cross_library'``), and never in a run
           that fixes by itself.
        3. today's plan for the track still says this file goes to this
           destination. a finding saved before the music library folder (or
           the naming) changed would put files where nothing points any more:
           it is stale, the next scan raises it with the right destination.
        """
        from core.library import path_moves
        roots = path_moves.library_roots(self._config_manager)
        src_root, dst_root, kind = path_moves.classify(src, dst, roots)
        if kind == 'outside':
            logger.warning("Path mismatch fix: %s is not in a library folder, refused", dst)
            return {'result': {
                'success': False, 'skipped_by_design': True, 'needs_you': 'outside_library',
                'error': (f'Would move to {dst}, which is not in any of your library folders. '
                          'Nothing was moved. Run the scan again to get a fresh destination.')}}
        if kind == 'cross':
            allowed = (details.get('_fix_action') == path_moves.CROSS_LIBRARY_ACTION
                       and not details.get('_unattended'))
            if not allowed:
                return {'result': {
                    'success': False, 'skipped_by_design': True, 'needs_you': 'cross_library',
                    'error': (f'Would move from {path_moves.describe(src_root)} to '
                              f'{path_moves.describe(dst_root)}. Files only move between '
                              'libraries when you allow it for the run.')}}

        album_id = details.get('lib2_album_id') or details.get('album_id')
        track_id = details.get('lib2_track_id') or _lib2_id(entity_id)
        src_there = os.path.isfile(src)
        planned_from = src if src_there else dst
        item = path_moves.replan(self.db, self._config_manager, album_id, track_id, planned_from)
        stale_reply = {
            'success': False, 'stale': True, 'skipped_by_design': True,
            'error': ('Your library settings or this file changed since the scan, so the saved '
                      'destination is out of date. Nothing was moved. Run the scan again.')}
        if not src_there:
            if (os.path.isfile(dst) and item is not None and item.get('unchanged')):
                return {'result': {'success': True, 'action': 'already_moved',
                                   'message': 'File already at expected location'}}
            logger.info("Path mismatch fix: %s is gone and the plan moved on, stale", src)
            return {'result': stale_reply}
        if (item is None or item.get('unchanged') or not item.get('matched')
                or item.get('collision')
                or not path_moves.same_path(item.get('new_path_abs'), dst)):
            logger.info("Path mismatch fix: saved destination %s is not today's (%s), stale",
                        dst, (item or {}).get('new_path_abs'))
            return {'result': stale_reply}
        return {'src_root': src_root, 'dst_root': dst_root}

    def _fix_run_stops(self) -> bool:
        """the bulk run this fix belongs to was stopped. a fix on its own has no run"""
        return (threading.current_thread() is self._bulk_fix_thread
                and (self._bulk_fix_stop_event.is_set() or bool(self.should_stop)))

    def _fix_run_says(self, words: Optional[str]) -> None:
        """what the bulk run this fix belongs to waits for. None: nothing any more"""
        if threading.current_thread() is self._bulk_fix_thread:
            self._bulk_fix_state['waiting'] = words

    def _files_move_last(self, ids: List[int], types: Optional[Dict[int, str]] = None) -> List[int]:
        """#2978: a run that writes tags and moves files writes all the tags first.
        so Navidrome looks once in between, not again for every file"""
        types = self._types_for_findings(ids) if types is None else types
        return sorted(ids, key=lambda fid: types.get(fid) == 'path_mismatch')

    def _fix_path_mismatch(self, entity_type, entity_id, file_path, details):
        """Move a file from its current location to the expected template path."""
        # A `path_mismatch` names a catalogue row, so it earns the same
        # stale-subject refusal the other ten catalogue handlers apply. Without
        # it, a finding persisted before the T-12 prefixing carried a bare
        # integer that this handler read as a native id and the sync layer read
        # as a legacy back-reference -- two different tracks.
        stale = _stale_legacy_subject(entity_id)
        if stale:
            return stale

        rel_from = details.get('from', '')
        rel_to = details.get('to', '')
        if not rel_from or not rel_to:
            logger.warning("Path mismatch fix: missing from/to in details")
            return {'success': False, 'error': 'Missing from/to paths in finding details'}

        # Prefer the authoritative ABSOLUTE paths the preview computed (#978). The
        # from/to above are display-TRIMMED for the UI; rebuilding them from the
        # transfer folder broke every library not rooted under transfer_path
        # (Plex/media-server, Docker host<->container splits) — the trimmed `from`
        # was already absolute, os.path.join returned it unchanged, and the guard
        # then rejected it as "escapes transfer folder" ("Fix All fixes nothing").
        # The live reorganize executor moves these _abs paths directly; do the same.
        transfer = self.transfer_folder
        transfer_norm = os.path.normpath(transfer) if transfer else ''
        abs_from = details.get('from_abs') or ''
        abs_to = details.get('to_abs') or ''
        if abs_from and abs_to:
            src = os.path.normpath(abs_from)
            dst = os.path.normpath(abs_to)
        else:
            # Legacy finding written before _abs was persisted — reconstruct from the
            # transfer folder and keep the safety guard (re-scan to refresh a finding
            # whose library lives outside transfer_path).
            src = os.path.normpath(os.path.join(transfer, rel_from))
            dst = os.path.normpath(os.path.join(transfer, rel_to))
            if not src.startswith(transfer_norm + os.sep) or not dst.startswith(transfer_norm + os.sep):
                logger.warning("Path mismatch fix: legacy finding escapes the music library folder — re-scan to refresh. src=%s, dst=%s, transfer=%s", src, dst, transfer_norm)
                return {'success': False, 'error': 'Path escapes the music library folder (legacy finding — re-scan the library to refresh)'}

        # #2829: the saved destination is only what the scan worked out. it
        # is checked against today's library folders and today's plan, and a
        # move between libraries needs the run to say so
        checked = self._path_mismatch_check(entity_id, details, src, dst)
        if checked.get('result') is not None:
            return checked['result']
        # #2978: a file whose tags just changed and that moves too is a new song
        # to Navidrome, without its plays: it gets to see the tags first
        from core.library import path_moves, server_look
        looked = server_look.before_move([src], say=self._fix_run_says, stop=self._fix_run_stops)
        if looked is not None:
            self._fix_run_says(None)
            if not looked and (server_look.in_a_request() or self._fix_run_stops()):
                return {'success': False, 'skipped_by_design': True, 'error': (
                    "Navidrome is still reading this file's new tags. Moved now, the song would "
                    'lose its plays and stars there. Try again in a minute.')}
            # minutes may have passed, so today's plan is looked up again
            path_moves.forget_plans()
            checked = self._path_mismatch_check(entity_id, details, src, dst)
            if checked.get('result') is not None:
                return checked['result']
        src_root, dst_root = checked.get('src_root'), checked.get('dst_root')

        logger.info("Path mismatch fix: src=%s dst=%s", src, dst)

        if os.path.exists(dst) and not os.path.samefile(src, dst):
            logger.warning("Path mismatch fix: destination already exists (different file): %s", dst)
            return {'success': False, 'error': 'Destination already exists (different file)'}

        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            from core.library import own_writes
            own_writes.note(src, dst)

            # Case rename on case-insensitive FS
            if sys.platform in ('win32', 'darwin') and os.path.exists(dst):
                tmp = dst + '.tmp_rename'
                shutil.move(src, tmp)
                shutil.move(tmp, dst)
            else:
                shutil.move(src, dst)
            server_look.moved(dst, src)

            # Move sidecar files (.lrc, cover art, etc.)
            src_dir = os.path.dirname(src)
            dst_dir = os.path.dirname(dst)
            src_stem = os.path.splitext(os.path.basename(src))[0]
            dst_stem = os.path.splitext(os.path.basename(dst))[0]
            from core.library.path_moves import SIDECAR_EXTS, record_move
            moved_sidecars = []
            for ext in SIDECAR_EXTS:
                sidecar_src = os.path.join(src_dir, src_stem + ext)
                if os.path.isfile(sidecar_src):
                    sidecar_dst = os.path.join(dst_dir, dst_stem + ext)
                    if not os.path.exists(sidecar_dst):
                        try:
                            shutil.move(sidecar_src, sidecar_dst)
                            moved_sidecars.append((sidecar_src, sidecar_dst))
                        except Exception as e:
                            logger.debug("Failed to move sidecar %s: %s", sidecar_src, e)
            # every move goes in the journal, so a run can be put back (#2829)
            record_move(self.db, src=src, dst=dst,
                        track_id=details.get('lib2_track_id') or entity_id,
                        finding_id=details.get('_finding_id'), src_root=src_root,
                        dst_root=dst_root, sidecars=moved_sidecars)

            # Update DB file path
            conn = None
            db_update_error = None
            try:
                conn = self.db._get_connection()
                cursor = conn.cursor()
                # Prefer updating the exact track by id — authoritative, the way the
                # live reorganize executor does it. Path-matching below is a fallback:
                # it can MISS for media-server libraries whose stored file_path differs
                # from the resolved path we just moved, which is exactly the #978
                # population (so without this the file moves but the DB stays stale).
                # The finding's own subject counts as the track id too: a
                # catalogue finding carries `lib2:<id>`, and an older one a bare
                # integer that is now the catalogue row (§50.4.4.29).
                lib2_track_id = details.get('lib2_track_id')
                if lib2_track_id is None:
                    lib2_track_id = _lib2_id(entity_id)
                # A BARE integer is deliberately NOT accepted as a lib2 id.
                # `_stale_legacy_subject` and `maintenance_sync._legacy_backref
                # _ids` both read one as a legacy back-reference (T-12), so
                # taking it as a native id here re-pointed one track's file
                # onto a DIFFERENT track's row while the sync layer recorded
                # the change against a third -- a split-brain write. Such a
                # finding is refused above instead, and the next scan raises it
                # again against a `lib2:<id>` subject.
                try:
                    lib2_track_id = int(lib2_track_id) if lib2_track_id is not None else None
                except (TypeError, ValueError):
                    lib2_track_id = None
                if lib2_track_id is not None:
                    # The exact file first — a track may own more than one, and
                    # only the one we moved may be re-pointed (dd28-19).
                    cursor.execute(
                        "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP "
                        "WHERE track_id=? AND (path=? OR path=?)",
                        (dst, lib2_track_id, src, rel_from),
                    )
                    if cursor.rowcount == 0:
                        # #978: a media-server library stores a path that is not
                        # the one we resolved and moved. The id is authoritative,
                        # so re-point that track's primary file.
                        cursor.execute(
                            "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP "
                            "WHERE track_id=? AND is_primary=1",
                            (dst, lib2_track_id),
                        )
                # Path matching is the fallback for a finding that carries no
                # catalogue id at all — without it the file moves and the
                # catalogue stays stale.
                if lib2_track_id is None or cursor.rowcount == 0:
                    cursor.execute(
                        "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP "
                        "WHERE path=?", (dst, src))
                if cursor.rowcount == 0:
                    cursor.execute(
                        "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP "
                        "WHERE path=?", (dst, os.path.normpath(src)))
                if cursor.rowcount == 0:
                    # Suffix match for cross-environment paths (Docker vs host)
                    try:
                        rel_suffix = os.path.relpath(src, transfer).replace('\\', '/')
                        escaped = rel_suffix.replace('^', '^^').replace('%', '^%').replace('_', '^_')
                        cursor.execute(
                            "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP "
                            "WHERE path LIKE ? ESCAPE '^'", (dst, '%/' + escaped))
                    except Exception as e:
                        logger.debug("Suffix-match DB path update failed: %s", e)
                if cursor.rowcount > 0:
                    from core.library2.track_files import notify_file_moved
                    notify_file_moved(conn, src, dst, track_id=lib2_track_id)
                conn.commit()
            except Exception as e:
                # dd28-19/dd28-28: the file is already at `dst`. Swallowing this
                # and still reporting success left lib2_track_files pointing at
                # the OLD location with nothing left to reconcile it —
                # path_drift_reconcile matches on the stored path, which no
                # longer exists anywhere. Report the failure so the finding
                # stays open and the user knows the catalog is out of sync.
                logger.error("DB path update failed for %s: %s", src, e)
                db_update_error = str(e)
            finally:
                if conn:
                    conn.close()
            if db_update_error:
                return {
                    'success': False,
                    'action': 'moved_file',
                    'error': (
                        f'File was moved to {rel_to}, but the catalog could not '
                        f'be updated ({db_update_error}). Re-run this fix or a '
                        f'path reconcile to finish it.'
                    ),
                }

            # #2010: the last track out takes cover.jpg, the cue and the rest of
            # the album's own files, the same tidy a queued reorganize does.
            # one finding at a time left every old folder holding its cover.
            try:
                from core.library_reorganize import tidy_moved_from
                tidy_moved_from({src_dir}, {src_dir: {dst_dir}})
            except Exception as e:  # noqa: BLE001 - the track moved; the extras stay put
                logger.warning("Path mismatch fix: album files in %s stayed: %s", src_dir, e)

            # Clean up empty source directories (never a configured root, even
            # when nested under the transfer folder — #976 / Specialmed)
            protected = self._protected_root_dirs()
            parent = os.path.dirname(src)
            for _ in range(5):
                if (parent and os.path.isdir(parent)
                        and os.path.normpath(parent) not in protected
                        and not os.listdir(parent)):
                    os.rmdir(parent)
                    parent = os.path.dirname(parent)
                else:
                    break

            return {'success': True, 'action': 'moved_file',
                    'message': f'Moved to {rel_to}'}
        except Exception as e:
            logger.error("Failed to move %s -> %s: %s", src, dst, e)
            return {'success': False, 'error': str(e)}

    def _fix_missing_lossy_copy(self, entity_type, entity_id, file_path, details):
        """Convert a FLAC file to the configured lossy codec using ffmpeg.

        Always reads codec/bitrate from current settings (not finding details)
        so the user can change their preference after scanning.
        """
        if not file_path:
            return {'success': False, 'error': 'No file path associated with this finding'}

        # Read the track's assigned quality profile LIVE. Finding details only
        # carry its id; codec/bitrate/delete-original may have changed since
        # the scan. Fall back to legacy globals for old findings/installations.
        codec = 'mp3'
        bitrate = '320'
        delete_original = False
        profile = None
        profile_id = details.get('quality_profile_id') if isinstance(details, dict) else None
        native_track_id = None
        if isinstance(details, dict):
            native_track_id = (details.get('library_v2') or {}).get('track_id')
        try:
            if native_track_id is not None:
                # Library v2 owns a Track -> Album -> Artist -> Global cascade.
                # Re-evaluate it at apply time so findings never freeze an old
                # inherited/default profile (including delete-original policy).
                from core.library2.quality_eval import effective_track_profile

                conn = self.db._get_connection()
                try:
                    profile = effective_track_profile(conn, int(native_track_id))
                finally:
                    conn.close()
            else:
                from core.quality.selection import load_profile_by_id
                # A NULL legacy assignment deliberately means "use the current
                # default". load_profile_by_id(None) performs live resolution.
                profile = load_profile_by_id(profile_id)
        except Exception as e:
            logger.debug("Could not resolve lossy-converter profile %r: %s", profile_id, e)
        if isinstance(profile, dict) and 'lossy_copy_enabled' in profile:
            if not profile.get('lossy_copy_enabled'):
                return {'success': False, 'error': 'Lossy Copy is disabled for this track profile'}
            codec = str(profile.get('lossy_copy_codec') or 'mp3').lower()
            bitrate = str(profile.get('lossy_copy_bitrate') or '320')
            delete_original = bool(profile.get('lossy_copy_delete_original'))
        elif self._config_manager:
            codec = self._config_manager.get('lossy_copy.codec', 'mp3').lower()
            bitrate = self._config_manager.get('lossy_copy.bitrate', '320')
            delete_original = bool(
                self._config_manager.get('lossy_copy.delete_original', False))
        # #2789: a run that fixes by itself never deletes. it converts and
        # keeps the original; the delete waits for a fix someone asks for
        kept_for_unattended = bool(delete_original and isinstance(details, dict)
                                   and details.get('_unattended'))
        if kept_for_unattended:
            delete_original = False
        # Opus max per-channel bitrate is 256kbps — cap to avoid encoding failures
        if codec == 'opus' and int(bitrate) > 256:
            bitrate = '256'
        quality_label = f'{codec.upper()}-{bitrate}'

        codec_configs = {
            'mp3':  ('libmp3lame', '.mp3',  ['-id3v2_version', '3']),
            'opus': ('libopus',    '.opus', ['-map', '0:a', '-vbr', 'on']),
            'aac':  ('aac',        '.m4a',  ['-movflags', '+faststart']),
        }

        if codec not in codec_configs:
            return {'success': False, 'error': f'Unknown codec: {codec}'}

        ffmpeg_codec, out_ext, extra_args = codec_configs[codec]

        # Find ffmpeg
        import shutil
        ffmpeg_bin = shutil.which('ffmpeg')
        if not ffmpeg_bin:
            local = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'tools', 'ffmpeg')
            if os.path.isfile(local):
                ffmpeg_bin = local
            else:
                return {'success': False, 'error': 'ffmpeg not found'}

        # Resolve path
        download_folder = None
        if self._config_manager:
            download_folder = self._config_manager.get('soulseek.download_path', '')
        resolved = _resolve_file_path(file_path, self.transfer_folder, download_folder, config_manager=self._config_manager) or file_path

        if not os.path.exists(resolved):
            return {'success': False, 'error': f'Source file not found: {file_path}'}

        from core.imports.file_ops import probe_audio_quality
        acquired_quality = probe_audio_quality(resolved)

        out_path = os.path.splitext(resolved)[0] + out_ext
        source_file_id = (
            (details.get('library_v2') or {}).get('file_id')
            or details.get('file_id')
        )
        source_was_manual_primary = False
        if source_file_id:
            conn = None
            try:
                conn = self.db._get_connection()
                source_row = conn.execute(
                    "SELECT primary_manual FROM lib2_track_files WHERE id=?",
                    (int(source_file_id),),
                ).fetchone()
                source_was_manual_primary = bool(source_row and source_row[0])
            except Exception as exc:  # noqa: BLE001 - provenance is optional
                logger.debug("Could not read source primary provenance: %s", exc)
            finally:
                if conn:
                    conn.close()

        def _lossy_provenance(*, source_replaced: bool) -> dict:
            output_quality = probe_audio_quality(out_path) if os.path.isfile(out_path) else None
            return {
                'file_role': 'derivative',
                'derived_from_file_id': None if source_replaced else source_file_id,
                'acquired_quality': (
                    acquired_quality.to_dict() if acquired_quality is not None else None
                ),
                'retention_transforms': [{
                    'type': 'lossy_copy',
                    'source_replaced': source_replaced,
                    'codec': codec,
                    'bitrate': bitrate,
                    'output_quality': (
                        output_quality.to_dict() if output_quality is not None else None
                    ),
                }],
            }
        # Safety invariant: ffmpeg runs with -y, so refuse to convert a file onto
        # itself (an .m4a ALAC source + AAC target shares the .m4a path) — that
        # would destroy the original lossless file (#941).
        from core.quality.lossless import lossy_output_would_overwrite_source
        if lossy_output_would_overwrite_source(resolved, out_path):
            return {'success': False,
                    'error': f'{codec.upper()} output would overwrite the source file; '
                             f'choose a different lossy codec'}
        if os.path.exists(out_path):
            return {'success': True, 'action': 'already_exists',
                    'message': f'{quality_label} copy already exists',
                    'output_path': out_path,
                    **_lossy_provenance(source_replaced=False)}

        import subprocess
        try:
            cmd = [
                ffmpeg_bin, '-i', resolved,
                '-codec:a', ffmpeg_codec,
                '-b:a', f'{bitrate}k',
                '-map_metadata', '0',
            ] + extra_args + ['-y', out_path]

            proc = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)

            if proc.returncode != 0 or not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
                if os.path.exists(out_path):
                    try:
                        os.remove(out_path)
                    except Exception as e:
                        logger.debug("Failed to remove out_path after ffmpeg failure: %s", e)
                # Surface the REAL ffmpeg error, not the leading version banner —
                # ffmpeg writes the banner first and the actual reason last, so the
                # old proc.stderr[:200] only ever showed the banner (#995).
                from core.imports.ffmpeg_errors import summarize_ffmpeg_error
                reason = summarize_ffmpeg_error(proc.stderr)
                logger.error("Lossy conversion failed for %s -> %s (rc=%s): %s",
                             resolved, out_path, proc.returncode, reason)
                logger.debug("Full ffmpeg stderr for %s:\n%s", resolved, proc.stderr)
                return {'success': False, 'error': f'ffmpeg conversion failed: {reason}'}

            # rebuild the copy's tags from the source: -map_metadata leaves
            # vorbis names in an mp3 and drops the cover (#1422)
            from core.metadata.lossy_tags import carry_tags_to_lossy_copy
            carry_tags_to_lossy_copy(resolved, out_path, quality_label)

            if delete_original:
                try:
                    from mutagen import File as MutagenFile
                    test = MutagenFile(out_path)
                    if test is not None:
                        # S1: the catalogue FIRST. If that write fails the
                        # original is untouched and the row still names it;
                        # deleting first left the row pointing at a file that
                        # was gone. Keep the DB's own path format — the row may
                        # hold a container path this process resolved to
                        # something else.
                        new_db_path = os.path.splitext(file_path)[0] + out_ext
                        try:
                            provenance = _lossy_provenance(source_replaced=True)
                            self._record_lossy_replacement(
                                entity_id, file_path, new_db_path,
                                resolved=resolved,
                                file_id=source_file_id,
                                acquired_quality=provenance['acquired_quality'],
                                retention_transforms=provenance['retention_transforms'],
                                primary_manual=source_was_manual_primary)
                        except Exception as e:
                            return {
                                'success': False,
                                'error': (
                                    f'Converted to {quality_label}, but the Library could '
                                    f'not be updated — original kept: {e}'
                                ),
                            }
                        # The lossless original leaving the disk is the most
                        # consequential delete this worker performs; it goes
                        # through the same journal as every other one. A
                        # failure now leaves the library pointing at the lossy
                        # copy, which exists, and only the original behind.
                        removed = self._remove_native_repair_file(
                            file_path, details, reason='lossy_converter',
                        )
                        if not removed.get('success'):
                            return {
                                'success': False,
                                'error': (
                                    f'Converted to {quality_label} (the library now points '
                                    f'at it) but the original could not be deleted: '
                                    f"{removed.get('error') or 'unknown error'}"
                                ),
                            }
                        return {'success': True, 'action': 'converted_and_deleted',
                                'message': f'Converted to {quality_label} and deleted original',
                                'output_path': out_path,
                                'library_v2_source_replaced': True,
                                **provenance}
                except Exception as e:
                    logger.debug("Blasphemy mode error: %s", e)

            return {'success': True, 'action': 'converted',
                    'message': (f'Created {quality_label} copy; the original was kept, '
                                'a fix that runs by itself never deletes'
                                if kept_for_unattended else f'Created {quality_label} copy'),
                    'output_path': out_path,
                    **_lossy_provenance(source_replaced=False)}

        except subprocess.TimeoutExpired:
            if os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except Exception as e:
                    logger.debug("Failed to remove out_path after timeout: %s", e)
            return {'success': False, 'error': 'Conversion timed out (120s)'}
        except Exception as e:
            return {'success': False, 'error': f'Conversion error: {e}'}

    def dismiss_finding(self, finding_id: int) -> bool:
        """Dismiss a finding."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE repair_findings
                SET status = 'dismissed', resolved_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (finding_id,))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error("Error dismissing finding %s: %s", finding_id, e)
            return False
        finally:
            if conn:
                conn.close()

    def _pending_fixable_ids(self, job_id: str = None, severity: str = None,
                             finding_ids: List[int] = None,
                             finding_type: str = None,
                             safe_only: bool = False,
                             replace_tags: bool = False,
                             no_guesses: bool = False) -> List[int]:
        """IDs of pending findings the fix loop can actually fix.

        A tag-scan finding with no blank tag in it is left out unless
        ``replace_tags``: a bulk run only fills, so all it could do with that
        row is refuse it (``_fix_library_retag``), tens of thousands of times.

        Fixable = has a fix handler — derived from the dispatch map so the
        two can never drift apart again (a stale copy of this list silently
        skipped genre_cleanup / replaygain_retag findings in Fix All).

        ``safe_only`` keeps only the types that fix themselves
        (``auto_fix_types``, #2789): by default the ones that write data or
        tags, plus any download or file type the person switched on, never a
        decision or a destructive type. the Tools page counts the catalog's
        ``auto_fix`` types without each group's ``needs_you``, the rows left
        out below, so the count and the run agree (#3085).
        ``no_guesses`` keeps every type and leaves only the guesses out.
        """
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            fixable = set(self._fix_handlers().keys())
            if safe_only:
                fixable &= self.auto_fix_types()
            if finding_type:
                fixable &= {finding_type}
            if not fixable:
                return []
            fixable_types = tuple(sorted(fixable))
            placeholders = ','.join(['?'] * len(fixable_types))
            where_parts = [f"finding_type IN ({placeholders})", "status = 'pending'"]
            params = list(fixable_types)

            if finding_ids:
                where_parts.append(f"id IN ({_JSON_IDS})")
                params.append(_json_ids(finding_ids))
            if job_id:
                where_parts.append("job_id = ?")
                params.append(job_id)
            if severity:
                where_parts.append("severity = ?")
                params.append(severity)
            # "Fix all" fixes the library on screen, never another one (E-14)
            library = _findings_library_clause()
            if library:
                where_parts.append(library)
            if not replace_tags:
                where_parts.append(_RETAG_HAS_A_BLANK)
            if safe_only or no_guesses:
                where_parts.append(_NOT_A_GUESS)

            where = f"WHERE {' AND '.join(where_parts)}"
            cursor.execute(f"SELECT id FROM repair_findings {where}", params)
            return [row[0] for row in cursor.fetchall()]
        finally:
            if conn:
                conn.close()

    def bulk_fix_findings(self, job_id: str = None, severity: str = None,
                          finding_ids: List[int] = None, fix_action: str = None,
                          unattended: bool = False) -> dict:
        """Fix all pending fixable findings matching filters. Returns {fixed, failed, skipped}.

        Args:
            fix_action: Optional action for findings that need user choice (e.g. orphan files)
            unattended: nobody looks at each one (see ``fix_finding``): guesses
                are left out, and a fix that could move or delete doesn't
        """
        try:
            ids_to_fix = self._pending_fixable_ids(
                job_id=job_id, severity=severity, finding_ids=finding_ids,
                replace_tags=fix_action == RETAG_REPLACE_ACTION, no_guesses=unattended)
            # one run's file moves are one batch to look at and undo (#2829)
            from core.library import path_moves
            path_moves.begin_batch()
            path_moves.forget_plans()

            fixed = 0
            failed = 0
            skipped = 0
            partial = 0
            other_artist_skipped = 0
            needs_you: Dict[str, int] = {}
            errors = []
            from core.library2.field_history import written_by
            run_id = f'bulk-fix:{uuid.uuid4().hex[:12]}'
            for fid in self._files_move_last(ids_to_fix):
                try:
                    with written_by(f"repair:{job_id or 'all'}", run_id):
                        result = self.fix_finding(fid, fix_action=fix_action, unattended=unattended)
                except Exception as e:  # noqa: BLE001
                    # One bad finding must not abandon the rest. Without this
                    # the whole loop fell to the outer handler and returned
                    # {'fixed': 0, 'failed': 0, 'total': 0} — throwing away
                    # every fix already applied and reporting nothing happened.
                    # The background twin (_run_bulk_fix) has always had this
                    # guard; this loop never got it.
                    result = {'success': False, 'error': str(e)}
                # Tracks the album gate held back, counted even on a
                # successful finding so a partial gate is never silent.
                other_artist_skipped += result.get('other_artist_skipped', 0) or 0
                if result.get('needs_you'):
                    reason = str(result['needs_you'])
                    needs_you[reason] = needs_you.get(reason, 0) + 1
                if result.get('partial'):
                    # blanks filled, differences left: still open, not failed
                    partial += 1
                elif result.get('success'):
                    fixed += 1
                elif result.get('skipped_by_design'):
                    # Held back on purpose (e.g. an album whose only
                    # missing tracks are other artists') — pending with
                    # its reason on the row, but not a failure.
                    skipped += 1
                else:
                    error_msg = result.get('error', 'unknown error')
                    logger.warning("Fix failed for finding #%s: %s", fid, error_msg)
                    errors.append({'id': fid, 'error': error_msg})
                    failed += 1

            return {'fixed': fixed, 'failed': failed, 'skipped': skipped, 'partial': partial,
                    'other_artist_skipped': other_artist_skipped,
                    'needs_you': needs_you,
                    'total': len(ids_to_fix), 'errors': errors}
        except Exception as e:
            logger.error("Error bulk fixing findings: %s", e, exc_info=True)
            return {'fixed': 0, 'failed': 0, 'skipped': 0, 'total': 0, 'error': str(e)}
        finally:
            from core.library import path_moves
            path_moves.end_batch()

    # ------------------------------------------------------------------
    # Background bulk fix — "Fix All" at library scale
    # ------------------------------------------------------------------
    # bulk_fix_findings() runs its whole loop inside the caller's thread,
    # which is fine for a page of selected findings but not for "Fix All
    # 5000" — inside an HTTP request that means the browser gives up long
    # before the loop ends while the server quietly keeps fixing, so the
    # user is told it failed while it's actually still working. These run
    # the same loop on a worker thread instead; the UI polls for progress.

    def start_bulk_fix(self, job_id: str = None, severity: str = None,
                       finding_ids: List[int] = None, fix_action: str = None,
                       finding_type: str = None, safe_only: bool = False) -> dict:
        """Start a background bulk-fix run. Only one runs at a time.

        ``fix_action`` may only reach ONE finding type per run. The string is
        interpreted per handler — 'delete' means "delete the file" to the
        orphan, quality and AcoustID fixers, while `_fix_duplicates` reads the
        same parameter as the id of the track to KEEP. Forwarding one string
        across a mixed selection is how a user answering a question about
        orphan files could silently delete audio under three other types.

        The check is on the RESOLVED SELECTION, not on which filter produced
        it: a job scope usually is a single type (the orphan detector emits
        only orphan_file), and rejecting those would break the working
        per-job Fix All while catching nothing real.

        Returns ``{'started': True, 'total': N}`` or
        ``{'started': False, 'error': ..., 'already_running': bool}``."""
        with self._bulk_fix_lock:
            if self._bulk_fix_thread is not None and self._bulk_fix_thread.is_alive():
                return {'started': False, 'already_running': True,
                        'error': 'A bulk fix is already running'}
            if fix_action:
                # Validate the user's entire selected scope before dropping
                # retired/unfixable rows. Otherwise a mixed selection could
                # silently shrink to one type and make a dangerous action look
                # unambiguous even though the UI selection was not.
                selected_types = self._pending_types_for_scope(
                    job_id=job_id, severity=severity, finding_ids=finding_ids,
                    finding_type=finding_type, safe_only=safe_only,
                )
                if len(selected_types) > 1:
                    return {'started': False, 'invalid': True, 'error': (
                        f"'{fix_action}' would be applied to {len(selected_types)} different "
                        "finding types, and it means something different to each fixer "
                        "(for one it deletes files; for another it names the copy to "
                        "KEEP). Narrow the run to a single type, or run it without an "
                        "action.")}
            try:
                ids = self._pending_fixable_ids(
                    job_id=job_id, severity=severity, finding_ids=finding_ids,
                    finding_type=finding_type, safe_only=safe_only,
                    replace_tags=fix_action == RETAG_REPLACE_ACTION)
            except Exception as e:
                logger.error("Error starting bulk fix: %s", e, exc_info=True)
                return {'started': False, 'error': str(e)}
            if not ids:
                return {'started': False, 'error': 'No pending fixable findings match'}

            self._bulk_fix_stop_event.clear()
            # Every key the runner will ever touch is seeded here so later
            # writes are value updates, never key insertions — get_bulk_fix_status
            # copies this dict from another thread, and a concurrent key insert
            # could make that copy raise mid-iteration.
            self._bulk_fix_state = {
                'running': True,
                'total': len(ids),
                'done': 0,
                'fixed': 0,
                'failed': 0,
                # Findings held back by design (the album gate), and how
                # many tracks it held back across the whole run — a
                # partial gate on a resolved finding counts here too, so
                # it is never silent.
                'skipped': 0,
                # blank tags filled, with tags that differ left on the finding
                # for a person: still open, and not a failure
                'partial': 0,
                'other_artist_skipped': 0,
                # #2179: findings a bulk Keep Best left open for a person,
                # by why ({'same_recording': 3, 'playlist': 2}). replaced
                # whole on each count, never changed in place
                'needs_you': {},
                'stopped': False,
                'job_id': job_id,
                'finding_type': finding_type,
                'safe_only': bool(safe_only),
                'errors': [],
                'error': None,
                # Run-level note (e.g. the LRCLib circuit breaker skipped
                # the remaining lyrics findings in a mixed run) — shown
                # in the completion toast when there is no stop error.
                'note': None,
                # Per-type tallies so a mixed run can say WHAT it is fixing
                # ("312 cover art, 40 lyrics") instead of one opaque number.
                'per_type': {},
                # the journal batch this run's file moves went into (#2829)
                'move_batch': None,
                # what it waits for right now, shown beside the count (#2978)
                'waiting': None,
            }
            # the library the ids were picked from: a thread starts without it
            # and would look for every file in the shared one
            from core.library_scope import carrying_scope
            self._bulk_fix_thread = threading.Thread(
                target=carrying_scope(self._run_bulk_fix), args=(list(ids), fix_action),
                daemon=True, name='repair-bulk-fix')
            self._bulk_fix_thread.start()
            logger.info("Background bulk fix started: %d finding(s)%s",
                        len(ids), f" for {job_id}" if job_id else "")
            return {'started': True, 'total': len(ids)}

    def _pending_types_for_scope(self, job_id: str = None,
                                 severity: str = None,
                                 finding_ids: List[int] = None,
                                 finding_type: str = None,
                                 safe_only: bool = False) -> set[str]:
        """Finding types represented by the user's pending selection."""
        conn = self.db._get_connection()
        try:
            where = ["status='pending'"]
            params: List[Any] = []
            if job_id:
                where.append("job_id=?")
                params.append(job_id)
            if severity:
                where.append("severity=?")
                params.append(severity)
            if finding_type:
                where.append("finding_type=?")
                params.append(finding_type)
            if finding_ids:
                where.append(f"id IN ({_JSON_IDS})")
                params.append(_json_ids(finding_ids))
            if safe_only:
                # the same set the run takes (#2789)
                auto = sorted(self.auto_fix_types())
                where.append(f"finding_type IN ({','.join('?' for _ in auto) or 'NULL'})")
                params.extend(auto)
                where.append(_NOT_A_GUESS)
            library = _findings_library_clause()
            if library:
                where.append(library)
            rows = conn.execute(
                f"SELECT DISTINCT finding_type FROM repair_findings "
                f"WHERE {' AND '.join(where)}",
                params,
            ).fetchall()
            return {str(row[0]) for row in rows}
        finally:
            conn.close()

    def path_mismatch_scope(self, job_id: str = None, severity: str = None,
                            finding_ids: List[int] = None) -> dict:
        """#2829: what a Path Mismatch group fix would move, by source folder
        and destination folder, before anything moves. Read from the saved
        destinations; each fix checks its own again before moving."""
        from core.library.path_moves import scope_summary
        where = ["status='pending'", "finding_type='path_mismatch'"]
        params: List[Any] = []
        if job_id:
            where.append("job_id=?")
            params.append(job_id)
        if severity:
            where.append("severity=?")
            params.append(severity)
        if finding_ids:
            where.append(f"id IN ({_JSON_IDS})")
            params.append(_json_ids(finding_ids))
        library = _findings_library_clause()
        if library:
            where.append(library)
        conn = self.db._get_connection()
        try:
            rows = conn.execute(
                "SELECT json_extract(details_json, '$.from_abs'), "
                "json_extract(details_json, '$.to_abs') FROM repair_findings "
                f"WHERE {' AND '.join(where)}", params).fetchall()
        finally:
            conn.close()
        return scope_summary(((r[0], r[1]) for r in rows), self._config_manager)

    def _types_for_findings(self, ids: List[int]) -> Dict[int, str]:
        """finding_id → finding_type, read once so the bulk loop can tally per
        type without a query per row."""
        if not ids:
            return {}
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            # one json parameter: Fix All over 32k+ findings (track numbers
            # flagged nearly every track, d8e924b69 for the history) broke
            # the query, the types came back empty and the LRCLib breaker
            # never tripped
            cursor.execute(
                f"SELECT id, finding_type FROM repair_findings WHERE id IN ({_JSON_IDS})",
                (_json_ids(ids),))
            return {row[0]: row[1] for row in cursor.fetchall()}
        except Exception as e:
            logger.debug("Could not read finding types for bulk run: %s", e)
            return {}
        finally:
            if conn:
                conn.close()

    def _run_bulk_fix(self, ids: List[int], fix_action: str = None):
        from core.library2.field_history import written_by
        with written_by(f"repair:{self._bulk_fix_state.get('job_id') or 'all'}", f'bulk-fix:{uuid.uuid4().hex[:12]}'):
            self._bulk_fix(ids, fix_action)

    def _bulk_fix(self, ids: List[int], fix_action: str = None):
        state = self._bulk_fix_state
        types = self._types_for_findings(ids)
        ids = self._files_move_last(ids, types)
        # LRCLib circuit breaker (#1879): the Lyrics Filler scan stops
        # after 5 consecutive transient unknowns; a Fix All over
        # thousands of lyrics findings must do the same instead of
        # grinding through every one against a service that is already
        # refusing (each failure is honestly reported, but at library
        # scale the run would take hours and record thousands of
        # "failed" fixes for what is one outage).
        lrclib_transient_streak = 0
        lrclib_tripped = False
        # one run's file moves are one batch to look at and undo (#2829)
        from core.library import path_moves
        state['move_batch'] = path_moves.begin_batch()
        path_moves.forget_plans()
        try:
            for fid in ids:
                if self._bulk_fix_stop_event.is_set() or self.should_stop:
                    state['stopped'] = True
                    logger.info("Background bulk fix stopped at %d/%d",
                                state['done'], state['total'])
                    break
                if lrclib_tripped and types.get(fid) == 'missing_lyrics':
                    # Breaker tripped earlier in this run: skip the
                    # remaining lyrics findings (they stay pending) but
                    # let other finding types finish — they have nothing
                    # to do with LRCLib.
                    state['done'] += 1
                    continue
                try:
                    result = self.fix_finding(fid, fix_action=fix_action,
                                              unattended=bool(state.get('safe_only')))
                except Exception as e:  # fix_finding shouldn't raise, but never kill the run
                    result = {'success': False, 'error': str(e)}
                state['done'] += 1
                slug = types.get(fid)
                # Breaker bookkeeping only — the tallies below run as
                # usual for this finding; the loop breaks afterwards
                # only when nothing but lyrics findings remains. The
                # streak counts LYRICS findings only: other types neither
                # increment nor reset it (they say nothing about LRCLib),
                # while a lyrics success or a definitive lyrics failure
                # (LRCLib answered) resets it.
                trip_lrclib_breaker = False
                if slug == 'missing_lyrics':
                    if result.get('success'):
                        lrclib_transient_streak = 0
                    elif _is_lrclib_transient_error(result.get('error')):
                        lrclib_transient_streak += 1
                        if lrclib_transient_streak >= MAX_CONSECUTIVE_LRCLIB_TRANSIENT \
                                and not lrclib_tripped:
                            lrclib_tripped = True
                            trip_lrclib_breaker = True
                            breaker_base = (
                                f'LRCLib stopped answering reliably after '
                                f'{lrclib_transient_streak} consecutive failed lyrics '
                                f'fixes ({result.get("error")}).')
                            remaining = ids[state['done']:]
                            skipped_lyrics = sum(
                                1 for r in remaining
                                if types.get(r) == 'missing_lyrics')
                            if remaining and skipped_lyrics == len(remaining):
                                # Nothing left but lyrics — stop the run.
                                state['stopped'] = True
                                state['error'] = (
                                    breaker_base + ' Bulk fix stopped early; the '
                                    'remaining findings stay pending and can be '
                                    'retried later.')
                                logger.warning("Background bulk fix stopping early: %s",
                                               state['error'])
                            elif remaining:
                                # Mixed run: skip only the lyrics rest
                                # (which may be none, if the trip landed
                                # on the last lyrics finding in the run).
                                state['note'] = breaker_base + (
                                    f' {skipped_lyrics} remaining lyrics '
                                    f'finding(s) skipped — they stay pending '
                                    f'and can be retried later.'
                                    if skipped_lyrics else '')
                                logger.warning("Background bulk fix: %s", state['note'])
                            # No remaining findings: a completed run —
                            # no stop claim at all.
                    elif _is_lrclib_definitive_error(result.get('error')):
                        # LRCLib answered definitively — reset.
                        lrclib_transient_streak = 0
                    # Any other failure (a purely local error: missing
                    # file, write failure) says nothing about LRCLib —
                    # it neither increments nor resets the streak.
                # Tracks the album gate held back, counted even on a
                # successful finding so a partial gate is never silent.
                # .get with a default: some test harnesses seed a partial
                # state dict that predates these keys.
                state['other_artist_skipped'] = (
                    state.get('other_artist_skipped', 0)
                    + (result.get('other_artist_skipped', 0) or 0))
                if result.get('needs_you'):
                    reason = str(result['needs_you'])
                    counts = dict(state.get('needs_you') or {})
                    counts[reason] = counts.get(reason, 0) + 1
                    state['needs_you'] = counts
                skipped_by_design = bool(result.get('skipped_by_design'))
                if slug and not skipped_by_design:
                    tally = state['per_type'].get(slug)
                    if tally is None:
                        # Seeded whole, never key-by-key: get_bulk_fix_status
                        # copies this dict from another thread and a partial
                        # insert could be observed mid-write.
                        tally = {'fixed': 0, 'failed': 0}
                        state['per_type'][slug] = tally
                    tally['fixed' if result.get('success') else 'failed'] += 1
                if result.get('partial'):
                    state['partial'] = state.get('partial', 0) + 1
                elif result.get('success'):
                    state['fixed'] += 1
                elif skipped_by_design:
                    # Held back on purpose — pending with its reason on
                    # the row, tallied apart so a Fix All does not report
                    # it as a failure on every run forever.
                    state['skipped'] = state.get('skipped', 0) + 1
                else:
                    state['failed'] += 1
                    error_msg = result.get('error', 'unknown error')
                    logger.warning("Bulk fix failed for finding #%s: %s", fid, error_msg)
                    if len(state['errors']) < 20:
                        state['errors'].append({'id': fid, 'error': error_msg})
                if trip_lrclib_breaker and state['stopped']:
                    break
        except Exception as e:
            logger.error("Background bulk fix crashed: %s", e, exc_info=True)
            state['error'] = str(e)
        finally:
            if state.get('other_artist_skipped'):
                # An album that otherwise fixed resolves its finding, so
                # "fix it on its own" needs the reopen step for those;
                # a fully gated album is still pending and needs neither.
                gate_note = (
                    f"{state['other_artist_skipped']} track(s) by other artists were not "
                    f"added to the wishlist. To add them, fix the album on its own "
                    f"(reopen its finding first if it resolved).")
                state['note'] = f"{state['note']} {gate_note}" if state.get('note') else gate_note
            # Release the thread reference BEFORE clearing the running flag.
            #
            # start_bulk_fix's single-flight guard asks `_bulk_fix_thread
            # .is_alive()`, while callers wait on `state['running']` — two
            # signals for one condition. A caller that correctly waited for the
            # run to finish could still be told "a bulk fix is already running",
            # because the flag flipped while this thread was still winding down.
            # Rare locally, reliable on a loaded CI runner.
            #
            # This order makes the flag the conservative signal: anyone who
            # observes running=False is guaranteed to observe a cleared
            # reference too. The reverse order leaves the same window, only
            # narrower — which is how a race hides rather than gets fixed.
            #
            # Safe to clear from inside the thread: `finally` runs even when the
            # loop raises, and if start_bulk_fix re-assigns the reference after
            # a very fast run it can only store an already-dead thread, which
            # the guard reads as not-running anyway.
            path_moves.end_batch()
            self._bulk_fix_thread = None
            state['running'] = False
            logger.info("Background bulk fix finished: %d fixed, %d failed of %d",
                        state['fixed'], state['failed'], state['total'])

    def get_bulk_fix_status(self) -> dict:
        """Progress of the current (or most recent) background bulk fix."""
        with self._bulk_fix_lock:
            state = dict(self._bulk_fix_state)
            state['errors'] = list(state.get('errors', []))
            state['needs_you'] = dict(state.get('needs_you') or {})
            return state

    def stop_bulk_fix(self) -> bool:
        """Ask a running background bulk fix to stop after its current fix."""
        self._bulk_fix_stop_event.set()
        return True

    def dismiss_findings_by_type(self, finding_type: str, job_id: str = None,
                                 severity: str = None) -> int:
        """Dismiss every PENDING finding of one type. Returns count updated.

        The inbox works a whole group at a time, and "dismiss this group" had
        no honest implementation: the id-based bulk endpoint would have meant
        paging thousands of ids to the client purely to send them back.

        Pending only. A resolved row is a record of work that actually
        happened — rewriting it to 'dismissed' would falsify the history the
        recurrence grace and the run counters both read.

        ``job_id`` / ``severity`` are the inbox's filters. without them a
        filtered row's Dismiss all reached rows the filter hid (review 5
        W3-TT).
        """
        if not finding_type:
            return 0
        narrow, params = "", [finding_type]
        if job_id:
            narrow += " AND job_id = ?"
            params.append(job_id)
        if severity:
            narrow += " AND severity = ?"
            params.append(severity)
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            # only the library picked in the header: dismissing a type in one
            # library silenced it in every other one (review 5 W3-TT-1)
            library = _findings_library_clause() or "1"
            cursor.execute(f"""
                UPDATE repair_findings
                SET status = 'dismissed', resolved_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE finding_type = ? AND status = 'pending' AND {library}{narrow}
            """, params)
            conn.commit()
            count = cursor.rowcount
            logger.info("Dismissed %d pending findings of type %s", count, finding_type)
            return count
        except Exception as e:
            logger.error("Error dismissing findings of type %s: %s", finding_type, e)
            return 0
        finally:
            if conn:
                conn.close()

    def bulk_update_findings(self, finding_ids: List[int], action: str) -> int:
        """Bulk resolve or dismiss findings. Returns count updated."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            if action == 'dismiss':
                cursor.execute(f"""
                    UPDATE repair_findings
                    SET status = 'dismissed', resolved_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id IN ({_JSON_IDS})
                """, (_json_ids(finding_ids),))
            else:
                cursor.execute(f"""
                    UPDATE repair_findings
                    SET status = 'resolved', user_action = ?, resolved_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id IN ({_JSON_IDS})
                """, (action, _json_ids(finding_ids)))

            conn.commit()
            return cursor.rowcount
        except Exception as e:
            logger.error("Error bulk updating findings: %s", e)
            return 0
        finally:
            if conn:
                conn.close()

    def clear_findings(self, job_id: str = None, status: str = None,
                       severity: str = None, finding_type: str = None,
                       q: str = None, group_by: str = None,
                       group_artist=None, group_album=None) -> int:
        """Delete findings matching the SAME filters the list view applies.

        Every argument here must be forwarded from the UI's current filter
        state. This deletes rows outright, so a filter the caller drops widens
        the blast radius silently — which is exactly how #1142 destroyed
        findings the user had filtered away.

        ``group_by`` / ``group_artist`` / ``group_album`` are a drilled-in
        album or artist card, by the grid's own key (review 5 W3-TT-2).
        """
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            where, params = self._findings_filter(
                job_id=job_id, status=status, severity=severity,
                finding_type=finding_type, q=q, group_by=group_by,
                group_artist=group_artist, group_album=group_album)
            cursor.execute(f"SELECT COUNT(*) FROM repair_findings {where}", params)
            count = cursor.fetchone()[0]
            cursor.execute(f"DELETE FROM repair_findings {where}", params)
            conn.commit()
            logger.info("Cleared %d findings%s%s%s%s", count,
                         f" for job {job_id}" if job_id else "",
                         f" with status {status}" if status else "",
                         f" severity {severity}" if severity else "",
                         f" matching {q!r}" if q and str(q).strip() else "")
            return count
        except Exception as e:
            logger.error("Error clearing findings: %s", e)
            return 0
        finally:
            if conn:
                conn.close()

    def _get_findings_count(self, status: str = None) -> int:
        """Get count of findings by status."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            if status:
                cursor.execute("SELECT COUNT(*) FROM repair_findings WHERE status = ?", (status,))
            else:
                cursor.execute("SELECT COUNT(*) FROM repair_findings")
            row = cursor.fetchone()
            return row[0] if row else 0
        except Exception:
            return 0
        finally:
            if conn:
                conn.close()

    def get_findings_counts(self) -> dict:
        """Get counts by status and by job."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            # the badges count the library on screen, like the list (E-14)
            library = _findings_library_clause() or "1"

            # Overall counts by status
            cursor.execute(f"""
                SELECT status, COUNT(*) FROM repair_findings
                WHERE {library}
                GROUP BY status
            """)
            status_counts = {row[0]: row[1] for row in cursor.fetchall()}

            # Pending counts per job
            cursor.execute(f"""
                SELECT job_id, finding_type, severity, COUNT(*) FROM repair_findings
                WHERE status = 'pending' AND {library}
                GROUP BY job_id, finding_type, severity
            """)
            by_job = {}
            for job_id, finding_type, severity, cnt in cursor.fetchall():
                if job_id not in by_job:
                    # 'error' belongs here as much as the other two: the
                    # corruption detector emits it, and leaving it out of the
                    # buckets hid the single most urgent finding class from
                    # every per-job severity total.
                    by_job[job_id] = {'total': 0, 'types': {},
                                      'error': 0, 'warning': 0, 'info': 0}
                by_job[job_id]['total'] += cnt
                by_job[job_id]['types'][finding_type] = by_job[job_id]['types'].get(finding_type, 0) + cnt
                if severity in ('error', 'warning', 'info'):
                    by_job[job_id][severity] += cnt

            # Resolve display names
            self._ensure_jobs_loaded()
            for job_id in by_job:
                job = self._jobs.get(job_id)
                by_job[job_id]['display_name'] = repair_i18n.job_name(job_id, job, fallback=job_id)

            return {
                'pending': status_counts.get('pending', 0),
                'resolved': status_counts.get('resolved', 0),
                'dismissed': status_counts.get('dismissed', 0),
                'auto_fixed': status_counts.get('auto_fixed', 0),
                'total': sum(status_counts.values()),
                'by_job': by_job,
            }
        except Exception:
            return {'pending': 0, 'resolved': 0, 'dismissed': 0, 'auto_fixed': 0, 'total': 0, 'by_job': {}}
        finally:
            if conn:
                conn.close()

    # ------------------------------------------------------------------
    # Job run history
    # ------------------------------------------------------------------
    def _record_job_start(self, job_id: str) -> Optional[int]:
        """Record a job run start. Returns run_id."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO repair_job_runs (job_id, started_at, status)
                VALUES (?, CURRENT_TIMESTAMP, 'running')
            """, (job_id,))
            conn.commit()
            return cursor.lastrowid
        except Exception as e:
            logger.debug("Error recording job start: %s", e)
            return None
        finally:
            if conn:
                conn.close()

    def _record_job_finish(self, run_id: Optional[int], job_id: str,
                           result: JobResult, duration: float,
                           status: str = 'completed', error_text: str = None, log: Sequence[str] = ()):
        """Record a job run completion.

        ``status`` is the truth of the run — 'completed', 'failed' (the scan
        raised) or 'cancelled' (the user stopped it). It used to be hardcoded
        'completed', so the history tab could not tell a clean scan from a
        crash, and a run that died mid-flight stayed 'running' forever.
        Per-item errors are NOT a failed run: those are counted in ``errors``
        and the scan still finished.
        """
        if not run_id:
            return
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            # Losing the whole finish record because one late column is
            # missing would leave the run 'running' forever — the exact bug
            # this method exists to fix. Record what we can.
            if self._has_column(cursor, 'repair_job_runs', 'error_text'):
                cursor.execute("""
                    UPDATE repair_job_runs
                    SET finished_at = CURRENT_TIMESTAMP, duration_seconds = ?,
                        items_scanned = ?, findings_created = ?, auto_fixed = ?,
                        errors = ?, status = ?, error_text = ?
                    WHERE id = ?
                """, (duration, result.scanned, result.findings_created,
                      result.auto_fixed, result.errors, status,
                      (error_text or None), run_id))
            else:
                cursor.execute("""
                    UPDATE repair_job_runs
                    SET finished_at = CURRENT_TIMESTAMP, duration_seconds = ?,
                        items_scanned = ?, findings_created = ?, auto_fixed = ?,
                        errors = ?, status = ?
                    WHERE id = ?
                """, (duration, result.scanned, result.findings_created,
                      result.auto_fixed, result.errors, status, run_id))
            if log and self._has_column(cursor, 'repair_job_runs', 'log_json'):
                from utils.logging_config import redact
                cursor.execute("UPDATE repair_job_runs SET log_json = ? WHERE id = ?",
                               (json.dumps([redact(line) for line in log], ensure_ascii=False), run_id))
                cursor.execute("UPDATE repair_job_runs SET log_json = NULL WHERE job_id = ? AND log_json IS NOT NULL"
                               " AND id NOT IN (SELECT id FROM repair_job_runs WHERE job_id = ?"
                               " ORDER BY id DESC LIMIT ?)", (job_id, job_id, RUN_LOG_KEEP))
            # the table grew forever. keep each job's newest 100 runs and
            # every run from the last 30 days; the scheduler reads only the
            # latest run of a job, which is always kept
            cursor.execute("""
                DELETE FROM repair_job_runs
                WHERE job_id = ?
                  AND started_at < datetime('now', ?)
                  AND id NOT IN (
                    SELECT id FROM repair_job_runs WHERE job_id = ?
                    ORDER BY id DESC LIMIT ?)
            """, (job_id, f"-{RUN_HISTORY_DAYS} days", job_id, RUN_HISTORY_KEEP))
            conn.commit()
        except Exception as e:
            logger.debug("Error recording job finish: %s", e)
        finally:
            if conn:
                conn.close()

    def _heal_stuck_runs(self) -> int:
        """Close out runs left 'running' by a process that died mid-scan.

        Only one job runs at a time per worker and this fires before the loop
        starts, so anything still 'running' at boot belongs to a previous
        process. Left alone those rows keep ``finished_at`` NULL forever,
        which the scheduler reads as "never run" — the job then looks
        infinitely stale and jumps the queue on every single poll.
        """
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE repair_job_runs
                SET status = 'failed', finished_at = CURRENT_TIMESTAMP,
                    error_text = COALESCE(error_text,
                        'Interrupted — SoulSync stopped while this scan was running')
                WHERE status = 'running' AND finished_at IS NULL
            """)
            conn.commit()
            healed = cursor.rowcount or 0
            if healed:
                logger.info("Healed %d interrupted maintenance run(s)", healed)
            return healed
        except Exception as e:
            logger.debug("Error healing stuck runs: %s", e)
            return 0
        finally:
            if conn:
                conn.close()

    def _get_last_run(self, job_id: str) -> Optional[dict]:
        """Get the most recent run for a job."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, started_at, finished_at, duration_seconds,
                       items_scanned, findings_created, auto_fixed, errors, status
                FROM repair_job_runs
                WHERE job_id = ?
                ORDER BY started_at DESC
                LIMIT 1
            """, (job_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return {
                'id': row[0],
                'started_at': row[1],
                'finished_at': row[2],
                'duration_seconds': row[3],
                'items_scanned': row[4],
                'findings_created': row[5],
                'auto_fixed': row[6],
                'errors': row[7],
                'status': row[8],
            }
        except Exception:
            return None
        finally:
            if conn:
                conn.close()

    def get_history(self, job_id: str = None, limit: int = 50, offset: int = 0,
                    run_id: int = None) -> List[dict]:
        """Get job run history. ``run_id``: that one run, with its ``log``.

        `error_text` rides along: phase 1 started recording WHY a run failed
        and this reader never selected it, so the history could say 'failed'
        and nothing else — the one thing a failed run is worth opening for.
        Guarded, because a reader that raises here shows an empty history,
        which reads as "maintenance has never run".
        """
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            has_error_text = self._has_column(cursor, 'repair_job_runs', 'error_text')
            columns = ("id, job_id, started_at, finished_at, duration_seconds, "
                       "items_scanned, findings_created, auto_fixed, errors, status")
            columns += ", error_text" if has_error_text else ", NULL"
            columns += ", log_json" if run_id and self._has_column(cursor, 'repair_job_runs', 'log_json') else ", NULL"
            where = " AND ".join(f"{column} = ?" for column, value in (("job_id", job_id), ("id", run_id)) if value)
            cursor.execute(f"""
                SELECT {columns}
                FROM repair_job_runs
                {f'WHERE {where}' if where else ''}
                ORDER BY started_at DESC, id DESC
                LIMIT ? OFFSET ?
            """, (*(value for value in (job_id, run_id) if value), limit, offset))

            runs = []
            for row in cursor.fetchall():
                # Get display name for this job
                job = self._jobs.get(row[1])
                display_name = repair_i18n.job_name(row[1], job, fallback=row[1])
                runs.append({
                    'id': row[0],
                    'job_id': row[1],
                    'display_name': display_name,
                    'started_at': row[2],
                    'finished_at': row[3],
                    'duration_seconds': row[4],
                    'items_scanned': row[5],
                    'findings_created': row[6],
                    'auto_fixed': row[7],
                    'errors': row[8],
                    'status': row[9],
                    'error_text': row[10],
                    **({'log': json.loads(row[11])} if row[11] else {}),
                })
            return runs
        except Exception as e:
            logger.error("Error fetching job history: %s", e, exc_info=True)
            return []
        finally:
            if conn:
                conn.close()

    # ------------------------------------------------------------------
    # Batch scan support (post-download)
    # ------------------------------------------------------------------
    def register_folder(self, batch_id: str, folder_path: str):
        """Register an album folder for repair scanning when its batch completes."""
        if not folder_path:
            return
        with self._batch_folders_lock:
            self._batch_folders.setdefault(batch_id, set()).add(folder_path)

    def process_batch(self, batch_id: str):
        """A download batch is in the library: Track Number Repair checks the
        numbering of the albums its folders hold, as a scoped run by the job's
        own settings (a job switched off is not run, #1207). The job heals the
        catalogue and the files follow through Re-tag and Reorganize."""
        with self._batch_folders_lock:
            folders = self._batch_folders.pop(batch_id, set())
        if not folders:
            return
        paths = self._catalogue_files_under(folders)
        if not paths:
            return
        try:
            if self.run_job_now('track_number_repair', scope={'file_paths': paths},
                                respect_enabled=True, background=True):
                logger.info("[Repair] Batch %s: Track Number Repair requested for %d file(s)",
                            batch_id, len(paths))
        except Exception as e:  # noqa: BLE001 - the download stands; the next run catches up
            logger.error("[Repair] Batch %s not requested: %s", batch_id, e)

    def _catalogue_files_under(self, folders) -> list:
        """the library's active files inside ``folders``"""
        roots = [os.path.normpath(str(f)) for f in folders if f]
        conn = None
        try:
            conn = self.db._get_connection()
            out = []
            for root in roots:
                out.extend(str(r[0]) for r in conn.execute(
                    "SELECT path FROM lib2_track_files WHERE COALESCE(file_state,'active')='active'"
                    " AND (path LIKE ? OR path LIKE ?)",
                    (root.rstrip(os.sep) + os.sep + '%', root.replace('\\', '/').rstrip('/') + '/%')))
            return sorted(set(out))
        except Exception as e:  # noqa: BLE001
            logger.debug("batch folders not resolved: %s", e)
            return []
        finally:
            if conn is not None:
                conn.close()

    # ------------------------------------------------------------------
    # Path utilities
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_path(path_str: str) -> str:
        """Canonical absolute form of a configured folder (Docker mapping included).

        Roots are routinely configured relative ("./Transfer" is the shipped
        default). Returning them verbatim made every root comparison in the
        repair jobs a string compare between "./Transfer/…" and the realpath'd
        "/app/Transfer/…" of the very same file — which never matched.
        """
        from core.imports.paths import config_root_path

        return config_root_path(path_str) or path_str

    def _get_transfer_path_from_db(self) -> str:
        """Read transfer path directly from the database app_config."""
        conn = None
        try:
            conn = self.db._get_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM metadata WHERE key = 'app_config'")
            row = cursor.fetchone()
            if row and row[0]:
                config = json.loads(row[0])
                return config.get('soulseek', {}).get('transfer_path', './Transfer')
        except Exception as e:
            logger.error("Error reading transfer path from DB: %s", e)
        finally:
            if conn:
                conn.close()
        return './Transfer'
