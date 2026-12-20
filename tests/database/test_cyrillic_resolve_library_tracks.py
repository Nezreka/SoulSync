"""resolve_library_tracks must find a Cyrillic title after it has been lowercased."""

from core.text.normalize import artist_name_key
from database.music_database import MusicDatabase


def test_lowercased_cyrillic_title_resolves_to_the_owned_file(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    conn = db._get_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO lib2_artists (name, name_key) VALUES (?, ?)",
        ("ПилОт", artist_name_key("ПилОт")))
    artist_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_albums (title, primary_artist_id) VALUES ('Синглы', ?)",
        (artist_id,))
    album_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_tracks (title, album_id) VALUES ('Сибирь', ?)",
        (album_id,))
    track_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_tracks (title, album_id) VALUES ('Alpha', ?)",
        (album_id,))
    ascii_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) VALUES (?, '/m/s.mp3', 1, 'active')",
        (track_id,))
    cur.execute(
        "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) VALUES (?, '/m/a.mp3', 1, 'active')",
        (ascii_id,))
    conn.commit()
    conn.close()

    found = db.resolve_library_tracks([
        ("сибирь", "ПилОт"),
        ("Alpha", "пилот"),
    ])
    assert found[("сибирь", "пилот")]["id"] == track_id
    assert found[("alpha", "пилот")]["id"] == ascii_id
