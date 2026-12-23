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
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games.service import GamesLibrary
from core.games.sessions import ConcurrencyLimitError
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
    library.sessions._hosts[sid].native_proc = _LiveProc(code=3221225477)
    got = library.sessions.reap_idle()
    assert got["died"] == [sid]
    assert _state(library, sid) == "ended"
    assert library.sessions.start_session(beta)["session"]["state"] == "playing"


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
    import threading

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
    host = manager.get_host(sid)
    monkeypatch.setattr(host, "capture_state_bytes", lambda: b"")
    result = manager.pause_or_park(sid, park=True)
    assert result["state"] == "ended" and "without a resume" in result["toast"]
    assert manager.start_session(beta)["session"]["state"] == "playing"
