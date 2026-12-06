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


def test_empty_year_includes_zeroed_hours_and_weekdays(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "empty.db"))
    data = mdb.get_year_in_listening(now=datetime(2026, 12, 6, 15, 0, 0), profile_id=1)
    assert data["has_data"] is False
    assert data["hours"] == [0] * 24
    assert data["weekdays"] == [0] * 7
