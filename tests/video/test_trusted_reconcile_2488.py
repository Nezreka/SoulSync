"""#2488: a library that really shrank can be reconciled.

a deep scan refused to remove more than half of a library over 100 titles,
forever: 246 of 249 movies stayed after a test library was cut to 3. like
music's deep scan, a trusted scan may remove them now: the server's own count
of the library matched what was read, and nothing failed. an untrusted one
keeps them, says why, and holds them for an admin to confirm. the overlay
ledger rows of removed titles go with them. database rows only."""
import pytest

from core.video.scanner import VideoLibraryScanner
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _movies(n, start=0):
    return [{"server_id": "m%d" % i, "title": "Movie %03d" % i} for i in range(start, start + n)]


class Source:
    server_name = "plex"

    def __init__(self, movies, reported=None):
        self._movies = movies
        self._reported = reported

    def counts(self, incremental=False):
        if self._reported is None:
            raise RuntimeError("no count")
        return {"movies": self._reported, "shows": 0}

    def iter_movies(self, incremental=False, since=None):
        return iter(self._movies)

    def iter_shows(self, incremental=False, since=None):
        return iter([])


def _count(db):
    return db.dashboard_stats()["library"]["movies"]


def _seed(db, n=249):
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(n), n), mode="deep")
    assert _count(db) == n


def test_a_trusted_scan_removes_a_library_that_really_shrank(db):
    _seed(db)
    conn = db._get_connection()
    conn.execute("INSERT INTO overlay_apply(kind, item_id, template_id) "
                 "SELECT 'movie', id, 1 FROM movies")
    conn.commit()
    conn.close()
    st = VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), 3), mode="deep")
    assert _count(db) == 3
    assert st["removed"] == 246 and st["kept"] == 0
    assert st["prune"]["movies"]["stale"] == 246 and st["prune"]["movies"]["reason"] is None
    # the overlay ledger follows: no rows for titles that are gone
    conn = db._get_connection()
    assert conn.execute("SELECT COUNT(*) FROM overlay_apply").fetchone()[0] == 3
    conn.close()
    assert db.held_prunes() == []


@pytest.mark.parametrize("reported", [None, 249])
def test_a_scan_that_cant_vouch_for_its_read_keeps_them_and_says_why(db, reported):
    """no count from the server, or a count the read doesn't match (a partial
    answer): nothing goes, and the removal waits for an admin"""
    _seed(db)
    st = VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), reported), mode="deep")
    assert _count(db) == 249
    assert st["removed"] == 0 and st["kept"] == 246
    assert "couldn't confirm" in st["prune"]["movies"]["reason"]
    [held] = db.held_prunes()
    assert (held["table"], held["count"], held["existing"]) == ("movies", 246, 249)
    assert held["titles"][0]["title"] == "Movie 003"


def test_an_admin_confirms_or_keeps_a_held_removal(db):
    _seed(db)
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), None), mode="deep")
    assert db.confirm_held_prune("movies", "plex") == 246
    assert _count(db) == 3 and db.held_prunes() == []


def test_a_later_scan_that_sees_them_again_drops_the_hold(db):
    _seed(db)
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), None), mode="deep")
    assert db.held_prunes()
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(249), 249), mode="deep")
    assert db.held_prunes() == [] and _count(db) == 249


def test_a_small_removal_never_waits(db):
    _seed(db, 10)
    st = VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(4), None), mode="deep")
    assert _count(db) == 4 and st["kept"] == 0


def _store(db):
    from pathlib import Path

    from core.video.overlays.assets import AssetStore
    return AssetStore(Path(db.database_path).resolve().parent / "video_poster_assets")


def _ids(db):
    conn = db._get_connection()
    try:
        return {r[1]: r[0] for r in conn.execute("SELECT id, server_id FROM movies")}
    finally:
        conn.close()


