"""#2656: one copy of a movie moves to another library while the others stay;
the preview says when a hardlink would not cross a drive, and offers the
library's own quality profile."""

from __future__ import annotations

import os

from core.video import bulk_ops, libraries
from tests.video.test_detail_manage import _main, _three_drives
from tests.video.test_library_manage import _add_file, _movie, db  # noqa: F401 - fixtures


def test_only_the_picked_copy_moves(db, tmp_path):
    _three_drives(db, tmp_path)
    mid = _movie(db)
    a = tmp_path / "Movies/Dune (2021)/dune.1080p.mkv"
    b = tmp_path / "Movies/Dune (2021)/dune.720p.mkv"
    fa = _add_file(db, movie_id=mid, path=a)
    _add_file(db, movie_id=mid, path=b)
    comedy = libraries.create_library(db, {"kind": "movie", "name": "Stand-Up", "path": str(tmp_path / "Standup")})
    (tmp_path / "Standup").mkdir(exist_ok=True)
    plan = bulk_ops.move_plan(db, "movie", mid, comedy["id"], file_ids=[fa])
    assert [m["file_id"] for m in plan["moves"]] == [fa]
    assert plan["moves"][0]["to"].startswith(str(tmp_path / "Standup"))


def test_a_hardlink_crossing_a_drive_is_said(db, tmp_path, monkeypatch):
    _three_drives(db, tmp_path)
    mid = _movie(db)
    src = tmp_path / "Movies/Dune (2021)/dune.rip.mkv"
    _add_file(db, movie_id=mid, path=src)
    os.link(src, tmp_path / "seeding.mkv")
    monkeypatch.setattr("core.video.library_actions._same_drive", lambda a, b: False)
    plan = bulk_ops.move_plan(db, "movie", mid, _main(db)["id"], str(tmp_path / "Drive3/Movies"))
    assert plan["links_broken"] == 1
    monkeypatch.setattr("core.video.library_actions._same_drive", lambda a, b: True)
    plan = bulk_ops.move_plan(db, "movie", mid, _main(db)["id"], str(tmp_path / "Drive3/Movies"))
    assert plan["links_broken"] == 0


def test_the_librarys_profile_is_offered(db, tmp_path):
    lib = libraries.create_library(db, {"kind": "movie", "name": "Stand-Up", "path": str(tmp_path / "Standup")})
    assert bulk_ops._library_profile(db, lib) is None


def test_a_copy_move_names_files_of_one_title(db):
    assert bulk_ops.validate("movie", [1], "move", {"library_id": 2, "file_ids": [3]}) is None
    assert bulk_ops.validate("movie", [1, 2], "move", {"library_id": 2, "file_ids": [3]})
    assert bulk_ops.validate("movie", [1], "move", {"library_id": 2, "file_ids": ["x"]})
