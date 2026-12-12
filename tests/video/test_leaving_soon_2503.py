"""#2503 (Maintainerr parity): Leaving Soon.

Rules put owned titles on a dated list, a grace period runs, then the rule's
action happens. Covers: off by default (and a rule starts off), the dry run
writing nothing, the grace clock surviving a restart, rescue by a watch, a
start, a request, Keep and the rule changing, the gates (locked, part-way,
requested and unwatched), the recycle action never deleting for good, undo
marking Keep, the Leaving Soon collection's members, the title page's date
and the leaving-soon notification's date.
"""

from __future__ import annotations

import json

import time

import pytest

from core.video import leaving_soon as ls
from database.video_database import VideoDatabase

DAY = 86400.0
NOW = 1_900_000_000.0          # a fixed clock: 2030


@pytest.fixture()
def db(tmp_path):
    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    return vdb


def _movie(db, sid, tmdb, *, watched=None, title=None):
    mid = db.upsert_movie("plex", {"server_id": sid, "title": title or f"Film {tmdb}", "tmdb_id": tmdb,
                                   "files": [{"relative_path": f"/media/movies/{sid}/{sid}.mkv",
                                              "resolution": "1080p", "size_bytes": 5 * 1024 ** 3}]})
    conn = db._get_connection()
    try:
        conn.execute("UPDATE movies SET has_file = 1, last_viewed_at = ?, play_count = ? WHERE id = ?",
                     (watched, 1 if watched else 0, mid))
        conn.commit()
    finally:
        conn.close()
    return mid


def _set(db, sql, args=()):
    conn = db._get_connection()
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


UNWATCHED = {"match": "all", "rules": [{"field": "last_watched", "op": "never"}]}


def _rule(db, *, action="recycle", grace=14, enabled=True, definition=None):
    return ls.save_rule(db, {"name": "Never watched", "kind": "movie", "definition": definition or UNWATCHED,
                             "grace_days": grace, "action": action, "enabled": enabled})


def _status(db):
    conn = db._get_connection()
    try:
        return {r["title"]: (r["status"], r["reason"]) for r in conn.execute(
            "SELECT title, status, reason FROM video_leaving_soon").fetchall()}
    finally:
        conn.close()


@pytest.fixture()
def acted(monkeypatch):
    """the action, stubbed: what was acted on"""
    seen = []

    def act(db, row):
        seen.append(row["title"])
        return {"success": True, "action": row["action"], "trash_entries": []}
    return seen, act


# ── off by default, and the dry run ─────────────────────────────────────────

def test_off_by_default_and_a_rule_starts_off(db, acted):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    rule = ls.save_rule(db, {"name": "x", "kind": "movie", "definition": UNWATCHED})
    assert rule["enabled"] is False and ls.is_enabled(db) is False
    # a rule that's on still does nothing while Leaving Soon itself is off
    _rule(db, enabled=True)
    assert ls.run(db, now=NOW, act=act, sync=lambda db: None) == {"added": 0, "rescued": 0, "done": 0, "failed": 0}
    assert _status(db) == {}


def test_the_dry_run_writes_nothing(db):
    _movie(db, "a", 1, title="Alpha")
    _movie(db, "b", 2, title="Bravo", watched="2029-01-01 10:00:00")
    rule = _rule(db, enabled=False)
    out = ls.preview(db, rule=rule, now=NOW)
    assert [(n["title"], n["leaves_at"]) for n in out["new"]] == [("Alpha", NOW + 14 * DAY)]
    assert _status(db) == {} and ls.is_enabled(db) is False


# ── the grace clock ──────────────────────────────────────────────────────────

def test_the_grace_clock_survives_a_restart(db, tmp_path, acted):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    _rule(db, grace=14)
    ls.set_enabled(db, True)
    assert ls.run(db, now=NOW, act=act, sync=lambda db: None)["added"] == 1
    # a restart: a new process, the same database
    import database.video_database as vdbmod
    vdbmod._initialized_paths.discard(str((tmp_path / "video_library.db").resolve()))
    again = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    out = ls.run(again, now=NOW + 13 * DAY, act=act, sync=lambda db: None)
    assert out["done"] == 0 and seen == [] and _status(again)["Alpha"][0] == "pending"
    out = ls.run(again, now=NOW + 14 * DAY + 1, act=act, sync=lambda db: None)
    assert out["done"] == 1 and seen == ["Alpha"] and _status(again)["Alpha"][0] == "done"
    # done stays done: it isn't picked again by the same rule
    assert ls.run(again, now=NOW + 15 * DAY, act=act, sync=lambda db: None)["added"] == 0


# ── rescue ───────────────────────────────────────────────────────────────────

def _scheduled(db, act):
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, act=act, sync=lambda db: None)


