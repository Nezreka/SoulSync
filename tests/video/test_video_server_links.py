"""plex and jellyfin as one library (core/video/server_links.py).

the other server's items are matched to the library's rows (the file itself,
then ids, never a guess), watched follows across the two, and switching the
video server keeps every linked title's row.
"""

from __future__ import annotations

import pytest

from core.video import server_links as sl
from database.video_database import VideoDatabase


def _q(db, sql, *args):
    conn = db._get_connection()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _x(db, sql, *args):
    conn = db._get_connection()
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


class Server:
    """a media server as the scanner's duck type, with a memory of pushes"""

    def __init__(self, name, movies=(), shows=()):
        self.server_name = name
        self.movies, self.shows = list(movies), list(shows)
        self.pushed = []
        self.fail = False

    def iter_movies(self, incremental=False, since=None):
        return iter(self.movies)

    def iter_shows(self, incremental=False, since=None):
        return iter(self.shows)

    def set_watched(self, server_id, watched, kind="movie"):
        if self.fail:
            return {"ok": False, "error": "down"}
        self.pushed.append((kind, str(server_id), watched))
        for m in self.movies:
            if str(m["server_id"]) == str(server_id):
                m["play_count"] = 1 if watched else 0
        for s in self.shows:
            for se in s["seasons"]:
                for e in se["episodes"]:
                    if str(e["server_id"]) == str(server_id):
                        e["play_count"] = 1 if watched else 0
        return {"ok": True}


def _movie(sid, title, tmdb=None, imdb=None, path=None, size=None, plays=0):
    d = {"server_id": sid, "title": title, "tmdb_id": tmdb, "imdb_id": imdb, "play_count": plays}
    if path:
        d["files"] = [{"relative_path": path, "size_bytes": size}]
    return d


def _show(sid, title, eps, tvdb=None, tmdb=None, year=None, prefix="e"):
    seasons = {}
    for s, e, plays in eps:
        seasons.setdefault(s, []).append({"server_id": f"{prefix}{s}x{e}", "episode_number": e,
                                          "play_count": plays, "air_date": "2023-01-01"})
    return {"server_id": sid, "title": title, "tvdb_id": tvdb, "tmdb_id": tmdb, "year": year,
            "seasons": [{"season_number": s, "episodes": v} for s, v in seasons.items()]}


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    monkeypatch.setattr("core.video.sources.resolve_video_server", lambda _db=None: "plex")
    monkeypatch.setattr("core.video.sources.configured_video_servers", lambda _db=None: ["plex", "jellyfin"])
    plex = Server("plex", movies=[
        _movie("p1", "The Matrix", tmdb=603, path="/plex/Matrix (1999)/Matrix.mkv", size=1000),
        _movie("p2", "Heat", tmdb=949, path="/plex/Heat/Heat.mkv", size=2000),
        _movie("p3", "Heat", tmdb=949, path="/plex4k/Heat/Heat.2160p.mkv", size=9000),   # the 4K copy
        _movie("p4", "Home Video", path="/plex/home/home.mkv", size=4242),               # no ids at all
        _movie("p5", "Only On Plex", tmdb=5),
    ], shows=[_show("ps", "Silo", [(1, 1, 0), (1, 2, 0)], tvdb=403245, prefix="pe"),
              _show("ps2", "No Ids Show", [(1, 1, 0)], year=2020, prefix="pn"),
              _show("ps3", "Just A Name", [(1, 1, 0)], prefix="pj")])
    for m in plex.movies:
        db.upsert_movie("plex", m)
    for s in plex.shows:
        db.upsert_show_tree("plex", s)
    jelly = Server("jellyfin", movies=[
        _movie("j1", "Matrix", imdb="tt0133093", path="D:\\media\\Matrix (1999)\\Matrix.mkv", size=1000),
        _movie("j2", "Heat", tmdb=949),
        _movie("j3", "Heat", tmdb=949),
        _movie("j4", "home", path="/jf/home/home.mkv", size=4242),
        _movie("j9", "Only On Jellyfin", tmdb=77),
    ], shows=[_show("js", "Silo (2023)", [(1, 1, 0), (1, 2, 0), (1, 3, 0)], tvdb=403245, prefix="je"),
              _show("js2", "No Ids Show", [(1, 1, 0)], year=2020, prefix="jn"),
              _show("js3", "Another Show", [(1, 1, 0)], prefix="jx"),
              _show("js4", "Just A Name", [(1, 1, 0)], prefix="jj")])
    db.set_setting(sl.SETTING, "1")
    return db, plex, jelly


