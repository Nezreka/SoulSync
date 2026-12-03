"""youtube music history from a google takeout: parsed plays in, real
track-level history out, kept apart from spotify's import"""

from __future__ import annotations

import pytest

from core.listening_import import spotify_export, youtube_takeout
from core.listening_import.dedup import insert_import_events
from core.listening_scope import SHARED_OWNER, stats_view
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


def _yt(time, title, channel, header="YouTube Music", url="https://music.youtube.com/watch?v=abcdefghijk"):
    return {"time": time, "title": title, "channel": channel, "header": header, "url": url}


def _rows(db):
    conn = db._get_connection()
    try:
        return [tuple(r) for r in conn.execute(
            "SELECT title, artist, played_at, scrobble_eligible FROM listening_history "
            "WHERE server_source = 'youtube_music_takeout' ORDER BY played_at").fetchall()]
    finally:
        conn.close()


@pytest.mark.parametrize("title, channel, want", [
    ("Watched Schism", "Tool - Topic", ("Schism", "Tool")),
    ("Watched Deftones - Change (In the House of Flies) (Official Music Video)", "DeftonesVEVO",
     ("Change (In the House of Flies)", "Deftones")),
    ("Watched Soen - Lotus [Official Video]", "Soen", ("Lotus", "Soen")),
    # a channel that isn't the artist keeps its own name: the title isn't split on a guess
    ("Watched Tool - Schism (Live Cover)", "Some Cover Band", ("Tool - Schism (Live Cover)", "Some Cover Band")),
    ("Watched Song (Remastered 2011)", "Band - Topic", ("Song (Remastered 2011)", "Band")),
])
def test_titles_and_channels_become_a_song_and_its_artist(title, channel, want):
    assert youtube_takeout.split_title(title, channel) == want


def test_only_youtube_music_plays_are_kept(db):
    result = youtube_takeout.import_batch(db, [
        _yt("2024-01-15T08:20:45.123Z", "Watched Schism", "Tool - Topic"),
        _yt("2024-01-15T09:00:00Z", "Watched How to fix a bike", "Bike Guy", header="YouTube"),
        _yt("2024-01-15T10:00:00Z", "Watched a removed video", ""),
    ], SHARED_OWNER)
    assert result["kept"] == 1 and result["added"] == 1
    assert result["dropped"] == {"not_music": 1, "invalid": 1}
    assert _rows(db) == [("Schism", "Tool", "2024-01-15 08:20:45", 0)], "history, never scrobbled back"


def test_a_play_listenbrainz_already_has_is_linked_not_doubled(db):
    insert_import_events(db, [{"track_id": None, "title": "Schism", "artist": "Tool", "album": "",
                               "played_at": "2024-01-15 08:22:30", "scrobble_eligible": 1}],
                         "listenbrainz", profile_id=SHARED_OWNER)
    result = youtube_takeout.import_batch(db, [_yt("2024-01-15T08:20:45Z", "Watched Schism", "Tool - Topic")],
                                          SHARED_OWNER)
    assert result["added"] == 0 and result["merged"] == 1
    # importing the same file again adds nothing either
    assert youtube_takeout.import_batch(db, [_yt("2024-01-15T08:20:45Z", "Watched Schism", "Tool - Topic")],
                                        SHARED_OWNER)["added"] == 0


def test_taste_only_is_per_import(db):
    youtube_takeout.import_batch(db, [_yt("2024-01-15T08:20:45Z", "Watched Schism", "Tool - Topic")],
                                 SHARED_OWNER, include_in_stats=False)
    spotify_export.import_batch(db, [{"ended_at": "2024-01-16T08:23:45Z", "ms_played": 200_000,
                                      "track": "Lotus", "artist": "Soen", "album": "A",
                                      "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC"}], SHARED_OWNER)
    with stats_view(db):
        assert [a["name"] for a in db.get_top_artists("all", 10, profile_id=SHARED_OWNER)] == ["Soen"]
    # both kept for taste only: neither in stats, both in taste
    spotify_export.set_include_in_stats(db, SHARED_OWNER, False)
    with stats_view(db):
        assert db.get_top_artists("all", 10, profile_id=SHARED_OWNER) == []
    assert sorted(a["name"] for a in db.get_top_artists("all", 10, profile_id=SHARED_OWNER)) == ["Soen", "Tool"]


def test_removing_it_leaves_spotifys_import_alone(db):
    youtube_takeout.import_batch(db, [_yt("2024-01-15T08:20:45Z", "Watched Schism", "Tool - Topic")], SHARED_OWNER)
    spotify_export.import_batch(db, [{"ended_at": "2024-01-16T08:23:45Z", "ms_played": 200_000,
                                      "track": "Lotus", "artist": "Soen", "album": "A",
                                      "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC"}], SHARED_OWNER)
    assert youtube_takeout.summary(db, SHARED_OWNER)["plays"] == 1
    assert youtube_takeout.remove_import(db, SHARED_OWNER) == 1
    assert _rows(db) == [] and spotify_export.summary(db, SHARED_OWNER)["plays"] == 1
    assert youtube_takeout.summary(db, SHARED_OWNER)["imported"] is False


def test_a_members_import_goes_in_their_own_pile(db):
    kim = db.create_profile(name="kim")
    youtube_takeout.import_batch(db, [_yt("2024-01-15T08:20:45Z", "Watched Schism", "Tool - Topic")], kim)
    assert youtube_takeout.summary(db, kim)["plays"] == 1
    assert youtube_takeout.summary(db, SHARED_OWNER)["plays"] == 0


def test_the_routes(db, monkeypatch):
    import api.stats as routes
    import web_server
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: db)
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: SHARED_OWNER)
    monkeypatch.setattr(routes, '_rebuild_pile_cache', lambda owner: None)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    assert c.post('/api/listening-import/youtube/batch', json={"rows": "x"}).status_code == 400
    out = c.post('/api/listening-import/youtube/batch',
                 json={"rows": [_yt("2024-01-15T08:20:45Z", "Watched Schism", "Tool - Topic")]}).get_json()
    assert out["added"] == 1
    assert c.post('/api/listening-import/youtube/finish').get_json()["plays"] == 1
    assert c.post('/api/listening-import/youtube/settings', json={"include_in_stats": False}).get_json()[
        "include_in_stats"] is False
    assert c.delete('/api/listening-import/youtube').get_json()["removed"] == 1
