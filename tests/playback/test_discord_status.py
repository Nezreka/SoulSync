"""what a profile plays, on its Discord profile"""

from __future__ import annotations

import json
import os
import struct
import threading
import time
from types import SimpleNamespace

import pytest
from flask import Flask, g

import api.discord_status as routes
import api.player as player_api
from core.playback import discord_helper as H
from core.playback import discord_status as D
from core.playback import playing, record_play
from core.player import presence

APP = "123456789012345678"
SONG = {"title": "Angel", "artist": "Massive Attack", "album": "Mezzanine", "duration": 380.0, "position": 10.0,
        "cover": "https://cdn-images.dzcdn.net/images/cover/x/1000x1000.jpg"}


class FakeDiscord:
    """the far end of the pipe: reads frames, answers like Discord does"""

    def __init__(self, refuse=None, ping=False):
        self.refuse, self.ping = refuse, ping
        self.got, self.pongs, self.out, self.closed, self.gone = [], [], b"", False, False
        self.pieces = 3

    def _say(self, op, data):
        body = json.dumps(data).encode()
        self.out += struct.pack("<II", op, len(body)) + body

    def write(self, data):
        if self.gone:
            raise OSError("broken pipe")
        op, size = struct.unpack("<II", data[:8])
        assert size == len(data) - 8
        body = json.loads(data[8:])
        if op == H.PONG:
            self.pongs.append(body)
            return
        self.got.append((op, body))
        if op == H.HANDSHAKE:
            if self.refuse:
                self._say(H.CLOSE, {"code": 4000, "message": self.refuse})
            else:
                self._say(H.FRAME, {"cmd": "DISPATCH", "evt": "READY"})
            return
        if self.ping:
            self._say(H.PING, {"n": 1})
        self._say(H.FRAME, {"cmd": body["cmd"], "nonce": body["nonce"], "evt": None})

    def read(self, n):
        part, self.out = self.out[:min(n, self.pieces)], self.out[min(n, self.pieces):]
        return part

    def close(self):
        self.closed = True

    @property
    def shown(self):
        return [b["args"]["activity"] for op, b in self.got if op == H.FRAME]


def discord_with(*lines):
    """a Discord whose pipes open in turn; an exception is one that isn't there"""
    lines = list(lines)

    def opener(path):
        line = lines.pop(0) if lines else FileNotFoundError()
        if isinstance(line, Exception):
            raise line
        return line
    return H.Discord(APP, opener=opener, where=lambda: ["a", "b", "c"])


# ── talking to discord ───────────────────────────────────────────────────

def test_a_song_goes_out_the_way_discord_wants_it():
    far = FakeDiscord(ping=True)
    discord = discord_with(FileNotFoundError(), far)
    discord.show(H.activity(SONG, 1000.0))
    assert far.got[0] == (H.HANDSHAKE, {"v": 1, "client_id": APP})
    op, sent = far.got[1]
    assert op == H.FRAME and sent["cmd"] == "SET_ACTIVITY" and sent["args"]["pid"] and sent["nonce"]
    assert sent["args"]["activity"] == {
        "type": 2, "status_display_type": 2, "details": "Angel", "state": "Massive Attack", "instance": False,
        "timestamps": {"start": 990, "end": 1370},
        "assets": {"large_image": SONG["cover"], "large_text": "Mezzanine"}}
    assert far.pongs == [{"n": 1}]


def test_words_fit_what_discord_takes():
    a = H.activity({"title": "U", "artist": "x" * 300, "album": "7"}, 0)
    assert a["details"] == '"U"'
    assert len(a["state"]) == 128 and a["state"].endswith("…")
    assert "assets" not in a and "end" not in a["timestamps"]


def test_over_a_real_pipe(tmp_path):
    """the system's own: a named pipe on windows, a socket elsewhere. under a
    name of its own, a Discord on this computer isn't asked"""
    far = FakeDiscord(ping=True)
    far.pieces = 1 << 20
    ready = threading.Event()
    if os.name == "nt":
        from multiprocessing.connection import Listener
        path = r"\\.\pipe\soulsync-test-%d" % os.getpid()

        def serve():
            with Listener(path, "AF_PIPE") as listener:
                ready.set()
                with listener.accept() as conn:
                    while len(far.got) < 3 or not far.pongs or len(far.pongs) < 2:
                        far.write(conn.recv_bytes())
                        if far.out:
                            conn.send_bytes(far.read(1 << 20))
    else:
        import socket
        import tempfile
        # a socket's path has to be short
        path = os.path.join(tempfile.mkdtemp(), "ipc")

        def serve():
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(path)
                listener.listen(1)
                ready.set()
                conn, _ = listener.accept()
                with conn:
                    while len(far.got) < 3 or len(far.pongs) < 2:
                        head = conn.recv(8, socket.MSG_WAITALL)
                        far.write(head + conn.recv(struct.unpack("<II", head)[1], socket.MSG_WAITALL))
                        conn.sendall(far.read(1 << 20))
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    assert ready.wait(10)
    discord = H.Discord(APP, where=lambda: [path + "-not-there", path])
    discord.show(H.activity(SONG, 1000.0))
    discord.show(None)
    t.join(10)
    discord.close()
    assert not t.is_alive()
    assert [a and a["details"] for a in far.shown] == ["Angel", None]


