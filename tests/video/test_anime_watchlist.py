"""anime apart on the video watchlist: while an anime library is usable the
Shows tab (kind=show) leaves anime out and kind=anime lists it. a follow is on
a side by its TMDB id (anime_tmdb_sql, as its wishlist rows are); an airing
library show the list adds by itself is judged by its own library row on the
active server (anime_side_sql). every show is on exactly one tab, and an
anime row is still a show.

the split lives in the list and the counts, never in _effective_shows: the
airing-schedule refresh reads that too and must keep every show. the counts
mirror the list exactly (show leaves anime out, anime beside it, total
unchanged), and the per-title endpoints take kind=anime, refused for a show
that isn't anime. with no anime folder nothing changes.
"""

from __future__ import annotations

import pytest
from flask import Flask, g

from core import permissions as P
from core.video import libraries
from database.video_database import VideoDatabase
from tests.permissions_fixtures import member_perms

TV, ANIME = "/media/tv", "/media/anime"

# in the library: (title, tmdb id, server library, folder its file is in, status, rating)
LIBRARY = (
    ("Frieren", 209867, "Anime", ANIME, "Returning Series", "TV-PG"),
    ("Dandadan", 240411, "Anime", None, "Returning Series", "TV-MA"),    # muted below
    ("Kaiju No. 8", 207468, "Anime", None, "Returning Series", "TV-MA"),  # ticked library: anime
    ("Severance", 95396, "TV Shows", TV, "Returning Series", "TV-MA"),
    ("The Bear", 136315, "TV Shows", TV, "Ended", "TV-MA"),              # ended: not listed
)
ANIME_TAB = {"Frieren", "Kaiju No. 8", "Spy x Family"}
SHOWS_TAB = {"Severance", "Slow Horses"}


@pytest.fixture(params=["plex", "jellyfin"])
def env(request, tmp_path, monkeypatch):
    import api.video as videoapi
    import core.video.sources as sources
    server = request.param
    monkeypatch.setattr(sources, "resolve_video_server", lambda: server)
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    for n, (title, tmdb, library, folder, status, rating) in enumerate(LIBRARY):
        show_id = db.upsert_show_tree(server, {
            "server_id": "%s-%d" % (server, n), "title": title, "tmdb_id": tmdb, "library": library,
            "status": status, "content_rating": rating,
            "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1, "title": "E1"}]}]})
        if folder:
            conn = db._get_connection()
            try:
                ep = conn.execute("SELECT id FROM episodes WHERE show_id=?", (show_id,)).fetchone()[0]
                conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes) VALUES (?,?,1)",
                             (ep, "%s/%s/S01E01.mkv" % (folder, title)))
                conn.execute("UPDATE episodes SET has_file=1 WHERE id=?", (ep,))
                conn.commit()
            finally:
                conn.close()
    libraries.attribute_files(db)
    db.set_show_type_hint(777001, "anime", "user")
    db.set_show_type_hint(888001, "standard", "user")
    db.add_to_watchlist("show", 777001, "Spy x Family")         # not in the library: anime by type
    db.add_to_watchlist("show", 888001, "Slow Horses")          # not in the library: a show
    db.add_to_watchlist("show", 95396, "Severance")             # in the library and airing
    db.add_to_watchlist("person", 287, "Brad Pitt")
    db.add_to_watchlist("show", 240411, "Dandadan")
    db.remove_from_watchlist("show", 240411)                    # muted
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    persona = {}

    @app.before_request
    def _persona():
        for k, v in persona.items():
            setattr(g, k, v)

    def as_member(**changes):
        persona.clear()
        persona.update({"profile_id": 1, "is_admin": False, "profile_name": "Maya",
                        "can_download": True, "allowed_sides": "both",
                        "perms": member_perms("adult", **changes), "perms_source": "template"})

    persona.update({"profile_id": 1, "is_admin": True, "profile_name": "Admin",
                    "perms": P.admin_map(), "perms_source": "admin"})
    try:
        yield app.test_client(), db, server, as_member
    finally:
        videoapi._video_db = None


def _titles(rows):
    return {r["title"] for r in rows}


def _tab(client, kind, **args):
    q = "&".join("%s=%s" % kv for kv in args.items())
    out = client.get("/api/video/watchlist?kind=%s&limit=200&%s" % (kind, q)).get_json()
    assert out["success"]
    return _titles(out["items"]), out


