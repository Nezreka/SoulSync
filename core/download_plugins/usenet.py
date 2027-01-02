"""UsenetDownloadPlugin — composes Prowlarr search + usenet client
adapter + archive_pipeline into a uniform download source.

Mirrors ``TorrentDownloadPlugin`` in shape and lifecycle (see that
module's docstring for the full pipeline rationale). Differences:

- Search filters Prowlarr results to ``protocol='usenet'``.
- ``add_nzb`` replaces ``add_torrent``; for NZBs we usually have
  a direct HTTP URL the indexer exposes via Prowlarr.
- Usenet clients (SABnzbd, NZBGet) typically auto-extract during
  post-processing, so ``archive_pipeline.collect_audio_after_extraction``
  usually has nothing to extract and just walks loose files.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.archive_pipeline import collect_audio_after_extraction
from core.async_utils import run_blocking
from core.download_plugins.album_bundle import (
    TransientMissCounter,
    copy_audio_files_atomically,
    get_completed_no_path_window_seconds,
    incomplete_path_stability_check,
    pick_best_album_release,
    profile_allowed_formats,
    profile_quality_targets,
    poll_album_download,
    resolve_reported_save_path,
    snapshot_incomplete_path,
)
from core.download_plugins.base import DownloadSourcePlugin
from core.download_plugins.candidate_store import get_candidate_store
from core.download_plugins.release_identity import (
    dedupe_prowlarr_releases,
    release_evidence as get_release_evidence,
    release_key,
    release_sources,
    torrent_hash_evidence,
)
from core.download_plugins.torrent import (
    prowlarr_search_with_variants,
    prowlarr_track_search,
    _decode_filename,
    _guess_quality_from_title,
    _parse_indexer_id_filter,
    _parse_release_title,
    _poll_display_state,
    _row_to_status,
    _COMPLETE_STATES,
    _FILENAME_SEP,
    _POLL_INTERVAL_SECONDS,
    _POLL_TIMEOUT_SECONDS,
)
from core.download_plugins.types import AlbumResult, DownloadStatus, TrackResult
from core.download_plugins.usenet_failures import (
    is_known_broken,
    is_the_releases_fault,
    names_of,
    remember_broken,
)
from core.prowlarr_client import (
    DEFAULT_MUSIC_CATEGORIES,
    ProwlarrClient,
    ProwlarrSearchResult,
    SEARCH_FAILED_PREFIX,
)
from core.quality.release_format import (
    audio_quality_from_release,
    evaluate_release,
    is_sample_release,
)
from core.usenet_clients import get_adapter_for_library as _adapter_for_library


def get_active_usenet_adapter():
    """The usenet client music downloads use: the instance the Music library
    is routed to (#2336), else the default."""
    return _adapter_for_library("music")
from core.usenet_clients.nzb_fetch import NzbFetchError
from utils.async_helpers import run_async
from utils.logging_config import get_logger

logger = get_logger("download_plugins.usenet")

# half an hour, not the torrents' ten minutes: SAB itself leaves a news server
# alone for ten minutes when it doesn't answer or has too many connections, and
# the job went just before it would have gone on
DEFAULT_USENET_STALL_TIMEOUT_SECONDS = 30 * 60
DEFAULT_USENET_STALL_ACTION = "abandon"
_VALID_USENET_STALL_ACTIONS = ("abandon", "pause")
# States where the Usenet client is meant to be pulling NZB metadata or article
# bytes when NOT waiting its turn behind another job in the queue. Post-download
# PAR2/unpack states ('verifying', 'repairing', 'extracting') and 'paused'
# intentionally do NOT accrue download-stall time.
_USENET_STALLABLE_STATES = frozenset({"downloading", "queued"})
# the most one look may add to the time without progress. a PC that slept for
# the night (Windows counts that) has not watched a job do nothing for hours
_USENET_LONGEST_LOOK_SECONDS = 120.0


def get_usenet_stall_timeout() -> float:
    """Seconds of zero download progress before a Usenet job is considered
    stalled. 0 disables stall handling."""
    try:
        from core.settings import config_manager
        raw = config_manager.get(
            "download_source.usenet_stall_timeout_seconds",
            DEFAULT_USENET_STALL_TIMEOUT_SECONDS,
        )
        value = float(raw)
        if value >= 0:
            return value
    except (TypeError, ValueError):
        return float(DEFAULT_USENET_STALL_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.debug("usenet stall timeout config read failed: %s", exc)
    return float(DEFAULT_USENET_STALL_TIMEOUT_SECONDS)


def get_usenet_stall_action() -> str:
    """What to do when a Usenet job stalls: 'abandon' (remove + delete partial
    files) or 'pause'."""
    try:
        from core.settings import config_manager
        raw = config_manager.get(
            "download_source.usenet_stall_action",
            DEFAULT_USENET_STALL_ACTION,
        )
        action = str(raw or "").strip().lower()
        if action in _VALID_USENET_STALL_ACTIONS:
            return action
    except Exception as exc:  # noqa: BLE001
        logger.debug("usenet stall action config read failed: %s", exc)
    return DEFAULT_USENET_STALL_ACTION


class UsenetStallTracker:
    """Tracks one Usenet job's forward download progress across polls.

    Pure + clock-injected so tests drive it without sleeping. Holds the stall
    clock while ``waiting_in_queue`` is True (SAB/NZBGet running another job
    ahead of this one), while the client holds the job back itself
    (``held_back``: paused as a whole, a post that is still spreading) or while
    post-download PAR2/unpack phases run, while still timing wedged
    ``Grabbing`` placeholders and stalled article downloads.
    """

    def __init__(self, timeout_seconds: float):
        self.timeout = float(timeout_seconds or 0)
        self._last_downloaded = -1
        self._last_progress = -1.0
        self._had_nzb: Optional[bool] = None
        self._seen: Optional[float] = None
        # seconds we watched it make no progress
        self.idle = 0.0

    def is_stalled(self, status: Any, now: float) -> bool:
        if status is None:
            return False
        looked = 0.0 if self._seen is None else now - self._seen
        self._seen = now

        downloaded = int(getattr(status, "downloaded", 0) or 0)
        progress = float(getattr(status, "progress", 0.0) or 0.0)
        raw_size = getattr(status, "size", None)
        fetching_nzb = getattr(status, "fetching_nzb", False) is True
        waiting = (getattr(status, "waiting_in_queue", False) is True
                   or getattr(status, "held_back", False) is True)
        state = str(getattr(status, "state", "") or "").lower()

        has_nzb = (not fetching_nzb) and (
            raw_size is None or int(raw_size or 0) > 0 or downloaded > 0 or progress > 0.0
        )
        progressed = (
            self._had_nzb is None
            or (has_nzb and not self._had_nzb)
            or (has_nzb and downloaded > self._last_downloaded)
            or (has_nzb and progress > self._last_progress + 1e-6)
        )
        self._had_nzb = has_nzb
        self._last_downloaded = downloaded
        self._last_progress = progress

        if progressed or waiting or state not in _USENET_STALLABLE_STATES:
            self.idle = 0.0
            return False

        self.idle += min(max(looked, 0.0), _USENET_LONGEST_LOOK_SECONDS)
        return self.timeout > 0 and self.idle >= self.timeout


def _is_dead(stall: UsenetStallTracker, adapter: Any, job_id: Any) -> bool:
    """Nothing moved for so long that it won't any more, and no other job is in
    its way. SAB calls a job that was moved down its queue half done
    ``Downloading`` too; its queue is only read here, not on every poll."""
    if stall.idle < (stall.timeout or DEFAULT_USENET_STALL_TIMEOUT_SECONDS):
        return False
    ask = getattr(adapter, "waits_behind", None)
    try:
        behind = callable(ask) and run_async(ask(str(job_id))) is True
    except Exception as exc:  # noqa: BLE001
        logger.debug("queue order of usenet job %s not read: %s", job_id, exc)
        behind = True
    if behind:
        stall.idle = 0.0
    return not behind


def _remove_completed_mode() -> str:
    """The music side's Remove Completed setting (off / history / files)."""
    from core.downloads import remove_completed
    try:
        from core.settings import config_manager
        return remove_completed.normalize(
            config_manager.get('usenet_client.remove_completed', 'off'))
    except Exception:  # noqa: BLE001 - no config means the old behavior
        return remove_completed.OFF


def _music_protected_roots() -> list:
    """Folders Remove Completed must never delete, nor a folder holding one:
    the download, transfer and staging folders, the client's usenet folder
    (as configured and as resolved here) and the music library."""
    roots = []
    try:
        from core.settings import config_manager
        for key in ('soulseek.download_path', 'soulseek.transfer_path',
                    'import.staging_path', 'download_source.album_bundle_staging_path'):
            value = config_manager.get(key, '')
            if value:
                roots.append(str(value))
        client_root = config_manager.get('download_source.usenet_download_path', '')
        if client_root:
            roots.append(str(client_root))
            roots.append(str(resolve_reported_save_path(str(client_root))))
        for value in config_manager.get('library.music_paths', []) or []:
            if value:
                roots.append(str(value))
    except Exception as e:  # noqa: BLE001 - the job-name check still guards the delete
        logger.debug("remove completed: couldn't read the protected folders: %s", e)
    return roots


def _music_library_roots() -> list:
    """Folders a job folder may never lie inside: the transfer folder and the
    music library (a client completing straight into them)."""
    roots = []
    try:
        from core.settings import config_manager
        transfer = config_manager.get('soulseek.transfer_path', '')
        if transfer:
            roots.append(str(transfer))
        for value in config_manager.get('library.music_paths', []) or []:
            if value:
                roots.append(str(value))
    except Exception as e:  # noqa: BLE001
        logger.debug("remove completed: couldn't read the library folders: %s", e)
    return roots


def _remove_job(job_id, mode: str, *, adapter=None, label: str = '') -> bool:
    from core.downloads import remove_completed
    return remove_completed.remove_imported_job(
        job_id, mode, run=run_async,
        adapter=adapter if adapter is not None else get_active_usenet_adapter(),
        label=label, resolve=resolve_reported_save_path,
        protected=_music_protected_roots(), libraries=_music_library_roots())


def remove_imported_album_job(job_id: str, label: str = '') -> bool:
    """Remove Completed for an album grab, once its batch has finished with
    every track imported (the batch decides that; see
    ``core.downloads.lifecycle``). Best-effort, like the track grab."""
    from core.downloads import remove_completed
    mode = _remove_completed_mode()
    if mode == remove_completed.OFF or not job_id:
        return False
    # a track that was picked on its own can follow the album's job by now: its
    # files are in the same folder
    conn = _grabs_conn()
    if conn is not None:
        try:
            waiting = _job_still_needed(conn, str(job_id), '', for_album=True)
        except Exception as e:  # noqa: BLE001 - no answer: nobody else is known to need it
            logger.debug("remove completed: sharer check failed for %s: %s", job_id, e)
            waiting = 0
        finally:
            conn.close()
        if waiting:
            logger.info("Remove Completed: keeping usenet job %s, %d track(s) from the "
                        "same release still to import", label or job_id, waiting)
            return False
    removed = _remove_job(job_id, mode, label=label)
    if removed:
        _forget_shared_job(job_id)
    return removed


# ── one release, one client job (#2371) ────────────────────────────────────
# several tracks of one album that fall back to usenet per track pick the same
# NZB. each submitted it again, and SABnzbd downloaded the album once per
# track (<job>, <job>.1, <job>.2 ...). the first submits; the rest follow its
# job, and post-processing takes each requested track out of the one folder.
# keyed by both the NZB url and the conservative release identity (title +
# exact size + quality evidence) so different indexers or fresh Prowlarr tokens
# for the same release also share a single client job.
_SHARED_JOB_TTL_SECONDS = 6 * 3600
_REUSABLE_ACTIVE_CLIENT_STATES = frozenset({
    'queued', 'downloading', 'extracting', 'verifying', 'repairing',
})
_shared_jobs: Dict[Any, Dict[str, Any]] = {}
_shared_jobs_lock = threading.Lock()


def _shared_release_keys(
    nzb_urls: Any,
    *,
    release_title: Optional[str] = None,
    file_size: int = 0,
    categories: Optional[List[Any]] = None,
) -> Tuple[Any, ...]:
    """Build lookup keys linking an NZB URL (or URL list) and its conservative
    cross-indexer release identity when title + exact byte size qualify."""
    keys: List[Any] = []
    if release_title and file_size and int(file_size) > 0:
        base = release_key('usenet', release_title, int(file_size))
        if base is not None:
            aq = audio_quality_from_release(release_title, list(categories or []))
            rel_key = base + (
                tuple(getattr(aq, field, None)
                      for field in ('format', 'bitrate', 'bit_depth', 'sample_rate')),
            )
            keys.append(rel_key)
    urls = [nzb_urls] if isinstance(nzb_urls, str) else list(nzb_urls or [])
    for url in urls:
        if url:
            url_key = ('url', str(url))
            if url_key not in keys:
                keys.append(url_key)
    return tuple(keys)


def _coerce_shared_keys(key_or_keys: Any) -> Tuple[Any, ...]:
    if isinstance(key_or_keys, str):
        return (('url', key_or_keys),) if key_or_keys else ()
    if isinstance(key_or_keys, tuple) and key_or_keys and not isinstance(key_or_keys[0], tuple):
        return (key_or_keys,)
    return tuple(key_or_keys or ())


def _claim_shared_job(key_or_keys: Any, download_id: str) -> Tuple[bool, Dict[str, Any]]:
    """``(leader, entry)``: leader submits the NZB and fills ``entry``; a
    follower waits on ``entry['ready']`` for the leader's job id."""
    keys = _coerce_shared_keys(key_or_keys)
    now = time.monotonic()
    with _shared_jobs_lock:
        for key in [k for k, e in _shared_jobs.items()
                    if now - e['at'] > _SHARED_JOB_TTL_SECONDS]:
            _shared_jobs.pop(key, None)
        entry = None
        for key in keys:
            entry = _shared_jobs.get(key)
            if entry is not None:
                break
        if entry is not None:
            if download_id:
                entry['members'].add(download_id)
            for key in keys:
                _shared_jobs.setdefault(key, entry)
            return False, entry
        members = {download_id} if download_id else set()
        entry = {'at': now, 'job_id': None, 'error': None,
                 'ready': threading.Event(), 'members': members}
        for key in keys:
            _shared_jobs[key] = entry
        return True, entry


def _settle_shared_job(key_or_keys: Any, entry: Dict[str, Any],
                       job_id: Optional[str], error: Optional[str]) -> None:
    """the leader's submit is in: hand the job (or the failure) to every
    follower. a failed submit leaves nothing to share."""
    keys = _coerce_shared_keys(key_or_keys)
    with _shared_jobs_lock:
        entry['job_id'], entry['error'] = job_id, error
        if not job_id:
            for key in keys:
                if _shared_jobs.get(key) is entry:
                    _shared_jobs.pop(key, None)
            for key in [k for k, e in _shared_jobs.items() if e is entry]:
                _shared_jobs.pop(key, None)
    entry['ready'].set()


def _forget_shared_job(job_id: Optional[str]) -> None:
    """the client job is gone (removed, failed): a later request submits anew."""
    if not job_id:
        return
    with _shared_jobs_lock:
        for key in [k for k, e in _shared_jobs.items() if e.get('job_id') == str(job_id)]:
            _shared_jobs.pop(key, None)


def _normalize_usenet_job_name(name: Optional[str]) -> str:
    text = ' '.join(str(name or '').split()).strip()
    if text.lower().endswith('.nzb'):
        text = text[:-4].strip()
    return text.casefold()


def _our_client_jobs(job_ids: List[str]) -> set:
    """which of these client jobs SoulSync sent itself and isn't cancelling.
    the client is often shared with Lidarr and others: their job may have the
    same release name, and following it would let Remove Completed or a cancel
    take their files away"""
    conn = _grabs_conn()
    if conn is None or not job_ids:
        return set()
    try:
        marks = ','.join('?' * len(job_ids))
        rows = conn.execute(
            f"""SELECT external_job_id, status FROM acquisition_grabs
                 WHERE source='usenet' AND external_job_id IN ({marks})""",  # noqa: S608
            job_ids).fetchall()
    except Exception as exc:  # noqa: BLE001
        logger.debug("grab lookup for client jobs failed: %s", exc)
        return set()
    finally:
        conn.close()
    going = {str(job) for job, status in rows if status == 'cancel_pending'}
    return {str(job) for job, _status in rows} - going


def _folder_has_release(folder: Path) -> bool:
    """audio in it, or an archive that may hold some. an importer that moves
    the files leaves an empty folder behind, and following that job would fail
    every time instead of downloading again"""
    from core.archive_pipeline import ARCHIVE_EXTENSIONS, AUDIO_EXTENSIONS
    if folder.is_file():
        return folder.suffix.lower() in (AUDIO_EXTENSIONS | ARCHIVE_EXTENSIONS)
    return any(p.suffix.lower() in (AUDIO_EXTENSIONS | ARCHIVE_EXTENSIONS)
               for p in folder.rglob('*') if p.is_file())


def _kinds_in(folder: Path) -> set:
    """the endings of the files in there; none for a folder we can't see"""
    try:
        return {p.suffix.lower() for p in (folder, *folder.rglob('*')) if p.is_file()}
    except OSError:
        return set()


# a broken release is followed by the next that fits, this many in all
_ALBUM_RELEASES_TRIED = 3


def _without_release(candidates: list, picked: Any) -> list:
    """The ones left after ``picked``: not its other indexers either, they
    list the same post."""
    gone = names_of(picked)
    links = {source.download_url for source in release_sources(picked)}
    return [c for c in candidates if c.download_url not in links and names_of(c) != gone]


def _find_reusable_client_job(
    adapter: Any,
    release_title: Optional[str],
    file_size: int = 0,
) -> Optional[str]:
    """Return an existing client ``job_id`` of ours when the Usenet client is
    already downloading this exact structured release (or holds its completed
    folder on disk), preventing ``<job>.1`` / ``<job>.2`` duplicate grabs
    across restarts or parallel flows."""
    if not release_title:
        return None
    # Require structured release evidence (year + format/group marker) so a
    # generic bare album title never matches a different edition or format.
    if release_key('usenet', release_title, int(file_size) if file_size and int(file_size) > 0 else 1) is None:
        return None
    get_all_fn = getattr(adapter, 'get_all', None)
    if not callable(get_all_fn):
        return None
    target_name = _normalize_usenet_job_name(release_title)
    if not target_name:
        return None
    try:
        statuses = run_async(get_all_fn()) or []
    except Exception as exc:  # noqa: BLE001 - best-effort check before add_nzb
        logger.debug("Usenet client queue inspection skipped: %s", exc)
        return None

    expected_size = int(file_size) if file_size and int(file_size) > 0 else 0
    statuses = [st for st in statuses
                if _normalize_usenet_job_name(getattr(st, 'name', None)) == target_name]
    ours = _our_client_jobs([str(getattr(st, 'id', '') or '').strip() for st in statuses])
    for st in statuses:
        job_id = str(getattr(st, 'id', '') or '').strip()
        if job_id not in ours or getattr(st, 'removed_by_user', False):
            continue
        reported_size = int(getattr(st, 'size', 0) or 0)
        if expected_size > 0 and reported_size > 0:
            tolerance = max(5 * 1024 * 1024, int(expected_size * 0.10))
            if abs(reported_size - expected_size) > tolerance:
                continue
        state = str(getattr(st, 'state', '') or '').lower()
        if state in _REUSABLE_ACTIVE_CLIENT_STATES:
            return job_id
        if state in _COMPLETE_STATES:
            save_path = getattr(st, 'save_path', None)
            if save_path:
                try:
                    resolved = resolve_reported_save_path(str(save_path))
                    if resolved and _folder_has_release(Path(resolved)):
                        return job_id
                except OSError as exc:  # a folder we may not read: download it again
                    logger.debug("couldn't look into %s: %s", save_path, exc)
    return None


def _job_still_needed(conn, job_id: str, download_id: str, *, for_album: bool = False) -> int:
    """how many OTHER grabs on this client job still need its files: not
    cancelled or failed, and not yet imported (``removal_ready``).
    ``for_album``: an album that has its copies is done with the job"""
    import json as _json
    rows = conn.execute(
        """SELECT context_json, status FROM acquisition_grabs
            WHERE source='usenet' AND external_job_id=? AND download_id<>?""",
        (str(job_id), str(download_id))).fetchall()
    needed = 0
    for context_json, status in rows:
        if status in ('cancelled', 'cancel_pending', 'failed'):
            continue
        try:
            ctx = _json.loads(context_json or '{}')
        except (TypeError, ValueError):
            ctx = {}
        if not isinstance(ctx, dict):
            ctx = {}
        if for_album and status == 'completed' and ctx.get('flow') == 'album_bundle':
            continue
        if not ctx.get('removal_ready'):
            needed += 1
    return needed


def remove_imported_usenet_job(
    download_id: str,
    *,
    connection_factory: Optional[Callable[[], Any]] = None,
) -> bool:
    """Remove Completed for a single-track or acquisition grab: once the
    import has published every wanted track from the release, take the job out
    of the client per ``usenet_client.remove_completed``. The client job id
    comes from the grab row (written at submit, so it survives a restart).
    Best-effort: a job left in the client is the old behavior, never an error."""
    from core.downloads import remove_completed
    mode = _remove_completed_mode()
    if mode == remove_completed.OFF or not download_id:
        return False
    open_conn = connection_factory or _grabs_conn
    conn = open_conn()
    if conn is None:
        return False
    try:
        from core.acquisition.grabs import get_grab
        grab = get_grab(conn, str(download_id))
    except Exception as e:  # noqa: BLE001
        logger.debug("remove completed: grab lookup failed for %s: %s", download_id, e)
        return False
    finally:
        conn.close()
    if not grab or str(grab.get('source') or '') != 'usenet':
        return False
    job_id = grab.get('external_job_id')
    if not job_id:
        return False
    # other tracks may share this job (#2371): it goes only when the last of
    # them has imported. the flag is persisted, so a restart keeps count
    conn = open_conn()
    if conn is None:
        return False
    try:
        from core.acquisition.grabs import patch_grab_context
        patch_grab_context(conn, str(download_id), {'removal_ready': True})
        conn.commit()
        waiting = _job_still_needed(conn, job_id, download_id)
    except Exception as e:  # noqa: BLE001
        logger.debug("remove completed: sharer check failed for %s: %s", download_id, e)
        return False
    finally:
        conn.close()
    if waiting:
        logger.info("Remove Completed: keeping usenet job %s, %d other track(s) "
                    "from the same release still to import", job_id, waiting)
        return False
    removed = _remove_job(job_id, mode, label=str(grab.get('title') or ''))
    if removed:
        _forget_shared_job(job_id)
    return removed


def _grabs_conn():
    """Best-effort connection to the app DB for grab correlation (ADR-07).

    Persistence must never break the download path: when no database
    instance exists yet (unit tests, early boot), correlation is simply
    skipped — the download still works, it just isn't restart-safe.
    Reuses an already-initialized instance (``_get_connection`` hands out a
    fresh connection per call and is thread-safe) instead of constructing a
    new ``MusicDatabase`` — poll threads must not re-run migrations.
    """
    try:
        from database import music_database
        instances = music_database._database_instances
        db = instances.get(threading.get_ident()) \
            or next(iter(instances.values()), None)
        if db is None:
            return None
        return db._get_connection()
    except Exception as e:  # noqa: BLE001
        logger.debug("grab store unavailable: %s", e)
        return None


# a batch that waits its turn behind a slow import still finds its files here
_SETTLED_DOWNLOAD_TTL_SECONDS = 6 * 3600.0


def _is_settled_state(state: Any) -> bool:
    text = str(state or '')
    return text.startswith('Completed') or text == 'Cancelled'


def _cancel_requested(row: Optional[Dict[str, Any]]) -> bool:
    """A gone row, a cancel the client confirmed, or one still pending."""
    return row is None or bool(row.get('cancel_requested')) \
        or row.get('state') == 'Cancelled'


class UsenetDownloadPlugin(DownloadSourcePlugin):
    """Usenet download source backed by Prowlarr + an active usenet
    client adapter (SABnzbd or NZBGet)."""

    def __init__(self) -> None:
        self._prowlarr = ProwlarrClient()
        self.active_downloads: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self.shutdown_check = None
        self._grabs_restored = False
        # album grabs older than this belong to a worker a restart killed
        from datetime import datetime, timezone
        self._started_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def _prune_settled_downloads_locked(self, now: Optional[float] = None) -> None:
        """Evict settled rows past their TTL so finished/errored downloads do
        not stay in ``active_downloads`` forever when never manually cleared."""
        ts = time.monotonic() if now is None else now
        expired = [
            did for did, row in self.active_downloads.items()
            if _is_settled_state(row.get('state'))
            and row.get('_settled_at') is not None
            and ts - float(row['_settled_at']) > _SETTLED_DOWNLOAD_TTL_SECONDS
        ]
        for did in expired:
            self.active_downloads.pop(did, None)

    def forget_completed_download(self, download_id: str) -> bool:
        """Drop one settled row once post-processing has consumed its files."""
        if not download_id:
            return False
        with self._lock:
            row = self.active_downloads.get(download_id)
            if row is None or not _is_settled_state(row.get('state')):
                return False
            self.active_downloads.pop(download_id, None)
            return True

    # ------------------------------------------------------------------
    # Grab correlation (ADR-07): the client is the live queue; SoulSync
    # persists only business transitions + the external job id, so a
    # restart can re-attach to jobs the client kept running.
    # ------------------------------------------------------------------

    def _record_grab(self, download_id: str, title: Optional[str],
                     context: Dict[str, Any]) -> None:
        conn = _grabs_conn()
        if conn is None:
            return
        try:
            from core.acquisition.grabs import ensure_acquisition_grabs_schema, record_grab
            ensure_acquisition_grabs_schema(conn)
            record_grab(conn, download_id, "usenet", title=title, context=context)
            conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.debug("grab record failed (%s): %s", download_id[:8], e)
        finally:
            conn.close()

    def _update_grab(self, download_id: str, **fields: Any) -> None:
        conn = _grabs_conn()
        if conn is None:
            return
        try:
            from core.acquisition.grabs import ensure_acquisition_grabs_schema, update_grab
            ensure_acquisition_grabs_schema(conn)
            update_grab(conn, download_id, **fields)
            conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.debug("grab update failed (%s): %s", download_id[:8], e)
        finally:
            conn.close()

    @staticmethod
    def _apply_terminal_grab(
        conn, download_id: str, *, completed: bool,
        error: Optional[str] = None, output_path: Optional[str] = None,
        failure_kind: Optional[str] = None,
    ) -> None:
        """Use the full acquisition lifecycle for request-bound grabs."""
        from core.acquisition.grabs import (
            STATUS_COMPLETED,
            STATUS_FAILED,
            get_grab,
            update_grab,
        )

        grab = get_grab(conn, download_id)
        if grab and grab.get("acquisition_request_id"):
            from core.acquisition.workflow import record_grab_outcome
            record_grab_outcome(
                conn,
                download_id,
                completed=completed,
                error=error,
                output_path=output_path,
                failure_kind=failure_kind,
            )
            return
        update_grab(
            conn,
            download_id,
            status=STATUS_COMPLETED if completed else STATUS_FAILED,
            error=error,
            output_path=output_path,
        )

    def _persist_terminal_grab(
        self, download_id: str, *, completed: bool,
        error: Optional[str] = None, output_path: Optional[str] = None,
        failure_kind: Optional[str] = None,
    ) -> None:
        conn = _grabs_conn()
        if conn is None:
            return
        try:
            self._apply_terminal_grab(
                conn,
                download_id,
                completed=completed,
                error=error,
                output_path=output_path,
                failure_kind=failure_kind,
            )
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            logger.warning(
                "terminal acquisition update failed (%s): %s",
                download_id[:8], exc,
            )
        finally:
            conn.close()

    def monitor_acquisition_submission(self, prepared, submission) -> None:
        """Attach the existing poller to an already-submitted client job."""
        if prepared.candidate.source != "usenet" or submission.source != "usenet":
            raise ValueError("Usenet monitor received a non-Usenet submission")
        if not submission.external_job_id:
            raise ValueError("Usenet monitor requires an external job id")
        download_id = prepared.download_id
        with self._lock:
            self._prune_settled_downloads_locked()
            existing = self.active_downloads.get(download_id)
            if existing is not None:
                if existing.get("job_id") != submission.external_job_id:
                    raise ValueError(
                        "download id already monitors a different Usenet job")
                return
            self.active_downloads[download_id] = {
                "id": download_id,
                "filename": f"{prepared.server_ref}{_FILENAME_SEP}{prepared.candidate.title}",
                "username": "usenet",
                "display_name": prepared.candidate.title,
                "state": "Queued",
                "progress": 0.0,
                "size": prepared.candidate.size_bytes or 0,
                "transferred": 0,
                "speed": 0,
                "file_path": None,
                "audio_files": [],
                "job_id": submission.external_job_id,
                "error": None,
            }
        threading.Thread(
            target=self._poll_job,
            args=(download_id, submission.external_job_id),
            daemon=True,
            name=f"usenet-acq-{download_id[:8]}",
        ).start()

    def _restore_grabs_once(self) -> None:
        """Re-attach to client jobs that survived a SoulSync restart.

        Open grabs WITH an external job id are adopted: the in-memory row is
        recreated and a poll thread picks the job up again (the client kept
        downloading the whole time — P1-20). ``submitting`` rows never
        reached the client and their NZB URL is gone with the process, so
        they become ``failed``. Album-bundle grabs from before this process
        are closed ``failed``: their synchronous worker died with it and
        nothing else will ever settle them (review 5 W2-WC-7). The client's
        job is left alone, its files stay there for a manual import.
        """
        with self._lock:
            if self._grabs_restored:
                return
            self._grabs_restored = True
        conn = _grabs_conn()
        if conn is None:
            return
        try:
            from core.acquisition.grabs import (
                STATUS_CANCEL_PENDING,
                STATUS_FAILED,
                ensure_acquisition_grabs_schema,
                open_grabs,
                update_grab,
            )
            ensure_acquisition_grabs_schema(conn)
            grabs = open_grabs(conn, "usenet")
            for grab in grabs:
                # Library-v2 acquisitions belong to the central Phase-5
                # monitor. Keep this plugin poller only for legacy downloads.
                if grab.get("acquisition_request_id"):
                    continue
                if (grab.get("context") or {}).get("flow") == "album_bundle":
                    # an open row kept the acquisition monitor busy every
                    # cycle; one this process started is still being worked
                    if str(grab.get("created_at") or "") < self._started_at:
                        update_grab(
                            conn, grab["download_id"], status=STATUS_FAILED,
                            error="Album download worker lost on restart")
                    continue
                download_id = grab["download_id"]
                job_id = grab.get("external_job_id")
                if not job_id:
                    # ACQ-03: `submission_started` means the same thing here —
                    # the call was already handed to the client, so this grab
                    # may be running under a job id we never got to store.
                    from core.acquisition.submission import (
                        SUBMISSION_IN_FLIGHT_STATES,
                    )
                    if grab.get("last_client_state") in SUBMISSION_IN_FLIGHT_STATES:
                        logger.warning(
                            "Usenet grab %s has an uncertain client submission; "
                            "leaving it open to prevent a duplicate retry",
                            download_id[:8],
                        )
                        continue
                    self._apply_terminal_grab(
                        conn,
                        download_id,
                        completed=False,
                        error="Lost before client submission (restart)",
                        failure_kind="runtime",
                    )
                    continue
                with self._lock:
                    if download_id in self.active_downloads:
                        continue
                    self.active_downloads[download_id] = {
                        'id': download_id,
                        'filename': grab.get("title") or job_id,
                        'username': 'usenet',
                        'display_name': grab.get("title") or job_id,
                        'state': 'InProgress, Downloading',
                        'progress': 0.0,
                        'size': 0,
                        'transferred': 0,
                        'speed': 0,
                        'file_path': None,
                        'audio_files': [],
                        'job_id': job_id,
                        'error': None,
                    }
                update_grab(conn, download_id, adopted=True)
                if grab["status"] == STATUS_CANCEL_PENDING:
                    target, name = self._finish_cancel, f'usenet-cancel-{download_id[:8]}'
                else:
                    target, name = self._poll_job, f'usenet-adopt-{download_id[:8]}'
                threading.Thread(target=target, args=(download_id, job_id),
                                 daemon=True, name=name).start()
            conn.commit()
            if grabs:
                logger.info("Usenet grab restore: %d open grab(s) reconciled",
                            len(grabs))
        except Exception as e:  # noqa: BLE001
            logger.warning("Usenet grab restore failed: %s", e)
        finally:
            conn.close()

    def _finish_cancel(self, download_id: str, job_id: str) -> None:
        """Idempotent client-side remove for an adopted ``cancel_pending``
        grab (P1-21): cancel counts as done only once the client remove
        succeeded; until then the grab stays visibly cancel_pending."""
        adapter = get_active_usenet_adapter()
        if adapter is None or not adapter.is_configured():
            return
        try:
            run_async(adapter.remove(job_id, delete_files=False))
        except Exception as e:  # noqa: BLE001
            logger.warning("Adopted cancel for %s failed (stays pending): %s",
                           job_id, e)
            return
        self._confirm_cancelled(download_id)

    def _confirm_cancelled(self, download_id: str) -> None:
        """The client holds no job for this download any more."""
        from core.acquisition.grabs import STATUS_CANCELLED
        self._update_grab(download_id, status=STATUS_CANCELLED)
        with self._lock:
            row = self.active_downloads.get(download_id)
            if row is not None:
                row['state'] = 'Cancelled'
                row['_settled_at'] = time.monotonic()

    def set_shutdown_check(self, check_callable):
        self.shutdown_check = check_callable

    def reload_settings(self) -> None:
        self._prowlarr.reload_settings()

    def is_configured(self) -> bool:
        if not self._prowlarr.is_configured():
            return False
        adapter = get_active_usenet_adapter()
        return bool(adapter and adapter.is_configured())

    async def check_connection(self) -> bool:
        if not self._prowlarr.is_configured():
            return False
        adapter = get_active_usenet_adapter()
        if not adapter or not adapter.is_configured():
            return False
        if not await self._prowlarr.check_connection():
            return False
        return await adapter.check_connection()

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    async def search(
        self,
        query: str,
        timeout: Optional[int] = None,
        progress_callback=None,
    ) -> Tuple[List[TrackResult], List[AlbumResult]]:
        if not self._prowlarr.is_configured():
            return ([], [])
        results = await prowlarr_track_search(
            self._prowlarr, query, "usenet", timeout=timeout,
        )
        # off the shared loop: projecting writes two candidate-store rows per
        # release (a SQLite transaction each), and ~100 releases of that on
        # the loop thread stalled every page and worker waiting on it
        return await run_blocking(self._project_results, results)

    def _project_results(
        self, results: List[ProwlarrSearchResult], *, release_evidence=None
    ) -> Tuple[List[TrackResult], List[AlbumResult]]:
        tracks: List[TrackResult] = []
        albums: List[AlbumResult] = []
        for result in dedupe_prowlarr_releases(results):
            evidence = release_evidence or get_release_evidence(result)
            if result.protocol != 'usenet':
                continue
            if not result.download_url:
                continue
            if is_sample_release(result.title, result.size):
                continue
            # The filename crosses to the browser in search responses and
            # comes back on grab. Prowlarr NZB URLs can carry API keys /
            # signed params, so only an opaque server token travels (P0-03).
            # Ours: the token is bound to the result KIND it was minted for.
            # Upstream's delta ported onto both: the indexer's categories and
            # the release title travel with the candidate, because
            # `evaluate_release` judges on that evidence before falling back
            # to parsing the title.
            candidate_metadata = {'categories': list(evidence.categories or []),
                                  'release_title': evidence.title}
            track_token = get_candidate_store().put(
                result.download_url, result_kind="track",
                metadata=candidate_metadata)
            album_token = get_candidate_store().put(
                result.download_url, result_kind="album",
                metadata=candidate_metadata)
            filename = f"{track_token}{_FILENAME_SEP}{result.title}"
            audio_quality = audio_quality_from_release(
                evidence.title,
                evidence.categories,
            )
            quality = audio_quality.format
            parsed_artist, parsed_title = _parse_release_title(evidence.title)
            tr = TrackResult(
                username='usenet',
                filename=filename,
                size=result.size,
                bitrate=audio_quality.bitrate,
                duration=None,
                quality=quality,
                # Usenet doesn't expose per-uploader concurrency the way
                # Soulseek does; fill in neutral non-punishing values.
                free_upload_slots=1,
                upload_speed=0,
                queue_length=0,
                sample_rate=audio_quality.sample_rate,
                bit_depth=audio_quality.bit_depth,
                # Pre-fill artist + title so TrackResult.__post_init__
                # doesn't auto-parse the filename — same URL-in-filename
                # gotcha as the torrent plugin. The indexer (e.g. "NZBGeek")
                # is metadata about WHERE the result came from, never a
                # substitute artist name — it only ever goes into
                # _source_metadata below.
                artist=parsed_artist or 'Unknown Artist',
                title=parsed_title or result.title,
                album=parsed_title or None,
                track_number=None,
                _source_metadata={
                    'indexer': result.indexer_name,
                    'indexer_id': result.indexer_id,
                    'grabs': result.grabs,
                    'publish_date': result.publish_date,
                    'protocol': 'usenet',
                    'release_title': result.title,
                    'info_hash': torrent_hash_evidence(result)[0],
                    'hash_conflict': torrent_hash_evidence(result)[1],
                    'categories': list(result.categories or []),
                },
            )
            tr._release_sources = [
                source for raw in result._release_sources
                for source in self._project_results([raw], release_evidence=evidence)[0]
            ]
            tracks.append(tr)
            album_track = replace(
                tr, filename=f"{album_token}{_FILENAME_SEP}{result.title}")
            albums.append(AlbumResult(
                username='usenet',
                album_path=f"usenet/{result.guid}",
                album_title=parsed_title or result.title,
                artist=parsed_artist or None,
                track_count=1,
                total_size=result.size,
                tracks=[album_track],
                dominant_quality=quality,
                year=None,
            ))
        return tracks, albums

    # ------------------------------------------------------------------
    # Download
    # ------------------------------------------------------------------

    async def download(
        self,
        username: str,
        filename: str,
        file_size: int = 0,
        *,
        quality_profile_id=None,
    ) -> Optional[str]:
        if not self.is_configured():
            return None
        self._restore_grabs_once()
        token, display_name = _decode_filename(filename)
        if not token:
            logger.error("Usenet download missing candidate token in filename: %r", filename)
            return None
        # Only a token from OUR candidate store is accepted — a raw URL from
        # the client is a trust-boundary violation, not a fallback (P0-03).
        nzb_url, candidate_metadata = get_candidate_store().resolve_with_metadata(token)
        if not nzb_url:
            logger.error("Usenet download: unknown or expired candidate for %r "
                         "— re-run the search", display_name)
            return None

        # Same pre-grab veto as torrents.  The per-item profile id is passed
        # from the task context; omitting it intentionally resolves the app
        # default for interactive/manual grabs.
        allowed_formats = profile_allowed_formats(quality_profile_id)
        if allowed_formats:
            ok, why = evaluate_release(
                allowed_formats,
                candidate_metadata.get('release_title') or display_name,
                categories=candidate_metadata.get('categories'),
            )
            if not ok:
                logger.info("Usenet declined %r on the quality profile: %s",
                            display_name, why)
                return None

        release_title = candidate_metadata.get('release_title') or display_name
        release_categories = list(candidate_metadata.get('categories') or [])
        download_id = str(uuid.uuid4())
        with self._lock:
            self._prune_settled_downloads_locked()
            self.active_downloads[download_id] = {
                'id': download_id,
                'filename': filename,
                'username': 'usenet',
                'display_name': display_name,
                'release_title': release_title,
                'categories': release_categories,
                'state': 'Initializing',
                'progress': 0.0,
                'size': file_size,
                'transferred': 0,
                'speed': 0,
                'file_path': None,
                'audio_files': [],
                'job_id': None,
                'error': None,
            }
        self._record_grab(download_id, display_name,
                          {'flow': 'track', 'requested_by': username,
                           'file_size': file_size})

        thread = threading.Thread(
            target=self._download_thread,
            args=(download_id, nzb_url),
            daemon=True,
            name=f'usenet-dl-{download_id[:8]}',
        )
        thread.start()
        return download_id

    def _download_thread(self, download_id: str, nzb_url: str) -> None:
        adapter = get_active_usenet_adapter()
        if adapter is None or not adapter.is_configured():
            self._mark_error(download_id, "No usenet client configured")
            return

        with self._lock:
            submission_row = self.active_downloads.get(download_id)
            if _cancel_requested(submission_row):
                # Nothing reached the client, so the cancel is complete.
                self._confirm_cancelled(download_id)
                return
            release_title = (
                submission_row.get('release_title') or submission_row.get('display_name')
            )
            file_size = int(submission_row.get('size') or 0)
            categories = submission_row.get('categories')
        shared_keys = _shared_release_keys(
            nzb_url,
            release_title=release_title,
            file_size=file_size,
            categories=categories,
        )
        leader, shared = _claim_shared_job(shared_keys, download_id)
        if not leader:
            self._follow_shared_job(download_id, shared, adapter)
            return

        adopted_existing_job = False
        job_id = _find_reusable_client_job(adapter, release_title, file_size)
        error = "Usenet client refused the NZB"
        if job_id:
            adopted_existing_job = True
            logger.info(
                "Usenet %s: adopting existing client job %s for %r instead of re-submitting",
                download_id[:8], job_id, release_title,
            )
        else:
            try:
                from core.settings import config_manager
                routing = config_manager.get('download_routing.libraries', {}) or {}
                music_ov = routing.get('music') if isinstance(routing, dict) else None
                ov_cat = str(music_ov.get('usenet_category') or '').strip() if isinstance(music_ov, dict) else ''
                job_id = run_async(adapter.add_nzb(nzb_url, category=ov_cat) if ov_cat else adapter.add_nzb(nzb_url))
            except NzbFetchError as e:
                # #2030: the nzb could not be fetched, nothing reached the client
                job_id, error = None, f"Usenet grab failed: {e}"
            except Exception as e:
                job_id, error = None, f"add_nzb failed: {e}"
        _settle_shared_job(shared_keys, shared, str(job_id) if job_id else None,
                           None if job_id else error)
        if not job_id:
            with self._lock:
                cancelled = _cancel_requested(self.active_downloads.get(download_id))
            if cancelled:
                self._confirm_cancelled(download_id)
            else:
                self._mark_error(download_id, error)
            return

        with self._lock:
            row = self.active_downloads.get(download_id)
            cancelled = _cancel_requested(row)
            # Keep the original row's intent even if the UI has cleared it.
            delete_files = submission_row.get('cancel_remove_files', row is None)
            if not cancelled:
                row['job_id'] = job_id
                row['state'] = 'InProgress, Downloading'
        if cancelled:
            # Upstream: cancellation can precede the submit response and its
            # remote ID. Retire that late job instead of leaving it running
            # untracked. Ours: the grab learns the job id first and counts as
            # cancelled only once the client confirmed the remove (P1-21); a
            # failed remove stays cancel_pending for the restart adoption.
            self._update_grab(download_id, external_job_id=job_id,
                              client=adapter.__class__.__name__)
            with self._lock:
                # an album has no row in here
                followed = shared.get('album') or any(
                    not _cancel_requested(self.active_downloads.get(m))
                    for m in shared['members'] if m != download_id)
            if followed or adopted_existing_job:
                # other tracks of the release follow this job (#2371), or it
                # was already running in the client before us: leave it alone
                self._confirm_cancelled(download_id)
                return
            try:
                removed = run_async(adapter.remove(job_id, delete_files=delete_files))
            except Exception as exc:
                logger.warning("Usenet late-job cleanup failed (%s)", type(exc).__name__)
                return
            if removed:
                _forget_shared_job(job_id)
                self._confirm_cancelled(download_id)
            return
        from core.acquisition.grabs import STATUS_QUEUED
        self._update_grab(download_id, status=STATUS_QUEUED,
                          external_job_id=job_id,
                          client=adapter.__class__.__name__)
        self._poll_job(download_id, job_id)

    def _follow_shared_job(self, download_id: str, shared: Dict[str, Any],
                           adapter) -> None:
        """another track already sent this NZB: follow its client job instead
        of downloading the release again (#2371). post-processing takes this
        track out of the shared folder like any release file."""
        if not shared['ready'].wait(timeout=600):
            self._mark_error(download_id, "Usenet: the shared release never reached the client")
            return
        job_id = shared.get('job_id')
        if not job_id:
            self._mark_error(download_id, shared.get('error') or "Usenet client refused the NZB")
            return
        with self._lock:
            row = self.active_downloads.get(download_id)
            if _cancel_requested(row):
                # nothing of ours reached the client: the shared job stays
                self._confirm_cancelled(download_id)
                return
            row['job_id'] = job_id
            row['state'] = 'InProgress, Downloading'
        logger.info("Usenet %s: same release as a track already in the client, "
                    "following job %s", download_id[:8], job_id)
        from core.acquisition.grabs import STATUS_QUEUED
        self._update_grab(download_id, status=STATUS_QUEUED, external_job_id=job_id,
                          client=adapter.__class__.__name__)
        self._poll_job(download_id, job_id)

    def _poll_job(self, download_id: str, job_id: str) -> None:
        """Poll one client job to a business outcome. The client stays the
        live truth (ADR-07) — only business transitions are persisted."""
        adapter = get_active_usenet_adapter()
        if adapter is None or not adapter.is_configured():
            self._mark_error(download_id, "No usenet client configured")
            return

        wrote_downloading = False
        deadline = time.monotonic() + _POLL_TIMEOUT_SECONDS
        last_save_path: Optional[str] = None
        last_incomplete_path: Optional[str] = None
        # Stability gate for the incomplete_path fallback below (P2-21,
        # sibling of the same fix in album_bundle.poll_album_download):
        # the snapshot + path it was taken for, so a poll returning the
        # SAME fingerprint for the SAME path counts as "stopped changing".
        last_incomplete_snapshot: Optional[tuple] = None
        last_incomplete_snapshot_path: Optional[str] = None
        # Tolerate transient None / unmapped 'error' reads — SAB
        # removes a job from the queue before adding it to history,
        # and on busy servers that gap spans several polls. See
        # ``album_bundle.TransientMissCounter`` for the shared rule.
        misses = TransientMissCounter()
        stall_timeout = get_usenet_stall_timeout()
        stall = UsenetStallTracker(stall_timeout)
        # Separate, LONGER window for "SAB says completed but hasn't
        # written the final save_path yet" — the per-track sibling of the
        # bundle fix (#721). Without this the thread called
        # ``_finalize_download(None)`` on the first Completed-no-path read
        # and errored a download that actually succeeded in SAB. Default
        # ~120s, converted to a poll count against the live interval.
        completed_no_path_misses = TransientMissCounter(
            max(misses.threshold,
                int(get_completed_no_path_window_seconds() / max(_POLL_INTERVAL_SECONDS, 0.001)) or 1)
        )
        # Sibling of the same counter in poll_album_download: caps how many
        # consecutive polls tolerate an incomplete_path that can't be read
        # at all (e.g. no usenet_path_mappings entry for a split-container
        # deployment) — without it the stability gate below never becomes
        # True and the thread would poll for the full outer deadline.
        incomplete_path_unreadable_misses = TransientMissCounter(misses.threshold)
        while time.monotonic() < deadline:
            if self.shutdown_check and self.shutdown_check():
                return
            with self._lock:
                if _cancel_requested(self.active_downloads.get(download_id)):
                    return
            try:
                status = run_async(adapter.get_status(job_id))
            except Exception as e:
                logger.warning("Usenet poll error for %s: %s", job_id, e)
                status = None

            if status is None:
                if misses.record_miss():
                    _forget_shared_job(job_id)
                    self._mark_error(
                        download_id,
                        f"Usenet job disappeared from client (no status after {misses.threshold} polls)",
                        failure_kind="client",
                    )
                    return
                time.sleep(_POLL_INTERVAL_SECONDS)
                continue

            if status.state != 'error':
                misses.reset()

            if not wrote_downloading and status.state not in _COMPLETE_STATES \
                    and status.state not in ('failed', 'error'):
                from core.acquisition.grabs import STATUS_DOWNLOADING
                self._update_grab(download_id, status=STATUS_DOWNLOADING,
                                  last_client_state=status.state)
                wrote_downloading = True

            with self._lock:
                row = self.active_downloads.get(download_id)
                if _cancel_requested(row):
                    return
                row['progress'] = status.progress * 100.0
                row['transferred'] = status.downloaded
                row['speed'] = status.download_speed
                row['size'] = status.size or row.get('size', 0)
                # never "Completed" from a poll: the finalizer says so, with the files (#2064)
                row['state'] = _poll_display_state(status.state)
                row['error'] = status.error
            if status.save_path:
                last_save_path = status.save_path
            incomplete_path = getattr(status, 'incomplete_path', None)
            if incomplete_path:
                last_incomplete_path = incomplete_path

            if status.state in _COMPLETE_STATES:
                if last_save_path:
                    self._finalize_download(download_id, last_save_path)
                    return
                # Completed but no final save_path yet — SAB flips
                # History to 'Completed' before writing ``storage``.
                # Wait out the (longer) completed-no-path window rather
                # than erroring a download that actually succeeded.
                if completed_no_path_misses.record_miss():
                    if last_incomplete_path:
                        # Don't trust incomplete_path just because the
                        # window elapsed — SAB/NZBGet post-processing may
                        # still be writing into it. Require the same
                        # fingerprint on two consecutive polls before
                        # accepting it; otherwise keep polling, bounded by
                        # the outer deadline rather than this window
                        # (P2-21). Shared with poll_album_download's
                        # sibling logic in album_bundle.py.
                        stable, resolved_incomplete_path, current_snapshot = incomplete_path_stability_check(
                            last_incomplete_path,
                            last_incomplete_snapshot_path,
                            last_incomplete_snapshot,
                            snapshot_path=snapshot_incomplete_path,
                            resolve_path=resolve_reported_save_path,
                        )
                        if current_snapshot is None:
                            if incomplete_path_unreadable_misses.record_miss():
                                logger.error(
                                    "Usenet %s: '%s' in-progress path %r could not be "
                                    "read for %d consecutive polls — giving up instead "
                                    "of waiting out the full timeout.",
                                    download_id[:8], job_id, resolved_incomplete_path,
                                    incomplete_path_unreadable_misses.misses,
                                )
                                self._mark_error(
                                    download_id,
                                    "Usenet job completed but client never reported a save_path",
                                )
                                return
                        else:
                            incomplete_path_unreadable_misses.reset()
                        if stable:
                            logger.warning(
                                "Usenet %s: '%s' completed but no final save_path after "
                                "%d polls — falling back to in-progress path %r (its "
                                "contents were unchanged across a poll, so "
                                "post-processing looks done).",
                                download_id[:8], job_id, completed_no_path_misses.misses,
                                resolved_incomplete_path,
                            )
                            self._finalize_download(download_id, resolved_incomplete_path)
                            return
                        logger.info(
                            "Usenet %s: '%s' completed but save_path never landed and "
                            "in-progress path %r is still changing (or unreadable) — "
                            "waiting for it to stabilize (poll %d).",
                            download_id[:8], job_id, resolved_incomplete_path,
                            completed_no_path_misses.misses,
                        )
                        last_incomplete_snapshot = current_snapshot
                        last_incomplete_snapshot_path = resolved_incomplete_path
                        time.sleep(_POLL_INTERVAL_SECONDS)
                        continue
                    self._mark_error(
                        download_id,
                        "Usenet job completed but client never reported a save_path",
                    )
                    return
                logger.info(
                    "Usenet %s: '%s' completed on client but save_path not yet set — "
                    "retrying (poll %d/%d)",
                    download_id[:8], job_id,
                    completed_no_path_misses.misses, completed_no_path_misses.threshold,
                )
                time.sleep(_POLL_INTERVAL_SECONDS)
                continue
            if status.state == 'failed':
                _forget_shared_job(job_id)
                self._mark_error(
                    download_id,
                    status.error or "Usenet client reported failure",
                    failure_kind="candidate",
                )
                return
            if status.state == 'error':
                logger.warning(
                    "Usenet poll: '%s' returned unmapped state — treating as transient",
                    job_id,
                )
                if misses.record_miss():
                    self._mark_error(
                        download_id,
                        "Usenet client returned unmapped state repeatedly",
                    )
                    return

            if stall.is_stalled(status, time.monotonic()) and _is_dead(stall, adapter, job_id):
                timeout_min = f"{stall_timeout / 60:g}"
                action = get_usenet_stall_action()
                self._mark_error(
                    download_id,
                    f"Usenet download stalled (no progress for {timeout_min} min)",
                    failure_kind="client",
                )
                verb = self._cleanup_usenet_job(
                    job_id,
                    action,
                    adapter=adapter,
                    owner_id=download_id,
                )
                with self._lock:
                    row = self.active_downloads.get(download_id)
                    if row is not None and row.get('state') == 'Completed, Errored':
                        row['error'] = (
                            f"Usenet download stalled (no progress for {timeout_min} min) — {verb}"
                        )
                return

            time.sleep(_POLL_INTERVAL_SECONDS)

        try:
            final = run_async(adapter.get_status(job_id))
        except Exception:  # noqa: BLE001
            final = None
        if final is not None and final.state in _COMPLETE_STATES and (final.save_path or last_save_path):
            self._finalize_download(download_id, final.save_path or last_save_path)
            return
        self._mark_error(download_id, "Usenet download timed out")
        # a big release on a slow line is still coming in after all that time.
        # it stays, and the next try finds it there (_find_reusable_client_job):
        # thrown away it would start from nothing every time and never finish
        stall.is_stalled(final, time.monotonic())
        if _is_dead(stall, adapter, job_id):
            self._cleanup_usenet_job(
                job_id,
                get_usenet_stall_action(),
                adapter=adapter,
                owner_id=download_id,
            )

    def _finalize_download(self, download_id: str, save_path: Optional[str]) -> None:
        if not save_path:
            self._mark_error(download_id, "Usenet job completed but no save_path reported")
            return
        # Translate the client-reported path to one THIS process can read
        # (SAB reports its own container path; SoulSync may see the same
        # files at a different mount). See ``resolve_reported_save_path``.
        local_path = resolve_reported_save_path(save_path)
        if local_path != save_path:
            logger.info("Usenet %s: resolved client path %r -> %r",
                        download_id[:8], save_path, local_path)
        try:
            audio_files = collect_audio_after_extraction(Path(local_path))
        except Exception as e:
            self._mark_error(download_id, f"Post-extract walk failed: {e}")
            return
        if not audio_files:
            suffix = f" (resolved: {local_path})" if local_path != save_path else ""
            self._mark_error(
                download_id,
                f"No audio files found in {save_path}{suffix}",
                failure_kind="candidate",
            )
            return
        primary = audio_files[0]
        with self._lock:
            row = self.active_downloads.get(download_id)
            if row is not None and _cancel_requested(row):
                return
            if row is not None:
                row['state'] = 'Completed, Succeeded'
                row['progress'] = 100.0
                row['file_path'] = str(primary)
                row['audio_files'] = [str(path) for path in audio_files]
                row['_settled_at'] = time.monotonic()
        if row is None and self._persisted_cancel(download_id):
            return
        self._persist_terminal_grab(
            download_id, completed=True, output_path=str(local_path))
        logger.info("Usenet download complete: %s -> %s (%d audio files)",
                    download_id[:8], primary.name, len(audio_files))

    def _mark_error(
        self, download_id: str, message: str, *, failure_kind: str = "runtime",
    ) -> None:
        with self._lock:
            row = self.active_downloads.get(download_id)
            if row is not None and _cancel_requested(row):
                # Upstream: a cancelled download is never turned into a
                # failure. Ours: its grab keeps the cancel state as well.
                return
            if row is not None:
                row['state'] = 'Completed, Errored'
                row['error'] = message
                row['_settled_at'] = time.monotonic()
        # Ours: a request-bound grab is settled even with no row in memory
        # (the central monitor's path) -- unless the user cancelled it and
        # the row went with the cancel.
        if row is None and self._persisted_cancel(download_id):
            return
        logger.error("Usenet download %s failed: %s", download_id[:8], message)
        self._persist_terminal_grab(
            download_id,
            completed=False,
            error=message,
            failure_kind=failure_kind,
        )

    # ------------------------------------------------------------------
    # Status / lifecycle
    # ------------------------------------------------------------------

    async def get_all_downloads(self) -> List[DownloadStatus]:
        self._restore_grabs_once()
        with self._lock:
            self._prune_settled_downloads_locked()
            rows = list(self.active_downloads.values())
        return [_row_to_status(r) for r in rows]

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        self._restore_grabs_once()
        with self._lock:
            row = self.active_downloads.get(download_id)
            if row is None:
                return None
            return _row_to_status(row)

    async def cancel_download(
        self,
        download_id: str,
        username: Optional[str] = None,
        remove: bool = False,
    ) -> bool:
        adapter = get_active_usenet_adapter()
        with self._lock:
            row = self.active_downloads.get(download_id)
            job_id = row.get('job_id') if row else None
            # the submit thread hasn't heard the client's job id yet: it reads
            # the flag below and retires the job itself (_download_thread).
            # only an Initializing row is mid-submit; a later row that lost
            # its job id has nobody left to retire the client's job
            in_submission = (row is not None and not job_id
                             and row.get('state') == 'Initializing')
            if row is not None:
                # Upstream: the download thread may still be waiting for the
                # client's job id; the flag tells it to retire the late job
                # with the same file intent.
                row['cancel_remove_files'] = remove
                row['cancel_requested'] = True
        if not job_id:
            # The in-memory row can be gone after a restart, after
            # clear_all_completed_downloads, or after an earlier remove=True.
            # The persisted grab still knows the client job (ADR-07).
            job_id = self._persisted_job_id(download_id)
        # Cancel is a two-step state machine (P1-21): persist the intent
        # first, count it done only after the client remove succeeded. A
        # restart mid-cancel adopts the pending intent and retries.
        from core.acquisition.grabs import STATUS_CANCELLED, STATUS_CANCEL_PENDING
        # dd28-14: this used to start at True, so a missing job_id or an
        # unconfigured adapter skipped the client entirely and still wrote
        # CANCELLED. The DB then said "cancelled" while the client kept
        # downloading — and because CANCELLED is terminal, `_restore_open_grabs`
        # never adopted the job again, leaving no way back without cleaning the
        # client up by hand. The remove() RETURN VALUE was ignored too, unlike
        # the central monitor which checks it (client_monitor `removed = ...`).
        cancel_confirmed = False
        self._update_grab(download_id, status=STATUS_CANCEL_PENDING)
        if in_submission and not job_id:
            # pending is right: the submit thread confirms it once the late
            # job is gone. 3.6.1 said yes here too
            with self._lock:
                row = self.active_downloads.get(download_id)
                if remove:
                    self.active_downloads.pop(download_id, None)
                elif row is not None and row.get('state') != 'Cancelled':
                    row['state'] = 'Cancelling'
            return True
        if job_id and self._shared_with_others(job_id, download_id):
            # other tracks of the same release follow this job (#2371): this
            # one lets go of it, the download carries on for them
            logger.info("Usenet cancel for %s: job %s is shared with other tracks, "
                        "detaching instead of removing it", download_id[:8], job_id)
            cancel_confirmed = True
        elif adapter and job_id:
            try:
                cancel_confirmed = bool(
                    await adapter.remove(job_id, delete_files=remove)
                )
                if not cancel_confirmed:
                    logger.warning(
                        "Usenet cancel not confirmed by client for %s (job %s); "
                        "the grab stays cancel_pending for the monitor to retry",
                        download_id[:8], job_id,
                    )
            except Exception as e:
                logger.warning("Usenet cancel via adapter failed: %s", e)
        else:
            logger.warning(
                "Usenet cancel for %s has no reachable client job "
                "(adapter=%s, job_id=%s); leaving it cancel_pending rather "
                "than claiming it was cancelled",
                download_id[:8], bool(adapter), job_id,
            )
        if cancel_confirmed:
            self._update_grab(download_id, status=STATUS_CANCELLED)
        with self._lock:
            if remove:
                self.active_downloads.pop(download_id, None)
            else:
                row = self.active_downloads.get(download_id)
                if row is not None:
                    row['state'] = 'Cancelled' if cancel_confirmed else 'Cancelling'
                    if cancel_confirmed:
                        row['_settled_at'] = time.monotonic()
        return cancel_confirmed

    def _shared_with_others(self, job_id: str, download_id: str, *, unsure: bool = False) -> bool:
        """whether another live track grab follows this client job. ``unsure``:
        the answer when nobody can say"""
        conn = _grabs_conn()
        if conn is None:
            with self._lock:
                return any(r.get('job_id') == job_id and rid != download_id
                           and not _cancel_requested(r)
                           and r.get('state') != 'Completed, Errored'
                           for rid, r in self.active_downloads.items())
        try:
            return _job_still_needed(conn, job_id, download_id) > 0
        except Exception as exc:  # noqa: BLE001
            logger.debug("sharer lookup for %s failed: %s", download_id[:8], exc)
            return unsure
        finally:
            conn.close()

    def _cleanup_usenet_job(
        self,
        job_id: Optional[str],
        action: str,
        *,
        adapter: Any = None,
        owner_id: str = "",
    ) -> str:
        """Remove (abandon + delete partial files) or pause a dead Usenet job so
        it does not stay orphaned in SABnzbd/NZBGet.

        One that other active downloads still follow is left untouched. One
        picked up from an earlier try is not special: only jobs SoulSync sent
        itself are ever picked up (``_our_client_jobs``), and a dead one left
        there is picked up again by every try after this one.
        """
        if not job_id:
            return "removed"
        if self._shared_with_others(str(job_id), owner_id, unsure=True):
            logger.info("Usenet job %s is shared with other active downloads, detaching",
                        job_id)
            return "detached (shared with other downloads)"
        _forget_shared_job(str(job_id))
        verb = "paused" if action == "pause" else "removed"
        client = adapter if adapter is not None else get_active_usenet_adapter()
        if client is None:
            return "left in your client"
        try:
            if action == "pause":
                done = run_async(client.pause(str(job_id)))
            else:
                done = run_async(client.remove(str(job_id), delete_files=True))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Usenet cleanup (%s) on %s failed: %s", action, job_id, exc)
            done = False
        if not done:
            logger.warning("Usenet job %s could not be %s", job_id, verb)
            return f"it could not be {verb}, have a look in your client"
        return verb

    def _persisted_cancel(self, download_id: str) -> bool:
        """Whether the persisted grab says the user cancelled this download."""
        conn = _grabs_conn()
        if conn is None:
            return False
        try:
            from core.acquisition.grabs import (
                STATUS_CANCEL_PENDING, STATUS_CANCELLED, get_grab,
            )
            grab = get_grab(conn, download_id)
            return (grab or {}).get("status") in (STATUS_CANCEL_PENDING, STATUS_CANCELLED)
        except Exception as exc:  # noqa: BLE001
            logger.debug("grab lookup for %s failed: %s", download_id[:8], exc)
            return False
        finally:
            conn.close()

    def _persisted_job_id(self, download_id: str) -> Optional[str]:
        """External client job id from the persisted grab (dd28-14)."""
        conn = _grabs_conn()
        if conn is None:
            return None
        try:
            from core.acquisition.grabs import get_grab
            grab = get_grab(conn, download_id)
            value = (grab or {}).get("external_job_id")
            return str(value) if value else None
        except Exception as exc:  # noqa: BLE001
            logger.debug("grab lookup for cancel failed (%s): %s", download_id[:8], exc)
            return None
        finally:
            conn.close()

    async def clear_all_completed_downloads(self) -> bool:
        with self._lock:
            for did in list(self.active_downloads.keys()):
                state = self.active_downloads[did].get('state', '')
                if state.startswith('Completed') or state == 'Cancelled':
                    self.active_downloads.pop(did, None)
        return True

    # ------------------------------------------------------------------
    # Album-bundle flow
    # ------------------------------------------------------------------

    def download_album_to_staging(
        self,
        album_name: str,
        artist_name: str,
        staging_dir: str,
        progress_callback=None,
        quality_profile_id=None,
        expected_duration_seconds=None,
        still_wanted=None,
    ) -> Dict[str, Any]:
        """Usenet sibling of ``TorrentDownloadPlugin.download_album_to_staging``.
        See that method's docstring for the contract.

        A release that turns out broken is followed by the next one that fits,
        ``_ALBUM_RELEASES_TRIED`` in all, then by the next source.
        ``still_wanted`` says no once the album was cancelled.
        """
        result: Dict[str, Any] = {'success': False, 'files': [], 'error': None}
        if not self.is_configured():
            result['error'] = 'Usenet source not configured'
            return result

        adapter = get_active_usenet_adapter()
        if adapter is None or not adapter.is_configured():
            result['error'] = 'No active usenet client'
            return result

        def _emit(state: str, **extra) -> None:
            if progress_callback:
                try:
                    progress_callback({'state': state, **extra})
                except Exception as cb_exc:
                    logger.debug("[Usenet album] progress callback failed: %s", cb_exc)

        query = f"{artist_name} {album_name}".strip()
        _emit('searching', query=query)
        try:
            search_results = run_async(prowlarr_search_with_variants(
                self._prowlarr, query, 'usenet',
            ))
        except Exception as e:
            result['error'] = f'{SEARCH_FAILED_PREFIX}: {e}'
            return result

        candidates = [r for r in search_results
                      if r.protocol == 'usenet' and r.download_url]
        if not candidates:
            # Album isn't available on this source — fall back to the per-track
            # flow (next configured source in hybrid mode) rather than hard-
            # failing the whole batch. Mirrors the torrent plugin + soulseek's
            # default fallback contract.
            result['error'] = f'No usenet results found for "{query}"'
            result['fallback'] = True
            return result

        # one that failed before fails again
        fresh = [r for r in candidates if not is_known_broken(r)]
        if len(fresh) != len(candidates):
            logger.info("[Usenet album] Passing over %d release(s) of '%s' that failed before",
                        len(candidates) - len(fresh), album_name)
        if not fresh:
            result['error'] = f'Every usenet release found for "{query}" failed before'
            result['fallback'] = True
            return result
        candidates = fresh

        # narrate the selection step (#1156), same as the torrent plugin
        _emit('selecting', count=len(candidates), query=query)

        # #1149 applies to the hybrid chain too, not just torrents: the same
        # profile veto, so a lossy NZB is not the thing that satisfies a
        # lossless-only profile after the torrent path correctly refused.
        allowed_formats = profile_allowed_formats(quality_profile_id)
        quality_targets, fallback_enabled = profile_quality_targets(quality_profile_id)
        for turn in range(1, _ALBUM_RELEASES_TRIED + 1):
            picked = pick_best_album_release(
                candidates, _guess_quality_from_title, album_name=album_name,
                artist_name=artist_name,
                allowed_formats=allowed_formats,
                quality_targets=quality_targets,
                fallback_enabled=fallback_enabled,
                expected_duration_seconds=expected_duration_seconds,
            )
            if picked is None:
                # No candidate matched the requested album (or none passed filtering).
                # Fall back to per-track rather than grabbing a wrong album (#730).
                # after a broken one, what went wrong with it says more
                if turn == 1:
                    result['error'] = 'No NZB candidate matched the requested album'
                    if allowed_formats:
                        result['error'] += (
                            f" in {'/'.join(sorted(allowed_formats)).upper()} "
                            '(quality profile allows no other format)')
                break

            logger.info("[Usenet album] Picked '%s' (size=%.1fMB grabs=%s indexer=%s)",
                        picked.title, picked.size / 1_048_576, picked.grabs, picked.indexer_name)
            _emit('queued', release=picked.title, size=picked.size, grabs=picked.grabs)
            result, another = self._album_release_to_staging(
                picked, adapter, album_name, artist_name, staging_dir, _emit)
            if result['success'] or (self.shutdown_check and self.shutdown_check()):
                return result
            if still_wanted is not None and not still_wanted():
                return result
            if not another:
                break
            candidates = _without_release(candidates, picked)
            if turn < _ALBUM_RELEASES_TRIED and candidates:
                logger.info("[Usenet album] '%s' didn't work out (%s), looking at the next release",
                            picked.title, result['error'])
        # nothing here could deliver it: the next source, or song by song
        result['fallback'] = True
        return result

    def _album_release_to_staging(self, picked, adapter, album_name, artist_name, staging_dir,
                                  _emit) -> Tuple[Dict[str, Any], bool]:
        """One release, from the client to ``staging_dir``. Returns the result
        and whether another release is worth a try."""
        result: Dict[str, Any] = {'success': False, 'files': [], 'error': None}

        sources = release_sources(picked)
        shared_keys = _shared_release_keys(
            [s.download_url for s in sources if s.download_url],
            release_title=picked.title,
            file_size=picked.size,
            categories=picked.categories,
        )
        grab_id = str(uuid.uuid4())
        leader, shared = _claim_shared_job(shared_keys, grab_id)
        shared['album'] = True
        job_id = None
        fetch_error = None
        if not leader:
            if not shared['ready'].wait(timeout=600):
                result['error'] = 'Usenet: the shared release never reached the client'
                return result, True
            job_id = shared.get('job_id')
            if not job_id:
                result['error'] = (
                    shared.get('error')
                    or 'Usenet client refused the NZB on every indexer source'
                )
                return result, True
            logger.info("[Usenet album] Following shared client job %s for '%s'",
                        job_id, picked.title)
        else:
            job_id = _find_reusable_client_job(adapter, picked.title, picked.size)
            if job_id:
                logger.info("[Usenet album] Adopting existing client job %s for '%s'",
                            job_id, picked.title)
            else:
                from core.settings import config_manager
                routing = config_manager.get('download_routing.libraries', {}) or {}
                music_ov = routing.get('music') if isinstance(routing, dict) else None
                ov_cat = str(music_ov.get('usenet_category') or '').strip() if isinstance(music_ov, dict) else ''
                for source in sources:
                    if not source.download_url:
                        continue
                    try:
                        job_id = run_async(
                            adapter.add_nzb(source.download_url, category=ov_cat)
                            if ov_cat
                            else adapter.add_nzb(source.download_url)
                        )
                    except NzbFetchError as e:
                        # #2030: this indexer's nzb could not be fetched; try the next
                        job_id, fetch_error = None, str(e)
                    except Exception:  # endpoint unavailable; do not log signed URLs
                        job_id = None
                    if job_id:
                        break
            submit_error = (
                f'Usenet grab failed: {fetch_error}' if fetch_error
                else 'Usenet client refused the NZB on every indexer source'
            )
            _settle_shared_job(shared_keys, shared, str(job_id) if job_id else None,
                               None if job_id else submit_error)
            if not job_id:
                result['error'] = submit_error
                return result, True

        # Persistent correlation (ADR-07): the bundle worker itself is not
        # restart-safe (P1-27), but the grab row keeps client + job id +
        # outcome, so nothing about the external job is ever untraceable.
        from core.acquisition.grabs import STATUS_COMPLETED, STATUS_FAILED, STATUS_QUEUED
        self._record_grab(grab_id, picked.title,
                          {'flow': 'album_bundle', 'album': album_name,
                           'artist': artist_name})
        self._update_grab(grab_id, status=STATUS_QUEUED, external_job_id=job_id,
                          client=adapter.__class__.__name__)

        _emit('downloading', release=picked.title)
        last_status = None
        why = None
        stall_timeout = get_usenet_stall_timeout()
        stall = UsenetStallTracker(stall_timeout)
        stalled_out = False
        cleaned_up = False

        def _poll():
            nonlocal last_status
            last_status = run_async(adapter.get_status(job_id))
            return last_status

        def _progress(state: str, **extra) -> None:
            nonlocal why
            if state == 'failed':
                why = extra.get('error')  # another release may follow, so not on the page yet
            else:
                _emit(state, **extra)

        def _stalled(status, now) -> bool:
            return stall.is_stalled(status, now) and _is_dead(stall, adapter, job_id)

        def _on_stall() -> str:
            nonlocal stalled_out, cleaned_up
            stalled_out = True
            self._update_grab(grab_id, status=STATUS_FAILED, error="Usenet download stalled")
            verb = self._cleanup_usenet_job(
                job_id,
                get_usenet_stall_action(),
                adapter=adapter,
                owner_id=grab_id,
            )
            cleaned_up = True
            return (
                f"Usenet download stalled (no progress for "
                f"{stall_timeout / 60:g} min) — {verb}"
            )

        save_path = poll_album_download(
            get_status=_poll,
            title=picked.title,
            emit=_progress,
            # Usenet completes into history as 'completed'; no 'seeding'
            # equivalent. Failed is explicit on history failures.
            complete_states=frozenset(['completed']),
            failed_states=frozenset(['failed']),
            is_shutdown=self.shutdown_check,
            # P2-21: remap the client-container path before the
            # incomplete_path stability check runs, not just on the final
            # save_path — otherwise a split-container SAB/NZBGet mount
            # never resolves to a locally-readable path and the stability
            # gate can never stabilize.
            resolve_path=resolve_reported_save_path,
            stall_check=_stalled,
            on_stall=_on_stall,
            log_prefix='[Usenet album]',
        )
        if save_path is None:
            _forget_shared_job(job_id)
            if self.shutdown_check and self.shutdown_check():
                result['error'] = 'Usenet download interrupted by shutdown'
                return result, False
            result['error'] = (
                why if stalled_out and why
                else f'Usenet download failed: {why}' if why
                else 'Usenet download failed or timed out'
            )
            self._update_grab(grab_id, status=STATUS_FAILED, error=result['error'])
            # out of time, or out of sight for a few polls while SAB restarts or
            # moves it to its history: only a dead one goes, see _poll_job
            if not cleaned_up and _is_dead(stall, adapter, job_id):
                self._cleanup_usenet_job(
                    job_id,
                    get_usenet_stall_action(),
                    adapter=adapter,
                    owner_id=grab_id,
                )
            # only the client's own word that it failed counts against the release:
            # a job that vanished or takes forever may be fine
            broken = (getattr(last_status, 'state', None) == 'failed'
                      and not getattr(last_status, 'removed_by_user', False)
                      and is_the_releases_fault(why))
            if broken:
                remember_broken(picked, why)
            return result, (broken or stalled_out)

        _emit('staging', release=picked.title)
        # SAB reports its own container path; SoulSync may mount the same
        # files elsewhere. Resolve to a locally-readable path before walking.
        local_path = resolve_reported_save_path(save_path)
        if local_path != save_path:
            logger.info("[Usenet album] Resolved client path %r -> %r", save_path, local_path)
        try:
            audio_files = collect_audio_after_extraction(Path(local_path))
        except Exception as e:
            _forget_shared_job(job_id)
            result['error'] = f'Failed to walk audio files: {e}'
            self._update_grab(grab_id, status=STATUS_FAILED, error=result['error'])
            return result, False
        if not audio_files:
            _forget_shared_job(job_id)
            suffix = f' (resolved: {local_path})' if local_path != save_path else ''
            result['error'] = f'No audio files found in {save_path}{suffix}'
            self._update_grab(grab_id, status=STATUS_FAILED, error=result['error'])
            # an empty or missing folder is one we can't see from here, and the
            # next would be too. an archive that didn't open can be a full disk,
            # so only files without any music are held against the release
            from core.archive_pipeline import ARCHIVE_EXTENSIONS
            left = _kinds_in(Path(local_path))
            if left and not left & set(ARCHIVE_EXTENSIONS):
                remember_broken(picked, 'no audio files in it')
            return result, bool(left)

        copied = copy_audio_files_atomically(audio_files, Path(staging_dir))
        if not copied:
            result['error'] = 'No audio files copied to staging'
            self._update_grab(grab_id, status=STATUS_FAILED, error=result['error'])
            return result, False
        logger.info("[Usenet album] Staged %d audio files for '%s'", len(copied), album_name)
        _emit('staged', count=len(copied))
        self._update_grab(grab_id, status=STATUS_COMPLETED, output_path=str(local_path))
        result['success'] = True
        result['files'] = copied
        # Remove Completed waits for the batch: the job is removed only once
        # every track imported (core.downloads.lifecycle), so a release whose
        # import fails keeps its files for a retry or a manual import.
        result['client_job_id'] = job_id
        result['client_job_label'] = picked.title
        return result, False