def test_no_discord_and_one_that_says_no():
    with pytest.raises(H.NoDiscord):
        discord_with().show(None)
    far = FakeDiscord(refuse="Invalid Client ID")
    with pytest.raises(H.Refused, match="Invalid Client ID"):
        discord_with(far).show(None)
    assert far.closed


# ── keeping in step ──────────────────────────────────────────────────────

def test_only_a_change_is_sent_and_never_too_often():
    far = FakeDiscord()
    status = H.Status(discord_with(far))
    status.tick(SONG, 1000.0)
    # the same song going on, a beat a second late
    status.tick({**SONG, "position": 15.0}, 1006.0)
    assert len(far.shown) == 1
    # a jump, then another right after: the second waits its turn
    status.tick({**SONG, "position": 100.0}, 1010.0)
    status.tick({**SONG, "title": "Teardrop", "position": 0}, 1011.0)
    assert len(far.shown) == 2
    status.tick({**SONG, "title": "Teardrop", "position": 4}, 1015.0)
    assert [a["details"] for a in far.shown] == ["Angel", "Angel", "Teardrop"]
    # paused: off the profile, once
    status.tick(None, 1020.0)
    status.tick(None, 1030.0)
    assert far.shown[3:] == [None]


def test_nothing_playing_never_opens_discord():
    asked = []
    status = H.Status(H.Discord(APP, opener=lambda p: asked.append(p), where=lambda: ["a"]))
    status.tick(None, 1000.0)
    status.clear()
    assert asked == []


def test_a_discord_started_again_gets_the_song_again():
    first, second = FakeDiscord(), FakeDiscord()
    status = H.Status(discord_with(first, second))
    status.tick(SONG, 1000.0)
    first.gone = True
    status.tick({**SONG, "title": "Teardrop"}, 1010.0)
    assert first.closed and status.problem
    # not at once, and then without anything having changed
    status.tick({**SONG, "title": "Teardrop"}, 1015.0)
    assert second.shown == []
    status.tick({**SONG, "title": "Teardrop"}, 1026.0)
    assert [a["details"] for a in second.shown] == ["Teardrop"] and status.problem == ""


def test_a_discord_started_again_in_the_middle_of_a_song():
    first, second = FakeDiscord(), FakeDiscord()
    status = H.Status(discord_with(first, second))
    status.tick(SONG, 1000.0)
    first.gone = True
    for later in range(3, 90, 3):
        status.tick({**SONG, "position": 10.0 + later}, 1000.0 + later)
    assert [a["details"] for a in second.shown] == ["Angel"]


def test_a_discord_that_went_has_nothing_to_take_off():
    first, second = FakeDiscord(), FakeDiscord()
    status = H.Status(discord_with(first, second))
    status.tick(SONG, 1000.0)
    first.gone = True
    status.tick(None, 1010.0)
    status.tick(None, 1030.0)
    assert second.got == []


def test_stopping_takes_the_status_off():
    far = FakeDiscord()
    status = H.Status(discord_with(far))
    status.tick(SONG, 1000.0)
    status.clear()
    assert far.shown[-1] is None and far.closed


# ── what plays ───────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def clean(monkeypatch):
    private = set()
    monkeypatch.setattr("core.personalized.listening_privacy.in_private_session",
                        lambda db, pid, now=None, unsure=False: pid in private)
    monkeypatch.setattr("core.personalized.listening_privacy.private_context",
                        lambda db, pid, ctx: bool(ctx and ctx.get("id") == 66))
    for store in (presence._sessions, playing._said, D._heard, D._covers):
        store.clear()
    yield SimpleNamespace(private=private)
    for store in (presence._sessions, playing._said, D._heard, D._covers):
        store.clear()


