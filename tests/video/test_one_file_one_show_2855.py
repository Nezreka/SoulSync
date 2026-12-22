"""#2855: one folder, one show card (the shows' #2642).

a show soulsync placed is taken over by the media server's row by an episode
file when the ids don't line up; a server listing the same folder twice makes
one row; rows already doubled are forgotten down to one after a scan.
"""

from __future__ import annotations

import pytest

from core.video.scanner import VideoLibraryScanner
from database.video_database import VideoDatabase
from tests.video.test_recycle_hidden_2526 import _Source

SIZE = 734003200
SS_PATH = "\\\\nas\\share\\TV\\Gold Rush\\Season 01\\Gold Rush - S01E01.mkv"
PLEX_PATH = "/mnt/tv/Gold Rush/Season 01/Gold Rush - S01E01.mkv"


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _placed(db):
    show_id, _ep = db.own_landed_episode("plex", show_owned_id="ss:gold", tmdb_id=34634,
                                         show_title="Gold Rush", season=1, episode=1,
                                         file={"relative_path": SS_PATH, "size_bytes": SIZE})
    return show_id


def _plex(sid="700", tmdb=None, eps=((1, PLEX_PATH),), title="Gold Rush: Alaska"):
    return {"server_id": sid, "title": title, "tmdb_id": tmdb, "seasons": [{
        "season_number": 1, "episodes": [
            {"server_id": f"{sid}-{n}", "episode_number": n, "title": f"E{n}",
             "files": [{"relative_path": path, "size_bytes": SIZE + n - 1}]} for n, path in eps]}]}


def _titles(db):
    return sorted(r[0] for r in db._get_connection().execute("SELECT title FROM shows"))


def test_the_server_takes_over_the_placed_show_by_an_episode_file(db):
    sid = _placed(db)
    assert db.upsert_show_tree("plex", _plex()) == sid
    assert _titles(db) == ["Gold Rush: Alaska"]


def test_a_different_file_of_the_same_size_is_not_taken_over(db):
    _placed(db)
    db.upsert_show_tree("plex", _plex(eps=((1, "/mnt/tv/Other/S01E01.mkv"),), title="Other"))
    assert _titles(db) == ["Gold Rush", "Other"]


def test_a_doubled_pair_from_before_is_forgotten_after_a_scan(db):
    sid = _placed(db)
    # as the old takeover left it: the server's row made beside soulsync's
    db.upsert_show_tree("plex", {**_plex(), "seasons": []})
    db.upsert_show_tree("plex", _plex())
    assert len(_titles(db)) == 2
    assert db.shows_sharing_a_file("plex") == [sid]
    VideoLibraryScanner(db).scan_sync(lambda: _Source([_plex()]))
    assert _titles(db) == ["Gold Rush: Alaska"]


def test_a_folder_listed_twice_by_the_server_is_one_show(db):
    VideoLibraryScanner(db).scan_sync(lambda: _Source([_plex("700"), _plex("701")]))
    assert _titles(db) == ["Gold Rush: Alaska"]


def test_rows_doubled_before_merge_down_to_one(db):
    db.upsert_show_tree("plex", _plex("700"))
    db.upsert_show_tree("plex", _plex("701"))
    assert len(_titles(db)) == 2
    assert len(db.shows_sharing_a_file("plex")) == 1


def test_a_show_split_over_two_folders_stays_two(db):
    """seasons in two places: each row has files the other doesn't"""
    db.upsert_show_tree("plex", _plex("700", eps=((1, PLEX_PATH),)))
    db.upsert_show_tree("plex", _plex("701", eps=((1, PLEX_PATH), (2, "/mnt/tv2/Gold Rush/S01E02.mkv"))))
    # 700's only file is in 701 too: 700 goes, 701 keeps its own episode
    assert db.shows_sharing_a_file("plex") == [db._get_connection().execute(
        "SELECT id FROM shows WHERE server_id='700'").fetchone()[0]]
    db.upsert_show_tree("plex", _plex("702", eps=((3, "/mnt/tv3/Gold Rush/S01E03.mkv"),)))
    assert len(db.shows_sharing_a_file("plex")) == 1


def test_the_cleanup_finds_nothing_on_a_clean_library(db):
    db.upsert_show_tree("plex", _plex("1"))
    db.upsert_show_tree("plex", _plex("2", eps=((1, "/mnt/4k/Gold Rush/S01E01.mkv"),)))
    assert db.shows_sharing_a_file("plex") == []
