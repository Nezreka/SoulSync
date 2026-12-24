"""A Dreamcast game has memory units of its own, a Sega CD game a memory.

All Dreamcast games of all profiles shared one unit. It's part of every save
state, so going back to where you left one game and saving there wrote over
what the others had saved since. A Sega CD's 8 KB were full after a few games,
and then nobody could save. The files here are what the real cores make.
"""

from __future__ import annotations

import os
import struct
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games import console_memory, core_options, sessions
from core.games.cores import CORE_CATALOG
from tests.games.test_games_session_liveness import two_games  # noqa: F401

BLOCK = 512
OFFERED = {
    "lrps2": {"pcsx2_shared_memory_cards": ["disabled", "enabled"]},
    "flycast": {"reicast_per_content_vmus": ["disabled", "VMU A1", "All VMUs"]},
    "genesis_plus_gx": {"genesis_plus_gx_system_bram": ["per bios", "per game"]},
}


def _unit(note: bytes = b"") -> bytes:
    """a memory unit as Flycast formats it, with one save on it when there's a note"""
    data = bytearray(256 * BLOCK)
    data[255 * BLOCK:255 * BLOCK + 16] = b"\x55" * 16
    struct.pack_into("<HHHH", data, 255 * BLOCK + 0x46, 254, 1, 253, 13)
    if note:
        data[253 * BLOCK] = 0x33  # a file in the first place of the list
        data[:len(note)] = note
    return bytes(data)


def _memory(note: bytes = b"") -> bytes:
    """a Sega CD's 8 KB as the core formats it: the end says how much is free"""
    end = b"_" * 11 + b"\0\0\0\0\x40" + b"\0\x7d" * 4 + bytes(8) + b"SEGA_CD_ROM\0\1\0\0\0RAM_CARTRIDGE___"
    return note.ljust(8192 - 64, b"\0") + end


def _put(path: Path, data: bytes, age: float = 0.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (time.time() - age, time.time() - age))
    return path


def _dc(saves, game: int, console: Path | None = None, *, pid: int = 1, rom: str = "Alpha (USA).gdi") -> Path:
    return saves.ready_save(pid, game, system="dc", core_id="flycast", launch_path=rom, system_dir=console)


def _scd(saves, game: int, console: Path | None = None, *, rom: str = "Alpha (USA).cue") -> Path:
    return saves.ready_save(1, game, system="segacd", core_id="genesis_plus_gx", launch_path=rom, system_dir=console)


def _play(library, game: int) -> None:
    library.sessions.end_session(library.sessions.start_session(game)["session"]["id"])


# ── asking the cores for it ───────────────────────────────────────────────

def _asked(core: str, declared) -> dict[str, str]:
    return core_options.overrides_for(core, declared, stream_height=1080, enhanced=False, intro=False)


@pytest.mark.parametrize("core, own", [
    ("lrps2", {"pcsx2_shared_memory_cards": "disabled"}),
    ("flycast", {"reicast_per_content_vmus": "All VMUs"}),
    ("genesis_plus_gx", {"genesis_plus_gx_system_bram": "per game"}),
])
def test_each_game_gets_a_memory_of_its_own_also_from_a_core_that_cant_be_listed(core, own):
    """listing a new core took longer than the 30 seconds it was given on a busy
    disk: that session ran on the shared card, without the game's own saves"""
    assert _asked(core, OFFERED[core]) == own
    assert own.items() <= _asked(core, None).items()
    # a core version that only knows the shared one isn't asked for more
    assert _asked(core, {"something_else": ["a"]}) == {}


def test_the_admins_settings_hold_when_a_core_cant_be_listed():
    chosen = {"pcsx2_shared_memory_cards": "enabled", "pcsx2_renderer": "Software"}
    assert core_options.still_offered(None, chosen) == chosen
    assert core_options.still_offered({"pcsx2_renderer": ["Software"]}, chosen) == {"pcsx2_renderer": "Software"}


