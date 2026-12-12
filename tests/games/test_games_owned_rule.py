"""Tests for Boulder's owned rule (docs/design-games.md §3): a game is
owned only when ALL of its catalog roms are filed.

Multi-disc is the case that decides it: one disc of two is partial
progress (roms_owned / roms_total say so), never ownership. Dashboard
completeness counts fully-owned games only, with partial games as
their own count. Single-rom games behave exactly as before.
"""

from __future__ import annotations

import binascii
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from core.games.service import GamesLibrary
from tests.games.conftest import make_rom_bytes, rom_bytes_for

# (rom name, seed, size) for the two-disc game.
DUO_DISCS = [
    ("Duo Saga (Disc 1).sfc", 11, 65536),
    ("Duo Saga (Disc 2).sfc", 12, 65536),
]


def _duo_dat_xml() -> str:
    datafile = ET.Element("datafile")
    header = ET.SubElement(datafile, "header")
    ET.SubElement(header, "name").text = "Nintendo - Super Nintendo Entertainment System"
    ET.SubElement(header, "description").text = "Synthetic two-disc DAT"
    game = ET.SubElement(datafile, "game", {"name": "Duo Saga"})
    ET.SubElement(game, "description").text = "Duo Saga"
    for rom_name, seed, size in DUO_DISCS:
        data = make_rom_bytes(seed, size)
        ET.SubElement(game, "rom", {
            "name": rom_name,
            "size": str(len(data)),
            "crc": f"{binascii.crc32(data) & 0xFFFFFFFF:08x}",
            "md5": hashlib.md5(data).hexdigest(),
            "sha1": hashlib.sha1(data).hexdigest(),
        })
    return ET.tostring(datafile, encoding="unicode", xml_declaration=True)


@pytest.fixture()
def duo_library(tmp_path: Path) -> GamesLibrary:
    dat = tmp_path / "duo.dat"
    dat.write_text(_duo_dat_xml(), encoding="utf-8")
    lib = GamesLibrary(str(tmp_path / "games_library.db"))
    lib.ingest_dat(dat)
    return lib


def _duo_id(lib: GamesLibrary) -> int:
    return lib.search_catalog("Duo")[0]["id"]


def _file_disc(lib: GamesLibrary, disc_index: int) -> None:
    roms = lib.db.roms_for_game(_duo_id(lib))
    rom = roms[disc_index]
    lib.db.record_owned_file(rom["id"], f"/library/{rom['name']}", size=rom["size"])


def test_one_of_two_discs_is_partial_not_owned(duo_library: GamesLibrary) -> None:
    _file_disc(duo_library, 0)
    hit = duo_library.search_catalog("Duo")[0]
    assert hit["owned"] is False
    assert hit["roms_owned"] == 1
    assert hit["roms_total"] == 2
    assert duo_library.game_is_owned(_duo_id(duo_library)) is False
    detail = duo_library.game_detail(_duo_id(duo_library))
    assert detail["owned"] is False
    assert (detail["roms_owned"], detail["roms_total"]) == (1, 2)
    assert [rom["owned"] for rom in detail["roms"]] == [True, False]


def test_all_discs_filed_is_owned(duo_library: GamesLibrary) -> None:
    _file_disc(duo_library, 0)
    _file_disc(duo_library, 1)
    hit = duo_library.search_catalog("Duo")[0]
    assert hit["owned"] is True
    assert (hit["roms_owned"], hit["roms_total"]) == (2, 2)
    assert duo_library.game_is_owned(_duo_id(duo_library)) is True


def test_dashboard_counts_partial_separately(duo_library: GamesLibrary) -> None:
    _file_disc(duo_library, 0)
    dash = duo_library.dashboard()
    snes = dash["systems"][0]
    assert snes["games"] == 1
    assert snes["owned_games"] == 0
    assert snes["partial_games"] == 1
    assert snes["completeness"] == 0.0
    _file_disc(duo_library, 1)
    snes = duo_library.dashboard()["systems"][0]
    assert snes["owned_games"] == 1
    assert snes["partial_games"] == 0
    assert snes["completeness"] == 1.0


def test_owned_filter_treats_partial_as_missing(duo_library: GamesLibrary) -> None:
    _file_disc(duo_library, 0)
    missing = duo_library.library_page(owned=False)
    assert [item["name"] for item in missing["items"]] == ["Duo Saga"]
    owned = duo_library.library_page(owned=True)
    assert owned["items"] == [] and owned["total"] == 0


def test_importing_one_disc_then_both(duo_library: GamesLibrary, tmp_path: Path) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    (source / "disc1.bin").write_bytes(make_rom_bytes(11, 65536))
    root = tmp_path / "library"
    duo_library.import_folder(source, root)
    assert duo_library.game_is_owned(_duo_id(duo_library)) is False
    (source / "disc2.bin").write_bytes(make_rom_bytes(12, 65536))
    duo_library.import_folder(source, root)
    assert duo_library.game_is_owned(_duo_id(duo_library)) is True


def test_single_rom_game_unchanged(library: GamesLibrary, tmp_path: Path) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    library.import_folder(source, tmp_path / "library")
    hit = library.search_catalog("Alpha")[0]
    assert hit["owned"] is True
    assert (hit["roms_owned"], hit["roms_total"]) == (1, 1)


def test_zero_rom_game_is_never_owned(tmp_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games_library.db"))
    system_id = lib.db.upsert_system("snes", "Super Nintendo")
    lib.db.replace_system_catalog(system_id, [{"name": "Ghost Game", "roms": []}])
    hit = lib.search_catalog("Ghost")[0]
    assert hit["owned"] is False
    assert (hit["roms_owned"], hit["roms_total"]) == (0, 0)
    assert lib.game_is_owned(hit["id"]) is False
