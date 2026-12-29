"""#3157, #3158: a list spotify or tidal didn't give looked like an account
without playlists, and a sign-in check that got no answer like a sign-out.

real spotipy against a local server, what matters is what it makes of the answers."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
import requests
import spotipy

import web_server
from core import spotify_client as SC
from core.playlists import account_lists as AL
from core.playlists.account_lists import ListUnavailable

BUSY = (429, {"Retry-After": "1"}, {"error": {"status": 429, "message": "API rate limit exceeded"}})
BANNED = (429, {"Retry-After": "7200"}, {"error": {"status": 429, "message": "API rate limit exceeded"}})
DOWN = (502, {}, {"error": {"status": 502, "message": "Bad gateway"}})
BROKEN = (500, {}, {"error": {"status": 500, "message": "Internal"}})
SIGNED_OUT = (401, {}, {"error": {"status": 401, "message": "The access token expired"}})


def _entry(name, **more):
    return {"id": name, "name": name, "owner": {"display_name": "me"}, "public": True, "collaborative": False,
            "tracks": {"total": 7}, "images": [], "snapshot_id": "s", **more}


def _items(*names, more=False):
    return 200, {}, {"items": [_entry(n) for n in names], "total": 99, "next": "http://more" if more else None}


@pytest.fixture
def spotify():
    """api.spotify.com: the lists are answered in order, the last one again and again"""
    state = {"lists": [_items("one", "two")], "liked": (200, {}, {"items": [], "total": 12}),
             "me": (200, {}, {"id": "me", "display_name": "Me"}), "asked": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["asked"].append(self.path)
            if "me/playlists" in self.path:
                status, headers, body = state["lists"].pop(0) if len(state["lists"]) > 1 else state["lists"][0]
            elif "me/tracks" in self.path:
                status, headers, body = state["liked"]
            else:
                status, headers, body = state["me"]
            data = json.dumps(body).encode()
            self.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(data))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}/"
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def slept(monkeypatch):
    waits = []
    monkeypatch.setattr(SC, "time", SimpleNamespace(
        time=time.time, monotonic=time.monotonic, sleep=waits.append,
        strftime=time.strftime, localtime=time.localtime))
    return waits


@pytest.fixture
def client(spotify, slept, monkeypatch):
    SC._clear_rate_limit()
    monkeypatch.setattr(SC, "_premium_wall_until", 0)
    monkeypatch.setattr(SC, "_get_min_api_interval", lambda: 0)
    monkeypatch.setattr("core.boot_phase.is_boot_phase", lambda: False)
    token = {"access_token": "x", "refresh_token": "mine"}
    keeper = SimpleNamespace(get_cached_token=lambda: token)
    c = SC.SpotifyClient.__new__(SC.SpotifyClient)
    c.sp = spotipy.Spotify(auth="x", retries=0, status_forcelist=SC.SPOTIPY_KEEP_ANSWERS)
    c.sp.prefix = spotify["url"]
    c.sp.auth_manager = SimpleNamespace(cache_handler=keeper, get_access_token=lambda as_dict=False: "x")
    c.user_id = None
    c._auth_cache_lock = threading.Lock()
    c._auth_cached_result, c._auth_cache_time, c._AUTH_CACHE_TTL = True, time.time(), 900
    c._login_refused = c._no_answer = False
    c.token = token
    yield c
    SC._clear_rate_limit()


# ── the list ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("trouble", [BUSY, DOWN])
def test_a_request_that_failed_once_is_asked_again(client, spotify, trouble):
    spotify["lists"] = [trouble, _items("one", "two")]
    assert [p.name for p in client.get_user_playlists_metadata_only()] == ["one", "two"]


@pytest.mark.parametrize("trouble", [BUSY, DOWN, BROKEN])
def test_a_list_that_did_not_come_is_not_an_empty_one(client, spotify, trouble):
    spotify["lists"] = [trouble]
    with pytest.raises(ListUnavailable) as e:
        client.get_user_playlists_metadata_only()
    assert not e.value.signed_out and "sign-in" in str(e.value)
    assert not SC._is_globally_rate_limited(), "a page that gave up early doesn't stop spotify for everybody"


def test_somebody_looking_at_the_page_never_waits_long(client, spotify, slept):
    spotify["lists"] = [(429, {"Retry-After": "45"}, {})]
    with pytest.raises(ListUnavailable):
        client.get_user_playlists_metadata_only()
    assert sum(slept) < 10


def test_a_ban_is_told_with_its_time(client, spotify):
    spotify["lists"] = [BANNED]
    with pytest.raises(ListUnavailable, match="about 2 hours. Your sign-in is fine"):
        client.get_user_playlists_metadata_only()
    asked = len(spotify["asked"])
    with pytest.raises(ListUnavailable, match="about 2 hours"):
        client.get_user_playlists_metadata_only()
    assert len(spotify["asked"]) == asked


def test_a_short_page_is_not_the_last_one(client, spotify):
    spotify["lists"] = [_items("one", more=True), _items("two")]
    assert [p.name for p in client.get_user_playlists_metadata_only()] == ["one", "two"]
    assert [a for a in spotify["asked"] if "offset=50" in a]


def test_a_taken_down_or_half_described_playlist_hides_only_itself(client, spotify):
    bare = {"id": "bare", "name": "bare", "owner": None}
    spotify["lists"] = [(200, {}, {"items": [None, bare, _entry("one")], "total": 3, "next": None})]
    assert [p.name for p in client.get_user_playlists_metadata_only()] == ["bare", "one"]


def test_what_came_before_it_stopped_is_kept(client, spotify):
    spotify["lists"] = [_items("one", more=True), BROKEN]
    with pytest.raises(ListUnavailable) as e:
        client.get_user_playlists_metadata_only()
    assert [p.name for p in e.value.got] == ["one"]


def test_a_real_sign_out_says_sign_in(client, spotify):
    spotify["lists"] = [SIGNED_OUT]
    with pytest.raises(ListUnavailable, match="sign in again") as e:
        client.get_user_playlists_metadata_only()
    assert e.value.signed_out


# ── the sign-in check ───────────────────────────────────────────────────────

def _check(client, monkeypatch, error):
    """one sign-in check that ends in error, and what the pages are told"""
    told = {}
    monkeypatch.setattr("core.metadata.status.publish_spotify_status", lambda **k: told.update(k))
    asked = []

    def probe(**_kw):
        def current_user():
            asked.append(1)
            if error:
                raise error
        return SimpleNamespace(current_user=current_user)

    monkeypatch.setattr(SC.spotipy, "Spotify", probe)
    client._auth_cached_result = None
    return client.is_spotify_authenticated(), told, asked


@pytest.mark.parametrize("error", [
    requests.exceptions.ReadTimeout("slow"),
    requests.exceptions.ConnectionError("gone"),
    spotipy.SpotifyException(503, -1, "unavailable"),
])
def test_no_answer_is_not_a_sign_out(client, monkeypatch, error):
    ok, told, asked = _check(client, monkeypatch, error)
    assert not ok and told["authenticated"] and not told["connected"]
    assert not client.needs_sign_in()
    # asked again after a minute, not after a quarter of an hour
    assert time.time() - client._auth_cache_time == pytest.approx(900 - 60, abs=5)
    client._auth_cache_time -= 61
    before = len(asked)
    client.is_spotify_authenticated()
    assert len(asked) > before


def test_a_line_that_drops_once_is_not_noticed(client, monkeypatch):
    answers = [requests.exceptions.ConnectionError("reset"), None]
    monkeypatch.setattr(SC.spotipy, "Spotify", lambda **_k: SimpleNamespace(
        current_user=lambda: (_ for _ in ()).throw(e) if (e := answers.pop(0)) else {"id": "me"}))
    client._auth_cached_result = None
    assert client.is_spotify_authenticated()


def test_a_refused_login_stays_a_sign_out(client, monkeypatch):
    refused = spotipy.SpotifyOauthError("error: invalid_grant", error="invalid_grant")
    ok, told, asked = _check(client, monkeypatch, refused)
    assert not ok and not told["authenticated"] and client.needs_sign_in() and len(asked) == 1
    assert time.time() - client._auth_cache_time < 5
    assert "sign in again" in str(client.why_not())


# ── the last list ───────────────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path):
    return SimpleNamespace(database_path=str(tmp_path / "music.db"))


def _no(words="busy", **more):
    def ask():
        raise ListUnavailable(words, **more)
    return ask


def _row(name):
    return {"id": name}


def test_the_last_list_stands_in_for_one_that_did_not_come(db):
    assert AL.fetch_or_last(db, "spotify", "me", lambda: ["a", "b"], _row, lambda: [{"id": "liked"}])[1] is None
    rows, stale = AL.fetch_or_last(db, "spotify", "me", _no(got=["a"]), _row, lambda: None)
    assert [r["id"] for r in rows] == ["a", "b", "liked"]
    assert stale["reason"] == "busy" and stale["at"] == pytest.approx(time.time(), abs=5)


@pytest.mark.parametrize("source, account", [("spotify", "somebody else"), ("tidal", "me"), ("spotify", "")])
def test_nobody_gets_another_accounts_list(db, source, account):
    AL.fetch_or_last(db, "spotify", "me", lambda: ["a"], _row)
    with pytest.raises(ListUnavailable):
        AL.fetch_or_last(db, source, account, _no(), _row)


def test_signed_out_shows_no_old_list(db):
    AL.fetch_or_last(db, "spotify", "me", lambda: ["a"], _row)
    with pytest.raises(ListUnavailable):
        AL.fetch_or_last(db, "spotify", "me", _no(signed_out=True), _row)


def test_a_part_is_shown_but_not_kept(db):
    rows, stale = AL.fetch_or_last(db, "spotify", "me", _no(got=["a"]), _row)
    assert rows == [{"id": "a"}] and stale["at"] is None
    with pytest.raises(ListUnavailable):
        AL.fetch_or_last(db, "spotify", "me", _no(), _row)


def test_liked_songs_stay_when_only_their_count_failed(db):
    AL.fetch_or_last(db, "spotify", "me", lambda: ["a"], _row, lambda: [{"id": "liked"}])
    rows, stale = AL.fetch_or_last(db, "spotify", "me", lambda: ["a", "b"], _row, lambda: None)
    assert [r["id"] for r in rows] == ["a", "b", "liked"] and stale is None


def test_an_account_that_is_really_empty_stays_empty(db):
    AL.fetch_or_last(db, "spotify", "me", lambda: ["a"], _row)
    assert AL.fetch_or_last(db, "spotify", "me", list, _row) == ([], None)


# ── the page's route ────────────────────────────────────────────────────────

@pytest.fixture
def page(client, db, monkeypatch):
    monkeypatch.setattr(web_server, "get_spotify_client_for_profile", lambda *a: client)
    monkeypatch.setattr(web_server, "get_spotify_client", lambda *a: client)
    monkeypatch.setattr(web_server, "get_database", lambda: db)
    monkeypatch.setattr(web_server, "_load_sync_status_file", dict)
    return lambda: web_server.app.test_client().get("/api/spotify/playlists")


def _names(rows):
    return [r["name"] for r in rows]


def test_liked_songs_never_stand_alone_for_a_list_that_failed(page, spotify):
    spotify["lists"] = [BROKEN]
    answer = page()
    assert (answer.status_code, "isn't answering" in answer.get_json()["error"]) == (503, True), answer.get_json()


def test_the_page_keeps_the_playlists_while_spotify_is_busy(page, spotify):
    assert _names(page().get_json()) == ["one", "two", "Liked Songs"]
    spotify["lists"] = [BANNED]
    got = page().get_json()
    assert _names(got["playlists"]) == ["one", "two", "Liked Songs"]
    assert "about 2 hours" in got["stale"]["reason"] and got["stale"]["at"]
    assert {p["sync_status"] for p in got["playlists"]} == {"Never Synced"}


def test_another_sign_in_never_sees_the_old_list(page, spotify, client):
    page()
    client.token["refresh_token"] = "somebody else's"
    spotify["lists"] = [BROKEN]
    assert page().status_code == 503


# ── tidal, qobuz, deezer ────────────────────────────────────────────────────

@pytest.mark.parametrize("status, words, again", [
    (403, "it answered 403", True), (500, "it answered 500", False), (429, "too many requests", False)])
def test_tidal_says_what_it_answered(monkeypatch, status, words, again):
    from core import tidal_client as TC
    c = TC.TidalClient.__new__(TC.TidalClient)
    c.base_url = c.alt_base_url = "https://openapi.tidal.com/v2"
    c.access_token, c.session = "x", SimpleNamespace(headers={})
    monkeypatch.setattr(TC, "MIN_API_INTERVAL", 0)
    monkeypatch.setattr(c, "_ensure_valid_token", lambda: True)
    monkeypatch.setattr(TC.requests, "get", lambda *a, **k: SimpleNamespace(status_code=status, text="no"))
    with pytest.raises(ListUnavailable, match=words) as e:
        c.get_user_playlists_metadata_only()
    assert e.value.signed_out is again


def test_qobuz_and_deezer_do_not_call_a_failure_an_empty_account(monkeypatch):
    from core.deezer_download_client import DeezerDownloadClient
    from core.qobuz_client import QobuzClient
    q = QobuzClient.__new__(QobuzClient)
    monkeypatch.setattr(q, "is_authenticated", lambda: True)
    monkeypatch.setattr(q, "_api_request", lambda *a, **k: None)
    with pytest.raises(ListUnavailable, match="Qobuz"):
        q.get_user_playlists()
    d = DeezerDownloadClient.__new__(DeezerDownloadClient)
    d._authenticated, d._user_data = True, {"USER_ID": 5}

    def gone(*a, **k):
        raise requests.exceptions.ConnectionError("gone")

    monkeypatch.setattr(d, "_api_get", gone)
    with pytest.raises(ListUnavailable, match="Deezer"):
        d.get_user_playlists()
