"""A known track whose own files are gone takes the file its server plays.

Navidrome makes a path up from the tags unless "Report Real Path" is on, so a
track adopted under one could never be opened, and turning the option on later
changed nothing: the scan did not look at a mapped track's file again.
"""

from __future__ import annotations

import pytest

from database.music_database import MusicDatabase

MADE_UP = "Muse/Origin of Symmetry/01-01 - Plug In Baby.m4a"


class _Track:
    def __init__(self, path, server_id="nd-1"):
        self.ratingKey = server_id
        self.title = "Plug In Baby"
        self.trackNumber = 1
        self.discNumber = 1
        self.duration = 219000
        self.path = str(path)
        self.file_size = 5
        self.bitRate = 900


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    monkeypatch.setattr("core.library2.autolink._warm_new_artwork", lambda *a, **k: None)
    music = tmp_path / "music" / "Muse" / "Origin of Symmetry (2001)"
    music.mkdir(parents=True)
    return db, music


def _track(db, *paths, server_id="nd-1"):
    """A mapped track with one file record per path, the first one primary."""
    from core.library2.media_mappings import upsert_mapping
    with db._get_connection() as conn:
        cur = conn.cursor()
        artist = cur.execute("INSERT INTO lib2_artists(name,name_key) VALUES('Muse','muse')").lastrowid
        album = cur.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,'Origin of Symmetry')",
                            (artist,)).lastrowid
        track = cur.execute("INSERT INTO lib2_tracks(album_id,title,track_number,disc_number)"
                            " VALUES(?,'Plug In Baby',1,1)", (album,)).lastrowid
        for n, path in enumerate(paths):
            cur.execute("INSERT INTO lib2_track_files(track_id,path,format,is_primary,source,file_state)"
                        " VALUES(?,?,'flac',?,'navidrome','active')", (track, str(path), int(n == 0)))
        for kind, row, sid in (("artist", artist, "ar"), ("album", album, "al"), ("track", track, server_id)):
            upsert_mapping(cur, kind, row, "navidrome", sid, "")
        conn.commit()
    return track


def _scan(db, path, server_id="nd-1"):
    return db.insert_or_update_media_track(_Track(path, server_id), "al", "ar", server_source="navidrome")


def _files(db):
    with db._get_connection() as conn:
        return {r["path"]: (r["file_state"], r["is_primary"]) for r in conn.execute(
            "SELECT path, file_state, is_primary FROM lib2_track_files")}


def _song(folder, name="Muse - 01 - Plug In Baby.m4a"):
    path = folder / name
    path.write_bytes(b"audio")
    return path


def test_a_made_up_path_gives_way_to_the_real_one(lib):
    db, music = lib
    track = _track(db, MADE_UP)
    real = _song(music)

    assert _scan(db, real) == "updated"
    assert _files(db) == {MADE_UP: ("missing_confirmed", 0), str(real): ("active", 1)}
    with db._get_connection() as conn:
        row = conn.execute("SELECT track_id, size, bitrate FROM lib2_track_files WHERE path=?",
                           (str(real),)).fetchone()
        assert tuple(row) == (track, 5, 900)
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 1

    before = _files(db)
    assert _scan(db, real) == "updated"
    assert _files(db) == before


def test_a_file_another_tool_replaced_is_followed(lib):
    db, music = lib
    old = music / "Muse - 01 - Plug In Baby.flac"
    _track(db, old)
    real = _song(music)
    _scan(db, real)
    assert _files(db) == {str(old): ("missing_confirmed", 0), str(real): ("active", 1)}


def test_a_track_with_a_file_on_disk_keeps_it(lib, tmp_path):
    db, music = lib
    own = _song(tmp_path, "own.flac")
    _track(db, MADE_UP, own)
    before = _files(db)
    _scan(db, _song(music))
    assert _files(db) == before


def test_a_file_another_track_holds_is_not_taken(lib):
    db, music = lib
    real = _song(music)
    _track(db, MADE_UP)
    with db._get_connection() as conn:
        album = conn.execute("SELECT id FROM lib2_albums").fetchone()[0]
        other = conn.execute("INSERT INTO lib2_tracks(album_id,title,track_number) VALUES(?,'Other',2)",
                             (album,)).lastrowid
        conn.execute("INSERT INTO lib2_track_files(track_id,path,is_primary,file_state)"
                     " VALUES(?,?,1,'active')", (other, str(real)))
        conn.commit()
    before = _files(db)
    _scan(db, real)
    assert _files(db) == before


@pytest.mark.parametrize("reported", [MADE_UP, "/data/music/Muse/01.m4a"])
def test_a_path_this_machine_cannot_open_changes_nothing(lib, reported):
    db, _music = lib
    _track(db, MADE_UP)
    before = _files(db)
    _scan(db, reported)
    assert _files(db) == before


def test_a_removed_file_does_not_come_back(lib):
    db, music = lib
    _track(db, MADE_UP)
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET file_state='deleted'")
        conn.commit()
    before = _files(db)
    _scan(db, _song(music))
    assert _files(db) == before


def test_the_file_is_measured_when_it_is_taken(lib, monkeypatch):
    """By its extension an ALAC .m4a counts as AAC, and a lossless profile
    asked for the track again."""
    from core.quality.model import AudioQuality
    db, music = lib
    _track(db, MADE_UP)
    real = _song(music)
    monkeypatch.setattr("core.imports.file_ops.probe_audio_quality", lambda path: AudioQuality(
        format="alac", bitrate=905, sample_rate=44100, bit_depth=16))
    _scan(db, real)
    with db._get_connection() as conn:
        row = conn.execute("SELECT format, sample_rate, bit_depth, quality_tier FROM lib2_track_files"
                           " WHERE path=?", (str(real),)).fetchone()
    assert tuple(row) == ("alac", 44100, 16, "lossless")


def test_a_track_that_holds_the_played_file_touches_no_disk(monkeypatch):
    """every scan visits every known track: when its record is already the
    played file, the answer comes from the rows, with no stat at all"""
    import os
    import sqlite3

    from core.library2 import media_server_sync as mss

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,"
                 " file_state TEXT, owner_profile_id INTEGER)")
    conn.execute("INSERT INTO lib2_track_files (track_id, path) VALUES (7, '/music/a.flac')")
    monkeypatch.setattr(mss, "resolve_mapping", lambda *a: 7)
    monkeypatch.setattr("core.library2.sql_util.owner_clause", lambda **k: "")
    stats = []
    monkeypatch.setattr(os.path, "isfile", lambda p: stats.append(p) or True)
    assert mss.follow_played_file(conn.cursor(), "navidrome", "n1", "/music/a.flac") is False
    assert stats == []
