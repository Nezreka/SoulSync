"""#2657: each wanted title says which library it files into and why, and
many move at once, or go back to the rules."""

from __future__ import annotations

import pytest

import core.video.libraries as libs
from core.video import wishlist_destinations as wd
from database.video_database import VideoDatabase


@pytest.fixture(autouse=True)
def _no_tmdb(monkeypatch):
    monkeypatch.setattr(libs, "title_tags", lambda db, kind, tmdb_id: {"genres": [], "keywords": []})


@pytest.fixture()
def db(tmp_path):
    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    vdb.set_setting("movies_path", str(tmp_path / "movies"))
    vdb.set_setting("tv_path", str(tmp_path / "tv"))
    return vdb


def _wish(db, tmdb, title):
    db.add_movie_to_wishlist(tmdb, title, year=2020)


def test_each_title_says_where_and_why(db, tmp_path):
    _wish(db, 1, "Gallagher")
    out = wd.destinations(db, "movie")
    assert [t["tmdb_id"] for t in out["titles"]] == [1]
    dest = out["titles"][0]["destination"]
    assert dest["why"] == "default" and dest["why_text"] == "the default library"
    assert any(lib["id"] == dest["id"] for lib in out["libraries"])


def test_many_move_at_once_and_go_back(db, tmp_path):
    for i, name in ((1, "Gallagher"), (2, "Louis")):
        _wish(db, i, name)
    comedy = libs.create_library(db, {"kind": "movie", "name": "Stand-Up Comedy", "path": str(tmp_path / "comedy")})
    res = wd.reassign(db, "movie", [1, 2], comedy["id"])
    assert res["changed"] == 2
    assert {t["destination"]["name"] for t in res["titles"]} == {"Stand-Up Comedy"}
    assert {t["destination"]["why"] for t in res["titles"]} == {"assigned"}
    # the library filter follows at once
    with db.connect() as c:
        assert {r[0] for r in c.execute("SELECT filed_library_id FROM video_wishlist")} == {comedy["id"]}
    back = wd.reassign(db, "movie", [1], None)
    assert back["titles"][0]["destination"]["why"] == "default"


def test_a_library_of_the_other_kind_is_refused(db, tmp_path):
    tv = libs.create_library(db, {"kind": "show", "name": "Kids TV", "path": str(tmp_path / "kidstv")})
    with pytest.raises(LookupError):
        wd.reassign(db, "movie", [1], tv["id"])
