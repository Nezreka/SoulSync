"""#2966: a collection that's on Plex already gets a rule or a list to follow,
in place. The same collection, with its poster, title, text, place and order;
what it was is written down first and can be put back."""

from __future__ import annotations

import shutil
import sqlite3
import threading
import time

import pytest
from flask import Flask

from core.video.collections import convert, sync_job
from core.video.collections.server_cleanup import adopt_collections
from core.video.collections.sync import sync_collection
from database.video_database import VideoDatabase

ALIEN, PIXAR = 8091, 10194


class Plex:
    """A Plex: collections by id, each in one library, members in order."""
    server_name = "plex"

    def __init__(self, **collections):
        self.libraries = {"movie": {"Movies": []}, "show": {"TV": []}}
        self.collections = {k: {"name": k, "section": "Movies", "holds": "movie", "smart": False,
                                "sort": "release", **v} for k, v in collections.items()}
        self.writes, self.listed, self.refuse = [], [], None

    def collection_info(self, cid):
        c = self.collections.get(str(cid))
        return c and {"server_id": str(cid), "name": c["name"], "count": len(c["members"]),
                      "smart": c["smart"], "holds": c["holds"], "section": c["section"]}

    def collection_member_ids(self, cid):
        c = self.collections.get(str(cid))
        return None if c is None else list(c["members"])

    def collection_meta(self, cid):
        return {"sort_order": self.collections[cid]["sort"], "summary": "as written on plex"}

    def library_item_ids(self, kind):
        self.listed.append(kind)
        return {name: list(ids) for name, ids in self.libraries[kind].items()}

    def _write(self, what, cid, ids):
        if self.refuse == what:
            return {"ok": False, "error": "Plex said no"}
        self.writes.append((what, cid, list(ids)))
        return {"ok": True}

    def collection_add(self, cid, ids):
        r = self._write("add", cid, ids)
        there = set().union(*map(set, self.libraries["movie"].values()), *map(set, self.libraries["show"].values()))
        if r["ok"]:
            self.collections[cid]["members"] += [i for i in ids if i in there]
        return r

    def collection_remove(self, cid, ids):
        r = self._write("remove", cid, ids)
        if r["ok"]:
            left = [m for m in self.collections[cid]["members"] if m not in ids]
            self.collections[cid]["members"] = left
            if not left:
                del self.collections[cid]           # an empty one is gone from plex
        return r

    def collection_reorder(self, cid, ids):
        held = self.collections[cid]["members"]
        first = [i for i in ids if i in held]
        line = first + [m for m in held if m not in first]
        if line != held:
            self.writes.append(("order", cid, line))
        self.collections[cid]["members"] = line
        return {"ok": True}

    def _never(self, *a, **kw):
        raise AssertionError("a conversion never makes, looks up, deletes or dresses a collection")
    find_collection = create_collection = delete_collection = set_collection_meta = _never


@pytest.fixture(scope="module")
def empty_library(tmp_path_factory):
    """One new library to copy: making one runs every migration."""
    path = tmp_path_factory.mktemp("template") / "video_library.db"
    VideoDatabase(database_path=str(path))
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    return path


@pytest.fixture()
def db(tmp_path, empty_library):
    return VideoDatabase(database_path=shutil.copy(empty_library, tmp_path / "video_library.db"))


def _movie(db, tmdb, *, library="Movies", franchise=None, genre=None, year=1999, server_id=None, studio=None,
           imdb=None, title=None):
    """One movie; its server id is m<tmdb> unless it's said."""
    conn = db._get_connection()
    try:
        mid = conn.execute(
            "INSERT INTO movies (server_source, server_id, tmdb_id, imdb_id, title, year, release_date, has_file, "
            "library_name, tmdb_collection_id, tmdb_collection_name) VALUES ('plex',?,?,?,?,?,?,1,?,?,?)",
            (server_id or f"m{tmdb}", tmdb, imdb, title or f"Movie {tmdb}", year, f"{year}-05-01", library,
             franchise, {ALIEN: "Alien Collection", PIXAR: "Toy Story Collection"}.get(franchise))).lastrowid
        for table, link, col, value in (("genres", "movie_genres", "genre_id", genre),
                                        ("studios", "movie_studios", "studio_id", studio)):
            if value:
                conn.execute(f"INSERT OR IGNORE INTO {table} (name) VALUES (?)", (value,))
                conn.execute(f"INSERT INTO {link} (movie_id, {col}) SELECT ?, id FROM {table} WHERE name=?",
                             (mid, value))
        conn.commit()
        return mid
    finally:
        conn.close()