def _links(db, kind):
    return {(r["item_id"]): r["server_id"] for r in
            _q(db, "SELECT item_id, server_id FROM video_server_links WHERE kind=?", kind)}


def _id(db, table, server_id):
    return _q(db, f"SELECT id FROM {table} WHERE server_id=?", server_id)[0]["id"]


# ── matching ────────────────────────────────────────────────────────────────

def test_titles_are_matched_by_the_file_then_ids_and_never_guessed(lib):
    db, plex, jelly = lib
    res = sl.link_pass(db, jelly)
    m = _links(db, "movie")
    assert m[_id(db, "movies", "p1")] == "j1"            # same file name + size, different ids
    assert m[_id(db, "movies", "p4")] == "j4"            # no ids at all: the file says so
    # two rows of one film (HD and 4K) take one item each, none twice
    assert sorted([m[_id(db, "movies", "p2")], m[_id(db, "movies", "p3")]]) == ["j2", "j3"]
    assert _id(db, "movies", "p5") not in m
    assert res["movies"] == 4 and "Only On Jellyfin" in res["unmatched"]
    s = _links(db, "show")
    assert s[_id(db, "shows", "ps")] == "js"
    assert s[_id(db, "shows", "ps2")] == "js2"           # no ids: exact title + year, the only one
    # a title alone, with no year and no ids, is a guess: not linked
    assert _id(db, "shows", "ps3") not in s
    assert "Another Show" in res["unmatched"] and "Just A Name" in res["unmatched"]
    assert res["unmatched_count"] == 3
    e = _links(db, "episode")
    assert sorted(e.values()) == ["je1x1", "je1x2", "jn1x1"]      # an episode the library lacks isn't linked


def test_a_full_pass_forgets_what_the_other_server_no_longer_has(lib):
    db, plex, jelly = lib
    sl.link_pass(db, jelly)
    jelly.movies = [m for m in jelly.movies if m["server_id"] != "j1"]
    sl.link_pass(db, jelly, incremental=True)
    assert "j1" in _links(db, "movie").values()          # an incremental read only adds
    sl.link_pass(db, jelly)
    assert "j1" not in _links(db, "movie").values()
    # a read that comes back empty (the server was down) forgets nothing
    jelly.movies, jelly.shows = [], []
    before = len(_q(db, "SELECT 1 FROM video_server_links"))
    sl.link_pass(db, jelly)
    assert len(_q(db, "SELECT 1 FROM video_server_links")) == before


# ── watched, in step ────────────────────────────────────────────────────────

def test_the_rule():
    # first compare: watched on either side is watched
    assert sl.decide(False, True, None, None) is True
    assert sl.decide(False, False, None, None) is False
    # after that the side that changed wins, both ways
    assert sl.decide(True, False, 0, 0) is True          # we watched it
    assert sl.decide(False, True, 0, 0) is True          # they watched it
    assert sl.decide(False, True, 1, 1) is False         # we unwatched it
    assert sl.decide(True, False, 1, 1) is False         # they unwatched it
    # both changed, opposite ways: watched wins
    assert sl.decide(True, False, 0, 1) is True
    # nothing changed
    assert sl.decide(True, True, 1, 1) is True and sl.decide(False, False, 0, 0) is False


def _pass(db, plex, jelly):
    res = sl.link_pass(db, jelly)
    return sl.sync_watch(db, res["watch"], jelly, primary=plex)


def test_watched_follows_both_ways_and_unwatched_too(lib):
    db, plex, jelly = lib
    m1 = _id(db, "movies", "p1")
    ep = _q(db, "SELECT id FROM episodes WHERE server_id='pe1x1'")[0]["id"]
    # watched on jellyfin before linking ever ran: the library and plex get it
    jelly.movies[0]["play_count"] = 2
    out = _pass(db, plex, jelly)
    assert out == {"to_library": 1, "to_other": 0, "failed": 0}
    assert _q(db, "SELECT play_count FROM movies WHERE id=?", m1)[0]["play_count"] == 1
    assert ("movie", "p1", True) in plex.pushed
    # an episode watched on plex (the scan brought it in): jellyfin gets it
    _x(db, "UPDATE episodes SET play_count=1 WHERE id=?", ep)
    out = _pass(db, plex, jelly)
    assert out == {"to_library": 0, "to_other": 1, "failed": 0} and ("episode", "je1x1", True) in jelly.pushed
    # nothing changed: nothing is pushed
    n = (len(plex.pushed), len(jelly.pushed))
    assert _pass(db, plex, jelly) == {"to_library": 0, "to_other": 0, "failed": 0}
    assert (len(plex.pushed), len(jelly.pushed)) == n
    # unwatched on jellyfin: the library and plex follow
    jelly.movies[0]["play_count"] = 0
    _pass(db, plex, jelly)
    assert _q(db, "SELECT play_count FROM movies WHERE id=?", m1)[0]["play_count"] == 0
    assert plex.pushed[-1] == ("movie", "p1", False)
    # unwatched in the library (plex's scan said so): jellyfin follows
    _x(db, "UPDATE episodes SET play_count=0 WHERE id=?", ep)
    _pass(db, plex, jelly)
    assert jelly.pushed[-1] == ("episode", "je1x1", False)


