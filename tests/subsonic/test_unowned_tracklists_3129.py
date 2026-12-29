"""an artist page in feishin asks for every album at once (#3129)."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, wait

import pytest

from core.subsonic import catalogue as C
from database.music_database import MusicDatabase


class Deezer:
    def __init__(self):
        self.asked = []
        self.go = threading.Event()

    def get_album_tracks_raw(self, album_id):
        self.asked.append(str(album_id))
        assert self.go.wait(10)
        return [{"id": 7, "title": "Song", "track_position": 1, "duration": 200, "artist": {"name": "Artist"}}]


@pytest.fixture
def page(tmp_path, monkeypatch):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    deezer = Deezer()
    monkeypatch.setattr(C, "_client_factory", lambda: deezer)
    monkeypatch.setattr(C, "TIMEOUT_S", 0.2)
    C._remember(mdb, "artist", "1", name="Artist")

    def album(n):
        return C._remember(mdb, "album", str(1000 + n), name=f"Album {n}", artist_name="Artist",
                           artist_provider_id="1", track_count=1, release_date="2020-01-01")
    yield mdb, deezer, album
    deezer.go.set()
    _wait_for_jobs()


def _wait_for_jobs():
    wait(list(C._track_jobs.values()), timeout=10)


def _again(mdb, row):
    with mdb._get_connection() as conn:
        return dict(conn.execute("SELECT * FROM subsonic_catalogue WHERE id = ?", (row["id"],)).fetchone())


def test_a_late_tracklist_is_kept_for_the_next_visit(page):
    mdb, deezer, album = page
    rows = [album(n) for n in range(8)]
    with ThreadPoolExecutor(8) as ex:
        assert list(ex.map(lambda r: C.tracklist(mdb, r), rows)) == [[]] * 8
    deezer.go.set()
    _wait_for_jobs()
    assert all([t["title"] for t in C.tracklist(mdb, _again(mdb, r))] == ["Song"] for r in rows)
    assert len(deezer.asked) == 8


def test_one_album_is_asked_for_once_at_a_time(page):
    mdb, deezer, album = page
    row = album(1)
    assert C.tracklist(mdb, row) == [] and C.tracklist(mdb, row) == []
    deezer.go.set()
    _wait_for_jobs()
    assert deezer.asked == ["1001"]


def test_a_hundred_tracklists_dont_hold_up_a_search(page):
    mdb, _deezer, album = page
    for n in range(8):
        C.tracklist(mdb, album(n))
    assert C._cached(("t", "beside", 0), lambda: "found", None) == "found"


def test_a_failed_answer_is_not_an_album_without_songs(page, monkeypatch):
    mdb, _deezer, album = page

    class Down:
        def get_album_tracks_raw(self, _album_id):
            raise ConnectionError("no")
    monkeypatch.setattr(C, "_client_factory", Down)
    row = album(1)
    assert C.tracklist(mdb, row) == []
    assert not _again(mdb, row)["data_json"]
