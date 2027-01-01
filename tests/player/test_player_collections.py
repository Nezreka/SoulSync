"""the player's collections shelf: every collection, read at once from what
the sync and a background refresh saved. home used to resolve each collection
on the request inside a 12s budget, newest-edited first, so only the same few
(the director shelves edited last) ever showed."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from api.video.kids import VideoCap
from core.player import collections as coll
import core.video.collections.sync  # noqa: F401 - binds the real resolver before any test patches it
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _movie(db, mid, *, studio="A24", director=None, tmdb=None):
    conn = db._get_connection()
    try:
        conn.execute(
            "INSERT INTO movies (id, server_source, server_id, title, has_file, studio, tmdb_id, "
            "tmdb_collection_id) VALUES (?,?,?,?,1,?,?,?)",
            (mid, "plex", f"srv{mid}", f"Movie {mid}", studio, tmdb or 1000 + mid, 77))
        conn.execute("INSERT OR IGNORE INTO studios (name) VALUES (?)", (studio,))
        conn.execute("INSERT INTO movie_studios (movie_id, studio_id) "
                     "SELECT ?, id FROM studios WHERE name = ?", (mid, studio))
        conn.commit()
    finally:
        conn.close()


def _studio(db, name, studio, *, pinned=False):
    return db.create_collection_definition(
        name, kind="smart", media_type="movie", pinned=pinned,
        definition={"match": "all", "rules": [{"field": "studio", "op": "in", "value": [studio]}]})


@pytest.fixture()
def no_resolving(monkeypatch):
    """the read must never resolve: any call fails the test"""
    import core.video.collections.resolver as resolver

    def boom(*_a, **_k):
        raise AssertionError("the player read resolved a collection")

    monkeypatch.setattr(resolver, "resolve_collection", boom)


def test_read_returns_every_collection_without_resolving(db, monkeypatch):
    """400 collections never fit a 12s resolve. the read now resolves nothing:
    40 collections saved by the refresh all come back, at once."""
    for i in range(1, 41):
        _movie(db, i, studio=f"Studio {i}")
        _movie(db, 100 + i, studio=f"Studio {i}")
        _studio(db, f"Studio {i}", f"Studio {i}")
    assert coll.refresh(db) == 40

    import core.video.collections.resolver as resolver
    calls = []
    monkeypatch.setattr(resolver, "resolve_collection",
                        lambda *a, **k: calls.append(1) or (_ for _ in ()).throw(AssertionError))
    data = coll.read(db)
    assert calls == []
    assert len(data["collections"]) == 40
    assert data["pending"] == 0
    assert {tuple(sorted(c["members"])) for c in data["collections"]} == {
        (i, 100 + i) for i in range(1, 41)}


def test_a_slow_resolve_cannot_shrink_the_read(db, monkeypatch):
    """the old read stopped when its budget ran out, so a slow resolve meant
    a short shelf. a read now takes no time from resolving at all."""
    import time as _time

    for i in range(1, 6):
        _movie(db, i, studio=f"S{i}")
        _studio(db, f"S{i}", f"S{i}")
    coll.refresh(db)
    import core.video.collections.resolver as resolver
    real = resolver.resolve_collection

    def slow(*a, **k):
        _time.sleep(5)
        return real(*a, **k)

    monkeypatch.setattr(resolver, "resolve_collection", slow)
    started = _time.monotonic()
    data = coll.read(db)
    assert _time.monotonic() - started < 2
    assert len(data["collections"]) == 5


def test_never_resolved_is_pending_not_resolved_on_the_read(db, no_resolving):
    _movie(db, 1)
    _studio(db, "A24", "A24")
    data = coll.read(db)
    assert data == {"collections": [], "pending": 1}


def test_an_edit_or_a_new_title_marks_it_pending(db):
    _movie(db, 1)
    cid = _studio(db, "A24", "A24")
    coll.refresh(db)
    assert coll.read(db)["pending"] == 0

    # edited in the studio: resolved again (updated_at moves on the next second)
    conn = db._get_connection()
    try:
        conn.execute("UPDATE collection_definitions SET updated_at = datetime('now', '+1 second') "
                     "WHERE id = ?", (cid,))
        conn.commit()
    finally:
        conn.close()
    assert coll.read(db)["pending"] == 1
    coll.refresh(db)
    assert coll.read(db)["pending"] == 0

    # a title lands: the smart shelf redoes, once the gap has passed
    _movie(db, 2)
    later = datetime.now(timezone.utc).replace(tzinfo=None) + coll.LIBRARY_GAP + timedelta(minutes=1)
    assert coll.read(db, now=later)["pending"] == 1
    assert coll.read(db)["pending"] == 0           # not straight away, an import is many titles
    coll.refresh(db, now=later)
    assert coll.read(db)["collections"][0]["members"] == [1, 2]


def test_a_failed_resolve_keeps_the_last_good_members(db):
    """a chart that fails to fetch tonight still has last night's titles"""
    for i in (1, 2, 3):
        _movie(db, i, tmdb=500 + i)
    cid = db.create_collection_definition(
        "Trending", kind="list", media_type="movie",
        definition={"source": "tmdb_chart", "chart": "trending_movies"})
    coll.refresh(db, list_fetcher=lambda s, r: [{"tmdb_id": 501}, {"tmdb_id": 503}, {"tmdb_id": 9}])
    assert coll.read(db)["collections"][0]["members"] == [1, 3]
    assert coll.read(db)["collections"][0]["missing"] == 1

    later = datetime.now(timezone.utc).replace(tzinfo=None) + coll.REMOTE_MAX_AGE + timedelta(hours=1)
    assert coll.read(db, now=later)["pending"] == 1
    coll.refresh(db, list_fetcher=lambda s, r: [], now=later)   # an outage
    shelf = coll.read(db)["collections"][0]
    assert shelf["id"] == cid and shelf["members"] == [1, 3]


