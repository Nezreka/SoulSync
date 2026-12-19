"""#2663: a server's left-behind copy of a moved movie stops counting as owned."""

import os

import pytest

from core.video import stale_copies
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _file(path, size=20_000_000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)
    return {"relative_path": path, "size_bytes": size}


def _setup(db, tmp_path, *, keep_new=True, movies_online=True):
    movies = str(tmp_path / "Movies")
    standup = str(tmp_path / "Stand-Up Comedy")
    os.makedirs(movies, exist_ok=True)
    if movies_online:
        _file(os.path.join(movies, "Other (2001)", "Other (2001).mkv"))
    old = os.path.join(movies, "1080p", "Gallagher (1983)", "Gallagher (1983).mkv")
    new = os.path.join(standup, "Gallagher (1983)", "Gallagher (1983).mkv")
    f = _file(new)
    if not keep_new:
        os.remove(new)
    db.upsert_movie("plex", {"server_id": "100", "title": "Gallagher", "year": 1983, "tmdb_id": 165691,
                             "files": [{"relative_path": old, "size_bytes": f["size_bytes"]}]})
    db.upsert_movie("plex", {"server_id": "200", "title": "Gallagher", "year": 1983, "tmdb_id": 165691,
                             "files": [f]})
    with db.connect() as c:
        ids = {r["server_id"]: r["id"] for r in c.execute("SELECT id, server_id FROM movies")}
    return [movies, standup], ids


def _owned(db):
    with db.connect() as c:
        return {r["server_id"]: (r["has_file"], r["n"]) for r in c.execute(
            "SELECT m.server_id, m.has_file, (SELECT COUNT(*) FROM media_files f WHERE f.movie_id=m.id) n "
            "FROM movies m")}


def test_the_old_copy_stops_counting(db, tmp_path):
    roots, ids = _setup(db, tmp_path)
    assert stale_copies.stale_movies(db, "plex", roots=roots, entries=[]) == [ids["100"]]
    assert db.forget_movie_files([ids["100"]]) == 1
    owned = _owned(db)
    assert owned["100"] == (0, 0)
    assert owned["200"] == (1, 1)


def test_an_offline_folder_says_nothing(db, tmp_path):
    roots, _ids = _setup(db, tmp_path, movies_online=False)
    assert stale_copies.stale_movies(db, "plex", roots=roots, entries=[]) == []


def test_no_real_copy_to_fall_back_on_keeps_both(db, tmp_path):
    roots, _ids = _setup(db, tmp_path, keep_new=False)
    assert stale_copies.stale_movies(db, "plex", roots=roots, entries=[]) == []


def test_a_path_that_cannot_be_mapped_says_nothing(db, tmp_path):
    roots, ids = _setup(db, tmp_path)
    with db.connect() as c:
        c.execute("UPDATE media_files SET relative_path=? WHERE movie_id=?",
                  ("Z:\\Media\\Movies\\1080p\\Gallagher (1983)\\Gallagher (1983).mkv", ids["100"]))
        c.commit()
    if os.name == "nt":
        pytest.skip("a drive letter is a local path on windows")
    assert stale_copies.stale_movies(db, "plex", roots=roots, entries=[]) == []


def test_soulsync_own_rows_are_left_to_the_folder_scan(db):
    assert stale_copies.stale_movies(db, "soulsync") == []
