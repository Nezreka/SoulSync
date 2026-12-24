"""The games being played when SoulSync stops or restarts.

Their hosts end with the server: a docker update, Ctrl+C, a dev reload, its
window closed or the PC shut down took everybody back to where they had last
left the game. Now each one keeps its place first (core/games/sessions.py,
keep_places), and its player's screen offers to go on from there once the
server is back.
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
# the window the server hears a shutdown through; nobody sees it
WINDOW = "SoulSync server"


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
    and tell it to go ahead. and for Windows to say it's about to end us"""
    if os.name == "nt":
        threading.Thread(target=_hear_windows, name="games-windows", daemon=True).start()
    path = os.environ.get(NOTE_ENV)
    if not path:
        return None
    note = Path(path)
    if not _write(note, LISTENING):
        return None
    thread = threading.Thread(target=_wait_for_restart, args=(note,), name="dev-restart", daemon=True)
    thread.start()
    return thread


def _hear_windows() -> None:
    """a server whose window is closed gets no signal, and neither does one
    whose PC shuts down: Windows says so in its own ways, waits about 5 s, and
    ends it"""
    import ctypes
    from ctypes import wintypes

    kernel32, user32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
    result = ctypes.c_ssize_t
    window_proc = ctypes.WINFUNCTYPE(result, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.DefWindowProcW.argtypes, user32.DefWindowProcW.restype = window_proc._argtypes_, result
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, window_proc)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    def on_console(event):
        if event == 2:  # CTRL_CLOSE_EVENT, the window it runs in. Ctrl+C is python's own
            keep()
        return False  # and then it ends, as it did

    @window_proc
    def on_message(window, message, really, more):
        if message == 0x0010:  # WM_CLOSE is for windows somebody sees
            return 0
        if message == 0x0016 and really:  # WM_ENDSESSION, and nobody called it off
            keep()
        return user32.DefWindowProcW(window, message, really, more)

    kernel32.SetConsoleCtrlHandler(on_console, True)
    # a PC that shuts down asks one program after the other: this one first,
    # while the games are still there to be kept. and it only asks windows, so
    # there's one nobody sees
    kernel32.SetProcessShutdownParameters(0x300, 0)
    window = user32.CreateWindowExW(0, "STATIC", WINDOW, 0, 0, 0, 0, 0, None, None, None, None)
    user32.SetWindowLongPtrW(window, -4, on_message)
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        user32.DispatchMessageW(ctypes.byref(message))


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
