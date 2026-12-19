"""#2733 #2734 #2741 #2744: a ROM scan opens ROMs, not a frontend's artwork,
videos, manuals or a NAS's metadata, and a '[b]' in a picture's name never
makes it a bad dump."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

import core.games.hashing as hashing
from core.games.scan_filter import iter_rom_files, parse_exclusions
from core.games.scanner import scan_folder
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for


def _batocera(root: Path) -> None:
    (root / "images").mkdir(parents=True)
    (root / "videos").mkdir()
    (root / "manuals").mkdir()
    (root / "@eaDir").mkdir()
    (root / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    with zipfile.ZipFile(root / "Example [b].zip", "w") as z:
        z.writestr("Example [b].sfc", b"broken")
        z.writestr("Example [b]-boxart.png", b"png")
    for name in ("Example [b]-thumb.png", "Example [b]-manual.pdf", "Example [b]-video.mp4",
                 "gamelist.xml", "readme.txt", "Alpha Quest (USA).sfc@SynoEAStream", "._Alpha.sfc"):
        (root / name).write_bytes(b"x")
    (root / "images" / "Alpha-image.png").write_bytes(b"x")
    (root / "videos" / "Alpha.mp4").write_bytes(b"x")
    (root / "manuals" / "Alpha.pdf").write_bytes(b"x")
    (root / "@eaDir" / "Alpha.sfc").write_bytes(b"x")
    (root / "odd.dump").write_bytes(b"unknown ext stays a candidate")


def test_only_rom_candidates_are_walked(tmp_path: Path) -> None:
    _batocera(tmp_path)
    names = sorted(p.name for p in iter_rom_files(tmp_path))
    assert names == ["Alpha Quest (USA).sfc", "Example [b].zip", "odd.dump"]


def test_assets_never_count_as_bad_dumps_but_a_real_rom_still_does(
    tmp_path: Path, library: GamesLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "roms"
    _batocera(root)
    opened: list[str] = []
    real = hashing.hash_candidate

    def spy(path, system):
        opened.append(Path(path).name)
        return real(path, system)

    monkeypatch.setattr("core.games.scanner.hash_candidate", spy)
    results = scan_folder(library.db, root, "snes")
    assert sorted(opened) == ["Alpha Quest (USA).sfc", "Example [b].zip", "odd.dump"]
    bad = [r.entry_name for r in results if r.status == "bad_dump"]
    assert bad == ["Example [b].sfc"]  # the zipped boxart is skipped
    assert any(r.status == "verified" for r in results)


def test_user_exclusions_prune_folders_globs_and_extensions(tmp_path: Path) -> None:
    (tmp_path / "keep").mkdir()
    (tmp_path / "extras").mkdir()
    (tmp_path / "snes" / "beta").mkdir(parents=True)
    for p in ("keep/a.sfc", "extras/b.sfc", "snes/beta/c.sfc", "d.lnkx", "e.sfc"):
        (tmp_path / p).write_bytes(b"x")
    rules = "extras, snes/beta, .lnkx"
    assert parse_exclusions(rules) == ({"extras"}, {".lnkx"}, ["snes/beta"])
    names = sorted(p.name for p in iter_rom_files(tmp_path, rules))
    assert names == ["a.sfc", "e.sfc"]
