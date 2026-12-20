"""The public API's title fallback must find a Cyrillic track after case folding.

SQLite LOWER() leaves Cyrillic unchanged, and the fuzzy probe binds
Python's lower, so even the stored spelling Сибирь missed.
"""

from core.text.normalize import artist_name_key
from database.music_database import MusicDatabase


def _artist(cur, name):
    cur.execute(
        "INSERT INTO lib2_artists (name, name_key) VALUES (?, ?)",
        (name, artist_name_key(name)),
    )
    return cur.lastrowid


def _track(cur, artist_id, title, path):
    cur.execute(
        "INSERT INTO lib2_albums (title, primary_artist_id) VALUES ('Синглы', ?)",
        (artist_id,),
    )
    album_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_tracks (title, album_id) VALUES (?, ?)",
        (title, album_id),
    )
    track_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
        "VALUES (?, ?, 1, 'active')",
        (track_id, path),
    )
    return track_id


def test_cyrillic_title_matches_through_the_artist_name_key(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    conn = db._get_connection()
    cur = conn.cursor()
    pilot = _artist(cur, "ПилОт")
    zemfira = _artist(cur, "Земфира")
    daft = _artist(cur, "Daft Punk")
    remix_id = _track(cur, pilot, "Сибирь remix", "/m/remix.mp3")
    sibir_id = _track(cur, pilot, "Сибирь", "/m/sibir.mp3")
    _track(cur, zemfira, "Сибирь", "/m/other.mp3")
    alpha_id = _track(cur, pilot, "Alpha", "/m/alpha.mp3")
    love_id = _track(cur, daft, "Digital Love", "/m/love.mp3")
    conn.commit()
    conn.close()

    # Fuzzy API path (exact_first=False) used to miss the stored spelling.
    # LIKE semantics: the earlier "Сибирь remix" row contains the title.
    same = db.api_find_track_by_title_artist("Сибирь", "ПилОт")
    assert same is not None and same["id"] == remix_id
    folded = db.api_find_track_by_title_artist("СИБИРЬ", "пилот")
    assert folded is not None and folded["id"] == remix_id
    other = db.api_find_track_by_title_artist("Сибирь", "Земфира")
    assert other is not None and other["id"] != sibir_id
    # without an artist the stored spelling is found by title alone
    bare = db.api_find_track_by_title_artist("Сибирь", "")
    assert bare is not None and bare["id"] == remix_id

    ascii_title = db.api_find_track_by_title_artist("alpha", "ПилОт")
    assert ascii_title is not None and ascii_title["id"] == alpha_id
    ascii_pair = db.api_find_track_by_title_artist("digital love", "daft punk")
    assert ascii_pair is not None and ascii_pair["id"] == love_id

    with db._get_connection() as conn:
        exact = db._api_owned_track_by_name(
            conn, "Сибирь", "пилот", exact_first=True)
    assert exact is not None and exact["id"] == sibir_id

    # playlists keep the title-only step: an artist credited differently
    # than the catalogue (a feature, a compilation) still finds the track
    with db._get_connection() as conn:
        credited = db._api_owned_track_by_name(
            conn, "Сибирь", "ПилОт feat. Кто-то", exact_first=True)
    assert credited is not None and credited["id"] == sibir_id