def test_shows_and_anime_each_list_their_own(env):
    _client, db, server, _as_member = env
    assert _titles(db.list_watchlist("anime", server_source=server)) == ANIME_TAB
    assert _titles(db.list_watchlist("show", server_source=server)) == SHOWS_TAB
    # no kind is still every show
    every = db.list_watchlist(server_source=server)
    assert _titles(r for r in every if r["kind"] == "show") == ANIME_TAB | SHOWS_TAB
    # an anime row is still a show
    assert {r["kind"] for r in db.list_watchlist("anime", server_source=server)} == {"show"}


def test_the_counts_mirror_the_list(env):
    _client, db, server, _as_member = env
    counts = db.watchlist_counts(server_source=server)
    assert counts == {"show": 2, "anime": 3, "person": 1, "studio": 0, "total": 6}
    for kind in ("show", "anime", "person", "studio"):
        assert counts[kind] == len(db.list_watchlist(kind, server_source=server))


def test_with_no_anime_folder_nothing_splits(env):
    _client, db, server, _as_member = env
    db.set_setting("anime_path", "")
    assert _titles(db.list_watchlist("show", server_source=server)) == ANIME_TAB | SHOWS_TAB
    assert db.list_watchlist("anime", server_source=server) == []
    assert db.watchlist_counts(server_source=server) == {"show": 5, "person": 1, "studio": 0, "total": 6}


def test_the_airing_schedule_refresh_still_reads_every_show(env):
    """the split is in the list, not in _effective_shows"""
    _client, db, server, _as_member = env
    titles = {r["title"] for r in db.watchlist_continuing_shows(server_source=server)}
    assert titles == {"Frieren", "Kaiju No. 8", "Severance"}


def test_a_follow_goes_by_its_tmdb_id_an_airing_row_by_itself(env):
    """a followed show the library has: any of its rows on the anime side
    makes it anime, like its wishlist rows. an airing row nobody followed:
    its own row decides"""
    _client, db, server, _as_member = env
    db.add_to_watchlist("show", 207468, "Kaiju No. 8")
    assert "Kaiju No. 8" in _titles(db.list_watchlist("anime", server_source=server))
    db.set_show_type_hint(888001, "anime", "user")
    assert "Slow Horses" in _titles(db.list_watchlist("anime", server_source=server))
    assert db.watchlist_counts(server_source=server)["anime"] == 4


