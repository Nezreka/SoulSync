"""
HiFi API Client — Alternative lossless download source via public hifi-api instances.

Provides Tidal-sourced FLAC downloads (16-bit and 24-bit) through the open hifi-api
project. No authentication required from the client — the API instances handle
Tidal credentials internally.

Interface follows the same patterns as TidalDownloadClient for drop-in compatibility
with the existing download infrastructure (TrackResult, DownloadStatus, etc).

Supports:
- Track search by title, artist, album
- Album lookup by ID
- Artist lookup by ID
- HLS manifest-based downloads via /trackManifests/ endpoint
- Quality selection: HIRES_LOSSLESS, LOSSLESS, HIGH, LOW
- Multiple API instance failover
- FFmpeg demuxing for FLAC extraction from MP4 containers
"""

import os
import re
import uuid
import time
import shutil
import json
import base64
import subprocess
import threading
from typing import List, Optional, Dict, Any, Tuple
from pathlib import Path
from urllib.parse import urljoin

import requests as http_requests

from utils.logging_config import get_logger
from core.settings import config_manager
from core.async_utils import run_blocking
from core.download_plugins.types import TrackResult, AlbumResult, DownloadStatus
from core.quality.source_map import quality_from_tidal_tier, quality_tier_for_source

logger = get_logger("hifi_client")

# A media playlist whose total runtime is below this fraction of the track's
# real duration is a preview (some Monochrome instances only have 30s Tidal
# DOWNLOAD access — a 220s track comes back as ~30s of segments + ENDLIST).
_PREVIEW_DURATION_RATIO = 0.85
_EXTINF_RE = re.compile(r'#EXTINF:\s*([0-9.]+)')


def hls_total_seconds(playlist_text: str) -> float:
    """Sum the ``#EXTINF`` segment durations in an HLS media playlist."""
    return sum(float(x) for x in _EXTINF_RE.findall(playlist_text or ''))


def is_preview_playlist(playlist_s: float, track_s: float,
                        ratio: float = _PREVIEW_DURATION_RATIO) -> bool:
    """True when the playlist runtime is far shorter than the track's real
    duration (a preview). Returns False when either duration is unknown, so a
    missing reference never false-positives — the post-download audio guard is
    the safety net.
    """
    if not playlist_s or not track_s or track_s <= 0:
        return False
    return playlist_s < track_s * ratio


# HLS quality presets mapping to /trackManifests/ format parameters
HLS_QUALITY_MAP = {
    'hires': {
        'formats': ['FLAC_HIRES'],
        'manifest_type': 'HLS',
        'extension': 'flac',
        'label': 'FLAC 24-bit/96kHz',
        'bitrate': 9216,
        'codec': 'flac',
    },
    'lossless': {
        'formats': ['FLAC'],
        'manifest_type': 'HLS',
        'extension': 'flac',
        'label': 'FLAC 16-bit/44.1kHz',
        'bitrate': 1411,
        'codec': 'flac',
    },
    'high': {
        'formats': ['AACLC'],
        'manifest_type': 'HLS',
        'extension': 'm4a',
        'label': 'AAC 320kbps',
        'bitrate': 320,
        'codec': 'aac',
    },
    'low': {
        'formats': ['HEAACV1'],
        'manifest_type': 'HLS',
        'extension': 'm4a',
        'label': 'AAC 96kbps',
        'bitrate': 96,
        'codec': 'aac',
    },
}

HLS_MAP_TAG_RE = re.compile(r'#EXT-X-MAP:.*URI="([^"]+)"')

TRACK_ENDPOINT_QUALITY_MAP = {
    'hires': 'HI_RES_LOSSLESS',
    'lossless': 'LOSSLESS',
    'high': 'HIGH',
    'low': 'LOW',
}

# Default public hifi-api instances (ordered by preference)
DEFAULT_INSTANCES = [
    'https://triton.squid.wtf',
    'https://hifi-one.spotisaver.net',
    'https://hifi-two.spotisaver.net',
    'https://hund.qqdl.site',
    'https://katze.qqdl.site',
    'https://arran.monochrome.tf',
    'https://us-west.monochrome.tf',  # community-confirmed working (Sokhi)
]

# The default instances as they shipped BEFORE the auto-push mechanism below.
# Used as the one-time baseline for the "already offered" set so existing
# installs don't get pre-existing defaults they'd deliberately removed
# resurrected — only genuinely NEW defaults are pushed.
LEGACY_DEFAULTS = [
    'https://triton.squid.wtf',
    'https://hifi-one.spotisaver.net',
    'https://hifi-two.spotisaver.net',
    'https://hund.qqdl.site',
    'https://katze.qqdl.site',
    'https://arran.monochrome.tf',
]


def compute_new_default_pushes(all_defaults, offered, legacy_baseline, existing):
    """Decide which default instances to auto-add to an EXISTING install.

    A new working instance added to ``DEFAULT_INSTANCES`` should reach everyone,
    not just fresh installs / people who click "Restore Defaults" — but we must
    NOT re-add defaults a user deliberately removed.

    The ``offered`` set records every default ever presented to this install.
    First run (``offered is None``) baselines to ``legacy_baseline`` (the defaults
    that shipped before tracking), so those are treated as already-offered. Any
    default NOT in the offered set is genuinely new → added once (unless already
    present) and recorded.

    Pure: returns ``(urls_to_add, new_offered_list)``. The caller does the I/O.
    """
    def _n(u):
        return (u or '').rstrip('/')
    base = list(legacy_baseline) if offered is None else list(offered)
    offered_set = {_n(u) for u in base}
    existing_set = {_n(u) for u in (existing or [])}
    to_add, new_offered = [], list(base)
    for u in all_defaults:
        if _n(u) in offered_set:
            continue
        offered_set.add(_n(u))
        new_offered.append(u)
        if _n(u) not in existing_set:
            to_add.append(u)
    return to_add, new_offered


