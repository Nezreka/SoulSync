"""Restoring a file from the deleted-files folder put it back on disk but
left its library row retired (file_state 'deleted'), and no scan looks at
retired rows: the track stayed without its file and could be downloaded
again. The row whose path is the restored file, at the size on disk, goes
back to active; a row for another file once at that path does not."""

import os
import sqlite3

from core.library import deleted_quarantine as dq
from core.library2.schema import ensure_library_v2_schema


def _conn(tmp_path):
    conn = sqlite3.connect(tmp_path / "lib.db")
    ensure_library_v2_schema(conn, run_backfills=False)
    return conn


def _row(conn, path, size, state="deleted"):
    artist = conn.execute("INSERT INTO lib2_artists (name) VALUES ('Artist')").lastrowid
    album = conn.execute("INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, 'Album')",
                         (artist,)).lastrowid
    cur = conn.execute("INSERT INTO lib2_tracks (album_id, title) VALUES (?, 'Song')", (album,))
    track_id = cur.lastrowid
    cur = conn.execute(
        "INSERT INTO lib2_track_files (track_id, path, size, file_state, is_primary) "
        "VALUES (?, ?, ?, ?, 0)", (track_id, path, size, state))
    return cur.lastrowid, track_id


def _restore(tmp_path, rel, content):
    transfer = str(tmp_path / "music")
    root = os.path.join(transfer, ".deleted")
    original = os.path.join(transfer, *rel.split("/"))
    dest = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(content)
    dq.record_deleted_entry(root, dest, original, "acoustid_mismatch")
    result = dq.restore_entries(transfer, [f"deleted:{rel}"])
    assert result["restored"] == [f"deleted:{rel}"]
    return result, original


def test_the_restored_file_row_is_active_again(tmp_path):
    conn = _conn(tmp_path)
    result, original = _restore(tmp_path, "Artist/Album/01 - Song.mp3", b"abcd")
    file_id, track_id = _row(conn, original, 4)
    assert dq.bring_back_library_rows(conn, result["targets"]) == 1
    state, primary = conn.execute(
        "SELECT file_state, is_primary FROM lib2_track_files WHERE id=?", (file_id,)).fetchone()
    assert (state, primary) == ("active", 1)


def test_a_row_written_for_another_mount_is_found(tmp_path, monkeypatch):
    """the library has the path as the media server or the container sees it"""
    conn = _conn(tmp_path)
    result, original = _restore(tmp_path, "Artist/Album/01 - Song.mp3", b"abcd")
    there, _ = _row(conn, "/data/music/Artist/Album/01 - Song.mp3", 4)
    other, _ = _row(conn, "/data/music/Artist/Other Album/01 - Song.mp3", 4)
    asked = []

    def resolve(path, *_a, **_k):
        asked.append(path)
        return original if "/Album/" in path else None
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", resolve)
    _row(conn, "/data/music/Artist/Album/02 - Else.mp3", 4)
    assert dq.bring_back_library_rows(conn, result["targets"]) == 1
    states = dict(conn.execute("SELECT id, file_state FROM lib2_track_files").fetchall())
    assert states[there] == "active" and states[other] == "deleted"
    assert len(asked) == 2      # only the ones with that file name


def test_a_row_for_another_file_at_that_path_stays_retired(tmp_path):
    conn = _conn(tmp_path)
    result, original = _restore(tmp_path, "Artist/Album/02 - Other.mp3", b"abcd")
    file_id, _ = _row(conn, original, 999)
    assert dq.bring_back_library_rows(conn, result["targets"]) == 0
    assert conn.execute("SELECT file_state FROM lib2_track_files WHERE id=?",
                        (file_id,)).fetchone()[0] == "deleted"
