"""Track redownload endpoint — lifted from web_server.py.

Body is byte-identical to the original. The ``spotify_client`` proxy
+ helper shims for the iTunes/Deezer registry clients let the body
resolve its original names; ``_resolve_library_file_path``,
``_attempt_download_with_candidates``, and ``missing_download_executor``
are injected via init() because they live in web_server.py.
"""
import logging
import time

from flask import jsonify, request

from core.runtime_state import (
    download_batches,
    download_tasks,
    tasks_lock,
)
from core.downloads.cancel import batch_is_running
from core.downloads.decisions import is_quality_override
from core.metadata.album_tracks import get_album_for_source
from core.metadata.registry import (
    get_deezer_client,
    get_itunes_client,
    get_spotify_client,
)
from database.music_database import get_database

logger = logging.getLogger(__name__)


def _browser_image_url(value) -> str:
    """a stored album image as the browser can load it"""
    if not value:
        return ''
    try:
        from core.metadata.artwork import normalize_image_url
        return normalize_image_url(value) or ''
    except Exception:  # noqa: BLE001
        return str(value)


def _album_data_from_source(full: dict, album_id: str, fallback_name: str) -> dict:
    """Build the redownload `album_data` from a primary-source get_album result (#915).

    Mirrors the Spotify branch's album_data shape so iTunes/Deezer redownloads carry the
    real release_date / album_type / total_tracks — instead of a lean {'name': ...} that
    drops the $year and forces a manual reorganize afterwards."""
    images = full.get('images') or []
    image_url = full.get('image_url') or ''
    if not image_url and images and isinstance(images[0], dict):
        image_url = images[0].get('url', '')
    return {
        'id': str(full.get('id') or album_id),
        'name': full.get('name') or fallback_name,
        'release_date': full.get('release_date', ''),
        'album_type': full.get('album_type', 'album'),
        'total_tracks': full.get('total_tracks', 0),
        'images': images,
        'image_url': image_url,
    }


def _get_itunes_client():
    """Mirror of web_server._get_itunes_client — delegates to registry."""
    return get_itunes_client()


def _get_deezer_client():
    """Mirror of web_server._get_deezer_client — delegates to registry."""
    return get_deezer_client()


class _SpotifyClientProxy:
    """Resolves the global Spotify client lazily through core.metadata.registry."""

    def __getattr__(self, name):
        client = get_spotify_client()
        if client is None:
            raise AttributeError(name)
        return getattr(client, name)

    def __bool__(self):
        return get_spotify_client() is not None


spotify_client = _SpotifyClientProxy()


# Injected at runtime via init().
_resolve_library_file_path = None
_attempt_download_with_candidates = None
missing_download_executor = None
download_monitor = None
_download_track_worker = None


def init(resolve_library_file_path_fn, attempt_download_with_candidates_fn, executor, monitor,
         download_track_worker_fn=None):
    """Bind shared helpers from web_server."""
    global _resolve_library_file_path, _attempt_download_with_candidates
    global missing_download_executor, download_monitor, _download_track_worker
    _download_track_worker = download_track_worker_fn
    _resolve_library_file_path = resolve_library_file_path_fn
    _attempt_download_with_candidates = attempt_download_with_candidates_fn
    missing_download_executor = executor
    download_monitor = monitor


