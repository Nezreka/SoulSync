"""#2738 #2739 #2740 #2742: a batocera-style collection indexed where it sits,
read-only. platform folders mapped by preset or by the user, roms recorded
at their own paths (inside zips too), played from soulsync's cache, and
never written: delete forgets, redownload refuses."""

from __future__ import annotations

import hashlib
import os
import stat
import zipfile
from pathlib import Path

import pytest

from core.games.index_in_place import index_collection
from core.games.organization import launch_files_by_disc
from core.games.platform_folders import detect_platforms, guess_system
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for


def _collection(root: Path) -> Path:
    snes = root / "roms" / "snes"
    snes.mkdir(parents=True)
    (snes / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    with zipfile.ZipFile(snes / "Gamma.zip", "w") as z:
        z.writestr("Gamma Kart (Japan).sfc", rom_bytes_for("Gamma Kart (Japan)"))
    (snes / "images").mkdir()
    (snes / "images" / "Alpha.png").write_bytes(b"x")
    (root / "roms" / "megadrive").mkdir()
    (root / "roms" / "xbox").mkdir()
    (root / "roms" / "mystuff").mkdir()
    return root


def _snapshot(root: Path) -> dict:
    return {str(p): hashlib.sha1(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def test_platform_folders_map_by_preset_and_by_choice(tmp_path: Path) -> None:
    assert guess_system("megadrive")[0] == "genesis"
    assert guess_system("gamecube")[0] == "gc" and guess_system("dc")[0] == "dc"
    root = _collection(tmp_path)
    found = {f["folder"]: f for f in detect_platforms(root)["folders"]}
    assert found["snes"]["system"] == "snes" and found["megadrive"]["system"] == "genesis"
    assert found["xbox"]["state"] == "unsupported" and found["mystuff"]["state"] == "unknown"
    mine = {f["folder"]: f for f in detect_platforms(root, {"mystuff": "snes", "snes": ""})["folders"]}
    assert mine["mystuff"]["system"] == "snes" and mine["snes"]["state"] == "skipped"


def test_index_in_place_records_plays_and_never_writes(
    tmp_path: Path, library: GamesLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _collection(tmp_path / "share")
    before = _snapshot(root)
    games = {g["name"]: g for g in library.db.list_games()}
    alpha, beta = games["Alpha Quest (USA)"], games["Gamma Kart (Japan)"]

    res = index_collection(library, root)
    assert res["indexed"] == 2
    assert library.db.game_is_owned(alpha["id"]) and library.db.game_is_owned(beta["id"])
    beta_row = library.db.owned_files_for_game(beta["id"])[0]
    assert beta_row["external"] == 1 and beta_row["archive_member"] == "Gamma Kart (Japan).sfc"
    assert beta_row["path"].endswith("Gamma.zip")

    # playing a zipped rom unpacks it into soulsync's cache, not the share
    cache = tmp_path / "cache"
    [launch] = launch_files_by_disc(library.db, beta["id"], cache_dir=cache)
    assert cache in launch.parents and launch.read_bytes() == rom_bytes_for("Gamma Kart (Japan)")

    # indexing again is idempotent
    assert index_collection(library, root)["indexed"] == 2
    # redownload refuses; delete only forgets
    with pytest.raises(RuntimeError):
        library.redownload(alpha["id"])
    out = library.remove_from_library(alpha["id"], delete_files=True)
    assert out["deleted"] == 0 and out["external_kept"] == 1
    assert not library.db.game_is_owned(alpha["id"])
    assert _snapshot(root) == before

    # a file gone from the share: its record is forgotten on the next index
    os.chmod(root / "roms" / "snes", stat.S_IRWXU)
    (root / "roms" / "snes" / "Gamma.zip").unlink()
    assert index_collection(library, root)["forgotten"] == 1
    assert not library.db.game_is_owned(beta["id"])


def test_bulk_dat_sync_keeps_going_past_a_failure() -> None:
    import time
    from types import SimpleNamespace

    from core.games import dat_jobs

    def ensure(code, force=False):
        if code == "psx":
            raise RuntimeError("catalog server down")
        return {"games": 10}

    job = dat_jobs.start_sync(SimpleNamespace(ensure_system_dat=ensure), ["snes", "psx", "gba"])
    end = time.time() + 10
    while job["status"] == "running" and time.time() < end:
        time.sleep(0.02)
    states = {r["system"]: r["status"] for r in job["systems"]}
    assert states == {"snes": "done", "psx": "failed", "gba": "done"}
    assert "down" in next(r for r in job["systems"] if r["system"] == "psx")["error"]


def test_the_folder_map_setting_keeps_only_real_consoles(library: GamesLibrary) -> None:
    library.settings.update({"platform_folder_map": {"mystuff": "snes", "junk": "xbox", "skipme": ""}})
    assert library.settings.platform_folder_map == {"mystuff": "snes", "junk": "", "skipme": ""}
