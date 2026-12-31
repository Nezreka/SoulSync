"""#3030: "Delete file" on an entry whose file was replaced deleted the file that
replaced it, found by the song's title."""

import os

import pytest

pytest.importorskip("flask")

from core.downloads.orphan_history import find_orphan_history_ids  # noqa: E402
from core.downloads.review_rows import file_was_replaced, follow_moved_file  # noqa: E402
from core.matching.history_paths import resolve_history_audio_path  # noqa: E402
from database.music_database import MusicDatabase  # noqa: E402

SONG = "千本桜 (feat. 初音ミク)"
ACT = "KuroUsa(WhiteFlame)"


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "lib.db"))


@pytest.fixture()
def library(db, tmp_path, monkeypatch):
    """the song's folder, and a library that knows its flac"""
    import api.verification as ver
    folder = tmp_path / "music" / ACT
    folder.mkdir(parents=True)
    old, new = folder / "01 - 千本桜.m4a", folder / "01 - 千本桜.flac"
    new.write_bytes(b"the good one")
    with db._get_connection() as conn:
        artist = conn.execute("INSERT INTO lib2_artists(name, sort_name) VALUES (?, ?)",
                              (ACT, ACT)).lastrowid
        album = conn.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES (?, '千本桜')",
                             (artist,)).lastrowid
        track = conn.execute("INSERT INTO lib2_tracks(album_id, title) VALUES (?, ?)",
                             (album, SONG)).lastrowid
        conn.execute("INSERT INTO lib2_track_files(track_id, path, file_state, is_primary)"
                     " VALUES (?, ?, 'active', 1)", (track, str(new)))
        conn.commit()
    monkeypatch.setattr(ver, "get_database", lambda: db)
    monkeypatch.setattr(ver, "_resolve_library_file_path",
                        lambda p: p if p and os.path.exists(p) else None)
    return old, new


def _entry(db, path, status="unverified"):
    return db.add_library_history_entry(
        event_type="download", title=SONG, artist_name=ACT, file_path=str(path),
        download_source="YouTube", source_filename="x||y", verification_status=status)


def _in_review(db):
    return [r["id"] for r in db.get_library_history_unverified()]


def _call(view, *args):
    from flask import Flask
    with Flask(__name__).app_context():
        return view.__wrapped__(*args).get_json()


def test_the_file_that_replaced_it_stays(db, library):
    import api.verification as ver
    old, new = library
    entry = _entry(db, old)
    out = _call(ver.delete_verification_item, entry)
    assert new.read_bytes() == b"the good one"
    assert out["success"] is True and out["file_deleted"] is False
    assert out["other_file"] == str(new)
    assert _in_review(db) == []
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_track_files WHERE file_state='active'"
                            ).fetchone()[0] == 1


def test_its_own_file_is_deleted_as_before(db, library):
    import api.verification as ver
    old, new = library
    old.write_bytes(b"the doubtful one")
    out = _call(ver.delete_verification_item, _entry(db, old))
    assert out["file_deleted"] is True and "other_file" not in out
    assert not old.exists() and new.exists()


def test_clean_up_takes_the_entry_of_a_replaced_file(db, library):
    import api.verification as ver
    old, new = library
    _entry(db, old)
    kept = _entry(db, new)
    assert _call(ver.clean_orphan_verification_items)["removed"] == 1
    assert _in_review(db) == [kept]
    assert new.exists()


def test_playing_the_entry_still_finds_the_song(library, db):
    import api.verification as ver
    old, new = library
    row = {"file_path": str(old), "title": SONG, "artist_name": ACT}
    assert ver._resolve_history_audio_path(row) == str(new)
    assert ver._resolve_history_audio_path(row, own_file_only=True) is None


def test_replaced_files_do_not_read_as_an_offline_library():
    rows = [{"id": i, "file_path": f"/gone/{i}.mp3"} for i in range(6)]
    out = find_orphan_history_ids(rows, lambda r: None, reachable=lambda r: "/lib/new.flac")
    assert out["suspicious"] is False and len(out["orphan_ids"]) == 6
    assert find_orphan_history_ids(rows, lambda r: None, reachable=lambda r: None)["suspicious"] is True


def test_the_own_file_is_found_under_another_mount():
    assert resolve_history_audio_path(
        {"file_path": "/transfer/a.mp3", "title": "A"}, own_file_only=True,
        exists=lambda p: p == "/library/a.mp3", resolve_library_path=lambda p: "/library/a.mp3",
        lookup_titled_paths=lambda t: pytest.fail("a delete never looks by title")) == "/library/a.mp3"


def test_an_import_that_replaces_the_file_clears_its_entry(db):
    first, forced = _entry(db, "/m/song.mp3"), _entry(db, "/m/song.mp3", "force_imported")
    other = _entry(db, "/m/other.mp3")
    own = _entry(db, "/m/song.mp3")
    assert file_was_replaced(db, ["/m/song.mp3"], keep_id=own) == 2
    assert sorted(_in_review(db)) == sorted([other, own])
    with db._get_connection() as conn:      # the history itself stays
        assert conn.execute("SELECT COUNT(*) FROM library_history WHERE id IN (?, ?)",
                            (first, forced)).fetchone()[0] == 2


def test_the_entry_follows_a_file_soulsync_renames(db):
    from core.library2.track_files import notify_file_moved
    entry = _entry(db, "/m/old name.mp3")
    with db._get_connection() as conn:
        notify_file_moved(conn, "/m/old name.mp3", "/m/Artist/new name.mp3")
        conn.commit()
        assert conn.execute("SELECT file_path FROM library_history WHERE id = ?",
                            (entry,)).fetchone()[0] == "/m/Artist/new name.mp3"


def test_a_database_without_the_history_is_no_reason_to_fail_a_move():
    import sqlite3
    conn = sqlite3.connect(":memory:")
    assert follow_moved_file(conn, "/a", "/b") == 0
    conn.close()


def test_an_import_writes_over_the_file_and_its_entry_goes(db, tmp_path, monkeypatch):
    import core.imports.pipeline as pipeline
    monkeypatch.setattr(pipeline, "get_database", lambda: db)
    old = tmp_path / "Transfer" / "A" / "01 - Song.mp3"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"x")
    entry = _entry(db, old)
    monkeypatch.setattr(pipeline, "transfer_root_for_context", lambda _c: str(tmp_path / "Transfer"))
    pipeline._retire_replaced_library_file(str(old), "upgrade", {})
    assert not old.exists()
    assert entry not in _in_review(db)
