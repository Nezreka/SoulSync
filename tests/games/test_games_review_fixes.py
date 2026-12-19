"""Regression tests for the P0 hostile-review fixes.

Each test pins one reviewed defect: strongest-hash identity semantics,
zip entry identity through import, DAT rom-name path safety, per-entry
failure isolation, empty/duplicate DAT handling, header handling on
filed copies, and per-file import error isolation. Synthetic fixtures
only, like the rest of tests/games/.
"""

from __future__ import annotations

import binascii
import hashlib
import io
import shutil
import warnings
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from core.games.dat import parse_dat
from core.games.scanner import STATUS_UNKNOWN, STATUS_VERIFIED
from core.games.service import GamesLibrary
from tests.games.conftest import make_rom_bytes, rom_bytes_for

_HEADER_NAME = "Nintendo - Super Nintendo Entertainment System"


def _hashes(data: bytes) -> dict:
    return {
        "crc32": f"{binascii.crc32(data) & 0xFFFFFFFF:08x}",
        "md5": hashlib.md5(data).hexdigest(),
        "sha1": hashlib.sha1(data).hexdigest(),
    }


def _dat_xml(entries: list[tuple[str, str, bytes]]) -> str:
    """A DAT xml string from (game name, rom name, rom bytes) entries."""
    datafile = ET.Element("datafile")
    header = ET.SubElement(datafile, "header")
    ET.SubElement(header, "name").text = _HEADER_NAME
    for game_name, rom_name, data in entries:
        hashes = _hashes(data)
        game = ET.SubElement(datafile, "game", {"name": game_name})
        ET.SubElement(game, "rom", {
            "name": rom_name,
            "size": str(len(data)),
            "crc": hashes["crc32"],
            "md5": hashes["md5"],
            "sha1": hashes["sha1"],
        })
    return ET.tostring(datafile, encoding="unicode", xml_declaration=True)


def _ingest(tmp_path: Path, entries: list[tuple[str, str, bytes]]) -> GamesLibrary:
    dat = tmp_path / "custom.dat"
    dat.write_text(_dat_xml(entries), encoding="utf-8")
    lib = GamesLibrary(str(tmp_path / "games.db"))
    lib.ingest_dat(dat)
    return lib


# ── H1: the strongest hash decides; weaker hashes never rescue ──────

_ALPHA = rom_bytes_for("Alpha Quest (USA)")
_BETA = rom_bytes_for("Beta Saga (Europe) (Rev 1)")
_TWO_GAME_ENTRIES = [
    ("Alpha Quest (USA)", "Alpha Quest (USA).sfc", _ALPHA),
    ("Beta Saga (Europe) (Rev 1)", "Beta Saga (Europe) (Rev 1).sfc", _BETA),
]


def test_find_rom_unknown_sha1_not_rescued_by_crc(tmp_path: Path) -> None:
    """SHA1 unknown to the catalog + a real rom's CRC32/size = no match."""
    lib = _ingest(tmp_path, _TWO_GAME_ENTRIES)
    system_id = lib.db.system_id_for_code("snes")
    alpha = _hashes(_ALPHA)
    stranger = _hashes(make_rom_bytes(77, len(_ALPHA)))
    assert lib.db.find_rom(
        system_id, sha1=stranger["sha1"], md5=stranger["md5"],
        crc32=alpha["crc32"], size=len(_ALPHA),
    ) is None


def test_find_rom_disagreeing_hashes_do_not_verify(tmp_path: Path) -> None:
    """A row found by SHA1 is vetoed by an MD5 (or size) that disagrees."""
    lib = _ingest(tmp_path, _TWO_GAME_ENTRIES)
    system_id = lib.db.system_id_for_code("snes")
    alpha, beta = _hashes(_ALPHA), _hashes(_BETA)
    assert lib.db.find_rom(
        system_id, sha1=alpha["sha1"], md5=beta["md5"],
        crc32=alpha["crc32"], size=len(_ALPHA),
    ) is None
    assert lib.db.find_rom(
        system_id, sha1=alpha["sha1"], md5=alpha["md5"],
        crc32=alpha["crc32"], size=len(_ALPHA) + 1,
    ) is None
    # MD5 decides when no SHA1 is carried — and can veto the same way.
    assert lib.db.find_rom(
        system_id, md5=beta["md5"], crc32=alpha["crc32"], size=len(_ALPHA),
    ) is None


def test_find_rom_crc_only_and_full_agreement_still_match(tmp_path: Path) -> None:
    """CRC32+size alone still identifies (some DATs carry only CRCs)."""
    lib = _ingest(tmp_path, _TWO_GAME_ENTRIES)
    system_id = lib.db.system_id_for_code("snes")
    alpha = _hashes(_ALPHA)
    by_crc = lib.db.find_rom(system_id, crc32=alpha["crc32"], size=len(_ALPHA))
    assert by_crc is not None and by_crc["game_name"] == "Alpha Quest (USA)"
    full = lib.db.find_rom(
        system_id, sha1=alpha["sha1"], md5=alpha["md5"],
        crc32=alpha["crc32"], size=len(_ALPHA),
    )
    assert full is not None and full["rom_name"] == "Alpha Quest (USA).sfc"


