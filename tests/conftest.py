"""Shared pytest fixtures for SoulSync WebSocket tests.

Creates a minimal Flask+SocketIO app that replicates the relevant
endpoints and event handlers without importing the full web_server.py
(which would try to initialize Spotify, Soulseek, Plex, etc.)."""

# ── TEST-DATABASE ISOLATION — MUST run before any other import ─────────────
# Force every MusicDatabase()/get_database() call in the suite onto a throwaway
# temp database so a test can NEVER open or write the real
# database/music_library.db. MusicDatabase resolves its default path from
# os.environ['DATABASE_PATH'] (see database/music_database.py); setting it here,
# at conftest import (before any test module loads), redirects ALL default-path
# DB access to /tmp.
#
# Why this is non-negotiable: tests exercise modules (e.g. album_mbid_cache)
# that call get_database() with no path → the real DB. Running those writers
# against the live DB over a WSL-mounted Windows drive corrupted a user's
# library. This guarantees it can't recur — tests get their own disposable DB.
#
# The VIDEO side has the SAME hazard: VideoDatabase()/get_video_db() with no
# path resolves from os.environ['VIDEO_DATABASE_PATH'] (see
# database/video_database.py) → the real database/video_library.db, and its
# enrichment threads WRITE. A blueprint/handler test that opened the default
# VideoDatabase corrupted the real video library once — same WSL/NTFS + WAL
# trap. So redirect VIDEO_DATABASE_PATH to /tmp here too, before any import.
import os as _os
import tempfile as _tempfile
import atexit as _atexit
import shutil as _shutil

# windows: the scratch below goes under the checkout's scrap/ (gitignored),
# never %TEMP% on the system drive. its cleanup can't delete sqlite files a
# worker still holds open and a killed run skips it, so every windows run left
# folders behind; on Dec 3 2026 they filled C: and the live server's sqlite
# (whose temp files live there too) started failing with 'disk is full'.
# linux and CI keep the system temp, where cleanup works.
# SOULSYNC_TEST_TMP picks another folder (a second drive keeps test i/o off
# the disk a live database sits on).
if _os.name == 'nt' and not _os.environ.get('SOULSYNC_TEST_TMP_KEEP_SYSTEM'):
    _SCRAP_TMP = _os.environ.get('SOULSYNC_TEST_TMP') or _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), 'scrap', 'test-tmp')
    try:
        _os.makedirs(_SCRAP_TMP, exist_ok=True)
        _tempfile.tempdir = _SCRAP_TMP
        _os.environ['TEMP'] = _os.environ['TMP'] = _SCRAP_TMP
    except OSError:
        pass

# the mirrored list reuses its status counts for a few seconds in production;
# a test writes then reads straight away (api/mirrored_playlists.py)
_os.environ.setdefault('SOULSYNC_STATUS_COUNTS_TTL', '0')

# Under pytest-xdist, workers inherit the controller's environment, so the
# guards below would see the controller's temp paths and skip: every worker
# then shares ONE set of temp DBs. That collides at runtime, and a worker
# that hits the shared DB during collection errors out and collects a
# different test set, which xdist rejects ("Different tests were collected").
# A path carrying our test-tmp marker was minted by a parent conftest, never
# by a user, so a worker discards it and mints its own; explicit user
# overrides (no marker) are kept.
_XDIST_WORKER = _os.environ.get('PYTEST_XDIST_WORKER', '')
if _XDIST_WORKER and 'soulsync-testdb-' in _os.environ.get('DATABASE_PATH', ''):
    for _var in ('SOULSYNC_TEST_DB_READY', 'DATABASE_PATH',
                 'VIDEO_DATABASE_PATH', 'GAMES_DATABASE_PATH', 'SOULSYNC_CONFIG_PATH'):
        _os.environ.pop(_var, None)
if _XDIST_WORKER and 'soulsync-test-imagecache-' in _os.environ.get('SOULSYNC_IMAGE_CACHE_DIR', ''):
    _os.environ.pop('SOULSYNC_IMAGE_CACHE_DIR', None)
if _XDIST_WORKER and 'soulsync-test-saimages-' in _os.environ.get('SOULSYNC_SA_IMAGE_DIR', ''):
    _os.environ.pop('SOULSYNC_SA_IMAGE_DIR', None)
if _XDIST_WORKER and 'soulsync-test-audiobooks-' in _os.environ.get('AUDIOBOOK_DATABASE_PATH', ''):
    _os.environ.pop('AUDIOBOOK_DATABASE_PATH', None)
for _var, _mark in (('SOULSYNC_PLAYLIST_COVER_DIR', 'soulsync-test-covers-'),
                    ('SOULSYNC_AVATAR_DIR', 'soulsync-test-avatars-'),
                    ('SOULSYNC_SONG_CACHE_DIR', 'soulsync-test-songcache-')):
    if _XDIST_WORKER and _mark in _os.environ.get(_var, ''):
        _os.environ.pop(_var, None)

# the app folder's database/ is where an older version kept its data, and
# core/data_dir.py moves what it finds there into the data folder at start
# (and refuses to make a database empty while one sits there). in a checkout
# that folder may be a developer's LIVE data, and the suite's data folder is a
# temp dir: no old places at all, ever. tests of the move set their own.
_os.environ['SOULSYNC_LEGACY_DATA_DIRS'] = ''
_os.environ['SOULSYNC_LEGACY_APP_DIRS'] = ''

if not _os.environ.get('SOULSYNC_TEST_DB_READY'):
    _TEST_DB_DIR = _tempfile.mkdtemp(prefix='soulsync-testdb-')
    _os.environ['DATABASE_PATH'] = _os.path.join(_TEST_DB_DIR, 'test_music_library.db')
    _os.environ['VIDEO_DATABASE_PATH'] = _os.path.join(_TEST_DB_DIR, 'test_video_library.db')
    # the games side's own db (database/games_library.db) the same way: a
    # route or automation a test reaches would otherwise open the real one
    _os.environ['GAMES_DATABASE_PATH'] = _os.path.join(_TEST_DB_DIR, 'test_games_library.db')
    # The REAL config/config.json has the same hazard as the real DBs: with the
    # test music DB empty, config_manager "migrates" from config.json — so the
    # developer's live Plex/Jellyfin/slskd credentials leak into the suite and
    # tests that resolve the active video server CONNECT TO THE REAL PLEX
    # (caught live: collections sync ran against it; it also makes local runs
    # diverge from CI, which has no config.json). Point config resolution at a
    # path that doesn't exist → pure defaults, exactly like CI.
    _os.environ['SOULSYNC_CONFIG_PATH'] = _os.path.join(_TEST_DB_DIR, 'test_config.json')
    _os.environ['SOULSYNC_TEST_DB_READY'] = '1'
    _atexit.register(lambda: _shutil.rmtree(_TEST_DB_DIR, ignore_errors=True))

# The image cache has the same hazard as the DBs, and it sits OUTSIDE the
# READY block on purpose: a test file that sets DATABASE_PATH + READY itself
# skips the block above, and it must still not touch storage/image_cache.
# get_image_cache() resolves that dir from config (the repo), so any test
# reaching /api/video/img or /api/image-cache/* wrote 1-byte fakes into the
# developer's live cache — from WSL, a second sqlite writer on a WAL the
# Windows server had open. That corrupted Boulder's index on Sept 15 2026.
if not _os.environ.get('SOULSYNC_IMAGE_CACHE_DIR'):
    _TEST_IMAGE_CACHE_DIR = _tempfile.mkdtemp(prefix='soulsync-test-imagecache-')
    _os.environ['SOULSYNC_IMAGE_CACHE_DIR'] = _TEST_IMAGE_CACHE_DIR
    _atexit.register(lambda: _shutil.rmtree(_TEST_IMAGE_CACHE_DIR, ignore_errors=True))

# the server activity poster cache (core/server_activity/images.py) the same
# way: without this a test reaching the proxy would write into storage/.
if not _os.environ.get('SOULSYNC_SA_IMAGE_DIR'):
    _TEST_SA_IMAGE_DIR = _tempfile.mkdtemp(prefix='soulsync-test-saimages-')
    _os.environ['SOULSYNC_SA_IMAGE_DIR'] = _TEST_SA_IMAGE_DIR
    _atexit.register(lambda: _shutil.rmtree(_TEST_SA_IMAGE_DIR, ignore_errors=True))

# songs converted for browsers (core/player/song_convert.py) live beside the
# music database; a test file that sets its own DATABASE_PATH must still not
# write converted songs next to the developer's live databases
if not _os.environ.get('SOULSYNC_SONG_CACHE_DIR'):
    _TEST_SONG_CACHE_DIR = _tempfile.mkdtemp(prefix='soulsync-test-songcache-')
    _os.environ['SOULSYNC_SONG_CACHE_DIR'] = _TEST_SONG_CACHE_DIR
    _atexit.register(lambda: _shutil.rmtree(_TEST_SONG_CACHE_DIR, ignore_errors=True))

# the logs too: web_server and acoustid_client log to logging.path, which the
# test config leaves at the default logs/app.log in the checkout. every run
# wrote its errors into the developer's live log and, from WSL, rotated the
# file the windows server held open. Same pattern as the image cache.
if not _os.environ.get('SOULSYNC_LOG_FILE'):
    _TEST_LOG_DIR = _tempfile.mkdtemp(prefix='soulsync-test-logs-')
    _os.environ['SOULSYNC_LOG_FILE'] = _os.path.join(_TEST_LOG_DIR, 'app.log')
    _atexit.register(lambda: _shutil.rmtree(_TEST_LOG_DIR, ignore_errors=True))

# the audiobook db had the same gap: its own path (AUDIOBOOK_DATABASE_PATH,
# default database/audiobooks.db) was never redirected, so any test importing
# web_server started the audiobook download monitor against the real file
# (seen Oct 1 2026 as "Audiobook download tick failed: disk I/O error", the
# WSL lock being the only thing in the way). outside the READY block for the
# same reason as the image cache.
if not _os.environ.get('AUDIOBOOK_DATABASE_PATH'):
    _TEST_AUDIOBOOK_DIR = _tempfile.mkdtemp(prefix='soulsync-test-audiobooks-')
    _os.environ['AUDIOBOOK_DATABASE_PATH'] = _os.path.join(_TEST_AUDIOBOOK_DIR, 'test_audiobooks.db')
    _atexit.register(lambda: _shutil.rmtree(_TEST_AUDIOBOOK_DIR, ignore_errors=True))

