"""the anime side of the library: the shows the Anime tab lists, and the ones
Shows stops listing.

anime is a side of its own and still a show underneath. a show with a library
(the folder its files sit in, stamped after each scan) is on Anime when that
library is Anime or Anime 4K, else on Shows. a show with no library (no files
yet) is on Anime when its routing type says anime: set by hand, else a server
library ticked anime. every show is on exactly one side. with no anime folder
there is no anime library and no anime side: Shows lists every show.
"""

from __future__ import annotations

import pytest

from core.video import libraries
from core.video import library_manager as lm
from database.video_database import VideoDatabase

TV, ANIME, ANIME_4K = "/media/tv", "/media/anime", "/media/anime-4k"

# (title, tmdb id, server library, folder its file sits in or None, set by hand)
SHOWS = (
    ("Frieren", 209867, "Anime", ANIME, None),          # files in the anime folder
    ("Chainsaw Man", 114410, "Anime", ANIME_4K, None),   # files in the anime 4k folder
    ("Severance", 95396, "TV Shows", TV, None),
    ("BLUE LOCK", 137009, "TV Shows", TV, "anime"),      # anime by hand, files still in tv
    ("Dandadan", 240411, "Anime", None, None),           # no files: ticked library says anime
    ("Arcane", 94605, "TV Shows", None, None),
    ("Hand Typed", 555001, "TV Shows", None, "anime"),   # no files: set by hand
    ("Obscure OVA", None, "Anime", None, None),          # no tmdb id: judged by its own row
)
ANIME_SIDE = {"Frieren", "Chainsaw Man", "Dandadan", "Hand Typed", "Obscure OVA"}
SHOWS_SIDE = {"Severance", "BLUE LOCK", "Arcane"}


@pytest.fixture(autouse=True)
def _ask_every_time(monkeypatch):
    """the page keeps whether there is an anime side a few seconds; these
    switch the anime folder and look straight away"""
    monkeypatch.setattr(lm, "_SIDE_TTL", 0.0, raising=False)


@pytest.fixture(params=["plex", "jellyfin"])
def world(request, tmp_path):
    """an install with an anime folder and Anime 4K on, scanned from ``server``"""
    server = request.param
    lm.forget()
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_setting("anime_4k_path", ANIME_4K)
    db.set_setting("anime_4k_enabled", "1")
    db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    for n, (title, tmdb, library, folder, hand) in enumerate(SHOWS):
        tree = {"server_id": "%s-%d" % (server, n), "title": title, "library": library,
                "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1, "title": "E1"}]}]}
        if tmdb:
            tree["tmdb_id"] = tmdb
        show_id = db.upsert_show_tree(server, tree)
        conn = db._get_connection()
        try:
            if hand:
                conn.execute("UPDATE shows SET series_type=? WHERE id=?", (hand, show_id))
            if folder:
                ep = conn.execute("SELECT id FROM episodes WHERE show_id=?", (show_id,)).fetchone()[0]
                conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes) VALUES (?,?,?)",
                             (ep, "%s/%s/Season 01/S01E01.mkv" % (folder, title), 1000))
                conn.execute("UPDATE episodes SET has_file=1 WHERE id=?", (ep,))
            conn.commit()
        finally:
            conn.close()
    libraries.attribute_files(db)
    yield db, server
    lm.forget()


def _side(db, kind, **args):
    return {r["title"] for r in lm.titles(db, kind, args)["items"]}


def test_every_show_sits_on_exactly_one_side(world):
    db, _server = world
    anime, shows = _side(db, "anime"), _side(db, "shows")
    assert anime == ANIME_SIDE
    assert shows == SHOWS_SIDE
    assert not anime & shows and anime | shows == {s[0] for s in SHOWS}


def test_an_anime_row_is_still_a_show(world):
    db, _server = world
    rows = lm.titles(db, "anime", {})
    assert rows["kind"] == "anime"
    assert {r["kind"] for r in rows["items"]} == {"show"}
    assert all(r["anime"] for r in rows["items"])


def test_with_no_anime_folder_there_is_no_anime_side(world):
    """no anime library: no Anime tab, and Shows lists every show, a show
    set to anime by hand included. the summed-up rows are not rebuilt: the
    side is asked per request"""
    db, _server = world
    assert _side(db, "anime") == ANIME_SIDE
    db.set_setting("anime_path", "")
    assert db.anime_side_on() is False
    assert _side(db, "anime") == set()
    assert _side(db, "shows") == {s[0] for s in SHOWS}
    db.set_setting("anime_path", ANIME)
    assert db.anime_side_on() is True and _side(db, "shows") == SHOWS_SIDE