def test_find_rom_shared_hash_attribution_is_deterministic(tmp_path: Path) -> None:
    """Two games listing the same dump: the same row wins every time."""
    lib = _ingest(tmp_path, [
        ("First Listing (USA)", "First Listing (USA).sfc", _ALPHA),
        ("Second Listing (USA)", "Second Listing (USA).sfc", _ALPHA),
    ])
    system_id = lib.db.system_id_for_code("snes")
    alpha = _hashes(_ALPHA)
    results = {
        lib.db.find_rom(system_id, sha1=alpha["sha1"])["game_name"] for _ in range(5)
    }
    assert results == {"First Listing (USA)"}


# ── H3 / M2 / L5: ingest refuses dangerous or degenerate DATs ───────

@pytest.mark.parametrize("evil_name", ["../evil.sfc", "sub/rom.sfc", "/abs/rom.sfc", "..\\evil.sfc"])
def test_ingest_rejects_non_bare_rom_names(tmp_path: Path, evil_name: str) -> None:
    dat = tmp_path / "evil.dat"
    dat.write_text(_dat_xml([("Game (USA)", evil_name, _ALPHA)]), encoding="utf-8")
    lib = GamesLibrary(str(tmp_path / "games.db"))
    with pytest.raises(ValueError):
        lib.ingest_dat(dat)
    # The DB layer refuses the same names even when called directly.
    system_id = lib.db.upsert_system("snes", _HEADER_NAME)
    with pytest.raises(ValueError):
        lib.db.replace_system_catalog(system_id, [{
            "name": "Game (USA)", "region": "USA", "revision": None,
            "roms": [{"name": evil_name, "size": 1, "crc32": None, "md5": None, "sha1": None}],
        }])


