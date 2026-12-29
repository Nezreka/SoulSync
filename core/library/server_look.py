"""Navidrome gets to see new tags before a file moves, and a move before new tags (#2978).

Navidrome keeps a song's plays, stars, ratings and playlist places with its own
entry of the file. Between two of its scans it can follow one change: new tags
at the same place, or a new place with the same tags. When both changed since
it last looked, it takes the file for a new song, and all of that stays behind
on the old, missing one.

SoulSync does both: a job writes tags, then Organize moves the files. So the
second change waits until Navidrome has looked at the first one. Only for files
that changed since its last look, and only while Navidrome is the active server
and answers. When it can't be asked, or takes too long, the work goes on the
way it always did.

What changed is only remembered in memory, a folder at a time. After a start
nobody knows what was tagged before it, so then the file's own date decides:
one that is much older than Navidrome's last scan has been seen.
"""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.library.own_writes import key
from utils.logging_config import get_logger

logger = get_logger("library.server_look")

#: seconds a look may take. somebody waiting for an answer in the browser gets it sooner
PATIENCE = 15 * 60.0
PATIENCE_IN_A_REQUEST = 45.0
#: a look that couldn't be had is not asked for again before this many seconds
REST = 30 * 60.0
#: seconds between two questions
POLL = 2.0
#: so many answers in a row that can't be read, and it counts as gone
UNREADABLE = 5
#: a change this much older than the end of the last scan has been seen. hours,
#: because two clocks may not agree and a scan can take a while
LONG_AGO = 2 * 3600.0
#: folders remembered per kind of change
MAX_FOLDERS = 20_000

NEW_TAGS = "Waiting for Navidrome to read the new tags"
NEW_PLACE = "Waiting for Navidrome to find the files at their new place"


def _navidrome() -> Any:
    """Navidrome's client while it is the active server, else None. says
    nothing about whether it answers"""
    from core.library.playlist_membership import _active_server_and_client
    try:
        server, client = _active_server_and_client()
    except Exception as exc:  # noqa: BLE001 - no server is no reason to fail
        logger.debug("no media server to ask: %s", exc)
        return None
    return client if server == "navidrome" else None


def in_a_request() -> bool:
    """somebody waits for the answer in their browser"""
    try:
        from flask import has_request_context
        return bool(has_request_context())
    except ImportError:
        return False


def _patience_ends(clock: Callable[[], float]) -> float:
    """in a request there's one patience for all of it, however many files it is about"""
    if not in_a_request():
        return clock() + PATIENCE
    from flask import g
    if "server_look_ends" not in g:
        g.server_look_ends = clock() + PATIENCE_IN_A_REQUEST
    return g.server_look_ends


def files_under(folder: Any) -> List[str]:
    """every file in an album folder, for a move that takes the folder whole"""
    return [os.path.join(base, name) for base, _dirs, names in os.walk(folder) for name in names]


def _folder(path: Any) -> str:
    return key(os.path.dirname(os.fspath(path))) if path else ""


