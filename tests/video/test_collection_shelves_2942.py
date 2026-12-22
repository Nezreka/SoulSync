"""the collections page in groups and in the server's own order (#2942)"""

from __future__ import annotations

import pytest
from flask import Flask

from core.video.collections import shelves as S
from database.video_database import VideoDatabase


def _smart(*rules, **kw):
    return {"kind": "smart", "definition": {"rules": [{"field": f, "op": "is", "value": v} for f, v in rules]}, **kw}


def _list(source, **kw):
    return {"kind": "list", "definition": {"source": source, **kw}}


@pytest.mark.parametrize("row, shelf", [
    (_smart(("studio", "A24")), "studios"),
    (_smart(("network", "HBO")), "networks"),
    (_smart(("genre", "Horror")), "genres"),
    (_smart(("decade", 1980)), "decades"),
    (_smart(("director", "Ozu")), "directors"),
    (_smart(("director", "Eastwood"), ("actor", "Eastwood")), "people"),
    (_smart(("resolution", "2160p")), "essentials"),
    (_smart(("genre", "Horror"), ("studio", "A24")), "other"),
    (_smart(("genre", "Horror"), window_start="10-01", window_end="11-01"), "seasonal"),
    (_list("imdb_chart", chart="top"), "charts"),
    (_list("tmdb_union", collections=[1]), "universes"),
    (_list("tmdb_collection", collection_id=1), "franchises"),
    (_list("tmdb_keyword", query="based on comic"), "based_on"),
    (_list("tmdb_keyword", query="heist"), "lists"),
    (_list("trakt_list", url="x"), "lists"),
    (_list("static", tmdb_ids=[1]), "other"),
])
def test_what_a_collection_is_says_where_it_goes(row, shelf):
    assert S.auto_shelf({"name": "Whatever", **row}) == shelf


KNOWN = S.known_names({"genres": ["Science Fiction", "Horror"], "studios": ["A24", "HBO"],
                       "networks": ["HBO", "Caf\u00e9 TV"]})


@pytest.mark.parametrize("name, heading, shelf", [
    ("Horror", None, "genres"),
    ("Science Fiction Movies", None, "genres"),
    ("HBO", None, "networks"),
    ("cafe tv", None, "networks"),
    ("A24", "Studio Collections", "studios"),
    ("Netflix", "Streaming Collections", "streaming"),       # the heading knows better than the name
    ("Oscars Best Picture Winners", None, "awards"),
    ("Best of 1994", None, "decades"),
    ("1980s", None, "decades"),
    ("80s Movies", None, "decades"),
    ("James Bond", None, "other"),
    ("James Bond", "Franchises", "franchises"),
    ("Trending Now", "My favourites", "charts"),             # a heading that says nothing
    ("The Chartist", None, "other"),                         # whole words
])
def test_an_adopted_one_goes_by_its_heading_then_its_name(name, heading, shelf):
    assert S.auto_shelf({"name": name, **_list("static", tmdb_ids=[1])}, heading=heading, known=KNOWN) == shelf


def _col(sid, name, sort=None, count=5, section="Movies", kind="movie", **kw):
    return {"server_id": sid, "name": name, "sort_title": sort, "count": count, "section": section,
            "media_type": kind, "smart": False, **kw}


@pytest.mark.parametrize("col, yes", [
    (_col("1", "Chart Collections", "!010_!Chart Collections", 0), True),
    (_col("1", "Chart Collections", "!010_!Chart Collections", 1), True),
    (_col("1", "Chart Collections", "!010_!Chart Collections", 40), False),    # it has titles
    (_col("1", "Chart Collections", "!010_!x", 0, smart=True), False),
    (_col("1", "Trending", "!010_!000_Trending", 0), False),                   # an empty chart isn't one
    (_col("1", "\u2500\u2500 Studios \u2500\u2500", None, 0), True),
    (_col("1", "=== Genres ===", None, 0), True),
    (_col("1", "Mission: Impossible", None, 0), False),
    (_col("1", "Wow!!", None, 0), False),
    (_col("1", "...And Justice", None, 0), False),
    (_col("1", "Studios", None, 0), False),
])
def test_an_empty_drawn_or_sorted_one_is_a_heading(col, yes):
    assert S.is_heading(col) is yes


LISTING = [
    _col("z", "Alien", None),
    _col("h2", "\u2550\u2550 Studio Collections \u2550\u2550", "!060_!", 0),
    _col("b", "A24", "!060_A24"),
    _col("h1", "Chart Collections", "!020_!", 1),
    _col("a", "Trending", "!020_Trending"),
    _col("s", "Top Shows", "!020_x", section="TV Shows", kind="show"),
]


def test_the_page_can_stand_as_the_server_does():
    out = S.lay_out(LISTING)
    assert [(c["server_id"], c["heading"]) for c in out] == [
        ("h1", None), ("a", "Chart Collections"), ("h2", None), ("b", "Studio Collections"),
        ("z", "Studio Collections"), ("s", None)]             # another library starts over
    assert [c["place"] for c in out] == list(range(6))
    # said by hand: it isn't one, and that one is
    out = S.lay_out(LISTING, {"h2": False, "z": True})
    assert [(c["server_id"], c["heading"]) for c in out if c["section"] == "Movies"] == [
        ("h1", None), ("a", "Chart Collections"), ("h2", "Chart Collections"), ("b", "Chart Collections"), ("z", None)]


class _Source:
    server_name = "plex"

    def __init__(self, cols):
        self.cols, self.asked = cols, 0

    def list_collections(self):
        self.asked += 1
        return [dict(c) for c in self.cols]


