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


def _seed_album(db, owner, *, artist_name, artist_mbid, album_title, rg_mbid,
                album_genres, tracks):
    """tracks: [(title, track_mbid, plays)] — returns nothing; seeds
    catalogue rows + that many plays per track, all yesterday"""
    conn = db._get_connection()
    try:
        artist_id = conn.execute(
            "INSERT INTO lib2_artists (name, musicbrainz_id, genres) VALUES (?, ?, ?)",
            (artist_name, artist_mbid, '["Unused"]')).lastrowid
        album_id = conn.execute(
            "INSERT INTO lib2_albums (primary_artist_id, title, musicbrainz_release_group_id, genres) "
            "VALUES (?, ?, ?, ?)",
            (artist_id, album_title, rg_mbid, album_genres)).lastrowid
        base = NOW - timedelta(days=1)
        for title, mbid, plays in tracks:
            track_id = conn.execute(
                "INSERT INTO lib2_tracks (album_id, title, musicbrainz_id, duration) VALUES (?, ?, ?, ?)",
                (album_id, title, mbid, 60000)).lastrowid
            for i in range(plays):
                # listening_history is unique on (track_id, played_at,
                # source, profile): each play needs its own timestamp
                stamp = (base + timedelta(seconds=i * 61 + track_id)).strftime("%Y-%m-%d %H:%M:%S")
                conn.execute(
                    "INSERT INTO listening_history (track_id, title, artist, album, played_at, "
                    "duration_ms, server_source, lib2_track_id, profile_id) "
                    "VALUES (?, ?, ?, ?, ?, 60000, 'test', ?, ?)",
                    (str(track_id), title, artist_name, album_title, stamp, track_id, owner))
        conn.commit()
    finally:
        conn.close()


def test_genre_shares_split_across_an_albums_genres(db):
    pid = db.create_profile("Genres")
    from core.listening_scope import listening_owner
    owner = listening_owner(db, pid)
    _seed_album(db, owner, artist_name="Two Genre Band", artist_mbid="a-2g",
                album_title="Split", rg_mbid="rg-2g",
                album_genres='["Rock", "Pop"]', tracks=[("Song", "rec-2g", 4)])
    snap = snapshots.build_snapshot(db, pid, now=NOW)
    shares = {g["name"]: g["share"] for g in snap["period_30d"]["top_genres"]}
    # 4 plays split across 2 genres: 0.5 each, summing to 1 — full
    # credit to both would read 1.0 + 1.0
    assert shares == {"Rock": 0.5, "Pop": 0.5}


def test_top_track_mbid_is_the_modal_one_not_max(db):
    pid = db.create_profile("Modal")
    from core.listening_scope import listening_owner
    owner = listening_owner(db, pid)
    # the same song on two pressings: rec-aaa played twice, rec-zzz
    # once. MAX(musicbrainz_id) would name rec-zzz (alphabetically
    # last); the recording actually played most is rec-aaa
    _seed_album(db, owner, artist_name="Pressing Band", artist_mbid="a-pr",
                album_title="Pressings", rg_mbid="rg-pr",
                album_genres='["Rock"]',
                tracks=[("Song", "rec-aaa", 2), ("Song", "rec-zzz", 1)])
    snap = snapshots.build_snapshot(db, pid, now=NOW)
    top = snap["period_30d"]["top_tracks"][0]
    assert top["title"] == "Song" and top["play_count"] == 3
    assert top["recording_mbid"] == "rec-aaa"


def test_taste_only_imports_stay_out_of_the_snapshot(db):
    pid = db.create_profile("TasteOnly")
    from core.listening_scope import listening_owner
    owner = listening_owner(db, pid)
    conn = db._get_connection()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS spotify_history_imports "
                     "(profile_id INTEGER, include_in_stats INTEGER)")
        conn.execute("INSERT INTO spotify_history_imports (profile_id, include_in_stats) "
                     "VALUES (?, 0)", (owner,))
        stamp = (NOW - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        for source, title in (("test", "Counted Song"), ("spotify_export", "Taste Only Song")):
            conn.execute(
                "INSERT INTO listening_history (track_id, title, artist, album, played_at, "
                "duration_ms, server_source, profile_id) VALUES (?, ?, 'Some Band', 'Alb', ?, 60000, ?, ?)",
                (title, title, stamp, source, owner))
        conn.commit()
    finally:
        conn.close()
    snap = snapshots.build_snapshot(db, pid, now=NOW)
    # the snapshot is a stats read: the taste-only import is out,
    # exactly like the stats page — the counted play remains
    assert snap["period_30d"]["play_count"] == 1
    assert [t["title"] for t in snap["period_30d"]["top_tracks"]] == ["Counted Song"]


def test_nothing_in_it_that_metasync_turns_down(db):
    """one artist with two ids in one took the whole profile with it:
    "invalid_social_profile", and nobody saw the person"""
    from core.listening_scope import listening_owner
    pid = db.create_profile("Picky")
    owner = listening_owner(db, pid)
    two = "e2eb21ec-e275-40d3-87a5-c975beb363b0, 5f95889e-44d6-4258-921a-b1671a8a025f"
    _seed_album(db, owner, artist_name="Hotel Pools", artist_mbid=two, album_title="Eden",
                rg_mbid=two, album_genres='["Synthwave", "' + "x" * 101 + '"]', tracks=[("Drift", two, 3)])
    conn = db._get_connection()
    try:
        at = (NOW - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        for title, artist, album, ms in (("No Artist", "", "Eden", 1), ("  ", "Hotel Pools", "Eden", 1),
                                         ("Long" * 200, "Hotel Pools", "Eden", -5), ("No Album", None, "Lost", 1)):
            conn.execute("INSERT INTO listening_history (track_id, title, artist, album, played_at, duration_ms, "
                         "server_source, profile_id) VALUES (?, ?, ?, ?, ?, ?, 'test', ?)",
                         (title + str(artist), title, artist, album, at, ms, owner))
        conn.commit()
    finally:
        conn.close()
    snap = snapshots.build_snapshot(db, pid, now=NOW)
    for period in (snap["period_30d"], snap["period_6m"]):
        assert [a["name"] for a in period["top_artists"]] == ["Hotel Pools"]
        assert "mbid" not in period["top_artists"][0]
        assert {t["title"] for t in period["top_tracks"]} == {"Drift", ("Long" * 200)[:512]}
        for t in period["top_tracks"]:
            assert t["artist"] and t["duration_ms"] >= 0
            assert "recording_mbid" not in t and "release_group_mbid" not in t
        assert [g["name"] for g in period["top_genres"]] == ["Synthwave"]
    assert [(a["title"], a["artist"], "release_group_mbid" in a) for a in snap["top_albums"]] \
        == [("Eden", "Hotel Pools", False)]
