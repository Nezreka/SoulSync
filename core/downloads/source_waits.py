"""tracks waiting for a cooled source (#2414).

a track ends up here when a source with a cooldown had it and no other source
did: rather than "not found" and a trip back to the wishlist (a weekly wishlist
would then fetch one or two of a hundred such tracks a week), it waits for that
source and tries again by itself the moment the cooldown ends.

the queue lives in the music database (core/downloads/source_cooldown.py), so
it survives a restart. a waiting track:

  * leaves its batch as finished (status ``waiting_source``). it is neither a
    failure (nothing goes to the wishlist, no failed attempt is counted) nor a
    success, and the rest of the batch carries on and completes as usual.
  * keeps what its batch knew about it: the track, the album and playlist
    context, the quality profile and the library it fills, so the retry lands
    exactly where the first try would have.
  * is retried oldest first, one at a time per source, as a one-track batch
    through the same task worker. the retry searches the chain in order again;
    another source that finds it in the meantime is fine too.
  * can be cancelled from the Downloads page.

a user's own pick of one exact file (basic search) waits the same way and is
retried as that same file.
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from core.downloads import source_cooldown as sc
from core.runtime_state import download_batches, download_tasks, tasks_lock
from utils.logging_config import get_logger

logger = get_logger("downloads.source_waits")

WAITING_STATUS = 'waiting_source'

# a retry task's track_index: the cancel route finds a task by (playlist_id,
# track_index), and the parked original may still be in memory under the same
# playlist with its own index. a range no playlist reaches keeps them apart.
RETRY_INDEX_BASE = 1_000_000_000

# what of a batch a retry carries. the wishlist cycle's own fields (auto run,
# cycle, run id) are left out on purpose: a retry must not finish a wishlist
# run or flip its cycle.
BATCH_FIELDS = (
    'playlist_id', 'playlist_name', 'profile_id', 'library_owner_id', 'force_download_all',
    'force_replace', 'ignore_manual_matches', 'ignore_blocklist', 'playlist_folder_mode',
    'is_album_download', 'album_context', 'artist_context', 'wing_it', 'skip_acoustid',
    'batch_source', 'requested_quality_profile_id', 'playlist_source',
    'requeue_failed_to_wishlist', 'transient_search', 'skip_failed_wishlist', 'source_page',
)

# a retry that would not start is tried again after this long
_RETRY_START_AFTER = 60.0
# with the cooldown switched off, this many waiting tracks start per tick
_DRAIN_PER_TICK = 20
_TICK_SECONDS = 5.0

ACTIVE_STATUSES = frozenset({'pending', 'queued', 'searching', 'downloading', 'post_processing'})


@dataclass
class RetryDeps:
    """what a retry needs from the web server"""
    start_monitoring: Callable[[str], None]
    start_next_batch_of_downloads: Callable[[str], None]
    pinned_deps: Optional[Callable[[], Any]] = None


_deps: Optional[RetryDeps] = None
_retry_after: Dict[int, float] = {}
_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def configure(deps: RetryDeps) -> None:
    global _deps
    _deps = deps


# ── parking a track ────────────────────────────────────────────────────────

def track_key(track_info: Dict[str, Any], profile_id: Any) -> str:
    """one track, one place in the queue, per profile"""
    from core.downloads.status import normalize_track_fields
    title, artist, album = normalize_track_fields(track_info or {})
    ident = str((track_info or {}).get('id') or '').strip()
    basis = '\x1f'.join((str(profile_id or ''), ident, title.strip().casefold(),
                          artist.strip().casefold(), album.strip().casefold()))
    return hashlib.sha1(basis.encode('utf-8')).hexdigest()


def _artwork(track_info: Dict[str, Any]) -> str:
    art = track_info.get('artwork_url') or track_info.get('image_url') or track_info.get('album_art') or ''
    if not art and isinstance(track_info.get('album'), dict):
        images = track_info['album'].get('images') or []
        if images and isinstance(images[0], dict):
            art = images[0].get('url') or ''
    return str(art or '')


def note_blocked(task_id: str, source: str, refusal: Optional[BaseException] = None) -> None:
    """a matching file was on a cooled source and could not start. the task
    remembers the source (in chain order), so it can wait for it if nothing
    else turns up."""
    why = refusal.describe() if isinstance(refusal, sc.SourceCoolingDown) else f"{sc.label(source)} is cooling down"
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task is None:
            return
        blocked = task.setdefault('_cooldown_blocked', [])
        if source not in blocked:
            blocked.append(source)
        notes = task.setdefault('start_failures', [])
        if why not in notes and len(notes) < 6:
            notes.append(why)
        if task.get('_user_manual_pick'):
            task['error_message'] = why


def blocked_sources(task_id: str) -> List[str]:
    with tasks_lock:
        return list((download_tasks.get(task_id) or {}).get('_cooldown_blocked') or ())


def park(task_id: str, batch_id: Optional[str], source: str, *,
         candidate: Optional[Dict[str, Any]] = None) -> bool:
    """put this task's track in ``source``'s queue and finish the task as
    waiting. False (and the task untouched) when it could not be saved: the
    caller then fails the track the way it always did."""
    source = sc.canonical(source) or ''
    if not source:
        return False
    from core.imports.upgrade_intent import CONTEXT_KEY, is_upgrade_intent
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task is None or task.get('status') == 'cancelled':
            return False
        track_info = dict(task.get('track_info') or {})
        batch = dict(download_batches.get(batch_id) or {}) if batch_id else {}
        profile_id = task.get('profile_id') or batch.get('profile_id')
        intent = task.get(CONTEXT_KEY)
        old_wait = task.get('_source_wait_id')
    fields = {k: batch[k] for k in BATCH_FIELDS if k in batch}
    fields.setdefault('playlist_id', batch.get('playlist_id') or '')
    payload: Dict[str, Any] = {
        'track_info': track_info,
        'batch': fields,
        'task_profile_id': profile_id,
    }
    if is_upgrade_intent(intent):
        payload['upgrade_track_id'] = intent.track_id
        payload['upgrade_origin'] = intent.origin
    kind = 'pinned' if candidate else 'search'
    if candidate:
        payload['candidate'] = dict(candidate)
    from core.downloads.status import normalize_track_fields
    title, artist, album = normalize_track_fields(track_info)
    meta = {'title': title, 'artist': artist, 'album': album, 'artwork': _artwork(track_info),
            'profile_id': profile_id}
    wid = sc.upsert_wait(source, track_key(track_info, profile_id), kind=kind, meta=meta,
                         payload=payload)
    if wid is None:
        return False
    _retry_after.pop(wid, None)
    queued = sc.waits(source)
    position = next((i for i, w in enumerate(queued, start=1) if w['id'] == wid), len(queued))
    until = sc.cooling_until(source)
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task is not None:
            task['status'] = WAITING_STATUS
            task['status_change_time'] = time.time()
            # no transfer belongs to it any more: an old one (a stream that
            # failed before this run) must not be read back into its status
            task['download_id'] = None
            task['username'] = None
            task['filename'] = None
            task['waiting_for'] = source
            task['source_wait_id'] = wid
            task['error_message'] = (
                f"Waiting for {sc.label(source)}"
                + (f", it can start a track at {time.strftime('%H:%M', time.localtime(until))}" if until else '')
                + (f" ({position} in line)" if position > 1 else ''))
    logger.info("'%s' waits for %s (%d in line)%s", title or '?', sc.label(source), position,
                f", was wait {old_wait}" if old_wait and old_wait != wid else '')
    return True


# ── the retry ──────────────────────────────────────────────────────────────

def _run_state(batch_id: Optional[str]) -> str:
    """'active' while the retry's batch still works, else 'done'"""
    if not batch_id:
        return 'done'
    with tasks_lock:
        batch = download_batches.get(batch_id)
        if batch is None:
            return 'done'
        statuses = [(download_tasks.get(t) or {}).get('status') for t in batch.get('queue') or ()]
        phase = batch.get('phase')
    if any(s in ACTIVE_STATUSES for s in statuses):
        return 'active'
    if not statuses and phase in ('analysis', 'downloading', 'queued'):
        return 'active'
    return 'done'