_EXTINF_RE = re.compile(r'#EXTINF:\s*([0-9]+(?:\.[0-9]+)?)')


def sum_hls_segment_seconds(playlist_text: str) -> float:
    """Total audio seconds an HLS media playlist actually provides — the sum of its
    ``#EXTINF`` segment durations. This is the authoritative "how much audio is really
    here" signal: a PREVIEW manifest serves only ~30s of segments even though the track
    is full-length, so summing EXTINF catches it before we waste the download. Returns
    0.0 when the playlist has no EXTINF lines (master playlists, legacy manifests) — the
    caller treats 0 as 'unknown', never as 'preview'."""
    total = 0.0
    for m in _EXTINF_RE.finditer(playlist_text or ''):
        try:
            total += float(m.group(1))
        except (TypeError, ValueError):
            continue
    return total


def is_short_audio(actual_seconds: float, expected_seconds: float, threshold: float = 0.8) -> bool:
    """True when ``actual`` is meaningfully shorter than ``expected`` — i.e. a preview
    clip or a truncated/corrupt download. Conservative: returns False whenever either
    value is missing/zero (unknown ⇒ never reject), and only trips below ``threshold``
    of the expected length (previews are ~15% of full, so the margin is huge)."""
    try:
        a, e = float(actual_seconds or 0), float(expected_seconds or 0)
    except (TypeError, ValueError):
        return False
    if a <= 0 or e <= 0:
        return False
    return a < e * threshold


# The lossless-density predicate lives with the other file-level checks now, so
# the shared import path and this client cannot drift apart. Re-exported here
# because that is the name this module (and its tests) already use.
from core.imports.file_integrity import is_fake_lossless_bitrate   # noqa: E402,F401


def parse_ffmpeg_time(stderr_text) -> float:
    """The last ``time=HH:MM:SS.xx`` ffmpeg prints while decoding — the REAL decoded
    length (immune to a faked container/STREAMINFO duration). 0.0 if not found."""
    last = 0.0
    for m in re.finditer(r'time=(\d+):(\d+):(\d+(?:\.\d+)?)', stderr_text or ''):
        last = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return last


def is_preview_download(real_seconds, reference_seconds, *, is_lossless, size_bytes,
                        sample_rate, bits_per_sample, channels):
    """Is a finished file a preview/truncated fake? Two independent signals, so it fires
    even when the fakery declares full length at every layer:
      1. DECODED length far below the reference (the ground truth, when a decoder ran);
      2. for lossless, an impossibly-low implied bitrate (no decoder needed).
    Returns ``(is_fake, reason)``."""
    if real_seconds and is_short_audio(real_seconds, reference_seconds):
        return True, "decoded %.0fs of %.0fs" % (real_seconds, reference_seconds)
    if is_lossless and is_fake_lossless_bitrate(size_bytes, reference_seconds, sample_rate,
                                                bits_per_sample, channels):
        kbps = (float(size_bytes) * 8 / reference_seconds / 1000) if reference_seconds else 0
        return True, "%.0fkbps lossless over %.0fs (far too low — a ~30s preview)" % (kbps, reference_seconds)
    return False, ""


# Run the new-default push at most once per process.
_pushed_new_defaults = False


from core.download_plugins.base import DownloadSourcePlugin


class AllInstancesDownBreaker:
    """fail fast while every hifi instance is down.

    with every server dead each call walked the whole pool, a timeout per
    instance, and post-processing made three calls per track, about a minute a
    track (#1606). once a full pass fails the gate shuts for 30s, doubling up to
    5 min while it keeps failing. any answer, or reloading the instance list,
    opens it again.
    """

    FIRST_WAIT = 30.0
    MAX_WAIT = 300.0

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._wait = 0.0
        self._until = 0.0

    def is_open(self) -> bool:
        """True while calls should skip the pool entirely."""
        with self._lock:
            return self._clock() < self._until

    def remaining(self) -> float:
        with self._lock:
            return max(0.0, self._until - self._clock())

    def record_all_down(self) -> float:
        with self._lock:
            self._wait = min(self.MAX_WAIT, self._wait * 2 if self._wait else self.FIRST_WAIT)
            self._until = self._clock() + self._wait
            return self._wait

    def record_answer(self) -> None:
        with self._lock:
            self._wait = 0.0
            self._until = 0.0

    reset = record_answer


