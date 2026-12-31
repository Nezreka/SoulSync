"""picks messages up, by asking the node: there's no line held open anywhere.

every 15 seconds while somebody of that profile has SoulSync in front of them,
once a minute otherwise. one thread for everybody here, and none at all while
nobody has messages switched on.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from core.social import messages as M
from core.social import metasync_social as MS
from utils.logging_config import get_logger

logger = get_logger("social.messages")

ACTIVE_EVERY = 15.0
IDLE_EVERY = 60.0
# a page or an app that asked in this time is in front of somebody
ACTIVE_FOR = 90.0
# metasync lets one server ask 60 times a minute, for all its profiles together
ASKS_A_MINUTE = 40
SLOWEST = 300.0
# a metasync from before messages, or one that hasn't got the key yet
TELL_AGAIN = 900.0


class Worker:
    def __init__(self, player_db: Callable[[], Any], music_db: Callable[[], Any], config: Any,
                 allowed: Optional[Callable[[Any, int], bool]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self._player_db, self._music_db, self._config = player_db, music_db, config
        self._allowed, self._clock = allowed or _allowed, clock
        self._wake = threading.Event()
        self._guard = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._seen: Dict[int, float] = {}
        self._due: Dict[int, float] = {}
        self._fails: Dict[int, int] = {}
        self._soon: set = set()
        self._told_at: Dict[int, float] = {}

    def start(self) -> None:
        """nothing happens when it runs already, or when nobody has messages on"""
        with self._guard:
            if self._thread is not None and self._thread.is_alive():
                self._wake.set()
                return
            self._thread = threading.Thread(target=self._loop, name="social-messages", daemon=True)
            self._thread.start()

    def seen(self, profile_id: int) -> None:
        """this profile has a page or an app open right now"""
        pid, now = int(profile_id), self._clock()
        with self._guard:
            fresh = now - self._seen.get(pid, float("-inf")) > ACTIVE_FOR
            self._seen[pid] = now
            if fresh:       # just opened: what's there is wanted now
                self._due[pid] = min(self._due.get(pid, now), now)
        if fresh:
            self._wake.set()

    def soon(self, profile_id: int) -> None:
        """something to hand over: a message that waited, or that one was read"""
        with self._guard:
            self._soon.add(int(profile_id))
        self._wake.set()

    def _loop(self) -> None:
        while True:
            self._wake.clear()
            wait: Optional[float] = IDLE_EVERY
            try:
                wait = self.tick()
            except Exception:  # noqa: BLE001 - one bad pass is no reason to stop picking up
                logger.exception("a pass over the messages failed")
            if wait is None:
                with self._guard:
                    if not self._wake.is_set():
                        self._thread = None
                        return
                continue
            self._wake.wait(max(1.0, wait))

    def tick(self) -> Optional[float]:
        """everything that's due. how long until something is again, None when nobody has messages on"""
        db = self._player_db()
        rows = [r for r in db.list_enabled_social_profiles() if r["messages_on"]]
        if not rows or not MS.CAT.configured(self._config):
            return None if not rows else SLOWEST
        with self._guard:
            soon, self._soon = self._soon, set()
        active = sum(1 for r in rows if self._active(int(r["profile_id"])))
        every = max(ACTIVE_EVERY, active * 60.0 / ASKS_A_MINUTE)
        nexts = []
        for row in rows:
            pid = int(row["profile_id"])
            if not self._allowed(self._music_db(), pid):
                continue
            if self._clock() >= self._due.get(pid, 0.0):
                trouble = self._pass(db, row)
                self._fails[pid] = self._fails.get(pid, 0) + 1 if trouble else 0
                pause = every if self._active(pid) else IDLE_EVERY
                if trouble:
                    pause = SLOWEST if trouble == "no_social" else min(max(pause, 30.0) * 2 ** (self._fails[pid] - 1), SLOWEST)
                with self._guard:
                    self._due[pid] = self._clock() + pause
            elif pid in soon:
                M.flush(db, self._config, pid)
                M.tell(db, self._config, pid)
            nexts.append(self._due.get(pid, 0.0) - self._clock())
        return min(nexts, default=IDLE_EVERY)

    def _active(self, pid: int) -> bool:
        return self._clock() - self._seen.get(pid, float("-inf")) <= ACTIVE_FOR

    def _pass(self, db: Any, row: Dict[str, Any]) -> Optional[str]:
        pid = int(row["profile_id"])
        if M.state(row, self._config) == "waits":
            return self._say_again(db, pid)
        new, trouble = M.pick_up(db, self._config, pid)
        if new:
            logger.info("%s new message%s for profile %s", new, "" if new == 1 else "s", pid)
        # after a new portal key metasync doesn't know the profile under it: it's taken back
        if trouble == "not_found":
            return self._say_again(db, pid) or trouble
        return trouble or M.flush(db, self._config, pid) or M.tell(db, self._config, pid)

    def _say_again(self, db: Any, pid: int) -> Optional[str]:
        """metasync doesn't have this profile's key. the whole profile goes over again"""
        if self._clock() - self._told_at.get(pid, float("-inf")) < TELL_AGAIN:
            return "waits"
        self._told_at[pid] = self._clock()
        said = MS.sync_profile(db, self._music_db(), self._config, pid)
        return None if said.get("ok") and not said.get("messages_wait") else str(said.get("code") or "waits")


def _allowed(music_db: Any, profile_id: int) -> bool:
    from core.social.access import allowed
    return allowed(music_db, profile_id)


_worker: Optional[Worker] = None
_worker_lock = threading.Lock()


def begin(player_db: Callable[[], Any], music_db: Callable[[], Any], config: Any) -> None:
    """at the server's start. the thread only stays when somebody has messages on"""
    global _worker
    with _worker_lock:
        if _worker is None:
            _worker = Worker(player_db, music_db, config)
    _worker.start()


def on(profile_id: int) -> None:
    """messages were switched on"""
    if _worker is not None:
        _worker.seen(profile_id)
        _worker.start()


def seen(profile_id: int) -> None:
    if _worker is not None:
        _worker.seen(profile_id)


def soon(profile_id: int) -> None:
    if _worker is not None:
        _worker.soon(profile_id)
        _worker.start()


__all__ = ["ACTIVE_EVERY", "IDLE_EVERY", "Worker", "begin", "on", "seen", "soon"]