def resolve_track_id(conn, track_id) -> int:
    """Resolve a redownload route track id to a ``lib2_tracks.id`` integer (#2461).

    Accepts a bare int / numeric string, a ``lib2:<id>`` subject id, or a
    provider track id (Spotify id, ``spotify:<id>``, or MusicBrainz id) when a
    caller or legacy finding hands in an external id instead of the catalogue id.
    """
    raw = str(track_id or '').strip()
    if raw.startswith('lib2:'):
        raw = raw.split(':', 1)[1].strip()
    if not raw:
        raise LookupError('Track not found')
    try:
        return int(raw)
    except ValueError:
        pass

    candidate = raw.split(':', 1)[1].strip() if raw.startswith('spotify:') else raw
    row = conn.execute(
        "SELECT id FROM lib2_tracks WHERE spotify_id = ? OR musicbrainz_id = ? LIMIT 1",
        (candidate, candidate),
    ).fetchone()
    if row:
        return int(row[0])

    # Fallback: check JSON external_ids (e.g. deezer/tidal/itunes/spotify) with exact match.
    from core.library2.provider_ids import parse_external_ids
    for ext_row in conn.execute(
        "SELECT id, external_ids FROM lib2_tracks WHERE external_ids LIKE ? LIMIT 25",
        (f'%{candidate}%',),
    ).fetchall():
        parsed = parse_external_ids(ext_row[1])
        if candidate in parsed.values():
            return int(ext_row[0])

    raise LookupError('Track not found')


def _had_before(conn, track_id: int) -> set:
    """the files this song was downloaded from, as the worker names what it
    has tried: another copy is none of them"""
    from core.library2.source_info import track_source_info
    return {f"{r['source_username']}_{r['source_filename']}" for r in track_source_info(conn, track_id)
            if r.get('source_username') and r.get('source_filename')}


