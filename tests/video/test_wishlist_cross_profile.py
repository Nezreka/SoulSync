"""Regression tests for admin cross-profile Video Wishlist visibility (#2517)."""

from __future__ import annotations

from database.video_database import VideoDatabase


def test_wishlist_counts_and_query_support_cross_profile_admin_view(tmp_path):
    db = VideoDatabase(str(tmp_path / "video.db"))
    conn = db._get_connection()
    try:
        conn.execute(
            "INSERT INTO video_wishlist (profile_id, kind, tmdb_id, title, status) "
            "VALUES (1, 'movie', 101, 'Admin Movie', 'wanted')"
        )
        conn.execute(
            "INSERT INTO video_wishlist (profile_id, kind, tmdb_id, title, status) "
            "VALUES (2, 'movie', 202, 'Member Unreleased Movie', 'wanted')"
        )
        conn.execute(
            "INSERT INTO video_wishlist (profile_id, kind, tmdb_id, title, season_number, episode_number, status) "
            "VALUES (2, 'episode', 303, 'Member Show', 1, 1, 'wanted')"
        )
        conn.commit()
    finally:
        conn.close()

    # Single-profile view remains scoped to that profile.
    assert db.wishlist_counts(profile_id=1) == {"movie": 1, "show": 0, "episode": 0, "total": 1}
    p1_movies = db.query_wishlist("movie", profile_id=1)
    assert [m["tmdb_id"] for m in p1_movies["items"]] == [101]

    # Cross-profile admin view (profile_id=None) surfaces approved requests across all profiles.
    assert db.wishlist_counts(profile_id=None) == {"movie": 2, "show": 1, "episode": 1, "total": 3}
    all_movies = db.query_wishlist("movie", profile_id=None)
    assert {m["tmdb_id"] for m in all_movies["items"]} == {101, 202}
    by_tid = {m["tmdb_id"]: m for m in all_movies["items"]}
    assert by_tid[101]["profile_id"] == 1
    assert by_tid[202]["profile_id"] == 2

    all_shows = db.query_wishlist("show", profile_id=None)
    assert [s["tmdb_id"] for s in all_shows["items"]] == [303]
