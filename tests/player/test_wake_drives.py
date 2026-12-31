"""opening a title's page wakes the drive its file is on (core/player/wake.py)"""

from __future__ import annotations

import sqlite3
import threading
from types import SimpleNamespace

import pytest

from core.player import hwaccel, wake


@pytest.fixture
def films(tmp_path, monkeypatch):
    """a movie and a show on two drives. ``read`` is what was read, ``wait`` holds the drive back"""
    file = tmp_path / "video.db"
    with sqlite3.connect(file) as c:
        c.executescript("""
            CREATE TABLE episodes (id INTEGER, show_id INTEGER, season_number INTEGER, episode_number INTEGER, last_viewed_at TEXT);
            CREATE TABLE media_files (id INTEGER, movie_id INTEGER, episode_id INTEGER, relative_path TEXT, size_bytes INTEGER);
            INSERT INTO media_files VALUES (1, 7, NULL, 'film.sample.mkv', 10), (2, 7, NULL, 'film.mkv', 900000);
            INSERT INTO episodes VALUES (20, 3, 0, 1, NULL), (21, 3, 1, 1, '2026-12-01'), (22, 3, 2, 4, '2026-12-28'), (23, 4, 0, 1, NULL), (24, 4, 1, 1, NULL);
            INSERT INTO media_files VALUES (3, NULL, 20, 's0.mkv', 5), (4, NULL, 21, 's1.mkv', 5), (5, NULL, 22, 's2.mkv', 5),
                                           (6, NULL, 23, 'x0.mkv', 5), (7, NULL, 24, 'x1.mkv', 5);
        """)
    out = SimpleNamespace(read=[], db=SimpleNamespace(_get_connection=lambda: sqlite3.connect(file)), on=True, gone=False)

    class Now:
        def __init__(self, target, name, daemon):
            self.start = target

    monkeypatch.setattr(wake, "ON", True)
    monkeypatch.setattr(wake, "_lately", {})
    monkeypatch.setattr(wake, "_reading", set())
    monkeypatch.setattr(wake, "threading", SimpleNamespace(Thread=Now, Lock=threading.Lock))
    monkeypatch.setattr(wake, "_read_a_bit", lambda path, size: out.read.append((path, size)))
    monkeypatch.setattr("core.video.path_resolver.video_base_dirs", lambda db: [])
    monkeypatch.setattr("core.video.path_resolver.resolve_video_file_path",
                        lambda name, dirs, size_bytes=None: None if out.gone else f"/disk/{name}")
    monkeypatch.setattr(hwaccel, "settings", lambda: {"wake_drives": out.on})
    return out


def test_a_movies_own_file_is_read(films):
    assert wake.page_opened(films.db, "movie", 7)
    assert films.read == [("/disk/film.mkv", 900000)]


def test_a_show_wakes_the_season_somebody_is_in(films):
    wake.page_opened(films.db, "show", 3)
    wake.page_opened(films.db, "show", 4)       # nobody began it: the first episode, not a special
    assert [p for p, _ in films.read] == ["/disk/s2.mkv", "/disk/x1.mkv"]


def test_the_same_page_again_doesnt_read_again_for_a_while(films, monkeypatch):
    clock = [5000.0]
    monkeypatch.setattr(wake, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    assert wake.page_opened(films.db, "movie", 7)
    assert not wake.page_opened(films.db, "movie", 7)
    clock[0] += wake.AWAKE_FOR_S + 1
    assert wake.page_opened(films.db, "movie", 7) and len(films.read) == 2


def test_switched_off_the_drives_sleep(films):
    films.on = False
    assert not wake.page_opened(films.db, "movie", 7) and films.read == []


def test_a_share_that_hangs_doesnt_collect_threads(films):
    wake._reading.update(f"movie:{n}" for n in range(wake.MOST_AT_ONCE))
    assert not wake.page_opened(films.db, "movie", 7)
    wake._reading.clear()
    assert wake.page_opened(films.db, "movie", 7) and wake._reading == set()


def test_a_file_that_isnt_here_is_no_trouble(films):
    films.gone = True
    assert wake.page_opened(films.db, "movie", 7) and films.read == []
    assert wake.page_opened(films.db, "movie", 999)
    assert not wake.page_opened(films.db, "person", 7)


@pytest.mark.parametrize("size", [0, 1, wake.PIECE * 3])
def test_a_bit_from_inside_the_file(tmp_path, size):
    file = tmp_path / "a.mkv"
    file.write_bytes(b"x" * size)
    wake._read_a_bit(str(file), size)


def test_the_page_asks_for_it(monkeypatch):
    """the extras are what every player asks for when a page opens"""
    from flask import Flask

    import api.video as video
    from api.video import detail
    opened = []
    monkeypatch.setattr(wake, "page_opened", lambda db, kind, item_id: opened.append((kind, item_id)))
    monkeypatch.setattr(video, "get_video_db", lambda: "db")
    monkeypatch.setattr("api.video.kids.video_cap", lambda: None)
    app = Flask(__name__)
    from flask import Blueprint
    bp = Blueprint("t", __name__)
    detail.register_routes(bp)
    app.register_blueprint(bp, url_prefix="/api/video")
    app.test_client().get("/api/video/detail/movie/7/extras")
    assert opened == [("movie", 7)]
