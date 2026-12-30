"""notes nobody waits for are written behind the answer (utils/behind.py)."""

import sqlite3
import threading
import time

import pytest

from core.connect import device_tokens as T
from database.music_database import MusicDatabase
from utils import behind as B


@pytest.fixture(autouse=True)
def for_real(monkeypatch):
    monkeypatch.setattr(B, "RIGHT_AWAY", False)
    T._reset_for_tests()
    yield
    assert B.wait_until_written()


def test_a_request_doesnt_wait_for_a_busy_database(tmp_path):
    """a worker writes to the same database: last seen stood in line behind it,
    and the answer with it"""
    path = str(tmp_path / "m.db")
    db = MusicDatabase(path)
    _, did = T.create(db, name="TV", now=1.0)
    worker = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    worker.execute("BEGIN IMMEDIATE")
    try:
        began = time.perf_counter()
        T.touch(db, did, "10.0.0.2")
        assert time.perf_counter() - began < 0.5
        assert not T.get(db, did)["last_ip"]
        time.sleep(0.3)
        assert not T.get(db, did)["last_ip"]
    finally:
        worker.execute("COMMIT")
        worker.close()
    assert B.wait_until_written(20)
    assert T.get(db, did)["last_ip"] == "10.0.0.2"


def test_only_the_newest_note_of_a_kind_is_written():
    go, done = threading.Event(), []
    B.write_behind("first", lambda: go.wait(5))
    for n in range(4):
        B.write_behind("tv", lambda n=n: done.append(("tv", n)))
    B.write_behind("phone", lambda: done.append(("phone", 0)))
    go.set()
    assert B.wait_until_written()
    assert done == [("tv", 3), ("phone", 0)]


def test_one_that_fails_doesnt_stop_the_others():
    done = []
    B.write_behind("bad", lambda: 1 / 0)
    B.write_behind("good", lambda: done.append(1))
    assert B.wait_until_written() and done == [1]


def test_it_doesnt_pile_up(monkeypatch):
    monkeypatch.setattr(B, "_MOST", 3)
    go, started, done = threading.Event(), threading.Event(), []
    B.write_behind("first", lambda: (started.set(), go.wait(5)))
    assert started.wait(5)
    for n in range(10):
        B.write_behind(n, lambda n=n: done.append(n))
    go.set()
    assert B.wait_until_written() and done == [0, 1, 2]
