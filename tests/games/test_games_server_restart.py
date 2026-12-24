"""SoulSync stops or restarts while games are being played: a docker update,
Ctrl+C, a dev reload. The hosts end with the server, and everybody was back
where they had last left the game. Each game keeps its place first, and its
session says why it's over once the server is back."""

from __future__ import annotations

import atexit
import os
import runpy
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from core import restart_games
from core.games import emu_host
from core.games import sessions as sessions_mod
from core.games.emu_host import EmuHostHandle
from core.games.service import GamesLibrary
from core.games.sessions import RESTARTED, GameDidNotStartError, keep_places
from tests.games.test_games_session_liveness import _state, two_games  # noqa: F401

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


def test_a_restart_keeps_everybodys_place(two_games):  # noqa: F811
    library, alpha, beta = two_games
    first, second = _played(library, alpha, beta)
    hosts = [library.sessions.get_host(s) for s in (first, second)]
    hosts[0].save_file.write_bytes(b"level 7")
    assert keep_places() == 2 and library.sessions.hosted_count() == 0
    # nothing starts on a server that's leaving, and nobody is told the game just ended
    with pytest.raises(GameDidNotStartError, match="restarting"):
        library.sessions.start_session(alpha)
    assert library.sessions.reap_idle()["ended"] == [] and _state(library, first) == "playing"
    assert library.sessions.get_session(first)["stopped"] == RESTARTED

    after = _next_server(library)
    for sid in (first, second):
        got = after.sessions.get_session(sid)
        assert got["state"] == "ended" and got["stopped"] == RESTARTED
        assert after.sessions.webrtc_config(sid)["unavailable_reason"] == RESTARTED
    for profile, game in ((1, alpha), (2, beta)):
        assert after.sessions.start_session(game, host_profile_id=profile)["resumed_from"] == "instant_resume"


def test_a_server_that_was_killed_says_the_same(two_games):  # noqa: F811
    library, alpha, _ = two_games
    [sid] = _played(library, alpha)
    after = _next_server(library)
    assert after.sessions.get_session(sid)["stopped"] == RESTARTED
    assert after.sessions.active_session_count() == 0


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


def test_ctrl_c_in_the_servers_terminal_isnt_the_hosts(monkeypatch, tmp_path):
    # it ended the host before the server could keep the game's place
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
    assert asked["start_new_session"] is (os.name != "nt")
