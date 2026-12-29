"""the snapshot builder: shape and bounds against a seeded temp db"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.social import snapshots
from database.music_database import MusicDatabase

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


@pytest.fixture
def seeded(db):
    pid = db.create_profile("Snapper")
    # a profile with no listening account of its own reads the shared
    # pile: seed the pile its snapshot will actually read
    from core.listening_scope import listening_owner
    owner = listening_owner(db, pid)
    conn = db._get_connection()
    try:
        artist_id = conn.execute(
            "INSERT INTO lib2_artists (name, musicbrainz_id, genres) VALUES (?, ?, ?)",
            ("Alpha Band", "artist-mbid-1", '["Shoegaze", "Dream Pop"]')).lastrowid
        album_id = conn.execute(
            "INSERT INTO lib2_albums (primary_artist_id, title, musicbrainz_release_group_id, genres) "
            "VALUES (?, ?, ?, ?)",
            (artist_id, "Alpha Album", "rg-mbid-1", '["Shoegaze"]')).lastrowid
        track_id = conn.execute(
            "INSERT INTO lib2_tracks (album_id, title, musicbrainz_id, duration) VALUES (?, ?, ?, ?)",
            (album_id, "Alpha Song", "rec-mbid-1", 180000)).lastrowid
        stamp = "%Y-%m-%d %H:%M:%S"
        recent = (NOW - timedelta(days=2)).strftime(stamp)
        recent2 = (NOW - timedelta(days=2, seconds=30)).strftime(stamp)
        old = (NOW - timedelta(days=100)).strftime(stamp)
        ancient = (NOW - timedelta(days=300)).strftime(stamp)
        plays = [
            # title, artist, album, played_at, duration_ms, lib2_track_id
            ("Alpha Song", "Alpha Band", "Alpha Album", recent, 180000, track_id),
            ("Alpha Song", "Alpha Band", "Alpha Album", recent2, 180000, track_id),
            ("Loose", "Beta Solo", "Beta Album", recent, 60000, None),
            ("Alpha Song", "Alpha Band", "Alpha Album", old, 180000, track_id),
            ("Alpha Song", "Alpha Band", "Alpha Album", ancient, 180000, track_id),
        ]
        for title, artist, album, at, ms, tid in plays:
            conn.execute(
                "INSERT INTO listening_history (track_id, title, artist, album, played_at, "
                "duration_ms, server_source, lib2_track_id, profile_id) VALUES (?, ?, ?, ?, ?, ?, 'test', ?, ?)",
                (str(tid or title), title, artist, album, at, ms, tid, owner))
        conn.commit()
    finally:
        conn.close()
    return pid


def test_snapshot_shape_and_windows(db, seeded):
    snap = snapshots.build_snapshot(db, seeded, now=NOW)
    assert set(snap) == {"period_30d", "period_6m", "top_albums", "computed_at"}
    assert snap["computed_at"] == "2026-12-28T12:00:00Z"

    p30 = snap["period_30d"]
    assert p30["play_count"] == 3
    assert p30["unique_artists"] == 2
    assert p30["minutes"] == 7  # (180+180+60)s = 7 minutes
    assert p30["top_artists"][0] == {"name": "Alpha Band", "play_count": 2,
                                     "mbid": "artist-mbid-1",
                                     "genres": ["Shoegaze", "Dream Pop"]}
    assert p30["top_artists"][1] == {"name": "Beta Solo", "play_count": 1}
    top = p30["top_tracks"][0]
    assert top["title"] == "Alpha Song" and top["play_count"] == 2
    assert top["recording_mbid"] == "rec-mbid-1"
    assert top["release_group_mbid"] == "rg-mbid-1"
    assert p30["top_genres"] == [{"name": "Shoegaze", "share": 1.0}]

    p6 = snap["period_6m"]  # the 100-day-old play joins, the 300-day one doesn't
    assert p6["play_count"] == 4
    assert snap["top_albums"][0]["title"] == "Alpha Album"
    assert snap["top_albums"][0]["release_group_mbid"] == "rg-mbid-1"


def test_snapshot_bounds(db):
    pid = db.create_profile("Many")
    from core.listening_scope import listening_owner
    owner = listening_owner(db, pid)
    conn = db._get_connection()
    try:
        stamp = (NOW - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        for i in range(30):  # 30 artists, one track each: artists cap at 25
            conn.execute(
                "INSERT INTO listening_history (track_id, title, artist, album, played_at, "
                "duration_ms, server_source, profile_id) VALUES (?, ?, ?, ?, ?, 1000, 'test', ?)",
                (f"t{i}", f"Song {i}", f"Artist {i}", "Alb", stamp, owner))
        conn.commit()
    finally:
        conn.close()
    snap = snapshots.build_snapshot(db, pid, now=NOW)
    assert len(snap["period_30d"]["top_artists"]) == 25
    assert len(snap["period_30d"]["top_tracks"]) == 30
    assert len(snap["period_6m"]["top_tracks"]) == 30


def test_snapshot_empty_profile(db):
    pid = db.create_profile("Quiet")
    snap = snapshots.build_snapshot(db, pid, now=NOW)
    assert snap["period_30d"]["play_count"] == 0
    assert snap["period_30d"]["top_artists"] == []
    assert snap["top_albums"] == []
