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


def test_an_artist_nobody_was_asked_about_is_not_tried(tmp_path, monkeypatch):
    """a run stops asking at 200 look-ups. who came after that wasn't tried, and goes first next time"""
    import core.artists.liked_match as lm

    db = _db(tmp_path)
    for i in range(203):
        assert db.upsert_liked_artist(artist_name=f"Nobody {i:03}", source_service="lastfm", profile_id=1)
    asked = []

    class Source:
        def search_artists(self, name, limit=5):
            asked.append(name)
            return []

    def none():
        raise RuntimeError("not in this test")

    monkeypatch.setattr(lm, "spotify_client", None)
    monkeypatch.setattr(lm.time, "sleep", lambda _s: None)
    for name in ("_get_itunes_client", "_get_discogs_client"):
        monkeypatch.setattr(lm, name, none, raising=False)
    # two sources: 200 look-ups are the first 100 artists
    for name in ("_get_deezer_client", "_get_musicbrainz_client"):
        monkeypatch.setattr(lm, name, Source, raising=False)

    lm._match_liked_artists_to_all_sources(db, 1)
    assert set(asked) == {f"Nobody {i:03}" for i in range(100)}
    asked.clear()
    lm._match_liked_artists_to_all_sources(db, 1)
    assert set(asked) == {f"Nobody {i:03}" for i in range(100, 200)}
    asked.clear()
    lm._match_liked_artists_to_all_sources(db, 1)
    assert {"Nobody 200", "Nobody 201", "Nobody 202"} <= set(asked)
