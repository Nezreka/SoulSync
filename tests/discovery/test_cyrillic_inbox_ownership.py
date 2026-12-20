"""A new release is owned when the library has that album, including Cyrillic titles."""

from core.discovery.inbox import _library_has
from core.text.normalize import artist_name_key
from database.music_database import MusicDatabase


def test_cyrillic_album_is_owned_after_case_fold(tmp_path):
    db = MusicDatabase(str(tmp_path / "inbox.db"))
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
    ascii_id = cur.lastrowid
    for owned_album, path in ((album_id, "/m/etazhi.mp3"), (ascii_id, "/m/rock.mp3")):
        cur.execute("INSERT INTO lib2_tracks (title, album_id) VALUES ('t', ?)", (owned_album,))
        cur.execute(
            "INSERT INTO lib2_track_files (track_id, path, file_state) VALUES (?, ?, 'active')",
            (cur.lastrowid, path),
        )
    conn.commit()
    conn.close()

    owned = _library_has(db)
    assert owned("пилот", "этажи") is True
    assert owned("ПилОт", "ЭТАЖИ") is True
    assert owned("пилот", "let's rock!") is True
    assert owned("пилот", "Другой") is False
    assert owned("Земфира", "Этажи") is False
