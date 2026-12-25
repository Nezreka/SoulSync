"""FIFO queue for library album reorganize requests.

Replaces the single-slot "one reorganize at a time, return 409 on
collision" model with a queue: clicks always succeed (or surface
"already queued" on dedupe), the user can fan-out clicks across
albums or hit "Reorganize All", and a single background worker
chews through the queue in submission order.

Design rules:

- **Single global queue**, single worker thread. Reorganize moves
  files and repoints catalogue rows; one album at a time keeps two
  runs from moving into the same folder at once.

- **Dedupe on enqueue**: an album that's already queued or currently
  running is rejected silently. Stops the user from spamming the
  same album N times by clicking the button repeatedly.

- **Continue on failure**: a failed item doesn't stop the queue.
  Worker logs the failure, marks the item `failed`, moves on.

- **Cancel queued items**: items in `queued` state can be cancelled
  (drop from queue). The currently-running item can NOT be cancelled
  mid-flight — Python threads aren't cleanly killable. Cancel
  changes the item's status to `cancelled` and removes it from the
  active queue.

- **Durable backlog** (#1235): outstanding items are mirrored to the
  ``reorganize_queue`` table, so a process death does not take the
  queue with it. This started as "DB persistence is a follow-up if
  this turns out to matter operationally"; it mattered. A gunicorn
  worker recycle (OOM SIGKILL) discarded ~1,815 queued albums on one
  run and ~1,900 on the next, silently, while the job still reported
  success - leaving a library half in the old layout and half in the
  new one, with nothing to say so.

  Only the BACKLOG is persisted. A row lives while an item is queued
  or running and is deleted when it reaches a terminal state, so the
  table is the size of the outstanding work, not of the history. The
  recent-history list the status panel shows stays in memory: it is
  cosmetic, and persisting it would grow the table forever.

  An item found ``running`` at load was interrupted mid-flight, so it
  returns as ``queued``. Reorganize is re-entrant enough for that - a
  second pass over an album already in its final layout finds nothing
  left to move.

  The store is INJECTED and defaults to ``None``. Tests construct
  ``ReorganizeQueue()`` bare and must not write to the real library
  database; production wires the store in :func:`get_queue`.
"""

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("reorganize_queue")


# How many recently-completed items to retain for the snapshot endpoint.
# The status panel uses these to show "just-finished" cards briefly so
# the user sees outcomes scroll past instead of items vanishing.
_RECENT_HISTORY_CAP = 30


@dataclass
class QueueItem:
    """One album waiting (or being processed) in the reorganize queue."""

    queue_id: str                       # uuid; how the API references this item
    album_id: str
    album_title: str                    # captured at enqueue time for UI display
    artist_id: Optional[str]
    artist_name: str                    # captured at enqueue time for UI display
    enqueued_at: float
    # The library the album is reorganized in (#1199): 'shared', a profile
    # id, or None for "each library that holds files of it". Captured when the
    # item is queued, while the request (and an admin's pick) still exists.
    library: Any = None
    # #2046: a person asked for this one album. the worker thread has no
    # request of its own, so the item carries who it is working for; a locked
    # album is only moved for a person.
    by_user: bool = False
    # #2193: only these tracks of the album move (a track moved into a
    # missing slot), never the rest of an album nobody asked to rename.
    # None is the whole album.
    track_ids: Optional[List[int]] = None
    status: str = 'queued'              # queued | running | done | failed | cancelled
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    # Populated by the worker after each item finishes — surfaced to the
    # status panel so users see counts + per-item error messages.
    result_status: Optional[str] = None  # mirrors the mover's summary['status']
    moved: int = 0
    skipped: int = 0
    failed: int = 0
    error: Optional[str] = None         # shorthand for the first error, for the toast
    # Live-progress fields for the currently-running item; cleared when
    # the worker moves on so the snapshot stays small.
    current_track: Optional[str] = None
    progress_total: int = 0
    progress_processed: int = 0

    def to_snapshot(self) -> dict:
        return {
            'queue_id': self.queue_id,
            'album_id': self.album_id,
            'album_title': self.album_title,
            'artist_id': self.artist_id,
            'artist_name': self.artist_name,
            'library': self.library,
            'by_user': self.by_user,
            'track_ids': self.track_ids,
            'enqueued_at': self.enqueued_at,
            'started_at': self.started_at,
            'finished_at': self.finished_at,
            'status': self.status,
            'result_status': self.result_status,
            'moved': self.moved,
            'skipped': self.skipped,
            'failed': self.failed,
            'error': self.error,
            'current_track': self.current_track,
            'progress_total': self.progress_total,
            'progress_processed': self.progress_processed,
        }