def redownload_start(track_id):
    """Start downloading a specific track from a selected source to replace the current file.

    ``auto`` in the body instead of a candidate: the download worker looks for
    one itself, as it does for any download, and never takes a file this song
    already came from."""
    try:
        data = request.get_json()
        metadata = data.get('metadata', {})
        candidate = data.get('candidate', {})
        delete_old = data.get('delete_old_file', True)
        override_quality = is_quality_override(data.get('override'))
        auto = data.get('auto') is True

        if auto and not metadata.get('name'):
            return jsonify({"success": False, "error": "metadata with name required"}), 400
        if not auto and (not candidate.get('username') or not candidate.get('filename')):
            return jsonify({"success": False, "error": "candidate with username and filename required"}), 400

        # Get current track info for old file path
        # the copy in the library being worked in: the primary flag spans
        # every library, so unscoped this replaced another library's file
        # (review 5 W2-WB-1)
        from core.library2.sql_util import owner_clause
        database = get_database()
        conn = database._get_connection()
        try:
            track_id = resolve_track_id(conn, track_id)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT path AS file_path, owner_profile_id FROM lib2_track_files WHERE track_id=? "
                f"AND COALESCE(file_state,'active')='active'{owner_clause(column='owner_profile_id')} "
                "ORDER BY is_primary DESC, id LIMIT 1", (track_id,))
            row = cursor.fetchone()
            had_before = _had_before(conn, track_id) if auto else set()
        finally:
            conn.close()

        # the new file lands in the library the old one is in, whoever pressed
        # the button. without a stamp the worker (no request) filed it in the
        # shared library while the old file in the profile's was deleted
        from core.library_scope import BATCH_OWNER_KEY, owner_for_new_file
        from core.profile_context import get_current_profile_id
        requester = get_current_profile_id()
        try:
            library_owner = row['owner_profile_id'] if row is not None else owner_for_new_file(requester)
        except (KeyError, IndexError):
            library_owner = owner_for_new_file(requester)

        # the shared library's files are the admin's to change. your own
        # library's are yours
        if delete_old and row is not None and library_owner != requester:
            from core.profile_context import is_admin_request
            if not is_admin_request():
                return jsonify({"success": False, "error": "Only an admin can replace a song in the shared library"}), 403

        old_file_path = None
        old_stored_path = None
        if row and row['file_path'] and delete_old:
            old_file_path = _resolve_library_file_path(row['file_path'])
            # the row's own form (a media server's view on a mapped install):
            # what the catalogue retires it by
            old_stored_path = row['file_path']

        task_id = f"redownload_{track_id}_{int(time.time())}"
        batch_id = f"redownload_batch_{track_id}"

        # Fetch full track details from the metadata source for pipeline parity
        # This gives us track_number, disc_number, full album data
        meta_source = metadata.get('_source', '')
        meta_id = metadata.get('id', '')
        full_track_details = None
        full_album_data = None

        if meta_id:
            try:
                if meta_source == 'spotify' and spotify_client and spotify_client.is_authenticated():
                    full_track_details = spotify_client.get_track_details(meta_id)
                    if full_track_details and full_track_details.get('album', {}).get('id'):
                        full_album_data = spotify_client.get_album(full_track_details['album']['id'])
                elif meta_source == 'itunes':
                    _it = _get_itunes_client()
                    results = _it._lookup(id=meta_id, entity='song')
                    if results:
                        for r in results:
                            if r.get('wrapperType') == 'track':
                                full_track_details = r
                                break
                elif meta_source == 'deezer':
                    _dz = _get_deezer_client()
                    full_track_details = _dz._api_get(f'track/{meta_id}')
            except Exception as e:
                logger.debug(f"[Redownload] Could not fetch full track details: {e}")

        # Build track data with full metadata for pipeline parity
        track_number = None
        disc_number = 1
        album_data = {'name': metadata.get('album', '')}

        if full_track_details:
            if meta_source == 'spotify':
                track_number = full_track_details.get('track_number')
                disc_number = full_track_details.get('disc_number', 1)
                album_raw = full_track_details.get('album', {})
                if album_raw:
                    album_images = album_raw.get('images', [])
                    album_data = {
                        'id': album_raw.get('id', ''),
                        'name': album_raw.get('name', metadata.get('album', '')),
                        'release_date': album_raw.get('release_date', ''),
                        'album_type': album_raw.get('album_type', 'album'),
                        'total_tracks': album_raw.get('total_tracks', 0),
                        'images': album_images,
                        'image_url': album_images[0]['url'] if album_images else '',
                    }
            elif meta_source in ('itunes', 'deezer'):
                # #915: parity with the Spotify branch + Reorganize — pull the full album from
                # the primary source so album_data carries release_date/album_type/total_tracks
                # (was lean {'name': ...}, which dropped the $year on iTunes/Deezer redownloads).
                if meta_source == 'itunes':
                    track_number = full_track_details.get('trackNumber')
                    disc_number = full_track_details.get('discNumber', 1)
                    _alb_id = full_track_details.get('collectionId')
                else:
                    track_number = full_track_details.get('track_position')
                    disc_number = full_track_details.get('disk_number', 1)
                    _alb_id = (full_track_details.get('album') or {}).get('id')
                if _alb_id:
                    try:
                        _full_album = get_album_for_source(meta_source, str(_alb_id))
                    except Exception as _alb_err:  # noqa: BLE001 — never let metadata break redownload
                        logger.debug("[Redownload] %s album fetch failed: %s", meta_source, _alb_err)
                        _full_album = None
                    if isinstance(_full_album, dict):
                        album_data = _album_data_from_source(_full_album, str(_alb_id), metadata.get('album', ''))

        track_data = {
            'id': meta_id,
            'name': metadata.get('name', ''),
            'artists': [{'name': metadata.get('artist', '')}],
            'album': album_data,
            'duration_ms': metadata.get('duration_ms', 0),
            'track_number': track_number,
            'disc_number': disc_number,
            '_is_explicit_album_download': bool(full_album_data or (album_data.get('id'))),
            # #1810: tells the library writer which row this file replaces,
            # so a new filename repoints that row instead of adding a second
            '_redownload_library_track_id': track_id,
            # and the Library v2 autolink files it on that exact catalogue track
            'lib2_entity': {'track_id': track_id},
        }
        if auto:
            # judged by the song's own quality profile, not the app's
            from core.quality.selection import profile_id_for_library_track
            track_data['quality_profile_id'] = profile_id_for_library_track(database, track_id)

        # Build explicit context if we have full album data
        if full_album_data or album_data.get('id'):
            track_data['_explicit_album_context'] = full_album_data if isinstance(full_album_data, dict) else album_data
            track_data['_explicit_artist_context'] = {'name': metadata.get('artist', ''), 'id': '', 'genres': []}

        # Create batch
        with tasks_lock:
            # one at a time: a second would take over the first one's batch
            if batch_is_running(download_batches.get(batch_id)):
                return jsonify({"success": False, "error": "This song is already being replaced. "
                                "Cancel that in Downloads to pick another."}), 409
            download_batches[batch_id] = {
                'queue': [task_id],
                'queue_index': 1,  # Already past the first (only) item
                'active_count': 1,  # One worker is about to start
                'max_concurrent': 1,
                'playlist_id': f'redownload_{track_id}',
                'playlist_name': f"Redownload: {metadata.get('artist', '')} - {metadata.get('name', '')}",
                'phase': 'downloading',
                'total_tracks': 1,
                'completed_count': 0,
                'failed_count': 0,
                'cancelled_tracks': set(),
                'permanently_failed_tracks': [],
                'force_download': True,
                # the new file goes where the old one is. without this the
                # import kept the old one and threw the download away
                'force_replace': bool(delete_old),
                # another batch's copy of this song is the one being replaced
                'force_download_all': auto,
                # the library still has the song when nothing else turns up
                'requeue_failed_to_wishlist': not auto,
                'auto_initiated': False,
                'profile_id': requester,
                BATCH_OWNER_KEY: library_owner,
            }

            download_tasks[task_id] = {
                'status': 'queued',
                'track_info': track_data,
                'playlist_id': f'redownload_{track_id}',
                'batch_id': batch_id,
                'track_index': 0,
                'download_id': None,
                'username': None,
                'filename': None,
                'retry_count': 0,
                'cached_candidates': [],
                'used_sources': had_before,
                'status_change_time': time.time(),
                'metadata_enhanced': False,
                # nobody picked it: it's checked, and tried again, like any other
                '_user_manual_pick': not auto,
                '_override_quality': override_quality,
                'error_message': None,
                '_redownload_context': {
                    'library_track_id': track_id,
                    'old_file_path': old_file_path,
                    'old_stored_path': old_stored_path,
                    'delete_old_file': delete_old,
                },
            }

        # Build a TrackResult-like candidate and submit to download
        def _run_redownload():
            try:
                from core.download_plugins.types import TrackResult
                from core.itunes_client import Track as MetaTrack
                tr = TrackResult(
                    username=candidate['username'],
                    filename=candidate['filename'],
                    size=candidate.get('size', 0),
                    bitrate=candidate.get('bitrate', 0),
                    duration=candidate.get('duration', 0),
                    quality=candidate.get('quality', ''),
                    free_upload_slots=candidate.get('free_upload_slots', 0),
                    upload_speed=candidate.get('upload_speed', 0),
                    queue_length=candidate.get('queue_length', 0),
                )
                tr.artist = metadata.get('artist', '')
                tr.title = metadata.get('name', '')
                tr.album = metadata.get('album', '')
                tr.confidence = candidate.get('confidence', 1.0)

                # Build a proper Track object (not a dict) — _attempt_download_with_candidates
                # accesses track.artists, track.album etc. as attributes
                artist_name = metadata.get('artist', '')
                track_obj = MetaTrack(
                    id=metadata.get('id', ''),
                    name=metadata.get('name', ''),
                    artists=[artist_name] if artist_name else ['Unknown'],
                    album=metadata.get('album', ''),
                    duration_ms=metadata.get('duration_ms', 0),
                    popularity=0,
                )

                _attempt_download_with_candidates(task_id, [tr], track_obj, batch_id)
            except Exception as e:
                logger.error(f"Redownload failed: {e}", exc_info=True)
                with tasks_lock:
                    if task_id in download_tasks:
                        download_tasks[task_id]['status'] = 'failed'
                        download_tasks[task_id]['error_message'] = str(e)

        # Register before dispatch: fast streaming downloads can finish immediately.
        # The monitor owns completion/import and failure cleanup for this batch.
        download_monitor.start_monitoring(batch_id)
        if auto:
            missing_download_executor.submit(_download_track_worker, task_id, batch_id)
        else:
            missing_download_executor.submit(_run_redownload)

        return jsonify({
            "success": True,
            "task_id": task_id,
            "batch_id": batch_id,
            "message": "Redownload started",
        })
    except LookupError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except Exception as e:
        logger.error(f"Error starting redownload: {e}", exc_info=True)
        return jsonify({"success": False, "error": str(e)}), 500