def test_a_watch_rescues_it(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    watched = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW + 2 * DAY))
    _set(db, "UPDATE movies SET last_viewed_at = ?, play_count = 1 WHERE id = ?", (watched, mid))
    ls.run(db, now=NOW + 3 * DAY, act=act, sync=lambda db: None)
    status, reason = _status(db)["Alpha"]
    assert status == "rescued" and reason.startswith("watched on")
    ls.run(db, now=NOW + 20 * DAY, act=act, sync=lambda db: None)
    assert seen == []


def test_starting_it_rescues_it(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    _set(db, "UPDATE movies SET view_offset_ms = 60000 WHERE id = ?", (mid,))
    ls.run(db, now=NOW + DAY, act=act, sync=lambda db: None)
    assert _status(db)["Alpha"] == ("rescued", "someone started it")


def test_a_request_rescues_it(db, acted):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    asked = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(NOW + DAY))
    _set(db, "INSERT INTO video_requests (profile_id, requester_name, kind, tmdb_id, title, status, created_at) "
             "VALUES (2, 'Sam', 'movie', 1, 'Alpha', 'pending', ?)", (asked,))
    ls.run(db, now=NOW + 2 * DAY, act=act, sync=lambda db: None)
    assert _status(db)["Alpha"] == ("rescued", "requested by Sam")


def test_keep_excludes_it_for_good(db, acted):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    ls.keep(db, "movie", 1)
    assert _status(db)["Alpha"] == ("rescued", "marked Keep")
    # long after the cooldown, it's still never picked
    assert ls.run(db, now=NOW + 400 * DAY, act=act, sync=lambda db: None)["added"] == 0
    assert seen == []


def test_switching_the_rule_off_takes_its_titles_off(db, acted):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    rule = ls.list_rules(db)[0]
    ls.save_rule(db, {**rule, "enabled": False}, rule["id"])
    ls.run(db, now=NOW + 20 * DAY, act=act, sync=lambda db: None)
    assert _status(db)["Alpha"] == ("rescued", "its rule was switched off") and seen == []


def test_no_longer_matching_takes_it_off(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _rule(db, definition={"match": "all", "rules": [{"field": "year", "op": "lte", "value": 2000}]})
    ls.set_enabled(db, True)
    _set(db, "UPDATE movies SET year = 1990 WHERE id = ?", (mid,))
    ls.run(db, now=NOW, act=act, sync=lambda db: None)
    _set(db, "UPDATE movies SET year = 2020 WHERE id = ?", (mid,))
    ls.run(db, now=NOW + DAY, act=act, sync=lambda db: None)
    assert _status(db)["Alpha"] == ("rescued", "no longer matches the rule")


# ── the gates ────────────────────────────────────────────────────────────────

def test_locked_partway_and_requested_titles_are_never_picked(db, acted):
    seen, act = acted
    locked = _movie(db, "a", 1, title="Locked")
    partway = _movie(db, "b", 2, title="Partway")
    _movie(db, "c", 3, title="Requested")
    _movie(db, "d", 4, title="Plain")
    _set(db, "UPDATE movies SET hands_off = 1 WHERE id = ?", (locked,))
    _set(db, "UPDATE movies SET view_offset_ms = 5000 WHERE id = ?", (partway,))
    _set(db, "INSERT INTO video_requests (profile_id, kind, tmdb_id, title, status) "
             "VALUES (2, 'movie', 3, 'Requested', 'approved')")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, act=act, sync=lambda db: None)
    assert set(_status(db)) == {"Plain"}


# ── the actions ──────────────────────────────────────────────────────────────

def test_recycle_never_deletes_for_good(db, monkeypatch):
    from core.video import delete_title, organization
    mid = _movie(db, "a", 1, title="Alpha")
    called = []
    monkeypatch.setattr(delete_title, "run", lambda *a, **k: called.append(1) or {"success": True})
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_deletes": False})
    res = ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 1})
    assert res["success"] is False and "recycle bin is off" in res["error"] and called == []
    # the bin on, but the folder has nowhere to be recycled to
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_deletes": True})
    monkeypatch.setattr(delete_title, "plan", lambda db, k, i, **kw: {
        "title": "Alpha", "tmdb_id": 1, "blocked": None,
        "folders": [{"path": "/nowhere/Alpha"}], "loose_files": []})
    import core.video.recycle as recycle
    monkeypatch.setattr(recycle, "trash_dir_for", lambda p, s, d: None)
    res = ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 1})
    assert res["success"] is False and "no recycle bin" in res["error"] and called == []


def test_a_failed_action_says_why_and_the_title_stays(db):
    _movie(db, "a", 1, title="Alpha")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, act=lambda db, row: {"success": False, "error": "the recycle bin is off"},
           sync=lambda db: None)
    ls.run(db, now=NOW + 15 * DAY, act=lambda db, row: {"success": False, "error": "the recycle bin is off"},
           sync=lambda db: None)
    assert _status(db)["Alpha"] == ("failed", "the recycle bin is off")


