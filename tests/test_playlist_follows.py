"""playlist follows: one server claiming a playlist link's machine door,
and another server following the link from the Shared tab.

the origin and the follower are the same app here: the follower's asks
are carried into it by a test client instead of the network, so the
signatures, the claim and the doors exercised are the real ones. the
follower signs with its own fixed connect identity."""

from __future__ import annotations

import json
import time

import pytest

web_server = pytest.importorskip("web_server")

from core.connect.identity import ServerIdentity  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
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
    share-link tests'. the follower's asks ride a test client (see
    ``_transport``), and the follower signs as FOLLOWER"""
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
    from api import share_links as api
    api._wrong.reset() if hasattr(api._wrong, "reset") else None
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

def test_a_claim_closes_the_machine_door_to_everyone_but_the_claimer(shelf):
    shared = _share_playlist(shelf["mine"])
    assert _anyone(_tracks_path(shared)).status_code == 200          # unclaimed: open
    r = _claim(shared, CLAIMER)
    assert r.status_code == 200 and r.get_json()["fingerprint"] == CLAIMER.fingerprint
    assert _anyone(_tracks_path(shared)).status_code == 404          # unsigned: the plain no
    assert _signed_tracks(shared, OTHER).status_code == 404          # another server: the same no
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
    assert _anyone(path, "POST", headers=headers, data=body,
                   content_type="application/json").status_code == 404
    assert _anyone(_tracks_path(shared)).status_code == 200          # still unclaimed, still open


def test_a_claim_must_name_the_key_it_signs_with(shelf):
    shared = _share_playlist(shelf["mine"])
    # the ask carries OTHER's key but CLAIMER's name and signature
    assert _claim(shared, CLAIMER, body_key=OTHER.public_key).status_code == 404
    assert _anyone(_tracks_path(shared)).status_code == 200


def test_the_first_claim_wins_and_the_same_server_may_claim_again(shelf):
    shared = _share_playlist(shelf["mine"])
    assert _claim(shared, CLAIMER).status_code == 200
    assert _claim(shared, OTHER).status_code == 404                  # taken: the plain no, no oracle
    assert _claim(shared, CLAIMER).status_code == 200                # its own, again: told it holds it
    assert _signed_tracks(shared, CLAIMER).status_code == 200


def test_a_stale_signed_ask_is_refused(shelf):
    shared = _share_playlist(shelf["mine"])
    old = int(time.time()) - 10_000
    assert _claim(shared, CLAIMER, at=old).status_code == 404
    assert _claim(shared, CLAIMER).status_code == 200
    path = _tracks_path(shared)
    headers = CLAIMER.sign_request("GET", path, timestamp=old)
    assert _anyone(path, headers=headers).status_code == 404


def test_a_claim_never_closes_the_browser_door(shelf):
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
    assert ask().status_code == 404                          # the same signed ask, replayed: refused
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


def test_a_one_time_link_cannot_be_claimed(shelf):
    r = _as(1).post("/api/share-links", json={"kind": "track", "id": shelf["one"]})
    assert r.status_code == 201, r.data
    shared = r.get_json()
    assert _claim(shared, CLAIMER).status_code == 404


# ── following: the follower's side ───────────────────────────────────────

def _transport(monkeypatch):
    """the follower's asks ride a test client into the same app, and the
    follower signs as FOLLOWER"""
    from api import playlist_follows as api
    monkeypatch.setattr(api, "_identity", lambda: FOLLOWER)
    anon = _nobody()

    def fake(method, url, headers=None, body=None, timeout=None):
        assert url.startswith(ORIGIN), url
        resp = anon.open(url[len(ORIGIN):], method=method, headers=headers or {}, data=body,
                         environ_overrides=REMOTE)
        return resp.status_code, resp.get_json(silent=True)

    monkeypatch.setattr(F, "_request", fake)
    return anon


def _link(shared):
    return ORIGIN + shared["path"]


def _follow(shelf, member, shared, **more):
    r = _as(member).post("/api/playlist-follows", json={"url": _link(shared), **more})
    assert r.status_code == 201, r.data
    return r.get_json()["follow"]


def test_preview_reads_the_link_and_makes_nothing(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    r = _as(member).post("/api/playlist-follows/preview", json={"url": _link(shared)})
    assert r.status_code == 200, r.data
    got = r.get_json()["preview"]
    assert got["name"] == "Admin Mix" and got["mode"] == "mirror" and got["count"] == 4
    assert got["origin"] == ORIGIN and len(got["origin_fingerprint"]) == 12
    assert _as(member).get("/api/playlist-follows").get_json()["follows"] == []


def test_a_bare_token_asks_for_the_whole_link(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    r = _as(member).post("/api/playlist-follows/preview", json={"url": _token(shared)})
    assert r.status_code == 400 and "whole link" in r.get_json()["message"]


def test_a_mirror_follow_is_built_here_and_kept_in_step(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    follow = _follow(shelf, member, shared)
    assert follow["mode"] == "mirror" and follow["state"] == "ok" and follow["track_count"] == 4
    local = _db().get_mirrored_playlist(follow["playlist_id"], profile_id=member)
    assert local["name"] == "Admin Mix" and local["source"] == "shared"
    rows = _db().get_mirrored_playlist_tracks(follow["playlist_id"], profile_id=member)
    assert [r["track_name"] for r in rows] == ["First", "Second", "Third", "Missing Song"]
    # the origin's list changes; a sync settles ours with it
    conn = _db()._get_connection()
    conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
                 "album_name, duration_ms) VALUES (?, 4, 'Outsider', 'Other Band', 'Other Album', 180000)",
                 (shelf["mine"],))
    conn.commit()
    conn.close()
    r = _as(member).post(f"/api/playlist-follows/{follow['id']}/sync")
    assert r.status_code == 200 and r.get_json()["follow"]["track_count"] == 5
    rows = _db().get_mirrored_playlist_tracks(follow["playlist_id"], profile_id=member)
    assert rows[-1]["track_name"] == "Outsider"


def test_a_dead_link_ends_the_follow_but_keeps_the_playlist(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    follow = _follow(shelf, member, shared)
    assert _as(1).delete(f"/api/share-links/{shared['link']['id']}").status_code == 200
    r = _as(member).post(f"/api/playlist-follows/{follow['id']}/sync")
    assert r.status_code == 200 and r.get_json()["gone"] is True
    assert _as(member).get("/api/playlist-follows").get_json()["follows"] == []
    local = _db().get_mirrored_playlist(follow["playlist_id"], profile_id=member)
    assert local is not None and local["name"] == "Admin Mix"        # the copy stays, unsynced


def test_an_unreachable_origin_only_marks_the_follow(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    follow = _follow(shelf, member, shared)

    def down(method, url, headers=None, body=None, timeout=None):
        raise F.Unreachable("ConnectTimeout")
    monkeypatch.setattr(F, "_request", down)
    r = _as(member).post(f"/api/playlist-follows/{follow['id']}/sync")
    assert r.status_code == 200 and r.get_json()["follow"]["state"] == "unreachable"
    _transport(monkeypatch)                                          # the origin is back
    r = _as(member).post(f"/api/playlist-follows/{follow['id']}/sync")
    assert r.get_json()["follow"]["state"] == "ok"


def test_a_stream_follow_reads_and_plays_from_the_origin(shelf, member, monkeypatch):
    anon = _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"], mode="stream")
    follow = _follow(shelf, member, shared, claim=True)
    assert follow["mode"] == "stream" and follow["claimed"] is True and follow["playlist_id"] is None
    # the claim is ours: nobody else's unsigned ask gets the list now
    assert _anyone(_tracks_path(shared)).status_code == 404
    r = _as(member).get(f"/api/playlist-follows/{follow['id']}/tracks")
    assert r.status_code == 200, r.data
    assert [t["title"] for t in r.get_json()["tracks"]] == ["First", "Second", "Third", "Missing Song"]

    class Relayed:
        def __init__(self, resp):
            self._resp = resp
            self.status_code = resp.status_code
            self.headers = resp.headers

        def iter_content(self, size):
            yield self._resp.data

        def close(self):
            pass

    monkeypatch.setattr(F, "relay", lambda origin, address, range_header:
                        Relayed(anon.open(address, environ_overrides=REMOTE)))
    played = _as(member).get(f"/api/playlist-follows/{follow['id']}/play/0")
    assert played.status_code == 200 and played.data == BYTES


def test_a_play_names_the_song_the_tab_shows(shelf, member, monkeypatch, tmp_path):
    """the reviewer's probe: a visit settles its songs when it opens, so
    after the origin's list changes, a standing visit would play the old
    list's song at a position the tab now shows as another song"""
    anon = _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"], mode="stream")
    follow = _follow(shelf, member, shared, claim=True)

    class Relayed:
        def __init__(self, resp):
            self._resp = resp
            self.status_code = resp.status_code
            self.headers = resp.headers

        def iter_content(self, size):
            yield self._resp.data

        def close(self):
            pass

    monkeypatch.setattr(F, "relay", lambda origin, address, range_header:
                        Relayed(anon.open(address, environ_overrides=REMOTE)))
    played = _as(member).get(f"/api/playlist-follows/{follow['id']}/play/0")
    assert played.status_code == 200 and played.data == BYTES      # First, as the list stands

    # the origin's list gains a song at the front, with a sound of its own.
    # positions are unique per playlist, so the others move out of the way
    # in one hop too far to collide, and hop back when it goes
    conn = _db()._get_connection()
    try:
        zero = seed.track(conn, "Share Band", "Share Album", "Zeroth", track_number=0, duration=200000)
        song = tmp_path / "zero.mp3"
        song.write_bytes(b"z" * 4000)
        conn.execute("UPDATE lib2_track_files SET path = ?, format = 'mp3' WHERE track_id = ?", (str(song), zero))
        conn.execute("UPDATE mirrored_playlist_tracks SET position = position + 1000 WHERE playlist_id = ?",
                     (shelf["mine"],))
        conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
                     "album_name, duration_ms) VALUES (?, 0, 'Zeroth', 'Share Band', 'Share Album', 200000)",
                     (shelf["mine"],))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    try:
        r = _as(member).get(f"/api/playlist-follows/{follow['id']}/tracks")
        assert [t["title"] for t in r.get_json()["tracks"]][0] == "Zeroth"
        played = _as(member).get(f"/api/playlist-follows/{follow['id']}/play/0")
        assert played.status_code == 200 and played.data == b"z" * 4000   # the song the tab shows first
    finally:
        conn = _db()._get_connection()
        try:
            conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ? AND track_name = 'Zeroth'",
                         (shelf["mine"],))
            conn.execute("UPDATE mirrored_playlist_tracks SET position = position - 1000 "
                         "WHERE playlist_id = ? AND position >= 1000", (shelf["mine"],))
            conn.execute("DELETE FROM lib2_track_files WHERE track_id = ?", (zero,))
            conn.execute("DELETE FROM lib2_tracks WHERE id = ?", (zero,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


class _Skewed:
    """the follower with its clock ten thousand seconds behind the
    origin's: every signature it makes is stale on arrival"""

    def __init__(self, inner):
        self._inner = inner
        self.public_key = inner.public_key
        self.fingerprint = inner.fingerprint

    def sign_request(self, method, path, body=b""):
        return self._inner.sign_request(method, path, body, timestamp=int(time.time()) - 10_000)


def test_a_skewed_clock_marks_a_claimed_follow_unreachable_not_dead(shelf, member, monkeypatch):
    """the origin's plain no to a claimed follow can be about the ask,
    not the link: with the follower's clock far enough behind, every
    signed ask is refused as stale — and the follow must survive it,
    because the link still stands at its browser door"""
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"], mode="stream")
    follow = _follow(shelf, member, shared, claim=True)
    from api import playlist_follows as api
    monkeypatch.setattr(api, "_identity", lambda: _Skewed(FOLLOWER))
    r = _as(member).post(f"/api/playlist-follows/{follow['id']}/sync")
    assert r.status_code == 200 and r.get_json()["follow"]["state"] == "unreachable"
    r = _as(member).get(f"/api/playlist-follows/{follow['id']}/tracks")
    assert r.status_code == 502
    assert _as(member).get("/api/playlist-follows").get_json()["follows"] != []   # kept, only marked
    # when the link truly ends, the browser door's own no settles it
    assert _as(1).delete(f"/api/share-links/{shared['link']['id']}").status_code == 200
    r = _as(member).post(f"/api/playlist-follows/{follow['id']}/sync")
    assert r.status_code == 200 and r.get_json()["gone"] is True
    assert _as(member).get("/api/playlist-follows").get_json()["follows"] == []


def test_a_follow_of_a_link_claimed_by_another_server_fails_cleanly(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    assert _claim(shared, OTHER).status_code == 200                  # someone else holds the door
    r = _as(member).post("/api/playlist-follows", json={"url": _link(shared), "claim": True})
    assert r.status_code == 404
    assert _as(member).get("/api/playlist-follows").get_json()["follows"] == []


def test_refollowing_a_link_this_server_claimed_still_works(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"], mode="stream")
    follow = _follow(shelf, member, shared, claim=True)
    assert _as(member).delete(f"/api/playlist-follows/{follow['id']}").status_code == 200
    # the claim outlives the follow; following again takes the claimed path
    again = _follow(shelf, member, shared, claim=True)
    assert again["claimed"] is True and again["id"] != follow["id"]


def test_following_the_same_link_twice_at_once_gives_the_one_follow(shelf, member, monkeypatch):
    """a double-tap races itself: the second ask slips past the
    already-followed check and meets the unique index itself — the
    answer is the follow the first ask made, not a bare 500"""
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    follow = _follow(shelf, member, shared)
    real_by_key, calls = F.by_key, {"n": 0}

    def slip(db, pid, key):
        calls["n"] += 1
        return None if calls["n"] == 1 else real_by_key(db, pid, key)

    monkeypatch.setattr(F, "by_key", slip)
    r = _as(member).post("/api/playlist-follows", json={"url": _link(shared)})
    assert r.status_code == 200, r.data
    assert r.get_json()["follow"]["id"] == follow["id"]
    assert len(_as(member).get("/api/playlist-follows").get_json()["follows"]) == 1


def test_an_unsealable_token_is_words_not_a_bare_failure(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])

    def no_key(token):
        raise RuntimeError("config encryption unavailable")

    monkeypatch.setattr(F, "_seal", no_key)
    r = _as(member).post("/api/playlist-follows", json={"url": _link(shared)})
    assert r.status_code == 500
    body = r.get_json()
    assert body["success"] is False and "couldn't keep that link safe" in body["message"]
    assert _as(member).get("/api/playlist-follows").get_json()["follows"] == []


def test_unfollowing_keeps_the_mirror_playlist(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    follow = _follow(shelf, member, shared)
    assert _as(member).delete(f"/api/playlist-follows/{follow['id']}").status_code == 200
    assert _as(member).get("/api/playlist-follows").get_json()["follows"] == []
    assert _db().get_mirrored_playlist(follow["playlist_id"], profile_id=member) is not None


# ── the fence: where a follow may reach ──────────────────────────────────

class _Answer:
    """a stand-in origin answer, for asks that must never leave the process"""

    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json here")
        return self._payload

    def close(self):
        pass


def test_a_loopback_origin_is_refused_before_any_ask(shelf, member, monkeypatch):
    asked = []
    monkeypatch.setattr("requests.request", lambda *a, **k: asked.append(a) or _Answer())
    assert F.parse_link("http://127.0.0.1:5050/share/sometokenvalue") == (None, None)
    assert F.parse_link("http://169.254.169.254/share/sometokenvalue") == (None, None)
    assert F.parse_link("http://[::1]:5050/share/sometokenvalue") == (None, None)
    assert F.parse_link("http://user:secret@8.8.8.8/share/sometokenvalue") == (None, None)
    r = _as(member).post("/api/playlist-follows/preview",
                         json={"url": "http://127.0.0.1:5050/share/sometokenvalue"})
    assert r.status_code == 400
    assert asked == []                                     # nothing was ever asked
    # a public address on an odd port is a server like any other
    origin, _token_ = F.parse_link("http://8.8.8.8:5050/share/sometokenvalue")
    assert origin == "http://8.8.8.8:5050"


def test_a_name_that_answers_privately_is_never_asked(monkeypatch):
    asked = []
    monkeypatch.setattr("requests.request", lambda *a, **k: asked.append(a) or _Answer(200, {"ok": True}))
    answers = {"sneaky.test": ["10.0.0.9"], "mixed.test": ["8.8.8.8", "192.168.1.9"],
               "open.test": ["8.8.8.8"]}
    monkeypatch.setattr(F, "_addresses", lambda host: answers.get(host, []))
    with pytest.raises(F.Unreachable):
        F.fetch_tracks("http://sneaky.test", "a-token")
    with pytest.raises(F.Unreachable):                    # one private answer poisons the name
        F.fetch_tracks("http://mixed.test", "a-token")
    assert asked == []
    status, _payload = F.fetch_tracks("http://open.test", "a-token")
    assert status == 200 and len(asked) == 1               # a public name is asked as ever


def test_a_redirect_is_never_followed(monkeypatch):
    seen = {}

    def fake_request(method, url, **kw):
        seen.update(kw)
        return _Answer(302)

    monkeypatch.setattr("requests.request", fake_request)
    monkeypatch.setattr(F, "_addresses", lambda host: ["8.8.8.8"])
    with pytest.raises(F.Unreachable):
        F.fetch_tracks("http://open.test", "a-token")
    assert seen["allow_redirects"] is False


def test_a_song_is_only_relayed_from_its_own_origin(monkeypatch):
    got = []
    monkeypatch.setattr("requests.get", lambda *a, **k: got.append(a) or _Answer(200))
    monkeypatch.setattr(F, "_addresses", lambda host: ["8.8.8.8"])
    with pytest.raises(F.Unreachable):                    # the metadata address, named outright
        F.relay("http://origin.test", "http://169.254.169.254/latest/meta-data", None)
    with pytest.raises(F.Unreachable):                    # any other server, public or not
        F.relay("http://origin.test", "http://elsewhere.test/song.mp3", None)
    assert got == []
    resp = F.relay("http://origin.test", "/api/player/stream/1", None)
    assert resp.status_code == 200 and len(got) == 1       # its own origin: relayed as ever


def test_follows_are_the_profiles_own(shelf, member, monkeypatch):
    _transport(monkeypatch)
    shared = _share_playlist(shelf["mine"])
    follow = _follow(shelf, member, shared)
    db = _db()
    other = db.create_profile("Someone Else", allowed_sides="both")
    try:
        assert _as(other).get("/api/playlist-follows").get_json()["follows"] == []
        assert _as(other).post(f"/api/playlist-follows/{follow['id']}/sync").status_code == 404
        assert _as(other).delete(f"/api/playlist-follows/{follow['id']}").status_code == 404
    finally:
        db.delete_profile(other)