# covers and avatars default to ./storage under the checkout. the nightly docker
# build runs right after the suite in the same checkout, so a test that made a
# cover shipped storage/playlist_covers in the image, owned by uid 1000, and it
# stayed unwritable for anyone running another PUID (SeadogsBooty, PUID 1026).
# covers get their own folder per test (see _isolated_cover_dir below):
# cover_dir() reads the env before a test's own base_dir, so one shared folder
# would let one test's preview-1.webp leak into the next.
for _var, _prefix in (('SOULSYNC_PLAYLIST_COVER_DIR', 'soulsync-test-covers-'),
                      ('SOULSYNC_AVATAR_DIR', 'soulsync-test-avatars-')):
    if not _os.environ.get(_var):
        _dir = _tempfile.mkdtemp(prefix=_prefix)
        _os.environ[_var] = _dir
        _atexit.register(lambda d=_dir: _shutil.rmtree(d, ignore_errors=True))
_COVER_ROOT = _os.environ['SOULSYNC_PLAYLIST_COVER_DIR']
_cover_seq = iter(range(1, 10 ** 9))

import copy
import os as _os
import pytest
import sys
import tempfile as _tempfile2
import threading
import time
from flask import Flask, jsonify
from flask_socketio import SocketIO, join_room, leave_room

# the real settings module, on the isolated test config set above, before any
# test module is collected. ~25 test files install a stub ``core.settings``
# (every key answers its default) when the real one isn't imported yet, and
# collection runs their module code for the whole run: one stub swapped the
# settings out under every later test in that process (a reorganize run of
# tests/library2 named every file with the default template), so those
# passed alone and failed together.
import core.settings  # noqa: E402,F401

# the server ends programs that a killed one left running, whatever computer
# it's on. in the tests it sees none at all: a mistake in it, made on purpose
# to see a test fail, ended nearly every program on Boulder's PC. its own tests
# name the ones they started (tests/test_child_processes_2980.py).
import core.child_processes  # noqa: E402

core.child_processes._programs = lambda: []

# "last seen" is written behind the answer (utils/behind.py). a test looks at
# the row right after, and no thread may write to a database that's gone
import utils.behind  # noqa: E402

utils.behind.RIGHT_AWAY = True


@pytest.fixture(autouse=True)
def _games_saves_in_a_temp_folder(tmp_path_factory, monkeypatch):
    """a games library with no saves folder set wrote its saves under the
    repo's own config/games_saves: every test gets a temp one instead"""
    import core.data_dir as _data_dir
    import core.games.saves as _saves
    folder = str(tmp_path_factory.mktemp("games_saves"))
    monkeypatch.setattr(_saves, "DEFAULT_SAVES_DIR", folder)
    # the default is the data folder's games_saves now (core/data_dir.py)
    monkeypatch.setattr(_data_dir, "games_saves_dir", lambda: folder)


@pytest.fixture(autouse=True)
def _background_work_never_pauses():
    """background jobs run through the governor (core/background_work); under a
    busy test run the real one would pause their ffmpeg on the machine's load.
    a test that wants the real thing builds its own Governor."""
    from core.background_work import governor as _gov
    before = _gov._governor
    _gov.set_governor(_gov.never_pauses())
    yield
    _gov.set_governor(before)


def symlinks_supported() -> bool:
    """True when the host can create symlinks (often false on Windows without Developer Mode)."""
    try:
        with _tempfile2.TemporaryDirectory() as d:
            target = _os.path.join(d, "target")
            link = _os.path.join(d, "link")
            with open(target, "w", encoding="utf-8"):
                pass
            _os.symlink("target", link)
            return _os.path.islink(link) and _os.readlink(link) == "target"
    except (OSError, NotImplementedError):
        return False


requires_symlinks = pytest.mark.skipif(
    not symlinks_supported(),
    reason="host OS cannot create symlinks (common on Windows without Developer Mode)",
)


# ---------------------------------------------------------------------------
# Fake state that mirrors the real web_server.py module-level globals
# ---------------------------------------------------------------------------

_DEFAULT_STATUS_CACHE = {
    'metadata_source': {'connected': True, 'response_time': 12.5, 'source': 'spotify'},
    'spotify': {'connected': True, 'authenticated': True, 'rate_limited': False, 'rate_limit': None, 'post_ban_cooldown': None},
    'media_server': {'connected': True, 'response_time': 8.1, 'type': 'plex'},
    'soulseek': {'connected': True, 'response_time': 5.3, 'source': 'soulseek'},
}

_DEFAULT_WATCHLIST_STATE = {
    'count': 7,
    'next_run_in_seconds': 3600,
}

# Phase 2: Dashboard state defaults
_DEFAULT_SYSTEM_STATS = {
    'active_downloads': 2,
    'finished_downloads': 15,
    'download_speed': '1.2 MB/s',
    'active_syncs': 1,
    'uptime': '2:30:00',
    'memory_usage': '45.2%',
}

_DEFAULT_DB_STATS = {
    'artists': 350,
    'albums': 1200,
    'tracks': 14500,
    'database_size_mb': 48.75,
    'server_source': 'plex',
    'last_full_refresh': '2026-03-01T12:00:00',
}

_DEFAULT_WISHLIST_COUNT = {
    'count': 5,
}

# Phase 3: Enrichment worker state defaults
_ENRICHMENT_COMMON = {
    'enabled': True, 'running': True, 'paused': False, 'idle': False,
    'current_item': {'name': 'Pink Floyd', 'type': 'artist'},
    'stats': {'matched': 10, 'not_found': 2, 'pending': 50, 'errors': 0},
    'progress': {
        'artists': {'matched': 10, 'total': 50, 'percent': 20},
        'albums': {'matched': 0, 'total': 100, 'percent': 0},
        'tracks': {'matched': 0, 'total': 500, 'percent': 0},
    }
}

_DEFAULT_ENRICHMENT_STATUS = {
    'musicbrainz': copy.deepcopy(_ENRICHMENT_COMMON),
    'audiodb': copy.deepcopy(_ENRICHMENT_COMMON),
    'deezer': copy.deepcopy(_ENRICHMENT_COMMON),
    'jiosaavn': copy.deepcopy(_ENRICHMENT_COMMON),
    'spotify-enrichment': {**copy.deepcopy(_ENRICHMENT_COMMON), 'authenticated': True},
    'itunes-enrichment': copy.deepcopy(_ENRICHMENT_COMMON),
    'hydrabase': {
        'enabled': True, 'running': True, 'paused': False,
        'queue_size': 12, 'stats': {'sent': 100, 'dropped': 2, 'errors': 0},
    },
    'repair': {
        'enabled': True, 'running': True, 'paused': False, 'idle': False,
        'current_item': {'name': 'song.mp3', 'type': 'track'},
        'stats': {'scanned': 50, 'repaired': 3, 'skipped': 10, 'errors': 0, 'pending': 150},
        'progress': {
            'tracks': {'checked': 50, 'total': 200, 'percent': 25, 'repaired': 3},
        }
    },
}

# Phase 4: Tool progress state defaults
_DEFAULT_STREAM_STATE = {
    "status": "loading", "progress": 45,
    "track_info": {"artist": "Pink Floyd", "title": "Comfortably Numb"},
    "error_message": None,
}

_DEFAULT_DUPLICATE_CLEANER_STATE = {
    "status": "running", "phase": "Scanning...", "progress": 50,
    "files_scanned": 500, "total_files": 1000, "duplicates_found": 10,
    "deleted": 5, "space_freed": 52428800, "error_message": "",
}

_DEFAULT_RETAG_STATE = {
    "status": "running", "phase": "Retagging...", "progress": 25,
    "current_track": "song.mp3", "total_tracks": 200, "processed": 50,
    "error_message": "",
}

_DEFAULT_DB_UPDATE_STATE = {
    "status": "running", "phase": "Updating...", "progress": 40,
    "current_item": "Pink Floyd", "processed": 40, "total": 100,
    "error_message": "", "removed_artists": 0, "removed_albums": 0, "removed_tracks": 0,
}

_DEFAULT_METADATA_STATE = {
    "status": "running", "current_artist": "Pink Floyd",
    "processed": 10, "total": 50, "percentage": 20.0,
    "successful": 9, "failed": 1, "started_at": None, "completed_at": None,
    "error": None, "refresh_interval_days": 30,
}

_DEFAULT_LOGS_ACTIVITIES = [
    {"icon": "\U0001f3b5", "title": "Download Complete", "subtitle": "Artist - Song", "time": "Now"},
]

# Phase 5: Sync/Discovery/Scan state defaults
_DEFAULT_SYNC_STATES = {
    'test-playlist-1': {
        'status': 'syncing',
        'progress': {
            'total_tracks': 11, 'matched_tracks': 5, 'failed_tracks': 1,
            'progress': 45, 'current_step': 'Matching...', 'current_track': 'Test Song',
        },
        'playlist_id': 'test-playlist-1', 'playlist_name': 'Test Playlist',
    },
    # Phase 6: Platform-specific sync IDs
    'tidal_test-tidal-1': {
        'status': 'syncing',
        'progress': {
            'total_tracks': 8, 'matched_tracks': 3, 'failed_tracks': 0,
            'progress': 37, 'current_step': 'Matching...', 'current_track': 'Tidal Song',
        },
        'playlist_id': 'tidal_test-tidal-1', 'playlist_name': 'Tidal Test Playlist',
    },
    'youtube_test-yt-hash': {
        'status': 'syncing',
        'progress': {
            'total_tracks': 10, 'matched_tracks': 4, 'failed_tracks': 1,
            'progress': 50, 'current_step': 'Matching...', 'current_track': 'YT Song',
        },
        'playlist_id': 'youtube_test-yt-hash', 'playlist_name': 'YouTube Test Playlist',
    },
    'beatport_sync_test-bp-hash_1234': {
        'status': 'syncing',
        'progress': {
            'total_tracks': 15, 'matched_tracks': 7, 'failed_tracks': 2,
            'progress': 60, 'current_step': 'Matching...', 'current_track': 'BP Song',
        },
        'playlist_id': 'beatport_sync_test-bp-hash_1234', 'playlist_name': 'Beatport Test Chart',
    },
    'listenbrainz_test-lb-mbid': {
        'status': 'syncing',
        'progress': {
            'total_tracks': 12, 'matched_tracks': 6, 'failed_tracks': 0,
            'progress': 50, 'current_step': 'Matching...', 'current_track': 'LB Song',
        },
        'playlist_id': 'listenbrainz_test-lb-mbid', 'playlist_name': 'ListenBrainz Test Playlist',
    },
}

