import os
import shutil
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
    rap.write_bytes(bytes(15))
    assert package(path, "ps3")["license_path"] is None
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


def test_invalid_headers(tmp_path):
    path = pkg(tmp_path / "bad.pkg")
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(ValueError):
        package(path, "ps3")
    path = pkg(path)
    path.write_bytes(path.read_bytes().replace(b"BLUS30443", b"BLUS3044?"))
    with pytest.raises(ValueError):
        package(path, "ps3")
    with pytest.raises(ValueError):
        package(stfs(tmp_path / "bad", title=0), "xbox360")


def test_import_and_late_match(library, tmp_path):
    db = library.db
    gid = game(db, title=None)
    folder = tmp_path / "games"
    (folder / "Disc" / "my packages").mkdir(parents=True)
    (folder / "updates").mkdir()
    xex = folder / "Disc" / "default.xex"
    data = bytearray(96)
    data[:4] = b"XEX2"
    struct.pack_into(">III", data, 20, 1, 0x40006, 40)
    struct.pack_into(">I", data, 52, 0x4D5307E6)
    xex.write_bytes(data)
    stfs(folder / "Disc" / "my packages" / "map")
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
        if os.name == "nt":
            monkeypatch.setattr("_winapi.CreateJunction", refuse)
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
        mount = root / "00000002"
        assert (mount.is_symlink() or getattr(mount, "is_junction", lambda: False)()) != fallback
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
    if not ok:
        assert ranked[0].reject_reason == "unsafe executable file extension"


def test_api_access_install_remove(tmp_path, monkeypatch):
    from flask import g
    from tests.games.test_games_profiles_and_onboarding import _make_games_app

    app, lib, _ = _make_games_app(tmp_path, monkeypatch)
    lib.settings.update({"saves_folder": str(tmp_path / "saves")})
    gid = game(lib.db)
    addons.register(lib.db, stfs(tmp_path / "dlc"), "xbox360")
    admin = False
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: admin)

    @app.before_request
    def profile():
        g.profile_id = 1
        g.is_admin = admin
        g.perms = {"games.access": True, "games.max_rating": "any"}

    client = app.test_client()
    url = f"/api/games/{gid}/addons"
    result = client.get(url)
    assert result.status_code == 200 and not result.json["can_manage"]
    aid = result.json["items"][0]["id"]
    assert "path" not in result.json["items"][0]
    assert client.post(url + "/install").status_code == 403
    admin = True
    assert client.post(url + "/install", json={"addon_id": aid + 1}).status_code == 409
    assert client.post(url + "/install", json={"addon_id": aid}).json["items"][0]["installed"]
    assert not client.delete(f"{url}/{aid}").json["items"][0]["installed"]
    assert (tmp_path / "dlc").exists()


def test_ps3_order_reuse_and_failure(library, tmp_path, monkeypatch):
    db = library.db
    gid = game(db, "ps3", "BLUS30443")
    for version in (9, 1, 5):
        addons.register(db, pkg(tmp_path / f"{version}.pkg", version=version), "ps3")
    calls = []

    def simulate(work, row, *_):
        calls.append(row["version"])
        directory = work / "installed"
        directory.mkdir(exist_ok=True)
        (directory / "version").write_text(row["version"])
        return directory

    monkeypatch.setattr(addons, "_install_ps3", simulate)
    for profile in ("first", "second"):
        addons.install(db, tmp_path, gid, None, None, system_dir=tmp_path / profile)
    assert calls == ["01.01", "01.05", "01.09"]
    addons.register(db, pkg(tmp_path / "next.pkg", version=0x10), "ps3")

    def fail(*_):
        raise OSError("private path")

    monkeypatch.setattr(addons, "_install_ps3", fail)
    addons.install(db, tmp_path, gid, None, None, system_dir=tmp_path / "first")
    result = addons.listing(db, tmp_path, gid)
    assert result["update_version"] == "01.09"
    assert result["items"][-1]["error"] and "private" not in result["items"][-1]["error"]


