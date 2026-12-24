"""SoulSync stops or restarts while games are being played: a docker update,
Ctrl+C, a dev reload, its window closed or the PC shut down. The hosts end
with the server, and everybody was back
where they had last left the game. Each game keeps its place first, and its
session says why it's over once the server is back."""

from __future__ import annotations

import atexit
import os
import runpy
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from core import child_processes, restart_games
from core.games import emu_host
from core.games import sessions as sessions_mod
from core.games.emu_host import EmuHostHandle
from core.games.service import GamesLibrary
from core.games.sessions import RESTARTED, GamesSessionManager, ServerStoppingError, keep_places
from tests.games.test_games_session_control import _app
from tests.games.test_games_session_liveness import _in_background, two_games  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def only_these_games(monkeypatch):
    """no manager another test left behind"""
    monkeypatch.setattr(sessions_mod, "_MANAGERS", type(sessions_mod._MANAGERS)())


def _played(library, *games) -> list[str]:
    library.settings.update({"max_concurrent_sessions": len(games)})
    sessions_mod._MANAGERS.add(library.sessions)
    return [library.sessions.start_session(g, host_profile_id=p)["session"]["id"] for p, g in enumerate(games, 1)]


def _next_server(library) -> GamesLibrary:
    return GamesLibrary(library.db.database_path, art_cache_dir=library._art_cache_dir)


def test_a_restart_keeps_everybodys_place(two_games, monkeypatch):  # noqa: F811
    library, alpha, beta = two_games
    first, second = _played(library, alpha, beta)
    hosts = [library.sessions.get_host(s) for s in (first, second)]
    hosts[0].save_file.write_bytes(b"level 7")
    # an app asks what happened the moment its picture goes, this server too
    told, stop = [], EmuHostHandle.stop
    monkeypatch.setattr(EmuHostHandle, "stop", lambda h: (told.append(library.sessions.webrtc_config(h.session_id)), stop(h)))
    assert keep_places() == 2 and library.sessions.hosted_count() == 0
    assert [t["unavailable_reason"] for t in told] == [RESTARTED] * 2 and not any(t["native_host"] for t in told)
    with pytest.raises(ServerStoppingError):  # nothing starts on one that's leaving
        library.sessions.start_session(alpha)

    after = _next_server(library)
    for sessions in (library.sessions, after.sessions):
        for sid in (first, second):
            got = sessions.get_session(sid)
            assert got["state"] == "ended" and got["stopped"] == RESTARTED
            assert sessions.webrtc_config(sid)["unavailable_reason"] == RESTARTED
    for profile, game in ((1, alpha), (2, beta)):
        assert after.sessions.start_session(game, host_profile_id=profile)["resumed_from"] == "instant_resume"


def test_a_start_that_comes_meanwhile_is_told_to_come_back(tmp_path, monkeypatch):
    # the players' screens do that by themselves: the 503 of a server that's starting has it too
    client, lib, games, _ = _app(tmp_path, monkeypatch)
    lib.sessions.stop_starting()
    got = client.post("/api/games/sessions/start", json={"game_id": games["Kirby Super Star (USA)"]})
    assert got.status_code == 503 and got.headers["Retry-After"]
    assert "restarting" in got.get_json()["error"] and "code" not in got.get_json()


def test_a_game_that_is_still_starting_keeps_the_place_it_had(two_games, monkeypatch):  # noqa: F811
    # all it shows yet is its boot screen, and nobody is told that they're playing
    library, alpha, _ = two_games
    (sid,) = _played(library, alpha)
    library.sessions.end_session(sid)
    up, go, go_on = threading.Event(), threading.Event(), GamesSessionManager._go_on
    monkeypatch.setattr(GamesSessionManager, "_go_on", lambda *a, **k: (up.set(), go.wait(10), go_on(*a, **k))[2])
    before = library.saves.list_states(1, alpha)
    start = _in_background(library.sessions.start_session, alpha)
    assert up.wait(10) and keep_places() == 0
    go.set()
    with pytest.raises(ServerStoppingError):
        start.result(10)
    assert before and library.saves.list_states(1, alpha) == before and library.sessions.hosted_count() == 0
    assert _next_server(library).sessions.start_session(alpha)["resumed_from"] == "instant_resume"