def beat(pid=2, title="Angel", *, now, position=5.0, is_playing=True, session="tab", item_type="track", **more):
    return presence.beat(pid, {
        "session": session, "item_type": item_type, "item_id": "7", "position": position, "duration": 380,
        "playing": is_playing, "meta": {"title": title, "subtitle": "Massive Attack", "parent_title": "Mezzanine"},
        **more}, now=now)


def test_a_player_that_beats(clean):
    beat(now=1000.0)
    beat(3, "Someone else's", now=1000.0)
    assert playing.song_of(None, 2, now=1004.0) == {
        "title": "Angel", "artist": "Massive Attack", "album": "Mezzanine", "duration": 380.0, "position": 9.0}
    beat(now=1008.0, is_playing=False)
    assert playing.song_of(None, 2, now=1008.0) is None
    beat(now=1010.0, item_type="movie")
    assert playing.song_of(None, 2, now=1010.0) is None


def test_a_private_session_and_a_playlist_that_does_not_count_say_nothing(clean):
    beat(now=1000.0, context={"type": "playlist", "id": 66})
    assert playing.song_of(None, 2, now=1001.0) is None
    beat(now=1002.0, context={"type": "playlist", "id": 5})
    assert playing.song_of(None, 2, now=1003.0)
    clean.private.add(2)
    assert playing.song_of(None, 2, now=1003.0) is None


def test_a_player_that_only_says_it_started():
    song = {"title": "Angel", "artist": "Massive Attack", "album": "Mezzanine", "duration_seconds": 100}
    playing.say(2, song, now=1000.0)
    assert playing.song_of(None, 2, now=1050.0)["position"] == 50.0
    # held at the end for a moment, then it's over
    assert playing.song_of(None, 2, now=1110.0)["position"] == 100.0
    assert playing.song_of(None, 2, now=1116.0) is None
    # it went on somewhere else in the song, then paused
    playing.say(2, song, position=80, now=2000.0)
    assert playing.song_of(None, 2, now=2005.0)["position"] == 85.0
    playing.say(2, song, playing=False, now=2006.0)
    assert playing.song_of(None, 2, now=2006.0) is None


def test_the_last_one_started_wins():
    playing.say(2, {"title": "Dock song", "duration_seconds": 300}, now=1000.0)
    beat(now=1010.0)
    assert playing.song_of(None, 2, now=1011.0)["title"] == "Angel"
    playing.say(2, {"title": "Dock song 2", "duration_seconds": 300}, now=1020.0)
    assert playing.song_of(None, 2, now=1021.0)["title"] == "Dock song 2"


# ── the accounts hear about every player ─────────────────────────────────

def test_newly_heard_once_per_song_and_not_when_skipped():
    assert presence.newly_heard(beat(now=1000.0, position=0)) is False
    assert presence.newly_heard(beat(now=1008.0, position=8)) is True
    assert presence.newly_heard(beat(now=1016.0, position=16)) is False
    assert presence.newly_heard(beat(now=1020.0, position=5, item_type="movie")) is False
    # the song again after something else is a new listen
    assert presence.newly_heard(beat(now=1030.0, position=3)) is True


def test_a_beat_tells_the_accounts_but_is_not_remembered(monkeypatch):
    told = []
    monkeypatch.setattr("core.playback.now_playing.queue_now_playing",
                        lambda db, cfg, pid, track: told.append((pid, track)) or 1)
    monkeypatch.setattr(player_api, "get_database", lambda: None)
    monkeypatch.setattr(player_api, "_shares", lambda pid: False)
    monkeypatch.setattr(player_api, "_beat_client", dict)
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(player_api.create_blueprint())
    c = app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 2
    body = {"session": "tab", "item_type": "track", "item_id": "7", "position": 5, "duration": 380, "playing": True,
            "meta": {"title": "Angel", "subtitle": "Massive Attack", "parent_title": "Mezzanine"}}
    for _ in range(2):
        assert c.post("/api/player/presence", json=body).status_code == 200
    assert told == [(2, {"title": "Angel", "artist": "Massive Attack", "album": "Mezzanine",
                         "duration_seconds": 380.0})]
    assert playing._said == {}
    # one that isn't in the library may be a clip
    c.post("/api/player/presence", json={**body, "item_id": "missing:abc"})
    c.post("/api/player/presence", json={**body, "item_id": "8", "context": {"type": "playlist", "id": 66}})
    assert len(told) == 1


def test_the_sidebar_player_is_remembered(monkeypatch):
    monkeypatch.setattr("core.playback.now_playing.queue_now_playing", lambda *a: 0)
    record_play.now_playing(None, None, 2, {"title": "Angel", "artist": "M", "album": "", "duration_seconds": 9})
    assert playing.song_of(None, 2)["title"] == "Angel"


