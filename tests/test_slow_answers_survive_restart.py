"""a restart emptied every cache of the discover page and the library counts.
on a 1.2M-track library each takes minutes to fill, so the first page opened
took all request threads and the app looked dead for ten minutes."""

from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import flask
import pytest

import api.discover_routes as routes
import database.music_database as music_db_module
from core.discovery import shelf_store
from core.discovery.warm_refresh import refresh


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    monkeypatch.setattr(routes, "get_database",
                        lambda: SimpleNamespace(database_path=tmp_path / "m.db"), raising=False)
    monkeypatch.setattr(routes, "get_current_profile_id", lambda: 1)
    routes._DISCOVER_SHELF_CACHE.clear()
    calls = []

    def get_shelf():
        calls.append(1)
        time.sleep(0.05)
        return flask.jsonify({"built": len(calls)})

    view = routes._discover_shelf_cache()(get_shelf)
    app = flask.Flask(__name__)

    def ask(warmer=False, path="/shelf"):
        with app.test_request_context(path):
            if warmer:
                with refresh():
                    return view().get_json()["built"]
            return view().get_json()["built"]
    yield ask, calls
    routes._DISCOVER_SHELF_CACHE.clear()


def _restart():
    routes._DISCOVER_SHELF_CACHE.clear()


def test_the_warmed_answer_is_there_after_a_restart(shelf):
    ask, calls = shelf
    assert ask(warmer=True) == 1
    _restart()
    assert ask() == 1 and len(calls) == 1
    assert ask(warmer=True) == 2  # the sweep still builds the new one
    assert ask() == 2


def test_an_answer_the_warmer_never_renews_is_not_kept(shelf):
    ask, _calls = shelf
    assert ask(path="/shelf?limit=7") == 1
    _restart()
    assert ask(path="/shelf?limit=7") == 2


def test_a_slow_visit_keeps_what_the_warmer_renews(shelf, monkeypatch):
    """#2816: the sweep hadn't reached hidden gems before the restart, so the
    27 s somebody waited for it were gone"""
    from core.discovery import warm_scope
    ask, _calls = shelf
    monkeypatch.setattr(warm_scope, "_asked", set())
    monkeypatch.setattr(routes, "_SLOW_SHELF_S", 0.01)
    warm_scope.asks_for(["/shelf", "/shelf?limit=7"])
    assert ask() == 1 and ask(path="/shelf?limit=7") == 2 and ask(path="/shelf?limit=8") == 3
    _restart()
    assert ask() == 1 and ask(path="/shelf?limit=7") == 2
    assert ask(path="/shelf?limit=8") == 4  # nobody would renew it
    # and it's no answer for days when the sweep never comes
    _restart()
    monkeypatch.setattr(routes.time, "time", lambda now=time.time() + routes._VISIT_KEPT_S + 60: now)
    assert ask() == 5


def test_dropping_the_cache_drops_the_kept_answers(shelf):
    ask, _calls = shelf
    ask(warmer=True)
    routes.invalidate_discover_shelf_cache("another_shelf")
    _restart()
    assert ask() == 1
    routes.invalidate_discover_shelf_cache("get_shelf")
    assert ask() == 2
    ask(warmer=True)
    routes.invalidate_discover_shelf_cache()
    assert ask() == 4