class ReorganizeQueue:
    """Module-level singleton that owns the queue + worker thread.

    Use the module-level :func:`get_queue` accessor — don't construct
    directly. The class is documented public-style so tests can spin
    up isolated instances.
    """

    def __init__(self, *, runner: Optional[Callable[[QueueItem], dict]] = None,
                 store: Optional[Any] = None):
        """
        Args:
            store: Optional durable backing store with ``save(snapshot)``,
                ``delete(queue_id)``, ``delete_queued()`` and
                ``load_pending()``. ``None`` (the default) keeps the old
                in-memory-only behaviour, which is what the tests want.
            runner: Callable that takes a `QueueItem` and runs the
                actual reorganize, returning a summary dict with
                ``status``, ``moved``, ``skipped``, ``failed``,
                ``errors`` keys (the shape
                ``reorganize_album_rename_only`` returns). Tests inject
                a fake runner; production wires the real one in
                via :func:`set_runner`.
        """
        # Single Condition variable owns both mutual exclusion and the
        # idle-worker wait. Using a Condition (vs Lock + Event) closes a
        # race where the worker could clear an event right after enqueue
        # set it, causing the new item to sleep for the timeout window.
        # cond.wait() releases the lock and re-acquires on notify, so
        # state checks and waits are properly interleaved.
        self._cond = threading.Condition()
        self._items: List[QueueItem] = []        # everything ever submitted (active + recent)
        self._runner = runner
        self._store = store
        self._warned_no_runner = False
        self._worker: Optional[threading.Thread] = None
        self._stopped = False

    # -- public API --------------------------------------------------

    def set_runner(self, runner: Callable[[QueueItem], dict]) -> None:
        """Inject the function that does the actual reorganize work.
        Web_server calls this once at startup with a closure over the
        injected dependencies (db, path builder, etc.)."""
        with self._cond:
            self._runner = runner
            # the worker parks when there is no runner; wake it now there is one
            self._cond.notify_all()

    def enqueue(
        self,
        *,
        album_id: str,
        album_title: str,
        artist_id: Optional[str],
        artist_name: str,
        track_ids: Optional[List[int]] = None,
    ) -> dict:
        """Add an album to the queue. Returns a result dict:

            {'queued': True, 'queue_id': '...', 'position': N}
            {'queued': False, 'reason': 'already_queued', 'queue_id': '...'}
            {'queued': False, 'reason': 'locked'}   # a job, a locked album

        Dedupe: if this album is already in `queued` or `running`
        status, returns the existing entry's queue_id rather than
        adding a duplicate. ``cancelled`` / ``done`` / ``failed``
        items don't block re-enqueue (user retried after a failure).
        """
        library = _library_for_new_item()
        by_user = _acting_as_user()
        if not by_user and _album_locked(album_id, record=True):
            return {'queued': False, 'reason': 'locked'}
        with self._cond:
            wanted = sorted({int(t) for t in track_ids}) if track_ids else None
            for existing in self._items:
                if (existing.album_id == album_id and _covers(existing.library, library)
                        # a run already going planned before a track moved in
                        and existing.status in (('queued', 'running') if wanted is None
                                                else ('queued',))
                        and _covers_tracks(existing.track_ids, wanted)):
                    return {
                        'queued': False,
                        'reason': 'already_queued',
                        'queue_id': existing.queue_id,
                    }

            item = QueueItem(
                queue_id=uuid.uuid4().hex[:12],
                album_id=album_id,
                album_title=album_title,
                artist_id=artist_id,
                artist_name=artist_name,
                enqueued_at=time.time(),
                library=library,
                by_user=by_user,
                track_ids=wanted,
            )
            self._items.append(item)
            self._persist(item)
            position = sum(1 for i in self._items if i.status == 'queued')
            self._ensure_worker()
            self._cond.notify_all()
            logger.info(
                f"[Queue] Enqueued '{album_title}' (album_id={album_id}, "
                f"queue_id={item.queue_id}, position={position})"
            )
            return {
                'queued': True,
                'queue_id': item.queue_id,
                'position': position,
            }

    def enqueue_many(self, items: List[Dict[str, Any]]) -> Dict[str, int]:
        """Bulk-enqueue a list of items. Each ``item`` is a dict with
        the same keys :meth:`enqueue` accepts (``album_id``,
        ``album_title``, ``artist_id``, ``artist_name``).
        Dedupe still applies per-album-id.

        Holds the queue lock for the entire batch so two things hold:
        (1) the worker can't start draining mid-batch, and (2) duplicate
        album_ids inside the same batch get deduped against each other,
        not just against pre-existing items. Without (2), a fast runner
        could finish the first copy before the loop reached the second
        and both would enqueue.

        Returns a tally dict ``{'enqueued': N, 'already_queued': M,
        'total': len(items)}`` so the caller can report bulk results
        without doing the counting themselves. Used by the bulk
        Reorganize-All endpoint and any future maintenance jobs that
        enqueue at scale.

        #2046: a bulk run is never "this one album": a reviewed and locked
        album is left out whoever started it, and counted as ``locked``.
        """
        enqueued = 0
        already = 0
        locked = 0
        seen_in_batch: set = set()
        library = _library_for_new_item()
        with self._cond:
            # Snapshot album_ids that already block re-enqueue so we don't
            # rescan self._items per row.
            blocked = {
                i.album_id for i in self._items
                if i.status in ('queued', 'running') and _covers(i.library, library)
            }
            for raw in items:
                album_id = str(raw['album_id'])
                if album_id in blocked or album_id in seen_in_batch:
                    already += 1
                    continue
                if _album_locked(album_id):
                    locked += 1
                    continue
                seen_in_batch.add(album_id)
                item = QueueItem(
                    queue_id=uuid.uuid4().hex[:12],
                    album_id=album_id,
                    album_title=raw.get('album_title') or 'Unknown Album',
                    artist_id=str(raw['artist_id']) if raw.get('artist_id') is not None else None,
                    artist_name=raw.get('artist_name') or 'Unknown Artist',
                    enqueued_at=time.time(),
                    library=library,
                )
                self._items.append(item)
                enqueued += 1
                logger.info(
                    f"[Queue] Bulk-enqueued '{item.album_title}' (album_id={album_id}, "
                    f"queue_id={item.queue_id})"
                )
            if enqueued:
                self._ensure_worker()
                self._cond.notify_all()
        tally = {'enqueued': enqueued, 'already_queued': already, 'total': len(items)}
        if locked:
            tally['locked'] = locked
        return tally

    def cancel(self, queue_id: str, may: Optional[Callable[[QueueItem], bool]] = None) -> dict:
        """Cancel a queued item. The currently-running item cannot be
        cancelled (Python threads aren't cleanly killable). ``may`` answers
        whether the caller may touch this item at all."""
        with self._cond:
            for item in self._items:
                if item.queue_id != queue_id:
                    continue
                if may is not None and not may(item):
                    return {'cancelled': False, 'reason': 'not_yours'}
                if item.status == 'queued':
                    item.status = 'cancelled'
                    item.finished_at = time.time()
                    self._persist(item)
                    logger.info(f"[Queue] Cancelled queued item {queue_id} ('{item.album_title}')")
                    return {'cancelled': True}
                if item.status == 'running':
                    return {'cancelled': False, 'reason': 'running_cant_cancel'}
                return {'cancelled': False, 'reason': 'not_active'}
        return {'cancelled': False, 'reason': 'not_found'}

    def clear_queued(self, only: Optional[Callable[[QueueItem], bool]] = None) -> int:
        """Cancel ALL queued items (running item continues), or just the
        ones ``only`` picks. Returns the count of items cancelled."""
        cancelled = 0
        with self._cond:
            now = time.time()
            for item in self._items:
                if item.status == 'queued' and (only is None or only(item)):
                    item.status = 'cancelled'
                    item.finished_at = now
                    cancelled += 1
                    if only is not None:
                        self._persist(item)
            # one statement instead of N deletes - this can be thousands of rows
            if cancelled and only is None and self._store is not None:
                try:
                    self._store.delete_queued()
                except Exception as e:
                    logger.error(f"[Queue] Could not clear the saved backlog: {e}")
        if cancelled:
            logger.info(f"[Queue] Bulk-cancelled {cancelled} queued items")
        return cancelled

    def snapshot(self) -> dict:
        """Current queue state for the status panel. Returns:

            {
                'active': item dict | None,
                'queued': [item dicts in FIFO order],
                'recent': [item dicts in finish order, newest first, capped],
                'totals': {'queued': N, 'running': M, 'done_today': K, ...},
            }
        """
        with self._cond:
            active = next((i for i in self._items if i.status == 'running'), None)
            queued = [i for i in self._items if i.status == 'queued']
            recent = [i for i in self._items if i.status in ('done', 'failed', 'cancelled')]
            recent.sort(key=lambda i: i.finished_at or 0, reverse=True)
            recent = recent[:_RECENT_HISTORY_CAP]

            return {
                'active': active.to_snapshot() if active else None,
                'queued': [i.to_snapshot() for i in queued],
                'recent': [i.to_snapshot() for i in recent],
                'totals': {
                    'queued': len(queued),
                    'running': 1 if active else 0,
                    'done': sum(1 for i in self._items if i.status == 'done'),
                    'failed': sum(1 for i in self._items if i.status == 'failed'),
                    'cancelled': sum(1 for i in self._items if i.status == 'cancelled'),
                },
            }

    def stop(self) -> None:
        """Stop the worker (called on server shutdown)."""
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    # -- internals ---------------------------------------------------

    # -- durability --------------------------------------------------
    #
    # Every one of these swallows its own errors. Bookkeeping must never be
    # able to break an actual reorganize: losing a row costs one album its
    # resumability, which is a far smaller failure than the queue dying.

    def _persist(self, item: QueueItem) -> None:
        """Mirror one item to the store, or drop it once it is finished."""
        if self._store is None:
            return
        try:
            if item.status in ('queued', 'running'):
                self._store.save(item.to_snapshot())
            else:
                self._store.delete(item.queue_id)
        except Exception as e:
            logger.error(f"[Queue] Could not persist {item.queue_id}: {e}")

    def restore(self) -> int:
        """Re-load the backlog left by a process that died. Returns the count.

        Called once at startup, before the worker exists. Items already in
        memory win, so calling this twice cannot duplicate work.
        """
        if self._store is None:
            return 0
        try:
            pending = self._store.load_pending()
        except Exception as e:
            logger.error(f"[Queue] Could not read the saved backlog: {e}")
            return 0
        if not pending:
            return 0
        restored = 0
        with self._cond:
            known = {i.album_id for i in self._items if i.status in ('queued', 'running')}
            for snap in pending:
                if snap.get('album_id') in known:
                    continue
                try:
                    item = QueueItem(
                        queue_id=snap['queue_id'],
                        album_id=snap['album_id'],
                        album_title=snap.get('album_title') or '',
                        artist_id=snap.get('artist_id'),
                        artist_name=snap.get('artist_name') or '',
                        enqueued_at=float(snap.get('enqueued_at') or time.time()),
                        library=snap.get('library'),
                        by_user=bool(snap.get('by_user')),
                        track_ids=snap.get('track_ids') or None,
                    )
                except (KeyError, TypeError, ValueError):
                    continue
                self._items.append(item)
                known.add(item.album_id)
                restored += 1
            if restored:
                self._ensure_worker()
                self._cond.notify_all()
        if restored:
            logger.warning(
                f"[Queue] Restored {restored} album(s) left over from a previous "
                f"run - the last process died before it finished them"
            )
        return restored

    def _ensure_worker(self) -> None:
        """Lazy worker start — only spawn the thread when there's
        actually something to process. Caller MUST hold ``_cond``."""
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(
            target=self._run, daemon=True, name='ReorganizeQueueWorker'
        )
        self._worker.start()

    def _claim_next_or_wait(self) -> Optional[QueueItem]:
        """Atomically pick the next queued item AND flip it to 'running'
        under a single lock acquisition. If the queue is empty, block
        on ``_cond.wait()`` (which releases the lock while sleeping)
        and return None when we're notified or timeout. Returning the
        item already-marked-running closes the cancel-vs-run race: a
        cancel() call now sees status='running' and is rejected."""
        with self._cond:
            while not self._stopped:
                # Never claim work before a runner exists. get_queue() restores
                # the backlog and starts this thread, and web_server calls
                # set_runner() straight after - so without this guard the worker
                # can grab a restored album in that gap, find no runner, and mark
                # it FAILED. That would destroy the very backlog restore just
                # rescued. Wait instead; set_runner notifies.
                if self._runner is not None:
                    self._warned_no_runner = False
                    for item in self._items:
                        if item.status == 'queued':
                            item.status = 'running'
                            item.started_at = time.time()
                            self._persist(item)
                            return item
                elif any(i.status == 'queued' for i in self._items) and not self._warned_no_runner:
                    # Waiting is right, but it must not be silent: if the runner
                    # is never wired the backlog would sit here forever with
                    # nothing to say so. Once per park, not once per loop.
                    self._warned_no_runner = True
                    logger.warning(
                        "[Queue] Albums are waiting but no runner is configured yet - "
                        "holding them rather than failing them. If this persists, "
                        "set_runner() was never called."
                    )
                # No queued items — wait for an enqueue or shutdown.
                # 60s timeout so a stuck notify (shouldn't happen, but
                # defensive) doesn't park the worker forever.
                self._cond.wait(timeout=60)
            return None

    def _run(self) -> None:
        """Worker loop: pull next queued, run it, mark done, repeat.
        Idles on `_cond.wait()` when queue is empty."""
        logger.info("[Queue] Worker thread started")
        while not self._stopped:
            item = self._claim_next_or_wait()
            if item is None:
                # Only happens on shutdown — `_claim_next_or_wait` only
                # returns None once `_stopped` is True. Loop back to the
                # `while not self._stopped` check, which exits.
                continue
            logger.info(f"[Queue] Starting '{item.album_title}' (queue_id={item.queue_id})")

            try:
                runner = self._runner
                if runner is None:
                    raise RuntimeError("Queue has no runner configured — call set_runner() at startup")
                if not item.by_user and _album_locked(item.album_id, record=True):
                    # locked after it was queued: the lock wins
                    summary = {'status': 'completed', 'moved': 0, 'skipped': 0, 'failed': 0,
                               'errors': [{'error': 'Album is locked'}]}
                else:
                    from core.library2 import locks
                    with (locks.user_action() if item.by_user else locks.automation()):
                        summary = runner(item)
            except Exception as e:
                logger.error(
                    f"[Queue] Runner raised for '{item.album_title}': {e}",
                    exc_info=True,
                )
                with self._cond:
                    item.status = 'failed'
                    item.error = str(e)
                    item.finished_at = time.time()
                    self._persist(item)
                continue

            if summary.get('status') == 'stopped':
                # the server goes down while files of this album still waited to
                # move (#2978). its saved row stays, so the next start does them
                logger.info(f"[Queue] '{item.album_title}' waits for the next start")
                break

            with self._cond:
                item.moved = int(summary.get('moved', 0))
                item.skipped = int(summary.get('skipped', 0))
                item.failed = int(summary.get('failed', 0))
                item.result_status = summary.get('status')
                errors = summary.get('errors') or []
                if errors:
                    first_err = errors[0] if isinstance(errors[0], dict) else {'error': str(errors[0])}
                    item.error = first_err.get('error') or first_err.get('reason')
                # 'failed' status only when the run produced concrete failed tracks
                # OR ended in a non-completed state (no_album / no_tracks / etc).
                item.status = 'failed' if (item.failed > 0 or item.result_status not in (None, 'completed')) else 'done'
                item.finished_at = time.time()
                # Clear live-progress fields — done items don't need them.
                item.current_track = None
                item.progress_total = 0
                item.progress_processed = 0
                # terminal: drops the row, so the table only ever holds the backlog
                self._persist(item)

            logger.info(
                f"[Queue] Finished '{item.album_title}' — status={item.status}, "
                f"moved={item.moved}, skipped={item.skipped}, failed={item.failed}"
            )
        logger.info("[Queue] Worker thread exiting")

    # Called by the runner (or test) to push live progress onto the
    # currently-running item. Safe to call from worker thread inside
    # the mover's on_progress callback.
    def update_active_progress(self, *, queue_id: str, **fields) -> None:
        with self._cond:
            for item in self._items:
                if item.queue_id == queue_id and item.status == 'running':
                    if 'current_track' in fields:
                        item.current_track = fields['current_track']
                    if 'total' in fields:
                        item.progress_total = int(fields['total'])
                    if 'processed' in fields:
                        item.progress_processed = int(fields['processed'])
                    if 'moved' in fields:
                        item.moved = int(fields['moved'])
                    if 'skipped' in fields:
                        item.skipped = int(fields['skipped'])
                    if 'failed' in fields:
                        item.failed = int(fields['failed'])
                    return


