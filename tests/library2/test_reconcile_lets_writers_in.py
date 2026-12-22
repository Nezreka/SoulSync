"""the Watchlist & Wishlist Reconcile holds the write lock only to write.

on 1.2M tracks it changed a few file ranks, then read every wanted track with
a file for upgrades before its next commit: four minutes in which every other
writer got "database is locked". the artist half built the wishlist payloads
of 53 artists in the transaction that changed their flags: 45 seconds.
"""

from __future__ import annotations

import sqlite3

import pytest

import core.library2.mirror_outbox as mirror_outbox
import core.library2.monitor_sync as monitor_sync
import core.library2.upgrade_attempts as upgrade_attempts
import core.library2.wishlist_mirror as wishlist_mirror
from core.library2.track_files import rank_files_by_profile
from tests.library2.test_monitor_sync import (  # noqa: F401 - the fixture's helpers
    _add_artist, _add_track, _below_target_library, _ensure_watchlist_table, _FakeDB,
)


def _path(conn):
    return conn.execute("PRAGMA database_list").fetchone()[2]


def _writer_gets_in(path):
    other = sqlite3.connect(path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


def _second_file(conn, track_id):
    """a FLAC next to the MP3: the two need ranking"""
    conn.execute("INSERT INTO lib2_track_files(track_id, path, format, bitrate) "
                 "VALUES(?, ?, 'flac', 1000)", (track_id, f"/m/{track_id}-b.flac"))
    conn.execute("UPDATE lib2_track_files SET profile_rank=99 WHERE track_id=?", (track_id,))
    conn.commit()


def test_the_upgrade_pass_runs_with_the_lock_free(imported_conn, monkeypatch):
    conn = imported_conn
    owned, _missing = _below_target_library(conn)
    _second_file(conn, owned)
    path = _path(conn)
    real, free = wishlist_mirror.upgrade_candidate_track_ids, []

    def watched(c, **kw):
        free.append(_writer_gets_in(path))
        return real(c, **kw)

    monkeypatch.setattr(wishlist_mirror, "upgrade_candidate_track_ids", watched)
    monitor_sync.reconcile_track_wishlist(_FakeDB(path), profile_id=1, upgrades_per_run=5)
    assert free == [True]
    ranks = [r[0] for r in conn.execute(
        "SELECT profile_rank FROM lib2_track_files WHERE track_id=?", (owned,))]
    assert 99 not in ranks


def test_withdrawn_upgrade_wishes_are_committed_before_the_pass(imported_conn, monkeypatch):
    conn = imported_conn
    _below_target_library(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS wishlist_tracks(id INTEGER PRIMARY KEY, "
                 "spotify_track_id TEXT, spotify_data TEXT, profile_id INTEGER)")
    conn.execute("INSERT INTO wishlist_tracks(id, spotify_track_id, spotify_data, profile_id) "
                 "VALUES(987654, 'old-wish', '{}', 2)")
    conn.commit()
    path = _path(conn)
    real, free = wishlist_mirror.upgrade_candidate_track_ids, []
    monkeypatch.setattr(upgrade_attempts, "expired_wishes", lambda *_a, **_k: [987654])

    def watched(c, **kw):
        free.append(_writer_gets_in(path))
        return real(c, **kw)

    monkeypatch.setattr(wishlist_mirror, "upgrade_candidate_track_ids", watched)
    monitor_sync.reconcile_track_wishlist(_FakeDB(path), profile_id=1, upgrades_per_run=5)
    assert free == [True]


def test_ranking_commits_only_when_asked(imported_conn):
    conn = imported_conn
    owned, _missing = _below_target_library(conn)
    for commit in (False, True):
        _second_file(conn, owned) if not commit else conn.execute(
            "UPDATE lib2_track_files SET profile_rank=99 WHERE track_id=?", (owned,))
        conn.commit()
        assert rank_files_by_profile(conn, commit=commit) == 2
        assert conn.in_transaction is not commit
        conn.commit()


@pytest.mark.parametrize("batch", [1, 2, 50])
def test_an_artists_tracks_are_mirrored_a_few_at_a_time(imported_conn, monkeypatch, batch):
    conn = imported_conn
    _ensure_watchlist_table(conn)
    artist = _add_artist(conn, "Dropped", monitored=1, spotify_id="dropped-sp")
    for n in range(5):
        _add_track(conn, artist, f"Song {n}", spotify_id=f"dropped-{n}")
    conn.commit()
    path = _path(conn)
    monkeypatch.setattr(monitor_sync, "_MIRROR_BATCH", batch, raising=False)
    real, seen = mirror_outbox.enqueue_projected_tracks, []

    def watched(c, track_ids, **kw):
        seen.append((len(track_ids), _writer_gets_in(path)))
        return real(c, track_ids, **kw)

    monkeypatch.setattr(mirror_outbox, "enqueue_projected_tracks", watched)
    db = _FakeDB(path)
    monitor_sync.reconcile_artist_watchlist(db, profile_id=1)
    assert seen and all(free for _n, free in seen)
    assert max(n for n, _free in seen) <= batch
    # the tracks keep their own explicit wish, whatever the batch size
    assert {f"dropped-{n}" for n in range(5)} <= set(db.added)
