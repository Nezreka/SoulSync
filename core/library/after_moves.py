"""The media server looks again after SoulSync moved files.

A finished download has the server scan. Moved files didn't: after Organize, a
fixed path or an undo it went on looking for them at their old places until its
next scan of its own. Until then the songs didn't play there, and a playlist
that synced in between was sent without them.

One scan is asked for once nothing has moved for a while, and never while
Organize still has albums to do: a server that scans in the middle can find a
song neither at its old place nor at its new one. Plex and Jellyfin only scan
the folders that changed when they are few (``core.library2.scan_paths``).

Whoever switched the automation "Auto-Scan After Downloads" off scans their
server themselves, and isn't asked for here either. Standalone has no server:
the catalogue follows a move on its own.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any, Iterable, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("library.after_moves")

#: seconds without a move. the scan manager waits another minute after that,
#: and starts it over when more is asked for
QUIET = 20.0
#: with more folders than this the whole library is scanned anyway, whichever
#: the server is (navidrome takes 500 in one go)
_ENOUGH = 1000


def _of_the_server(name: str) -> Any:
    """web_server's own object, None in a script"""
    for module in ("web_server", "__main__"):
        found = getattr(sys.modules.get(module), name, None)
        if found is not None:
            return found
    return None


def _wanted() -> bool:
    from core.settings import config_manager
    if config_manager.get_active_media_server() == "soulsync":
        return False
    engine = _of_the_server("automation_engine")
    return engine is None or engine.is_event_action_enabled("batch_complete", "scan_library")


def _organizing() -> bool:
    from core.reorganize_queue import has_work
    return has_work()


class _Moves:
    """what moved since the last scan was asked for"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._folders: Set[str] = set()
        self._files = 0
        self._last = 0.0
        self._timer: Optional[threading.Timer] = None

    def note(self, src: Any, dst: Any) -> None:
        with self._lock:
            if len(self._folders) < _ENOUGH:
                self._folders.update(os.path.dirname(os.fspath(path)) for path in (src, dst))
            self._files += 1
            self._last = time.monotonic()
            if self._timer is None:
                self._wait(QUIET)

    def _wait(self, seconds: float) -> None:
        self._timer = threading.Timer(seconds, self._quiet)
        self._timer.daemon = True
        self._timer.start()

    def _quiet(self) -> None:
        try:
            organizing = _organizing()
        except Exception as exc:  # noqa: BLE001 - then the time alone decides
            logger.debug("couldn't ask what Organize does: %s", exc)
            organizing = False
        with self._lock:
            left = QUIET - (time.monotonic() - self._last)
            if organizing or left > 0:
                self._wait(QUIET if organizing else left)
                return
            files, folders = self._files, self._folders
            self._files, self._folders, self._timer = 0, set(), None
        try:
            if _wanted():
                _of_the_server("web_scan_manager").request_scan(
                    f"{files} file{'' if files == 1 else 's'} moved", scope="downloads", folders=folders)
        except Exception as exc:  # noqa: BLE001 - the move is done either way
            logger.warning("the media server wasn't asked to scan after a move: %s", exc)


_moves = _Moves()


def moved(src: Any, dst: Any) -> None:
    """SoulSync moved a library file from ``src`` to ``dst``. Never raises."""
    try:
        if src and dst and _of_the_server("web_scan_manager") is not None:
            _moves.note(src, dst)
    except Exception as exc:  # noqa: BLE001
        logger.warning("a move wasn't noted for the media server: %s", exc)


def imported(path: Any, replaced: Iterable[Any] = (), manager: Any = None) -> None:
    """a finished download is at ``path``, in place of the ``replaced`` files:
    the next scan after downloads covers their folders. The catalogue can't say
    this alone: a song that got better keeps its record. Never raises."""
    try:
        manager = manager or _of_the_server("web_scan_manager")
        for name, paths in (("note_written", [path]), ("note_left", replaced)):
            note = getattr(manager, name, None)
            for one in paths if callable(note) else ():
                if one:
                    note(one)
    except Exception as exc:  # noqa: BLE001
        logger.warning("a finished download wasn't noted for the media server: %s", exc)


def tagged(path: Any) -> None:
    """SoulSync wrote new tags into ``path``: its folder goes in with the next
    scan after downloads. Never raises."""
    try:
        note = getattr(_of_the_server("web_scan_manager"), "note_tagged", None)
        if path and callable(note):
            note(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("new tags weren't noted for the media server: %s", exc)


__all__ = ["QUIET", "imported", "moved", "tagged"]
