"""one-time share links: opened once, for a day, and what an opened one reaches:
the titles in it, to play, and nothing else on the server."""

from __future__ import annotations

import json
import re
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


def _vdb():
    from api.video import get_video_db
    return get_video_db()


@pytest.fixture
def shelf(tmp_path, monkeypatch, request):
    """two films, a show with specials and a hole in it, and an album"""
    import api.player_stream as PS
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(PS, "_video_facts", lambda source: {})
    conn = _vdb()._get_connection()
    request.addfinalizer(conn.close)
    ids = {}

    def file_for(column, ident, name):
        path = tmp_path / name
        path.write_bytes(BYTES)
        conn.execute(f"INSERT INTO media_files ({column}, relative_path, size_bytes, resolution, video_codec, "
                     "audio_codec, runtime_seconds) VALUES (?, ?, ?, '1080p', 'h264', 'aac', 100)",
                     (ident, str(path), len(BYTES)))

    for key, title, rating in (("film", "Shared Film", "PG"), ("other", "Private Film", "PG")):
        ids[key] = conn.execute("INSERT INTO movies (title, year, overview, runtime_minutes, content_rating, has_file, "
                                "server_source, server_id, backdrop_url) VALUES (?, 2001, 'About it', 100, ?, 1, 'plex', "
                                "?, '/b')", (title, rating, f"share-{key}")).lastrowid
        file_for("movie_id", ids[key], f"{key}.mp4")
    ids["show"] = conn.execute("INSERT INTO shows (title, year, content_rating, server_source, server_id) "
                               "VALUES ('Shared Show', 2010, 'TV-PG', 'plex', 'share-show')").lastrowid
    seasons = {n: conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?, ?)", (ids["show"], n)).lastrowid
               for n in (0, 1, 2)}
    for season, number, owned in ((0, 1, 1), (1, 2, 1), (1, 1, 1), (1, 3, 0), (2, 1, 1)):
        key = f"s{season}e{number}"
        ids[key] = conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, "
                                "has_file, runtime_minutes, server_source, server_id) "
                                "VALUES (?, ?, ?, ?, ?, ?, 20, 'plex', ?)",
                                (ids["show"], seasons[season], season, number, f"Part {key}", owned, f"share-{key}")).lastrowid
        if owned:
            file_for("episode_id", ids[key], f"{key}.mp4")
    conn.commit()
    music = _db()._get_connection()
    request.addfinalizer(music.close)
    for key, title, n, more in (("two", "Second", 2, {}), ("one", "First", 1, {}), ("rude", "Third", 3, {"explicit": 1}),
                                ("gone", "Fourth", 4, {"owned": False})):
        ids[key] = seed.track(music, "Share Band", "Share Album", title, track_number=n, duration=200000, **more)
        song = tmp_path / f"{key}.mp3"
        song.write_bytes(BYTES)
        music.execute("UPDATE lib2_track_files SET path = ?, format = 'mp3' WHERE track_id = ?", (str(song), ids[key]))
    ids["album"] = seed.album(music, "Share Band", "Share Album")
    ids["band"] = seed.artist(music, "Share Band")
    music.commit()
    SL._seen.clear()
    from api import share_links as api
    api._wrong.reset() if hasattr(api._wrong, "reset") else None
    yield ids
    conn.execute("DELETE FROM media_files WHERE movie_id IN (?, ?)", (ids["film"], ids["other"]))
    conn.execute("DELETE FROM media_files WHERE episode_id IN (SELECT id FROM episodes WHERE show_id = ?)", (ids["show"],))
    conn.execute("DELETE FROM episodes WHERE show_id = ?", (ids["show"],))
    conn.execute("DELETE FROM seasons WHERE show_id = ?", (ids["show"],))
    conn.execute("DELETE FROM shows WHERE id = ?", (ids["show"],))
    conn.execute("DELETE FROM movies WHERE id IN (?, ?)", (ids["film"], ids["other"]))
    conn.commit()
    conn.close()
    tracks = [ids[k] for k in ("one", "two", "rude", "gone")]
    music.execute("DELETE FROM lib2_track_files WHERE track_id IN (?, ?, ?, ?)", tracks)
    music.execute("DELETE FROM lib2_tracks WHERE id IN (?, ?, ?, ?)", tracks)
    music.execute("DELETE FROM lib2_albums WHERE id = ?", (ids["album"],))
    music.execute("DELETE FROM lib2_artists WHERE id = ?", (ids["band"],))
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


