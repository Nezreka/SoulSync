"""Running ahead (core/games/cores.py, emu_host.py, sessions.py): bsnes does it
by itself. The game host used to save and load its state around every frame,
like it does for the other cores, and every Super Nintendo game stayed black:
bsnes's states aren't exact, saving one lets the console run on.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from core.games import core_options
from core.games import sessions as SESS
from core.games.cores import CORE_CATALOG, get_core_spec
from core.games.emu_host import spawn_emu_host
from tests.games.test_emu_host_process import _core, _stop, fake_host  # noqa: F401 - a fixture
from tests.games.test_games_session_control import _app

# what libretro's core info files call "deterministic" (savestate_features):
# only these may be saved and loaded around every frame
EXACT_STATES = {"snes9x", "fceumm", "gambatte", "mgba", "genesis_plus_gx", "beetle_pce_fast", "stella"}


def test_only_a_core_with_exact_states_is_run_ahead_from_outside():
    """a core added here without looking it up is a console with a black picture"""
    from_outside = {s.core_id for s in CORE_CATALOG if s.default_run_ahead_frames and not s.own_run_ahead}
    assert from_outside <= EXACT_STATES
    assert get_core_spec("bsnes").own_run_ahead == "bsnes_run_ahead_frames"


@pytest.mark.skipif(sys.platform == "win32", reason="the fake host is a shebang script (POSIX)")
@pytest.mark.parametrize(("itself", "flag", "never"), [
    (True, "--own-run-ahead", "--run-ahead"),
    (False, "--run-ahead", "--own-run-ahead"),
])
def test_the_host_is_told_which_way(fake_host, tmp_path, itself, flag, never):  # noqa: F811
    """a host from before knows only "--run-ahead": bsnes never gets that word,
    so its games run there too, without running ahead"""
    core = _core(tmp_path, "args_core.so")
    host = spawn_emu_host(
        session_id="s" * 32, system_code="snes", core_id="any", core_path=core,
        rom_launch_path=str(tmp_path / "game.sfc"), serialization_verified=True,
        requested_run_ahead=2, runs_ahead_itself=itself,
    )
    try:
        args = json.loads(Path(core + ".args.json").read_text())
        assert args[args.index(flag) + 1] == "2"
        assert never not in args
        assert host.effective_run_ahead == 2
    finally:
        _stop(host)


def _started_with(tmp_path, monkeypatch, core_id, *, settings=None, override=None):
    """what the game host was asked for when a session started"""
    _, lib, games, _ = _app(tmp_path, monkeypatch)
    core = tmp_path / f"{core_id}_libretro.dll"
    core.write_bytes(b"core")
    monkeypatch.setattr(lib.cores, "resolve_core_for_game", lambda gid, sc: {
        "spec": get_core_spec(core_id), "installed_path": str(core), "version_hash": "deadbeef",
        "serialization_verified": True, "override": override, "settings": settings or {},
    })
    monkeypatch.setattr(core_options, "declared_options",
                        lambda path, system_dir=None: {"bsnes_run_ahead_frames": ["OFF", "1", "2", "3", "4"]})
    rom = tmp_path / "game.sfc"
    rom.write_bytes(b"rom")
    monkeypatch.setattr(lib.sessions, "_resolve_launch_target", lambda gid, sc: (str(rom), 1))
    lib.sessions._allow_native_host = True
    asked: dict = {}
    spawn = SESS.spawn_emu_host

    def spy(**kwargs):
        asked.update(kwargs)
        return spawn(**{**kwargs, "allow_native": False})

    monkeypatch.setattr(SESS, "spawn_emu_host", spy)
    lib.sessions.start_session(game_id=next(iter(games.values())), host_profile_id=1)
    return asked["requested_run_ahead"], asked["runs_ahead_itself"]


def test_bsnes_runs_ahead_itself_and_snes9x_from_outside(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert _started_with(tmp_path / "a", monkeypatch, "bsnes") == (2, True)
    assert _started_with(tmp_path / "b", monkeypatch, "snes9x") == (2, False)


@pytest.mark.parametrize(("picked", "frames"), [("1", 1), ("4", 4), ("OFF", 0)])
def test_the_number_picked_in_the_cores_settings_is_the_one(tmp_path, monkeypatch, picked, frames):
    asked = _started_with(tmp_path, monkeypatch, "bsnes", settings={"bsnes_run_ahead_frames": picked})
    assert asked == (frames, True)
