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
    db.dismiss_held_prune("movies", "plex")
    assert db.held_prunes() == [] and _count(db) == 249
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
