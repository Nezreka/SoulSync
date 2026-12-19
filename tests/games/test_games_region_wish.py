"""Chrono Cross: wished as the Japan entry, the USA disc filed, the wish
called fulfilled before the file was in, and a restart mid-verify left the
download at "verifying" for good."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

import pytest

import core.games.acquisition as acq_mod
from core.games.acquisition import GamesAcquisition
from core.games.catalog_match import resolve_catalog_game
from core.games.service import GamesLibrary

JP = "Chrono Cross (Japan, Asia) (Disc {})"
US = "Chrono Cross (USA, Canada) (Disc {})"


def _rom(name):
    data = name.encode()
    return {"name": name, "size": len(data), "sha1": hashlib.sha1(data).hexdigest(),
            "md5": hashlib.md5(data).hexdigest()}


@pytest.fixture()
def lib(tmp_path):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    psx = lib.db.upsert_system("psx", "Sony PlayStation", dat_source="redump")
    names = [JP.format(1), JP.format(2), US.format(1), US.format(2)]
    lib.db.replace_system_catalog(psx, [
        {"name": n, "region": "Japan, Asia" if "Japan" in n else "USA, Canada", "roms": [_rom(n + ".bin")]}
        for n in names])
    lib.settings.update({"library_folder": str(tmp_path / "library")})
    return lib


def _gid(lib, name):
    with lib.db.connect() as conn:
        return int(conn.execute("SELECT id FROM games WHERE name = ?", (name,)).fetchone()[0])


def _acq(lib):
    return GamesAcquisition(lib.db, lib.settings, prowlarr_searcher=lambda q, s, sources=None: ([], []),
                            soulseek_searcher=lambda q, s: ([], []),
                            soulseek_grabber=lambda c: {"ok": True, "client_ref": c.ref_key, "client_id": "slskd"})


def test_no_region_order_still_prefers_usa(lib):
    for prefs in ([], None):
        gid = resolve_catalog_game(lib.db, "Chrono Cross", "psx", region_prefs=prefs)
        assert lib.db.get_game(gid)["name"] == US.format(1)


def test_the_wish_follows_the_region_that_was_filed(lib, tmp_path):
    acq = _acq(lib)
    jp1 = _gid(lib, JP.format(1))
    wish = acq.add_wishlist_item(jp1)
    dl = lib.db.create_download({"wishlist_id": wish["id"], "game_id": jp1, "system_code": "psx",
                                 "source": "soulseek", "release_title": US.format(1), "status": "downloading",
                                 "verification_status": "pending", "seeding_status": "none"})
    got = tmp_path / "dl" / (US.format(1) + ".bin")
    got.parent.mkdir()
    got.write_bytes((US.format(1) + ".bin").encode())
    out = acq.verify_and_file_download(dl["id"], got)
    assert out["outcome"] == "verified_and_filed"
    after = lib.db.get_wishlist_item(wish["id"])
    us1 = _gid(lib, US.format(1))
    # the wish is on the copy filed, and wants that set's other disc
    assert after["game_id"] == us1
    assert after["status"] == "wanted"
    assert "1 of 2 discs" in after["last_result"]


def test_a_fulfilled_wish_with_nothing_filed_is_wanted_again(lib):
    acq = _acq(lib)
    jp1 = _gid(lib, JP.format(1))
    wish = acq.add_wishlist_item(jp1)
    lib.db.update_wishlist_item(wish["id"], {"status": "fulfilled"})
    # a download of the title on its way: left alone, the filing settles it
    dl = lib.db.create_download({"wishlist_id": wish["id"], "game_id": _gid(lib, US.format(1)),
                                 "system_code": "psx", "source": "soulseek", "release_title": "Chrono Cross (USA)", "status": "verifying",
                                 "verification_status": "pending", "seeding_status": "none"})
    assert acq._reopen_unowned_fulfilled() == 0
    lib.db.update_download(dl["id"], {"status": "failed"})
    assert acq._reopen_unowned_fulfilled() == 1
    assert lib.db.get_wishlist_item(wish["id"])["status"] == "wanted"


def test_a_verify_cut_off_by_a_restart_runs_again(lib, monkeypatch):
    acq = _acq(lib)
    dl = lib.db.create_download({"game_id": _gid(lib, US.format(1)), "system_code": "psx",
                                 "source": "soulseek", "release_title": "Chrono Cross (USA)", "status": "verifying",
                                 "verification_status": "pending", "seeding_status": "none"})
    polled = []
    monkeypatch.setattr(acq, "_poll_soulseek_download", lambda d, t: polled.append(d["status"]) or {"outcome": "active"})
    monkeypatch.setattr(acq, "_soulseek_list_fn", lambda: [])
    # just started (inside the grace): another thread may be verifying it
    acq.poll_active_downloads()
    assert polled == []
    old = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    with lib.db.connect() as conn:
        conn.execute("UPDATE game_downloads SET updated_at = ? WHERE id = ?", (old, dl["id"]))
        conn.commit()
    # one this process is verifying is never touched
    acq_mod._VERIFYING_HERE.add(int(dl["id"]))
    try:
        acq.poll_active_downloads()
        assert polled == []
    finally:
        acq_mod._VERIFYING_HERE.discard(int(dl["id"]))
    acq.poll_active_downloads()
    assert polled == ["downloading"]
    assert lib.db.get_download(dl["id"])["status"] == "downloading"


def test_a_wish_left_on_the_other_region_settles_when_its_download_files(lib, tmp_path):
    """Boulder's Chrono Cross as it stood: the download already moved to the
    USA entry, the wish still on Japan"""
    acq = _acq(lib)
    wish = acq.add_wishlist_item(_gid(lib, JP.format(1)))
    us1 = _gid(lib, US.format(1))
    dl = lib.db.create_download({"wishlist_id": wish["id"], "game_id": us1, "system_code": "psx",
                                 "source": "soulseek", "release_title": US.format(1), "status": "downloading",
                                 "verification_status": "pending", "seeding_status": "none"})
    got = tmp_path / "dl2" / (US.format(1) + ".bin")
    got.parent.mkdir()
    got.write_bytes((US.format(1) + ".bin").encode())
    assert acq.verify_and_file_download(dl["id"], got)["outcome"] == "verified_and_filed"
    after = lib.db.get_wishlist_item(wish["id"])
    assert (after["game_id"], after["status"]) == (us1, "wanted")
    assert "1 of 2 discs" in after["last_result"]


def test_filing_sweeps_old_partial_copies(tmp_path):
    import os
    import time

    from core.games.organization import _sweep_stale_temps

    old = tmp_path / ".soulsync_tmp_old"
    new = tmp_path / ".soulsync_tmp_new"
    keep = tmp_path / "Chrono Cross (USA, Canada) (Disc 1).chd"
    for f in (old, new, keep):
        f.write_bytes(b"x")
    past = time.time() - 7 * 3600
    os.utime(old, (past, past))
    os.utime(keep, (past, past))
    _sweep_stale_temps(tmp_path)
    assert not old.exists()
    assert new.exists() and keep.exists()
