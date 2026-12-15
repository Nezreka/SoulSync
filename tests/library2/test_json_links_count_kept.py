"""a finding closed inside a transaction does not make the next reader
rebuild the file -> finding map.

the map keeps the pending count it has seen. a writer that closed a finding
and asked for the map before committing saw one pending fewer and stored
that; every other reader still saw the old count, with the same newest id,
which looked like a finding put back to pending: the whole map (a quarter of
a million findings) was rebuilt again and again, most of a repair job's time.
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


def _count_passes(monkeypatch):
    passes = []
    real = validation._add_json_links

    def counting(links, rows):
        rows = list(rows)
        passes.append(len(rows))
        return real(links, rows)

    monkeypatch.setattr(validation, "_add_json_links", counting)
    return passes


def test_an_uncommitted_close_does_not_rebuild_the_map_for_others(tmp_path, monkeypatch):
    validation._JSON_LINKS.update(key=None, at=0.0, links={})
    path = str(tmp_path / "f.db")
    writer, reader = _db(path), _db(path)
    for file_id in (1, 2, 3):
        writer.execute("INSERT INTO repair_findings (details_json) VALUES (?)",
                       (json.dumps({"validation": {"file_id": file_id}}),))
    writer.commit()
    validation._json_file_links(reader)
    passes = _count_passes(monkeypatch)

    writer.execute("UPDATE repair_findings SET status='resolved' WHERE id=1")
    validation._json_file_links(writer)      # sees its own close: 2 pending
    links = validation._json_file_links(reader)  # still 3: nothing is missing
    writer.rollback()
    validation._json_file_links(reader)

    assert passes == []
    assert set(links) == {"1", "2", "3"}


def test_a_finding_put_back_after_the_map_was_built_still_rebuilds_it(tmp_path, monkeypatch):
    validation._JSON_LINKS.update(key=None, at=0.0, links={})
    path = str(tmp_path / "f.db")
    conn = _db(path)
    conn.execute("INSERT INTO repair_findings (details_json, status) VALUES (?, 'resolved')",
                 (json.dumps({"validation": {"file_id": 9}}),))
    conn.execute("INSERT INTO repair_findings (details_json) VALUES (?)",
                 (json.dumps({"validation": {"file_id": 1}}),))
    conn.commit()
    assert set(validation._json_file_links(conn)) == {"1"}

    conn.execute("UPDATE repair_findings SET status='pending' WHERE id=1")
    conn.commit()
    validation._JSON_LINKS['counted'] = 0.0  # the count is read again (every 30 s)
    assert set(validation._json_file_links(conn)) == {"1", "9"}