def test_filters_counts_and_select_all_stay_on_their_side(world):
    db, _server = world
    assert _side(db, "anime", search="an") == {"Chainsaw Man", "Dandadan", "Hand Typed"}
    assert _side(db, "shows", search="an") == {"Arcane", "Severance"}
    assert _side(db, "shows", needs="not_owned") == {"Arcane"}
    assert _side(db, "anime", needs="not_owned") == {"Dandadan", "Hand Typed", "Obscure OVA"}
    anime = lm.facets(db, "anime")
    shows = lm.facets(db, "shows")
    assert (anime["kind"], anime["titles"], anime["owned"], anime["needs"]["not_owned"]) == ("anime", 5, 2, 3)
    assert (shows["kind"], shows["titles"], shows["owned"], shows["needs"]["not_owned"]) == ("shows", 3, 2, 1)
    assert len(lm.title_ids(db, "anime")) == 5 and len(lm.title_ids(db, "shows")) == 3


def test_the_files_view_follows_the_side(world):
    db, _server = world
    anime = {f["title"] for f in lm.files(db, {"kind": "anime"})["items"]}
    shows = {f["title"] for f in lm.files(db, {"kind": "shows"})["items"]}
    assert anime == {"Frieren", "Chainsaw Man"} and shows == {"Severance", "BLUE LOCK"}
    assert lm.files(db, {"kind": "anime"})["kind"] == "anime"
    # a title's own files (the title sheet asks by kind and id) whichever side it is on
    conn = db._get_connection()
    try:
        frieren = conn.execute("SELECT id FROM shows WHERE title='Frieren'").fetchone()[0]
    finally:
        conn.close()
    own = lm.files(db, {"kind": "shows", "title_id": str(frieren)})["items"]
    assert [f["title"] for f in own] == ["Frieren"]
    db.set_setting("anime_path", "")
    assert lm.files(db, {"kind": "anime"})["items"] == []
    assert len(lm.files(db, {"kind": "shows"})["items"]) == 4


def test_a_write_moves_a_show_between_sides(world):
    """a show's files move into the anime folder: once attributed and
    refreshed (as a write through the manager does), it is on Anime"""
    db, _server = world
    assert "Severance" in _side(db, "shows")
    conn = db._get_connection()
    try:
        conn.execute("UPDATE media_files SET relative_path=REPLACE(relative_path, ?, ?) "
                     "WHERE relative_path LIKE ?", (TV + "/Severance", ANIME + "/Severance", TV + "/Severance%"))
        sid = conn.execute("SELECT id FROM shows WHERE title='Severance'").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    libraries.attribute_files(db)
    lm.refresh(db, "show", [sid])
    assert "Severance" in _side(db, "anime") and "Severance" not in _side(db, "shows")


def test_the_members_query_splits_in_sql_the_same_way(world):
    """query_library learns the anime side, so the member path and the
    manager never disagree: plain kind='shows' leaves anime out while there
    is an anime side, and is every show again without one"""
    db, server = world

    def q(kind, **kw):
        return {i["title"] for i in db.query_library(kind, limit=500, **kw)["items"]}
    assert q("anime") == ANIME_SIDE
    assert q("shows") == SHOWS_SIDE
    assert q("anime", server_source=server) == ANIME_SIDE
    assert q("shows", server_source=server) == SHOWS_SIDE
    assert db.query_library("anime")["pagination"]["total_count"] == 5
    assert db.query_library("shows")["pagination"]["total_count"] == 3
    db.set_setting("anime_path", "")
    assert q("anime") == set() and q("shows") == {s[0] for s in SHOWS}


def _client(db):
    import api.video as videoapi
    from flask import Flask
    videoapi._video_db = db
    app = Flask(__name__)

    @app.before_request
    def _stamp():
        from flask import g
        g.is_admin = True
        g.profile_id = 1

    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client()


