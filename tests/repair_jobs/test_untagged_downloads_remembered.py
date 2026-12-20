"""every daily run opened every file of the download history (72,000 of them,
four hours), though hardly any had changed since the day before."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("mutagen")

import core.tag_writer as tag_writer  # noqa: E402
from core.repair_jobs.base import JobContext  # noqa: E402
from core.repair_jobs.untagged_downloads import UntaggedDownloadsJob  # noqa: E402
from tests.repair_jobs.test_untagged_downloads import _db, _flac  # noqa: E402


@pytest.fixture
def opened(monkeypatch):
    names, real = [], tag_writer.read_file_tags

    def read(path, *args, **kwargs):
        names.append(os.path.basename(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(tag_writer, "read_file_tags", read)
    return names


def _run(db, transfer, stop_after=None):
    found, checks = [], [0]

    def stopped():
        checks[0] += 1
        return stop_after is not None and checks[0] > stop_after

    context = JobContext(db=db, transfer_folder=str(transfer), config_manager=None,
                         create_finding=lambda **kw: found.append(kw["file_path"]) or True,
                         should_stop=stopped)
    return UntaggedDownloadsJob().scan(context), found


def _library(tmp_path):
    good = _flac(tmp_path / "good.flac", title="A", artist="B", album="C")
    bare = _flac(tmp_path / "bare.flac")
    db = _db(tmp_path, [("download", "A", "B", "C", str(good)),
                        ("download", "X", "Y", "Z", str(bare))])
    return db, good, bare


def test_a_complete_file_is_opened_once(tmp_path, opened):
    db, _good, bare = _library(tmp_path)
    _run(db, tmp_path)
    assert sorted(opened) == ["bare.flac", "good.flac"]
    opened.clear()
    result, found = _run(db, tmp_path)
    # the untagged one is still reported, the other counts as checked
    assert opened == ["bare.flac"] and found == [str(bare)]
    assert result.scanned == 2 and result.skipped == 1


def test_a_file_that_changed_is_opened_again(tmp_path, opened):
    db, good, _bare = _library(tmp_path)
    _run(db, tmp_path)
    _flac(good)  # its tags cleared since
    os.utime(good, ns=(1, 1))
    _result, found = _run(db, tmp_path)
    assert str(good) in found


def test_a_stopped_run_keeps_what_it_read(tmp_path, opened):
    files = [_flac(tmp_path / f"{i}.flac", title="A", artist="B", album="C") for i in range(4)]
    db = _db(tmp_path, [("download", "A", "B", "C", str(f)) for f in files])
    _run(db, tmp_path, stop_after=2)
    first = len(opened)
    assert 0 < first < 4
    _run(db, tmp_path)
    assert len(opened) == 4


def test_an_unreadable_file_is_not_remembered(tmp_path, opened):
    broken = tmp_path / "broken.flac"
    broken.write_bytes(b"nothing here")
    db = _db(tmp_path, [("download", "A", "B", "C", str(broken))])
    _run(db, tmp_path)
    _run(db, tmp_path)
    assert opened == ["broken.flac"] * 2
