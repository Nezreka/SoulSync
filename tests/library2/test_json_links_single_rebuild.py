"""the file -> finding map is rebuilt by one thread at a time.

once the map aged out, every post-processing worker and the running repair
job rebuilt it at once: on a quarter of a million pending findings each pass
slowed the others to about a minute, and no track was post-processed until
they were all done. a map that is only old by age is still right for the
findings it has, so while one thread rebuilds it the others use it, and a
thread that has to wait for a new map uses the one just built.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time

from core.library2 import validation


def _db(path):
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS repair_findings (id INTEGER PRIMARY KEY, "
        "details_json TEXT, status TEXT DEFAULT 'pending')")
    return conn


def _insert(conn, file_id):
    conn.execute("INSERT INTO repair_findings (details_json) VALUES (?)",
                 (json.dumps({"validation": {"file_id": file_id}}),))
    conn.commit()


def _count_passes(monkeypatch, delay=0.0):
    passes = []
    real = validation._add_json_links

    def counting(links, rows):
        passes.append(threading.current_thread().name)
        time.sleep(delay)
        return real(links, rows)

    monkeypatch.setattr(validation, "_add_json_links", counting)
    return passes


def test_an_aged_map_is_used_while_another_thread_rebuilds_it(tmp_path, monkeypatch):
    validation._JSON_LINKS.update(key=None, at=0.0, links={})
    conn = _db(str(tmp_path / "f.db"))
    _insert(conn, 7)
    built = validation._json_file_links(conn)
    validation._JSON_LINKS["at"] -= validation._JSON_LINKS_TTL + 1  # aged out
    passes = _count_passes(monkeypatch)

    assert validation._JSON_LINKS_LOCK.acquire(timeout=1)  # someone is rebuilding
    try:
        assert validation._json_file_links(conn) == built
    finally:
        validation._JSON_LINKS_LOCK.release()
    assert passes == []


def test_threads_that_find_it_aged_out_make_one_pass(tmp_path, monkeypatch):
    validation._JSON_LINKS.update(key=None, at=0.0, links={})
    path = str(tmp_path / "f.db")
    conn = _db(path)
    for file_id in range(5):
        _insert(conn, file_id)
    validation._json_file_links(conn)
    validation._JSON_LINKS["at"] -= validation._JSON_LINKS_TTL + 1
    passes = _count_passes(monkeypatch, delay=0.3)

    results = []
    start = threading.Barrier(6)

    def worker():
        own = _db(path)
        start.wait()
        results.append(validation._json_file_links(own))

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(passes) == 1
    assert len(results) == 6
    assert all(set(r) == {"0", "1", "2", "3", "4"} for r in results)


def test_a_cold_map_waits_for_the_pass_under_way(tmp_path, monkeypatch):
    validation._JSON_LINKS.update(key=None, at=0.0, links={})
    path = str(tmp_path / "f.db")
    conn = _db(path)
    _insert(conn, 1)
    passes = _count_passes(monkeypatch, delay=0.3)

    results = []
    start = threading.Barrier(3)

    def worker():
        own = _db(path)
        start.wait()
        results.append(validation._json_file_links(own))

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(passes) == 1
    assert results == [{"1": {1}}] * 3
