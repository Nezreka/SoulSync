"""Tests for import/organize (games P0).

Verified dumps land in the library under their canonical DAT names;
classified files are reported and left alone — import never files an
unverified dump under a canonical name.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from core.games.scanner import STATUS_BAD_DUMP, STATUS_UNKNOWN
from core.games.service import GamesLibrary
from tests.games.conftest import SYNTHETIC_GAMES, make_rom_bytes, rom_bytes_for


def _mixed_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "loose"
    folder.mkdir()
    for game_name, _rom_name, _seed, _size in SYNTHETIC_GAMES:
        (folder / f"loose {game_name}.sfc").write_bytes(rom_bytes_for(game_name))
    (folder / "Mystery Game.sfc").write_bytes(make_rom_bytes(7, 32768))
    (folder / "Alpha Quest (USA).sfc").write_bytes(make_rom_bytes(42, 65536))  # right name, wrong bytes
    return folder


def test_import_files_verified_under_canonical_names(library: GamesLibrary, tmp_path: Path) -> None:
    source = _mixed_folder(tmp_path)
    library_root = tmp_path / "library"
    report = library.import_folder(source, library_root)

    assert len(report.imported) == len(SYNTHETIC_GAMES)
    for game_name, rom_name, _seed, _size in SYNTHETIC_GAMES:
        dest = library_root / rom_name
        assert dest.exists()
        assert dest.read_bytes() == rom_bytes_for(game_name)

    skipped = {r.entry_name: r.status for r in report.skipped}
    assert skipped == {
        "Mystery Game.sfc": STATUS_UNKNOWN,
        "Alpha Quest (USA).sfc": STATUS_BAD_DUMP,
    }
    # The bad dump must not have overwritten the verified Alpha Quest.
    assert (library_root / "Alpha Quest (USA).sfc").read_bytes() == rom_bytes_for("Alpha Quest (USA)")


def test_import_extracts_zipped_rom_to_canonical_name(library: GamesLibrary, tmp_path: Path) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    with zipfile.ZipFile(source / "gamma.zip", "w") as archive:
        archive.writestr("Gamma Kart (Japan).sfc", rom_bytes_for("Gamma Kart (Japan)"))
    library_root = tmp_path / "library"
    report = library.import_folder(source, library_root)
    assert len(report.imported) == 1
    dest = library_root / "Gamma Kart (Japan).sfc"
    assert dest.read_bytes() == rom_bytes_for("Gamma Kart (Japan)")


def test_reimport_reports_already_present(library: GamesLibrary, tmp_path: Path) -> None:
    source = _mixed_folder(tmp_path)
    library_root = tmp_path / "library"
    library.import_folder(source, library_root)
    second = library.import_folder(source, library_root)
    assert second.imported == []
    assert len(second.already_present) == len(SYNTHETIC_GAMES)
