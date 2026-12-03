"""a missing episode already asked for says so on the show page.

the player's "get N missing" counted every missing episode, so after a page
change it offered the same twelve again. show detail now marks each missing
episode with its wishlist status (any profile's) or "requested"."""

from __future__ import annotations

from api.video.detail import _mark_wanted_episodes
from database.video_database import VideoDatabase


def test_missing_episodes_carry_their_wishlist_or_request_state(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    conn = db._get_connection()
    conn.execute("INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, episode_number, "
                 "status, profile_id) VALUES ('episode', 129412, 'Game Changer', 4, 2, 'wanted', 2)")
    conn.execute("INSERT INTO video_requests (profile_id, kind, tmdb_id, title, season_number, "
                 "episode_number, status) VALUES (3, 'episode', 129412, 'Game Changer S04E03', 4, 3, 'pending')")
    conn.execute("INSERT INTO video_requests (profile_id, kind, tmdb_id, title, season_number, "
                 "episode_number, status) VALUES (3, 'episode', 129412, 'Game Changer S04E04', 4, 4, 'denied')")
    conn.commit()
    conn.close()
    data = {"tmdb_id": 129412, "seasons": [{"season_number": 4, "episodes": [
        {"episode_number": 1, "owned": True},
        {"episode_number": 2, "owned": False},
        {"episode_number": 3, "owned": False},
        {"episode_number": 4, "owned": False},
    ]}]}
    _mark_wanted_episodes(db, data)
    eps = data["seasons"][0]["episodes"]
    assert "wanted" not in eps[0]
    assert [e["wanted"] for e in eps[1:]] == ["wanted", "requested", None]
