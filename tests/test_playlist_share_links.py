"""standing playlist share links: they don't open once and don't run out.
each opening is a visit with a day to watch; a mirror link gives the list of
songs and nothing that plays, a stream link plays the playlist's songs as
they stand, and ending or turning a link kills it everywhere at once."""

from __future__ import annotations

import json
import time

import pytest

web_server = pytest.importorskip("web_server")

from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.player import share_links as SL  # noqa: E402
from tests import lib2_seed as seed  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}
BYTES = b"0123456789" * 4000


def _db():
    return web_server.get_database()


def _row(title, artist, album, ms=200000, **more):
    return {"track_name": title, "artist_name": artist, "album_name": album, "duration_ms": ms, **more}


BAND_ROWS = [_row("First", "Share Band", "Share Album"), _row("Second", "Share Band", "Share Album"),
             _row("Third", "Share Band", "Share Album"), _row("Missing Song", "Ghost Band", "Nowhere", ms=123000)]


@pytest.fixture
def shelf(tmp_path, monkeypatch, request):
    """an album with files, one song outside every playlist, the admin's own
    playlist over them, and a request list. ``make_playlist`` adds more,
    for whichever profile a test is being"""
    import api.player_stream as PS
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(PS, "_video_facts", lambda source: {})
    # an album with no picture goes looking for one online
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
    ids["out"] = seed.track(music, "Other Band", "Other Album", "Outsider", track_number=1, duration=180000)
    out_song = tmp_path / "out.mp3"
    out_song.write_bytes(BYTES)
    music.execute("UPDATE lib2_track_files SET path = ?, format = 'mp3' WHERE track_id = ?", (str(out_song), ids["out"]))

    def make_playlist(profile_id, source, source_id, name, rows, *, request_list=False):
        pid = music.execute(
            "INSERT INTO mirrored_playlists (source, source_playlist_id, name, profile_id, track_count, is_request_list) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (source, source_id, name, profile_id, len(rows), 1 if request_list else 0)).lastrowid
        for n, r in enumerate(rows):
            music.execute(
                "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, album_name, "
                "duration_ms, source_track_id, extra_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, n, r["track_name"], r["artist_name"], r["album_name"], r["duration_ms"],
                 r.get("source_track_id"), json.dumps(r["extra_data"]) if r.get("extra_data") else None))
        music.commit()
        return pid

    ids["make_playlist"] = make_playlist
    ids["mine"] = make_playlist(1, "soulsync", "sharepl-mine", "Admin Mix", BAND_ROWS)
    ids["requests"] = make_playlist(1, "soulsync", "sharepl-requests", "Wanted", BAND_ROWS[:1], request_list=True)
    SL._seen.clear()
    from api import share_links as api
    api._wrong.reset() if hasattr(api._wrong, "reset") else None
    yield ids
    music.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id IN "
                  "(SELECT id FROM mirrored_playlists WHERE source_playlist_id LIKE 'sharepl-%')")
    music.execute("DELETE FROM mirrored_playlists WHERE source_playlist_id LIKE 'sharepl-%'")
    tracks = [ids[k] for k in ("one", "two", "rude", "gone", "out")]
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
    """someone here who isn't an admin and may share"""
    db = _db()
    pid = db.create_profile("Sharer", allowed_sides="both")
    _allow(pid, True)
    yield pid
    db.delete_profile(pid)


def _mirror(shelf, member):
    """the member's spotify mirror of the same album's first two songs"""
    return shelf["make_playlist"](member, "spotify", "sharepl-mirror", "Member Mirror",
                                  [_row("First", "Share Band", "Share Album", source_track_id="spot-first"),
                                   _row("Second", "Share Band", "Share Album", source_track_id="spot-second")])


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


def _anyone(path, method="GET", key=None, env=REMOTE, client=None, **kw):
    headers = {**kw.pop("headers", {}), **({SL.HEADER: key} if key is not None else {})}
    return (client or _nobody()).open(path, method=method, headers=headers, environ_overrides=env, **kw)


def _share_playlist(ident, pid=1, **more):
    r = _as(pid).post("/api/share-links", json={"kind": "playlist", "id": ident, **more})
    assert r.status_code == 201, r.data
    return r.get_json()


def _look(shared):
    return _anyone(shared["path"].replace("/share/", "/api/shared/"))


def _open(shared):
    r = _anyone(shared["path"].replace("/share/", "/api/shared/") + "/open", "POST")
    assert r.status_code == 200, r.data
    return r.get_json()


def _tracks(shared):
    r = _anyone(shared["path"].replace("/share/", "/api/shared/") + "/tracks")
    assert r.status_code == 200, r.data
    return r.get_json()


# ── mirror: the list, and nothing that plays ─────────────────────────────