def test_a_push_that_fails_is_tried_again(lib):
    db, plex, jelly = lib
    m1 = _id(db, "movies", "p1")
    _pass(db, plex, jelly)
    _x(db, "UPDATE movies SET play_count=1 WHERE id=?", m1)
    jelly.fail = True
    assert _pass(db, plex, jelly)["failed"] == 1
    jelly.fail = False
    assert _pass(db, plex, jelly)["to_other"] == 1 and jelly.movies[0]["play_count"] == 1
    # and the video server being down doesn't leave the library saying something it can't keep
    jelly.movies[1]["play_count"] = 1
    plex.fail = True
    target = [r for r in _q(db, "SELECT item_id FROM video_server_links WHERE server_id=?",
                            jelly.movies[1]["server_id"])][0]["item_id"]
    assert _pass(db, plex, jelly)["failed"] == 1
    assert _q(db, "SELECT play_count FROM movies WHERE id=?", target)[0]["play_count"] in (0, None)


def test_a_tick_in_soulsync_reaches_the_linked_server_at_once(lib, monkeypatch):
    db, plex, jelly = lib
    sl.link_pass(db, jelly)
    monkeypatch.setattr("core.video.sources.source_for_server", lambda name: jelly)
    monkeypatch.setattr("core.video.sources.get_active_video_source", lambda **k: plex)
    from core.video import metadata as med
    m1 = _id(db, "movies", "p1")
    assert med.set_watched(db, "movie", m1, True, source=plex)["pushed"] is True
    assert ("movie", "p1", True) in plex.pushed and ("movie", "j1", True) in jelly.pushed
    # the next compare sees both already agree
    n = len(jelly.pushed)
    assert _pass(db, plex, jelly) == {"to_library": 0, "to_other": 0, "failed": 0} and len(jelly.pushed) == n
    # off: only the video server is told
    db.set_setting(sl.SETTING, "0")
    med.set_watched(db, "movie", m1, False, source=plex)
    assert len(jelly.pushed) == n


# ── switching servers ───────────────────────────────────────────────────────

def test_switching_the_video_server_keeps_every_linked_row(lib):
    db, plex, jelly = lib
    sl.link_pass(db, jelly)
    m1, lonely = _id(db, "movies", "p1"), _id(db, "movies", "p5")
    show = _id(db, "shows", "ps")
    _x(db, "UPDATE movies SET monitored=0 WHERE id=?", m1)        # a choice the person made
    out = sl.rekey_library(db, "plex", "jellyfin")
    assert out["movies"] == 4 and out["shows"] == 2 and out["episodes"] == 3
    assert _q(db, "SELECT server_source, server_id, monitored FROM movies WHERE id=?", m1) == \
        [{"server_source": "jellyfin", "server_id": "j1", "monitored": 0}]
    assert _q(db, "SELECT server_source, server_id FROM shows WHERE id=?", show) == \
        [{"server_source": "jellyfin", "server_id": "js"}]
    # the way back is kept, and what jellyfin doesn't have stays plex's
    assert _q(db, "SELECT server_source, server_id FROM video_server_links WHERE kind='movie' AND item_id=?", m1) \
        == [{"server_source": "plex", "server_id": "p1"}]
    assert _q(db, "SELECT server_source FROM movies WHERE id=?", lonely)[0]["server_source"] == "plex"
    # jellyfin's own scan now lands on the same rows: no second copy
    before = len(_q(db, "SELECT id FROM movies"))
    db.upsert_movie("jellyfin", jelly.movies[0])
    assert len(_q(db, "SELECT id FROM movies")) == before
    # and back again
    assert sl.rekey_library(db, "jellyfin", "plex")["movies"] == 4
    assert _q(db, "SELECT server_source, server_id FROM movies WHERE id=?", m1) == \
        [{"server_source": "plex", "server_id": "p1"}]


