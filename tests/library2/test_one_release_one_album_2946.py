"""One release stays one album (#2946): Frozen 2, wished from a playlist that
names another edition, next to the copy that is already in the library."""

from __future__ import annotations

import json
import os
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2.recording_presence import recording_ids, recording_presence
from core.library2.wishlist_mirror import library_album_artist_names
from database.music_database import MusicDatabase
from tests.library2.test_scan_adopts_new_files import _count, _file, _Track, lib  # noqa: F401 - fixture
from tests.lib2_seed import artist, track

DUO = "Kristen Anderson-Lopez & Robert Lopez"
FROZEN = "Frozen 2 (Original Motion Picture Soundtrack) [Deluxe Edition]"
ISRC = "USWD11994651"


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


def frozen(conn, folder, *titles):
    """the album as the library files it: under the first of the two"""
    ids = []
    for number, title in enumerate(titles, 1):
        path = folder / f"{number:02d}.mp3"
        path.write_bytes(b"audio")
        ids.append(track(conn, "Kristen Anderson-Lopez", FROZEN, title, path=str(path), track_number=number))
    conn.execute("UPDATE lib2_track_files SET tags_json=?", (json.dumps({"albumartist": DUO}),))
    return ids


def album_of(conn, track_id):
    return tuple(conn.execute("SELECT al.id, al.primary_artist_id FROM lib2_albums al JOIN lib2_tracks t"
                              " ON t.album_id=al.id WHERE t.id=?", (track_id,)).fetchone())


def test_a_duo_the_album_was_filed_under_stays_whole(db, tmp_path):
    with closing(db._get_connection()) as conn:
        first, *_ = frozen(conn, tmp_path, "All Is Found", "Some Things Never Change")
        assert library_album_artist_names(conn, *album_of(conn, first)) == [DUO]
        # a tag that names somebody else is not a longer name for this artist
        conn.execute("UPDATE lib2_track_files SET tags_json=?", (json.dumps({"albumartist": "Disney & Co"}),))
        assert library_album_artist_names(conn, *album_of(conn, first)) == ["Kristen Anderson-Lopez"]
        for tags in ("{}", "", "not json", json.dumps({"albumartist": ["a", "b"]})):
            conn.execute("UPDATE lib2_track_files SET tags_json=?", (tags,))
            assert library_album_artist_names(conn, *album_of(conn, first)) == ["Kristen Anderson-Lopez"]


def test_wishes_of_one_album_keep_its_joint_artist():
    from core.wishlist.album_grouping import group_wishlist_tracks_by_album

    def wish(number, singer):
        return {"spotify_data": {"name": f"Song {number}", "track_number": number,
                                 "artists": [{"name": singer}],
                                 "album": {"id": "f2", "name": FROZEN, "artists": [{"name": DUO}]}}}

    def named(*singers):
        found = group_wishlist_tracks_by_album([wish(i, s) for i, s in enumerate(singers, 1)])
        return found.album_groups[0].artist_context["name"]

    assert named("Kristen Anderson-Lopez", "Kristen Anderson-Lopez") == DUO
    assert named("Idina Menzel", "Kristen Bell") == DUO
    assert named("Somebody Else", "Somebody Else") == "Somebody Else"  # a wrong row, #1316


def test_edition_names_are_one_title_however_they_are_written():
    from core.library2.importer import release_title_key
    assert len({release_title_key(t) for t in (
        FROZEN, "Frozen 2 (Original Motion Picture Soundtrack/Deluxe Edition)",
        "Frozen 2 (Original Motion Picture Soundtrack_Deluxe Edition)",
        "Frozen 2 (Original Motion Picture Soundtrack) (Deluxe Edition)")}) == 1
    assert release_title_key(FROZEN) != release_title_key("Frozen 2 (Original Motion Picture Soundtrack)")


def test_what_the_library_says_about_a_recording(db, tmp_path):
    with closing(db._get_connection()) as conn:
        owned, other = frozen(conn, tmp_path, "Show Yourself", "Epilogue")
        conn.execute("UPDATE lib2_tracks SET isrc=?, duration=260000 WHERE id=?", (ISRC, owned))
        ids = {"isrc": ISRC}
        assert recording_presence(conn, ids, duration_ms=260500) == {"state": "owned", "track_id": owned}
        assert recording_presence(conn, ids, duration_ms=180000) is None  # another cut with that id
        assert recording_presence(conn, {"isrc": "XX0000000000"}) is None
        # the record is there, the file isn't, and no server has it
        os.remove(tmp_path / "01.mp3")
        assert recording_presence(conn, ids) is None
        # an open track of an album with other songs on disk
        conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (owned,))
        assert recording_presence(conn, ids) == {"state": "wanted", "track_id": owned}
        conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (other,))
        assert recording_presence(conn, ids) is None  # nothing of that album is yours


def test_the_ids_a_playlist_track_carries():
    assert recording_ids(SimpleNamespace(isrc="uswd11994651")) == {"isrc": ISRC}
    assert recording_ids(SimpleNamespace(), {"external_ids": {"isrc": ISRC}}) == {"isrc": ISRC}
    assert recording_ids(SimpleNamespace(isrc=None), {"isrc": 5, "external_ids": None}) == {}


