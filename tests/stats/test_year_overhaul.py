"""Tests for the Year in Review backend enrichment (24h clock, weekday rhythm,
expanded top tracks and soundtrack depth)."""
from __future__ import annotations

from datetime import datetime

from core.stats.year_extras import SOUNDTRACK_TRACKS
from database.music_database import MusicDatabase


def test_year_in_listening_includes_hours_weekdays_and_ten_tracks(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    now = datetime(2026, 12, 6, 15, 0, 0)
    with mdb._get_connection() as conn:
        for i in range(12):
            conn.execute(
                """
                INSERT INTO listening_history
                    (title, artist, album, duration_ms, played_at, profile_id)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (
                    f"Track {i}",
                    f"Artist {i % 3}",
                    f"Album {i % 3}",
                    180_000,
                    f"2026-06-{10 + i:02d} 12:00:00",
                ),
            )
        conn.commit()

    data = mdb.get_year_in_listening(now=now, profile_id=1)
    assert data["has_data"] is True
    assert isinstance(data["hours"], list) and len(data["hours"]) == 24
    assert sum(data["hours"]) == 12
    assert isinstance(data["weekdays"], list) and len(data["weekdays"]) == 7
    assert sum(data["weekdays"]) == 12
    assert len(data["top_tracks"]) == 10
    assert SOUNDTRACK_TRACKS == 6
    assert len(data["artist_sprint"]) == 12
    assert data["artist_sprint"][-1]["entries"][0]["cumulative"] == 4
    assert data["top_artists"][0]["top_track"] is not None
    assert data["intro_track"]["name"] == "Track 0"
    assert data["outro_track"]["name"] == "Track 11"


def test_year_in_listening_computes_decades_and_release_year_avg(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "decades.db"))
    now = datetime(2026, 12, 6, 15, 0, 0)
    with mdb._get_connection() as conn:
        conn.execute(
            "INSERT INTO lib2_artists (id, name) VALUES (1, 'Era Artist')"
        )
        conn.execute(
            "INSERT INTO lib2_albums (id, title, primary_artist_id, year, release_date) "
            "VALUES (10, 'Nineties Classic', 1, 1995, '1995-05-01')"
        )
        conn.execute(
            "INSERT INTO lib2_albums (id, title, primary_artist_id, year, release_date) "
            "VALUES (11, 'Modern Hit', 1, 2025, '2025-02-01')"
        )
        conn.execute(
            "INSERT INTO lib2_tracks (id, title, album_id, duration) VALUES (100, 'Old Song', 10, 200000)"
        )
        conn.execute(
            "INSERT INTO lib2_tracks (id, title, album_id, duration) VALUES (101, 'New Song', 11, 200000)"
        )
        for day in range(1, 4):
            conn.execute(
                """
                INSERT INTO listening_history
                    (title, artist, album, duration_ms, played_at, profile_id, lib2_track_id)
                VALUES ('Old Song', 'Era Artist', 'Nineties Classic', 200000, ?, 1, 100)
                """,
                (f"2026-04-0{day} 12:00:00",),
            )
        conn.execute(
            """
            INSERT INTO listening_history
                (title, artist, album, duration_ms, played_at, profile_id, lib2_track_id)
            VALUES ('New Song', 'Era Artist', 'Modern Hit', 200000, '2026-08-01 12:00:00', 1, 101)
            """
        )
        conn.commit()

    data = mdb.get_year_in_listening(now=now, profile_id=1)
    assert data["release_year_avg"] == 2002  # (1995*3 + 2025*1)/4 = 2002.5 -> 2002
    assert [d["label"] for d in data["decades"]] == ["1990s", "2020s"]
    assert data["decades"][0]["plays"] == 3
    assert data["decades"][0]["share"] == 0.75


def test_empty_year_includes_zeroed_hours_and_weekdays(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "empty.db"))
    data = mdb.get_year_in_listening(now=datetime(2026, 12, 6, 15, 0, 0), profile_id=1)
    assert data["has_data"] is False
    assert data["hours"] == [0] * 24
    assert data["weekdays"] == [0] * 7
    assert data["artist_sprint"] == []
    assert data["decades"] == []
    assert data["release_year_avg"] is None
    assert data["intro_track"] is None
    assert data["outro_track"] is None
