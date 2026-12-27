"""HD artist artwork for the media server: a square photo and a wide background.

Plex shows an artist with a square photo (its "thumb") and, behind the page in
Plexamp and the web app, a wide background (its "art"). Jellyfin has the same
pair as Primary and Backdrop. Spotify only has a 640px square, and nothing
SoulSync pushed ever filled the background (#1957).

Sources, best first, each tied to the artist by an id so a namesake's face
never lands on the wrong page:

- fanart.tv, by MusicBrainz id: 1000px photos and 1920x1080 backgrounds made
  for exactly this (the source Kodi and Lidarr use). Needs a free key.
- TheAudioDB, by MusicBrainz id (by name only when the name is an exact match):
  photos, fanart and wide thumbs.
- Deezer, by the Deezer id enrichment stored: a 1000px photo.

Each picture is checked after download: a photo must be near square, a
background must be landscape, and both must be big enough to be an upgrade.
"""

from __future__ import annotations

import io
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from utils.logging_config import get_logger

logger = get_logger("metadata.artist_artwork")

FANART_URL = "https://webservice.fanart.tv/v3/music/{mbid}"
DEEZER_ARTIST = "https://api.deezer.com/artist/{id}"
DEEZER_ARTIST_SEARCH = "https://api.deezer.com/search/artist"
DEEZER_ARTIST_ALBUMS = "https://api.deezer.com/artist/{id}/albums"

MIN_PHOTO_PX = 500
MIN_BACKGROUND_WIDTH = 1000
TIMEOUT = 15


def fanart_api_key() -> str:
    """the music side's fanart.tv key, else the one the video side already has."""
    try:
        from core.settings import config_manager
        key = str(config_manager.get('fanart.api_key', '') or '').strip()
        if key:
            return key
    except Exception as e:  # noqa: BLE001 - fall back to the video side's key
        logger.debug("fanart.tv key unreadable from config: %s", e)
    try:
        from api.video import get_video_db
        return str(get_video_db().get_setting('fanart_api_key') or '').strip()
    except Exception:  # noqa: BLE001 - no video side, no key
        return ''


def _by_likes(images: Any) -> List[str]:
    rows = [i for i in images or [] if isinstance(i, dict) and i.get('url')]
    rows.sort(key=lambda i: -int(i.get('likes') or 0))
    return [str(i['url']) for i in rows]


def fanart_images(mbid: str, api_key: str) -> Dict[str, List[str]]:
    """{'photos': [...], 'backgrounds': [...]} from fanart.tv, most liked first."""
    if not mbid or not api_key:
        return {'photos': [], 'backgrounds': []}
    try:
        from core.outage import call as outage_call
        response = outage_call('fanart', requests.get, FANART_URL.format(mbid=mbid),
                               params={'api_key': api_key}, timeout=TIMEOUT)
        if response.status_code == 404:
            return {'photos': [], 'backgrounds': []}
        response.raise_for_status()
        data = response.json() or {}
    except Exception as e:  # noqa: BLE001 - one source down leaves the others
        logger.debug("fanart.tv lookup failed for %s: %s", mbid, e)
        return {'photos': [], 'backgrounds': []}
    return {'photos': _by_likes(data.get('artistthumb')),
            'backgrounds': _by_likes(data.get('artistbackground'))}


def _norm(name: Any) -> str:
    return ''.join(ch for ch in str(name or '').casefold() if ch.isalnum())


def audiodb_images(name: str, mbid: str) -> Dict[str, List[str]]:
    """photos and backgrounds from TheAudioDB, tied to the artist by its
    MusicBrainz id. a name search alone isn't enough: the first artist with the
    same name (two bands called Bush, a Kiss tribute) put a stranger's photo on
    the artist. it only counts when it carries this same MusicBrainz id."""
    data = None
    if not mbid:
        return {'photos': [], 'backgrounds': []}
    try:
        from core.audiodb_client import AudioDBClient
        client = AudioDBClient()
        data = client.lookup_artist_by_mbid(mbid)
        if not data and name:
            found = client.search_artist(name)
            if found and _norm(found.get('strArtist')) == _norm(name) and \
                    found.get('strMusicBrainzID') == mbid:
                data = found
    except Exception as e:  # noqa: BLE001
        logger.debug("TheAudioDB lookup failed for %r: %s", name, e)
    if not data:
        return {'photos': [], 'backgrounds': []}
    photos = [data.get('strArtistThumb')]
    backgrounds = [data.get('strArtistFanart'), data.get('strArtistFanart2'),
                   data.get('strArtistFanart3'), data.get('strArtistWideThumb')]
    return {'photos': [u for u in photos if u], 'backgrounds': [u for u in backgrounds if u]}


