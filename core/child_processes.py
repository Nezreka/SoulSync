"""Programs the server starts that are no use without it (#2980).

a film's conversion, a cast, a song's analysis: a server that stops ends them.
one that is killed (out of memory, a crash) ends nothing. most notice, their
pipe is gone; but the governor, a cast and a film freeze the ones that can
wait, and a frozen one notices nothing. it stayed for good with its memory, so
the next server was killed sooner and left some more.

each is started with its server's pid in the environment, and what it starts
itself inherits that. ``end_leftovers`` ends those whose server is gone.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, Iterable

from utils.logging_config import get_logger

logger = get_logger("child_processes")

SERVER = "SOULSYNC_SERVER_PID"
_LINUX = sys.platform.startswith("linux")


def env(**more: str) -> Dict[str, str]:
    """the environment to start such a program with"""
    return {**os.environ, **more, SERVER: str(os.getpid())}


def goes_first(pid: int) -> None:
    """linux ends a program when the memory runs out, and picks the biggest:
    the server. background work goes instead, its file is done another time"""
    try:
        with open(f"/proc/{int(pid)}/oom_score_adj", "w", encoding="ascii") as f:
            f.write("1000")
    except OSError:
        pass            # not linux, or it's through already


def _programs() -> Iterable[Any]:
    """everything that runs here. in the tests nothing does (tests/conftest.py):
    a test names the ones it started itself, and nobody else's can be ended"""
    import psutil
    return psutil.process_iter()


def _numbered_here(pid: int) -> bool:
    """a container counts its programs itself. from outside they can be seen,
    but the number of their server is another program's out here"""
    if not _LINUX:
        return True
    return os.readlink(f"/proc/{pid}/ns/pid") == os.readlink("/proc/self/ns/pid")


def _left_behind(process: Any) -> bool:
    """marked, and the server that marked it is gone. nothing else counts"""
    import psutil

    server = process.environ().get(SERVER, "")
    if not server.isdigit() or not _numbered_here(process.pid):
        return False
    try:
        its = psutil.Process(int(server))
        # one that started later only has the number now, this server too
        return its.status() == psutil.STATUS_ZOMBIE or its.create_time() > process.create_time()
    except psutil.NoSuchProcess:
        return True


def end_leftovers() -> int:
    """end what a killed server left running; how many there were. another
    SoulSync's on this computer stay, its server is alive"""
    ended = []
    try:
        import psutil
        for process in _programs():
            try:
                if _left_behind(process):
                    process.kill()      # a frozen one dies of this too
                    ended.append(process.pid)
            except (psutil.Error, OSError):
                continue                # through by now, or somebody else's
    except Exception:  # noqa: BLE001 - the server starts all the same
        logger.debug("couldn't look for left over programs", exc_info=True)
    if ended:
        # a warning: at a start the log isn't set up yet, and less isn't shown
        logger.warning("ended %d program(s) a killed server left running: %s", len(ended), ended)
    return len(ended)