def test_a_title_the_new_server_already_has_a_row_for_is_left_alone(lib, tmp_path):
    _db, plex, jelly = lib
    # jellyfin was the video server before plex was: its rows are the older ones
    db = VideoDatabase(database_path=str(tmp_path / "older.db"))
    db.upsert_movie("jellyfin", jelly.movies[0])
    db.upsert_show_tree("jellyfin", jelly.shows[0])
    for m in plex.movies:
        db.upsert_movie("plex", m)
    for s in plex.shows:
        db.upsert_show_tree("plex", s)
    sl.link_pass(db, jelly)
    out = sl.rekey_library(db, "plex", "jellyfin")
    assert out["skipped"] == 2 and out["movies"] == 3 and out["shows"] == 1
    assert _q(db, "SELECT server_source FROM movies WHERE server_id='p1'") == [{"server_source": "plex"}]
    # the episodes of a show that stayed, stay with it
    assert {r["server_source"] for r in _q(
        db, "SELECT e.server_source FROM episodes e JOIN shows s ON s.id=e.show_id WHERE s.server_id='ps'")} \
        == {"plex"}


@pytest.mark.parametrize("own", [
    None,
    "UPDATE movies SET monitored=0 WHERE id=?",
    "UPDATE movies SET locked_fields='[\"title\"]' WHERE id=?",
    "INSERT INTO video_watch_state (profile_id, kind, item_id, play_count) VALUES (2, 'movie', ?, 1)",
    "INSERT INTO video_manual_matches (kind, tmdb_id, library_id) VALUES ('movie', 603, ?)",
])
def test_a_second_copy_makes_room_unless_somebody_used_it(lib, own):
    """#3176: a read that ran on across a switch filed titles a second time, and
    the next switch then left those behind."""
    db, plex, jelly = lib
    sl.link_pass(db, jelly)
    kept = _id(db, "movies", "p1")
    copy = db.upsert_movie("jellyfin", jelly.movies[0])
    _x(db, "INSERT INTO video_wishlist (kind, tmdb_id, title, library_id) VALUES ('movie', 603, 'x', ?)", copy)
    if own:
        _x(db, own, copy)
    out = sl.rekey_library(db, "plex", "jellyfin")
    assert (out["skipped"], out["movies"]) == ((1, 3) if own else (0, 4))
    rows = _q(db, "SELECT id FROM movies WHERE server_source='jellyfin' AND server_id='j1'")
    assert rows == [{"id": copy if own else kept}]
    assert _q(db, "SELECT library_id FROM video_wishlist") == [{"library_id": copy if own else kept}]


def test_a_second_copy_of_a_show_makes_room_too(lib):
    db, plex, jelly = lib
    sl.link_pass(db, jelly)
    kept = _id(db, "shows", "ps")
    db.upsert_show_tree("jellyfin", jelly.shows[0])
    out = sl.rekey_library(db, "plex", "jellyfin")
    assert out["skipped"] == 0 and out["shows"] == 2 and out["episodes"] == 3
    assert _q(db, "SELECT id FROM shows WHERE server_id='js'") == [{"id": kept}]
    # one the person set something on is not only a copy
    sl.rekey_library(db, "jellyfin", "plex")
    copy = db.upsert_show_tree("jellyfin", jelly.shows[0])
    _x(db, "UPDATE episodes SET monitored=0 WHERE show_id=? AND episode_number=1", copy)
    assert sl.rekey_library(db, "plex", "jellyfin")["skipped"] == 1


# ── nobody waits for a server ───────────────────────────────────────────────

def _someone_else_writes(db) -> float:
    """another part of soulsync saves one setting, in the middle of the pass"""
    import sqlite3
    import time
    began = time.monotonic()
    other = sqlite3.connect(str(db.database_path), timeout=0.2)
    try:
        other.execute("INSERT INTO video_settings (key, value) VALUES ('someone', '1') "
                      "ON CONFLICT(key) DO UPDATE SET value=value || '1'")
        other.commit()
    finally:
        other.close()
    return time.monotonic() - began