def test_an_admin_can_have_a_console_share_one_again():
    assert console_memory.apart("flycast", "dc", {"reicast_per_content_vmus": "All VMUs"})
    assert console_memory.apart("flycast", "dc", {"reicast_per_content_vmus": "VMU A1"})
    assert not console_memory.apart("flycast", "dc", {"reicast_per_content_vmus": "disabled"})
    assert not console_memory.apart("flycast", "dc", {})  # a core too old to know
    assert not console_memory.apart("genesis_plus_gx", "segacd", {"genesis_plus_gx_system_bram": "per bios"})
    # a cartridge on the same core has its own battery whatever that says
    assert console_memory.apart("genesis_plus_gx", "genesis", {"genesis_plus_gx_system_bram": "per bios"})
    assert console_memory.apart("bsnes", "snes", {})


def test_a_new_core_is_read_before_somebody_plays_on_it(two_games, monkeypatch):  # noqa: F811
    from core.games import core_versions

    library, *_ = two_games
    read: list[Path] = []
    monkeypatch.setattr(core_options, "read_ahead", read.append)
    spec = next(s for s in CORE_CATALOG if s.core_id == "flycast")
    from tests.games.conftest import CORE_MAGIC
    for _twice in range(2):
        row = core_versions.add(library.cores, spec, CORE_MAGIC + b"new", source="latest", label="x", make_default=True)
    assert read == [Path(row["installed_path"])]


# ── what's on one ─────────────────────────────────────────────────────────

def test_a_memory_says_whether_anything_was_saved_on_it():
    unit, memory = Path("Alpha.A1.bin"), Path("Alpha.brm")
    assert console_memory.has_saves(unit, _unit(b"40 hours")) and not console_memory.has_saves(unit, _unit())
    assert console_memory.has_saves(memory, _memory(b"40 hours")) and not console_memory.has_saves(memory, _memory())
    odd = bytearray(_unit(b"x"))
    struct.pack_into("<HH", odd, 255 * BLOCK + 0x4A, 0xFFFF, 0xFFFF)  # a list that's nowhere
    for junk in (b"", b"\x55" * 700, bytes(256 * BLOCK), bytes(odd)):
        assert not console_memory.has_saves(unit, junk)


# ── a Dreamcast game's own units ──────────────────────────────────────────

def test_a_dreamcast_game_has_units_of_its_own(two_games):  # noqa: F811
    library, alpha, beta = two_games
    saves = library.saves
    mine = _dc(saves, alpha)
    # the name the core gives it, in the player's own folder (which the app's backup takes)
    assert mine == saves.sram_file(1, alpha).with_name("Alpha (USA).A1.bin")
    assert len({mine, _dc(saves, alpha, pid=2), _dc(saves, beta, rom="Beta.chd")}) == 3
    # the core formats a new one itself, and that isn't a save yet
    assert not mine.exists()
    _put(mine, _unit())
    assert saves.note_sram(1, alpha, mine) is None and saves.backup_save(1, alpha) is None


def test_a_game_played_on_the_shared_units_brings_them_along(two_games, tmp_path):  # noqa: F811
    library, alpha, beta = two_games
    saves, shared = library.saves, tmp_path / "console" / "dc"
    for port, note in (("A", b"everybody's"), ("B", b"player 2's"), ("C", b""), ("D", b"")):
        _put(shared / f"vmu_save_{port}1.bin", _unit(note), age=600)
    _play(library, alpha)
    mine = _dc(saves, alpha, shared.parent)
    assert mine.read_bytes() == _unit(b"everybody's")
    assert mine.with_name("Alpha (USA).B1.bin").read_bytes() == _unit(b"player 2's")
    # one this profile never played starts clean, and so does another profile
    assert not _dc(saves, beta, shared.parent, rom="Beta.gdi").exists()
    assert not _dc(saves, alpha, shared.parent, pid=2).exists()
    # played on: the shared one is never copied over it again, newer or not
    _put(mine, _unit(b"mine, later"), age=300)
    _put(shared / "vmu_save_A1.bin", _unit(b"somebody else's"))
    assert _dc(saves, alpha, shared.parent).read_bytes() == _unit(b"mine, later")


def test_shared_units_nobody_saved_on_are_not_worth_copying(two_games, tmp_path):  # noqa: F811
    library, alpha, _ = two_games
    _play(library, alpha)
    _put(tmp_path / "dc" / "vmu_save_A1.bin", _unit())
    assert not _dc(library.saves, alpha, tmp_path).exists()


