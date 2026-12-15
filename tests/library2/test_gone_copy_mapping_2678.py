"""#2678: plex kept listing a deleted copy of a song, the track's mapping
stayed on it, and the playlist sent to plex named the deleted file"""
from __future__ import annotations

import pytest

from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import row_conn
from database.music_database import _mapped_to_a_gone_copy

LIVE = "/music/Kate Bush/The Other Sides/song.flac"
GONE = "/music/The Other Sides/song.flac"


@pytest.fixture()
def conn():
    c = row_conn(":memory:")
    ensure_library_v2_schema(c)
    artist = c.execute("INSERT INTO lib2_artists(name,name_key) VALUES('Kate Bush','kate bush')").lastrowid
    album = c.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,'The Other Sides')",
                      (artist,)).lastrowid
    c.execute("INSERT INTO lib2_tracks(id,album_id,title) VALUES(44632,?,'December Will Be Magic Again')",
              (album,))
    c.execute("INSERT INTO lib2_track_files(track_id,path,is_primary,file_state) VALUES(44632,?,1,'active')",
              (LIVE,))
    c.execute("INSERT INTO lib2_track_files(track_id,path,is_primary,file_state)"
              " VALUES(44632,?,0,'missing_confirmed')", (GONE,))
    yield c
    c.close()


def _map(conn, server_path):
    conn.execute("DELETE FROM lib2_media_server_mappings")
    conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,"
                 "server_library_id,server_id,server_path,match_status)"
                 " VALUES('track',44632,'plex','','18260',?,'recognized')", (server_path,))


def test_a_mapping_on_the_deleted_copy_is_not_used(conn):
    _map(conn, "/data/media/The Other Sides/song.flac")     # plex's own mount
    assert _mapped_to_a_gone_copy(conn, 44632, "plex") is True


def test_a_mapping_on_the_live_copy_is_used(conn):
    _map(conn, "/data/media/Kate Bush/The Other Sides/song.flac")
    assert _mapped_to_a_gone_copy(conn, 44632, "plex") is False


def test_a_track_with_no_live_copy_keeps_its_mapping(conn):
    conn.execute("UPDATE lib2_track_files SET file_state='missing_confirmed'")
    _map(conn, "/data/media/The Other Sides/song.flac")
    assert _mapped_to_a_gone_copy(conn, 44632, "plex") is False


def test_a_mapping_without_a_path_is_used(conn):
    _map(conn, "")
    assert _mapped_to_a_gone_copy(conn, 44632, "plex") is False


def test_the_translation_answers_none_for_the_deleted_copy(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "m.db"))
    with db._get_connection() as c:
        artist = c.execute("INSERT INTO lib2_artists(name,name_key) VALUES('Kate Bush','kate bush')").lastrowid
        album = c.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,'X')", (artist,)).lastrowid
        c.execute("INSERT INTO lib2_tracks(id,album_id,title,server_source,server_id)"
                  " VALUES(7,?,'Song','plex','18260')", (album,))
        c.execute("INSERT INTO lib2_track_files(track_id,path,file_state) VALUES(7,?,'active')", (LIVE,))
        c.execute("INSERT INTO lib2_track_files(track_id,path,file_state) VALUES(7,?,'missing_confirmed')",
                  (GONE,))
        c.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,"
                  "server_library_id,server_id,server_path,match_status)"
                  " VALUES('track',7,'plex','','18260','/data/The Other Sides/song.flac','recognized')")
        c.commit()
    assert db.server_track_id(7, "plex") is None
    with db._get_connection() as c:
        c.execute("UPDATE lib2_media_server_mappings SET server_path='/data/Kate Bush/The Other Sides/song.flac'")
        c.commit()
    assert db.server_track_id(7, "plex") == "18260"
