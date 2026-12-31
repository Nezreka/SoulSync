"""the public video stats (#1723) count anime apart from shows while an anime
library is usable: the library's shows, episodes and missing episodes, and
the wishlist's episodes. with no anime library the shape is as it was.
"""

from __future__ import annotations

import pytest

from core.video import libraries
from core.video.stats import video_stats
from database.video_database import VideoDatabase

TV, ANIME = "/media/tv", "/media/anime"


def _show(db, server, n, title, tmdb, library, folder):
    """a show with an owned episode (when it has a folder) and a missing one"""
    show_id = db.upsert_show_tree(server, {
        "server_id": "%s-%d" % (server, n), "title": title, "tmdb_id": tmdb, "library": library,
        "seasons": [{"season_number": 1, "episodes": [
            {"server_id": "%s-%d-1" % (server, n), "episode_number": 1, "title": "E1", "air_date": "2026-01-01"},
            {"server_id": "%s-%d-2" % (server, n), "episode_number": 2, "title": "E2", "air_date": "2026-01-08"}]}]})
    conn = db._get_connection()
    try:
        eps = [r[0] for r in conn.execute("SELECT id FROM episodes WHERE show_id=? ORDER BY episode_number",
                                          (show_id,))]
        conn.execute("UPDATE episodes SET monitored=1, has_file=0 WHERE show_id=?", (show_id,))
        if folder:
            conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes) VALUES (?,?,1)",
                         (eps[0], "%s/%s/S01E01.mkv" % (folder, title)))
            conn.execute("UPDATE episodes SET has_file=1 WHERE id=?", (eps[0],))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(params=["plex", "jellyfin"])
def world(request, tmp_path):
    server = request.param
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    _show(db, server, 1, "Frieren", 209867, "Anime", ANIME)
    _show(db, server, 2, "Dandadan", 240411, "Anime", None)
    _show(db, server, 3, "Severance", 95396, "TV Shows", TV)
    libraries.attribute_files(db)
    # wished: an anime show and a tv show in the library, one of each that is not
    db.set_show_type_hint(777001, "anime", "user")
    db.set_show_type_hint(888001, "standard", "user")
    for tmdb, title in ((209867, "Frieren"), (95396, "Severance"), (777001, "Spy x Family"), (888001, "Slow Horses")):
        db.add_episodes_to_wishlist(tmdb, title, [{"season_number": 1, "episode_number": 3},
                                                  {"season_number": 1, "episode_number": 4}])
    return db, server


def test_the_library_counts_anime_apart(world):
    db, server = world
    lib = video_stats(db, server_source=server)["library"]
    assert (lib["shows"], lib["episodes"], lib["episodes_missing"]) == (1, 1, 1)
    assert (lib["anime"], lib["anime_episodes"], lib["anime_episodes_missing"]) == (2, 1, 3)


def test_the_wishlist_counts_anime_episodes_apart(world):
    db, server = world
    wished = video_stats(db, server_source=server)["wishlist"]
    # frieren by its library row, spy x family (not in the library) by its stored type
    assert (wished["episodes"], wished["anime_episodes"], wished["total"]) == (4, 4, 8)


def test_with_no_anime_library_the_stats_are_as_they_were(world):
    db, server = world
    db.set_setting("anime_path", "")
    out = video_stats(db, server_source=server)
    assert out["library"] == {"movies": 0, "shows": 3, "episodes": 2, "episodes_missing": 4, "size_bytes": 2}
    assert "anime_episodes" not in out["wishlist"] and out["wishlist"]["episodes"] == 8


def test_another_servers_shows_are_not_counted(world):
    db, server = world
    other = video_stats(db, server_source="nowhere")["library"]
    assert (other["shows"], other["anime"], other["anime_episodes"]) == (0, 0, 0)