def test_unmonitor_and_undo(db):
    mid = _movie(db, "a", 1, title="Alpha")
    _rule(db, action="unmonitor")
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, sync=lambda db: None)
    ls.run(db, now=NOW + 15 * DAY, sync=lambda db: None)
    conn = db._get_connection()
    try:
        assert conn.execute("SELECT monitored FROM movies WHERE id=?", (mid,)).fetchone()[0] == 0
        row_id = conn.execute("SELECT id FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()
    res = ls.undo(db, row_id)
    assert res["success"] and "Keep" in res["message"]
    conn = db._get_connection()
    try:
        assert conn.execute("SELECT monitored FROM movies WHERE id=?", (mid,)).fetchone()[0] == 1
        assert conn.execute("SELECT 1 FROM video_shelf_life_keep WHERE kind='movie' AND tmdb_id=1").fetchone()
    finally:
        conn.close()
    assert _status(db)["Alpha"][0] == "undone"


def test_undo_puts_the_recycled_folder_back(db, tmp_path, monkeypatch):
    from core.video import organization, recycle
    trash = tmp_path / ".soulsync_recycle"
    trash.mkdir()
    entry = trash / "20300101_000000_Alpha"
    entry.mkdir()
    original = tmp_path / "movies" / "Alpha"
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_deletes": True})
    restored = []
    monkeypatch.setattr(recycle, "restore_entry",
                        lambda d, n, s, db: restored.append((d, n)) or {"success": True, "restored_to": str(original)})
    _movie(db, "a", 1, title="Alpha")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, sync=lambda db: None)
    ls.run(db, now=NOW + 15 * DAY, sync=lambda db: None,
           act=lambda db, row: {"success": True, "trash_entries": [str(entry)]})
    conn = db._get_connection()
    try:
        row_id = conn.execute("SELECT id FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()
    assert ls.undo(db, row_id)["success"]
    assert restored == [(str(trash), entry.name)]


# ── what the pages and the server read ───────────────────────────────────────

def test_the_title_page_and_the_collection_read_the_list(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _movie(db, "b", 2, title="Bravo", watched="2029-01-01 10:00:00")
    _scheduled(db, act)
    info = ls.for_title(db, "movie", mid)
    assert info and info["leaves_at"] == NOW + 14 * DAY and info["action"] == "recycle"
    from core.video.collections.resolver import resolve_collection
    res = resolve_collection(db, {"kind": "leaving", "media_type": "movie", "definition": {}})
    assert res.ok and [m["title"] for m in res.owned] == ["Alpha"]


def test_switching_it_on_makes_the_collections(db):
    ls.set_enabled(db, True)
    defs = [d for d in db.list_collection_definitions() if d["kind"] == "leaving"]
    assert sorted(d["media_type"] for d in defs) == ["movie", "show"]
    ls.set_enabled(db, False)
    assert not any(d["enabled"] for d in db.list_collection_definitions() if d["kind"] == "leaving")


# ── rules ────────────────────────────────────────────────────────────────────

def test_a_bad_rule_says_why():
    with pytest.raises(ValueError, match="name"):
        ls.normalize_rule({"kind": "movie", "definition": UNWATCHED})
    with pytest.raises(ValueError, match="grace"):
        ls.normalize_rule({"name": "x", "kind": "movie", "definition": UNWATCHED, "grace_days": 0})
    with pytest.raises(ValueError, match="condition"):
        ls.normalize_rule({"name": "x", "kind": "movie",
                           "definition": {"rules": [{"field": "last_watched", "op": "bogus"}]}})


def test_the_cleanup_fields_compile(db):
    _movie(db, "big", 1, title="Big")
    lib = next(x["id"] for x in __import__("core.video.libraries", fromlist=["x"]).list_libraries(db, "movie")
               if x["builtin"] == "main")
    for rules in ([{"field": "size_gb", "op": "gte", "value": 4}],
                  [{"field": "last_watched", "op": "not_in_last_days", "value": 90}],
                  [{"field": "added", "op": "older_than_days", "value": 0}],
                  [{"field": "library", "op": "not_in", "value": [lib]}],
                  [{"field": "requested", "op": "is", "value": False}],
                  [{"field": "watched", "op": "is", "value": False}]):
        out = ls.preview(db, rule={"name": "x", "kind": "movie", "definition": {"rules": rules}}, now=NOW)
        assert [n["title"] for n in out["new"]] == ["Big"], rules
    out = ls.preview(db, rule={"name": "x", "kind": "movie",
                               "definition": {"rules": [{"field": "size_gb", "op": "gte", "value": 6}]}}, now=NOW)
    assert out["new"] == []


@pytest.fixture(autouse=True)
def _nobody_playing(monkeypatch):
    # nothing is playing on the media server unless a test says so
    monkeypatch.setattr(ls, "_playing", lambda db: set())


# ── review: one library's version, one pass at a time, who asked ─────────────

def test_a_rule_on_one_library_leaves_the_other_version(db, monkeypatch, tmp_path):
    import core.video.libraries as libs
    from core.video import delete_title, file_ops, organization
    db.set_setting("movies_path", "/media/movies")
    db.set_setting("movies_4k_enabled", "1")
    db.set_setting("movies_4k_path", "/media/movies-4k")
    mid = db.upsert_movie("plex", {"server_id": "z", "title": "Zoo", "tmdb_id": 7, "files": [
        {"relative_path": "/media/movies/Zoo/Zoo.1080p.mkv", "resolution": "1080p", "size_bytes": 5},
        {"relative_path": "/media/movies-4k/Zoo/Zoo.2160p.mkv", "resolution": "2160p", "size_bytes": 50}]})
    _set(db, "UPDATE movies SET has_file = 1 WHERE id = ?", (mid,))
    libs.attribute_files(db)
    main = next(x["id"] for x in libs.list_libraries(db, "movie") if x["builtin"] == "main")
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_deletes": True})
    gone = []
    monkeypatch.setattr(file_ops, "delete_to_recycle", lambda db, fid, **k: gone.append(fid) or {
        "success": True, "trash_path": f"/bin/{fid}"})
    monkeypatch.setattr(delete_title, "run", lambda *a, **k: pytest.fail("the whole title must not go"))
    rule = {"definition": {"match": "all", "rules": [{"field": "library", "op": "in", "value": [main]}]}}
    res = ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 7, "_rule": rule})
    files = {r["file_id"]: r["relative_path"] for r in db.library_title_files("movie", mid)}
    assert res["success"] and [files[f] for f in gone] == ["/media/movies/Zoo/Zoo.1080p.mkv"]
    assert res["trash_entries"] == [f"/bin/{gone[0]}"]


