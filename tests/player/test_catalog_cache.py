"""the player's video catalog cache: a cold read of one view must not hold
up the others, and the same view asked twice at once reads once. #2816: one
build per view at a time, on its own thread; a request waits a bounded time
for it, never the whole build."""

from __future__ import annotations

import threading
import time

import pytest

import api.player as player_api
from core.single_flight import SingleFlight, StillBuilding


class _Conn:
    def close(self):
        pass


class _VDB:
    def _get_connection(self):
        return _Conn()


def test_a_slow_view_does_not_block_another(monkeypatch):
    monkeypatch.setattr(player_api, "_cache", {})
    monkeypatch.setattr(player_api, "_catalog_builds", SingleFlight("test-catalog"))
    monkeypatch.setattr(player_api, "get_video_db", lambda: _VDB())
    release = threading.Event()
    reads = []

    def read_all(conn, movies, shows, youtube, _library_of=None):
        reads.append((movies, shows, youtube))
        if movies:  # the slow view
            release.wait(5)
        return {"view": (movies, shows, youtube)}

    monkeypatch.setattr(player_api.catalog, "read_all", read_all)
    slow = threading.Thread(target=player_api._read_catalog, args=(True, True, True), daemon=True)
    slow.start()
    time.sleep(0.05)
    t0 = time.monotonic()
    fast = player_api._read_catalog(False, True, False)
    assert time.monotonic() - t0 < 1.0
    assert fast == {"view": (False, True, False)}
    release.set()
    slow.join(5)


def test_the_same_view_twice_at_once_reads_once(monkeypatch):
    monkeypatch.setattr(player_api, "_cache", {})
    monkeypatch.setattr(player_api, "_catalog_builds", SingleFlight("test-catalog"))
    monkeypatch.setattr(player_api, "get_video_db", lambda: _VDB())
    reads = []

    def read_all(conn, movies, shows, youtube, _library_of=None):
        reads.append(1)
        time.sleep(0.2)
        return {"n": len(reads)}

    monkeypatch.setattr(player_api.catalog, "read_all", read_all)
    out = []
    threads = [threading.Thread(target=lambda: out.append(player_api._read_catalog(True, False, False)))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(reads) == 1
    assert out == [{"n": 1}] * 4


def _fresh(monkeypatch, read_all):
    builds = SingleFlight("test-catalog")
    monkeypatch.setattr(player_api, "_cache", {})
    monkeypatch.setattr(player_api, "_catalog_builds", builds)
    monkeypatch.setattr(player_api, "get_video_db", lambda: _VDB())
    monkeypatch.setattr(player_api, "_library_of", lambda vdb: None)
    monkeypatch.setattr(player_api.catalog, "read_all", read_all)
    return builds


def test_twenty_cold_requests_one_build(monkeypatch):
    """#2816: every tab and device asking at once used to build its own"""
    reads = []

    def read_all(conn, movies, shows, youtube, _library_of=None):
        reads.append(1)
        time.sleep(0.3)
        return {"n": len(reads)}

    _fresh(monkeypatch, read_all)
    out = []
    threads = [threading.Thread(target=lambda: out.append(player_api._read_catalog(True, True, True)))
               for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(reads) == 1
    assert out == [{"n": 1}] * 20


def test_a_cold_request_gives_its_thread_back(monkeypatch):
    """no copy and a slow build: the request answers busy after the wait,
    the build carries on, and the next ask gets it"""
    release = threading.Event()
    reads = []

    def read_all(conn, movies, shows, youtube, _library_of=None):
        reads.append(1)
        release.wait(5)
        return {"built": True}

    builds = _fresh(monkeypatch, read_all)
    monkeypatch.setattr(player_api, "_COLD_WAIT_SECONDS", 0.2)
    t0 = time.monotonic()
    with pytest.raises(StillBuilding):
        player_api._read_catalog(True, True, True)
    assert time.monotonic() - t0 < 1.0
    with pytest.raises(StillBuilding):   # joins the same build, doesn't start another
        player_api._read_catalog(True, True, True)
    assert len(reads) == 1
    release.set()
    for _ in range(50):
        if not builds.running((True, True, True)):
            break
        time.sleep(0.05)
    assert player_api._read_catalog(True, True, True) == {"built": True}
    assert len(reads) == 1


def test_a_stale_copy_is_served_at_once_with_one_build_behind_it(monkeypatch):
    release = threading.Event()
    reads = []

    def read_all(conn, movies, shows, youtube, _library_of=None):
        reads.append(1)
        release.wait(5)
        return {"new": True}

    builds = _fresh(monkeypatch, read_all)
    key = (True, True, True)
    player_api._cache[key] = (time.monotonic() - 120, {"old": True})
    t0 = time.monotonic()
    got = [player_api._read_catalog(*key) for _ in range(10)]
    assert time.monotonic() - t0 < 0.5
    assert got == [{"old": True}] * 10
    assert builds.builds == 1
    release.set()
    for _ in range(50):
        if not builds.running(key):
            break
        time.sleep(0.05)
    assert player_api._read_catalog(*key) == {"new": True}


def test_busy_says_when_to_ask_again():
    from flask import Flask
    app = Flask(__name__)
    with app.test_request_context():
        resp = player_api._busy_building()
    assert resp.status_code == 503
    assert resp.headers["Retry-After"] == "5"
