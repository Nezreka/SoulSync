"""youtube upload dates: "2 months ago" is a guess, rounded the way youtube
rounds an age (down), so the guess is never earlier than the real upload.
the next scan's guess used to overwrite the real date the rss feed or yt-dlp
gave, and the app showed a date up to a month late, sometimes in the wrong
year. the earlier date wins now, and a downloaded video shows its file's
own date."""

from __future__ import annotations

from datetime import date

import pytest

from core.player import youtube as player_youtube
from core.video.youtube import relative_to_date
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def test_a_guess_never_lands_before_the_real_upload():
    # uploaded 59 days before "today": youtube says "1 month ago"
    today = date(2026, 12, 1)
    guess = relative_to_date("1 month ago", now=today)
    assert guess >= "2026-10-03"


def test_a_rescan_guess_does_not_overwrite_the_real_date(db):
    db.cache_video_dates([{"youtube_id": "v1", "published_at": "2026-08-01"}])   # rss: real
    db.cache_video_dates([{"youtube_id": "v1", "published_at": "2026-09-01"}])   # "2 months ago"
    assert db.get_video_dates(["v1"]) == {"v1": "2026-08-01"}


def test_a_better_guess_replaces_a_worse_one(db):
    db.cache_video_dates([{"youtube_id": "v1", "published_at": "2025-12-01"}])   # "1 year ago"
    db.cache_video_dates([{"youtube_id": "v1", "published_at": "2025-03-10"}])   # yt-dlp: real
    assert db.get_video_dates(["v1"]) == {"v1": "2025-03-10"}


def test_a_timestamped_date_is_kept_as_a_day(db):
    db.cache_video_dates([{"youtube_id": "v1", "published_at": "2026-08-01T17:00:00"}])
    assert db.get_video_dates(["v1"]) == {"v1": "2026-08-01"}


def test_a_downloaded_video_shows_its_files_date(db):
    conn = db._get_connection()
    try:
        conn.execute("INSERT INTO youtube_channel_videos (channel_id, youtube_id, title) VALUES ('UCc', 'have', 'HAVE')")
        conn.execute("INSERT INTO youtube_channel_videos (channel_id, youtube_id, title) VALUES ('UCc', 'miss', 'MISS')")
        conn.execute("INSERT INTO youtube_video_dates (youtube_id, published_at) VALUES ('have', '2026-09-01')")
        conn.execute("INSERT INTO youtube_video_dates (youtube_id, published_at) VALUES ('miss', '2026-05-02')")
        conn.execute(
            "INSERT INTO video_download_history (kind, source, outcome, media_id, title, channel_id, "
            "published_at, completed_at) VALUES ('youtube', 'youtube', 'completed', 'have', 'HAVE', 'UCc', "
            "'2026-08-01', '2026-09-03')")
        conn.commit()
        data = player_youtube.channel(conn, "UCc", 1)
    finally:
        conn.close()
    by_id = {v["id"]: v for v in data["videos"]}
    assert by_id["have"]["published_at"] == "2026-08-01"      # the file's own, not the guess
    assert by_id["miss"]["published_at"] == "2026-05-02"


@pytest.mark.parametrize("raw,want", [
    ("20260701", "2026-07-01"),
    ("2026-07-01", "2026-07-01"),
    ("2026-07-01T10:00:00+00:00", "2026-07-01"),
    ("2026", None),
    ("", None),
    (None, None),
    ("soon", None),
])
def test_day_reads_every_shape_the_ledger_holds(raw, want):
    assert player_youtube._day(raw) == want
