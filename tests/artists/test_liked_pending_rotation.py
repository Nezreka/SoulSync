"""Liked artists no source knows must not pin the pending queue.

The matcher reads 200 pending artists oldest first. One that no source knows
stays 'pending', so 200 of those filled every batch and a newer like was never
matched. Attempts that found nothing are stamped and read last.
"""
from database.music_database import MusicDatabase


def _db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def test_unmatched_artists_rotate_behind_untried_ones(tmp_path):
    db = _db(tmp_path)
    for name in ("Old One", "Old Two", "Newer"):
        assert db.upsert_liked_artist(artist_name=name, source_service="lastfm", profile_id=1)
    first = db.get_liked_artists_pending_match(1, limit=2)
    assert [r["artist_name"] for r in first] == ["Old One", "Old Two"]
    for row in first:
        db.mark_liked_artist_match_attempted(row["id"])
    nxt = db.get_liked_artists_pending_match(1, limit=2)
    assert nxt[0]["artist_name"] == "Newer"