def deezer_placeholder(url: str) -> bool:
    """deezer's stand-in for "no photo": the empty-hash path, or an ordinary
    looking picture id whose url answers 302 to the empty-hash image (#2888).
    one HEAD, no redirect followed. unknown (no network) is not a placeholder:
    the photo stays a candidate, as before."""
    from core.metadata.artwork import is_placeholder_image_url
    text = str(url or '')
    if not text or '/artist//' in text or is_placeholder_image_url(text):
        return True
    return deezer_redirect_placeholder(text) is True


def deezer_redirect_placeholder(url: str) -> Optional[bool]:
    """True when a deezer picture url redirects to the empty-hash stand-in,
    False when it doesn't (or isn't deezer's), None when it couldn't be
    asked: a caller that remembers the answer keeps only the first two."""
    from core.metadata.artwork import is_placeholder_image_url
    text = str(url or '')
    if 'dzcdn.net' not in text and 'deezer.com' not in text:
        return False
    try:
        response = requests.head(text, allow_redirects=False, timeout=TIMEOUT)
    except Exception as e:  # noqa: BLE001 - unknown, not "no"
        logger.debug("Deezer picture check failed for %s: %s", text, e)
        return None
    return (300 <= response.status_code < 400
            and is_placeholder_image_url(response.headers.get('Location') or ''))


_scan_api = ContextVar("artist_scan_api", default=None)


@contextmanager
def artist_scan():
    """One Deezer pool per repair pass. Only the fixed API endpoints use it.

    Reuse successful searches and album lists, never a final choice across
    different album evidence. Failed requests leave no cache entry.
    """
    from core import deezer_throttle, outage
    from core.api_call_tracker import api_call_tracker

    with requests.Session() as session:
        @lru_cache(maxsize=128)
        def lookup(url, params):
            if not outage.blocked("deezer"):
                deezer_throttle.wait_for_slot()
                api_call_tracker.record_call("deezer")
            session.cookies.clear()
            response = outage.call("deezer", session.get, url, params=dict(params), timeout=TIMEOUT)
            if response.status_code == 429:
                deezer_throttle.note_quota_exceeded(response.headers.get("Retry-After"))
            response.raise_for_status()
            data = response.json()
            if deezer_throttle.is_quota_error(data):
                deezer_throttle.note_quota_exceeded()
            if not isinstance(data, dict) or data.get("error"):
                raise ValueError("Deezer did not return a result")
            if params:
                items = data.get("data")
                field = "name" if url == DEEZER_ARTIST_SEARCH else "title"
                if not isinstance(items, list) or any(
                        not isinstance(i, dict) or not isinstance(i.get(field), str)
                        or (field == "name" and not i.get("id")) for i in items):
                    raise ValueError("Invalid Deezer result list")
            return data

        token = _scan_api.set(lookup)
        try:
            yield
        finally:
            _scan_api.reset(token)
            lookup.cache_clear()


def _deezer_api(url, **params):
    lookup = _scan_api.get()
    if lookup is None:
        kwargs = {"params": params} if params else {}
        response = requests.get(url, timeout=TIMEOUT, **kwargs)
        response.raise_for_status()
        return response.json() or {}
    try:
        return lookup(url, tuple(params.items()))
    except Exception:
        # Includes 200 error payloads, throttled and malformed responses.
        from core.lookup_failures import report_lookup_failure
        report_lookup_failure()
        raise


def deezer_photo(deezer_id: str) -> List[str]:
    if not deezer_id:
        return []
    try:
        data = _deezer_api(DEEZER_ARTIST.format(id=deezer_id))
    except Exception as e:  # noqa: BLE001
        logger.debug("Deezer artist lookup failed for %s: %s", deezer_id, e)
        return []
    url = data.get('picture_xl') or data.get('picture_big')
    return [url] if url and not deezer_placeholder(url) else []


def _deezer_artist_albums(deezer_id: Any) -> List[str]:
    try:
        data = _deezer_api(DEEZER_ARTIST_ALBUMS.format(id=deezer_id), limit=50)
        return [str(a.get('title') or '') for a in (data.get('data') or []) if isinstance(a, dict)]
    except Exception:  # noqa: BLE001
        return []


