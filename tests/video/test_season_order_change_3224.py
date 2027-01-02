"""changing a show to another season order and back (#3224): files, library
and media server together, and nothing lost when it stops in the middle.

the show is made up: 2 seasons of 4 and 3 on TMDB, 3 of 3, 2 and 2 on its
DVDs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core.video import season_order as so
from core.video import season_order_files as sof
from core.video import season_order_run as run
from tests.video.test_library_manage import _add_file, _row, db  # noqa: F401 - fixtures

TMDB = [(1, 1), (1, 2), (1, 3), (1, 4), (2, 1), (2, 2), (2, 3)]
DVD = [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (3, 1), (3, 2)]
TO_DVD = dict(zip(TMDB, DVD, strict=True))
DAY = {t: "2011-%02d-%02d" % t for t in TMDB}
SHOW = 46298


def _group(pairs, kind=3, first=1):
    """a TMDB episode group out of {tmdb: here}"""
    seasons = {}
    for t, (s, e) in pairs.items():
        seasons.setdefault(s, []).append({"season_number": t[0], "episode_number": t[1], "order": e - 1,
                                          "air_date": DAY.get(t)})
    return {"id": "dvd", "name": "DVD cut", "type": kind, "groups": [
        {"name": "Volume %d" % s, "order": s - 1 + first, "episodes": eps} for s, eps in sorted(seasons.items())]}


class Tmdb:
    enabled = True

    def __init__(self):
        self.days, self.group = dict(DAY), _group(TO_DVD)

    def season_numbers(self, _tv):
        return sorted({s for s, _e in self.days})

    def season_episodes(self, _tv, n):
        return {"overview": "TMDB's season %d" % n, "poster_url": "/s%d.jpg" % n, "episodes": [
            {"season_number": s, "episode_number": e, "title": "Story %d.%d" % (s, e), "air_date": d}
            for (s, e), d in sorted(self.days.items()) if s == n]}

    def episode_groups(self, _tv):
        return [{"id": "dvd", "name": "DVD cut", "type": self.group["type"], "group_count": 3, "episode_count": 7}]

    def episode_group(self, _id):
        return self.group


class Server:
    """a Jellyfin that takes any order"""

    def __init__(self):
        self.order, self.log, self.marks = {"jf1": ""}, [], {"u1": {(2, 1): {"played": True, "at": 0, "last": None}}}
        self.refuse, self.asks = None, "tmdb"

    def season_order_prefs(self, sid):
        return {"now": self.order[str(sid)], "asks": self.asks}

    def set_season_order(self, sid, value):
        if self.refuse == value:
            raise RuntimeError("kept its own episode order")
        self.order[str(sid)] = value
        self.log.append(value)

    def watch_marks(self, _sid):
        return self.marks

    def put_watch_marks(self, _sid, marks):
        self.marks = marks
        return 1

    def refresh_sections(self, _what):
        self.log.append("sections")

    def refresh_show(self, sid):
        self.log.append("refresh " + sid)


@pytest.fixture()
def tmdb(monkeypatch):
    client = Tmdb()
    monkeypatch.setattr(so, "_clients", lambda db: {"tmdb": client})
    return client


@pytest.fixture()
def server(monkeypatch):
    srv = Server()
    monkeypatch.setattr(run, "_source", lambda name: srv)
    return srv


@pytest.fixture(autouse=True)
def _no_scan(monkeypatch):
    run._JOBS.clear()

    class Still:
        def get_status(self):
            return {"state": "idle"}
    monkeypatch.setattr("core.video.scanner.get_video_scanner", lambda db: Still())


def _sql(db, sql, *args):
    conn = db._get_connection()
    try:
        out = [tuple(r) for r in conn.execute(sql, args).fetchall()]
        conn.commit()
        return out
    finally:
        conn.close()


def _name(at, title=None):
    return "Season %02d/Hunter - S%02dE%02d - %s.mkv" % (at[0], *at, title or "Story %d.%d" % at)


def _tree(root, numbers, source_id="jf1"):
    """the show as a media server has it, every file under ``numbers``"""
    seasons = {}
    for t, here in numbers.items():
        seasons.setdefault(here[0], []).append({
            "server_id": "ep-%d-%d" % t, "season_number": here[0], "episode_number": here[1],
            "title": "Story %d.%d" % t, "air_date": DAY[t],
            "file": {"relative_path": str(root / _name(here, "Story %d.%d" % t)), "size_bytes": 32}})
    return {"server_id": source_id, "title": "Hunter", "year": 2011, "tmdb_id": SHOW, "seasons": [
        {"season_number": s, "episodes": eps} for s, eps in sorted(seasons.items())]}


@pytest.fixture()
def root(tmp_path):
    return tmp_path / "TV" / "Hunter (2011)"


def _show(db, root, source="jellyfin", have=TMDB):
    """the library and the disk, the usual numbers"""
    for t in have:
        p = root / _name(t)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"%d.%d" % t + b"x" * 29)
        p.with_suffix(".en.srt").write_text("%d.%d" % t)
    show_id = db.upsert_show_tree(source, _tree(root, {t: t for t in have}))
    for s in (1, 2):
        db.backfill_episodes(show_id, s, [{"episode_number": e, "title": "Story %d.%d" % (ss, e), "air_date": DAY[(ss, e)]}
                                          for ss, e in TMDB if ss == s], "TMDB's season %d" % s, "/s%d.jpg" % s)
    return show_id


def _ids(db, show_id):
    return {i: (s, e) for i, s, e in _sql(
        db, "SELECT id, season_number, episode_number FROM episodes WHERE show_id=?", show_id)}


def _disk(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def _content(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()[:3].decode() for p in root.rglob("*.mkv")}


def _go(db, show_id, order="dvd"):
    p = run.plan(db, show_id, order)
    assert p["can"], p
    res = run.start(db, show_id, order, p["digest"], background=False)
    assert res["success"], res
    assert run.state(db, show_id)["failed"] is None, run.state(db, show_id)
    return p


# ── there and back ───────────────────────────────────────────────────────────

def test_a_preview_changes_nothing(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root)
    disk, ids = _disk(root), _ids(db, show_id)
    p = run.plan(db, show_id, "dvd")
    assert p["can"] and p["files"] == 4 and p["episodes"] == 4
    assert p["order"] == {"id": "dvd", "name": "DVD cut"}
    assert ("Hunter - S01E04 - Story 1.4.mkv", "Season 02/Hunter - S02E01 - Story 1.4.mkv", "S01E04", "S02E01") in [
        (m["filename"], m["new_name"], m["from"], m["to"]) for m in p["moves"]]
    assert p["seasons"] == [{"season": 1, "name": "Volume 1", "episodes": 3, "owned": 3},
                            {"season": 2, "name": "Volume 2", "episodes": 2, "owned": 2},
                            {"season": 3, "name": "Volume 3", "episodes": 2, "owned": 2}]
    assert (_disk(root), _ids(db, show_id), server.log) == (disk, ids, [])
    assert run.state(db, show_id)["current"] is None


def test_files_numbers_and_server_follow_and_all_of_it_goes_back(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root)
    disk, ids, content = _disk(root), _ids(db, show_id), _content(root)
    eid = {n: i for i, n in ids.items()}
    _sql(db, "UPDATE episodes SET play_count=3 WHERE id=?", eid[(2, 1)])
    _sql(db, "INSERT INTO video_file_loudness (file_name, size_bytes) VALUES ('Hunter - S01E04 - Story 1.4.mkv', 32)")

    _go(db, show_id)
    assert _ids(db, show_id) == {eid[t]: here for t, here in TO_DVD.items()}        # the ids are what stays
    assert _content(root) == {_name(TO_DVD[t], "Story %d.%d" % t): "%d.%d" % t for t in TMDB}
    assert all((root / _name(TO_DVD[t], "Story %d.%d" % t)).with_suffix(".en.srt").read_text() == "%d.%d" % t
               for t in TMDB)
    assert server.order["jf1"] == "dvd" and server.log[-1] == "refresh jf1"
    assert _sql(db, "SELECT season_number, title, overview FROM seasons WHERE show_id=? ORDER BY 1", show_id) == [
        (1, "Volume 1", None), (2, "Volume 2", None), (3, "Volume 3", None)]
    for path, s, e in _sql(db, "SELECT f.relative_path, e.season_number, e.episode_number FROM media_files f "
                               "JOIN episodes e ON e.id=f.episode_id"):
        assert os.path.exists(path) and "S%02dE%02d" % (s, e) in path
    assert _sql(db, "SELECT file_name FROM video_file_loudness") == [("Hunter - S02E01 - Story 1.4.mkv",)]
    assert run.state(db, show_id)["waiting"]

    # the server scans, and has it all
    db.upsert_show_tree("jellyfin", _tree(root, TO_DVD))
    st = run.state(db, show_id)
    assert (st["current"], st["waiting"]) == ({"id": "dvd", "name": "DVD cut"}, False)
    assert server.marks == {"u1": {(2, 2): {"played": True, "at": 0, "last": None}}}
    assert _row(db, "SELECT play_count FROM episodes WHERE id=?", eid[(2, 1)]) == (3,)

    _go(db, show_id, None)
    assert (_disk(root), _ids(db, show_id), _content(root)) == (disk, ids, content)
    assert server.order["jf1"] == ""
    assert _sql(db, "SELECT season_number, overview, poster_url FROM seasons WHERE show_id=? ORDER BY 1", show_id) == [
        (1, "TMDB's season 1", "/s1.jpg"), (2, "TMDB's season 2", "/s2.jpg")]
    db.upsert_show_tree("jellyfin", _tree(root, {t: t for t in TMDB}))
    assert _sql(db, "SELECT COUNT(*) FROM show_season_orders") == [(0,)]
    assert server.marks["u1"] == {(2, 1): {"played": True, "at": 0, "last": None}}


def test_until_the_server_has_the_new_names_the_library_keeps_them(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root)
    _go(db, show_id)
    ids = _ids(db, show_id)
    assert db.upsert_show_tree("jellyfin", _tree(root, {t: t for t in TMDB})) == show_id    # an old read
    assert _ids(db, show_id) == ids and run.state(db, show_id)["waiting"]
    # both at once: it added the new ones and hasn't let go of the old
    both = _tree(root, TO_DVD)
    old = _tree(root, {t: t for t in TMDB})
    for season in old["seasons"]:
        for ep in season["episodes"]:
            if TO_DVD[(ep["season_number"], ep["episode_number"])] != (ep["season_number"], ep["episode_number"]):
                into = next(s for s in both["seasons"] if s["season_number"] == season["season_number"])
                there = next((e for e in into["episodes"] if e["episode_number"] == ep["episode_number"]), None)
                if there:
                    there["files"] = [there.pop("file"), ep["file"]]
                else:
                    into["episodes"].append(ep)
    db.upsert_show_tree("jellyfin", both)
    assert _ids(db, show_id) == ids and not run.state(db, show_id)["waiting"]
    assert len(_sql(db, "SELECT id FROM media_files")) == 7


def test_a_server_that_never_follows_is_taken_as_it_is_after_a_day(db, root, tmdb, server, monkeypatch):  # noqa: F811
    show_id = _show(db, root)
    _go(db, show_id)
    monkeypatch.setattr(run, "SERVER_HAS", run._dt.timedelta(seconds=-1))
    db.upsert_show_tree("jellyfin", _tree(root, TO_DVD | {(2, 3): (4, 1)}))
    assert not run.state(db, show_id)["waiting"] and (4, 1) in _ids(db, show_id).values()


def test_wishes_and_requests_go_along(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root, have=TMDB[:3])
    for s, e in ((1, 4), (2, 2)):
        _sql(db, "INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, episode_number, profile_id) "
                 "VALUES ('episode', ?, 'Hunter', ?, ?, 1)", SHOW, s, e)
        _sql(db, "INSERT INTO video_wish_attempts (wish_key) VALUES (?)", "episode:%d:%d:%d" % (SHOW, s, e))
    _sql(db, "INSERT INTO video_requests (kind, tmdb_id, title, requested_seasons) VALUES ('show', ?, 'Hunter', '[2]')",
         SHOW)
    _go(db, show_id)
    assert _sql(db, "SELECT season_number, episode_number FROM video_wishlist ORDER BY 1, 2") == [(2, 1), (3, 1)]
    assert _sql(db, "SELECT wish_key FROM video_wish_attempts ORDER BY 1") == [
        ("episode:%d:2:1" % SHOW,), ("episode:%d:3:1" % SHOW,)]
    assert json.loads(_row(db, "SELECT requested_seasons FROM video_requests")[0]) == [2, 3]
    assert db.episode_absolute_number(SHOW, 3, 1) == 6


# ── what stands in the way ───────────────────────────────────────────────────

def _why(db, show_id, order="dvd"):
    p = run.plan(db, show_id, order)
    assert not p["can"]
    assert not run.start(db, show_id, order, p.get("digest") or "", background=False)["success"]
    return " ".join(p["problems"] + [b["why"] for b in p["blocked"]])


def test_reasons_it_cant_be_done_now(db, root, tmdb, server, monkeypatch):  # noqa: F811
    show_id = _show(db, root)
    disk = _disk(root)
    assert "usual order already" in _why(db, show_id, None)
    server.asks = "tvdb"
    assert "TheMovieDb comes first" in _why(db, show_id)
    server.asks = "tmdb"
    _sql(db, "UPDATE shows SET hands_off=1 WHERE id=?", show_id)
    assert "padlock" in _why(db, show_id)
    _sql(db, "UPDATE shows SET hands_off=0 WHERE id=?", show_id)
    _sql(db, "INSERT INTO video_downloads (kind, title, media_id, media_source, status, search_ctx) "
             "VALUES ('show', 'Hunter', ?, 'tmdb', 'downloading', '{}')", str(SHOW))
    assert "still downloading" in _why(db, show_id)
    _sql(db, "DELETE FROM video_downloads")

    class Busy:
        def get_status(self):
            return {"state": "running"}
    with monkeypatch.context() as m:
        m.setattr("core.video.scanner.get_video_scanner", lambda db: Busy())
        assert "scan is running" in _why(db, show_id)
    (root / "Season 03").mkdir()
    (root / "Season 03" / "Hunter - S03E01 - Story 2.2.mkv").write_bytes(b"mine")
    assert "already there" in _why(db, show_id)
    os.remove(root / "Season 03" / "Hunter - S03E01 - Story 2.2.mkv")
    os.rmdir(root / "Season 03")
    os.remove(root / _name((2, 2)))
    assert "can't reach" in _why(db, show_id)
    tmdb.group = _group({t: t for t in TMDB})
    assert run.SAME in _why(db, show_id)
    assert set(_disk(root)) == set(disk) - {_name((2, 2))} and server.log == []


def test_a_double_has_to_stay_together(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root, have=TMDB[:2])
    eid = {n: i for i, n in _ids(db, show_id).items()}
    path = root / "Season 01" / "Hunter - S01E03-E04 - Two.mkv"
    for t in ((1, 3), (1, 4)):
        _add_file(db, episode_id=eid[t], path=path)
    assert "holds 2 episodes" in _why(db, show_id)          # S01E03 and S02E01
    tmdb.group = _group({**{t: t for t in TMDB}, (1, 4): (2, 4)})       # E03 and E04, a season apart
    assert "holds 2 episodes" in _why(db, show_id)
    tmdb.group = _group({**{t: TO_DVD[t] for t in TMDB}, (1, 3): (2, 1), (1, 4): (2, 2), (2, 1): (2, 3)})
    _go(db, show_id)
    assert (root / "Season 02" / "Hunter - S02E01-E02 - Two.mkv").exists()


def test_a_preview_that_isnt_true_any_more_is_not_done(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root)
    p = run.plan(db, show_id, "dvd")
    (root / "Season 01" / "Hunter - S01E04 - Story 1.4.de.srt").write_text("new")
    res = run.start(db, show_id, "dvd", p["digest"], background=False)
    assert not res["success"] and res["changed"] and server.log == []


# ── when it goes wrong ───────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["server", "files", "library"])
def test_whatever_fails_everything_is_put_back(db, root, tmdb, server, monkeypatch, where):  # noqa: F811
    show_id = _show(db, root)
    disk, ids, content = _disk(root), _ids(db, show_id), _content(root)
    p = run.plan(db, show_id, "dvd")
    if where == "server":
        server.refuse = "dvd"
    elif where == "files":
        real, seen = sof.Mover._do, []

        def once(self, step):
            seen.append(step)
            if len(seen) == 4:
                raise PermissionError("the file is open")
            return real(self, step)
        monkeypatch.setattr(sof.Mover, "_do", once)
    else:
        monkeypatch.setattr(run, "_rename_facts", lambda conn, p: conn.execute("SELECT nothing FROM nowhere"))
    assert run.start(db, show_id, "dvd", p["digest"], background=False)["success"]
    st = run.state(db, show_id)
    assert "everything is back where it was" in st["failed"] and not st["running"] and st["current"] is None
    assert (_disk(root), _ids(db, show_id), _content(root)) == (disk, ids, content)
    assert server.order["jf1"] == ""
    assert _sql(db, "SELECT COUNT(*) FROM show_season_orders") == [(0,)]


def test_a_crash_in_the_middle_is_put_back_at_the_next_start(db, root, tmdb, server, monkeypatch):  # noqa: F811
    show_id = _show(db, root)
    disk, ids, content = _disk(root), _ids(db, show_id), _content(root)
    p = run.plan(db, show_id, "dvd")
    real, seen = sof.Mover._do, []

    class Killed(BaseException):
        pass

    def die(self, step):
        real(self, step)
        seen.append(step)
        if len(seen) == 5:
            raise Killed
    with monkeypatch.context() as m, pytest.raises(Killed):
        m.setattr(sof.Mover, "_do", die)
        run.start(db, show_id, "dvd", p["digest"], background=False)
    run._JOBS.clear()       # another process
    assert _disk(root) != disk

    # its drive isn't mounted yet: nothing is given up
    away = root.parent.with_name("away")
    root.parent.rename(away)
    assert run.recover(db) == 0 and run.state(db, show_id)["cut_off"]
    assert db.upsert_show_tree("jellyfin", _tree(root, {TMDB[0]: TMDB[0]})) == show_id
    away.rename(root.parent)
    assert run.recover(db) == 1
    assert (_disk(root), _ids(db, show_id), _content(root)) == (disk, ids, content)
    assert server.order["jf1"] == "" and not run.state(db, show_id)["cut_off"]


def test_two_clicks_are_one_change(db, root, tmdb, server, monkeypatch):  # noqa: F811
    show_id = _show(db, root)
    p = run.plan(db, show_id, "dvd")
    real, second = run.Plan, []

    def and_again(*a):
        if not second:
            second.append({})
            second[0] = run.start(db, show_id, "dvd", p["digest"], background=False)
        return real(*a)
    monkeypatch.setattr(run, "Plan", and_again)
    assert run.start(db, show_id, "dvd", p["digest"], background=False)["success"]
    assert "already" in second[0]["error"]
    assert run.state(db, show_id)["current"]["id"] == "dvd" and len(server.log) == 3


def test_a_refused_one_keeps_nobody_out(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root)
    p = run.plan(db, show_id, "dvd")
    assert run.start(db, show_id, "dvd", "old", background=False)["changed"]
    assert not run.state(db, show_id)["running"]
    assert run.start(db, show_id, "dvd", p["digest"], background=False)["success"]


def test_one_that_runs_or_just_ended_is_not_put_back(db, root, tmdb, server, monkeypatch):  # noqa: F811
    show_id = _show(db, root)
    real, asked = sof.Mover._do, []

    def ask(self, step):
        real(self, step)
        asked.append(run.recover(db))
    with monkeypatch.context() as m:
        m.setattr(sof.Mover, "_do", ask)
        _go(db, show_id)
    disk = _disk(root)
    assert asked and not any(asked)
    # looked up while it ran, and by the time it's its turn the change is through
    with monkeypatch.context() as m:
        first, look = [(SHOW, {"state": "moving"}, 0)], run._moving
        m.setattr(run, "_moving", lambda *a: first.pop() and [(SHOW, {"state": "moving"}, 0)] if first else look(*a))
        assert run.recover(db) == 0
    assert _disk(root) == disk and run.state(db, show_id)["waiting"]


# ── the two servers' own settings ────────────────────────────────────────────

GROUPS = [{"id": "5acf93", "type": 3}, {"id": "77e1b0", "type": 3}, {"id": "91c0d2", "type": 2}]


def test_what_plex_is_told():
    prefs = {"now": "", "values": {"": "Library default", "tmdbAiring": "TMDB", "aired": "TVDB Aired", "dvd": "DVD"}}
    assert run.server_value("plex", prefs, "tvdb:official", GROUPS) == "aired"
    assert run.server_value("plex", prefs, "tvdb:dvd", GROUPS) == "dvd"
    for order in ("tvdb:absolute", "tvdb:alternate", "5acf93"):
        with pytest.raises(run.NotNow, match="Plex can't show this order"):
            run.server_value("plex", prefs, order, GROUPS)
    assert run.server_value("plex", {"values": {"tmdb-group-5acf93": "DVD"}}, "5acf93", GROUPS) == "tmdb-group-5acf93"
    with pytest.raises(run.NotNow, match="own TV agent"):
        run.server_value("plex", {"now": "", "values": {}}, "tvdb:dvd", GROUPS)


def test_what_jellyfin_is_told():
    tmdb, tvdb = {"asks": "tmdb"}, {"asks": "tvdb"}
    assert run.server_value("jellyfin", tmdb, "5acf93", GROUPS) == "dvd"
    assert run.server_value("jellyfin", tmdb, "91c0d2", GROUPS) == "absolute"
    with pytest.raises(run.NotNow, match="first order of each kind"):
        run.server_value("jellyfin", tmdb, "77e1b0", GROUPS)
    with pytest.raises(run.NotNow, match="one off"):
        run.server_value("jellyfin", tmdb, "5acf93", GROUPS, _group(TO_DVD, first=0))
    assert run.server_value("jellyfin", tmdb, "5acf93", GROUPS, _group(TO_DVD)) == "dvd"
    with pytest.raises(run.NotNow, match="TheTVDB plugin"):
        run.server_value("jellyfin", tmdb, "tvdb:dvd", GROUPS)
    assert run.server_value("jellyfin", tvdb, "tvdb:official", GROUPS) == ""
    with pytest.raises(run.NotNow, match="TheMovieDb comes first"):
        run.server_value("jellyfin", tvdb, "5acf93", GROUPS)
    assert run.server_value("soulsync", {}, "77e1b0", GROUPS) == ""


def test_the_list_says_up_front_what_cant_be_used(db, root, tmdb, server):  # noqa: F811
    show_id = _show(db, root)
    (only,) = run.options(db, show_id)["orders"]
    assert (only["id"], only["usable"], only["why"]) == ("dvd", True, None)
    server.asks = ""
    assert "TheMovieDb" in run.options(db, show_id)["orders"][0]["why"]


def test_without_a_media_server_nothing_waits(db, root, tmdb):  # noqa: F811
    show_id = _show(db, root, source="soulsync")
    _go(db, show_id)
    st = run.state(db, show_id)
    assert st["current"]["id"] == "dvd" and not st["waiting"]
    assert Path(root / _name((3, 2), "Story 2.3")).exists()
    _go(db, show_id, None)
    assert run.state(db, show_id)["current"] is None and Path(root / _name((2, 3))).exists()