def test_the_database_is_free_while_a_server_is_asked(lib):
    """#3174: the first mark opened a transaction and the last one closed it, with
    every call to plex and jellyfin in between."""
    db, plex, jelly = lib
    asked = []

    def slowly(real):
        def ask(*a, **k):
            _someone_else_writes(db)            # raises "database is locked" when it isn't free
            asked.append(a)
            return real(*a, **k)
        return ask

    def reads(real):
        def items(**k):
            for item in real(**k):
                _someone_else_writes(db)
                asked.append(item["server_id"])
                yield item
            _someone_else_writes(db)
        return items
    for m in jelly.movies:
        m["play_count"] = 1                     # to the library and plex
    _x(db, "UPDATE episodes SET play_count=1")  # to jellyfin
    for s in (plex, jelly):
        s.set_watched = slowly(s.set_watched)
    jelly.iter_movies, jelly.iter_shows = reads(jelly.iter_movies), reads(jelly.iter_shows)
    out = _pass(db, plex, jelly)
    assert out["failed"] == 0 and out["to_library"] == 4 and out["to_other"] == 3
    assert len(asked) == 5 + 4 + 7


def test_marks_that_say_what_they_said_are_not_written_again(lib):
    db, plex, jelly = lib
    _pass(db, plex, jelly)
    conn = db._get_connection()
    try:
        before = conn.execute("PRAGMA data_version").fetchone()[0]
        res = {"movie": [(r["item_id"], 0, None) for r in
                         _q(db, "SELECT item_id FROM video_server_links WHERE kind='movie'")]}
        sl.sync_watch(db, res, jelly, primary=plex)
        assert conn.execute("PRAGMA data_version").fetchone()[0] == before
    finally:
        conn.close()


def test_a_pass_that_was_overtaken_by_a_switch_changes_nothing(lib):
    db, plex, jelly = lib
    res = sl.link_pass(db, jelly)
    m1 = _id(db, "movies", "p1")
    res["watch"]["movie"] = [(i, 1, None) for i, _n, _v in res["watch"]["movie"]]
    sl.rekey_library(db, "plex", "jellyfin")
    n = len(plex.pushed), len(jelly.pushed)
    assert sl.sync_watch(db, res["watch"], jelly, primary=plex) == {"to_library": 0, "to_other": 0, "failed": 0}
    assert (len(plex.pushed), len(jelly.pushed)) == n
    # nor does its reading link a row to the server it is filed under now
    sl.link_pass(db, jelly, active="jellyfin")
    assert _q(db, "SELECT server_source FROM video_server_links WHERE item_id=? AND kind='movie'", m1) == \
        [{"server_source": "plex"}]


def test_another_jellyfin_user_is_no_unwatched_mark(lib, monkeypatch):
    """#3176: the user picked in Settings changed to one who has seen nothing, and
    every watched title was unwatched on plex."""
    db, plex, jelly = lib
    monkeypatch.setattr("core.video.sources.video_plex_config",
                        lambda _db=None: {"base_url": "http://p", "token": "t"})
    monkeypatch.setattr("core.video.sources.video_jellyfin_config",
                        lambda _db=None: {"base_url": "http://j", "api_key": "k"})
    db.set_setting("video_jellyfin_user", "ann")
    for m in jelly.movies:
        m["play_count"] = 1

    def run():
        return sl.run(db, source_for=lambda n: jelly, primary_source=lambda: plex)["watched"]
    assert run()["to_library"] == 4
    assert run() == {"to_library": 0, "to_other": 0, "failed": 0}
    # somebody else, who has watched nothing
    db.set_setting("video_jellyfin_user", "bob")
    for m in jelly.movies:
        m["play_count"] = 0
    assert run() == {"to_library": 0, "to_other": 4, "failed": 0}
    assert [r["play_count"] for r in _q(db, "SELECT play_count FROM movies WHERE server_id<>'p5'")] == [1] * 4
    assert not [p for p in plex.pushed if p[2] is False]
    # the same person taking a mark off is still followed
    jelly.movies[0]["play_count"] = 0
    assert run()["to_library"] == 1 and plex.pushed[-1] == ("movie", "p1", False)


# ── running it, and the routes ──────────────────────────────────────────────

