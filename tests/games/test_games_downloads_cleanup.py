"""Finished game downloads leave the Downloads list (the cleanup automation and
Clear failed), but a release that failed the check is only hidden: it's what
stops that release being grabbed again."""

from __future__ import annotations

import time

from core.games.service import GamesLibrary


def _dl(db, gid, status, ref, *, days_old=10, seeding="none"):
    row = db.create_download({
        "game_id": gid, "system_code": "snes", "source": "torrent", "release_title": ref,
        "ref_key": ref, "status": status, "seeding_status": seeding,
    })
    with db.connect() as conn:
        conn.execute(
            "UPDATE game_downloads SET updated_at = datetime('now', ?), completed_at = NULL WHERE id = ?",
            (f"-{days_old} days", row["id"]),
        )
        conn.commit()
    return row["id"]


def test_cleanup_clears_old_finished_rows_and_keeps_what_must_stay(library: GamesLibrary) -> None:
    db = library.db
    gid = db.list_games()[0]["id"]
    _dl(db, gid, "completed", "t:done")
    _dl(db, gid, "failed", "t:failed")
    _dl(db, gid, "hash_failed", "t:bad")
    _dl(db, gid, "completed", "t:seeding", seeding="seeding")
    _dl(db, gid, "completed", "t:recent", days_old=1)
    _dl(db, gid, "downloading", "t:moving")

    res = db.clean_finished_downloads(7)
    assert res == {"removed": 2, "hidden": 1, "jobs_removed": 0}
    left = {d["ref_key"] for d in db.list_downloads()}
    assert left == {"t:seeding", "t:recent", "t:moving"}
    # the failed check is still remembered: never grabbed again
    assert "t:bad" in db.failed_refs_for_game(gid)
    assert db.download_counts()["total"] == 3


def test_clear_failed_and_delete_keep_a_failed_check_remembered(library: GamesLibrary) -> None:
    db = library.db
    gid = db.list_games()[0]["id"]
    bad = _dl(db, gid, "hash_failed", "t:bad", days_old=0)
    _dl(db, gid, "hash_failed", "t:bad2", days_old=0)
    _dl(db, gid, "failed", "t:failed", days_old=0)
    assert db.delete_download(bad) is True
    assert db.clear_failed_downloads() == 2
    assert db.list_downloads() == []
    assert db.failed_refs_for_game(gid) == {"t:bad", "t:bad2"}


def test_a_download_the_client_lost_closes_when_owned_or_fails_after_the_wait(library: GamesLibrary) -> None:
    from core.games.acquisition import GamesAcquisition

    db = library.db
    games = db.list_games()
    owned_gid, wanted_gid = games[0]["id"], games[1]["id"]
    rom = db.roms_for_game(owned_gid)[0]
    db.record_owned_file(rom["id"], "/x/owned.sfc", size=1, sha1="a")
    acq = GamesAcquisition(db, library.settings, torrent_status_fn=lambda ref, cid=None: None)
    a = db.create_download({"game_id": owned_gid, "system_code": "snes", "source": "torrent",
                            "release_title": "set", "client_ref": "h1", "status": "downloading"})
    b = db.create_download({"game_id": wanted_gid, "system_code": "snes", "source": "torrent",
                            "release_title": "set", "client_ref": "h2", "status": "downloading"})
    job = db.record_download_job(download_id=a["id"], system_code="snes", job_type="set_extraction",
                                 title="set", status="running")
    acq.poll_active_downloads()
    assert db.get_download(a["id"])["status"] == "completed"
    assert db.get_download(b["id"])["status"] == "downloading"  # waits first
    # the restart's leftover 'running' row is closed
    with db.connect() as conn:
        st = conn.execute("SELECT status FROM game_download_jobs WHERE id = ?", (job["id"],)).fetchone()[0]
    assert st == "failed"
    # past the wait, a lost download that isn't owned fails (and retries)
    # (the clock is on the row: gone for three hours of watching, past the
    # two-hour wait, in a process that's been up a while)
    now = time.time()
    db.update_download(b["id"], {"progress_at": now - 3 * 3600, "progress_mark": -1.0,
                                 "stuck_kind": "gone", "clock_unit": "pct", "last_checked_at": now})
    acq._first_poll_at = now - 3600
    acq.poll_active_downloads()
    assert db.get_download(b["id"])["status"] != "downloading"


def test_a_download_saved_under_a_console_alias_uses_the_catalogs_code(library: GamesLibrary) -> None:
    """IGDB's "gamecube" is the catalog's "gc": a download saved under the
    alias failed every verify with "No DAT catalog ingested for gamecube"."""
    from core.games.systems import canonical_system_code

    assert canonical_system_code("gamecube") == "gc" and canonical_system_code("GC") == "gc"
    gid = library.db.list_games()[0]["id"]
    row = library.db.create_download({"game_id": gid, "system_code": "gamecube", "source": "soulseek",
                                      "release_title": "x", "status": "downloading"})
    assert library.db.get_download(row["id"])["system_code"] == "gc"
