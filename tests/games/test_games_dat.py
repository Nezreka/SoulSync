"""Tests for No-Intro DAT parsing and catalog ingestion (games P0).

The DAT is the catalog's source of truth (docs/design-games.md §3), so
these pin the parse: header → system code, game entries → rows, and the
region/revision facts carried in canonical No-Intro names.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.games.dat import parse_dat, parse_dat_name, system_code_for
from core.games.service import GamesLibrary
from tests.games.conftest import SYNTHETIC_GAMES


def test_parse_dat_reads_header_and_games(dat_path: Path) -> None:
    parsed = parse_dat(dat_path)
    assert parsed.system_name == "Nintendo - Super Nintendo Entertainment System"
    assert parsed.system_code == "snes"
    assert [g.name for g in parsed.games] == [g[0] for g in SYNTHETIC_GAMES]
    for game in parsed.games:
        assert len(game.roms) == 1
        rom = game.roms[0]
        assert rom.size and rom.size > 0
        assert rom.crc32 and len(rom.crc32) == 8
        assert rom.md5 and len(rom.md5) == 32
        assert rom.sha1 and len(rom.sha1) == 40


def test_parse_dat_extracts_region_and_revision(dat_path: Path) -> None:
    parsed = parse_dat(dat_path)
    by_name = {g.name: g for g in parsed.games}
    assert by_name["Alpha Quest (USA)"].region == "USA"
    assert by_name["Alpha Quest (USA)"].revision is None
    assert by_name["Beta Saga (Europe) (Rev 1)"].region == "Europe"
    assert by_name["Beta Saga (Europe) (Rev 1)"].revision == "Rev 1"
    assert by_name["Gamma Kart (Japan)"].region == "Japan"


def test_parse_dat_name_variants() -> None:
    assert parse_dat_name("Game (World)") == ("World", None)
    assert parse_dat_name("Game (USA) (Rev A)") == ("USA", "Rev A")
    assert parse_dat_name("Game") == (None, None)


def test_system_code_falls_back_to_slug() -> None:
    assert system_code_for("Nintendo - Super Nintendo Entertainment System") == "snes"
    assert system_code_for("Some Obscure System") == "some-obscure-system"


def test_parse_dat_rejects_non_dat(tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.dat"
    bogus.write_text("<datafile><game name='X'/></datafile>", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_dat(bogus)


def test_ingest_dat_populates_catalog(tmp_path: Path, dat_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games.db"))
    result = lib.ingest_dat(dat_path)
    assert result == {"system": "snes", "games": 3, "roms": 3}
    assert lib.catalog_counts("snes") == {"games": 3, "roms": 3}


def test_reingest_replaces_catalog(tmp_path: Path, dat_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games.db"))
    lib.ingest_dat(dat_path)
    lib.ingest_dat(dat_path)
    assert lib.catalog_counts("snes") == {"games": 3, "roms": 3}