def test_it_runs_only_when_on_and_with_two_servers(lib, monkeypatch):
    db, plex, jelly = lib
    db.set_setting(sl.SETTING, "0")
    assert sl.run(db, source_for=lambda n: jelly, primary_source=lambda: plex) == {"skipped": "off"}
    assert _q(db, "SELECT 1 FROM video_server_links") == []
    db.set_setting(sl.SETTING, "1")
    monkeypatch.setattr("core.video.sources.configured_video_servers", lambda _db=None: ["plex"])
    assert sl.run(db, source_for=lambda n: jelly, primary_source=lambda: plex) == {"skipped": "one server"}
    monkeypatch.setattr("core.video.sources.configured_video_servers", lambda _db=None: ["plex", "jellyfin"])
    asked = []
    res = sl.run(db, source_for=lambda n: (asked.append(n), jelly)[1], primary_source=lambda: plex)
    assert asked == ["jellyfin"] and res["movies"] == 4 and res["watched"]["failed"] == 0
    c = sl.counts(db)
    assert (c["enabled"], c["server"], c["other"], c["movies"], c["movies_total"], c["shows"]) == \
        (True, "plex", "jellyfin", 4, 5, 2)
    # a server that can't be reached is an error in the status, never an exception
    assert "error" in sl.run(db, source_for=lambda n: None, primary_source=lambda: plex)
    assert sl.status()["state"] == "error"


def test_the_routes(lib, monkeypatch):
    from flask import Flask
    import api.video as videoapi
    db, plex, jelly = lib
    started = []
    monkeypatch.setattr(sl, "run_async", lambda _db, **k: (started.append(1), True)[1])
    videoapi._video_db = db
    try:
        app = Flask(__name__)
        app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
        c = app.test_client()
        db.set_setting(sl.SETTING, "0")
        d = c.get("/api/video/server/links").get_json()
        assert d["success"] and d["enabled"] is False and d["other"] == "jellyfin"
        d = c.post("/api/video/server/links", json={"enabled": True}).get_json()
        assert d["enabled"] is True and d["started"] is True and started == [1]
        assert c.post("/api/video/server/links", json={"run": True}).get_json()["started"] is True
        c.post("/api/video/server/links", json={"enabled": False})
        assert db.get_setting(sl.SETTING) == "0"
        # the pick moves the library when linking is on
        db.set_setting(sl.SETTING, "1")
        sl.link_pass(db, jelly)
        d = c.post("/api/video/server", json={"server": "jellyfin"}).get_json()
        assert d["moved"]["movies"] == 4
        assert db.get_setting("video_server") == "jellyfin"
    finally:
        videoapi._video_db = None


def test_a_scan_starts_the_pass(lib, monkeypatch):
    db, plex, jelly = lib
    from core.video.scanner import VideoLibraryScanner
    seen = []
    monkeypatch.setattr(sl, "run_async", lambda _db, **k: seen.append(k) or True)
    st = VideoLibraryScanner(db).scan_sync(lambda: plex, mode="full")
    assert st["state"] == "done" and seen == [{"incremental": False, "since": None}]


# ── a switch in the middle of a read (#3176) ────────────────────────────────

def _routes(db, monkeypatch, scanner):
    from flask import Flask
    import api.video as videoapi
    from core.video import scanner as scanner_mod
    monkeypatch.setattr(scanner_mod, "_scanner", scanner)
    monkeypatch.setattr(videoapi, "_video_db", db)
    monkeypatch.setattr("core.video.sources.resolve_video_server",
                        lambda _db=None: db.get_setting("video_server") or "plex")
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client()


@pytest.mark.parametrize("linked", [True, False])
def test_a_read_that_is_running_stops_when_the_server_is_changed(lib, monkeypatch, linked):
    db, plex, jelly = lib
    from core.video.scanner import VideoLibraryScanner
    sl.link_pass(db, jelly)
    db.set_setting(sl.SETTING, "1" if linked else "0")
    monkeypatch.setattr(sl, "run_async", lambda *a, **k: True)
    scanner = VideoLibraryScanner(db)
    c = _routes(db, monkeypatch, scanner)
    assert c.post("/api/video/server", json={"server": "jellyfin"}).status_code == 200
    kept = _id(db, "shows", "js") if linked else None
    said = []

    def shows(**_k):
        yield jelly.shows[0]
        said.append(c.post("/api/video/server", json={"server": "plex"}).get_json())
        yield from jelly.shows[1:]
    jelly.iter_shows = shows
    st = scanner.scan_library_sync(lambda: jelly, "show", "TV")
    assert st["state"] == "cancelled" and "server was changed" in st["error"]
    assert said and said[0]["server"] == "plex"
    # only what was read before the switch: no title a second time after it
    names = [r["server_id"] for r in _q(db, "SELECT server_id FROM shows WHERE server_source='jellyfin'")]
    assert names == ([] if linked else ["js"])
    if linked:
        assert _q(db, "SELECT id FROM shows WHERE server_id='ps'") == [{"id": kept}]
        assert c.post("/api/video/server", json={"server": "jellyfin"}).get_json()["moved"]["skipped"] == 0


