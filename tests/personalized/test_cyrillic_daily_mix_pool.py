"""Discovery-pool rows for a daily mix must follow Cyrillic artist case."""

import json

from core.personalized.daily_mixes import _discovery_tracks_for
from database.music_database import MusicDatabase


def _pool(cur, track_id, title, artist, popularity):
    cur.execute(
        "INSERT INTO discovery_pool (spotify_track_id, track_name, artist_name, "
        "album_name, duration_ms, popularity, profile_id, track_data_json) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (track_id, title, artist, "Синглы", 180000, popularity, 1,
         json.dumps({"name": title, "artists": [{"name": artist}]})),
    )


def test_cyrillic_pool_artist_is_found_in_either_case(tmp_path):
    db = MusicDatabase(str(tmp_path / "mix.db"))
    conn = db._get_connection()
    cur = conn.cursor()
    _pool(cur, "c1", "Сибирь", "ПилОт", 40)
    _pool(cur, "c2", "Digital Love", "Daft Punk", 70)
    conn.commit()
    conn.close()

    # The mix asks with Python's lower. SQLite LOWER() leaves ПилОт unchanged.
    folded = _discovery_tracks_for(db, ["пилот", "daft punk"], 1)
    assert [t["name"] for t in folded["пилот"]] == ["Сибирь"]
    assert [t["name"] for t in folded["daft punk"]] == ["Digital Love"]

    # The stored spelling still hits the LOWER() index, and the caller finds
    # the row under Python's lower of that name.
    same = _discovery_tracks_for(db, ["ПилОт"], 1)
    assert [t["name"] for t in same["пилот"]] == ["Сибирь"]
    assert _discovery_tracks_for(db, ["Земфира"], 1) == {}