def _share(kind, ident, pid=1, **more):
    r = _as(pid).post("/api/share-links", json={"kind": kind, "id": ident, **more})
    assert r.status_code == 201, r.data
    return r.get_json()


def _nobody():
    """a browser that has never been here (the suite's own client is signed in as the admin)"""
    from flask.testing import FlaskClient
    return FlaskClient(web_server.app, web_server.app.response_class, use_cookies=True)


def _anyone(path, method="GET", key=None, env=REMOTE, client=None, **kw):
    headers = {**kw.pop("headers", {}), **({SL.HEADER: key} if key is not None else {})}
    return (client or _nobody()).open(path, method=method, headers=headers, environ_overrides=env, **kw)


def _open(shared):
    r = _anyone(shared["path"].replace("/share/", "/api/shared/") + "/open", "POST")
    assert r.status_code == 200, r.data
    return r.get_json()


# ── opening one ──────────────────────────────────────────────────────────

def test_it_opens_once_and_looking_does_not_use_it_up(shelf):
    shared = _share("movie", shelf["film"])
    look = shared["path"].replace("/share/", "/api/shared/")
    for _ in range(3):                                   # chat previews, a person thinking about it
        page = _anyone(shared["path"])
        assert page.status_code == 200 and "Shared Film" in page.get_data(as_text=True)
        got = _anyone(look).get_json()
        assert (got["title"], got["subtitle"], got["count"]) == ("Shared Film", "2001", 1)
    opened = _open(shared)
    assert [i["id"] for i in opened["items"]] == [str(shelf["film"])]
    for again in (_anyone(look), _anyone(look + "/open", "POST")):
        assert again.status_code == 410 and again.get_json()["error"] == "used"
        assert "Shared Film" not in again.get_data(as_text=True)
    assert "Shared Film" not in _anyone(shared["path"]).get_data(as_text=True)
    # the tab that opened it: a refresh brings the same thing back
    assert _anyone("/api/shared/visit", key=opened["key"]).get_json()["items"] == opened["items"]


def test_a_day_to_open_it_and_a_day_to_watch(shelf, monkeypatch):
    now = time.time()
    shared, late = _share("movie", shelf["film"]), _share("movie", shelf["film"])
    monkeypatch.setattr(time, "time", lambda: now + SL.OPEN_FOR - 60)
    opened = _open(shared)
    monkeypatch.setattr(time, "time", lambda: now + SL.OPEN_FOR + 60)
    r = _anyone(late["path"].replace("/share/", "/api/shared/") + "/open", "POST")
    assert (r.status_code, r.get_json()["error"]) == (410, "expired")
    assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 200
    monkeypatch.setattr(time, "time", lambda: now + SL.OPEN_FOR + SL.WATCH_FOR)
    assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 410


def test_two_people_pressing_play_at_once_one_gets_it(shelf, monkeypatch):
    shared = _share("movie", shelf["film"])
    token = shared["path"].rsplit("/", 1)[1]
    real, asked = SL.I.build, []

    def build(*a, **k):
        if not asked:                                   # the other one gets in between looking and taking
            asked.append(1)
            with web_server.app.test_request_context("/"):
                from flask import g
                SL.open_link(g, _db(), token)
        return real(*a, **k)
    monkeypatch.setattr(SL.I, "build", build)
    r = _anyone(f"/api/shared/{token}/open", "POST")
    assert (r.status_code, r.get_json()["error"]) == (410, "used")


def test_only_hashes_are_kept(shelf):
    shared = _share("movie", shelf["film"])
    opened = _open(shared)
    with _db()._get_connection() as conn:
        kept = repr([tuple(r) for r in conn.execute("SELECT * FROM share_links").fetchall()])
    assert shared["path"].rsplit("/", 1)[1] not in kept and opened["key"] not in kept