def test_the_manager_api_serves_the_anime_side(world, monkeypatch):
    db, server = world
    monkeypatch.setattr("core.video.sources.resolve_video_server", lambda: server)
    client = _client(db)
    rows = client.get("/api/video/manager/titles?kind=anime").get_json()
    assert rows["success"] and {r["title"] for r in rows["items"]} == ANIME_SIDE
    facets = client.get("/api/video/manager/facets?kind=anime").get_json()
    assert facets["anime_side"] is True and facets["titles"] == 5
    # each side's library pick lists its own libraries
    assert [x["name"] for x in facets["libraries"]] == ["Anime", "Anime 4K"]
    shows = client.get("/api/video/manager/facets?kind=shows").get_json()
    assert [x["name"] for x in shows["libraries"]] == ["TV"] and shows["titles"] == 3
    assert client.get("/api/video/manager/facets?kind=movies").get_json()["anime_side"] is True
    ids = client.get("/api/video/manager/ids?kind=anime").get_json()["ids"]
    assert len(ids) == 5
    db.set_setting("anime_path", "")
    off = client.get("/api/video/manager/facets?kind=shows").get_json()
    assert off["anime_side"] is False and off["titles"] == 8


def test_a_page_turn_on_either_side_asks_the_database_nothing(world, monkeypatch):
    """whether there is an anime side is kept a few seconds like the active
    server, so a page turn, filter or sort still answers from memory"""
    from tests.video.test_library_manager_speed import _count_queries
    db, _server = world
    monkeypatch.setattr(lm, "_SIDE_TTL", 15.0, raising=False)
    for kind in ("anime", "shows"):
        lm.titles(db, kind, {})
        lm.facets(db, kind)
    # the display names (#2367) and the overlay ledger (#2492) are read on
    # every list by design; this pins the anime side's own reads
    monkeypatch.setattr("core.video.display_titles.lookup", lambda conn, kind, mode=None: {})
    monkeypatch.setattr(lm, "_mark_overlays", lambda db, kind, items: None)
    seen = _count_queries(db, monkeypatch)
    for kind in ("anime", "shows"):
        lm.titles(db, kind, {"page": "2", "limit": "2"})
        lm.titles(db, kind, {"sort": "added", "search": "a"})
        lm.facets(db, kind)
    assert seen == []


def test_the_anime_side_reads_the_names_kept_for_shows(world, monkeypatch):
    """the names a title is shown and found by (#2367) are kept per kind. the
    anime side lists shows, so it reads the show names, never a movie's that
    shares the tmdb number"""
    db, _server = world
    monkeypatch.setattr("core.video.display_titles.maybe_backfill", lambda *a, **k: None, raising=False)
    db.set_setting("library_title", "original")
    conn = db._get_connection()
    try:
        conn.executemany("INSERT INTO video_title_names (kind, tmdb_id, original, regional, fetched_at) "
                         "VALUES (?, 209867, ?, '{}', 0)",
                         [("show", "Sousou no Frieren"), ("movie", "Some Film")])
        conn.commit()
    finally:
        conn.close()
    lm.forget()
    assert _side(db, "anime", search="sousou") == {"Frieren"}
    assert _side(db, "anime", search="some film") == set()


def test_the_watch_party_picker_searches_anime_too(world, monkeypatch):
    """the watch-party picker asked for movies and shows by name; with shows
    leaving anime out it asks for anime as a third pass, so an owned anime
    title can still be nominated, once, as a show"""
    db, server = world
    monkeypatch.setattr("core.video.sources.resolve_video_server", lambda: server)
    client = _client(db)

    def picked(q):
        return [(r["kind"], r["title"]) for r in client.get("/api/video/watch/library?q=" + q).get_json()["results"]]
    assert picked("frieren") == [("show", "Frieren")]
    assert picked("severance") == [("show", "Severance")]
    # each once: Chainsaw Man from the anime pass, Severance from shows
    assert sorted(picked("an")) == [("show", "Chainsaw Man"), ("show", "Severance")]
    db.set_setting("anime_path", "")
    assert picked("frieren") == [("show", "Frieren")]


def test_the_mcp_library_tool_takes_anime():
    from core.mcp.tools import API_TOOLS, build_request, check_args
    tool = next(t for t in API_TOOLS if t.name == "video_library")
    assert check_args(tool, {"kind": "anime"}) is None
    assert check_args(tool, {"kind": "shows"}) is None
    assert build_request(tool, {"kind": "anime"})[:3] == ("GET", "/api/v1/video/library", {"kind": "anime"})