def _library(db, plex):
    """Tell the fake server which titles it has, from what's in the library."""
    conn = db._get_connection()
    try:
        for kind, table in (("movie", "movies"), ("show", "shows")):
            for r in conn.execute(f"SELECT server_id, library_name FROM {table}"):
                plex.libraries[kind].setdefault(r[1] or "Movies", []).append(r[0])
    finally:
        conn.close()
    return plex


def _aliens(db):
    for n in (1, 2, 3):
        _movie(db, n, franchise=ALIEN, year=1978 + n)
    _movie(db, 50, title="Heat")


def _franchise(cid=ALIEN, **more):
    return {"kind": "list", "definition": {"source": "tmdb_collection", "collection_id": cid}, **more}


def _nothing_missing(source, ref):
    return []


def _put(db, plex, server_id, item, fetcher=_nothing_missing):
    return convert.convert_one(db, plex, {"server_id": server_id, **item}, fetcher=fetcher)


def _adopted(db, plex, server_id):
    r = adopt_collections(db, [{"server_id": server_id, "name": plex.collections[server_id]["name"]}], source=plex)
    return r["adopted"][0]["definition_id"]


# ── looking first ────────────────────────────────────────────────────────────
def test_a_look_says_what_would_change_and_changes_nothing(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"name": "Alien Movies", "members": ["m1", "m50", "gone-from-soulsync"]}))
    p = convert.plan_one(db, plex, {"server_id": "k1", **_franchise()}, fetcher=lambda s, r: [
        {"tmdb_id": n} for n in (1, 2, 3, 4)])
    assert p["ok"] and (p["name"], p["held"], p["add"], p["extra"], p["unknown"], p["missing"]) == (
        "Alien Movies", 3, 2, 1, 1, 1)
    assert p["add_titles"] == ["Movie 2", "Movie 3"] and p["extra_titles"] == ["Heat"]
    assert plex.writes == [] and db.list_collection_definitions() == []
    assert db.list_collection_conversions() == []


def test_what_it_could_follow_is_told_from_what_it_holds(db):
    _aliens(db)
    _movie(db, 60, genre="Western", year=1985, studio="A24")
    _movie(db, 61, genre="Western", year=1987, studio="A24")
    plex = _library(db, Plex(
        k1={"name": "Ripley", "members": ["m1", "m2"]},                   # all of one franchise
        k2={"name": "The Alien Collection", "members": ["m1", "m2", "m50"]},     # named after it, mostly it
        k3={"name": "Western Movies", "members": ["m60"]},
        k4={"name": "Best of the 1980s", "members": ["m60", "m61"]},
        k5={"name": "A24", "members": ["m60"]},
        k6={"name": "Date night", "members": ["m50", "m60"]},
        k7={"name": "Western", "members": ["m50", "m1"]}))                # only called that
    found = {k: convert.plan_one(db, plex, {"server_id": k}, fetcher=_nothing_missing) for k in plex.collections}
    assert found["k1"]["definition"] == {"source": "tmdb_collection", "collection_id": ALIEN}
    assert found["k1"]["label"] == "Alien Collection" and found["k1"]["add"] == 1
    assert found["k2"]["definition"]["collection_id"] == ALIEN and found["k2"]["extra_titles"] == ["Heat"]
    assert found["k3"]["definition"]["rules"] == [{"field": "genre", "op": "in", "value": ["Western"]}]
    assert found["k3"]["label"] == "Genre: Western"
    assert found["k4"]["definition"]["rules"] == [{"field": "decade", "op": "in", "value": [1980]}]
    assert found["k5"]["definition"]["rules"] == [{"field": "studio", "op": "in", "value": ["A24"]}]
    for k in ("k6", "k7"):
        assert found[k]["error"] == "nothing to follow was found for it"


def test_some_are_left_alone_and_say_why(db):
    _aliens(db)
    plex = _library(db, Plex(
        smart={"members": ["m1"], "smart": True}, heading={"members": []},
        seasons={"members": ["m1"], "holds": "season"}, other={"members": ["m1"], "section": "Bootlegs"}))
    did = db.create_collection_definition("Mine", kind="smart", media_type="movie", definition={"rules": []})
    plex.collections["mine"] = {**plex.collections["smart"], "smart": False}
    db.record_collection_sync(did, server_source="plex", server_id="mine", members_sig="x", member_count=1)
    for sid, why in (("smart", "smart collection"), ("heading", "empty"), ("seasons", "seasons or episodes"),
                     ("other", "doesn't scan the library"), ("mine", "up to date already"),
                     ("nowhere", "isn't on the server")):
        for r in (convert.plan_one(db, plex, {"server_id": sid, **_franchise()}, fetcher=_nothing_missing),
                  _put(db, plex, sid, _franchise())):
            assert not r["ok"] and r["skipped"] and why in r["error"], (sid, r)
    assert plex.writes == [] and len(db.list_collection_definitions()) == 1