def test_wrong_ones_are_slowed_down_and_say_nothing(shelf):
    codes = [_anyone(f"/api/shared/guess{n}").status_code for n in range(35)]
    assert codes[0] == 404 and codes[-1] == 429


# ── what's in it ─────────────────────────────────────────────────────────

def _ids(opened):
    return [int(i["id"]) for i in opened["items"]]


def test_a_season_a_show_and_an_album_play_in_order(shelf):
    s = shelf
    assert _ids(_open(_share("season", s["show"], season=1))) == [s["s1e1"], s["s1e2"]]     # the third isn't here
    assert _ids(_open(_share("show", s["show"]))) == [s["s1e1"], s["s1e2"], s["s2e1"], s["s0e1"]]
    assert _ids(_open(_share("episode", s["s2e1"]))) == [s["s2e1"]]
    assert _ids(_open(_share("album", s["album"]))) == [s["one"], s["two"], s["rude"]]
    assert _ids(_open(_share("track", s["two"]))) == [s["two"]]


@pytest.mark.parametrize("body", [{"kind": "movie", "id": 999999}, {"kind": "movie", "id": "x"}, {"kind": "game", "id": 1},
                                  {"kind": "movie"}, {}, {"kind": "season", "id": 1}, {"kind": "episode", "id": None}])
def test_nothing_there_is_no_link(shelf, body):
    assert _as(1).post("/api/share-links", json=body).status_code in (400, 404)


# ── who may make one, and whose eyes it has ──────────────────────────────

def test_only_people_the_admin_lets(shelf, member):
    _share("movie", shelf["film"], pid=member)
    _allow(member, False)
    for r in (_as(member).post("/api/share-links", json={"kind": "movie", "id": shelf["film"]}),
              _as(member).get("/api/share-links")):
        assert r.status_code == 403
    assert _anyone("/api/share-links", env={}).status_code in (401, 403)


def test_it_sees_what_the_sharer_sees_and_loses_what_they_lose(shelf, member):
    _allow(member, True, **{"movies.max_rating": "G"})
    r = _as(member).post("/api/share-links", json={"kind": "movie", "id": shelf["film"]})
    assert r.status_code == 404                                                  # over their own limit
    _allow(member, True, **{"music.hide_explicit": True, "movies.max_rating": "any"})
    assert _ids(_open(_share("album", shelf["album"], pid=member))) == [shelf["one"], shelf["two"]]

    opened, waiting = _open(_share("movie", shelf["film"], pid=member)), _share("movie", shelf["film"], pid=member)
    path = f"/api/player/playable/movie/{shelf['film']}"
    stream = _anyone(path, key=opened["key"]).get_json()["url"]
    assert _anyone(stream).status_code == 200
    _allow(member, True, **{"movies.max_rating": "G"})                           # their age limit went down
    assert _anyone(path, key=opened["key"]).status_code == 404 and _anyone(stream).status_code == 401
    _allow(member, True, **{"movies.max_rating": "any"})
    assert _anyone(path, key=opened["key"]).status_code == 200
    _allow(member, False)                                                        # they may not share any more
    assert _anyone(path, key=opened["key"]).status_code == 404 and _anyone(stream).status_code == 401
    assert _anyone(waiting["path"].replace("/share/", "/api/shared/")).status_code == 404


@pytest.fixture
def anime_side(shelf):
    """an anime library, and the shared show is in it"""
    from core import permission_store
    from core.video import library_manager
    vdb, db = _vdb(), _db()
    was, copied = vdb.get_setting("anime_path") or "", db.get_metadata(permission_store.ANIME_COPIED_KEY) or ""
    with vdb._get_connection() as conn:
        conn.execute("UPDATE shows SET series_type = 'anime' WHERE id = ?", (shelf["show"],))
    vdb.set_setting("anime_path", "/media/anime")
    library_manager.forget()
    yield
    vdb.set_setting("anime_path", was)
    db.set_metadata(permission_store.ANIME_COPIED_KEY, copied)
    permission_store._copied.clear()
    library_manager.forget()


