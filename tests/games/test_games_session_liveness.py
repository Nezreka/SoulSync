"""Play sessions that aren't really running don't hold a slot (Boulder, Dec 13:
"says there are 2 concurrent game streams and it capped me out").

A session's host lives in the server's memory; its row in the database. A
server restart left rows marked playing with nothing behind them, counting
against the cap forever, and a closed tab left its emulator running. Ghosts
now end on sight, a session nobody's connected to is parked (Instant Resume
kept), a connected stream keeps it alive, and a host that died is cleaned up.
"""

from __future__ import annotations

import io
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games.service import GamesLibrary
from core.games.sessions import ConcurrencyLimitError, GameDidNotStartError
from tests.games.conftest import CORE_MAGIC, rom_bytes_for


class _FakeCoreHttp:
    def get(self, url: str, timeout: int = 60):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("bsnes_libretro.so", CORE_MAGIC + b"BSNES-CORE")
        return SimpleNamespace(content=buf.getvalue(), raise_for_status=lambda: None)


@pytest.fixture
def two_games(tmp_path: Path, library: GamesLibrary):
    src = tmp_path / "src"
    src.mkdir()
    (src / "alpha.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    (src / "beta.sfc").write_bytes(rom_bytes_for("Beta Saga (Europe) (Rev 1)"))
    library.settings.update({
        "library_folder": str(tmp_path / "library"),
        "cores_folder": str(tmp_path / "cores"),
        "saves_folder": str(tmp_path / "saves"),
        "max_concurrent_sessions": 1,
    })
    library.import_folder(src, tmp_path / "library", "snes")
    library._http = _FakeCoreHttp()
    library._cores = None
    library.cores.install_core("bsnes")
    games = {g["name"]: g for g in library.db.list_games()}
    return library, games["Alpha Quest (USA)"]["id"], games["Beta Saga (Europe) (Rev 1)"]["id"]


def _state(library: GamesLibrary, sid: str) -> str:
    return library.sessions.get_session(sid)["state"]


def _age(library: GamesLibrary, sid: str, seconds: int) -> None:
    with library.db.connect() as conn:
        conn.execute(
            "UPDATE game_sessions SET last_activity_at = datetime('now', ?) WHERE id = ?",
            (f"-{seconds} seconds", sid),
        )
        conn.commit()


def test_a_session_left_by_a_restart_no_longer_holds_the_only_slot(two_games):
    library, alpha, beta = two_games
    sid = library.sessions.start_session(alpha)["session"]["id"]
    with pytest.raises(ConcurrencyLimitError):
        library.sessions.start_session(beta)
    # the server restarts: the host is gone, the row still says playing
    library.sessions._hosts.clear()
    assert library.sessions.active_session_count() == 0
    assert _state(library, sid) == "ended"
    assert library.sessions.start_session(beta)["session"]["state"] == "playing"


def test_the_active_list_never_shows_a_ghost(two_games):
    library, alpha, _ = two_games
    library.sessions.start_session(alpha)
    library.sessions._hosts.clear()
    assert library.sessions.list_sessions(active_only=True) == []


def test_a_session_nobody_is_on_is_parked_with_its_resume_state(two_games):
    library, alpha, beta = two_games
    sid = library.sessions.start_session(alpha)["session"]["id"]
    _age(library, sid, 600)
    got = library.sessions.reap_idle()
    assert got["parked"] == [sid]
    assert _state(library, sid) == "parked"
    assert sid not in library.sessions._hosts
    # parked frees the slot and keeps the place to resume from
    assert library.sessions.saves.latest_instant_resume(
        1, alpha, current_core_id="bsnes", current_core_version_hash=library.sessions.get_session(sid)["core_version_hash"]
    ).get("loaded")
    assert library.sessions.start_session(beta)["session"]["state"] == "playing"


def test_a_recently_active_session_is_left_alone(two_games):
    library, alpha, _ = two_games
    sid = library.sessions.start_session(alpha)["session"]["id"]
    assert library.sessions.reap_idle() == {"ended": [], "parked": [], "died": []}
    assert _state(library, sid) == "playing"


class _LiveProc:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


def test_a_connected_stream_keeps_a_quiet_session_alive(two_games, monkeypatch):
    # a backgrounded tab's timers slow to once a minute; the host itself
    # knows the stream is connected, and that's what counts
    library, alpha, _ = two_games
    sid = library.sessions.start_session(alpha)["session"]["id"]
    host = library.sessions._hosts[sid]
    host.native_proc = _LiveProc()
    monkeypatch.setattr(host, "send_rpc", lambda cmd, **kw: {"ok": True, "webrtc_connected": True})
    _age(library, sid, 600)
    assert library.sessions.reap_idle()["parked"] == []
    assert _state(library, sid) == "playing"
    # the connected stream refreshed its activity: no longer 10 minutes old
    with library.db.connect() as conn:
        fresh = conn.execute(
            "SELECT last_activity_at >= datetime('now', '-30 seconds') AS fresh FROM game_sessions WHERE id = ?",
            (sid,),
        ).fetchone()["fresh"]
    assert fresh == 1


def test_a_paused_game_whose_host_is_stuck_starts_again(two_games, monkeypatch):
    # it answered 500 until the liveness pass got round to it
    library, alpha, _ = two_games
    sid = library.sessions.start_session(alpha)["session"]["id"]
    library.sessions.pause_or_park(sid)
    monkeypatch.setattr(library.sessions._hosts[sid], "resume", lambda: False)
    got = library.sessions.start_session(alpha)
    assert got["session"]["id"] != sid and got["session"]["state"] == "playing"
    assert got["resumed_from"] == "instant_resume"  # what it still had is kept
    assert _state(library, sid) == "ended"


def test_a_host_that_died_is_cleaned_up(two_games):
    library, alpha, beta = two_games
    sid = library.sessions.start_session(alpha)["session"]["id"]
    folder = library.sessions._hosts[sid].hls_dir = library.sessions.saves.saves_dir / "segments"
    folder.mkdir()
    library.sessions._hosts[sid].native_proc = _LiveProc(code=3221225477)
    got = library.sessions.reap_idle()
    assert got["died"] == [sid]
    assert _state(library, sid) == "ended" and not folder.exists()
    assert library.sessions.start_session(beta)["session"]["state"] == "playing"


def test_a_game_that_crashed_says_so_and_starts_again_at_once(two_games):
    # it held the only place until the liveness pass came round, and the page
    # said "Session ended." and left
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    assert sessions.get_session(sid)["stopped"] is None
    sessions._hosts[sid].native_proc = _LiveProc(code=139)
    assert "exit 139" in sessions.get_session(sid)["stopped"]
    again = sessions.start_session(alpha)["session"]
    assert again["id"] != sid and again["state"] == "playing" and again["stopped"] is None
    before = sessions.get_session(sid)
    assert before["state"] == "ended" and "exit 139" in before["stopped"]
    said = sessions.webrtc_config(sid)
    assert said["reason"] == "host_failed" and said["unavailable_reason"] == before["stopped"]
    # one the player ended didn't stop by itself
    sessions.end_session(again["id"])
    assert sessions.get_session(again["id"])["stopped"] is None
    assert sessions.webrtc_config(again["id"])["unavailable_reason"] == "This game has ended."


def _left_off(library, game) -> list[tuple[str, str]]:
    return [(s["kind"], s["label"]) for s in library.saves.list_states(1, game)]


def test_a_resume_that_takes_the_game_down_doesnt_do_it_forever(two_games, monkeypatch):
    # its state crashed the emulator: the game never opened again
    from core.games.emu_host import EmuHostHandle

    library, alpha, _ = two_games
    sessions = library.sessions
    sessions.pause_or_park(sessions.start_session(alpha)["session"]["id"], park=True)
    tried = []

    def crash(host, payload):
        tried.append(host.session_id)
        host.native_proc = _LiveProc(code=139)
        return False

    with monkeypatch.context() as m:
        m.setattr(EmuHostHandle, "load_state_bytes", crash)
        got = sessions.start_session(alpha)
    assert len(tried) == 2 and got["session"]["state"] == "playing"
    assert got["resumed_from"] == "cold_boot" and "crashed twice" in got["toast"]
    assert sessions.hosted_count() == 1
    # the spot isn't lost, and the next one is gone on from as ever
    assert _left_off(library, alpha) == [("manual", "Where it crashed")]
    sessions.pause_or_park(got["session"]["id"], park=True)
    assert sessions.start_session(alpha)["resumed_from"] == "instant_resume"


def test_two_crashes_right_after_resuming_start_the_game_without_it(two_games):
    library, alpha, _ = two_games
    sessions = library.sessions

    def crash(after: float) -> None:
        host = sessions.get_host(sessions.start_session(alpha)["session"]["id"])
        assert host.resumed_at is not None
        host.resumed_at -= after
        host.native_proc = _LiveProc(code=139)

    sessions.pause_or_park(sessions.start_session(alpha)["session"]["id"], park=True)
    # one that ran for a while didn't crash because of it, and starts the count again
    crash(after=1)
    crash(after=600)
    crash(after=1)
    crash(after=1)
    got = sessions.start_session(alpha)
    assert got["resumed_from"] == "cold_boot" and "crashed twice" in got["toast"]
    assert _left_off(library, alpha) == [("manual", "Where it crashed")]


def test_a_newer_in_game_save_is_never_put_back(two_games):
    # a game that crashed, or lost its server, kept no place of its own: the
    # next start went on from the older one, which brought its older battery
    library, alpha, _ = two_games
    sessions = library.sessions

    def played(save: bytes) -> str:
        got = sessions.start_session(alpha)
        sessions.get_host(got["session"]["id"]).save_file.write_bytes(save)
        return got["session"]["id"]

    sessions.pause_or_park(played(b"level 3"), park=True)
    # nothing saved since, or the same thing written once more: back to the place
    sessions.get_host(played(b"level 3")).native_proc = _LiveProc(code=139)
    assert sessions.start_session(alpha)["resumed_from"] == "instant_resume"

    sid = played(b"level 7")
    file = sessions.get_host(sid).save_file
    with sessions._lock:
        sessions._hosts.clear()  # the server was restarted
    got = sessions.start_session(alpha)
    assert got["resumed_from"] == "sram" and "in-game save is newer" in got["toast"]
    assert file.read_bytes() == b"level 7"
    assert _left_off(library, alpha) == [("manual", "Older than your in-game save")]
    # left as it should be, the place counts again
    sessions.end_session(got["session"]["id"])
    assert sessions.start_session(alpha)["resumed_from"] == "instant_resume"


def test_a_save_written_as_the_game_closes_belongs_to_the_place_it_was_left_at(two_games, monkeypatch):
    # some emulators write theirs only then, after the state was taken
    from core.games.emu_host import EmuHostHandle

    library, alpha, _ = two_games
    sessions = library.sessions
    stop = EmuHostHandle.stop
    for leave in (sessions.end_session, lambda sid: sessions.pause_or_park(sid, park=True)):
        got = sessions.start_session(alpha)
        with monkeypatch.context() as m:
            m.setattr(EmuHostHandle, "stop", lambda host: (host.save_file.write_bytes(host.session_id.encode()), stop(host)))
            leave(got["session"]["id"])
        assert sessions.start_session(alpha)["resumed_from"] == "instant_resume"


def test_the_liveness_pass_stops_once_nothing_runs(two_games, monkeypatch):
    import core.games.sessions as sessions_mod

    library, alpha, _ = two_games
    monkeypatch.setattr(sessions_mod, "REAP_EVERY_SECONDS", 0.05)
    sid = library.sessions.start_session(alpha)["session"]["id"]
    reaper = library.sessions._reaper
    assert reaper is not None and reaper.is_alive()
    library.sessions.end_session(sid)
    reaper.join(2)
    assert not reaper.is_alive()


def test_starting_a_running_game_again_joins_it(two_games):
    # every launch made two sessions 2 s apart, and one game used both slots
    library, alpha, _ = two_games
    first = library.sessions.start_session(alpha)["session"]["id"]
    again = library.sessions.start_session(alpha)
    assert again["session"]["id"] == first
    assert again["resumed_from"] == "running"
    assert library.sessions.active_session_count() == 1


def test_two_starts_at_once_make_one_session(two_games):
    library, alpha, _ = two_games
    library.settings.update({"max_concurrent_sessions": 4})
    got: list[str] = []
    threads = [
        threading.Thread(target=lambda: got.append(library.sessions.start_session(alpha)["session"]["id"]))
        for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(got) == 4 and len(set(got)) == 1
    assert library.sessions.active_session_count() == 1


@pytest.fixture
def slow_host(monkeypatch):
    """the game host of the first game to start takes until it's let go"""
    from core.games import sessions as module

    real, taken = module.spawn_emu_host, threading.Lock()
    gate = SimpleNamespace(starting=threading.Event(), go=threading.Event(), error=None)

    def spawn(**kw):
        if taken.acquire(blocking=False):
            gate.starting.set()
            assert gate.go.wait(30)
            if gate.error:
                raise gate.error
        return real(**kw)

    monkeypatch.setattr(module, "spawn_emu_host", spawn)
    yield gate
    gate.go.set()


def _in_background(call, *args, **kw):
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(1)
    try:
        return pool.submit(call, *args, **kw)
    finally:
        pool.shutdown(wait=False)


def test_a_slow_start_doesnt_hold_up_somebody_elses_game(two_games, slow_host):
    # a PS3 game's first start takes minutes, and every other one waited for it
    library, alpha, beta = two_games
    library.settings.update({"max_concurrent_sessions": 2})
    slow = _in_background(library.sessions.start_session, alpha, host_profile_id=1)
    assert slow_host.starting.wait(10)
    quick = _in_background(library.sessions.start_session, beta, host_profile_id=2)
    assert quick.result(10)["session"]["state"] == "playing"
    assert not slow.done()
    slow_host.go.set()
    assert slow.result(30)["session"]["state"] == "playing"
    assert library.sessions.active_session_count() == 2


def test_a_game_thats_starting_has_its_place(two_games, slow_host):
    library, alpha, beta = two_games  # one game at a time here
    slow = _in_background(library.sessions.start_session, alpha)
    assert slow_host.starting.wait(10)
    with pytest.raises(ConcurrencyLimitError, match=r"\(1/1\)"):
        library.sessions.start_session(beta)
    slow_host.go.set()
    slow.result(30)
    assert library.sessions.active_session_count() == 1


def test_a_second_press_while_it_starts_joins_the_same_game(two_games, slow_host):
    library, alpha, _ = two_games
    library.settings.update({"max_concurrent_sessions": 4})
    first = _in_background(library.sessions.start_session, alpha)
    assert slow_host.starting.wait(10)
    second = _in_background(library.sessions.start_session, alpha)
    slow_host.go.set()
    assert first.result(30)["session"]["id"] == second.result(30)["session"]["id"]
    assert second.result()["resumed_from"] == "running"


@pytest.mark.parametrize("pressed_again", [True, False])
def test_backing_out_of_a_slow_start_and_pressing_play_again(two_games, slow_host, pressed_again):
    # the first press put the game away, right as the second one opened it
    library, alpha, _ = two_games
    first = _in_background(library.sessions.start_session, alpha)
    assert slow_host.starting.wait(10)
    second = _in_background(library.sessions.start_session, alpha) if pressed_again else first
    slow_host.go.set()
    sid = first.result(30)["session"]["id"]
    assert second.result(30)["session"]["id"] == sid
    left = library.sessions.pause_or_park(sid, park=True, left_early=True)
    assert left["state"] == ("playing" if pressed_again else "parked")
    # and whoever came to it puts it away as ever
    assert library.sessions.pause_or_park(sid, park=True)["state"] == "parked"
    assert sid not in library.sessions._joined


def _ways_to_leave(sessions):
    return {"ended": sessions.end_session, "parked": lambda sid: sessions.pause_or_park(sid, park=True)}


def test_one_crash_counts_once(two_games, monkeypatch):
    # the liveness pass and somebody's start found the same dead host at once:
    # two crashes, and the next start went without the Instant Resume
    library, alpha, _ = two_games
    sessions = library.sessions
    sessions.pause_or_park(sessions.start_session(alpha)["session"]["id"], park=True)
    sid = sessions.start_session(alpha)["session"]["id"]
    sessions.get_host(sid).native_proc = _LiveProc(code=139)
    note = sessions._note_sram
    monkeypatch.setattr(sessions, "_note_sram", lambda *a: (time.sleep(0.3), note(*a)))
    passes = [_in_background(sessions._end_died) for _ in range(2)]
    assert sorted(p.result(10) for p in passes) == [[], [sid]]
    assert _state(library, sid) == "ended"
    assert sessions.start_session(alpha)["resumed_from"] == "instant_resume"


def test_a_game_somebody_left_is_no_crash(two_games, monkeypatch):
    # its host is gone a moment before its session is. a page that asked just
    # then said the game had stopped, and a liveness pass counted a crash
    library, alpha, _ = two_games
    sessions = library.sessions
    for state, leave in _ways_to_leave(sessions).items():
        sid = sessions.start_session(alpha)["session"]["id"]
        host = sessions.get_host(sid)
        host.native_proc = proc = _LiveProc()
        monkeypatch.setattr(host, "capture_state_bytes", lambda: b"the place")
        monkeypatch.setattr(host, "send_rpc", lambda cmd, p=proc, **_: p.__dict__.update(code=0 if cmd == "stop" else p.code) or {"ok": True})
        seen = []
        with monkeypatch.context() as m:
            def between(*args, m=m, sid=sid, proc=proc, seen=seen):
                m.undo()
                seen.append((proc.code, sessions.get_session(sid)["stopped"], sessions._end_died()))
                sessions._note_sram(*args)

            m.setattr(sessions, "_note_sram", between)
            leave(sid)
        assert seen == [(0, None, [])]
        assert _state(library, sid) == state and sessions.get_session(sid)["stopped"] is None


def test_play_while_the_game_is_ending_goes_on_from_there(two_games, monkeypatch):
    # a big console takes seconds to end, and Play joined the game that was going away
    from core.games.emu_host import EmuHostHandle

    library, alpha, _ = two_games
    sessions, stop = library.sessions, EmuHostHandle.stop
    for leave in _ways_to_leave(sessions).values():
        old = sessions.start_session(alpha)["session"]["id"]
        ending, go = threading.Event(), threading.Event()
        with monkeypatch.context() as m:
            m.setattr(EmuHostHandle, "stop", lambda host, e=ending, g=go: (e.set(), g.wait(10), stop(host)))
            left = _in_background(leave, old)
            assert ending.wait(10)
            again = _in_background(sessions.start_session, alpha)
            time.sleep(0.2)
            assert not again.done()
            go.set()
            left.result(10)
            got = again.result(30)
        assert got["session"]["id"] != old and got["resumed_from"] == "instant_resume"
        sessions.end_session(got["session"]["id"])


def test_somebody_elses_start_of_the_game_holds_up_no_pause(two_games, request):
    library, alpha, _ = two_games
    library.settings.update({"max_concurrent_sessions": 2})
    mine = library.sessions.start_session(alpha)["session"]["id"]
    slow = request.getfixturevalue("slow_host")
    theirs = _in_background(library.sessions.start_session, alpha, host_profile_id=2)
    assert slow.starting.wait(10)
    assert _in_background(library.sessions.pause_or_park, mine).result(5)["state"] == "paused"
    slow.go.set()
    assert theirs.result(30)["session"]["state"] == "playing"


@pytest.mark.parametrize("over", ["ended", "parked"])
@pytest.mark.parametrize("late", [{}, {"park": True}, {"park": True, "left_early": True}])
def test_a_pause_or_a_park_that_comes_too_late_changes_nothing(two_games, over, late):
    # a pause made a game that was put away "paused", with nothing running
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    assert sessions.start_session(alpha)["session"]["id"] == sid  # a second press
    _ways_to_leave(sessions)[over](sid)
    before = [(s["kind"], s["created_at"]) for s in library.saves.list_states(1, alpha)]
    assert sessions.pause_or_park(sid, **late)["state"] == over
    assert _state(library, sid) == over and sessions.hosted_count() == 0
    assert [(s["kind"], s["created_at"]) for s in library.saves.list_states(1, alpha)] == before


def test_a_start_that_fails_gives_its_place_back(two_games, slow_host):
    library, alpha, beta = two_games
    slow_host.error = OSError("no room")
    slow_host.go.set()
    with pytest.raises(OSError, match="no room"):
        library.sessions.start_session(alpha)
    assert library.sessions.active_session_count() == 0
    assert library.sessions.start_session(beta)["session"]["state"] == "playing"


def test_a_start_that_fails_late_leaves_no_game_running(two_games, monkeypatch):
    # the game host was up already: it ran on with nobody knowing about it
    from core.games.emu_host import EmuHostHandle

    library, alpha, _ = two_games
    stopped = []
    real = EmuHostHandle.stop
    monkeypatch.setattr(EmuHostHandle, "stop", lambda host: (stopped.append(host.session_id), real(host))[1])

    def broken(*_a, **_kw):
        raise OSError("disk error")

    monkeypatch.setattr(library.saves, "latest_instant_resume", broken)
    with pytest.raises(OSError, match="disk error"):
        library.sessions.start_session(alpha)
    assert len(stopped) == 1
    assert library.sessions.hosted_count() == 0 and library.sessions.active_session_count() == 0


def test_a_game_that_doesnt_start_is_no_session(two_games, monkeypatch):
    """it was one: listed as running, joined again by every Play, and leaving it
    put a stand-in where the game's Instant Resume had been"""
    from core.games import sessions as module
    from core.games.emu_host import EmuHostHandle

    library, alpha, beta = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    sessions.pause_or_park(sid, park=True)
    where_i_was = [s["id"] for s in library.saves.list_states(1, alpha)]
    assert where_i_was

    real, why = module.spawn_emu_host, "The game host didn't start within 60 s."

    def never_up(**kw):
        return EmuHostHandle(
            session_id=kw["session_id"], system_code=kw["system_code"], core_id=kw["core_id"],
            core_path=kw["core_path"], rom_launch_path=kw["rom_launch_path"], unavailable_reason=why)

    monkeypatch.setattr(module, "spawn_emu_host", never_up)
    for _ in range(2):
        with pytest.raises(GameDidNotStartError, match="didn't start within") as no:
            sessions.start_session(alpha)
        assert no.value.code == "host_failed"
    assert sessions.list_sessions(active_only=True) == [] and sessions.hosted_count() == 0
    assert [s["id"] for s in library.saves.list_states(1, alpha)] == where_i_was
    # its place is free, and the next try goes on from there
    monkeypatch.setattr(module, "spawn_emu_host", real)
    sessions.end_session(sessions.start_session(beta)["session"]["id"])
    assert sessions.start_session(alpha)["resumed_from"] == "instant_resume"


def test_a_host_that_isnt_there_has_no_state_to_keep():
    from core.games.emu_host import NO_HOST_REASON, EmuHostHandle

    host = EmuHostHandle("s", "snes", "bsnes", "core", "rom", unavailable_reason=NO_HOST_REASON)
    assert host.capture_state_bytes() == b""


def test_after_end_a_start_is_a_new_session(two_games):
    library, alpha, _ = two_games
    first = library.sessions.start_session(alpha)["session"]["id"]
    library.sessions.end_session(first)
    second = library.sessions.start_session(alpha)["session"]["id"]
    assert second != first


def test_console_disk_has_one_writer_and_empty_state_exits(two_games, monkeypatch):
    from core.games import cores, emu_host

    library, alpha, beta = two_games
    library.settings.update({"max_concurrent_sessions": 2})
    manager = library.sessions
    old_get = library.db.get_game
    monkeypatch.setattr(library.db, "get_game", lambda game: {**old_get(game), "system": "xbox360"})
    monkeypatch.setattr(manager.cores, "resolve_core_for_game", lambda *_: {
        "spec": cores.get_core_spec("xenia_edge"), "version_hash": "test", "installed_path": "fake",
        "serialization_verified": False, "override": None,
    })
    monkeypatch.setattr(manager, "_allow_native_host", True)
    monkeypatch.setattr(emu_host, "host_vulkan_cached", lambda: False)
    with pytest.raises(ValueError, match="Vulkan"):
        manager.start_session(alpha)
    monkeypatch.setattr(manager, "_allow_native_host", False)
    started = manager.start_session(alpha)
    assert "in-game" in started["toast"]
    sid = started["session"]["id"]
    with pytest.raises(ConcurrencyLimitError, match="other game"):
        manager.start_session(beta)
    # one that's only starting has the console's disk already
    library.settings.update({"max_concurrent_sessions": 4})
    manager._starting["starting"] = (2, "xbox360")
    with pytest.raises(ConcurrencyLimitError, match="other game"):
        manager.start_session(beta, host_profile_id=2)
    manager._starting.clear()
    library.settings.update({"max_concurrent_sessions": 2})
    host = manager.get_host(sid)
    monkeypatch.setattr(host, "capture_state_bytes", lambda: b"")
    result = manager.pause_or_park(sid, park=True)
    assert result["state"] == "ended" and "without a resume" in result["toast"]
    assert manager.start_session(beta)["session"]["state"] == "playing"