# ── the cover ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://192.168.1.5:32400/photo?X-Plex-Token=secret", "https://plex.example.com/art/1",
    "https://cdn-images.dzcdn.net/x.jpg?token=1", "https://me:pw@i.scdn.co/x", "/library/metadata/1/thumb",
    "https://evil-dzcdn.net/x.jpg", "https://i.scdn.co/" + "x" * 300, None])
def test_only_a_public_cover_leaves(url):
    assert D.public_cover(url) is None


def test_the_cover_is_found_once_and_kept():
    asked = []
    done = threading.Event()

    def find(artist, album):
        asked.append(album)
        done.set()
        return SONG["cover"]
    assert D.cover_for("Massive Attack", "Mezzanine", find=find) is None
    assert done.wait(5)
    D._looker.submit(lambda: None).result(5)
    assert D.cover_for("massive attack", "MEZZANINE", find=find) == SONG["cover"]
    assert asked == ["Mezzanine"]
    # none found: asked again much later, not every few seconds
    D.cover_for("A", "Nothing", find=lambda *a: asked.append("n") and None, now=1000.0)
    D.cover_for("A", "Nothing", find=lambda *a: asked.append("n") and None, now=1100.0)
    D._looker.submit(lambda: None).result(5)
    assert asked == ["Mezzanine", "n"]


# ── turning it on, and the helper ────────────────────────────────────────

class Config(dict):
    def set(self, k, v):
        self[k] = v


@pytest.fixture
def world(tmp_path, monkeypatch):
    from database.player_database import PlayerDatabase
    db = PlayerDatabase(str(tmp_path / "player.db"))
    config = Config({"discord.application_id": APP})
    who = SimpleNamespace(pid=2, admin=False)
    monkeypatch.setattr(routes, "_player_db", lambda: db)
    monkeypatch.setattr(routes, "_config", lambda: config)
    monkeypatch.setattr(routes, "get_current_profile_id", lambda: who.pid)
    monkeypatch.setattr("core.guest.is_guest", lambda pid, db=None: pid == 9)
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: None)
    monkeypatch.setattr("core.permissions.has_permission", lambda *a, **k: True, raising=False)
    monkeypatch.setattr(D, "cover_for", lambda *a, **k: None)
    monkeypatch.setattr(H, "found", lambda: True)
    app = Flask(__name__)
    app.secret_key = "t"

    @app.before_request
    def _who():
        g.is_admin, g.profile_id = who.admin, who.pid
    app.register_blueprint(routes.create_blueprint())
    c = app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 2
    return SimpleNamespace(db=db, config=config, who=who, c=c)


def test_off_until_turned_on_and_a_link_of_its_own(world):
    c = world.c
    assert c.get("/api/player/discord").get_json() == {
        "success": True, "on": False, "ready": True, "helper_connected": False}
    assert c.get("/api/player/discord/helper.py").status_code == 409
    assert c.put("/api/player/discord", json={"on": True}).get_json()["on"] is True
    token = D.get(world.db, 2)["token"]
    path = D.link_path(token)
    assert c.get(path).get_json() == {"song": None}
    beat(now=time.time())
    got = c.get(path)
    assert got.get_json()["song"]["title"] == "Angel" and got.headers["Cache-Control"] == "no-store"
    assert c.get("/api/player/discord").get_json()["helper_connected"] is True
    # a new link: the old one is done
    c.put("/api/player/discord", json={"new_link": True})
    assert c.get(path).status_code == 404
    assert c.get("/api/player/discord").get_json()["helper_connected"] is False
    path = D.link_path(D.get(world.db, 2)["token"])
    c.put("/api/player/discord", json={"on": False})
    assert c.get(path).status_code == 404 and D.get(world.db, 2) is None


def test_the_file_is_filled_in_and_runs(world, tmp_path):
    world.c.put("/api/player/discord", json={"on": True})
    got = world.c.get("/api/player/discord/helper.py?server=http://192.168.1.5:8008/soulsync/")
    assert "soulsync_discord.py" in got.headers["Content-Disposition"]
    space: dict = {"__name__": "helper"}
    exec(compile(got.get_data(as_text=True), "soulsync_discord.py", "exec"), space)  # noqa: S102 - our own file
    assert space["SERVER"] == "http://192.168.1.5:8008/soulsync" and space["APP_ID"] == APP
    assert D.is_link_path(space["LINK"], "GET")
    for bad in ('http://x"; import os #', "javascript:alert(1)", "http://a b"):
        assert world.c.get("/api/player/discord/helper.py", query_string={"server": bad}).status_code == 400


