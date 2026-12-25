"""a friend's server taking copies: only what is shared, only after a yes,
within the day's numbers, at watching speed, and picked up where it stopped."""

from __future__ import annotations

import json
import time

import pytest

web_server = pytest.importorskip("web_server")

from core.connect.identity import ServerIdentity  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.friends import copies_out as OUT  # noqa: E402
from core.friends import links as F  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from core.friends import store as S  # noqa: E402
from core.friends import wire as W  # noqa: E402
from tests import lib2_seed  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}
FRIEND = ServerIdentity(key=bytes([21] * 32).hex())
OTHER = ServerIdentity(key=bytes([22] * 32).hex())
COPIES = "/api/friend-servers/peer/copies"
BYTES = bytes(range(256)) * 400          # 102,400


@pytest.fixture
def friend(monkeypatch):
    db = web_server.get_database()
    rows = [S.save_link(db, lookup_id=who.lookup_id, public_key=who.public_key, name=name, addresses=[],
                        cert_fingerprint="ab" * 32, own_secret=S.new_secret(), their_secret=S.new_secret())
            for who, name in ((FRIEND, "Alex's place"), (OTHER, "Sam's place"))]
    OUT._reset_for_tests()
    monkeypatch.setattr(OUT, "_away_kbps", lambda: 0)
    monkeypatch.setattr(OUT, "_tell", lambda *a: None)
    yield rows[0]
    for row in rows:
        S.remove(db, row["id"])
        SH.forget(db, row["lookup_id"])
    OUT._reset_for_tests()


@pytest.fixture
def movies(tmp_path):
    """two movies in the Movies library, one rated R"""
    from api.video import get_video_db
    files = []
    conn = get_video_db()._get_connection()
    for n, (title, rating) in enumerate((("Wild Robot", "PG"), ("Heat", "R"))):
        f = tmp_path / f"{title}.mkv"
        f.write_bytes(BYTES)
        mid = conn.execute("INSERT INTO movies (title, year, tmdb_id, content_rating, runtime_minutes) "
                           "VALUES (?, 2024, ?, ?, 100)", (title, 990000 + n, rating)).lastrowid
        conn.execute("INSERT INTO media_files (movie_id, relative_path, size_bytes, resolution, video_codec, "
                     "release_source) VALUES (?, ?, ?, '1080p', 'hevc', 'web-dl')", (mid, str(f), len(BYTES)))
        files.append((mid, f))
    conn.commit()
    yield files
    for mid, _f in files:
        conn.execute("DELETE FROM media_files WHERE movie_id = ?", (mid,))
        conn.execute("DELETE FROM movies WHERE id = ?", (mid,))
    conn.commit()
    conn.close()


def _share(who=FRIEND, **kw):
    SH.save_share(web_server.get_database(), who.lookup_id,
                  {**SH.NOTHING, "libraries": [1], "copies": "ask", **kw})


def _get(path, who=FRIEND, **headers):
    signed = W.sign(who, F._identity().lookup_id, path, b"", method="GET")
    return web_server.app.test_client().get(path, headers={**headers, **signed}, environ_overrides=REMOTE)


def _post(payload, who=FRIEND):
    body = json.dumps(payload).encode()
    r = web_server.app.test_client().post(COPIES, data=body, environ_overrides=REMOTE, headers={
        **W.sign(who, F._identity().lookup_id, COPIES, body), "Content-Type": "application/json"})
    return r.get_json()


def _want(mid, who=FRIEND, kind="movie"):
    return _post({"want": [{"kind": kind, "id": mid}]}, who)["want"][0]


def test_copying_is_off_until_the_admin_turns_it_on(friend, movies):
    _share(copies="off")
    assert _get("/api/player/copy/shelf/movie").get_json()["error"] == "no_copies"
    assert _post({"want": [{"kind": "movie", "id": movies[0][0]}]})["copies"] == "off"
    assert OUT.listing(web_server.get_database())["asked"] == []