def test_a_server_that_was_killed_says_the_same(two_games):  # noqa: F811
    library, alpha, _ = two_games
    [sid] = _played(library, alpha)
    after = _next_server(library)
    assert after.sessions.get_session(sid)["stopped"] == RESTARTED
    assert after.sessions.active_session_count() == 0
    # one that was left as it should be never says that
    sid = after.sessions.start_session(alpha)["session"]["id"]
    after.sessions.end_session(sid)
    got = _next_server(library).sessions
    assert got.get_session(sid)["stopped"] is None
    assert got.webrtc_config(sid)["unavailable_reason"] == "This game has ended."


def test_one_that_hangs_holds_nobody_up(two_games, monkeypatch):  # noqa: F811
    library, alpha, beta = two_games
    first, _second = _played(library, alpha, beta)
    stuck, real = threading.Event(), EmuHostHandle.capture_state_bytes
    monkeypatch.setattr(EmuHostHandle, "capture_state_bytes",
                        lambda h: stuck.wait(20) and b"" if h.session_id == first else real(h))
    began = time.monotonic()
    try:
        assert keep_places(within=1.0) == 1
        assert time.monotonic() - began < 5
        assert [s["kind"] for s in library.saves.list_states(2, beta)] == ["instant_resume"]
    finally:
        stuck.set()


def test_docker_stop_keeps_them_the_moment_it_comes(monkeypatch):
    # the websockets of open pages keep a worker from its own cleanup until it's killed
    monkeypatch.setattr(signal, "SIGQUIT", 3, raising=False)  # windows has none
    stops, did, kept = (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT), [], threading.Semaphore(0)
    handlers = {s: lambda number, _frame: did.append(number) for s in stops}
    monkeypatch.setattr(signal, "getsignal", handlers.get)
    monkeypatch.setattr(signal, "signal", handlers.__setitem__)
    monkeypatch.setattr(restart_games, "keep", kept.release)
    runpy.run_path(str(ROOT / "gunicorn.conf.py"))["post_worker_init"](None)
    assert did == []
    for stop in stops:
        handlers[stop](stop, None)
        assert kept.acquire(timeout=5)
    assert did == list(stops)


def test_an_exiting_python_starts_no_threads(two_games, monkeypatch):  # noqa: F811
    # 3.12 and later, in the cleanup that runs at exit
    library, alpha, beta = two_games
    _played(library, alpha, beta)
    monkeypatch.setattr(threading, "_start_new_thread", _refused, raising=False)
    monkeypatch.setattr(threading, "_start_joinable_thread", _refused, raising=False)  # 3.13
    assert keep_places() == 2


def _refused(*_args, **_how):
    raise RuntimeError("can't create new thread at interpreter shutdown")


def test_nothing_is_loaded_for_somebody_who_never_plays(monkeypatch):
    monkeypatch.delitem(sys.modules, "core.games.sessions")
    assert restart_games.keep() == 0 and "core.games.sessions" not in sys.modules


