"""a server somebody else's program started ends with that program.

the desktop app starts this server and holds its stdin open without ever
writing to it. stdin ends when the app asks the server to stop, and also when
the app was killed or crashed: windows has no signal for either, and without
this the server would stay behind with the database open.
"""

from __future__ import annotations

import _thread
import os
import signal
import sys
import threading
from typing import Any, Callable, Mapping, Optional

from utils.logging_config import get_logger

logger = get_logger("stop_with_parent")

ASKED = "SOULSYNC_STOP_WITH_PARENT"
#: a thread that hangs can't keep the server here longer than this
PATIENCE = 18.0


def _interrupt() -> None:
    # the main thread runs the same way out as for ctrl+c
    _thread.interrupt_main(signal.SIGINT)


def _wait(stdin: Any, stop: Callable[[], Any], gone: Callable[[int], Any], patience: float) -> None:
    try:
        while stdin.read(4096):
            pass
    except (OSError, ValueError) as exc:   # closed under us: the same answer
        logger.debug("stdin can't be read any more: %s", exc)
    logger.info("the program that started this server is done with it, stopping")
    late = threading.Timer(patience, gone, args=(0,))
    late.daemon = True
    late.start()
    stop()


def watch(env: Optional[Mapping[str, str]] = None, *, stdin: Any = None,
          stop: Callable[[], Any] = _interrupt, gone: Callable[[int], Any] = os._exit,
          patience: float = PATIENCE) -> Optional[threading.Thread]:
    """starts watching when it was asked for, else nothing"""
    if (os.environ if env is None else env).get(ASKED) != "1":
        return None
    source = stdin if stdin is not None else getattr(sys.stdin, "buffer", None)
    if source is None:
        logger.warning("%s is set, but there is no stdin to watch", ASKED)
        return None
    thread = threading.Thread(target=_wait, args=(source, stop, gone, patience),
                              name="stop-with-parent", daemon=True)
    thread.start()
    return thread


__all__ = ["ASKED", "PATIENCE", "watch"]
