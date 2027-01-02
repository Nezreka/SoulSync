"""#2955: with "Flag Year Differences" off, the job's own Auto-apply still wrote
the year (and genre) it says it leaves alone."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from core.library2 import retag
from core.repair_jobs.library_retag import LibraryRetagJob


@pytest.mark.parametrize("checks, keys, written", [
    ({"year": "differs", "title": "mismatch"}, ["year", "title"], ["title"]),
    ({"year": "differs"}, ["year"], None),
    ({"title": "mismatch"}, ["title"], "every field"),
])
def test_auto_apply_leaves_a_quiet_difference(monkeypatch, checks, keys, written):
    calls = []
    entry = {"track_id": 1, "has_changes": True, "title": "Song", "file_path": "/m/a.flac",
             "validation": {"checks": checks},
             "diff": [{"file_key": k, "field": k, "changed": True} for k in keys]}
    monkeypatch.setattr(retag, "tag_preview", lambda *a, **k: [dict(entry)])
    monkeypatch.setattr(retag, "track_contexts", lambda conn, ids, **k: [{"id": 1}])
    monkeypatch.setattr(retag, "write_tags", lambda db, ids, *, options, **k: calls.append(options) or {
        "written": 1, "failed": 0, "changes": []})
    options = retag.retag_options({"auto_apply": True})
    result = SimpleNamespace(scanned=0, errors=0, auto_fixed=0, findings_created=0, findings_skipped_dedup=0)
    context = SimpleNamespace(
        db=SimpleNamespace(_get_connection=lambda: SimpleNamespace(close=lambda: None)), config_manager=None,
        check_stop=lambda: False, wait_if_paused=lambda: False, report_change=None, report_progress=None,
        update_progress=None, create_finding=None)
    monkeypatch.setattr("core.repair_jobs.library_retag._resolve_clean", lambda *a: None)
    subject = {"track_id": 1, "file_id": 2, "path": "/m/a.flac", "artist_name": "A", "title": "Song"}
    LibraryRetagJob()._scan_chunk(context, [subject], result, options, "existing", "off", "batch",
                                  {"total": 0, "planned": False, "done": 0}, first=True)
    assert result.errors == 0
    if written is None:
        assert calls == []
    elif written == "every field":
        assert calls == [options]
    else:
        assert [c["fields"] for c in calls] == [written]


# ── and with Auto-apply off it isn't filed (#3215) ───────────────────────────

def _scan(monkeypatch, checks, diff, refiled=False):
    """(the rows of every finding filed, the songs that read clean)"""
    filed, clean = [], []
    entry = {"track_id": 1, "has_changes": True, "title": "Song", "file_path": "/m/a.flac",
             "validation": {"checks": checks}, "diff": [{"field": d["file_key"], "changed": True, **d} for d in diff]}
    if refiled:
        entry["refiled"] = [{"field": "Artist", "file_key": "artist"}]
    monkeypatch.setattr(retag, "tag_preview", lambda *a, **k: [dict(entry)])
    monkeypatch.setattr(retag, "track_contexts", lambda conn, ids, **k: [{"id": 1}])
    monkeypatch.setattr("core.repair_jobs.library_retag._resolve_clean", lambda db, job, ids: clean.extend(ids))
    result = SimpleNamespace(scanned=0, errors=0, auto_fixed=0, findings_created=0, findings_skipped_dedup=0)
    context = SimpleNamespace(
        db=SimpleNamespace(_get_connection=lambda: SimpleNamespace(close=lambda: None)), config_manager=None,
        check_stop=lambda: False, wait_if_paused=lambda: False, report_change=None, report_progress=None,
        update_progress=None, create_finding=lambda **kw: filed.append(kw) or True)
    subject = {"track_id": 1, "file_id": 2, "path": "/m/a.flac", "artist_name": "A", "title": "Song"}
    LibraryRetagJob()._scan_chunk(context, [subject], result, retag.retag_options({}), "light", "off", "batch",
                                  {"total": 0, "planned": False, "done": 0}, first=True)
    assert result.errors == 0
    return filed, clean


@pytest.mark.parametrize("field", ["genre", "year"])
def test_nothing_but_a_quiet_difference_is_no_finding(monkeypatch, field):
    filed, clean = _scan(monkeypatch, {field: "differs"}, [{"file_key": field}])
    assert filed == [] and clean == [1]


def test_the_quiet_one_is_left_out_beside_a_real_one(monkeypatch):
    filed, clean = _scan(monkeypatch, {"year": "differs", "title": "mismatch"},
                         [{"file_key": "year", "manual": True}, {"file_key": "title"}])
    assert [[d["file_key"] for d in f["details"]["diff"]] for f in filed] == [["title"]] and clean == []
    assert "year" not in filed[0]["description"]


@pytest.mark.parametrize("state", ["missing", "mismatch"])
def test_a_blank_one_or_one_asked_for_is_filed(monkeypatch, state):
    filed, clean = _scan(monkeypatch, {"genre": state}, [{"file_key": "genre"}])
    assert [[d["file_key"] for d in f["details"]["diff"]] for f in filed] == [["genre"]] and clean == []


def test_a_song_that_moved_to_another_release_is_still_filed(monkeypatch):
    monkeypatch.setattr(retag, "refiled_options", lambda options, entry: options)
    filed, clean = _scan(monkeypatch, {"genre": "differs"}, [{"file_key": "genre"}], refiled=True)
    assert [[d["file_key"] for d in f["details"]["diff"]] for f in filed] == [["artist"]] and clean == []


def test_the_ones_already_filed_go(tmp_path):
    from core.repair_jobs.library_retag import _close_quiet
    db = SimpleNamespace(_get_connection=lambda: sqlite3.connect(tmp_path / "f.db"))
    rows = {
        "only quiet": ({"genre": "differs"}, ["genre"], "pending"),
        "beside another": ({"genre": "differs", "title": "mismatch"}, ["genre", "title"], "pending"),
        "blank": ({"genre": "missing"}, ["genre"], "pending"),
        "no rows kept": ({"genre": "differs"}, [], "pending"),
        "put away": ({"genre": "differs"}, ["genre"], "dismissed"),
    }
    conn = db._get_connection()
    conn.execute("CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, finding_type TEXT, title TEXT,"
                 " status TEXT, user_action TEXT, resolved_at TEXT, updated_at TEXT, details_json TEXT)")
    for title, (checks, keys, status) in rows.items():
        conn.execute("INSERT INTO repair_findings (job_id, finding_type, title, status, details_json)"
                     " VALUES ('library_retag', 'library_retag', ?, ?, ?)", (title, status, json.dumps(
                         {"validation": {"checks": checks}, "diff": [{"file_key": k, "changed": True} for k in keys]})))
    conn.commit()
    _close_quiet(db, "library_retag")
    assert dict(conn.execute("SELECT title, status || COALESCE(' ' || user_action, '') FROM repair_findings")) == {
        "only quiet": "resolved obsolete", "beside another": "pending", "blank": "pending",
        "no rows kept": "pending", "put away": "dismissed"}