def test_a_share_saved_before_copies_existed_has_them_off(friend):
    SH.save_share(web_server.get_database(), FRIEND.lookup_id, {"libraries": [1], "music": True})
    share = SH.share_of(web_server.get_database(), FRIEND.lookup_id)
    assert OUT.mode_of(share) == "off"


def test_the_shelf_is_the_share_and_says_nothing_of_the_file(friend, movies):
    (pg, _), (r, _) = movies
    _share(max_rating="PG")
    got = _get("/api/player/copy/shelf/movie").get_json()
    ids = [x["id"] for x in got["rows"]]
    assert pg in ids and r not in ids
    row = next(x for x in got["rows"] if x["id"] == pg)
    assert (row["tmdb_id"], row["ext"], row["size"]) == (990000, ".mkv", len(BYTES))
    assert row["quality"] == {"resolution": "1080p", "source": "web-dl", "video": "hevc"}
    assert "Wild Robot.mkv" not in json.dumps(got) and "path" not in json.dumps(got)
    _share(libraries=[2])
    assert _get("/api/player/copy/shelf/movie").status_code == 404
    about = _get("/api/player/copy/shelf/about").get_json()
    assert (about["copies"], about["kinds"]) == ("ask", ["episode"])


def test_the_shelf_pages_by_id(friend, movies, monkeypatch):
    _share()
    monkeypatch.setattr(OUT, "PAGE", 1)
    first = OUT_page = _get(f"/api/player/copy/shelf/movie?after={movies[0][0] - 1}").get_json()
    assert [x["id"] for x in first["rows"]] == [movies[0][0]] and OUT_page["next"] == movies[0][0]
    second = _get(f"/api/player/copy/shelf/movie?after={first['next']}").get_json()
    assert [x["id"] for x in second["rows"]] == [movies[1][0]]
    assert _get(f"/api/player/copy/shelf/movie?after={second['next']}").get_json()["next"] is None


def test_an_ask_waits_for_a_yes_and_then_the_bytes_come(friend, movies):
    db = web_server.get_database()
    _share()
    asked = _want(movies[0][0])
    assert asked["state"] == "asked"
    assert _want(movies[0][0])["copy"] == asked["copy"]            # asking twice is one ask
    path = f"/api/player/copy/file/{asked['copy']}"
    r = _get(path)
    assert (r.status_code, r.get_json()["error"]) == (409, "waiting")
    listed = OUT.listing(db)["asked"]
    assert [(x["title"], x["subtitle"], x["friend"]["name"]) for x in listed] == [("Wild Robot", "2024", "Alex's place")]
    assert OUT.decide(db, [asked["copy"]], True, by="Boulder") == 1
    r = _get(path)
    assert r.status_code == 200 and r.data == BYTES
    assert _post({"check": [asked["copy"]]})["check"] == [{"copy": asked["copy"], "state": "allowed"}]
    _post({"done": [asked["copy"]]})
    past = OUT.listing(db)["past"]
    assert past[0]["state"] == "done" and past[0]["sent"] == len(BYTES)


def test_a_stopped_copy_carries_on_from_where_it_was(friend, movies):
    _share(copies="auto")
    copy = _want(movies[0][0])
    path = f"/api/player/copy/file/{copy['copy']}"
    tag = _get(path).headers["ETag"]
    r = _get(path, Range="bytes=100000-", **{"If-Range": tag})
    assert (r.status_code, r.headers["Content-Range"]) == (206, f"bytes 100000-{len(BYTES) - 1}/{len(BYTES)}")
    assert r.data == BYTES[100000:]
    # the file was replaced in between: all of it again
    r = _get(path, Range="bytes=100000-", **{"If-Range": '"old"'})
    assert r.status_code == 200 and r.data == BYTES
    assert _get(path, Range=f"bytes={len(BYTES)}-").status_code == 416