@pytest.mark.parametrize("limit", [{"anime.access": False}, {"anime.max_rating": "G"}])
def test_an_anime_show_goes_by_the_sharers_anime_limits(shelf, member, anime_side, limit):
    """anime has its own switch and age beside tv's. a link that only took the
    tv ones along went on playing anime its sharer can't see any more"""
    _allow(member, True, **{"tv.access": True, "tv.max_rating": "any", "anime.access": True, "anime.max_rating": "any"})
    opened = _open(_share("episode", shelf["s1e1"], pid=member))
    path = f"/api/player/playable/episode/{shelf['s1e1']}"
    assert _anyone(path, key=opened["key"]).status_code == 200
    _allow(member, True, **limit)
    assert _anyone(path, key=opened["key"]).status_code == 404


def test_a_library_hidden_from_the_sharer_is_not_in_it(shelf, member, monkeypatch):
    from core.player import libraries as L
    real = L.hidden_for
    monkeypatch.setattr(L, "hidden_for", lambda db, pid: frozenset({1}) if pid == member else real(db, pid))
    monkeypatch.setattr(L, "library_ids_for", lambda v, p, kind, ids: {int(i): 1 for i in ids})
    assert _as(member).post("/api/share-links", json={"kind": "movie", "id": shelf["film"]}).status_code == 404
    opened = _open(_share("movie", shelf["film"]))                               # the admin's has it
    assert _ids(opened) == [shelf["film"]]


def test_each_sees_and_ends_their_own_an_admin_everyones(shelf, member):
    mine, theirs = _share("movie", shelf["film"], pid=member), _share("album", shelf["album"])
    assert [x["title"] for x in _as(member).get("/api/share-links").get_json()["links"]] == ["Shared Film"]
    everyones = _as(1).get("/api/share-links").get_json()["links"]
    assert {(x["title"], x["by"]) for x in everyones} >= {("Shared Film", "Sharer")} and len(everyones) == 2
    assert _as(member).delete(f"/api/share-links/{theirs['link']['id']}").status_code == 404
    assert _as(1).delete(f"/api/share-links/{mine['link']['id']}").status_code == 200
    assert _anyone(mine["path"].replace("/share/", "/api/shared/")).status_code == 404


# ── what a visitor reaches ───────────────────────────────────────────────

def test_it_plays_and_ending_it_stops_everything(shelf):
    shared = _share("movie", shelf["film"])
    opened = _open(shared)
    got = _anyone(f"/api/player/playable/movie/{shelf['film']}", key=opened["key"]).get_json()
    assert got["success"] and got["url"].startswith("/api/player/token-stream/movie/")
    assert _anyone(got["url"]).data == BYTES                                     # the address alone, as <video> asks
    assert _anyone(got["url"], headers={"Range": "bytes=10-19"}).data == b"0123456789"
    for path in ("tracks", "playable"):
        assert _anyone(f"/api/player/{path}/movie/{shelf['film']}", key=opened["key"]).status_code == 200
    from core.player.share_links import playing
    assert playing(shared["link"]["id"]) == ("movie", str(shelf["film"]))
    assert _as(1).get("/api/share-links").get_json()["links"][0]["playing"] == "Shared Film"

    assert _as(1).delete(f"/api/share-links/{shared['link']['id']}").status_code == 200
    assert _anyone(got["url"]).status_code == 401
    assert _anyone("/api/shared/visit", key=opened["key"]).status_code == 410
    assert _anyone(opened["art"]).status_code == 404