@pytest.fixture()
def page(tmp_path, monkeypatch):
    import api.video as videoapi
    from core.video.collections import sync
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    monkeypatch.setattr(videoapi, "_video_db", db)
    source = _Source(LISTING)
    monkeypatch.setattr(sync, "get_collection_source", lambda *a, **k: source)
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    client.db, client.source = db, source
    return client


def _adopted(db, name, sid):
    cid = db.create_collection_definition(name, kind="list", definition={"source": "static", "tmdb_ids": [1]})
    db.record_collection_sync(cid, server_source="plex", server_id=sid, members_sig="x", member_count=3)
    return cid


def _rows(client):
    return {r["name"]: r for r in client.get("/api/video/collections").get_json()["collections"]}


def test_a_group_is_worked_out_and_one_you_choose_wins(page):
    page.db.create_collection_definition("Alien", kind="list", definition={"source": "tmdb_collection", "collection_id": 8091})
    cid = _adopted(page.db, "A24", "b")
    got = _rows(page)
    assert (got["Alien"]["shelf_title"], got["A24"]["auto_shelf"]) == ("Franchises", "other")
    assert page.post("/api/video/collections/order/refresh").get_json() == {"ok": True, "count": 6}
    row = _rows(page)["A24"]
    assert row["auto_shelf"] == "studios" and row["server_heading"] == "Studio Collections"
    assert row["server_section"] == "Movies" and row["server_place"] == 3 and row["member_count"] == 3
    before = row["updated_at"]
    assert page.put(f"/api/video/collections/{cid}", json={"shelf": "  Date   night "}).get_json()["ok"]
    row = _rows(page)["A24"]
    assert (row["shelf"], row["shelf_title"], row["auto_shelf"]) == ("Date night", "Date night", "studios")
    assert row["updated_at"] == before and "definition" not in row
    page.put(f"/api/video/collections/{cid}", json={"shelf": None})
    assert _rows(page)["A24"]["shelf_title"] == "Studios"


def test_many_at_once(page):
    ids = [page.db.create_collection_definition(n) for n in ("One", "Two", "Three")]
    done = page.post("/api/video/collections/bulk", json={"ids": ids[:2], "shelf": "Kids", "enabled": False})
    assert done.get_json() == {"ok": True, "updated": 2}
    got = _rows(page)
    assert [(got[n]["shelf"], got[n]["enabled"]) for n in ("One", "Two", "Three")] == [("Kids", 0), ("Kids", 0), (None, 1)]
    page.post("/api/video/collections/bulk", json={"ids": ids, "shelf": ""})
    assert {r["shelf"] for r in _rows(page).values()} == {None} and _rows(page)["One"]["enabled"] == 0
    for bad in ({}, {"ids": ids}, {"ids": [], "shelf": "x"}, {"ids": ["x"], "shelf": "x"}, {"ids": ids, "enabled": "no"}):
        assert page.post("/api/video/collections/bulk", json=bad).status_code == 400


def test_a_heading_can_be_said_by_hand_and_stays_said(page):
    page.post("/api/video/collections/order/refresh")
    _adopted(page.db, "A24", "b")
    assert page.put("/api/video/collections/headings", json={"server_id": "h2", "heading": False}).get_json()["ok"]
    assert _rows(page)["A24"]["server_heading"] == "Chart Collections"
    assert page.source.asked == 1, "the server isn't asked for that"
    page.post("/api/video/collections/order/refresh")
    assert _rows(page)["A24"]["server_heading"] == "Chart Collections"
    page.put("/api/video/collections/headings", json={"server_id": "h2", "heading": None})
    assert _rows(page)["A24"]["server_heading"] == "Studio Collections"
    order = page.get("/api/video/collections/order").get_json()
    assert order["server"] == "plex" and [c["server_id"] for c in order["collections"] if c["is_heading"]] == ["h1", "h2"]
    assert page.put("/api/video/collections/headings", json={"server_id": "h2", "heading": "yes"}).status_code == 400
    assert page.put("/api/video/collections/headings", json={"server_id": "nope", "heading": True}).get_json() == {"ok": False}


def test_a_server_that_lists_nothing_doesnt_wipe_the_order(page):
    page.post("/api/video/collections/order/refresh")
    page.source.cols = []
    page.post("/api/video/collections/order/refresh")
    assert len(page.get("/api/video/collections/order").get_json()["collections"]) == 6


def test_the_server_view_and_a_finished_sync_keep_the_order_too(page, monkeypatch):
    page.get("/api/video/collections/server")
    assert len(page.db.list_server_collection_order("plex")) == 6
    from core.video.collections import sync, sync_job
    page.source.cols = LISTING[:4]
    monkeypatch.setattr(sync, "run_sync", lambda db, **k: {"ok": False, "error": "down"})
    sync_job.sync_all_with_progress(page.db)
    assert len(page.db.list_server_collection_order("plex")) == 6
    monkeypatch.setattr(sync, "run_sync", lambda db, **k: {"ok": True})
    sync_job.sync_all_with_progress(page.db)
    assert len(page.db.list_server_collection_order("plex")) == 4


def test_a_copy_and_an_export_carry_the_group(page):
    cid = page.db.create_collection_definition("One", shelf="Kids")
    copy = page.db.duplicate_collection_definition(cid)
    assert page.db.get_collection_definition(copy)["shelf"] == "Kids"
    out = page.get("/api/video/collections/export").get_json()
    page.db.delete_collection_definition(cid)
    page.db.delete_collection_definition(copy)
    page.post("/api/video/collections/import", json=out)
    assert {r["shelf"] for r in _rows(page).values()} == {"Kids"}