def test_a_renamed_game_keeps_all_its_units(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    old = _put(_dc(saves, alpha), _unit(b"40 hours"), age=60)
    _put(old.with_name("Alpha (USA).B1.bin"), _unit(b"player 2's"))
    saves.note_sram(1, alpha, old)
    new = _dc(saves, alpha, rom="Alpha Quest v1.2.m3u")
    assert new.name == "Alpha Quest v1.2.A1.bin" and new.read_bytes() == _unit(b"40 hours")
    assert new.with_name("Alpha Quest v1.2.B1.bin").read_bytes() == _unit(b"player 2's")


def test_a_units_backup_goes_back_where_the_core_looks(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    unit = _put(_dc(saves, alpha), _unit(b"day one"), age=600)
    saves.note_sram(1, alpha, unit)
    backup = saves.backup_save(1, alpha)
    _put(unit, _unit(b"day two"))
    saves.restore_backup(backup["id"])
    assert unit.read_bytes() == _unit(b"day one") and _dc(saves, alpha) == unit
    unit.unlink()  # and with the file gone
    saves.restore_backup(backup["id"])
    assert _dc(saves, alpha).read_bytes() == _unit(b"day one")


# ── a Sega CD game's own memory ───────────────────────────────────────────

def test_a_sega_cd_game_has_a_memory_of_its_own(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    mine = _scd(saves, alpha)
    assert mine == saves.sram_file(1, alpha).with_name("Alpha (USA).brm") and not mine.exists()
    _put(mine, _memory())
    assert saves.note_sram(1, alpha, mine) is None
    _put(mine, _memory(b"zone 5"))
    assert saves.note_sram(1, alpha, mine)["size"] == 8192
    # the same core hands a cartridge's battery over
    cartridge = saves.ready_save(1, alpha, system="genesis", core_id="genesis_plus_gx", launch_path="Alpha (USA).md")
    assert cartridge == saves.sram_file(1, alpha)


def test_a_sega_cd_game_brings_along_the_memory_of_its_region(two_games):  # noqa: F811
    library, alpha, beta = two_games  # a USA game and a European one
    saves = library.saves
    folder = saves.sram_file(1, alpha).parent
    _put(folder / "scd_U.brm", _memory(b"american"), age=600)
    _put(folder / "scd_E.brm", _memory(b"european"), age=300)
    _put(folder / "scd_J.brm", _memory(b"japanese"), age=10)
    for game in (alpha, beta):
        _play(library, game)
    assert _scd(saves, alpha, folder).read_bytes() == _memory(b"american")
    assert _scd(saves, beta, folder, rom="Beta.cue").read_bytes() == _memory(b"european")


# ── through a session ─────────────────────────────────────────────────────

@pytest.fixture
def console(two_games, monkeypatch):  # noqa: F811
    """the first game as one of ``system``, on its core, with the admin's settings"""
    library, alpha, _ = two_games
    game = library.db.get_game(alpha)
    seen: list[dict] = []
    real = sessions.spawn_emu_host
    monkeypatch.setattr(sessions, "spawn_emu_host", lambda **kw: seen.append(kw) or real(**{**kw, "allow_native": False}))
    monkeypatch.setattr(sessions, "stage_verified_bios", lambda *_a: [])
    monkeypatch.setattr(library.sessions, "_resolve_launch_target", lambda *_a: ("Alpha (USA).cue", 1))
    library.sessions._allow_native_host = True

    def use(system: str, chosen: dict[str, str] | None = None, offered="all") -> SimpleNamespace:
        spec = next(s for s in CORE_CATALOG if system in s.system_codes)
        monkeypatch.setattr(library.db, "get_game", lambda _id: {**game, "system": system})
        monkeypatch.setattr(library.cores, "resolve_core_for_game", lambda *_a, **_k: {
            "spec": spec, "version_hash": "h", "installed_path": "core.dll",
            "serialization_verified": True, "settings": chosen or {}})
        monkeypatch.setattr(core_options, "declared_options",
                            lambda *_a, **_k: OFFERED[spec.core_id] if offered == "all" else offered)
        return SimpleNamespace(library=library, game=alpha, seen=seen)

    return use


@pytest.mark.parametrize("system, option, name, saved", [
    ("dc", {"reicast_per_content_vmus": "All VMUs"}, "Alpha (USA).A1.bin", _unit(b"saved in the game")),
    ("segacd", {"genesis_plus_gx_system_bram": "per game"}, "Alpha (USA).brm", _memory(b"saved in the game")),
], ids=["dreamcast", "sega cd"])
def test_a_session_plays_on_the_games_own_memory(console, system, option, name, saved):
    c = console(system)
    sid = c.library.sessions.start_session(c.game)["session"]["id"]
    asked, save = c.seen[0], c.library.sessions.get_host(sid).save_file
    assert option.items() <= asked["core_options"].items()
    assert save.name == name and Path(asked["save_dir"]).resolve() == save.parent
    _put(save, saved)
    c.library.sessions.end_session(sid)
    assert c.library.saves.read_sram(1, c.game) == saved


@pytest.mark.parametrize("offered", [None, "broken"])
def test_a_session_whose_core_cant_be_listed_still_has_its_own(console, offered):
    c = console("dc", offered=offered)  # "broken": a list that makes no sense at all
    sid = c.library.sessions.start_session(c.game)["session"]["id"]
    assert c.seen[0]["core_options"]["reicast_per_content_vmus"] == "All VMUs"
    assert c.library.sessions.get_host(sid).save_file.name == "Alpha (USA).A1.bin"


@pytest.mark.parametrize("offered", ["all", None])
def test_a_session_shares_one_when_the_admin_wants_that(console, offered):
    c = console("dc", chosen={"reicast_per_content_vmus": "disabled"}, offered=offered)
    sid = c.library.sessions.start_session(c.game)["session"]["id"]
    assert c.seen[0]["core_options"]["reicast_per_content_vmus"] == "disabled"
    assert c.library.sessions.get_host(sid).save_file is None


def test_an_older_place_never_undoes_another_games_save_on_a_shared_unit(console):
    """the unit comes back with the state, as it was then, and the next save
    writes all of it"""
    c = console("dc", chosen={"reicast_per_content_vmus": "disabled"})
    saves, play = c.library.saves, c.library.sessions
    unit = _put(saves.saves_dir / "bios_staging" / "dc" / "dc" / "vmu_save_A1.bin", _unit(b"mine"))
    got = []
    for since in (None, None, b"another game's"):
        if since:
            _put(unit, _unit(since))
        started = play.start_session(c.game)
        got.append(started["toast"])
        play.pause_or_park(started["session"]["id"], park=True)
        state = saves.save_state(profile_id=1, game_id=c.game, core_id="flycast", core_version_hash="h",
                                 payload=b"state", kind="instant_resume")
        saves.note_left_with(state["id"], unit)
    assert got[:2] == [None, None] and got[2] == sessions.NEWER_SAVE_TOAST


def test_where_you_left_on_the_shared_units_is_gone_on_from(two_games, tmp_path):  # noqa: F811
    """no save of its own then, a copy of the shared one now: that isn't a newer save"""
    library, alpha, _ = two_games
    saves = library.saves
    _play(library, alpha)
    _put(tmp_path / "dc" / "vmu_save_A1.bin", _unit(b"everybody's"))
    state = saves.save_state(profile_id=1, game_id=alpha, core_id="flycast", core_version_hash="h", payload=b"state",
                             kind="instant_resume")
    saves.note_left_with(state["id"], saves.sram_file(1, alpha))  # how it was kept: no such file
    unit = _dc(saves, alpha, tmp_path)
    assert unit.is_file() and not saves.saved_since_left(1, alpha, unit)
    # left with its own: one saved since counts
    saves.note_left_with(state["id"], unit)
    assert not saves.saved_since_left(1, alpha, unit)
    _put(unit, _unit(b"saved, then the power went"))
    assert saves.saved_since_left(1, alpha, unit)
    # and a cartridge's first battery since is a newer save, as ever
    saves.note_left_with(state["id"], saves.sram_file(1, alpha))
    assert saves.saved_since_left(1, alpha, _put(saves.sram_file(1, alpha), b"battery"))
