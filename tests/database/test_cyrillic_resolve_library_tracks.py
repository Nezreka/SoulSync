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


def test_cyrillic_title_resolves_on_a_compilation_and_in_its_stored_case(tmp_path):
    """the artist fallback reaches a track credited on a Various Artists album,
    and a title in its stored case is found by the LOWER() index probe."""
    db = MusicDatabase(str(tmp_path / "m.db"))
    conn = db._get_connection()
    cur = conn.cursor()
    ids = {}
    for name in ("ПилОт", "Various Artists"):
        cur.execute("INSERT INTO lib2_artists (name, name_key) VALUES (?, ?)",
                    (name, artist_name_key(name)))
        ids[name] = cur.lastrowid
    cur.execute("INSERT INTO lib2_albums (title, primary_artist_id) VALUES ('Сборник', ?)",
                (ids["Various Artists"],))
    album_id = cur.lastrowid
    tracks = {}
    for title in ("Кукушка", "Тюрьма"):
        cur.execute("INSERT INTO lib2_tracks (title, album_id) VALUES (?, ?)", (title, album_id))
        tracks[title] = cur.lastrowid
        cur.execute("INSERT INTO lib2_track_artists (track_id, artist_id) VALUES (?, ?)",
                    (cur.lastrowid, ids["ПилОт"]))
        cur.execute(
            "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
            "VALUES (?, ?, 1, 'active')", (tracks[title], f"/m/{title}.mp3"))
    conn.commit()
    conn.close()

    found = db.resolve_library_tracks([("КУКУШКА", "ПилОт"), ("Тюрьма", "ПилОт")])
    assert found[("кукушка", "пилот")]["id"] == tracks["Кукушка"]
    assert found[("тюрьма", "пилот")]["id"] == tracks["Тюрьма"]