def _start_search_retry(wid: int, payload: Dict[str, Any], batch_id: str, deps: RetryDeps) -> None:
    fields = dict(payload.get('batch') or {})
    track_info = dict(payload.get('track_info') or {})
    task_id = str(uuid.uuid4())
    batch = dict(fields)
    batch.update({
        'phase': 'downloading',
        'queue': [task_id],
        'queue_index': 0,
        'active_count': 0,
        'max_concurrent': 1,
        'permanently_failed_tracks': [],
        'cancelled_tracks': set(),
        'analysis_total': 1,
        'analysis_processed': 1,
        'analysis_results': [],
        'total_tracks': 1,
        'auto_initiated': False,
        'source_wait_id': wid,
    })
    task = {
        'status': 'pending',
        'track_info': track_info,
        'profile_id': payload.get('task_profile_id') or fields.get('profile_id'),
        'playlist_id': fields.get('playlist_id') or '',
        'batch_id': batch_id,
        'track_index': RETRY_INDEX_BASE + int(wid),
        'retry_count': 0,
        'cached_candidates': [],
        'used_sources': set(),
        'status_change_time': time.time(),
        'metadata_enhanced': False,
        '_source_wait_id': wid,
    }
    if payload.get('upgrade_track_id'):
        from core.imports.upgrade_intent import CONTEXT_KEY, issue_upgrade_intent
        try:
            task[CONTEXT_KEY] = issue_upgrade_intent(
                payload['upgrade_track_id'], origin=str(payload.get('upgrade_origin') or 'source_wait'))
        except (TypeError, ValueError) as exc:
            logger.debug("waiting track %s lost its upgrade intent: %s", wid, exc)
    with tasks_lock:
        download_batches[batch_id] = batch
        download_tasks[task_id] = task
    deps.start_monitoring(batch_id)
    deps.start_next_batch_of_downloads(batch_id)


