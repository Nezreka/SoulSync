"""The vanished-findings sweep learns each stored root once instead of walking
the resolver for every finding."""

from __future__ import annotations

import pytest

import core.repair_worker as rw
from tests.test_repair_findings_retire_vanished import _add, _row, worker  # noqa: F401

JOB = "library_retag"


@pytest.fixture
def walks(monkeypatch):
    calls = []
    real = rw._resolve_file_path

    def counted(path, *args, **kwargs):
        calls.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(rw, "_resolve_file_path", counted)
    return calls


def _library(worker, tmp_path, count=20):  # noqa: F811
    ids = []
    for i in range(count):
        album = tmp_path / f"Artist {i}" / "Album"
        album.mkdir(parents=True)
        (album / "01 - Song.flac").write_bytes(b"audio")
        ids.append(_add(worker, f"/server/music/Artist {i}/Album/01 - Song.flac",
                        job_id=JOB, finding_type=JOB))
    return ids


def test_a_stored_root_is_resolved_once(worker, tmp_path, walks):  # noqa: F811
    ids = _library(worker, tmp_path)
    assert worker.retire_vanished_findings(JOB) == 0
    assert len(walks) == 1
    assert {_row(worker, i)["status"] for i in ids} == {"pending"}


def test_a_file_missing_under_a_known_root_still_gets_the_full_search(worker, tmp_path, walks):  # noqa: F811
    _library(worker, tmp_path, 2)
    gone = _add(worker, tmp_path / "Artist 0" / "Album" / "02 - Gone.flac", job_id=JOB, finding_type=JOB)
    unreachable = _add(worker, "/server/music/Nobody/Nothing/01 - X.flac", job_id=JOB, finding_type=JOB)
    assert worker.retire_vanished_findings(JOB) == 1
    assert len(walks) == 3
    assert _row(worker, gone)["status"] == "resolved"
    assert _row(worker, unreachable)["status"] == "pending"


def test_the_sweep_stops_when_asked(worker, tmp_path, walks):  # noqa: F811
    _library(worker, tmp_path, 3)
    worker.should_stop = True
    assert worker.retire_vanished_findings(JOB) == 0
    assert walks == []


def test_more_than_one_batch_is_retired(worker, tmp_path):  # noqa: F811
    album = tmp_path / "A" / "B"
    album.mkdir(parents=True)
    ids = [_add(worker, album / f"{i}.flac", job_id=JOB, finding_type=JOB) for i in range(501)]
    assert worker.retire_vanished_findings(JOB) == 501
    assert {_row(worker, i)["status"] for i in ids} == {"resolved"}
