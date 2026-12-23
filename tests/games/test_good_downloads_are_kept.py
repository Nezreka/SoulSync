"""A finished download that verified but couldn't be filed is kept and tried
again, a Soulseek transfer that's gone doesn't "download" for good, a broken
zip fails once, and a slow check holds up nobody else."""

from __future__ import annotations

import errno
import json
import threading
import zipfile
from pathlib import Path

import pytest

from core.games import acquisition as A
from core.games.search import GameSearchCandidate as Cand
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for

ALPHA = "Alpha Quest (USA)"


class World:
    """the library, an acquisition with nothing real behind it, and what it did"""

    def __init__(self, library: GamesLibrary, tmp_path: Path):
        self.db, self.settings = library.db, library.settings
        self.home, self.slskd = tmp_path / "lib", tmp_path / "slskd"
        self.home.mkdir()
        self.slskd.mkdir()
        self.settings.update({"library_folder": str(self.home)})
        self.grabbed: list = []
        self.removed: list = []
        self.transfers: list[dict] = []
        self.now = 1_000_000.0
        self.acq = A.GamesAcquisition(
            self.db, self.settings,
            torrent_grabber=lambda c: self.grabbed.append(c) or {"ok": True, "client_ref": "next"},
            torrent_remover=lambda *a, **k: self.removed.append(a) or True,
            soulseek_list_fn=lambda: self.transfers,
            slskd_download_dir=self.slskd)
        self.acq._clock = lambda: self.now
        self.game = {g["name"]: g for g in self.db.list_games()}[ALPHA]["id"]

    def download(self, **more) -> int:
        other = Cand(source="torrent", ref_key="t:next", release_title="Another copy", download_url="u")
        return self.db.create_download({
            "game_id": self.game, "system_code": "snes", "source": "torrent", "release_title": ALPHA,
            "ref_key": "t:one", "client_ref": "abc", "status": "downloading",
            "candidate_pool_json": json.dumps([other.to_dict()]), **more})["id"]


@pytest.fixture
def w(library: GamesLibrary, tmp_path: Path) -> World:
    return World(library, tmp_path)


@pytest.mark.parametrize(("error", "said"), [
    (OSError(errno.ENOSPC, "No space left on device"), "the disk is full"),
    (PermissionError(13, "Permission denied"), "isn't allowed to write"),
    (ValueError("existing file does not match"), "existing file does not match"),
])
def test_a_good_copy_that_cannot_be_filed_is_kept(w: World, tmp_path: Path, monkeypatch, error, said) -> None:
    rom = tmp_path / f"{ALPHA}.sfc"
    rom.write_bytes(rom_bytes_for(ALPHA))
    real = A.file_verified_rom
    monkeypatch.setattr(A, "file_verified_rom", lambda *a, **k: (_ for _ in ()).throw(error))
    n = w.download()
    assert w.acq.verify_and_file_download(n, rom)["outcome"] == "failed"
    row = w.db.get_download(n)
    assert said in row["error"] and row["status"] == "failed" and not row["blocklisted"]
    assert rom.is_file() and not w.grabbed and not w.removed
    assert "t:one" not in w.db.failed_refs_for_game(w.game)

    # Retry is about this file, not the next release
    monkeypatch.setattr(A, "file_verified_rom", real)
    assert w.acq.try_another_release(n)["outcome"] == "checking_again"
    assert w.db.get_download(n)["status"] == "downloading" and not w.grabbed
    assert w.acq.verify_and_file_download(n, rom)["outcome"] == "verified_and_filed"
    assert w.db.game_is_owned(w.game)


def test_a_check_that_keeps_failing_the_same_way_lets_you_move_on(w: World, tmp_path: Path, monkeypatch) -> None:
    rom = tmp_path / f"{ALPHA}.sfc"
    rom.write_bytes(rom_bytes_for(ALPHA))
    wish = w.db.add_wishlist_item(w.game)["id"]
    n = w.download(wishlist_id=wish)
    fails = {"with": "odd header"}
    monkeypatch.setattr(A, "hash_download_candidate", lambda *a: (_ for _ in ()).throw(ValueError(fails["with"])))
    w.acq.verify_and_file_download(n, rom)
    assert w.acq.try_another_release(n)["outcome"] == "checking_again"
    # something else in the way now: that's looked at again too
    fails["with"] = "odder header"
    w.acq.verify_and_file_download(n, rom)
    assert w.acq.try_another_release(n)["outcome"] == "checking_again" and not w.grabbed
    w.acq.verify_and_file_download(n, rom)
    assert w.acq.try_another_release(n)["outcome"] == "grabbed"
    assert len(w.grabbed) == 1 and rom.is_file()
    assert not w.db.held_downloads_for_wish(wish)


