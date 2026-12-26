"""automation results count anime apart from shows while an anime library is
usable: the airing schedule refresh, the airing auto-wishlist and the
calendar's "add the missing ones". the production reads mark each show (its
row on the library page's anime side, or a show not in the library by its
stored type); rows that don't say read as they always did.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from flask import Flask

from core.automation.handlers import video_auto_wishlist_airing as airing
from core.automation.handlers import video_refresh_airing_schedules as refresh
from core.video import libraries
from database.video_database import VideoDatabase
from tests.test_video_auto_wishlist_airing import _Deps, _row
from tests.test_video_auto_wishlist_airing import _run as run_airing

TV, ANIME = "/media/tv", "/media/anime"
D = lambda n: (date.today() + timedelta(days=n)).isoformat()   # noqa: E731


class _Progress:
    def __init__(self):
        self.lines = []

    def update_progress(self, automation_id=None, **kw):
        if kw.get("log_line"):
            self.lines.append(kw["log_line"])


# ── the results, from the rows they are given ───────────────────────────────

def test_the_schedule_refresh_counts_anime_apart():
    deps = _Progress()
    shows = [{"library_id": 1, "title": "Severance", "anime": False},
             {"library_id": 2, "title": "Frieren", "anime": True},
             {"library_id": 3, "title": "Dandadan", "anime": True}]
    out = refresh.auto_video_refresh_airing_schedules(
        {"_automation_id": "a"}, deps, fetch_shows=lambda: shows,
        refresh_show=lambda lib: {"ok": lib != 3})
    assert (out["shows"], out["refreshed"], out["anime"], out["anime_refreshed"], out["failed"]) == (1, 1, 2, 1, 1)
    assert deps.lines[-1] == "Refreshed 1 show schedule(s) and 1 anime schedule(s) · 1 failed"


def test_the_schedule_refresh_reads_as_it_did_when_the_shows_do_not_say():
    deps = _Progress()
    out = refresh.auto_video_refresh_airing_schedules(
        {"_automation_id": "a"}, deps, fetch_shows=lambda: [{"library_id": 1}, {"library_id": 2}],
        refresh_show=lambda lib: {"ok": True})
    assert (out["shows"], out["refreshed"]) == (2, 2) and "anime" not in out
    assert deps.lines[-1] == "Refreshed 2 show schedule(s)"


def test_the_schedule_refresh_stamps_the_calendar_when_only_anime_refreshed(monkeypatch):
    stamped = []
    monkeypatch.setattr(refresh, "_stamp_refresh", lambda: stamped.append(1) or True)
    refresh.auto_video_refresh_airing_schedules(
        {"_automation_id": "a"}, _Progress(), fetch_shows=lambda: [{"library_id": 2, "anime": True}],
        refresh_show=lambda lib: {"ok": True})
    assert stamped == [1]


def test_the_airing_auto_wishlist_counts_anime_apart():
    rows = [dict(_row(1, "Severance", 1, 1), anime=False), dict(_row(1, "Severance", 1, 2), anime=False),
            dict(_row(2, "Frieren", 2, 5), anime=True)]
    unowned = [{"tmdb_id": 3, "title": "Spy x Family", "anime": True}]
    deps = _Deps()
    out = run_airing(deps=deps, fetch_airing=lambda s, e: rows, add_episodes=lambda tid, t, eps, *a: len(eps),
                     unowned_follows=lambda: unowned,
                     tmdb_airings=lambda tid, s, e: {"poster_url": None, "episodes": [
                         {"season_number": 1, "episode_number": 4, "air_date": "2026-06-20"}]})
    assert (out["episodes_added"], out["shows"], out["anime_episodes_added"], out["anime"]) == (2, 1, 2, 2)
    assert deps.progress[-1]["log_line"] == \
        "Added 2 aired episode(s) across 1 show(s) and 2 across 2 anime to the wishlist"


def test_the_airing_auto_wishlist_reads_as_it_did_when_the_rows_do_not_say():
    rows = [_row(1, "Severance", 1, 1), _row(2, "Frieren", 2, 5)]
    deps = _Deps()
    out = run_airing(deps=deps, fetch_airing=lambda s, e: rows, add_episodes=lambda tid, t, eps, *a: len(eps))
    assert (out["episodes_added"], out["shows"]) == (2, 2) and "anime" not in out
    assert deps.progress[-1]["log_line"] == "Added 2 aired episode(s) across 2 show(s) to the wishlist"


# ── the production reads mark the rows ──────────────────────────────────────

@pytest.fixture(params=["plex", "jellyfin"])
def world(request, tmp_path, monkeypatch):
    """Frieren in the anime folder, Severance in tv, both still airing with a
    monitored episode aired yesterday and not owned; Spy x Family followed but
    not in the library, stored as anime"""
    import api.video as videoapi
    server = request.param
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    ids = {}
    for n, (title, tmdb, library, folder) in enumerate((("Frieren", 209867, "Anime", ANIME),
                                                         ("Severance", 95396, "TV Shows", TV))):
        ids[title] = db.upsert_show_tree(server, {
            "server_id": "%s-%d" % (server, n), "title": title, "tmdb_id": tmdb, "library": library,
            "status": "Returning Series",
            "seasons": [{"season_number": 1, "episodes": [
                {"server_id": "%s-%d-1" % (server, n), "episode_number": 1, "title": "Owned", "air_date": D(-8),
                 "file": {"relative_path": "%s/%s/S01E01.mkv" % (folder, title), "size_bytes": 1}},
                {"server_id": "%s-%d-2" % (server, n), "episode_number": 2, "title": "Missing",
                 "air_date": D(-1)}]}]})
    conn = db._get_connection()
    try:
        conn.execute("UPDATE episodes SET monitored=1")
        conn.commit()
    finally:
        conn.close()
    libraries.attribute_files(db)
    db.set_show_type_hint(777001, "anime", "user")
    for tmdb, title in ((209867, "Frieren"), (95396, "Severance"), (777001, "Spy x Family")):
        db.add_to_watchlist("show", tmdb, title)
    videoapi._video_db = db
    monkeypatch.setattr("core.video.sources.resolve_video_server", lambda: server)
    yield db, ids
    videoapi._video_db = None


def test_the_production_reads_mark_each_show(world):
    db, ids = world
    shows = {s["title"]: s["anime"] for s in refresh._default_fetch_shows()}
    assert shows == {"Frieren": True, "Severance": False}
    rows = {r["show_title"]: r["anime"] for r in airing._default_fetch_airing(D(-7), D(0))}
    assert rows == {"Frieren": True, "Severance": False}
    assert {r["title"]: r["anime"] for r in airing._default_unowned_follows()} == {"Spy x Family": True}


def test_the_production_reads_say_nothing_without_an_anime_library(world):
    db, _ids = world
    db.set_setting("anime_path", "")
    assert all("anime" not in s for s in refresh._default_fetch_shows())
    assert all("anime" not in r for r in airing._default_fetch_airing(D(-7), D(0)))
    assert all("anime" not in r for r in airing._default_unowned_follows())


def _client(monkeypatch):
    import api.video as videoapi
    monkeypatch.setattr("core.automation.system_status.system_automation_status",
                        lambda actions, database=None: {a: {"enabled": True, "last_run": "x"} for a in actions})
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client()


def test_add_the_missing_ones_counts_anime_apart(world, monkeypatch):
    db, _ids = world
    r = _client(monkeypatch).post("/api/video/calendar/wishlist-missing",
                                  json={"start": D(-7), "end": D(0), "scope": "all", "followed": False}).get_json()
    assert r == {"success": True, "added": 1, "shows": 1, "anime": 1, "anime_added": 1}


def test_add_the_missing_ones_reads_as_it_did_without_an_anime_library(world, monkeypatch):
    db, _ids = world
    db.set_setting("anime_path", "")
    r = _client(monkeypatch).post("/api/video/calendar/wishlist-missing",
                                  json={"start": D(-7), "end": D(0), "scope": "all", "followed": False}).get_json()
    assert r == {"success": True, "added": 2, "shows": 2}
