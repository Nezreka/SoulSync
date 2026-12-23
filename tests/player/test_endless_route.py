"""endless, the server's half around the analysis (core/player/endless.py and
its route): worked out once per file, one at a time, and only for who may play
the song. what the analysis finds is tests/test_endless_song.py"""

from __future__ import annotations

import os
import threading
import time

import pytest
from flask import Flask

from api import media_analysis as api
from core.player import endless as E
from core.player import playable as P
from core.player.playable import Source
from database.music_database import MusicDatabase

PLAN = {"version": 1, "suited": True, "why": None, "beat": 0.5, "last": 90.0,
        "jumps": [[90.0, 30.0, 0.012]]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    class World:
        db = MusicDatabase(str(tmp_path / "music.db"))
        asked: list = []
        gate = threading.Event()
        plan: object = PLAN
        source: object = None

        def song(self, name="one"):
            path = tmp_path / f"{name}.flac"
            path.write_bytes(b"x" * 100)
            return str(path)

        def analyze(self, path):
            self.asked.append(path)
            assert self.gate.wait(10)
            if isinstance(self.plan, Exception):
                raise self.plan
            return self.plan

        def ask(self, file_id, path, **kw):
            return E.ask(self.db, file_id, path, analyze=self.analyze, **kw)

        def done(self):
            self.gate.set()
            for t in threading.enumerate():
                if t.name == "endless":
                    t.join(10)

    w = World()
    w.asked = []
    monkeypatch.setattr(E, "_failed", {})
    monkeypatch.setattr(E, "_running", None)
    yield w
    w.done()


def test_a_song_is_worked_out_once_and_kept(world):
    path = world.song()
    assert world.ask(7, path) is None
    assert world.ask(7, path) is None       # still at it, and not started twice
    world.done()
    assert world.ask(7, path) == PLAN
    assert world.asked == [path]
    # kept for good, not only in this process
    again = MusicDatabase(world.db.database_path)
    assert E.ask(again, 7, path, analyze=lambda _p: pytest.fail("again")) == PLAN


def test_a_file_that_changed_or_an_older_analysis_is_done_again(world, monkeypatch):
    path = world.song()
    world.gate.set()
    world.ask(7, path)
    world.done()
    with open(path, "ab") as f:
        f.write(b"more")
    assert world.ask(7, path) is None
    world.done()
    assert world.ask(7, path) == PLAN
    monkeypatch.setattr("core.analysis.endless.VERSION", 2)
    assert world.ask(7, path) is None
    world.done()
    assert len(world.asked) == 3


def test_one_song_at_a_time(world):
    a, b = world.song("a"), world.song("b")
    assert world.ask(1, a) is None
    assert world.ask(2, b) is None
    assert world.asked == [a]
    world.done()
    assert world.ask(2, b) is None
    world.done()
    assert world.asked == [a, b]
    assert world.ask(2, b) == PLAN


def test_one_that_cant_be_read_isnt_tried_all_the_time(world):
    path = world.song()
    world.plan = RuntimeError("no")
    now = time.time()
    assert world.ask(7, path, now=now) is None
    world.done()
    found = world.ask(7, path, now=now + 60)
    assert (found["suited"], found["why"], found["jumps"]) == (False, "unreadable", [])
    assert len(world.asked) == 1
    world.plan = PLAN
    assert world.ask(7, path, now=now + E.FAILED_FOR_S + 1) is None
    world.done()
    assert world.ask(7, path) == PLAN
    # and one that isn't there needs no looking
    assert world.ask(8, os.path.join(os.path.dirname(path), "gone.flac"))["why"] == "unreadable"


@pytest.fixture
def get(world, monkeypatch):
    allowed = {"music.access"}
    monkeypatch.setattr("core.permissions.enforcing", lambda: True)
    monkeypatch.setattr("core.permissions.can", lambda _pid, name, value=None: name in allowed)
    monkeypatch.setattr(api, "_music_db", lambda: world.db)

    def isolated(path, *, what, governed, timeout):
        assert (what, governed) == ("endless", False) and timeout > 60
        return world.analyze(path)

    monkeypatch.setattr("core.analysis.isolated.analyze", isolated)

    def resolve(kind, item_id, part=None):
        assert (kind, item_id) == ("track", 7)
        if isinstance(world.source, P.Refused):
            raise world.source
        return world.source

    monkeypatch.setattr(P, "resolve", resolve)
    app = Flask(__name__)
    app.register_blueprint(api.bp)

    def ask():
        r = app.test_client().get("/api/player/music/endless/7")
        return r.status_code, r.get_json()

    ask.allowed = allowed
    return ask


def test_the_route(world, get):
    world.source = Source("file", path=world.song(), private={"file_id": 3})
    assert get() == (200, {"success": True, "ready": False})
    world.done()
    assert get() == (200, {"success": True, "ready": True, "suited": True, "why": None, "beat": 0.5,
                           "last": 90.0, "jumps": [[90.0, 30.0, 0.012]]})


def test_a_song_this_profile_cant_play_says_nothing(world, get):
    world.source = P.Refused(404, "not_found", "That song isn't in your library.")
    status, body = get()
    assert (status, body["success"], body["error"]) == (404, False, "not_found")
    world.source = Source("file", path=world.song(), private={"file_id": 3})
    get.allowed.clear()
    assert get()[0] == 403
    assert world.asked == []


def test_a_song_only_the_media_server_has_just_repeats(world, get):
    world.source = Source("relay", url="http://server/song")
    status, body = get()
    assert (status, body["ready"], body["suited"], body["why"]) == (200, True, False, "unreadable")
