"""following a playlist link from another server, both sides of it.

both servers are the same app here: the follower's asks go into it through a
test client instead of the network, so the links, the claim and the signatures
are the real ones."""

from __future__ import annotations

import contextvars
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

web_server = pytest.importorskip("web_server")

from core.connect.identity import ServerIdentity  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.player import follow_origin as O  # noqa: E402
from core.player import playlist_follows as F  # noqa: E402
from core.player import share_links as SL  # noqa: E402
from tests import lib2_seed as seed  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}
BYTES = b"0123456789" * 4000
ORIGIN = "http://origin.test"

CLAIMER = ServerIdentity(key=bytes([7] * 32).hex())       # the server that claims first
OTHER = ServerIdentity(key=bytes([8] * 32).hex())         # a different server
FOLLOWER = ServerIdentity(key=bytes([9] * 32).hex())      # this server, following


def _db():
    return web_server.get_database()


def _row(title, artist, album, ms=200000, **more):
    return {"track_name": title, "artist_name": artist, "album_name": album, "duration_ms": ms, **more}


BAND_ROWS = [_row("First", "Share Band", "Share Album"), _row("Second", "Share Band", "Share Album"),
             _row("Third", "Share Band", "Share Album"), _row("Missing Song", "Ghost Band", "Nowhere", ms=123000)]


@pytest.fixture
def shelf(tmp_path, monkeypatch, request):
    """an album with files and the admin's playlist over them, like the
    share-link tests'"""
    import api.player_stream as PS
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(PS, "_video_facts", lambda source: {})
    from core.library2 import artwork
    monkeypatch.setattr(artwork, "_provider_art_url", lambda *a, **k: None)
    music = _db()._get_connection()
    request.addfinalizer(music.close)
    ids = {}
    for key, title, n, more in (("two", "Second", 2, {}), ("one", "First", 1, {}), ("rude", "Third", 3, {"explicit": 1}),
                                ("gone", "Fourth", 4, {"owned": False})):
        ids[key] = seed.track(music, "Share Band", "Share Album", title, track_number=n, duration=200000, **more)
        song = tmp_path / f"{key}.mp3"
        song.write_bytes(BYTES)
        music.execute("UPDATE lib2_track_files SET path = ?, format = 'mp3' WHERE track_id = ?", (str(song), ids[key]))
    ids["album"] = seed.album(music, "Share Band", "Share Album")
    ids["band"] = seed.artist(music, "Share Band")

    def make_playlist(profile_id, source, source_id, name, rows):
        pid = music.execute(
            "INSERT INTO mirrored_playlists (source, source_playlist_id, name, profile_id, track_count) "
            "VALUES (?, ?, ?, ?, ?)", (source, source_id, name, profile_id, len(rows))).lastrowid
        for n, r in enumerate(rows):
            music.execute(
                "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, album_name, "
                "duration_ms, source_track_id, extra_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, n, r["track_name"], r["artist_name"], r["album_name"], r["duration_ms"],
                 r.get("source_track_id"), json.dumps(r["extra_data"]) if r.get("extra_data") else None))
        music.commit()
        return pid

    ids["make_playlist"] = make_playlist
    ids["mine"] = make_playlist(1, "soulsync", "followpl-mine", "Admin Mix", BAND_ROWS)
    SL._seen.clear()
    F._visits.clear()
    yield ids
    music.execute("DELETE FROM playlist_follows")
    music.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id IN "
                  "(SELECT id FROM mirrored_playlists WHERE source_playlist_id LIKE 'followpl-%' "
                  "OR source = 'shared')")
    music.execute("DELETE FROM mirrored_playlists WHERE source_playlist_id LIKE 'followpl-%' OR source = 'shared'")
    tracks = [ids[k] for k in ("one", "two", "rude", "gone")]
    music.execute(f"DELETE FROM lib2_track_files WHERE track_id IN ({','.join('?' * len(tracks))})", tracks)
    music.execute(f"DELETE FROM lib2_tracks WHERE id IN ({','.join('?' * len(tracks))})", tracks)
    music.execute("DELETE FROM lib2_albums WHERE id = ?", (ids["album"],))
    music.execute("DELETE FROM lib2_artists WHERE id = ?", (ids["band"],))
    music.execute("DELETE FROM share_link_visits")
    music.execute("DELETE FROM share_links")
    music.commit()
    music.close()


@pytest.fixture
def member():
    db = _db()
    pid = db.create_profile("Follower", allowed_sides="both")
    _allow(pid, True)
    yield pid
    db.delete_profile(pid)


