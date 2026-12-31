"""anime apart on the video wishlist: while an anime library is usable the
TV tab (kind=show) leaves anime out and kind=anime lists it, by the rule the
public stats already count wished anime episodes by (anime_tmdb_sql): a show
the library has is anime when any of its rows is on the anime side, a show it
hasn't by its stored type. every show is on exactly one tab, and an anime
card is still a show.

the counts follow (show / episode leave anime out, anime / anime_episode
beside them, total unchanged), Clear all and Export each act on their own
tab, and the per-title endpoints take anime by name: the anime key on an add,
scope anime on a remove, refused for a show that isn't anime. with no anime
folder nothing changes.
"""

from __future__ import annotations

import pytest
from flask import Flask, g

from core import permissions as P
from core.video import libraries
from database.video_database import VideoDatabase
from tests.permissions_fixtures import member_perms

TV, ANIME = "/media/tv", "/media/anime"

# in the library: (title, tmdb id, server library, folder its file is in, rating)
LIBRARY = (
    ("Frieren", 209867, "Anime", ANIME, "TV-PG"),
    ("Dandadan", 240411, "Anime", None, "TV-MA"),      # no file: the ticked library says anime
    ("Severance", 95396, "TV Shows", TV, "TV-MA"),
)
# wished: (tmdb id, title, episodes). two in the library, two not (by stored type)
WISHED = (
    (209867, "Frieren", 2),
    (95396, "Severance", 3),
    (777001, "Spy x Family", 1),        # not in the library, stored type anime
    (888001, "Slow Horses", 4),         # not in the library, stored type standard
)
ANIME_TAB = {"Frieren", "Spy x Family"}
TV_TAB = {"Severance", "Slow Horses"}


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
    for n, (title, tmdb, library, folder, rating) in enumerate(LIBRARY):
        show_id = db.upsert_show_tree(server, {
            "server_id": "%s-%d" % (server, n), "title": title, "tmdb_id": tmdb, "library": library,
            "content_rating": rating,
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
    for tmdb, title, n in WISHED:
        db.add_episodes_to_wishlist(tmdb, title, [{"season_number": 1, "episode_number": e + 2}
                                                  for e in range(n)])
    db.add_movie_to_wishlist(603, "The Matrix")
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
        yield app.test_client(), db, as_member
    finally:
        videoapi._video_db = None


def _tab(client, kind):
    out = client.get("/api/video/wishlist?kind=%s&limit=200" % kind).get_json()
    assert out["success"]
    return {i["title"] for i in out["items"]}, out


def test_the_counts_split_anime_out_and_keep_the_total(env):
    _client, db, _as_member = env
    assert db.wishlist_counts() == {"movie": 1, "show": 2, "episode": 7,
                                    "anime": 2, "anime_episode": 3, "total": 11}


def test_with_no_anime_folder_the_counts_are_as_they_were(env):
    _client, db, _as_member = env
    db.set_setting("anime_path", "")
    assert db.wishlist_counts() == {"movie": 1, "show": 4, "episode": 10, "total": 11}


def test_the_counts_endpoint_carries_the_split(env):
    client, _db, _as_member = env
    c = client.get("/api/video/wishlist/counts").get_json()
    assert (c["show"], c["episode"], c["anime"], c["anime_episode"], c["total"]) == (2, 7, 2, 3, 11)


def _a_second_profile_wants(db):
    """profile 2 wants two of profile 1's Frieren episodes (the same rows
    in everyone's view) and one more of its own, and an anime show nobody
    else wants"""
    db.add_episodes_to_wishlist(209867, "Frieren", [{"season_number": 1, "episode_number": e}
                                                    for e in (2, 3, 9)], profile_id=2)
    db.set_show_type_hint(777002, "anime", "user")
    db.add_episodes_to_wishlist(777002, "Mushishi", [{"season_number": 1, "episode_number": 1}],
                                profile_id=2)


def test_everyones_counts_split_anime_out_each_title_once(env):
    """#2517's everyone view: each episode once, whoever wants it, and anime
    apart as in a profile's own counts"""
    client, db, _as_member = env
    _a_second_profile_wants(db)
    assert db.wishlist_counts(profile_id=None) == {"movie": 1, "show": 2, "episode": 7,
                                                   "anime": 3, "anime_episode": 5, "total": 13}
    c = client.get("/api/video/wishlist/counts?everyone=1").get_json()
    assert (c["show"], c["episode"], c["anime"], c["anime_episode"]) == (2, 7, 3, 5)
    # a profile's own stay its own
    assert db.wishlist_counts()["anime_episode"] == 3


def test_everyones_tv_and_anime_each_list_their_own_shows(env):
    client, db, _as_member = env
    _a_second_profile_wants(db)
    tv = client.get("/api/video/wishlist?kind=show&everyone=1&limit=200").get_json()
    anime = client.get("/api/video/wishlist?kind=anime&everyone=1&limit=200").get_json()
    assert tv["everyone"] is True and anime["everyone"] is True
    assert {i["title"] for i in tv["items"]} == TV_TAB
    assert {i["title"] for i in anime["items"]} == ANIME_TAB | {"Mushishi"}
    assert anime["pagination"]["total_count"] == 3
    frieren = next(i for i in anime["items"] if i["title"] == "Frieren")
    assert frieren["kind"] == "show" and frieren["wanted"] == 3
    assert frieren["wanted_by"] == [1, 2]


def _destinations(client, kind):
    out = client.get("/api/video/wishlist/destinations?kind=%s" % kind).get_json()
    assert out["success"]
    return {t["title"] for t in out["titles"]}, {lib["name"] for lib in out["libraries"]}


def test_where_they_go_follows_the_tab(env):
    """#2657's dialog: the TV tab's titles and TV libraries, the Anime tab's
    titles and anime libraries"""
    client, _db, _as_member = env
    titles, libs = _destinations(client, "show")
    assert titles == TV_TAB and "TV" in libs and not libs & {"Anime", "Anime 4K"}
    titles, libs = _destinations(client, "anime")
    assert titles == ANIME_TAB and libs == {"Anime"}       # Anime 4K is off


def test_where_they_go_never_moves_a_show_across_sides(env):
    client, db, _as_member = env
    libs = {lib["builtin"]: lib["id"] for lib in libraries.list_libraries(db, "show") if lib["builtin"]}

    def move(kind, tmdb, builtin):
        return client.post("/api/video/wishlist/destinations",
                           json={"kind": kind, "tmdb_ids": [tmdb], "library_id": libs[builtin]})
    assert move("anime", 209867, "main").status_code == 404
    assert move("show", 95396, "anime").status_code == 404
    ok = move("anime", 777001, "anime")
    assert ok.status_code == 200 and ok.get_json()["changed"] == 1


def test_with_no_anime_folder_where_they_go_lists_every_show(env):
    client, db, _as_member = env
    db.set_setting("anime_path", "")
    titles, libs = _destinations(client, "show")
    assert titles == TV_TAB | ANIME_TAB and "Anime" not in libs
    assert _destinations(client, "anime")[0] == set()


def test_tv_and_anime_each_list_their_own_shows(env):
    client, _db, _as_member = env
    tv, out = _tab(client, "show")
    assert tv == TV_TAB and out["pagination"]["total_count"] == 2
    anime, out = _tab(client, "anime")
    assert anime == ANIME_TAB and out["pagination"]["total_count"] == 2
    # an anime card is still a show, with its episodes under it
    frieren = next(i for i in out["items"] if i["title"] == "Frieren")
    assert frieren["kind"] == "show" and frieren["wanted"] == 2
    assert out["counts"]["anime"] == 2


def test_with_no_anime_folder_tv_lists_every_show(env):
    client, db, _as_member = env
    db.set_setting("anime_path", "")
    assert _tab(client, "show")[0] == TV_TAB | ANIME_TAB
    assert _tab(client, "anime")[0] == set()


def test_a_show_moves_tabs_when_its_type_changes(env):
    """a show not in the library goes by its stored type"""
    client, db, _as_member = env
    db.set_show_type_hint(888001, "anime", "user")
    assert "Slow Horses" in _tab(client, "anime")[0]
    assert "Slow Horses" not in _tab(client, "show")[0]


def test_clear_all_on_tv_leaves_anime_and_the_other_way_round(env):
    client, db, _as_member = env
    out = client.post("/api/video/wishlist/clear", json={"kind": "show"}).get_json()
    assert out["success"] and out["removed"] == 7
    assert db.wishlist_counts() == {"movie": 1, "show": 0, "episode": 0,
                                    "anime": 2, "anime_episode": 3, "total": 4}
    out = client.post("/api/video/wishlist/clear", json={"kind": "anime"}).get_json()
    assert out["removed"] == 3
    assert db.wishlist_counts()["total"] == 1


def _approved_asks(db):
    """an approved request each for an anime show and a tv show on the list"""
    ids = {}
    for tmdb, title in ((209867, "Frieren"), (95396, "Severance")):
        rid, _created = db.add_video_request(profile_id=1, requester_name="Admin", kind="show",
                                             tmdb_id=tmdb, title=title)
        ids[title] = rid
    conn = db._get_connection()
    try:
        conn.execute("UPDATE video_requests SET status='approved'")
        conn.commit()
    finally:
        conn.close()
    return ids


def _removed_notes(db, rid):
    conn = db._get_connection()
    try:
        return conn.execute("SELECT COUNT(*) FROM video_request_events WHERE request_id=? "
                            "AND event_type='wish_removed'", (rid,)).fetchone()[0]
    finally:
        conn.close()


def test_clear_all_stops_only_its_own_tabs_approved_asks(env):
    """#2517: clearing a tab is not wanting it, so its approved asks aren't put
    back. TV's clear covers TV's shows and the Anime tab's the anime ones"""
    client, db, _as_member = env
    ids = _approved_asks(db)
    assert client.post("/api/video/wishlist/clear", json={"kind": "show"}).get_json()["success"]
    assert (_removed_notes(db, ids["Severance"]), _removed_notes(db, ids["Frieren"])) == (1, 0)
    assert client.post("/api/video/wishlist/clear", json={"kind": "anime"}).get_json()["success"]
    assert _removed_notes(db, ids["Frieren"]) == 1


def test_with_no_anime_folder_clear_all_on_tv_stops_every_show_ask(env):
    client, db, _as_member = env
    db.set_setting("anime_path", "")
    ids = _approved_asks(db)
    client.post("/api/video/wishlist/clear", json={"kind": "show"})
    assert (_removed_notes(db, ids["Severance"]), _removed_notes(db, ids["Frieren"])) == (1, 1)


def test_with_no_anime_folder_clear_all_on_tv_clears_every_episode(env):
    client, db, _as_member = env
    db.set_setting("anime_path", "")
    assert client.post("/api/video/wishlist/clear", json={"kind": "anime"}).get_json()["removed"] == 0
    assert client.post("/api/video/wishlist/clear", json={"kind": "show"}).get_json()["removed"] == 10


def test_export_follows_the_tab(env):
    client, db, _as_member = env

    def titles(kind):
        rows = client.get("/api/video/wishlist/export?kind=%s" % kind).get_json()
        return {r["title"] for r in rows}
    assert titles("show") == TV_TAB
    assert titles("anime") == ANIME_TAB
    assert titles("all") == TV_TAB | ANIME_TAB | {"The Matrix"}
    db.set_setting("anime_path", "")
    assert titles("show") == TV_TAB | ANIME_TAB
    assert titles("anime") == set()


def test_an_add_can_name_the_show_anime(env):
    client, db, _as_member = env
    out = client.post("/api/video/wishlist/add", json={
        "anime": {"tmdb_id": 209867, "title": "Frieren"},
        "episodes": [{"season_number": 2, "episode_number": 1}]}).get_json()
    assert out["success"] and out["added"] == 1
    # stored as a show's episode, like any other
    assert db.wishlist_counts()["anime_episode"] == 4
    assert out["counts"]["anime_episode"] == 4


def test_an_add_naming_a_tv_show_anime_is_refused(env):
    client, db, _as_member = env
    r = client.post("/api/video/wishlist/add", json={
        "anime": {"tmdb_id": 95396, "title": "Severance"},
        "episodes": [{"season_number": 2, "episode_number": 1}]})
    assert r.status_code == 400
    assert "on TV, not anime" in r.get_json()["error"]
    assert db.wishlist_counts()["episode"] == 7


def test_an_add_of_a_show_nobody_has_seen_asks_tmdb_first(env, monkeypatch):
    """a show in no library with no stored type: TMDB's answer is stored
    first (what the add does anyway, a moment later), then judged"""
    client, db, _as_member = env
    monkeypatch.setattr("core.video.anime_hint.default_suggest", lambda tmdb: tmdb == 555001)
    ok = client.post("/api/video/wishlist/add", json={
        "anime": {"tmdb_id": 555001, "title": "Kaiju No. 8"},
        "episodes": [{"season_number": 1, "episode_number": 1}]})
    assert ok.status_code == 200 and ok.get_json()["added"] == 1
    assert "Kaiju No. 8" in _tab(client, "anime")[0]
    no = client.post("/api/video/wishlist/add", json={
        "anime": {"tmdb_id": 555002, "title": "The Bear"},
        "episodes": [{"season_number": 1, "episode_number": 1}]})
    assert no.status_code == 400


def test_with_no_anime_folder_an_anime_add_is_refused(env):
    client, db, _as_member = env
    db.set_setting("anime_path", "")
    r = client.post("/api/video/wishlist/add", json={
        "anime": {"tmdb_id": 209867, "title": "Frieren"},
        "episodes": [{"season_number": 2, "episode_number": 1}]})
    assert r.status_code == 400 and "no anime library" in r.get_json()["error"]


def test_a_remove_can_name_the_show_anime(env):
    client, db, _as_member = env
    no = client.post("/api/video/wishlist/remove", json={"scope": "anime", "tmdb_id": 95396})
    assert no.status_code == 400 and db.wishlist_counts()["episode"] == 7
    out = client.post("/api/video/wishlist/remove", json={"scope": "anime", "tmdb_id": 777001}).get_json()
    assert out["success"] and out["removed"] == 1
    assert out["counts"]["anime"] == 1


def test_members_get_the_anime_tab_by_anime_access(env):
    client, _db, as_member = env
    as_member()
    assert _tab(client, "anime")[0] == ANIME_TAB
    # tv off no longer takes anime with it
    as_member(**{"tv.access": False})
    assert _tab(client, "anime")[0] == ANIME_TAB
    assert _tab(client, "show")[0] == set()
    as_member(**{"anime.access": False})
    assert _tab(client, "anime")[0] == set()
    # the anime rating limit holds back anime over it (a card it can't rate goes)
    as_member(**{"anime.max_rating": "PG-13"})
    assert _tab(client, "anime")[0] == {"Frieren"}
    # and tv's own limit no longer does
    as_member(**{"tv.max_rating": "PG-13"})
    assert _tab(client, "anime")[0] == ANIME_TAB
    as_member(**{"movies.access": False})
    assert _tab(client, "anime")[0] == ANIME_TAB


def test_the_public_stats_still_count_wished_anime_episodes_once(env):
    from core.video.stats import video_stats
    _client, db, _as_member = env
    wl = video_stats(db)["wishlist"]
    assert (wl["episodes"], wl["anime_episodes"], wl["total"]) == (7, 3, 11)


def test_the_mcp_wishlist_tool_takes_anime():
    from core.mcp.tools import API_TOOLS, check_args
    tool = next(t for t in API_TOOLS if t.name == "video_wishlist")
    assert check_args(tool, {"kind": "anime"}) is None


def test_the_library_names_mark_the_anime_libraries(env):
    """the wishlist tabs filter by their own libraries: Anime by the anime
    ones, TV by the rest"""
    client, _db, _as_member = env
    names = client.get("/api/video/library/video-libraries").get_json()["libraries"]
    assert {(n["name"], n["anime"]) for n in names if n["kind"] == "show"} == {("TV", False), ("Anime", True)}
