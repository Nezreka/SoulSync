"""a restart in the middle of a download: the songs that hadn't come yet go on
the wishlist instead of nowhere (#3140)."""

from __future__ import annotations

import pytest

from core.downloads import history, interrupted
from core.wishlist.service import WishlistService
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


@pytest.fixture
def wishlist(db):
    service = WishlistService.__new__(WishlistService)
    service._database = db
    return service


def _track(n, artist="Band"):
    return {"id": f"track{n:03d}", "name": f"Song Number {n}", "artists": [{"name": artist}],
            "album": {"id": "alb1", "name": "Record", "images": [], "album_type": "album"}, "duration_ms": 180000 + n}


def _start(db, batch="b1", playlist="album_1", tracks=None, album=True, **kw):
    history.record_sync_history_start(
        db, batch, playlist, "Record", tracks or [_track(1), _track(2), _track(3)], album,
        {"id": "alb1", "name": "Record"} if album else None, {"id": "ar1", "name": "Band"} if album else None,
        False, **kw)


def _wished(db, profile=1):
    return sorted(row["spotify_data"]["name"] for row in db.get_wishlist_tracks(profile_id=profile))


def _open(db):
    conn = db._get_connection()
    try:
        return [r[0] for r in conn.execute("SELECT batch_id FROM sync_history WHERE completed_at IS NULL")]
    finally:
        conn.close()


def _own(db, title, artist="Band", album="Record"):
    conn = db._get_connection()
    try:
        conn.execute("INSERT INTO lib2_artists(id, name, sort_name) VALUES(1, ?, ?)", (artist, artist))
        conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES(1, 1, ?)", (album,))
        conn.execute("INSERT INTO lib2_tracks(id, album_id, title, track_number) VALUES(1, 1, ?, 1)", (title,))
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id) VALUES(1, 1)")
        conn.execute("INSERT INTO lib2_track_files(id, track_id, path, format, is_primary) VALUES(1, 1, '/m/1.flac', 'flac', 1)")
        conn.commit()
    finally:
        conn.close()


def test_what_never_came_is_on_the_wishlist_once(db, wishlist):
    _own(db, "Song Number 2")
    _start(db)

    assert interrupted.rescue(db, wishlist_service=wishlist) == {"runs": 1, "songs": 2}

    assert _wished(db) == ["Song Number 1", "Song Number 3"]
    assert _open(db) == []
    assert interrupted.rescue(db, wishlist_service=wishlist) == {"runs": 0, "songs": 0}


def test_a_download_with_an_end_is_left_alone(db, wishlist):
    _start(db)
    db.update_sync_history_completion("b1", tracks_found=0, tracks_downloaded=2, tracks_failed=1)

    assert interrupted.rescue(db, wishlist_service=wishlist)["songs"] == 0
    assert _wished(db) == []


def test_what_you_cancelled_stays_cancelled(db, wishlist):
    db.add_to_wishlist_ignore("track001", track_name="Song Number 1", artist_name="Band", reason="cancelled")
    _start(db)

    interrupted.rescue(db, wishlist_service=wishlist)

    assert _wished(db) == ["Song Number 2", "Song Number 3"]


def test_running_ones_syncs_and_old_ones_are_not_touched(db, wishlist):
    _start(db, batch="running")
    _start(db, batch="sync_pl_1", playlist="pl1", album=False)
    _start(db, batch="old")
    conn = db._get_connection()
    conn.execute("UPDATE sync_history SET started_at = datetime('now', '-9 days') WHERE batch_id = 'old'")
    conn.commit()
    conn.close()

    assert interrupted.rescue(db, wishlist_service=wishlist, running={"running"}) == {"runs": 0, "songs": 0}
    assert sorted(_open(db)) == ["old", "running", "sync_pl_1"]


def test_a_big_playlist_of_somebody_else_goes_on_their_list_whole(db, wishlist):
    other = db.create_profile("Kim")
    _start(db, playlist="pl9", album=False, tracks=[_track(n) for n in range(120)], profile_id=other)

    assert interrupted.rescue(db, wishlist_service=wishlist) == {"runs": 1, "songs": 120}
    assert len(_wished(db, other)) == 120 and _wished(db) == []


def test_a_wishlist_run_only_gets_its_end(db, wishlist):
    _start(db, playlist="wishlist", album=False)

    assert interrupted.rescue(db, wishlist_service=wishlist) == {"runs": 0, "songs": 0}
    assert _open(db) == [] and _wished(db) == []


def test_a_failure_leaves_it_for_the_next_start(db, wishlist, monkeypatch):
    _start(db)
    monkeypatch.setattr("core.downloads.master.preview_ownership", lambda *a, **k: 1 / 0)

    assert interrupted.rescue(db, wishlist_service=wishlist)["songs"] == 0
    assert _open(db) == ["b1"]


def test_the_start_tells_you_and_leaves_what_is_already_running(db, wishlist, monkeypatch):
    import threading

    from core import runtime_state
    said = []
    monkeypatch.setattr("core.wishlist_service.get_wishlist_service", lambda: wishlist)
    monkeypatch.setattr(runtime_state, "add_activity_item", lambda *a, **k: said.append(a))
    monkeypatch.setitem(runtime_state.download_batches, "new", {"phase": "analysis"})
    _start(db)
    _start(db, batch="new", tracks=[_track(9)])

    interrupted.start(db, lambda key, default=None: default)
    for thread in threading.enumerate():
        if thread.name == "interrupted-downloads":
            thread.join(20)

    assert said and said[0][2].startswith("3 songs")
    assert _open(db) == ["new"]


def test_the_server_does_it_after_the_staged_albums_are_in():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[2] / "web_server.py").read_text(encoding="utf-8")
    assert 0 < source.index("_repair_staged_paths, get_database()") < source.index("interrupted.start(get_database()")
