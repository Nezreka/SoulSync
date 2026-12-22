"""delete a playlist and the files it downloaded with it.

which files a playlist brought in, what keeps one, and how one goes are the
Expired Download Cleaner's (core/repair_jobs/expired_download_cleaner.py):
this only asks it about playlists that are leaving, adds the checks a person
at a dialog needs, and never deletes anything by itself.

two steps, so what goes is what was shown: :func:`preview` counts and hands
out a token for exactly those downloads, :func:`start` looks again and takes
the ones that are still fine to go. a song the server can't be sure about
stays. the files move to the deleted files folder, like any delete of a file
in the library.
"""

from __future__ import annotations

import os
import secrets
import threading
import time
from collections import OrderedDict
from datetime import timedelta
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set

from core.library.expired_cleanup import normalize_track_key, parse_ts
from core.library.path_resolver import resolve_library_file_path
from core.playlists.user_playlists import track_key
from core.repair_jobs.base import JobContext
from core.repair_jobs.expired_download_cleaner import (
    ExpiredDownloadCleanerJob,
    delete_origin_download,
)
from utils.logging_config import get_logger

logger = get_logger("playlists.delete_files")

# why a file stays, the first that applies
REASONS = ('other_playlist', 'liked', 'library', 'busy', 'unsure', 'likes_unknown')

TOKEN_TTL = 1800.0
_TOKENS_KEPT = 40
# how long a request waits for the media server's likes, and for the files
LIKES_WAIT = 8.0
FILES_WAIT = 20.0
_LIKES_RETRY = 60.0

_lock = threading.Lock()
_tokens: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_likes: Dict[str, Any] = {'thread': None, 'tried': None}


class DeleteFilesError(Exception):
    """the message is for the person"""


def _fold(name: Any) -> str:
    return str(name or '').strip().casefold()