def deezer_photo_by_name(name: str, *, expected_albums: Sequence[str] = ()) -> List[str]:
    """Fetch a verified Deezer artist photo by name for artists without an MBID (Phase 12).

    Verification rules so a namesake stranger's photo never lands on the artist:
    - Exact normalized name match (``_norm(hit['name']) == _norm(name)``).
    - If multiple distinct Deezer artists share that exact name, require at least
      one album title in ``expected_albums`` to match the candidate's discography.
    - Reject placeholder URLs (empty hash ``'/artist//'``).
    """
    target = _norm(name)
    if not target:
        return []
    try:
        data = _deezer_api(DEEZER_ARTIST_SEARCH, q=name, limit=10)
    except Exception as e:  # noqa: BLE001
        logger.debug("Deezer artist name search failed for %r: %s", name, e)
        return []

    exact_hits = [
        item for item in (data.get('data') or [])
        if isinstance(item, dict) and _norm(item.get('name')) == target
    ]
    if not exact_hits:
        return []

    expected_norm = {_norm(a) for a in (expected_albums or ()) if _norm(a)}
    chosen = None
    if len(exact_hits) == 1 and not expected_norm:
        chosen = exact_hits[0]
    elif expected_norm:
        for hit in exact_hits:
            hit_albums = {_norm(t) for t in _deezer_artist_albums(hit.get('id')) if _norm(t)}
            if hit_albums & expected_norm:
                chosen = hit
                break
        if chosen is None and len(exact_hits) == 1:
            # Single exact-name artist on Deezer; if album list lookup returned empty,
            # don't guess when expected_albums was explicitly supplied.
            chosen = None
    if not chosen:
        return []

    url = chosen.get('picture_xl') or chosen.get('picture_big')
    return [url] if url and not deezer_placeholder(url) else []


def candidates(name: str, *, mbid: str = '', deezer_id: str = '',
               fallback_photo: str = '',
               allow_name_lookup: bool = False,
               expected_albums: Sequence[str] = ()) -> Dict[str, List[Tuple[str, str]]]:
    """every photo and background worth trying, best first, as (url, source)."""
    photos: List[Tuple[str, str]] = []
    backgrounds: List[Tuple[str, str]] = []
    fan = fanart_images(mbid, fanart_api_key())
    photos += [(u, 'fanart.tv') for u in fan['photos']]
    backgrounds += [(u, 'fanart.tv') for u in fan['backgrounds']]
    adb = audiodb_images(name, mbid)
    photos += [(u, 'TheAudioDB') for u in adb['photos']]
    backgrounds += [(u, 'TheAudioDB') for u in adb['backgrounds']]
    photos += [(u, 'Deezer') for u in deezer_photo(deezer_id)]
    if allow_name_lookup and not mbid and not deezer_id and name:
        photos += [(u, 'Deezer') for u in deezer_photo_by_name(name, expected_albums=expected_albums)]
    if fallback_photo:
        photos.append((fallback_photo, 'Spotify'))
    return {'photos': photos, 'backgrounds': backgrounds}


def _size(data: bytes) -> Optional[Tuple[int, int]]:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:  # noqa: BLE001 - not an image
        return None


def fits_photo(data: bytes) -> bool:
    size = _size(data)
    if not size:
        return False
    w, h = size
    return min(w, h) >= MIN_PHOTO_PX and 0.75 <= w / h <= 1.34


def fits_background(data: bytes) -> bool:
    size = _size(data)
    if not size:
        return False
    w, h = size
    return w >= MIN_BACKGROUND_WIDTH and w >= 1.3 * h


def as_jpeg(data: bytes) -> bytes:
    """JPEG for the media server (fanart.tv serves some as PNG)."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            if image.format == 'JPEG':
                return data
            out = io.BytesIO()
            image.convert('RGB').save(out, format='JPEG', quality=92)
            return out.getvalue()
    except Exception:  # noqa: BLE001
        return data


def first_that_fits(options: List[Tuple[str, str]], check) -> Optional[Tuple[bytes, str]]:
    """download the options in order and return the first that passes ``check``
    as (jpeg bytes, source)."""
    for url, source in options:
        try:
            response = requests.get(url, timeout=TIMEOUT)
            response.raise_for_status()
        except Exception as e:  # noqa: BLE001 - try the next one
            logger.debug("artwork download failed (%s): %s", url, e)
            continue
        if check(response.content):
            return as_jpeg(response.content), source
    return None


# Radiohead: always on fanart.tv, so a failure means the key, not the artist
_CHECK_MBID = "a74b1b7f-71a5-4011-9441-d0b5e4122711"


def check_fanart_key(api_key: str) -> Tuple[bool, str]:
    """(ok, message) for Settings' Test Connection."""
    api_key = str(api_key or '').strip()
    if not api_key:
        return False, "Add a fanart.tv API key (free at fanart.tv)."
    try:
        response = requests.get(FANART_URL.format(mbid=_CHECK_MBID), params={'api_key': api_key},
                                timeout=TIMEOUT)
    except Exception as e:  # noqa: BLE001
        return False, f"Couldn't reach fanart.tv: {e}"
    if response.status_code in (401, 403):
        return False, "fanart.tv refused that key."
    if not response.ok:
        return False, f"fanart.tv answered {response.status_code}."
    return True, "Connected to fanart.tv!"


__all__ = ["check_fanart_key", "candidates", "fanart_api_key", "first_that_fits", "fits_background", "fits_photo"]