def test_the_nightly_sync_saves_members_for_the_player(db, no_resolving):
    """the sync already resolves every collection: the player reads that, no
    second resolve needed"""
    # sync.py holds its own reference to the real resolver; no_resolving only
    # takes the one the player would call
    from core.video.collections.sync import sync_collection
    from tests.video.test_collections_sync import FakeSource

    _movie(db, 1)
    _movie(db, 2)
    cid = _studio(db, "A24", "A24")
    r = sync_collection(db, db.get_collection_definition(cid), source=FakeSource())
    assert r["ok"]
    data = coll.read(db)
    assert data["pending"] == 0
    assert [(c["name"], c["members"]) for c in data["collections"]] == [("A24", [1, 2])]


def test_disabled_acquire_only_and_off_season_are_not_shown(db):
    _movie(db, 1)
    _studio(db, "On", "A24")
    off = _studio(db, "Off", "A24")
    db.update_collection_definition(off, enabled=False)
    db.create_collection_definition(
        "Grab list", kind="smart", media_type="movie",
        definition={"acquire_only": True, "rules": [{"field": "studio", "op": "in", "value": ["A24"]}]})
    xmas = _studio(db, "Xmas", "A24")
    db.update_collection_definition(xmas, window_start="12-01", window_end="12-31")
    from datetime import date
    # a shelf is only filled in its season, so the day counts here too
    coll.refresh(db, today=date(2026, 12, 10))
    assert [c["name"] for c in coll.read(db, today=date(2026, 12, 10))["collections"]] == ["On", "Xmas"]
    assert [c["name"] for c in coll.read(db, today=date(2026, 7, 1))["collections"]] == ["On"]


# ── the mix ──────────────────────────────────────────────────────────────────

def _c(cid, name, group, n, pinned=False):
    return {"id": cid, "name": name, "group": group, "members": list(range(n)),
            "pinned": pinned, "media_type": "movie"}