def test_a_converted_film_comes_in_pieces_for_an_iphone(shelf, monkeypatch, tmp_path):
    """safari can't play the converter's endless mp4. the signed address with
    /index.m3u8 lists the whole film, for someone outside with no account"""
    import api.player_stream as PS
    from core.player import hls_cast as H
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("libx264", None))
    monkeypatch.setattr(T, "can_tonemap", lambda ff: False)
    monkeypatch.setattr(PS, "_probe_cast_media", lambda source: ("h264", "eac3", 20.0))
    piece = tmp_path / "piece.ts"
    piece.write_bytes(b"TS")
    monkeypatch.setattr(H, "get_segment_path", lambda **kw: piece)
    conn = _vdb()._get_connection()
    conn.execute("UPDATE media_files SET audio_codec = 'dts' WHERE movie_id = ?", (shelf["film"],))
    conn.commit()
    conn.close()
    shared = _share("movie", shelf["film"])
    got = _anyone(f"/api/player/playable/movie/{shelf['film']}?mp4_codecs=h264&acodecs=aac,ac3,eac3",
                  key=_open(shared)["key"]).get_json()
    path, _, query = got["url"].partition("?")
    assert path.startswith("/api/player/token-transcode/movie/") and got["transcode"]
    listed = _anyone(f"{path}/index.m3u8?{query}&ps=iphone-tab")
    assert listed.status_code == 200 and "#EXT-X-ENDLIST" in listed.get_data(as_text=True)
    pieces = [ln for ln in listed.get_data(as_text=True).splitlines() if ln.startswith("seg/")]
    assert len(pieces) == 4 and "ps=iphone-tab" in pieces[0]
    assert _anyone(f"{path}/{pieces[2]}").data == b"TS"

    assert _as(1).delete(f"/api/share-links/{shared['link']['id']}").status_code == 200
    assert _anyone(f"{path}/index.m3u8?{query}").status_code == 401
    assert _anyone(f"{path}/{pieces[3]}").status_code == 401


def test_a_download_under_way_stops_when_the_link_ends(shelf):
    shared = _share("movie", shelf["film"])
    _open(shared)
    clock, sent, closed = [0.0], [], []

    class File:
        def __iter__(self):
            return (b"x" for _ in range(1000))

        def close(self):
            closed.append(1)
    for chunk in SL.while_open(File(), _db(), shared["link"]["id"], clock=lambda: clock[0]):
        sent.append(chunk)
        clock[0] += 1
        if len(sent) == 15:
            SL.end(_db(), shared["link"]["id"])
    assert 15 <= len(sent) <= 15 + SL.CHECK_EVERY and closed == [1]


def test_songs_play_too(shelf):
    opened = _open(_share("album", shelf["album"]))
    got = _anyone(f"/api/player/playable/track/{shelf['one']}", key=opened["key"]).get_json()
    assert _anyone(got["url"]).data == BYTES
    assert opened["items"][0]["title"] == "First" and opened["items"][0]["subtitle"] == "Share Band"


def test_nothing_else_in_the_library(shelf):
    s = shelf
    opened = _open(_share("season", s["show"], season=1))
    for path in (f"playable/movie/{s['film']}", f"playable/episode/{s['s2e1']}", f"tracks/movie/{s['film']}",
                 f"playable/track/{s['one']}", f"subtitle/episode/{s['s2e1']}?sub=s0", f"lyrics/track/{s['one']}",
                 "playable/home/1", "playable/youtube/abc", "playable/audiobook/B01", "playable/commercial/1"):
        r = _anyone(f"/api/player/{path}", key=opened["key"])
        assert (r.status_code, r.get_json()["error"]) == (404, "not_in_link"), path


def test_a_stream_address_is_for_its_own_title_and_link(shelf):
    import api.player_stream as PS
    one, two = _share("movie", shelf["film"]), _share("movie", shelf["other"])
    _open(one), _open(two)
    first, second = SL.virtual_id(one["link"]["id"]), SL.virtual_id(two["link"]["id"])
    with web_server.app.app_context():
        def token(pid, kind, ident):
            return PS._sign_cast_token(pid, kind, str(ident), None)
        film, other = shelf["film"], shelf["other"]
        good = token(first, "movie", film)
        # signed right, but for a title that isn't in that link, a link that isn't there and one nobody opened
        bad = [(other, token(first, "movie", other)), (film, token(second, "movie", film)),
               (film, token(SL.virtual_id(987654), "movie", film)),
               (film, token(SL.virtual_id(_share("movie", film)["link"]["id"]), "movie", film))]
    for route in ("token-stream", "cast-stream"):
        assert _anyone(f"/api/player/{route}/movie/{film}?ct={good}").status_code == 200
        assert _anyone(f"/api/player/{route}/movie/{other}?ct={good}").status_code == 401
        for ident, ct in bad:
            assert _anyone(f"/api/player/{route}/movie/{ident}?ct={ct}").status_code == 401, (route, ct)


