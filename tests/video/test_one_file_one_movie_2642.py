"""#2642: one file, one movie card.

a movie soulsync placed is taken over by the media server's row by its file
when the ids don't line up (the server hasn't matched it, or matched it to
another tmdb entry: "The Child" placed as 1506401, plex's "Child" 1447059).
a server listing the same file twice makes one row, and rows already doubled
are forgotten down to one after a scan.
"""

from __future__ import annotations

import pytest

from core.video.scanner import VideoLibraryScanner
from database.video_database import VideoDatabase
from tests.video.test_recycle_hidden_2526 import _Source


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


SS_PATH = "\\\\nas\\share\\PLEX\\MOVIES\\The Child (2026)\\The Child (2026) WEBDL-1080p.mkv"
PLEX_PATH = "/mnt/drive2/PLEX/MOVIES/The Child (2026)/The Child (2026) WEBDL-1080p.mkv"
SIZE = 1616766976


def _placed(db):
    return db.own_landed_movie("plex", owned_id="ss:abc", tmdb_id=1506401, title="The Child", year=2026,
                               file={"relative_path": SS_PATH, "size_bytes": SIZE})


def _plex(sid="598810", tmdb=1447059, path=PLEX_PATH, title="Child"):
    return {"server_id": sid, "title": title, "year": 2026, "tmdb_id": tmdb,
            "files": [{"relative_path": path, "size_bytes": SIZE}]}


def _titles(db):
    return sorted(r[0] for r in db._get_connection().execute("SELECT title FROM movies"))


def test_the_server_takes_over_the_placed_row_by_its_file(db):
    mid = _placed(db)
    assert db.upsert_movie("plex", _plex()) == mid
    assert _titles(db) == ["Child"]


def test_a_different_file_of_the_same_size_is_not_taken_over(db):
    _placed(db)
    db.upsert_movie("plex", _plex(path="/mnt/x/Other Film/other.mkv", title="Other"))
    assert _titles(db) == ["Other", "The Child"]


def test_a_doubled_pair_from_before_is_forgotten_after_a_scan(db):
    mid = _placed(db)
    # as the old takeover left it: the server's row made beside soulsync's
    db.upsert_movie("plex", {**_plex(), "files": []})
    db.upsert_movie("plex", _plex())
    assert len(_titles(db)) == 2
    assert db.movies_sharing_a_file("plex") == [mid]
    VideoLibraryScanner(db).scan_sync(lambda: _Source([], movies=[_plex()]))
    assert _titles(db) == ["Child"]


def test_a_file_listed_twice_by_the_server_is_one_movie(db):
    VideoLibraryScanner(db).scan_sync(lambda: _Source([], movies=[_plex("546"), _plex("548")]))
    assert _titles(db) == ["Child"]


def test_two_real_copies_stay_two(db):
    VideoLibraryScanner(db).scan_sync(lambda: _Source([], movies=[
        _plex("1"), _plex("2", path="/mnt/4k/The Child (2026)/The Child 2160p.mkv")]))
    assert _titles(db) == ["Child", "Child"]


def test_the_cleanup_finds_nothing_on_a_clean_library(db):
    db.upsert_movie("plex", _plex("1"))
    db.upsert_movie("plex", _plex("2", path="/mnt/4k/x.mkv"))
    assert db.movies_sharing_a_file("plex") == []
