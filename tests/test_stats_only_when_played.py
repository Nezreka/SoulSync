"""the stats page's numbers were made again every half hour, all night, from the
whole library, though nobody had played anything."""

import pytest

from core import listening_stats_worker as module
from core.listening_stats_worker import ListeningStatsWorker
from database.music_database import MusicDatabase


class _Config:
    def get(self, key, default=None):
        return default

    def get_active_media_server(self):
        return "plex"


class _Plex:
    def __init__(self):
        self.history, self.counts = [], {}

    def get_play_history(self, limit=None):
        return list(self.history)

    def get_track_play_counts(self):
        return dict(self.counts)


class _Engine:
    def __init__(self, client):
        self._client = client

    def client(self, name):
        return self._client


@pytest.fixture
def worker(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "m.db"))
    plex = _Plex()
    w = ListeningStatsWorker(db, _Config(), _Engine(plex))
    w.plex = plex
    w.built, w.health = [], []
    monkeypatch.setattr(w, "_build_owner_stats_cache", w.built.append)
    monkeypatch.setattr(db, "get_library_health", lambda: w.health.append(1) or {"total_tracks": 3})
    w.at = 1000.0

    class Clock:
        monotonic = staticmethod(lambda: w.at)
        strftime = staticmethod(lambda fmt: w.day)
        time = staticmethod(module.time.time)
        sleep = staticmethod(module.time.sleep)

    w.day = "2026-12-30"
    monkeypatch.setattr(module, "time", Clock)
    return w


def _play(n):
    return {"track_id": str(n), "track_title": f"Song {n}", "artist": "A", "album": "B",
            "played_at": f"2026-12-29T10:0{n}:00", "duration_ms": 1000, "account_id": None}


def _made(w):
    """whether this poll made the stats again"""
    before = len(w.built)
    w._poll()
    return len(w.built) > before


def test_nothing_played_nothing_read(worker):
    worker.plex.history = [_play(1)]
    assert _made(worker)
    # the same history comes every half hour
    assert not _made(worker) and not _made(worker)
    worker.plex.history.append(_play(2))
    assert _made(worker) and not _made(worker)


def test_a_play_from_our_own_player_counts_too(worker):
    assert _made(worker) and not _made(worker)
    with worker.db._get_connection() as conn:
        conn.execute("INSERT INTO listening_history (title, artist, played_at, server_source) "
                     "VALUES ('x', 'y', '2026-12-30 08:00:00', 'soulsync')")
        conn.commit()
    assert _made(worker) and not _made(worker)


def test_a_new_day_and_three_hours_make_them_again(worker):
    assert _made(worker) and not _made(worker)
    worker.day = "2026-12-31"
    assert _made(worker) and not _made(worker)
    worker.at += worker.STATS_KEEP_SECONDS
    assert _made(worker) and not _made(worker)


def test_library_health_is_read_every_three_hours_at_most(worker):
    for n in range(1, 5):
        worker.plex.history.append(_play(n))
        assert _made(worker)
    assert len(worker.health) == 1
    worker.at += worker.STATS_KEEP_SECONDS
    assert _made(worker) and len(worker.health) == 2


def test_one_that_failed_is_made_again(worker, monkeypatch):
    monkeypatch.setattr(worker, "_build_owner_stats_cache", lambda owner: worker.built.append(owner) or 1 / 0)
    assert _made(worker) and _made(worker)


def test_only_counts_that_changed_are_news(worker):
    db = worker.db
    with db._get_connection() as conn:
        artist = conn.execute("INSERT INTO lib2_artists (name) VALUES ('A')").lastrowid
        album = conn.execute("INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, 'B')", (artist,)).lastrowid
        conn.execute("INSERT INTO lib2_tracks (album_id, title, server_id, server_source) "
                     "VALUES (?, 'S', '77', 'plex')", (album,))
        conn.commit()
    worker.plex.counts = {"77": 4}
    assert _made(worker) and worker.stats["tracks_updated"] == 1
    assert not _made(worker) and worker.stats["tracks_updated"] == 1
    worker.plex.counts = {"77": 5}
    assert _made(worker) and worker.stats["tracks_updated"] == 2