def test_a_mirror_link_shows_the_list_and_plays_nothing(shelf):
    shared = _share_playlist(shelf["mine"])                      # no mode said: mirror is the default
    assert shared["link"]["mode"] == "mirror" and shared["link"]["persistent"] is True
    assert shared["link"]["state"] == "live"
    for _ in range(3):                                           # looking never uses it up, never runs out
        got = _look(shared).get_json()
        assert got["kind"] == "playlist" and got["mode"] == "mirror" and got["title"] == "Admin Mix"
        assert [t["title"] for t in got["tracks"]] == ["First", "Second", "Third", "Missing Song"]
    data = _tracks(shared)
    assert data["name"] == "Admin Mix" and data["count"] == 4 and data["mode"] == "mirror"
    assert data["tracks"][3] == {"title": "Missing Song", "artist": "Ghost Band", "album": "Nowhere",
                                 "duration_ms": 123000, "ids": {}}
    # the page a person opens names the songs and says no more
    assert set(_look(shared).get_json()["tracks"][0]) == {"title", "artist", "album", "duration_ms"}
    opened = _anyone(shared["path"].replace("/share/", "/api/shared/") + "/open", "POST")
    assert opened.status_code == 400 and opened.get_json()["error"] == "view_only"
    # nothing in either answer plays, or points anywhere a file lives
    for text in (json.dumps(data), _look(shared).get_data(as_text=True)):
        for word in ("token-stream", "/api/player/stream", "stream_url", ".mp3"):
            assert word not in text, word


def test_a_mirror_of_a_mirror_carries_the_sources_ids(shelf, member):
    shared = _share_playlist(_mirror(shelf, member), pid=member)
    data = _tracks(shared)
    assert [t["ids"] for t in data["tracks"]] == [{"spotify_id": "spot-first"}, {"spotify_id": "spot-second"}]


# ── stream: opens every time, a day a visit ──────────────────────────────

def test_a_stream_link_opens_again_and_again(shelf):
    shared = _share_playlist(shelf["mine"], mode="stream")
    first, second = _open(shared), _open(shared)
    assert first["key"] != second["key"]
    # the missing song isn't here to play; the rest are, in playlist order
    assert [int(i["id"]) for i in first["items"]] == [shelf["one"], shelf["two"], shelf["rude"]]
    for opened in (first, second):
        assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 200
        got = _anyone(f"/api/player/playable/track/{shelf['one']}", key=opened["key"]).get_json()
        assert got["success"] and _anyone(got["url"]).data == BYTES
    # a song this server has, but not in the playlist, is not in the link
    r = _anyone(f"/api/player/playable/track/{shelf['out']}", key=first["key"])
    assert (r.status_code, r.get_json()["error"]) == (404, "not_in_link")
    assert _as(1).get("/api/share-links").get_json()["links"][0]["state"] == "open"


def test_a_visit_is_a_day_but_the_link_stands(shelf, monkeypatch):
    now = time.time()
    shared = _share_playlist(shelf["mine"], mode="stream")
    opened = _open(shared)
    monkeypatch.setattr(time, "time", lambda: now + SL.WATCH_FOR - 60)
    assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 200
    monkeypatch.setattr(time, "time", lambda: now + SL.WATCH_FOR + 60)
    assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 410
    # the link itself never ran out: a fresh opening, a fresh day
    assert _look(shared).status_code == 200
    again = _open(shared)
    assert _anyone("/api/shared/visit", key=again["key"]).status_code == 200


def test_a_signed_address_dies_with_its_own_visit(shelf, monkeypatch):
    t0 = time.time()
    shared = _share_playlist(shelf["mine"], mode="stream")
    a = _open(shared)
    # late in A's day A is handed a fresh signed address, and B opens
    monkeypatch.setattr(time, "time", lambda: t0 + 23 * 3600)
    a_url = _anyone(f"/api/player/playable/track/{shelf['one']}", key=a["key"]).get_json()["url"]
    b = _open(shared)
    b_url = _anyone(f"/api/player/playable/track/{shelf['one']}", key=b["key"]).get_json()["url"]
    assert _anyone(a_url).data == BYTES and _anyone(b_url).data == BYTES
    # past A's day, well inside B's: the link stands and a visit is live,
    # but A's address died with A's visit; B's plays on
    monkeypatch.setattr(time, "time", lambda: t0 + 25 * 3600)
    assert _anyone(a_url).status_code == 401
    assert _anyone(b_url).data == BYTES


# ── ending and turning ───────────────────────────────────────────────────

