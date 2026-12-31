"""the dashboard counts anime apart from shows while an anime library is usable:
the hero numbers, the Recently added band and the library scan strip (the
scan's own counts, which the scan automations report too). with no anime
library every count stays as it was.
"""

from __future__ import annotations

import pytest
from flask import Flask

from core.automation.handlers.video_scan_library import auto_video_scan_library, auto_video_update_database
from core.video import libraries
from core.video.scanner import VideoLibraryScanner
from database.video_database import VideoDatabase

TV, ANIME = "/media/tv", "/media/anime"


def _tree(server, n, title, library, folder, episodes=2, tmdb=None):
    eps = [{"server_id": "%s-%d-e%d" % (server, n, e), "episode_number": e, "title": "E%d" % e,
            "added_at": "2026-11-2%d 10:00:00" % n,
            **({"file": {"relative_path": "%s/%s/S01E%02d.mkv" % (folder, title, e), "size_bytes": 1}}
               if folder else {})}
           for e in range(1, episodes + 1)]
    return {"server_id": "%s-%d" % (server, n), "title": title, "library": library,
            "tmdb_id": tmdb or 1000 + n, "seasons": [{"season_number": 1, "episodes": eps}]}


def _shows(server):
    return [
        _tree(server, 1, "Frieren", "Anime", ANIME, episodes=3),
        _tree(server, 2, "Dandadan", "Anime", None, episodes=2),     # no files yet: its library says anime
        _tree(server, 3, "Severance", "TV Shows", TV, episodes=2),
        _tree(server, 4, "Arcane", "TV Shows", None, episodes=1),
    ]


class _Source:
    def __init__(self, server, shows):
        self.server_name = server
        self._shows = shows

    def iter_movies(self, incremental=False, since=None):
        return iter([{"server_id": "m1", "title": "Alien", "file": {"relative_path": "/media/movies/a.mkv"}}])

    def iter_shows(self, incremental=False, since=None):
        return iter(self._shows)


@pytest.fixture(params=["plex", "jellyfin"])
def world(request, tmp_path, monkeypatch):
    server = request.param
    import core.video.member_watch as mw
    monkeypatch.setattr(mw, "sync_member_watch_state", lambda *a, **k: None)
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("movies_path", "/media/movies")
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    return db, server


def test_the_hero_counts_anime_apart(world):
    db, server = world
    VideoLibraryScanner(db).scan_sync(lambda: _Source(server, _shows(server)))
    lib = db.dashboard_stats(server_source=server)["library"]
    # owned episodes only: Frieren 3 anime, Severance 2 tv
    assert (lib["movies"], lib["shows"], lib["episodes"], lib["anime"], lib["anime_episodes"]) == (1, 2, 2, 2, 3)
    assert db.dashboard_stats(server_source="other")["library"]["anime"] == 0


def test_with_no_anime_library_the_hero_is_as_it_was(world):
    db, server = world
    db.set_setting("anime_path", "")
    VideoLibraryScanner(db).scan_sync(lambda: _Source(server, _shows(server)))
    lib = db.dashboard_stats(server_source=server)["library"]
    assert (lib["shows"], lib["episodes"]) == (4, 5) and "anime" not in lib and "anime_episodes" not in lib


def test_the_scan_counts_anime_apart_and_so_do_its_automations(world):
    db, server = world
    st = VideoLibraryScanner(db).scan_sync(lambda: _Source(server, _shows(server)))
    assert (st["state"], st["movies"], st["shows"], st["episodes"]) == ("done", 1, 2, 3)
    assert (st["anime"], st["anime_episodes"]) == (2, 5)
    out = auto_video_scan_library({"_automation_id": "a"}, _Deps(), server_refresh=lambda media_type=None: {"ok": True},
                                  run_video_scan=lambda mode, media_type=None: st)
    assert (out["shows"], out["anime"], out["anime_episodes"]) == (2, 2, 5)
    said = _Deps.last
    assert said == "Video library scanned: 1 movies, 2 shows, 3 episodes, 2 anime, 5 anime episodes"
    out = auto_video_update_database({"_automation_id": "b", "media_type": "show"}, _Deps(),
                                     run_video_scan=lambda mode, media_type=None: st)
    assert _Deps.last == "Video database updated: 2 shows, 3 episodes, 2 anime, 5 anime episodes"
    assert out["anime"] == 2


def test_a_show_moved_into_the_anime_folder_is_counted_by_where_it_ends_up(world):
    """the scan counts each show as it files it, then again once it has
    stamped which library each show's files sit in"""
    db, server = world
    VideoLibraryScanner(db).scan_sync(lambda: _Source(server, _shows(server)))
    moved = _shows(server)
    moved[2] = _tree(server, 3, "Severance", "TV Shows", ANIME, episodes=2)
    st = VideoLibraryScanner(db).scan_sync(lambda: _Source(server, moved))
    assert (st["shows"], st["anime"], st["anime_episodes"]) == (1, 3, 7)


def test_a_scan_with_no_anime_library_reports_as_it_did(world):
    db, server = world
    db.set_setting("anime_path", "")
    st = VideoLibraryScanner(db).scan_sync(lambda: _Source(server, _shows(server)))
    assert (st["shows"], st["episodes"]) == (4, 8) and "anime" not in st
    _Deps.last = None
    auto_video_scan_library({"_automation_id": "a"}, _Deps(), server_refresh=lambda media_type=None: {"ok": True},
                            run_video_scan=lambda mode, media_type=None: st)
    assert _Deps.last == "Video library scanned: 1 movies, 4 shows, 8 episodes"


def test_recently_added_marks_anime_and_the_dashboard_says_so(world, monkeypatch):
    import api.video as videoapi
    db, server = world
    VideoLibraryScanner(db).scan_sync(lambda: _Source(server, _shows(server)))
    recent = {r["title"]: r["anime"] for r in db.recently_added(server_source=server) if r["kind"] == "show"}
    assert recent == {"Frieren": True, "Dandadan": True, "Severance": False, "Arcane": False}
    monkeypatch.setattr("core.video.sources.resolve_video_server", lambda: server)
    videoapi._video_db = db
    try:
        app = Flask(__name__)

        @app.before_request
        def _admin():
            from flask import g
            g.is_admin = True
            g.profile_id = 1

        app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
        out = app.test_client().get("/api/video/dashboard").get_json()
    finally:
        videoapi._video_db = None
    assert (out["library"]["shows"], out["library"]["anime"]) == (2, 2)
    assert {r["title"] for r in out["recent"] if r.get("anime")} == {"Frieren", "Dandadan"}
    db.set_setting("anime_path", "")
    assert not any(r["anime"] for r in db.recently_added(server_source=server))


class _Deps:
    """the automation's progress, keeping its last log line"""
    last = None

    def update_progress(self, automation_id=None, **kw):
        if kw.get("log_line"):
            _Deps.last = kw["log_line"]

    class engine:   # noqa: N801 - the deps shape the handler reads
        @staticmethod
        def emit(*_a, **_k):
            return None


def test_attribution_happened(world):
    """the fixture's folders really are the libraries (guards the rest)"""
    db, server = world
    VideoLibraryScanner(db).scan_sync(lambda: _Source(server, _shows(server)))
    by_name = {x["builtin"]: x["id"] for x in libraries.list_libraries(db, "show") if x["builtin"]}
    conn = db._get_connection()
    try:
        got = dict(conn.execute("SELECT title, video_library_id FROM shows").fetchall())
    finally:
        conn.close()
    assert got == {"Frieren": by_name["anime"], "Dandadan": None, "Severance": by_name["main"], "Arcane": None}
