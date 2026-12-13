"""the validation stored with a file's tag snapshot names the job that read
it last; a retag over a library the precache had read compared that name too
and rewrote nearly every row, nothing else having changed."""

import json

from core.library2.tag_cache import _same_snapshot


def _snapshot(source, **checks):
    return {"title": "Song", "artist": "Artist", "cover": True,
            "_validation": {"status": "ok", "source": source, "checks": checks or {"title": "correct"},
                            "checked_at": "2026-12-13T05:00:00"}}


def test_only_the_reading_job_differs():
    stored = json.dumps(_snapshot("precache"), sort_keys=True)
    assert _same_snapshot(stored, _snapshot("library_retag"))


def test_a_different_verdict_still_counts():
    stored = json.dumps(_snapshot("precache"), sort_keys=True)
    assert not _same_snapshot(stored, _snapshot("library_retag", title="mismatch"))


def test_a_different_tag_still_counts():
    stored = json.dumps(_snapshot("precache"), sort_keys=True)
    changed = _snapshot("precache")
    changed["title"] = "Other"
    assert not _same_snapshot(stored, changed)


def test_the_snapshot_handed_in_is_not_changed():
    fresh = _snapshot("library_retag")
    _same_snapshot(json.dumps(_snapshot("precache")), fresh)
    assert fresh["_validation"]["source"] == "library_retag"
