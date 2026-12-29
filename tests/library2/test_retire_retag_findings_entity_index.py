"""Closing the re-tag findings of releases that moved must look them up by
entity, not walk every pending re-tag finding.

With the planner statistics of a large library and a few hundred track ids,
SQLite judged (finding_type, status) cheaper than the entity lookups and read
every pending re-tag finding (900k+, with their details) for each batch of
400 ids: minutes per batch, inside the write transaction of the release move.
"""
import sqlite3

from core.library2 import release_artist_repair as rar

# sqlite_stat1 rows as ANALYZE left them on a library with 1.36M findings
_LARGE_LIBRARY_STATS = [
    ("idx_rf_entity", "1364002 1001 1"),
    ("idx_rf_type_status", "1364002 201 167"),
    ("idx_rf_status", "1364002 1001"),
]


def _findings_db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, status TEXT,"
        " finding_type TEXT, entity_type TEXT, entity_id TEXT, details_json TEXT,"
        " user_action TEXT, resolved_at TEXT, updated_at TEXT)")
    conn.execute("CREATE INDEX idx_rf_entity ON repair_findings (entity_type, entity_id)")
    conn.execute("CREATE INDEX idx_rf_type_status ON repair_findings (finding_type, status)")
    conn.execute("CREATE INDEX idx_rf_status ON repair_findings (status)")
    album_artist = '{"diff": [{"file_key": "album_artist", "changed": true}]}'
    title_only = '{"diff": [{"file_key": "title", "changed": true}]}'
    conn.executemany(
        "INSERT INTO repair_findings (job_id, status, finding_type, entity_type, entity_id,"
        " details_json) VALUES ('library_retag', 'pending', 'library_retag', 'track', ?, ?)",
        [(f"lib2:{i}", album_artist if i % 2 else title_only) for i in range(3000)])
    conn.execute("ANALYZE")
    conn.execute("DELETE FROM sqlite_stat1")
    conn.executemany(
        "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('repair_findings', ?, ?)",
        _LARGE_LIBRARY_STATS)
    conn.commit()
    conn.close()
    return sqlite3.connect(path)


class _PlanRecorder:
    """a connection that notes the query plan of every repair_findings read"""

    def __init__(self, conn):
        self._conn = conn
        self.plans = []

    def _note(self, sql, params):
        if "repair_findings" in sql and "sqlite_master" not in sql:
            rows = self._conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
            self.plans.append(" ".join(str(r[-1]) for r in rows))

    def execute(self, sql, params=()):
        self._note(sql, params)
        return self._conn.execute(sql, params)

    def executemany(self, sql, seq):
        seq = list(seq)
        if seq:
            self._note(sql, seq[0])
        return self._conn.executemany(sql, seq)


def test_stale_retag_lookup_uses_the_entity_index(tmp_path):
    conn = _findings_db(str(tmp_path / "f.db"))
    rec = _PlanRecorder(conn)
    retired = rar._retire_stale_retag_findings(rec, range(1, 801))
    conn.commit()
    assert rec.plans, "no repair_findings query ran"
    for plan in rec.plans:
        assert "idx_rf_type_status" not in plan and "idx_rf_status" not in plan, plan
    assert any("idx_rf_entity" in p for p in rec.plans), rec.plans
    # only the album-artist findings of the given tracks close
    assert retired == 400
    open_titles = conn.execute(
        "SELECT COUNT(*) FROM repair_findings WHERE status='pending'"
        " AND CAST(SUBSTR(entity_id, 6) AS INTEGER) BETWEEN 1 AND 800").fetchone()[0]
    assert open_titles == 400
    assert conn.execute(
        "SELECT COUNT(*) FROM repair_findings WHERE status='resolved'"
        " AND CAST(SUBSTR(entity_id, 6) AS INTEGER) > 800").fetchone()[0] == 0


def test_opposite_tag_settle_uses_the_entity_index(tmp_path):
    import inspect
    import re
    from core import repair_worker
    conn = _findings_db(str(tmp_path / "g.db"))
    src = inspect.getsource(repair_worker.RepairWorker._settle_opposite_tag_findings)
    m = re.search(r'"UPDATE repair_findings(.*?)\(kind, \*ids, other\)', src, re.S)
    assert m, "settle statement not found"
    pieces = re.findall(r'f?"((?:[^"\\]|\\.)*)"', m.group(0))
    sql = "".join(pieces).replace("{','.join('?' * len(ids))}", ",".join("?" * 400))
    ids = [f"lib2:{i}" for i in range(400)]
    plan = " ".join(str(r[-1]) for r in conn.execute(
        "EXPLAIN QUERY PLAN " + sql, ("track", *ids, "library_retag")))
    assert "idx_rf_entity" in plan and "idx_rf_type_status" not in plan, plan
