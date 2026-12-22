"""Subsonic on-the-fly songs link to a Cyrillic library artist and album."""

from core.subsonic import on_the_fly as OTF
from core.text.normalize import artist_name_key
from database.music_database import MusicDatabase


def test_cyrillic_artist_and_album_link_to_the_library(tmp_path):
    db = MusicDatabase(str(tmp_path / "otf.db"))
    conn = db._get_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO lib2_artists (name, name_key) VALUES (?, ?)",
        ("ПилОт", artist_name_key("ПилОт")),
    )
    artist_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_albums (title, primary_artist_id) VALUES ('Этажи', ?)",
        (artist_id,),
    )
    album_id = cur.lastrowid
    cur.execute(
        "INSERT INTO lib2_albums (title, primary_artist_id) VALUES ('Let''s Rock!', ?)",
        (artist_id,),
    )
    ascii_album = cur.lastrowid
    conn.commit()

    folded = OTF.lookup_library_ids(conn, "пилот", "этажи")
    assert folded["artist_id"] == artist_id
    assert folded["album_id"] == album_id

    same = OTF.lookup_library_ids(conn, "ПилОт", "ЭТАЖИ")
    assert same["artist_id"] == artist_id
    assert same["album_id"] == album_id

    rock = OTF.lookup_library_ids(conn, "ПилОт", "let's rock!")
    assert rock["album_id"] == ascii_album

    other = OTF.lookup_library_ids(conn, "Земфира", "Этажи")
    assert other == {}
    conn.close()