@pytest.fixture
def sync(db, monkeypatch):
    from core.wishlist.service import WishlistService
    from services.sync_service import PlaylistSyncService
    wishlist = WishlistService()
    wishlist._database = db
    monkeypatch.setattr("core.wishlist_service.get_wishlist_service", lambda: wishlist)
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)

    def run(**fields):
        entry = SimpleNamespace(**{
            "id": "4cOdK2wGLETKBW3PvgPWqT", "name": 'Show Yourself (From "Frozen 2"/Soundtrack Version)',
            "artists": [{"name": "Idina Menzel"}, {"name": "Disney"}], "duration_ms": 260000, "isrc": ISRC,
            "album": "Frozen 2 (Original Motion Picture Soundtrack/Deluxe Edition)", **fields})
        found = SimpleNamespace(spotify_track=entry)
        service = PlaylistSyncService.__new__(PlaylistSyncService)
        service._wishlist_unmatched(SimpleNamespace(id="p", name="Playlist"), [found])
        return found, db.get_wishlist_tracks()
    return run


def test_a_playlist_song_fills_the_album_you_have(db, sync, tmp_path):
    with closing(db._get_connection()) as conn:
        _first, open_track = frozen(conn, tmp_path, "All Is Found", "Show Yourself")
        conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (open_track,))
        conn.execute("UPDATE lib2_tracks SET isrc=?, duration=260000, track_number=7, monitored=0 WHERE id=?",
                     (ISRC, open_track))
        conn.commit()
    _found, wishes = sync()
    assert len(wishes) == 1
    data = wishes[0].get("track_data") or wishes[0]["spotify_data"]
    data = json.loads(data) if isinstance(data, str) else data
    assert (data["name"], data["track_number"]) == ("Show Yourself", 7)
    assert (data["album"]["name"], data["album"]["artists"]) == (FROZEN, [{"name": DUO}])
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 2
        assert conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?", (open_track,)).fetchone()[0] == 1
    assert len(sync()[1]) == 1  # the next sync doesn't add it twice


def test_a_song_you_have_is_not_wished_under_another_title(db, sync, tmp_path):
    with closing(db._get_connection()) as conn:
        kept, _ = frozen(conn, tmp_path, "Show Yourself", "Epilogue")
        conn.execute("UPDATE lib2_tracks SET isrc=? WHERE id=?", (ISRC, kept))
        conn.commit()
    found, wishes = sync()
    assert found.owned_in_library is True
    assert wishes == []


def test_a_song_you_deleted_stays_deleted(db, sync, tmp_path):
    from core.library2.monitor_rules import PROVENANCE_USER, record_rule
    with closing(db._get_connection()) as conn:
        gone, _ = frozen(conn, tmp_path, "Show Yourself", "Epilogue")
        conn.execute("UPDATE lib2_tracks SET isrc=? WHERE id=?", (ISRC, gone))
        conn.execute("UPDATE lib2_track_files SET file_state='deleted' WHERE track_id=?", (gone,))
        record_rule(conn, "track", gone, False, PROVENANCE_USER)
        conn.commit()
    assert sync()[1] == []
    # wanting it again is one click, and then the playlist may ask too
    with closing(db._get_connection()) as conn:
        record_rule(conn, "track", gone, True, PROVENANCE_USER)
        conn.commit()
    assert len(sync()[1]) == 1


def test_a_song_the_library_never_saw_is_wished_as_before(db, sync):
    with closing(db._get_connection()) as conn:
        artist(conn, "Idina Menzel")
        conn.commit()
    _found, wishes = sync()
    assert len(wishes) == 1
    data = wishes[0].get("track_data") or wishes[0]["spotify_data"]
    data = json.loads(data) if isinstance(data, str) else data
    assert data["name"].startswith("Show Yourself (From")


def test_a_scan_leaves_out_what_you_removed(lib):  # noqa: F811
    from core.library2.file_delete import remove_entity_file_records
    db, music, _ = lib
    path = _file(music / "Muse" / "Origin of Symmetry")
    old = time.time() - 3600
    os.utime(path, (old, old))

    def scan():
        return db.insert_or_update_media_track(_Track(path), "al-new", "ar-new", server_source="navidrome")

    assert scan() == "inserted"
    with db._get_connection() as conn:
        album, file_id = conn.execute("SELECT t.album_id, f.id FROM lib2_track_files f"
                                      " JOIN lib2_tracks t ON t.id=f.track_id").fetchone()

    def live():
        with db._get_connection() as conn:
            return conn.execute("SELECT COUNT(*) FROM lib2_track_files WHERE file_state='active'").fetchone()[0]

    remove_entity_file_records(db, entity="albums", entity_id=album, file_ids=[file_id])
    with db._get_connection() as conn:  # removed a moment after the file last changed
        conn.execute("UPDATE lib2_file_delete_operations SET completed_at=datetime('now','+1 minute')")
        conn.commit()
    scan()
    scan()
    assert path.is_file() and live() == 0

    # a file put there since is a new one
    later = time.time() + 7200
    os.utime(path, (later, later))
    scan()
    assert live() == 1
    assert _count(db, "lib2_tracks") == 1


def test_importing_a_removed_file_yourself_still_works(lib):  # noqa: F811
    from core.library2.autolink import link_download_into_library_v2
    from core.library2.file_delete import remove_entity_file_records
    db, music, _ = lib
    path = _file(music / "Muse" / "Origin of Symmetry")
    db.insert_or_update_media_track(_Track(path), "al-new", "ar-new", server_source="navidrome")
    with db._get_connection() as conn:
        album = conn.execute("SELECT id FROM lib2_albums").fetchone()[0]
    remove_entity_file_records(db, entity="albums", entity_id=album)
    link_download_into_library_v2({"_final_processed_path": str(path), "username": "import",
                                   "track_info": {"name": "Plug In Baby", "artist": "Muse",
                                                  "album": "Origin of Symmetry", "track_number": 1}})
    with db._get_connection() as conn:
        assert conn.execute("SELECT file_state FROM lib2_track_files").fetchone()[0] == "active"
