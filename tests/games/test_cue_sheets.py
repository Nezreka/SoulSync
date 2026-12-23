"""A .cue goes with its tracks.

Many catalogs list a disc's tracks but not its cue sheet (the installed PS2
set has only Freekstyle (USA).bin), and a .cue is text any tool rewrites, so
its hash proves nothing. A sheet whose every track verified as one game is
that game's sheet: the import files it beside them, and a launch loads it.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from core.games import cue_sheets as C
from core.games.importer import import_folder
from core.games.organization import launch_files_by_disc
from core.games.service import GamesLibrary

TOMBA = b"TOMBA-DISC-BYTES" * 64
TRACK1 = b"TWIN-TRACK-ONE" * 64
TRACK2 = b"TWIN-TRACK-TWO" * 64


def _rom(name, data):
    return {"name": name, "size": len(data), "sha1": hashlib.sha1(data).hexdigest(),
            "md5": hashlib.md5(data).hexdigest()}


@pytest.fixture()
def lib(tmp_path):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    psx = lib.db.upsert_system("psx", "Sony PlayStation", dat_source="redump")
    lib.db.replace_system_catalog(psx, [
        # the catalog lists the tracks only, like the PS2 set does
        {"name": "Tomba! (USA)", "region": "USA", "roms": [_rom("Tomba! (USA).bin", TOMBA)]},
        {"name": "Twin (USA)", "region": "USA", "roms": [
            _rom("Twin (USA) (Track 1).bin", TRACK1), _rom("Twin (USA) (Track 2).bin", TRACK2)]},
    ])
    return lib


def _cue(*tracks):
    lines = []
    for i, t in enumerate(tracks, start=1):
        lines += [f'FILE "{t}" BINARY', f"  TRACK {i:02d} MODE2/2352", "    INDEX 01 00:00:00"]
    return "\n".join(lines) + "\n"


def test_a_sheet_reads_its_tracks():
    text = 'FILE "A (Track 1).bin" BINARY\r\n  TRACK 01 MODE2/2352\r\nFILE b.bin BINARY\r\n'
    assert C.track_names(text) == ["A (Track 1).bin", "b.bin"]
    assert C.rewrite(text, {"b.bin": "B (USA).bin"}).splitlines()[2] == 'FILE "B (USA).bin" BINARY'


def test_the_sheet_is_filed_beside_its_verified_track(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "tomba.bin").write_bytes(TOMBA)
    (src / "tomba.cue").write_text(_cue("tomba.bin"))
    report = import_folder(lib.db, src, tmp_path / "library", "psx")
    filed = {Path(d).name for _s, d in report.imported}
    assert filed == {"Tomba! (USA).bin", "Tomba! (USA).cue"}
    cue = tmp_path / "library" / "Tomba! (USA).cue"
    # the sheet names the track as it was filed
    assert C.track_names(cue.read_text()) == ["Tomba! (USA).bin"]
    assert not report.skipped


def test_a_multi_track_sheet_waits_for_every_track(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "t1.bin").write_bytes(TRACK1)
    (src / "t2.bin").write_bytes(b"not track two" * 50)   # a bad track 2
    (src / "twin.cue").write_text(_cue("t1.bin", "t2.bin"))
    report = import_folder(lib.db, src, tmp_path / "library", "psx")
    assert not (tmp_path / "library" / "Twin (USA).cue").exists()
    assert "twin.cue" in {r.path.name for r in report.skipped}


def test_a_sheet_naming_another_games_track_is_not_anyones(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "tomba.bin").write_bytes(TOMBA)
    (src / "t1.bin").write_bytes(TRACK1)
    (src / "mixed.cue").write_text(_cue("tomba.bin", "t1.bin"))
    report = import_folder(lib.db, src, tmp_path / "library", "psx")
    assert not list((tmp_path / "library").glob("*.cue"))
    assert "mixed.cue" in {r.path.name for r in report.skipped}


def test_a_sheet_that_climbs_out_of_its_folder_is_ignored(lib, tmp_path):
    src = tmp_path / "in"
    (src / "sub").mkdir(parents=True)
    (src / "tomba.bin").write_bytes(TOMBA)
    (src / "sub" / "x.cue").write_text(_cue("../tomba.bin"))
    report = import_folder(lib.db, src, tmp_path / "library", "psx")
    assert not list((tmp_path / "library").glob("*.cue"))
    assert "x.cue" in {r.path.name for r in report.skipped}


def test_the_preview_says_the_sheet_goes_with_its_game(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "tomba.bin").write_bytes(TOMBA)
    (src / "TOMBA.CUE").write_text(_cue("TOMBA.BIN"))   # names it in another case
    out = lib.preview_import(src, "psx")
    by_name = {i["filename"]: i for i in out["items"]}
    assert by_name["TOMBA.CUE"]["status"] == "sheet"
    assert by_name["TOMBA.CUE"]["game_name"] == "Tomba! (USA)"
    assert out["counts"]["sheet"] == 1


def test_a_reimport_finds_the_sheet_already_there(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "tomba.bin").write_bytes(TOMBA)
    (src / "tomba.cue").write_text(_cue("tomba.bin"))
    import_folder(lib.db, src, tmp_path / "library", "psx")
    again = import_folder(lib.db, src, tmp_path / "library", "psx")
    assert (tmp_path / "library" / "Tomba! (USA).cue") in again.already_present


def test_moving_from_the_inbox_takes_the_sheet_too(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "tomba.bin").write_bytes(TOMBA)
    (src / "tomba.cue").write_text(_cue("tomba.bin"))
    import_folder(lib.db, src, tmp_path / "library", "psx", move=True)
    assert not (src / "tomba.cue").exists() and not (src / "tomba.bin").exists()


def test_a_disc_owned_as_tracks_launches_from_its_sheet(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "tomba.bin").write_bytes(TOMBA)
    (src / "tomba.cue").write_text(_cue("tomba.bin"))
    import_folder(lib.db, src, tmp_path / "library", "psx")
    with lib.db.connect() as conn:
        gid = conn.execute("SELECT id FROM games WHERE name='Tomba! (USA)'").fetchone()[0]
    assert [p.name for p in launch_files_by_disc(lib.db, gid)] == ["Tomba! (USA).cue"]
    # without a sheet beside it, the track itself
    (tmp_path / "library" / "Tomba! (USA).cue").unlink()
    assert [p.name for p in launch_files_by_disc(lib.db, gid)] == ["Tomba! (USA).bin"]