@pytest.mark.parametrize("path", ["trusted", "confirmed"])
def test_a_removed_titles_stored_posters_go_with_it(db, path):
    """ids are reused: a new title must never pick up a removed one's base
    poster (burned in and pushed) or backup (restored by remove overlays)"""
    _seed(db)
    store = _store(db)
    ids = _ids(db)
    for sid in ("m0", "m1", "m2", "m100"):
        store.write_base("movie", ids[sid], b"poster " + sid.encode())
        store.ensure_backup("movie", ids[sid], b"backup " + sid.encode())
    reported = 3 if path == "trusted" else None
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), reported), mode="deep")
    if path == "confirmed":
        assert store.read_base("movie", ids["m100"]) is not None   # held, not gone
        db.confirm_held_prune("movies", "plex")
    assert store.read_base("movie", ids["m100"]) is None and store.read_backup("movie", ids["m100"]) is None
    assert store.read_base("movie", ids["m1"]) == b"poster m1"


def test_the_sweep_only_judges_its_own_folder(db, tmp_path):
    from core.video.overlays.assets import AssetStore, sweep_orphan_assets
    elsewhere = AssetStore(tmp_path / "another_library_assets")
    elsewhere.write_base("movie", 999, b"someone else's")
    conn = db._get_connection()
    try:
        sweep_orphan_assets(conn)
    finally:
        conn.close()
    assert elsewhere.read_base("movie", 999) == b"someone else's"


def test_a_held_title_back_on_the_server_is_never_removed(db):
    """the hold is from one scan; a later scan of any kind that sees a title
    again takes it off before anyone confirms"""
    _seed(db)
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), None), mode="deep")
    assert db.held_prunes()[0]["count"] == 246
    # three of them came back: an incremental scan reads them
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3, start=10), None), mode="incremental")
    assert db.held_prunes()[0]["count"] == 243
    assert db.confirm_held_prune("movies", "plex") == 243
    assert {"m10", "m11", "m12"} <= set(_ids(db))


def test_keep_them_lasts(db):
    _seed(db)
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), None), mode="deep")
    db.dismiss_held_prune("movies", "plex")
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), None), mode="deep")
    assert db.held_prunes() == [] and _count(db) == 249
    # a kept title the server lists again leaves the kept list: if it goes
    # missing later, that's asked about afresh
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(4), None), mode="deep")
    conn = db._get_connection()
    try:
        assert "m3" not in set(db._kept(conn).get("movies:plex") or ())
    finally:
        conn.close()


def _keep_246(db):
    _seed(db)
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), None), mode="deep")
    db.dismiss_held_prune("movies", "plex")


def test_kept_titles_survive_a_trusted_scan(db):
    _keep_246(db)
    st = VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(3), 3), mode="deep")
    assert _count(db) == 249 and st["removed"] == 0


def test_kept_titles_survive_once_the_library_grows(db):
    """246 kept of 249; the server's library grows past 492, so the same
    titles are no longer more than half: they must still stay"""
    _keep_246(db)
    grown = _movies(3) + _movies(300, start=1000)
    st = VideoLibraryScanner(db).scan_sync(lambda: Source(grown, None), mode="deep")
    assert st["removed"] == 0 and _count(db) == 549


def test_kept_titles_dont_count_toward_a_big_removal(db):
    """kept titles plus two really gone: the two go, nothing is held"""
    _keep_246(db)
    st = VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(1), None), mode="deep")
    assert st["removed"] == 2 and db.held_prunes() == []


def test_the_asset_sweep_runs_after_the_removal_is_committed(db, monkeypatch):
    import sqlite3

    seen = {}

    def sweep(conn, store=None):
        outside = sqlite3.connect(str(db.database_path))
        try:
            rows = outside.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        finally:
            outside.close()
        seen.setdefault("rows", rows)            # the first sweep is the one that counts
        seen.setdefault("in_tx", conn.in_transaction)
        return 0
    monkeypatch.setattr("core.video.overlays.assets.sweep_orphan_assets", sweep)
    _seed(db, 10)
    VideoLibraryScanner(db).scan_sync(lambda: Source(_movies(4), None), mode="deep")
    assert seen == {"rows": 4, "in_tx": False}
