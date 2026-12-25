"""songs you don't own play whole from the server's own deezer login (#2994):
unscrambled as they play, only for who may use the login, and only while it's
free. everything else plays from youtube as before."""

from __future__ import annotations

import threading

import pytest
from flask import Flask, Response, g

from api import player_missing as api
from core.deezer_download_client import _CHUNK_SIZE as BLOCK
from core.deezer_download_client import _get_blowfish_key
from core.player import missing_songs as M
from core.player import own_deezer as D
from core.player import own_login as L
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from database.player_database import PlayerDatabase

SONG = {"title": "Blue", "artist": "Joni", "album": "Blue", "duration_ms": 180_000}
KEY = _get_blowfish_key("77")
PLAIN = bytes((i * 7 + i // 251) % 256 for i in range(BLOCK * 40 + 900))     # not whole blocks


def _scrambled(part, key):
    first = bytes(range(8))
    try:
        from Crypto.Cipher import Blowfish
        return Blowfish.new(key, Blowfish.MODE_CBC, first).encrypt(part)
    except ImportError:         # either library will do, as in the client itself
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        made = Cipher(algorithms.Blowfish(key), modes.CBC(first)).encryptor()
        return made.update(part) + made.finalize()


def scramble(data, key):
    out = bytearray()
    for n, at in enumerate(range(0, len(data), BLOCK)):
        part = data[at:at + BLOCK]
        if n % 3 == 0 and len(part) == BLOCK:
            part = _scrambled(part, key)
        out += part
    return bytes(out)


class Cdn:
    """deezer's file server: the scrambled file, in odd sized pieces"""

    def __init__(self, data=None):
        self.data = scramble(PLAIN, KEY) if data is None else data
        self.asked, self.closed, self.status, self.broken = [], 0, 206, set()

    def get(self, url, headers, stream, timeout):
        self.asked.append((url, headers["Range"]))
        first, last = headers["Range"].removeprefix("bytes=").split("-")
        first, last = int(first), min(int(last) if last else len(self.data) - 1, len(self.data) - 1)
        cdn, body = self, self.data[first:last + 1]

        class Up:
            status_code = 403 if url in cdn.broken else 416 if first >= len(cdn.data) else cdn.status
            headers = {"Content-Range": f"bytes {first}-{last}/{len(cdn.data)}" if first < len(cdn.data)
                       else f"bytes */{len(cdn.data)}", "Content-Length": str(len(body))}

            def iter_content(self, _size):
                for at in range(0, len(body), 5000):
                    yield body[at:at + 5000]

            def close(self):
                cdn.closed += 1
        return Up()


class Engine:
    def __init__(self):
        self.records = []

    def iter_records_for_source(self, source):
        assert source == "deezer"
        return iter(self.records)


class Login:
    """a signed in deezer client"""

    def __init__(self, name="downloads"):
        self.name, self.signed_in, self._engine, self.tokens = name, True, Engine(), 0
        self.qualities, self.asked = {"flac", "mp3_320"}, []

    def is_authenticated(self):
        return self.signed_in

    def _get_track_data(self, track_id):
        self.tokens += 1
        return {"TRACK_TOKEN": "t", "SNG_ID": track_id, "DURATION": "181", "FILESIZE_FLAC": str(len(PLAIN))}

    def _get_media_url(self, token, quality):
        self.asked.append(quality)
        return f"https://{self.name}/{quality}/{self.tokens}" if quality in self.qualities else None


class Catalog:
    def __init__(self):
        self.hits = [{"id": 77, "title": "Blue", "duration": 181, "artist": {"name": "Joni"},
                      "album": {"title": "Blue", "cover_xl": "https://art/blue"}}]

    def search_track(self, artist, title, pick=None):
        return pick(self.hits)

    @staticmethod
    def _pick_track_by_artist(results, artist, title):
        from core.deezer_client import DeezerClient
        return DeezerClient._pick_track_by_artist(results, artist, title)

    def get_track_preview(self, _id):
        return None


class Config(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


@pytest.fixture(scope="module")
def databases(tmp_path_factory):
    at = tmp_path_factory.mktemp("own-login")
    return MusicDatabase(str(at / "music.db")), PlayerDatabase(str(at / "player.db"))


@pytest.fixture
def web(databases, monkeypatch):
    music, people = databases
    OTF.clear_stream_cache()

    class World:
        cdn, login, catalog, config = Cdn(), Login(), Catalog(), Config()
        play_login, me, admin, device, clean, youtube = Login("plays"), 1, True, None, False, []

    world = World()
    real_send = D.send
    monkeypatch.setattr(D, "send", lambda *a, **kw: real_send(*a, **kw, get=world.cdn.get))

    def resolve(_db, row, **_kw):
        world.youtube.append(row["title"])
        return OTF.ResolvedOtfStream(url="https://yt", content_type="audio/webm", headers={})

    monkeypatch.setattr(OTF, "resolve_stream", resolve)
    monkeypatch.setattr("core.quality.source_map.quality_tier_for_source", lambda *_a, **_kw: "flac")
    monkeypatch.setattr("core.settings.config_manager", world.config)
    monkeypatch.setattr(api, "_db", lambda: music)
    monkeypatch.setattr(api, "_clean", lambda: world.clean)
    monkeypatch.setattr(api, "get_current_profile_id", lambda: world.me)
    monkeypatch.setattr("api.player_stream._request_device_id", lambda: world.device)
    monkeypatch.setattr("database.player_database.get_player_database", lambda: people)
    monkeypatch.setattr(api, "_deps", {})
    world.songs = D.DeezerSongs(world.config, lambda: world.login, lambda: world.catalog,
                                play_client=lambda: world.play_login)
    world.logins = L.OwnLogins([world.songs])
    api.configure(config_manager=world.config, deezer=lambda: world.catalog,
                  proxy=lambda url, **_kw: Response(b"youtube"), serve_file=lambda _p: Response(b"file"),
                  own_logins=world.logins)
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(api.bp)

    @app.before_request
    def who():
        g.profile_id, g.is_admin = world.me, world.admin

    return app.test_client(), world


def find(client, **over):
    return client.post("/api/player/music/missing", json={**SONG, **over}).get_json()


def test_the_song_plays_from_the_login_as_it_really_is(web):
    client, world = web
    got = find(client)
    assert (got["key"], got["clip"], got["seconds"], got["mime"]) == ("d77", False, 181, "audio/flac")
    assert (got["service"], got["image_url"]) == ("Deezer", "https://art/blue") and world.youtube == []
    heard = client.get(got["url"])
    assert heard.status_code == 200 and heard.data == PLAIN
    assert heard.headers["Content-Length"] == str(len(PLAIN)) and heard.headers["Accept-Ranges"] == "bytes"
    assert world.cdn.closed == 1 and world.login.tokens == 1       # found and played on one address


@pytest.mark.parametrize("first, last", [
    (0, None), (0, 0), (1, None), (BLOCK - 1, BLOCK), (BLOCK * 3, None), (BLOCK * 4 + 17, BLOCK * 9 + 3),
    (BLOCK * 40 + 5, None), (len(PLAIN) - 1, None), (5, len(PLAIN) + 999),
])
def test_a_seek_gives_exactly_the_bytes_asked_for(web, first, last):
    client, world = web
    url = find(client)["url"]
    heard = client.get(url, headers={"Range": f"bytes={first}-{'' if last is None else last}"})
    end = len(PLAIN) - 1 if last is None else min(last, len(PLAIN) - 1)
    assert heard.status_code == 206 and heard.data == PLAIN[first:end + 1]
    assert heard.headers["Content-Range"] == f"bytes {first}-{end}/{len(PLAIN)}"
    asked = world.cdn.asked[-1][1].removeprefix("bytes=").split("-")[0]
    assert int(asked) == first // BLOCK * BLOCK         # not the whole song again


def test_the_end_of_a_song_and_past_it(web):
    client, _world = web
    url = find(client)["url"]
    assert client.get(url, headers={"Range": "bytes=-500"}).data == PLAIN[-500:]
    past = client.get(url, headers={"Range": f"bytes={BLOCK * 50}-"})
    assert past.status_code == 416 and past.headers["Content-Range"] == f"bytes */{len(PLAIN)}"
    head = client.head(url)
    assert (head.status_code, head.headers["Content-Length"], head.data) == (200, str(len(PLAIN)), b"")


def test_an_address_that_stopped_working_is_asked_for_again(web):
    client, world = web
    url = find(client)["url"]
    world.cdn.broken.add("https://downloads/flac/1")
    assert client.get(url).data == PLAIN and world.login.tokens == 2


def test_a_browser_that_cant_seek_in_flac_gets_mp3(web):
    client, world = web
    client.set_cookie("ss_flac", "mp4")
    got = find(client)
    assert got["mime"] == "audio/mpeg" and world.login.asked == ["mp3_320"]
    client.get(got["url"])
    assert world.cdn.asked[-1][0] == "https://downloads/mp3_320/1"


def test_a_login_without_the_song_or_the_plan_leaves_it_to_youtube(web):
    client, world = web
    world.login.qualities = set()
    assert find(client)["key"][0] == "s"
    world.login.qualities, world.catalog.hits = {"flac"}, []
    assert find(client)["key"][0] == "s"
    world.login.signed_in = False
    assert find(client)["key"][0] == "s" and len(world.youtube) == 3


def test_another_version_is_not_the_song(web):
    client, world = web
    other = {**world.catalog.hits[0], "id": 5, "duration": 400}
    world.catalog.hits = [other]
    assert find(client)["key"][0] == "s"
    world.catalog.hits = [other, {**other, "id": 77, "duration": 179}]
    assert find(client)["key"] == "d77"         # the one that's as long as it, not the first


def test_a_login_that_is_downloading_is_left_alone(web):
    client, world = web
    world.login._engine.records = [{"state": "InProgress, Downloading"}]
    assert find(client)["key"][0] == "s"
    world.login._engine.records = [{"state": "Completed, Succeeded"}, {"state": "Errored"}]
    assert find(client)["key"] == "d77"


def test_a_login_only_for_playing_never_meets_a_download(web):
    client, world = web
    world.config[D.PLAY_ARL] = "second"
    world.login._engine.records = [{"state": "InProgress, Downloading"}]
    client.get(find(client)["url"])
    assert world.cdn.asked[-1][0].startswith("https://plays/") and world.login.tokens == 0
    # it stopped working: the other one plays, when that's free
    world.play_login.signed_in, world.songs._known = False, {}
    assert find(client)["key"][0] == "s"
    world.login._engine.records = []
    assert find(client)["key"] == "d77" and world.login.tokens == 1


def test_one_login_plays_for_one_listener(web, monkeypatch):
    client, world = web
    clock = [1000.0]
    monkeypatch.setattr(L.time, "monotonic", lambda: clock[0])
    world.device = 4
    client.get(find(client)["url"])
    assert find(client, title="Blue")["key"] == "d77"       # its own next song
    world.device = 5
    assert find(client)["key"][0] == "s"
    clock[0] += 182         # as long as that song is
    assert find(client)["key"] == "d77"


def test_who_may_use_the_servers_login(web):
    client, world = web
    url = find(client)["url"]
    world.me, world.admin = 3, False
    assert find(client)["key"][0] == "s" and client.get(url).status_code == 404
    world.config["security.share_connected_accounts"] = True
    assert find(client)["key"] == "d77" and client.get(url).data == PLAIN
    world.me = -7           # somebody with a link, or a friend's visitor
    assert find(client)["key"][0] == "s" and client.get(url).status_code == 404


def test_a_clean_profile_never_hears_a_whole_song(web):
    client, world = web
    url = find(client)["url"]
    world.clean = True
    assert find(client)["success"] is False and client.get(url).status_code == 404


def test_the_switch_and_the_clips_setting_keep_their_word(web):
    client, world = web
    world.config[L.SETTING] = False
    assert find(client)["key"][0] == "s"
    world.config[L.SETTING] = True
    world.config["download_source.stream_source"] = "deezer_preview"
    world.catalog.search_track = lambda artist, title, pick=None: {**world.catalog.hits[0], "preview": "https://c"}
    assert find(client)["key"] == "c77"


def test_a_slow_login_gives_way_in_time(web, monkeypatch):
    _client, world = web
    never, waited = threading.Event(), []
    monkeypatch.setattr(M, "_full", lambda _db, _song, wait: waited.append(wait) or {"key": "s1"})
    monkeypatch.setattr(M, "OWN_WAIT_S", 0.05)
    try:
        assert M.find(None, SONG, deezer=lambda: None, own=lambda _song: never.wait(10)) == {"key": "s1"}
    finally:
        never.set()
    assert 15 < waited[0] < M.FULL_WAIT_S       # youtube has what's left of the same time


def test_a_login_in_trouble_is_no_trouble(web):
    client, world = web
    world.login.is_authenticated = lambda: 1 / 0
    assert find(client)["key"][0] == "s"


def test_the_second_login_reads_its_own_token():
    assert D.DeezerPlayClient.ARL_KEY == "deezer_download.play_arl"
    from core.settings import ConfigManager
    assert D.PLAY_ARL in ConfigManager._SENSITIVE_PATHS


def test_the_second_login_is_checked_and_removed_by_itself(monkeypatch):
    import requests

    from api import source_playlists as routes

    class Saved(Config):
        def resolve_secret(self, key, posted):
            return posted or self.get(key, "")

        def clear_secret(self, key):
            self[key] = ""

    saved, tried = Saved({"deezer_download.arl": "first", D.PLAY_ARL: "second"}), []

    class Session(requests.Session):
        def post(self, _url, **_kw):
            tried.append(self.cookies.get("arl"))
            raise requests.ConnectionError("no network in a test")

    monkeypatch.setattr(requests, "Session", Session)
    monkeypatch.setattr(routes, "config_manager", saved)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    app.before_request(lambda: setattr(g, "is_admin", True) or setattr(g, "profile_id", 1))
    client = app.test_client()
    client.post("/api/deezer-download/test", json={"arl": ""})
    client.post("/api/deezer-download/test", json={"arl": "", "login": "play"})
    client.post("/api/deezer-download/test", json={"arl": "new", "login": "play"})
    assert tried == ["first", "second", "new"]
    assert client.delete("/api/deezer-download/play-login").get_json() == {"success": True}
    assert saved == {"deezer_download.arl": "first", D.PLAY_ARL: ""}