def _addresses():
    """every route here with something in its blanks"""
    for rule in web_server.app.url_map.iter_rules():
        path = re.sub(r"<(?:(\w+)(?:\([^)]*\))?:)?(\w+)>", lambda m: "1" if m[1] in ("int", "float") else "x", rule.rule)
        for method in sorted(rule.methods - {"OPTIONS"}):
            yield rule.rule, method, path


def test_the_key_opens_no_other_route_whoever_is_signed_in(shelf):
    """like someone poking at the server: every route, every method, with the
    key alone, with the pictures' key, and with an admin's cookie beside it"""
    opened = _open(_share("movie", shelf["film"]))
    admin, nobody = _as(1), _nobody()
    tried = 0
    for rule, method, path in _addresses():
        if not (method in ("GET", "HEAD") and rule in SL.VISIT_ROUTES):
            for client, env in ((nobody, REMOTE), (nobody, {}), (admin, {})):
                r = _anyone(path, method, key=opened["key"], client=client, env=env)
                assert r.status_code == 404, (rule, method)
                assert method == "HEAD" or json.loads(r.data)["error"] == "not_shared", (rule, method, r.data[:200])
            tried += 1
        if not (method in ("GET", "HEAD") and rule in SL.PICTURE_ROUTES):
            r = _anyone(f"{path}?{SL.PICTURE_ARG}={opened['pictures']}", method, client=admin, env={})
            assert r.status_code == 404, (rule, method)
    assert tried > 1000


def test_the_routes_a_visitor_has_are_real_and_only_read():
    rules = {}
    for r in web_server.app.url_map.iter_rules():
        rules.setdefault(r.rule, set()).update(r.methods)
    for rule in {**SL.VISIT_ROUTES, **SL.PICTURE_ROUTES}:
        assert "GET" in rules.get(rule, ()), rule


@pytest.mark.parametrize("key", ["", "x", "é", "' OR 1=1 --", "0", "a" * 5000])
def test_a_made_up_key_opens_nothing(shelf, key):
    _open(_share("movie", shelf["film"]))
    path = f"/api/player/playable/movie/{shelf['film']}"
    assert _anyone(path, headers={SL.HEADER: key.encode("latin-1").decode("latin-1")}).status_code == 410
    assert _anyone(f"/api/video/poster/movie/{shelf['film']}", query_string={SL.PICTURE_ARG: key}).status_code == 404


def test_the_outside_port_shows_the_page_and_its_files_only(shelf):
    shared = _share("movie", shelf["film"])
    assert _anyone(shared["path"]).status_code == 200
    for path in ("/", "/player", "/share/a/b", "/share/", "/api/profiles", "/api/settings", "/api/share-links",
                 f"/api/player/playable/movie/{shelf['film']}", f"/api/video/poster/movie/{shelf['film']}",
                 "/static/index.js", "/library"):
        assert _anyone(path).status_code in (401, 403, 404), path


def test_the_page_works_with_login_and_the_launch_pin_on(shelf, monkeypatch):
    shared = _share("movie", shelf["film"])
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: True)
    assert _anyone("/api/profiles", env={}).status_code in (200, 401)
    assert _anyone(shared["path"], env={}).status_code == 200
    opened = _open(shared)
    r = _anyone(f"/api/player/playable/movie/{shelf['film']}", key=opened["key"], env={})
    assert r.status_code == 200 and _anyone(r.get_json()["url"], env={}).status_code == 200
    assert _anyone(f"/api/player/playable/movie/{shelf['film']}", env={}).status_code == 401


# ── pictures ─────────────────────────────────────────────────────────────