def test_home_order_is_pinned_then_a_mix_not_a_wall_of_people():
    cols = [
        _c(1, "Peter Jackson", "people", 14), _c(2, "James Cameron", "people", 14),
        _c(3, "Christopher Nolan", "people", 16), _c(4, "Steven Spielberg", "people", 28),
        _c(5, "Universal", "studio", 216), _c(6, "A24", "studio", 49),
        _c(7, "Marvel Cinematic Universe", "franchise", 50), _c(8, "Star Wars Saga", "franchise", 10),
        _c(9, "Netflix", "network", 97), _c(10, "Top Rated 250", "chart", 163),
        _c(11, "IMDb Top 250", "chart", 3, pinned=True), _c(12, "Broque's Recs", "people", 19, pinned=True),
        _c(13, "Tiny", "franchise", 1),
    ]
    order = [c["name"] for c in coll.home_order(cols)]
    assert order[:2] == ["Broque's Recs", "IMDb Top 250"]
    assert order[2:7] == ["Marvel Cinematic Universe", "Top Rated 250", "Universal", "Netflix",
                          "Steven Spielberg"]
    assert order[-1] == "Tiny"                       # a shelf of one goes last
    # while every kind still has shelves left, no kind comes twice in a row
    groups = [c["group"] for c in coll.home_order(cols)[2:7]]
    assert len(set(groups)) == 5
    assert len(order) == len(cols)


@pytest.mark.parametrize("row,group", [
    ({"kind": "smart", "definition": {"rules": [{"field": "director", "value": "Nolan"}]}}, "people"),
    ({"kind": "smart", "definition": {"rules": [{"field": "actor", "value": ""}], "include": [1]}}, "people"),
    ({"kind": "smart", "definition": {"rules": [{"field": "studio", "value": ["A24"]}]}}, "studio"),
    ({"kind": "smart", "definition": {"rules": [{"field": "network", "value": ["HBO"]}]}}, "network"),
    ({"kind": "smart", "definition": {"rules": [{"field": "genre", "value": ["Drama"]}]}}, "other"),
    ({"kind": "list", "definition": {"source": "tmdb_chart", "chart": "top_movies"}}, "chart"),
    ({"kind": "list", "definition": {"source": "imdb_chart", "chart": "top"}}, "chart"),
    ({"kind": "list", "definition": {"source": "tmdb_collection", "collection_id": 10}}, "franchise"),
    ({"kind": "list", "definition": {"source": "tmdb_union", "keywords": ["mcu"]}}, "franchise"),
    ({"kind": "list", "definition": {"source": "tmdb_keyword", "query": "christmas"}}, "theme"),
    ({"kind": "list", "definition": {"source": "trakt_list", "url": "x"}}, "list"),
])
def test_group_of(row, group):
    assert coll.group_of(row) == group


# ── the route ────────────────────────────────────────────────────────────────

def _app(monkeypatch, db, view):
    from flask import Flask

    import api.player as player_api
    monkeypatch.setattr(player_api, "get_video_db", lambda: db)
    monkeypatch.setattr(player_api, "_video_view", lambda: view)
    monkeypatch.setattr(player_api, "_read_catalog", lambda *a: {
        "movies": [[1, "A", 2000, None, "PG", None, [], None, 0, 0, None, 1, None, None],
                   [2, "B", 2001, None, "R", None, [], None, 0, 0, None, 2, None, None],
                   [3, "C", 2002, None, "PG", None, [], None, 0, 0, None, 3, None, None]],
        "shows": [], "recent_episodes": [], "youtube": [], "genres": {}})
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(player_api.create_blueprint())
    return app.test_client()


def test_route_keeps_the_kids_cap_and_orders_what_the_profile_sees(db, monkeypatch, no_resolving):
    import core.player.collections as c_mod
    spawned = []
    monkeypatch.setattr(c_mod, "refresh_in_background", lambda d: spawned.append(d) or True)
    _movie(db, 1, studio="Big")
    _movie(db, 2, studio="Big")
    _movie(db, 3, studio="Big")
    db.create_collection_definition(
        "Big", kind="smart", media_type="movie",
        definition={"rules": [{"field": "studio", "op": "in", "value": ["Big"]}]})
    late = db.create_collection_definition(
        "Late night", kind="list", media_type="movie", pinned=True,
        definition={"source": "static", "tmdb_ids": [1002]})
    db.record_collection_members(late, media_type="movie", member_ids=[2],
                                 def_updated_at=db.get_collection_definition(late)["updated_at"],
                                 library_sig=db.library_signature())
    big = [d for d in db.list_collection_definitions() if d["name"] == "Big"][0]
    db.record_collection_members(big["id"], media_type="movie", member_ids=[1, 2, 3],
                                 def_updated_at=big["updated_at"], library_sig=db.library_signature())

    # PG-13 cap: movie 2 (R) is hidden, so "Late night" has nothing and is gone
    client = _app(monkeypatch, db, (True, False, False, VideoCap(movie=13)))
    body = client.get("/api/player/collections").get_json()
    assert [(c["name"], c["members"]) for c in body["collections"]] == [("Big", [1, 3])]
    assert body["pending"] == 0 and spawned == []

    # no cap: the pinned shelf leads
    client = _app(monkeypatch, db, (True, True, False, None))
    body = client.get("/api/player/collections").get_json()
    assert [c["name"] for c in body["collections"]] == ["Late night", "Big"]


