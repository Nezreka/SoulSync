"""an incremental update asks whether the server has a library at all (a
hundred tracks). it counted every track to know, for minutes on a large one"""

import pytest

from core.database_update_worker import DatabaseUpdateWorker
from database.music_database import MusicDatabase
from tests import lib2_seed as seed


@pytest.fixture
def db(tmp_path):
    database = MusicDatabase(str(tmp_path / "music.db"))
    conn = database._get_connection()
    for n in range(7):
        seed.track(conn, "Artist", "Album", f"Song {n}", server_source="navidrome", server_id=f"n{n}")
    seed.track(conn, "Artist", "Album", "Wanted", owned=False, server_source="navidrome", server_id="w")
    seed.track(conn, "Artist", "Album", "Elsewhere", server_source="plex", server_id="p")
    conn.commit()
    conn.close()
    return database


def test_it_counts_no_further_than_asked(db):
    assert db.count_server_tracks_up_to("navidrome", 3) == 3
    assert db.count_server_tracks_up_to("navidrome", 100) == 7
    assert db.count_server_tracks_up_to("navidrome", 100) == db.get_statistics_for_server("navidrome")["tracks"]
    assert db.count_server_tracks_up_to("plex", 100) == 1


@pytest.mark.parametrize("held, full", [(99, True), (100, False)])
def test_the_update_never_counts_the_library(held, full):
    asked = []

    class Database:
        def count_server_tracks_up_to(self, server, most):
            asked.append((server, most))
            return min(held, most)

        def _database_info_for_server(self, server):
            raise AssertionError("counted the whole library")
        get_database_info_for_server = _database_info_for_server

    class Client:
        def ensure_connection(self):
            return True

    worker = DatabaseUpdateWorker.__new__(DatabaseUpdateWorker)
    worker.database, worker.server_type, worker.media_client = Database(), "navidrome", Client()
    worker.full_refresh = False
    worker._get_all_artists = lambda: ["everyone"]
    worker._get_artists_for_navidrome_incremental_update = lambda: ["recent"]
    assert worker._get_artists_for_incremental_update() == (["everyone"] if full else ["recent"])
    assert worker.full_refresh is full and asked == [("navidrome", 100)]


def test_enough_tracks_on_the_server_skip_the_walk(db):
    """the one statement walked lib2_tracks in index order, rows with no server
    stamp first, each asking the mappings: minutes on a cold disk. once the
    indexed ways onto the server find enough, the walk is not run"""
    statements = []
    real = db._get_connection

    def traced():
        conn = real()
        raw = getattr(conn, '_conn', None) or getattr(conn, 'connection', None) or conn
        raw.set_trace_callback(statements.append)
        return conn
    db._get_connection = traced
    assert db.count_server_tracks_up_to("navidrome", 5) == 5
    assert not any("m.entity_id=t.id" in s for s in statements)
    statements.clear()
    assert db.count_server_tracks_up_to("navidrome", 100) == 7   # fewer: the exact count
    assert any("m.entity_id=t.id" in s for s in statements)
