"""continue watching: an episode or movie finished in the player stays out of
the rail even when plex still holds a resume point for it (the watched mark
never reached plex, or a later sync undid it). a resume point newer than the
finish still comes back: that is a rewatch started on plex."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from core.player import progress


# finished in the player at 2026-11-27 23:02 utc
FINISHED = datetime(2026, 11, 27, 23, 2, 44, tzinfo=timezone.utc).timestamp()


class _DB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


def _video_db(tmp_path, *, ep_viewed_at, movie_viewed_at):
    path = str(tmp_path / "video.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE shows (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE seasons (id INTEGER PRIMARY KEY, poster_url TEXT);
        CREATE TABLE episodes (
            id INTEGER PRIMARY KEY, show_id INTEGER, season_id INTEGER,
            season_number INTEGER, episode_number INTEGER, title TEXT,
            runtime_minutes INTEGER, has_file INTEGER, play_count INTEGER,
            view_offset_ms INTEGER, last_viewed_at TEXT);
        CREATE TABLE movies (
            id INTEGER PRIMARY KEY, title TEXT, year INTEGER, runtime_minutes INTEGER,
            has_file INTEGER, play_count INTEGER, view_offset_ms INTEGER, last_viewed_at TEXT);
        CREATE TABLE video_watch_state (
            profile_id INTEGER, kind TEXT, item_id INTEGER, play_count INTEGER,
            last_viewed_at TEXT, view_offset_ms INTEGER);
        """
    )
    conn.execute("INSERT INTO shows VALUES (1, 'Big Brother')")
    conn.execute("INSERT INTO seasons VALUES (10, NULL)")
    # 39 of 60 minutes in on plex, never marked played there
    conn.execute(
        "INSERT INTO episodes VALUES (242745, 1, 10, 17, 33, 'Day 33', 60, 1, 0, 2340000, ?)",
        (ep_viewed_at,),
    )
    conn.execute(
        "INSERT INTO movies VALUES (7311, 'Spy Kids', 2001, 88, 1, 0, 1800000, ?)",
        (movie_viewed_at,),
    )
    conn.commit()
    conn.close()
    return _DB(path)


def _ids(items):
    return {(i["item_type"], str(i["item_id"])) for i in items}


def test_finished_here_after_the_plex_resume_point_stays_out(tmp_path):
    vdb = _video_db(tmp_path, ep_viewed_at="2026-11-27 22:00:00", movie_viewed_at="2026-11-27 22:00:00")
    finished = {("episode", "242745"): FINISHED, ("movie", "7311"): FINISHED}
    items = progress.merge_media_server_continue([], vdb, None, [], 50, finished_here=finished)
    assert ("episode", "242745") not in _ids(items)
    assert ("movie", "7311") not in _ids(items)


def test_a_plex_resume_point_newer_than_the_finish_comes_back(tmp_path):
    # watched it here, then started it again on plex: that rewatch belongs in the rail
    vdb = _video_db(tmp_path, ep_viewed_at="2026-11-29 10:00:00", movie_viewed_at="2026-11-29 10:00:00")
    finished = {("episode", "242745"): FINISHED, ("movie", "7311"): FINISHED}
    items = progress.merge_media_server_continue([], vdb, None, [], 50, finished_here=finished)
    assert ("episode", "242745") in _ids(items)
    assert ("movie", "7311") in _ids(items)


def test_without_finishes_plex_progress_still_merges(tmp_path):
    vdb = _video_db(tmp_path, ep_viewed_at="2026-11-27 22:00:00", movie_viewed_at="2026-11-27 22:00:00")
    items = progress.merge_media_server_continue([], vdb, None, [], 50)
    assert {("episode", "242745"), ("movie", "7311")} <= _ids(items)


def test_finished_at_reads_only_finished_video_rows(tmp_path):
    from database.player_database import PlayerDatabase

    db = PlayerDatabase(str(tmp_path / "player.db"))
    progress.finish(db, 1, "episode", "242745")
    progress.save(db, 1, "movie", "7311", 600, 6000)
    progress.finish(db, 1, "youtube", "abc")
    progress.finish(db, 2, "episode", "999")
    got = progress.finished_at(db, 1)
    assert set(got) == {("episode", "242745")}


def test_up_next_never_offers_an_episode_finished_here(tmp_path):
    # watched E32 on plex; E33 is next up there, but it was finished in the player
    vdb = _video_db(tmp_path, ep_viewed_at=None, movie_viewed_at=None)
    conn = sqlite3.connect(vdb.path)
    conn.execute("UPDATE episodes SET view_offset_ms = 0, last_viewed_at = NULL WHERE id = 242745")
    conn.execute(
        "INSERT INTO episodes VALUES (242744, 1, 10, 17, 32, 'Day 32', 60, 1, 1, 0, '2026-11-26 11:00:41')"
    )
    conn.commit()
    conn.close()
    offered = _ids(progress.merge_media_server_continue([], vdb, None, ["episode"], 50))
    assert ("episode", "242745") in offered  # up next without the finish
    finished = {("episode", "242745"): FINISHED}
    items = progress.merge_media_server_continue([], vdb, None, ["episode"], 50, finished_here=finished)
    assert ("episode", "242745") not in _ids(items)


def test_dismissed_server_resume_stays_hidden_until_new_playback(tmp_path):
    vdb = _video_db(tmp_path, ep_viewed_at="2026-11-27 22:00:00", movie_viewed_at="2026-11-27 22:00:00")
    keys = {("movie", "7311"), ("episode", "242745")}
    for stamp, expected in [(FINISHED, set()), (FINISHED - 86400, keys)]:
        hidden = dict.fromkeys(keys, stamp)
        assert _ids(progress.merge_media_server_continue([], vdb, None, [], 50, dismissed=hidden)) == expected
