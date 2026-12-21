"""looking for an earlier finding that has no file path read every finding
without one: the statistics say a path names three rows, and sqlite took
"no path" for a path. 4 findings a second on 1.4M rows."""

from contextlib import closing

import pytest

from core.repair_worker import RepairWorker
from database.music_database import MusicDatabase


@pytest.mark.parametrize("finding_type, details, index", [
    # any of these reads one type's or one kind's rows: sqlite versions pick
    # differently between them
    ("native_duplicate_releases", {"pair_key": "1:2"},
     ("idx_rf_type", "idx_rf_inbox", "idx_rf_entity", "PRIMARY KEY")),
    ("incomplete_album", {"owned": 3}, ("idx_rf_entity",)),
])
def test_it_is_looked_up_by_its_subject(tmp_path, monkeypatch, finding_type, details, index):
    db = MusicDatabase(str(tmp_path / "music.db"))
    with closing(db._get_connection()) as conn:
        conn.executemany(
            "INSERT INTO repair_findings(job_id,finding_type,severity,status,entity_type,entity_id,file_path,"
            "title,description,details_json,created_at) "
            "VALUES('other','other','info','pending','album',?,?,'t','d','{}',?)",
            # fixed times: left to the clock, a run that crossed a second got
            # other statistics, and with them another index
            [(f"lib2:{n}", None if n % 3 else f"/m/{n}.flac", f"2026-01-01 00:00:0{n % 2}")
             for n in range(3000)])
        conn.commit()
        conn.execute("ANALYZE repair_findings")
        conn.execute("UPDATE sqlite_stat1 SET stat='1364002 3' WHERE idx='idx_rf_path'")
        conn.commit()
    plans, real = [], db._get_connection

    class _Cursor:
        def __init__(self, cursor):
            self._c = cursor

        def execute(self, sql, params=()):
            if "file_path IS NULL" in sql and sql.lstrip().startswith("SELECT"):
                plans.extend(r[3] for r in real().execute("EXPLAIN QUERY PLAN " + sql, params))
            self._c.execute(sql, params)
            return self

        def __getattr__(self, name):
            return getattr(self._c, name)

    class _Conn:
        def __init__(self, conn):
            self._c = conn

        def cursor(self):
            return _Cursor(self._c.cursor())

        def __getattr__(self, name):
            return getattr(self._c, name)
    worker = RepairWorker(db)
    monkeypatch.setattr(db, "_get_connection", lambda: _Conn(real()))
    make = lambda: worker._create_finding(   # noqa: E731
        job_id="job", finding_type=finding_type, severity="info", entity_type="album",
        entity_id="lib2:1", file_path=None, title="t", description="d", details=dict(details))
    assert make() is True and make() is False      # the second refreshes the first
    used = [p for p in plans if "repair_findings" in p]
    assert used and all(any(i in p for i in index) for p in used), used
    assert not any("idx_rf_path" in p or "status" in p for p in used), used


def test_the_release_pairs_are_read_once_a_run(tmp_path, monkeypatch):
    from core.repair_jobs.base import JobResult, RepairJob
    db = MusicDatabase(str(tmp_path / "music.db"))
    worker = RepairWorker(db)
    made = []

    class _Pairs(RepairJob):
        job_id = "native_duplicate_detector"
        display_name = "Pairs"

        def scan(self, context):
            for pair in ("1:2", "3:4", "1:2", "5:6"):
                made.append(context.create_finding(
                    job_id=self.job_id, finding_type="native_duplicate_releases", severity="info",
                    entity_type="album", entity_id="lib2:" + pair[0], file_path=None, title="t",
                    description="d", details={"pair_key": pair}))
            return JobResult()
    worker._jobs, worker._jobs_loaded = {"native_duplicate_detector": _Pairs()}, True
    monkeypatch.setattr(worker, "_ensure_jobs_loaded", lambda: None)
    monkeypatch.setattr(worker, "retire_vanished_findings", lambda *a, **k: None)
    parsed, real = [], db._get_connection

    def connection():
        conn = real()
        conn.set_trace_callback(lambda sql: parsed.append(sql) if "$.pair_key" in sql else None)
        return conn
    monkeypatch.setattr(db, "_get_connection", connection)
    worker._run_job("native_duplicate_detector", forced=True)
    assert made == [True, True, False, True] and len(parsed) == 1
    with closing(real()) as conn:       # dismissed while nothing runs: stays so
        conn.execute("UPDATE repair_findings SET status='dismissed' WHERE entity_id='lib2:3'")
        conn.commit()
    made.clear()
    worker._run_job("native_duplicate_detector", forced=True)
    assert made == [False] * 4 and worker._release_pairs is None
    with closing(real()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM repair_findings").fetchone()[0] == 3