# Module-level singleton accessor ---------------------------------------------

_singleton: Optional[ReorganizeQueue] = None
_singleton_lock = threading.Lock()


def _acting_as_user() -> bool:
    try:
        from core.library2 import locks
        return locks.acting_as_user()
    except Exception:  # noqa: BLE001
        return False


def _album_locked(album_id: Any, *, record: bool = False) -> bool:
    """Whether the album's files are locked against a job (#2046).
    ``record`` notes the attempt for the album's page."""
    try:
        from core.library2 import locks
        if record:
            with locks.automation():
                return locks.blocks('album', int(album_id), 'files', 'Reorganize')
        return locks.is_locked('album', int(album_id), 'files')
    except Exception:  # noqa: BLE001 - a legacy id, no library: nothing is locked
        return False


def _covers(queued_library, library) -> bool:
    """Does a queued item already do this library's run? One queued for every
    library (None) covers each of them."""
    return queued_library is None or queued_library == library


def _covers_tracks(queued_tracks, tracks) -> bool:
    """Does a queued item already move these tracks? A whole-album item
    (None) moves every one; a track item only its own."""
    if queued_tracks is None:
        return True
    return tracks is not None and set(tracks) <= set(queued_tracks)


def _library_for_new_item():
    """The library an album queued right now is reorganized in (#1199).

    The caller's selected library when libraries are separated at all; None
    otherwise, and for "all libraries" -- then the runner walks each library
    that holds files of the album, each inside its own folder."""
    try:
        from core.library_scope import any_own_library_exists, current_library_scope
        if not any_own_library_exists():
            return None
        return current_library_scope()
    except Exception:  # noqa: BLE001 - unscoped is the pre-#1199 behaviour
        return None


