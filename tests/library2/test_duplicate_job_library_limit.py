"""a whole-library duplicate review of 1.2M files ran the process out of
memory. above the limit it looks for the copies inside each album, with few
columns, and reads the full record of those files only."""

import pytest

from core.repair_jobs import native_duplicate_detector as job_module
from core.repair_jobs.base import JobContext
from tests.library2.test_native_duplicate_review import library, copy  # noqa: F401


def _context(library, **kw):
    findings, progress = [], []
    return JobContext(
        db=library[0], config_manager=library[1], transfer_folder=str(library[3]),
        create_finding=lambda **f: findings.append(f) or True, playlist_membership=lambda: {},
        report_progress=lambda **p: progress.append(p), **kw), findings, progress


def test_a_large_library_is_reviewed_album_by_album(library, monkeypatch):
    from core.library2 import duplicate_review
    _t, one, _p = copy(library, album="One")
    _t, two, _p = copy(library, album="One", fmt="mp3")
    copy(library, album="Two")                       # the same song elsewhere
    copy(library, album="One", title="Other", isrc="CHABC7654321")
    monkeypatch.setattr(job_module, "MAX_LIBRARY_FILES", 1)
    for name in ("active_file_subjects", "find_duplicate_candidates"):
        monkeypatch.setattr(job_module, name, lambda *_a, **_k: pytest.fail("loaded the library"))
    loaded, real = [], duplicate_review.active_file_subjects
    monkeypatch.setattr(duplicate_review, "active_file_subjects", lambda *a, **k: (
        loaded.append(k.get("file_ids")) or real(*a, **k)))
    context, findings, _progress = _context(library)
    result = job_module.NativeDuplicateDetectorJob().scan(context)
    tracks = [f for f in findings if f["finding_type"] == "native_duplicate_tracks"]
    assert [{t["file_id"] for t in f["details"]["tracks"]} for f in tracks] == [{one, two}]
    assert loaded == [[one, two]] and not result.stopped_early and result.errors == 0


def test_album_review_finds_what_the_full_review_finds(library):
    from core.library2.duplicate_review import find_album_duplicates, find_duplicate_candidates
    for fields in ({"fmt": "flac"}, {"fmt": "mp3"}, {"title": "Song (feat. Guest)", "isrc": None},
                   {"title": "Song (Live)", "isrc": None}, {"title": "Part 1", "isrc": None},
                   {"title": "Part 2", "isrc": None}, {"album": "Other"}):
        copy(library, **fields)
    db, config, *_ = library
    whole = find_duplicate_candidates(db, config, playlist_membership={},
                                      settings={"ignore_cross_album": True})
    parts = [c for _n, found in find_album_duplicates(db, config, playlist_membership={}) for c in found]
    key = lambda found: sorted((sorted(t["file_id"] for t in c["tracks"]),   # noqa: E731
                                c["recommended_file_id"], c["review_token"]) for c in found)
    assert whole and key(parts) == key(whole)


def test_a_library_at_the_limit_runs(library, monkeypatch):
    copy(library, album="One")
    copy(library, album="Two")
    monkeypatch.setattr(job_module, "MAX_LIBRARY_FILES", 2)
    context, findings, _progress = _context(library)
    result = job_module.NativeDuplicateDetectorJob().scan(context)
    assert not result.stopped_early and len(findings) == 1


@pytest.mark.parametrize("by", ["files", "artist"])
def test_a_scoped_run_is_never_refused(library, monkeypatch, by):
    _a, _af, pa = copy(library, artist="Someone", album="One")
    _b, _bf, pb = copy(library, artist="Someone", album="Two")
    monkeypatch.setattr(job_module, "MAX_LIBRARY_FILES", 1)
    scope = {"file_paths": [str(pa), str(pb)]} if by == "files" else {"artist_name": "Someone"}
    context, findings, _progress = _context(library, scope=scope)
    result = job_module.NativeDuplicateDetectorJob().scan(context)
    assert not result.stopped_early and len(findings) == 1


