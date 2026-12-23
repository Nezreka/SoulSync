"""A BIOS folder with every region in it: the right one goes to the core, none of
them overwrites another, and one bad file says nothing of the rest."""

from __future__ import annotations

import io
import os
import stat
import zipfile
from dataclasses import replace
from hashlib import md5
from pathlib import Path
from types import SimpleNamespace

import pytest

import core.games.bios as bios

USA, USA_OLD, EUR, JPN = (region * 4096 for region in (b"usa", b"old", b"eur", b"jpn"))


@pytest.fixture
def psx(monkeypatch: pytest.MonkeyPatch) -> None:
    """PlayStation's three slots, with made-up files standing in for the real ones"""
    h = {name: md5(data).hexdigest() for name, data in
         (("usa", USA), ("old", USA_OLD), ("eur", EUR), ("jpn", JPN))}
    spec = bios.SYSTEM_BIOS_SPECS["psx"]
    main, jp, eu = spec.files
    monkeypatch.setitem(bios.SYSTEM_BIOS_SPECS, "psx", replace(spec, files=(
        replace(main, md5=h["usa"], alternate_md5s=(h["old"], h["eur"], h["jpn"])),
        replace(jp, md5=h["jpn"]), replace(eu, md5=h["eur"], alternate_md5s=()))))
    monkeypatch.setattr(bios, "_MD5_INDEX", bios._build_md5_index())


def folder(tmp_path: Path, **files: bytes) -> Path:
    home = tmp_path / "BIOS" / "PSX"
    home.mkdir(parents=True)
    for name, data in files.items():
        (home / f"{name}.bin").write_bytes(data)
    return home.parent


def settings(root: Path) -> SimpleNamespace:
    return SimpleNamespace(bios_folder=str(root))


def test_each_region_gets_its_own_bios(psx, tmp_path: Path) -> None:
    # scph5500 (Japan) sorts before scph5501 (America) and can stand in for it
    root = folder(tmp_path, scph1001=USA_OLD, scph5500=JPN, scph5501=USA, scph5502=EUR)
    out = tmp_path / "stage"
    bios.stage_verified_bios("psx", root, out)
    assert (out / "scph5501.bin").read_bytes() == USA
    assert (out / "scph5500.bin").read_bytes() == JPN
    assert (out / "scph5502.bin").read_bytes() == EUR


def test_without_the_american_one_the_nearest_stands_in(psx, tmp_path: Path) -> None:
    out = tmp_path / "stage"
    bios.stage_verified_bios("psx", folder(tmp_path, a=JPN, b=EUR, c=USA_OLD), out)
    assert (out / "scph5501.bin").read_bytes() == USA_OLD


def test_uploading_one_region_never_replaces_another(psx, tmp_path: Path) -> None:
    root = folder(tmp_path)
    saved = [bios.upload_user_bios_files(settings(root), [one])["accepted"][0]["saved_as"] for one in
             (("scph1001.bin", USA_OLD), ("scph5500.bin", JPN), ("scph5501.bin", USA), ("dump.bin", USA))]
    assert saved[:2] == ["PSX/scph5501.bin", "PSX/scph5500.bin"]
    assert len({(root / name).read_bytes() for name in saved}) == 3
    listed = bios.full_bios_checklist(settings(root))
    assert listed["needs_organize"] is False and listed["unrecognized_files"] == []
    # and nothing it holds is moved over anything else
    bios.organize_bios_folder(settings(root))
    assert {p.read_bytes() for p in (root / "PSX").iterdir()} == {USA, USA_OLD, JPN}
    out = tmp_path / "stage"
    bios.stage_verified_bios("psx", root, out)
    assert (out / "scph5501.bin").read_bytes() == USA


def test_a_bad_file_under_the_right_name_is_replaced(psx, tmp_path: Path) -> None:
    root = folder(tmp_path, scph5501=b"not a bios")
    bios.upload_user_bios_files(settings(root), [("scph5501.bin", USA)])
    assert [p.read_bytes() for p in (root / "PSX").iterdir()] == [USA]


def test_a_zip_is_read_to_its_end(psx, tmp_path: Path) -> None:
    root = folder(tmp_path)
    with zipfile.ZipFile(root / "pack.zip", "w") as zf:
        zf.writestr("PSX/", b"")  # a folder of its own, as most programs write one
        zf.writestr("readme.txt", b"")
        zf.writestr("PSX/scph5501.bin", USA)
    assert bios.check_system_bios("psx", root)["ready"] is True