def _chunks(items: Sequence[Any], size: int = 400) -> Iterable[Sequence[Any]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _job(db, config_manager):
    job = ExpiredDownloadCleanerJob()
    context = JobContext(db=db, transfer_folder='', config_manager=config_manager)
    # the job may be told to ignore likes; a playlist's delete never is
    settings = {**job._get_settings(context), 'use_curation_signals': True}
    return job, context, settings


# ── likes on the media server ────────────────────────────────────────────

def likes_state(db, config_manager, client_of: Optional[Callable[[str], Any]] = None,
                wait: float = LIKES_WAIT) -> str:
    """'ready', 'checking' (ask again) or 'unknown' (the server can't say).

    the sweep that reads likes only runs for people who use the cleaner, so it
    runs here when somebody opens the dialog and what's stored is too old."""
    job, context, settings = _job(db, config_manager)
    if not job._curation_lookup(context, settings)[1]:
        return 'ready'
    if client_of is None:
        return 'unknown'
    with _lock:
        thread = _likes['thread']
        if thread is None or not thread.is_alive():
            tried = _likes['tried']
            if tried is not None and time.monotonic() - tried < _LIKES_RETRY:
                return 'unknown'
            thread = threading.Thread(target=_read_likes, args=(db, config_manager, client_of),
                                      name='playlist-delete-likes', daemon=True)
            _likes['thread'] = thread
            thread.start()
    thread.join(wait)
    if thread.is_alive():
        return 'checking'
    return 'unknown' if job._curation_lookup(context, settings)[1] else 'ready'


def _read_likes(db, config_manager, client_of) -> None:
    try:
        from core.library.curation_sync import navidrome_user_credentials, sync_curation_signals
        server = config_manager.get_active_media_server() if config_manager else None
        clients = {server: client_of(server)} if server else {}
        users = {'navidrome': navidrome_user_credentials(db)} if server == 'navidrome' else {}
        sync_curation_signals(db, clients, user_credentials=users)
    except Exception as e:  # noqa: BLE001 - unread likes keep every file
        logger.warning("likes not read before a playlist delete: %s", e)
    finally:
        _likes['tried'] = time.monotonic()


# ── what a playlist's downloads are ──────────────────────────────────────

def names_of(db, config_manager, playlists: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """{case-folded name: when a playlist here started using it}: a download
    records the name the sync ran under. read while the playlists exist."""
    synced = {}
    try:
        from core.playlists.sync_names import all_sync_names
        server = config_manager.get_active_media_server() if config_manager else None
        synced = all_sync_names(db, server) or {}
    except Exception as e:  # noqa: BLE001 - its other names still count
        logger.debug("sync names unavailable: %s", e)
    out: Dict[str, Any] = {}
    for p in playlists:
        since = parse_ts(p.get('mirrored_at'))
        for name in (p.get('name'), p.get('custom_name'), synced.get(p.get('id'))):
            key = _fold(name)
            if key:
                known = out.get(key, since)
                out[key] = min(known, since) if known and since else None
    return out


def _busy(db, candidates: Sequence[Dict[str, Any]]) -> Callable[[Dict[str, Any]], bool]:
    """is something still getting this song, or waiting to?"""
    from core.downloads.cancel import FAILED_STATUSES, FINISHED_STATUSES
    from core.downloads.track_hint import _artist_name
    from core.runtime_state import download_tasks, tasks_lock
    with tasks_lock:
        running = [dict(t.get('track_info') or {}) for t in download_tasks.values()
                   if isinstance(t, dict) and isinstance(t.get('track_info') or {}, dict)
                   and t.get('status') not in FINISHED_STATUSES | FAILED_STATUSES]
    keys, ids = set(), set()
    for info in running:
        artists = info.get('artists') or [info.get('artist') or info.get('artist_name')]
        artists = artists if isinstance(artists, list) else [artists]
        title = info.get('name') or info.get('track_name') or info.get('title')
        keys.update(normalize_track_key(_artist_name(a), title) for a in artists)
        ids.add(str(info.get('id') or ''))
    ids |= db.get_wishlisted_ids([c['source_track_id'] for c in candidates if c.get('source_track_id')])
    keys.discard('')
    ids.discard('')
    return lambda c: bool(ids & {str(c.get('source_track_id') or '')} or keys & c['_keys'])


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _library_facts(db, candidates: List[Dict[str, Any]], min_rating: float) -> None:
    """what the library itself knows about each file: the songs on it, whether
    somebody liked or picked them here, and whether it also came in another way"""
    paths = sorted({c['file_path'] for c in candidates if c.get('file_path')})
    ids = [int(c['id']) for c in candidates]
    files: Dict[str, List[Any]] = {}
    history: Dict[str, List[Any]] = {}
    more: Dict[int, Any] = {}
    with db._get_connection() as conn:
        for chunk in _chunks(paths):
            marks = ','.join('?' * len(chunk))
            for r in conn.execute(
                    "SELECT f.path, f.size, t.id, t.title, COALESCE(t.track_artist, ar.name), ar.name, t.album_id "
                    "FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id "
                    "LEFT JOIN lib2_albums al ON al.id = t.album_id "
                    "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                    f"WHERE f.path IN ({marks}) AND COALESCE(f.file_state, 'active') <> 'deleted'", chunk):
                files.setdefault(r[0], []).append(r)
            for r in conn.execute(
                    f"SELECT file_path, id, origin, origin_context FROM library_history WHERE file_path IN ({marks}) "
                    "AND event_type IN ('download', 'import')", chunk):
                history.setdefault(r[0], []).append(r)
        for chunk in _chunks(ids):
            for r in conn.execute(
                    "SELECT id, source_track_title, source_artist FROM library_history "
                    f"WHERE id IN ({','.join('?' * len(chunk))})", chunk):
                more[int(r[0])] = r
        tracks = {int(r[2]) for rows in files.values() for r in rows}
        albums = {int(r[6]) for rows in files.values() for r in rows if r[6] is not None}
        loved_tracks, loved_albums = _loved(conn, min_rating)
        picked: Set[int] = set()
        for chunk in _chunks(sorted(albums)):
            picked |= {int(r[0]) for r in conn.execute(
                "SELECT entity_id FROM lib2_monitor_rules WHERE entity_type = 'album' AND monitored = 1 "
                f"AND provenance = 'user_explicit' AND entity_id IN ({','.join('?' * len(chunk))})", chunk)}
        loved_tracks &= tracks
        for c in candidates:
            rows = files.get(c.get('file_path') or '', [])
            extra = more.get(int(c['id']))
            called = [(c.get('artist_name'), c.get('title'))]
            if extra:
                called.append((extra[2], extra[1]))
            for r in rows:
                called += [(r[4], r[3]), (r[5], r[3])]
            c['_keys'] = {normalize_track_key(a, t) for a, t in called if a and t} - {''}
            c['_loose'] = {track_key({'track_name': t, 'artist_name': a}) for a, t in called if a and t}
            c['_size'] = next((int(r[1]) for r in rows if r[1]), 0)
            c['_in_library'] = bool(rows)
            c['_liked'] = any(int(r[2]) in loved_tracks or r[6] in loved_albums for r in rows)
            c['_picked'] = any(r[6] in picked for r in rows)
            c['_history'] = history.get(c.get('file_path') or '', [])
            # the same song, brought in some other way: this may be the better
            # copy that took its place
            c['_own'] = any(conn.execute(
                "SELECT 1 FROM library_history WHERE title = ? COLLATE NOCASE AND artist_name = ? COLLATE NOCASE "
                "AND event_type IN ('download', 'import') AND COALESCE(origin, '') <> 'playlist' LIMIT 1",
                (t, a)).fetchone() for a, t in called[:1] if a and t)


def _loved(conn, min_rating: float):
    """(songs, albums) anybody starred or rated well in the player or a music app"""
    tracks: Set[int] = set()
    albums: Set[int] = set()
    if _has_table(conn, 'subsonic_stars'):
        for kind, item in conn.execute("SELECT kind, item_id FROM subsonic_stars WHERE kind IN ('tr', 'al')"):
            (tracks if kind == 'tr' else albums).add(int(item))
    if _has_table(conn, 'subsonic_ratings'):
        halves = "rating10" in {r[1] for r in conn.execute("PRAGMA table_info(subsonic_ratings)")}
        value = "COALESCE(rating10, rating * 2)" if halves else "rating * 2"
        for kind, item in conn.execute(
                f"SELECT kind, item_id FROM subsonic_ratings WHERE {value} >= ?", (min_rating * 2,)):
            if kind in ('song', 'album'):
                (tracks if kind == 'song' else albums).add(int(item))
    return tracks, albums


def _held_elsewhere(db, leaving: FrozenSet[int]):
    """(songs, names) of every other playlist of everybody. a song by the loose
    key the playlists themselves use to say 'already in here'"""
    with db._get_connection() as conn:
        songs = {track_key({'track_name': r[1], 'artist_name': r[2]}) for r in conn.execute(
            "SELECT playlist_id, track_name, artist_name FROM mirrored_playlist_tracks") if r[0] not in leaving}
        names = {_fold(n) for r in conn.execute("SELECT id, name, custom_name FROM mirrored_playlists")
                 if r[0] not in leaving for n in r[1:]}
    return songs, names


def _gather(db, config_manager, leaving: FrozenSet[int], names: Dict[str, Any]) -> List[Dict[str, Any]]:
    """the playlists' downloads, each with '_why' it stays (None: it can go)"""
    if not names:
        return []
    candidates = [c for c in (db.get_origin_cleanup_candidates(contexts=set(names)) or [])
                  if (c.get('origin') or '').strip().lower() == 'playlist' and c.get('file_path')]
    if not candidates:
        return []
    job, context, settings = _job(db, config_manager)
    membership, watched = job._protection_facts(context, leaving=leaving)
    _keys, stale = job._annotate(context, settings, candidates, membership, watched,
                                 record_exits=False, leaving_names=frozenset(names))
    try:
        min_rating = float(settings.get('curation_min_rating', 3))
    except (TypeError, ValueError):
        min_rating = 3.0
    _library_facts(db, candidates, min_rating)
    elsewhere, taken_names = _held_elsewhere(db, leaving)
    busy = _busy(db, candidates)
    ours = {int(c['id']) for c in candidates}
    for c in candidates:
        ctx = _fold(c.get('origin_context'))
        created, since = parse_ts(c.get('created_at')), names.get(ctx)
        if c.get('kept_elsewhere') or c['_loose'] & elsewhere:
            why = 'other_playlist'
        elif c['_liked'] or (c.get('curated') and not stale):
            why = 'liked'
        elif c['_picked'] or c['_own'] or any(int(h[1]) not in ours for h in c['_history']):
            why = 'library'
        elif busy(c):
            why = 'busy'
        # another playlist goes by that name, it was here before this playlist
        # was, or before the library was last rebuilt, or a name nobody gave a
        # playlist: it may not be this one's
        elif (ctx in membership or ctx in taken_names or c.get('protected') or c.get('grandfathered') or not c['_keys']
              or created is None or since is None or created < since - timedelta(hours=1)):
            why = 'unsure'
        elif stale:
            why = 'likes_unknown'
        else:
            why = None
        c['_why'] = why
    return candidates


def _plan(db, config_manager, leaving: FrozenSet[int], names: Dict[str, Any],
          only: Optional[FrozenSet[int]] = None) -> Dict[str, Any]:
    """{files: [{path, size, entries}], kept: {reason: n}}: one item a file,
    and only files that are really there"""
    from core.library2.file_delete import fuzzy_resolved_path_is_deletable
    by_path: Dict[str, List[Dict[str, Any]]] = {}
    for c in _gather(db, config_manager, leaving, names):
        by_path.setdefault(c['file_path'], []).append(c)
    files, kept = [], {}
    for raw, entries in by_path.items():
        whys = [c['_why'] for c in entries if c['_why']]
        if not whys and only is not None and not all(int(c['id']) in only for c in entries):
            continue  # not among the ones the person was shown
        path = resolve_library_file_path(raw, config_manager=config_manager)
        if not path or not os.path.isfile(path):
            continue
        why = min(whys, key=REASONS.index) if whys else None
        if why is None and not fuzzy_resolved_path_is_deletable(raw, path, config_manager):
            why = 'unsure'
        if why:
            kept[why] = kept.get(why, 0) + 1
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            size = entries[0]['_size']
        files.append({'path': path, 'size': size, 'entries': entries})
    return {'files': files, 'kept': kept}


def _ids(files: Iterable[Dict[str, Any]]) -> FrozenSet[int]:
    return frozenset(int(e['id']) for f in files for e in f['entries'])


# ── the dialog, then the delete ──────────────────────────────────────────

def preview(db, config_manager, playlists: Sequence[Dict[str, Any]], *, profile_id: int,
            client_of: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    """what would go with these playlists: {songs, bytes, kept, reasons,
    checking, token}. read-only. checking: likes are being read, ask again."""
    leaving = frozenset(int(p['id']) for p in playlists)
    names = names_of(db, config_manager, playlists)
    out = {'songs': 0, 'bytes': 0, 'kept': 0, 'reasons': {}, 'checking': False, 'token': None}
    if not names or not _any_downloads(db, names):
        return out
    if likes_state(db, config_manager, client_of) == 'checking':
        return {**out, 'checking': True}
    plan = _plan(db, config_manager, leaving, names)
    out.update(songs=len(plan['files']), bytes=sum(f['size'] for f in plan['files']),
               kept=sum(plan['kept'].values()), reasons=plan['kept'])
    if plan['files']:
        out['token'] = token = secrets.token_urlsafe(12)
        with _lock:
            _tokens[token] = {'at': time.monotonic(), 'profile_id': int(profile_id), 'leaving': leaving,
                              'ids': _ids(plan['files'])}
            while len(_tokens) > _TOKENS_KEPT:
                _tokens.popitem(last=False)
    return out


def _any_downloads(db, names: Dict[str, Any]) -> bool:
    """most playlists never downloaded a thing: don't ask the media server"""
    with db._get_connection() as conn:
        return any(_fold(r[0]) in names for r in conn.execute(
            "SELECT DISTINCT origin_context FROM library_history WHERE origin = 'playlist'"))


def claim(token: Any, playlist_ids: Iterable[int], *, profile_id: int) -> FrozenSet[int]:
    """the downloads this token was shown for, once. raises when it's too old
    or for other playlists, before anything is deleted."""
    with _lock:
        held = _tokens.get(str(token or ''))
        if (not held or held['profile_id'] != int(profile_id)
                or time.monotonic() - held['at'] > TOKEN_TTL
                or held['leaving'] != frozenset(int(i) for i in playlist_ids)):
            raise DeleteFilesError("The list of files is out of date. Close this and try again.")
        del _tokens[str(token)]
        return held['ids']


def start(db, config_manager, playlists: Sequence[Dict[str, Any]], names: Dict[str, Any],
          ids: FrozenSet[int], *, transfer_folder: str, wait: float = FILES_WAIT) -> Dict[str, Any]:
    """take the files of playlists that are gone now. looks again first, so a
    song liked or added somewhere since stays. a big one goes on by itself:
    {deleted, bytes, failed, running}, and the activity feed says how it went."""
    label = _label(playlists)
    result = {'deleted': 0, 'bytes': 0, 'failed': 0, 'running': True}

    def run():
        try:
            leaving = frozenset(int(p['id']) for p in playlists)
            for f in _plan(db, config_manager, leaving, names, only=ids)['files']:
                if _take(db, config_manager, f, transfer_folder):
                    result['deleted'] += 1
                    result['bytes'] += f['size']
                else:
                    result['failed'] += 1
        except Exception:
            logger.exception("deleting the files of %s failed", label)
            result['failed'] = result['failed'] or 1
        finally:
            result['running'] = False
            _tell(label, result, show_toast=not _in_time.is_set())

    _in_time = threading.Event()
    _in_time.set()
    thread = threading.Thread(target=run, name='playlist-delete-files', daemon=True)
    thread.start()
    thread.join(wait)
    if thread.is_alive():
        # nobody is waiting for the answer anymore, so the feed gives it
        _in_time.clear()
    return dict(result)


def _take(db, config_manager, item: Dict[str, Any], transfer_folder: str) -> bool:
    from core.library.deleted_quarantine import quarantine_mover
    from core.library2.file_delete import _clean_after_delete, _library_roots
    move = quarantine_mover(transfer_folder, 'playlist_delete')
    first, *others = item['entries']
    done = delete_origin_download(db, first, config_manager, unlink=move)
    if not done['file_deleted']:
        logger.warning("kept %s: %s", item['path'], done.get('error') or 'not there anymore')
        return False
    if others:
        db.delete_library_history_rows([int(o['id']) for o in others])
    _clean_after_delete(item['path'], move, _library_roots(config_manager))
    return True


def _label(playlists: Sequence[Dict[str, Any]]) -> str:
    if len(playlists) == 1:
        p = playlists[0]
        return str(p.get('custom_name') or p.get('name') or 'a playlist')
    return f"{len(playlists)} playlists"


def _tell(label: str, result: Dict[str, Any], show_toast: bool) -> None:
    from core.runtime_state import add_activity_item
    songs = f"{result['deleted']} song{'' if result['deleted'] == 1 else 's'}"
    text = f"Deleted {songs} with {label}"
    if result['failed']:
        text += f", {result['failed']} couldn't be deleted"
    add_activity_item("", "Playlist files deleted", text, show_toast=show_toast)


def _reset_for_tests() -> None:
    with _lock:
        _tokens.clear()
        _likes.update(thread=None, tried=None)