_DEFAULT_DISCOVERY_STATES = {
    'tidal': {
        'test-tidal-1': {
            'phase': 'discovering', 'status': 'running',
            'discovery_progress': 50, 'spotify_matches': 5, 'spotify_total': 10,
            'discovery_results': [
                {'tidal_track': {'name': 'Song A', 'artists': ['Artist A']},
                 'status': 'found', 'status_class': 'found',
                 'spotify_data': {'name': 'Song A', 'artists': ['Artist A'], 'album': 'Album A'},
                 'spotify_id': 'sp1', 'manual_match': False},
            ],
        }
    },
    'youtube': {
        'test-yt-hash': {
            'phase': 'discovering', 'status': 'running',
            'discovery_progress': 30, 'spotify_matches': 3, 'spotify_total': 10,
            'discovery_results': [
                {'index': 0, 'yt_track': 'Song B', 'yt_artist': 'Artist B',
                 'status': 'Found', 'status_class': 'found',
                 'spotify_track': 'Song B', 'spotify_artist': 'Artist B',
                 'spotify_album': 'Album B'},
            ],
        }
    },
    'beatport': {},
    'listenbrainz': {},
}

_DEFAULT_WATCHLIST_SCAN_STATE = {
    'status': 'scanning',
    'current_artist_name': 'Pink Floyd', 'current_album': 'Dark Side',
    'current_track_name': 'Money',
    'current_artist_image_url': '', 'current_album_image_url': '',
    'current_phase': 'scanning', 'recent_wishlist_additions': [],
}

_DEFAULT_MEDIA_SCAN_STATE = {
    'is_scanning': True, 'status': 'scanning',
    'progress_message': 'Scanning library...',
}

_DEFAULT_WISHLIST_STATS = {
    'is_auto_processing': False,
    'next_run_in_seconds': 120,
}

_status_cache = copy.deepcopy(_DEFAULT_STATUS_CACHE)
watchlist_state = copy.deepcopy(_DEFAULT_WATCHLIST_STATE)
download_batches = {}   # batch_id -> {phase, tasks, ...}
tasks_lock = threading.Lock()

# Phase 2: Dashboard state
system_stats = copy.deepcopy(_DEFAULT_SYSTEM_STATS)
activity_feed = []
activity_feed_lock = threading.Lock()
db_stats = copy.deepcopy(_DEFAULT_DB_STATS)
wishlist_count = copy.deepcopy(_DEFAULT_WISHLIST_COUNT)

# Phase 3: Enrichment worker state
enrichment_status = copy.deepcopy(_DEFAULT_ENRICHMENT_STATUS)

# Phase 4: Tool progress state
stream_state = copy.deepcopy(_DEFAULT_STREAM_STATE)
duplicate_cleaner_state = copy.deepcopy(_DEFAULT_DUPLICATE_CLEANER_STATE)
retag_state = copy.deepcopy(_DEFAULT_RETAG_STATE)
db_update_state = copy.deepcopy(_DEFAULT_DB_UPDATE_STATE)
metadata_update_state = copy.deepcopy(_DEFAULT_METADATA_STATE)
logs_activities = copy.deepcopy(_DEFAULT_LOGS_ACTIVITIES)

# Phase 5: Sync/Discovery/Scan state
sync_states = copy.deepcopy(_DEFAULT_SYNC_STATES)
sync_lock = threading.Lock()
discovery_states = copy.deepcopy(_DEFAULT_DISCOVERY_STATES)
watchlist_scan_state = copy.deepcopy(_DEFAULT_WATCHLIST_SCAN_STATE)
media_scan_state = copy.deepcopy(_DEFAULT_MEDIA_SCAN_STATE)
wishlist_stats_state = copy.deepcopy(_DEFAULT_WISHLIST_STATS)


# ---------------------------------------------------------------------------
# Helpers (same signatures as real web_server.py)
# ---------------------------------------------------------------------------

def _build_status_payload():
    return {
        'metadata_source': dict(_status_cache['metadata_source']),
        'spotify': dict(_status_cache['spotify']),
        'media_server': dict(_status_cache['media_server']),
        'soulseek': dict(_status_cache['soulseek']),
        'active_media_server': _status_cache['media_server'].get('type', 'plex'),
    }


def _build_watchlist_count_payload():
    return {
        'success': True,
        'count': watchlist_state['count'],
        'next_run_in_seconds': watchlist_state['next_run_in_seconds'],
    }


def _build_batch_status_data(batch_id, batch):
    """Simplified version — real one is ~200 lines."""
    return {
        'phase': batch.get('phase', 'downloading'),
        'tasks': batch.get('tasks', []),
        'active_count': batch.get('active_count', 0),
        'max_concurrent': batch.get('max_concurrent', 3),
        'playlist_id': batch.get('playlist_id', ''),
        'playlist_name': batch.get('playlist_name', ''),
    }


# Phase 2 helpers

def _build_system_stats():
    return dict(system_stats)


def _build_activity_feed_payload():
    with activity_feed_lock:
        return {'activities': list(activity_feed[-10:][::-1])}


def _build_db_stats():
    return dict(db_stats)


def _build_wishlist_count_payload():
    return dict(wishlist_count)


# Phase 3 helpers

def _build_enrichment_status(worker_name):
    return copy.deepcopy(enrichment_status.get(worker_name, {}))

ENRICHMENT_WORKERS = [
    'musicbrainz', 'audiodb', 'deezer', 'jiosaavn',
    'spotify-enrichment', 'itunes-enrichment',
    'hydrabase', 'repair',
]

ENRICHMENT_ENDPOINTS = {
    'musicbrainz': '/api/enrichment/musicbrainz/status',
    'audiodb': '/api/enrichment/audiodb/status',
    'deezer': '/api/enrichment/deezer/status',
    'jiosaavn': '/api/enrichment/jiosaavn/status',
    'spotify-enrichment': '/api/enrichment/spotify/status',
    'itunes-enrichment': '/api/enrichment/itunes/status',
    'hydrabase': '/api/hydrabase-worker/status',
    'repair': '/api/repair/status',
}

# Phase 4 helpers

TOOL_NAMES = [
    'stream', 'duplicate-cleaner',
    'retag', 'db-update', 'metadata', 'logs',
]

TOOL_ENDPOINTS = {
    'stream': '/api/stream/status',
    'duplicate-cleaner': '/api/duplicate-cleaner/status',
    'retag': '/api/retag/status',
    'db-update': '/api/database/update/status',
    'metadata': '/api/metadata/status',
    'logs': '/api/logs',
}


def _build_stream_status():
    return {
        "status": stream_state["status"],
        "progress": stream_state["progress"],
        "track_info": stream_state["track_info"],
        "error_message": stream_state["error_message"],
    }


def _build_duplicate_cleaner_status():
    state_copy = duplicate_cleaner_state.copy()
    state_copy["space_freed_mb"] = duplicate_cleaner_state["space_freed"] / (1024 * 1024)
    return state_copy


def _build_retag_status():
    return dict(retag_state)


def _build_db_update_status():
    return dict(db_update_state)


def _build_metadata_status():
    state_copy = metadata_update_state.copy()
    if state_copy.get('started_at'):
        state_copy['started_at'] = state_copy['started_at'].isoformat()
    if state_copy.get('completed_at'):
        state_copy['completed_at'] = state_copy['completed_at'].isoformat()
    return {"success": True, "status": state_copy}


def _build_logs():
    recent = logs_activities[-50:][::-1]
    formatted = []
    for a in recent:
        ts = a.get('time', 'Unknown')
        icon = a.get('icon', '\u2022')
        title = a.get('title', 'Activity')
        sub = a.get('subtitle', '')
        formatted.append(f"[{ts}] {icon} {title} - {sub}" if sub else f"[{ts}] {icon} {title}")
    if not formatted:
        formatted = ["No recent activity.", "Sync and download operations..."]
    return {'logs': formatted}


def _build_tool_status(tool_name):
    """Dispatcher that returns the correct status payload for any tool."""
    builders = {
        'stream': _build_stream_status,
        'duplicate-cleaner': _build_duplicate_cleaner_status,
        'retag': _build_retag_status,
        'db-update': _build_db_update_status,
        'metadata': _build_metadata_status,
        'logs': _build_logs,
    }
    return builders[tool_name]()


# Phase 5 helpers

SYNC_ENDPOINTS = {
    'sync': '/api/sync/status/test-playlist-1',
    # Phase 6: Platform-specific sync endpoints (use generic sync status)
    'tidal_sync': '/api/sync/status/tidal_test-tidal-1',
    'youtube_sync': '/api/sync/status/youtube_test-yt-hash',
    'beatport_sync': '/api/sync/status/beatport_sync_test-bp-hash_1234',
    'listenbrainz_sync': '/api/sync/status/listenbrainz_test-lb-mbid',
}

DISCOVERY_ENDPOINTS = {
    'tidal': '/api/tidal/discovery/status/test-tidal-1',
    'youtube': '/api/youtube/discovery/status/test-yt-hash',
}

SCAN_ENDPOINTS = {
    'watchlist': '/api/watchlist/scan/status',
    'media': '/api/scan/status',
    'wishlist_stats': '/api/wishlist/stats',
}


def _build_sync_status(playlist_id):
    with sync_lock:
        state = sync_states.get(playlist_id, {})
        return dict(state) if state else {'status': 'not_found'}


def _build_discovery_status(platform, pid):
    states = discovery_states.get(platform, {})
    state = states.get(pid, {})
    if not state:
        return {'error': 'Not found'}
    return {
        'phase': state.get('phase'),
        'status': state.get('status', 'unknown'),
        'progress': state.get('discovery_progress', 0),
        'spotify_matches': state.get('spotify_matches', 0),
        'spotify_total': state.get('spotify_total', 0),
        'results': state.get('discovery_results', []),
        'complete': state.get('phase') == 'discovered',
    }


def _build_watchlist_scan_status():
    return {"success": True, **watchlist_scan_state}


def _build_media_scan_status():
    return {"success": True, "status": dict(media_scan_state)}


def _build_wishlist_stats():
    return dict(wishlist_stats_state)


# Shared reference for socketio — set during test_app fixture
_test_socketio = None


