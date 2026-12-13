"""closing the findings of albums found complete committed once for the
whole chunk: ~700 closes held the write lock 14-22 s on a large library."""

import sqlite3
from types import SimpleNamespace

from core.repair_jobs import missing_cover_art as mca


class _Counting(sqlite3.Connection):
    commits = 0

    def commit(self):
        type(self).commits += 1
        return super().commit()

    def close(self):  # shared by the test
        pass


def _db(n):
    conn = sqlite3.connect(":memory:", factory=_Counting)
    conn.execute("CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, status TEXT,"
                 " finding_type TEXT, entity_type TEXT, entity_id TEXT, user_action TEXT,"
                 " resolved_at TEXT, updated_at TEXT)")
    conn.executemany("INSERT INTO repair_findings (job_id, status, finding_type, entity_type, entity_id)"
                     " VALUES ('missing_cover_art', 'pending', 'missing_cover_art', 'album', ?)",
                     [(f"lib2:{i}",) for i in range(n)])
    conn.commit()
    _Counting.commits = 0
    return conn


def test_closes_are_committed_in_small_batches(monkeypatch):
    monkeypatch.setattr(mca, "_RESOLVE_BATCH", 100)
    conn = _db(250)
    closed = mca._resolve_complete(SimpleNamespace(_get_connection=lambda: conn),
                                   "missing_cover_art", range(250))
    assert closed == 250
    assert _Counting.commits == 3
    assert conn.execute("SELECT COUNT(*) FROM repair_findings WHERE status='pending'").fetchone()[0] == 0


def test_only_the_listed_albums_close():
    conn = _db(10)
    closed = mca._resolve_complete(SimpleNamespace(_get_connection=lambda: conn),
                                   "missing_cover_art", [1, 2, 3])
    assert closed == 3
    assert conn.execute("SELECT COUNT(*) FROM repair_findings WHERE status='pending'").fetchone()[0] == 7


class _LockedOnce:
    """a connection whose first write meets a locked database"""

    def __init__(self, conn, fails=1):
        self.conn, self.fails, self.rollbacks = conn, fails, 0

    def execute(self, sql, params=()):
        if sql.startswith("UPDATE") and self.fails:
            self.fails -= 1
            raise sqlite3.OperationalError("database is locked")
        return self.conn.execute(sql, params)

    def commit(self):
        return self.conn.commit()

    def rollback(self):
        self.rollbacks += 1
        return self.conn.rollback()

    def close(self):
        pass


def test_a_locked_batch_is_tried_again(monkeypatch):
    monkeypatch.setattr(mca, "_RESOLVE_RETRY_PAUSES", (0.0, 0.0))
    conn = _LockedOnce(_db(5))
    closed = mca._resolve_complete(SimpleNamespace(_get_connection=lambda: conn),
                                   "missing_cover_art", range(5))
    assert closed == 5
    assert conn.rollbacks == 1


def test_a_batch_still_locked_is_said_and_the_rest_go_on(monkeypatch, caplog):
    monkeypatch.setattr(mca, "_RESOLVE_RETRY_PAUSES", (0.0,))
    monkeypatch.setattr(mca, "_RESOLVE_BATCH", 2)
    conn = _LockedOnce(_db(4), fails=2)
    with caplog.at_level("WARNING"):
        closed = mca._resolve_complete(SimpleNamespace(_get_connection=lambda: conn),
                                       "missing_cover_art", range(4))
    assert closed == 2                     # the first batch gave up, the second closed
    assert "could not close" in caplog.text


def _reopen(path):
    return sqlite3.connect(path)


def test_the_close_uses_the_entity_index(tmp_path):
    """with the indexes of the real table and many pending findings of the
    job, a hundred ids must not walk every pending finding"""
    import inspect
    import re
    conn_path = str(tmp_path / "plan.db")
    conn = sqlite3.connect(conn_path)
    conn.execute("CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, status TEXT,"
                 " finding_type TEXT, severity TEXT, entity_type TEXT, entity_id TEXT,"
                 " user_action TEXT, resolved_at TEXT, updated_at TEXT)")
    conn.execute("CREATE INDEX idx_rf_entity ON repair_findings (entity_type, entity_id)")
    conn.execute("CREATE INDEX idx_rf_open_counts ON repair_findings (status, job_id, finding_type, severity)")
    conn.executemany("INSERT INTO repair_findings (job_id, status, finding_type, severity, entity_type, entity_id)"
                     " VALUES ('missing_cover_art', 'pending', 'missing_cover_art', 'info', 'album', ?)",
                     [(f"lib2:{i}",) for i in range(5000)])
    conn.execute("ANALYZE")
    # the planner statistics of a large library (sampled ANALYZE): with them
    # the three equalities look cheaper than a hundred entity lookups
    conn.execute("DELETE FROM sqlite_stat1")
    conn.executemany("INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('repair_findings', ?, ?)",
                     [("idx_rf_entity", "71088 501 1"), ("idx_rf_open_counts", "71088 1001 501 334 334")])
    conn.commit()
    conn.close()
    conn = _reopen(conn_path)
    src = inspect.getsource(mca._resolve_complete)
    where = re.search(r'"WHERE (.*?)"\n\s*f"(AND entity_type.*?)\(', src, re.S)
    sql = ("UPDATE repair_findings SET status = 'resolved' WHERE " + where.group(1)
           + where.group(2).replace('{', '').replace('}', '') + "(" + ",".join("?" * 100) + ")")
    plan = " ".join(str(r) for r in conn.execute("EXPLAIN QUERY PLAN " + sql,
                                                 ["missing_cover_art", *[f"lib2:{i}" for i in range(100)]]))
    assert "idx_rf_entity" in plan