def test_addon_title_and_sequel_guard():
    for title in ("Quest 3 BLUS30443 DLC", "Quest 2 BLUS30444 Update", "Quest 2 BLUS30443"):
        candidate = GameSearchCandidate("torrent", title, "ref", ps3_category=True)
        ranked = evaluate_and_rank_candidates([candidate], game_name="Quest 2", system_code="ps3", addon_title="BLUS30443")
        assert not ranked[0].accepted


def _link(path):
    return addons._is_link(path)


def _ps3_dlc(path, cid="UP0001-BLUS30443_00-DLCPACK000000001"):
    pkg(path, patch=False)
    path.write_bytes(path.read_bytes().replace(CID.encode(), cid.encode()))
    (path.parent / (cid + ".rap")).write_bytes(bytes(16))
    return path


def _fake_rpcs3(work, row, *_):
    game = work / "rpcs3/dev_hdd0/game" / row["title_id"]
    game.mkdir(parents=True, exist_ok=True)
    (game / f"{row['kind']}-{row['version']}").write_text(row["content_id"])
    return game


def test_real_links_never_reach_the_shared_store(library, tmp_path, monkeypatch):
    """real junctions on windows, symlinks elsewhere: removing a DLC, relaunching
    and deleting a whole profile folder unlink, never recurse into the store"""
    db = library.db
    xbox = game(db)
    ps3 = game(db, "ps3", "BLUS30443")
    monkeypatch.setattr(addons, "_install_ps3", _fake_rpcs3)
    src = tmp_path / "src"
    src.mkdir()
    addons.register(db, stfs(src / "tu", kind=0xB0000, version=2), "xbox360")
    addons.register(db, stfs(src / "map", version=3), "xbox360")
    addons.register(db, pkg(src / "patch.pkg"), "ps3")
    addons.register(db, _ps3_dlc(src / "dlc.pkg"), "ps3")
    saves = tmp_path / "saves"
    profiles = [saves / "systems" / f"profile_{n}" for n in (1, 2)]
    for n, profile in enumerate(profiles):
        xsave = profile / "xbox360/Xenia-Edge/content/0000000000000000/4D5307E6/00000001/save"
        psave = profile / "ps3/rpcs3/dev_hdd0/home/00000001/savedata/BLUS30443-SAVE/SAVE.DAT"
        for f in (xsave, psave):
            f.parent.mkdir(parents=True)
            f.write_text(str(n))
        addons.install(db, saves, xbox, None, None, system_dir=profile / "xbox360")
        addons.install(db, saves, ps3, None, None, system_dir=profile / "ps3")
    store = saves / "addons"
    before = sorted(p.relative_to(store) for p in store.rglob("*"))
    for profile in profiles:
        title = profile / "xbox360/Xenia-Edge/content/0000000000000000/4D5307E6"
        # only the update and DLC folders are links, never the title folder or saves
        assert not _link(title) and not _link(title / "00000001")
        assert _link(title / "000B0000") and _link(title / "00000002")
        disk = profile / "ps3/rpcs3/dev_hdd0"
        assert not _link(disk / "game") and _link(disk / "game/BLUS30443")
        assert not _link(disk / "home/00000001") and not _link(disk / "home/00000001/savedata")
        assert (disk / "game/BLUS30443/dlc-01.05").is_file()
        assert (disk / "home/00000001/exdata/UP0001-BLUS30443_00-DLCPACK000000001.rap").is_file()

    # remove the DLC on both consoles, relaunch profile 1 only
    for gid in (xbox, ps3):
        aid = next(a["id"] for a in addons.listing(db, saves, gid)["items"] if a["kind"] == "dlc")
        addons.install(db, saves, gid, None, None, addon_id=aid, remove=True)
        addons.install(db, saves, gid, None, None, system_dir=profiles[0] / ("xbox360" if gid == xbox else "ps3"))
    one = profiles[0] / "xbox360/Xenia-Edge/content/0000000000000000/4D5307E6"
    assert not os.path.lexists(one / "00000002") and _link(one / "000B0000")
    assert not (profiles[0] / "ps3/rpcs3/dev_hdd0/game/BLUS30443/dlc-01.05").exists()
    assert (profiles[0] / "ps3/rpcs3/dev_hdd0/game/BLUS30443/update-01.05").is_file()
    # saves and library files are untouched
    for n, profile in enumerate(profiles):
        assert (profile / "xbox360/Xenia-Edge/content/0000000000000000/4D5307E6/00000001/save").read_text() == str(n)
        assert (profile / "ps3/rpcs3/dev_hdd0/home/00000001/savedata/BLUS30443-SAVE/SAVE.DAT").read_text() == str(n)
    assert all((src / f).is_file() for f in ("tu", "map", "patch.pkg", "dlc.pkg"))

    # a profile cleanup that deletes its whole folder never empties the store
    after = sorted(p.relative_to(store) for p in store.rglob("*"))
    assert after and after != before
    shutil.rmtree(profiles[0])
    assert sorted(p.relative_to(store) for p in store.rglob("*")) == after
    assert (profiles[1] / "xbox360/Xenia-Edge/content/0000000000000000/4D5307E6/000B0000").is_dir()
    assert any((profiles[1] / "xbox360/Xenia-Edge/content/0000000000000000/4D5307E6/000B0000").iterdir())

    # unlinking a link leaves its target; a real folder is refused
    link = profiles[1] / "xbox360/Xenia-Edge/content/0000000000000000/4D5307E6/000B0000"
    target = link.resolve()
    addons._unlink(link)
    assert not os.path.lexists(link) and any(target.iterdir())
    with pytest.raises(ValueError):
        addons._unlink(target)