def _allow(pid, on, **more):
    from core import permission_store
    db = _db()
    with db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM permission_templates ORDER BY id LIMIT 1").fetchone()[0]
    permission_store.change_profile(db, db.get_profile(pid), {"template_id": tid,
                                                              "set": {"share.links": on, **more}})


def _as(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = pid
    return c


def _nobody():
    from flask.testing import FlaskClient
    return FlaskClient(web_server.app, web_server.app.response_class, use_cookies=True)


def _anyone(path, method="GET", key=None, client=None, **kw):
    headers = {**kw.pop("headers", {}), **({SL.HEADER: key} if key is not None else {})}
    return (client or _nobody()).open(path, method=method, headers=headers, environ_overrides=REMOTE, **kw)


def _share_playlist(ident, pid=1, **more):
    r = _as(pid).post("/api/share-links", json={"kind": "playlist", "id": ident, **more})
    assert r.status_code == 201, r.data
    return r.get_json()


def _token(shared):
    return shared["path"].rsplit("/", 1)[1]


def _tracks_path(shared):
    return f"/api/shared/{_token(shared)}/tracks"


def _claim(shared, identity, *, body_key=None, at=None):
    """one claim ask, signed the connect way, as ``identity``"""
    path = f"/api/shared/{_token(shared)}/claim"
    body = json.dumps({"public_key": body_key or identity.public_key}, separators=(",", ":")).encode()
    headers = identity.sign_request("POST", path, body, timestamp=at)
    return _anyone(path, "POST", headers=headers, data=body, content_type="application/json")


def _signed_tracks(shared, identity):
    path = _tracks_path(shared)
    return _anyone(path, headers=identity.sign_request("GET", path))


# ── the claim: the origin's side ─────────────────────────────────────────

def test_only_the_server_that_claimed_a_link_may_follow_it(shelf):
    shared = _share_playlist(shelf["mine"])
    assert _anyone(_tracks_path(shared)).status_code == 200          # unclaimed: open
    r = _claim(shared, CLAIMER)
    assert r.status_code == 200 and r.get_json()["fingerprint"] == CLAIMER.fingerprint
    for refused in (_anyone(_tracks_path(shared)), _signed_tracks(shared, OTHER)):
        # why, so nobody takes a link that's fine for one that has ended
        assert refused.status_code == 403 and refused.get_json()["error"] == "claimed"
    got = _signed_tracks(shared, CLAIMER)
    assert got.status_code == 200 and got.get_json()["name"] == "Admin Mix"
    # the maker sees who holds it
    link = _as(1).get("/api/share-links").get_json()["links"][0]
    assert link["claim"]["fingerprint"] == CLAIMER.fingerprint and link["claim"]["at"] > 0


def test_a_bad_signature_claims_nothing(shelf):
    shared = _share_playlist(shelf["mine"])
    path = f"/api/shared/{_token(shared)}/claim"
    body = json.dumps({"public_key": CLAIMER.public_key}, separators=(",", ":")).encode()
    headers = CLAIMER.sign_request("POST", path, body)
    headers["X-Server-Signature"] = OTHER.sign("nonsense")
    r = _anyone(path, "POST", headers=headers, data=body, content_type="application/json")
    assert r.status_code == 403 and r.get_json()["error"] == "signature"
    assert _anyone(_tracks_path(shared)).status_code == 200          # still unclaimed, still open


def test_a_claim_must_name_the_key_it_signs_with(shelf):
    shared = _share_playlist(shelf["mine"])
    # the ask carries OTHER's key but CLAIMER's name and signature
    assert _claim(shared, CLAIMER, body_key=OTHER.public_key).status_code == 403
    assert _anyone(_tracks_path(shared)).status_code == 200


def test_the_first_claim_wins_and_the_same_server_may_claim_again(shelf):
    shared = _share_playlist(shelf["mine"])
    assert _claim(shared, CLAIMER).status_code == 200
    assert _claim(shared, OTHER).get_json()["error"] == "claimed"
    assert _claim(shared, CLAIMER).status_code == 200                # its own, again: told it holds it
    assert _signed_tracks(shared, CLAIMER).status_code == 200


def test_a_clock_that_is_off_is_said_as_that(shelf):
    shared = _share_playlist(shelf["mine"])
    old = int(time.time()) - 10_000
    assert _claim(shared, CLAIMER, at=old).get_json()["error"] == "clock"
    assert _claim(shared, CLAIMER).status_code == 200
    path = _tracks_path(shared)
    headers = CLAIMER.sign_request("GET", path, timestamp=old)
    r = _anyone(path, headers=headers)
    assert r.status_code == 403 and r.get_json()["error"] == "clock"


def test_a_claimed_link_still_opens_for_a_person(shelf):
    stream = _share_playlist(shelf["mine"], mode="stream")
    assert _claim(stream, CLAIMER).status_code == 200
    look = _anyone(f"/api/shared/{_token(stream)}")
    assert look.status_code == 200 and look.get_json()["mode"] == "stream"
    opened = _anyone(f"/api/shared/{_token(stream)}/open", "POST")
    assert opened.status_code == 200
    key = opened.get_json()["key"]
    got = _anyone(f"/api/player/playable/track/{shelf['one']}", key=key).get_json()
    assert got["success"] and _anyone(got["url"]).data == BYTES
    # a mirror link's page shows its list the same, claimed or not
    mirror = _share_playlist(shelf["mine"])
    assert _claim(mirror, CLAIMER).status_code == 200
    look = _anyone(f"/api/shared/{_token(mirror)}")
    assert look.status_code == 200 and [t["title"] for t in look.get_json()["tracks"]] == \
        ["First", "Second", "Third", "Missing Song"]


def test_clearing_a_claim_opens_the_door_again(shelf, member):
    shared = _share_playlist(shelf["mine"])
    assert _claim(shared, CLAIMER).status_code == 200
    link_id = shared["link"]["id"]
    assert _as(member).post(f"/api/share-links/{link_id}/clear-claim").status_code == 404   # not theirs
    assert _as(1).post(f"/api/share-links/{link_id}/clear-claim").status_code == 200
    assert _anyone(_tracks_path(shared)).status_code == 200
    assert _as(1).get("/api/share-links").get_json()["links"][0]["claim"] is None
    assert _claim(shared, OTHER).status_code == 200                  # another server may take it now


def test_a_cleared_claim_stays_cleared_against_a_replay(shelf):
    """a signed ask lives for its whole window: the very ask that claimed
    a link, replayed after the maker cleared the claim, must not take
    it back — while a claim signed fresh still works"""
    shared = _share_playlist(shelf["mine"])
    path = f"/api/shared/{_token(shared)}/claim"
    body = json.dumps({"public_key": CLAIMER.public_key}, separators=(",", ":")).encode()
    headers = CLAIMER.sign_request("POST", path, body, timestamp=int(time.time()) - 10)

    def ask():
        return _anyone(path, "POST", headers=headers, data=body, content_type="application/json")

    assert ask().status_code == 200                          # the claim, as it was made
    assert _as(1).post(f"/api/share-links/{shared['link']['id']}/clear-claim").status_code == 200
    assert ask().status_code == 403                          # the same signed ask, replayed: refused
    assert _anyone(_tracks_path(shared)).status_code == 200  # and the door really is open again
    assert _claim(shared, OTHER).status_code == 200          # a fresh claim, signed now, still works


def test_turning_or_ending_a_link_clears_its_claim(shelf):
    shared = _share_playlist(shelf["mine"])
    assert _claim(shared, CLAIMER).status_code == 200
    turned = _as(1).post(f"/api/share-links/{shared['link']['id']}/rotate").get_json()
    assert _anyone(_tracks_path(turned)).status_code == 200          # the new address starts unclaimed
    assert _as(1).get("/api/share-links").get_json()["links"][0]["claim"] is None

    again = _share_playlist(shelf["mine"])
    assert _claim(again, CLAIMER).status_code == 200
    assert _as(1).delete(f"/api/share-links/{again['link']['id']}").status_code == 200
    row = SL.by_id(_db(), again["link"]["id"])
    assert row["claimed_by"] is None and row["claimed_key"] is None


def test_a_refused_server_is_not_a_wrong_guess(shelf):
    """30 wrong links from one address close the door for a while. a follower
    whose clock is off asks about a real link"""
    shared = _share_playlist(shelf["mine"])
    assert _claim(shared, CLAIMER).status_code == 200
    for _ in range(35):
        assert _signed_tracks(shared, OTHER).status_code == 403


def test_a_link_says_what_the_music_services_call_its_songs(shelf):
    def match(ident, provider, **more):
        return {"discovered": True, "provider": provider, "matched_data": {"id": ident}, **more}
    pid = shelf["make_playlist"](1, "soulsync", "followpl-ids", "Ids", [
        _row("First", "Share Band", "Share Album", source_track_id="lib2:7", extra_data=match("d1", "deezer")),
        _row("Second", "Share Band", "Share Album", extra_data=match("g1", "spotify", wing_it_fallback=True)),
        _row("Third", "Share Band", "Share Album", source_track_id="file:0123", extra_data=match("s1", "spotify"))])
    data = _anyone(_tracks_path(_share_playlist(pid))).get_json()
    # its own library's id says nothing to anyone else, and a guess isn't an id
    assert [t["ids"] for t in data["tracks"]] == [{"deezer_id": "d1"}, {}, {"spotify_id": "s1"}]
    assert "id" not in data["tracks"][0]


def test_a_link_that_plays_says_which_songs_do(shelf):
    data = _anyone(_tracks_path(_share_playlist(shelf["mine"], mode="stream"))).get_json()
    assert [t["id"] for t in data["tracks"]] == [str(shelf["one"]), str(shelf["two"]), str(shelf["rude"]), None]


def test_a_one_time_link_cannot_be_claimed(shelf):
    r = _as(1).post("/api/share-links", json={"kind": "track", "id": shelf["one"]})
    assert r.status_code == 201, r.data
    shared = r.get_json()
    assert _claim(shared, CLAIMER).status_code == 404


# ── following: the other side ────────────────────────────────────────────

class _Web:
    """what requests would have brought back"""

    def __init__(self, status, headers, data):
        self.status_code, self.headers, self._data, self.closed = status, headers, data, False

    def iter_content(self, chunk_size=None):
        yield self._data

    def close(self):
        self.closed = True


def _refresher():
    """what the daily refresh runs with, its sources the real ones"""
    from core.playlists.sources.bootstrap import build_playlist_source_registry
    nobody = lambda: None  # noqa: E731
    return SimpleNamespace(
        get_database=_db, update_progress=lambda *a, **k: None, logger=logging.getLogger("test"), engine=None,
        config_manager=web_server.config_manager, spotify_client=None,
        playlist_source_registry=build_playlist_source_registry(
            spotify_client_getter=nobody, tidal_client_getter=nobody, qobuz_client_getter=nobody,
            deezer_client_getter=nobody, shared_reader=lambda key: F.read_mirror(_db(), key, lambda: FOLLOWER)))


@pytest.fixture
def net(monkeypatch):
    """the follower's way out: into this same app. ``answer``: what it gets
    instead, by the end of the address. ``asked``: every address it asked"""
    from api import playlist_follows as api
    monkeypatch.setattr(api, "_identity", lambda: FOLLOWER)
    monkeypatch.setattr(api, "get_automation_deps", _refresher)

    class Net:
        answer: dict = {}
        asked: list = []
        client = _nobody()

    net = Net()
    net.answer, net.asked = {}, []

    def way_out(method, url, *, headers=None, body=None, home=False, timeout=None):
        assert url.startswith(ORIGIN), url
        path = url[len(ORIGIN):]
        net.asked.append(f"{method} {path}")
        for end, said in net.answer.items():
            if path.endswith(end):
                if isinstance(said, Exception):
                    raise said
                return said() if callable(said) else said
        # in a context of its own: a request inside a request shares flask's g,
        # and the other server would sign this one out
        r = contextvars.Context().run(net.client.open, path, method=method, headers=headers or {}, data=body,
                                      environ_overrides=REMOTE)
        return _Web(r.status_code, dict(r.headers), r.data)

    monkeypatch.setattr(O, "_open", way_out)
    return net


def _link(shared):
    return ORIGIN + shared["path"]


def _follow(who, shared, **more):
    r = _as(who).post("/api/playlist-follows", json={"url": _link(shared), **more})
    assert r.status_code == 201, r.data
    return r.get_json()["follow"]


def _follows(who):
    return _as(who).get("/api/playlist-follows").get_json()["follows"]


def _sync(who, follow):
    r = _as(who).post(f"/api/playlist-follows/{follow['id']}/sync")
    assert r.status_code == 200, r.data
    return r.get_json()


def _titles(who, follow):
    return [r["track_name"] for r in _db().get_mirrored_playlist_tracks(follow["playlist_id"], profile_id=who)]


def _change(sql, *args):
    conn = _db()._get_connection()
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _add_song(shelf, title="Outsider", at=9):
    _change("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, album_name, "
            "duration_ms) VALUES (?, ?, ?, 'Other Band', 'Other Album', 180000)", shelf["mine"], at, title)


def test_looking_at_a_link_makes_nothing(shelf, member, net):
    shared = _share_playlist(shelf["mine"])
    r = _as(member).post("/api/playlist-follows/preview", json={"url": _link(shared)})
    got = r.get_json()["preview"]
    assert got["name"] == "Admin Mix" and got["mode"] == "mirror" and got["count"] == 4 and got["allowed"]
    assert got["origin"] == ORIGIN and len(got["origin_fingerprint"]) == 12 and got["following"] is None
    assert _follows(member) == []


def test_a_link_from_the_catalog_never_leads_home(shelf, monkeypatch):
    """an admin may follow a server in the house, but not on a stranger's word"""
    asked = []

    def read(origin, token, *, identity=None, home):
        asked.append(home)
        raise O.NotRead(O.UNREACHABLE)

    monkeypatch.setattr(O, "read_list", read)
    link = {"url": "http://h.test/share/" + "x" * 32}
    for body in (link, {**link, "from_catalog": True}):
        assert _as(1).post("/api/playlist-follows", json=body).status_code == 502
    assert asked == [True, False]


@pytest.mark.parametrize("text", ["", "hello", "http://h.test/share/", "x" * 32, "http://a:b@h.test/share/" + "x" * 32,
                                  "ftp://h.test/share/" + "x" * 32, "http://h.test/share/" + "x" * 20 + "/../../api",
                                  "http://h.test:port/share/" + "x" * 32, None, 7])
def test_something_else_than_a_link_is_said_as_that(shelf, member, net, text):
    r = _as(member).post("/api/playlist-follows", json={"url": text})
    assert r.status_code == 400 and r.get_json()["error"] == "bad_link" and net.asked == []


def test_links_are_read_however_they_are_pasted():
    token = "aB-_" * 8
    for text, server in ((f"https://h.test/share/{token}", "https://h.test"),
                         (f" h.test/share/{token}/ ", "https://h.test"),
                         (f"http://h.test:8888/music/share/{token}?x=1#y", "http://h.test:8888/music"),
                         (f"https://[2001:db8::1]:99/share/{token}", "https://[2001:db8::1]:99")):
        assert O.parse_link(text) == (server, token), text


# a mirror is a playlist like any other source's

def test_a_mirror_becomes_a_playlist_that_refreshes_like_any(shelf, member, net):
    from core.automation.handlers.refresh_mirrored import auto_refresh_mirrored
    follow = _follow(member, _share_playlist(shelf["mine"]))
    assert follow["mode"] == "mirror" and follow["state"] == "ok" and follow["track_count"] == 4
    local = _db().get_mirrored_playlist(follow["playlist_id"], profile_id=member)
    assert local["name"] == "Admin Mix" and local["source"] == "shared"
    assert _titles(member, follow) == ["First", "Second", "Third", "Missing Song"]
    _add_song(shelf)
    # the daily run, nobody pressing anything
    done = auto_refresh_mirrored({"all": True, "profile_id": member}, _refresher())
    assert done["refreshed"] == "1" and done["errors"] == "0", done
    assert _titles(member, follow)[-1] == "Outsider"
    assert _follows(member)[0]["track_count"] == 5


def test_a_refresh_keeps_what_your_songs_were_matched_to(shelf, member, net):
    pid = shelf["make_playlist"](1, "spotify", "followpl-spot", "Spot", [
        _row("First", "Share Band", "Share Album", source_track_id="spot-first")])
    follow = _follow(member, _share_playlist(pid))
    row = _db().get_mirrored_playlist_tracks(follow["playlist_id"], profile_id=member)[0]
    assert json.loads(row["extra_data"])["spotify_hint"]["id"] == "spot-first"
    mine = {"discovered": True, "manual_match": True, "provider": "deezer", "matched_data": {"id": "77"}}
    _change("UPDATE mirrored_playlist_tracks SET extra_data = ? WHERE id = ?", json.dumps(mine), row["id"])
    assert _sync(member, follow)["problem"] is None
    row = _db().get_mirrored_playlist_tracks(follow["playlist_id"], profile_id=member)[0]
    assert json.loads(row["extra_data"]) == mine


def test_an_empty_list_never_takes_your_songs(shelf, member, net):
    follow = _follow(member, _share_playlist(shelf["mine"]))
    _change("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ?", shelf["mine"])
    assert "songs were kept" in _sync(member, follow)["problem"]
    assert len(_titles(member, follow)) == 4


def test_a_link_that_ended_says_so_and_your_songs_stay(shelf, member, net):
    shared = _share_playlist(shelf["mine"])
    follow = _follow(member, shared)
    assert _as(1).delete(f"/api/share-links/{shared['link']['id']}").status_code == 200
    got = _sync(member, follow)
    assert got["follow"]["state"] == "gone" and "ended" in got["problem"]
    assert _follows(member)[0]["state"] == "gone" and len(_titles(member, follow)) == 4
    # the card says it with the words every mirror's problem has
    from core.playlists import source_state
    said = source_state.shown(_db().get_mirrored_playlist(follow["playlist_id"], profile_id=member))
    assert said["kind"] == "gone" and "link" in said["text"]


def test_a_proxys_own_404_is_not_an_ended_link(shelf, member, net):
    follow = _follow(member, _share_playlist(shelf["mine"]))
    for page in (_Web(404, {}, b"<html>nginx</html>"), _Web(404, {}, b'{"error": "Not Found"}'),
                 _Web(200, {}, b"[]"), _Web(302, {"Location": "http://127.0.0.1/"}, b""),
                 _Web(200, {}, b'{"mode": "stream"}'), O.NotRead(O.UNREACHABLE)):
        net.answer["/tracks"] = page
        assert _sync(member, follow)["follow"]["state"] == "unreachable"
    net.answer.clear()
    assert _sync(member, follow)["follow"]["state"] == "ok"


def test_letting_go_leaves_the_playlist_as_your_own(shelf, member, net):
    from core.playlists.user_playlists import has_upstream, is_editable
    follow = _follow(member, _share_playlist(shelf["mine"]))
    assert _as(member).delete(f"/api/playlist-follows/{follow['id']}").status_code == 200
    local = _db().get_mirrored_playlist(follow["playlist_id"], profile_id=member)
    assert local["name"] == "Admin Mix" and is_editable(local) and not has_upstream(local)
    assert _follows(member) == [] and len(_titles(member, follow)) == 4


def test_deleting_the_playlist_lets_go_of_the_link(shelf, member, net):
    follow = _follow(member, _share_playlist(shelf["mine"]))
    assert _db().delete_mirrored_playlist(follow["playlist_id"], profile_id=member)
    assert _follows(member) == []


def test_the_same_link_twice_is_one_follow(shelf, member, net):
    shared = _share_playlist(shelf["mine"])
    first, second = _follow(member, shared), _follow(member, shared)
    assert first["id"] == second["id"] and first["playlist_id"] == second["playlist_id"]
    assert _as(member).post("/api/playlist-follows/preview",
                            json={"url": _link(shared)}).get_json()["preview"]["following"] == first["id"]


def test_a_follow_is_only_its_own_profiles(shelf, member, net):
    follow = _follow(member, _share_playlist(shelf["mine"], mode="stream"))
    here = f"/api/playlist-follows/{follow['id']}"
    assert _follows(1) == []
    for r in (_as(1).post(f"{here}/sync"), _as(1).delete(here), _as(1).get(f"{here}/songs"),
              _as(1).get(f"{here}/songs/{shelf['one']}"), _as(1).get(f"{here}/songs/{shelf['one']}/sound")):
        assert r.status_code == 404
    assert len(_follows(member)) == 1


# the claim, from this side

def test_claiming_is_asked_for_and_covers_everyone_here(shelf, member, net):
    shared = _share_playlist(shelf["mine"])
    assert _follow(member, shared)["claimed"] is False           # nobody else is shut out by just following
    assert _follow(member, shared, claim=True)["claimed"] is True
    assert _anyone(_tracks_path(shared)).get_json()["error"] == "claimed"
    assert _sync(member, _follows(member)[0])["problem"] is None
    # someone else on this server: it's this server's claim
    assert _follow(1, shared)["claimed"] is True
    assert _as(1).delete(f"/api/playlist-follows/{_follows(1)[0]['id']}").status_code == 200


def test_another_servers_claim_is_not_the_end_of_the_link(shelf, member, net):
    shared = _share_playlist(shelf["mine"])
    follow = _follow(member, shared)
    assert _claim(shared, OTHER).status_code == 200
    got = _sync(member, follow)
    assert got["follow"]["state"] == "claimed" and "Another server" in got["problem"]
    assert len(_titles(member, follow)) == 4
    r = _as(member).post("/api/playlist-follows", json={"url": _link(shared), "claim": True})
    assert r.status_code == 403 and r.get_json()["error"] == "claimed"
    # its maker lets the claim go
    assert _as(1).post(f"/api/share-links/{shared['link']['id']}/clear-claim").status_code == 200
    assert _sync(member, follow)["follow"]["state"] == "ok"


# a stream: nothing kept, played from there

def test_a_stream_plays_the_song_you_picked(shelf, member, net, tmp_path):
    """the song before it isn't there to play, and the list changes while you
    listen: it's still the one you picked"""
    _change("UPDATE lib2_track_files SET path = ? WHERE track_id = ?", _song_file(tmp_path, "third", b"3" * 999),
            shelf["rude"])
    _change("UPDATE mirrored_playlist_tracks SET track_name = 'Not Here' WHERE playlist_id = ? AND track_name = 'First'",
            shelf["mine"])
    follow = _follow(member, _share_playlist(shelf["mine"], mode="stream"))
    assert follow["mode"] == "stream" and follow["playlist_id"] is None
    here = f"/api/playlist-follows/{follow['id']}/songs"
    songs = _as(member).get(here).get_json()["songs"]
    assert [(s["title"], s["id"]) for s in songs] == [
        ("Not Here", None), ("Second", str(shelf["two"])), ("Third", str(shelf["rude"])), ("Missing Song", None)]
    how = _as(member).get(f"{here}/{songs[2]['id']}").get_json()
    assert how["success"] and how["mime"].startswith("audio/")
    assert _as(member).get(how["url"]).data == b"3" * 999
    _add_song(shelf, at=-5)
    assert _as(member).get(how["url"]).data == b"3" * 999


def _song_file(tmp_path, name, data):
    path = tmp_path / f"{name}.mp3"
    path.write_bytes(data)
    return str(path)


def test_a_stream_seeks_and_opens_the_link_once(shelf, member, net):
    follow = _follow(member, _share_playlist(shelf["mine"], mode="stream"))
    sound = f"/api/playlist-follows/{follow['id']}/songs/{shelf['one']}/sound"
    for start in (0, 10, 20):
        r = _as(member).get(sound, headers={"Range": f"bytes={start}-{start + 9}"})
        assert r.status_code == 206 and r.data == b"0123456789" and r.headers["Content-Range"].startswith(f"bytes {start}")
    _as(member).get(f"/api/playlist-follows/{follow['id']}/songs")
    assert len([a for a in net.asked if a.endswith("/open")]) == 1
    assert len([a for a in net.asked if "/playable/" in a]) == 1


def test_a_visit_that_is_over_is_opened_again(shelf, member, net):
    follow = _follow(member, _share_playlist(shelf["mine"], mode="stream"))
    sound = f"/api/playlist-follows/{follow['id']}/songs/{shelf['one']}/sound"
    assert _as(member).get(sound).data == BYTES
    _change("DELETE FROM share_link_visits")
    assert _as(member).get(sound).data == BYTES
    assert _as(member).get(sound.replace(str(shelf["one"]), "999999999")).status_code == 404


def test_what_the_other_server_calls_a_file_is_not_believed(shelf, member, net):
    """a page with a script, sent as a song, would run as one of ours"""
    follow = _follow(member, _share_playlist(shelf["mine"], mode="stream"))
    net.answer[f"/playable/track/{shelf['one']}"] = lambda: _Web(200, {}, json.dumps(
        {"success": True, "url": "/api/evil", "mime": "text/html", "duration": float("nan")}).encode())
    net.answer["/api/evil"] = lambda: _Web(200, {"Content-Type": "text/html", "Set-Cookie": "a=b"}, b"<script>")
    here = f"/api/playlist-follows/{follow['id']}/songs/{shelf['one']}"
    assert _as(member).get(here).get_json()["duration"] is None
    r = _as(member).get(f"{here}/sound")
    assert r.headers["Content-Type"] == "application/octet-stream" and r.headers["X-Content-Type-Options"] == "nosniff"
    assert "Set-Cookie" not in r.headers or "a=b" not in r.headers["Set-Cookie"]
    # an address that isn't its own
    for url in ("http://169.254.169.254/latest", "//127.0.0.1/x", None):
        F._visits.clear()
        net.answer[f"/playable/track/{shelf['one']}"] = lambda url=url: _Web(200, {}, json.dumps(
            {"success": True, "url": url}).encode())
        assert _as(member).get(f"{here}/sound").status_code == 502


def test_a_profile_without_explicit_music_gets_no_stream(shelf, net):
    db = _db()
    pid = db.create_profile("Clean", allowed_sides="both")
    try:
        _allow(pid, True, **{"music.hide_explicit": True})
        shared = _share_playlist(shelf["mine"], mode="stream")
        seen = _as(pid).post("/api/playlist-follows/preview", json={"url": _link(shared)}).get_json()["preview"]
        assert seen["allowed"] is False
        r = _as(pid).post("/api/playlist-follows", json={"url": _link(shared), "claim": True})
        assert r.status_code == 403 and _follows(pid) == []
        assert _anyone(_tracks_path(shared)).status_code == 200      # and it didn't claim it on the way
        assert _follow(pid, _share_playlist(shelf["mine"]))["mode"] == "mirror"
    finally:
        db.delete_profile(pid)


# ── where it asks ────────────────────────────────────────────────────────

LIST = b'{"mode": "mirror", "tracks": [], "name": "x"}'


def _wire(monkeypatch, names):
    """requests, never leaving here. ``names``: what a host resolves to"""
    calls = []

    def request(self, method, url, **kw):
        calls.append((method, url, kw))
        return _Web(200, {}, LIST)

    monkeypatch.setattr("requests.Session.request", request)
    monkeypatch.setattr(O, "_addresses", lambda host: names.get(host, [host]))
    return calls


@pytest.mark.parametrize("address, public, home", [
    ("93.184.216.34", True, True), ("192.168.1.9", False, True), ("100.64.1.2", False, True), ("fd00::5", False, True),
    ("127.0.0.1", False, False), ("::1", False, False), ("169.254.169.254", False, False), ("0.0.0.0", False, False),
    ("::ffff:127.0.0.1", False, False), ("::ffff:10.0.0.1", False, True), ("224.0.0.1", False, False)])
def test_where_a_link_may_point(monkeypatch, address, public, home):
    """a server at home or on a tailnet is for admins. this machine and cloud
    metadata are for nobody"""
    calls = _wire(monkeypatch, {"h.test": [address]})
    for allowed, at_home in ((public, False), (home, True)):
        calls.clear()
        if allowed:
            assert O.read_list("http://h.test", "t" * 32, home=at_home)["mode"] == "mirror"
            assert calls[0][2]["allow_redirects"] is False
        else:
            with pytest.raises(O.NotRead):
                O.read_list("http://h.test", "t" * 32, home=at_home)
            assert calls == []


def test_one_private_address_among_them_is_enough(monkeypatch):
    calls = _wire(monkeypatch, {"h.test": ["93.184.216.34", "10.0.0.1"]})
    with pytest.raises(O.NotRead):
        O.read_list("http://h.test", "t" * 32)
    assert calls == []


@pytest.mark.parametrize("version", ["HTTP/1.0", "HTTP/1.1"])
def test_a_name_that_changes_its_mind_is_not_asked(monkeypatch, version):
    """public when it was checked, this machine when it was connected to. what
    listens here gets no request at all"""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = version

        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(LIST)))
            self.end_headers()
            self.wfile.write(LIST)

        def log_message(self, *args):
            pass

    monkeypatch.setattr("requests.utils.get_environ_proxies", lambda *a, **k: {})
    monkeypatch.setattr("requests.sessions.get_environ_proxies", lambda *a, **k: {})
    monkeypatch.setattr(O, "_addresses", lambda host: ["93.184.216.34"])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        there = f"http://127.0.0.1:{server.server_port}"
        with pytest.raises(O.NotRead):
            O.read_list(there, "t" * 32, home=True)
        assert asked == []
        monkeypatch.setattr(O, "_allowed", lambda address, home: True)
        assert O.read_list(there, "t" * 32)["name"] == "x" and len(asked) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_an_answer_without_an_end_is_not_read(monkeypatch):
    class Endless(_Web):
        def iter_content(self, chunk_size=None):
            while True:
                yield b"x" * 65536
    resp = Endless(200, {}, b"")
    monkeypatch.setattr(O, "_open", lambda *a, **k: resp)
    monkeypatch.setattr(O, "MAX_ANSWER", 200_000)
    with pytest.raises(O.NotRead):
        O.read_list("http://h.test", "t" * 32)
    assert resp.closed


