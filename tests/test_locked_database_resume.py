"""A locked database no longer loses a resumable job's progress or its run.

Overnight on a big library another writer held the database past the busy
timeout: Cover Art Filler failed at "database is locked" after 86 minutes, and
the progress it saved per chunk was lost too (the save failed silently)."""

import sqlite3
from types import SimpleNamespace

import pytest

from core.library2 import album_changes as ac
from core import repair_worker as rw


class _FlakyDb:
    """a database whose first ``fails`` connections are locked on write"""

    def __init__(self, fails):
        self.fails = fails
        self.conn = sqlite3.connect(':memory:')
        ac._ensure_tables(self.conn)

    def _get_connection(self):
        db = self

        class _Conn:
            def executemany(self, sql, rows):
                if db.fails > 0 and rows:
                    db.fails -= 1
                    raise sqlite3.OperationalError("database is locked")
                return db.conn.executemany(sql, rows)

            def commit(self):
                db.conn.commit()

            def close(self):
                pass
        return _Conn()


def _changes(db):
    changes = ac.AlbumChanges.__new__(ac.AlbumChanges)
    changes.database, changes.job_id = db, 'job'
    changes._signatures, changes._unread, changes._wanted = {1: b'a', 2: b'b'}, set(), None
    return changes


def test_a_progress_save_waits_out_a_locked_database(monkeypatch):
    monkeypatch.setattr(ac, 'SAVE_RETRY_SECONDS', 0)
    db = _FlakyDb(fails=2)
    _changes(db).checked([1, 2], now=10.0)
    assert db.conn.execute("SELECT COUNT(*) FROM lib2_job_album_checks").fetchone()[0] == 2


def test_a_save_still_locked_after_every_try_is_reported(monkeypatch, caplog):
    monkeypatch.setattr(ac, 'SAVE_RETRY_SECONDS', 0)
    db = _FlakyDb(fails=99)
    _changes(db).checked([1, 2], now=10.0)
    assert db.conn.execute("SELECT COUNT(*) FROM lib2_job_album_checks").fetchone()[0] == 0
    assert any("not saved" in r.getMessage() for r in caplog.records)


def _worker():
    worker = rw.RepairWorker.__new__(rw.RepairWorker)
    worker._lock_retries = {}
    worker.queued = []
    worker.run_job_now = lambda job_id, scope=None, background=False: worker.queued.append(job_id) or True
    return worker


LOCKED = sqlite3.OperationalError("database is locked")
RESUMABLE = SimpleNamespace(album_changes=object())


def test_a_resumable_job_that_met_a_lock_is_queued_again_three_times_at_most():
    worker = _worker()
    assert [worker._requeue_after_lock('missing_cover_art', LOCKED, RESUMABLE, None)
            for _ in range(4)] == [True, True, True, False]
    assert worker.queued == ['missing_cover_art'] * 3


@pytest.mark.parametrize("error,context", [
    (ValueError("boom"), RESUMABLE),                    # not a lock
    (LOCKED, SimpleNamespace(album_changes=None)),      # would start over
])
def test_other_failures_are_not_queued_again(error, context):
    worker = _worker()
    assert worker._requeue_after_lock('job', error, context, None) is False
    assert worker.queued == []