def add_activity_item(icon, title, subtitle, time_ago="Now", show_toast=True):
    """Mirrors web_server.py's add_activity_item with instant toast push."""
    activity_item = {
        'icon': icon,
        'title': title,
        'subtitle': subtitle,
        'time': time_ago,
        'timestamp': time.time(),
        'show_toast': show_toast,
    }
    with activity_feed_lock:
        activity_feed.append(activity_item)
        if len(activity_feed) > 20:
            activity_feed.pop(0)

    # Instant toast push via WebSocket
    if show_toast and _test_socketio is not None:
        try:
            _test_socketio.emit('dashboard:toast', activity_item)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def test_app():
    """Create a minimal Flask + SocketIO app that mirrors Phase 1+2 endpoints."""
    global _test_socketio

    app = Flask(__name__)
    app.config['TESTING'] = True
    app.start_time = time.time()
    socketio = SocketIO(app, async_mode='threading', cors_allowed_origins='*')
    _test_socketio = socketio

    # --- Phase 1 HTTP endpoints ---

    @app.route('/status')
    def get_status():
        return jsonify(_build_status_payload())

    @app.route('/api/watchlist/count')
    def get_watchlist_count_endpoint():
        return jsonify(_build_watchlist_count_payload())

    @app.route('/api/download_status/batch')
    def get_batched_download_statuses():
        from flask import request
        requested_ids = request.args.getlist('batch_ids')
        response = {'batches': {}}
        with tasks_lock:
            target = {bid: b for bid, b in download_batches.items()
                      if not requested_ids or bid in requested_ids}
            for bid, batch in target.items():
                response['batches'][bid] = _build_batch_status_data(bid, batch)
        response['metadata'] = {
            'total_batches': len(response['batches']),
            'requested_batch_ids': requested_ids,
            'timestamp': time.time(),
        }
        return jsonify(response)

    # --- Phase 2 HTTP endpoints ---

    @app.route('/api/system/stats')
    def get_system_stats():
        try:
            return jsonify(_build_system_stats())
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/activity/feed')
    def get_activity_feed():
        try:
            return jsonify(_build_activity_feed_payload())
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/activity/toasts')
    def get_recent_toasts():
        try:
            current_time = time.time()
            with activity_feed_lock:
                recent_toasts = [
                    a for a in activity_feed
                    if a.get('show_toast', True) and
                       (current_time - a.get('timestamp', 0)) <= 10
                ]
            return jsonify({'toasts': recent_toasts})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/database/stats')
    def get_database_stats():
        try:
            return jsonify(_build_db_stats())
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/wishlist/count')
    def get_wishlist_count_api():
        try:
            return jsonify(_build_wishlist_count_payload())
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    # --- Phase 3 HTTP endpoints (enrichment workers) ---

    @app.route('/api/enrichment/musicbrainz/status')
    def musicbrainz_status():
        return jsonify(_build_enrichment_status('musicbrainz'))

    @app.route('/api/enrichment/audiodb/status')
    def audiodb_status():
        return jsonify(_build_enrichment_status('audiodb'))

    @app.route('/api/enrichment/deezer/status')
    def deezer_status():
        return jsonify(_build_enrichment_status('deezer'))

    @app.route('/api/enrichment/spotify/status')
    def spotify_enrichment_status():
        return jsonify(_build_enrichment_status('spotify-enrichment'))

    @app.route('/api/enrichment/itunes/status')
    def itunes_enrichment_status():
        return jsonify(_build_enrichment_status('itunes-enrichment'))

    @app.route('/api/hydrabase-worker/status')
    def hydrabase_worker_status():
        return jsonify(_build_enrichment_status('hydrabase'))

    @app.route('/api/repair/status')
    def repair_status():
        return jsonify(_build_enrichment_status('repair'))

    # --- Phase 4 HTTP endpoints (tool progress) ---

    @app.route('/api/stream/status')
    def stream_status_endpoint():
        return jsonify(_build_stream_status())

    @app.route('/api/duplicate-cleaner/status')
    def duplicate_cleaner_status_endpoint():
        return jsonify(_build_duplicate_cleaner_status())

    @app.route('/api/retag/status')
    def retag_status_endpoint():
        return jsonify(_build_retag_status())

    @app.route('/api/database/update/status')
    def db_update_status_endpoint():
        return jsonify(_build_db_update_status())

    @app.route('/api/metadata/status')
    def metadata_status_endpoint():
        return jsonify(_build_metadata_status())

    @app.route('/api/logs')
    def logs_endpoint():
        return jsonify(_build_logs())

    # --- Phase 5 HTTP endpoints (sync/discovery/scan) ---

    @app.route('/api/sync/status/<playlist_id>')
    def sync_status_endpoint(playlist_id):
        status = _build_sync_status(playlist_id)
        if status.get('status') == 'not_found':
            return jsonify({'error': 'Sync not found'}), 404
        return jsonify(status)

    @app.route('/api/tidal/discovery/status/<playlist_id>')
    def tidal_discovery_status_endpoint(playlist_id):
        return jsonify(_build_discovery_status('tidal', playlist_id))

    @app.route('/api/youtube/discovery/status/<url_hash>')
    def youtube_discovery_status_endpoint(url_hash):
        return jsonify(_build_discovery_status('youtube', url_hash))

    @app.route('/api/beatport/discovery/status/<url_hash>')
    def beatport_discovery_status_endpoint(url_hash):
        return jsonify(_build_discovery_status('beatport', url_hash))

    @app.route('/api/listenbrainz/discovery/status/<playlist_mbid>')
    def listenbrainz_discovery_status_endpoint(playlist_mbid):
        return jsonify(_build_discovery_status('listenbrainz', playlist_mbid))

    @app.route('/api/watchlist/scan/status')
    def watchlist_scan_status_endpoint():
        return jsonify(_build_watchlist_scan_status())

    @app.route('/api/scan/status')
    def media_scan_status_endpoint():
        return jsonify(_build_media_scan_status())

    @app.route('/api/wishlist/stats')
    def wishlist_stats_endpoint():
        return jsonify(_build_wishlist_stats())

    # --- Phase 1 WebSocket background emitters ---

    def _emit_service_status_loop():
        while True:
            socketio.sleep(10)
            try:
                socketio.emit('status:update', _build_status_payload())
            except Exception:
                pass

    def _emit_watchlist_count_loop():
        while True:
            socketio.sleep(30)
            try:
                socketio.emit('watchlist:count', _build_watchlist_count_payload())
            except Exception:
                pass

    def _emit_download_status_loop():
        while True:
            socketio.sleep(2)
            try:
                with tasks_lock:
                    for bid, batch in download_batches.items():
                        try:
                            socketio.emit('downloads:batch_update', {
                                'batch_id': bid,
                                'data': _build_batch_status_data(bid, batch),
                            }, room=f'batch:{bid}')
                        except Exception:
                            pass
            except Exception:
                pass

    # --- Phase 2 WebSocket background emitters ---

    def _emit_system_stats_loop():
        while True:
            socketio.sleep(10)
            try:
                socketio.emit('dashboard:stats', _build_system_stats())
            except Exception:
                pass

    def _emit_activity_feed_loop():
        while True:
            socketio.sleep(5)
            try:
                socketio.emit('dashboard:activity', _build_activity_feed_payload())
            except Exception:
                pass

    def _emit_db_stats_loop():
        while True:
            socketio.sleep(30)
            try:
                socketio.emit('dashboard:db_stats', _build_db_stats())
            except Exception:
                pass

    def _emit_wishlist_count_ws_loop():
        while True:
            socketio.sleep(30)
            try:
                socketio.emit('dashboard:wishlist_count', _build_wishlist_count_payload())
            except Exception:
                pass

    # Note: Toasts emit instantly from add_activity_item() — no timer needed

    # --- Phase 3 WebSocket background emitter ---

    def _emit_enrichment_status_loop():
        while True:
            socketio.sleep(2)
            for name in ENRICHMENT_WORKERS:
                try:
                    status = _build_enrichment_status(name)
                    if status:
                        socketio.emit(f'enrichment:{name}', status)
                except Exception:
                    pass

    # --- Phase 4 WebSocket background emitter ---

    def _emit_tool_progress_loop():
        while True:
            socketio.sleep(1)
            for name in TOOL_NAMES:
                try:
                    status = _build_tool_status(name)
                    if status:
                        socketio.emit(f'tool:{name}', status)
                except Exception:
                    pass

    # --- Phase 5 WebSocket background emitters ---

    def _emit_sync_progress_loop():
        while True:
            socketio.sleep(1)
            try:
                with sync_lock:
                    for pid, state in list(sync_states.items()):
                        try:
                            socketio.emit('sync:progress', {
                                'playlist_id': pid, **state
                            }, room=f'sync:{pid}')
                        except Exception:
                            pass
            except Exception:
                pass

    def _emit_discovery_progress_loop():
        while True:
            socketio.sleep(1)
            for platform in ['tidal', 'youtube', 'beatport', 'listenbrainz']:
                try:
                    states_dict = discovery_states.get(platform, {})
                    for pid, state in list(states_dict.items()):
                        try:
                            phase = state.get('phase', '')
                            if phase in ('', 'idle'):
                                continue
                            payload = {
                                'platform': platform,
                                'id': pid,
                                'phase': state.get('phase'),
                                'status': state.get('status', 'unknown'),
                                'progress': state.get('discovery_progress', 0),
                                'discovery_progress': state.get('discovery_progress', {}),
                                'spotify_matches': state.get('spotify_matches', 0),
                                'spotify_total': state.get('spotify_total', 0),
                                'results': state.get('discovery_results', state.get('results', [])),
                                'complete': state.get('phase') == 'discovered',
                            }
                            socketio.emit('discovery:progress', payload, room=f'discovery:{pid}')
                        except Exception:
                            pass
                except Exception:
                    pass

    def _emit_scan_status_loop():
        while True:
            socketio.sleep(2)
            try:
                socketio.emit('scan:watchlist', {"success": True, **watchlist_scan_state})
            except Exception:
                pass
            try:
                socketio.emit('scan:media', {"success": True, "status": dict(media_scan_state)})
            except Exception:
                pass
            try:
                socketio.emit('wishlist:stats', dict(wishlist_stats_state))
            except Exception:
                pass

    # --- Socket.IO event handlers ---

    @socketio.on('connect')
    def handle_connect():
        pass

    @socketio.on('disconnect')
    def handle_disconnect():
        pass

    @socketio.on('downloads:subscribe')
    def handle_download_subscribe(data):
        batch_ids = data.get('batch_ids', [])
        for bid in batch_ids:
            join_room(f'batch:{bid}')

    @socketio.on('downloads:unsubscribe')
    def handle_download_unsubscribe(data):
        batch_ids = data.get('batch_ids', [])
        for bid in batch_ids:
            leave_room(f'batch:{bid}')

    # Phase 5 subscribe/unsubscribe handlers
    @socketio.on('sync:subscribe')
    def handle_sync_subscribe(data):
        for pid in data.get('playlist_ids', []):
            join_room(f'sync:{pid}')

    @socketio.on('sync:unsubscribe')
    def handle_sync_unsubscribe(data):
        for pid in data.get('playlist_ids', []):
            leave_room(f'sync:{pid}')

    @socketio.on('discovery:subscribe')
    def handle_discovery_subscribe(data):
        for pid in data.get('ids', []):
            join_room(f'discovery:{pid}')

    @socketio.on('discovery:unsubscribe')
    def handle_discovery_unsubscribe(data):
        for pid in data.get('ids', []):
            leave_room(f'discovery:{pid}')

    # Start emitters (Phase 1 + Phase 2 + Phase 3 + Phase 4 + Phase 5)
    socketio.start_background_task(_emit_service_status_loop)
    socketio.start_background_task(_emit_watchlist_count_loop)
    socketio.start_background_task(_emit_download_status_loop)
    socketio.start_background_task(_emit_system_stats_loop)
    socketio.start_background_task(_emit_activity_feed_loop)
    socketio.start_background_task(_emit_db_stats_loop)
    socketio.start_background_task(_emit_wishlist_count_ws_loop)
    socketio.start_background_task(_emit_enrichment_status_loop)
    socketio.start_background_task(_emit_tool_progress_loop)
    socketio.start_background_task(_emit_sync_progress_loop)
    socketio.start_background_task(_emit_discovery_progress_loop)
    socketio.start_background_task(_emit_scan_status_loop)

    return app, socketio


