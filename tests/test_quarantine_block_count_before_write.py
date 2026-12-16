"""Recording a quarantine source block counted the table (for the size cap)
inside the write transaction, after the INSERT: on a busy disk the COUNT took
15 s with the write lock held. It is counted before the write now; the cap
still holds."""
import sqlite3

import pytest

import database.music_database as mod


@pytest.fixture()
def db(tmp_path):
    return mod.MusicDatabase(database_path=str(tmp_path / "music.db"))


def _traced(db, monkeypatch):
    statements = []
    real = db._get_connection

    def traced():
        conn = real()
        try:
            conn.set_trace_callback(statements.append)
        except Exception:  # noqa: BLE001 - a wrapper: trace its raw connection
            getattr(conn, "_conn", conn).set_trace_callback(statements.append)
        return conn
    monkeypatch.setattr(db, "_get_connection", traced)
    return statements


def test_the_count_runs_before_the_write(db, monkeypatch):
    statements = _traced(db, monkeypatch)
    assert db.add_quarantine_source_block("u", "a.mp3", "t")
    flat = [" ".join(s.split()) for s in statements]
    count = [i for i, s in enumerate(flat) if "COUNT(*) FROM quarantine_source_blocks" in s]
    insert = [i for i, s in enumerate(flat) if s.startswith("INSERT OR IGNORE INTO quarantine_source_blocks")]
    assert count and insert and count[0] < insert[0]


def test_the_cap_still_drops_the_oldest(db, monkeypatch):
    monkeypatch.setattr(db, "QUARANTINE_BLOCK_CAP", 3)
    for n in range(5):
        assert db.add_quarantine_source_block("u", f"{n}.mp3", "t")
    assert db.get_quarantine_source_blocks() == {("u", "2.mp3"), ("u", "3.mp3"), ("u", "4.mp3")}
    # a repeat inserts nothing and drops nothing
    assert not db.add_quarantine_source_block("u", "4.mp3", "t")
    assert len(db.get_quarantine_source_blocks()) == 3