def test_empty_dat_refused_and_catalog_survives(tmp_path: Path, dat_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games.db"))
    lib.ingest_dat(dat_path)
    empty = tmp_path / "empty.dat"
    empty.write_text(_dat_xml([]), encoding="utf-8")
    with pytest.raises(ValueError):
        parse_dat(empty)
    with pytest.raises(ValueError):
        lib.ingest_dat(empty)
    assert lib.catalog_counts("snes") == {"games": 3, "roms": 3}
    system_id = lib.db.system_id_for_code("snes")
    with pytest.raises(ValueError):
        lib.db.replace_system_catalog(system_id, [])


def test_duplicate_names_in_dat_raise_valueerror(tmp_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games.db"))
    dup_games = tmp_path / "dup.dat"
    dup_games.write_text(_dat_xml([
        ("Same Game (USA)", "a.sfc", _ALPHA),
        ("Same Game (USA)", "b.sfc", _BETA),
    ]), encoding="utf-8")
    with pytest.raises(ValueError):
        lib.ingest_dat(dup_games)
    assert lib.catalog_counts("snes") == {"games": 0, "roms": 0}


# ── H2: import files the exact zip entry the scanner hashed ─────────

def test_import_with_duplicate_zip_entry_names(library: GamesLibrary, tmp_path: Path) -> None:
    """First entry verified, second same-named entry junk: file entry one."""
    source = tmp_path / "loose"
    source.mkdir()
    gamma = rom_bytes_for("Gamma Kart (Japan)")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns on the duplicate name
        with zipfile.ZipFile(source / "gamma.zip", "w") as archive:
            archive.writestr("Gamma Kart (Japan).sfc", gamma)
            archive.writestr("Gamma Kart (Japan).sfc", make_rom_bytes(42, len(gamma)))
    report = library.import_folder(source, tmp_path / "library")
    assert len(report.imported) == 1
    assert report.failed == []
    assert (tmp_path / "library" / "Gamma Kart (Japan).sfc").read_bytes() == gamma


# ── M1 / M3 / L8: streaming reads and per-entry failure isolation ───

def _zip_with_broken_first_entry(good_name: str, good_data: bytes) -> bytes:
    """Zip bytes whose first entry claims an unsupported compression (99)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("Broken.sfc", make_rom_bytes(5, 32768))
        archive.writestr(good_name, good_data)
    data = bytearray(buffer.getvalue())
    assert data[0:4] == b"PK\x03\x04"
    data[8:10] = (99).to_bytes(2, "little")  # local header, first entry
    central = data.find(b"PK\x01\x02")
    data[central + 10:central + 12] = (99).to_bytes(2, "little")  # central dir, first entry
    return bytes(data)


def test_bad_zip_entry_classifies_unknown_and_scan_continues(
    library: GamesLibrary, tmp_path: Path,
) -> None:
    folder = tmp_path / "roms"
    folder.mkdir()
    gamma = rom_bytes_for("Gamma Kart (Japan)")
    (folder / "mixed.zip").write_bytes(_zip_with_broken_first_entry("Gamma Kart (Japan).sfc", gamma))
    results = library.scan(folder)
    by_entry = {r.entry_name: r for r in results}
    assert by_entry["Gamma Kart (Japan).sfc"].status == STATUS_VERIFIED
    broken = by_entry["Broken.sfc"]
    assert broken.status == STATUS_UNKNOWN
    assert "could not be read or hashed" in broken.reason


def test_hashing_and_import_never_read_whole_entries(
    library: GamesLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ZipFile.read (whole-entry materialisation) is never called."""

    def _boom(self: zipfile.ZipFile, *args: object, **kwargs: object) -> bytes:
        raise AssertionError("ZipFile.read must not be used — stream entries")

    monkeypatch.setattr(zipfile.ZipFile, "read", _boom)
    source = tmp_path / "loose"
    source.mkdir()
    with zipfile.ZipFile(source / "gamma.zip", "w") as archive:
        archive.writestr("Gamma Kart (Japan).sfc", rom_bytes_for("Gamma Kart (Japan)"))
    results = library.scan(source)
    assert [r.status for r in results] == [STATUS_VERIFIED]
    report = library.import_folder(source, tmp_path / "library")
    assert len(report.imported) == 1
    assert report.failed == []


# ── L1 / L8: headered dumps — filed bytes and the truthful flag ─────

def test_import_files_headered_dump_without_header(library: GamesLibrary, tmp_path: Path) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    header = make_rom_bytes(99, 512)
    (source / "headered.sfc").write_bytes(header + rom_bytes_for("Alpha Quest (USA)"))
    report = library.import_folder(source, tmp_path / "library")
    assert len(report.imported) == 1
    dest = tmp_path / "library" / "Alpha Quest (USA).sfc"
    assert dest.read_bytes() == rom_bytes_for("Alpha Quest (USA)")


def test_headered_entry_in_zip_files_without_header(library: GamesLibrary, tmp_path: Path) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    header = make_rom_bytes(98, 512)
    with zipfile.ZipFile(source / "gamma.zip", "w") as archive:
        archive.writestr("Gamma Kart (Japan).sfc", header + rom_bytes_for("Gamma Kart (Japan)"))
    report = library.import_folder(source, tmp_path / "library")
    assert len(report.imported) == 1
    dest = tmp_path / "library" / "Gamma Kart (Japan).sfc"
    assert dest.read_bytes() == rom_bytes_for("Gamma Kart (Japan)")


def test_dat_listing_headered_dump_matches_raw_and_keeps_header(tmp_path: Path) -> None:
    """When the DAT lists the headered dump itself, the raw attempt wins:
    header_stripped reports False and import files the bytes as-is."""
    headered = make_rom_bytes(99, 512) + _ALPHA
    lib = _ingest(tmp_path, [("Alpha Quest (USA)", "Alpha Quest (USA).sfc", headered)])
    folder = tmp_path / "roms"
    folder.mkdir()
    (folder / "dump.sfc").write_bytes(headered)
    (result,) = lib.scan(folder)
    assert result.status == STATUS_VERIFIED
    assert result.header_stripped is False
    report = lib.import_folder(folder, tmp_path / "library")
    assert len(report.imported) == 1
    assert (tmp_path / "library" / "Alpha Quest (USA).sfc").read_bytes() == headered


# ── L2 / L4: scan target validation and import error isolation ─────

def test_scan_nonexistent_folder_raises(library: GamesLibrary, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        library.scan(tmp_path / "no such folder")


def test_import_isolates_a_failing_copy(
    library: GamesLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    for game_name in ("Alpha Quest (USA)", "Beta Saga (Europe) (Rev 1)", "Gamma Kart (Japan)"):
        (source / f"{game_name}.sfc").write_bytes(rom_bytes_for(game_name))

    real_copy = shutil.copyfileobj

    def flaky(src: object, dst: object, *args: object, **kwargs: object) -> None:
        if "Beta Saga" in str(getattr(src, "name", "")):
            raise OSError("disk full")
        real_copy(src, dst, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "copyfileobj", flaky)
    report = library.import_folder(source, tmp_path / "library")
    assert len(report.imported) == 2
    assert len(report.failed) == 1
    failed_result, reason = report.failed[0]
    assert failed_result.game_name == "Beta Saga (Europe) (Rev 1)"
    assert "disk full" in reason
    # The half-filed Beta copy must not linger in the library.
    assert not (tmp_path / "library" / "Beta Saga (Europe) (Rev 1).sfc").exists()
