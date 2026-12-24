"""What a game saves on when its console keeps the saves, not the cartridge: a
PlayStation 2's memory card, a Dreamcast's memory units, a Sega CD's own 8 KB.

The cores share one between all games, like a console with a single card in
it. It fills up and then nobody saves, and a Dreamcast's is part of every save
state: going back to where you left one game undid what the others had saved
since. So each game gets its own, in the player's saves folder, in a file the
core names after the game's.
"""

from __future__ import annotations

import struct
from pathlib import Path

from core.games import ps2_card

#: by core, the settings that give each game its own: what they're set to, and
#: what has all games share one
_APART = {
    "lrps2": {"pcsx2_shared_memory_cards": ("disabled", "enabled")},
    "flycast": {
        "reicast_per_content_vmus": ("All VMUs", "disabled"),
        "flycast_per_content_vmus": ("All VMUs", "disabled"),
    },
    "genesis_plus_gx": {"genesis_plus_gx_system_bram": ("per game", "per bios")},
}

_BLOCK = 512
_VMU_BLOCKS = 256


def settings(core_id: str) -> dict[str, str]:
    """what the core is asked for, so each game has its own"""
    return {key: own for key, (own, _shared) in _APART.get(core_id, {}).items()}


def apart(core_id: str, system: str, options: dict[str, str]) -> bool:
    """whether a game's save is its own with these settings: an admin can have
    a core share one between all games again"""
    asked = _APART.get(core_id)
    if asked is None or (core_id == "genesis_plus_gx" and system != "segacd"):
        return True  # a cartridge has its own battery
    # a core has one of these names, and nobody knows which when it couldn't be listed
    own = [options[key] != shared for key, (_own, shared) in asked.items() if key in options]
    return bool(own) and all(own)


def is_one(save: Path) -> bool:
    """whether this save is a console's memory, there and empty from a game's
    first start"""
    return save.suffix in (".ps2", ".bin", ".brm")


def has_saves(save: Path, data: bytes) -> bool:
    """whether a game has saved in this file"""
    if save.suffix == ".ps2":
        return ps2_card.has_saves(data)
    if save.suffix == ".bin":
        return _vmu_has_saves(data)
    if save.suffix == ".brm":
        return any(data[:-64])  # the end says how much room there is
    return True


def _vmu_has_saves(data: bytes) -> bool:
    """the last block says where the list of files is, from that block down.
    an entry begins with what kind of file it is, 0 for none"""
    if len(data) != _VMU_BLOCKS * _BLOCK or data[-_BLOCK:16 - _BLOCK] != b"\x55" * 16:
        return False
    first, count = struct.unpack_from("<HH", data, len(data) - _BLOCK + 0x4A)
    if not count <= first < _VMU_BLOCKS:
        return False
    return any(data[(first - count + 1) * _BLOCK:(first + 1) * _BLOCK:32])


def other_units(save: Path) -> list[Path]:
    """the memory units in the other three controllers of a Dreamcast, beside
    the first one's"""
    if not save.name.endswith("A1.bin"):
        return []
    return [save.with_name(f"{save.name[:-6]}{port}1.bin") for port in "BCD"]


def in_every_state(core_id: str, system_dir: Path) -> Path | None:
    """the shared memory a save state of any of its games brings back as it was
    then: a Dreamcast's first unit. on the others a state leaves it alone"""
    return system_dir / "dc" / "vmu_save_A1.bin" if core_id == "flycast" else None


def shared_by_all(core_id: str, system: str, system_dir: Path, profile_dir: Path, region: str) -> Path | None:
    """the one all games saved in before each had its own"""
    found: list[Path] = []
    if core_id == "lrps2":
        found = [system_dir / "pcsx2" / "memcards" / "Mcd001.ps2"]
    elif unit := in_every_state(core_id, system_dir):
        found = [unit]
    elif system == "segacd":
        # scd_U, scd_E or scd_J, by the disc's region: the game's says it mostly
        found = sorted(profile_dir.glob("scd_?.brm"), reverse=True,
                       key=lambda p: (p.stem[-1] == region[:1], p.stat().st_mtime))
    return next((f for f in found if f.is_file()), None)