def test_a_no_holds_and_a_yes_can_be_taken_back(friend, movies):
    db = web_server.get_database()
    _share()
    copy = _want(movies[0][0])["copy"]
    OUT.decide(db, [copy], False)
    assert _get(f"/api/player/copy/file/{copy}").get_json()["error"] == "refused"
    assert _want(movies[0][0]) == {**_want(movies[0][0]), "copy": copy, "state": "refused"}   # not asked again
    _share(copies="auto")
    other = _want(movies[1][0])["copy"]
    assert _get(f"/api/player/copy/file/{other}").status_code == 200
    assert OUT.stop(db, other)
    assert _get(f"/api/player/copy/file/{other}").status_code == 403


def test_one_friends_copy_is_nobody_elses(friend, movies):
    _share(copies="auto")
    _share(OTHER, copies="auto")
    copy = _want(movies[0][0])["copy"]
    assert _get(f"/api/player/copy/file/{copy}", who=OTHER).status_code == 404
    assert _post({"check": [copy]}, OTHER)["check"][0]["state"] == "gone"
    _post({"done": [copy]}, OTHER)
    assert OUT.get(web_server.get_database(), copy)["state"] == "allowed"


def test_what_leaves_the_share_stops_being_copied(friend, movies):
    _share(copies="auto")
    copy = _want(movies[1][0])["copy"]
    _share(copies="auto", max_rating="PG")
    assert _get(f"/api/player/copy/file/{copy}").status_code == 404
    assert _want(movies[1][0])["state"] == "gone"


def test_the_days_number_holds_back_the_next_one(friend, movies):
    _share(copies="auto", copy_day={"movie": 1, "episode": 20, "track": 200})
    first, second = _want(movies[0][0])["copy"], _want(movies[1][0])["copy"]
    assert _get(f"/api/player/copy/file/{first}").status_code == 200
    r = _get(f"/api/player/copy/file/{second}")
    assert (r.status_code, r.get_json()["error"]) == (429, "daily_limit")
    assert 86000 < int(r.headers["Retry-After"]) <= 86400
    assert _get(f"/api/player/copy/file/{first}").status_code == 200       # already started: carries on


def test_one_copy_at_a_time_each(friend, movies):
    _share(copies="auto")
    a, b = (_want(m)["copy"] for m, _f in movies)
    OUT._live[a] = {"lookup_id": FRIEND.lookup_id, "song": False, "want": 5000, "kbps": 5000, "at": time.monotonic()}
    r = _get(f"/api/player/copy/file/{b}")
    assert (r.status_code, r.get_json()["error"]) == (429, "one_at_a_time")
    assert _get(f"/api/player/copy/file/{a}").status_code == 200           # its own next piece


def test_a_visitor_never_reaches_the_copies(friend, movies):
    """only the two servers talk about copies: /api/friends/<id> doesn't pass them on"""
    from api.friend_place import _shared
    with web_server.app.app_context():
        assert _shared("/api/player/video-catalog")
        assert not _shared("/api/player/copy/shelf/movie") and not _shared("/api/player/copy/file/x")


# ── how fast ─────────────────────────────────────────────────────────────

def test_a_movie_takes_as_long_as_watching_it_and_a_song_a_quarter():
    assert OUT.play_kbps("movie", 9_000_000_000, 7200) == 10_000
    assert OUT.play_kbps("track", 30_000_000, 240) == 4000
    assert OUT.play_kbps("episode", 5_000_000, 1800) == OUT.SLOWEST_KBPS
    assert OUT.play_kbps("movie", 5, None) == 8000


@pytest.mark.parametrize("want,total,away,others,kbps", [
    (10_000, 0, 0, [], 10_000),
    (10_000, 0, 6000, [], 2500),            # no total set: out of the way of who is watching
    (10_000, 20_000, 0, [], 10_000),
    (60_000, 20_000, 0, [], 20_000),
    (10_000, 20_000, 0, [30_000], 5000),
    (10_000, 20_000, 14_000, [], 6000),     # what is left of the total
    (10_000, 20_000, 40_000, [], 5000),     # never nothing
])
def test_people_streaming_come_first_and_copies_share_the_rest(want, total, away, others, kbps):
    assert OUT.rate(want, total=total, away=away, others=others) == kbps


