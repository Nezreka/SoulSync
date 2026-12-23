"""A disc indexed inside a zip or 7z: its sheet and its tracks are unpacked
together, once, and an unpacked copy nobody plays gives its room back."""

from __future__ import annotations

import os
import shutil
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games import cue_sheets, organization
from core.games.settings import SYSTEMS_3D
from core.games.systems import SYSTEM_SPECS

CUE = 'FILE "Twin (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\nFILE "Twin (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n'
GDI = '2\n1 0 4 2352 "Dream (Track 1).bin" 0\n2 45000 0 2352 track02.raw 0\n'
DISC = {"Twin.cue": CUE.encode(), "Twin (Track 1).bin": b"one", "Twin (Track 2).bin": b"two"}


def pack(tmp_path: Path, files: dict[str, bytes], folder: str = "") -> Path:
    path = tmp_path / "share" / "Twin.zip"
    path.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(folder + name, data)
    return path


def launch(path: Path, members: list[str], cache: Path) -> list[Path]:
    rows = [{"path": str(path), "archive_member": m, "disc_number": 1, "rom_name": m} for m in members]
    return organization.launch_files_by_disc(
        SimpleNamespace(owned_files_for_set=lambda _: rows), 1, cache_dir=cache)


@pytest.mark.parametrize("folder", ["", "Twin (USA)/"])
@pytest.mark.parametrize("listed", [["Twin.cue", "Twin (Track 1).bin", "Twin (Track 2).bin"],
                                    ["Twin (Track 1).bin", "Twin (Track 2).bin"]])
def test_a_zipped_disc_is_unpacked_whole(tmp_path: Path, folder: str, listed: list[str]) -> None:
    # catalogs that list only the tracks still start from the sheet
    path = pack(tmp_path, {**DISC, "readme.txt": b"x"}, folder)
    [cue] = launch(path, [folder + m for m in listed], tmp_path / "cache")
    assert cue.name == "Twin.cue"
    assert {p.name: p.read_bytes() for p in cue.parent.iterdir()} == DISC
    assert os.listdir(path.parent) == ["Twin.zip"]


def test_one_game_of_many_in_a_zip_comes_out_alone(tmp_path: Path) -> None:
    path = pack(tmp_path, {"a.sfc": b"a", "b.sfc": b"b", **DISC})
    [rom] = launch(path, ["b.sfc"], tmp_path / "cache")
    assert rom.read_bytes() == b"b" and [p.name for p in rom.parent.iterdir()] == ["b.sfc"]


def test_a_7z_is_unpacked_once_for_all_its_tracks(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "Twin.7z"
    path.write_bytes(b"7z")
    runs: list[Path] = []

    def unpack(archive: Path, to: Path) -> None:
        runs.append(archive)
        for name, data in DISC.items():
            (to / name).write_bytes(data)

    monkeypatch.setattr(organization, "extract_7z_all", unpack)
    [cue] = launch(path, list(DISC), tmp_path / "cache")
    assert cue.name == "Twin.cue" and (cue.parent / "Twin (Track 2).bin").is_file()
    launch(path, list(DISC), tmp_path / "cache")
    assert runs == [path]


def test_a_member_never_leaves_the_cache(tmp_path: Path) -> None:
    path = pack(tmp_path, {"../../out.sfc": b"x"})
    [rom] = launch(path, ["../../out.sfc"], tmp_path / "cache")
    assert (tmp_path / "cache") in rom.parents and rom.read_bytes() == b"x"


def test_a_full_disk_is_said_in_words(tmp_path: Path, monkeypatch) -> None:
    path = pack(tmp_path, DISC)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(total=1, used=1, free=5))
    with pytest.raises(ValueError, match="isn't enough room on the server to unpack Twin.zip"):
        launch(path, ["Twin.cue"], tmp_path / "cache")


def test_an_unpacked_game_unplayed_for_a_month_goes(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    for name in ("0123456789abcdef", "fedcba9876543210", "somebody's folder"):
        (cache / name).mkdir(parents=True)
    (cache / "game_7.m3u").write_text("x")
    old = time.time() - 40 * 86400
    for name in ("0123456789abcdef", "somebody's folder", "game_7.m3u"):
        os.utime(cache / name, (old, old))
    launch(pack(tmp_path, DISC), ["Twin.cue"], cache)
    left = {p.name for p in cache.iterdir()}
    assert "0123456789abcdef" not in left
    assert {"fedcba9876543210", "somebody's folder", "game_7.m3u"} <= left


def test_a_gdi_names_its_tracks(tmp_path: Path) -> None:
    assert cue_sheets.track_names(GDI) == ["Dream (Track 1).bin", "track02.raw"]
    for name, data in (("disc.gdi", GDI.encode()), ("Dream (Track 1).bin", b"1"), ("track02.raw", b"2")):
        (tmp_path / name).write_bytes(data)
    assert cue_sheets.sheet_for(tmp_path / "track02.raw") == tmp_path / "disc.gdi"


def test_the_sheet_is_found_in_a_folder_of_hundreds(tmp_path: Path) -> None:
    for i in range(120):
        (tmp_path / f"Another {i:03d}.cue").write_text(f'FILE "Another {i:03d}.bin" BINARY\n')
    (tmp_path / "Twin.cue").write_text(CUE)
    (tmp_path / "zz.cue").write_text('FILE "odd name.bin" BINARY\n')
    assert cue_sheets.sheet_for(tmp_path / "Twin (Track 2).bin") == tmp_path / "Twin.cue"
    assert cue_sheets.sheet_for(tmp_path / "odd name.bin") == tmp_path / "zz.cue"


def test_the_3d_consoles_are_the_ones_the_library_knows() -> None:
    # "ps1" and "dreamcast" were listed, which no game is filed under: both got the 2D bitrate
    known = {s.code for s in SYSTEM_SPECS}
    assert SYSTEMS_3D - known <= {"wii", "3ds"}
    assert {"psx", "dc", "n64", "ps2", "gc", "psp", "saturn"} <= SYSTEMS_3D