def test_odd_songs_are_made_ordinary(monkeypatch):
    tracks = [{"title": "A" * 9999, "artist": None, "duration_ms": 1e400, "id": "../../x", "ids": {"spotify_id": ["x"]}},
              {"title": ""}, "song", None, {"title": "B", "duration_ms": "9", "id": 12, "ids": {"isrc": "X1", "odd": "y"}}]
    monkeypatch.setattr(O, "_open", lambda *a, **k: _Web(200, {}, json.dumps(
        {"mode": "stream", "name": 5, "tracks": tracks}).encode()))
    got = O.read_list("http://h.test", "t" * 32)
    assert [(len(s["title"]), s["artist"], s["duration_ms"], s["id"], s["ids"]) for s in got["songs"]] == [
        (500, "", 0, None, {}), (1, "", 0, "12", {"isrc": "X1"})]


def test_a_followed_link_is_kept_encrypted(shelf, member, net):
    shared = _share_playlist(shelf["mine"])
    _follow(member, shared)
    row = F.for_profile(_db(), member)[0]
    assert _token(shared) not in json.dumps(row) and row["token_sealed"].startswith("gAAAAA")
    # a database that came back without its key: said, and fixed by adding it again
    _change("UPDATE playlist_follows SET token_sealed = 'gAAAAAnonsense' WHERE id = ?", row["id"])
    assert _sync(member, row)["problem"]
    _follow(member, shared)
    assert _sync(member, row)["problem"] is None