@pytest.mark.parametrize("kind, body, why", [
    ("list", {"source": "leaving_soon"}, "isn't something"),
    ("leaving", {}, "isn't something"),
    ("list", {"source": "tmdb_collection"}, "what to follow"),
    ("list", {"source": "tmdb_collection", "collection_id": "aliens"}, "can't be read"),
    ("smart", {"rules": [{"field": "nonsense", "op": "is", "value": 1}]}, ""),
    ("list", {"source": "trakt_list", "url": "https://trakt.tv/users/a/lists/b"}, "Trakt Client ID"),
    ("list", {"source": "tmdb_list", "list_id": 5}, "empty, or can't be read"),
])
def test_what_cannot_be_followed_is_refused_before_anything_changes(db, kind, body, why):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1"]}))
    r = _put(db, plex, "k1", {"kind": kind, "definition": body})
    assert not r["ok"] and why in r["error"]
    assert plex.writes == [] and db.list_collection_definitions() == []


def _imdb_says_no(source, ref):
    from core.video.collections.list_sources import ListRefused
    if source.startswith("imdb"):
        raise ListRefused("IMDb doesn't let SoulSync read its lists right now")
    return [{"tmdb_id": n} for n in (1, 2, 3, 4)]


def test_a_refused_list_is_called_that_and_its_universe_is_offered(db):
    """imdb turned programs away, and "its list is empty" sent people looking
    for a mistake of their own"""
    _aliens(db)
    plex = _library(db, Plex(sw={"name": "Star Wars Universe", "members": ["m1", "m2"]},
                             none={"name": "Date night", "members": ["m1", "m50"]}))
    item = {"kind": "list", "definition": {"source": "imdb_list", "url": "https://www.imdb.com/list/ls501373412/"}}
    p = convert.plan_one(db, plex, {"server_id": "sw", **item}, fetcher=_imdb_says_no)
    assert p["ok"] and p["definition"]["source"] == "tmdb_union" and p["definition"]["collections"] == [10, 1797552]
    assert p["instead"].startswith("IMDb doesn't let") and "TMDB" in p["label"]
    p = convert.plan_one(db, plex, {"server_id": "none", **item}, fetcher=_imdb_says_no)
    assert not p["ok"] and p["error"] == "IMDb doesn't let SoulSync read its lists right now"
    # and one that is moved with the refused list anyway stays what it was
    r = _put(db, plex, "sw", item, _imdb_says_no)
    assert not r["ok"] and "IMDb" in r["error"] and plex.writes == []


def test_a_list_with_nothing_in_the_library_is_refused_before_anything_changes(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1"]}))
    item = {"kind": "list", "definition": {"source": "tmdb_list", "list_id": 5}}
    for r in (convert.plan_one(db, plex, {"server_id": "k1", **item}, fetcher=lambda s, ref: [{"tmdb_id": 999}]),
              _put(db, plex, "k1", item, lambda s, ref: [{"tmdb_id": 999}])):
        assert not r["ok"] and r["skipped"] and r["error"] == "nothing in your library matches it"
    assert plex.writes == [] and db.list_collection_definitions() == []


def test_only_the_parts_of_a_rule_are_taken_over():
    clean = convert.clean_definition("list", {
        "source": "tmdb_chart", "chart": "top_movies", "limit": "50", "url": "http://10.0.0.1/", "acquire_only": True,
        "exclude": ["7"], "keep_server_art": False, "server_library": "X"}, "movie")
    assert clean == {"source": "tmdb_chart", "chart": "top_movies", "limit": 50, "exclude": [7]}


# ── doing it ─────────────────────────────────────────────────────────────────
def test_an_adopted_collection_gets_its_rule_in_place(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"name": "Alien Movies", "members": ["m50", "m1"]}))
    did = _adopted(db, plex, "k1")
    before = db.get_collection_definition(did)
    r = _put(db, plex, "k1", _franchise())
    assert r["ok"] and (r["definition_id"], r["added"], r["removed"]) == (did, 2, 0)
    # the same collection on plex: two titles more, and nothing else touched
    assert plex.writes == [("add", "k1", ["m2", "m3"])]
    now = db.get_collection_definition(did)
    assert now["kind"] == "list" and now["sync_mode"] == "append"
    assert now["definition"] == {"source": "tmdb_collection", "collection_id": ALIEN, "keep_server_art": True}
    for same in ("name", "summary", "sort_order", "adopt_meta", "pinned", "collection_mode", "enabled",
                 "wishlist_missing"):
        assert now[same] == before[same], same
    assert db.get_collection_sync(did)["server_id"] == "k1"
    # franchises are a guide channel by default; this one wasn't, and isn't now
    from core.player.collections import placement
    assert (placement(now)["home"], placement(now)["guide"]) == (False, False)

    # and from then on it follows: a new one of the franchise joins by itself
    _movie(db, 4, franchise=ALIEN)
    plex.libraries["movie"]["Movies"].append("m4")
    assert sync_collection(db, now, source=plex, list_fetcher=_nothing_missing)["added"] == 1
    assert plex.collections["k1"]["members"] == ["m50", "m1", "m2", "m3", "m4"]