def test_two_passes_at_once_act_once(db):
    import threading
    _movie(db, "a", 1, title="Alpha")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, sync=lambda db: None)
    started, release, acted = threading.Event(), threading.Event(), []

    def slow_act(db, row):
        acted.append(row["id"])
        started.set()
        release.wait(5)
        return {"success": True, "trash_entries": ["/bin/a"]}
    t = threading.Thread(target=lambda: ls.run(db, now=NOW + 15 * DAY, act=slow_act, sync=lambda db: None))
    t.start()
    started.wait(5)
    second = ls.run(db, now=NOW + 15 * DAY, act=slow_act, sync=lambda db: None)
    release.set()
    t.join(5)
    assert second.get("busy") is True and len(acted) == 1


def test_a_row_is_claimed_once(db, acted):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    conn = db._get_connection()
    try:
        rid = conn.execute("SELECT id FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()
    assert ls._claim(db, rid, NOW) is True and ls._claim(db, rid, NOW) is False


def test_the_request_gate_reads_the_requesters_own_watching(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha", watched="2029-06-01 10:00:00")   # the owner watched it
    # approved and arrived (an open one is never picked at all)
    _set(db, "INSERT INTO video_requests (profile_id, requester_name, kind, tmdb_id, title, status, created_at, "
             "available_at) VALUES (2, 'Sam', 'movie', 1, 'Alpha', 'approved', '2029-01-01 10:00:00', "
             "'2029-01-02 10:00:00')")
    rule = {"name": "x", "kind": "movie", "definition": {"rules": [{"field": "year", "op": "lte", "value": 3000}]}}
    _set(db, "UPDATE movies SET year = 2000 WHERE id = ?", (mid,))
    # someone else watching it doesn't count: Sam hasn't
    assert ls.preview(db, rule=rule, now=NOW)["new"] == []
    _set(db, "INSERT INTO video_watch_state (profile_id, kind, item_id, play_count, last_viewed_at) "
             "VALUES (2, 'movie', ?, 1, '2029-02-01 10:00:00')", (mid,))
    assert [n["title"] for n in ls.preview(db, rule=rule, now=NOW)["new"]] == ["Alpha"]


def test_someone_watching_right_now_keeps_it(db, acted, monkeypatch):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    monkeypatch.setattr(ls, "_playing", lambda db: {("movie", mid)})
    ls.run(db, now=NOW + 15 * DAY, act=act, sync=lambda db: None)
    assert _status(db)["Alpha"] == ("rescued", "someone is watching it right now") and seen == []


def test_a_server_that_cant_be_asked_makes_it_wait(db, acted, monkeypatch):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    monkeypatch.setattr(ls, "_playing", lambda db: None)
    ls.run(db, now=NOW + 15 * DAY, act=act, sync=lambda db: None)
    assert _status(db)["Alpha"][0] == "pending" and seen == []


def test_a_new_grace_period_moves_the_dates(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    rule = ls.list_rules(db)[0]
    ls.save_rule(db, {**rule, "grace_days": 30}, rule["id"])
    assert ls.for_title(db, "movie", mid)["leaves_at"] == NOW + 30 * DAY


def test_undo_puts_back_the_wishes_and_says_when_nothing_could(db, monkeypatch, tmp_path):
    from core.video import recycle
    _movie(db, "a", 1, title="Alpha")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, sync=lambda db: None)
    wish = {"profile_id": 3, "kind": "movie", "tmdb_id": 1, "title": "Alpha", "status": "wanted"}
    ls.run(db, now=NOW + 15 * DAY, sync=lambda db: None, act=lambda db, row: {
        "success": True, "trash_entries": [str(tmp_path / ".bin" / "x_Alpha")],
        "restore": {"video_wishlist": [wish]}})
    conn = db._get_connection()
    try:
        rid = conn.execute("SELECT id FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()
    monkeypatch.setattr(recycle, "restore_entry", lambda d, n, s, db: {"success": False, "error": "No such bin entry."})
    res = ls.undo(db, rid)
    assert res["success"] is False and "keeps things" in res["error"]
    monkeypatch.setattr(recycle, "restore_entry", lambda d, n, s, db: {"success": True})
    assert ls.undo(db, rid)["success"]
    # the wish waits for the title to be owned again (here it still is), then goes back
    assert ls._apply_held(db) == 1
    conn = db._get_connection()
    try:
        assert conn.execute("SELECT 1 FROM video_wishlist WHERE tmdb_id = 1 AND profile_id = 3").fetchone()
    finally:
        conn.close()


def test_a_removal_that_stopped_part_way_can_be_undone(db, monkeypatch, tmp_path):
    from core.video import recycle
    _movie(db, "a", 1, title="Alpha")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, sync=lambda db: None)
    ls.run(db, now=NOW + 15 * DAY, sync=lambda db: None, act=lambda db, row: {
        "success": False, "error": "only some of its files went", "trash_entries": ["/bin/1"]})
    conn = db._get_connection()
    try:
        rid = conn.execute("SELECT id FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()
    monkeypatch.setattr(recycle, "restore_entry", lambda d, n, s, db: {"success": True})
    assert ls.undo(db, rid)["success"] and _status(db)["Alpha"][0] == "undone"


def test_switching_off_takes_our_collection_off_the_server(db, monkeypatch):
    import core.video.collections.sync as csync
    ls.set_enabled(db, True)
    did = int(db.get_setting("leaving_soon_collection_movie"))
    assert next(d for d in db.list_collection_definitions() if d["id"] == did)["name"] == "Leaving Soon (SoulSync)"
    db.record_collection_sync(did, server_source="plex", server_id="99", members_sig="x", member_count=0)
    deleted = []

    class Src:
        server_name = "plex"

        def delete_collection(self, sid):
            deleted.append(sid)
            return {"ok": True}
    monkeypatch.setattr(csync, "get_collection_source", lambda: Src())
    ls.set_enabled(db, False)
    assert deleted == ["99"] and db.get_collection_sync(did) is None


# ── review 3: a library's wishes go with its files; undo waits for the files ─

def _zoo(db, monkeypatch, *, reowned=True):
    """Zoo in 1080p (main library) and 4K, a wish hunting each, a rule on the
    main library, and the recycle bin stubbed"""
    import core.video.libraries as libs
    from core.video import file_history, file_ops, organization, recycle
    db.set_setting("movies_path", "/media/movies")
    db.set_setting("movies_4k_enabled", "1")
    db.set_setting("movies_4k_path", "/media/movies-4k")
    mid = db.upsert_movie("plex", {"server_id": "z", "title": "Zoo", "tmdb_id": 7, "files": [
        {"relative_path": "/media/movies/Zoo/Zoo.1080p.mkv", "resolution": "1080p", "size_bytes": 5},
        {"relative_path": "/media/movies-4k/Zoo/Zoo.2160p.mkv", "resolution": "2160p", "size_bytes": 50}]})
    _set(db, "UPDATE movies SET has_file = 1 WHERE id = ?", (mid,))
    libs.attribute_files(db)
    all_libs = libs.list_libraries(db, "movie")
    main = next(x["id"] for x in all_libs if x["builtin"] == "main")
    other = next(x["id"] for x in all_libs if x["id"] != main)
    _set(db, "INSERT INTO video_wishlist (profile_id, kind, tmdb_id, title, status, filed_library_id) "
             "VALUES (1, 'movie', 7, 'Zoo', 'downloaded', ?)", (main,))
    _set(db, "INSERT INTO video_wishlist (profile_id, kind, tmdb_id, title, status, video_library_id) "
             "VALUES (1, 'movie', 7, 'Zoo', 'downloaded', ?)", (other,))
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_deletes": True})
    monkeypatch.setattr(file_ops, "delete_to_recycle", lambda db, fid, **k: {
        "success": True, "trash_path": f"/bin/{fid}"})
    monkeypatch.setattr(recycle, "restore_entry", lambda d, n, s, db: {"success": True})
    monkeypatch.setattr(file_history, "_restore_row", lambda db, snap: reowned)
    rule = {"definition": {"match": "all", "rules": [{"field": "library", "op": "in", "value": [main]}]}}
    return mid, main, other, rule


def _wishes(db):
    conn = db._get_connection()
    try:
        return sorted(((r["filed_library_id"], r["video_library_id"]) for r in conn.execute(
            "SELECT filed_library_id, video_library_id FROM video_wishlist WHERE tmdb_id = 7").fetchall()),
            key=repr)
    finally:
        conn.close()


def _left(db, mid, res):
    _set(db, "INSERT INTO video_leaving_soon (rule_id, kind, item_id, tmdb_id, title, scheduled_at, leaves_at, "
             "action, status, result) VALUES (1, 'movie', ?, 7, 'Zoo', 0, 0, 'recycle', 'done', ?)",
         (mid, json.dumps(res)))
    conn = db._get_connection()
    try:
        return conn.execute("SELECT MAX(id) FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()


def test_the_library_that_lost_its_file_loses_its_wish_and_undo_brings_both(db, monkeypatch):
    mid, main, other, rule = _zoo(db, monkeypatch)
    before = _wishes(db)
    res = ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 7, "_rule": rule})
    # the 4K copy's wish stays; the main one would grab the 1080p straight back
    assert res["success"] and _wishes(db) == [(None, other)]
    assert ls.undo(db, _left(db, mid, res))["success"]
    assert _wishes(db) == before


def test_undo_holds_the_wishes_until_the_files_are_read_in(db, monkeypatch):
    mid, main, other, rule = _zoo(db, monkeypatch, reowned=False)
    before = _wishes(db)
    res = ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 7, "_rule": rule})
    _set(db, "UPDATE movies SET has_file = 0 WHERE id = ?", (mid,))
    got = ls.undo(db, _left(db, mid, res))
    assert got["success"] and "next scan" in got["message"]
    assert _wishes(db) == [(None, other)]          # held: the library doesn't know it yet
    ls._apply_held(db)
    assert _wishes(db) == [(None, other)]
    _set(db, "UPDATE movies SET has_file = 1 WHERE id = ?", (mid,))   # the scan read it in
    assert ls._apply_held(db) == 1 and _wishes(db) == before
    assert ls._apply_held(db) == 0