def test_a_file_that_cannot_be_read_does_not_hide_the_rest(psx, tmp_path: Path, monkeypatch) -> None:
    root = folder(tmp_path, a=JPN, scph5501=USA)
    real = bios._file_md5

    def refuse(path: Path) -> str:
        if path.name == "a.bin":
            raise PermissionError(13, "no", str(path))
        return real(path)

    monkeypatch.setattr(bios, "_file_md5", refuse)
    with zipfile.ZipFile(root / "locked.zip", "w") as zf:
        zf.writestr("x.bin", b"x" * 100)
    monkeypatch.setattr(zipfile.ZipFile, "read", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("File is encrypted, password required for extraction")))
    assert bios.check_system_bios("psx", root)["ready"] is True
    monkeypatch.setattr(bios, "_file_md5", real)  # readable again: it's looked at again
    assert any(e.filename == "a.bin" for e in bios._scan_bios_root(root))


def test_an_upload_says_what_was_wrong_with_a_locked_zip(psx, tmp_path: Path, monkeypatch) -> None:
    pack = io.BytesIO()
    with zipfile.ZipFile(pack, "w") as zf:
        zf.writestr("scph5501.bin", USA)
    monkeypatch.setattr(zipfile.ZipFile, "read", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("File is encrypted, password required for extraction")))
    got = bios.upload_user_bios_files(settings(folder(tmp_path)), [("pack.zip", pack.getvalue())])
    assert got["rejected"][0]["reason"] == "It's locked with a password"


def test_a_read_only_bios_starts_a_second_game_too(psx, tmp_path: Path) -> None:
    root = folder(tmp_path, scph5501=USA)
    source = root / "PSX" / "scph5501.bin"
    os.chmod(source, stat.S_IREAD)
    out = tmp_path / "stage"
    try:
        for _ in range(2):
            bios.stage_verified_bios("psx", root, out)
        # one an older version left behind, read only and from another region
        (out / "scph5501.bin").write_bytes(JPN)
        os.chmod(out / "scph5501.bin", stat.S_IREAD)
        bios.stage_verified_bios("psx", root, out)
        assert (out / "scph5501.bin").read_bytes() == USA
        assert [p.name for p in out.iterdir()] == ["scph5501.bin"]  # no half-written ones
    finally:
        os.chmod(source, stat.S_IWRITE | stat.S_IREAD)


def test_a_bios_that_is_there_already_is_not_copied_again(psx, tmp_path: Path, monkeypatch) -> None:
    root, out = folder(tmp_path, scph5501=USA), tmp_path / "stage"
    bios.stage_verified_bios("psx", root, out)
    monkeypatch.setattr(bios, "_copy_whole", lambda *a: pytest.fail("copied again"))
    assert bios.stage_verified_bios("psx", root, out) == [out / "scph5501.bin"]


def test_every_listed_hash_leads_to_one_slot_and_regions_to_their_own() -> None:
    where = {f.filename for spec in bios.SYSTEM_BIOS_SPECS.values() for f in spec.files}
    assert {name for _, name in bios._MD5_INDEX.values()} <= where
    for system, names in (("segacd", ("bios_CD_U.bin", "bios_CD_E.bin", "bios_CD_J.bin")),
                          ("saturn", ("mpr-17933.bin", "sega_101.bin")),
                          ("psx", ("scph5501.bin", "scph5500.bin", "scph5502.bin"))):
        files = {f.filename: f for f in bios.SYSTEM_BIOS_SPECS[system].files}
        assert tuple(files) == names
        for name, f in files.items():
            assert bios._MD5_INDEX[f.md5] == (system, name)

def test_a_page_does_not_walk_the_folder_every_time(psx, tmp_path: Path, monkeypatch) -> None:
    root = folder(tmp_path)
    monkeypatch.setattr(bios, "_PAGE_ANSWERS", {})
    walks = []
    real = bios._scan_bios_root
    monkeypatch.setattr(bios, "_scan_bios_root", lambda r: walks.append(1) or real(r))
    first = bios.page_bios("psx", root)
    assert first["ready"] is False
    first["files"].clear()  # a page changing its answer changes nobody else's
    (root / "scph5501.bin").write_bytes(USA)
    assert bios.page_bios("psx", root)["files"] and len(walks) == 1
    # starting a game always looks for itself
    assert bios.check_system_bios("psx", root)["ready"] is True
    # and once the BIOS page has looked, the others do too
    bios.full_bios_checklist(settings(root))
    assert bios.page_bios("psx", root)["ready"] is True


def test_the_walk_asks_the_folder_and_not_every_file(psx, tmp_path: Path, monkeypatch) -> None:
    root = folder(tmp_path, scph5501=USA)
    (root / "PSX" / "scph5500.bin").write_bytes(JPN)
    (root / "@eaDir").mkdir()
    (root / "@eaDir" / "scph5501.bin").write_bytes(USA)
    bios._scan_bios_root(root)  # read once
    asked = []
    for name in ("stat", "is_dir", "is_file"):
        real = getattr(Path, name)
        monkeypatch.setattr(Path, name, lambda self, *a, _r=real, **k: asked.append(self) or _r(self, *a, **k))
    entries = bios._scan_bios_root(root)
    assert {e.rel_path for e in entries} == {"PSX/scph5501.bin", "PSX/scph5500.bin"}
    assert all(p == root for p in asked), asked
