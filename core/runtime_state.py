"""Shared runtime state and tiny helpers for the app."""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import MutableSet
from functools import wraps
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

matched_context_lock = threading.Lock()
matched_downloads_context: Dict[str, Dict[str, Any]] = {}
tasks_lock = threading.Lock()
download_tasks: Dict[str, Dict[str, Any]] = {}
class _BatchRegistry(dict):
    """``download_batches``, which decides a new batch's library on arrival.

    Where a download lands is decided while a request -- and an admin's pick --
    still exists (#1199), and every creator is meant to stamp it. There are a
    dozen creators, and upstream adds more every release; one that forgets
    would send an admin's grab for someone else's library into the shared one.
    So a batch registered without a decision gets one here, the same one
    ``core.library_scope.owner_for_new_file`` would give for its profile.
    """

    def __setitem__(self, key, value):
        if isinstance(value, dict):
            try:
                from core.library_scope import stamp_batch_owner
                stamp_batch_owner(value)
            except Exception:  # noqa: BLE001, S110 - undecided still resolves by profile
                pass
        super().__setitem__(key, value)


class _BoundedIdSet(MutableSet):
    """Thread-safe set with a FIFO cap so long-running processes don't grow
    ``processed_download_ids`` without bound."""

    def __init__(self, maxsize: int) -> None:
        self._maxsize = max(1, int(maxsize))
        self._items: "OrderedDict[Any, None]" = OrderedDict()
        self._lock = threading.Lock()

    def __contains__(self, value: object) -> bool:
        with self._lock:
            return value in self._items

    def __iter__(self):
        with self._lock:
            return iter(list(self._items))

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def add(self, value: Any) -> None:
        with self._lock:
            if value in self._items:
                self._items.move_to_end(value)
                return
            self._items[value] = None
            while len(self._items) > self._maxsize:
                self._items.popitem(last=False)

    def update(self, values) -> None:
        for value in values:
            self.add(value)

    def discard(self, value: Any) -> None:
        with self._lock:
            self._items.pop(value, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    @classmethod
    def _from_iterable(cls, it):
        return set(it)


MAX_PROCESSED_DOWNLOAD_IDS = 10_000

download_batches: Dict[str, Dict[str, Any]] = _BatchRegistry()
batch_locks: Dict[str, threading.Lock] = {}
processed_download_ids: MutableSet = _BoundedIdSet(MAX_PROCESSED_DOWNLOAD_IDS)
post_process_locks: Dict[str, threading.Lock] = {}
post_process_locks_lock = threading.Lock()

# wishlist auto-processing flag pair. shared mutable state: the wishlist
# routes, the stall checker, the downloads pipeline reset callback and the
# post-process path all read/write it, so it lives here rather than as a
# web_server module global.
wishlist_auto_processing = False
wishlist_auto_processing_timestamp = 0.0

activity_feed = []
activity_feed_lock = threading.Lock()
_activity_toast_emitter = None


def caller_must_hold_tasks_lock(func):
    """Best-effort guard for helpers that mutate download_tasks in place."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not tasks_lock.locked():
            raise RuntimeError(f"{func.__name__}() requires tasks_lock to be held by the caller")
        return func(*args, **kwargs)

    return wrapper


def set_activity_toast_emitter(emitter) -> None:
    """Set the WebSocket-style emitter used by add_activity_item."""
    global _activity_toast_emitter
    _activity_toast_emitter = emitter


def _acting_profile_id():
    """the profile a web request acts as, or None for background work. the
    feed shows a member only what their own requests did; the rest is the
    install's, the admin's to see."""
    try:
        from flask import g, has_request_context
        if not has_request_context():
            return None
        pid = getattr(g, "profile_id", None)
        return int(pid) if pid is not None else None
    except Exception:  # noqa: BLE001 - no profile is the safe answer
        return None


def activity_visible_to(items, profile_id, is_admin):
    """the activity items this viewer may see: an admin, all of them; anyone
    else, the ones their own requests made."""
    if is_admin:
        return list(items)
    if profile_id is None:
        return []
    try:
        me = int(profile_id)
    except (TypeError, ValueError):
        return []
    return [a for a in items if a.get("profile_id") == me]


def add_activity_item(icon, title, subtitle, time_ago="Now", show_toast=True):
    """Append an activity item and emit a toast if an emitter is configured."""
    activity_item = {
        "icon": icon,
        "title": title,
        "subtitle": subtitle,
        "time": time_ago,
        "timestamp": time.time(),
        "show_toast": show_toast,
        "profile_id": _acting_profile_id(),
    }
    with activity_feed_lock:
        activity_feed.append(activity_item)
        if len(activity_feed) > 20:
            activity_feed.pop(0)

    if show_toast and _activity_toast_emitter is not None:
        try:
            _activity_toast_emitter("dashboard:toast", activity_item)
        except Exception as e:
            logger.debug("emit activity toast failed: %s", e)

    return activity_item


def claim_for_post_processing(task_id: str) -> bool:
    """Atomically claim a download task for post-processing.

    The browser-poll status endpoint AND the background download monitor both
    watch the same slskd/streaming transfers and each tries to post-process a
    completed file. Without a single claim, BOTH run the verification pipeline
    on the same download — double imports, and a nasty race where one path
    quarantines + requeues the next-best candidate (clearing the source identity
    and resetting status to ``searching``) while the other, mid-flight, then
    reports a bogus "missing file or source information" failure that clobbers
    the in-flight retry.

    The claim is the ``downloading``/``queued`` -> ``post_processing`` status
    transition, done under ``tasks_lock``. Exactly one caller wins:

    - Returns ``True`` (and flips the status) for the caller that claimed it.
    - Returns ``False`` if the task is gone, already ``post_processing`` (owned
      by the other path), requeued (``searching``), or terminal — the caller
      must then NOT process the file.

    Acquires ``tasks_lock`` itself, so callers must NOT already hold it.
    """
    with tasks_lock:
        task = download_tasks.get(task_id)
        if not task:
            return False
        if task.get("status") in ("downloading", "queued"):
            task["status"] = "post_processing"
            task["status_change_time"] = time.time()
            return True
        return False


@caller_must_hold_tasks_lock
def mark_task_completed(task_id: str, track_info: Optional[Dict[str, Any]] = None) -> bool:
    """Mark a download task as completed.

    Callers must already hold `tasks_lock`.
    """
    task = download_tasks.get(task_id)
    if not task:
        return False

    task["status"] = "completed"
    task["stream_processed"] = True
    task["status_change_time"] = time.time()
    if track_info is not None:
        task["track_info"] = track_info
    return True
