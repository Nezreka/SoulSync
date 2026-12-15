"""#2655: incremental, full and deep scans of one server library by hand,
kept inside it: a deep scan removes only that library's own titles."""

from __future__ import annotations

from core.video import library_scan
from core.video.scanner import VideoLibraryScanner
from tests.video.test_video_library_scan_on_toggle import _build, _fresh, _secs, db  # noqa: F401 - fixtures


def _seed(db):
    # read before: Heat in Movies, a 4K title the server dropped, and one in Movies it dropped
    db.upsert_movie("plex", {"server_id": "1", "title": "Heat", "tmdb_id": 949,
                             "file": {"relative_path": "/mnt/sdb/PLEX/MOVIES/Heat (1995)/Heat.mkv"}})
    db.upsert_movie("plex", {"server_id": "8", "title": "Gone 4K", "tmdb_id": 8,
                             "file": {"relative_path": "/mnt/easystore3/PLEX/4K MOVIES/Gone/Gone.2160p.mkv"}})
    db.upsert_movie("plex", {"server_id": "9", "title": "Gone", "tmdb_id": 9,
                             "file": {"relative_path": "/mnt/sdb/PLEX/MOVIES/Gone/Gone.mkv"}})


def test_a_deep_scan_of_one_library_removes_only_its_own(db):
    _seed(db)
    secs = _secs()
    got = VideoLibraryScanner(db).scan_library_sync(
        lambda: _build(secs)("movie", "4K Movies"), "movie", "4K Movies", "deep")
    assert got["state"] == "done" and got["mode"] == "deep"
    # the 4K title the server dropped goes; Movies' dropped title is not this scan's to judge
    assert db.server_ids("movies", "plex") == {"1", "2", "3", "9"}
    assert [s.read for s in secs] == [0, 1, 0, 0]


def test_a_deep_scan_with_no_known_folders_removes_nothing(db):
    _seed(db)
    secs = _secs()
    secs[1].locations = []
    VideoLibraryScanner(db).scan_library_sync(
        lambda: _build(secs)("movie", "4K Movies"), "movie", "4K Movies", "deep")
    assert "8" in db.server_ids("movies", "plex")


def test_a_full_scan_picked_by_hand_resets_and_a_read_keeps(db, monkeypatch):
    secs = _secs()
    calls = []
    real = db.upsert_movie
    monkeypatch.setattr(db, "upsert_movie",
                        lambda server, item, preserve_enrichment=True: calls.append(preserve_enrichment)
                        or real(server, item, preserve_enrichment=preserve_enrichment))
    VideoLibraryScanner(db).scan_library_sync(
        lambda: _build(secs)("movie", "4K Movies"), "movie", "4K Movies", "full")
    assert calls == [False, False]
    calls.clear()
    VideoLibraryScanner(db).scan_library_sync(
        lambda: _build(secs)("movie", "4K Movies"), "movie", "4K Movies")
    assert calls == [True, True]


def test_the_queue_carries_the_mode(db):
    secs = _secs()
    _seed(db)
    scanner = VideoLibraryScanner(db)
    got = library_scan.read_one(db, "movie", "4K Movies", build=_build(secs), scanner=scanner, mode="deep")
    assert got["mode"] == "deep" and got["library"] == "4K Movies"
    assert "8" not in db.server_ids("movies", "plex")
    # a one-library scan never moves the whole library's incremental baseline
    assert not db.get_setting("video_last_scan_at")


def test_the_api_scans_one_library_it_reads_and_refuses_others(tmp_path, monkeypatch):
    import api.video.scan  # noqa: F401 - the routes under test
    from tests.test_video_api import _make_client
    client, _ = _make_client(tmp_path)
    started = []
    monkeypatch.setattr(library_scan, "start", lambda db, libs, **kw: started.append((list(libs), kw)))
    monkeypatch.setattr(library_scan, "picks", lambda sel: [("movie", "Movies"), ("movie", "Stand-Up Comedy")])
    import core.video.sources as sources_mod
    monkeypatch.setattr(sources_mod, "resolve_video_server", lambda db=None: "plex")

    r = client.post("/api/video/scan/request",
                    json={"mode": "deep", "media_type": "movie", "library": "Stand-Up Comedy"})
    assert r.get_json() == {"status": "started", "mode": "deep", "media_type": "movie",
                            "library": "Stand-Up Comedy"}
    assert started == [([("movie", "Stand-Up Comedy")], {"manual": True, "mode": "deep"})]
    assert client.post("/api/video/scan/request",
                       json={"mode": "deep", "media_type": "movie", "library": "Nope"}).status_code == 404
    assert client.post("/api/video/scan/request",
                       json={"mode": "weird", "media_type": "movie", "library": "Movies"}).status_code == 400
    libs = client.get("/api/video/scan/libraries").get_json()["libraries"]
    assert {"kind": "movie", "title": "Stand-Up Comedy"} in libs
