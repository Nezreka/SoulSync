"""A file renamed outside SoulSync, and a server path that was never the
file's own (Navidrome without "Report Real Path" makes one up from the tags:
``Album Artist/Album/NN - Title.ext``).

A Discord report (Navidrome on Synology, ~30k tracks): thousands of Dead File
findings for files that play fine in Navidrome. One of them:

- SoulSync's record: ``FIGURE SKATER/FS3: VIRTUA CLOUDS 3/04 - Camu tao - death [fgrsktr cover].mp3``
- on disk: ``FIGURE SKATER/FS3 VIRTUA CLOUDS 3/04 Camu tao - death [fgrsktr cover].mp3``

The colon is the album tag's, and ``NN - Title`` is how Navidrome spells a
made-up path. The resolver's made-up-path fallback (#1127) peels ``04 - ``
off a name, never ``04 ``, so a library named ``NN Title`` never matched.

These tests pin down what each scan does with such a record before anything
is fixed: the media-server sync, and the file rescan Dead File Cleaner runs.
"""

from __future__ import annotations

import os

import pytest

from database.music_database import MusicDatabase

OLD_FOLDER = "FS3: VIRTUA CLOUDS 3"
NEW_FOLDER = "FS3 VIRTUA CLOUDS 3"
OLD_NAME = "04 - Camu tao - death [fgrsktr cover].mp3"
NEW_NAME = "04 Camu tao - death [fgrsktr cover].mp3"
TITLE = "Camu tao - death [fgrsktr cover]"


class _Config:
    def __init__(self, root):
        self.values = {"library.music_paths": [root], "soulseek.transfer_path": root}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def get_active_media_server(self):
        return "navidrome"


class _Track:
    def __init__(self, path, server_id):
        self.ratingKey = server_id
        self.title = TITLE
        self.trackNumber = 4
        self.discNumber = 1
        self.duration = 201000
        self.path = str(path)
        self.file_size = 7
        self.bitRate = 320


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    root = tmp_path / "music"
    (root / "FIGURE SKATER" / NEW_FOLDER).mkdir(parents=True)
    live = root / "FIGURE SKATER" / NEW_FOLDER / NEW_NAME
    live.write_bytes(b"mp3data")
    config = _Config(str(root))
    monkeypatch.setattr("core.settings.config_manager", config, raising=False)
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    monkeypatch.setattr("core.library2.autolink._warm_new_artwork", lambda *a, **k: None)
    monkeypatch.setattr("core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile",
                        lambda *a, **k: None)
    monkeypatch.setattr(
        "core.library2.tag_cache.read_tag_snapshot",
        lambda path: {"error": None, "title": TITLE, "artist": "FIGURE SKATER",
                      "album_artist": "FIGURE SKATER", "album": OLD_FOLDER,
                      "track_number": 4, "disc_number": 1, "duration_ms": 201000})
    return {"db": db, "root": root, "live": live, "config": config}


def _seed(db, stored, *, state="active", server_id="nd-1"):
    from core.library2.media_mappings import upsert_mapping
    with db._get_connection() as conn:
        cur = conn.cursor()
        artist = cur.execute("INSERT INTO lib2_artists(name,name_key) VALUES('FIGURE SKATER','figure skater')").lastrowid
        album = cur.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,?)",
                            (artist, OLD_FOLDER)).lastrowid
        track = cur.execute("INSERT INTO lib2_tracks(album_id,title,track_number,disc_number,duration)"
                            " VALUES(?,?,4,1,201000)", (album, TITLE)).lastrowid
        cur.execute("INSERT INTO lib2_track_files(track_id,path,size,format,is_primary,source,file_state)"
                    " VALUES(?,?,7,'mp3',1,'navidrome',?)", (track, stored, state))
        for kind, row, sid in (("artist", artist, "ar"), ("album", album, "al"), ("track", track, server_id)):
            upsert_mapping(cur, kind, row, "navidrome", sid, "")
        conn.commit()
    return track


def _rows(db):
    with db._get_connection() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT f.id, f.track_id, f.path, f.file_state FROM lib2_track_files f ORDER BY f.id")]


def _tracks(db):
    with db._get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0]


def test_the_resolver_finds_a_made_up_path_for_a_file_named_nn_title(lib):
    """the root cause of the report: ``04 - Title`` never matched ``04 Title``"""
    from core.library2.paths import resolve_lib2_path
    stored = f"FIGURE SKATER/{OLD_FOLDER}/{OLD_NAME}"
    assert resolve_lib2_path(stored, lib["config"]) == str(lib["live"])


def test_the_number_has_to_agree(lib):
    """``05 Title`` is another song, whatever its title says"""
    from core.library2.paths import resolve_lib2_path
    os.rename(lib["live"], lib["live"].with_name("05 Camu tao - death [fgrsktr cover].mp3"))
    stored = f"FIGURE SKATER/{OLD_FOLDER}/{OLD_NAME}"
    assert resolve_lib2_path(stored, lib["config"]) is None


def test_another_album_folder_is_not_the_same_album(lib):
    """the deluxe edition's track 4 is not this album's"""
    from core.library2.paths import resolve_lib2_path
    other = lib["root"] / "FIGURE SKATER" / "FS3 VIRTUA CLOUDS 3 (Deluxe)"
    other.mkdir()
    (other / NEW_NAME).write_bytes(b"other")
    stored = f"FIGURE SKATER/{OLD_FOLDER}/{OLD_NAME}"
    assert resolve_lib2_path(stored, lib["config"]) == str(lib["live"])
    os.remove(lib["live"])
    assert resolve_lib2_path(stored, lib["config"]) is None


