"""a queue's songs that aren't in the library: the whole song from youtube when
one fits, deezer's clip when none does, and only a clean clip for a kid."""

from __future__ import annotations

import threading

import pytest
from flask import Flask, Response

from api import player_missing as api
from core.player import missing_songs as M
from core.player import settings
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from database.player_database import PlayerDatabase

SONG = {"title": "Blue", "artist": "Joni", "album": "Blue", "duration_ms": 180_000}
HIT = {"id": 77, "title": "Blue", "preview": "https://clips/old", "duration": 181,
       "artist": {"name": "Joni"}, "album": {"title": "Blue", "cover_xl": "https://art/blue"}}


class Deezer:
    def __init__(self, hit=HIT, explicit=False):
        self.hit, self.explicit, self.looked_up = hit, explicit, 0

    def search_track(self, artist, title):
        return self.hit and {**self.hit, "explicit_lyrics": self.explicit}

    def get_track_preview(self, track_id):
        self.looked_up += 1
        return {"url": f"https://clips/{track_id}", "explicit": self.explicit}


class Config:
    source = "youtube"

    def get(self, key, default=None):
        return self.source if key == "download_source.stream_source" else default


def stream(url="https://audio/1"):
    return OTF.ResolvedOtfStream(url=url, content_type="audio/webm", headers={"X": "1"})


@pytest.fixture
def web(tmp_path, monkeypatch):
    """(client, world): the two routes over a real database, with the outside faked"""
    music = MusicDatabase(str(tmp_path / "music.db"))
    people = PlayerDatabase(str(tmp_path / "player.db"))
    OTF.clear_stream_cache()
    M._clip_urls.clear()

    class World:
        db, players = music, people
        deezer, config = Deezer(), Config()
        clean, found, status, proxied, served, looks = False, stream(), 206, [], [], []

    world = World()

    def resolve(db, row, **_kw):
        world.looks.append((row["title"], row["artist"], row["duration_ms"]))
        return world.found

    def proxy(url, extra_headers=None, on_error=None):
        world.proxied.append((url, extra_headers))
        return Response(b"sound", status=world.status)

    monkeypatch.setattr(OTF, "resolve_stream", resolve)
    monkeypatch.setattr(api, "_db", lambda: music)
    monkeypatch.setattr(api, "_clean", lambda: world.clean)
    monkeypatch.setattr(api, "get_current_profile_id", lambda: 2)
    monkeypatch.setattr("database.player_database.get_player_database", lambda: people)
    monkeypatch.setattr(api, "_deps", {})
    api.configure(config_manager=world.config, deezer=lambda: world.deezer, proxy=proxy,
                  serve_file=lambda path: world.served.append(path) or Response(b"file"))
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(api.bp)
    return app.test_client(), world


def find(client, **over):
    return client.post("/api/player/music/missing", json={**SONG, **over})


def test_the_whole_song_plays_when_one_fits(web):
    client, world = web
    got = find(client).get_json()
    assert got == {"success": True, "key": got["key"], "url": f"/api/player/music/missing/{got['key']}",
                   "clip": False, "seconds": 180, "image_url": None, "mime": "audio/webm",
                   "stream_url": None}         # nobody's signed in here, so there's nobody to sign for
    assert world.looks == [("Blue", "Joni", 180_000)]       # its length goes along, to be matched
    heard = client.get(got["url"])
    assert (heard.status_code, heard.data) == (206, b"sound")
    assert world.proxied == [("https://audio/1", {"X": "1"})]


def test_a_clip_when_there_is_no_whole_song(web):
    client, world = web
    world.found = None
    got = find(client).get_json()
    assert (got["clip"], got["seconds"], got["key"], got["image_url"]) == (True, 30, "c77", "https://art/blue")
    assert got["mime"] == "audio/mpeg"
    client.get(got["url"])
    client.get(got["url"])
    # a fresh address, asked once for all the ranges a browser wants
    assert [u for u, _h in world.proxied] == ["https://clips/77"] * 2 and world.deezer.looked_up == 1


def test_a_look_that_takes_too_long_gives_the_clip(web, monkeypatch):
    client, world = web
    done = threading.Event()
    monkeypatch.setattr(OTF, "resolve_stream", lambda db, row: done.wait(10))
    try:
        got = M.find(world.db, SONG, deezer=lambda: world.deezer, wait_s=0.05)
    finally:
        done.set()
    assert got["clip"] is True


def test_nothing_anywhere_is_not_found(web):
    client, world = web
    world.found, world.deezer.hit = None, None
    assert find(client).status_code == 404
    assert find(client, title="").status_code == 400


def test_a_clip_of_another_length_is_another_version(web):
    client, world = web
    world.found, world.deezer.hit = None, {**HIT, "duration": 400}
    assert find(client).status_code == 404
    assert find(client, duration_ms=0).status_code == 200     # nothing to compare with
    assert find(client, duration_ms=390_000).status_code == 200


def test_clips_come_first_when_the_server_streams_clips(web):
    client, world = web
    world.config.source = "deezer_preview"
    assert find(client).get_json()["clip"] is True and world.looks == []
    world.deezer.hit = None
    assert find(client).get_json()["clip"] is False


def test_a_clean_profile_hears_clean_clips_and_nothing_else(web):
    client, world = web
    whole = find(client).get_json()["url"]
    world.clean, world.looks = True, []
    got = find(client).get_json()
    assert got["clip"] is True and world.looks == []
    assert client.get(got["url"]).status_code == 206
    assert client.get(whole).status_code == 404
    world.deezer.explicit = True
    M._clip_urls.clear()
    assert find(client).status_code == 404
    # the key was made by someone else: checked again
    assert client.get(got["url"]).status_code == 404


def test_a_profile_that_may_not_search_hears_no_whole_song(web, monkeypatch):
    client, world = web
    whole = find(client).get_json()["url"]
    monkeypatch.setattr(api, "enforcing", lambda: True)
    monkeypatch.setattr(api, "can", lambda _ctx, row: row != "music.search")
    assert find(client).status_code == 403
    assert client.get(whole).status_code == 404
    # it hears the clips a server that streams clips always played it
    world.config.source = "deezer_preview"
    assert find(client).get_json()["clip"] is True
    world.deezer.hit = None
    assert find(client).status_code == 404


def test_the_setting_turns_it_off(web):
    client, world = web
    settings.put(world.players, 2, {"play_missing_songs": False})
    answer = find(client)
    assert (answer.status_code, answer.get_json()["error"]) == (409, "off") and world.looks == []


def test_an_address_that_stopped_working_is_looked_up_once_more(web):
    client, world = web
    url = find(client).get_json()["url"]
    world.status = 502
    assert client.get(url).status_code == 502
    assert len(world.proxied) == 2


def test_a_copy_a_music_app_left_is_played_from_disk(web, tmp_path):
    client, world = web
    got = find(client).get_json()
    kept = tmp_path / "otf-1.m4a"
    kept.write_bytes(b"x")
    with world.db._get_connection() as conn:
        conn.execute("UPDATE subsonic_otf_tracks SET file_path = ? WHERE id = ?", (str(kept), int(got["key"][1:])))
        conn.commit()
    assert client.get(got["url"]).data == b"file"
    assert world.served == [str(kept)] and world.proxied == []


def test_made_up_keys_are_nothing(web):
    client, _world = web
    for key in ("s999", "x1", "s", "sabc", "c-1"):
        assert client.get(f"/api/player/music/missing/{key}").status_code == 404
