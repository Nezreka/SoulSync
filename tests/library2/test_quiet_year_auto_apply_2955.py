"""#2955: with "Flag Year Differences" off, the job's own Auto-apply still wrote
the year (and genre) it says it leaves alone."""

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
