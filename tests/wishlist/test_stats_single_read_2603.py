"""#2603: /api/wishlist/stats reads every wanted track to count them, which
takes a minute on a big wishlist. the page, its live poll and the downloads
page all ask, so one read answers everyone asking at once, a change to the
rows is seen at once, and counting never fills catalogue lengths."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from core.wishlist import routes as routes_module


class _Conn:
    def __init__(self, path):
        self.c = sqlite3.connect(path)

    def __enter__(self):
        return self.c

    def __exit__(self, *exc):
        self.c.close()


class _Db:
    def __init__(self, path):
        self.path = path
        with _Conn(path) as c:
            c.execute("CREATE TABLE wishlist_tracks (id INTEGER PRIMARY KEY, profile_id INTEGER)")
            c.execute("INSERT INTO wishlist_tracks (profile_id) VALUES (1)")
            c.commit()

    def _get_connection(self):
        return _Conn(self.path)

    def add(self):
        with _Conn(self.path) as c:
            c.execute("INSERT INTO wishlist_tracks (profile_id) VALUES (1)")
            c.commit()


class _SlowService:
    def __init__(self, db, delay=0.3):
        self.database, self.delay, self.reads = db, delay, 0
        self.lock = threading.Lock()

    def get_wishlist_tracks_for_count(self, profile_id=1):
        with self.lock:
            self.reads += 1
        time.sleep(self.delay)
        return [{"id": "t", "name": "x"}]

    def get_wishlist_tracks_for_download(self, profile_id=1):  # pragma: no cover - must not be used
        raise AssertionError("counting must not take the download feed's lengths")


@pytest.fixture()
def service(tmp_path, monkeypatch):
    svc = _SlowService(_Db(str(tmp_path / "w.db")))
    monkeypatch.setattr(routes_module, "get_wishlist_service", lambda: svc)
    return svc


def test_callers_at_once_share_one_read(service):
    out = []
    threads = [threading.Thread(target=lambda: out.append(routes_module._counted_tracks(1)))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(out) == 6 and service.reads == 1


def test_a_change_to_the_rows_is_seen_at_once(service):
    routes_module._counted_tracks(1)
    routes_module._counted_tracks(1)
    assert service.reads == 1          # unchanged: reused
    service.database.add()
    routes_module._counted_tracks(1)
    assert service.reads == 2          # a new row: read again


def test_the_reuse_is_brief(service, monkeypatch):
    routes_module._counted_tracks(1)
    monkeypatch.setattr(routes_module, "_STATS_TTL_S", 0.0)
    routes_module._counted_tracks(1)
    assert service.reads == 2


def test_a_failed_read_leaves_nothing_cached(service, monkeypatch):
    calls = {"n": 0}

    def boom(profile_id=1):
        calls["n"] += 1
        raise RuntimeError("db busy")
    monkeypatch.setattr(service, "get_wishlist_tracks_for_count", boom)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            routes_module._counted_tracks(1)
    assert calls["n"] == 2 and not routes_module._stats_inflight


def test_the_real_service_counts_without_filling_lengths(monkeypatch):
    from core.wishlist.service import WishlistService
    seen = {}

    def feed(self, limit=None, profile_id=1, approved_only=False, include_held=False,
             fill_durations=True):
        seen["fill"] = fill_durations
        return []
    monkeypatch.setattr(WishlistService, "get_wishlist_tracks_for_download", feed)
    WishlistService.get_wishlist_tracks_for_count(object.__new__(WishlistService), profile_id=3)
    assert seen == {"fill": False}