def test_a_full_sync_takes_out_the_rest_but_never_a_title_soulsync_cannot_tell_apart(db):
    _aliens(db)
    _movie(db, None, server_id="m-unmatched")
    plex = _library(db, Plex(k1={"members": ["m1", "m50", "m-unmatched", "not-in-soulsync"]}))
    r = _put(db, plex, "k1", _franchise(full=True, by_hand=True))
    assert r["ok"] and (r["added"], r["removed"]) == (2, 1)
    assert plex.collections["k1"]["members"] == ["m1", "m-unmatched", "not-in-soulsync", "m2", "m3"]
    d = db.get_collection_definition(r["definition_id"])
    assert d["sync_mode"] == "sync" and not d["enabled"]          # by hand: no nightly sync


def test_undoing_puts_back_what_it_held_and_what_it_followed(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"name": "Alien Movies", "members": ["m50", "m1"], "sort": "custom"},
                             k2={"name": "New here", "members": ["m2", "m50"]}))
    did = _adopted(db, plex, "k1")
    before = {k: v for k, v in db.get_collection_definition(did).items() if k != "updated_at"}
    one = _put(db, plex, "k1", _franchise(full=True))
    two = _put(db, plex, "k2", _franchise())
    assert plex.collections["k1"]["members"] == ["m1", "m2", "m3"]
    assert [(h["name"], h["held"], h["adopted"], h["edited"]) for h in convert.history(db)] == [
        ("New here", 2, True, False), ("Alien Movies", 2, False, False)]

    rows = {r["id"]: r for r in db.list_collection_conversions()}
    u = convert.undo_one(db, plex, rows[one["conversion_id"]])
    assert u["ok"] and u["lost"] == 0 and not u["gone"]
    assert plex.collections["k1"]["members"] == ["m50", "m1"]            # in that order too
    after = {k: v for k, v in db.get_collection_definition(did).items() if k != "updated_at"}
    assert after == before
    # its rule was the snapshot of that day again: the next sync adds and removes nothing
    plex.writes.clear()
    assert sync_collection(db, db.get_collection_definition(did), source=plex)["ok"] and plex.writes == []

    # this one wasn't soulsync's before, so it isn't now
    assert convert.undo_one(db, plex, rows[two["conversion_id"]])["ok"]
    assert plex.collections["k2"]["members"] == ["m2", "m50"]
    assert [c["id"] for c in db.list_collection_definitions()] == [did]
    assert convert.history(db) == []


def test_one_that_shares_no_title_with_its_rule_is_never_empty_in_between(db):
    """Plex drops a collection the moment it's empty, with its poster and text:
    there and back again, what comes in comes first."""
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m50"]}))
    r = _put(db, plex, "k1", _franchise(full=True))
    assert r["ok"] and plex.collections["k1"]["members"] == ["m1", "m2", "m3"]
    [row] = db.list_collection_conversions([r["conversion_id"]])
    assert convert.undo_one(db, plex, row)["ok"] and plex.collections["k1"]["members"] == ["m50"]
    assert [what for what, _cid, _ids in plex.writes] == ["add", "remove"] * 2


