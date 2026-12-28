"""a finished library upgrade stays finished, and nothing after the import can
fail it or make it start over (#2542)"""

from __future__ import annotations

from contextlib import closing

import pytest

from core.library2 import bootstrap, importer, path_drift


def _on(_key, default=None):
    return default


def _start(db):
    return bootstrap.run_bootstrap_if_needed(db, _on)


def _sql(db, *lines):
    with closing(db._get_connection()) as conn:
        for line in lines:
            conn.execute(line)
        conn.commit()


def _count(db, table):
    with closing(db._get_connection()) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


@pytest.fixture
def done_db(legacy_db):
    _sql(legacy_db, "CREATE TABLE IF NOT EXISTS profiles(id INTEGER PRIMARY KEY, name TEXT, "
                    "library_mode TEXT, library_root TEXT)")
    assert _start(legacy_db)["success"] is True
    return legacy_db


@pytest.mark.parametrize("change", [
    "INSERT INTO profiles(name) VALUES('kid')",
    "INSERT INTO lib2_library_roots(prefix, profile_id) VALUES('/new-music/', 1)",
    "DELETE FROM lib2_library_roots",
])
def test_a_profile_or_a_folder_is_no_new_library(done_db, change):
    _sql(done_db, change)
    assert _start(done_db) == {"skipped": "already_done"}
    assert bootstrap.get_state(done_db)["attempts"] == 1


def test_what_was_deleted_since_stays_deleted(done_db):
    before = _count(done_db, "lib2_track_files")
    assert before
    _sql(done_db, "DELETE FROM lib2_track_files", "DELETE FROM lib2_track_artists",
         "DELETE FROM lib2_tracks", "INSERT INTO profiles(name) VALUES('kid')")
    _start(done_db)
    assert _count(done_db, "lib2_tracks") == 0


def test_an_old_library_that_really_changed_is_still_imported(done_db):
    _sql(done_db, "UPDATE legacy_tracks SET title='another one'")
    assert _start(done_db).get("success") is True
    assert bootstrap.get_state(done_db)["attempts"] == 2


def test_same_source_reads_only_what_it_knows():
    a = '{"_profiles":[[1]],"_revision":0,"_roots":[],"tracks":[5,"9"]}'
    assert bootstrap.same_source(a, a.replace("[[1]]", "[[1],[2]]"))
    assert not bootstrap.same_source(a, a.replace('[5,"9"]', '[6,"9"]'))
    assert not bootstrap.same_source(a, a.replace('"_revision":0', '"_revision":1'))
    for nothing in (None, "", "not json", "[]", "3"):
        assert not bootstrap.same_source(nothing, a)


def test_a_file_that_cannot_be_read_does_not_fail_the_upgrade(legacy_db, monkeypatch):
    def broken(*_a, **_k):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(path_drift, "scan_path_drift", broken)
    assert _start(legacy_db)["success"] is True
    assert bootstrap.get_state(legacy_db)["status"] == "done"
    assert _count(legacy_db, "lib2_tracks")


def test_one_bad_batch_and_the_rest_is_still_looked_at(done_db, monkeypatch):
    seen = []
    real = path_drift.scan_path_drift

    def sometimes(database, **kwargs):
        seen.append(kwargs["file_ids"])
        if len(seen) == 1:
            raise UnicodeEncodeError("utf-8", "\udce9", 0, 1, "surrogates not allowed")
        return real(database, **kwargs)

    monkeypatch.setattr(path_drift, "scan_path_drift", sometimes)
    stats = path_drift.reconcile_imported_path_drift(done_db, batch_size=1)
    assert len(seen) == _count(done_db, "lib2_track_files") > 1
    assert stats["failed_batches"] == 1


def test_the_file_check_says_how_far_it_is_and_goes_on_from_there(legacy_db, monkeypatch):
    monkeypatch.setattr(path_drift, "_storage_unreachable", lambda *_a, **_k: False)
    real = path_drift.reconcile_imported_path_drift
    monkeypatch.setattr(path_drift, "reconcile_imported_path_drift",
                        lambda db, **k: real(db, **{**k, "batch_size": 1}))
    looked, stages = [], []
    batch = path_drift._reconcile_batch

    class Killed(BaseException):
        """the container was stopped: nothing gets to clean up"""

    def one(database, ids, *rest):
        state = bootstrap.get_state(database)
        stages.append((state["stage"], state["current"], state["total"]))
        if len(looked) == 1 and not stopped:
            stopped.append(True)
            raise Killed
        looked.extend(ids)
        return batch(database, ids, *rest)

    stopped: list = []
    monkeypatch.setattr(path_drift, "_reconcile_batch", one)
    with pytest.raises(Killed):
        _start(legacy_db)
    total = _count(legacy_db, "lib2_track_files")
    assert total > 1
    assert stages[0] == (importer.FILES_STAGE, 0, total)
    assert stages[1] == (importer.FILES_STAGE, 1, total)

    # the next start: the claim is left from a process that is gone
    _sql(legacy_db, "UPDATE lib2_bootstrap_state SET status='failed', owner_token=NULL")
    assert bootstrap.get_state(legacy_db)["resume_stage"] == importer.FILES_STAGE
    assert _start(legacy_db)["success"] is True
    # no file twice, and none left out
    assert len(looked) == len(set(looked)) == total
