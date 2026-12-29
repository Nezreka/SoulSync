"""Persistent blocklist of downloads that failed import terminally.

This is NOT the user's download blocklist (files they flagged as bad matches)
and NOT the quarantine (files parked for review): when a download burns
through every quarantine retry and the import gives up for good, the file's
fingerprint lands here for 90 days so the next search doesn't pick the same
poisoned file again.

Fingerprint: SHA1 of ``service | normalized artist | normalized title |
size``. Soulseek peers all collapse to the service ``soulseek`` — a username
is a peer, not a source.

Everything fails open: a blocklist read or write must never sink a download
or an import.
"""

from __future__ import annotations

import hashlib
import itertools
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("downloads.failed_blocklist")

EXPIRY_DAYS = 90
MAX_ENTRIES = 5000

# Usernames that ARE the service; anything else on a download is a peer.
_SERVICE_USERNAMES = frozenset({
    'youtube', 'tidal', 'qobuz', 'hifi', 'deezer_dl', 'lidarr',
    'soundcloud', 'amazon', 'torrent', 'usenet', 'friend', 'plugin',
})
# these hand over a whole release. one song of it that failed says nothing
# about the others, so it goes by the song that was wanted, not by the release
_RELEASE_SERVICES = frozenset({'torrent', 'usenet', 'lidarr'})

try:  # pragma: no cover - import-time fallback only
    from core.text.normalize import normalize_for_comparison
    from core.text.normalize import normalize_key as _normalize_key
except Exception:  # noqa: BLE001
    normalize_for_comparison = str.casefold

    def _normalize_key(text: Any) -> str:
        return str(text or '').strip().casefold()


def normalize_service(service: Any) -> str:
    """Soulseek peers collapse to ``soulseek``; service names pass through."""
    svc = str(service or '').strip().casefold()
    if not svc:
        return ''
    if 'soulseek' in svc or svc in ('slskd', 'slsk'):
        return 'soulseek'
    return svc


def service_for_username(username: Any) -> str:
    """The blocklist service for a download's username: a service username
    stays itself, a peer collapses to ``soulseek``."""
    name = str(username or '').strip().casefold()
    if name in _SERVICE_USERNAMES:
        return name
    return 'soulseek' if name else ''


def fingerprint(service: Any, artist: Any, title: Any, size: Any = 0) -> str:
    """SHA1 over service + normalized artist/title + size bytes."""
    try:
        size_n = int(size or 0)
    except (TypeError, ValueError):
        size_n = 0
    basis = '\x1f'.join((normalize_service(service), _normalize_key(artist),
                          _normalize_key(title), str(size_n)))
    return hashlib.sha1(basis.encode('utf-8')).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(dt: datetime) -> str:
    return dt.strftime('%Y-%m-%d %H:%M:%S')


# ---- storage ------------------------------------------------------------------

def record(database, *, service: Any = '', artist: Any = '', title: Any = '',
           size: Any = 0, reason: str = '') -> bool:
    """Block a fingerprint for EXPIRY_DAYS. Re-recording refreshes the
    expiry. Oldest rows past MAX_ENTRIES are dropped. Fail-open."""
    fp = fingerprint(service, artist, title, size)
    try:
        size_n = int(size or 0)
    except (TypeError, ValueError):
        size_n = 0
    try:
        return bool(database.record_failed_download(
            fp, normalize_service(service), str(artist or '')[:300],
            str(title or '')[:300], size_n, str(reason or '')[:200],
            _stamp(_now() + timedelta(days=EXPIRY_DAYS)), MAX_ENTRIES))
    except Exception as exc:  # noqa: BLE001 - the blocklist never sinks a write
        logger.debug("failed-blocklist record failed: %s", exc)
        return False


def is_blocked(database, *, service: Any = '', artist: Any = '',
               title: Any = '', size: Any = 0) -> bool:
    """Is this fingerprint currently blocked? Fail-open: False on any error."""
    fp = fingerprint(service, artist, title, size)
    try:
        return bool(database.is_download_blocked(fp, _stamp(_now())))
    except Exception as exc:  # noqa: BLE001 - an unreadable blocklist blocks nothing
        logger.debug("failed-blocklist check failed: %s", exc)
        return False


def list_entries(database, limit: int = 200) -> List[Dict[str, Any]]:
    """Newest first, for the API. Fail-open: []."""
    try:
        return database.list_failed_downloads(limit)
    except Exception as exc:  # noqa: BLE001
        logger.debug("failed-blocklist list failed: %s", exc)
        return []


def remove(database, fingerprint_value: str) -> bool:
    """Unblock one fingerprint. Fail-open: False on any error."""
    try:
        return bool(database.remove_failed_download(fingerprint_value))
    except Exception as exc:  # noqa: BLE001
        logger.debug("failed-blocklist remove failed: %s", exc)
        return False


def clear_expired(database) -> int:
    """Delete expired rows. Fail-open: 0 on any error."""
    try:
        return int(database.clear_expired_failed_downloads(_stamp(_now())))
    except Exception as exc:  # noqa: BLE001
        logger.debug("failed-blocklist expiry sweep failed: %s", exc)
        return 0


# ---- call sites -----------------------------------------------------------------

def _file_title(title: Any, size: Any, filename: Any) -> str:
    """The title a file is blocked under. A store's row has no size, so its own
    id of the track goes along: without it one bad file would block the song on
    that service altogether."""
    file_id, mark, _name = str(filename or '').partition('||')
    return f"{title or ''} [{file_id}]" if mark and file_id and not size else str(title or '')


