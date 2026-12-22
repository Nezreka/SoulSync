"""a torrent import left '<name>.mkv.tmp.<hex>' beside every file it placed.

the hardlink went in under a temp name and was renamed onto the real one.
windows refuses that rename while the torrent client holds the file open
(WinError 32), the import fell back to a copy, and the temp link stayed: a
second full-size file once the torrent let go of its own.
"""

from __future__ import annotations

import os
import time

import pytest

from core.video import download_monitor as dm
from core.video import importer


def _no_rename(*_a, **_k):
    raise PermissionError(32, "The process cannot access the file because it is being used by another process")


def test_a_new_link_goes_straight_to_its_name_with_no_rename(tmp_path, monkeypatch):
    src = tmp_path / "dl" / "Movie.mkv"
    src.parent.mkdir()
    src.write_bytes(b"x" * 10)
    dst = tmp_path / "lib" / "Movie (2026)" / "Movie (2026).mkv"
    monkeypatch.setattr(importer.os, "replace", _no_rename)   # the held-open file
    importer.atomic_hardlink(str(src), str(dst))
    assert dst.read_bytes() == b"x" * 10
    assert os.listdir(dst.parent) == ["Movie (2026).mkv"]
    assert os.stat(dst).st_ino == os.stat(src).st_ino


def test_a_failed_upgrade_link_leaves_no_temp(tmp_path, monkeypatch):
    src = tmp_path / "new.mkv"
    src.write_bytes(b"new")
    dst = tmp_path / "Movie.mkv"
    dst.write_bytes(b"old")
    monkeypatch.setattr(importer.os, "replace", _no_rename)
    with pytest.raises(PermissionError):
        importer.atomic_hardlink(str(src), str(dst))
    assert sorted(os.listdir(tmp_path)) == ["Movie.mkv", "new.mkv"]
    assert dst.read_bytes() == b"old"


def test_a_temp_that_cant_go_yet_is_retried_until_it_does(tmp_path, monkeypatch):
    tmp = tmp_path / "Movie.mkv.tmp.0123abcd"
    tmp.write_bytes(b"x")
    real_remove = os.remove
    monkeypatch.setattr(importer.os, "remove", _no_rename)
    importer._drop_temp(str(tmp))
    assert tmp.exists() and str(tmp) in importer._stuck_temps
    assert importer.retry_stuck_temps() == 0          # still held
    monkeypatch.setattr(importer.os, "remove", real_remove)
    assert importer.retry_stuck_temps() == 1          # let go: gone
    assert not tmp.exists() and str(tmp) not in importer._stuck_temps


class _DB:
    def __init__(self, root):
        self.root = str(root)

    def get_setting(self, key):
        return self.root if key == "movies_path" else None


def test_the_monitor_sweeps_old_temps_hourly_not_only_at_start(tmp_path, monkeypatch):
    lib = tmp_path / "movies" / "Movie (2026)"
    lib.mkdir(parents=True)
    old = lib / "Movie (2026).mkv.tmp.d1108069"
    fresh = lib / "Other (2026).mkv.tmp.0000aaaa"
    keep = lib / "Movie (2026).mkv"
    for f in (old, fresh, keep):
        f.write_bytes(b"x")
    two_hours_ago = time.time() - 7200
    os.utime(old, (two_hours_ago, two_hours_ago))
    db = _DB(tmp_path / "movies")
    dm._tidy_temps(lambda: db, time.monotonic())          # swept a minute ago: no walk
    assert old.exists()
    dm._tidy_temps(lambda: db, time.monotonic() - dm._TEMP_SWEEP_EVERY - 1)
    assert not old.exists() and fresh.exists() and keep.exists()