def test_the_counts_keep_mirroring_a_twin_row(tmp_path):
    """two library rows sharing one TMDB id, one in each side's folder: the
    list keeps the first by name, and so do the counts"""
    db = VideoDatabase(database_path=str(tmp_path / "video.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection("plex", "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    for n, (title, folder) in enumerate((("Twin A", ANIME), ("Twin B", TV))):
        sid = db.upsert_show_tree("plex", {
            "server_id": "t-%d" % n, "title": title, "tmdb_id": 600100, "library": "TV Shows",
            "status": "Continuing", "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1}]}]})
        conn = db._get_connection()
        try:
            ep = conn.execute("SELECT id FROM episodes WHERE show_id=?", (sid,)).fetchone()[0]
            conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes) VALUES (?,?,1)",
                         (ep, "%s/%s/S01E01.mkv" % (folder, title)))
            conn.commit()
        finally:
            conn.close()
    libraries.attribute_files(db)
    counts = db.watchlist_counts()
    assert counts["anime"] == len(db.list_watchlist("anime")) == 1
    assert counts["show"] == len(db.list_watchlist("show")) == 0


def test_the_page_answers_each_tab_with_its_own_facets(env):
    client, _db, _server, _as_member = env
    anime, out = _tab(client, "anime")
    assert anime == ANIME_TAB
    assert out["facets"]["all"] == 3 and out["facets"]["unowned"] == 1
    assert out["counts"]["anime"] == 3 and out["counts"]["show"] == 2
    shows, out = _tab(client, "show")
    assert shows == SHOWS_TAB and out["facets"]["all"] == 2
    # the show chips and the most-missing sort work on the Anime tab too
    assert _tab(client, "anime", filter="unowned")[0] == {"Spy x Family"}
    assert _tab(client, "anime", sort="missing")[1]["pagination"]["total_count"] == 3


def test_the_grouped_list_has_anime_beside_shows(env):
    client, db, _server, _as_member = env
    out = client.get("/api/video/watchlist").get_json()
    assert _titles(out["shows"]) == SHOWS_TAB and _titles(out["anime"]) == ANIME_TAB
    db.set_setting("anime_path", "")
    out = client.get("/api/video/watchlist").get_json()
    assert _titles(out["shows"]) == SHOWS_TAB | ANIME_TAB and "anime" not in out


def test_the_counts_endpoint_carries_the_split(env):
    client, _db, _server, _as_member = env
    c = client.get("/api/video/watchlist/counts").get_json()
    assert (c["show"], c["anime"], c["person"], c["total"]) == (2, 3, 1, 6)


def test_kind_anime_on_add_remove_and_check(env):
    client, db, server, _as_member = env
    out = client.post("/api/video/watchlist/check", json={"kind": "anime", "tmdb_ids": [777001, 209867]}).get_json()
    assert out["results"] == {"777001": True, "209867": True}
    # kind=show still answers for any show, anime included (cards ask that way)
    out = client.post("/api/video/watchlist/check", json={"kind": "show", "tmdb_ids": [777001, 95396]}).get_json()
    assert out["results"] == {"777001": True, "95396": True}
    out = client.post("/api/video/watchlist/remove", json={"kind": "anime", "tmdb_id": 777001}).get_json()
    assert out["success"] and "Spy x Family" not in _titles(db.list_watchlist("anime", server_source=server))
    out = client.post("/api/video/watchlist/add", json={"kind": "anime", "tmdb_id": 777001,
                                                        "title": "Spy x Family"}).get_json()
    assert out["success"]
    # stored as a show
    assert db.watchlist_states("show")[777001] == "follow"


def test_kind_anime_naming_a_show_that_isnt_is_refused(env):
    client, db, server, _as_member = env
    for path, body in (("check", {"kind": "anime", "tmdb_ids": [95396]}),
                       ("remove", {"kind": "anime", "tmdb_id": 95396}),
                       ("add", {"kind": "anime", "tmdb_id": 888001, "title": "Slow Horses"})):
        r = client.post("/api/video/watchlist/" + path, json=body)
        assert r.status_code == 400 and "on TV, not anime" in r.get_json()["error"], path
    assert "Severance" in _titles(db.list_watchlist("show", server_source=server))
    r = client.post("/api/video/watchlist/check", json={"kind": "anime", "tmdb_ids": [777001, 95396, 888001]})
    assert r.status_code == 400 and r.get_json()["not_anime"] == [95396, 888001]


def test_kind_anime_follow_of_a_show_nobody_has_seen_asks_tmdb_first(env, monkeypatch):
    client, db, server, _as_member = env
    monkeypatch.setattr("core.video.anime_hint.default_suggest", lambda tmdb: tmdb == 555001)
    ok = client.post("/api/video/watchlist/add", json={"kind": "anime", "tmdb_id": 555001, "title": "Dan Da Dan II"})
    assert ok.status_code == 200
    assert "Dan Da Dan II" in _titles(db.list_watchlist("anime", server_source=server))
    no = client.post("/api/video/watchlist/add", json={"kind": "anime", "tmdb_id": 555002, "title": "Shogun"})
    assert no.status_code == 400


def test_with_no_anime_folder_kind_anime_is_refused(env):
    client, db, _server, _as_member = env
    db.set_setting("anime_path", "")
    r = client.post("/api/video/watchlist/check", json={"kind": "anime", "tmdb_ids": [209867]})
    assert r.status_code == 400 and "no anime library" in r.get_json()["error"]
    assert _tab(client, "anime")[0] == set()


def test_members_get_the_anime_tab_by_anime_access(env):
    client, _db, _server, as_member = env
    as_member()
    assert _tab(client, "anime")[0] == ANIME_TAB
    # tv off no longer takes anime with it
    as_member(**{"tv.access": False})
    assert _tab(client, "anime")[0] == ANIME_TAB
    as_member(**{"anime.access": False})
    assert _tab(client, "anime")[0] == set()
    as_member(**{"anime.max_rating": "PG-13"})
    # Frieren is TV-PG; Kaiju No. 8 (TV-MA) and the unrated follow are held back
    assert _tab(client, "anime")[0] == {"Frieren"}
    # and tv's own limit no longer holds anime
    as_member(**{"tv.max_rating": "PG-13"})
    assert _tab(client, "anime")[0] == ANIME_TAB
    as_member(**{"movies.access": False})
    assert _tab(client, "anime")[0] == ANIME_TAB


def test_the_mcp_follow_tool_takes_anime():
    from core.mcp.tools import API_TOOLS, check_args
    tool = next(t for t in API_TOOLS if t.name == "video_follow")
    assert check_args(tool, {"kind": "anime", "tmdb_id": 1, "title": "x"}) is None
