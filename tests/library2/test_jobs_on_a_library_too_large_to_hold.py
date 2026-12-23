"""the jobs that read every file's record at once ran out of memory, then were
refused: above the limit they look at a few columns first."""

import os
from contextlib import closing

import pytest

from core.library2 import maintenance_subjects as ms
from core.library2.album_changes import AlbumChanges
from core.repair_jobs.base import JobContext
from tests.library2.test_native_duplicate_review import library, copy, states  # noqa: F401


@pytest.fixture
def large(monkeypatch):
    monkeypatch.setattr(ms, "MAX_WHOLE_READ_FILES", 0)


def _context(library, **kw):
    findings = []
    return JobContext(db=library[0], config_manager=library[1], transfer_folder=str(library[3]),
                      create_finding=lambda **f: findings.append(f) or True, **kw), findings


def test_missing_files_take_two_looks(library, large):
    from core.repair_jobs.dead_file_cleaner import DeadFileCleanerJob
    _t, kept, _p = copy(library)
    _t, gone, path = copy(library, title="Gone", isrc=None)
    _t, made_up, _p = copy(library, title="Made up", isrc=None, source="navidrome")
    with closing(library[0]._get_connection()) as conn:
        conn.execute("UPDATE lib2_track_files SET path='Artist/Album/01-01 - Made up.mp3',"
                     " file_state='missing_suspected' WHERE id=?", (made_up,))
        conn.commit()
    path.unlink()
    context, findings = _context(library)
    first = DeadFileCleanerJob().scan(context)
    assert first.errors == 0 and not findings
    assert states(library) == {kept: "active", gone: "missing_suspected", made_up: "missing_suspected"}
    second = DeadFileCleanerJob().scan(context)
    assert states(library)[gone] == "missing_confirmed" and states(library)[made_up] == "missing_suspected"
    assert second.findings_created == 1 and findings[0]["file_path"] == str(path)


def test_a_folder_is_listed_once(library, large, monkeypatch):
    from core.library2 import paths
    from core.repair_jobs.dead_file_cleaner import DeadFileCleanerJob
    for n in range(6):
        copy(library, title=f"S{n}", isrc=None)
    looks, real = [], paths.resolve_lib2_path
    monkeypatch.setattr(paths, "resolve_lib2_path", lambda *a, **k: looks.append(1) or real(*a, **k))
    context, _findings = _context(library)
    result = DeadFileCleanerJob().scan(context)
    assert len(looks) == 1 and result.scanned == 6 and set(states(library).values()) == {"active"}


def test_a_dropped_mount_marks_nothing(library, large, monkeypatch):
    from core.repair_jobs import dead_file_cleaner as module
    monkeypatch.setattr(module, "_GUARD_MIN_FILES", 2)
    files = [copy(library, title=f"S{i}", isrc=None) for i in range(3)]
    for _t, _f, path in files:
        os.unlink(path)
    context, _findings = _context(library)
    result = module.DeadFileCleanerJob().scan(context)
    assert "Nothing was marked missing" in result.stopped_early
    assert set(states(library).values()) == {"active"}


def test_unknown_artists_are_found_by_name(library, large):
    from core.repair_jobs.unknown_artist_recovery import UnknownArtistRecoveryJob
    copy(library)
    tid, _f, _p = copy(library, artist="Unknown Artist", album="Lost", isrc=None)
    context, _findings = _context(library)
    assert [s["track_id"] for s in UnknownArtistRecoveryJob()._subjects(context, [])] == [tid]


def _albums(library, sizes):
    for album, songs in sizes.items():
        for n in range(songs):
            copy(library, album=album, title=f"{album} {n}", isrc=None)


def test_editions_are_reviewed_a_few_albums_at_a_time(library, large, monkeypatch):
    from core.library2 import edition_review
    from core.repair_jobs.album_edition_review import AlbumEditionReviewJob
    _albums(library, {"Big": 3, "Other": 3, "Single": 1})
    asked = []

    def propose(_db, _cfg, album_id, file_subjects=None, **_k):
        assert {s["album_id"] for s in file_subjects} == {album_id}
        asked.append(album_id)
        used = len(asked) == 1
        return {"artist_name": "Artist", "album_title": "x", "source": "deezer", "album_id": "1" if used else "2",
                "observed_release_ids": {"deezer": "1"}, "candidates": [{"source": "deezer", "album_id": "1"}]}
    monkeypatch.setattr(edition_review, "propose_album_edition", propose)
    context, findings = _context(library, album_changes=AlbumChanges(library[0], "album_edition_review", {}))
    result = AlbumEditionReviewJob().scan(context)
    assert len(asked) == 2 and len(findings) == 1 and result.errors == 0
    assert AlbumChanges(library[0], "album_edition_review", {}).left() is not None


def test_a_sweep_loads_only_the_albums_it_can_judge(library, monkeypatch):
    from core.library2 import completeness
    from core.repair_jobs.album_completeness import AlbumCompletenessJob
    _albums(library, {"Big": 3, "Single": 1})
    loaded = []
    monkeypatch.setattr(completeness, "load_album_catalogue",
                        lambda _d, _c, _conn, album_id, **k: loaded.append(k.get("enrich")))
    context, _findings = _context(library, album_changes=AlbumChanges(library[0], "album_completeness", {}))
    result = AlbumCompletenessJob().scan(context)
    assert loaded == [False] and result.errors == 0 and result.scanned == 1


def test_the_next_turn_of_a_sweep_does_not_narrow_it_again(library, monkeypatch):
    """the narrowing reads every file (12 min on a loaded disk): once a pass,
    not once a turn"""
    from core.library2 import completeness
    from core.repair_jobs.album_completeness import AlbumCompletenessJob
    _albums(library, {"Big": 3, "Other": 3, "Single": 1})
    monkeypatch.setattr(completeness, "load_album_catalogue", lambda *a, **k: None)
    reads, real = [], AlbumCompletenessJob._worth_loading
    monkeypatch.setattr(AlbumCompletenessJob, "_worth_loading",
                        staticmethod(lambda c, s: reads.append(1) or real(c, s)))
    changes = AlbumChanges(library[0], "album_completeness", {})
    context, _findings = _context(library, album_changes=changes)
    context.slice_ends = 0.0
    first = AlbumCompletenessJob().scan(context)
    assert first.unfinished and reads == [1]
    context, _findings = _context(library, album_changes=changes.left())
    second = AlbumCompletenessJob().scan(context)
    assert not second.unfinished and reads == [1]
    assert first.scanned + second.scanned == 2