def test_a_match_any_rule_takes_only_its_librarys_version(db, monkeypatch):
    from core.video import delete_title
    mid, main, other, rule = _zoo(db, monkeypatch)
    monkeypatch.setattr(delete_title, "run", lambda *a, **k: pytest.fail("the whole title must not go"))
    rule = {"definition": {"match": "any", "rules": [{"field": "library", "op": "in", "value": [main]},
                                                     {"field": "year", "op": "lte", "value": 1900}]}}
    res = ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 7, "_rule": rule})
    assert res["action"] == "recycled_files" and res["files_recycled"] == 1


def test_a_shorter_grace_never_brings_a_date_in_too_close(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)                            # leaves NOW + 14 days
    rule = ls.list_rules(db)[0]
    ls.save_rule(db, {**rule, "grace_days": 1}, rule["id"], now=NOW + 10 * DAY)
    assert ls.for_title(db, "movie", mid)["leaves_at"] == NOW + 13 * DAY      # 3 days' notice, not 1 day ago
    ls.save_rule(db, {**rule, "grace_days": 12}, rule["id"], now=NOW)
    assert ls.for_title(db, "movie", mid)["leaves_at"] == NOW + 12 * DAY      # still in the future: fine


def test_what_a_failed_removal_did_is_kept_for_undo(db):
    _movie(db, "a", 1, title="Alpha")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, sync=lambda db: None)

    def dies(db, row):
        row["_progress"]({"trash_entries": ["/bin/1"], "restore": {}})
        raise RuntimeError("the drive went away")
    ls.run(db, now=NOW + 15 * DAY, act=dies, sync=lambda db: None)
    conn = db._get_connection()
    try:
        r = conn.execute("SELECT status, result FROM video_leaving_soon").fetchone()
    finally:
        conn.close()
    assert r["status"] == "failed" and json.loads(r["result"])["trash_entries"] == ["/bin/1"]


