"""a song that isn't in the library, on a tv: the paired device asks with its
own token and plays from an address that carries one, in the real app."""

from __future__ import annotations

from uuid import uuid4

import pytest
from flask.testing import FlaskClient

web_server = pytest.importorskip("web_server")

from core.connect import device_tokens as T  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.player import missing_songs as M  # noqa: E402

SONG = {"title": "Blue", "artist": "Joni", "duration_ms": 180_000}
AWAY = {CONNECT_ENVIRON_KEY: True}


@pytest.fixture
def tv(monkeypatch):
    """(ask, play, world): the device's own request, and its video node's bare one"""
    db = web_server.get_database()
    pid = db.create_profile("tv_%s" % uuid4().hex[:6], "#123456", None, is_admin=False)
    token, device = T.create(db, name="living room")
    assert T.pick_profile(db, device, pid)

    class World:
        profile, device_id, key, heard = pid, device, "s7", []

        def restrict(self):
            assert db.update_profile(pid, hide_explicit=True)

    world = World()
    monkeypatch.setattr(M, "find", lambda _db, song, **_kw: {
        "key": world.key, "clip": False, "seconds": 180, "image_url": None, "mime": "audio/mp4"})

    def audio(_db, key, *, clean=False, clips_only=False, **_kw):
        world.heard.append((key, clean, clips_only))
        return None if clean else web_server.app.response_class(b"sound", mimetype="audio/mp4")

    monkeypatch.setattr(M, "audio", audio)
    # the suite's own test client is signed in as the admin
    bare = FlaskClient(web_server.app, use_cookies=False)

    def ask():
        r = bare.post("/api/player/music/missing", json=SONG, headers={"X-Device-Token": token})
        assert r.status_code == 200, r.get_data(as_text=True)
        return r.get_json()

    yield ask, lambda url, **kw: bare.get(url, **kw), world
    T.revoke(db, device)
    db.delete_profile(pid)


def test_the_tv_plays_it_without_sending_a_header(tv):
    ask, play, world = tv
    got = ask()
    assert got["mime"] == "audio/mp4"
    r = play(got["stream_url"], environ_overrides=AWAY)
    assert (r.status_code, r.get_data()) == (200, b"sound")
    assert world.heard == [("s7", False, False)]
    # the plain address still wants to know who's asking
    for where in ({}, AWAY):
        assert play(got["url"], environ_overrides=where).status_code in (401, 403)
    assert world.heard == [("s7", False, False)]


def test_an_address_is_for_one_song_and_nothing_else(tv):
    ask, play, world = tv
    url = ask()["stream_url"]
    ct = url.split("ct=", 1)[1]
    for other in (f"/api/player/token-stream/missing/s8?ct={ct}", f"/api/player/token-stream/track/s7?ct={ct}",
                  "/api/player/token-stream/missing/s7", "/api/player/token-stream/missing/s7?ct=junk.junk"):
        assert play(other).status_code == 401, other
    assert world.heard == []


def test_an_address_ends_with_the_device(tv):
    ask, play, world = tv
    url = ask()["stream_url"]
    T.revoke(web_server.get_database(), world.device_id)
    assert play(url).status_code == 401
    assert world.heard == []


def test_what_the_profile_may_hear_is_asked_again_when_it_plays(tv):
    ask, play, world = tv
    url = ask()["stream_url"]
    world.restrict()
    assert play(url).status_code == 404
    assert world.heard == [("s7", True, True)]


def test_a_profile_that_lost_music_stops_too(tv, monkeypatch):
    ask, play, world = tv
    url = ask()["stream_url"]
    from core import permission_store
    real = permission_store.context_for
    monkeypatch.setattr(permission_store, "context_for", lambda db, pid, *a, **kw: (
        lambda ctx: {**ctx, "perms": {**(ctx.get("perms") or {}), "music.access": False}})(real(db, pid, *a, **kw)))
    assert play(url).status_code == 403
    assert world.heard == []


def test_a_play_on_the_tv_is_in_the_profiles_history(tv, monkeypatch):
    _ask, _play, world = tv
    seen = []
    monkeypatch.setattr("core.playback.record_play.record_play",
                        lambda db, pid, track, **kw: seen.append((pid, track["title"], kw["context"])) or
                        {"play_id": 5, "private": False, "skipped": False})
    db = web_server.get_database()
    token, device = T.create(db, name="kitchen")
    assert T.pick_profile(db, device, world.profile)
    r = FlaskClient(web_server.app).post("/api/library/log-play", headers={"X-Device-Token": token}, json={
        "track": {"id": 1, "title": "Blue", "artist": "Joni"}, "context": {"type": "mix", "id": "daily"}})
    T.revoke(db, device)
    assert r.get_json() == {"success": True, "play_id": 5}
    assert seen == [(world.profile, "Blue", {"type": "mix", "id": "daily"})]


def test_the_tv_that_plays_it_is_the_tv_that_asked(tv, monkeypatch):
    """a login at a music service plays for one listener (#2994). the video
    node's request names no device, and its next song looked like somebody else's"""
    from api import player_missing
    ask, play, world = tv
    seen = []

    class Logins:
        def find(self, _song, *, who, mp3):
            seen.append(who)
            return {"key": "d7", "clip": False, "seconds": 180, "image_url": None, "mime": "audio/flac"}

        def sound(self, _key, *, who, **_kw):
            seen.append(who)
            return web_server.app.response_class(b"sound", mimetype="audio/flac")

    monkeypatch.setitem(player_missing._deps, "own_logins", Logins())
    monkeypatch.setattr("core.playlists.account_isolation.refusal_for_request", lambda _service: None)
    monkeypatch.setattr(M, "find", lambda _db, song, own=None, **_kw: own(song))
    monkeypatch.setattr(M, "audio", lambda _db, key, own=None, **_kw: own(key))
    assert play(ask()["stream_url"], environ_overrides=AWAY).get_data() == b"sound"
    assert seen == [(world.profile, world.device_id)] * 2
