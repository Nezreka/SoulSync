"""A member list that takes long to work out is served while it is renewed.

On a 1.2M-track library the list takes minutes, and downloads move the member
counter all the time, so every page of the artist grid worked it out again.
"""
import threading

import pytest

from core.library2 import member_version

SQL = "SELECT id FROM lib2_artists"


@pytest.fixture
def slow(imported_conn, legacy_db, monkeypatch):
    """every list counts as slow; refreshes are queued for the test to run"""
    import database.music_database as mdb
    queued = []
    monkeypatch.setattr(member_version, "SLOW_S", -1.0)
    monkeypatch.setattr(member_version, "_COST_FACTOR", 0.0)
    monkeypatch.setattr(member_version, "_spawn", queued.append)
    monkeypatch.setattr(mdb, "get_database", lambda *a, **k: legacy_db)
    member_version.clear()
    yield queued
    member_version.clear()


def _add(conn, name):
    added = conn.execute("INSERT INTO lib2_artists(name) VALUES(?)", (name,)).lastrowid
    conn.commit()
    return added


def test_the_last_list_is_served_and_renewed_behind_it(imported_conn, slow):
    first = member_version.cached_member_ids(imported_conn, SQL)
    assert member_version.cached_member_ids(imported_conn, SQL) == first and not slow
    new = _add(imported_conn, "Someone New")
    assert member_version.cached_member_ids(imported_conn, SQL) == first
    assert member_version.cached_member_ids(imported_conn, SQL) == first
    assert len(slow) == 1, "one renewal at a time"
    slow.pop()()
    assert new in member_version.cached_member_ids(imported_conn, SQL) and not slow


def test_renewals_are_spaced_by_what_they_cost(imported_conn, slow, monkeypatch):
    member_version.cached_member_ids(imported_conn, SQL)
    for hit in member_version._slow.values():
        hit.cost = 60.0
    monkeypatch.setattr(member_version, "_COST_FACTOR", 10.0)
    _add(imported_conn, "Someone New")
    member_version.cached_member_ids(imported_conn, SQL)
    assert not slow


def test_the_list_is_there_after_a_restart(imported_conn, slow, monkeypatch):
    first = member_version.cached_member_ids(imported_conn, SQL)
    member_version.clear()   # a new process
    monkeypatch.setattr(member_version, "_select_ids",
                        lambda *a: pytest.fail("the page worked the list out itself"))
    assert member_version.cached_member_ids(imported_conn, SQL) == first
    assert len(slow) == 1, "and it is renewed"


def test_first_pages_wait_for_one_pass(imported_conn, legacy_db, slow, monkeypatch):
    passes = []
    real = member_version._select_ids
    started, go = threading.Event(), threading.Event()

    def counted(conn, sql):
        passes.append(1)
        started.set()
        go.wait(10)
        return real(conn, sql)

    monkeypatch.setattr(member_version, "_select_ids", counted)
    answers = []

    def page():
        conn = legacy_db._get_connection()
        try:
            answers.append(member_version.cached_member_ids(conn, SQL))
        finally:
            conn.close()

    pages = [threading.Thread(target=page) for _ in range(3)]
    for thread in pages:
        thread.start()
    assert started.wait(10)
    go.set()
    for thread in pages:
        thread.join(10)
    assert len(passes) == 1 and len(answers) == 3 and answers[0] == answers[1] == answers[2]


def test_a_quick_list_is_never_stale(imported_conn, slow, monkeypatch):
    monkeypatch.setattr(member_version, "SLOW_S", 60.0)
    member_version.cached_member_ids(imported_conn, SQL)
    new = _add(imported_conn, "Someone New")
    assert new in member_version.cached_member_ids(imported_conn, SQL)
    assert not slow
