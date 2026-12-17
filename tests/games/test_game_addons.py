import struct
from pathlib import Path

import pytest

from core.games import addons
from core.games.addon_headers import base_title_id, package
from core.games.scanner import scan_folder
from core.games.search import GameSearchCandidate, evaluate_and_rank_candidates

CID = "UP0001-BLUS30443_00-ABCDEFGHIJKLMNOP"


def pkg(path, patch=True, version=5):
    data = bytearray(512)
    struct.pack_into(">4sHHIIIIQQQ", data, 0, b"\x7fPKG", 0x8000, 1, 192, 3, 40, 1, 512, 256, 256)
    data[48 : 48 + len(CID)] = CID.encode()
    struct.pack_into(">IIIIIIIIQ", data, 192, 2, 4, 4, 3, 4, 16 if patch else 0, 8, 8, 256 + version)
    path.write_bytes(data)
    return path


def stfs(path, magic=b"LIVE", kind=2, version=1, title=0x4D5307E6):
    data = bytearray(0xA000)
    data[:4] = magic
    data[0x32C:0x340] = bytes([version]) * 20
    struct.pack_into(">II", data, 0x340, 0x971A, kind)
    struct.pack_into(">III", data, 0x358, version, 0, title)
    data[0x411:0x417] = "Map".encode("utf-16-be")
    path.write_bytes(data)
    return path


def game(db, system="xbox360", title="4D5307E6"):
    sid = db.upsert_system(system, system)
    with db.connect() as conn:
        cur = conn.execute("INSERT INTO games(system_id,name,title_id) VALUES(?,?,?)", (sid, "Quest", title))
        conn.commit()
        return cur.lastrowid


def test_pkg_and_matching_license(tmp_path):
    path = pkg(tmp_path / "game.pkg")
    (tmp_path / "other.rap").write_bytes(bytes(16))
    info = package(path, "ps3")
    assert info["kind"] == "update" and info["version"] == "01.05"
    assert info["title_id"] == "BLUS30443" and info["license_path"] is None
    rap = tmp_path / "exdata" / (CID + ".rap")
    rap.parent.mkdir()
    rap.write_bytes(bytes(16))
    info = package(pkg(path, False), "ps3")
    assert info["kind"] == "dlc" and info["license_path"] == str(rap)
    path.write_bytes(b"\x7fPKG")
    with pytest.raises(ValueError):
        package(path, "ps3")


@pytest.mark.parametrize("magic", [b"CON ", b"LIVE", b"PIRS"])
def test_stfs(tmp_path, magic):
    path = tmp_path / "content"
    assert package(stfs(path, magic), "xbox360")["name"] == "Map"
    assert package(stfs(path, magic, 0xB0000), "xbox360")["kind"] == "update"
    with pytest.raises(ValueError):
        package(stfs(path, magic, 1), "xbox360")


def test_import_and_late_match(library, tmp_path):
    db = library.db
    gid = game(db, title=None)
    folder = tmp_path / "games"
    (folder / "Disc" / "DLC").mkdir(parents=True)
    (folder / "updates").mkdir()
    xex = folder / "Disc" / "default.xex"
    data = bytearray(96)
    data[:4] = b"XEX2"
    struct.pack_into(">III", data, 20, 1, 0x40006, 40)
    struct.pack_into(">I", data, 52, 0x4D5307E6)
    xex.write_bytes(data)
    stfs(folder / "Disc" / "DLC" / "map")
    stfs(folder / "updates" / "tu", kind=0xB0000, version=3)
    (folder / "bad").write_bytes(b"CON ")
    results = scan_folder(db, folder, "xbox360")
    assert sum(r.status == "addon" for r in results) == 2
    with db.connect() as conn:
        assert not conn.execute("SELECT * FROM game_addons").fetchall()
    report = library.import_folder(folder, tmp_path / "library", "xbox360")
    assert len(report.imported) == 2
    assert not addons._rows(db, gid)
    addons.base_scanned(db, "xbox360", gid, xex)
    assert len(addons._rows(db, gid)) == 2
    assert db.get_game(gid)["title_id"] == "4D5307E6"


