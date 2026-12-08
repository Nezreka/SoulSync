"""the home rows' watched checks: a profile's own watch rows (or the shared
columns for the server owner) plus what it finished in the player, movies all,
episodes and youtube only among the ids the rows carry."""
from __future__ import annotations

import sqlite3

from core.player import progress
from core.player.watched_overlay import watched_overlay


class _DB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        return sqlite3.connect(self.path)


def _video(tmp_path):
    path = str(tmp_path / "video.db")
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE movies (id INTEGER PRIMARY KEY, play_count INTEGER, view_offset_ms INTEGER,
            last_viewed_at TEXT, runtime_minutes INTEGER);
        CREATE TABLE episodes (id INTEGER PRIMARY KEY, play_count INTEGER, view_offset_ms INTEGER,
            last_viewed_at TEXT, runtime_minutes INTEGER);
        CREATE TABLE video_watch_state (profile_id INTEGER, kind TEXT, item_id INTEGER,
            play_count INTEGER, last_viewed_at TEXT, view_offset_ms INTEGER);
        INSERT INTO movies (id, play_count) VALUES (1, 2), (2, 0), (3, NULL);
        INSERT INTO episodes (id, play_count) VALUES (10, 1), (11, 0), (12, 0);
        INSERT INTO video_watch_state VALUES (7, 'movie', 2, 1, NULL, 0), (7, 'episode', 11, 1, NULL, 0);
    """)
    conn.commit()
    conn.close()
    return _DB(path)


def test_the_owner_reads_the_shared_columns_and_the_players_finishes(tmp_path):
    from database.player_database import PlayerDatabase

    pdb = PlayerDatabase(str(tmp_path / "player.db"))
    progress.finish(pdb, 1, "movie", "3")
    progress.finish(pdb, 1, "episode", "12")
    progress.finish(pdb, 1, "youtube", "abcDEF12345")
    progress.finish(pdb, 1, "youtube", "notInTheRow")
    got = watched_overlay(_video(tmp_path), pdb, None, 1, episode_ids=[10, 11, 12], youtube_ids=["abcDEF12345", "x"])
    assert got == {"movie": ["1", "3"], "episode": ["10", "12"], "youtube": ["abcDEF12345"]}


def test_a_profile_reads_its_own_rows_only(tmp_path):
    from database.player_database import PlayerDatabase

    got = watched_overlay(_video(tmp_path), PlayerDatabase(str(tmp_path / "p.db")), 7, 7,
                          episode_ids=[10, 11], youtube_ids=[])
    assert got == {"movie": ["2"], "episode": ["11"], "youtube": []}
