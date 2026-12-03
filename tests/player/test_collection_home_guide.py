"""a collection's own home row and guide channel (show_on_home, show_in_guide).
NULL is the default for its kind, set by core/player/collections.placement,
and the api hands back the effective switch and whether an admin chose it."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3

import pytest

from core.player import collections as coll
from core.player import home_layout as hl
from core.video.collections import presets
import core.video.collections.sync  # noqa: F401 - binds the real resolver before any test patches it
from database.video_database import VideoDatabase

IN_DEC = dt.date(2026, 12, 10)
IN_JUL = dt.date(2026, 7, 10)


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _smart(field, value="x"):
    return {"match": "all", "rules": [{"field": field, "op": "in", "value": [value]}]}


ROWS = {
    "franchise": dict(kind="list", definition={"source": "tmdb_collection", "list_id": 10}),
    "trending": dict(kind="list", definition={"source": "tmdb_chart", "chart": "trending_movies"}),
    "trending_tv": dict(kind="list", media_type="show",
                        definition={"source": "tmdb_chart", "chart": "trending_shows"}),
    "top_chart": dict(kind="list", definition={"source": "tmdb_chart", "chart": "top_movies"}),
    "imdb": dict(kind="list", definition={"source": "imdb_chart", "chart": "top"}),
    "studio": dict(kind="smart", definition=_smart("studio")),
    "network": dict(kind="smart", media_type="show", definition=_smart("network")),
    "people": dict(kind="smart", definition=_smart("director")),
    "theme": dict(kind="list", definition={"source": "tmdb_keyword", "query": "heist"}),
    "list": dict(kind="list", definition={"source": "trakt_list", "url": "x"}),
    "other": dict(kind="smart", definition=_smart("genre")),
}


@pytest.mark.parametrize("name,home,guide", [
    ("franchise", False, True),
    ("studio", False, True),
    ("trending", True, False),
    ("trending_tv", True, False),
    ("top_chart", False, False),
    ("imdb", False, False),
    ("network", False, False),
    ("people", False, False),
    ("theme", False, False),
    ("list", False, False),
    ("other", False, False),
])
def test_defaults_per_group(name, home, guide):
    row = dict(ROWS[name])
    row.setdefault("media_type", "movie")
    got = coll.placement(row, today=IN_JUL)
    assert (got["home"], got["guide"]) == (home, guide)
    assert got["home_explicit"] is False and got["guide_explicit"] is False


@pytest.mark.parametrize("name", ["people", "network", "top_chart", "other", "theme"])
def test_pinned_turns_both_on(name):
    row = dict(ROWS[name], pinned=1)
    got = coll.placement(row, today=IN_JUL)
    assert got["home"] and got["guide"]


def test_seasonal_is_on_for_both_only_in_season():
    xmas = dict(kind="list", definition={"source": "tmdb_keyword", "query": "christmas"},
                window_start="11-20", window_end="01-06")
    assert coll.placement(xmas, today=IN_DEC)["home"] is True
    assert coll.placement(xmas, today=IN_DEC)["guide"] is True
    assert coll.placement(xmas, today=dt.date(2027, 1, 3))["home"] is True   # wraps the new year
    off = coll.placement(xmas, today=IN_JUL)
    assert (off["home"], off["guide"]) == (False, False)


def test_an_explicit_choice_beats_the_default_both_ways():
    people_on = dict(ROWS["people"], show_on_home=1, show_in_guide=1)
    got = coll.placement(people_on, today=IN_JUL)
    assert got == {"home": True, "home_explicit": True, "home_default": False,
                   "guide": True, "guide_explicit": True, "guide_default": False}
    franchise_off = dict(ROWS["franchise"], show_on_home=0, show_in_guide=0)
    got = coll.placement(franchise_off, today=IN_JUL)
    assert (got["home"], got["guide"]) == (False, False)
    assert got["guide_default"] is True and got["guide_explicit"] is True


# ── the db ────────────────────────────────────────────────────────────────

def test_the_columns_are_tri_state_and_a_placement_edit_does_not_resolve_again(db):
    cid = db.create_collection_definition("Nolan", definition=_smart("director"))
    row = db.get_collection_definition(cid)
    assert row["show_on_home"] is None and row["show_in_guide"] is None
    before = row["updated_at"]
    conn = db._get_connection()
    conn.execute("UPDATE collection_definitions SET updated_at = '2020-01-01 00:00:00' WHERE id = ?",
                 (cid,))
    conn.commit()
    conn.close()
    assert before
    assert db.update_collection_definition(cid, show_on_home=True, show_in_guide=False)
    row = db.get_collection_definition(cid)
    assert (row["show_on_home"], row["show_in_guide"]) == (1, 0)
    # the members don't change with where it shows: no new resolve
    assert row["updated_at"] == "2020-01-01 00:00:00"
    assert db.update_collection_definition(cid, show_on_home="default")
    assert db.get_collection_definition(cid)["show_on_home"] is None
    assert db.get_collection_definition(cid)["show_in_guide"] == 0
    # an ordinary edit still moves updated_at
    db.update_collection_definition(cid, name="Christopher Nolan")
    assert db.get_collection_definition(cid)["updated_at"] != "2020-01-01 00:00:00"


def test_duplicate_keeps_the_choice(db):
    cid = db.create_collection_definition("A", definition=_smart("studio"), show_on_home=True)
    dup = db.duplicate_collection_definition(cid)
    assert db.get_collection_definition(dup)["show_on_home"] == 1
    assert db.get_collection_definition(dup)["show_in_guide"] is None


V84_DEFS = """CREATE TABLE collection_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'smart',
    media_type TEXT NOT NULL DEFAULT 'movie', definition TEXT NOT NULL DEFAULT '{}', poster_url TEXT,
    summary TEXT, sort_order TEXT NOT NULL DEFAULT 'release', sync_mode TEXT NOT NULL DEFAULT 'sync',
    pinned INTEGER NOT NULL DEFAULT 0, wishlist_missing INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1, window_start TEXT, window_end TEXT, collection_mode TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT NOT NULL DEFAULT (datetime('now')))"""


def test_a_v84_db_gets_the_columns_and_the_charts_renamed_once(tmp_path):
    """a db from before: the columns arrive by migration, the chart presets made
    from the old shared names take the new ones, and one someone renamed, edited
    or made by hand is left alone"""
    path = tmp_path / "video_library.db"
    conn = sqlite3.connect(path)
    conn.execute(V84_DEFS)
    rows = [
        ("Trending This Week", "movie", {"source": "tmdb_chart", "chart": "trending_movies", "limit": 20}),
        ("Trending This Week", "show", {"source": "tmdb_chart", "chart": "trending_shows", "limit": 20}),
        ("Top Rated 250", "movie", {"source": "tmdb_chart", "chart": "top_movies", "limit": 250}),
        ("Most Popular", "show", {"source": "tmdb_chart", "chart": "popular_shows", "limit": 100}),
        # renamed by the user: same definition, their own name
        ("My trending", "movie", {"source": "tmdb_chart", "chart": "trending_movies", "limit": 20}),
        # the old name, but the definition was changed (limit 50)
        ("Most Popular", "movie", {"source": "tmdb_chart", "chart": "popular_movies", "limit": 50}),
        # the old name on something that isn't the preset at all
        ("Top Rated 250", "show", {"source": "imdb_chart", "chart": "toptv"}),
    ]
    for name, mt, body in rows:
        conn.execute("INSERT INTO collection_definitions (name, kind, media_type, definition, "
                     "updated_at) VALUES (?, 'list', ?, ?, '2026-01-01 00:00:00')",
                     (name, mt, json.dumps(body)))
    conn.execute("PRAGMA user_version = 84")
    conn.commit()
    conn.close()

    db = VideoDatabase(database_path=str(path))
    got = [(r["name"], r["media_type"], r["show_on_home"], r["show_in_guide"], r["updated_at"])
           for r in sorted(db.list_collection_definitions(), key=lambda r: r["id"])]
    assert "definition" not in db.list_collection_definitions()[0]
    assert got == [
        ("Trending Movies This Week", "movie", None, None, "2026-01-01 00:00:00"),
        ("Trending Shows This Week", "show", None, None, "2026-01-01 00:00:00"),
        ("Top Rated Movies", "movie", None, None, "2026-01-01 00:00:00"),
        ("Most Popular Shows", "show", None, None, "2026-01-01 00:00:00"),
        ("My trending", "movie", None, None, "2026-01-01 00:00:00"),
        ("Most Popular", "movie", None, None, "2026-01-01 00:00:00"),
        ("Top Rated 250", "show", None, None, "2026-01-01 00:00:00"),
    ]
    conn = db._get_connection()
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 85
    conn.close()

    # once: a collection someone names "Top Rated 250" later keeps that name
    db.update_collection_definition(3, name="Top Rated 250")
    import database.video_database as vdb
    vdb._initialized_paths.clear()
    db2 = VideoDatabase(database_path=str(path))
    assert db2.get_collection_definition(3)["name"] == "Top Rated 250"


def test_presets_name_the_charts_by_kind_and_still_know_the_old_ones(db):
    names = {mt: [r[1] for r in presets._CHART_ENTRIES[mt]] for mt in ("movie", "show")}
    assert "Trending Movies This Week" in names["movie"]
    assert "Trending Shows This Week" in names["show"]
    assert not set(names["movie"]) & set(names["show"])
    # a library that still has the old name doesn't get a second one on apply
    db.create_collection_definition("Trending This Week", kind="list", media_type="movie",
                                    definition={"source": "tmdb_chart", "chart": "trending_movies"})
    entries = {e["name"]: e for e in presets.expand_pack(db, "charts", "movie", None)}
    assert entries["Trending Movies This Week"]["exists"] is True
    assert entries["Most Popular Movies"]["exists"] is False


# ── home titles ───────────────────────────────────────────────────────────

def test_two_home_rows_with_one_name_say_movies_or_shows():
    cols = [{"id": 1, "name": "Trending This Week", "media_type": "movie"},
            {"id": 2, "name": "Trending This Week", "media_type": "show"},
            {"id": 3, "name": "Christmas", "media_type": "movie"},
            {"id": 4, "name": "christmas", "media_type": "show"},
            {"id": 5, "name": "Pixar", "media_type": "movie"}]
    assert coll.home_titles(cols) == {
        1: "Trending movies this week", 2: "Trending shows this week",
        3: "Christmas movies", 4: "christmas shows", 5: "Pixar"}


# ── members in the collection's order ─────────────────────────────────────

def _owned(*rows):
    return [dict(id=i, tmdb_id=t, title=n, release_date=d, rating=r, added_at=a)
            for i, t, n, d, r, a in rows]


OWNED = _owned((1, 11, "Alpha", "2007-03-02", 8.0, "2024-01-01"),
               (2, 12, "Charlie", "1979-05-25", 7.0, "2025-06-01"),
               (3, 13, "Bravo", "2000-10-11", 9.0, "2023-01-01"))


@pytest.mark.parametrize("sort,extra,want", [
    ("release", {}, [2, 3, 1]),
    ("alpha", {}, [1, 3, 2]),
    ("rating", {}, [3, 1, 2]),
    ("added", {}, [2, 1, 3]),
    ("custom", {"order": [13, 12]}, [3, 2, 1]),
])
def test_order_owned(sort, extra, want):
    d = {"sort_order": sort, "definition": dict({"rules": []}, **extra)}
    assert [m["id"] for m in coll.order_owned(d, OWNED)] == want


def test_a_chart_keeps_its_rank():
    d = {"sort_order": "release", "kind": "list", "definition": {"source": "tmdb_chart"}}
    assert [m["id"] for m in coll.order_owned(d, OWNED)] == [1, 2, 3]


def test_a_resolve_saves_the_members_in_the_collections_order(db):
    conn = db._get_connection()
    for mid, title, date in ((1, "Zodiac", "2007-03-02"), (2, "Memento", "1979-05-25"),
                             (3, "Alien", "2000-10-11")):
        conn.execute("INSERT INTO movies (id, server_source, server_id, title, has_file, studio, "
                     "release_date) VALUES (?, 'plex', ?, ?, 1, 'X', ?)",
                     (mid, f"s{mid}", title, date))
        conn.execute("INSERT OR IGNORE INTO studios (name) VALUES ('X')")
        conn.execute("INSERT INTO movie_studios (movie_id, studio_id) "
                     "SELECT ?, id FROM studios WHERE name = 'X'", (mid,))
    conn.commit()
    conn.close()
    cid = db.create_collection_definition("X", definition=_smart("studio", "X"), sort_order="release")
    coll.refresh(db)
    row = next(c for c in coll.read(db)["collections"] if c["id"] == cid)
    assert row["members"] == [2, 3, 1]
    db.update_collection_definition(cid, sort_order="alpha")
    # an edit is resolved again (updated_at moves on the next second)
    conn = db._get_connection()
    conn.execute("UPDATE collection_definitions SET updated_at = datetime('now', '+1 second') "
                 "WHERE id = ?", (cid,))
    conn.commit()
    conn.close()
    coll.refresh(db)
    row = next(c for c in coll.read(db)["collections"] if c["id"] == cid)
    assert row["members"] == [3, 2, 1]


# ── the home layout's collection rows ─────────────────────────────────────

COLS = [{"id": 7, "title": "Christmas"}, {"id": 3, "title": "Trending movies this week"}]


def _ids(layout):
    return [r["id"] for r in layout["rows"]]


def test_home_rows_sit_after_collections_in_server_order():
    out = hl.default_layout(None, COLS)
    ids = _ids(out)
    at = ids.index("collections")
    assert ids[at + 1:at + 3] == ["collection:7", "collection:3"]
    assert all(r["on"] for r in out["rows"] if r["id"].startswith("collection:"))
    labels = {r["id"]: r["label"] for r in hl.catalog(None, COLS)["rows"]}
    assert labels["collection:3"] == "Trending movies this week"


def test_a_profile_can_hide_and_move_one_and_a_switched_off_one_goes():
    arranged = {"rows": [{"id": "collection:3", "style": "large", "on": True},
                         {"id": "continue"},
                         {"id": "collection:7", "on": False}]}
    out = hl.clean(arranged, None, COLS)
    assert out["rows"][:3] == [{"id": "collection:3", "style": "large", "on": True},
                               {"id": "continue", "style": "wide", "on": True},
                               {"id": "collection:7", "style": "standard", "on": False}]
    # collection 7 switched off home: its row just isn't there
    out = hl.normalize(arranged, None, [COLS[1]])
    assert "collection:7" not in _ids(out)
    # a new one comes in on, after the last collection row the profile has
    out = hl.normalize(arranged, None, COLS + [{"id": 9, "title": "Pixar"}])
    ids = _ids(out)
    assert ids.index("collection:9") == ids.index("collection:7") + 1
    assert next(r for r in out["rows"] if r["id"] == "collection:9")["on"] is True


def test_collection_row_ids_are_checked():
    for bad in ("collection:", "collection:x", "collection:1:2", "collections:4"):
        with pytest.raises(hl.LayoutError):
            hl.clean({"rows": [{"id": bad}]}, None, COLS)
    # without cols (an older caller) there are no collection rows at all
    assert not [r for r in hl.default_layout()["rows"] if r["id"].startswith("collection:")]


# ── the routes ────────────────────────────────────────────────────────────

def _client(monkeypatch, db, *, admin):
    from flask import Flask, g

    import api.player as player_api
    monkeypatch.setattr(player_api, "get_video_db", lambda: db)
    monkeypatch.setattr(player_api, "_video_view", lambda: (True, True, False, None))
    monkeypatch.setattr(player_api, "_read_catalog", lambda *a: {
        "movies": [[i, f"M{i}", 2000, None, "PG", None, [], None, 0, 0, None, i, None, None]
                   for i in range(1, 7)],
        "shows": [[i, f"S{i}", 2000, None, "TV-PG", None, [], None, 0, 0, 1, [], 4]
                  for i in range(1, 7)],
        "recent_episodes": [], "youtube": [], "genres": {}})
    import core.player.collections as c_mod
    monkeypatch.setattr(c_mod, "refresh_in_background", lambda d: True)
    app = Flask(__name__)
    app.secret_key = "t"

    @app.before_request
    def _who():
        g.is_admin = admin

    app.register_blueprint(player_api.create_blueprint())
    return app.test_client()


def _saved(db, name, mt, body, members, **kw):
    cid = db.create_collection_definition(name, kind="list", media_type=mt, definition=body, **kw)
    row = db.get_collection_definition(cid)
    db.record_collection_members(cid, media_type=mt, member_ids=members,
                                 def_updated_at=row["updated_at"], library_sig=db.library_signature())
    return cid


def test_route_hands_back_placement_and_home_titles(db, monkeypatch):
    tm = _saved(db, "Trending This Week", "movie",
                {"source": "tmdb_chart", "chart": "trending_movies"}, [1, 2, 3])
    ts = _saved(db, "Trending This Week", "show",
                {"source": "tmdb_chart", "chart": "trending_shows"}, [4, 5, 6])
    fr = _saved(db, "Alien", "movie", {"source": "tmdb_collection", "list_id": 8091}, [4, 5])
    body = _client(monkeypatch, db, admin=False).get("/api/player/collections").get_json()
    by = {c["id"]: c for c in body["collections"]}
    assert by[tm]["home"] and by[ts]["home"] and not by[fr]["home"]
    assert by[fr]["guide"] and not by[tm]["guide"]
    assert by[tm]["home_title"] == "Trending movies this week"
    assert by[ts]["home_title"] == "Trending shows this week"
    assert by[tm]["name"] == "Trending This Week"   # its own name isn't touched
    assert body["home_min"] == 3 and body["can_edit"] is False


def test_placement_route_is_admin_only_and_tri_state(db, monkeypatch):
    cid = _saved(db, "Alien", "movie", {"source": "tmdb_collection", "list_id": 8091}, [1, 2])
    url = f"/api/player/collections/{cid}/placement"
    r = _client(monkeypatch, db, admin=False).put(url, json={"home": True})
    assert r.status_code == 403
    assert db.get_collection_definition(cid)["show_on_home"] is None

    client = _client(monkeypatch, db, admin=True)
    got = client.put(url, json={"home": True, "guide": False}).get_json()
    assert got["home"] is True and got["home_explicit"] is True
    assert got["guide"] is False and got["guide_default"] is True
    got = client.put(url, json={"guide": None}).get_json()
    assert got["guide"] is True and got["guide_explicit"] is False
    assert got["home"] is True   # left out, left alone
    assert client.put(url, json={"home": "yes"}).status_code == 400
    assert client.put("/api/player/collections/999/placement", json={"home": True}).status_code == 404


def test_home_layout_route_has_the_home_collections(db, monkeypatch, tmp_path):
    import api.player as player_api
    from database.player_database import PlayerDatabase
    pdb = PlayerDatabase(database_path=str(tmp_path / "player.db"))
    monkeypatch.setattr(player_api, "player_db", lambda: pdb)
    monkeypatch.setattr(player_api, "_profile", lambda: 1)
    monkeypatch.setattr(player_api, "_home_libraries", lambda: [])
    tm = _saved(db, "Trending This Week", "movie",
                {"source": "tmdb_chart", "chart": "trending_movies"}, [1, 2, 3])
    nolan = _saved(db, "Nolan", "movie", {"source": "static", "tmdb_ids": [1]}, [1])
    client = _client(monkeypatch, db, admin=False)
    body = client.get("/api/player/home-layout").get_json()
    ids = [r["id"] for r in body["layout"]["rows"]]
    assert f"collection:{tm}" in ids and f"collection:{nolan}" not in ids
    db.update_collection_definition(tm, show_on_home=False)
    body = client.get("/api/player/home-layout").get_json()
    assert f"collection:{tm}" not in [r["id"] for r in body["layout"]["rows"]]
