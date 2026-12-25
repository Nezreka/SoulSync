"""Synthetic fixtures for the games P0 tests.

No real ROMs and no real DATs: the ROM blobs are deterministic fake
bytes, and the SNES DAT is authored from those blobs' real hashes, so
identification has something true to find. The DAT header uses the real
No-Intro SNES header name so the system-code mapping is exercised.
"""

from __future__ import annotations

import binascii
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from core.games.cores import host_platform_key
from core.games.service import GamesLibrary


def make_rom_bytes(seed: int, size: int) -> bytes:
    """Deterministic stand-in ROM content of an exact size."""
    return bytes(((i * 31 + seed * 17) ^ (i >> 3)) % 256 for i in range(size))


# (game name, rom name, seed, size) — the whole synthetic known universe.
SYNTHETIC_GAMES = [
    ("Alpha Quest (USA)", "Alpha Quest (USA).sfc", 1, 65536),
    ("Beta Saga (Europe) (Rev 1)", "Beta Saga (Europe) (Rev 1).sfc", 2, 32768),
    ("Gamma Kart (Japan)", "Gamma Kart (Japan).sfc", 3, 131072),
]


# how a library for this computer starts: a core that doesn't isn't installed
CORE_MAGIC = {".dll": b"MZ", ".so": b"\x7fELF"}.get(host_platform_key()[2], b"\xcf\xfa\xed\xfe")


def rom_bytes_for(game_name: str) -> bytes:
    for name, _rom_name, seed, size in SYNTHETIC_GAMES:
        if name == game_name:
            return make_rom_bytes(seed, size)
    raise KeyError(game_name)


def build_dat_xml() -> str:
    datafile = ET.Element("datafile")
    header = ET.SubElement(datafile, "header")
    ET.SubElement(header, "name").text = "Nintendo - Super Nintendo Entertainment System"
    ET.SubElement(header, "description").text = "Synthetic test DAT"
    for game_name, rom_name, seed, size in SYNTHETIC_GAMES:
        data = make_rom_bytes(seed, size)
        game = ET.SubElement(datafile, "game", {"name": game_name})
        ET.SubElement(game, "description").text = game_name
        ET.SubElement(game, "rom", {
            "name": rom_name,
            "size": str(len(data)),
            "crc": f"{binascii.crc32(data) & 0xFFFFFFFF:08x}",
            "md5": hashlib.md5(data).hexdigest(),
            "sha1": hashlib.sha1(data).hexdigest(),
        })
    return ET.tostring(datafile, encoding="unicode", xml_declaration=True)


@pytest.fixture()
def dat_path(tmp_path: Path) -> Path:
    path = tmp_path / "Nintendo - Super Nintendo Entertainment System.dat"
    path.write_text(build_dat_xml(), encoding="utf-8")
    return path


@pytest.fixture()
def library(tmp_path: Path, dat_path: Path) -> GamesLibrary:
    lib = GamesLibrary(str(tmp_path / "games_library.db"))
    lib.ingest_dat(dat_path)
    return lib


@pytest.fixture(autouse=True)
def _no_live_shared_torrent_check(monkeypatch):
    """the stall give-up asks the live video and music databases whether they
    share a torrent before deleting its files: never from a test"""
    import core.games.acquisition as acq_mod

    monkeypatch.setattr(acq_mod, "default_shared_ref_check", lambda ref: False)


@pytest.fixture(autouse=True)
def _remote_play_counts_its_own(monkeypatch):
    """a test's fake PS5 stream never counts as one running in the next test
    (core.games.remote_hosts.streaming_session_count is process wide)"""
    import weakref

    import core.games.remote_hosts as RH
    monkeypatch.setattr(RH, "_managers", weakref.WeakSet())


@pytest.fixture(autouse=True)
def _no_real_game_host(monkeypatch):
    """a test's game session has no emulator behind it, on a computer that has
    the game host in services/emu_host/bin too, and nor has a core it installs"""
    from core.games import core_options
    from core.games.sessions import GamesSessionManager

    real = GamesSessionManager.__init__

    def without(self, *args, allow_native_host=False, **kw):
        real(self, *args, allow_native_host=allow_native_host, **kw)

    monkeypatch.setattr(GamesSessionManager, "__init__", without)
    monkeypatch.setattr(core_options, "read_ahead", lambda _path: None)
