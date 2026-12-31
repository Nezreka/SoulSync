"""anime held to the anime rows wherever it is seen (PR 3, A-D4 / A-D5 / A-D6 /
A-D14).

the kids layer tells an anime show from a tv show itself (the anime rule on
its library or tmdb id, or the card's own mark) whenever a profile's cap
holds the two apart, so every list and page already on it follows the anime
switch and age. the video gate does the same for a show path when a profile's
tv and anime switches differ: the show the path names decides which switch it
needs, and a show nothing can place is tv's. a profile that can't see anime
gets no anime counts and no anime side, so its Anime tabs, badges and pill go.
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
    ("Dandadan", 240411, "Anime", ANIME, "TV-MA"),
    ("Severance", 95396, "TV Shows", TV, "TV-MA"),
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.video.sources as sources
    monkeypatch.setattr(sources, "resolve_video_server", lambda: "plex")
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection("plex", "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    ids = {}
    for n, (title, tmdb, library, folder, rating) in enumerate(LIBRARY):
        show_id = db.upsert_show_tree("plex", {
            "server_id": "plex-%d" % n, "title": title, "tmdb_id": tmdb, "library": library,
            "content_rating": rating,
            "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1, "title": "E1"}]}]})
        conn = db._get_connection()
        try:
            ep = conn.execute("SELECT id FROM episodes WHERE show_id=?", (show_id,)).fetchone()[0]
            season = conn.execute("SELECT id FROM seasons WHERE show_id=?", (show_id,)).fetchone()[0]
            conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes) VALUES (?,?,1)",
                         (ep, "%s/%s/S01E01.mkv" % (folder, title)))
            conn.execute("UPDATE episodes SET has_file=1 WHERE id=?", (ep,))
            conn.commit()
        finally:
            conn.close()
        ids[title] = {"show": show_id, "episode": ep, "season": season, "tmdb": tmdb}
    libraries.attribute_files(db)
    db.set_show_type_hint(777001, "anime", "user")            # not in the library
    db.add_episodes_to_wishlist(209867, "Frieren", [{"season_number": 1, "episode_number": 2}])
    db.add_episodes_to_wishlist(95396, "Severance", [{"season_number": 1, "episode_number": 2},
                                                     {"season_number": 1, "episode_number": 3}])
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
        yield app.test_client(), db, as_member, ids
    finally:
        videoapi._video_db = None


def _refused_for(resp):
    """the switch a 403 names, else None"""
    if resp.status_code != 403:
        return None
    return (resp.get_json() or {}).get("permission")


def test_an_anime_only_member_opens_an_anime_show_and_not_a_tv_one(env):
    client, db, as_member, ids = env
    as_member(**{"tv.access": False})
    assert client.get("/api/video/detail/show/%d" % ids["Frieren"]["show"]).status_code == 200
    assert _refused_for(client.get("/api/video/detail/show/%d" % ids["Severance"]["show"])) == "tv.access"


def test_a_tv_member_with_anime_off_is_refused_an_anime_show(env):
    client, _db, as_member, ids = env
    as_member(**{"anime.access": False})
    assert _refused_for(client.get("/api/video/detail/show/%d" % ids["Frieren"]["show"])) == "anime.access"
    assert client.get("/api/video/detail/show/%d" % ids["Severance"]["show"]).status_code == 200
    # by tmdb id too: a show in no library, placed by its stored type
    assert _refused_for(client.get("/api/video/tmdb/show/777001")) == "anime.access"
    # the art of an episode or a season goes by its show
    assert _refused_for(client.get("/api/video/poster/season/%d" % ids["Frieren"]["season"])) == "anime.access"
    assert _refused_for(client.get("/api/video/poster/season/%d" % ids["Severance"]["season"])) is None


def test_the_gate_places_a_show_only_when_the_two_switches_differ(env, monkeypatch):
    client, db, as_member, ids = env
    asked = []
    real = db.anime_side_refs

    def counting(**kw):
        asked.append(kw)
        return real(**kw)

    monkeypatch.setattr(db, "anime_side_refs", counting)
    as_member()                                     # tv and anime both on
    assert client.get("/api/video/detail/show/%d" % ids["Frieren"]["show"]).status_code == 200
    assert asked == []
    as_member(**{"anime.access": False})
    assert _refused_for(client.get("/api/video/detail/show/%d" % ids["Frieren"]["show"])) == "anime.access"
    assert asked


def test_the_show_page_holds_anime_to_the_anime_age(env):
    client, _db, as_member, ids = env
    as_member(**{"anime.max_rating": "PG-13"})
    dandadan = client.get("/api/video/detail/show/%d" % ids["Dandadan"]["show"])
    assert dandadan.status_code == 403 and dandadan.get_json()["error"] == "restricted"
    assert client.get("/api/video/detail/show/%d" % ids["Severance"]["show"]).status_code == 200
    as_member(**{"tv.max_rating": "PG-13"})
    assert client.get("/api/video/detail/show/%d" % ids["Dandadan"]["show"]).status_code == 200
    assert client.get("/api/video/detail/show/%d" % ids["Severance"]["show"]).status_code == 403


def test_a_profile_that_cant_see_anime_gets_no_anime_counts(env):
    client, _db, as_member, _ids = env
    as_member()
    c = client.get("/api/video/wishlist/counts").get_json()
    assert (c["anime"], c["anime_episode"], c["total"]) == (1, 1, 3)
    as_member(**{"anime.access": False})
    c = client.get("/api/video/wishlist/counts").get_json()
    assert "anime" not in c and "anime_episode" not in c and c["total"] == 2
    w = client.get("/api/video/watchlist/counts").get_json()
    assert "anime" not in w


def test_a_profile_that_cant_see_anime_has_no_anime_side(env):
    client, _db, as_member, _ids = env
    as_member(**{"tv.access": False})
    assert client.get("/api/video/library/video-libraries").get_json()["anime_side"] is True
    as_member(**{"anime.access": False})
    assert client.get("/api/video/library/video-libraries").get_json()["anime_side"] is False


def test_the_kids_layer_places_library_rows_by_the_anime_rule(env):
    from api.video.kids import VideoCap, filter_library_items, filter_mixed_library_items
    _client, db, _as_member, ids = env
    tv_off = VideoCap(None, None, ("show",), anime=None)
    rows = [{"id": ids[t]["show"], "title": t} for t in ("Frieren", "Dandadan", "Severance")]
    assert [r["title"] for r in filter_library_items(db, rows, tv_off, "show")] == ["Frieren", "Dandadan"]
    young_anime = VideoCap(None, None, (), anime=10)
    assert [r["title"] for r in filter_library_items(db, rows, young_anime, "show")] == ["Frieren", "Severance"]
    mixed = [{"kind": "show", "id": ids[t]["episode"], "show_id": ids[t]["show"], "title": t}
             for t in ("Frieren", "Severance")]
    assert [r["title"] for r in filter_mixed_library_items(db, mixed, tv_off, show_id_key="show_id")] == ["Frieren"]


def test_a_card_is_placed_by_its_own_anime_mark_first():
    from api.video.kids import VideoCap, filter_tmdb_items

    class _Db:
        def content_ratings_by_tmdb(self, kind, ids):
            return {}

        def anime_side_refs(self, **kw):
            return {"ids": set(), "tmdb_ids": {3}}

    tv_off = VideoCap(None, None, ("show",), anime=None)
    cards = [{"kind": "show", "tmdb_id": 1, "anime": True}, {"kind": "show", "tmdb_id": 2, "anime": False},
             {"kind": "show", "tmdb_id": 3}, {"kind": "show", "tmdb_id": 4}]
    assert [c["tmdb_id"] for c in filter_tmdb_items(_Db(), cards, tv_off)] == [1, 3]


def test_a_show_path_names_its_show():
    from api.video.access import show_ref
    assert show_ref("/api/video/detail/show/12") == ("show", 12)
    assert show_ref("/api/video/detail/show/12/season/1/monitor") == ("show", 12)
    assert show_ref("/api/video/detail/tmdb/show/9/series-type") == ("tmdb", 9)
    assert show_ref("/api/video/tmdb/show/9/season/2") == ("tmdb", 9)
    assert show_ref("/api/video/episode/9/1/2") == ("tmdb", 9)
    assert show_ref("/api/video/title-status/show/9") == ("tmdb", 9)
    assert show_ref("/api/video/detail/episode/44/watched") == ("episode", 44)
    assert show_ref("/api/video/poster/season/5") == ("season", 5)
    assert show_ref("/api/video/library/episode", {"tmdb_id": "9"}) == ("tmdb", 9)
    assert show_ref("/api/video/episode/monitor") is None
