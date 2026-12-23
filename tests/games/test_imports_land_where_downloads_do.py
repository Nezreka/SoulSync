"""An imported game goes where a download of it would, whole or not at all, and a
disc's sheet stays with its tracks however they arrive."""

from __future__ import annotations

import zipfile
from hashlib import md5, sha1
from pathlib import Path

import pytest

from core.games import cue_sheets, hashing, importer
from core.games.acquisition import GamesAcquisition
from core.games.organization import launch_files_by_disc
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for

ALPHA = "Alpha Quest (USA)"
ONE, TWO = b"TWIN-TRACK-ONE" * 64, b"TWIN-TRACK-TWO" * 64
CUE = ('FILE "twin 1.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
       'FILE "twin 2.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n')
FILES = {"twin 1.bin": ONE, "twin 2.bin": TWO, "twin.cue": CUE.encode()}


@pytest.fixture
def lib(library: GamesLibrary, tmp_path: Path) -> GamesLibrary:
    psx = library.db.upsert_system("psx", "Sony PlayStation", dat_source="redump")
    library.db.replace_system_catalog(psx, [{"name": "Twin (USA)", "region": "USA", "roms": [
        {"name": f"Twin (USA) (Track {n}).bin", "size": len(data), "sha1": sha1(data).hexdigest(),
         "md5": md5(data).hexdigest()} for n, data in ((1, ONE), (2, TWO))]}])
    (tmp_path / "games").mkdir()
    library.settings.update({"library_folder": str(tmp_path / "games")})
    return library


def inbox(tmp_path: Path, files: dict[str, bytes]) -> Path:
    folder = tmp_path / "in"
    folder.mkdir(exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return folder


def test_an_import_goes_into_its_consoles_folder(lib: GamesLibrary, tmp_path: Path) -> None:
    res = lib.run_import(inbox(tmp_path, {"alpha.sfc": rom_bytes_for(ALPHA)}), "snes")
    filed = tmp_path / "games" / "snes" / f"{ALPHA}.sfc"
    assert [i["filed_as"] for i in res["imported"]] == [str(filed)] and filed.is_file()
    # and the name you chose for downloads is the name it gets
    lib.settings.update({"organization_template": "$system_name/$title/$rom"})
    assert lib.run_import(inbox(tmp_path, {}), "snes")["counts"]["imported"] == 0


def test_a_game_filed_before_the_folders_is_not_filed_twice(lib: GamesLibrary, tmp_path: Path) -> None:
    src = inbox(tmp_path, {"alpha.sfc": rom_bytes_for(ALPHA)})
    importer.import_folder(lib.db, src, tmp_path / "games", "snes")  # flat, as it was
    res = lib.run_import(src, "snes")
    assert res["counts"]["imported"] == 0
    assert res["already_present"] == [str(tmp_path / "games" / f"{ALPHA}.sfc")]


def test_a_copy_cut_off_leaves_no_game_behind(lib: GamesLibrary, tmp_path: Path, monkeypatch) -> None:
    src = inbox(tmp_path, {"alpha.sfc": rom_bytes_for(ALPHA)})
    seen: list[str] = []

    def half(result, dest: Path) -> None:
        dest.write_bytes(b"half")
        seen.extend(p.name for p in dest.parent.iterdir())
        raise OSError("the share went away")

    monkeypatch.setattr(importer, "_extract", half)
    assert lib.run_import(src, "snes")["counts"]["failed"] == 1
    # never under the game's own name, not even for a moment
    assert seen == [f"{ALPHA}.sfc.part"] and not list((tmp_path / "games" / "snes").iterdir())


@pytest.mark.parametrize("packed", [False, True])
def test_an_imported_disc_keeps_its_sheet(lib: GamesLibrary, tmp_path: Path, packed: bool) -> None:
    if packed:
        folder = inbox(tmp_path, {})
        with zipfile.ZipFile(folder / "Twin.zip", "w") as zf:
            for name, data in FILES.items():
                zf.writestr(f"Twin/{name}", data)
    else:
        folder = inbox(tmp_path, FILES)
    lib.run_import(folder, "psx")
    check_disc(lib, tmp_path)


@pytest.mark.parametrize("packed", [False, True])
def test_a_downloaded_disc_keeps_its_sheet(lib: GamesLibrary, tmp_path: Path, packed: bool) -> None:
    src = tmp_path / "dl"
    src.mkdir()
    if packed:
        with zipfile.ZipFile(src / "Twin.zip", "w") as zf:
            for name, data in FILES.items():
                zf.writestr(name, data)
    else:
        for name, data in FILES.items():
            (src / name).write_bytes(data)
    gid = next(g["id"] for g in lib.db.list_games() if g["name"] == "Twin (USA)")
    acq = GamesAcquisition(lib.db, lib.settings, torrent_remover=lambda *a, **k: True)
    row = lib.db.create_download({"game_id": gid, "system_code": "psx", "source": "torrent",
                                  "release_title": "Twin", "ref_key": "t:1", "client_ref": "x",
                                  "status": "downloading"})
    assert acq.verify_and_file_download(row["id"], src)["outcome"] == "verified_and_filed"
    check_disc(lib, tmp_path)


def check_disc(lib: GamesLibrary, tmp_path: Path) -> None:
    gid = next(g["id"] for g in lib.db.list_games() if g["name"] == "Twin (USA)")
    [cue] = launch_files_by_disc(lib.db, gid)
    assert cue == tmp_path / "games" / "psx" / "Twin (USA).cue"
    assert cue_sheets.track_names(cue.read_text()) == ["Twin (USA) (Track 1).bin", "Twin (USA) (Track 2).bin"]
    assert lib.db.game_is_owned(gid)


def test_a_gdi_is_renamed_like_a_cue() -> None:
    text = '2\n1 0 4 2352 track01.bin 0\n2 45000 0 2352 "track 02.raw" 0\n'
    out = cue_sheets.rewrite(text, {"track01.bin": "Dream (Track 1).bin", "track 02.raw": "Dream (Track 2).bin"})
    assert out.splitlines() == ["2", '1 0 4 2352 "Dream (Track 1).bin" 0', '2 45000 0 2352 "Dream (Track 2).bin" 0']


def test_a_7z_of_many_tracks_is_unpacked_once(tmp_path: Path, monkeypatch) -> None:
    runs: list[Path] = []

    def unpack(path: Path, to: Path) -> None:
        runs.append(to)
        for name, data in FILES.items():
            (to / name).write_bytes(data)

    monkeypatch.setattr(hashing, "extract_7z_all", unpack)
    pack = tmp_path / "Twin.7z"
    pack.write_bytes(b"7z")
    with hashing.keep_7z_open():
        assert len(hashing.hash_7z_candidate(pack, "psx")[0]) == 3
        for name in FILES:
            hashing.extract_7z_member(pack, name, tmp_path / name)
        other = tmp_path / "Other.7z"
        other.write_bytes(b"7z!")
        hashing.extract_7z_member(other, "twin.cue", tmp_path / "o")
        assert len(runs) == 2 and not runs[0].exists()  # only the last one takes up room
    assert not runs[1].exists() and (tmp_path / "twin 2.bin").read_bytes() == TWO