def test_the_desktop_app_gets_the_link_of_whoever_is_signed_in(world):
    c = world.c
    nothing = {"success": True, "path": "", "app": ""}
    assert c.get("/api/player/discord/link").get_json() == nothing
    c.put("/api/player/discord", json={"on": True})
    said = c.get("/api/player/discord/link")
    assert said.get_json() == {"success": True, "path": D.link_path(D.get(world.db, 2)["token"]), "app": APP}
    assert said.headers["Cache-Control"] == "no-store"
    assert c.get(said.get_json()["path"]).status_code == 200
    # the server's own discord has it: the app would say it twice
    D.turn_on(world.db, 2, here=True)
    assert c.get("/api/player/discord/link").get_json() == nothing


def test_what_only_an_admin_may(world):
    c = world.c
    assert c.put("/api/player/discord", json={"here": True}).status_code == 403
    assert c.put("/api/player/discord", json={"application_id": ""}).status_code == 403
    assert "application_id" not in c.get("/api/player/discord").get_json()
    world.who.admin = True
    assert c.put("/api/player/discord", json={"application_id": "abc"}).status_code == 400
    assert c.put("/api/player/discord", json={"application_id": "9" * 18}).get_json()["application_id"] == "9" * 18
    out = c.put("/api/player/discord", json={"here": True}).get_json()
    assert out["here"] is True and out["here_found"] is True
    # it shows one profile: the next one takes it over
    world.who.pid = 3
    c.put("/api/player/discord", json={"here": True})
    assert D.get(world.db, 2)["here"] == 0 and D.get(world.db, 3)["here"] == 1


def test_nobody_has_to_make_an_application(world):
    world.config["discord.application_id"] = ""
    assert D._APP_ID.fullmatch(D.APPLICATION_ID)
    assert world.c.get("/api/player/discord").get_json()["ready"] is True
    assert world.c.put("/api/player/discord", json={"on": True}).status_code == 200
    world.who.admin = True
    assert world.c.get("/api/player/discord").get_json()["built_in"] is True
    # an admin's own goes first, and one that isn't an ID is as good as none
    assert D.application_id(Config({"discord.application_id": APP})) == APP
    assert D.application_id(Config({"discord.application_id": "nope"})) == D.APPLICATION_ID


def test_no_application_and_the_guest(world, monkeypatch):
    world.config["discord.application_id"] = ""
    monkeypatch.setattr(D, "APPLICATION_ID", "")
    assert world.c.get("/api/player/discord").get_json()["ready"] is False
    assert world.c.put("/api/player/discord", json={"on": True}).status_code == 409
    world.who.pid = 9
    assert world.c.get("/api/player/discord").status_code == 403


def test_the_link_is_open_without_a_profile_and_nothing_else_is():
    from core.security.session_profile import no_profile_request_is_blocked as blocked
    good = D.link_path("a" * 43)
    assert blocked(good, "GET") is False
    for path, method in ((good, "POST"), (D.link_path("short"), "GET"), ("/api/player/discord", "GET"),
                         ("/api/player/discord/helper.py", "GET"), (good + "/../x", "GET")):
        assert blocked(path, method) is True


def test_a_deleted_profile_leaves_nothing(world):
    D.turn_on(world.db, 2)
    world.db.delete_profile_data(2)
    assert D.get(world.db, 2) is None


# ── the server's own discord ─────────────────────────────────────────────

def test_the_servers_own_discord_follows_the_profile(world, monkeypatch):
    monkeypatch.setattr(H, "GAP", 0)
    far = FakeDiscord()
    made = []

    def make(app_id):
        made.append(app_id)
        return discord_with(far)
    stop = threading.Event()
    t = threading.Thread(target=D.run_here, args=(lambda: world.db, lambda: None, world.config, stop),
                         kwargs={"discord": make, "every": 0.02}, daemon=True)
    t.start()

    def until(check):
        end = time.time() + 5
        while time.time() < end and not check():
            time.sleep(0.02)
        assert check()
    beat(now=time.time())
    time.sleep(0.1)
    assert made == []   # nobody turned it on
    D.turn_on(world.db, 2, here=True)
    until(lambda: far.shown and far.shown[-1]["details"] == "Angel")
    beat(now=time.time(), is_playing=False)
    until(lambda: far.shown[-1] is None)
    beat(now=time.time(), title="Teardrop")
    until(lambda: far.shown[-1] and far.shown[-1]["details"] == "Teardrop")
    D.turn_off(world.db, 2)
    until(lambda: far.shown[-1] is None and far.closed)
    assert made == [APP]
    stop.set()
    D._turned.set()
    t.join(5)
    assert not t.is_alive()