def test_only_the_links_pictures(shelf, monkeypatch):
    opened = _open(_share("season", shelf["show"], season=1))
    key = opened["pictures"]

    def asked(path):
        return _anyone(f"{path}?{SL.PICTURE_ARG}={key}").get_json(silent=True) or {}
    for path in (f"/api/video/poster/show/{shelf['show']}", f"/api/video/backdrop/show/{shelf['show']}"):
        assert asked(path).get("error") != "not_shared", path
    for path in (f"/api/video/poster/movie/{shelf['film']}", f"/api/library/v2/artwork/album/{shelf['album']}",
                 f"/api/player/chapter-thumb/movie/{shelf['film']}/0"):
        assert asked(path).get("error") in ("not_shared", "not_in_link"), path
    # and it plays nothing
    assert _anyone(f"/api/player/playable/episode/{shelf['s1e1']}?{SL.PICTURE_ARG}={key}").status_code == 404


# ── what leaves ──────────────────────────────────────────────────────────

def test_no_folders_people_or_unsigned_addresses_in_any_answer(shelf, tmp_path):
    shared = _share("show", shelf["show"])
    opened = _open(shared)
    e = shelf["s1e1"]
    seen = [json.dumps(opened)] + [_anyone(f"/api/player/{p}/episode/{e}", key=opened["key"]).get_data(as_text=True)
                                   for p in ("playable", "tracks")]
    seen.append(_anyone(shared["path"]).get_data(as_text=True))
    for text in seen:
        for word in (tmp_path.name, "s1e1.mp4", "server_id", "/api/player/stream/", "/api/player/transcode/", "profile_id",
                     "plex"):
            assert word not in text, (word, text[:300])


def test_a_visit_is_a_guest_in_no_list_and_leaves_no_cookie(shelf):
    from core.guest import is_guest
    shared = _share("movie", shelf["film"])
    opened = _open(shared)
    assert is_guest(SL.virtual_id(shared["link"]["id"]))
    for client in (None, _as(1)):                        # an admin trying their own link, too
        r = _anyone(f"/api/player/playable/movie/{shelf['film']}", key=opened["key"], client=client)
        assert r.status_code == 200 and "Set-Cookie" not in r.headers
    r = _anyone(shared["path"])
    assert "Set-Cookie" not in r.headers
    assert all(p["id"] > 0 for p in _db().get_all_profiles())


def test_the_page_lets_nothing_else_in(shelf):
    page = _anyone(_share("movie", shelf["film"])["path"])
    assert page.headers["Cache-Control"] == "no-store" and page.headers["Referrer-Policy"] == "no-referrer"
    text = page.get_data(as_text=True)
    assert "noindex" in text and "index.js" not in text and "webui-react" not in text


def test_a_name_cant_break_out_of_the_page(shelf):
    conn = _vdb()._get_connection()
    conn.execute("UPDATE movies SET title = ? WHERE id = ?", ('"><script>alert(1)</script>', shelf["film"]))
    conn.commit()
    conn.close()
    assert "<script>alert" not in _anyone(_share("movie", shelf["film"])["path"]).get_data(as_text=True)


# ── the address it's made with ───────────────────────────────────────────

def test_the_link_says_who_can_open_it(shelf, monkeypatch):
    from core.connect import addresses, rendezvous
    monkeypatch.setattr(rendezvous, "public_address", lambda *a: None)
    got = _share("movie", shelf["film"])
    assert got["reach"] == "home" and got["url"].endswith(got["path"]) and got["no_login"] is False
    monkeypatch.setattr(rendezvous, "public_address", lambda *a: "https://1-2-3-4.x.connect.ssync.net:8443")
    got = _share("movie", shelf["film"])
    assert got["reach"] == "maybe" and got["url"].startswith("https://1-2-3-4.") and got["no_login"] is False
    monkeypatch.setattr(addresses, "configured", lambda get: {"remote_url": "https://films.example.com", "custom_urls": []})
    got = _share("movie", shelf["film"])
    # a tunnel to a server nobody signs in to: said, since the link gives the address away
    assert got["reach"] == "anywhere" and got["url"] == f"https://films.example.com{got['path']}" and got["no_login"] is True