def test_whos_watching_is_asked_before_each_title(db, monkeypatch):
    _movie(db, "a", 1, title="Alpha")
    mid_b = _movie(db, "b", 2, title="Beta")
    _rule(db)
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, sync=lambda db: None)
    asked = []

    def playing(db):
        asked.append(1)
        # Beta starts playing while Alpha is being removed
        return {("movie", mid_b)} if len(asked) > 1 else set()
    monkeypatch.setattr(ls, "_playing", playing)
    ls.run(db, now=NOW + 15 * DAY, act=lambda db, row: {"success": True, "trash_entries": []},
           sync=lambda db: None)
    assert len(asked) == 2 and _status(db)["Beta"][0] == "rescued" and _status(db)["Alpha"][0] == "done"


# ── review 4 ─────────────────────────────────────────────────────────────────

def test_an_id_handed_to_another_title_is_never_acted_on(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    # Alpha left and its row id went to another film
    _set(db, "UPDATE movies SET tmdb_id = 99, title = 'Other' WHERE id = ?", (mid,))
    ls.run(db, now=NOW + 15 * DAY, act=act, sync=lambda db: None)
    assert seen == [] and _status(db)["Alpha"] == ("rescued", "no longer the same title")


def test_a_file_in_no_library_is_never_taken_by_a_library_rule(db, monkeypatch):
    import core.video.libraries as libs
    from core.video import delete_title, file_ops, organization
    db.set_setting("movies_path", "/media/movies")
    mid = db.upsert_movie("plex", {"server_id": "z", "title": "Zoo", "tmdb_id": 7, "files": [
        {"relative_path": "/media/movies/Zoo/Zoo.1080p.mkv", "resolution": "1080p", "size_bytes": 5},
        {"relative_path": "/elsewhere/Zoo/Zoo.2160p.mkv", "resolution": "2160p", "size_bytes": 50}]})
    _set(db, "UPDATE movies SET has_file = 1 WHERE id = ?", (mid,))
    # never attributed: the action reads where its files sit first
    main = next(x["id"] for x in libs.list_libraries(db, "movie") if x["builtin"] == "main")
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_deletes": True})
    gone = []
    monkeypatch.setattr(file_ops, "delete_to_recycle", lambda db, fid, **k: gone.append(fid) or {
        "success": True, "trash_path": f"/bin/{fid}"})
    monkeypatch.setattr(delete_title, "run", lambda *a, **k: pytest.fail("the whole title must not go"))
    rule = {"definition": {"match": "all", "rules": [{"field": "library", "op": "in", "value": [main]}]}}
    res = ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 7, "_rule": rule})
    files = {r["file_id"]: r["relative_path"] for r in db.library_title_files("movie", mid)}
    assert res["success"] and [files[f] for f in gone] == ["/media/movies/Zoo/Zoo.1080p.mkv"]


