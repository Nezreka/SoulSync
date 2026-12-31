"""the sound between two songs, the server's half (core/player/blend.py and its
route): made once per pair and way, kept, found again, and only for who may
play both songs. what it sounds like is tests/test_song_blend.py"""

from __future__ import annotations

import json
import os
import threading
import time

import pytest
from flask import Flask, g

from api import media_analysis as api
from api import player_stream
from core.player import blend as B
from core.player import playable as P
from core.player.playable import Source
from database.music_database import MusicDatabase

MADE = {"kind": "beat", "why": None, "out_s": 170.0, "lead_s": 2.0, "over_s": 8.0, "own_s": 18.0, "seconds": 26.0,
        "in_s": 24.5, "beats": 16, "tempo": 1.02, "from_bpm": 120.0, "to_bpm": 117.6, "rate": 44100, "version": 1}


@pytest.fixture
def world(tmp_path, monkeypatch):
    class World:
        db = MusicDatabase(str(tmp_path / "music.db"))
        gate = threading.Event()

        def __init__(self):
            self.asked, self.made, self.metas = [], dict(MADE), {}
            self.sources = {n: self.song(n) for n in (1, 2, 3)}
            self.heard(1, duration_s=180.0, bpm=120.0, camelot="8A", trailing_silence_s=2.0, mix_out_s=172.0)
            self.heard(2, duration_s=200.0, bpm=118.0, camelot="8A", leading_silence_s=0.4, mix_in_s=0.6)
            self.heard(3, duration_s=200.0, bpm=118.0, camelot="2B")

        def song(self, n):
            path = tmp_path / f"{n}.flac"
            path.write_bytes(b"x" * (100 + n))
            return Source("file", "audio/flac", path=str(path), private={"file_id": 10 + n})

        def heard(self, n, **what):
            from core.analysis import music_analysis
            music_analysis.ensure_tables(self.db)
            row = {"track_id": n, "file_id": 10 + n, "analyzed_at": 1.0, **what}
            with self.db._get_connection() as conn:
                conn.execute(f"INSERT OR REPLACE INTO lib2_music_analysis ({', '.join(row)}) "
                             f"VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
                conn.commit()

        def analyze(self, path, args):
            self.asked.append((path, args))
            assert self.gate.wait(10)
            if isinstance(self.made, Exception):
                raise self.made
            with open(args["save"], "wb") as f:
                f.write(b"sound" * 100)
            return self.made

        def ask(self, a=1, b=2, **kw):
            return B.ask(self.db, (a, self.sources[a]), (b, self.sources[b]), analyze=self.analyze, **kw)

        def done(self):
            self.gate.set()
            for t in threading.enumerate():
                if t.name == "blend":
                    t.join(10)

    monkeypatch.setattr(B, "folder", lambda: tmp_path / "blends")
    monkeypatch.setattr(B, "_failed", {})
    monkeypatch.setattr(B, "_running", set())
    w = World()
    monkeypatch.setattr("core.analysis.automix.get_track_album_meta", lambda _db, ids: {i: w.metas.get(i, {}) for i in ids})
    yield w
    w.done()


def test_a_blend_is_made_once_and_kept(world):
    assert world.ask() is None
    assert world.ask() is None              # still at it, and not started twice
    world.done()
    found = world.ask()
    assert {k: found[k] for k in MADE} == MADE
    assert (found["from"], found["to"], os.path.exists(B.path_of(found["key"]))) == (1, 2, True)
    assert len(world.asked) == 1
    path, args = world.asked[0]
    assert (path, args["to"]) == (world.sources[1].path, world.sources[2].path)
    # where the first song's sound ends, and where each is mixed
    assert (args["a_end"], args["a_cue"], args["b_cue"]) == (178.0, 172.0, 0.6)
    assert (args["keys_fit"], args["beats"], args["from_bpm"], args["to_bpm"]) == (True, True, 120.0, 118.0)


def test_another_way_another_level_or_another_file_is_another_blend(world):
    world.gate.set()

    def make(**kw):
        world.ask(**kw)
        world.done()
        return world.ask(**kw)["key"]

    keys = [make(), make(mode="smart_fades"), make(longest=6), make(from_db=-3.2), make(to_db=1), make(b=3)]
    with open(world.sources[1].path, "ab") as f:
        f.write(b"more")
    keys.append(make())
    assert len(set(keys)) == len(keys) == len(world.asked)
    assert [a["beats"] for _, a in world.asked[:2]] == [True, False]
    assert world.asked[5][1]["keys_fit"] is False


def test_songs_that_need_nothing_between_them(world):
    world.metas = {1: {"album_id": 5, "track_number": 1, "disc_number": 1},
                   2: {"album_id": 5, "track_number": 2, "disc_number": 1}}
    assert world.ask() == {"kind": "none", "why": "album"}
    world.metas = {}
    world.heard(2, duration_s=20.0)
    assert world.ask() == {"kind": "none", "why": "short"}
    world.sources[2].private["file_id"] = 99        # another copy, not listened to yet
    assert world.ask() == {"kind": "none", "why": "not_analysed"}
    os.remove(world.sources[1].path)
    assert world.ask() == {"kind": "none", "why": "unreadable"}
    world.sources[1] = Source("relay", url="http://server/song")
    assert world.ask() == {"kind": "none", "why": "unreadable"}
    assert world.asked == []


def test_one_that_goes_wrong_isnt_tried_all_the_time(world):
    world.made = RuntimeError("no")
    now = time.time()
    assert world.ask(now=now) is None
    world.done()
    assert world.ask(now=now + 60) == {"kind": "none", "why": "unreadable"}
    assert len(world.asked) == 1
    world.made = dict(MADE)
    assert world.ask(now=now + B.FAILED_FOR_S + 1) is None
    world.done()
    assert world.ask()["kind"] == "beat"


def test_two_at_a_time(world):
    assert [world.ask(), world.ask(longest=5), world.ask(longest=6)] == [None] * 3
    assert len(world.asked) <= 2
    world.done()
    world.ask(longest=6)
    world.done()
    assert world.ask(longest=6)["kind"] == "beat"


def test_the_ones_not_heard_for_longest_go_first(world):
    world.gate.set()
    keys = []
    for n in (4, 5, 6):
        world.ask(longest=n)
        world.done()
        keys.append(world.ask(longest=n)["key"])
    for age, key in zip((30, 20, 10), keys, strict=True):
        os.utime(B.path_of(key), (time.time() - age,) * 2)
    assert B.about(keys[0])                          # played again just now
    B._tidy(keep=1000)
    assert [B.about(k) is not None for k in keys] == [True, False, True]
    assert sorted(f.suffix for f in B.folder().iterdir()) == [".flac", ".flac", ".json", ".json"]


@pytest.mark.parametrize("key", ["", "../secret", "0" * 31, "Z" * 32, "0" * 32, "/etc/passwd"])
def test_a_name_that_isnt_one(world, key):
    assert B.about(key) is None


@pytest.fixture
def get(world, monkeypatch):
    allowed = {"music.access"}
    monkeypatch.setattr("core.permissions.enforcing", lambda: True)
    monkeypatch.setattr("core.permissions.can", lambda _pid, name, value=None: name in allowed)
    monkeypatch.setattr(api, "_music_db", lambda: world.db)
    monkeypatch.setattr(player_stream, "_sign_cast_token", lambda pid, kind, item, part, device_id=None: f"{pid}-{kind}-{item}")

    def isolated(path, *, what, governed, timeout, args):
        assert (what, governed) == ("blend", False) and timeout >= 60
        return world.analyze(path, args)

    monkeypatch.setattr("core.analysis.isolated.analyze", isolated)

    def music(item_id):
        if int(item_id) not in world.sources:
            raise P.Refused(404, "not_found", "That song isn't in your library.")
        return world.sources[int(item_id)]

    monkeypatch.setattr("core.player.sources.music.locate", music)
    app = Flask(__name__)
    app.register_blueprint(api.bp)

    @app.before_request
    def who():
        g.profile_id = 3

    def ask(path="1/2", **query):
        r = app.test_client().get(f"/api/player/music/blend/{path}", query_string=query)
        return r.status_code, r.get_json()

    ask.allowed, ask.app = allowed, app
    return ask


def test_the_route(world, get):
    assert get() == (200, {"success": True, "ready": False})
    world.done()
    status, body = get()
    key = body.pop("id")
    assert (status, body.pop("success"), body.pop("ready")) == (200, True, True)
    assert body.pop("url") == f"/api/player/stream/blend/{key}"
    assert body.pop("stream_url") == f"/api/player/token-stream/blend/{key}?ct=3-blend-{key}"
    assert body == {k: v for k, v in MADE.items() if k != "version"}
    assert not any(str(world.sources[1].path) in json.dumps(b) for b in (body,))


def test_the_route_reads_what_is_asked_and_keeps_it_sane(world, get):
    world.gate.set()
    get(mode="smart_fades", longest=99, from_db=-60, to_db="nan")
    world.done()
    args = world.asked[0][1]
    assert (args["beats"], args["longest"], args["from_db"], args["to_db"]) == (False, 16.0, -24.0, 0.0)
    assert get(mode="off")[0] == 400
    assert get("1/99")[:1] == (404,)
    world.sources[2] = Source("relay", url="http://server/song")
    assert get() == (200, {"success": True, "ready": True, "kind": "none", "why": "unreadable"})


def test_only_who_may_play_both_songs_hears_it(world, get):
    world.gate.set()
    get()
    world.done()
    key = get()[1]["id"]
    with get.app.test_request_context():
        source = P.resolve("blend", key)
        assert (source.path, source.mime, source.duration) == (B.path_of(key), "audio/flac", 26.0)
        gone = world.sources.pop(2)
        with pytest.raises(P.Refused) as no:
            P.resolve("blend", key)
        assert no.value.status == 404
        world.sources[2] = gone
        with pytest.raises(P.Refused):
            P.resolve("blend", "0" * 32)
        get.allowed.clear()
        with pytest.raises(P.Refused) as no:
            P.resolve("blend", key)
        assert no.value.status == 403
    assert get()[0] == 403