def test_requests_for_one_shelf_build_it_once(shelf):
    ask, calls = shelf
    got = []
    threads = [threading.Thread(target=lambda: got.append(ask())) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert got == [1] * 6 and len(calls) == 1
    assert routes._discover_shelf_builds == {}


def test_an_old_or_broken_file_is_computed_again(tmp_path, monkeypatch):
    db = SimpleNamespace(database_path=tmp_path / "m.db")
    shelf_store.save(db, "g", ("k", 1), {"a": 1})
    assert shelf_store.load(db, "g", ("k", 1)) == {"a": 1}
    assert shelf_store.load(db, "g", ("k", 2)) is None
    real = time.time()
    monkeypatch.setattr(shelf_store.time, "time", lambda: real + shelf_store.MAX_AGE_S + 1)
    assert shelf_store.load(db, "g", ("k", 1)) is None
    monkeypatch.setattr(shelf_store.time, "time", lambda: real)
    (kept,) = (tmp_path / shelf_store.FOLDER).iterdir()
    kept.write_text("{")
    assert shelf_store.load(db, "g", ("k", 1)) is None


@pytest.fixture
def info(tmp_path, monkeypatch):
    cls = music_db_module.MusicDatabase
    database = cls(str(tmp_path / "m.db"))
    calls = []
    monkeypatch.setattr(database, "_database_info_for_server",
                        lambda _s=None: calls.append(1) or {"tracks": len(calls)})
    cls._db_info_cache.clear()
    cls._db_info_refreshing.clear()
    yield cls, database, calls
    cls._db_info_cache.clear()


def _refreshed(cls):
    for _ in range(100):
        if not cls._db_info_refreshing:
            return
        time.sleep(0.02)
    raise AssertionError("refresh never ended")


@pytest.mark.parametrize("lost", ["restart", "scan"])
def test_slow_counts_show_the_last_ones_while_they_are_read(info, monkeypatch, lost):
    cls, database, _calls = info
    monkeypatch.setattr(cls, "_DB_INFO_KEEP_AFTER", 0.0)
    assert database.get_database_info_for_server("plex")["tracks"] == 1
    if lost == "restart":
        cls._db_info_cache.clear()
    else:
        cls.invalidate_database_info()
    assert database.get_database_info_for_server("plex")["tracks"] == 1
    _refreshed(cls)
    assert database.get_database_info_for_server("plex")["tracks"] == 2


def test_quick_counts_are_read_again_as_before(info):
    cls, database, _calls = info
    assert database.get_database_info_for_server("plex")["tracks"] == 1
    cls.invalidate_database_info()
    assert database.get_database_info_for_server("plex")["tracks"] == 2
    assert not os.path.exists(os.path.join(os.path.dirname(database.database_path), shelf_store.FOLDER))


def test_a_database_that_is_gone_leaves_the_shelf_to_answer(shelf, monkeypatch):
    ask, _calls = shelf

    def gone():
        raise RuntimeError("db gone")
    monkeypatch.setattr(routes, "get_database", gone)
    assert ask() == 1
    assert ask(warmer=True) == 2
    routes.invalidate_discover_shelf_cache()
    assert ask() == 3

def test_shelf_budget_survives_renewals_and_oversized_reads(shelf, monkeypatch):
    ask, _ = shelf
    monkeypatch.setattr(routes, "_MAX_SHELVES", 2)
    for n in range(8):
        assert ask(path=f"/shelf?q={n}") == n + 1
    assert routes.shelf_counts()["shelves"] == 2
    monkeypatch.setattr(routes, "_MAX_SHELF_BYTES", 1)
    assert ask(warmer=True) == 9
    _restart()
    # Over-budget answers on disk are still usable without retaining them.
    assert ask() == 9
    assert routes.shelf_counts()["shelf_bytes"] == 0


def test_a_warming_shelf_shares_cold_work_and_keeps_serving_valid_hits(shelf, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    ask, calls = shelf
    entered, release = threading.Event(), threading.Event()
    store = routes._store_shelf

    def hold(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return store(*args, **kwargs)

    monkeypatch.setattr(routes, "_store_shelf", hold)
    with ThreadPoolExecutor(2) as pool:
        for cold in (True, False):
            entered.clear()
            release.clear()
            warming = pool.submit(ask, True)
            try:
                assert entered.wait(5)
                client = pool.submit(ask)
                if not cold:
                    assert client.result(timeout=3) == 1
            finally:
                release.set()
            assert warming.result() == (1 if cold else 2)
            assert client.result() == 1
    assert ask() == len(calls) == 2
    assert routes.shelf_counts()["shelf_builds"] == 0

def test_a_slow_refresh_after_restart_does_not_block_a_kept_shelf(shelf, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    ask, _ = shelf
    assert ask(warmer=True) == 1
    _restart()
    entered, release = threading.Event(), threading.Event()
    store = routes._store_shelf

    def hold(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return store(*args, **kwargs)

    monkeypatch.setattr(routes, "_store_shelf", hold)
    with ThreadPoolExecutor(2) as pool:
        warming = pool.submit(ask, True)
        try:
            assert entered.wait(5)
            assert pool.submit(ask).result(timeout=3) == 1
        finally:
            release.set()
        assert warming.result() == 2
    assert ask() == 2