class ServerLook:
    """What changed since Navidrome last looked, and the wait for its next look."""

    def __init__(self, server: Callable[[], Any] = _navidrome,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Any] = time.sleep):
        self._server = server
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        # one thread waits for a look at a time, the others for that thread
        self._turn = threading.Lock()
        self._tagged: Dict[str, float] = {}
        self._moved: Dict[str, float] = {}
        # folders tagged before this are not in the list (the time before the
        # start, or more than it holds). None once Navidrome has looked
        self._unlisted: Optional[float] = clock()
        self._rest_until = 0.0
        # the scan somebody asked for: when, what the server said before, seen running
        self._asked: Optional[Dict[str, Any]] = None

    # ── what changed ───────────────────────────────────────────────────

    def tagged(self, path: Any) -> None:
        """SoulSync wrote tags into ``path``"""
        if path and self._server() is not None:
            with self._lock:
                self._tagged[_folder(path)] = self._clock()
                if len(self._tagged) > MAX_FOLDERS:
                    self._tagged.clear()
                    self._unlisted = self._clock()

    def moved(self, path: Any) -> None:
        """SoulSync moved a file, and it is at ``path`` now"""
        if path and self._server() is not None:
            with self._lock:
                self._moved[_folder(path)] = self._clock()
                if len(self._moved) > MAX_FOLDERS:
                    for old in sorted(self._moved, key=self._moved.get)[:MAX_FOLDERS // 4]:
                        del self._moved[old]

    def _saw(self, everything_until: float) -> None:
        with self._lock:
            for changes in (self._tagged, self._moved):
                for folder in [f for f, at in changes.items() if at <= everything_until]:
                    del changes[folder]
            if self._unlisted is not None and self._unlisted <= everything_until:
                self._unlisted = None

    def _unseen(self, changes: Dict[str, float], paths: List[str]) -> List[float]:
        """how many seconds ago the changes were that Navidrome may not know"""
        folders = {_folder(p) for p in paths}
        with self._lock:
            now = self._clock()
            ages = [now - changes[f] for f in folders if f in changes]
            unlisted = self._unlisted is not None and changes is self._tagged
        if ages or not unlisted:
            return ages
        for path in paths:
            try:
                ages.append(time.time() - os.path.getmtime(path))
            except OSError:
                continue
        return ages

    # ── the wait ───────────────────────────────────────────────────────

    def before_move(self, paths: Iterable[Any], *, say: Optional[Callable[[str], Any]] = None,
                    stop: Optional[Callable[[], Any]] = None) -> Optional[bool]:
        """call it before the files at ``paths`` move. None: nothing to wait
        for. True: it waited, and Navidrome knows their tags now. False: it
        waited, and Navidrome doesn't yet. after a wait, plan the move again"""
        return self._before(self._tagged, paths, NEW_TAGS, say, stop)

    def before_tags(self, paths: Iterable[Any], *, say: Optional[Callable[[str], Any]] = None,
                    stop: Optional[Callable[[], Any]] = None) -> Optional[bool]:
        """call it before new tags go into ``paths``. answers like before_move"""
        return self._before(self._moved, paths, NEW_PLACE, say, stop)

    def _before(self, changes, paths, words, say, stop) -> Optional[bool]:
        files = [os.fspath(p) for p in paths if p]
        ages = self._unseen(changes, files)
        client = self._server() if ages else None
        if client is None or self._clock() < self._rest_until or not client.is_connected():
            return None
        if self._nothing_to_lose(client, ages):
            return None
        until = _patience_ends(self._clock)
        if not self._over(until, stop):
            logger.info("%s: %s", words, os.path.dirname(files[0]))
            if say:
                say(words)
        while ages:
            if self._over(until, stop) or self._clock() < self._rest_until:
                return False
            if not self._turn.acquire(timeout=0.5):
                continue
            try:
                # whoever had the turn may have waited for these files too
                ages = self._unseen(changes, files)
                if ages and not self._look(client, until, stop):
                    return False
            finally:
                self._turn.release()
            ages = self._unseen(changes, files)
        return True

    def _over(self, until: float, stop) -> bool:
        return self._clock() >= until or bool(stop and stop())

    @staticmethod
    def _nothing_to_lose(client: Any, ages: List[float]) -> bool:
        """its last scan ended long after these changes, whoever asked for it. or it
        never finished one, or it doesn't say when: only Navidrome does, and other
        servers that speak its language have rules of their own for moved files"""
        state = client.get_scan_state()
        if state is None:
            return False        # it may answer in a moment
        try:
            ended = datetime.fromisoformat(str(state.get("last_scan")))
        except ValueError:
            return True
        if ended.year < 2000:
            return True         # Go's empty time
        if ended.tzinfo is None:
            ended = ended.replace(tzinfo=timezone.utc)
        since = time.time() - ended.timestamp()
        return all(age - since > LONG_AGO for age in ages)

    def _look(self, client: Any, until: float, stop) -> bool:
        """ask for a scan and wait until it's over. a scan that already runs
        may be past these files, so then the next one is asked for. when the
        time is up the scan goes on, and the next caller waits for the same"""
        from core.web_scan_manager import WebScanManager
        unreadable = 0
        while True:
            now = self._clock()
            state = client.get_scan_state()
            asked = self._asked
            if state is None:
                unreadable += 1
                if unreadable >= UNREADABLE:
                    return self._no_look("it doesn't answer")
            elif asked is None:
                unreadable = 0
                if not state.get("scanning"):
                    # whatever starts from here on reads the files as they are now
                    if not client.trigger_library_scan():
                        return self._no_look("it didn't start a scan, that takes an admin account")
                    self._asked = {"at": now, "before": state, "running": False}
            else:
                unreadable = 0
                if WebScanManager.scan_finished(asked["before"], state, asked["running"]):
                    self._asked = None
                    self._saw(asked["at"])
                    return True
                asked["running"] = asked["running"] or bool(state.get("scanning"))
            if self._over(until, stop):
                if in_a_request() or (stop and stop()):
                    return False
                return self._no_look("its scan takes too long")
            self._sleep(POLL)

    def _no_look(self, why: str) -> bool:
        self._asked = None
        self._rest_until = self._clock() + REST
        logger.warning("Navidrome couldn't look at changed files: %s. For the next %d minutes files"
                       " move without it, and a song whose tags changed too can lose its plays there",
                       why, REST // 60)
        return False


_look = ServerLook()


def _quietly(call: Callable[..., Any], *args: Any, **how: Any) -> Any:
    """no move and no tag write fails because of the look"""
    try:
        return call(*args, **how)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Navidrome wasn't asked to look at changed files: %s", exc)
        return None


def tagged(path: Any) -> None:
    _quietly(_look.tagged, path)
    from core.library import after_moves
    after_moves.tagged(path)


def moved(path: Any, src: Any = None) -> None:
    """``src`` is where the file was: with it the media server, whichever it is,
    is asked to scan once the moves are over. Whoever asks for a scan of their
    own leaves it out"""
    _quietly(_look.moved, path)
    if src:
        from core.library import after_moves
        after_moves.moved(src, path)


def before_move(paths: Iterable[Any], **how: Any) -> Optional[bool]:
    return _quietly(_look.before_move, paths, **how)


def before_tags(paths: Iterable[Any], **how: Any) -> Optional[bool]:
    return _quietly(_look.before_tags, paths, **how)


def reset_for_tests(**parts: Any) -> ServerLook:
    global _look
    _look = ServerLook(**parts)
    return _look


__all__ = ["NEW_PLACE", "NEW_TAGS", "ServerLook", "before_move", "before_tags", "files_under",
           "in_a_request", "moved", "reset_for_tests", "tagged"]