class HiFiClient(DownloadSourcePlugin):
    """
    HiFi API client for searching and downloading lossless music.
    Uses public hifi-api instances (Tidal backend) — no auth required.
    """

    def __init__(self, download_path: str = None, base_url: str = None):
        if download_path is None:
            download_path = config_manager.get('soulseek.download_path', './downloads')
        self.download_path = Path(download_path)
        try:
            self.download_path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning(f"Could not verify download path {self.download_path}: {e}")

        self._instances = []
        self._instance_lock = threading.Lock()
        self._load_instances_from_db()

        self._current_instance = self._instances[0] if self._instances else None

        self.session = http_requests.Session()
        self.session.headers.update({
            'User-Agent': 'SoulSync/1.0',
            'Accept': 'application/json',
        })

        self._engine = None
        self.shutdown_check = None

        self._last_api_call = 0
        self._api_lock = threading.Lock()
        self._min_interval = 0.5

        logger.info(f"HiFi client initialized (instance: {self._current_instance}, "
                     f"download path: {self.download_path})")

    def set_shutdown_check(self, check_callable):
        self.shutdown_check = check_callable

    def set_engine(self, engine):
        self._engine = engine

    def _push_new_default_instances(self, db):
        """One-time-per-process: auto-add any genuinely-new default instances to an
        existing config so a newly-added working instance reaches everyone, not
        just fresh installs / Restore-Defaults clickers. Never resurrects defaults
        a user removed (tracked via the persisted 'offered' set)."""
        global _pushed_new_defaults
        if _pushed_new_defaults:
            return
        try:
            from core.settings import config_manager
            offered = config_manager.get('hifi.offered_defaults', None)
            existing = db.get_all_hifi_instances()
            to_add, new_offered = compute_new_default_pushes(
                DEFAULT_INSTANCES, offered, LEGACY_DEFAULTS,
                [i.get('url') for i in existing],
            )
            if to_add:
                priority = len(existing)
                for url in to_add:
                    if db.add_hifi_instance(url.rstrip('/'), priority):
                        priority += 1
                logger.info(f"[HiFi] Auto-added {len(to_add)} new default instance(s) "
                            f"to existing config: {to_add}")
            if offered is None or to_add:
                config_manager.set('hifi.offered_defaults', new_offered)
            _pushed_new_defaults = True
        except Exception as e:
            logger.warning(f"[HiFi] new-default auto-push skipped: {e}")

    def _load_instances_from_db(self):
        try:
            from database.music_database import get_database
            db = get_database()
            db.seed_hifi_instances(DEFAULT_INSTANCES)
            self._push_new_default_instances(db)
            rows = db.get_hifi_instances()
            urls = [r['url'] for r in rows if r['enabled']]
            if urls:
                self._instances = urls
            else:
                self._instances = list(DEFAULT_INSTANCES)
        except Exception as e:
            logger.warning(f"Failed to load HiFi instances from DB, using defaults: {e}")
            self._instances = list(DEFAULT_INSTANCES)

    def reload_instances(self):
        with self._instance_lock:
            old_current = self._current_instance
            self._load_instances_from_db()
            self._current_instance = self._instances[0] if self._instances else None
            if self._current_instance != old_current:
                logger.info(f"HiFi instances reloaded, active: {self._current_instance}")
            else:
                logger.info("HiFi instances reloaded")
        # new instance list, worth asking again right away
        self._breaker().reset()

    def _get_instance(self) -> Optional[str]:
        with self._instance_lock:
            return self._current_instance

    def _rotate_instance(self, failed_url: str):
        with self._instance_lock:
            if failed_url in self._instances:
                self._instances.remove(failed_url)
                self._instances.append(failed_url)
            if self._instances:
                self._current_instance = self._instances[0]
                logger.info(f"Rotated to HiFi instance: {self._current_instance}")
            else:
                self._current_instance = None

    def _breaker(self) -> AllInstancesDownBreaker:
        # lazy so a client built without __init__ still has one
        breaker = self.__dict__.get('_down_breaker')
        if breaker is None:
            breaker = self.__dict__.setdefault('_down_breaker', AllInstancesDownBreaker())
        return breaker

    def _rate_limit(self):
        with self._api_lock:
            now = time.time()
            elapsed = now - self._last_api_call
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_api_call = time.time()

    def _api_get(self, path: str, params: dict = None, timeout: int = None) -> Optional[dict]:
        # #1056: default timeout honours the user's source-search-timeout
        # override (Settings → Downloads); unset keeps the historical 15s.
        # Callers that pass an explicit timeout (e.g. the 20s manifest/track
        # fetches) are unaffected.
        if timeout is None:
            timeout = config_manager.get_source_search_timeout() or 15
        if self._breaker().is_open():
            logger.debug("HiFi: every instance was down, skipping for another %.0fs",
                         self._breaker().remaining())
            return None
        tried = set()

        while True:
            instance = self._get_instance()
            if not instance or instance in tried:
                if tried:
                    wait = self._breaker().record_all_down()
                    logger.error("All HiFi API instances exhausted, skipping hifi for %.0fs", wait)
                else:
                    logger.error("All HiFi API instances exhausted")
                return None

            tried.add(instance)
            url = f"{instance}{path}"
            self._rate_limit()

            try:
                response = self.session.get(url, params=params, timeout=timeout)
                response.raise_for_status()
                data = response.json()

                # an instance answered, the pool is alive
                self._breaker().record_answer()
                if isinstance(data, dict) and data.get('error'):
                    logger.warning(f"HiFi API error from {instance}: {data['error']}")
                    return None

                return data

            except http_requests.exceptions.Timeout:
                logger.warning(f"HiFi API timeout: {instance}")
                self._rotate_instance(instance)
            except http_requests.exceptions.ConnectionError:
                logger.warning(f"HiFi API connection error: {instance}")
                self._rotate_instance(instance)
            except http_requests.exceptions.HTTPError as e:
                status = e.response.status_code if e.response is not None else 0
                # Rotate on statuses that depend on WHICH instance you ask:
                # 5xx (broken), 429 (rate-limited — instances throttle hard,
                # another may serve immediately), 403 (geo/auth-blocked per
                # instance). 400/404/422 describe the REQUEST — no instance
                # will answer differently, so fail fast without burning the
                # pool. This is the monochrome-parity gap from #1073: same
                # instances, but monochrome moves on where we gave up.
                if status >= 500 or status in (403, 429):
                    logger.warning(f"HiFi API error ({status}) — rotating: {instance}")
                    self._rotate_instance(instance)
                else:
                    # a 4xx about the request is still an answer
                    self._breaker().record_answer()
                    logger.error(f"HiFi API HTTP error ({status}): {e}")
                    return None
            except Exception as e:
                logger.error(f"HiFi API unexpected error: {e}")
                return None

    def is_available(self) -> bool:
        try:
            data = self._api_get('/', timeout=5)
            return data is not None
        except Exception:
            return False

    def is_configured(self) -> bool:
        return self._current_instance is not None

    async def check_connection(self) -> bool:
        try:
            return await run_blocking(self.is_available)
        except Exception as e:
            logger.error(f"HiFi connection check failed: {e}")
            return False

    def get_version(self) -> Optional[str]:
        data = self._api_get('/')
        if data and isinstance(data, dict):
            return data.get('version') or data.get('data', {}).get('version')
        return None

    @staticmethod
    def _extract_manifest_uri(data: Any) -> Optional[str]:
        try:
            inner = data.get('data', data) if isinstance(data, dict) else data
            attrs = inner.get('data', {}).get('attributes', {})
            return attrs.get('uri')
        except (AttributeError, KeyError):
            return None

    @staticmethod
    def _extract_track_manifest_urls(data: Any) -> List[str]:
        try:
            inner = data.get('data', data) if isinstance(data, dict) else data
            manifest_b64 = inner.get('manifest')
            if not manifest_b64:
                return []
            manifest = json.loads(base64.b64decode(manifest_b64))
            if manifest.get('encryptionType') not in (None, 'NONE'):
                return []
            urls = manifest.get('urls') or []
            return [url for url in urls if isinstance(url, str) and url]
        except Exception as e:
            logger.debug("Failed to extract legacy HiFi track manifest URLs: %s", e)
            return []

    @staticmethod
    def _extension_from_track_manifest(data: Any, fallback: str) -> str:
        try:
            inner = data.get('data', data) if isinstance(data, dict) else data
            manifest = json.loads(base64.b64decode(inner.get('manifest') or ''))
            mime = (manifest.get('mimeType') or '').lower()
            codecs = (manifest.get('codecs') or '').lower()
            if 'flac' in mime or 'flac' in codecs:
                return 'flac'
            if 'mp4' in mime or 'aac' in codecs:
                return 'm4a'
        except Exception as e:
            logger.debug("Failed to infer legacy HiFi track manifest extension: %s", e)
        return fallback

    def check_instance_capabilities(self, url: str, timeout: int = 5) -> Dict[str, Any]:
        """Probe one public HiFi instance using the endpoints SoulSync needs."""
        entry = {
            'url': url,
            'status': 'unknown',
            'version': None,
            'can_search': False,
            'can_download': False,
        }
        try:
            root = self.session.get(
                f'{url}/',
                timeout=timeout,
                headers={'Accept': 'application/json'},
            )
            if not root.ok:
                entry['status'] = f'error (HTTP {root.status_code})'
                return entry

            data = root.json()
            entry['version'] = data.get('version') or data.get('data', {}).get('version')
            entry['status'] = 'online'

            search = self.session.get(
                f'{url}/search/',
                params={'s': 'test', 'limit': 1},
                timeout=timeout,
            )
            entry['can_search'] = search.ok

            manifest = self.session.get(
                f'{url}/trackManifests/',
                params={
                    'id': '1550546',
                    'formats': 'FLAC',
                    'usage': 'DOWNLOAD',
                    'manifestType': 'HLS',
                    'adaptive': 'true',
                    'uriScheme': 'HTTPS',
                },
                timeout=timeout,
            )
            entry['can_download'] = (
                manifest.ok
                and bool(self._extract_manifest_uri(manifest.json()))
            )
            if not manifest.ok:
                entry['download_error'] = f'HTTP {manifest.status_code}'
            elif not entry['can_download']:
                legacy = self.session.get(
                    f'{url}/track/',
                    params={'id': '1550546', 'quality': 'LOSSLESS'},
                    timeout=timeout,
                )
                entry['can_download'] = (
                    legacy.ok
                    and bool(self._extract_track_manifest_urls(legacy.json()))
                )
                if not legacy.ok:
                    entry['download_error'] = f'HTTP {legacy.status_code}'
                elif not entry['can_download']:
                    entry['download_error'] = 'No playable manifest URL'
                else:
                    entry['download_probe'] = 'track'
            else:
                entry['download_probe'] = 'trackManifests'
        except http_requests.exceptions.SSLError:
            entry['status'] = 'ssl_error'
        except http_requests.exceptions.ConnectTimeout:
            entry['status'] = 'timeout'
        except http_requests.exceptions.ConnectionError:
            entry['status'] = 'offline'
        except Exception as e:
            entry['status'] = f'error ({type(e).__name__})'
        return entry

    def search_tracks(self, title: str = None, artist: str = None,
                      album: str = None, limit: int = 20) -> List[Dict]:
        params = {'limit': limit}
        if title:
            params['s'] = title
        if artist:
            params['a'] = artist
        if album:
            params['al'] = album

        if not any(k in params for k in ('s', 'a', 'al')):
            logger.warning("search_tracks called with no search terms")
            return []

        data = self._api_get('/search/', params=params)
        if not data:
            return []

        items = []
        if isinstance(data, dict):
            inner = data.get('data', data)
            if isinstance(inner, dict):
                items = inner.get('items', inner.get('tracks', []))
            elif isinstance(inner, list):
                items = inner

        results = []
        for item in items:
            try:
                results.append(self._parse_track(item))
            except Exception as e:
                logger.debug(f"Skipping unparseable track: {e}")

        logger.info(f"HiFi search: {len(results)} tracks found "
                     f"(title={title}, artist={artist}, album={album})")
        return results

    def search_raw(self, query: str, limit: int = 20) -> List[Dict]:
        return self.search_tracks(title=query, limit=limit)

    def _parse_track(self, item: dict) -> Dict:
        artist_name = 'Unknown Artist'
        artist_id = None
        artists_raw = item.get('artists', item.get('artist'))
        if isinstance(artists_raw, list):
            names = []
            for a in artists_raw:
                if isinstance(a, dict):
                    names.append(a.get('name', ''))
                    if artist_id is None:
                        artist_id = a.get('id')
                elif isinstance(a, str):
                    names.append(a)
            artist_name = ', '.join(n for n in names if n) or 'Unknown Artist'
        elif isinstance(artists_raw, dict):
            artist_name = artists_raw.get('name', 'Unknown Artist')
            artist_id = artists_raw.get('id')
        elif isinstance(artists_raw, str):
            artist_name = artists_raw

        album_raw = item.get('album', {})
        album_name = ''
        album_id = None
        if isinstance(album_raw, dict):
            album_name = album_raw.get('title', album_raw.get('name', ''))
            album_id = album_raw.get('id')
        elif isinstance(album_raw, str):
            album_name = album_raw

        duration_s = item.get('duration', 0)
        duration_ms = duration_s * 1000 if duration_s and duration_s < 100000 else duration_s

        return {
            'id': item.get('id'),
            'artist_id': artist_id,
            'album_id': album_id,
            'title': item.get('title', item.get('name', 'Unknown')),
            'artist': artist_name,
            'album': album_name,
            'duration_ms': int(duration_ms) if duration_ms else 0,
            'track_number': item.get('trackNumber', item.get('track_number')),
            'isrc': item.get('isrc'),
            'bpm': item.get('bpm'),
            'copyright': item.get('copyright'),
            'explicit': item.get('explicit', False),
            'quality': item.get('audioQuality', item.get('quality', '')),
        }

    def get_track_info(self, track_id: int) -> Optional[Dict]:
        data = self._api_get('/info/', params={'id': track_id})
        if not data:
            return None

        inner = data.get('data', data) if isinstance(data, dict) else data
        if isinstance(inner, dict):
            return self._parse_track(inner)
        return None

    def get_album(self, album_id: int, limit: int = 100) -> Optional[Dict]:
        data = self._api_get('/album/', params={'id': album_id, 'limit': limit})
        if not data:
            return None

        inner = data.get('data', data) if isinstance(data, dict) else data
        if not isinstance(inner, dict):
            return None

        tracks_raw = inner.get('items', inner.get('tracks', []))
        tracks = []
        for item in tracks_raw:
            try:
                tracks.append(self._parse_track(item))
            except Exception as e:
                logger.debug(f"Skipping album track: {e}")

        return {
            'id': inner.get('id', album_id),
            'title': inner.get('title', inner.get('name', 'Unknown Album')),
            'artist': inner.get('artist', {}).get('name', '') if isinstance(inner.get('artist'), dict) else str(inner.get('artist', '')),
            'tracks': tracks,
            'track_count': inner.get('numberOfTracks', len(tracks)),
            'duration_s': inner.get('duration', 0),
            'release_date': inner.get('releaseDate', ''),
            'cover_id': inner.get('cover', ''),
        }

    def get_artist(self, artist_id: int) -> Optional[Dict]:
        data = self._api_get('/artist/', params={'id': artist_id})
        if not data:
            return None

        inner = data.get('data', data) if isinstance(data, dict) else data
        return inner if isinstance(inner, dict) else None

    def _parse_hls_playlist(self, text: str, playlist_url: str):
        init_uri = None
        segment_uris = []
        variant_uri = None

        lines = [line.strip() for line in text.splitlines() if line.strip()]

        for index, line in enumerate(lines):
            if line.startswith('#EXTM3U'):
                continue

            if line.startswith('#EXT-X-STREAM-INF'):
                for next_line in lines[index + 1:]:
                    if not next_line.startswith('#'):
                        variant_uri = urljoin(playlist_url, next_line)
                        break
                break

            if line.startswith('#EXT-X-MAP'):
                match = HLS_MAP_TAG_RE.search(line)
                if match:
                    init_uri = match.group(1)
                continue

            if line.startswith('#'):
                continue

            segment_uris.append(urljoin(playlist_url, line))

        if variant_uri:
            return None, [variant_uri]

        if not segment_uris:
            raise ValueError('No segment URIs found in the HLS playlist')

        if init_uri:
            init_uri = urljoin(playlist_url, init_uri)

        return init_uri, segment_uris

    def _get_hls_manifest(self, track_id: int, quality: str = 'lossless',
                          expected_duration_s: float = 0) -> Optional[Dict]:
        q_info = HLS_QUALITY_MAP.get(quality, HLS_QUALITY_MAP['lossless'])
        formats = q_info['formats']

        params = [
            ('id', str(track_id)),
            ('formats', ','.join(formats)),
            ('usage', 'DOWNLOAD'),
            ('manifestType', 'HLS'),
            ('adaptive', 'true'),
            ('uriScheme', 'HTTPS'),
        ]

        data = self._api_get('/trackManifests/', params=params, timeout=20)
        if not data:
            return self._get_legacy_track_manifest(track_id, quality)

        uri = self._extract_manifest_uri(data)
        if uri is None:
            logger.warning("Failed to extract playlist URI from manifest response")
            return self._get_legacy_track_manifest(track_id, quality)

        if not uri:
            logger.warning(f"No playlist URI in manifest for track {track_id}")
            return None

        try:
            playlist_resp = self.session.get(uri, allow_redirects=True, timeout=30)
            playlist_resp.raise_for_status()
            playlist_text = playlist_resp.text
        except Exception as e:
            logger.warning(f"Failed to fetch HLS playlist for track {track_id}: {e}")
            return None

        try:
            init_uri, segment_uris = self._parse_hls_playlist(playlist_text, uri)
        except ValueError as e:
            logger.warning(f"Failed to parse HLS playlist for track {track_id}: {e}")
            return None

        media_text = playlist_text   # the playlist that actually carries the EXTINF segments
        if '#EXT-X-STREAM-INF' in playlist_text and segment_uris:
            playlist_uri = segment_uris[0]
            try:
                logger.debug(f"Detected master HLS playlist, following variant: {playlist_uri}")
                variant_resp = self.session.get(playlist_uri, allow_redirects=True, timeout=30)
                variant_resp.raise_for_status()
                variant_text = variant_resp.text
                media_text = variant_text
                init_uri, segment_uris = self._parse_hls_playlist(variant_text, playlist_uri)
            except Exception as e:
                logger.warning(f"Failed to fetch variant playlist for track {track_id}: {e}")
                return None

        # Preview detection — some instances only have 30s Tidal DOWNLOAD
        # access, returning a playlist far shorter than the real track. Decline
        # it (and rotate the instance) so the orchestrator falls through to a
        # real source instead of fetching a 30s file that gets quarantined.
        playlist_s = hls_total_seconds(media_text)
        if is_preview_playlist(playlist_s, expected_duration_s):
            logger.warning(
                f"HiFi manifest for track {track_id} ({quality}) is a "
                f"{playlist_s:.0f}s preview of a {expected_duration_s:.0f}s track — "
                f"declining this instance"
            )
            self._rotate_instance(self._current_instance)
            return None

        if init_uri:
            logger.info(f"HiFi HLS manifest for track {track_id}: "
                        f"init segment + {len(segment_uris)} segments ({quality})")
        else:
            logger.info(f"HiFi HLS manifest for track {track_id}: "
                        f"{len(segment_uris)} segments ({quality})")

        return {
            'init_uri': init_uri,
            'segment_uris': segment_uris,
            'extension': q_info['extension'],
            'codec': q_info['codec'],
            'quality': quality,
            # Real audio length the manifest provides (sum of EXTINF) — used to reject
            # preview manifests before downloading. 0.0 = unknown (don't reject).
            'manifest_duration': sum_hls_segment_seconds(media_text),
        }

    def _get_legacy_track_manifest(self, track_id: int, quality: str = 'lossless') -> Optional[Dict]:
        q_info = HLS_QUALITY_MAP.get(quality, HLS_QUALITY_MAP['lossless'])
        api_quality = TRACK_ENDPOINT_QUALITY_MAP.get(quality, 'LOSSLESS')
        data = self._api_get('/track/', params={'id': track_id, 'quality': api_quality}, timeout=20)
        if not data:
            return None

        direct_urls = self._extract_track_manifest_urls(data)
        if not direct_urls:
            logger.warning(f"No playable URL in legacy HiFi manifest for track {track_id}")
            return None

        extension = self._extension_from_track_manifest(data, q_info['extension'])
        logger.info(f"HiFi legacy track manifest for track {track_id}: "
                    f"{len(direct_urls)} direct URL(s) ({quality})")
        return {
            'direct_urls': direct_urls,
            'extension': extension,
            'codec': q_info['codec'],
            'quality': quality,
        }

    @staticmethod
    def _probe_audio_seconds(path) -> float:
        """Real decoded audio length of a finished file, via mutagen (already a dep).
        0.0 on any failure — the caller treats 0 as 'unknown' and never rejects on it."""
        try:
            from mutagen import File as _MutagenFile
            mf = _MutagenFile(str(path))
            info = getattr(mf, 'info', None) if mf is not None else None
            if info is not None:
                return float(getattr(info, 'length', 0) or 0)
        except Exception as _probe_err:   # noqa: BLE001
            logger.debug("mutagen audio-length probe failed for %s: %s", path, _probe_err)
        return 0.0

    @staticmethod
    def _find_ffmpeg():
        ff = shutil.which('ffmpeg')
        if ff:
            return ff
        cand = Path(__file__).parent.parent / 'tools' / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        return str(cand) if cand.exists() else None

    def _probe_real_seconds(self, path) -> float:
        """REAL decoded audio length via ffmpeg — decodes the actual frames, so it sees
        through a faked STREAMINFO/container duration (a 30s preview claiming full
        length decodes to 30s). 0.0 if ffmpeg is unavailable or on error."""
        ff = self._find_ffmpeg()
        if not ff:
            return 0.0
        try:
            proc = subprocess.run(
                [ff, '-hide_banner', '-nostdin', '-i', str(path), '-map', '0:a:0', '-f', 'null', '-'],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
            return parse_ffmpeg_time(proc.stderr)
        except Exception:
            return 0.0

    @staticmethod
    def _flac_props(path):
        """(sample_rate, bits_per_sample, channels) for the bitrate sanity check, or None."""
        try:
            from mutagen.flac import FLAC
            si = FLAC(str(path)).info
            return (si.sample_rate, si.bits_per_sample, si.channels)
        except Exception:
            return None

    def _demux_flac(self, input_path: Path, output_path: Path) -> None:
        ffmpeg = self._find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError('ffmpeg is required to demux FLAC from MP4. Install ffmpeg and retry.')

        try:
            result = subprocess.run(
                [
                    ffmpeg,
                    '-y',
                    '-hide_banner',
                    '-loglevel', 'error',
                    '-i', str(input_path),
                    '-map', '0:a:0',
                    '-c', 'copy',
                    str(output_path),
                ],
                check=True,
                capture_output=True,
                text=True, encoding='utf-8', errors='replace',
            )
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(
                f'ffmpeg failed while demuxing {input_path} -> {output_path}: '
                f'{exc.returncode}\n{exc.stderr}'
            ) from exc

    async def search(self, query: str, timeout: int = None,
                     progress_callback=None) -> Tuple[List[TrackResult], List[AlbumResult]]:
        try:
            tracks = await run_blocking(self.search_raw, query)

            quality_key = quality_tier_for_source('hifi', default='lossless')
            q_info = HLS_QUALITY_MAP.get(quality_key, HLS_QUALITY_MAP['lossless'])

            # HiFi is Tidal-backed; stamp the configured tier so the global
            # ranker sees real sample_rate/bit_depth, not just 'flac'.
            tier_quality = quality_from_tidal_tier(quality_key)

            results = []
            for t in tracks:
                try:
                    tr = self._to_track_result(t, q_info)
                    tr.set_quality(tier_quality)
                    results.append(tr)
                except Exception as e:
                    logger.debug(f"Skipping track result conversion: {e}")

            return (results, [])

        except Exception as e:
            logger.error(f"HiFi compatible search failed: {e}")
            return ([], [])

    def _to_track_result(self, track: Dict, quality_info: Dict) -> TrackResult:
        display_name = f"{track['artist']} - {track['title']}"
        filename = f"{track['id']}||{display_name}"

        return TrackResult(
            username='hifi',
            filename=filename,
            size=0,
            bitrate=quality_info.get('bitrate'),
            duration=track.get('duration_ms'),
            quality=quality_info.get('codec', 'flac'),
            free_upload_slots=999,
            upload_speed=999999,
            queue_length=0,
            artist=track.get('artist'),
            title=track.get('title'),
            album=track.get('album'),
            track_number=track.get('track_number'),
            _source_metadata={
                'source': 'hifi',
                'track_id': track.get('id'),
                'artist_id': track.get('artist_id'),
                'album_id': track.get('album_id'),
                'isrc': track.get('isrc'),
                'bpm': track.get('bpm'),
                'copyright': track.get('copyright'),
            },
        )

    async def download(self, username: str, filename: str, file_size: int = 0) -> Optional[str]:
        if '||' not in filename:
            logger.error(f"Invalid filename format: {filename}")
            return None
        if self._engine is None:
            # Raise rather than return None so the orchestrator's
            # download_with_fallback surfaces a real warning + tries
            # the next source. Returning None silently dropped the
            # download with no user feedback (per JohnBaumb).
            raise RuntimeError("HiFi client has no engine reference — cannot dispatch download")

        track_id_str, display_name = filename.split('||', 1)
        try:
            track_id = int(track_id_str)
        except ValueError:
            logger.error(f"Invalid track ID: {track_id_str}")
            return None

        return self._engine.worker.dispatch(
            source_name='hifi',
            target_id=track_id,
            display_name=display_name,
            original_filename=filename,
            impl_callable=self._download_sync,
            extra_record_fields={
                'track_id': track_id,
                'display_name': display_name,
            },
        )

    def _download_sync(self, download_id: str, track_id: int, display_name: str) -> Optional[str]:
        quality_key = quality_tier_for_source('hifi', default='lossless')
        chain = ['hires', 'lossless', 'high', 'low']
        start = chain.index(quality_key) if quality_key in chain else 1
        allow_fallback = config_manager.get('hifi_download.allow_fallback', True)
        chain = chain[start:] if allow_fallback else [quality_key]

        MIN_AUDIO_SIZE = 100 * 1024

        # Expected track length, drives every preview/truncation guard here:
        #   * _get_hls_manifest's pre-download is_preview_playlist check
        #   * the pre-download is_short_audio manifest check
        #   * the post-download is_preview_download faked-header decode check
        # Best-effort: a 0 here just disables the duration checks, never rejects.
        expected_s = 0.0
        try:
            info = self.get_track_info(track_id) or {}
            expected_s = float(info.get('duration_s') or 0)
        except Exception:
            expected_s = 0.0
        expected_duration_s = expected_s  # alias for _get_hls_manifest's param name

        for q_key in chain:
            if self.shutdown_check and self.shutdown_check():
                logger.info("Shutdown detected, aborting HiFi download")
                return None

            manifest_info = self._get_hls_manifest(track_id, quality=q_key,
                                                   expected_duration_s=expected_duration_s)
            if (
                not manifest_info
                or (
                    not manifest_info.get('segment_uris')
                    and not manifest_info.get('direct_urls')
                )
            ):
                logger.warning(f"No HLS manifest at quality {q_key}, trying next")
                continue

            # Preview guard #1 (pre-download): a preview manifest serves only ~30s of
            # segments for a full-length track. A preview means THIS SOURCE only has a
            # preview of the track — lower quality tiers are the SAME preview — so abort
            # HiFi entirely and let the orchestrator fall through to the next SOURCE
            # (soulseek/youtube/…), rather than landing a lower-tier preview.
            manifest_s = float(manifest_info.get('manifest_duration') or 0)
            if is_short_audio(manifest_s, expected_s):
                logger.warning(
                    "HiFi has only a PREVIEW of '%s' (manifest %.0fs of %.0fs at %s) — "
                    "failing HiFi so the next source is tried", display_name, manifest_s, expected_s, q_key)
                return None

            extension = manifest_info['extension']
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', display_name)
            out_filename = f"{safe_name}.{extension}"
            from core.downloads.own_path import own_download_path
            out_path = own_download_path(self.download_path / out_filename, download_id)

            is_direct = bool(manifest_info.get('direct_urls'))
            is_flac = q_key in ('hires', 'lossless') and not is_direct
            intermediate_path = out_path.with_suffix('.m4a') if is_flac else out_path

            try:
                init_uri = manifest_info.get('init_uri')
                segment_uris = manifest_info.get('segment_uris') or manifest_info.get('direct_urls') or []
                total_segments = len(segment_uris) + (1 if init_uri else 0)

                logger.info(f"Downloading from HiFi ({q_key}): {out_filename} "
                            f"({total_segments} {'URL(s)' if is_direct else 'segments'})")

                downloaded = 0
                speed_start = time.time()
                segments_completed = 0

                if self._engine is not None:
                    self._engine.update_record('hifi', download_id, {'size': 0})

                with intermediate_path.open('wb') as output_file:
                    if init_uri:
                        if self.shutdown_check and self.shutdown_check():
                            logger.info("Shutdown detected, aborting HiFi download")
                            intermediate_path.unlink(missing_ok=True)
                            return None

                        logger.debug(f"Downloading init segment: {init_uri}")
                        init_data = self._download_segment_with_retry(init_uri)
                        output_file.write(init_data)
                        downloaded += len(init_data)
                        segments_completed += 1

                        self._update_download_progress(download_id, downloaded,
                                                       segments_completed, total_segments, speed_start)

                    for segment_url in segment_uris:
                        if self.shutdown_check and self.shutdown_check():
                            logger.info("Shutdown detected, aborting HiFi download")
                            intermediate_path.unlink(missing_ok=True)
                            return None

                        segment_data = self._download_segment_with_retry(segment_url)
                        output_file.write(segment_data)
                        downloaded += len(segment_data)
                        segments_completed += 1

                        self._update_download_progress(download_id, downloaded,
                                                       segments_completed, total_segments, speed_start)

            except Exception as e:
                logger.warning(f"Download failed at quality {q_key}: {e}")
                intermediate_path.unlink(missing_ok=True)
                continue

            if downloaded < MIN_AUDIO_SIZE:
                logger.warning(f"File too small at {q_key} ({downloaded} bytes), trying next")
                intermediate_path.unlink(missing_ok=True)
                continue

            try:
                if is_flac:
                    logger.info(f"Demuxing FLAC from MP4 container: {intermediate_path} -> {out_path}")
                    self._demux_flac(intermediate_path, out_path)
                    intermediate_path.unlink(missing_ok=True)
                    final_size = out_path.stat().st_size if out_path.exists() else 0
                else:
                    # streamed AAC reads 0:00 and won't seek until it's a plain MP4
                    from core.downloads.mp4_remux import remux_to_plain_mp4
                    remux_to_plain_mp4(intermediate_path, self._find_ffmpeg())
                    final_size = intermediate_path.stat().st_size if intermediate_path.exists() else 0

                if final_size < MIN_AUDIO_SIZE:
                    logger.warning(f"Final file too small after processing at {q_key} "
                                   f"({final_size} bytes), trying next")
                    out_path.unlink(missing_ok=True)
                    continue

                # Preview guard #2 (post-download): the real catch. HiFi previews fake the
                # FULL length in every header — manifest EXTINF, m4a moov, FLAC
                # total_samples — so only the DECODED audio (or, for lossless, the
                # bitrate) reveals the ~30s truth. Reference = the largest length any
                # header claims (so the file's own faked claim becomes the bar its real
                # audio must clear); is_preview_download decodes + bitrate-checks.
                ref_s = max(expected_s, self._probe_audio_seconds(out_path))
                real_s = self._probe_real_seconds(out_path)
                props = self._flac_props(out_path) if is_flac else None
                fake, why = is_preview_download(
                    real_s, ref_s, is_lossless=is_flac, size_bytes=final_size,
                    sample_rate=(props[0] if props else 0),
                    bits_per_sample=(props[1] if props else 0),
                    channels=(props[2] if props else 0))
                if fake:
                    # A preview at this tier means the SOURCE only has a preview — every
                    # lower tier is the same 30s clip (and the lossy ones dodge the
                    # bitrate check). Abort HiFi so the orchestrator tries the next
                    # SOURCE, instead of cascading down into an accepted lower-tier preview.
                    logger.warning(
                        "HiFi has only a PREVIEW of '%s' (%s at %s) — failing HiFi so the "
                        "next source is tried", display_name, why, q_key)
                    out_path.unlink(missing_ok=True)
                    return None

                logger.info(f"HiFi download complete ({q_key}): {out_path} "
                            f"({final_size / (1024*1024):.1f} MB)")
                return str(out_path)

            except Exception as e:
                logger.warning(f"Post-processing failed at quality {q_key}: {e}")
                out_path.unlink(missing_ok=True)
                intermediate_path.unlink(missing_ok=True)
                continue

        logger.error(f"All quality tiers exhausted for '{display_name}'")
        return None

    def _download_segment_with_retry(self, url: str) -> bytes:
        """Download a single HLS segment with 3 retries and 2s fixed backoff."""
        last_error = None
        for attempt in range(4):
            try:
                resp = self.session.get(url, allow_redirects=True, timeout=30)
                resp.raise_for_status()
                return resp.content
            except http_requests.exceptions.HTTPError as e:
                status = e.response.status_code if e.response is not None else 0
                if 400 <= status < 500:
                    raise
                last_error = e
            except (http_requests.exceptions.Timeout,
                    http_requests.exceptions.ConnectionError) as e:
                last_error = e

            if attempt < 3:
                if self.shutdown_check and self.shutdown_check():
                    raise RuntimeError("Shutdown requested")
                logger.warning(f"Segment download failed (attempt {attempt + 1}/4), "
                              f"retrying in 2s: {url}")
                time.sleep(2)

        raise last_error

    def _update_download_progress(self, download_id: str, downloaded: int,
                                  segments_completed: int, total_segments: int,
                                  speed_start: float):
        if self._engine is None:
            return
        record = self._engine.get_record('hifi', download_id)
        if record is None:
            return

        now = time.time()
        elapsed_total = now - speed_start
        speed = int(downloaded / elapsed_total) if elapsed_total > 0 else 0

        progress = record.get('progress', 0.0)
        if total_segments > 0:
            progress = round(min((segments_completed / total_segments) * 100, 99.9), 1)

        time_remaining = None
        if speed > 0:
            remaining_bytes = downloaded * (total_segments / max(segments_completed, 1)) - downloaded
            if remaining_bytes > 0:
                time_remaining = int(remaining_bytes / speed)

        self._engine.update_record('hifi', download_id, {
            'transferred': downloaded,
            'speed': speed,
            'progress': progress,
            'time_remaining': time_remaining,
        })

    def _record_to_status(self, record):
        return DownloadStatus(
            id=record['id'],
            filename=record['filename'],
            username=record['username'],
            state=record['state'],
            progress=record['progress'],
            size=record.get('size', 0),
            transferred=record.get('transferred', 0),
            speed=record.get('speed', 0),
            time_remaining=record.get('time_remaining'),
            file_path=record.get('file_path'),
            error=record.get('error'),
        )

    async def get_all_downloads(self) -> List[DownloadStatus]:
        if self._engine is None:
            return []
        return [
            self._record_to_status(record)
            for record in self._engine.iter_records_for_source('hifi')
        ]

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        if self._engine is None:
            return None
        record = self._engine.get_record('hifi', download_id)
        return self._record_to_status(record) if record is not None else None

    async def cancel_download(self, download_id: str, username: str = None,
                              remove: bool = False) -> bool:
        if self._engine is None:
            return False
        if self._engine.get_record('hifi', download_id) is None:
            return False
        self._engine.update_record('hifi', download_id, {'state': 'Cancelled'})
        if remove:
            self._engine.remove_record('hifi', download_id)
        return True

    async def clear_all_completed_downloads(self) -> bool:
        if self._engine is None:
            return True
        terminal = {'Completed, Succeeded', 'Cancelled', 'Errored', 'Aborted'}
        for record in list(self._engine.iter_records_for_source('hifi')):
            if record.get('state') in terminal:
                self._engine.remove_record('hifi', record['id'])
        return True
