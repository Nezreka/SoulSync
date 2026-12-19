"""Tests for the P2 Games $-template organizer and multi-disc .m3u writer."""

from __future__ import annotations

import binascii
import hashlib
from pathlib import Path

import pytest

from core.games.hashing import RomHashes
from core.games.organization import file_verified_rom, maybe_write_multidisc_m3u, render_game_path
from core.games.scanner import STATUS_BAD_DUMP, STATUS_VERIFIED, ScanResult
from core.games.service import GamesLibrary
from tests.games.conftest import make_rom_bytes, rom_bytes_for


def test_default_template_files_into_per_system_subfolder(tmp_path: Path) -> None:
    dest = render_game_path(
        tmp_path / "library",
        system="snes",
        game_name="Super Mario World (USA)",
        rom_name="Super Mario World (USA).sfc",
        region="USA",
    )
    assert dest == (tmp_path / "library" / "snes" / "Super Mario World (USA).sfc").resolve()


def test_custom_template_tokens_colons_and_empty_brackets(tmp_path: Path) -> None:
    dest = render_game_path(
        tmp_path / "library",
        system="psx",
        game_name="Metal Gear Solid: Integral (USA) (Rev 1)",
        rom_name="Metal Gear Solid (USA) (Disc 1).chd",
        region="USA",
        revision="Rev 1",
        template="$system_name/$title ($region) [$revision]/$rom",
        colon_replacement="space_dash_space",
    )
    expected = (
        tmp_path
        / "library"
        / "Sony PlayStation"
        / "Metal Gear Solid - Integral (USA) [Rev 1]"
        / "Metal Gear Solid (USA) (Disc 1).chd"
    ).resolve()
    assert dest == expected

    # Empty revision drops empty [] cleanly.
    dest_no_rev = render_game_path(
        tmp_path / "library",
        system="snes",
        game_name="Chrono Trigger (USA)",
        rom_name="Chrono Trigger (USA).sfc",
        region="USA",
        revision=None,
        template="$system/$title ($region) [$revision]/$rom",
    )
    assert dest_no_rev == (
        tmp_path / "library" / "snes" / "Chrono Trigger (USA)" / "Chrono Trigger (USA).sfc"
    ).resolve()


def test_template_traversal_is_contained_inside_library_root(tmp_path: Path) -> None:
    lib_root = (tmp_path / "library").resolve()
    dest = render_game_path(
        lib_root,
        system="snes",
        game_name="Alpha Quest (USA)",
        rom_name="Alpha Quest (USA).sfc",
        template="../../escape/$system/$rom",
    )
    # '..' components are stripped and containment is guaranteed.
    dest.relative_to(lib_root)


def test_file_verified_rom_refuses_unverified_scan_result(tmp_path: Path, library: GamesLibrary) -> None:
    bad_file = tmp_path / "bad.sfc"
    bad_file.write_bytes(b"corrupt")
    result = ScanResult(
        path=bad_file,
        entry_name="bad.sfc",
        status=STATUS_BAD_DUMP,
        reason="hash mismatch",
    )
    with pytest.raises(ValueError, match="unverified"):
        file_verified_rom(library.db, result, tmp_path / "lib", "snes")
    assert not (tmp_path / "lib").exists()


def test_file_verified_rom_writes_and_records_owned(tmp_path: Path, library: GamesLibrary) -> None:
    raw = rom_bytes_for("Alpha Quest (USA)")
    src = tmp_path / "download" / "alpha.sfc"
    src.parent.mkdir(parents=True)
    src.write_bytes(raw)
    scanned = library.scan(src.parent, "snes")
    assert len(scanned) == 1 and scanned[0].status == STATUS_VERIFIED

    dest, already = file_verified_rom(
        library.db,
        scanned[0],
        tmp_path / "library",
        "snes",
        template="$system/$rom",
    )
    assert already is False
    assert dest == (tmp_path / "library" / "snes" / "Alpha Quest (USA).sfc").resolve()
    assert dest.read_bytes() == raw
    assert library.game_is_owned(scanned[0].game_id) is True


def test_multidisc_generates_unified_m3u(tmp_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games.db"))
    sys_id = lib.db.upsert_system("psx", "Sony PlayStation", dat_source="redump")
    d1 = make_rom_bytes(11, 4096)
    d2 = make_rom_bytes(12, 4096)
    lib.db.replace_system_catalog(sys_id, [{
        "name": "Final Fantasy VII (USA)",
        "region": "USA",
        "revision": None,
        "roms": [
            {
                "name": "Final Fantasy VII (USA) (Disc 1).chd",
                "size": len(d1),
                "crc32": f"{binascii.crc32(d1) & 0xFFFFFFFF:08x}",
                "md5": hashlib.md5(d1).hexdigest(),
                "sha1": hashlib.sha1(d1).hexdigest(),
            },
            {
                "name": "Final Fantasy VII (USA) (Disc 2).chd",
                "size": len(d2),
                "crc32": f"{binascii.crc32(d2) & 0xFFFFFFFF:08x}",
                "md5": hashlib.md5(d2).hexdigest(),
                "sha1": hashlib.sha1(d2).hexdigest(),
            },
        ],
    }])
    game = lib.db.list_games(sys_id)[0]
    roms = lib.db.roms_for_game(game["id"])

    dl_dir = tmp_path / "dl"
    dl_dir.mkdir()
    p1 = dl_dir / "disc1.chd"
    p2 = dl_dir / "disc2.chd"
    p1.write_bytes(d1)
    p2.write_bytes(d2)

    # Filing disc 1 only: no .m3u yet, not fully owned.
    r1 = ScanResult(
        path=p1, entry_name=p1.name, status=STATUS_VERIFIED, reason="ok",
        game_name=game["name"], rom_name=roms[0]["name"],
        game_id=game["id"], rom_id=roms[0]["id"], region="USA",
        hashes=RomHashes(len(d1), roms[0]["crc32"], roms[0]["md5"], roms[0]["sha1"]),
    )
    file_verified_rom(lib.db, r1, tmp_path / "library", "psx")
    assert lib.game_is_owned(game["id"]) is False
    assert maybe_write_multidisc_m3u(lib.db, game["id"]) is None

    # Filing disc 2: full set owned and unified .m3u generated.
    r2 = ScanResult(
        path=p2, entry_name=p2.name, status=STATUS_VERIFIED, reason="ok",
        game_name=game["name"], rom_name=roms[1]["name"],
        game_id=game["id"], rom_id=roms[1]["id"], region="USA",
        hashes=RomHashes(len(d2), roms[1]["crc32"], roms[1]["md5"], roms[1]["sha1"]),
    )
    dest2, _ = file_verified_rom(lib.db, r2, tmp_path / "library", "psx")
    assert lib.game_is_owned(game["id"]) is True
    m3u = dest2.parent / "Final Fantasy VII.m3u"
    assert m3u.is_file()
    assert m3u.read_text(encoding="utf-8").splitlines() == [
        "Final Fantasy VII (USA) (Disc 1).chd",
        "Final Fantasy VII (USA) (Disc 2).chd",
    ]
