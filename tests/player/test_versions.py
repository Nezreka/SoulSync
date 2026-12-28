"""Play version: every copy of a title (core/player/versions.py).

a film can sit in Movies twice and again in the 4K library, its own movies
row with the same tmdb id. play only ever picked the biggest file of the row
opened; the list offers every copy, best first, each with the row it plays
through and the library it's in."""

from __future__ import annotations

import sqlite3

import pytest

from core.player.versions import versions
from database.video_database import VideoDatabase


@pytest.fixture()
def conn(tmp_path):
    VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    c = sqlite3.connect(tmp_path / "video_library.db")
    c.execute("INSERT INTO movies (id, server_source, server_id, title, tmdb_id, has_file) VALUES (1,'plex','1','Dune',438631,1)")
    c.execute("INSERT INTO movies (id, server_source, server_id, title, tmdb_id, has_file) VALUES (2,'plex','2','Dune',438631,1)")
    c.execute("INSERT INTO movies (id, server_source, server_id, title, tmdb_id, has_file) VALUES (3,'plex','3','Other',1,1)")
    for fid, mid, path, size, res in (
        (10, 1, "/Movies/Dune (2021)/Dune.1080p.mkv", 12, "1080p"),
        (11, 1, "/Movies/Dune (2021)/Dune.720p.mkv", 4, "720p"),
        (12, 2, "/Movies 4K/Dune (2021)/Dune.2160p.mkv", 58, "4k"),
        (13, 3, "/Movies/Other/Other.mkv", 9, "1080p"),
    ):
        c.execute("INSERT INTO media_files (id, movie_id, relative_path, size_bytes, resolution) VALUES (?,?,?,?,?)",
                  (fid, mid, path, size, res))
    c.execute("INSERT INTO shows (id, server_source, server_id, title, tmdb_id) VALUES (5,'plex','5','Show',77)")
    c.execute("INSERT INTO shows (id, server_source, server_id, title, tmdb_id) VALUES (6,'plex','6','Show',77)")
    c.execute("INSERT INTO seasons (id, show_id, season_number) VALUES (500, 5, 1)")
    c.execute("INSERT INTO seasons (id, show_id, season_number) VALUES (600, 6, 1)")
    c.execute("INSERT INTO episodes (id, show_id, season_id, season_number, episode_number, title) VALUES (50,5,500,1,2,'Two')")
    c.execute("INSERT INTO episodes (id, show_id, season_id, season_number, episode_number, title) VALUES (60,6,600,1,2,'Two')")
    c.execute("INSERT INTO episodes (id, show_id, season_id, season_number, episode_number, title) VALUES (61,6,600,1,3,'Three')")
    c.execute("INSERT INTO media_files (id, episode_id, relative_path, size_bytes, resolution) VALUES (20,50,'/TV/Show/S01E02.mkv',2,'1080p')")
    c.execute("INSERT INTO media_files (id, episode_id, relative_path, size_bytes, resolution) VALUES (21,60,'/TV 4K/Show/S01E02.mkv',8,'2160p')")
    c.execute("INSERT INTO media_files (id, episode_id, relative_path, size_bytes, resolution) VALUES (22,61,'/TV 4K/Show/S01E03.mkv',8,'2160p')")
    c.commit()
    yield c
    c.close()


def lib_of(kind, path):
    return 2 if " 4K/" in str(path) else 1


NAMES = {1: "Movies", 2: "4K Movies"}


def test_what_a_pick_is_kept_for_is_the_same_in_every_library(conn, monkeypatch):
    import api.video as AV
    from core.player.sources.video import track_title
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    monkeypatch.setattr(AV, "get_video_db", lambda: VideoDatabase(database_path=path))
    assert track_title("movie", "1") == track_title("movie", 2) == "movie:tmdb:438631"
    assert track_title("episode", 50) == track_title("episode", 61) == "show:tmdb:77"
    assert track_title("movie", 99) is None


def test_each_copy_says_its_languages(conn):
    conn.execute("UPDATE media_files SET audio_languages = 'it,en' WHERE id = 10")
    assert {v["file_id"]: v["audio_languages"] for v in versions(conn, "movie", 1)} == {12: None, 10: "it,en", 11: None}


def test_every_copy_of_the_film_best_first_with_its_library(conn):
    out = versions(conn, "movie", 1, library_of=lib_of, library_names=NAMES)
    assert [(v["item_id"], v["file_id"], v["height"], v["library"]) for v in out] == [
        (2, 12, 2160, "4K Movies"), (1, 10, 1080, "Movies"), (1, 11, 720, "Movies")]
    # opened from the 4K row, the same list
    assert [v["file_id"] for v in versions(conn, "movie", 2)] == [12, 10, 11]


def test_a_library_the_profile_cant_see_is_left_out(conn):
    out = versions(conn, "movie", 1, library_of=lib_of, library_names=NAMES, hidden={2})
    assert [v["file_id"] for v in out] == [10, 11]


def test_an_episode_s_copies_are_the_same_episode_of_every_row_of_its_show(conn):
    out = versions(conn, "episode", 50, library_of=lib_of)
    assert [(v["item_id"], v["file_id"]) for v in out] == [(60, 21), (50, 20)]


def test_one_copy_and_unknown_kinds(conn):
    assert [v["file_id"] for v in versions(conn, "movie", 3)] == [13]
    assert versions(conn, "track", 1) == [] and versions(conn, "movie", 999) == []
