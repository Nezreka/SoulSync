"""anime for members: the library page's plain poster grid gets the Anime tab
too, and its Shows tab drops anime by the same rule the manager uses.

until anime has access settings of its own it is gated exactly like TV: the
members' path asks the kids code about 'anime' by name, and the kids code
answers as it does for shows. so tv access off empties the Anime tab, and the
TV rating cap holds back anime over it.
"""

from __future__ import annotations

import pytest
from flask import Flask, g

from core import permissions as P
from core.video import libraries
from database.video_database import VideoDatabase
from tests.permissions_fixtures import member_perms

TV, ANIME = "/media/tv", "/media/anime"

# (title, tmdb id, server library, rating, file in this folder or None)
SHOWS = (
    ("Frieren", 209867, "Anime", "TV-PG", ANIME),
    ("Chainsaw Man", 114410, "Anime", "TV-MA", None),
    ("Severance", 95396, "TV Shows", "TV-MA", TV),
    ("Bluey", 82728, "TV Shows", "TV-Y", None),
)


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
    for n, (title, tmdb, library, rating, folder) in enumerate(SHOWS):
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
        persona.update({"profile_id": 5, "is_admin": False, "profile_name": "Maya",
                        "can_download": True, "allowed_sides": "both",
                        "perms": member_perms("adult", **changes), "perms_source": "template"})

    def as_admin():
        persona.clear()
        persona.update({"profile_id": 1, "is_admin": True, "profile_name": "Admin",
                        "perms": P.admin_map(), "perms_source": "admin"})

    as_member()
    try:
        yield app.test_client(), db, as_member, as_admin
    finally:
        videoapi._video_db = None


def _titles(client, query):
    out = client.get("/api/video/library?" + query).get_json()
    return {i["title"] for i in out["items"]}


def test_a_member_has_an_anime_tab_and_shows_drops_anime(env):
    client, _db, _as_member, _as_admin = env
    assert _titles(client, "kind=anime") == {"Frieren", "Chainsaw Man"}
    assert _titles(client, "kind=shows") == {"Severance", "Bluey"}


def test_the_library_names_say_whether_there_is_an_anime_tab(env):
    client, db, _as_member, _as_admin = env
    assert client.get("/api/video/library/video-libraries").get_json()["anime_side"] is True
    db.set_setting("anime_path", "")
    assert client.get("/api/video/library/video-libraries").get_json()["anime_side"] is False
    # no anime library: no anime side, and the Shows tab keeps every show
    assert _titles(client, "kind=anime") == set()
    assert _titles(client, "kind=shows") == {s[0] for s in SHOWS}


def test_anime_access_decides_anime_not_tv(env):
    """anime has its own access switch: tv off leaves anime, anime off hides it"""
    client, _db, as_member, _as_admin = env
    as_member(**{"tv.access": False})
    assert _titles(client, "kind=anime") == {"Frieren", "Chainsaw Man"}
    assert _titles(client, "kind=shows") == set()
    as_member(**{"anime.access": False})
    assert _titles(client, "kind=anime") == set()
    as_member(**{"movies.access": False})
    assert _titles(client, "kind=anime") == {"Frieren", "Chainsaw Man"}


def test_the_anime_rating_cap_holds_back_anime_over_it(env):
    client, _db, as_member, _as_admin = env
    as_member(**{"anime.max_rating": "PG-13", "tv.max_rating": "PG-13"})
    assert _titles(client, "kind=anime") == {"Frieren"}
    assert _titles(client, "kind=shows") == {"Bluey"}
    out = client.get("/api/video/library?kind=anime&limit=1").get_json()
    assert out["pagination"]["total_count"] == 1
    # the tv cap is not the one anime is held to
    as_member(**{"tv.max_rating": "PG-13"})
    assert _titles(client, "kind=anime") == {"Frieren", "Chainsaw Man"}
    as_member(**{"movies.max_rating": "G", "anime.max_rating": "any"})
    assert _titles(client, "kind=anime") == {"Frieren", "Chainsaw Man"}


def test_the_kids_code_answers_for_anime_as_for_shows():
    from api.video.kids import VideoCap, _kind, kind_visible, rating_capped
    assert _kind("anime") == "show"
    no_tv = VideoCap(None, None, ("show",))
    assert kind_visible(no_tv, "anime") is False and kind_visible(no_tv, "movies") is True
    tv_capped = VideoCap(None, 14)
    assert rating_capped(tv_capped, "anime") is True and rating_capped(tv_capped, "movies") is False
