"""a mirror whose service won't hand it over any more: deleted, made private,
or the account is signed out. it says so instead of failing every run, keeps
its songs, and is asked again now and then or when somebody presses Refresh."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
import requests

from core.automation.handlers import refresh_mirrored as RM
from core.playlists import source_state as S
from core.playlists.sources.bootstrap import build_playlist_source_registry
from database.music_database import MusicDatabase
from tests.automation.test_handlers_playlist import _build_deps
from tests.playlists.test_collab_playlists import _client

DAY = 86400


@pytest.fixture()
def db(tmp_path):
    yield MusicDatabase(database_path=str(tmp_path / "music.db"))
    S.use_registry(None)


@pytest.fixture()
def feed(monkeypatch):
    said = []
    monkeypatch.setattr("core.runtime_state.add_activity_item",
                        lambda _icon, title, text, *a, **k: said.append((title, text)))
    return said


def _mirror(db, name="Mix", source="tidal", sid=None, titles=("One", "Two"), **more):
    pk = db.mirror_playlist(source=source, source_playlist_id=sid or f"id-{name}", name=name, profile_id=1,
                            tracks=[{"track_name": t, "artist_name": "A", "source_track_id": f"s-{t}"}
                                    for t in titles], **more)
    return db.get_mirrored_playlist(pk)


class _Service:
    """an account with playlists, or without: {id: tracks or a kind}"""

    def __init__(self, has, signed_in=True):
        self.has, self.signed_in, self.asked, self.checked = has, signed_in, [], 0

    def is_authenticated(self):
        return self.signed_in

    def needs_sign_in(self):
        self.checked += 1
        return not self.signed_in

    def get_playlist(self, pid):
        self.asked.append(pid)
        got = self.has.get(pid)
        if isinstance(got, str):
            S.note(got)
            return None
        if got is None:
            return None
        return SimpleNamespace(id=pid, name="Mix", owner=None, description="", image_url=None,
                               tracks=[SimpleNamespace(id=f"s-{t}", name=t, artists=["A"], album="B",
                                                       duration_ms=1000) for t in got])


def _run(db, service, config=None, **clients):
    lines = []
    reg = build_playlist_source_registry(
        spotify_client_getter=lambda: clients.get("spotify"),
        tidal_client_getter=lambda: service,
        qobuz_client_getter=lambda: clients.get("qobuz"),
        deezer_client_getter=lambda: clients.get("deezer"),
        youtube_parser=clients.get("youtube"),
    )
    deps = _build_deps(get_database=lambda: db, playlist_source_registry=reg, tidal_client=service,
                       update_progress=lambda *_a, **k: k.get("log_line") and lines.append(
                           (k.get("log_type"), k["log_line"])))
    out = RM.auto_refresh_mirrored({"all": True, "skip_discovery": True, **(config or {})}, deps)
    return SimpleNamespace(errors=out["_error_messages"], refreshed=out["refreshed"], lines=lines)


def _state(db, pl):
    return db.get_mirrored_playlist(pl["id"])["source_problem"]


def _titles(db, pl):
    return [t["track_name"] for t in db.get_mirrored_playlist_tracks(pl["id"])]


# ── a refresh ─────────────────────────────────────────────────────────────

def test_a_gone_one_is_told_once_keeps_its_songs_and_rests(db, feed):
    pl = _mirror(db)
    tidal = _Service({"id-Mix": S.HIDDEN})
    first = _run(db, tidal)
    assert first.errors == ["Mix: Deleted or private on Tidal"]
    assert ("error", '"Mix": Deleted or private on Tidal. Its songs stay') in first.lines
    assert _titles(db, pl) == ["One", "Two"]
    assert feed == [("Deleted or private on Tidal", '"Mix" keeps its songs')]

    again = _run(db, tidal)
    assert (again.errors, again.refreshed) == ([], "0")
    assert again.lines[-1] == ("skip", '"Mix": Deleted or private on Tidal, looking again another day')
    assert tidal.asked == ["id-Mix"]
    assert len(feed) == 1


def test_refresh_always_looks(db, feed):
    pl = _mirror(db)
    tidal = _Service({"id-Mix": S.HIDDEN})
    _run(db, tidal)
    clicked = _run(db, tidal, {"all": False, "playlist_id": str(pl["id"]), "user_initiated": True})
    assert clicked.errors == ["Mix: Deleted or private on Tidal"]
    assert tidal.asked == ["id-Mix"] * 2
    assert len(feed) == 1
    # and it's back: read, and the line is gone
    tidal.has["id-Mix"] = ["One", "Three"]
    back = _run(db, tidal, {"all": False, "playlist_id": str(pl["id"]), "user_initiated": True})
    assert (back.errors, back.refreshed) == ([], "1")
    assert _titles(db, pl) == ["One", "Three"]
    assert _state(db, pl) is None


def test_it_is_asked_again_after_a_while_without_another_error(db, feed):
    pl = _mirror(db)
    tidal = _Service({"id-Mix": S.HIDDEN})
    _run(db, tidal)
    was = _state(db, pl)
    db.set_mirrored_playlist_source_problem(pl["id"], {**was, "looked": was["looked"] - DAY})
    later = _run(db, tidal)
    assert later.errors == []
    assert later.lines[-1] == ("skip", '"Mix": still deleted or private on Tidal')
    assert tidal.asked == ["id-Mix"] * 2
    now = _state(db, pl)
    assert (now["tries"], now["since"]) == (2, was["since"])
    assert len(feed) == 1


def test_the_other_playlists_still_refresh(db, feed):
    _mirror(db, "Gone")
    ok = _mirror(db, "Fine")
    tidal = _Service({"id-Gone": S.GONE, "id-Fine": ["Two", "New"]})
    got = _run(db, tidal)
    assert (got.refreshed, got.errors) == ("1", ["Gone: Deleted on Tidal"])
    assert _titles(db, ok) == ["Two", "New"]


def test_a_signed_out_account_is_one_line_for_all_its_playlists(db, feed):
    pls = [_mirror(db, n) for n in ("A", "B", "C")]
    tidal = _Service({}, signed_in=False)
    got = _run(db, tidal)
    assert got.errors == []
    assert [ln for ln in got.lines if "Sign in" in ln[1]] == [
        ("skip", "Sign in to Tidal again: 3 playlists can't be refreshed until then")]
    assert feed == [("Sign in to Tidal again", "3 playlists can't be refreshed until then")]
    assert (tidal.asked, tidal.checked) == ([], 1)
    assert {_state(db, p)["kind"] for p in pls} == {S.SIGNED_OUT}

    # every run looks whether it's back, but the feed heard it already
    _run(db, tidal)
    assert len(feed) == 1
    tidal.signed_in = True
    tidal.has = {f"id-{n}": ["One"] for n in "ABC"}
    assert _run(db, tidal).refreshed == "3"
    assert [_state(db, p) for p in pls] == [None] * 3


def test_a_click_on_refresh_while_signed_out_says_so(db, feed):
    pl = _mirror(db)
    got = _run(db, _Service({}, signed_in=False),
               {"all": False, "playlist_id": str(pl["id"]), "user_initiated": True})
    assert got.errors == ["Mix: Sign in to Tidal again"]


def test_not_reached_is_not_signed_out(db, feed):
    # tidal couldn't renew the token just now: skipped as ever, nothing claimed
    pl = _mirror(db)

    class _Down(_Service):
        def needs_sign_in(self):
            return False

    got = _run(db, _Down({}, signed_in=False))
    assert got.errors == [] and _state(db, pl) is None and feed == []


def test_a_plain_failed_read_stays_a_failed_read(db, feed):
    pl = _mirror(db)
    tidal = _Service({})
    for _ in range(2):
        assert _run(db, tidal).errors == ["Mix: no tracks returned from source"]
    assert _state(db, pl) is None and feed == []
    assert len(tidal.asked) == 2


def test_a_pasted_link_goes_by_the_public_page_not_by_the_account(db, feed, monkeypatch):
    url = "https://open.spotify.com/playlist/abc"
    pl = _mirror(db, "Link", source="spotify_public", description=url)

    class _Spotify:
        def is_spotify_authenticated(self):
            return True

        def get_playlist_by_id(self, _pid):
            S.note(S.REFUSED)

    deps_spotify = _Spotify()
    import core.spotify_public_scraper as scraper
    monkeypatch.setattr(scraper, "fetch_spotify_public", lambda *_a: {"error": "page changed"})
    reg = build_playlist_source_registry(
        spotify_client_getter=lambda: deps_spotify, tidal_client_getter=lambda: None,
        qobuz_client_getter=lambda: None, deezer_client_getter=lambda: None, youtube_parser=None)
    deps = _build_deps(get_database=lambda: db, playlist_source_registry=reg, spotify_client=deps_spotify)
    out = RM.auto_refresh_mirrored({"all": True, "skip_discovery": True}, deps)
    assert out["_error_messages"] == ["Link: no tracks returned from source"]
    assert _state(db, pl) is None


# ── what clears it ────────────────────────────────────────────────────────

def test_a_new_link_and_a_fresh_read_clear_it_an_edit_does_not(db):
    pl = _mirror(db, source="spotify")
    gone = S.looked(None, S.HIDDEN)
    db.set_mirrored_playlist_source_problem(pl["id"], gone)
    db.mirror_playlist(source="spotify", source_playlist_id="id-Mix", name="Mix", profile_id=1, edit=True,
                       tracks=[{"track_name": "One", "artist_name": "A", "source_track_id": "s-One"}])
    assert _state(db, pl)["kind"] == S.HIDDEN
    _mirror(db, source="spotify")
    assert _state(db, pl) is None
    for args in ((), ("https://open.spotify.com/playlist/new",)):
        db.set_mirrored_playlist_source_problem(pl["id"], gone)
        assert db.update_mirrored_playlist_source_ref(pl["id"], f"new{len(args)}", *args)
        assert _state(db, pl) is None


# ── when to look again ────────────────────────────────────────────────────

def test_it_looks_less_often_the_longer_it_is_gone():
    state, now, waits = None, 1_000_000, []
    for _ in range(6):
        now += 1
        state = S.looked(state, S.GONE, now)
        waits.append((S.next_look(state) - now) // DAY)
    assert waits == [1, 2, 4, 7, 7, 7]
    assert state["since"] == 1_000_001
    # another reason starts over
    assert S.looked(state, S.PRIVATE, now + 5) == {
        "kind": S.PRIVATE, "since": now + 5, "looked": now + 5, "tries": 1}


def test_a_daily_run_a_little_early_still_looks():
    state = S.looked(None, S.GONE, 0)
    assert S.resting(state, 12 * 3600)
    assert not S.resting(state, 23 * 3600)
    assert not S.resting(S.looked(None, S.SIGNED_OUT, 0), 1)
    assert not S.resting(None, 1)


# ── the words ─────────────────────────────────────────────────────────────

def test_the_words_name_the_service():
    assert S.words(S.GONE, "youtube")["text"] == "Deleted on YouTube"
    assert S.words(S.PRIVATE, "deezer")["text"] == "Private on Deezer now"
    assert S.words(S.HIDDEN, "spotify_public")["text"] == "Deleted or private on Spotify"
    assert S.words(S.REFUSED, "spotify")["text"] == "Spotify won't share its songs"
    assert S.words(S.SIGNED_OUT, "qobuz")["text"] == "Sign in to Qobuz again"
    assert S.words(S.SIGNED_OUT, "ytmusic")["text"] == "Add your YouTube cookies again"
    for kind in S.KINDS:
        assert "songs stay" in S.words(kind, "spotify")["detail"]


# ── what the clients hear ─────────────────────────────────────────────────

def _http(status):
    err = requests.HTTPError(f"{status}")
    err.response = SimpleNamespace(status_code=status)
    return err


def _heard(call):
    with S.watch() as box:
        assert call() is None
    return box.get("kind")


@pytest.fixture()
def spotify(monkeypatch):
    from core import spotify_client as mod
    c = mod.SpotifyClient.__new__(mod.SpotifyClient)
    c._auth_cache_lock = threading.Lock()
    c._auth_cached_result, c._auth_cache_time, c._AUTH_CACHE_TTL = True, 9e12, 900
    token = SimpleNamespace(get_cached_token=lambda: {"access_token": "x"})
    c.sp = SimpleNamespace(auth_manager=SimpleNamespace(cache_handler=token))
    monkeypatch.setattr(mod, "_is_globally_rate_limited", lambda: False)
    monkeypatch.setattr(mod, "_is_in_post_ban_cooldown", lambda: False)
    monkeypatch.setattr(mod, "_premium_wall_active", lambda: False)

    def fails(status=None, **more):
        def _raise(_pid):
            err = _http(status) if status else RuntimeError("no")
            for k, v in more.items():
                setattr(err, k, v)
            raise err
        c.sp.playlist = _raise
        return c
    return SimpleNamespace(client=c, fails=fails, mod=mod)


@pytest.mark.parametrize("pid,status,kind", [
    ("abc", 404, S.HIDDEN), ("37i9dQZF1DX", 404, S.REFUSED), ("abc", 403, S.REFUSED),
    ("abc", 401, S.SIGNED_OUT), ("abc", 500, None), ("abc", 429, None)])
def test_spotify(spotify, pid, status, kind):
    c = spotify.fails(status)
    assert _heard(lambda: c.get_playlist_by_id(pid)) == kind
    assert c.needs_sign_in() is (kind == S.SIGNED_OUT)


def test_spotify_signed_out_is_not_a_rate_limit(spotify, monkeypatch):
    c = spotify.client
    assert c.needs_sign_in() is False
    monkeypatch.setattr(spotify.mod, "_is_globally_rate_limited", lambda: True)
    assert c.is_spotify_authenticated() is False and c.needs_sign_in() is False
    # the login itself was refused
    assert _heard(lambda: spotify.fails(error="invalid_grant") and None) is None
    monkeypatch.setattr(spotify.mod, "_is_globally_rate_limited", lambda: False)
    assert _heard(lambda: c.get_playlist_by_id("abc")) == S.SIGNED_OUT
    assert c.needs_sign_in() is True
    c._invalidate_auth_cache()  # what signing in again does
    assert c.needs_sign_in() is False
    c.sp.auth_manager.cache_handler.get_cached_token = lambda: None
    assert c.needs_sign_in() is True
    c.sp = None
    assert c.needs_sign_in() is True


@pytest.mark.parametrize("error,refused", [(_http(401), True), (_http(503), False)])
def test_the_spotify_probe_knows_a_refused_login(spotify, monkeypatch, error, refused):
    class _Probe:
        def __init__(self, **_k):
            pass

        def current_user(self):
            error.http_status = error.response.status_code
            raise error

    monkeypatch.setattr(spotify.mod.spotipy, "Spotify", _Probe)
    monkeypatch.setattr("core.boot_phase.is_boot_phase", lambda: False)
    c = spotify.client
    c._auth_cached_result = None
    assert c.is_spotify_authenticated() is False
    assert c.needs_sign_in() is refused


@pytest.fixture()
def tidal(monkeypatch):
    from core.tidal_client import TidalClient
    c = TidalClient.__new__(TidalClient)
    c.access_token, c.refresh_token, c.token_expires_at = "a", "r", 9e12
    c.client_id, c.client_secret, c.token_url, c.base_url = "i", "s", "http://t", "http://b"
    c._login_refused = False
    monkeypatch.setattr(c, "_get_account_country", lambda: "US", raising=False)
    return c


def _answers(status):
    def _go(*_a, **_k):
        def _raise():
            raise _http(status)
        return SimpleNamespace(status_code=status, text="", raise_for_status=_raise)
    return SimpleNamespace(get=_go, post=_go, headers={})


@pytest.mark.parametrize("status,kind", [(404, S.HIDDEN), (403, S.PRIVATE), (401, S.SIGNED_OUT), (500, None)])
def test_tidal(tidal, status, kind):
    tidal.session = _answers(status)
    assert _heard(lambda: tidal.get_playlist("x")) == kind
    assert tidal.needs_sign_in() is (kind == S.SIGNED_OUT)


@pytest.mark.parametrize("status,out", [(400, True), (401, True), (503, False)])
def test_tidal_signed_out_is_not_an_outage(tidal, status, out):
    assert tidal.needs_sign_in() is False
    tidal.token_expires_at = 0
    tidal.session = _answers(status)
    assert tidal._refresh_access_token() is False
    assert tidal.needs_sign_in() is out
    tidal._login_refused, tidal.refresh_token = False, None
    assert tidal.needs_sign_in() is True
    tidal.token_expires_at = 9e12
    assert tidal.needs_sign_in() is False
    tidal.access_token = None
    assert tidal.needs_sign_in() is True


@pytest.mark.parametrize("error,kind", [
    ({"type": "DataException", "message": "no data", "code": 800}, S.HIDDEN),
    ({"type": "OAuthException", "message": "token", "code": 200}, S.PRIVATE),
    ({"type": "Exception", "message": "Quota limit exceeded", "code": 4}, None)])
def test_deezer(error, kind):
    from core.deezer_client import DeezerClient
    c = DeezerClient.__new__(DeezerClient)
    c.session = SimpleNamespace(get=lambda *_a, **_k: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: {"error": error}))
    assert _heard(lambda: c.get_playlist("123")) == kind


@pytest.mark.parametrize("status,kind", [(404, S.HIDDEN), (403, S.PRIVATE), (500, None)])
def test_qobuz(monkeypatch, status, kind):
    from core import qobuz_client as mod
    monkeypatch.setattr(mod, "_qobuz_throttle", lambda: None)
    monkeypatch.setattr(mod, "_qobuz_is_rate_limited", lambda: False)
    c = mod.QobuzClient.__new__(mod.QobuzClient)
    c.user_auth_token = c.app_id = c.app_secret = "x"
    c.session = _answers(status)
    assert _heard(lambda: c.get_playlist("123")) == kind
    assert _heard(lambda: c._api_request("track/get", {"track_id": 1})) is None


@pytest.mark.parametrize("said,kind", [
    ("ERROR: [youtube:tab] PLx: YouTube said: The playlist does not exist.", S.GONE),
    ("ERROR: [youtube:tab] PLx: YouTube said: This playlist is private", S.PRIVATE),
    ("ERROR: unable to download: timed out", None)])
def test_youtube(said, kind):
    assert S.youtube_kind(said) == kind


@pytest.mark.parametrize("said,auth,kind", [
    ("Server returned HTTP 404: Not Found.", None, S.HIDDEN),
    ("Server returned HTTP 401: Unauthorized.", {"cookie": "x"}, S.SIGNED_OUT),
    ("Server returned HTTP 500: no", None, None), ("'contents'", None, None)])
def test_youtube_music(monkeypatch, said, auth, kind):
    import sys
    from core import youtube_music_meta as mod
    monkeypatch.setitem(sys.modules, "ytmusicapi", SimpleNamespace(YTMusic=lambda *_a: None))

    def _raise(*_a):
        raise RuntimeError(said)
    monkeypatch.setattr(mod, "_get_playlist_paginated", _raise)
    assert _heard(lambda: mod.fetch_ytmusic_playlist("https://music.youtube.com/playlist?list=PLx", auth)) == kind


@pytest.mark.parametrize("status,kind", [(404, S.HIDDEN), (502, None)])
def test_the_public_pages(monkeypatch, status, kind):
    from core import spotify_public_scraper as spot
    from core.playlists import itunes_link as apple

    def _raise(*_a, **_k):
        raise _http(status)
    monkeypatch.setattr(spot.requests, "get", _raise)
    monkeypatch.setattr(apple, "_apple_music_amp_get", _raise)
    with S.watch() as box:
        assert "error" in spot.scrape_spotify_embed("playlist", "abc")
    assert box.get("kind") == kind
    with S.watch() as box, pytest.raises(requests.HTTPError):
        apple._fetch_apple_music_playlist("https://music.apple.com/x", "pl.1", "us")
    assert box.get("kind") == kind


def test_nobody_listening_is_fine_and_runs_dont_mix():
    S.note(S.GONE)
    with S.watch() as outer:
        with S.watch() as inner:
            S.note(S.GONE)
        S.note("nonsense")
        S.note_status(None)
    assert (outer, inner) == ({}, {"kind": S.GONE})


# ── what the pages get ────────────────────────────────────────────────────

def test_the_list_the_page_and_the_player_say_it(db, monkeypatch):
    from core.player import playlists as player
    pl = _mirror(db)
    fine = _mirror(db, "Fine")
    db.set_mirrored_playlist_source_problem(pl["id"], S.looked(None, S.HIDDEN, 1_700_000_000))
    http = _client(db, monkeypatch, 1, is_admin=True, blueprints=("mirrored",))
    want = {"kind": "hidden", "text": "Deleted or private on Tidal", "since": "2023-11-14T22:13:20Z",
            "next_look": "2023-11-15T22:13:20Z",
            "detail": "Your songs stay. SoulSync looks for it again now and then."}
    rows = {r["id"]: r for r in http.get("/api/mirrored-playlists").get_json()}
    assert rows[pl["id"]]["source_problem"] == want
    assert rows[fine["id"]]["source_problem"] is None
    assert http.get(f"/api/mirrored-playlists/{pl['id']}").get_json()["source_problem"] == want
    shelf = {p["id"]: p["source_problem"] for p in player.list_for(db, 1)["mirrored"]}
    assert shelf == {pl["id"]: want, fine["id"]: None}
    assert player.detail(db, 1, pl["id"], scope=None, hide_explicit=False)["source_problem"] == want


def test_signing_in_takes_the_line_away_at_once(db, monkeypatch):
    pl = _mirror(db)
    db.set_mirrored_playlist_source_problem(pl["id"], S.looked(None, S.SIGNED_OUT))
    tidal = _Service({}, signed_in=False)
    S.use_registry(build_playlist_source_registry(
        spotify_client_getter=lambda: None, tidal_client_getter=lambda: tidal,
        qobuz_client_getter=lambda: None, deezer_client_getter=lambda: None, youtube_parser=None))

    def line(who=1):
        got = _client(db, monkeypatch, who, is_admin=True, blueprints=("mirrored",)) \
            .get(f"/api/mirrored-playlists/{pl['id']}").get_json()["source_problem"]
        return got and got["text"]

    other = db.create_profile(name="boss")
    assert line() == "Sign in to Tidal again"
    tidal.signed_in = True
    assert line() is None
    # an admin's own account says nothing about somebody else's
    assert line(other) == "Sign in to Tidal again"