def test_a_whole_scan_overtaken_by_a_switch_leaves_no_mark_for_the_next_one(lib, monkeypatch):
    """the new server's first quick scan reads what changed since the last scan:
    a scan of the old one that still wrote that mark would hide the library"""
    db, plex, jelly = lib
    from core.video.scanner import VideoLibraryScanner
    monkeypatch.setattr(sl, "run_async", lambda *a, **k: True)
    scanner = VideoLibraryScanner(db)
    c = _routes(db, monkeypatch, scanner)
    real = plex.iter_shows

    def shows(**k):
        yield from real(**k)
        c.post("/api/video/server", json={"server": "jellyfin"})     # after the very last title
    plex.iter_shows = shows
    assert scanner.scan_sync(lambda: plex, mode="full")["state"] == "cancelled"
    assert not db.get_setting("video_last_scan_at")
    # picking the server that is in use stops nothing
    plex.iter_shows = lambda **k: (c.post("/api/video/server", json={"server": "plex"}), real(**k))[1]
    c.post("/api/video/server", json={"server": "plex"})
    assert scanner.scan_sync(lambda: plex, mode="full")["state"] == "done"


def test_a_scan_still_connecting_to_the_old_server_reads_nothing(lib, monkeypatch):
    db, plex, jelly = lib
    from core.video.scanner import VideoLibraryScanner
    scanner = VideoLibraryScanner(db)
    before = len(_q(db, "SELECT id FROM movies"))
    plex.movies.append(_movie("p6", "New", tmdb=6))
    st = scanner.scan_sync(lambda: (scanner.server_changed("jellyfin"), plex)[1], mode="full")
    assert st["state"] == "cancelled" and len(_q(db, "SELECT id FROM movies")) == before
    # one that connects to the new server goes on
    assert scanner.scan_sync(lambda: (scanner.server_changed("plex"), plex)[1], mode="full")["state"] == "done"


def test_the_old_servers_queue_goes_with_it(lib):
    db, plex, jelly = lib
    from core.video import library_scan as ls

    built = []

    class Scanner:
        def get_status(self):
            ls.server_changed()         # just as this library's turn has come
            return {"state": "idle"}

        def scan_library_sync(self, source, *_a):
            return {"state": "done" if source() else "error"}
    ls.reset()
    try:
        ls._state["show|TV"] = {"state": "queued"}
        ls._queue.append(("movie", "Old Movies"))
        ls.read_one(db, "show", "TV", scanner=Scanner(), wait_step=0,
                    build=lambda *a: built.append(a) or jelly)
        # the new server isn't searched for the old one's library
        assert built == [] and ls.status() == {} and ls._queue == []
        # a row of the same name on the new server isn't told how the old read ended
        ls._state["show|TV"] = {"state": "queued"}
        ls._set(("show", "TV"), ls._turn - 1, state="error")
        assert ls.status()["show|TV"]["state"] == "queued"
    finally:
        ls.reset()


def test_the_pick_says_what_stays_behind(lib, monkeypatch):
    db, plex, jelly = lib
    db.set_setting(sl.SETTING, "0")
    c = _routes(db, monkeypatch, None)
    d = c.post("/api/video/server", json={"server": "jellyfin"}).get_json()
    assert d["left"] == {"server": "plex", "movies": 5, "shows": 3} and "moved" not in d
    # nothing is said when it is picked again, or nothing was there
    assert "left" not in c.post("/api/video/server", json={"server": "jellyfin"}).get_json()


# ── both hear about new and deleted files (#3177) ───────────────────────────

class Told:
    def __init__(self, name, *, fails=False, has=False):
        self.server_name, self.fails, self.has, self.told = name, fails, has, []

    def refresh_sections(self, media_type="all"):
        if self.fails:
            raise RuntimeError("down")
        self.told.append(media_type)
        return {"ok": True, "sections": 1}

    def has_item(self, media_type, item):
        return self.has


@pytest.fixture()
def both(lib, monkeypatch):
    db, _plex, _jelly = lib
    from core.video import sources
    plex, jelly = Told("plex"), Told("jellyfin")
    monkeypatch.setattr(sources, "_vdb", lambda _db=None: db)
    monkeypatch.setattr(sources, "get_active_video_source", lambda **_k: plex)
    monkeypatch.setattr(sources, "source_for_server", lambda name: {"jellyfin": jelly}.get(name))
    monkeypatch.setattr(sources, "_aside", lambda job: job())
    return db, plex, jelly