@pytest.mark.parametrize("limit", [1, 1000])
def test_a_library_scan_does_not_end_the_review(library, monkeypatch, limit):
    """the scan after a download pauses the jobs for a moment. the review took
    that for a stop and was recorded as complete with nothing reviewed"""
    copy(library, album="One")
    copy(library, album="One", fmt="mp3")
    monkeypatch.setattr(job_module, "MAX_LIBRARY_FILES", limit)
    releases = [{"albums": [{"id": n, "title": "T", "artist_name": "A"}], "recommended_album_id": n}
                for n in (1, 2, 3)]
    monkeypatch.setattr(job_module, "find_catalogue_duplicates", lambda *_a, **_k: releases)
    pauses = []

    def paused():           # every other question: paused, then going again
        pauses.append(1)
        return len(pauses) % 2 == 0
    context, findings, _progress = _context(library, is_paused=paused)
    result = job_module.NativeDuplicateDetectorJob().scan(context)
    kinds = [f["finding_type"] for f in findings]
    assert kinds.count("native_duplicate_releases") == 3 and kinds.count("native_duplicate_tracks") == 1
    assert result.scanned and pauses and not result.errors


def test_a_batch_finds_its_library_folder_once(library, monkeypatch):
    from contextlib import closing
    from core.library2 import paths
    from core.library2.duplicate_review import find_album_duplicates
    db, config, root, _transfer = library
    for n in range(4):
        _t, fid, path = copy(library, album="One", title=f"S{n // 2}", isrc=None, fmt="flac" if n % 2 else "mp3")
        folder = root / "Artist" / "One"
        folder.mkdir(parents=True, exist_ok=True)
        path.rename(folder / path.name)
        with closing(db._get_connection()) as conn:     # as a media server stores it
            conn.execute("UPDATE lib2_track_files SET path=? WHERE id=?",
                         (f"/server/music/Artist/One/{path.name}", fid))
            conn.commit()
    walks, real = [], paths._resolve_lib2_path
    monkeypatch.setattr(paths, "_resolve_lib2_path", lambda *a, **k: walks.append(a[0]) or real(*a, **k))
    found = [c for _n, groups in find_album_duplicates(db, config, playlist_membership={}) for c in groups]
    assert len(found) == 2 and len(walks) == 1


@pytest.mark.parametrize("limit, status", [(1, "pending"), (1000, "resolved")])
def test_only_a_pass_over_every_pair_closes_old_reviews(library, monkeypatch, limit, status):
    """above the limit nobody looked across albums, so a review of copies in
    two of them not being filed again says nothing"""
    import json
    from contextlib import closing
    _t, one, _p = copy(library, album="One", title="A", isrc=None)
    _t, two, _p = copy(library, album="Two", title="B", isrc=None)
    with closing(library[0]._get_connection()) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, finding_type TEXT,"
            " severity TEXT, status TEXT, entity_type TEXT, entity_id TEXT, title TEXT, details_json TEXT,"
            " user_action TEXT, resolved_at TEXT, updated_at TEXT)")
        conn.execute(
            "INSERT INTO repair_findings (job_id, finding_type, severity, status, entity_type, entity_id, title,"
            " details_json) VALUES ('native_duplicate_detector', 'native_duplicate_tracks', 'info', 'pending',"
            " 'track', 'lib2:1', 'Duplicate', ?)", (json.dumps({"tracks": [{"file_id": one}, {"file_id": two}]}),))
        conn.commit()
    monkeypatch.setattr(job_module, "MAX_LIBRARY_FILES", limit)
    context, _findings, _progress = _context(library)
    result = job_module.NativeDuplicateDetectorJob().scan(context)
    with closing(library[0]._get_connection()) as conn:
        assert conn.execute("SELECT status FROM repair_findings").fetchone()[0] == status
    assert not result.errors