def test_a_link_to_somewhere_else_is_left_alone(tmp_path):
    other = tmp_path / "other"
    (other / "keep").mkdir(parents=True)
    (other / "keep/file").write_text("x")
    dest = tmp_path / "profile/000B0000"
    dest.parent.mkdir()
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(other / "keep"), str(dest))
    else:
        dest.symlink_to(other / "keep", target_is_directory=True)
    store = tmp_path / "store/000B0000"
    store.mkdir(parents=True)
    with pytest.raises(ValueError):
        addons._attach(store, dest, "t")
    assert _link(dest) and (other / "keep/file").read_text() == "x"


def test_pkg_is_never_allowed_in_a_game_search():
    candidate = GameSearchCandidate("torrent", "Quest BLUS30443.pkg", "ref", ps3_category=True)
    ranked = evaluate_and_rank_candidates([candidate], game_name="Quest", system_code="ps3")
    assert not ranked[0].accepted and ranked[0].reject_reason == "unsafe executable file extension"


def test_launch_never_waits_on_a_slow_install(library, tmp_path, monkeypatch):
    import threading
    import time

    db = library.db
    gid = game(db, "ps3", "BLUS30443")
    addons.register(db, pkg(tmp_path / "patch.pkg"), "ps3")
    release = threading.Event()

    def slow(work, row, *_):
        release.wait(10)
        return _fake_rpcs3(work, row)

    monkeypatch.setattr(addons, "_install_ps3", slow)
    monkeypatch.setattr(addons, "LAUNCH_WAIT_S", 0.2)
    profile = tmp_path / "profile"
    started = time.monotonic()
    addons.install(db, tmp_path / "saves", gid, None, None, system_dir=profile)
    assert time.monotonic() - started < 3
    assert not (profile / "rpcs3/dev_hdd0/game/BLUS30443").exists()
    release.set()
    end = time.monotonic() + 10
    while not addons.listing(db, tmp_path / "saves", gid)["update_version"] and time.monotonic() < end:
        time.sleep(0.05)
    addons.install(db, tmp_path / "saves", gid, None, None, system_dir=profile)
    assert (profile / "rpcs3/dev_hdd0/game/BLUS30443/update-01.05").is_file()


def test_launch_wiring_swallows_addon_failures():
    import inspect
    import re

    from core.games.sessions import GamesSessionManager

    src = inspect.getsource(GamesSessionManager)
    assert re.search(
        r"\n(\s+)try:\n\s+base_scanned\([^\n]*\)\n\s+install\([^\n]*system_dir=staging_dir\)\n\1except Exception:", src
    ), "a failed add-on install must not stop a launch"