def test_a_refresh_reaches_the_linked_server_too(both, monkeypatch):
    from core.video import sources
    db, plex, jelly = both
    assert sources.refresh_video_server_sections("tv") == {"ok": True, "sections": 1, "linked": "jellyfin"}
    assert plex.told == ["show"] and jelly.told == ["show"]
    # trouble on one side is that side's own
    jelly.fails = True
    assert sources.refresh_video_server_sections("movie")["ok"] is True and plex.told[-1] == "movie"
    jelly.fails, plex.fails = False, True
    said = sources.refresh_video_server_sections("movie")
    assert said["ok"] is False and said["error"] == "down" and jelly.told[-1] == "movie"
    monkeypatch.setattr(sources, "source_for_server", lambda name: None)      # can't be reached
    plex.fails = False
    assert sources.refresh_video_server_sections("movie")["ok"] is True


def test_only_the_video_server_is_told_when_nothing_is_linked(both, monkeypatch):
    from core.video import sources
    db, plex, jelly = both
    db.set_setting(sl.SETTING, "0")
    assert sources.refresh_video_server_sections("all") == {"ok": True, "sections": 1}
    db.set_setting(sl.SETTING, "1")
    monkeypatch.setattr("core.video.sources.configured_video_servers", lambda _db=None: ["plex"])
    assert sources.refresh_video_server_sections("all") == {"ok": True, "sections": 1}
    assert jelly.told == []


@pytest.mark.parametrize("has", [True, False])
def test_a_download_the_video_server_has_is_still_news_to_the_other(both, has):
    """the scan after a download is skipped once the video server has the file: the
    linked one was never asked then"""
    from core.automation.handlers.video_scan_library import _default_linked_refresh, auto_video_scan_server
    db, plex, jelly = both
    jelly.has = has
    lines = []

    class Deps:
        def update_progress(self, _id, **kw):
            lines.append(kw.get("log_line") or "")
    refreshed = []
    auto_video_scan_server(
        {"media_type": "show"}, Deps(), sleep=lambda _s: None, emit=lambda *_a: None,
        server_refresh=lambda mt=None: refreshed.append(mt) or {"ok": True},
        latest_completed=lambda _t: {"title": "Silo", "season_number": 1, "episode_number": 1},
        server_has_item=lambda _t, _i: True, linked_refresh=_default_linked_refresh)
    assert refreshed == [] and jelly.told == ([] if has else ["show"])
    assert any("Jellyfin looks for it too" in x for x in lines)


# ── connecting the second one ───────────────────────────────────────────────

@pytest.mark.parametrize("read", [True, False])
def test_a_second_connection_does_not_become_the_video_server(tmp_path, monkeypatch, read):
    """#3176: jellyfin was the only one, so nobody ever picked it. plex connected as
    well took over by itself, and the library looked empty"""
    from flask import Flask
    import api.video as videoapi
    from core.settings import config_manager
    from core.video import sources
    monkeypatch.setattr(config_manager, "get_plex_config", lambda: {})
    monkeypatch.setattr(config_manager, "get_jellyfin_config", lambda: {})
    db = VideoDatabase(database_path=str(tmp_path / "second.db"))
    monkeypatch.setattr(videoapi, "_video_db", db)
    monkeypatch.setattr(sources, "_vdb", lambda _db=None: _db or db)
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    c = app.test_client()
    c.post("/api/video/server-config", json={"jellyfin": {"base_url": "http://jf", "api_key": "k"}})
    assert sources.resolve_video_server(db) == "jellyfin" and not db.get_setting("video_server")
    if read:
        db.upsert_movie("jellyfin", _movie("j1", "Alien", tmdb=348))
        # connected on the music side, nothing is saved here
        db.set_setting("video_plex_url", "http://plex")
        db.set_setting("video_plex_token", "t")
    else:
        c.post("/api/video/server-config", json={"plex": {"base_url": "http://plex", "token": "t"}})
    assert sources.configured_video_servers(db) == ["plex", "jellyfin"]
    assert sources.resolve_video_server(db) == "jellyfin"
    # a pick still counts, and so does pointing the fields at the other server only
    c.post("/api/video/server", json={"server": "plex"})
    assert sources.resolve_video_server(db) == "plex"
    db.set_setting("video_server", "")
    c.post("/api/video/server-config", json={"jellyfin": {"base_url": "", "api_key": ""}})
    assert sources.resolve_video_server(db) == "plex"