@pytest.mark.parametrize("fallback", [False, True])
def test_shared_store(library, tmp_path, monkeypatch, fallback):
    db = library.db
    gid = game(db)
    if fallback:

        def refuse(*args, **kwargs):
            raise OSError("no links")

        monkeypatch.setattr(Path, "symlink_to", refuse)
    for i in (1, 2):
        addons.register(db, stfs(tmp_path / str(i), kind=0xB0000, version=i), "xbox360")
    addons.register(db, stfs(tmp_path / "map", version=3), "xbox360")
    roots = []
    for profile in ("one", "two"):
        system = tmp_path / profile
        root = system / "Xenia-Edge/content/0000000000000000/4D5307E6"
        roots.append(root)
        (root / "00000001").mkdir(parents=True)
        (root / "00000001/save").write_text(profile)
        addons.install(db, tmp_path, gid, None, None, system_dir=system)
        assert (root / "00000002").is_symlink() != fallback
        assert len(list((root / "000B0000").iterdir())) == 1
    assert (roots[0] / "00000001/save").read_text() == "one"
    assert (roots[1] / "00000001/save").read_text() == "two"
    assert (roots[0] / "00000002").samefile(roots[1] / "00000002") != fallback
    status = addons.listing(db, tmp_path, gid)
    assert status["update_version"] == "2" and status["dlc_count"] == 1
    aid = next(a["id"] for a in status["items"] if a["kind"] == "dlc")
    addons.install(db, tmp_path, gid, None, None, addon_id=aid, remove=True)
    addons.install(db, tmp_path, gid, None, None, system_dir=tmp_path / "one")
    assert not (roots[0] / "00000002").exists()
    assert (tmp_path / "map").is_file() and (roots[0] / "00000001/save").is_file()


def test_sfo_xbe(tmp_path):
    path = tmp_path / "PARAM.SFO"
    data = bytearray(128)
    struct.pack_into("<4sIIIIHHIII", data, 0, b"\0PSF", 0, 40, 64, 1, 0, 0x204, 10, 16, 0)
    data[40:49] = b"TITLE_ID\0"
    data[64:73] = b"BLUS30443"
    path.write_bytes(data)
    assert base_title_id(path, "ps3") == "BLUS30443"
    data = bytearray(512)
    data[:4] = b"XBEH"
    struct.pack_into("<I", data, 0x104, 0x10000)
    struct.pack_into("<I", data, 0x118, 0x10180)
    struct.pack_into("<I", data, 0x188, 0x1234)
    path.write_bytes(data)
    assert base_title_id(path, "xbox") == "00001234"


def test_download_quarantine(library, tmp_path):
    db = library.db
    gid = game(db)
    dl = db.create_download(dict(game_id=gid, system_code="xbox360", source="torrent", release_title="Quest DLC"))
    path = tmp_path / "fake"
    path.write_bytes(b"not a package")
    for wrong in (False, True):
        if wrong:
            stfs(path, title=42)
        assert addons.file_download(db, dl, path, tmp_path / "library")["outcome"] == "quarantined"
        assert not addons._rows(db, gid)
    assert addons.file_download(db, dl, stfs(path), tmp_path / "library")["outcome"] == "completed"


@pytest.mark.parametrize("system,category,ok", [("ps3", True, True), ("ps3", False, False), ("xbox360", True, False)])
def test_pkg_search(system, category, ok):
    candidate = GameSearchCandidate("torrent", "Quest BLUS30443 Update v1.05.pkg", "ref", ps3_category=category)
    ranked = evaluate_and_rank_candidates([candidate], game_name="Quest", system_code=system, addon_title="BLUS30443")
    assert ranked[0].accepted == ok, ranked[0].reject_reason