@pytest.fixture
def flask_client(test_app):
    """Plain Flask test client (HTTP only)."""
    app, _socketio = test_app
    return app.test_client()


@pytest.fixture
def socketio_client(test_app):
    """Socket.IO test client (connects via WebSocket)."""
    app, socketio = test_app
    return socketio.test_client(app)


@pytest.fixture
def shared_state():
    """Provide direct references to the mutable state dicts AND helper functions.

    Using this fixture avoids import-path mismatches between pytest's
    auto-discovered conftest module and explicit ``from tests.conftest import …``."""
    return {
        # Phase 1 state
        'status_cache': _status_cache,
        'watchlist_state': watchlist_state,
        'download_batches': download_batches,
        'tasks_lock': tasks_lock,
        'build_status_payload': _build_status_payload,
        'build_watchlist_count_payload': _build_watchlist_count_payload,
        'build_batch_status_data': _build_batch_status_data,
        # Phase 2 state
        'system_stats': system_stats,
        'activity_feed': activity_feed,
        'activity_feed_lock': activity_feed_lock,
        'db_stats': db_stats,
        'wishlist_count': wishlist_count,
        'build_system_stats': _build_system_stats,
        'build_activity_feed_payload': _build_activity_feed_payload,
        'build_db_stats': _build_db_stats,
        'build_wishlist_count_payload_ws': _build_wishlist_count_payload,
        'add_activity_item': add_activity_item,
        # Phase 3 state
        'enrichment_status': enrichment_status,
        'build_enrichment_status': _build_enrichment_status,
        'enrichment_workers': ENRICHMENT_WORKERS,
        'enrichment_endpoints': ENRICHMENT_ENDPOINTS,
        # Phase 4 state
        'stream_state': stream_state,
        'duplicate_cleaner_state': duplicate_cleaner_state,
        'retag_state': retag_state,
        'db_update_state': db_update_state,
        'metadata_update_state': metadata_update_state,
        'logs_activities': logs_activities,
        'build_tool_status': _build_tool_status,
        'build_stream_status': _build_stream_status,
        'build_duplicate_cleaner_status': _build_duplicate_cleaner_status,
        'build_retag_status': _build_retag_status,
        'build_db_update_status': _build_db_update_status,
        'build_metadata_status': _build_metadata_status,
        'build_logs': _build_logs,
        'tool_names': TOOL_NAMES,
        'tool_endpoints': TOOL_ENDPOINTS,
        # Phase 5 state
        'sync_states': sync_states,
        'sync_lock': sync_lock,
        'discovery_states': discovery_states,
        'watchlist_scan_state': watchlist_scan_state,
        'media_scan_state': media_scan_state,
        'build_sync_status': _build_sync_status,
        'build_discovery_status': _build_discovery_status,
        'build_watchlist_scan_status': _build_watchlist_scan_status,
        'build_media_scan_status': _build_media_scan_status,
        'wishlist_stats_state': wishlist_stats_state,
        'build_wishlist_stats': _build_wishlist_stats,
        'sync_endpoints': SYNC_ENDPOINTS,
        'discovery_endpoints': DISCOVERY_ENDPOINTS,
        'scan_endpoints': SCAN_ENDPOINTS,
    }


@pytest.fixture(autouse=True)
def _acoustid_keys_hermetic(monkeypatch):
    """the acoustid user key is required from 1 january 2027 (#2318). the
    calendar must not decide a test: the cutoff sits far off unless a test
    moves it, and no soulsync application key leaks in from the env."""
    from datetime import date
    from core import acoustid_account
    monkeypatch.setattr(acoustid_account, "USER_KEY_REQUIRED_FROM", date(9999, 1, 1))
    monkeypatch.setattr(acoustid_account, "SOULSYNC_ACOUSTID_APP_KEY", "")
    monkeypatch.delenv(acoustid_account.APP_KEY_ENV, raising=False)
    acoustid_account._last_needs_log[0] = 0.0
    acoustid_account._last_call[0] = 0.0


@pytest.fixture(autouse=True)
def _fresh_usenet_shared_jobs():
    """the usenet plugin remembers which NZBs are in the client so a second
    track of the same release follows the first one's job (#2371). that lives
    per process: each test starts with none, or a reused url makes a test
    wait on an earlier test's job"""
    mod = sys.modules.get("core.download_plugins.usenet")
    jobs = getattr(mod, "_shared_jobs", None)
    if jobs is not None:
        jobs.clear()
    yield


@pytest.fixture(autouse=True)
def _repair_routes_get_their_worker_back():
    """a test that hands the repair routes a worker of its own (configure) left
    it there, and the next file in the process asked that one for its jobs"""
    mod = sys.modules.get("api.repair")
    names = ("_worker_getter", "fix_artist_image_url", "get_metadata_cache")
    # a thread of the last test may still be loading it: it has nothing to keep then
    was = {n: getattr(mod, n) for n in names if hasattr(mod, n)} if mod else {}
    yield
    for name, value in was.items():
        setattr(mod, name, value)


@pytest.fixture(autouse=True)
def _quality_profile_refresh_inline(monkeypatch):
    """the Quality page's wishlist refresh runs on a thread in the app; in
    tests it runs inline, so nothing touches a test's db after it ends."""
    from core.library2 import wishlist_mirror
    monkeypatch.setattr(wishlist_mirror, "RUN_INLINE", True)


@pytest.fixture(autouse=True)
def _no_cover_art_archive_probe(monkeypatch):
    """the artwork lookup asks the Cover Art Archive whether a release has a
    front cover (P2C-2). no test asks the real archive; the ones about that
    check set their own answer"""
    from core.library2 import provider_adapters
    monkeypatch.setattr(provider_adapters, "_caa_has_front", lambda scope, mbid: True)


@pytest.fixture(autouse=True)
def _no_scan_after_moves(monkeypatch):
    """a file that moves has the media server scan a little later, on a timer.
    in tests nobody is asked; the tests for that bring their own server"""
    from core.library import after_moves
    monkeypatch.setattr(after_moves, "_of_the_server", lambda name: None)


@pytest.fixture(autouse=True)
def _no_match_credit_fetch(monkeypatch):
    """a manual match fetches the new release's credits on a thread. in tests
    no provider is asked; the tests for that turn it back on."""
    from core.library2 import provider_credits
    monkeypatch.setattr(provider_credits, "ONLINE_REFRESH", False)


@pytest.fixture(autouse=True)
def _fresh_provider_cache_and_lastfm_key(monkeypatch):
    """the last.fm / listenbrainz / deezer answer cache and the remembered
    last.fm key refusal live per process. each test starts with neither, and
    nothing a test caches reaches the database."""
    from core import lastfm_client, lastfm_fallback, listenbrainz_public, provider_cache
    provider_cache.use_store(provider_cache.MemoryStore())
    lastfm_client.reset_key_state()
    # the free fallbacks ask deezer / listenbrainz / musicbrainz. no test asks
    # the real ones; the fallback tests set their own answers
    monkeypatch.setattr(lastfm_fallback, "_deezer_get", lambda *a, **k: None)
    monkeypatch.setattr(listenbrainz_public, "_get", lambda *a, **k: None)
    monkeypatch.setattr(listenbrainz_public, "artist_mbid", lambda *a, **k: None)
    # no saved listenbrainz token unless a test gives one; never the live
    # settings or profiles
    from core import listenbrainz_auth
    listenbrainz_auth.reset()
    monkeypatch.setattr(listenbrainz_auth, "_candidates", lambda: [])
    yield
    listenbrainz_auth.reset()
    lastfm_client.reset_key_state()
    provider_cache.use_store(provider_cache.MemoryStore())


@pytest.fixture(autouse=True)
def _fresh_soulseek_session_and_koito_probe():
    """the soulseek login state and the koito probe answers live per process.
    each test starts logged-in-unknown with nothing probed: a chat test that
    saw "logged out" must not park the next test's downloads."""
    from core import listenbrainz_client, soulseek_session
    soulseek_session._reset_for_tests()
    listenbrainz_client._KOITO_SERVERS.clear()
    listenbrainz_client._KNOWN_TOKENS.clear()
    yield
    soulseek_session._reset_for_tests()
    listenbrainz_client._KOITO_SERVERS.clear()
    listenbrainz_client._KNOWN_TOKENS.clear()


@pytest.fixture(autouse=True)
def _fresh_outage_breakers():
    """the outage breakers (core/outage.py) live per process. a test that
    fails some calls must not leave a service paused for the next test."""
    from core import outage
    outage.reset_all()
    yield
    outage.reset_all()


@pytest.fixture(autouse=True)
def _fresh_reconciler_name_misses():
    """the reconciler believes a file-name miss for a few minutes; each test
    starts without one from another test"""
    from core.acquisition import reconciler
    reconciler._NAME_MISSES.clear()


@pytest.fixture(autouse=True)
def _no_media_server_delete_roots(monkeypatch):
    """a delete preview counts the media server's music folders as roots. in
    tests no server is asked; the tests for that rule turn it back on."""
    from core.library2 import file_delete
    monkeypatch.setattr(file_delete, "MEDIA_SERVER_FOLDERS", False)
    file_delete._server_folders_cache.update(key=None, at=0.0, folders=[])