def test_the_wishs_next_search_files_it_instead_of_getting_it_again(w: World, tmp_path: Path, monkeypatch) -> None:
    rom = tmp_path / f"{ALPHA}.sfc"
    rom.write_bytes(rom_bytes_for(ALPHA))
    wish = w.db.add_wishlist_item(w.game)["id"]
    n = w.download(wishlist_id=wish)
    monkeypatch.setattr(A, "file_verified_rom", lambda *a, **k: (_ for _ in ()).throw(OSError(errno.ENOSPC, "x")))
    w.acq.verify_and_file_download(n, rom)
    monkeypatch.setattr(w.acq, "_grab_one", lambda *a, **k: pytest.fail("searched again"))
    assert w.acq.search_and_grab(wish)["reason"] == "checking_again"
    assert w.db.get_download(n)["status"] == "downloading"
    assert w.db.get_wishlist_item(wish)["status"] == "downloading"


def test_a_broken_zip_fails_once_and_the_next_release_is_tried(w: World, tmp_path: Path, monkeypatch) -> None:
    bad = tmp_path / "set.zip"
    bad.write_bytes(b"PK\5\6" + b"\0" * 18)
    monkeypatch.setattr(A, "hash_download_candidate",
                        lambda *a: (_ for _ in ()).throw(zipfile.BadZipFile("bad central directory")))
    n = w.download()
    w.acq.verify_and_file_download(n, bad)
    row = w.db.get_download(n)
    assert row["status"] == "hash_failed" and "damaged" in row["error"]
    assert len(w.grabbed) == 1


def soulseek(w: World, name: str) -> int:
    return w.download(source="soulseek", client_ref=None, username="peer", filename=f"roms\\{name}",
                      ref_key=f"soulseek:peer:{name}")


def test_a_transfer_soulseek_forgot_is_given_up_on(w: World) -> None:
    n = soulseek(w, "gone.sfc")
    assert w.acq.poll_active_downloads()["active"] == 1  # it may only be restarting
    for _ in range(140):
        w.now += 60
        w.acq.poll_active_downloads()
    assert w.db.get_download(n)["status"] == "failed" and len(w.grabbed) == 1


def test_brackets_in_a_name_are_not_a_pattern(w: World) -> None:
    name = f"{ALPHA} [!].sfc"
    n = soulseek(w, name)
    (w.slskd / "peer folder").mkdir()
    (w.slskd / "peer folder" / name).write_bytes(rom_bytes_for(ALPHA))
    w.transfers = [{"username": "peer", "filename": f"roms\\{name}", "state": "Completed, Succeeded"}]
    assert w.acq.poll_active_downloads()["completed"] == 1
    assert w.db.get_download(n)["status"] == "completed"


def test_an_unreachable_soulseek_folder_is_said_and_costs_no_release(w: World) -> None:
    n = soulseek(w, "x.sfc")
    w.transfers = [{"username": "peer", "filename": "roms\\x.sfc", "state": "Completed, Succeeded"}]
    w.slskd.rmdir()
    for _ in range(140):
        w.now += 60
        w.acq.poll_active_downloads()
    assert "can't open the Soulseek download folder" in w.db.get_download(n)["error"] and not w.grabbed


def test_a_slow_check_holds_up_nobody(w: World, tmp_path: Path, monkeypatch) -> None:
    go, started = threading.Event(), threading.Event()
    seen: list[int] = []

    def slow(download_id: int, path: Path) -> dict:
        seen.append(download_id)
        started.set()
        assert go.wait(10)
        w.db.update_download(download_id, {"status": "completed"})
        return {"outcome": "verified_and_filed"}

    monkeypatch.setattr(w.acq, "verify_and_file_download", slow)
    n = soulseek(w, "a.sfc")
    (w.slskd / "a.sfc").write_bytes(b"x")
    try:
        for _ in range(3):  # and it's handed over once, however often it's polled
            assert w.acq.poll_active_downloads(verify_apart=True) == {
                "polled": 1, "completed": 0, "failed": 0, "active": 1}
        assert started.wait(10)
    finally:
        go.set()
    A._VERIFY_POOL.submit(lambda: None).result(10)
    assert seen == [n] and w.db.get_download(n)["status"] == "completed"
    assert n not in A._VERIFYING_HERE