def test_two_candidates_are_a_question_not_an_answer(lib):
    from core.library2.paths import resolve_lib2_path
    other = lib["root"] / "FIGURE SKATER" / "2019 FS3 VIRTUA CLOUDS 3"
    other.mkdir()
    (other / NEW_NAME).write_bytes(b"other")
    stored = f"FIGURE SKATER/{OLD_FOLDER}/{OLD_NAME}"
    assert resolve_lib2_path(stored, lib["config"]) is None


def test_a_sync_reporting_the_made_up_path_points_the_record_at_the_real_file(lib):
    """Navidrome keeps reporting the made-up path. it now finds the real file,
    and the record follows it: one record, one track, no duplicate. the next
    sync finds the record by its path and changes nothing"""
    db = lib["db"]
    stored = f"FIGURE SKATER/{OLD_FOLDER}/{OLD_NAME}"
    track = _seed(db, stored, state="missing_confirmed")
    db.insert_or_update_media_track(_Track(stored, "nd-1"), "al", "ar", server_source="navidrome")
    want = [(track, str(lib["live"]), "active")]
    assert [(r["track_id"], r["path"], r["file_state"]) for r in _rows(db)] == want
    db.insert_or_update_media_track(_Track(stored, "nd-1"), "al", "ar", server_source="navidrome")
    assert [(r["track_id"], r["path"], r["file_state"]) for r in _rows(db)] == want
    assert _tracks(db) == 1


def test_a_sync_with_the_real_path_and_the_same_id_follows_the_file(lib):
    """Report Real Path turned on, or a rename Navidrome kept the id for: the
    record itself now names the file the server plays. one track, one record"""
    db = lib["db"]
    stored = str(lib["root"] / "FIGURE SKATER" / OLD_FOLDER / OLD_NAME)
    track = _seed(db, stored, state="missing_confirmed")
    db.insert_or_update_media_track(_Track(lib["live"], "nd-1"), "al", "ar", server_source="navidrome")
    rows = _rows(db)
    assert [(r["track_id"], r["path"], r["file_state"]) for r in rows] == [
        (track, str(lib["live"]), "active")]
    assert _tracks(db) == 1


def test_a_record_another_mount_names_keeps_its_spelling(lib, monkeypatch):
    """a docker install: the record names the server's mount, the file is
    the same file under the album folder and name the record says. that is
    the catalogue's spelling, never rewritten by a sync"""
    db = lib["db"]
    stored = f"/server/music/FIGURE SKATER/{NEW_FOLDER}/{NEW_NAME}"
    track = _seed(db, stored)
    from core.library2 import paths
    monkeypatch.setattr(paths, "resolve_lib2_path",
                        lambda p, config_manager=None: str(lib["live"]) if p == stored else None)
    db.insert_or_update_media_track(_Track(lib["live"], "nd-1"), "al", "ar", server_source="navidrome")
    assert [(r["track_id"], r["path"], r["file_state"]) for r in _rows(db)] == [
        (track, stored, "active")]


def test_a_sync_follows_a_file_its_record_cant_find_at_all(lib):
    """the pre-fix rule still holds for a file no fallback finds: the old
    record is missing, the played file is the track's"""
    db = lib["db"]
    stored = str(lib["root"] / "Somebody" / "Else" / "01 - Gone.mp3")
    track = _seed(db, stored)
    db.insert_or_update_media_track(_Track(lib["live"], "nd-1"), "al", "ar", server_source="navidrome")
    rows = _rows(db)
    assert {r["path"]: r["file_state"] for r in rows} == {
        stored: "missing_confirmed", str(lib["live"]): "active"}
    assert {r["track_id"] for r in rows} == {track}


def test_a_sync_with_a_new_id_while_the_old_record_is_live_maps_the_same_track(lib):
    """a rename that changed Navidrome's id (ids made from the path): the album,
    title and number recognise the track, no second track is made"""
    db = lib["db"]
    stored = str(lib["root"] / "FIGURE SKATER" / OLD_FOLDER / OLD_NAME)
    track = _seed(db, stored)
    db.insert_or_update_media_track(_Track(lib["live"], "nd-2"), "al", "ar", server_source="navidrome")
    # the first sync maps the new id onto the track; the next one follows the file
    db.insert_or_update_media_track(_Track(lib["live"], "nd-2"), "al", "ar", server_source="navidrome")
    rows = _rows(db)
    assert [(r["track_id"], r["path"], r["file_state"]) for r in rows] == [
        (track, str(lib["live"]), "active")]
    assert _tracks(db) == 1


def test_a_sync_with_a_new_id_after_the_old_record_was_confirmed_gone_takes_the_file_back(lib):
    """the one way a sync used to make a second track: the old record was
    already confirmed missing, nothing recognised the song, and the file was
    adopted as new beside the dead track (a Dead File finding for a song
    that is right there). the track that lost its file takes it back"""
    db = lib["db"]
    stored = str(lib["root"] / "Somebody" / "Else" / OLD_NAME)
    track = _seed(db, stored, state="missing_confirmed")
    db.insert_or_update_media_track(_Track(lib["live"], "nd-2"), "al", "ar", server_source="navidrome")
    rows = _rows(db)
    assert {r["path"]: (r["track_id"], r["file_state"]) for r in rows} == {
        stored: (track, "missing_confirmed"), str(lib["live"]): (track, "active")}
    assert _tracks(db) == 1


def test_a_dead_track_of_another_number_is_not_taken(lib):
    db = lib["db"]
    stored = str(lib["root"] / "Somebody" / "Else" / OLD_NAME)
    track = _seed(db, stored, state="missing_confirmed")
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET track_number=5 WHERE id=?", (track,))
        conn.commit()
    db.insert_or_update_media_track(_Track(lib["live"], "nd-2"), "al", "ar", server_source="navidrome")
    assert _tracks(db) == 2, "track 5 is another song: the file is adopted on its own"