def test_ending_a_playlist_link_kills_visits_and_streams(shelf):
    shared = _share_playlist(shelf["mine"], mode="stream")
    opened = _open(shared)
    stream = _anyone(f"/api/player/playable/track/{shelf['one']}", key=opened["key"]).get_json()["url"]
    assert _anyone(stream).status_code == 200
    assert _as(1).delete(f"/api/share-links/{shared['link']['id']}").status_code == 200
    assert _anyone(stream).status_code == 401
    assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 410
    assert _look(shared).status_code == 404
    assert _anyone(shared["path"].replace("/share/", "/api/shared/") + "/tracks").status_code == 404


def test_rotating_kills_the_old_address_and_its_visits(shelf):
    shared = _share_playlist(shelf["mine"], mode="stream")
    opened = _open(shared)
    r = _as(1).post(f"/api/share-links/{shared['link']['id']}/rotate")
    assert r.status_code == 200, r.data
    turned = r.get_json()
    assert turned["path"] != shared["path"]
    assert _look(shared).status_code == 404                       # the old address is dead
    assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 410
    assert _open(turned)["key"]                                   # the new one opens
    # one link, turned: not an ended one beside a new one
    assert [x["id"] for x in _as(1).get("/api/share-links").get_json()["links"]] == [turned["link"]["id"]]


def test_a_turned_links_play_address_stays_dead_when_someone_opens_the_new_one(shelf):
    shared = _share_playlist(shelf["mine"], mode="stream")
    opened = _open(shared)
    stream = _anyone(f"/api/player/playable/track/{shelf['one']}", key=opened["key"]).get_json()["url"]
    cover = opened["items"][0]["artwork"]

    def picture(path):
        return (_anyone(path).get_json(silent=True) or {}).get("error")
    assert _anyone(stream).data == BYTES and picture(cover) != "not_shared"
    turned = _as(1).post(f"/api/share-links/{shared['link']['id']}/rotate").get_json()
    again = _open(turned)
    assert _anyone(stream).status_code == 401
    assert picture(cover) == "not_shared" and picture(again["items"][0]["artwork"]) != "not_shared"
    fresh = _anyone(f"/api/player/playable/track/{shelf['one']}", key=again["key"]).get_json()["url"]
    assert _anyone(fresh).data == BYTES


def test_a_page_of_covers_looks_the_playlist_up_once(shelf, monkeypatch):
    from core.player import playlists as PL
    asked = []
    real = PL.detail
    monkeypatch.setattr(PL, "detail", lambda *a, **k: asked.append(1) or real(*a, **k))
    opened = _open(_share_playlist(shelf["mine"], mode="stream"))
    for _ in range(5):
        for item in opened["items"]:
            _anyone(item["artwork"])
    assert len(asked) == 1


def test_visits_that_are_over_are_not_kept(shelf, monkeypatch):
    now = time.time()
    shared = _share_playlist(shelf["mine"], mode="stream")
    _open(shared), _open(shared)
    monkeypatch.setattr(time, "time", lambda: now + SL.WATCH_FOR + 60)
    _open(shared)
    with _db()._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM share_link_visits").fetchone()[0] == 1


def test_rotating_a_fallen_link_refuses(shelf, member):
    # the playlist is gone: no fresh address for a link that can't stand
    shared = _share_playlist(shelf["mine"], mode="stream")
    conn = _db()._get_connection()
    conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ?", (shelf["mine"],))
    conn.execute("DELETE FROM mirrored_playlists WHERE id = ?", (shelf["mine"],))
    conn.commit()
    conn.close()
    r = _as(1).post(f"/api/share-links/{shared['link']['id']}/rotate")
    assert r.status_code == 404 and r.get_json()["error"] == "gone"
    # the maker may not share any more: same refusal, whoever turns it
    theirs = _share_playlist(_mirror(shelf, member), pid=member, mode="stream")
    _allow(member, False)
    r = _as(1).post(f"/api/share-links/{theirs['link']['id']}/rotate")
    assert r.status_code == 404 and r.get_json()["error"] == "gone"


def test_rotating_is_the_owners_or_an_admins(shelf, member):
    shared = _share_playlist(_mirror(shelf, member), pid=member)
    assert _as(member).post(f"/api/share-links/{shared['link']['id']}/rotate").status_code == 200
    mine = _share_playlist(shelf["mine"])
    assert _as(member).post(f"/api/share-links/{mine['link']['id']}/rotate").status_code == 404
    assert _as(1).post("/api/share-links/987654/rotate").status_code == 404


# ── the list is live ─────────────────────────────────────────────────────

