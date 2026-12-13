"""a retag files a finding for one file in every few: each one counted every
pending finding (150k+) to keep the file -> finding map current, inside the
write transaction, half of the job. while the count is fresh (and nothing was
put back) the newest id is enough."""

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
    cur = conn.execute("INSERT INTO repair_findings (details_json) VALUES (?)",
                       (json.dumps({"validation": {"file_id": file_id}}),))
    return cur.lastrowid


def _setup(tmp_path):
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    conn = _db(str(tmp_path / "f.db"))
    _insert(conn, 1)
    conn.commit()
    validation._json_file_links(conn)  # builds the map and counts once
    return conn


def test_a_new_finding_joins_the_map_without_a_count(tmp_path):
    conn = _setup(tmp_path)
    seen = []
    conn.set_trace_callback(lambda sql: seen.append(sql) if "COUNT(*)" in sql else None)
    fid = _insert(conn, 2)
    validation._note_own_finding(conn, fid, 2)
    conn.set_trace_callback(None)
    assert seen == []
    assert fid in validation._JSON_LINKS['links']['2']
    assert validation._JSON_LINKS['key'][2] == fid


def test_after_a_finding_was_put_back_it_counts_again(tmp_path):
    conn = _setup(tmp_path)
    validation.forget_pending_count()
    seen = []
    conn.set_trace_callback(lambda sql: seen.append(sql) if "COUNT(*)" in sql else None)
    fid = _insert(conn, 2)
    validation._note_own_finding(conn, fid, 2)
    conn.set_trace_callback(None)
    assert seen


def test_another_finding_in_between_is_not_added(tmp_path):
    conn = _setup(tmp_path)
    _insert(conn, 3)  # someone else's, not in the map
    fid = _insert(conn, 2)
    validation._note_own_finding(conn, fid, 2)
    assert '2' not in validation._JSON_LINKS['links']
