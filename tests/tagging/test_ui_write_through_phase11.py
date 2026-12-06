"""Phase 11 tests: UI metadata overrides write through to files with preview, undo, and auto-lock."""

from __future__ import annotations

import sqlite3

from core import tag_writer as TW
from core.library2 import override_write_through as OWT
from core.metadata import field_locks as FL
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def test_ui_album_override_preview_write_through_autolock_and_undo(tmp_path, monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
        """
    )
    (tmp_path / "t1").mkdir()
    (tmp_path / "t2").mkdir()
    f1 = make_audio(tmp_path / "t1", "flac")
    f2 = make_audio(tmp_path / "t2", "mp3")
    assert TW.write_tag_fields(str(f1), {"album": "Old Album", "label": "Old Label"})["success"]
    assert TW.write_tag_fields(str(f2), {"album": "Old Album", "label": "Old Label"})["success"]

    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Boards of Canada')")
    conn.execute("INSERT INTO lib2_albums VALUES (10, 1, 'Old Album')")
    conn.execute("INSERT INTO lib2_tracks VALUES (100, 10, 1, 'Track 1')")
    conn.execute("INSERT INTO lib2_tracks VALUES (101, 10, 1, 'Track 2')")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 100, ?)", (str(f1),))
    conn.execute("INSERT INTO lib2_track_files VALUES (2, 101, ?)", (str(f2),))
    conn.commit()

    # 1. Preview shows diffs across both files without writing.
    f1_before = f1.read_bytes()
    previews = OWT.preview_override_write_through(
        conn, "album", 10, {"title": "Geogaddi", "label": "Warp Records"}
    )
    assert len(previews) == 2
    assert all(p["available"] for p in previews)
    assert f1.read_bytes() == f1_before

    # 2. Apply writes through to both files, returns undo batch_id, and auto-locks edited fields.
    res = OWT.apply_override_write_through(
        conn, "album", 10, {"title": "Geogaddi", "label": "Warp Records"}, auto_lock=True
    )
    conn.commit()
    assert res["applied_files"] == 2
    assert res["batch_id"]
    assert set(res["locked_fields"]) == {"album", "label"}

    sym = get_mutagen_symbols()
    for fp in (f1, f2):
        audio = sym.File(str(fp))
        assert TF.read(audio, sym, "album") == ["Geogaddi"]
        assert TF.read(audio, sym, "label") == ["Warp Records"]
        assert FL.is_field_locked(str(fp), "album", conn=conn) is True
        assert FL.is_field_locked(str(fp), "label", conn=conn) is True

    # 3. Background writer respects the auto-lock (cannot overwrite 'label').
    FL.invalidate()
    monkeypatch.setattr(FL, "_all_locks_maps", lambda c=None: (
        {FL.canonical_path_key(str(f1)): frozenset({"album", "label"})},
        {},
    ))
    TW.write_tag_fields(str(f1), {"label": "Wrong Label", "mood": "Dreamy"})
    assert TF.read(sym.File(str(f1)), sym, "label") == ["Warp Records"]
    assert TF.read(sym.File(str(f1)), sym, "mood") == ["Dreamy"]

    # 4. One-click Phase 7 undo reverts BOTH files back to Old Album / Old Label.
    undo = TH.undo_tag_batch(conn, res["batch_id"])
    assert undo["success"] is True
    assert undo["restored_files"] == 2
    for fp in (f1, f2):
        audio = sym.File(str(fp))
        assert TF.read(audio, sym, "album") == ["Old Album"]
        assert TF.read(audio, sym, "label") == ["Old Label"]

    # 5. Clearing the override releases the lock.
    monkeypatch.undo()
    FL.invalidate()
    unlocked = OWT.unlock_cleared_override(conn, "album", 10, "label")
    assert unlocked == 2
    assert FL.is_field_locked(str(f1), "label", conn=conn) is False
    conn.close()
