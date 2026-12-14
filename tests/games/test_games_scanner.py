"""Tests for hash identification and classification (games P0 gate).

The gate from docs/design-games.md §11: a known SNES No-Intro set
identifies at 100% for verified dumps, and unknown files are classified
— never silently mismatched. All fixtures are synthetic (see
conftest.py); the "known set" is the synthetic DAT's three games.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from core.games.scanner import (
    STATUS_BAD_DUMP,
    STATUS_HACK,
    STATUS_TRAINED,
    STATUS_TRANSLATION,
    STATUS_UNKNOWN,
    STATUS_VERIFIED,
)
from core.games.service import GamesLibrary
from tests.games.conftest import SYNTHETIC_GAMES, make_rom_bytes, rom_bytes_for


def _write(folder: Path, name: str, data: bytes) -> Path:
    path = folder / name
    path.write_bytes(data)
    return path


def _by_entry(results, entry_name: str):
    matches = [r for r in results if r.entry_name == entry_name]
    assert len(matches) == 1, f"expected exactly one result for {entry_name}"
    return matches[0]


def test_known_set_identifies_at_100_percent(library: GamesLibrary, tmp_path: Path) -> None:
    """The P0 gate: every DAT-listed file verifies, by hash alone."""
    folder = tmp_path / "roms"
    folder.mkdir()
    for game_name, rom_name, _seed, _size in SYNTHETIC_GAMES:
        # Deliberately scrambled filenames: identity must come from the
        # hash, never the name.
        _write(folder, f"loose {rom_name}", rom_bytes_for(game_name))
    results = library.scan(folder)
    assert len(results) == len(SYNTHETIC_GAMES)
    assert all(r.status == STATUS_VERIFIED for r in results)
    assert {r.game_name for r in results} == {g[0] for g in SYNTHETIC_GAMES}
    beta = _by_entry(results, "loose Beta Saga (Europe) (Rev 1).sfc")
    assert beta.region == "Europe"
    assert beta.revision == "Rev 1"


def test_headered_variant_identifies(library: GamesLibrary, tmp_path: Path) -> None:
    """A 512-byte copier header does not break identification."""
    folder = tmp_path / "roms"
    folder.mkdir()
    header = make_rom_bytes(99, 512)
    _write(folder, "Alpha Quest (USA).sfc", header + rom_bytes_for("Alpha Quest (USA)"))
    result = _by_entry(library.scan(folder), "Alpha Quest (USA).sfc")
    assert result.status == STATUS_VERIFIED
    assert result.game_name == "Alpha Quest (USA)"
    assert result.header_stripped is True


def test_zipped_variant_identifies(library: GamesLibrary, tmp_path: Path) -> None:
    """The hash of the contained file identifies a zipped rom."""
    folder = tmp_path / "roms"
    folder.mkdir()
    with zipfile.ZipFile(folder / "some download.zip", "w") as archive:
        archive.writestr("Gamma Kart (Japan).sfc", rom_bytes_for("Gamma Kart (Japan)"))
    result = _by_entry(library.scan(folder), "Gamma Kart (Japan).sfc")
    assert result.status == STATUS_VERIFIED
    assert result.game_name == "Gamma Kart (Japan)"


def test_unknown_file_classifies_unknown(library: GamesLibrary, tmp_path: Path) -> None:
    folder = tmp_path / "roms"
    folder.mkdir()
    _write(folder, "Mystery Game.sfc", make_rom_bytes(7, 32768))
    result = _by_entry(library.scan(folder), "Mystery Game.sfc")
    assert result.status == STATUS_UNKNOWN
    assert result.game_name is None


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("Some Game [b1].sfc", STATUS_BAD_DUMP),
        ("Some Game [h].sfc", STATUS_HACK),
        ("Some Game [h1].sfc", STATUS_HACK),
        ("Some Game [T+Eng1.00].sfc", STATUS_TRANSLATION),
        ("Some Game [T-Eng].sfc", STATUS_TRANSLATION),
        ("Some Game [t].sfc", STATUS_TRAINED),
        ("Some Game [t1].sfc", STATUS_TRAINED),
        ("Some Game [t2].sfc", STATUS_TRAINED),
    ],
)
def test_marker_files_classify(library: GamesLibrary, tmp_path: Path, filename: str, expected: str) -> None:
    folder = tmp_path / "roms"
    folder.mkdir()
    _write(folder, filename, make_rom_bytes(8, 32768))
    result = _by_entry(library.scan(folder), filename)
    assert result.status == expected
    assert result.game_name is None


def test_catalog_name_with_wrong_hash_is_bad_dump(library: GamesLibrary, tmp_path: Path) -> None:
    """Right name, wrong bytes: a bad dump, never a silent match."""
    folder = tmp_path / "roms"
    folder.mkdir()
    _write(folder, "Alpha Quest (USA).sfc", make_rom_bytes(42, 65536))
    result = _by_entry(library.scan(folder), "Alpha Quest (USA).sfc")
    assert result.status == STATUS_BAD_DUMP
    assert result.game_name is None


def test_scan_without_catalog_raises(tmp_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "empty.db"))
    folder = tmp_path / "roms"
    folder.mkdir()
    with pytest.raises(ValueError):
        lib.scan(folder)
