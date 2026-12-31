"""Auto-Import Worker — watches staging folder, identifies music, and processes automatically.

Scans the staging folder for audio files and album folders, identifies them
using tags/filenames/AcoustID, matches to metadata source tracklists, and
processes high-confidence matches through the post-processing pipeline.
Lower-confidence matches are queued for user review.

Supports both album folders (directories containing audio files) and single
loose audio files in the staging root.
"""

import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.audio_files import MUSIC_EXTENSIONS
from core.imports.album_unit import edition_alternates, sibling_release, tags_agree_with_album
from core.imports.folder_artist import resolve_folder_artist
from core.imports.paths import artist_folder_names
from core.text.release_folder import artist_among
from core.imports.paths import config_root_path, docker_resolve_path
from core.imports.pipeline import import_rejection_reason, kept_existing_library_file
from utils.logging_config import get_logger

logger = get_logger("auto_import")

AUDIO_EXTENSIONS = MUSIC_EXTENSIONS
DISC_FOLDER_RE = re.compile(r'^(?:disc|cd|disk)\s*(\d+)$', re.IGNORECASE)


def _owner_breadcrumb(file_path: str, consume: bool = False):
    """#1504: the owning user profile an AcoustID relocate left next to a
    staged file, or None. ``consume`` deletes the breadcrumb after reading it
    so a later staged file with the same basename can never pick up a stale
    owner."""
    sidecar = file_path + ".soulsync-owner.json"
    try:
        if not os.path.isfile(sidecar):
            return None
        with open(sidecar, encoding='utf-8') as handle:
            owner = json.load(handle).get('owner_profile_id')
    except Exception as exc:  # noqa: BLE001 - a bad crumb means no owner
        logger.debug("owner breadcrumb read failed: %s", exc)
        return None
    if consume:
        try:
            os.remove(sidecar)
        except OSError as exc:
            logger.debug("owner breadcrumb cleanup failed: %s", exc)
    return int(owner) if owner else None


@dataclass
class FolderCandidate:
    path: str
    name: str
    audio_files: List[str] = field(default_factory=list)
    disc_structure: Dict[int, List[str]] = field(default_factory=dict)  # disc_num -> files
    folder_hash: str = ''
    is_single: bool = False  # True for loose files in staging root
    # True when the candidate "folder" is the staging root itself (user dropped
    # disc folders directly into staging without an album wrapper). The name is
    # meaningless ("Staging", "Music", etc.) — folder-name identification must
    # be skipped or it will false-match against random albums.
    is_staging_root: bool = False


@dataclass
class _ActiveImport:
    """Per-candidate UI state for an in-flight import.

    Multiple instances can exist simultaneously when the executor pool
    runs candidates in parallel. Each is keyed on `folder_hash` in the
    worker's `_active_imports` dict; mutations are gated by
    `_active_lock` so the polling UI sees a coherent snapshot.

    Pre-refactor the worker had scalar `_current_folder` /
    `_current_status` / `_current_track_*` fields stomped by every pool
    worker — three concurrent imports would interleave each other's
    folder name + track index in the UI. This dataclass + the dict
    keyed on folder_hash makes per-candidate state isolated.
    """
    folder_hash: str
    folder_name: str
    status: str = 'queued'   # 'queued' | 'identifying' | 'matching' | 'processing'
    track_index: int = 0
    track_total: int = 0
    track_name: str = ''
    files: tuple = ()        # what it works on: those can't be removed meanwhile


def _same_artist(source_name: Any, tag_name: Any) -> bool:
    """the metadata source's artist is the one the tags name (#2762)"""
    from core.library2.artist_id_names import id_names_fit_credits
    if not str(source_name or "").strip():
        return False
    return id_names_fit_credits([source_name], [tag_name])


def _compute_folder_hash(audio_files: List[str]) -> str:
    """Deterministic hash of folder contents for change detection."""
    items = []
    for f in sorted(audio_files):
        try:
            items.append(f"{os.path.basename(f)}:{os.path.getsize(f)}")
        except OSError:
            items.append(os.path.basename(f))
    return hashlib.md5('|'.join(items).encode()).hexdigest()


# Statuses that end a folder's automatic lifecycle. Anything else ('scanning',
# 'processing', 'approved') is in flight and must stay re-pickable.
_TERMINAL_IMPORT_STATUSES = (
    'completed', 'partial', 'pending_review', 'needs_identification',
    'failed', 'rejected',
)


def _summarize_names(names: List[str], limit: int = 10) -> str:
    """Comma-joined ``names``, truncated with an explicit remainder marker.

    A bare ``names[:10]`` reads as the complete list next to a count of 30 —
    which matters where the log line is the only record that the files exist.
    """
    if len(names) <= limit:
        return ', '.join(names)
    return f"{', '.join(names[:limit])} … and {len(names) - limit} more"


def _hinted_track_match(candidate, identification: Dict, tracks: List,
                        file_tags: Optional[Dict] = None) -> List[Dict]:
    """A re-identify names the exact track the user picked (#889), so the
    file is filed as that track before the tracklist matcher gets a say. the
    matcher read "Let It Be (Remastered 2015)", track 26 of "1", against the
    Let It Be album: the real song ran 13s longer (the album cut), so it took
    "Dig a Pony" on length and a shared "Remastered" instead (#2206). Only
    for a hint, and only for the one file a re-identify stages."""
    if identification.get('method') != 'rematch_hint' or len(candidate.audio_files or []) != 1:
        return []
    from core.imports.rematch_hints import pick_hinted_track
    tags = (file_tags or {}).get(candidate.audio_files[0]) or {}
    track = pick_hinted_track(
        tracks,
        track_id=identification.get('track_id'),
        title=identification.get('track_name'),
        track_number=identification.get('hint_track_number'),
        disc_number=identification.get('hint_disc_number'),
        file_title=tags.get('title'),
        file_duration_ms=tags.get('duration_ms'),
    )
    if track is None:
        return []
    logger.info("[Auto-Import] Re-identify: '%s' filed as the chosen track %s",
                candidate.name,
                track.get('name') if isinstance(track, dict) else getattr(track, 'name', '?'))
    return [{'track': track, 'file': candidate.audio_files[0], 'confidence': 1.0}]


def _hint_title_conflicts(identification: Dict, track: Any) -> bool:
    """a re-identify the pick couldn't place still never lands on a song its
    title says it isn't (#2206)"""
    if identification.get('method') != 'rematch_hint':
        return False
    from core.imports.reassign_album import titles_conflict
    name = track.get('name') if isinstance(track, dict) else getattr(track, 'name', '')
    return titles_conflict(identification.get('track_name'), name)


def _read_file_tags(file_path: str) -> Dict[str, Any]:
    """Read embedded tags from an audio file.

    Returns dict with: title, artist, album, track_number, disc_number,
    year, genres, isrc, mbid, duration_ms.

    The exact-identifier fields (``isrc``, ``mbid``) and the audio
    duration enable the ID-based fast paths + duration sanity gate in
    ``core/imports/album_matching.py``. Tagged files (Picard-tagged
    libraries always carry MBID; most metadata sources carry ISRC) get
    perfect-match identification without going through fuzzy scoring.

    ``genres`` is a list of strings — Mutagen's easy mode returns the
    GENRE tag as a list (some files carry multiple genres). Empty list
    when the tag is absent. Worker aggregates these across an album's
    tracks to populate the artist row's genres column at insert time
    (matches the soulsync_client deep-scan behaviour).

    All exact-identifier fields default to empty string when the tag
    isn't present — callers treat empty as "not available, fall back to
    fuzzy matching".
    """
    result = {
        'title': '', 'artist': '', 'album': '',
        'track_number': 0, 'disc_number': 1, 'year': '',
        'genres': [], 'isrc': '', 'mbid': '', 'duration_ms': 0,
        'spotify_track_id': '',
    }
    try:
        # AIFF/WAV carry raw ID3 the easy view can't map (#1919)
        from core.metadata.easy_tags import open_easy
        audio = open_easy(file_path)
        # an untagged file is falsy to mutagen; its duration still counts (#1920)
        if audio is not None:
            # Audio length comes off audio.info, not tags. Mutagen returns
            # seconds as a float; convert to int milliseconds to match the
            # metadata-source convention (Spotify/Deezer/iTunes all return
            # duration_ms).
            length_s = getattr(getattr(audio, 'info', None), 'length', 0) or 0
            try:
                result['duration_ms'] = int(round(float(length_s) * 1000))
            except (TypeError, ValueError):
                pass

            if audio.tags:
                tags = audio.tags
                result['title'] = (tags.get('title', [''])[0] or '').strip()
                # Prefer albumartist for album-level identification (per-track
                # artist often includes features like "Kendrick Lamar, Drake"
                # which fragment consensus when grouping tracks into an album).
                # Fall back to artist for files that lack albumartist.
                # An album folder's name written there by mistake names no one (#2930).
                result['artist'] = artist_among(tags.get('albumartist', [''])[0], tags.get('artist', [''])[0])
                result['album'] = (tags.get('album', [''])[0] or '').strip()
                # Date/year — try 'date' first, fall back to 'year'
                date_str = (tags.get('date', [''])[0] or tags.get('year', [''])[0] or '').strip()
                if date_str and len(date_str) >= 4:
                    result['year'] = date_str[:4]
                tn = tags.get('tracknumber', ['0'])[0]
                try:
                    result['track_number'] = int(str(tn).split('/')[0])
                except (ValueError, TypeError):
                    pass
                dn = tags.get('discnumber', ['1'])[0]
                try:
                    result['disc_number'] = int(str(dn).split('/')[0])
                except (ValueError, TypeError):
                    pass
                # GENRE — Mutagen easy mode returns a list (some files
                # carry multiple genres, e.g. "Hip-Hop;Rap;Trap"). Skip
                # empty / whitespace entries so the aggregator doesn't
                # have to filter them.
                raw_genres = tags.get('genre', []) or []
                if isinstance(raw_genres, str):
                    raw_genres = [raw_genres]
                result['genres'] = [
                    str(g).strip() for g in raw_genres if str(g).strip()
                ]
                # ISRC — International Standard Recording Code. Per-recording
                # unique identifier; metadata sources expose it as `isrc` on
                # tracks. Picard / Beets both write this tag from MusicBrainz.
                result['isrc'] = (tags.get('isrc', [''])[0] or '').strip().upper()
                # MusicBrainz Recording ID — Picard's primary identifier.
                # Stored in `musicbrainz_trackid` for ID3, or
                # `MUSICBRAINZ_TRACKID` for Vorbis comments. Mutagen's easy
                # mode normalizes the key.
                result['mbid'] = (tags.get('musicbrainz_trackid', [''])[0] or '').strip().lower()

        # Spotify track link in the COMMENT tag (spotiflac and friends write the
        # source URL there) — an exact 1:1 identity for the file. Read separately
        # because ID3 COMM frames aren't exposed by mutagen's easy mode.
        try:
            from core.imports.exact_id_discovery import extract_spotify_track_id, read_comment_text
            result['spotify_track_id'] = extract_spotify_track_id(read_comment_text(file_path)) or ''
        except Exception:
            result['spotify_track_id'] = ''
    except Exception as e:
        logger.debug(f"Could not read tags from {os.path.basename(file_path)}: {e}")
    return result


def _parse_folder_name(folder_name: str):
    """Try to extract artist and album from folder name. Returns (artist, album) or (None, folder_name)."""
    # Pattern: "Artist - Album"
    if ' - ' in folder_name:
        parts = folder_name.split(' - ', 1)
        return parts[0].strip(), parts[1].strip()
    # Pattern: just the folder name as album
    return None, folder_name.strip()


