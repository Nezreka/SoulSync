"""The games being played when SoulSync stops or restarts.

Their hosts end with the server: a docker update, Ctrl+C or a dev reload took
everybody back to where they had last left the game. Now each one keeps its
place first (core/games/sessions.py, keep_places), and its player's screen
offers to go on from there once the server is back.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
from pathlib import Path

from utils.logging_config import get_logger

logger = get_logger("restart_games")

# the file dev.py and this server talk through, on Windows only: a restart ends
# the server's whole process tree there, with no signal before it
NOTE_ENV = "SOULSYNC_DEV_RESTART_NOTE"
LISTENING, RESTART, READY = "listening", "restart", "ready"
POLL_S = 0.25


def keep() -> int:
    """every running game's place kept: how many. nothing to do, and nothing
    loaded, when the games side was never used"""
    games = sys.modules.get("core.games.sessions")
    if games is None:
        return 0
    try:
        return games.keep_places()
    except Exception as exc:  # noqa: BLE001 - the server still stops
        logger.error("the running games' places weren't kept: %s", exc)
        return 0


def keep_on(signum: int) -> None:
    """keep the places the moment this signal comes, next to what it does already"""
    leave = signal.getsignal(signum)

    def stopping(number, frame):
        threading.Thread(target=keep, name="games-keep").start()
        leave(number, frame)

    signal.signal(signum, stopping)


def listen() -> threading.Thread | None:
    """wait for dev.py to say it's about to restart us, keep the games' places,
    and tell it to go ahead"""
    path = os.environ.get(NOTE_ENV)
    if not path:
        return None
    note = Path(path)
    if not _write(note, LISTENING):
        return None
    thread = threading.Thread(target=_wait_for_restart, args=(note,), name="dev-restart", daemon=True)
    thread.start()
    return thread


def _wait_for_restart(note: Path) -> None:
    while _read(note) != RESTART:
        time.sleep(POLL_S)
    keep()
    _write(note, READY)


def _read(note: Path) -> str:
    try:
        return note.read_text(encoding="utf-8")
    except OSError:
        return ""


def _write(note: Path, text: str) -> bool:
    try:
        note.write_text(text, encoding="utf-8")
        return True
    except OSError as exc:
        logger.warning("couldn't write %s: a dev restart ends running games: %s", note, exc)
        return False