def _start_pinned_retry(wid: int, payload: Dict[str, Any], deps: RetryDeps) -> str:
    from core.downloads import pinned_batch
    if deps.pinned_deps is None:
        raise RuntimeError('pinned retries are not wired')
    fields = dict(payload.get('batch') or {})
    files = [pinned_batch.PinnedFile(candidate=dict(payload.get('candidate') or {}),
                                     track_info=dict(payload.get('track_info') or {}))]
    kwargs: Dict[str, Any] = {}
    if 'library_owner_id' in fields:
        kwargs['library_owner_id'] = fields['library_owner_id']
    batch_id, task_ids = pinned_batch.create_pinned_batch(
        files,
        name=fields.get('playlist_name') or 'Search',
        profile_id=payload.get('task_profile_id') or fields.get('profile_id'),
        is_album=bool(fields.get('is_album_download')),
        album_context=fields.get('album_context') or None,
        artist_context=fields.get('artist_context') or None,
        source_page=fields.get('source_page') or 'Search',
        **kwargs,
    )
    with tasks_lock:
        for tid in task_ids:
            if tid in download_tasks:
                download_tasks[tid]['_source_wait_id'] = wid
        if batch_id in download_batches:
            download_batches[batch_id]['source_wait_id'] = wid
    sc.mark_running(wid, batch_id)
    pinned_batch.dispatch_pinned_batch(batch_id, task_ids, deps.pinned_deps())
    return batch_id