def test_the_bytes_are_paced(friend, movies, monkeypatch):
    db = web_server.get_database()
    _share(copies="auto")
    copy = OUT.get(db, _want(movies[0][0])["copy"])
    clock = {"t": 0.0}
    monkeypatch.setattr(OUT, "limits", lambda: {"total_kbps": 0, "at_once": 3})
    out, seen = b"", []
    for piece in OUT.send(db, copy, str(movies[0][1]), 0, len(BYTES) - 1, 800, clock=lambda: clock["t"],
                          sleep=lambda s: clock.__setitem__("t", clock["t"] + s)):
        seen.append((OUT.listing(db)["going"][0]["sent"], len(out)))
        out += piece
    assert out == BYTES
    assert len(seen) > 2 and all(sent == before for sent, before in seen)     # the page follows it
    assert clock["t"] == pytest.approx(len(BYTES) * 8 / 800_000, abs=0.05)
    assert OUT.listing(db)["going"][0]["sending"] is False


def test_songs_can_be_copied_too(friend, tmp_path, monkeypatch):
    db = web_server.get_database()
    f = tmp_path / "song.flac"
    f.write_bytes(BYTES)
    with db._get_connection() as conn:
        tid = lib2_seed.track(conn, "Mogwai", "Young Team", "Yes! I Am a Long Way from Home", owned=True)
        conn.execute("UPDATE lib2_track_files SET path = ?, size = ?, format = 'flac', bitrate = 900 WHERE track_id = ?",
                     (str(f), len(BYTES), tid))
        conn.commit()
    try:
        _share(libraries=[], music=True, copies="auto")
        row = next(x for x in _get(f"/api/player/copy/shelf/track?after={tid - 1}").get_json()["rows"] if x["id"] == tid)
        assert (row["artist"], row["album"], row["ext"], row["quality"]["format"]) == (
            "Mogwai", "Young Team", ".flac", "flac")
        monkeypatch.setattr("core.library.path_resolver.resolve_library_file_path", lambda p, **k: p)
        copy = _want(tid, kind="track")
        assert _get(f"/api/player/copy/file/{copy['copy']}").data == BYTES
        _share(libraries=[1], music=False, copies="auto")
        assert _want(tid, kind="track")["state"] == "gone"
    finally:
        with db._get_connection() as conn:
            conn.execute("DELETE FROM lib2_track_files WHERE track_id = ?", (tid,))
            conn.execute("DELETE FROM lib2_tracks WHERE id = ?", (tid,))
            conn.commit()


# ── the admin's words ────────────────────────────────────────────────────

def test_the_badge_counts_what_there_is_to_answer(friend):
    db = web_server.get_database()
    ask = [("movie", "Wild Robot", "2024"), ("movie", "Heat", "1995"), ("episode", "Severance", "S01E01"),
           ("episode", "Severance", "S01E02"), ("track", "Tracy", "Mogwai · Young Team"),
           ("track", "Yes!", "Mogwai · Young Team")]
    with db._get_connection() as conn:
        for n, (kind, title, sub) in enumerate(ask):
            conn.execute("INSERT INTO friend_copies (id, lookup_id, kind, item_id, title, subtitle, state, asked_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, 'asked', 1)", (f"t{n}", FRIEND.lookup_id, kind, n, title, sub))
        conn.commit()
    try:
        assert OUT.waiting_count(db) == 4        # two movies, a show, an album
    finally:
        with db._get_connection() as conn:
            conn.execute("DELETE FROM friend_copies WHERE id LIKE 't%'")
            conn.commit()


def test_the_form_is_checked():
    assert OUT.clean({"copies": "auto", "copy_day": {"movie": "2"}})["copy_day"]["movie"] == 2
    for bad in ({"copies": "yes"}, {"copy_day": {"movie": -1}}, {"copy_day": {"movie": "x"}}, {"copy_day": 4}):
        with pytest.raises(ValueError, match="."):
            OUT.clean(bad)
    with pytest.raises(ValueError, match="1 Mbps"):
        OUT.set_limits({"total_kbps": 200})