def test_dev_py_asks_before_it_ends_the_server(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    with monkeypatch.context() as m:
        m.setattr(signal, "signal", lambda *_: None)  # the launcher's own, for its own process
        m.setattr(atexit, "register", lambda *_: None)
        import dev

    note = tmp_path / "dev-restart.note"
    monkeypatch.setattr(dev, "RESTART_NOTE", note)
    monkeypatch.setattr(restart_games, "POLL_S", 0.01)
    kept = []
    monkeypatch.setattr(restart_games, "keep", lambda: (time.sleep(0.3), kept.append(1)))

    class Backend:
        ended = None

        def poll(self):
            return self.ended

    def asked() -> float:
        began = time.monotonic()
        dev.put_games_away(Backend())
        return time.monotonic() - began

    # one that's still starting, or an older one, isn't waited for
    assert asked() < 0.2 and not kept
    monkeypatch.setenv(restart_games.NOTE_ENV, str(note))
    listening = restart_games.listen()
    assert 0.3 <= asked() < 5 and kept == [1]
    listening.join(5)
    assert not listening.is_alive() and note.read_text() == "ready"
    # nor one that went away, or never answers
    note.write_text("listening")
    Backend.ended = 1
    assert asked() < 0.5
    note.write_text("listening")
    Backend.ended = None
    monkeypatch.setattr(dev, "GAMES_GRACE_SECONDS", 1)
    assert 0.9 < asked() < 5


# a server in a console of its own, and what Windows tells it. it only ever
# talks to the window its own thread made and to a console the tests aren't in
ENDED_BY_WINDOWS = """
import ctypes, sys, threading, time
from pathlib import Path
from core import restart_games

how, kept, tests = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3])
restart_games.keep = lambda: (time.sleep(0.5), kept.write_text("kept"))
restart_games.listen()
kernel32, user32 = ctypes.windll.kernel32, ctypes.windll.user32
kernel32.GetConsoleWindow.restype = handle = ctypes.c_void_p
ears = next(t for t in threading.enumerate() if t.name == "games-windows")
windows = []

@ctypes.WINFUNCTYPE(ctypes.c_int, handle, handle)
def look(window, _):
    name = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(handle(window), name, 64)
    if name.value == restart_games.WINDOW:
        windows.append(handle(window))
    return 1

while not windows:
    time.sleep(0.02)
    user32.EnumThreadWindows(ears.native_id, look, 0)
if how == "closed":
    ours = (ctypes.c_uint32 * 64)()
    if tests in ours[:kernel32.GetConsoleProcessList(ours, 64)] or not kernel32.GetConsoleWindow():
        sys.exit("this console isn't its own")
    user32.PostMessageW(handle(kernel32.GetConsoleWindow()), 0x0010, 0, 0)
    time.sleep(20)
else:
    user32.SendMessageW(windows[0], 0x0010, 0, 0)
    assert user32.SendMessageW(windows[0], 0x0011, 0, 0) == 1  # it never holds a shutdown up
    user32.SendMessageW(windows[0], 0x0016, how == "shutdown", 0)
"""


@pytest.mark.skipif(os.name != "nt", reason="only Windows ends a program like this")
@pytest.mark.parametrize("how, keeps", [("closed", True), ("shutdown", True), ("shutdown called off", False)])
def test_windows_ends_the_server(how, keeps, tmp_path):
    kept = tmp_path / "kept"
    nobody_sees_it = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=subprocess.SW_HIDE)
    server = subprocess.run(
        [sys.executable, "-c", ENDED_BY_WINDOWS, how, str(kept), str(os.getpid())], cwd=ROOT, timeout=30,
        creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=nobody_sees_it, capture_output=True, text=True)
    assert kept.exists() is keeps, server.stderr
    assert (server.returncode != 0) is (how == "closed"), server.stderr


def test_a_game_host_belongs_to_its_server(monkeypatch, tmp_path):
    asked = {}

    def popen(*_args, **how):
        asked.update(how)
        raise OSError("not in a test")

    core = tmp_path / "core.so"
    core.write_bytes(b"core")
    monkeypatch.setattr(emu_host, "resolve_emu_host_binary", lambda: core)
    monkeypatch.setattr(emu_host.subprocess, "Popen", popen)
    emu_host.spawn_emu_host(
        session_id="s1", system_code="snes", core_id="bsnes", core_path=str(core), rom_launch_path="a.sfc",
        serialization_verified=True, requested_run_ahead=0)
    # Ctrl+C in the server's terminal ended it before its place could be kept
    assert asked["start_new_session"] is (os.name != "nt")
    # one that hangs when its server is killed ends with the next (#2980)
    assert asked["env"][child_processes.SERVER] == str(os.getpid())