@pytest.fixture(autouse=True)
def _fresh_fold_index():
    """the folded-text index (database/fold_index) lives per database path for
    the process. tests reseed the same path, so each one starts with it empty."""
    from database import fold_index
    fold_index.clear()
    # a test writes then reads straight away; ask the table every time
    saved, fold_index.CHECK_SECONDS = fold_index.CHECK_SECONDS, 0.0
    # enrichment progress is a shared snapshot in production; exact here
    from core.library2 import worker_queue
    saved_ttl, worker_queue.PROGRESS_SNAPSHOT_TTL = worker_queue.PROGRESS_SNAPSHOT_TTL, 0.0
    saved_pending_ttl, worker_queue.PENDING_COUNT_TTL = worker_queue.PENDING_COUNT_TTL, 0.0
    # the mirror outbox's background drainer would outlive the test's database
    from core.library2 import mirror_outbox as _mirror_outbox
    saved_bg_drain, _mirror_outbox.BACKGROUND_DRAIN = _mirror_outbox.BACKGROUND_DRAIN, False
    # the metasync depot's background network asker: same reason
    from core import metasync_depot as _metasync_depot
    saved_bg_ask, _metasync_depot.BACKGROUND_ASK = _metasync_depot.BACKGROUND_ASK, False
    worker_queue._reset_progress_snapshots()
    worker_queue._NEW_CURSOR.clear()
    worker_queue._NEW_IDLE.clear()
    # library membership ids are kept per file between requests; test files are reused
    from core.library2 import member_version
    member_version.clear()
    # the owned genre shares are cached per database for 10 minutes; exact here
    from database.music_database import MusicDatabase
    MusicDatabase._owned_genres_cache.clear()
    saved_genres_ttl, MusicDatabase._OWNED_GENRES_TTL = MusicDatabase._OWNED_GENRES_TTL, 0.0
    # the quarantine list's artist name maps are kept per database too
    MusicDatabase._quarantine_name_maps.clear()
    saved_quarantine_ttl, MusicDatabase._QUARANTINE_NAME_MAPS_TTL = MusicDatabase._QUARANTINE_NAME_MAPS_TTL, 0.0
    # which profiles keep a library of their own is cached per process. a test
    # that set some up left it filled for the next test on the same xdist
    # worker, which then filtered by library and read tables it doesn't have
    from core.library_scope import invalidate_library_scope_cache
    invalidate_library_scope_cache()
    # cache hits write their access stats on a timer; in tests, right away
    from core.metadata import cache as metadata_cache
    saved_touch, metadata_cache._TOUCH_FLUSH_SECONDS = metadata_cache._TOUCH_FLUSH_SECONDS, 0.0
    # naming never asks musicbrainz in tests; the tests of that ask turn it on
    from core.imports import artist_facts as _artist_facts
    saved_online, _artist_facts.ONLINE_LOOKUP = _artist_facts.ONLINE_LOOKUP, False
    # nor does a mix look up who its seeds are like
    from core.personalized import recipe_circle as _recipe_circle
    saved_circle, _recipe_circle.ONLINE = _recipe_circle.ONLINE, False
    # and nothing downloads the taste map
    from core.discovery import taste_map as _taste_map
    saved_map, _taste_map.ONLINE = _taste_map.ONLINE, False
    # a title's page doesn't read a file on a thread
    from core.player import wake as _wake
    saved_wake, _wake.ON = _wake.ON, False
    _artist_facts.clear_cache()
    # the library's name for a download's artist (#2165) is cached for 30s;
    # one test's library must not name the next test's download
    from core.imports import library_names as _library_names
    _library_names.clear_cache()
    # the library's other names for an artist (#2222) are read into a map
    # kept per database; one test's artists must not answer the next one's
    from core.library2 import artist_equivalence as _artist_equivalence
    _artist_equivalence.clear_cache()
    saved_equivalence_ttl, _artist_equivalence.INDEX_TTL = _artist_equivalence.INDEX_TTL, 0.0
    yield
    _artist_equivalence.INDEX_TTL = saved_equivalence_ttl
    fold_index.CHECK_SECONDS = saved
    worker_queue.PROGRESS_SNAPSHOT_TTL = saved_ttl
    MusicDatabase._QUARANTINE_NAME_MAPS_TTL = saved_quarantine_ttl
    worker_queue.PENDING_COUNT_TTL = saved_pending_ttl
    _mirror_outbox.BACKGROUND_DRAIN = saved_bg_drain
    _metasync_depot.BACKGROUND_ASK = saved_bg_ask
    MusicDatabase._OWNED_GENRES_TTL = saved_genres_ttl
    metadata_cache._TOUCH_FLUSH_SECONDS = saved_touch
    _artist_facts.ONLINE_LOOKUP = saved_online
    _recipe_circle.ONLINE = saved_circle
    _taste_map.ONLINE = saved_map
    _wake.ON = saved_wake


def _open_databases():
    """the process-wide music database (the one get_database() answers with
    DATABASE_PATH), if this process already opened it. a test's private
    database can't carry state into the next test, and every temp file the
    session made stays in the instance map, so only this one is checked.
    never opens one: a test that didn't touch it leaves nothing to undo."""
    mod = sys.modules.get("database.music_database")
    if mod is None:
        return {}
    shared = _os.environ.get("DATABASE_PATH", "database/music_library.db")
    for (_thread, path), db in list(getattr(mod, "_database_instances", {}).items()):
        if path == shared:
            return {path: db}
    return {}


def _own_library_profiles(db):
    try:
        with db._get_connection() as conn:
            return {row[0] for row in conn.execute(
                "SELECT id FROM profiles WHERE library_mode = 'own'")}
    except Exception:  # noqa: BLE001 - no profiles table in this database
        return set()


@pytest.fixture(autouse=True)
def _own_libraries_end_with_the_test():
    """a profile a test switched to its own library goes back to shared after
    it. the profiles live in the process's test database, so one test's own
    library made every later test on that xdist worker read through library
    scopes (ci 42718976935: the reorganize job asked a None db for the
    library's owners, the findings inbox joined lib2_library_roots). profiles
    that were own before the test (a module fixture's) are left alone."""
    before = {path: _own_library_profiles(db) for path, db in _open_databases().items()}
    yield
    changed = False
    for path, db in _open_databases().items():
        added = _own_library_profiles(db) - before.get(path, set())
        if not added:
            continue
        marks = ",".join("?" * len(added))
        try:
            with db._get_connection() as conn:
                conn.execute(f"UPDATE profiles SET library_mode = 'shared', library_root = NULL "
                             f"WHERE id IN ({marks})", tuple(added))
                conn.commit()
            changed = True
        except Exception:  # noqa: BLE001, S110 - a closed or read-only test database
            pass
    if changed:
        from core.library_scope import invalidate_library_scope_cache
        invalidate_library_scope_cache()


@pytest.fixture(autouse=True, scope='session')
def _inert_youtube_date_enricher():
    """Neuter the YouTube date-enricher SINGLETON for the whole suite.

    Several video endpoints fire-and-forget `get_youtube_date_enricher().enqueue(...)`
    on every channel/follow request. Any endpoint test that doesn't stub it spawns
    the REAL background thread, which then makes LIVE yt-dlp/InnerTube requests to
    YouTube for the test's fake channel ids and writes to the shared default video
    DB — concurrently with whatever test runs next (caught live: CI stderr full of
    'ERROR: [youtube:tab] UC1/videos', and order-dependent KeyError failures in
    tests/video/test_youtube_tracking.py). Tests are not allowed to reach the
    network or share background writers — same rule as the DB/config isolation
    above.

    The singleton becomes a real enricher whose enqueue is a no-op (never spawns
    the thread), so pause()/resume()/stats() keep their real shapes for the
    status endpoints. Tests that exercise real enrichment construct
    YoutubeDateEnricher(db_factory=...) directly and are unaffected.
    """
    import core.video.youtube_enrichment as yt_enrich

    class _InertYoutubeEnricher(yt_enrich.YoutubeDateEnricher):
        def enqueue(self, channel_id, title=None):
            return None

    with yt_enrich._enricher_lock:
        yt_enrich._enricher = _InertYoutubeEnricher()
    yield


@pytest.fixture(autouse=True, scope='session')
def _inert_video_enrichment_engine():
    """Pre-build the video enrichment engine singleton WITHOUT starting its
    worker threads.

    get_video_enrichment_engine() lazily constructs the engine AND
    start_all()s its whole daemon fleet (TMDB/TVDB matcher workers + the
    RYD/SponsorBlock/fanart/OpenSubtitles/... backfill workers) on first use.
    The first test to touch any enrichment-adjacent endpoint therefore spawned
    background threads that ran for the REST of the suite: real network
    calls, writes to the shared default video DB, and stray time.sleep calls
    + ERROR logs that failed completely unrelated tests (CI: 'video backfill
    opensubtitles loop error' erupting inside test_config_save_retry).
    Same hermeticity rule as the YouTube date enricher above.

    The singleton becomes a REAL engine bound to the isolated session temp DB
    — every status/breakdown endpoint keeps working — just never started.
    Tests that want a specific engine still monkeypatch the getter or set
    engine._engine themselves; reset_state below re-installs this one between
    tests so a test-local engine can't leak forward.
    """
    import core.video.enrichment.engine as eng_mod
    from core.video.enrichment.clients import build_clients
    from database.video_database import VideoDatabase

    db = VideoDatabase()          # env-redirected isolated session temp DB
    engine = eng_mod.VideoEnrichmentEngine(db, build_clients(db))
    with eng_mod._lock:
        eng_mod._engine = engine
    yield engine


def pytest_collectstart(collector):
    """mark the video download monitor started before any test file imports.

    a file that imports web_server at module level boots the side workers
    during collection, before the session fixture below runs, and that started
    a real monitor thread in the test process (#2783: test_side_routes and
    test_sides_routes). collection is the first point every file passes.
    """
    if getattr(collector.config, "_soulsync_monitor_inert", False):
        return
    import core.video.download_monitor as monitor
    with monitor._lock:
        monitor._started = True
    collector.config._soulsync_monitor_inert = True


@pytest.fixture(autouse=True, scope='session')
def _inert_video_download_monitor():
    """Pre-mark the video download monitor as started so no test can spawn it.

    ensure_started() launches a daemon thread on the first grab-shaped call
    (the /youtube/download endpoint, manual grabs, ...). In the suite that
    thread then lives FOREVER, and its loop calls the LIVE db_provider —
    get_video_db() — which resolves to whichever per-test database happens to
    be installed at that moment: it re-queues orphans, pumps youtube workers,
    and mutates rows in other tests' databases. Caught on camera by the
    self-describing assert in test_youtube_episode_parity: 'youtube recovery:
    re-queued 0 orphan(s), started 3 worker(s)' fired mid-test and called the
    test's stubbed start_next_queued three extra times. Same hermeticity rule
    as the enrichment fleet above; production is untouched (the flag is only
    pre-set inside pytest).
    """
    import core.video.download_monitor as monitor
    with monitor._lock:
        monitor._started = True
    yield


