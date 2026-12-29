"""A repair run started for a list of catalogue tracks: their live files are
the run's exact scope, and the AcoustID scan reads only those rows instead of
planning the whole library and filtering it page by page."""
from __future__ import annotations

import json
from types import SimpleNamespace

from flask import Flask

from tests.lib2_seed import row_conn


class _NonClosing:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, *args, **kwargs):
        return self.conn.execute(*args, **kwargs)

    def close(self):
        pass


def _db():
    conn = row_conn(":memory:")
    conn.executescript("""
        CREATE TABLE lib2_track_files(id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
                                      is_primary INTEGER DEFAULT 1, file_state TEXT DEFAULT 'active',
                                      derived_from_file_id INTEGER, owner_profile_id INTEGER);
    """)
    conn.executemany(
        "INSERT INTO lib2_track_files(id, track_id, path, file_state) VALUES (?,?,?,?)",
        [(1, 10, '/m/a.flac', 'active'), (2, 11, '/m/b.flac', 'active'),
         (3, 12, '/m/c.flac', 'active'), (4, 11, '/m/b-old.flac', 'missing_confirmed'),
         (5, 13, '', 'active')])
    return SimpleNamespace(_get_connection=lambda: _NonClosing(conn))


def test_acoustid_plan_reads_only_the_listed_files():
    from core.repair_jobs.acoustid_scanner import _track_plan
    db = _db()
    whole = _track_plan(SimpleNamespace(db=db, scope=None))
    assert len(whole) == 3
    listed = _track_plan(SimpleNamespace(db=db, scope={'file_paths': ['/m/b.flac', '/m/c.flac']}))
    assert sorted(ids for _key, ids in listed) == [(2,), (3,)]
    # an empty list scans nothing, never the whole library
    assert _track_plan(SimpleNamespace(db=db, scope={'file_paths': []})) == []


def _run(body, monkeypatch):
    import core.library_scope as library_scope
    from api import repair as repair_api
    queued = {}
    worker = SimpleNamespace(db=_db(), run_job_now=lambda job, scope=None: queued.update(job=job, scope=scope))
    monkeypatch.setattr(repair_api, "_repair_worker", lambda: worker)
    monkeypatch.setattr(library_scope, "any_own_library_exists", lambda: False)
    route = getattr(repair_api.repair_job_run, "__wrapped__", repair_api.repair_job_run)
    with Flask(__name__).test_request_context(
            "/api/repair/jobs/acoustid_scanner/run", method="POST",
            data=json.dumps(body), content_type="application/json"):
        resp = route("acoustid_scanner")
    body, status = (resp if isinstance(resp, tuple) else (resp, 200))
    return body.get_json(), status, queued


def test_run_for_listed_tracks_scopes_to_their_live_files(monkeypatch):
    answer, status, queued = _run({'track_ids': [11, 12, 99]}, monkeypatch)
    assert status == 200 and answer['scope_files'] == 2
    assert queued == {'job': 'acoustid_scanner', 'scope': {'file_paths': ['/m/b.flac', '/m/c.flac']}}


def test_bad_track_lists_are_refused(monkeypatch):
    for body in ({'track_ids': 'all'}, {'track_ids': ['x']}, {'track_ids': []}, {'track_ids': [13, 99]}):
        answer, status, queued = _run(body, monkeypatch)
        assert status == 400 and not queued


def test_no_list_keeps_the_library_wide_run(monkeypatch):
    answer, status, queued = _run({}, monkeypatch)
    assert status == 200 and queued['scope'] is None
