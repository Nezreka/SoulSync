"""#2660: a rename keeps to one library's files, and its preview says which
library, which template, and what each change is."""

from __future__ import annotations

import os

import pytest

import core.video.libraries as libs
from core.video import bulk_ops, file_ops
from database.video_database import VideoDatabase


@pytest.fixture(autouse=True)
def _no_tmdb(monkeypatch):
    monkeypatch.setattr(libs, "title_tags", lambda db, kind, tmdb_id: {"genres": [], "keywords": []})


@pytest.fixture()
def db(tmp_path):
    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    vdb.set_setting("movies_path", "/media/movies")
    vdb.set_setting("tv_path", "/media/tv")
    vdb.set_setting("movies_4k_enabled", "1")
    vdb.set_setting("movies_4k_path", "/media/movies-4k")
    return vdb


def _lib(db, builtin):
    return next(x for x in libs.list_libraries(db, "movie") if x["builtin"] == builtin)


def _both(db):
    mid = db.upsert_movie("plex", {"server_id": "w", "title": "Wicked", "tmdb_id": 967941, "files": [
        {"relative_path": "/media/movies/Wicked/Wicked.1080p.mkv", "resolution": "1080p", "size_bytes": 5},
        {"relative_path": "/media/movies-4k/Wicked/Wicked.2160p.mkv", "resolution": "2160p", "size_bytes": 50}]})
    libs.attribute_files(db)
    with db.connect() as c:
        files = {r["relative_path"]: r["id"] for r in c.execute("SELECT id, relative_path FROM media_files")}
    return mid, files


def test_a_titles_rename_keeps_to_the_library(db):
    mid, files = _both(db)
    main = _lib(db, "main")["id"]
    hd = files["/media/movies/Wicked/Wicked.1080p.mkv"]
    assert bulk_ops._title_file_ids(db, "movie", mid, main) == [hd]
    assert sorted(bulk_ops._title_file_ids(db, "movie", mid)) == sorted(files.values())


def test_the_preview_counts_the_other_librarys_copy_and_names_the_template(db):
    _mid, files = _both(db)
    main = _lib(db, "main")
    out = file_ops.rename_preview(db, list(files.values()), library_id=main["id"])
    assert out["files"] == 1
    assert out["other_library"] == 1
    assert out["library"]["id"] == main["id"]
    assert out["library"]["inherited"] is True
    assert out["library"]["template"]


def test_a_librarys_own_template_is_named(db):
    lib = libs.create_library(db, {"kind": "movie", "name": "Stand-Up Comedy", "path": "/media/comedy",
                                   "options": {"naming": {"movie_template": "$title ($year)/$title"}}})
    info = file_ops.library_naming(db, lib["id"])
    assert info == {"id": lib["id"], "name": "Stand-Up Comedy", "inherited": False,
                    "template": "$title ($year)/$title"}


def test_a_file_in_the_way_is_a_collision(tmp_path):
    a, b = tmp_path / "a.mkv", tmp_path / "b.mkv"
    a.write_bytes(b"a")
    assert not file_ops._collides(str(a), str(b))
    b.write_bytes(b"b")
    assert file_ops._collides(str(a), str(b))
    assert not file_ops._collides(str(a), str(a))


def test_bulk_rename_takes_a_library(db):
    assert bulk_ops.validate("movie", [1], "rename", {"video_library": 3}) is None
    assert bulk_ops.validate("movie", [1], "rename", {"video_library": "x"})