@pytest.fixture(scope="session", autouse=True)
def _soulseek_ownership_in_memory():
    """keep the soulseek ownership registry in memory for the suite.

    production saves it in the metadata table so a restart remembers which
    slskd transfers are ours. every test client shares one session temp db, so
    saving would leak one test's "owned" ids into the next. tests of the
    saved registry turn it back on with their own store.
    """
    from core.soulseek_client import SoulseekClient
    SoulseekClient.PERSIST_OWNERSHIP = False
    yield
    SoulseekClient.PERSIST_OWNERSHIP = True


@pytest.fixture(scope="session", autouse=True)
def _songs_search_index_in_the_foreground():
    """no background songs-index thread in the suite: one outliving its test's
    database would write into the next. tests build and flush it directly."""
    from core.library2 import song_search
    song_search.BACKGROUND = False
    yield
    song_search.BACKGROUND = True


@pytest.fixture(scope="session", autouse=True)
def _inert_music_disk_guard():
    """Pin the music min-free-disk guard OFF for the whole suite.

    music_has_room() probes the REAL filesystem's free space (rule 3b: CI
    runner fill varies run to run) on every DownloadOrchestrator.download().
    Tests of the guard itself monkeypatch the probe and reset the override.
    """
    import core.disk_guard as dg
    dg._floor_override = 0.0
    yield
    dg._floor_override = None


@pytest.fixture(scope="session", autouse=True)
def _inert_spotify_second_pass_fetch():
    """no real spotify fetch from the #1721 second pass, anywhere in the suite.

    a mirrored spotify track that misses its metadata source gets fetched by
    id through SpotipyFree, which is the network. tests of the second pass
    monkeypatch _free_track with a fake; everything else gets nothing back and
    the track stays wing it, same as before the second pass existed.
    """
    import core.discovery.spotify_second_pass as ssp
    original = ssp._free_track
    ssp._free_track = lambda track_id: None
    yield
    ssp._free_track = original


@pytest.fixture(scope="session", autouse=True)
def _video_db_lazy_create_tripwire():
    """Name the poisoner: log a full stack whenever get_video_db() LAZILY
    CREATES the module-global VideoDatabase during the suite.

    Tests that want a DB install their own (`videoapi._video_db = db`); the
    lazy-create branch firing mid-suite means some code path — usually a
    daemon thread outliving its test — reached for the global after a test's
    teardown set it to None. That freshly-created instance then shadows the
    NEXT test's install (the split-brain phantom: a setting written on the
    test's handle reads back empty through the endpoint). The stack printed
    here is the culprit, thread name included. Diagnostic only: behavior is
    unchanged, and the env redirects above make the created DB a temp one.
    """
    import io
    import threading
    import traceback

    import api.video as videoapi

    orig = videoapi.get_video_db

    def traced():
        if videoapi._video_db is None:
            buf = io.StringIO()
            traceback.print_stack(file=buf)
            print("\n[video-db tripwire] get_video_db() LAZY-CREATE on thread %r:\n%s"
                  % (threading.current_thread().name, buf.getvalue()), flush=True)
        return orig()

    videoapi.get_video_db = traced
    try:
        yield
    finally:
        videoapi.get_video_db = orig


@pytest.fixture(scope="session", autouse=True)
def _video_db_assignment_tripwire():
    """Log EVERY assignment to api.video._video_db — one compact line with the
    currently-running test, the assigning caller, and the thread.

    The split-brain phantom's smoking gun (caught by the parity test's
    diagnostic assert) is _video_db pointing at a DIFFERENT VideoDatabase than
    the one the test's own fixture just installed, with the lazy-create path
    proven silent — so some test-side code ASSIGNS the global out of turn.
    Modules accept a __class__ swap to a ModuleType subclass, which lets us
    hook attribute assignment without touching production code.

    NO LONGER DIAGNOSTIC-ONLY — this hook is also THE FIX for the phantom
    (CI Aug 4 2026 finally caught the mechanism in the act): a daemon thread
    leaked by an earlier test hits get_video_db() while the global is None and
    starts the slow VideoDatabase build under _video_db_lock; the next test's
    fixture then installs its own handle WITHOUT the lock, and the build
    publishes last — clobbering the install with the session-default db.
    Taking _video_db_lock here serializes every test-side install/teardown
    against that critical section: an install that arrives mid-build waits and
    then overwrites (install wins), and a lazy-create that starts after an
    install sees a non-None slot and never assigns (get_video_db's
    publish-only-if-still-empty re-check is the production-side belt). Either
    way, a running test's handle can no longer be replaced under it.
    Pinned by tests/test_video_db_install_race.py."""
    import os
    import threading
    import traceback

    import api.video as videoapi

    base = type(videoapi)

    class _TracedModule(base):
        def __setattr__(self, name, value):
            if name == "_video_db":
                frames = traceback.extract_stack(limit=4)[:-1]
                caller = " <- ".join("%s:%s" % (os.path.basename(f.filename), f.lineno)
                                     for f in reversed(frames))
                print("[assign tripwire] _video_db=%s thread=%r test=%r via %s"
                      % ("None" if value is None else hex(id(value)),
                         threading.current_thread().name,
                         os.environ.get("PYTEST_CURRENT_TEST", "?"), caller),
                      flush=True)
                # Serialize against get_video_db()'s lazy-create critical
                # section so a slow in-flight build can't publish over this
                # install (see docstring). The lock is never held by a thread
                # that assigns through here, so this cannot deadlock.
                with videoapi._video_db_lock:
                    super().__setattr__(name, value)
                return
            super().__setattr__(name, value)

    videoapi.__class__ = _TracedModule
    try:
        yield
    finally:
        videoapi.__class__ = base


