"""the {variables} a note can use, and what each one means.

one catalogue for music, audiobooks and video: the builder's variable help
reads it (/api/automations/blocks and /api/video/automations/blocks both
carry it), and tests/test_notify_variables.py fails when a trigger names a
variable that isn't in here.

also the lookups that fill the download and import variables: the file's
path and folder, whose download it was, and its ids (MusicBrainz and the
library's own lib2 ids).
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("notify.variables")

# every run has these
BASE_VARIABLES = ('time', 'name', 'run_count', 'status', 'profile', 'profile_id')

CATALOGUE: Dict[str, str] = {
    # every run
    'time': 'When it ran, server time',
    'name': "The automation's name",
    'run_count': 'How many times it has run',
    'status': 'How the run went: completed, error, skipped',
    'profile': 'Whose event it was (the profile name)',
    'profile_id': 'Whose event it was (the profile id)',
    'notify': 'How the notes of this run went, when one did not go out',
    # music: what and where
    'artist': 'Artist name',
    'title': 'Track, release or item title',
    'album': 'Album name',
    'album_name': 'Album name',
    'quality': 'Quality, e.g. FLAC 16/44.1 or 1080p',
    'path': 'Where it landed: the file, or the folder for an album import',
    'album_path': 'The album folder it landed in',
    'folder_name': 'The folder being imported',
    'playlist_name': 'Playlist name',
    'source': 'Where it came from (service, client or list)',
    'reason': 'Why, in words',
    'error': 'The error, in words',
    'detail': 'More about what happened',
    'confidence': 'How sure the match was',
    # music: ids
    'lib2_track_id': "The track's id in your library",
    'lib2_album_id': "The album's id in your library",
    'lib2_artist_id': "The artist's id in your library",
    'lib2_file_id': "The file's id in your library",
    'musicbrainz_track_id': 'MusicBrainz recording id',
    'musicbrainz_album_id': 'MusicBrainz release id',
    'musicbrainz_artist_id': 'MusicBrainz artist id',
    'isrc': 'ISRC of the track',
    'artist_id': 'Artist id',
    # counts
    'track_count': 'How many tracks',
    'total_tracks': 'Tracks in total',
    'completed_tracks': 'Tracks that finished',
    'failed_tracks': 'Tracks that failed',
    'matched_tracks': 'Tracks matched',
    'synced_tracks': 'Tracks synced',
    'old_count': 'Tracks before',
    'new_count': 'Tracks after',
    'added': 'How many were added',
    'removed': 'How many were removed',
    'discovered_count': 'Tracks identified',
    'failed_count': 'Tracks not identified',
    'skipped_count': 'Tracks skipped',
    'new_tracks': 'How many new tracks were found',
    'added_to_wishlist': 'How many of them went on the wishlist (the rest were on it already, or the artist is follow only)',
    'releases': 'The new releases, comma separated',
    'tracks': 'The new tracks, comma separated',
    'releases_typed': 'The new releases with what each one is: Homecoming (Single), Kintsugi (Album)',
    'release_type': 'What it is: Album, EP or Single; Movie, Episode, Season, Show or Video',
    'image_url': "The cover or poster's address (Discord shows the picture, Telegram can send it as a photo)",
    'tracks_processed': 'Tracks processed',
    'tracks_found': 'Tracks found',
    'tracks_failed': 'Tracks that failed',
    'artists_scanned': 'Artists checked',
    'new_tracks_found': 'New tracks found',
    'tracks_added': 'Tracks added',
    'total_artists': 'Artists in the library',
    'total_albums': 'Albums in the library',
    'total_scanned': 'Files checked',
    'quality_met': 'Files that meet your quality',
    'low_quality': 'Files below your quality',
    'files_scanned': 'Files checked',
    'duplicates_found': 'Duplicates found',
    'space_freed': 'Space freed',
    'server_type': 'The media server',
    'server': 'The media server',
    'count': 'How many',
    'completed': 'How many finished',
    'checked': 'How many were checked',
    'found': 'How many were found',
    'grabbed': 'How many were grabbed',
    'errors': 'How many errors',
    'freed': 'How many were freed',
    'unstuck': 'How many stuck ones were cleared',
    'already_owned': 'How many you already had',
    'skipped': 'How many were skipped',
    'adopted': 'Files taken into the library',
    'updated': 'How many were updated',
    'moved': 'How many were moved',
    'duration': 'How long it took',
    'wishlisted': 'How many were wishlisted',
    'synced': 'How many were synced',
    'applied': 'How many were applied',
    'scanned': 'How many were checked',
    'findings_created': 'New findings',
    'run_status': 'How the job ended',
    # people, requests, issues
    'user': 'The account',
    'tier': 'The account tier',
    'requester': 'Who asked for it',
    'reporter': 'Who reported it',
    'kind': 'What it is: movie, show, album, track, book',
    'side': 'Music, video or books',
    'issue_id': 'The issue number',
    'category': 'The issue category',
    'entity_type': 'What the issue is about',
    'body': 'The comment',
    'query': 'What was asked for',
    'request_id': 'The request id',
    'role': 'Their role (author, narrator)',
    'titles': 'The titles, comma separated',
    'author': 'Author',
    'authors': 'How many authors',
    'series': 'Series',
    'asin': 'Audible ASIN',
    'protocol': 'How it downloads: torrent, usenet',
    'release_title': 'The release name as the indexer had it',
    # jobs, signals, accounts
    'job_id': 'The job',
    'job_name': 'The job name',
    'finding_type': 'What kind of finding',
    'severity': 'How bad it is',
    'signal_name': 'The signal',
    'was_out_minutes': 'How long it was logged out',
    # video
    'year': 'Year',
    'season': 'Season number',
    'episode': 'Episode number',
    'channel': 'YouTube channel',
    'dest_path': 'Where the file landed',
    'media_type': 'Movies, shows or both',
    'mode': 'How it ran',
    # games
    'system': 'The game system, e.g. psx, snes, n64',
    'filename': 'The file name it was filed under',
    'verified': 'How many files matched the catalog and were filed',
    'unverified': "How many files didn't match the catalog (left where they were)",
    'fulfilled': 'How many wished-for games were already owned',
    'not_found': 'How many found nothing this time',
    'watches_checked': 'How many watchlist rules were checked',
    'matches_found': 'How many games matched them',
    'wishlisted_new': 'How many of those were added to the wishlist',
    'backed_up': 'How many save files were backed up',
}


def catalogue_for(names) -> Dict[str, str]:
    """the descriptions for a list of variable names, in that order"""
    return {n: CATALOGUE.get(n, '') for n in names}


# ── filling them in ──────────────────────────────────────────────────────────

def path_vars(path: Any) -> Dict[str, str]:
    """path and album_path (its folder) for a file that landed."""
    p = str(path or '').strip()
    if not p:
        return {}
    return {'path': p, 'album_path': os.path.dirname(p)}


def library_vars_for_path(path: Any, connect: Optional[Callable[[], Any]] = None) -> Dict[str, str]:
    """the library ids and MusicBrainz ids of the file at ``path``: one
    indexed lookup (lib2_track_files.path). empty when the file isn't in the
    library yet, never raises."""
    p = str(path or '').strip()
    if not p:
        return {}
    conn = None
    try:
        if connect is None:
            from database.music_database import get_database
            conn = get_database()._get_connection()
        else:
            conn = connect()
        row = conn.execute(
            """SELECT f.id, t.id, t.musicbrainz_id, t.isrc, al.id, al.musicbrainz_id,
                      ar.id, ar.musicbrainz_id
               FROM lib2_track_files f
               JOIN lib2_tracks t ON t.id = f.track_id
               JOIN lib2_albums al ON al.id = t.album_id
               LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
               WHERE f.path = ? AND COALESCE(f.file_state, 'active') = 'active'
               LIMIT 1""", (p,)).fetchone()
    except Exception as e:  # noqa: BLE001 - ids are extra, the note still goes
        logger.debug("library ids for %s: %s", p, e)
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("library ids close: %s", e)
    if not row:
        return {}
    keys = ('lib2_file_id', 'lib2_track_id', 'musicbrainz_track_id', 'isrc', 'lib2_album_id',
            'musicbrainz_album_id', 'lib2_artist_id', 'musicbrainz_artist_id')
    return {k: str(v) for k, v in zip(keys, tuple(row), strict=True) if v not in (None, '')}


# a first scan of an artist can find hundreds: a note names a few
_NAMED = 10


def _names(values) -> str:
    seen = list(dict.fromkeys(v for v in (str(x or '').strip() for x in values) if v))
    more = len(seen) - _NAMED
    return ', '.join(seen[:_NAMED]) + (f' and {more} more' if more > 0 else '')


_MUSIC_TYPES = {'album': 'Album', 'ep': 'EP', 'single': 'Single', 'compilation': 'Compilation'}


def new_release_vars(found) -> Dict[str, str]:
    """what a watched artist's scan found ({track, album, type, image_url}
    each): the releases, what they are, the tracks and the first cover there is"""
    rows = [f for f in (found or []) if isinstance(f, dict)]
    covers = (str(f.get('image_url') or '') for f in rows)
    said = [(str(f.get('album') or '').strip(), _MUSIC_TYPES.get(str(f.get('type') or '').lower(), ''))
            for f in rows]
    return {'releases': _names(f.get('album') for f in rows),
            'releases_typed': _names(f'{name} ({kind})' if name and kind else name for name, kind in said),
            'release_type': _names(kind for _name, kind in said),
            'tracks': _names(f.get('track') for f in rows),
            'image_url': next((c for c in covers if c.startswith(('http://', 'https://'))), '')}


def import_vars(final_paths) -> Dict[str, str]:
    """where an imported album landed, for the import events: path and
    album_path (the album's folder, above any disc folders) and the album's
    library and MusicBrainz ids, read off one of its files."""
    paths = [str(p) for p in (final_paths or []) if p]
    if not paths:
        return {}
    dirs = sorted({os.path.dirname(p) for p in paths})
    if len(dirs) == 1:
        folder = dirs[0]
    else:
        # disc folders: the album is the folder above them
        try:
            folder = os.path.commonpath(dirs)
        except ValueError:      # different drives
            folder = dirs[0]
    out = {'path': folder, 'album_path': folder}
    ids = library_vars_for_path(paths[0])
    out.update({k: v for k, v in ids.items() if 'album' in k or 'artist' in k})
    return out


def profile_vars(db: Any, profile_id: Any) -> Dict[str, str]:
    """profile (the name) and profile_id. one id only: an event that covers
    several people names nobody here."""
    if isinstance(profile_id, (list, tuple)):
        if len(profile_id) != 1:
            return {}
        profile_id = profile_id[0]
    try:
        pid = int(profile_id)
    except (TypeError, ValueError):
        return {}
    out = {'profile_id': str(pid)}
    try:
        prof = db.get_profile(pid) if db is not None else None
        if prof and prof.get('name'):
            out['profile'] = str(prof['name'])
    except Exception as e:  # noqa: BLE001 - the id alone still helps
        logger.debug("profile name for %s: %s", pid, e)
    return out


__all__ = ['BASE_VARIABLES', 'CATALOGUE', 'catalogue_for', 'import_vars',
           'library_vars_for_path', 'path_vars', 'profile_vars']
