"""MusicBrainz is asked about a hundred recordings per request; only the ones
that don't fit their track are asked about by themselves."""

from types import SimpleNamespace

import pytest

from core.library2 import mb_recordings
from core.repair_jobs import mbid_mismatch_detector as job_module
from core.repair_jobs.base import JobContext, JobResult
from tests.library2.test_native_duplicate_review import library, copy  # noqa: F401


def _recording(mbid, title):
    return {"id": mbid, "title": title, "artist-credit": [{"artist": {"name": "Artist"}}]}


class _Client:
    def __init__(self, titles, fail=False):
        self.titles, self.fail, self.batches, self.single = titles, fail, [], []

    def get_recordings(self, mbids):
        self.batches.append(list(mbids))
        if self.fail:
            raise RuntimeError("503")
        return {m: _recording(m, self.titles[m]) for m in mbids if m in self.titles}

    def get_recording(self, mbid, includes=None, raise_on_error=False):
        self.single.append(mbid)
        return _recording(mbid, self.titles.get(mbid, "Merged into this"))


def _run(library, client, subjects, monkeypatch):
    findings = []
    context = JobContext(db=library[0], config_manager=library[1], transfer_folder="", mb_client=client,
                         create_finding=lambda **f: findings.append(f) or True)
    monkeypatch.setattr(job_module, "SERVER_ISSUE_WAITS", (0, 0, 0, 0))
    result = JobResult()
    job_module.MbidMismatchDetectorJob()._scan_recordings(context, result, subjects, 0.55)
    return result, findings


@pytest.fixture
def subjects(library):
    out = []
    for n, title in enumerate(("Right", "Wrong", "Merged into this", "Also Right")):
        tid, fid, path = copy(library, title=title, isrc=None)
        out.append({"track_id": tid, "file_id": fid, "path": str(path), "title": title, "album_id": 1,
                    "artist_name": "Artist", "musicbrainz_recording_id": f"0000000{n}-0000-4000-8000-000000000000"})
    return out


def test_one_request_answers_the_ones_that_fit(library, subjects, monkeypatch):
    ids = [s["musicbrainz_recording_id"] for s in subjects]
    client = _Client({ids[0]: "Right", ids[1]: "Quite Another Thing", ids[3]: "Also Right"})
    result, findings = _run(library, client, subjects, monkeypatch)
    assert len(client.batches) == 1 and client.single == [ids[1], ids[2]]
    assert len(findings) == 1 and result.errors == 0
    again, _f = _run(library, client, subjects, monkeypatch)
    assert len(client.batches) == 1 and len(client.single) == 2      # every answer was kept


def test_a_failed_batch_asks_one_by_one(library, subjects, monkeypatch):
    client = _Client({s["musicbrainz_recording_id"]: s["title"] for s in subjects}, fail=True)
    result, findings = _run(library, client, subjects, monkeypatch)
    assert len(client.single) == 4 and not findings and not result.stopped_early


def test_a_refused_batch_is_the_last_one_tried(library, monkeypatch):
    """each of the next ones waited its own two and a half minutes"""
    many = []
    for n in range(9):
        tid, fid, path = copy(library, title=f"Song {n}", isrc=None)
        many.append({"track_id": tid, "file_id": fid, "path": str(path), "title": f"Song {n}", "album_id": 1,
                     "artist_name": "Artist", "musicbrainz_recording_id": f"0000000{n}-0000-4000-8000-000000000000"})
    monkeypatch.setattr(mb_recordings, "BATCH", 3)
    client = _Client({s["musicbrainz_recording_id"]: s["title"] for s in many}, fail=True)
    _run(library, client, many, monkeypatch)
    assert len({tuple(b) for b in client.batches}) == 1 and len(client.single) == 9


def test_the_client_asks_the_search_index(monkeypatch):
    from core.musicbrainz_client import MusicBrainzClient
    client = MusicBrainzClient.__new__(MusicBrainzClient)
    asked = []
    one, two = "00000000-0000-4000-8000-000000000000", "00000001-0000-4000-8000-000000000000"
    monkeypatch.setattr(client, "_get", lambda path, params=None: asked.append((path, params)) or SimpleNamespace(
        json=lambda: {"recordings": [_recording(one, "A"), _recording("not-asked", "B")]}), raising=False)
    assert list(client.get_recordings([one, two, ""])) == [one]
    path, params = asked[0]
    assert path == "/recording" and params["query"] == f"rid:{one} OR rid:{two}" and params["limit"] == 100
    assert mb_recordings.BATCH == 100
