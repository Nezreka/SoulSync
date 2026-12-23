"""the reconcile asked for a track without a file every hour, the wishlist's
sweep found the song under another row and dropped the wish, and an hour later
it was asked for again: 4,600 wishes in and out per hour on one library."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import core.wishlist.library_match as library_match
from core.library import manual_library_match as mlm
from core.library2.monitor_sync import reconcile_track_wishlist
from core.library2.owned_elsewhere import KEEP_DAYS, remember, still_owned
from core.wishlist.processing import _check_one_owned
from tests.library2.test_monitor_sync import _FakeDB, _add_artist, _add_track


def _library(conn):
    artist = _add_artist(conn, "Twice", spotify_id="tw-sp")
    missing = _add_track(conn, artist, "Song", monitored=1, with_file=False, spotify_id="miss-sp")
    owned = _add_track(conn, artist, "Song", monitored=1, with_file=True, spotify_id="own-sp")
    conn.commit()
    path = conn.execute("SELECT path FROM lib2_track_files WHERE track_id=?", (owned,)).fetchone()[0]
    return _FakeDB(conn.execute("PRAGMA database_list").fetchone()[2]), missing, path


def _wish(track_id):
    return {"source": "library_v2", "lib2_track_id": track_id}


def _asked(db):
    db.added.clear()
    stats = reconcile_track_wishlist(db, profile_id=1)
    return "miss-sp" in db.added, stats


def test_a_wish_the_sweep_dropped_is_not_asked_for_again(imported_conn, monkeypatch):
    db, missing, path = _library(imported_conn)
    assert _asked(db)[0]

    monkeypatch.setattr(library_match, "find_owned_match",
                        lambda *_a, **_k: (SimpleNamespace(file_path=path), 1.0, "Twice"))
    monkeypatch.setattr(mlm, "get_match_for_track", lambda *_a, **_k: None)
    service = SimpleNamespace(mark_track_download_result=lambda *_a, **_k: True)
    outcome = _check_one_owned(
        service, db, mlm, 1,
        {"name": "Song", "artists": ["Twice"], "id": "miss-sp", "album": "x",
         "source_info": _wish(missing)},
        "navidrome", logger=logging.getLogger("test"), log_prefix="[t]")
    assert outcome == "removed"

    asked, stats = _asked(db)
    assert not asked and stats["owned_elsewhere"] == 1


def test_it_is_asked_for_again_when_that_file_is_gone(imported_conn):
    db, missing, path = _library(imported_conn)
    assert remember(db, 1, _wish(missing), path)
    assert not _asked(db)[0]
    imported_conn.execute("UPDATE lib2_track_files SET file_state='missing_confirmed' WHERE path=?", (path,))
    imported_conn.commit()
    assert _asked(db)[0]


def test_a_note_runs_out(imported_conn):
    db, missing, path = _library(imported_conn)
    old = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS, minutes=1)
    remember(db, 1, _wish(missing), path, now=old)
    assert _asked(db)[0]


def test_a_note_is_for_its_own_profile_and_track(imported_conn):
    db, missing, path = _library(imported_conn)
    remember(db, 7, _wish(missing), path)
    assert still_owned(imported_conn, [missing], [1]) == set()
    assert still_owned(imported_conn, [missing], [7]) == {missing}
    assert still_owned(imported_conn, [missing + 1000], [7]) == set()


def test_a_wish_without_a_library_track_leaves_no_note(imported_conn):
    db, missing, path = _library(imported_conn)
    for info in (None, "", "not json", {}, {"lib2_track_id": None}, []):
        assert remember(db, 1, info, path) is False
    assert remember(db, 1, _wish(missing), "") is False
    assert still_owned(imported_conn, [missing], [1]) == set()
