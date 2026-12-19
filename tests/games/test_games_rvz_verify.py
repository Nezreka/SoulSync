"""GameCube discs in Dolphin's compressed formats (.rvz / .wia / .gcz) are
verified through the ISO they hold (the DAT lists the ISO), converted by
DolphinTool beside the file, and the library keeps them compressed."""

from __future__ import annotations

import hashlib
from pathlib import Path

from core.games.hashing import hash_candidate
from core.games.service import GamesLibrary

ISO = b"GAMECUBE-DISC" * 4096


class _Proc:
    def __init__(self, code, err=""):
        self.returncode = code
        self.stderr = err
        self.stdout = ""


def _fake_tool(monkeypatch, iso_bytes: bytes = ISO, fail: bool = False) -> None:
    """DolphinTool, stood in for: 'converts' by writing a known ISO"""
    import core.games.hashing as hashing

    def run(cmd, **_kw):
        if fail:
            return _Proc(1, "not a valid disc image")
        out = [a.split("=", 1)[1] for a in cmd if a.startswith("--output=")][0]
        Path(out).write_bytes(iso_bytes)
        return _Proc(0)

    monkeypatch.setattr(hashing, "find_dolphin_tool", lambda explicit=None: "DolphinTool")
    monkeypatch.setattr(hashing.subprocess, "run", run)


def _catalog(lib):
    sid = lib.db.upsert_system("gc", "Nintendo GameCube", dat_source="redump")
    lib.db.replace_system_catalog(sid, [{"name": "Wave Race - Blue Storm (USA)", "region": "USA", "roms": [{
        "name": "Wave Race - Blue Storm (USA).iso", "size": len(ISO),
        "sha1": hashlib.sha1(ISO).hexdigest(), "md5": hashlib.md5(ISO).hexdigest()}]}])
    return lib.db.list_games(sid)[0]["id"]


def test_an_rvz_is_verified_through_its_iso_and_kept_compressed(tmp_path, monkeypatch):
    _fake_tool(monkeypatch)
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    gid = _catalog(lib)
    src = tmp_path / "dl"
    src.mkdir()
    rvz = src / "wave race.rvz"
    rvz.write_bytes(b"RVZ\x01" + b"compressed" * 100)
    cands, fails = hash_candidate(rvz, "gc")
    assert not fails and cands[0].container_format == "rvz"
    assert cands[0].hashes.sha1 == hashlib.sha1(ISO).hexdigest()
    # the converted ISO never stays behind
    assert not [p for p in src.iterdir() if p.name.startswith(".soulsync_rvz_")]
    lib_dir = tmp_path / "library"
    lib.import_folder(src, lib_dir, "gc")
    filed = [f["path"] for f in lib.db.owned_files_for_game(gid)]
    assert len(filed) == 1 and filed[0].endswith(".rvz")
    assert Path(filed[0]).read_bytes() == rvz.read_bytes()
    assert lib.db.game_is_owned(gid)


def test_a_bad_disc_says_why(tmp_path, monkeypatch):
    rvz = tmp_path / "x.rvz"
    rvz.write_bytes(b"RVZ")
    _fake_tool(monkeypatch, fail=True)
    cands, fails = hash_candidate(rvz, "gc")
    assert not cands and "couldn't read this disc" in fails[0][1]


def _no_tool(monkeypatch):
    import core.games.hashing as hashing

    monkeypatch.setattr(hashing, "find_dolphin_tool", lambda explicit=None: None)


def _unchecked(lib, path):
    from core.games.scanner import _identify_candidate

    sid = lib.db.system_id_for_code("gc")
    cands, fails = hash_candidate(path, "gc")
    assert not fails and cands[0].unchecked
    return _identify_candidate(lib.db, sid, path, cands[0]), sid


def test_without_dolphin_tool_an_rvz_named_for_the_game_is_kept_not_checked(tmp_path, monkeypatch):
    from core.games.acquisition import GamesAcquisition
    from core.games.organization import file_verified_rom

    _no_tool(monkeypatch)
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    gid = _catalog(lib)
    rvz = tmp_path / "dl" / "Wave Race - Blue Storm (USA).rvz"
    rvz.parent.mkdir()
    rvz.write_bytes(b"RVZ\x01" + b"compressed" * 100)
    res, sid = _unchecked(lib, rvz)
    assert res.status == "unknown" and res.unchecked
    acq = GamesAcquisition(lib.db, lib.settings)
    got = acq._accept_unchecked_disc([res], gid, sid)
    assert len(got) == 1 and got[0].game_id == gid and got[0].unchecked
    dest, _ = file_verified_rom(lib.db, got[0], tmp_path / "library", "gc")
    assert dest.suffix == ".rvz" and dest.read_bytes() == rvz.read_bytes()
    assert lib.db.game_is_owned(gid)
    assert all(f["unchecked"] for f in lib.db.owned_files_for_game(gid))


def test_an_unchecked_rvz_for_another_game_or_disc_is_refused(tmp_path, monkeypatch):
    from core.games.acquisition import GamesAcquisition

    _no_tool(monkeypatch)
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    gid = _catalog(lib)
    acq = GamesAcquisition(lib.db, lib.settings)
    for name in ("Mario Sunshine (USA).rvz", "Wave Race - Blue Storm (USA) (Disc 2).rvz"):
        rvz = tmp_path / name
        rvz.write_bytes(b"RVZ")
        res, sid = _unchecked(lib, rvz)
        assert acq._accept_unchecked_disc([res], gid, sid) == [], name
