"""GameCube discs in Dolphin's compressed formats (.rvz / .wia / .gcz) are
verified through the ISO they hold (the DAT lists the ISO), converted by
DolphinTool beside the file, and the library keeps them compressed."""

from __future__ import annotations

import hashlib
import os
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


def test_no_dolphin_tool_or_a_bad_disc_says_why(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    rvz = tmp_path / "x.rvz"
    rvz.write_bytes(b"RVZ")
    monkeypatch.chdir(tmp_path)
    cands, fails = hash_candidate(rvz, "gc")
    assert not cands and "DolphinTool" in fails[0][1]
    _fake_tool(monkeypatch, fail=True)
    cands, fails = hash_candidate(rvz, "gc")
    assert not cands and "couldn't read this disc" in fails[0][1]
