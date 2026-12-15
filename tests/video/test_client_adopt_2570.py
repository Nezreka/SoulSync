"""#2570: a torrent added to the download client by hand, in one of
SoulSync's video categories, is picked up, tracked and imported like a grab.
only a sure match is taken; nothing outside SoulSync's categories is looked
at; a torrent tracked before is never taken twice."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import core.video.client_adopt as ca
import core.video.client_grab as cg
import core.video.libraries as libs
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path, monkeypatch):
    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    vdb.set_setting("movies_path", "/media/movies")
    vdb.set_setting("tv_path", "/media/tv")
    monkeypatch.setattr(cg, "_torrent_category", lambda client_id=None: "soulsync")
    adopted = []
    monkeypatch.setattr(cg, "remember_adopted", lambda ref: adopted.append(ref))
    vdb.adopted = adopted
    return vdb


def _t(name, cat="soulsync", h="abc123", files=None, size=1000):
    return SimpleNamespace(id=h, info_hash=None, name=name, category=cat, files=files or [name + ".mkv"],
                           content_path="/dl/" + name, size=size, progress=12.5)


SURE = {"confidence": "high", "tmdb_id": 603, "title": "The Matrix", "year": 1999, "poster_url": None,
        "why": "Title and year match"}


def _identify(match, guess=None, calls=None):
    def ident(entry):
        if calls is not None:
            calls.append(entry["name"])
        return {"guess": guess or {"kind": "movie", "scope": "movie", "title": "The Matrix", "year": 1999},
                "match": match}
    return ident


def _rows(db):
    conn = db._get_connection()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM video_downloads")]
    finally:
        conn.close()


def run(db, torrents, ident, client="default"):
    return ca.adopt_once(db, clients=lambda: [(client, torrents)], identify=ident,
                         target_for=lambda db, kind, body: "/media/movies" if kind == "movie" else "/media/tv")


def test_off_by_default_nothing_is_touched(db):
    assert run(db, [_t("The.Matrix.1999.1080p")], _identify(SURE)) == {"adopted": [], "left": []}
    assert _rows(db) == []


def test_a_sure_match_in_the_video_category_is_tracked_like_a_grab(db):
    ca.set_enabled(db, True)
    out = run(db, [_t("The.Matrix.1999.1080p.BluRay")], _identify(SURE))
    assert [a["title"] for a in out["adopted"]] == ["The Matrix"]
    (row,) = _rows(db)
    assert row["source"] == "torrent" and row["status"] == "downloading"
    assert row["client_ref"] == "abc123" and row["client_id"] == "default"
    assert row["media_id"] == "603" and row["kind"] == "movie" and row["target_dir"] == "/media/movies"
    assert json.loads(row["search_ctx"])["adopted"] is True
    assert db.adopted == ["abc123"]          # its files are never deleted, it keeps seeding


def test_other_categories_are_never_looked_at(db):
    ca.set_enabled(db, True)
    calls = []
    run(db, [_t("Linux.ISO", cat="software"), _t("Movie", cat="")], _identify(SURE, calls=calls))
    assert calls == [] and _rows(db) == []


def test_no_sure_match_is_left_for_you_and_not_asked_again(db):
    ca.set_enabled(db, True)
    calls = []
    unsure = {"confidence": "low", "tmdb_id": 1, "title": "X", "year": None, "why": "No exact title match, best guess"}
    out = run(db, [_t("Some.Thing.2020")], _identify(unsure, calls=calls))
    assert out["left"][0]["why"].startswith("No exact title match") and _rows(db) == []
    run(db, [_t("Some.Thing.2020")], _identify(unsure, calls=calls))
    assert calls == ["Some.Thing.2020"]      # remembered, not matched every minute
    assert ca.left_for_you(db)[0]["name"] == "Some.Thing.2020"


def test_a_torrent_tracked_before_is_never_taken_twice(db):
    ca.set_enabled(db, True)
    db.add_video_download({"kind": "movie", "title": "The Matrix", "source": "torrent", "status": "completed",
                           "client_ref": "ABC123", "media_id": "603", "media_source": "tmdb"})
    calls = []
    run(db, [_t("The.Matrix.1999")], _identify(SURE, calls=calls))
    assert calls == [] and len(_rows(db)) == 1


def test_tmdb_down_is_tried_again_next_time(db):
    ca.set_enabled(db, True)
    down = {"confidence": "none", "why": "TMDB search failed, pick the title by hand"}
    calls = []
    run(db, [_t("The.Matrix.1999")], _identify(down, calls=calls))
    run(db, [_t("The.Matrix.1999")], _identify(SURE, calls=calls))
    assert len(calls) == 2 and len(_rows(db)) == 1


def test_a_librarys_own_category_files_into_that_library(db, tmp_path):
    ca.set_enabled(db, True)
    comedy = libs.create_library(db, {"kind": "movie", "name": "Stand-Up", "path": str(tmp_path / "standup"),
                                      "torrent_category": "standup"})
    (tmp_path / "standup").mkdir()
    run(db, [_t("Bit.2020", cat="StandUp", h="def456")], _identify(SURE))
    (row,) = _rows(db)
    assert row["target_dir"] == str(tmp_path / "standup") and row["video_library_id"] == comedy["id"]


def test_a_show_in_a_movie_librarys_category_is_left(db, tmp_path):
    ca.set_enabled(db, True)
    (tmp_path / "standup").mkdir()
    libs.create_library(db, {"kind": "movie", "name": "Stand-Up", "path": str(tmp_path / "standup"),
                             "torrent_category": "standup"})
    show = {"kind": "show", "scope": "episode", "title": "Show", "season": 1, "episode": 2}
    out = run(db, [_t("Show.S01E02", cat="standup")], _identify(SURE, guess=show))
    assert "reads as a show" in out["left"][0]["why"] and _rows(db) == []


def test_an_episode_carries_its_season_and_episode(db):
    ca.set_enabled(db, True)
    show = {"kind": "show", "scope": "episode", "title": "Show", "season": 2, "episode": 5}
    run(db, [_t("Show.S02E05.1080p", h="ep1")], _identify({**SURE, "tmdb_id": 1399, "title": "Show"}, guess=show))
    (row,) = _rows(db)
    ctx = json.loads(row["search_ctx"])
    assert row["kind"] == "episode" and (ctx["scope"], ctx["season"], ctx["episode"]) == ("episode", 2, 5)
    from core.automation.handlers.video_process_wishlist import active_download_keys
    assert ("episode", "1399", 2, 5) in active_download_keys([row])   # the wishlist won't grab it too
