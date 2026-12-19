"""the pending count behind the file -> finding map is not read per file.

every call counted the pending findings (a quarter of a million rows) to
see whether one was put back, twice per file: a third of a cover art scan.
while the newest id stays the same the count is read at most every 30 s;
a new finding is still seen on the next call.
"""

from __future__ import annotations

import json
import sqlite3

from core.library2 import validation


def _db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS repair_findings (id INTEGER PRIMARY KEY, "
        "details_json TEXT, status TEXT DEFAULT 'pending')")
    return conn


def _insert(conn, file_id):
    conn.execute("INSERT INTO repair_findings (details_json) VALUES (?)",
                 (json.dumps({"validation": {"file_id": file_id}}),))
    conn.commit()


def _counts(conn):
    seen = []
    conn.set_trace_callback(lambda sql: seen.append(sql) if "COUNT(*)" in sql else None)
    return seen


def test_the_count_is_not_read_again_on_every_call(tmp_path):
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    conn = _db(str(tmp_path / "f.db"))
    _insert(conn, 1)
    validation._json_file_links(conn)
    counts = _counts(conn)

    for _ in range(20):
        assert set(validation._json_file_links(conn)) == {"1"}

    assert counts == []


def test_a_new_finding_is_still_seen_at_once(tmp_path):
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    conn = _db(str(tmp_path / "f.db"))
    _insert(conn, 1)
    validation._json_file_links(conn)
    _insert(conn, 2)
    assert set(validation._json_file_links(conn)) == {"1", "2"}


def test_after_the_interval_the_count_is_read_again(tmp_path):
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    conn = _db(str(tmp_path / "f.db"))
    _insert(conn, 1)
    validation._json_file_links(conn)
    validation._JSON_LINKS['counted'] -= validation._JSON_LINKS_COUNT_EVERY + 1
    counts = _counts(conn)
    validation._json_file_links(conn)
    assert len(counts) == 1


def test_reopening_a_finding_makes_the_next_lookup_count(tmp_path):
    from types import SimpleNamespace

    from core.repair_worker import RepairWorker

    path = str(tmp_path / "f.db")
    conn = _db(path)
    conn.execute("ALTER TABLE repair_findings ADD COLUMN user_action TEXT")
    conn.execute("ALTER TABLE repair_findings ADD COLUMN resolved_at TEXT")
    conn.execute("ALTER TABLE repair_findings ADD COLUMN updated_at TEXT")
    conn.execute("INSERT INTO repair_findings (details_json, status) VALUES (?, 'dismissed')",
                 (json.dumps({"validation": {"file_id": 5}}),))
    conn.commit()
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    validation._json_file_links(conn)
    worker = SimpleNamespace(db=SimpleNamespace(_get_connection=lambda: _db(path)))

    assert RepairWorker.reopen_finding(worker, 1)
    assert set(validation._json_file_links(conn)) == {"5"}