def search_metadata(track_id) -> dict:
    """The redownload modal's first step: the catalogue's idea of the track and
    what each metadata source offers for it. Tools findings, Operations and
    the album upgrade open this modal, so it must answer for Library v2 ids."""
    import os
    import re

    from core.library2.provider_ids import parse_external_ids
    from core.metadata.multi_source_search import TrackQuery, search_all_sources

    conn = get_database()._get_connection()
    try:
        resolved_id = resolve_track_id(conn, track_id)
        row = conn.execute("""
            SELECT t.id, t.title, t.duration, t.spotify_id, t.external_ids,
                   al.title AS album_title, al.image_url AS thumb_url,
                   COALESCE((SELECT ar2.name FROM lib2_track_artists ta
                               JOIN lib2_artists ar2 ON ar2.id = ta.artist_id
                              WHERE ta.track_id = t.id
                              ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END, ta.position
                              LIMIT 1), ar.name) AS artist_name,
                   f.path AS file_path, f.bitrate
              FROM lib2_tracks t
              JOIN lib2_albums al ON al.id = t.album_id
              LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
              LEFT JOIN lib2_track_files f ON f.track_id = t.id AND f.is_primary = 1
                   AND COALESCE(f.file_state, 'active') <> 'deleted'
             WHERE t.id = ?""", (resolved_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise LookupError('Track not found')

    title, artist = row['title'] or '', row['artist_name'] or ''
    clean_title = re.sub(r'\s*[\(\[](single version|album version|remaster|deluxe|bonus|explicit|clean|radio edit)[\)\]]',
                         '', title, flags=re.IGNORECASE).strip()
    deezer_id = parse_external_ids(row['external_ids']).get('deezer')
    ext = os.path.splitext(row['file_path'] or '')[1].lstrip('.').upper()
    sources = [('spotify', spotify_client)] if spotify_client and spotify_client.is_authenticated() else []
    for name, getter in (('itunes', _get_itunes_client), ('deezer', _get_deezer_client)):
        try:
            sources.append((name, getter()))
        except Exception as e:  # noqa: BLE001 - an unavailable source is skipped
            logger.debug("%s client not available for redownload search: %s", name, e)
    result = search_all_sources(
        TrackQuery(title=title, artist=artist, album=row['album_title'] or '',
                   duration_ms=row['duration'] or 0, spotify_track_id=row['spotify_id'],
                   deezer_id=deezer_id),
        sources, clean_title=clean_title)
    return {
        'current_track': {
            'id': row['id'], 'title': title, 'artist': artist, 'album': row['album_title'],
            'duration_ms': row['duration'] or 0, 'file_path': row['file_path'] or '',
            'format': ext if ext in ('FLAC', 'MP3', 'OPUS', 'OGG', 'M4A', 'WAV') else '',
            'bitrate': row['bitrate'] or 0, 'spotify_track_id': row['spotify_id'],
            # G10-6: an album carried over from 3.6.1 keeps plex/jellyfin's
            # relative path, a broken image in the modal; 3.6.1 resolved it
            'deezer_id': deezer_id, 'thumb_url': _browser_image_url(row['thumb_url']),
        },
        'metadata_results': result.metadata_results,
        'best_match': result.best_match,
    }
