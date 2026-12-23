"""where an analysis process keeps the machine code numba made for it, so the
next one starts in seconds instead of compiling for half a minute.

one folder per process at a time. numba saves a compiled function as two files
that belong together, and two processes filling one folder can each win one
of them. nothing notices: every process after that loads the pair, jumps to
the wrong place and dies with an access violation, for good.

so a folder is taken with a lock, which the system lets go of when the server
that holds it is gone. a process that crashed on a folder leaves it empty
(``forget``): whatever was wrong in there isn't loaded twice.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("analysis.kernel_cache")

# more analysis processes than this at once share nothing: the next one gets
# a folder that's thrown away after
FOLDERS = 8


def _base() -> str:
    """numba's own default is beside librosa's files, which a container can't write"""
    return os.environ.get("NUMBA_CACHE_DIR") or os.path.join(tempfile.gettempdir(), "soulsync-numba-cache")


def _lock(path: str) -> Optional[Any]:
    """the open file while it's ours, None when somebody has it"""
    f = open(path, "ab")  # noqa: SIM115 - the lock lasts as long as it's open
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


class Folder:
    """one process's folder, until ``release``"""

    def __init__(self, path: str, lock: Optional[Any]):
        self.path = path
        self._lock = lock
        self._thrown_away = lock is None

    def forget(self) -> None:
        """what's in it can't be trusted: the next process compiles again"""
        shutil.rmtree(self.path, ignore_errors=True)

    def release(self) -> None:
        if self._thrown_away:
            self.forget()
        lock, self._lock = self._lock, None
        if lock is not None:
            lock.close()


def claim() -> Folder:
    """a folder no other running process has, a warm one when there is one"""
    base = _base()
    try:
        os.makedirs(base, exist_ok=True)
        for n in range(1, FOLDERS + 1):
            lock = _lock(os.path.join(base, f"{n}.lock"))
            if lock is not None:
                path = os.path.join(base, str(n))
                os.makedirs(path, exist_ok=True)
                return Folder(path, lock)
    except OSError as exc:
        logger.debug("no kernel cache in %s: %s", base, exc)
    return Folder(tempfile.mkdtemp(prefix="soulsync-numba-"), None)