def _candidate_identity(candidate: Any, source_name: str = '') -> Dict[str, Any]:
    service = service_for_username(getattr(candidate, 'username', '') or '')
    if not service and source_name:
        service = normalize_service(source_name)
    size = getattr(candidate, 'size', 0) or 0
    return {'service': service or 'soulseek',
            'artist': getattr(candidate, 'artist', '') or '',
            'title': _file_title(getattr(candidate, 'title', ''), size, getattr(candidate, 'filename', '')),
            'size': size}


def is_candidate_blocked(database, candidate: Any, source_name: str = '') -> bool:
    """Would the candidate worker skip this candidate? Fail-open: False."""
    try:
        return is_blocked(database, **_candidate_identity(candidate, source_name))
    except Exception as exc:  # noqa: BLE001
        logger.debug("failed-blocklist candidate check failed: %s", exc)
        return False


def unblock_candidate(database, candidate: Any) -> bool:
    """The user picked this very file by hand: take its block off."""
    return remove(database, fingerprint(**_candidate_identity(candidate)))


def _names(text: str, wanted: str) -> bool:
    """``wanted`` (a normalized key) stands in ``text`` as whole words: "one"
    is in "01 - One.flac", not in "Bones". how they're spaced and dotted
    doesn't count, "dont" is in "Don't Stop"."""
    words = re.findall(r"[a-z0-9]+", normalize_for_comparison(text))
    edges = {0, *itertools.accumulate(len(w) for w in words)}
    line = "".join(words)
    at = line.find(wanted)
    while at >= 0:
        if at in edges and at + len(wanted) in edges:
            return True
        at = line.find(wanted, at + 1)
    return False


def unblock_song(database, artist: Any, title: Any) -> int:
    """The user asked for this song again: take the blocks off its files."""
    return unblock_songs(database, [(artist, title)])


def unblock_songs(database, songs: Iterable[Tuple[Any, Any]]) -> int:
    """``unblock_song`` for several (artist, title) at once, the list read once.
    An entry goes by the file's own names, so it is a song's when its title
    holds the song's and the artist is in there too, or isn't known."""
    asked = [(_normalize_key(str(title or '')), _normalize_key(str(artist or ''))) for artist, title in songs]
    asked = [(wanted, by) for wanted, by in asked if wanted]
    if not asked:
        return 0
    cleared = 0
    try:
        for entry in database.list_failed_download_names():
            name, credit = _normalize_key(entry['title'] or ''), _normalize_key(entry['artist'] or '')
            if any(wanted in name and (by in credit + name or credit in by) and _names(entry['title'], wanted)
                   for wanted, by in asked):
                cleared += remove(database, entry['fingerprint'])
    except Exception as exc:  # noqa: BLE001 - a block left behind is no reason to fail the retry
        logger.debug("failed-blocklist unblock failed: %s", exc)
    return cleared


def first_artist_name(track: Dict[str, Any]) -> str:
    """A task's or a wish's first artist: ``artists`` (names or ``{'name': ..}``),
    else ``artist``."""
    artists = track.get('artists') or track.get('artist') or ''
    first = artists[0] if isinstance(artists, (list, tuple)) else artists
    return str((first.get('name') if isinstance(first, dict) else first) or '')


def record_task_giveup(database, task: Dict[str, Any], reason: str = '') -> bool:
    """Fingerprint a download task's file at a terminal import give-up — the
    file burned every quarantine retry. Uses the picked candidate's own names
    and advertised size, which is what the worker-side check reproduces for
    future candidates (they come from the file, so they are often not the wanted
    track's); the wanted track's where the task kept none. Fail-open."""
    try:
        track = task.get('track_info') or {}
        picked = task.get('picked_candidate') or {}
        service = service_for_username(task.get('username'))
        if service not in _RELEASE_SERVICES and (picked.get('artist') or picked.get('title')):
            artist, title = picked.get('artist') or '', picked.get('title') or ''
        else:
            artist = first_artist_name(track) or task.get('artist') or ''
            title = (track.get('name') or track.get('track') or track.get('title')
                     or task.get('track') or task.get('title') or '')
        if not str(artist or '').strip() and not str(title or '').strip():
            return False
        size = picked.get('size') or task.get('size') or 0
        return record(database, service=service or 'soulseek', artist=artist,
                      title=_file_title(title, size, task.get('filename')), size=size, reason=reason)
    except Exception as exc:  # noqa: BLE001
        logger.debug("failed-blocklist give-up record failed: %s", exc)
        return False


def entry_fingerprint(entry: Optional[Dict[str, Any]]) -> str:
    """Recompute a listed entry's fingerprint (for tests)."""
    entry = entry or {}
    return fingerprint(entry.get('service'), entry.get('artist'),
                       entry.get('title'), entry.get('size_bytes'))


# ---- HTTP payloads -------------------------------------------------------------

def list_route(database, limit: int = 200) -> tuple:
    """Data for GET /api/downloads/failed-blocklist. Never raises."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 200
    try:
        return {'entries': list_entries(database, limit=limit)}, 200
    except Exception as exc:  # noqa: BLE001 - fail open
        return {'message': str(exc)}, 500


def delete_route(database, fingerprint_value) -> tuple:
    """Data for DELETE /api/downloads/failed-blocklist. Never raises."""
    if not fingerprint_value:
        return {'message': "Missing 'fingerprint' in body."}, 400
    try:
        if remove(database, fingerprint_value):
            return {'message': 'Entry removed.'}, 200
        return {'message': 'No blocklist entry with that fingerprint.'}, 404
    except Exception as exc:  # noqa: BLE001 - fail open
        return {'message': str(exc)}, 500
