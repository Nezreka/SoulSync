"""server activity's stats sheet gives anime a shelf of its own while an anime
library is usable, and its Shows shelf leaves anime out. an episode play is
anime when the show it names is on the video library's anime side: by the
library show its link points at, else the show's id on its server, else the
tmdb id its link carries. with no anime library the sheet is as it was.
"""

from __future__ import annotations

import json

import pytest

from core.server_activity import stats
from core.video import libraries
from database.video_database import VideoDatabase
from tests.sa_helpers import sa_env  # noqa: F401 - fixture
from tests.test_server_activity_history_stats import MON, UTC, P, seed

TV, ANIME = "/media/tv", "/media/anime"


def _compute(rows, **kw):
    return stats.compute(rows, start=MON, end=MON + 7 * 86400, days=7, tz=UTC, **kw)


@pytest.fixture(params=["plex", "jellyfin"])
def video(request, tmp_path, monkeypatch):
    """a video library: Frieren in the anime folder, Severance in tv; Spy x
    Family is not in the library but is stored as anime"""
    server = request.param
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("tv_path", TV)
    db.set_setting("anime_path", ANIME)
    db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    ids = {}
    for n, (title, tmdb, library, folder) in enumerate((("Frieren", 209867, "Anime", ANIME),
                                                         ("Severance", 95396, "TV Shows", TV))):
        ids[title] = db.upsert_show_tree(server, {
            "server_id": "gk%d" % n, "title": title, "tmdb_id": tmdb, "library": library,
            "seasons": [{"season_number": 1, "episodes": [
                {"episode_number": 1, "title": "E1",
                 "file": {"relative_path": "%s/%s/S01E01.mkv" % (folder, title), "size_bytes": 1}}]}]})
    libraries.attribute_files(db)
    db.set_show_type_hint(777001, "anime", "user")
    monkeypatch.setattr("api.video.get_video_db", lambda: db)
    return db, server, ids


def _plays(server, ids):
    def ep(key, start, gp, **kw):
        return P(key, MON + start, 60, kind="episode", gp=gp, rk=key, server=server, **kw)
    return [
        # linked to the library show
        ep("f1", 1000, "Frieren", link=json.dumps({"kind": "show", "id": ids["Frieren"], "source": "library"})),
        # no link: the show's id on its server
        ep("f2", 9000, "Frieren", grandparent_key="gk0"),
        ep("s1", 20000, "Severance", link=json.dumps({"kind": "show", "id": ids["Severance"], "source": "library"})),
        ep("s2", 30000, "Severance", grandparent_key="gk1"),
        # not in the library: the tmdb id its link carries
        ep("x1", 40000, "Spy x Family", link=json.dumps({"kind": "show", "id": 777001, "source": "tmdb"})),
        P("m1", MON + 50000, 120, title="Heat", year=1995),
    ]


def test_anime_has_its_own_shelf_and_shows_leaves_it_out(video):
    db, server, ids = video
    rows = _plays(server, ids)
    top = _compute(rows, anime=stats._anime_test(rows))["top"]
    assert [s["title"] for s in top["anime"]] == ["Frieren", "Spy x Family"]
    assert top["anime"][0]["episodes"] == 2 and top["anime"][0]["hours"] == 2.0
    assert [s["title"] for s in top["shows"]] == ["Severance"]
    assert [f["title"] for f in top["films"]] == ["Heat"]


def test_with_no_anime_library_the_sheet_is_as_it_was(video):
    db, server, ids = video
    db.set_setting("anime_path", "")
    rows = _plays(server, ids)
    assert stats._anime_test(rows) is None
    top = _compute(rows, anime=stats._anime_test(rows))["top"]
    assert "anime" not in top
    assert {s["title"] for s in top["shows"]} == {"Frieren", "Severance", "Spy x Family"}


def test_the_sheet_reads_the_anime_side_end_to_end(sa_env, video, monkeypatch):  # noqa: F811
    db, server, ids = video
    monkeypatch.setattr("api.video.get_video_db", lambda: db)
    seed(_plays(server, ids))
    out = stats.get_stats(days=7, tz="UTC", now=MON + 3 * 86400)
    assert out["ok"] and [s["title"] for s in out["top"]["anime"]] == ["Frieren", "Spy x Family"]
    assert [s["title"] for s in out["top"]["shows"]] == ["Severance"]


def test_no_video_side_means_no_anime_shelf(sa_env):  # noqa: F811
    """the hermetic sheet (no video library) reads as it always did"""
    rows = [P("s1", MON, 60, kind="episode", gp="Shōgun")]
    assert stats._anime_test(rows) is None
    assert "anime" not in _compute(rows, anime=None)["top"]


def test_anime_has_its_own_hours_and_can_be_the_top_kind(video):
    db, server, ids = video
    rows = _plays(server, ids)
    out = _compute(rows, anime=stats._anime_test(rows))
    # frieren x2 + spy x family = 3 h of anime, severance x2 = 2 h of tv, heat 2 h
    assert out["tiles"]["hours"]["by_kind"]["anime"] == 3.0
    assert out["tiles"]["hours"]["by_kind"]["tv"] == 2.0
    assert out["headline"]["top_kind"] == "anime"


def test_without_an_anime_library_anime_hours_are_tv(video):
    db, server, ids = video
    db.set_setting("anime_path", "")
    rows = _plays(server, ids)
    out = _compute(rows, anime=stats._anime_test(rows))
    assert "anime" not in out["tiles"]["hours"]["by_kind"]
    assert out["tiles"]["hours"]["by_kind"]["tv"] == 5.0 and out["headline"]["top_kind"] == "tv"