class _DatabaseQueueStore:
    """Durable backing store on the music database.

    Thin on purpose: the four statements live on MusicDatabase next to every
    other query, and this only adapts them to the shape the queue wants.
    """

    def __init__(self, get_db: Optional[Callable[[], Any]] = None):
        self._get_db = get_db

    def _db(self):
        if self._get_db is not None:
            return self._get_db()
        from database.music_database import get_database
        return get_database()

    def save(self, snapshot: dict) -> None:
        self._db().reorganize_queue_save(snapshot)

    def delete(self, queue_id: str) -> None:
        self._db().reorganize_queue_delete(queue_id)

    def delete_queued(self) -> int:
        return self._db().reorganize_queue_delete_queued()

    def load_pending(self) -> List[dict]:
        return self._db().reorganize_queue_load_pending()


def get_queue() -> ReorganizeQueue:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            # Production gets the durable store AND picks up whatever the last
            # process died holding. restore() runs inside the lock so a second
            # caller cannot see a half-restored queue.
            _singleton = ReorganizeQueue(store=_DatabaseQueueStore())
            try:
                # a backlog from before the Library v2 upgrade names legacy
                # albums; it waits for the import that carries it over
                from core.library2.migration_gate import defer_or_call
                from database.music_database import get_database
                defer_or_call(_singleton.restore, get_database(), "reorganize backlog")
            except Exception as e:
                logger.error(f"[Queue] Restore failed, starting empty: {e}")
        return _singleton


def has_work() -> bool:
    """an album is being organized or waits for it. Never makes the queue."""
    queue = _singleton
    if queue is None:
        return False
    totals = queue.snapshot()['totals']
    return bool(totals['running'] or totals['queued'])


def reset_queue_for_tests() -> None:
    """Test-only: drop the singleton so the next get_queue() returns
    a fresh instance. Production code never calls this.

    The persisted backlog goes with it. Dropping only the singleton stopped
    being enough once the queue became durable (#1235): the next get_queue()
    calls restore(), which reads `reorganize_queue` straight back out of the
    database a previous test shared, and those rows then blocked the enqueue
    the next test was measuring.
    """
    global _singleton
    with _singleton_lock:
        if _singleton is not None:
            _singleton.stop()
        _singleton = None
    try:
        _DatabaseQueueStore().delete_queued()
    except Exception as e:  # noqa: BLE001 - a test db without the table is fine
        logger.debug(f"[Queue] test reset could not clear the backlog: {e}")