@pytest.fixture()
def video_wishlist_forensics():
    """Make the rotating video-wishlist flake name its own cause.

    The family's signature never varies: the endpoint reports it WROTE rows
    (``wished == 2``, ``success: True``), ``wishlist_counts()`` reads back
    zero, and the assignment tripwire above is clean — the global pointed at
    the test's own handle the whole time. Three explanations survive that
    evidence, and a row count taken after the fact cannot separate them:

      1. the write landed in a DIFFERENT database,
      2. the rows were inserted and then deleted by something else,
      3. the rows were never inserted at all.

    ``arm(db)`` hangs an AFTER DELETE trigger on video_wishlist, so a delete
    from ANY connection — a daemon thread outliving its test, calling the live
    get_video_db(), is the standing suspect — leaves a permanent record in the
    file itself. The report then prints that record beside the identity and
    path of both handles, the WAL, and the live thread list.

    Rows present in the delete log => (2), and the log says what was removed.
    Log empty with the wishlist empty => (3), or (1) if the paths differ.

    Used by the known family members; add it to the next one that flakes
    rather than re-rolling a 45-minute suite. Diagnostic only — the trigger
    lives on a per-test tmp database and no production code is touched.
    """
    import sqlite3
    from pathlib import Path

    class _Forensics:
        def arm(self, db):
            """Start recording deletes on this database. Call once, early."""
            conn = sqlite3.connect(str(db.database_path))
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS _diag_wishlist_deletes (
                        kind TEXT, tmdb_id INTEGER, season_number INTEGER,
                        episode_number INTEGER, at TEXT DEFAULT CURRENT_TIMESTAMP);
                    CREATE TRIGGER IF NOT EXISTS _diag_wishlist_del
                    AFTER DELETE ON video_wishlist BEGIN
                        INSERT INTO _diag_wishlist_deletes
                            (kind, tmdb_id, season_number, episode_number)
                        VALUES (old.kind, old.tmdb_id, old.season_number, old.episode_number);
                    END;
                    """)
                conn.commit()
            finally:
                conn.close()

        def __call__(self, db, note=""):
            import threading

            import api.video as videoapi
            import core.video.download_events as events
            import core.video.download_monitor as monitor

            out = ["[wishlist forensics] %s" % note]

            def describe(label, handle):
                if handle is None:
                    out.append("  %-17s: None" % label)
                    return
                path = Path(handle.database_path)
                out.append("  %-17s: id=%s exists=%s size=%s path=%s"
                           % (label, hex(id(handle)), path.exists(),
                              path.stat().st_size if path.exists() else "-", path))

            describe("test handle", db)
            describe("api.video global", videoapi._video_db)
            out.append("  %-17s: %s" % ("same handle", videoapi._video_db is db))

            conn = sqlite3.connect(str(db.database_path))
            try:
                rows = conn.execute(
                    "SELECT kind, tmdb_id, season_number, episode_number "
                    "FROM video_wishlist ORDER BY rowid").fetchall()
                out.append("  %-17s: %s" % ("wishlist rows", rows or "EMPTY"))
                try:
                    gone = conn.execute(
                        "SELECT kind, tmdb_id, season_number, episode_number, at "
                        "FROM _diag_wishlist_deletes ORDER BY rowid").fetchall()
                    out.append("  %-17s: %s" % (
                        "deletes recorded",
                        gone or "NONE - nothing was ever deleted from THIS file"))
                except sqlite3.Error:
                    out.append("  %-17s: (not armed)" % "deletes recorded")
            finally:
                conn.close()

            wal = Path(str(db.database_path) + "-wal")
            out.append("  %-17s: exists=%s size=%s"
                       % ("wal", wal.exists(), wal.stat().st_size if wal.exists() else "-"))
            out.append("  %-17s: %s" % ("live threads", [
                t.name for t in threading.enumerate() if t is not threading.main_thread()]))
            out.append("  %-17s: forwarders=%d monitor._started=%s"
                       % ("leak guards", len(events._forwarders), monitor._started))
            return "\n".join(out)

    return _Forensics()


@pytest.fixture(autouse=True)
def reset_state(_inert_video_enrichment_engine, _inert_video_download_monitor):
    """Reset all mutable state between tests."""
    # Video enrichment engine: re-install the inert (never-started) singleton
    # so an engine a previous test set never leaks into the next one.
    import core.video.enrichment.engine as _eng_mod
    _eng_mod._engine = _inert_video_enrichment_engine
    # slskd search throttle: ONE process-wide reservation window shared by the
    # music + video sides (core.slskd_throttle). Left alone, reservations
    # accumulate across the whole pytest session — once 35 pile up, every
    # later test that touches a search path sleeps REAL minutes waiting for
    # its slot (the suite appears to hang around the test_v* files). Wipe it
    # between tests like any other module-global.
    from core.slskd_throttle import _reset_for_tests
    _reset_for_tests()
    # Deezer API throttle: same shape, same trap. core.deezer_throttle owns one
    # process-wide 5s window shared by every Deezer caller, and 188 test files
    # touch a Deezer path. Reservations are FUTURE times, so left to accumulate
    # they march forward all session — a test several hundred calls in would
    # sleep a real minute waiting for a slot it was never really queued for.
    from core.deezer_throttle import _reset_for_tests as _reset_deezer_throttle
    _reset_deezer_throttle()
    # Prowlarr search throttle: third one of exactly this shape
    # (core.prowlarr_throttle). One process-wide window shared by the music
    # download plugins and the video acquisition paths, reservations are future
    # times, so left alone they march forward all session and a later test
    # sleeps for a slot it was never really queued for. It already cost the
    # #1151 fan-out timing guard a false failure: 1.99s against a 0.15s budget,
    # every bit of it a previous test's reservation.
    from core.prowlarr_throttle import _reset_for_tests as _reset_prowlarr_throttle
    _reset_prowlarr_throttle()
    # LRCLib throttle (core.lrclib_throttle, #1879): fourth of this shape, plus
    # a shared cooldown. A test that feeds the real client a 429 leaves up to
    # 300s of cooldown behind, and the next test through the shared
    # lyrics_client would sleep it out for real.
    from core.lrclib_throttle import _reset_for_tests as _reset_lrclib_throttle
    _reset_lrclib_throttle()
    # Video download-source cooldowns (core.automation.handlers.
    # video_process_wishlist): two process-wide dicts keyed by (item, transport).
    # Two client refusals put that pair on a SIX HOUR cooldown, and the test
    # items all look alike ('A' on torrent), so one test recording refusals made
    # every later test in the process find its candidates cooled and grab
    # nothing. That is how eight refusal-walk tests failed together with an
    # empty `tried` list while each passed alone. Fourth module-global of this
    # exact shape; same treatment.
    from core.automation.handlers.video_process_wishlist import reset_source_cooldowns
    reset_source_cooldowns()
    # Enrichment status TTL cache (core.enrichment.api): a cached stats dict
    # must never leak into the next test's registry (same service id, new fake).
    from core.enrichment.api import _invalidate_status_cache
    _invalidate_status_cache()
    # Reset to defaults
    _status_cache.clear()
    _status_cache.update(copy.deepcopy(_DEFAULT_STATUS_CACHE))
    watchlist_state.clear()
    watchlist_state.update(copy.deepcopy(_DEFAULT_WATCHLIST_STATE))
    download_batches.clear()
    # Phase 2 resets
    system_stats.clear()
    system_stats.update(copy.deepcopy(_DEFAULT_SYSTEM_STATS))
    with activity_feed_lock:
        activity_feed.clear()
    db_stats.clear()
    db_stats.update(copy.deepcopy(_DEFAULT_DB_STATS))
    wishlist_count.clear()
    wishlist_count.update(copy.deepcopy(_DEFAULT_WISHLIST_COUNT))
    # Phase 3 resets
    enrichment_status.clear()
    enrichment_status.update(copy.deepcopy(_DEFAULT_ENRICHMENT_STATUS))
    # Phase 4 resets
    stream_state.clear()
    stream_state.update(copy.deepcopy(_DEFAULT_STREAM_STATE))
    duplicate_cleaner_state.clear()
    duplicate_cleaner_state.update(copy.deepcopy(_DEFAULT_DUPLICATE_CLEANER_STATE))
    retag_state.clear()
    retag_state.update(copy.deepcopy(_DEFAULT_RETAG_STATE))
    db_update_state.clear()
    db_update_state.update(copy.deepcopy(_DEFAULT_DB_UPDATE_STATE))
    metadata_update_state.clear()
    metadata_update_state.update(copy.deepcopy(_DEFAULT_METADATA_STATE))
    logs_activities.clear()
    logs_activities.extend(copy.deepcopy(_DEFAULT_LOGS_ACTIVITIES))
    # Phase 5 resets
    sync_states.clear()
    sync_states.update(copy.deepcopy(_DEFAULT_SYNC_STATES))
    discovery_states.clear()
    discovery_states.update(copy.deepcopy(_DEFAULT_DISCOVERY_STATES))
    watchlist_scan_state.clear()
    watchlist_scan_state.update(copy.deepcopy(_DEFAULT_WATCHLIST_SCAN_STATE))
    media_scan_state.clear()
    media_scan_state.update(copy.deepcopy(_DEFAULT_MEDIA_SCAN_STATE))
    wishlist_stats_state.clear()
    wishlist_stats_state.update(copy.deepcopy(_DEFAULT_WISHLIST_STATS))
    yield
    # Cleanup after test
    _status_cache.clear()
    _status_cache.update(copy.deepcopy(_DEFAULT_STATUS_CACHE))
    watchlist_state.clear()
    watchlist_state.update(copy.deepcopy(_DEFAULT_WATCHLIST_STATE))
    download_batches.clear()
    system_stats.clear()
    system_stats.update(copy.deepcopy(_DEFAULT_SYSTEM_STATS))
    with activity_feed_lock:
        activity_feed.clear()
    db_stats.clear()
    db_stats.update(copy.deepcopy(_DEFAULT_DB_STATS))
    wishlist_count.clear()
    wishlist_count.update(copy.deepcopy(_DEFAULT_WISHLIST_COUNT))
    enrichment_status.clear()
    enrichment_status.update(copy.deepcopy(_DEFAULT_ENRICHMENT_STATUS))
    stream_state.clear()
    stream_state.update(copy.deepcopy(_DEFAULT_STREAM_STATE))
    duplicate_cleaner_state.clear()
    duplicate_cleaner_state.update(copy.deepcopy(_DEFAULT_DUPLICATE_CLEANER_STATE))
    retag_state.clear()
    retag_state.update(copy.deepcopy(_DEFAULT_RETAG_STATE))
    db_update_state.clear()
    db_update_state.update(copy.deepcopy(_DEFAULT_DB_UPDATE_STATE))
    metadata_update_state.clear()
    metadata_update_state.update(copy.deepcopy(_DEFAULT_METADATA_STATE))
    logs_activities.clear()
    logs_activities.extend(copy.deepcopy(_DEFAULT_LOGS_ACTIVITIES))
    # Phase 5 resets
    sync_states.clear()
    sync_states.update(copy.deepcopy(_DEFAULT_SYNC_STATES))
    discovery_states.clear()
    discovery_states.update(copy.deepcopy(_DEFAULT_DISCOVERY_STATES))
    watchlist_scan_state.clear()
    watchlist_scan_state.update(copy.deepcopy(_DEFAULT_WATCHLIST_SCAN_STATE))
    media_scan_state.clear()
    media_scan_state.update(copy.deepcopy(_DEFAULT_MEDIA_SCAN_STATE))
    wishlist_stats_state.clear()
    wishlist_stats_state.update(copy.deepcopy(_DEFAULT_WISHLIST_STATS))


# ---------------------------------------------------------------------------
# Shared async bridge — isolation for tests that tear the loop down
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_async_loop():
    """Swap ``utils.async_helpers``'s process-wide loop for a private one.

    ``run_async`` is a singleton bridge: one loop thread serves every caller in
    the process. A test that stops that loop to prove the rebuild path also
    abandons whatever another subsystem has in flight on it — those callers
    hold a ``concurrent.futures.Future`` that will never resolve and block on
    the default ``timeout=None``, hanging the pytest session instead of failing
    one test. Yields the module with a freshly-built private loop installed and
    restores the original globals afterwards.
    """
    import utils.async_helpers as helpers

    with helpers._lock:
        saved_loop, saved_thread = helpers._loop, helpers._thread
        helpers._loop = helpers._thread = None
    try:
        helpers._get_loop()
        yield helpers
    finally:
        borrowed_loop, borrowed_thread = helpers._loop, helpers._thread
        with helpers._lock:
            helpers._loop, helpers._thread = saved_loop, saved_thread
        if borrowed_loop is not None and not borrowed_loop.is_closed():
            borrowed_loop.call_soon_threadsafe(borrowed_loop.stop)
        if borrowed_thread is not None:
            borrowed_thread.join(timeout=5)


@pytest.fixture(autouse=True)
def _web_server_clients_start_as_the_admin():
    """a web_server test client starts as the admin who picked their card.

    a browser with no profile in its session is only the admin on a
    single-profile install (core.security.session_profile). the suite shares
    one db that gathers many profiles, so a bare test client used to ride the
    old "no session = admin" fallback. tests that want a browser with nothing
    picked clear the session themselves (``session_transaction().clear()``).
    """
    import sys

    ws = sys.modules.get('web_server')
    if ws is None or not hasattr(ws, 'app'):
        yield
        return
    from flask.testing import FlaskClient

    class _AdminSessionClient(FlaskClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            with self.session_transaction() as sess:
                sess.setdefault('profile_id', 1)

    saved = ws.app.test_client_class
    ws.app.test_client_class = _AdminSessionClient
    try:
        yield
    finally:
        ws.app.test_client_class = saved


@pytest.fixture
def server_tz(monkeypatch):
    """set the server's local timezone for one test. played_at is stored
    utc and hour-of-day charts read it in local time, so a test that seeds
    hours picks the zone it means. call with a tz name, e.g. server_tz('UTC')"""
    def _set(name):
        monkeypatch.setenv('TZ', name)
        time.tzset()
    yield _set
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def utc_server(server_tz):
    """the server's local time is utc: a stored hour is the hour shown"""
    server_tz('UTC')


@pytest.fixture(autouse=True)
def _no_background_playlist_identify(monkeypatch):
    """an edit to a user playlist queues a background identify. importing
    web_server wires that to the real discovery worker, so any test that
    touches the user-playlist routes afterwards would start real discovery
    threads. unhooked here; the auto_identify tests hook their own runner."""
    from core.playlists import auto_identify
    monkeypatch.setattr(auto_identify, "_runner", None)


@pytest.fixture(autouse=True)
def _isolated_cover_dir(monkeypatch):
    """a fresh playlist-cover folder per test, under the session's temp root.
    cover_dir() makes it on first use, so tests that never touch covers pay
    nothing."""
    monkeypatch.setenv('SOULSYNC_PLAYLIST_COVER_DIR',
                       _os.path.join(_COVER_ROOT, str(next(_cover_seq))))


@pytest.fixture(autouse=True)
def _fresh_upgradable_counts():
    """the library's "could be better" counts are cached per process and keyed
    by db file, and the test clients share one session db: one test's counts
    would answer the next test's filter."""
    from core.library2.artist_reader import forget_upgradable_counts
    forget_upgradable_counts()
    yield
    forget_upgradable_counts()


@pytest.fixture(autouse=True)
def _no_approved_audiobook_search(monkeypatch):
    """an approved book is searched right away while the audiobook wishlist
    automation is on (#2641). no test reaches a real indexer through it; the
    ones about it switch it back on with their own fakes"""
    from core.requests import book_search
    monkeypatch.setattr(book_search, "_drain_on", lambda: False)