def test_a_rule_turned_destructive_starts_a_fresh_grace(db, acted):
    seen, act = acted
    mid = _movie(db, "a", 1, title="Alpha")
    _rule(db, action="unmonitor")
    ls.set_enabled(db, True)
    ls.run(db, now=NOW, act=act, sync=lambda db: None)
    rule = ls.list_rules(db)[0]
    ls.save_rule(db, {**rule, "action": "recycle"}, rule["id"], now=NOW + 10 * DAY)
    got = ls.for_title(db, "movie", mid)
    assert got["leaves_at"] == NOW + 24 * DAY and got["action"] == "recycle"


def test_stop_following_a_show_mutes_it_for_everyone_and_undo_puts_it_back(db):
    sid = db.upsert_show_tree("plex", {"server_id": "s", "title": "Show", "tmdb_id": 55, "seasons": []})
    db.backfill_episodes(sid, 1, [{"episode_number": i} for i in (1, 2)])
    _set(db, "INSERT INTO video_watchlist (profile_id, kind, tmdb_id, title, state) VALUES (2, 'show', 55, 'Show', 'follow')")
    res = ls.act_on(db, {"kind": "show", "item_id": sid, "action": "unmonitor", "tmdb_id": 55})
    conn = db._get_connection()
    try:
        states = {r[0]: r[1] for r in conn.execute(
            "SELECT profile_id, state FROM video_watchlist WHERE tmdb_id = 55").fetchall()}
        hunted = conn.execute("SELECT COUNT(*) FROM episodes WHERE show_id = ? AND monitored = 1", (sid,)).fetchone()[0]
    finally:
        conn.close()
    assert res["success"] and states == {1: "mute", 2: "mute"} and hunted == 0
    _set(db, "INSERT INTO video_leaving_soon (rule_id, kind, item_id, tmdb_id, title, scheduled_at, leaves_at, "
             "action, status, result) VALUES (1, 'show', ?, 55, 'Show', 0, 0, 'unmonitor', 'done', ?)",
         (sid, json.dumps(res)))
    conn = db._get_connection()
    try:
        rid = conn.execute("SELECT MAX(id) FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()
    assert ls.undo(db, rid)["success"]
    conn = db._get_connection()
    try:
        states = {r[0]: r[1] for r in conn.execute(
            "SELECT profile_id, state FROM video_watchlist WHERE tmdb_id = 55").fetchall()}
        hunted = conn.execute("SELECT COUNT(*) FROM episodes WHERE show_id = ? AND monitored = 1", (sid,)).fetchone()[0]
    finally:
        conn.close()
    assert states == {2: "follow"} and hunted == 2


def test_a_failed_removal_that_cleared_wishes_can_be_undone(db):
    _movie(db, "a", 1, title="Alpha")
    wish = {"profile_id": 3, "kind": "movie", "tmdb_id": 1, "title": "Alpha", "status": "wanted"}
    _set(db, "INSERT INTO video_leaving_soon (rule_id, kind, item_id, tmdb_id, title, scheduled_at, leaves_at, "
             "action, status, result) VALUES (1, 'movie', 1, 1, 'Alpha', 0, 0, 'recycle', 'failed', ?)",
         (json.dumps({"trash_entries": [], "restore": {"video_wishlist": [wish]}}),))
    conn = db._get_connection()
    try:
        rid = conn.execute("SELECT MAX(id) FROM video_leaving_soon").fetchone()[0]
    finally:
        conn.close()
    assert ls.undo(db, rid)["success"]
    conn = db._get_connection()
    try:
        assert conn.execute("SELECT 1 FROM video_wishlist WHERE tmdb_id = 1 AND profile_id = 3").fetchone()
    finally:
        conn.close()


def test_a_request_is_never_declined_by_a_schedule(db, monkeypatch):
    from core.video import delete_title, organization, recycle
    mid = _movie(db, "a", 1, title="Alpha")
    monkeypatch.setattr(organization, "load", lambda db: {"recycle_deletes": True})
    monkeypatch.setattr(recycle, "trash_dir_for", lambda p, s, db: "/bin")
    monkeypatch.setattr(delete_title, "plan", lambda db, kind, item_id, **k: {
        "title": "Alpha", "tmdb_id": 1, "folders": [], "loose_files": []})
    seen = {}
    monkeypatch.setattr(delete_title, "run", lambda *a, **k: seen.update(k) or {"success": True})
    ls.act_on(db, {"kind": "movie", "item_id": mid, "action": "recycle", "tmdb_id": 1})
    assert seen.get("deny_requests") is False


def test_an_open_approved_request_is_never_picked_and_rescues(db, acted):
    seen, act = acted
    _movie(db, "a", 1, title="Alpha")
    _scheduled(db, act)
    # approved, not marked arrived: the requests side would file the wish again
    _set(db, "INSERT INTO video_requests (profile_id, requester_name, kind, tmdb_id, title, status, created_at) "
             "VALUES (2, 'Sam', 'movie', 1, 'Alpha', 'approved', '2000-01-01 00:00:00')")
    # and a title with one is never picked in the first place
    _movie(db, "b", 2, title="Beta")
    rule = {"name": "x", "kind": "movie", "definition": UNWATCHED}
    assert [n["title"] for n in ls.preview(db, rule=rule, now=NOW)["new"]] == ["Beta"]
    _set(db, "INSERT INTO video_requests (profile_id, requester_name, kind, tmdb_id, title, status, created_at) "
             "VALUES (2, 'Sam', 'movie', 2, 'Beta', 'approved', '2000-01-01 00:00:00')")
    assert ls.preview(db, rule=rule, now=NOW)["new"] == []
    ls.run(db, now=NOW + 15 * DAY, act=act, sync=lambda db: None)
    assert seen == [] and _status(db)["Alpha"] == ("rescued", "someone's request for it is still open")


def test_held_wishes_come_back_while_leaving_soon_is_off(db):
    mid = _movie(db, "a", 1, title="Alpha")
    wish = {"profile_id": 3, "kind": "movie", "tmdb_id": 1, "title": "Alpha", "status": "wanted"}
    _set(db, "INSERT INTO video_leaving_soon (rule_id, kind, item_id, tmdb_id, title, scheduled_at, leaves_at, "
             "action, status, result) VALUES (1, 'movie', ?, 1, 'Alpha', 0, 0, 'recycle', 'undone', ?)",
         (mid, json.dumps({"held": {"video_wishlist": [wish]}})))
    assert ls.is_enabled(db) is False
    ls.run(db, now=NOW, sync=lambda db: None)
    conn = db._get_connection()
    try:
        assert conn.execute("SELECT 1 FROM video_wishlist WHERE tmdb_id = 1 AND profile_id = 3").fetchone()
    finally:
        conn.close()
