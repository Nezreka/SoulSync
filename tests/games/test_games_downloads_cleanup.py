"""Finished game downloads leave the Downloads list (the cleanup automation and
Clear failed), but a release that failed the check is only hidden: it's what
stops that release being grabbed again."""

from __future__ import annotations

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
