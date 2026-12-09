"""Regression tests for completed Seerr/video request availability transition (#2516)."""

from __future__ import annotations

from core.video.title_status import TitleStatusStore
from database.video_database import VideoDatabase


def test_completed_movie_request_marks_wishlist_downloaded_and_reports_available(tmp_path):
    db = VideoDatabase(str(tmp_path / "video.db"))
    conn = db._get_connection()
    try:
        conn.execute(
            "INSERT INTO video_requests (profile_id, kind, tmdb_id, title, year, status) "
            "VALUES (1, 'movie', 9326, 'Romancing the Stone', 1984, 'approved')"
        )
        req_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO video_wishlist (profile_id, kind, tmdb_id, title, status) "
            "VALUES (1, 'movie', 9326, 'Romancing the Stone', 'wanted')"
        )
        conn.commit()
    finally:
        conn.close()

    db.upsert_movie("plex", {
        "server_id": "m1",
        "title": "Romancing the Stone",
        "year": 1984,
        "tmdb_id": 9326,
        "file_path": "/movies/Romancing the Stone (1984)/movie.mkv",
    })

    # Marking the request available also completes the wishlist entry so searches stop.
    assert db.mark_video_requests_available([req_id]) == 1

    conn = db._get_connection()
    try:
        w = conn.execute(
            "SELECT status FROM video_wishlist WHERE kind='movie' AND tmdb_id=9326"
        ).fetchone()
        assert w["status"] == "downloaded"
    finally:
        conn.close()

    # Request progress reports 'available' (never stuck in 'on_the_way' or 'partial').
    rows = db.list_video_requests(profile_id=1, status="approved")
    db.annotate_requests_in_library(rows)
    db.annotate_request_progress(rows)
    assert len(rows) == 1
    assert rows[0]["in_library"] is True
    assert rows[0]["state"] == "available"
    assert rows[0]["progress"] == {"owned": 1, "wanted": 0, "failed": 0, "total": 1}

    # TitleStatusStore no longer reports a downloaded wishlist row as still wished/approved.
    states = TitleStatusStore(db._get_connection).title_states("movie", [9326])
    assert 9326 not in states