def start_retry(row: Dict[str, Any]) -> Optional[str]:
    """retry one waiting track now. its row is marked running first, so a
    retry that parks again (and puts the row back to waiting) can't be undone
    by a late write here."""
    deps = _deps
    if deps is None:
        return None
    wid = int(row['id'])
    payload = sc.wait_payload(wid)
    if payload is None:
        logger.warning("waiting track %s has nothing to retry with, dropping it", wid)
        sc.delete_wait(wid)
        return None
    try:
        if row.get('kind') == 'pinned':
            batch_id = _start_pinned_retry(wid, payload, deps)
        else:
            batch_id = str(uuid.uuid4())
            if not sc.mark_running(wid, batch_id):
                _retry_after[wid] = time.time() + _RETRY_START_AFTER
                return None
            _start_search_retry(wid, payload, batch_id, deps)
    except Exception as exc:  # noqa: BLE001 - one bad row must not stop the queue
        logger.warning("could not retry waiting track %s (%s): %s", wid, row.get('title'), exc)
        sc.mark_waiting(wid)
        _retry_after[wid] = time.time() + _RETRY_START_AFTER
        return None
    logger.info("%s is free: retrying '%s' (waited %d min)", sc.label(row['source']),
                row.get('title') or '?', int((time.time() - float(row.get('created_at') or time.time())) // 60))
    return batch_id


def tick(now: Optional[float] = None) -> int:
    """settle finished retries, then start what a free source can take.
    returns how many retries started."""
    if not sc.has_waits():
        return 0
    now = time.time() if now is None else now
    for row in sc.waits():
        if row['status'] == 'running' and _run_state(row.get('run_batch_id')) == 'done':
            sc.finish_run(int(row['id']), row.get('run_batch_id'))
    started = 0
    by_source: Dict[str, List[Dict[str, Any]]] = {}
    for row in sc.waits():
        by_source.setdefault(row['source'], []).append(row)
    for source, rows in by_source.items():
        ready = [r for r in rows if r['status'] == 'waiting'
                 and _retry_after.get(int(r['id']), 0) <= now]
        if not ready:
            continue
        if sc.interval_seconds(source) > 0:
            # one at a time, oldest first, once the source is free
            if any(r['status'] == 'running' for r in rows) or sc.cooling_until(source):
                continue
            if start_retry(ready[0]):
                started += 1
        else:
            # the cooldown was switched off: everything waiting goes now
            for row in ready[:_DRAIN_PER_TICK]:
                if start_retry(row):
                    started += 1
    return started


def _loop() -> None:
    try:
        sc.ensure_loaded()
    except Exception as exc:  # noqa: BLE001
        logger.warning("source waits could not load: %s", exc)
    while not _stop.wait(_TICK_SECONDS):
        try:
            from core.downloads import monitor
            if getattr(monitor, 'IS_SHUTTING_DOWN', False):
                return
            tick()
        except Exception as exc:  # noqa: BLE001 - the loop must outlive one bad tick
            logger.warning("source waits tick failed: %s", exc)


def start() -> None:
    """the one thread that retries waiting tracks. reads the queue once at
    start; with nothing waiting a tick costs a dict lookup."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name='source-waits', daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()


# ── what the pages show ────────────────────────────────────────────────────

def _minutes_text(seconds: float) -> str:
    minutes = int((seconds + 59) // 60)
    if minutes <= 1:
        return 'in a minute'
    if minutes < 60:
        return f'in {minutes} min'
    hours, rest = divmod(minutes, 60)
    return f'in {hours} h {rest} min' if rest else f'in {hours} h'


def download_rows(now: Optional[float] = None) -> List[Dict[str, Any]]:
    """the waiting tracks as Downloads page rows. a track whose retry is
    running shows as that retry's own live row instead."""
    if not sc.has_waits():
        return []
    now = time.time() if now is None else now
    rows = []
    for w in sc.queue_view(now):
        if w['status'] != 'waiting':
            continue
        wait_s = max(0.0, float(w['starts_at']) - now)
        when = 'next' if wait_s < 60 and w['position'] == 1 else _minutes_text(wait_s)
        rows.append({
            'task_id': f"wait-{w['id']}",
            'title': w.get('title') or '',
            'artist': w.get('artist') or '',
            'album': w.get('album') or '',
            'artwork': w.get('artwork') or '',
            'status': 'waiting',
            'progress': 0,
            'error': None,
            'verification_status': None,
            'batch_id': '',
            'batch_name': '',
            'batch_source': '',
            'playlist_id': '',
            'track_index': 0,
            'batch_total': 0,
            'timestamp': float(w.get('created_at') or now),
            'priority': 3,
            'quality': '',
            'is_persistent_history': False,
            'download_source': w['label'],
            'waiting': {
                'id': int(w['id']),
                'source': w['source'],
                'source_label': w['label'],
                'position': w['position'],
                'queue_length': w['queue_length'],
                'starts_at': w['starts_at'],
                'starts_in': when,
                'since': w.get('created_at'),
                'profile_id': w.get('profile_id'),
                'pinned': w.get('kind') == 'pinned',
            },
        })
    return rows


def cancel(wid: int, *, profile_id: Any = None, admin: bool = True) -> tuple[bool, str]:
    """take a waiting track out of the queue. a running retry is cancelled
    from its own row."""
    row = sc.get_wait(int(wid))
    if row is None:
        return False, 'That track is no longer waiting.'
    if not admin and row.get('profile_id') not in (None, profile_id):
        return False, 'That track is no longer waiting.'
    if row['status'] == 'running':
        return False, 'It already started. Cancel it from its download row.'
    if not sc.delete_wait(int(wid)):
        return False, 'Could not cancel it. Try again.'
    _retry_after.pop(int(wid), None)
    logger.info("cancelled waiting track '%s' (%s)", row.get('title') or '?', sc.label(row['source']))
    return True, ''


__all__ = [
    'RETRY_INDEX_BASE', 'RetryDeps', 'WAITING_STATUS', 'blocked_sources', 'cancel', 'configure',
    'download_rows', 'note_blocked', 'park', 'start', 'start_retry', 'stop', 'tick', 'track_key',
]
