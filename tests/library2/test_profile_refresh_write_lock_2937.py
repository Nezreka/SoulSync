"""A profile refresh must leave room for other writers (#2937).

one quality profile edit asks for every wanted track again. the first outbox
insert took the write lock, and every other track's payload (a dozen queries
each) was then built inside that transaction: 509 s on a 10 GB library, with
downloads, automations and notifications all failing on "database is locked".
"""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from core.library2 import mirror_outbox, wishlist_mirror
from core.library2.schema import ensure_library_v2_schema
from core.library2.wanted import recompute_wanted

TRACKS = 9


@pytest.fixture()
def lib(tmp_path):
    from database.music_database import MusicDatabase
    path = str(tmp_path / "m.db")
    db = MusicDatabase(path)
    with closing(db._get_connection()) as conn:
        ensure_library_v2_schema(conn, run_backfills=False)
        ar = conn.execute("INSERT INTO lib2_artists(name, name_key, spotify_id) "
                          "VALUES('a','a','ar')").lastrowid
        al = conn.execute("INSERT INTO lib2_albums(primary_artist_id, title, origin, spotify_id) "
                          "VALUES(?, 'b', 'library', 'al')", (ar,)).lastrowid
        ids = []
        for n in range(TRACKS):
            t = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, monitored, spotify_id) "
                             "VALUES(?,?,?,1,?)", (al, f"t{n}", n + 1, f"tr{n}")).lastrowid
            conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, position) VALUES(?,?,0)", (t, ar))
            conn.execute("INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, monitored, provenance) "
                         "VALUES('track',?,1,1,'user_explicit')", (t,))
            ids.append(t)
        conn.commit()
        profile = conn.execute("SELECT id FROM quality_profiles WHERE is_default=1").fetchone()[0]
    return db, path, ids, profile


def _locked_out(path):
    other = sqlite3.connect(path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        return False
    except sqlite3.OperationalError:
        return True
    finally:
        other.close()


def _wished(db):
    with closing(db._get_connection()) as conn:
        return {r[0].split("::")[0] for r in conn.execute("SELECT spotify_track_id FROM wishlist_tracks")}


def test_another_writer_gets_in_while_payloads_are_built(lib, monkeypatch):
    db, path, ids, profile = lib
    monkeypatch.setattr(wishlist_mirror, "_MIRROR_BATCH", 4)
    build = wishlist_mirror.track_wishlist_payload
    locked = []

    def watched(conn, track_id):
        locked.append(_locked_out(path))
        return build(conn, track_id)
    monkeypatch.setattr(wishlist_mirror, "track_wishlist_payload", watched)

    assert wishlist_mirror.refresh_quality_profile_wishlist(db, profile) == TRACKS
    assert len(locked) == TRACKS
    assert not any(locked), "a payload was built with the write lock held"
    assert _wished(db) == {f"tr{n}" for n in range(TRACKS)}


def test_each_batch_is_committed_before_the_next(lib, monkeypatch):
    db, path, ids, profile = lib
    monkeypatch.setattr(wishlist_mirror, "_MIRROR_BATCH", 4)
    seen = []
    enqueue = mirror_outbox.enqueue_projected_tracks

    def watched(conn, track_ids, **kwargs):
        with closing(sqlite3.connect(path)) as other:
            seen.append((len(track_ids), other.execute(
                "SELECT COUNT(*) FROM lib2_mirror_outbox").fetchone()[0]))
        return enqueue(conn, track_ids, **kwargs)
    monkeypatch.setattr(mirror_outbox, "enqueue_projected_tracks", watched)
    wishlist_mirror.refresh_quality_profile_wishlist(db, profile)
    assert seen == [(4, 0), (4, 4), (1, 8)]


def test_an_unmonitor_while_payloads_are_built_is_not_undone(lib, monkeypatch):
    """the reads run without the lock, so someone can take a track off in
    between. the refresh's row would be newer than theirs and win."""
    db, path, ids, profile = lib
    with closing(db._get_connection()) as conn:
        recompute_wanted(conn)
        conn.commit()
    build = wishlist_mirror.track_wishlist_payload

    def watched(conn, track_id):
        payload = build(conn, track_id)
        if track_id == ids[3]:
            with closing(sqlite3.connect(path)) as other:
                other.execute("UPDATE lib2_wanted_tracks SET wanted=0 WHERE track_id=?", (ids[3],))
                other.commit()
        return payload
    monkeypatch.setattr(wishlist_mirror, "track_wishlist_payload", watched)
    with closing(db._get_connection()) as conn:
        assert wishlist_mirror.mirror_projected_tracks_wishlist(db, conn, ids) == TRACKS - 1
    assert _wished(db) == {f"tr{n}" for n in range(TRACKS) if n != 3}


def test_a_projection_that_changes_nothing_takes_no_lock(lib):
    db, path, ids, _profile = lib
    with closing(db._get_connection()) as conn:
        first = recompute_wanted(conn)
        conn.commit()
        assert (first["written"], first["wanted"]) == (TRACKS, TRACKS)
        again = recompute_wanted(conn)
        assert not _locked_out(path), "an unchanged projection still took the write lock"
        assert (again["written"], again["projected"], again["wanted"]) == (0, TRACKS, TRACKS)
        conn.execute("UPDATE lib2_monitor_rules SET monitored=0 WHERE entity_id=?", (ids[2],))
        third = recompute_wanted(conn)
        conn.commit()
        assert third["changed_track_ids"] == [ids[2]]