def test_undoing_says_what_has_left_the_server_since(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1", "m50"]}))
    r = _put(db, plex, "k1", _franchise(full=True))
    plex.libraries["movie"]["Movies"].remove("m50")
    [row] = db.list_collection_conversions([r["conversion_id"]])
    u = convert.undo_one(db, plex, row)
    assert u["ok"] and u["lost"] == 1 and plex.collections["k1"]["members"] == ["m1"]


def test_an_undo_the_server_refuses_can_be_tried_again(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1"]}))
    r = _put(db, plex, "k1", _franchise())
    plex.refuse = "remove"
    [row] = db.list_collection_conversions()
    assert convert.undo_one(db, plex, row) == {
        "server_id": "k1", "name": "k1", "conversion_id": r["conversion_id"], "ok": False, "error": "Plex said no"}
    assert db.get_collection_definition(r["definition_id"]) and len(convert.history(db)) == 1
    plex.refuse = None
    assert convert.undo_one(db, plex, row)["ok"] and plex.collections["k1"]["members"] == ["m1"]


@pytest.mark.parametrize("adopted", [True, False])
def test_a_sync_that_fails_leaves_everything_as_it_was(db, adopted):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1"]}))
    did = _adopted(db, plex, "k1") if adopted else None
    before = db.get_collection_definition(did) if adopted else None
    plex.refuse = "add"
    r = _put(db, plex, "k1", _franchise(full=True, by_hand=True))
    assert not r["ok"] and not r.get("skipped") and "Plex said no" in r["error"]
    assert plex.collections["k1"]["members"] == ["m1"] and convert.history(db) == []
    if adopted:
        now = db.get_collection_definition(did)
        assert {k: v for k, v in now.items() if k != "updated_at"} == {
            k: v for k, v in before.items() if k != "updated_at"}
        assert db.get_collection_sync(did)["server_id"] == "k1"
    else:
        assert db.list_collection_definitions() == [] and db.list_collection_syncs() == []


def test_a_crash_half_way_can_still_be_undone(db, monkeypatch):
    """The backup is there before anything changes: a restart in the middle
    leaves a row that says what it was."""
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1"]}))
    did = _adopted(db, plex, "k1")

    class PowerCut(BaseException):
        pass

    def cut(*a, **kw):
        raise PowerCut
    monkeypatch.setattr(plex, "collection_add", cut)
    with pytest.raises(PowerCut):
        _put(db, plex, "k1", _franchise())
    monkeypatch.undo()
    assert db.get_collection_definition(did)["definition"]["source"] == "tmdb_collection"
    [row] = db.list_collection_conversions()
    assert row["state"] == "doing" and convert.undo_one(db, plex, row)["ok"]
    assert db.get_collection_definition(did)["definition"]["source"] == "static"


def test_asking_twice_does_it_once(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1"]}, k2={"members": ["m50"]}))
    fixed = {"kind": "list", "definition": {"source": "static", "tmdb_ids": [50, 2]}}
    for sid, item in (("k1", _franchise()), ("k2", fixed)):
        assert _put(db, plex, sid, item)["ok"]
        wrote = len(plex.writes)
        again = _put(db, plex, sid, item)
        assert again["skipped"] and "already" in again["error"] and len(plex.writes) == wrote
    assert len(db.list_collection_definitions()) == 2 and len(convert.history(db)) == 2


def test_a_fixed_list_can_be_in_the_ids_it_was_written_with(db):
    _movie(db, 1, imdb="tt0078748")
    _movie(db, 2, imdb="tt0090605")
    _movie(db, 3)
    plex = _library(db, Plex(k1={"members": ["m1"]}))
    r = _put(db, plex, "k1", {"kind": "list", "definition": {
        "source": "static", "imdb_ids": ["tt0090605", "tt0078748"], "tmdb_ids": [3, 1]}})
    assert r["ok"] and sorted(plex.collections["k1"]["members"]) == ["m1", "m2", "m3"]


# ── a collection is one library's ────────────────────────────────────────────
def _two_libraries(db, known=True):
    _movie(db, 1, genre="Comedy", library="Movies" if known else None)
    _movie(db, 2, genre="Comedy", library="Stand-Up" if known else None)
    _movie(db, 3, genre="Comedy", library="Stand-Up" if known else None)
    plex = Plex(k1={"name": "Laughs", "section": "Stand-Up", "members": ["m2"]},
                k2={"name": "Comedy", "section": "Movies", "members": ["m1"]})
    plex.libraries["movie"] = {"Movies": ["m1"], "Stand-Up": ["m2", "m3"]}
    return plex


COMEDY = {"kind": "smart", "definition": {"rules": [{"field": "genre", "op": "in", "value": ["Comedy"]}]}}


@pytest.mark.parametrize("known", [True, False])
def test_it_only_takes_titles_of_its_own_library(db, known):
    plex = _two_libraries(db, known)
    r = _put(db, plex, "k1", {**COMEDY, "full": True})
    assert r["ok"] and plex.collections["k1"]["members"] == ["m2", "m3"]
    assert db.get_collection_definition(r["definition_id"])["definition"]["server_library"] == "Stand-Up"
    # asked only for titles scanned before their library was kept, and only once
    assert plex.listed == ([] if known else ["movie"])
    assert _put(db, plex, "k2", {**COMEDY, "full": True})["ok"]
    assert plex.collections["k2"]["members"] == ["m1"] and plex.listed == ([] if known else ["movie"])


def test_a_title_whose_library_is_not_known_yet_stays_in(db):
    plex = _two_libraries(db)
    did = _put(db, plex, "k1", {**COMEDY, "full": True})["definition_id"]
    conn = db._get_connection()
    conn.execute("UPDATE movies SET library_name=NULL WHERE tmdb_id=3")
    conn.commit()
    conn.close()
    r = sync_collection(db, db.get_collection_definition(did), source=plex, force=True)
    assert r["ok"] and plex.collections["k1"]["members"] == ["m2", "m3"]


def test_a_library_renamed_on_the_server_keeps_its_titles(db):
    plex = _two_libraries(db)
    did = _put(db, plex, "k1", {**COMEDY, "full": True})["definition_id"]
    plex.collections["k1"]["section"] = "Comedians"
    _movie(db, 4, genre="Comedy", library="Comedians")          # scanned since; the rest wasn't yet
    plex.libraries["movie"]["Comedians"] = [*plex.libraries["movie"].pop("Stand-Up"), "m4"]
    r = sync_collection(db, db.get_collection_definition(did), source=plex, force=True)
    assert r["ok"] and plex.collections["k1"]["members"] == ["m2", "m3", "m4"]
    assert db.get_collection_definition(did)["definition"]["server_library"] == "Comedians"
    assert db.server_library_names("movie") == ["Comedians", "Movies"]
    assert convert.history(db)[0]["edited"] is False            # nobody changed its rule


def test_a_library_that_is_not_scanned_any_more_never_empties_a_collection(db):
    plex = _two_libraries(db)
    did = _put(db, plex, "k1", {**COMEDY, "full": True})["definition_id"]
    conn = db._get_connection()
    conn.execute("DELETE FROM movies WHERE library_name='Stand-Up'")
    conn.commit()
    conn.close()
    r = sync_collection(db, db.get_collection_definition(did), source=plex, force=True)
    assert not r["ok"] and "Stand-Up" in r["error"] and plex.collections["k1"]["members"] == ["m2", "m3"]


# ── what a sync never does to a collection that was the server's first ───────
def test_a_sync_never_empties_one_that_was_on_the_server_first(db):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1", "m50"]}))
    did = _put(db, plex, "k1", _franchise(full=True))["definition_id"]
    conn = db._get_connection()
    conn.execute("UPDATE movies SET tmdb_collection_id=NULL")
    conn.commit()
    conn.close()
    r = sync_collection(db, db.get_collection_definition(did), source=plex, list_fetcher=_nothing_missing)
    assert not r["ok"] and "left as it is" in r["error"]
    assert plex.collections["k1"]["members"] == ["m1", "m2", "m3"]


def test_a_franchise_has_the_films_not_marked_as_part_of_it_yet(db):
    _aliens(db)
    _movie(db, 9, title="Alien: Romulus", year=2024)            # no franchise on it yet
    plex = _library(db, Plex(k1={"members": ["m1", "m9"]}))
    r = _put(db, plex, "k1", _franchise(full=True), fetcher=lambda s, ref: [
        {"tmdb_id": n, "title": str(n)} for n in (1, 2, 3, 9, 10)])
    assert r["ok"] and r["removed"] == 0 and "m9" in plex.collections["k1"]["members"]


# ── a list's own order ───────────────────────────────────────────────────────
def test_a_list_kept_in_its_order_stays_in_it(db):
    _aliens(db)
    chart = [2, 50, 1]

    def fetcher(source, ref):
        return [{"tmdb_id": n} for n in chart]
    ranked = {"kind": "list", "definition": {"source": "imdb_chart", "chart": "top"}, "ranked": True}
    plex = _library(db, Plex(k1={"members": ["m1", "m3", "m2"], "sort": "custom"},
                             k2={"members": ["m1", "m2"], "sort": "alpha"},
                             k3={"members": ["m1", "m2"], "sort": "custom"}))
    did = _put(db, plex, "k1", ranked, fetcher)["definition_id"]
    assert plex.collections["k1"]["members"] == ["m2", "m50", "m1", "m3"]      # the list, then what else it held
    # sorted a to z on plex, or not asked for: the order is left alone
    assert _put(db, plex, "k2", ranked, fetcher)["ok"] and _put(db, plex, "k3", {**ranked, "ranked": False}, fetcher)["ok"]
    assert plex.collections["k2"]["members"] == plex.collections["k3"]["members"] == ["m1", "m2", "m50"]

    chart[:] = [50, 1, 2]
    again = db.get_collection_definition(did)
    assert "skipped" not in sync_collection(db, again, source=plex, list_fetcher=fetcher)
    assert plex.collections["k1"]["members"] == ["m50", "m1", "m2", "m3"]
    assert sync_collection(db, again, source=plex, list_fetcher=fetcher)["skipped"] == "unchanged"


# ── many at once ─────────────────────────────────────────────────────────────
@pytest.fixture()
def job(monkeypatch):
    from core.video.collections import server_art, shelves
    after = []
    monkeypatch.setattr(server_art, "start_refresh", lambda db, ids=None, **kw: after.append(ids))
    monkeypatch.setattr(shelves, "refresh_order_quietly", lambda db, source: after.append("order"))
    convert._channel.job.update(running=False, phase="idle")
    yield after
    convert._channel.job.update(running=False, phase="idle")
    convert._channel.set_emitter(None)
    sync_job._JOB["running"] = False


def _finished(status=convert.status):
    for _ in range(300):
        s = status()
        if not s["running"] and s["phase"] in ("done", "error"):
            return s
        time.sleep(0.02)
    raise AssertionError(f"still running: {status()}")


def test_a_batch_says_where_it_is_and_how_each_one_went(db, job):
    _aliens(db)
    plex = _library(db, Plex(k1={"name": "One", "members": ["m1"]}, k2={"name": "Two", "members": ["m2"]},
                             k3={"name": "Three", "members": ["m3"]}, empty={"name": "Heading", "members": []}))
    gate, reading, info = threading.Event(), threading.Event(), plex.collection_info

    def slow(cid):
        if cid == "k2":
            reading.set()
            assert gate.wait(5)
            raise RuntimeError("Plex went away")
        return info(cid)
    plex.collection_info = slow
    events = []
    convert.set_convert_progress_emitter(lambda name, payload: events.append((name, payload)))
    items = [{"server_id": k, "name": plex.collections[k]["name"], **_franchise()}
             for k in ("k1", "k2", "k3", "empty", "k1")]
    assert convert.start_convert(db, items, source=plex, fetcher=_nothing_missing) == {"ok": True, "total": 4}
    assert reading.wait(5)
    s = convert.status()
    assert (s["running"], s["what"], s["done"], s["total"], s["converted"], s["next"]) == (True, "convert", 1, 4, 1, 1)
    # one batch at a time
    for start in (convert.start_convert, convert.start_plan):
        r = start(db, items, source=plex, fetcher=_nothing_missing)
        assert not r["ok"] and r["busy"]
    gate.set()
    s = _finished()
    assert (s["done"], s["converted"], s["failed"], s["skipped"]) == (4, 2, 1, 1)
    assert [(r["name"], r["ok"]) for r in s["results"]] == [
        ("One", True), ("Two", False), ("Three", True), ("Heading", False)]
    assert "Plex went away" in s["results"][1]["error"]
    assert [r["name"] for r in convert.status(3)["results"]] == ["Heading"]          # a page asks for the new ones
    assert events[0][0] == "collections:convert" and events[-1][1]["phase"] == "done"
    assert all("results" not in payload for _name, payload in events)     # hundreds of rows aren't pushed each second
    for _ in range(100):
        if len(job) == 2:
            break
        time.sleep(0.02)
    adopted = sorted(r["definition_id"] for r in s["results"] if r["ok"])
    assert [sorted(job[0]), job[1]] == [adopted, "order"]     # their posters on the cards, and the server's order


def test_nothing_is_converted_or_undone_while_collections_are_synced(db, job):
    _aliens(db)
    plex = _library(db, Plex(k1={"members": ["m1"]}))
    _put(db, plex, "k1", _franchise())
    [row] = convert.history(db)
    sync_job._JOB["running"] = True
    item = [{"server_id": "k1", **_franchise()}]
    for r in (convert.start_convert(db, item, source=plex, fetcher=_nothing_missing),
              convert.start_undo(db, [row["id"]], source=plex)):
        assert not r["ok"] and r["busy"] and "being synced" in r["error"]
    assert convert.start_plan(db, item, source=plex, fetcher=_nothing_missing)["ok"]      # looking is fine
    assert _finished()["what"] == "plan"


def test_it_shows_in_activity():
    from core.activity.sources import channel_job
    row = channel_job("collections:convert", {
        "started_at": 5, "phase": "done", "running": False, "done": 3, "total": 3, "undone": 2, "failed": 1,
        "label": convert._RUNS["undo"][1]})
    assert row["title"] == "Putting collections back as they were" and row["summary"] == "2 undone, 1 failed"


def test_a_list_is_read_once_for_looking_and_syncing(db, monkeypatch):
    from core.video.collections import list_sources
    asked = []
    monkeypatch.setattr(list_sources, "build_list_fetcher",
                        lambda db: lambda source, ref: asked.append(ref) or [{"tmdb_id": 1}])
    fetch = convert._fetcher(db)
    assert fetch("tmdb_list", 5) == fetch("tmdb_list", 5) == [{"tmdb_id": 1}] and asked == [5]
    fetch("tmdb_list", 6)
    fetch("tmdb_list", 5)
    assert asked == [5, 6, 5]                  # only the last one is kept


# ── API seam ─────────────────────────────────────────────────────────────────
@pytest.fixture()
def client(db, monkeypatch, job):
    import api.video as videoapi
    monkeypatch.setattr(videoapi, "_video_db", db)
    _aliens(db)
    plex = _library(db, Plex(k1={"name": "Alien Movies", "members": ["m1", "m50"]}))
    monkeypatch.setattr("core.video.collections.sync.get_collection_source", lambda: plex)
    monkeypatch.setattr("core.video.collections.list_sources.build_list_fetcher", lambda db: _nothing_missing)
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    c = app.test_client()
    c.db, c.plex = db, plex
    return c


def test_look_convert_and_undo_over_the_api(client):
    url = "/api/video/collections/convert"

    def status(since=0):
        return client.get(f"{url}/status?since={since}").get_json()
    assert client.post(f"{url}/plan", json={"items": [{"server_id": "k1"}]}).get_json() == {"ok": True, "total": 1}
    [plan] = _finished(status)["results"]
    assert plan["label"] == "Alien Collection" and plan["add"] == 2 and plan["extra"] == 1
    r = client.post(url, json={"items": [{"server_id": "k1", "kind": plan["kind"], "definition": plan["definition"]}]})
    assert r.status_code == 200
    [done] = _finished(status)["results"]
    assert done["ok"] and client.plex.collections["k1"]["members"] == ["m1", "m50", "m2", "m3"]
    [item] = client.get(f"{url}/history").get_json()["items"]
    assert (item["name"], item["definition_id"]) == ("Alien Movies", done["definition_id"])

    # a new rule from an editor that doesn't know the marks keeps them
    path = f"/api/video/collections/{done['definition_id']}"
    assert client.put(path, json={"definition": {"source": "tmdb_list", "list_id": 7}}).get_json()["ok"]
    assert client.get(path).get_json()["collection"]["definition"] == {
        "source": "tmdb_list", "list_id": 7, "keep_server_art": True}
    assert client.get(f"{url}/history").get_json()["items"][0]["edited"] is True

    assert client.post(f"{url}/undo", json={"ids": [item["id"]]}).status_code == 200
    assert _finished(status)["undone"] == 1
    assert client.plex.collections["k1"]["members"] == ["m1", "m50"]
    assert client.get(f"{url}/history").get_json() == {"ok": True, "items": []}
    assert client.post(f"{url}/undo", json={"ids": [item["id"]]}).status_code == 400


@pytest.mark.parametrize("path, body", [
    ("convert", {}), ("convert", {"items": "all"}), ("convert", {"items": [{"server_id": "k1"}]}),
    ("convert/plan", {"items": [5]}), ("convert/undo", {}), ("convert/undo", {"ids": ["1"]})])
def test_a_request_that_asks_for_nothing_is_refused(client, path, body):
    assert client.post(f"/api/video/collections/{path}", json=body).status_code == 400