def test_route_starts_a_background_resolve_and_answers_at_once(db, monkeypatch, no_resolving):
    import core.player.collections as c_mod
    spawned = []
    monkeypatch.setattr(c_mod, "refresh_in_background", lambda d: spawned.append(d) or True)
    _movie(db, 1)
    _studio(db, "A24", "A24")
    client = _app(monkeypatch, db, (True, True, False, None))
    body = client.get("/api/player/collections").get_json()
    assert {k: body[k] for k in ("success", "collections", "pending")} == {
        "success": True, "collections": [], "pending": 1}
    assert spawned == [db]


def test_one_background_refresh_at_a_time(db, monkeypatch):
    gate = threading.Event()
    ran = []

    def slow_refresh(d, **_k):
        ran.append(d)
        gate.wait(5)
        return 0

    monkeypatch.setattr(coll, "refresh", slow_refresh)
    threads = []

    def spawn(d):
        t = threading.Thread(target=coll._run, args=(d,), daemon=True)
        threads.append(t)
        t.start()

    monkeypatch.setattr(coll, "_spawn", spawn)
    assert coll.refresh_in_background(db) is True
    assert coll.refresh_in_background(db) is False
    gate.set()
    for t in threads:
        t.join(5)
    assert len(ran) == 1
    assert coll.refresh_in_background(db) is True    # free again once it's done
    for t in threads:
        t.join(5)


def test_route_orders_on_what_the_profile_can_see(db, monkeypatch, no_resolving):
    """a shelf the cap cuts down to one title goes behind the full ones, the
    same as a shelf of one would"""
    import core.player.collections as c_mod
    monkeypatch.setattr(c_mod, "refresh_in_background", lambda d: True)
    for mid in (1, 2, 3, 4, 5):
        _movie(db, mid, studio="X")
    sig = db.library_signature()
    for name, members in (("Grown up", [3, 4, 5]), ("Family", [1, 2])):
        did = db.create_collection_definition(
            name, kind="smart", media_type="movie",
            definition={"rules": [{"field": "studio", "op": "in", "value": ["X"]}]})
        db.record_collection_members(did, media_type="movie", member_ids=members,
                                     def_updated_at=db.get_collection_definition(did)["updated_at"],
                                     library_sig=sig)
    rows = [[i, f"M{i}", 2000, None, "R" if i in (4, 5) else "PG", None, [], None, 0, 0, None, i,
             None, None] for i in (1, 2, 3, 4, 5)]
    catalog = {"movies": rows, "shows": [], "recent_episodes": [], "youtube": [], "genres": {}}
    client = _app(monkeypatch, db, (True, False, False, None))
    monkeypatch.setattr("api.player._read_catalog", lambda *a: catalog)
    # everything visible: the bigger shelf leads
    assert [c["name"] for c in client.get("/api/player/collections").get_json()["collections"]] == [
        "Grown up", "Family"]
    # a PG-13 cap leaves "Grown up" one title, so it drops behind
    monkeypatch.setattr("api.player._video_view", lambda: (True, False, False, VideoCap(movie=13)))
    body = client.get("/api/player/collections").get_json()
    assert [(c["name"], c["members"]) for c in body["collections"]] == [
        ("Family", [1, 2]), ("Grown up", [3])]
