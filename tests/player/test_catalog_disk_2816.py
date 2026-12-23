"""#2816 leftovers: the video catalog kept on disk across a restart (served
only while it matches the library, never past a profile's filters), and the
request-bound single flight the games catalog and hidden gems use."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest

import api.player as player_api
from core.player import catalog_disk
from core.single_flight import SingleFlight, StillBuilding


@pytest.fixture
def kept(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_disk, "folder", lambda: tmp_path / "catalog")
    monkeypatch.setattr(catalog_disk, "_written", {})
    return tmp_path / "catalog"


@pytest.fixture
def vconn(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(str(tmp_path / "video.db"))
    c = db._get_connection()
    c.execute("INSERT INTO movies(id, title, has_file) VALUES (1, 'm', 1)")
    c.execute("INSERT INTO media_files(movie_id, relative_path, added_at) VALUES (1, 'm.mkv', '2026-01-01')")
    c.commit()
    yield db, c
    c.close()


RAW = {"genres": {1: "Drama"}, "movies": [[1, "Kids", None, 5400, "G", 7.0, [1], "2026", 1, 0, None, 9, None, None, 1],
                                          [2, "Adult", None, 5400, "R", 7.0, [1], "2026", 1, 0, None, 8, None, None, 2]],
       "shows": [], "recent_episodes": [], "youtube": []}
VIEW = (True, True, False)


def test_a_kept_copy_comes_back_as_it_was(kept):
    assert catalog_disk.save(VIEW, RAW, "fp1")
    got = catalog_disk.load(VIEW, "fp1")
    assert got == RAW                                       # genre ids are ints again
    assert not list(kept.glob("*.part"))                    # written through a temp file


def test_a_copy_that_no_longer_matches_is_never_served(kept, monkeypatch):
    catalog_disk.save(VIEW, RAW, "fp1")
    assert catalog_disk.load(VIEW, "fp2") is None           # the library changed
    assert catalog_disk.load((True, False, False), "fp1") is None   # another view's
    monkeypatch.setattr(catalog_disk, "MAX_AGE_SECONDS", -1)
    assert catalog_disk.load(VIEW, "fp1") is None           # too old
    monkeypatch.setattr(catalog_disk, "MAX_BYTES", 10)
    monkeypatch.setattr(catalog_disk, "_written", {})
    assert not catalog_disk.save((False, True, False), RAW, "fp1")   # too big to keep


def test_the_fingerprint_moves_with_the_library(vconn):
    db, c = vconn
    base = catalog_disk.fingerprint(c, db.database_path, [{"id": 1, "folders": ["/a"]}])
    assert base == catalog_disk.fingerprint(c, db.database_path, [{"id": 1, "folders": ["/a"]}])
    # a library's folders moved: titles may sit in another (maybe hidden) library now
    assert base != catalog_disk.fingerprint(c, db.database_path, [{"id": 1, "folders": ["/b"]}])
    c.execute("INSERT INTO media_files(movie_id, relative_path, added_at) VALUES (1, 'n.mkv', '2026-02-01')")
    c.commit()
    added = catalog_disk.fingerprint(c, db.database_path, [{"id": 1, "folders": ["/a"]}])
    assert added != base
    c.execute("CREATE INDEX idx_test_2816 ON movies(title)")   # the schema moved
    assert catalog_disk.fingerprint(c, db.database_path, [{"id": 1, "folders": ["/a"]}]) != added


def test_after_a_restart_the_kept_copy_is_served_at_once_with_a_build_behind(kept, monkeypatch):
    catalog_disk.save(VIEW, RAW, "fp1")
    release = threading.Event()
    builds = SingleFlight("test-catalog")
    monkeypatch.setattr(player_api, "_cache", {})
    monkeypatch.setattr(player_api, "_catalog_builds", builds)

    def build(key):
        release.wait(5)
        return {"fresh": True}
    monkeypatch.setattr(player_api, "_build_catalog", build)

    class _Conn:
        def close(self):
            pass

    class _VDB:
        database_path = "x"

        def _get_connection(self):
            return _Conn()
    monkeypatch.setattr(player_api, "get_video_db", lambda: _VDB())
    monkeypatch.setattr(player_api, "_disk_fingerprint", lambda vdb, conn: "fp1")
    t0 = time.monotonic()
    raw = player_api._read_catalog(*VIEW)
    assert time.monotonic() - t0 < 1.0
    assert raw == RAW
    assert builds.running(VIEW)
    # the kept copy is the shared read: a kids profile still gets only its own
    from api.video.kids import VideoCap
    kids = VideoCap(movie=7)
    assert [m[1] for m in player_api.shape_video_catalog(raw, True, True, False, kids)["movies"]] == ["Kids"]
    # and a library hidden from a profile stays hidden in the kept copy
    hidden = VideoCap(hidden=(1,))
    assert [m[1] for m in player_api.shape_video_catalog(raw, True, True, False, hidden)["movies"]] == ["Adult"]
    release.set()


def test_a_kept_copy_with_another_fingerprint_reads_the_library(kept, monkeypatch):
    catalog_disk.save(VIEW, RAW, "fp-old")
    monkeypatch.setattr(player_api, "_cache", {})
    monkeypatch.setattr(player_api, "_catalog_builds", SingleFlight("test-catalog"))
    monkeypatch.setattr(player_api, "_build_catalog", lambda key: {"fresh": True})
    monkeypatch.setattr(player_api, "_kept_catalog", lambda key: catalog_disk.load(key, "fp-new"))
    assert player_api._read_catalog(*VIEW) == {"fresh": True}


def test_forget_drops_every_kept_copy(kept):
    catalog_disk.save(VIEW, RAW, "fp1")
    catalog_disk.forget()
    assert catalog_disk.load(VIEW, "fp1") is None


# ── the request-bound single flight (games catalog, hidden gems) ──

def test_lead_or_join_builds_once_for_everyone_asking(monkeypatch):
    flights = SingleFlight("test")
    calls = []

    def build():
        calls.append(threading.current_thread().name)
        time.sleep(0.3)
        return {"n": len(calls)}
    out = []
    threads = [threading.Thread(target=lambda: out.append(flights.lead_or_join(7, build, 5)))
               for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(calls) == 1 and out == [{"n": 1}] * 12
    # the build ran on a request's own thread (it needs the request's profile)
    assert calls[0] != "test-build"


def test_lead_or_join_waits_a_bounded_time():
    flights = SingleFlight("test")
    release = threading.Event()
    lead = threading.Thread(target=lambda: flights.lead_or_join("k", lambda: release.wait(5), 5))
    lead.start()
    time.sleep(0.05)
    t0 = time.monotonic()
    with pytest.raises(StillBuilding):
        flights.lead_or_join("k", lambda: 1 / 0, 0.2)
    assert time.monotonic() - t0 < 1.0
    release.set()
    lead.join(5)
    assert flights.lead_or_join("k", lambda: "next", 1) == "next"   # a new build once it's done


def test_packed_dicts_name_the_columns(tmp_path):
    from database.packed_rows import packed_dicts
    c = sqlite3.connect(str(tmp_path / "x.db"))
    c.execute("CREATE TABLE g(id INTEGER, name TEXT)")
    c.executemany("INSERT INTO g VALUES (?, ?)", [(2, "b"), (1, None)])
    assert packed_dicts(c, "SELECT id, name AS title FROM g ORDER BY id") == [
        {"id": 1, "title": None}, {"id": 2, "title": "b"}]
    c.close()