def test_the_list_is_live(shelf):
    mirror = _share_playlist(shelf["mine"])
    conn = _db()._get_connection()
    conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
                 "album_name, duration_ms) VALUES (?, 4, 'Outsider', 'Other Band', 'Other Album', 180000)",
                 (shelf["mine"],))
    conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ? AND track_name = 'Second'",
                 (shelf["mine"],))
    conn.commit()
    conn.close()
    assert [t["title"] for t in _tracks(mirror)["tracks"]] == ["First", "Third", "Missing Song", "Outsider"]

    shared = _share_playlist(shelf["mine"], mode="stream")
    opened = _open(shared)
    assert [i["title"] for i in opened["items"]] == ["First", "Third", "Outsider"]
    conn = _db()._get_connection()
    conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ? AND track_name = 'Outsider'",
                 (shelf["mine"],))
    conn.commit()
    conn.close()
    # the same visit, asked again: the song is gone from it
    r = _anyone(f"/api/player/playable/track/{shelf['out']}", key=opened["key"])
    assert (r.status_code, r.get_json()["error"]) == (404, "not_in_link")


# ── whose it is, and what it stands on ───────────────────────────────────

def test_only_the_owner_shares_and_only_real_playlists(shelf, member):
    def post(pid, **kw):
        return _as(pid).post("/api/share-links", json=kw)
    assert post(member, kind="playlist", id=shelf["mine"]).status_code == 404        # the admin's, not theirs
    assert post(1, kind="playlist", id=shelf["requests"]).status_code == 404         # a request list
    assert post(1, kind="playlist", id=987654).status_code == 404                    # not there
    assert post(1, kind="playlist", id=shelf["mine"], mode="loud").status_code == 400
    _allow(member, False)
    assert post(member, kind="playlist", id=_mirror(shelf, member)).status_code == 403   # may not share at all


def test_losing_the_right_to_share_kills_the_link(shelf, member):
    shared = _share_playlist(_mirror(shelf, member), pid=member, mode="stream")
    opened = _open(shared)
    assert _anyone(f"/api/player/playable/track/{shelf['one']}", key=opened["key"]).status_code == 200
    _allow(member, False)
    assert _look(shared).status_code == 404
    assert _anyone(f"/api/player/playable/track/{shelf['one']}", key=opened["key"]).status_code == 404
    assert _anyone(shared["path"].replace("/share/", "/api/shared/") + "/tracks").status_code == 404


def test_a_deleted_playlist_kills_its_link(shelf):
    shared = _share_playlist(shelf["mine"], mode="stream")
    _open(shared)
    conn = _db()._get_connection()
    conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ?", (shelf["mine"],))
    conn.execute("DELETE FROM mirrored_playlists WHERE id = ?", (shelf["mine"],))
    conn.commit()
    conn.close()
    assert _look(shared).status_code == 404
    assert _anyone(shared["path"].replace("/share/", "/api/shared/") + "/tracks").status_code == 404


def test_a_visit_outliving_its_playlist_gets_a_clean_no(shelf):
    shared = _share_playlist(shelf["mine"], mode="stream")
    opened = _open(shared)
    conn = _db()._get_connection()
    conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id = ?", (shelf["mine"],))
    conn.execute("DELETE FROM mirrored_playlists WHERE id = ?", (shelf["mine"],))
    conn.commit()
    conn.close()
    # the tab refreshes after the playlist is gone: the same clean no as
    # every other dead link, not a bare 500
    r = _anyone("/api/shared/visit", key=opened["key"])
    assert r.status_code == 404 and r.get_json()["error"] == "gone"


def test_making_one_where_one_stands_replaces_it(shelf):
    first = _share_playlist(shelf["mine"], mode="stream")
    _open(first)
    second = _share_playlist(shelf["mine"], mode="mirror")
    assert second["link"]["id"] != first["link"]["id"] and second["link"]["mode"] == "mirror"
    assert _look(first).status_code == 404
    links = [x for x in _as(1).get("/api/share-links").get_json()["links"] if x["kind"] == "playlist"]
    assert [x["state"] for x in links] == ["live", "ended"]


def test_only_hashes_are_kept_for_playlist_links(shelf):
    shared = _share_playlist(shelf["mine"], mode="stream")
    opened = _open(shared)
    with _db()._get_connection() as conn:
        kept = repr([tuple(r) for r in conn.execute("SELECT * FROM share_links").fetchall()])
        kept += repr([tuple(r) for r in conn.execute("SELECT * FROM share_link_visits").fetchall()])
    assert shared["path"].rsplit("/", 1)[1] not in kept and opened["key"] not in kept


def test_the_list_says_the_mode(shelf):
    _share_playlist(shelf["mine"])
    links = _as(1).get("/api/share-links").get_json()["links"]
    mine = next(x for x in links if x["kind"] == "playlist")
    assert mine["mode"] == "mirror" and mine["persistent"] is True and mine["title"] == "Admin Mix"
    assert mine["count"] == 4 and mine["state"] == "live"