class AutoImportWorker:
    """Background worker that watches the staging folder and auto-imports music.

    Concurrency model:

    - **One scan thread** (the `_run` timer loop) enumerates the staging
      folder periodically. Manual "Scan Now" requests share the same
      scan via `trigger_scan()` — non-blocking lock means duplicate
      requests no-op instead of stacking up parallel scanners.
    - **Bounded process pool** (`ThreadPoolExecutor`, default 3 workers)
      handles per-candidate work: identification, matching, file move,
      tagging, DB write. Each candidate runs to completion in its own
      pool thread; multiple candidates run in parallel up to the pool
      size.
    - The scan thread is FAST (just enumeration + submit), the pool
      threads are SLOW (per-candidate work).

    Pre-refactor, the manual-scan endpoint spawned a fresh
    `threading.Thread(target=_scan_cycle)` per click — emergent
    parallelism with no upper bound, no shared queue, no graceful
    shutdown. Fixed by routing both the timer + the manual button
    through `trigger_scan()` and submitting per-candidate work to a
    shared executor.
    """

    def __init__(self, database, staging_path: str = './Staging',
                 transfer_path: str = './Transfer',
                 process_callback: Optional[Callable] = None,
                 config_manager: Any = None,
                 automation_engine: Any = None,
                 max_workers: int = 3):
        self.database = database
        self.staging_path = staging_path
        self.transfer_path = transfer_path
        self._process_callback = process_callback
        self._config_manager = config_manager
        self._automation_engine = automation_engine

        # Pool size — defaults to 3 to match the existing pool patterns
        # (`missing_download_executor`, `sync_executor`,
        # `import_singles_executor`). Configurable via the
        # `auto_import.max_workers` config key on init; not hot-
        # reloadable (the executor is created once and lives for the
        # worker's lifetime).
        if config_manager:
            max_workers = config_manager.get('auto_import.max_workers', max_workers)
        self._max_workers = max(1, int(max_workers))

        self.running = False
        self.paused = False
        self.should_stop = False
        self._thread = None
        self._stop_event = threading.Event()
        # Bounded executor for per-candidate processing work. Created
        # in `start()` so a stopped+restarted worker gets a fresh pool.
        self._executor: Optional[ThreadPoolExecutor] = None
        # Non-blocking lock that gates concurrent scans. Both the timer
        # loop and the manual "Scan Now" endpoint route through
        # `trigger_scan()`; a `try-acquire` here means whichever caller
        # gets there first runs the scan and the rest no-op.
        self._scan_lock = threading.Lock()

        # State
        self._folder_snapshots: Dict[str, float] = {}  # path -> mtime_sum
        # Candidates currently submitted to the pool OR running in a
        # pool worker. Keyed on folder_hash, NOT path — multiple
        # candidates can share a path (each loose-file group at staging
        # root has the same parent directory but a distinct hash from
        # its own audio files). Path-keyed dedup would treat siblings
        # as duplicates and silently skip all but the first.
        # Rebranded from `_processing_hashes` to `_submitted_hashes`
        # because submission to the pool happens immediately (queued
        # OR running) — both states need to gate next-scan submissions.
        self._submitted_hashes: set = set()
        self._submitted_lock = threading.Lock()

        # Per-candidate UI state, keyed on folder_hash. Multiple pool
        # workers populate this dict simultaneously; `_active_lock`
        # gates every read/write so the polling UI sees a coherent
        # snapshot. Replaces the scalar `_current_folder` /
        # `_current_status` / `_current_track_*` fields — those were
        # safe under the old sequential model but stomped each other
        # under parallel executor workers.
        self._active_imports: Dict[str, _ActiveImport] = {}
        self._active_lock = threading.Lock()

        # Whether a scan-cycle (enumeration phase) is currently
        # running. Distinct from per-candidate processing — the scan
        # is fast (seconds) and runs at most once at a time
        # (gated by `_scan_lock`). Per-candidate work runs concurrently
        # in the pool, tracked in `_active_imports`.
        self._scan_in_progress = False

        # `_stats[x] += 1` from multiple pool threads is read-modify-
        # write — under load the counters drift. `_stats_lock` gates
        # every mutation via `_bump_stat`.
        self._stats = {'scanned': 0, 'auto_processed': 0, 'pending_review': 0, 'failed': 0}
        self._stats_lock = threading.Lock()
        self._last_scan_time = None
        # what the last scan could not read, so "0 candidates" can say why.
        # a staging folder the container user cannot open used to produce
        # exactly the same log line as an empty one (truenas apps uid vs
        # PUID). warned once per path, then quiet until it clears.
        self._scan_problems: List[Dict[str, str]] = []
        self._warned_scan_problems: set = set()
        # (configured, fallback) pairs already warned about — see
        # _warn_staging_fallback.
        self._warned_staging_fallbacks: set = set()

    # ── Per-candidate UI state helpers ──

    def _register_active(self, candidate: 'FolderCandidate', status: str = 'queued') -> None:
        """Insert/refresh the active-import entry for a candidate."""
        with self._active_lock:
            entry = self._active_imports.get(candidate.folder_hash)
            if entry is None:
                entry = _ActiveImport(
                    folder_hash=candidate.folder_hash,
                    folder_name=candidate.name,
                    status=status,
                    files=tuple(candidate.audio_files or ()),
                )
                self._active_imports[candidate.folder_hash] = entry
            else:
                # Refresh in case the candidate name changed across scans
                entry.folder_name = candidate.name
                entry.status = status

    def _update_active(self, folder_hash: str, **fields: Any) -> None:
        """Mutate fields on an active-import entry. No-op if the entry
        isn't registered (e.g. test calling helpers directly without
        going through `_register_active`)."""
        with self._active_lock:
            entry = self._active_imports.get(folder_hash)
            if entry is None:
                return
            for key, value in fields.items():
                if hasattr(entry, key):
                    setattr(entry, key, value)

    def _unregister_active(self, folder_hash: str) -> None:
        with self._active_lock:
            self._active_imports.pop(folder_hash, None)

    def files_in_work(self) -> List[str]:
        """every file an import is on right now, or has in its queue"""
        with self._active_lock:
            return [f for entry in self._active_imports.values() for f in entry.files]

    def _snapshot_active(self) -> List[Dict[str, Any]]:
        """Coherent list snapshot for the UI poller. Order is insertion
        order so the legacy single-import fields (which read the first
        entry) are stable for any given UI poll cycle."""
        with self._active_lock:
            return [
                {
                    'folder_hash': e.folder_hash,
                    'folder_name': e.folder_name,
                    'status': e.status,
                    'track_index': e.track_index,
                    'track_total': e.track_total,
                    'track_name': e.track_name,
                }
                for e in self._active_imports.values()
            ]

    def _bump_stat(self, key: str) -> None:
        """Thread-safe increment of `_stats[key]`. Pool workers call
        this from multiple threads; raw `self._stats[k] += 1` is read-
        modify-write and drops counts under load."""
        with self._stats_lock:
            self._stats[key] = self._stats.get(key, 0) + 1

    # Read-only back-compat properties — the test fixture (and the
    # polling UI's legacy fields) read these. Resolve to the FIRST
    # active import so the existing single-track-progress UI keeps
    # working when only one candidate is in flight (the common case).
    # When N candidates run in parallel the UI should iterate
    # `active_imports` from `get_status()` instead.

    @property
    def _current_folder(self) -> str:
        with self._active_lock:
            if not self._active_imports:
                return ''
            return next(iter(self._active_imports.values())).folder_name

    @property
    def _current_status(self) -> str:
        with self._active_lock:
            for e in self._active_imports.values():
                if e.status == 'processing':
                    return 'processing'
            if self._active_imports:
                # An active import that hasn't reached 'processing' yet
                # is still in identification/matching — keep showing
                # 'scanning' for the legacy UI (no separate state).
                return 'scanning'
        return 'scanning' if self._scan_in_progress else 'idle'

    @property
    def _current_track_index(self) -> int:
        with self._active_lock:
            if not self._active_imports:
                return 0
            return next(iter(self._active_imports.values())).track_index

    @property
    def _current_track_total(self) -> int:
        with self._active_lock:
            if not self._active_imports:
                return 0
            return next(iter(self._active_imports.values())).track_total

    @property
    def _current_track_name(self) -> str:
        with self._active_lock:
            if not self._active_imports:
                return ''
            return next(iter(self._active_imports.values())).track_name

    def start(self):
        if self.running:
            return
        self.should_stop = False
        self._stop_event.clear()
        self.running = True
        # Fresh pool per start so a stop+start cycle gets a clean
        # executor (the previous one is shut down in `stop()`).
        self._executor = ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix='AutoImport',
        )
        self._thread = threading.Thread(target=self._run, daemon=True, name='AutoImportWorker')
        self._thread.start()
        logger.info(f"Auto-import worker started (max_workers={self._max_workers})")

    def stop(self):
        self.should_stop = True
        self._stop_event.set()
        self.running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        # Wait for in-flight pool work to finish before reporting
        # stopped. Without `wait=True` we'd return while file moves /
        # tag writes / DB inserts are still mid-flight, which can
        # corrupt state on shutdown.
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None
        logger.info("Auto-import worker stopped")

    def pause(self):
        self.paused = True
        logger.info("Auto-import worker paused")

    def resume(self):
        self.paused = False
        logger.info("Auto-import worker resumed")

    def get_status(self) -> dict:
        active = self._snapshot_active()
        # Aggregate top-level status: 'processing' if any active import
        # is in the per-track loop, else 'scanning' if a scan or any
        # earlier-phase import is in flight, else 'idle'.
        if any(a['status'] == 'processing' for a in active):
            current_status = 'processing'
        elif active or self._scan_in_progress:
            current_status = 'scanning'
        else:
            current_status = 'idle'
        # Legacy single-import scalars — pulled from the first active
        # entry so the existing UI keeps rendering one folder at a
        # time. Multi-import-aware UIs should read `active_imports`.
        first = active[0] if active else None
        with self._stats_lock:
            stats_snapshot = self._stats.copy()
        return {
            'running': self.running,
            'paused': self.paused,
            'current_status': current_status,
            'current_folder': first['folder_name'] if first else '',
            'current_track_index': first['track_index'] if first else 0,
            'current_track_total': first['track_total'] if first else 0,
            'current_track_name': first['track_name'] if first else '',
            'active_imports': active,
            'stats': stats_snapshot,
            'last_scan_time': self._last_scan_time,
            'scan_problems': list(self._scan_problems),
        }

    def _interruptible_sleep(self, seconds: float) -> bool:
        """Sleep in small increments. Returns True if should stop."""
        return self._stop_event.wait(seconds)

    def _run(self):
        """Main worker loop — calls `trigger_scan()` periodically."""
        interval = 60
        if self._config_manager:
            interval = self._config_manager.get('auto_import.scan_interval', 60)

        # Initial delay to let the app start up
        if self._interruptible_sleep(10):
            return

        while not self.should_stop:
            if not self.paused:
                enabled = True
                if self._config_manager:
                    enabled = self._config_manager.get('auto_import.enabled', False)

                if enabled:
                    self.trigger_scan()

            if self._interruptible_sleep(interval):
                break

    def trigger_scan(self):
        """Run one scan cycle — single canonical entry point for both
        the timer loop AND the manual "Scan Now" endpoint.

        Non-blocking: if a scan is already running, returns immediately
        without spawning a duplicate. The in-flight scan will pick up
        any new files anyway, and stacking parallel scanners caused
        unbounded thread growth pre-refactor (each "Scan Now" click
        spawned a fresh `_scan_cycle` thread).

        Per-candidate processing happens on the bounded executor pool
        — this method just enumerates + submits, so it returns fast.
        """
        if not self._scan_lock.acquire(blocking=False):
            logger.debug("[Auto-Import] Scan already running, skipping duplicate trigger")
            return

        try:
            self._scan_in_progress = True
            self._scan_and_submit()
            self._last_scan_time = datetime.now().isoformat()
        except Exception as e:
            logger.error(f"Auto-import scan cycle error: {e}")
        finally:
            self._scan_in_progress = False
            self._scan_lock.release()

    def _scan_and_submit(self):
        """Enumerate staging candidates + submit each to the executor.

        Fast — does NOT block on per-candidate processing. The pool
        runs `_process_one_candidate` in parallel up to `max_workers`.
        """
        staging = self._resolve_staging_path()
        if not staging:
            logger.warning(f"[Auto-Import] Staging path not configured: {self.staging_path}")
            return
        if not os.path.isdir(staging):
            # #976: self-heal a missing staging folder instead of erroring the
            # whole import feature (an earlier empty-folder cleanup could delete it).
            try:
                os.makedirs(staging, exist_ok=True)
                logger.warning(f"[Auto-Import] Staging folder was missing — recreated: {staging}")
            except Exception as e:
                logger.warning(f"[Auto-Import] Staging path not found and could not be recreated ({staging}): {e}")
                return

        from core.imports.side_effects import is_active_media_server_ready
        ready, reason = is_active_media_server_ready()
        if not ready:
            logger.warning(f"[Auto-Import] Skipping scan cycle — {reason}")
            return

        candidates = self._enumerate_folders(staging)
        # folders that already have a finished row (failed and needs-attention
        # included) are only listed, never re-run. count them apart so the log
        # doesn't read like the same folders are imported every minute.
        settled, fresh = [], []
        for c in candidates:
            (settled if self._is_already_processed(c) else fresh).append(c)
        summary = f"{len(candidates)} candidates in {staging}"
        if settled:
            summary += (f" ({len(settled)} already handled, left alone until you"
                        f" retry or fix them in the import inbox)")
        if self._scan_problems:
            unreadable = '; '.join(f"{p['path']}: {p['error']}" for p in self._scan_problems[:3])
            summary += f" (could not read: {unreadable})"
        logger.info(f"[Auto-Import] Scan cycle: {summary}")
        if not fresh:
            return

        if self._executor is None:
            logger.warning("[Auto-Import] Executor not initialized — skipping scan")
            return

        for candidate in fresh:
            if self.should_stop or self.paused:
                break

            # Skip if already submitted to / running in the pool. This
            # de-dupes across the timer loop + manual scan triggers
            # (both share the `_submitted_hashes` set).
            with self._submitted_lock:
                if candidate.folder_hash in self._submitted_hashes:
                    logger.debug(
                        f"[Auto-Import] Skipping {candidate.name} — "
                        f"already queued in pool"
                    )
                    continue

            # Stability gate (files not changing). Done OUTSIDE the
            # submitted-hashes critical section so a slow stat() call
            # doesn't hold the lock across other candidates.
            if not self._is_folder_stable(candidate):
                continue

            with self._submitted_lock:
                # Re-check inside the lock — another scanner could have
                # claimed this candidate between the first check + here.
                if candidate.folder_hash in self._submitted_hashes:
                    continue
                self._submitted_hashes.add(candidate.folder_hash)

            try:
                self._executor.submit(self._process_one_candidate, candidate)
            except RuntimeError as exc:
                # Executor was shut down while we were submitting —
                # release our claim so a future scan can retry.
                logger.debug("[Auto-Import] Executor rejected submit: %s", exc)
                with self._submitted_lock:
                    self._submitted_hashes.discard(candidate.folder_hash)

    def _process_one_candidate(self, candidate: 'FolderCandidate'):
        """Per-candidate processing — runs in a pool worker thread.

        Identical logic to the old `_scan_cycle` for-loop body, just
        moved into a method so the executor can run multiple
        candidates in parallel.

        Each pool worker registers its candidate in `_active_imports`
        on entry + unregisters on exit. UI status fields are scoped
        per-candidate so concurrent workers don't stomp each other.
        """
        self._bump_stat('scanned')
        self._register_active(candidate, status='identifying')
        logger.info(f"[Auto-Import] Processing folder: {candidate.name} ({len(candidate.audio_files)} files)")

        threshold = 0.9
        if self._config_manager:
            threshold = self._config_manager.get('auto_import.confidence_threshold', 0.9)

        auto_process = True
        if self._config_manager:
            auto_process = self._config_manager.get('auto_import.auto_process', True)

        try:
            # Phase 3: Identify.
            # Re-identify (#889): if the user designated this exact file's release in
            # the Re-identify modal, a hint short-circuits the guessing — we match
            # straight against the chosen album. No hint → byte-identical to before.
            rematch_hint, identification = self._resolve_rematch_hint(candidate)
            # #2220: what's left of a folder whose other tracks already went
            # to a release goes to that release, not to whatever a search on
            # the leftovers alone turns up.
            if identification is None:
                identification = self._sibling_identification(candidate)
            if identification is None:
                identification = self._identify_folder(candidate)
            if not identification:
                self._record_result(candidate, 'needs_identification', 0.0,
                                    error_message='Could not identify album from tags, folder name, or fingerprint')
                self._bump_stat('failed')
                self._emit_needs_attention(candidate, 'needs_identification', None,
                                           'Could not identify album from tags, folder name, or fingerprint')
                return

            # Phase 4: Match tracks
            self._update_active(candidate.folder_hash, status='matching')
            match_result = self._match_tracks(candidate, identification)
            if not match_result:
                reason = 'Could not match tracks to album tracklist'
                if identification.get('method') == 'sibling_release':
                    reason = (f"Not on {identification.get('album_name') or 'the release'}, "
                              "where the rest of this folder went. Use Fix match to pick a release")
                self._record_result(candidate, 'needs_identification', 0.0,
                                    album_id=identification.get('album_id'),
                                    album_name=identification.get('album_name'),
                                    artist_name=identification.get('artist_name'),
                                    image_url=identification.get('image_url'),
                                    identification_method=identification.get('method'),
                                    match_data={'source': identification.get('source'),
                                                'matches': [], 'unmatched_files': []},
                                    error_message=reason)
                self._bump_stat('failed')
                self._emit_needs_attention(candidate, 'needs_identification', identification, reason)
                return

            # which source the tracklist came from rides along into history,
            # so the inbox matcher can reopen the same release.
            match_result.setdefault('source', identification.get('source'))
            confidence = match_result['confidence']
            status = 'matched'

            # Check if individual track matches are strong even if overall confidence
            # is low (e.g. only 2 of 18 album tracks present → low coverage kills
            # overall score, but the 2 tracks match perfectly and should still import)
            high_conf_matches = [m for m in match_result.get('matches', []) if m['confidence'] >= 0.8]
            has_strong_individual_matches = len(high_conf_matches) > 0
            approved_row_id = self._consume_approval(candidate)

            # A re-identify is an explicit user choice — let it auto-process like a
            # strong match (still gated on the global auto_process preference).
            if approved_row_id is not None or ((confidence >= threshold or has_strong_individual_matches
                    or rematch_hint is not None) and auto_process):
                # Phase 5: Auto-process — insert an in-progress row
                # so the UI sees the import the moment it starts,
                # then update it with the final status when done.
                effective_conf = max(confidence, min(m['confidence'] for m in high_conf_matches) if high_conf_matches else 0)
                logger.info(f"[Auto-Import] Processing {candidate.name} — "
                            f"overall: {confidence:.0%}, {len(high_conf_matches)} strong matches, "
                            f"{match_result.get('matched_count', 0)}/{match_result.get('total_tracks', '?')} tracks")

                in_progress_row_id = self._record_in_progress(
                    candidate, identification, match_result,
                    row_id=approved_row_id,
                )
                self._update_active(candidate.folder_hash, status='processing')

                status, process_errors = self._process_matches(
                    candidate, identification, match_result,
                )
                success = status == 'completed'
                confidence = max(confidence, effective_conf)
                if success:
                    self._bump_stat('auto_processed')
                    # Re-identify (#889): only NOW that the new home exists do we
                    # consume the hint and (if replace was chosen) delete the old
                    # row + file — so a failed import never loses the original. Pass
                    # the landing paths so we never delete a file the re-import landed
                    # at the SAME place (picking the release it's already in).
                    if rematch_hint is not None:
                        self._finalize_rematch_hint(rematch_hint, getattr(candidate, '_reid_final_paths', None))
                else:
                    self._bump_stat('failed')

                # Update the in-progress row in place — UI shows the
                # final result without a separate insert race.
                self._finalize_result(
                    in_progress_row_id,
                    status,
                    confidence,
                    error_message='; '.join(process_errors) or None,
                    match_data=match_result,
                )
                # #1289: a partial import leaves files in staging with no
                # warning — the user had no idea 11 of 12 tracks were left
                # behind. Emit needs_attention so the inbox surfaces it.
                # Note: this fires an automation event (supplementary); the
                # primary visible warning is the "Partially imported" inbox
                # row from the Bug 3 fix.
                if status == 'partial':
                    msg = self._partial_import_message(match_result, process_errors)
                    self._emit_needs_attention(
                        candidate, 'partial', identification, msg, confidence)
                elif success:
                    self._clear_finished_folder(candidate)
            elif confidence >= 0.7:
                status = 'pending_review'
                self._bump_stat('pending_review')
                logger.info(f"[Auto-Import] Medium confidence ({confidence:.0%}) — pending review: {candidate.name}")
                self._record_result(candidate, status, confidence,
                                    album_id=identification.get('album_id'),
                                    album_name=identification.get('album_name'),
                                    artist_name=identification.get('artist_name'),
                                    image_url=identification.get('image_url'),
                                    identification_method=identification.get('method'),
                                    match_data=match_result)
                self._emit_needs_attention(candidate, status, identification,
                                           f"{confidence:.0%} match, wants a look", confidence)
            else:
                status = 'needs_identification'
                self._bump_stat('failed')
                logger.info(f"[Auto-Import] Low confidence ({confidence:.0%}) — needs manual ID: {candidate.name}")
                self._record_result(candidate, status, confidence,
                                    album_id=identification.get('album_id'),
                                    album_name=identification.get('album_name'),
                                    artist_name=identification.get('artist_name'),
                                    image_url=identification.get('image_url'),
                                    identification_method=identification.get('method'),
                                    match_data=match_result)
                self._emit_needs_attention(candidate, status, identification,
                                           f"{confidence:.0%} match, too low to trust", confidence)

        except Exception as e:
            logger.error(f"[Auto-Import] Error processing {candidate.name}: {e}")
            self._record_result(candidate, 'failed', 0.0, error_message=str(e))
            self._bump_stat('failed')
            self._emit_needs_attention(candidate, 'failed', None, str(e))
        finally:
            with self._submitted_lock:
                self._submitted_hashes.discard(candidate.folder_hash)
            # Per-candidate UI state goes away with the candidate.
            # No stale "processing track 3/14" because the entry is
            # gone — the UI's polling read returns an empty array.
            self._unregister_active(candidate.folder_hash)

    def _gate_quality_profile(self, profile_id) -> dict:
        """the quality profile the library pre-check judges "the library copy
        is fine" by: the one this import will be checked against. {} falls
        back to the global replace setting, same as the pipeline."""
        try:
            from core.quality.selection import load_profile_by_id
            profile = load_profile_by_id(profile_id)
            return profile if isinstance(profile, dict) else {}
        except Exception:
            return {}

    def _clear_finished_folder(self, candidate: 'FolderCandidate') -> None:
        """opt-in (Import settings): once every track in a folder was imported
        or found already in the library, take what's left of it out of
        staging so it doesn't sit there being listed again."""
        if not self._config_manager or not self._config_manager.get('import.clear_finished_from_staging', False):
            return
        try:
            from core.imports.file_ops import clear_finished_staging
            staging_root = self._resolve_staging_path() or self.staging_path
            removed = clear_finished_staging(staging_root, list(candidate.audio_files or []))
            if removed:
                logger.info(f"[Auto-Import] Cleared {candidate.name} from staging ({len(removed)} item(s))")
        except Exception as e:
            logger.warning(f"[Auto-Import] Could not clear {candidate.name} from staging: {e}")

    def _partial_import_message(self, match_result: Dict,
                                process_errors: List[str]) -> str:
        """#1289: build the needs-attention message for a partial import.

        Two cases: (a) files never matched → stranded in Staging (file counts);
        (b) all matched but some failed post-processing → report the error,
        never "0 file(s) left in Staging".
        """
        matched = match_result.get('matched_count', 0)
        unmatched = len(match_result.get('unmatched_files', []))
        if unmatched:
            return (f"Only {matched} of {matched + unmatched} files matched; "
                    f"{unmatched} file(s) left in Staging")
        first_err = process_errors[0] if process_errors else 'unknown error'
        return f"Import partially failed: {first_err}"

    def _emit_needs_attention(self, candidate: 'FolderCandidate', status: str,
                              identification: Optional[Dict], reason: str,
                              confidence: float = 0.0) -> None:
        """The automation event for a folder the worker could not finish on its
        own. Before this the only way to learn an import was waiting on you
        was to open the page."""
        if not self._automation_engine:
            return
        try:
            ident = identification or {}
            self._automation_engine.emit('import_needs_attention', {
                'folder_name': candidate.name,
                'path': str(getattr(candidate, 'path', '') or ''),
                'status': status,
                'reason': reason,
                'album_name': ident.get('album_name') or '',
                'artist': ident.get('artist_name') or '',
                'confidence': f"{confidence:.0%}" if confidence else '',
                'track_count': str(len(candidate.audio_files)),
            })
        except Exception as e:
            logger.debug("automation emit failed: %s", e)

    # ── Scanning ──

    def _resolve_staging_path(self) -> Optional[str]:
        """The folder this scan reads, resolved the way every OTHER staging
        consumer resolves it.

        This was the one place with its own resolution: a bare isdir() on the
        configured value, then a silent fall back to ./Staging or /app/Staging.
        So a path the shared resolver would have handled — a Windows drive
        letter under Docker, a ~, anything relative to a different CWD — failed
        the isdir(), and the scan quietly read a DIFFERENT folder. It found
        nothing there and reported "0 candidates in ./Staging" on every cycle,
        with no per-file reason, because that folder really was empty, while
        the Albums tab (which does use the shared resolver) read the user's
        actual files. Reported from Docker on TrueNAS, Sept 22 2026.
        """
        configured = self.staging_path
        if self._config_manager:
            configured = self._config_manager.get('import.staging_path', configured)

        resolved = config_root_path(configured, self.staging_path or './Staging')
        if resolved and os.path.isdir(resolved):
            return resolved

        # The legacy fallbacks stay — an install that never configured a path
        # relies on them — but a scan never again reads a folder the user did
        # not ask for without saying so.
        for candidate in ('./Staging', '/app/Staging'):
            fallback = docker_resolve_path(candidate)
            if fallback and os.path.isdir(fallback) and fallback != resolved:
                self._warn_staging_fallback(configured, resolved, fallback)
                return fallback

        logger.warning(
            f"[Auto-Import] Staging folder not found: configured {configured!r} "
            f"(resolved to {resolved!r}) is not a readable directory, and neither "
            f"is ./Staging or /app/Staging. Nothing will be imported. If this is a "
            f"bind mount, check the path exists INSIDE the container and that its "
            f"owner matches the container's PUID/PGID."
        )
        return None

    def _warn_staging_fallback(self, configured: Any, resolved: Optional[str],
                               fallback: str) -> None:
        """Say — once per pair — that the scan is reading somewhere else.

        Silence here is the whole bug: the count in the scan line was honest
        about the folder it read and said nothing about the folder the user
        configured.
        """
        # lazily, not via __init__ alone: this runs inside the scan, and an
        # AttributeError in a WARNING path would take the whole cycle down.
        warned = getattr(self, '_warned_staging_fallbacks', None)
        if warned is None:
            warned = set()
            self._warned_staging_fallbacks = warned

        key = (str(configured), fallback)
        if key in warned:
            logger.debug(
                f"[Auto-Import] Still falling back to {fallback} "
                f"(configured {configured!r})"
            )
            return
        warned.add(key)

        if resolved and os.path.exists(resolved):
            why = f"{resolved!r} exists but is not a readable directory"
        else:
            why = f"{resolved!r} does not exist"
        logger.warning(
            f"[Auto-Import] Configured staging path {configured!r} is unusable "
            f"({why}) — scanning {fallback} instead, which is almost certainly "
            f"NOT where your files are. Any '0 candidates' below is about that "
            f"folder, not yours. If this is a bind mount, check the path exists "
            f"INSIDE the container and that its owner matches PUID/PGID."
        )

    def enumerate_candidates(self, staging: str) -> Tuple[List[FolderCandidate], List[Dict[str, str]]]:
        """The scan without the side effects: candidates plus the directories
        it could not list. The inbox endpoint reads staging through this so
        a page load never rewrites what the worker's own last scan saw."""
        candidates: List[FolderCandidate] = []
        problems: List[Dict[str, str]] = []
        self._scan_directory(staging, candidates, staging_root=staging, problems=problems)
        return candidates, problems

    def _enumerate_folders(self, staging: str) -> List[FolderCandidate]:
        """Find album folder and single file candidates in staging directory (recursive)."""
        candidates, problems = self.enumerate_candidates(staging)
        self._scan_problems = problems
        for problem in problems:
            self._warn_scan_problem(problem)
        if not problems:
            self._warned_scan_problems.clear()
        return candidates

    def _warn_scan_problem(self, problem: Dict[str, str]) -> None:
        """WARNING the first time each path fails, DEBUG after."""
        key = (problem['path'], problem['error'])
        if key in self._warned_scan_problems:
            logger.debug(f"[Auto-Import] Still cannot read {problem['path']}: {problem['error']}")
            return
        self._warned_scan_problems.add(key)
        logger.warning(f"[Auto-Import] Cannot read {problem['path']}: {problem['error']}. "
                       f"Files in it will not be found. If this is a bind mount, check the "
                       f"folder's owner against the container's PUID/PGID.")

    def _scan_directory(self, directory: str, candidates: List[FolderCandidate], staging_root: str = '',
                        problems: Optional[List[Dict[str, str]]] = None):
        """Recursively scan a directory for album folders and loose audio files.

        Loose-file handling:
        - Read each loose file's `album` tag and group by normalised
          album name. Each group becomes its own candidate so a chaotic
          staging root (multiple albums dumped loose) imports correctly
          instead of bundling everything into one fake "album."
        - Untagged loose files become individual single candidates (they
          have nothing to group with).
        - Disc folders at the same level attach to the loose-file group
          whose album tag matches the disc-folder files (typical layout:
          loose files for disc 1 + `Disc 2/`, `Disc 3/` subfolders).
        - Disc folders with no matching loose group become standalone
          multi-disc candidates.

        Recursion rule:
        - Always recurse into non-disc subdirectories. The previous
          rule "only recurse when no loose files exist" silently
          ignored album subfolders sitting next to loose files —
          common when a user moves some tracks out of an album folder
          while leaving the parent album folder intact.
        """
        if problems is None:
            problems = []
        try:
            entries = sorted(os.listdir(directory))
        except OSError as e:
            problems.append({'path': directory, 'error': e.strerror or str(e)})
            return

        loose_files = []
        subdirs = []

        for entry in entries:
            full_path = os.path.join(directory, entry)
            if os.path.isfile(full_path) and os.path.splitext(entry)[1].lower() in AUDIO_EXTENSIONS:
                loose_files.append(full_path)
            elif os.path.isdir(full_path):
                subdirs.append((entry, full_path))

        disc_subdirs = [(n, p) for n, p in subdirs if DISC_FOLDER_RE.match(n)]
        non_disc_subdirs = [(n, p) for n, p in subdirs if not DISC_FOLDER_RE.match(n)]

        # Build disc_structure from disc subdirs once — referenced by
        # both the loose-files branch (to attach matching discs to the
        # right loose-file group) and the disc-only branch.
        disc_files_by_num: Dict[int, List[str]] = {}
        for sub_name, sub_path in disc_subdirs:
            disc_num = int(DISC_FOLDER_RE.match(sub_name).group(1))
            try:
                disc_files = [os.path.join(sub_path, f) for f in sorted(os.listdir(sub_path))
                              if os.path.isfile(os.path.join(sub_path, f))
                              and os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS]
            except OSError as e:
                problems.append({'path': sub_path, 'error': e.strerror or str(e)})
                disc_files = []
            if disc_files:
                disc_files_by_num[disc_num] = disc_files

        if loose_files:
            is_root = bool(staging_root) and os.path.normpath(directory) == os.path.normpath(staging_root)
            self._build_loose_file_candidates(
                directory, loose_files, disc_files_by_num, candidates, is_root=is_root,
            )
        elif disc_files_by_num and not non_disc_subdirs:
            # Disc-only directory — treat THIS directory as the album.
            # Common when a user drops `Disc 1/`, `Disc 2/` straight
            # into staging without an album-level loose-file group.
            audio_files: List[str] = []
            disc_structure: Dict[int, List[str]] = {}
            for disc_num, disc_files in disc_files_by_num.items():
                disc_structure[disc_num] = disc_files
                audio_files.extend(disc_files)

            if audio_files:
                folder_name = os.path.basename(directory)
                folder_hash = _compute_folder_hash(audio_files)
                is_staging_root = bool(staging_root) and os.path.normpath(directory) == os.path.normpath(staging_root)
                candidates.append(FolderCandidate(
                    path=directory, name=folder_name, audio_files=audio_files,
                    disc_structure=disc_structure, folder_hash=folder_hash,
                    is_staging_root=is_staging_root,
                ))

        # Always recurse into non-disc subdirectories — even when this
        # level has loose files. Otherwise album subfolders sitting
        # beside loose tracks get silently ignored (the bug a chaotic
        # staging root surfaced on 2026-05-09).
        for _sub_name, sub_path in non_disc_subdirs:
            self._scan_directory(sub_path, candidates, staging_root=staging_root, problems=problems)

    def _build_loose_file_candidates(
        self,
        directory: str,
        loose_files: List[str],
        disc_files_by_num: Dict[int, List[str]],
        candidates: List[FolderCandidate],
        is_root: bool = True,
    ) -> None:
        """Group loose audio files by `album` tag, build one candidate
        per album group + attach matching disc folders.

        - Tagged files cluster by their album name (case-insensitive,
          whitespace-stripped).
        - Untagged files at the staging ROOT become individual single
          candidates (can't group what we don't have a key for).
        - Untagged files inside a subfolder are that folder's album. The
          folder name is the key we do have, and folder-name
          identification exists for exactly this case; splitting them
          into singles meant it never ran on them.
        - Disc folders attach to whichever loose group's album tag
          matches the first disc-folder track's album tag. Disc folders
          with no matching loose group fall through to a standalone
          multi-disc candidate scoped to that album.
        - When all loose files share one album AND disc folders attach
          to it, the result matches the previous "bundle everything"
          behavior — so single-album staging with parallel disc folders
          (the user's Mr. Morale layout) keeps working unchanged.
        """
        # a re-identify copy is always its own single, whatever its tags say.
        # its hint names the release, and the hint is only read on a
        # one-file candidate (#1567)
        from core.imports.rematch_apply import is_reidentify_copy
        for f in [f for f in loose_files if is_reidentify_copy(f)]:
            candidates.append(FolderCandidate(
                path=f, name=os.path.basename(f), audio_files=[f],
                folder_hash=_compute_folder_hash([f]), is_single=True,
            ))
        loose_files = [f for f in loose_files if not is_reidentify_copy(f)]

        # Group by normalised album tag
        groups: Dict[str, List[str]] = {}
        untagged: List[str] = []
        for f in loose_files:
            try:
                tags = _read_file_tags(f)
            except Exception as exc:
                logger.debug("scan tag read failed for %s: %s", f, exc)
                tags = {}
            album_key = (tags.get('album') or '').strip().lower()
            if album_key:
                groups.setdefault(album_key, []).append(f)
            else:
                untagged.append(f)

        # Attach disc folders to matching groups. Read the first track
        # of each disc to find its album tag and merge accordingly.
        disc_attached_to: Dict[int, str] = {}  # disc_num → album_key
        for disc_num, disc_files in disc_files_by_num.items():
            try:
                first_disc_tags = _read_file_tags(disc_files[0])
            except Exception:
                first_disc_tags = {}
            disc_album_key = (first_disc_tags.get('album') or '').strip().lower()
            if disc_album_key and disc_album_key in groups:
                disc_attached_to[disc_num] = disc_album_key

        # Track which disc nums got merged into a loose group so we
        # don't double-count them in the standalone-disc fallback.
        merged_disc_nums = set(disc_attached_to.keys())

        # Build a candidate per loose-file group
        for album_key, group_files in groups.items():
            audio_files = list(group_files)
            disc_structure: Dict[int, List[str]] = {0: list(group_files)}
            for disc_num, attached_album in disc_attached_to.items():
                if attached_album == album_key:
                    audio_files.extend(disc_files_by_num[disc_num])
                    disc_structure[disc_num] = list(disc_files_by_num[disc_num])

            folder_hash = _compute_folder_hash(audio_files)
            # Use the album tag for the candidate name so the import
            # history shows something meaningful instead of always the
            # parent directory name.
            display_name = group_files[0]
            try:
                first_tags = _read_file_tags(group_files[0])
                if first_tags.get('album'):
                    display_name = first_tags['album']
            except Exception as exc:
                logger.debug("display-name tag read failed for %s: %s", group_files[0], exc)

            # A subfolder holding one album is named by the folder (#1289). The
            # staging root is not a folder anyone named: a lone album's files
            # dropped straight into it were listed as "Staging", and looked up
            # as an album called Staging.
            named_by_folder = len(groups) == 1 and not is_root
            candidates.append(FolderCandidate(
                path=directory,
                name=os.path.basename(directory) if named_by_folder else str(display_name),
                audio_files=audio_files,
                disc_structure=disc_structure if len(disc_structure) > 1 else {},
                folder_hash=folder_hash,
                is_staging_root=is_root,
            ))

        if untagged and not is_root:
            # A subfolder of untagged files is one album named by the folder.
            # Discs nobody claimed by tag belong to it too.
            audio_files = list(untagged)
            disc_structure: Dict[int, List[str]] = {}
            for disc_num, disc_files in disc_files_by_num.items():
                if disc_num not in merged_disc_nums:
                    audio_files.extend(disc_files)
                    disc_structure[disc_num] = list(disc_files)
                    merged_disc_nums.add(disc_num)
            if disc_structure:
                disc_structure[0] = list(untagged)
            candidates.append(FolderCandidate(
                path=directory,
                name=os.path.basename(directory),
                audio_files=audio_files,
                disc_structure=disc_structure,
                folder_hash=_compute_folder_hash(audio_files),
            ))
        else:
            # Untagged singles at the root — one candidate per file.
            for f in untagged:
                audio_files = [f]
                folder_hash = _compute_folder_hash(audio_files)
                candidates.append(FolderCandidate(
                    path=f, name=os.path.basename(f),
                    audio_files=audio_files, folder_hash=folder_hash, is_single=True,
                ))

        # Standalone disc folders (no loose group claimed them) — bundle
        # into a multi-disc candidate scoped to the directory.
        unattached_discs = {
            n: files for n, files in disc_files_by_num.items()
            if n not in merged_disc_nums
        }
        if unattached_discs:
            audio_files = []
            disc_structure = {}
            for disc_num, disc_files in unattached_discs.items():
                disc_structure[disc_num] = disc_files
                audio_files.extend(disc_files)
            folder_hash = _compute_folder_hash(audio_files)
            candidates.append(FolderCandidate(
                path=directory,
                name=f"{os.path.basename(directory)} (loose discs)",
                audio_files=audio_files,
                disc_structure=disc_structure,
                folder_hash=folder_hash,
            ))

    def _is_folder_stable(self, candidate: FolderCandidate) -> bool:
        """Check if the candidate's audio files have stopped changing.

        Keyed on folder_hash, NOT path — multiple candidates can share
        a path (loose-file groups at the same directory level) so
        path-keyed snapshots would overwrite each other's mtimes and
        make stability checks unreliable for sibling candidates.
        """
        try:
            current_mtime = sum(os.path.getmtime(f) for f in candidate.audio_files if os.path.exists(f))
        except OSError:
            return False

        prev = self._folder_snapshots.get(candidate.folder_hash)
        self._folder_snapshots[candidate.folder_hash] = current_mtime

        if prev is None:
            return False  # First scan — wait for next cycle to confirm stability
        return abs(current_mtime - prev) < 0.01  # Unchanged

    def _is_already_processed(self, candidate: FolderCandidate) -> bool:
        """Whether this folder already has a terminal auto-import row.

        'partial' is terminal like 'failed': recovery is the user's explicit
        re-identify / re-import action, not another automatic pass.

        Two lookups, because ``folder_hash`` is CONTENT-derived
        (``_compute_folder_hash`` = basename:size of the folder's audio files).
        A successful import moves the matched tracks out, so what is left hashes
        to something the history has never seen — the status check alone can
        never fire for a remnant, and the folder gets identified as a brand-new
        album and imported again. That path is on the happy path now that
        leftovers ARE a normal outcome (quality-dedup losers). The second lookup
        matches on ``folder_path`` and only claims the folder when every file
        still in it was recorded as a leftover of that finished run, so a new
        album dropped into the same path — which shares no filename with the
        leftovers — is still picked up.
        """
        try:
            conn = self.database._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT status FROM auto_import_history WHERE folder_hash = ?"
                    " ORDER BY created_at DESC LIMIT 1",
                    (candidate.folder_hash,),
                )
                row = cursor.fetchone()
                if row is not None:
                    return row['status'] in _TERMINAL_IMPORT_STATUSES
                return self._is_import_remnant(cursor, candidate)
            finally:
                conn.close()
        except Exception:
            return False

    def _is_import_remnant(self, cursor, candidate: FolderCandidate) -> bool:
        """Whether ``candidate`` is only what a finished import left behind."""
        current = {os.path.basename(f) for f in (candidate.audio_files or [])}
        if not current:
            return False
        cursor.execute(
            "SELECT match_data FROM auto_import_history WHERE folder_path = ?"
            f" AND status IN ({','.join('?' * len(_TERMINAL_IMPORT_STATUSES))})"
            " ORDER BY created_at DESC LIMIT 1",
            (candidate.path, *_TERMINAL_IMPORT_STATUSES),
        )
        row = cursor.fetchone()
        if row is None or not row['match_data']:
            return False
        try:
            data = json.loads(row['match_data'])
            leftovers = set(data.get('unmatched_files') or [])
            # files the run left alone because the library already has them
            leftovers.update(
                m.get('file') for m in data.get('matches') or []
                if isinstance(m, dict) and m.get('import_status') == 'skipped_owned' and m.get('file')
            )
            # and what a clean-up of the finished folder left there (#3159)
            cleanup = data.get('cleanup')
            if isinstance(cleanup, dict):
                leftovers.update(k.get('file') for k in cleanup.get('kept') or [] if isinstance(k, dict))
        except (ValueError, TypeError, AttributeError):
            return False
        return bool(leftovers) and current <= leftovers

    def _consume_approval(self, candidate: FolderCandidate) -> Optional[int]:
        """Atomically claim one approval bound to this exact candidate."""
        conn = None
        try:
            conn = self.database._get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, folder_path FROM auto_import_history "
                "WHERE folder_hash = ? AND status = 'approved' "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (candidate.folder_hash,),
            )
            row = cursor.fetchone()
            if not row or os.path.realpath(row['folder_path']) != os.path.realpath(candidate.path):
                return None
            cursor.execute(
                "UPDATE auto_import_history SET status = 'processing' "
                "WHERE id = ? AND status = 'approved'",
                (row['id'],),
            )
            claimed_id = row['id'] if cursor.rowcount == 1 else None
            conn.commit()
            return claimed_id
        except Exception as e:
            logger.error("[Auto-Import] Could not consume approval: %s", e)
            return None
        finally:
            if conn is not None:
                conn.close()

    # ── Re-identify hints (#889) ──

    def _resolve_rematch_hint(self, candidate: 'FolderCandidate'):
        """If this staged file carries a user-designated re-identify hint, return
        ``(hint, identification)`` so matching skips the guessing tiers; otherwise
        ``(None, None)`` and the caller falls back to normal identification.

        Fail-safe: ANY error (no table, DB hiccup) returns ``(None, None)`` so a
        re-identify problem can never break ordinary auto-import. Only single-file
        candidates are eligible — a re-identify always stages exactly one track."""
        try:
            files = candidate.audio_files or []
            if len(files) != 1:
                return None, None
            from core.imports.rematch_hints import (
                build_identification_from_hint,
                find_hint_for_file,
                quick_file_signature,
            )
            file_path = files[0]
            sig = quick_file_signature(file_path)
            conn = self.database._get_connection()
            try:
                cursor = conn.cursor()
                hint = find_hint_for_file(cursor, file_path, sig)
            finally:
                conn.close()
            if hint is None:
                return None, None
            logger.info("[Auto-Import] Re-identify hint for %s → %s '%s' (%s)",
                        candidate.name, hint.album_type or 'release',
                        hint.album_name or '?', hint.source)
            return hint, build_identification_from_hint(hint)
        except Exception as e:
            logger.debug("[Auto-Import] rematch-hint lookup skipped: %s", e)
            return None, None

    def _finalize_rematch_hint(self, hint, new_paths=None) -> None:
        """Post-success: delete the replaced library row + file (if the user chose
        replace) and consume the hint so it's single-use. ``new_paths`` are where the
        re-import landed — passed through so the same-home guard never deletes a file
        the import wrote at the old location. Best-effort — a cleanup failure is
        logged, never raised, since the re-import already succeeded."""
        try:
            from core.imports.rematch_hints import consume_hint, delete_replaced_track

            def _resolve_old(stored):
                # The old row's path is a STORED path (Docker/media-server view) — map
                # it to a file this process can actually unlink, same as everywhere else.
                try:
                    from core.library.path_resolver import resolve_library_file_path
                    return resolve_library_file_path(stored, config_manager=getattr(self, '_config_manager', None))
                except Exception:
                    return None

            conn = self.database._get_connection()
            try:
                cursor = conn.cursor()
                removed = delete_replaced_track(cursor, hint.replace_track_id,
                                                resolve_fn=_resolve_old, new_paths=new_paths,
                                                id_space=hint.replace_id_space,
                                                file_id=hint.replace_file_id)
                consume_hint(cursor, hint.id)
                conn.commit()
            finally:
                conn.close()
            # a folded row's wishlist withdrawals (#2193)
            try:
                from core.library2.mirror_outbox import drain_soon
                drain_soon(self.database)
            except Exception as e:  # noqa: BLE001 - the outbox catches up later
                logger.debug("[Auto-Import] outbox drain after re-identify skipped: %s", e)
            if removed:
                logger.info("[Auto-Import] Re-identify replaced old track — removed %s", removed)
        except Exception as e:
            logger.warning("[Auto-Import] rematch-hint finalize failed (import still OK): %s", e)

    # ── Identification ──

    def _sibling_identification(self, candidate: FolderCandidate) -> Optional[Dict]:
        """#2220: the identification of the release this folder's other
        tracks were imported to, when every file left in it was part of that
        run and its album tags still say it's that album. None otherwise, and
        the folder is identified the usual way.

        a few leftovers searched on their own score the release search
        differently (the track count is part of the score), so they landed on
        another edition and the library listed the album twice."""
        try:
            conn = self.database._get_connection()
            try:
                cursor = conn.cursor()
                paths = list(dict.fromkeys([candidate.path, os.path.normpath(candidate.path)]))
                statuses = _TERMINAL_IMPORT_STATUSES + ('retried',)
                cursor.execute(
                    f"SELECT * FROM auto_import_history WHERE folder_path IN ({','.join('?' * len(paths))})"
                    f" AND status IN ({','.join('?' * len(statuses))})"
                    " ORDER BY created_at DESC, id DESC LIMIT 20",
                    (*paths, *statuses),
                )
                rows = [dict(r) for r in cursor.fetchall()]
            finally:
                conn.close()
        except Exception as e:
            logger.debug("[Auto-Import] sibling release lookup skipped: %s", e)
            return None
        sibling = sibling_release(rows, candidate.audio_files or [])
        if not sibling:
            return None
        try:
            from core.imports.text_matching import album_similarity
        except Exception:
            album_similarity = None
        album_tags = [(_read_file_tags(f) or {}).get('album') for f in candidate.audio_files]
        if not tags_agree_with_album(album_tags, sibling['album_name'], album_similarity):
            logger.info("[Auto-Import] '%s': the files' album tags don't say %r, "
                        "identifying them on their own", candidate.name, sibling['album_name'])
            return None
        logger.info("[Auto-Import] '%s': the rest of this folder went to %r (%s %s), "
                    "matching what's left against it", candidate.name,
                    sibling['album_name'], sibling['source'], sibling['album_id'])
        return {
            'album_id': sibling['album_id'],
            'album_name': sibling['album_name'],
            'artist_name': sibling['artist_name'],
            'artist_id': '',
            'image_url': sibling['image_url'],
            'release_date': '',
            'total_tracks': sibling['total_tracks'],
            'source': sibling['source'],
            'method': 'sibling_release',
            # the user's earlier import already settled which release this is
            'identification_confidence': 1.0,
            # one leftover is still a track of the album, not a single
            'force_album_match': True,
        }

    def _identify_folder(self, candidate: FolderCandidate) -> Optional[Dict]:
        """Identify what album/track a folder or single file contains."""

        if candidate.is_single:
            return self._identify_single(candidate)

        # Strategy 0: exact identifiers — a Spotify link in the comment tag or
        # ISRC codes resolve the album with no text matching at all (Sokhi:
        # Japanese releases fail the text search while their tags carry both).
        exact_result = self._identify_from_exact_ids(candidate)
        if exact_result:
            return exact_result

        # Strategy 1: Read tags
        tag_result = self._identify_from_tags(candidate)
        if tag_result:
            return tag_result

        # Strategy 2: Parse folder name (skip when the candidate is the staging
        # root itself — the folder name is meaningless and will false-match
        # against random albums in the metadata source).
        if candidate.is_staging_root:
            logger.info(f"[Auto-Import] Skipping folder-name identification for staging root '{candidate.name}' — would false-match. Falling through to AcoustID.")
        else:
            folder_result = self._identify_from_folder_name(candidate)
            if folder_result:
                return folder_result

        # Strategy 3: AcoustID fingerprint
        acoustid_result = self._identify_from_acoustid(candidate)
        if acoustid_result:
            return acoustid_result

        return None

    def _identify_single(self, candidate: FolderCandidate) -> Optional[Dict]:
        """Identify a single audio file from tags, filename, or AcoustID."""
        file_path = candidate.audio_files[0]
        tags = _read_file_tags(file_path)

        artist = tags.get('artist', '')
        title = tags.get('title', '')
        album = tags.get('album', '')

        # Exact identifiers first (Sokhi): a Spotify comment-link or ISRC gives
        # canonical names, fixing text-search failures (JP releases). Refines
        # the search terms only — the normal single-track search still decides.
        if tags.get('spotify_track_id') or tags.get('isrc'):
            try:
                from core.imports.exact_id_discovery import default_resolvers, discover_album_from_ids
                resolve_spotify, resolve_isrc = default_resolvers()
                found = discover_album_from_ids([tags], resolve_spotify_track=resolve_spotify,
                                                resolve_isrc=resolve_isrc)
                if found:
                    logger.info(f"[Auto-Import] Exact-ID identity for single '{candidate.name}': "
                                f"'{found['artist']}' - '{found.get('title') or title}' (via {found['via']})")
                    artist = found['artist'] or artist
                    album = found['album'] or album
                    title = found.get('title') or title
            except Exception as e:
                logger.debug(f"[Auto-Import] exact-id single identity skipped: {e}")

        # Fallback: parse filename (Artist - Title.ext)
        if not artist or not title:
            basename = os.path.splitext(os.path.basename(file_path))[0]
            parts = re.split(r'\s*[-–—]\s*', basename, maxsplit=1)
            if len(parts) == 2:
                artist = artist or parts[0].strip()
                title = title or parts[1].strip()
            elif not title:
                title = basename.strip()

        if not title:
            return None

        # Search metadata source for track
        result = self._search_single_track(artist, title, album)
        if result and result.get('identification_confidence', 0) >= 0.8:
            return result

        # Fallback: AcoustID fingerprint (also used when metadata match is weak)
        try:
            from core.acoustid_client import AcoustIDClient
            client = AcoustIDClient()
            fp_result = client.fingerprint_and_lookup(file_path)
            if fp_result and fp_result.get('recordings'):
                best = fp_result['recordings'][0]
                # AcoustID can return None for artist/title on new releases —
                # fall back to tag data we already have
                fp_artist = best.get('artist') or artist
                fp_title = best.get('title') or title
                if fp_artist and fp_title:
                    fp_result2 = self._search_single_track(fp_artist, fp_title, '')
                    if fp_result2 and fp_result2.get('identification_confidence', 0) >= 0.8:
                        fp_result2['method'] = 'acoustid'
                        return fp_result2
                    # Keep weak AcoustID result as fallback
                    if fp_result2 and (not result or fp_result2.get('identification_confidence', 0) > result.get('identification_confidence', 0)):
                        result = fp_result2
        except Exception as e:
            logger.debug("acoustid fingerprint fallback failed: %s", e)

        # If we have good tag data (artist + title), prefer tag-based identification
        # over a weak metadata/AcoustID result — tags from post-processed files are reliable
        if artist and title and tags.get('artist'):
            tag_conf = 0.85  # High confidence for files with proper embedded tags
            # Use the metadata result's image/album data if available, but trust tag identity
            tag_result = {
                'album_id': result.get('album_id') if result else None,
                'album_name': album or (result.get('album_name') if result else None) or title,
                'artist_name': artist,
                # Carry the metadata-source artist ID forward when the
                # search result had one — without this the standalone
                # library write can't populate the source-id column on
                # the artists row even though we know the ID.
                # only when the search result's artist is the tags' artist: its
                # id beside another name put a cast's id on a singer (#2762)
                'artist_id': (result.get('artist_id', '') if result and _same_artist(
                    result.get('artist_name'), artist) else ''),
                'track_name': title,
                'image_url': result.get('image_url', '') if result else '',
                'release_date': tags.get('year', '') or (result.get('release_date', '') if result else ''),
                'track_number': tags.get('track_number', 1),
                'total_tracks': result.get('total_tracks', 1) if result else 1,
                'source': result.get('source', 'tags') if result else 'tags',
                'method': 'tags',
                'identification_confidence': tag_conf,
                'is_single': True,
                'track_id': result.get('track_id', '') if result else '',
            }
            return tag_result

        # If AcoustID didn't help but we had a weak metadata match, use it
        if result:
            return result

        # Last resort: filename-only identification
        if title:
            return {
                'album_id': None,
                'album_name': title,
                'artist_name': artist or 'Unknown Artist',
                'track_name': title,
                'image_url': '',
                'release_date': '',
                'track_number': 1,
                'total_tracks': 1,
                'source': 'tags',
                'method': 'filename',
                'identification_confidence': 0.5,
                'is_single': True,
            }

        return None

    def _search_single_track(self, artist: str, title: str, album: str) -> Optional[Dict]:
        """Search metadata source for a single track match."""
        try:
            from core.metadata_service import get_primary_source, get_client_for_source

            source = get_primary_source()
            client = get_client_for_source(source)
            if not client or not hasattr(client, 'search_tracks'):
                return None

            # search_song picks the best query per source (Deezer: the exact-title
            # filter plus a plain search). A plain "artist title" search with
            # limit=5 returned only the reprise and karaoke copies for some songs,
            # so the real one never reached the scoring below.
            from core.metadata.song_search import search_song
            results = search_song(client, title, artist, limit=10)
            if not results:
                return None

            # Score results
            from core.imports.text_matching import artist_similarity, title_similarity

            best_result = None
            best_score = 0

            for r in results:
                r_title = getattr(r, 'name', '') or getattr(r, 'title', '') or ''
                r_artists = getattr(r, 'artists', [])
                r_artist = ''
                if r_artists:
                    a = r_artists[0]
                    r_artist = a.get('name', str(a)) if isinstance(a, dict) else str(a)

                score = title_similarity(title, r_title) * 0.6
                if artist:
                    score += artist_similarity(artist, r_artist) * 0.4

                if score > best_score:
                    best_score = score
                    best_result = r

            if not best_result or best_score < 0.5:
                return None

            r_artist = ''
            r_artist_id = ''
            r_album = ''
            r_album_id = ''
            r_image = ''
            if hasattr(best_result, 'artists') and best_result.artists:
                a = best_result.artists[0]
                if isinstance(a, dict):
                    r_artist = a.get('name', str(a))
                    r_artist_id = str(a.get('id', '') or '')
                else:
                    r_artist = str(a)

            # Extract image — try direct image_url first (Deezer), then album.images (Spotify)
            r_image = getattr(best_result, 'image_url', '') or ''
            if hasattr(best_result, 'album'):
                alb = best_result.album
                if isinstance(alb, dict):
                    r_album = alb.get('name', '')
                    r_album_id = alb.get('id', '')
                    if not r_image:
                        images = alb.get('images', [])
                        if images:
                            r_image = images[0].get('url', '') if isinstance(images[0], dict) else str(images[0])
                elif isinstance(alb, str):
                    r_album = alb

            # Extract track number and release date from the matched result
            r_track_number = getattr(best_result, 'track_number', None) or 1
            r_release_date = getattr(best_result, 'release_date', '') or ''

            return {
                'album_id': r_album_id or None,
                'album_name': r_album or title,
                'artist_name': r_artist or artist or '',
                'artist_id': r_artist_id,
                'track_name': getattr(best_result, 'name', '') or title,
                'track_id': getattr(best_result, 'id', ''),
                'image_url': r_image,
                'release_date': r_release_date,
                'track_number': r_track_number,
                'total_tracks': getattr(best_result, 'total_tracks', 1) or 1,
                'source': source,
                'method': 'tags',
                'identification_confidence': best_score,
                'is_single': True,
            }

        except Exception as e:
            logger.debug(f"Single track search failed for '{artist} - {title}': {e}")
            return None

    def _identify_from_exact_ids(self, candidate: FolderCandidate) -> Optional[Dict]:
        """Strategy 0: resolve the album from exact identifiers in the files'
        tags — Spotify comment-links (1:1) first, then ISRC consensus across
        the folder (one recording lives on many releases; the album that
        contains MOST of the folder's codes is the album). On a hit the
        canonical artist+album feed the normal source search, so everything
        downstream (track pairing, which is already ISRC-aware) is unchanged.
        Fail-safe: any error falls through to the text strategies."""
        try:
            from core.imports.exact_id_discovery import default_resolvers, discover_album_from_ids
            tags_list = [_read_file_tags(f) for f in candidate.audio_files[:10]]
            if not any(t.get('spotify_track_id') or t.get('isrc') for t in tags_list):
                return None
            resolve_spotify, resolve_isrc = default_resolvers()
            found = discover_album_from_ids(
                tags_list,
                resolve_spotify_track=resolve_spotify,
                resolve_isrc=resolve_isrc,
            )
            if not found:
                return None
            logger.info(f"[Auto-Import] Exact-ID identification for '{candidate.name}': "
                        f"'{found['artist']}' - '{found['album']}' (via {found['via']})")
            return self._search_metadata_source(found['artist'], found['album'],
                                                f"exact-ids ({found['via']})", candidate)
        except Exception as e:
            logger.debug(f"[Auto-Import] exact-id identification skipped: {e}")
            return None

    def _identify_from_tags(self, candidate: FolderCandidate) -> Optional[Dict]:
        """Try to identify album from embedded file tags."""
        tags_list = []
        sampled = candidate.audio_files[:20]  # Cap at 20 files
        for f in sampled:
            tags = _read_file_tags(f)
            if tags['album'] and tags['artist']:
                tags_list.append(tags)

        if len(tags_list) < max(1, len(sampled) * 0.5):
            logger.info(f"[Auto-Import] Tag identification rejected for '{candidate.name}' — only {len(tags_list)}/{len(sampled)} files have album+artist tags (need >=50%)")
            return None  # Less than 50% of files have usable tags

        # Group by album first (album-level identity). Per-track artist often
        # varies due to features ("Artist", "Artist, Drake", etc.) so grouping
        # by (album, artist) fragments consensus on a real album. Pick the
        # dominant album, then within that album pick the most-common artist
        # (which will usually be the album's primary artist).
        album_counts = {}
        for t in tags_list:
            album_key = t['album'].lower().strip()
            album_counts[album_key] = album_counts.get(album_key, 0) + 1

        if not album_counts:
            return None

        best_album, best_album_count = max(album_counts.items(), key=lambda x: x[1])
        if best_album_count < len(tags_list) * 0.6:
            sample = ', '.join([f"'{a}' x{c}" for a, c in sorted(album_counts.items(), key=lambda x: -x[1])[:3]])
            logger.info(f"[Auto-Import] Tag identification rejected for '{candidate.name}' — best album '{best_album}' only {best_album_count}/{len(tags_list)} files (need >=60%). Top albums: {sample}")
            return None

        # Most-common artist among files matching the dominant album
        artist_counts = {}
        for t in tags_list:
            if t['album'].lower().strip() == best_album:
                a = t['artist'].lower().strip()
                if a:
                    artist_counts[a] = artist_counts.get(a, 0) + 1
        if not artist_counts:
            return None
        artist_name, _ = max(artist_counts.items(), key=lambda x: x[1])

        return self._search_metadata_source(artist_name, best_album, 'tags', candidate)

    def _identify_from_folder_name(self, candidate: FolderCandidate) -> Optional[Dict]:
        """Try to identify album from folder name."""
        artist, album = _parse_folder_name(candidate.name)
        query = f"{artist} {album}" if artist else album
        return self._search_metadata_source(artist, album, 'folder_name', candidate, query=query)

    def _identify_from_acoustid(self, candidate: FolderCandidate) -> Optional[Dict]:
        """Try to identify album by fingerprinting a few files."""
        try:
            from core.acoustid_client import AcoustIDClient
            client = AcoustIDClient()
        except Exception:
            return None

        # Fingerprint first 3 files
        identified_artists = []
        identified_albums = []
        for f in candidate.audio_files[:3]:
            try:
                result = client.fingerprint_and_lookup(f)
                if result and result.get('recordings'):
                    best = result['recordings'][0]
                    if best.get('artist'):
                        identified_artists.append(best['artist'])
                    # Try to get album from recording
                    # AcoustID doesn't directly give album — use artist+title to search
                time.sleep(1)  # Rate limit
            except Exception:
                continue

        if not identified_artists:
            return None

        # Most common artist
        from collections import Counter
        artist = Counter(identified_artists).most_common(1)[0][0]
        return self._search_metadata_source(artist, candidate.name, 'acoustid', candidate)

    def _search_metadata_source(self, artist: Optional[str], album: str,
                                 method: str, candidate: FolderCandidate,
                                 query: str = None) -> Optional[Dict]:
        """Search configured metadata sources for an album match.

        Iterates `get_source_priority(get_primary_source())` so primary
        is tried first and the rest are tried as fallback. Returns the
        FIRST source whose best result clears the 0.4 score threshold.

        Pre-fix this only queried the primary, which meant indie/niche
        albums missing from the user's primary (e.g. Bandcamp releases
        not on Spotify) failed auto-import even when manual search
        could find them on Tidal/Deezer. The manual search bar at the
        bottom of the Import tab already iterates the full source
        chain via `search_import_albums` — this aligns auto-import
        with that behavior.
        """
        try:
            from core.metadata_service import (
                get_primary_source,
                get_source_priority,
                get_client_for_source,
            )

            primary_source = get_primary_source()
            source_chain = get_source_priority(primary_source)
            search_query = query or (f"{artist} {album}" if artist else album)

            for source in source_chain:
                client = get_client_for_source(source)
                if not client or not hasattr(client, 'search_albums'):
                    continue

                try:
                    results = client.search_albums(search_query, limit=5)
                except Exception as e:
                    # Per-source failures (rate limit, auth, transient HTTP)
                    # shouldn't abort the fallback chain. Log + continue.
                    logger.debug(
                        f"Auto-import: search_albums failed on {source}: {e}"
                    )
                    continue

                if not results:
                    continue

                # Score each result via the pure helper. Helper is
                # tested independently in
                # `tests/imports/test_album_search_scoring.py` so the
                # weight math is pinned at the function boundary, not
                # through the orchestrator path.
                from core.imports.album_matching import (
                    ALBUM_SEARCH_THRESHOLD,
                    albums_within_name_margin,
                    default_quality_rank,
                    extract_tracks_from_album_data,
                    pick_album_by_duration_fit,
                    score_album_search_result,
                )

                file_count = len(candidate.audio_files)
                scored_results: List[Tuple[float, Any]] = []
                for r in results:
                    score = score_album_search_result(r, album, artist, file_count)
                    if score >= ALBUM_SEARCH_THRESHOLD:
                        scored_results.append((score, r))
                scored_results.sort(key=lambda item: item[0], reverse=True)

                if not scored_results:
                    if source != primary_source:
                        logger.debug(
                            f"Auto-import: {source} best score below threshold "
                            f"for '{album}', trying next source"
                        )
                    continue

                best_score = scored_results[0][0]
                best_result = scored_results[0][1]

                # Near-duplicate album hits (e.g. "3 Nights 4 Days" vs
                # "3 Nights And 4 Days") often score within a few points.
                # Fetch tracklists and prefer the release whose durations
                # match the staged files.
                if len(scored_results) > 1 and hasattr(client, 'get_album'):
                    file_tags = {
                        f: _read_file_tags(f) for f in candidate.audio_files
                    }
                    if any(int(t.get('duration_ms') or 0) > 0 for t in file_tags.values()):
                        similar = albums_within_name_margin(scored_results)
                        tracks_by_album_id: Dict[str, List] = {}
                        for _s, result in similar:
                            album_id = str(getattr(result, 'id', '') or '')
                            if not album_id or album_id in tracks_by_album_id:
                                continue
                            try:
                                album_data = client.get_album(album_id)
                                if album_data:
                                    tracks_by_album_id[album_id] = (
                                        extract_tracks_from_album_data(album_data)
                                    )
                            except Exception as exc:
                                logger.debug(
                                    "Auto-import: get_album failed for %s "
                                    "during duration disambiguation: %s",
                                    album_id, exc,
                                )
                        if tracks_by_album_id:
                            picked, duration_fit, used_tiebreak = (
                                pick_album_by_duration_fit(
                                    scored_results,
                                    file_tags,
                                    tracks_by_album_id,
                                )
                            )
                            if used_tiebreak:
                                logger.info(
                                    "[Auto-Import] Duration tiebreak for '%s' "
                                    "on %s: chose %r (id %s, fit %.0f%%) over "
                                    "%r (id %s) — near-identical name scores",
                                    album,
                                    source,
                                    picked.name,
                                    getattr(picked, 'id', ''),
                                    duration_fit * 100,
                                    best_result.name,
                                    getattr(best_result, 'id', ''),
                                )
                                best_result = picked

                # Get image
                image_url = ''
                if hasattr(best_result, 'image_url'):
                    image_url = best_result.image_url or ''
                elif hasattr(best_result, 'images') and best_result.images:
                    img = best_result.images[0]
                    image_url = img.get('url', '') if isinstance(img, dict) else str(img)

                r_artist = ''
                r_artist_id = ''
                if hasattr(best_result, 'artists') and best_result.artists:
                    a = best_result.artists[0]
                    if isinstance(a, dict):
                        r_artist = a.get('name', str(a))
                        # Surface the metadata-source artist ID so the
                        # standalone-library write can land it on the right
                        # `<source>_artist_id` column. Without this the
                        # artists row gets created but with NULL on the
                        # source-id, and watchlist scans can't recognise
                        # the artist as already in library by stable ID.
                        r_artist_id = str(a.get('id', '') or '')
                    else:
                        r_artist = str(a)

                # Get release date
                release_date = getattr(best_result, 'release_date', '') or ''

                if source != primary_source:
                    logger.info(
                        f"Auto-import: identified '{album}' via fallback "
                        f"source {source!r} (score {best_score:.2f}, primary "
                        f"{primary_source!r} returned nothing usable)"
                    )

                return {
                    'album_id': best_result.id,
                    'album_name': best_result.name,
                    'artist_name': r_artist or artist or '',
                    'artist_id': r_artist_id,
                    'image_url': image_url,
                    'release_date': release_date,
                    'total_tracks': getattr(best_result, 'total_tracks', 0),
                    'source': source,
                    'method': method,
                    'identification_confidence': best_score,
                    # the same album's other editions on this source: the
                    # matcher tries them when this one leaves files behind (#2220)
                    'edition_candidates': edition_alternates(
                        best_result, [r for _s, r in scored_results]),
                }

            return None

        except Exception as e:
            logger.debug(f"Metadata search failed for '{album}': {e}")
            return None

    # ── Track Matching ──

    def _match_tracks(self, candidate: FolderCandidate, identification: Dict) -> Optional[Dict]:
        """Match staging files to the identified album's tracklist."""
        # Singles: no album tracklist to match against — the file IS the match.
        # force_album_match (set by a re-identify hint) overrides this: even a lone
        # staged file is matched INTO the chosen album, so it inherits the album's
        # year / track number / art instead of the bare singles stub (#889).
        if not identification.get('force_album_match') and (candidate.is_single or identification.get('is_single')):
            conf = identification.get('identification_confidence', 0.7)
            track_data = {
                'name': identification.get('track_name', identification.get('album_name', '')),
                'artists': [{'name': identification.get('artist_name', '')}],
                'id': identification.get('track_id', ''),
                'track_number': identification.get('track_number', 1),
                'disc_number': 1,
            }
            return {
                'matches': [{'track': track_data, 'file': candidate.audio_files[0], 'confidence': conf}],
                'unmatched_files': [],
                'total_tracks': 1,
                'matched_count': 1,
                'coverage': 1.0,
                'confidence': conf,
                'album_data': {'id': identification.get('album_id') or '', 'name': identification.get('album_name', ''),
                               'tracks': {'items': [track_data]}},
            }

        try:
            source = identification['source']
            album_id = identification['album_id']
            album_data, tracks = self._fetch_release_tracks(
                candidate, source, album_id, identification.get('album_name', ''))
            if not tracks:
                return None

            # Read tags for all files
            file_tags = {}
            for f in candidate.audio_files:
                file_tags[f] = _read_file_tags(f)

            matches, unmatched_files, duplicate_files = self._pair_files(
                candidate, identification, tracks, file_tags)

            # #2220: the release the search picked can lack some of the
            # folder's songs (a standard edition for a deluxe rip, one of a
            # mixtape's several uploads). the folder imports as one unit, so
            # an edition of the same album that takes more of its files wins
            # here, before anything moves: the leftovers used to be imported
            # on their own later, onto another release of the same album.
            album_data, tracks, matches, unmatched_files, duplicate_files = (
                self._prefer_covering_edition(
                    candidate, identification, file_tags,
                    (album_data, tracks, matches, unmatched_files, duplicate_files)))
            if not matches:
                return None

            # Compute overall confidence
            album_conf = identification.get('identification_confidence', 0.5)
            avg_track_conf = sum(m['confidence'] for m in matches) / len(matches) if matches else 0
            coverage = len(matches) / len(tracks) if tracks else 0
            overall = album_conf * avg_track_conf * coverage

            return {
                'matches': matches,
                'unmatched_files': unmatched_files,
                # quality-dedup losers among the leftovers. dropped here before,
                # so every lower-quality copy counted as an unclaimed song and a
                # healthy album came out 'partial' (#2220)
                'duplicate_files': duplicate_files,
                'left_behind': self._left_behind_reasons(
                    identification, tracks, unmatched_files, duplicate_files),
                'total_tracks': len(tracks),
                'matched_count': len(matches),
                'coverage': round(coverage, 3),
                'confidence': round(overall, 3),
                'album_data': album_data,
            }

        except Exception as e:
            logger.error(f"Track matching error: {e}")
            return None

    def _fetch_release_tracks(self, candidate: FolderCandidate, source: str,
                              album_id: Any, album_name: str) -> Tuple[Optional[Dict], List]:
        """the release and its tracklist from ``source``. (None, []) when the
        source can't give one; the reason is logged."""
        from core.metadata_service import get_client_for_source

        client = get_client_for_source(source)
        if not client:
            logger.warning(
                "[Auto-Import] Match aborted for '%s' — no client available "
                "for source '%s'. Identification probably came from a source "
                "that's no longer configured.",
                candidate.name, source,
            )
            return None, []

        album_data = None
        if hasattr(client, 'get_album'):
            album_data = client.get_album(album_id)

        # Fallback: try get_album_metadata (Deezer) or get_album_tracks
        if not album_data and hasattr(client, 'get_album_metadata'):
            album_data = client.get_album_metadata(str(album_id), include_tracks=True)
        if not album_data and hasattr(client, 'get_album_tracks'):
            tracks_data = client.get_album_tracks(str(album_id))
            if tracks_data:
                album_data = {'id': album_id, 'name': album_name, 'tracks': tracks_data}

        if not album_data:
            logger.warning(
                "[Auto-Import] Match aborted for '%s' — source '%s' returned "
                "no album data for id %r. Album probably exists in the "
                "search index but get_album endpoint can't fetch it (rate "
                "limit / region restriction / id-format mismatch).",
                candidate.name, source, album_id,
            )
            return None, []

        # Extract tracks — handle various response formats
        tracks = []
        if isinstance(album_data, dict):
            if 'tracks' in album_data:
                raw = album_data['tracks']
                if isinstance(raw, dict) and 'items' in raw:
                    tracks = raw['items']
                elif isinstance(raw, dict) and 'data' in raw:
                    tracks = raw['data']  # Deezer format
                elif isinstance(raw, list):
                    tracks = raw
            elif 'items' in album_data:
                tracks = album_data['items']

        if not tracks:
            logger.warning(
                "[Auto-Import] Match aborted for '%s' — source '%s' returned "
                "album data but no tracks. album_data keys: %s",
                candidate.name, source,
                list(album_data.keys()) if isinstance(album_data, dict) else type(album_data).__name__,
            )
            return album_data, []
        return album_data, tracks

    def _pair_files(self, candidate: FolderCandidate, identification: Dict,
                    tracks: List, file_tags: Dict) -> Tuple[List, List, List]:
        """the folder's files paired to ``tracks``: (matches, unmatched,
        quality duplicates among the unmatched)."""
        # Dedup + match — both lifted into core.imports.album_matching
        # so the matching algorithm is unit-testable in isolation
        # (no worker instantiation, no metadata-client mocking, no
        # _read_file_tags monkeypatch). Worker still owns I/O +
        # metadata fetch; the helper is a pure function over dicts.
        from core.imports.album_matching import default_quality_rank, match_files_to_tracks
        # a re-identify's pick goes first: the user already said which
        # track this is, the fuzzy matcher only guesses (#2206)
        matches = _hinted_track_match(candidate, identification, tracks, file_tags)
        if matches:
            return matches, [], []
        result = match_files_to_tracks(
            candidate.audio_files,
            file_tags,
            tracks,
            target_album=identification.get('album_name', ''),
            quality_rank=default_quality_rank,
        )
        matches = []
        unmatched_files = list(result['unmatched_files'])
        for m in result['matches']:
            if _hint_title_conflicts(identification, m['track']):
                unmatched_files.append(m['file'])
            else:
                matches.append(m)
        duplicates = [f for f in result.get('duplicate_files') or [] if f in unmatched_files]
        return matches, unmatched_files, duplicates

    def _prefer_covering_edition(self, candidate: FolderCandidate, identification: Dict,
                                 file_tags: Dict, picked: Tuple) -> Tuple:
        """#2220: when the picked release leaves real songs behind, the same
        album's other editions on the same source (from the identification
        search) get a try, and the one that takes the most files wins. a tie
        keeps the pick. the identification is updated in place so everything
        downstream files the folder under the edition it went to."""
        album_data, tracks, matches, unmatched, duplicates = picked
        alternates = identification.get('edition_candidates') or []
        if not alternates or not [f for f in unmatched if f not in set(duplicates)]:
            return picked
        best = picked
        best_alt = None
        for alt in alternates:
            try:
                alt_data, alt_tracks = self._fetch_release_tracks(
                    candidate, identification['source'], alt['album_id'], alt.get('album_name', ''))
                if not alt_tracks:
                    continue
                alt_ident = {**identification, 'album_name': alt.get('album_name', '')}
                alt_matches, alt_unmatched, alt_dupes = self._pair_files(
                    candidate, alt_ident, alt_tracks, file_tags)
            except Exception as e:
                logger.debug("edition %s could not be tried: %s", alt.get('album_id'), e)
                continue
            if len(alt_matches) > len(best[2]):
                best = (alt_data, alt_tracks, alt_matches, alt_unmatched, alt_dupes)
                best_alt = alt
        if best_alt is None:
            return picked
        logger.info(
            "[Auto-Import] '%s': %r takes %d of the folder's files, %r took %d; "
            "importing the folder to %r (id %s)",
            candidate.name, best_alt.get('album_name'), len(best[2]),
            identification.get('album_name'), len(matches),
            best_alt.get('album_name'), best_alt.get('album_id'))
        for key in ('album_id', 'album_name', 'image_url', 'release_date', 'total_tracks'):
            if best_alt.get(key):
                identification[key] = best_alt[key]
        return best

    @staticmethod
    def _left_behind_reasons(identification: Dict, tracks: List,
                             unmatched: List[str], duplicates: List[str]) -> List[Dict[str, str]]:
        """why each file the match didn't take stays in Import, in words the
        Import page can show next to the file."""
        dupes = set(duplicates)
        album = identification.get('album_name') or 'the release'
        out = []
        for f in unmatched:
            if f in dupes:
                why = 'a lower quality copy of a track that is imported'
            elif identification.get('method') == 'rematch_hint':
                why = 'not the track the re-identify picked'
            else:
                why = f"not on {album} ({len(tracks)} tracks)"
            out.append({'file': f, 'why': why})
        return out

    # ── Processing ──

    def _process_matches(self, candidate: FolderCandidate, identification: Dict,
                         match_result: Dict) -> Tuple[str, List[str]]:
        """Process matched files through the post-processing pipeline."""
        if not self._process_callback:
            logger.warning("No process callback configured — cannot auto-process")
            return 'failed', ['Import post-processing is not available']

        album_data = match_result.get('album_data', {})
        if not isinstance(album_data, dict):
            album_data = {}

        source = identification.get('source', 'deezer')
        artist_name = identification.get('artist_name', 'Unknown')
        album_name = identification.get('album_name', 'Unknown')
        image_url = identification.get('image_url', '')

        # Auto-Import's assigned quality profile (Settings -> Import ->
        # Auto-Import), independent of the app-wide default used by normal
        # downloads/Wishlist items. Resolved once per batch (`None`/0 means
        # "use the app-wide default" via `load_profile_by_id`'s own fallback).
        auto_import_profile_id = self._config_manager.get('auto_import.quality_profile_id') or None

        # Parent folder artist override — a plain global Auto-Import setting
        # (`import.folder_artist_override`), not a quality preference, so it
        # doesn't belong on a quality profile. Default on to preserve the
        # legacy Artist/Album staging behavior. Users who stage mixed piles
        # under one container folder can turn it off to keep the
        # metadata-identified artist.
        try:
            if self._config_manager.get('import.folder_artist_override', True):
                staging_root = self._resolve_staging_path() or self.staging_path
                rel_path = os.path.relpath(candidate.path, staging_root)
                folder_artist = resolve_folder_artist(
                    rel_path, artist_name, enabled=True,
                    same_as=artist_folder_names(artist_name), album=album_name)
                if folder_artist:
                    logger.info(f"[Auto-Import] Parent folder artist '{folder_artist}' differs from tag artist '{artist_name}' — using folder artist")
                    artist_name = folder_artist
        except Exception as e:
            logger.debug("folder artist override failed: %s", e)
        release_date = identification.get('release_date', '') or album_data.get('release_date', '')

        # Compute total discs
        total_discs = 1
        if candidate.disc_structure and len(candidate.disc_structure) > 1:
            total_discs = max(candidate.disc_structure.keys())

        # whose files these were (#1504 breadcrumbs): the events below are theirs
        import_owners = set()
        processed = 0
        errors = []
        reid_final_paths = []   # #889: where the pipeline landed each file (same-home guard)
        imported_paths = []     # the files this run wrote, for the album's release id fill
        all_matches = list(match_result.get('matches', []))

        # Album total duration — sum of every matched track's duration.
        # Mirrors `SoulSyncAlbum.duration` in soulsync_client (which is
        # `sum(t.duration for t in self._tracks)`). Without this, the
        # album row gets whatever the FIRST imported track's duration
        # was — random per album (would be track 1 for a normal in-
        # order import, but no guarantee).
        album_total_duration_ms = sum(
            int(m.get('track', {}).get('duration_ms', 0) or 0)
            for m in all_matches
        )
        # #2068: $explicit. the album's flag over every matched track, so the
        # folder is the same for all of them; each file reads its own track's.
        from core.imports.paths import album_explicit_flag
        album_explicit = album_explicit_flag(
            album_data, [m.get('track') or {} for m in all_matches])
        # Ensure an active-import entry exists for this candidate.
        # Callers from `_process_one_candidate` already registered, but
        # tests invoke `_process_matches` directly without going
        # through the pool — the auto-register makes both paths safe.
        self._register_active(candidate, status='processing')
        # Surface track total for the UI's live-progress widget. Matches
        # the loop denominator so users see "3/14" while it's working.
        self._update_active(candidate.folder_hash, track_total=len(all_matches))

        # Aggregate genres from track tags so the standalone library
        # write can populate the artists row's `genres` column with
        # something meaningful. Mirrors what `soulsync_client._scan_transfer`
        # does at deep-scan time — collects the set of genres across
        # every track in the album. Without this the artists row gets
        # genres=[] and feels empty compared to a Plex/Jellyfin scan.
        # Sorted for deterministic ordering (genre-filter dedup uses
        # set semantics so this is just for stable JSON output).
        aggregated_genres: List[str] = []
        seen_genres: set = set()
        for _m in all_matches:
            try:
                _file_tags = _read_file_tags(_m['file'])
            except Exception as _tag_err:
                logger.debug("genre tag read failed for %s: %s", _m.get('file'), _tag_err)
                continue
            for g in _file_tags.get('genres', []) or []:
                key = g.lower()
                if key and key not in seen_genres:
                    seen_genres.add(key)
                    aggregated_genres.append(g)

        # existing-library pre-check, the same gate the manual import page
        # runs: a track already in the library (exact ISRC/MBID pairing, same
        # release, the library copy is fine) is left alone instead of being
        # retagged and run through the pipeline. fails open on any doubt.
        from core.imports.library_check import (
            DECISION_SKIP_OWNED,
            DECISION_UPGRADE,
            check_track_library_status,
        )
        gate_profile = self._gate_quality_profile(auto_import_profile_id)
        skipped = 0

        for index, match in enumerate(all_matches, start=1):
            track = match['track']
            file_path = match['file']

            track_name = track.get('name', 'Unknown')
            track_number = track.get('track_number', 1)
            disc_number = track.get('disc_number', 1)
            track_id = track.get('id', '')

            # Update live progress BEFORE the per-track work so the UI
            # sees the right "now processing track N: <name>" the
            # moment polling fires (every 5s).
            self._update_active(
                candidate.folder_hash,
                track_index=index,
                track_name=track_name,
            )

            if not os.path.exists(file_path):
                error = f"File not found: {os.path.basename(file_path)}"
                errors.append(error)
                match['import_status'] = 'failed'
                match['import_error'] = error
                continue

            try:
                gate = check_track_library_status(
                    self.database,
                    track=track,
                    staging_file_path=file_path,
                    match_type=match.get('match_type'),
                    confidence=match.get('confidence', 0) or 0,
                    source_hint=source,
                    album_name=album_name,
                    quality_profile=gate_profile,
                    # the USER profile the file is imported for (#1504
                    # breadcrumb), so another library's copy never skips it
                    profile_id=_owner_breadcrumb(file_path),
                )
            except Exception as e:
                logger.debug("library pre-check failed, importing anyway: %s", e)
                gate = {'decision': 'uncertain', 'reason': 'library check failed — imported'}
            match['import_reason'] = gate.get('reason')
            if gate.get('decision') == DECISION_SKIP_OWNED:
                # same as a kept copy below: for a re-identify this is where
                # it landed, or replace deletes it as the old track (#1567)
                if gate.get('library_path'):
                    reid_final_paths.append(gate['library_path'])
                match['import_status'] = 'skipped_owned'
                skipped += 1
                logger.info(f"[Auto-Import] Already in library, left alone: {track_number}. {track_name}")
                continue
            is_upgrade = gate.get('decision') == DECISION_UPGRADE

            try:
                # Build context matching the manual import format.
                #
                # The post-process pipeline (`_post_process_matched_download`
                # → `record_soulsync_library_entry`) reads `source` to pick
                # the right source-id columns on artists/albums/tracks,
                # and reads `_download_username` to label the row in
                # library history + provenance. Without these the SoulSync
                # standalone library lands the file but leaves
                # `spotify_track_id` / `deezer_id` / etc. NULL and tags the
                # provenance row as "Soulseek" (the default fallback).
                # SoulSync standalone is a full server replacement, so the
                # row must carry the same field richness as a Plex/Jellyfin/
                # Navidrome scan would write.
                context_key = f"auto_import_{candidate.folder_hash}_{track_number}"
                # Album-level identifiers from the metadata source response.
                # `album_data['id']` is the source-native album id (e.g.
                # spotify album id, deezer album id). Identification fed it
                # into `identification['album_id']` already; prefer the
                # album_data version since it's authoritative when both
                # are present.
                source_album_id = album_data.get('id') or identification.get('album_id') or ''
                # ISRC + MusicBrainz Recording ID — propagated by the
                # metadata layer (`_build_album_track_entry`) so files
                # tagged with these IDs can match later watchlist scans
                # without relying on fuzzy title comparison.
                # Defensive `str()` cast — `_build_album_track_entry`
                # already coerces these to str, but if a future source
                # client returns a non-string (int, None) the
                # downstream `.strip()` in side_effects would
                # AttributeError. Cheap insurance.
                track_isrc = str(track.get('isrc', '') or '')
                track_mbid = str(
                    track.get('musicbrainz_recording_id', '')
                    or track.get('mbid', '')
                    or ''
                )
                context = {
                    # Top-level `source` is the canonical signal that the
                    # imports pipeline reads via `get_import_source()`.
                    # `get_library_source_id_columns(source)` then picks
                    # the right column on artists/albums/tracks for the
                    # source-aware UPDATE.
                    'source': source,
                    # `_download_username` is read by
                    # `record_library_history_download` +
                    # `record_download_provenance` to label the row.
                    # 'auto_import' maps to "Auto-Import" / "auto_import"
                    # in those source maps so the UI doesn't show every
                    # imported file as "Soulseek".
                    '_download_username': 'auto_import',
                    'spotify_artist': {
                        'id': identification.get('artist_id') or '',
                        'name': artist_name,
                        # Genres aggregated from the matched files'
                        # GENRE tags (deduped, original-case preserved).
                        # Mirrors soulsync_client deep-scan behaviour
                        # so the standalone library write populates
                        # the artists row's genres column instead of
                        # leaving it empty.
                        'genres': list(aggregated_genres),
                    },
                    'spotify_album': {
                        'id': source_album_id,
                        'name': album_name,
                        'release_date': release_date,
                        'total_tracks': album_data.get('total_tracks', match_result.get('total_tracks', 0)),
                        'total_discs': total_discs,
                        'image_url': image_url,
                        'images': album_data.get('images', [{'url': image_url}] if image_url else []),
                        'artists': [{'name': artist_name, 'id': identification.get('artist_id') or ''}],
                        'album_type': album_data.get('album_type', 'album'),
                        'explicit': album_explicit,
                        # Album total duration in ms (sum of every
                        # matched track). Read by side_effects to
                        # populate the album row's `duration` column —
                        # without this the album row gets whatever
                        # the first-imported track's duration happened
                        # to be.
                        'duration_ms': album_total_duration_ms,
                    },
                    'track_info': {
                        'name': track_name,
                        'id': track_id,
                        'track_number': track_number,
                        'disc_number': disc_number,
                        'duration_ms': track.get('duration_ms', 0),
                        'explicit': track.get('explicit'),
                        'artists': track.get('artists', [{'name': artist_name}]),
                        'uri': track.get('uri', ''),
                        # Album-id back-reference + per-recording IDs so
                        # `get_import_source_ids` can resolve them onto
                        # the right column even when the source's API
                        # nests them under `album.id` rather than
                        # `track.album_id`.
                        'album_id': source_album_id,
                        'isrc': track_isrc,
                        'musicbrainz_recording_id': track_mbid,
                    },
                    'original_search_result': {
                        'title': track_name,
                        'artist': artist_name,
                        'album': album_name,
                        'track_number': track_number,
                        'disc_number': disc_number,
                        'spotify_clean_title': track_name,
                        'spotify_clean_album': album_name,
                        'spotify_clean_artist': artist_name,
                        'artists': track.get('artists', [{'name': artist_name}]),
                    },
                    'is_album_download': True,
                    'has_clean_spotify_data': True,
                    'has_full_spotify_metadata': True,
                }
                # a re-identify stages the user's own library file, not a
                # transfer, so its length isn't held to the pick's. "Let It
                # Be" from "1" is the 3:50 single cut and the album lists
                # 4:03: the right pick still went to quarantine (#2206, #804)
                if identification.get('method') == 'rematch_hint':
                    context['is_local_import'] = True
                # Thread the assigned profile into the import pipeline —
                # everything profile-specific (quality gate, AcoustID
                # strictness, downsample/lossy-copy) is resolved LIVE from
                # this id at each pipeline stage (see core/imports/pipeline.py
                # ::_resolve_context_quality_profile). Unset means "app-wide
                # default", which the pipeline resolves on its own.
                if auto_import_profile_id:
                    context['track_info']['quality_profile_id'] = auto_import_profile_id
                    # the user set it for this import, so it pins (review 5 W2-WD-1)
                    context['track_info']['quality_profile_explicit'] = True

                # #1504: AcoustID relocate breadcrumb — the staged file may
                # carry a sidecar with the owning user profile. Read it into
                # the context as profile_id (the USER profile, not the quality
                # profile above) so the import lands in the right library.
                _owner = _owner_breadcrumb(file_path, consume=True)
                if _owner:
                    context['profile_id'] = _owner
                    import_owners.add(_owner)

                self._process_callback(context_key, context, file_path)
                rejection = import_rejection_reason(context)
                final_path = context.get('_final_processed_path') or context.get('_final_path')
                if rejection:
                    raise RuntimeError(rejection)
                # the library check couldn't prove it was the same track, but
                # the pipeline found it already at its library path and kept
                # that copy. that's "already in library", not a failure: it
                # used to fail every track of an album you already own.
                if kept_existing_library_file(context):
                    # a re-identify counts this as where it landed. without it
                    # the replace cleanup can't see the kept file and deletes
                    # it as the old track when it's the same file (#1567)
                    if final_path:
                        reid_final_paths.append(final_path)
                    match['import_status'] = 'skipped_owned'
                    match['import_reason'] = 'already in library at the same spot, kept the library copy'
                    skipped += 1
                    logger.info(f"[Auto-Import] Already in library, left alone: {track_number}. {track_name}")
                    continue
                if not context.get('_pipeline_import_succeeded'):
                    raise RuntimeError(context.get('_context_failure_msg')
                                       or 'post-processing did not confirm a successful import')
                if not final_path or not os.path.isfile(final_path):
                    raise RuntimeError('post-processing produced no final file')

                processed += 1
                match['import_status'] = 'upgraded' if is_upgrade else 'completed'
                # Capture where the pipeline actually landed the file (#889 same-home
                # guard) — the pipeline writes it back into the mutable context.
                _landed = final_path
                if _landed:
                    reid_final_paths.append(_landed)
                    imported_paths.append(_landed)
                logger.info(f"[Auto-Import] Processed: {track_number}. {track_name}")

            except Exception as e:
                error = f"{track.get('name', '?')}: {str(e)}"
                errors.append(error)
                match['import_status'] = 'failed'
                match['import_error'] = str(e)
                logger.warning(f"[Auto-Import] Error processing track: {e}")

        # every track looks its musicbrainz release up on its own; one whose
        # lookup failed (a 503) is written with no release id while the rest
        # of the album has it, and navidrome shows the album twice (jojo5568).
        # auto-import has no album pass, so the album's own files settle it
        if imported_paths:
            from core.album_consistency import fill_album_release_ids
            fill_album_release_ids(imported_paths, '[Auto-Import]')

        # Leftovers split two ways. A quality-dedup loser — the lower-bitrate
        # copy of a track that DID import — is the expected outcome of a healthy
        # album, and counting it as a failure marked those albums 'partial'
        # forever (that status suppresses re-processing, by design). A leftover
        # that is NOT a dedup loser is a real song the match never claimed;
        # swallowing that one reports 'completed' with no error_message, drops
        # the file in staging with only a log line, and — since `success =
        # status == 'completed'` — releases `_finalize_rematch_hint` to delete
        # the replaced original. So it stays an error. Match results without
        # `duplicate_files` (older callers, re-identify hints) get the safe
        # reading: unexplained leftovers block 'completed'.
        leftovers = list(match_result.get('unmatched_files') or [])
        dedup_losers = set(match_result.get('duplicate_files') or [])
        why_left = {e.get('file'): e.get('why') for e in match_result.get('left_behind') or []
                    if isinstance(e, dict)}
        for unmatched in (f for f in leftovers if f not in dedup_losers):
            why = why_left.get(unmatched)
            errors.append(f"Unmatched file: {os.path.basename(unmatched)}"
                          + (f" ({why})" if why else ''))
        dropped = [os.path.basename(f) for f in leftovers if f in dedup_losers]
        if dropped:
            logger.info(
                "[Auto-Import] %d quality-duplicate file(s) in %s stay where they are: %s",
                len(dropped), candidate.name, _summarize_names(dropped),
            )

        # Emit automation events
        if processed > 0 and self._automation_engine:
            try:
                # staged files with no owner breadcrumb are the install's
                from core.automation.owners import owned
                from core.notify.variables import import_vars
                where = import_vars(reid_final_paths)
                self._automation_engine.emit('import_completed', owned({
                    'track_count': str(processed),
                    'album_name': album_name,
                    'artist': artist_name,
                    **where,
                }, import_owners))
                self._automation_engine.emit('batch_complete', owned({
                    'playlist_name': f'Import: {album_name}',
                    'artist': artist_name,
                    'total_tracks': str(len(match_result.get('matches', []))),
                    'completed_tracks': str(processed),
                    'failed_tracks': str(len(errors)),
                    **where,
                }, import_owners))
            except Exception as e:
                logger.debug("automation emit failed: %s", e)

        # Stash landing paths on the candidate so _finalize_rematch_hint can avoid
        # deleting a file the re-import landed at the SAME place (#889).
        try:
            candidate._reid_final_paths = reid_final_paths
        except Exception as e:
            logger.debug("could not stash reid final paths: %s", e)

        # what the import decided, kept on the history row so it can be read
        # after the fact: "12 imported · 47 already in library · 2 upgraded"
        statuses = [m.get('import_status') for m in all_matches]
        match_result['summary'] = {
            'imported': statuses.count('completed'),
            'upgraded': statuses.count('upgraded'),
            'skipped_owned': skipped,
            'failed': statuses.count('failed'),
        }

        if all_matches and processed + skipped == len(all_matches) and not errors:
            return 'completed', []
        return ('partial' if processed or skipped else 'failed'), errors

    # ── Database ──

    def _record_in_progress(self, candidate: FolderCandidate, identification: Dict,
                            match_result: Dict, row_id: Optional[int] = None) -> Optional[int]:
        """Create or refresh a status='processing' row for the live UI.

        An approved review passes its existing row id so approval consumption
        and processing remain one exactly-once history record. Returns the id
        that ``_finalize_result`` updates when processing finishes.

        Without this, auto-import goes silent for the entire processing
        window (5+ minutes for a full album) — the existing
        ``_record_result`` only fires after every track is post-
        processed, so the UI sees nothing in history while the user
        waits.
        """
        try:
            match_json = self._serialize_match_data(match_result)
            conn = self.database._get_connection()
            cursor = conn.cursor()
            values = (
                match_result.get('confidence', 0.0), identification.get('album_id'),
                identification.get('album_name'), identification.get('artist_name'),
                identification.get('image_url'), len(candidate.audio_files),
                match_result.get('matched_count', 0), match_json,
                identification.get('method'),
            )
            if row_id is not None:
                cursor.execute("""
                    UPDATE auto_import_history SET status = 'processing', confidence = ?,
                    album_id = ?, album_name = ?, artist_name = ?, image_url = ?,
                    total_files = ?, matched_files = ?, match_data = ?,
                    identification_method = ?, error_message = NULL, processed_at = NULL
                    WHERE id = ? AND status = 'processing'
                """, (*values, row_id))
                if cursor.rowcount != 1:
                    raise RuntimeError("approved history row could not be claimed")
            else:
                cursor.execute("""
                    INSERT INTO auto_import_history
                    (folder_name, folder_path, folder_hash, status, confidence, album_id, album_name,
                     artist_name, image_url, total_files, matched_files, match_data,
                     identification_method, error_message, processed_at)
                    VALUES (?, ?, ?, 'processing', ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
                """, (
                    candidate.name, candidate.path, candidate.folder_hash, *values,
                ))
                row_id = cursor.lastrowid
            conn.commit()
            conn.close()
            return row_id
        except Exception as e:
            logger.error(f"Error recording in-progress auto-import row: {e}")
            return None

    def _finalize_result(self, row_id: int, status: str, confidence: float,
                         error_message: Optional[str] = None,
                         match_data: Optional[Dict] = None) -> None:
        """Update the in-progress row created by ``_record_in_progress``
        with the final outcome. Idempotent — safe to call even if the
        row creation failed (row_id is None)."""
        if not row_id:
            return
        try:
            conn = self.database._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE auto_import_history
                SET status = ?, confidence = ?, error_message = ?, processed_at = ?,
                    match_data = COALESCE(?, match_data)
                WHERE id = ?
            """, (
                status, confidence, error_message,
                datetime.now().isoformat() if status == 'completed' else None,
                self._serialize_match_data(match_data),
                row_id,
            ))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Error finalizing auto-import row {row_id}: {e}")

    def _serialize_match_data(self, match_data: Optional[Dict]) -> Optional[str]:
        """Serialize match_result for storage. Strips the non-JSON-safe
        ``album_data`` reference and per-match track dicts down to just
        the fields the review UI uses."""
        if not match_data:
            return None
        try:
            serializable = {
                'matches': [{'track_name': m['track']['name'],
                             'track_number': m['track'].get('track_number', 0),
                             'file': os.path.basename(m['file']),
                             'confidence': m['confidence'],
                             'import_status': m.get('import_status'),
                             'import_reason': m.get('import_reason'),
                             'import_error': m.get('import_error')} for m in match_data.get('matches', [])],
                'summary': match_data.get('summary'),
                'unmatched_files': [os.path.basename(f) for f in match_data.get('unmatched_files', [])],
                # why each of those stays in Import, for the Import page (#2220)
                'left_behind': [{'file': os.path.basename(str(e.get('file') or '')),
                                 'why': e.get('why') or ''}
                                for e in match_data.get('left_behind') or [] if isinstance(e, dict)],
                'total_tracks': match_data.get('total_tracks', 0),
                'matched_count': match_data.get('matched_count', 0),
                'coverage': match_data.get('coverage', 0),
                'source': match_data.get('source'),
            }
            return json.dumps(serializable)
        except Exception:
            return None

    def _record_result(self, candidate: FolderCandidate, status: str, confidence: float,
                       album_id: str = None, album_name: str = None, artist_name: str = None,
                       image_url: str = None, identification_method: str = None,
                       match_data: Dict = None, error_message: str = None):
        """Record auto-import result to database (one-shot, no in-progress
        upsert). Used for early-failure paths that never enter the
        per-track processing loop (identification failures, match
        failures, low-confidence skips)."""
        try:
            match_json = self._serialize_match_data(match_data)
            conn = self.database._get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO auto_import_history
                (folder_name, folder_path, folder_hash, status, confidence, album_id, album_name,
                 artist_name, image_url, total_files, matched_files, match_data,
                 identification_method, error_message, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                candidate.name, candidate.path, candidate.folder_hash, status, confidence,
                album_id, album_name, artist_name, image_url,
                len(candidate.audio_files),
                match_data.get('matched_count', 0) if match_data else 0,
                match_json, identification_method, error_message,
                datetime.now().isoformat() if status == 'completed' else None,
            ))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Error recording auto-import result: {e}")

    def get_results(self, status_filter: str = None, limit: int = 50) -> List[Dict]:
        """Get auto-import results from database."""
        try:
            conn = self.database._get_connection()
            cursor = conn.cursor()
            if status_filter:
                cursor.execute("""
                    SELECT * FROM auto_import_history WHERE status = ?
                    ORDER BY created_at DESC LIMIT ?
                """, (status_filter, limit))
            else:
                cursor.execute("""
                    SELECT * FROM auto_import_history ORDER BY created_at DESC LIMIT ?
                """, (limit,))
            rows = cursor.fetchall()
            conn.close()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def approve_item(self, item_id: int) -> Dict:
        """Approve a pending_review item and process it."""
        conn = None
        try:
            conn = self.database._get_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM auto_import_history WHERE id = ? AND status = 'pending_review'", (item_id,))
            row = cursor.fetchone()

            if not row:
                return {'success': False, 'error': 'Item not found or not pending review'}

            # Rebuild candidate and match data
            match_data_raw = json.loads(row['match_data']) if row['match_data'] else None
            if not match_data_raw:
                return {'success': False, 'error': 'No match data available'}

            # The row itself is the single-use approval token. The next scan
            # atomically transitions it to processing before importing.
            cursor.execute(
                "UPDATE auto_import_history SET status = 'approved' "
                "WHERE id = ? AND status = 'pending_review'",
                (item_id,),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                return {'success': False, 'error': 'Item was already reviewed'}
            conn.commit()

            return {'success': True, 'message': 'Item approved — will be processed on next scan'}

        except Exception as e:
            return {'success': False, 'error': str(e)}
        finally:
            if conn is not None:
                conn.close()

    def retry_item(self, item_id: int) -> Dict:
        """Forget a finished row so the next scan picks the folder up again.

        The dedup guard treats failed / needs-identification / rejected as
        terminal, so without this a folder that failed once was never
        looked at again unless the user changed its files.

        A partial run is kept as 'retried' instead of deleted: it names the
        release the folder's other tracks went to, and the retry matches
        what's left against that release (#2220). Deleted, the leftovers were
        identified on their own and could land on another edition."""
        try:
            conn = self.database._get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE auto_import_history SET status = 'retried' WHERE id = ? AND status = 'partial'",
                (item_id,),
            )
            deleted = cursor.rowcount
            if deleted == 0:
                cursor.execute(
                    "DELETE FROM auto_import_history WHERE id = ? AND status IN "
                    "('failed', 'needs_identification', 'rejected')",
                    (item_id,),
                )
                deleted = cursor.rowcount
            conn.commit()
            conn.close()
            if deleted != 1:
                return {'success': False, 'error': 'Item not found or not in a retryable state'}
            return {'success': True}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def resolve_item(self, item_id: int, method: str = 'manual') -> Dict:
        """Mark a row imported by hand (the inbox matcher) so history shows
        what happened instead of a stale "needs identification"."""
        try:
            conn = self.database._get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE auto_import_history SET status = 'completed', identification_method = ?, "
                "error_message = NULL, processed_at = ? WHERE id = ?",
                (method, datetime.now().isoformat(), item_id),
            )
            updated = cursor.rowcount
            conn.commit()
            conn.close()
            if updated != 1:
                return {'success': False, 'error': 'Item not found'}
            return {'success': True}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def reject_item(self, item_id: int) -> Dict:
        """Reject/dismiss an auto-import item."""
        try:
            conn = self.database._get_connection()
            cursor = conn.cursor()
            cursor.execute("UPDATE auto_import_history SET status = 'rejected' WHERE id = ?", (item_id,))
            conn.commit()
            conn.close()
            return {'success': True}
        except Exception as e:
            return {'success': False, 'error': str(e)}
