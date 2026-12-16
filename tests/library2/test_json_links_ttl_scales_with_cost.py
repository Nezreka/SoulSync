"""the file -> finding map is rebuilt whole when it ages out (every 5 min).
on 330k pending findings one rebuild took 70-120 s, so a Library Re-tag spent
a third of its time rebuilding a map that only aged. the age that forces a
rebuild now grows with what the last whole build cost (ten times it), and
stays 5 min for a map that is cheap to build."""

from __future__ import annotations

import json
import sqlite3

import pytest

from core.library2 import validation


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(validation.time, "monotonic", lambda: now[0])
    return now


def _db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, "
                 "details_json TEXT, status TEXT DEFAULT 'pending')")
    conn.execute("INSERT INTO repair_findings (details_json) VALUES (?)",
                 (json.dumps({"validation": {"file_id": 7}}),))
    conn.commit()
    return conn


def _passes(monkeypatch, clock, cost):
    passes = []
    real = validation._json_link_rows

    def slow(conn, where="", params=()):
        if not where:              # a whole pass
            passes.append(1)
            clock[0] += cost
        return real(conn, where, params)
    monkeypatch.setattr(validation, "_json_link_rows", slow)
    return passes


def test_an_expensive_map_is_kept_longer(tmp_path, monkeypatch, clock):
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, cost=0.0)
    conn = _db(str(tmp_path / "f.db"))
    passes = _passes(monkeypatch, clock, cost=100.0)
    validation._json_file_links(conn)
    assert passes == [1]
    clock[0] += validation._JSON_LINKS_TTL + 1        # past 5 min, under 10 x 100 s
    validation._json_file_links(conn)
    assert passes == [1]
    clock[0] += 10 * 100.0                            # past ten times the cost
    validation._json_file_links(conn)
    assert passes == [1, 1]


def test_a_cheap_map_still_ages_out_after_five_minutes(tmp_path, monkeypatch, clock):
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, cost=0.0)
    conn = _db(str(tmp_path / "f.db"))
    passes = _passes(monkeypatch, clock, cost=0.5)
    validation._json_file_links(conn)
    clock[0] += validation._JSON_LINKS_TTL + 1
    validation._json_file_links(conn)
    assert passes == [1, 1]
