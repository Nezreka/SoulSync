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


# ── one card a show ──────────────────────────────────────────────────────────

def _looked_into(vdb, *episodes, more=()):
    """rows as the players save them: the title and a link, never the show's id"""
    conn = sqlite3.connect(vdb.path)
    conn.execute("UPDATE episodes SET view_offset_ms = 0, last_viewed_at = NULL")
    conn.execute("UPDATE movies SET view_offset_ms = 0")
    for eid, _number, *_rest in episodes:
        conn.execute("INSERT OR IGNORE INTO episodes VALUES (?, 1, 10, 21, ?, 'x', 60, 1, 0, 0, NULL)", (eid, _number))
    for sql in more:
        conn.execute(sql)
    conn.commit()
    conn.close()
    return [{"item_type": "episode", "item_id": str(eid), "position_seconds": pos, "duration_seconds": 3600.0,
             "finished": False, "updated_at": progress._iso(FINISHED + at),
             "meta": {"title": "Big Brother", "subtitle": f"S21 E{number}", "href": "/player/tv/1"}}
            for eid, number, at, pos in episodes]


def test_thirteen_episodes_of_one_show_are_one_card(tmp_path):
    vdb = _video_db(tmp_path, ep_viewed_at=None, movie_viewed_at=None)
    items = _looked_into(vdb, (30, 30, 100, 2191.0), (29, 29, 50, 3370.0), (35, 35, 20, 83.0))
    other = {"item_type": "movie", "item_id": "9", "position_seconds": 60.0, "duration_seconds": 5000.0,
             "finished": False, "updated_at": progress._iso(FINISHED), "meta": {"title": "A film"}}
    got = progress.merge_media_server_continue([*items, other], vdb, None, [], 2)
    assert [(i["item_type"], i["item_id"]) for i in got] == [("episode", "30"), ("movie", "9")]
    assert (got[0]["meta"]["parent_id"], got[0]["meta"]["parent_title"]) == ("1", "Big Brother")
    assert got[0]["meta"]["subtitle"] == "S21 E30"      # what the player said stays


def test_the_next_episode_begun_is_the_card_not_an_older_one_left_open(tmp_path):
    # E30 watched on plex an hour after somebody looked into E31 and E29
    vdb = _video_db(tmp_path, ep_viewed_at=None, movie_viewed_at=None)
    items = _looked_into(
        vdb, (31, 31, 10, 40.0), (29, 29, 50, 3000.0),
        more=["INSERT INTO episodes VALUES (30, 1, 10, 21, 30, 'x', 60, 1, 1, 0, '2026-11-28 00:10:00')"])
    got = progress.merge_media_server_continue(items, vdb, None, ["episode"], 50)
    assert [(i["item_id"], i["position_seconds"]) for i in got] == [("31", 40.0)]


def test_a_show_taken_off_stays_off_until_somebody_watches_it_again(tmp_path):
    # the episode before it took its place, and the one before that...
    vdb = _video_db(tmp_path, ep_viewed_at=None, movie_viewed_at=None)
    items = _looked_into(vdb, (30, 30, 100, 2191.0), (29, 29, 50, 3370.0))
    for stamp, left in ((FINISHED + 200, []), (FINISHED + 80, ["30"])):
        got = progress.merge_media_server_continue(items, vdb, None, [], 50, dismissed={("show", "1"): stamp})
        assert [i["item_id"] for i in got] == left
    card = {"kind": "show", "id": 77, "show_id": 1, "last_viewed_at": "2026-11-27 22:00:00"}
    assert progress.visible_server_cards([card], {("show", "1"): FINISHED}) == []
    assert progress.visible_server_cards([card], {("show", "2"): FINISHED}) == [card]


def test_music_and_books_keep_to_the_limit(tmp_path):
    rows = [{"item_type": "audiobook", "item_id": str(n)} for n in range(9)]
    assert len(progress.merge_media_server_continue(rows, None, None, [], 5)) == 5
    vdb = _video_db(tmp_path, ep_viewed_at=None, movie_viewed_at=None)
    assert len(progress.merge_media_server_continue(rows, vdb, None, ["audiobook"], 5)) == 5


def test_the_rail_never_reads_every_episode(tmp_path):
    """what's begun and what comes next are a few hundred rows. it read all 226,000
    episodes for them, twice, at every opening of a home page"""
    from database.video_database import VideoDatabase
    db = VideoDatabase(str(tmp_path / "video.db"))
    conn = db._get_connection()
    conn.execute("INSERT INTO shows (id, server_source, server_id, title) VALUES (1, 'plex', 's1', 'Big Brother')")
    conn.execute("INSERT INTO seasons (id, show_id, season_number) VALUES (10, 1, 1)")
    conn.executemany(
        "INSERT INTO episodes (show_id, season_id, server_source, server_id, season_number, episode_number, title, has_file, "
        "play_count, view_offset_ms, last_viewed_at) VALUES (1, 10, 'plex', ?, 1, ?, 'Day', 1, ?, ?, ?)",
        [("e1", 1, 1, 0, "2026-11-27 20:00:00"), ("e2", 2, 0, 0, None)])
    conn.execute("INSERT INTO movies (id, server_source, server_id, title, year, runtime_minutes, has_file, "
                 "view_offset_ms, last_viewed_at) VALUES (7, 'plex', 'm7', 'Spy Kids', 2001, 88, 1, 1800000, "
                 "'2026-11-27 22:00:00')")
    conn.commit()
    asked, connect = [], db._get_connection

    def tracing():
        c = connect()
        c.set_trace_callback(asked.append)
        return c
    db._get_connection = tracing
    items = progress.merge_media_server_continue([], db, None)
    assert [i["meta"]["title"] for i in items] == ["Spy Kids", "Day"]
    whole = [(sql, step[3]) for sql in asked if sql.lstrip().startswith(("SELECT", "WITH"))
             for step in conn.execute("EXPLAIN QUERY PLAN " + sql)
             if step[3].startswith("SCAN ") and step[3].split()[1] in ("e", "e2", "episodes", "movies", "m")
             and "_begun" not in step[3] and "_seen" not in step[3]]
    conn.close()
    assert len(asked) >= 3 and not whole
