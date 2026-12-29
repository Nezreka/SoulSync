"""The friend copies keeper sweeps finished copies every round (30 s). The
sweep was a DELETE, and an SQLite DELETE asks for the write lock even when it
matches nothing: on a busy library it waited behind other writers for up to
30 s and failed with "database is locked" ten times in an hour, on a server
with no friend copies at all. It now looks first and only deletes when there
is something to delete."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from core.friends import copies_in as IN


class _Db:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        IN.ensure_tables(self.conn.cursor())
        self.sent = []
        self.conn.set_trace_callback(self.sent.append)

    @contextmanager
    def _get_connection(self):
        yield self.conn


def _pull(db, ref, state, moved_at, path=""):
    db.conn.execute("INSERT INTO friend_pulls (ref, friend_id, kind, item_id, state, path, created_at, moved_at) "
                    "VALUES (?, 1, 'track', 1, ?, ?, ?, ?)", (ref, state, path, moved_at, moved_at))
    db.conn.commit()


def _writes(db):
    return [s for s in db.sent if s.lstrip().upper().startswith(("DELETE", "UPDATE", "INSERT", "BEGIN"))]


def test_nothing_to_clear_never_asks_for_the_write_lock():
    db = _Db()
    _pull(db, "fresh", IN.DONE, moved_at=1_000_000.0)       # finished, but not old enough
    db.sent.clear()
    IN._sweep(db, 1_000_000.0 + 60)
    assert _writes(db) == []
    assert db.conn.execute("SELECT COUNT(*) FROM friend_pulls").fetchone()[0] == 1


def test_old_finished_copies_still_go():
    db = _Db()
    _pull(db, "old", IN.DONE, moved_at=0.0)
    _pull(db, "live", IN.QUEUED, moved_at=0.0)
    IN._sweep(db, IN.KEEP + 10)
    assert [r[0] for r in db.conn.execute("SELECT ref FROM friend_pulls")] == ["live"]
