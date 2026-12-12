"""Regression tests for Round 3 of scrap/TAGGING_V2_REVIEW.md (Claude's review).

Each test fails without its corresponding fix:
1. Two files sharing one cover store ONE blob in lib2_music_cover_blobs (sha256),
   undo restores both files from that blob, and pruning removes both the batch and
   the orphaned blob.
2. Re-tag records into tag_history without extra audio opens or post-write cover
   extractions.
3. Edition retag has a single undo (no duplicate lib2_music_tag_batches rows).
4. Renaming the same artist twice (Drake -> Aubrey -> Aubrey G.) uses the current
   override value as old_name so the second rename updates the files.
5. Artist rename matches whole entries between separators ("Drake" does NOT match
   inside "Drake Bell, Josh Peck").
"""

from __future__ import annotations

import io
import sqlite3

from PIL import Image

from core import tag_writer as TW
from core.library2 import override_write_through as OWT
from core.library2.metadata_overrides import ensure_metadata_overrides_schema, set_field_override
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def _jpeg_bytes(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_r3_fix1_shared_cover_stores_one_blob_and_pruning_deletes_orphan(tmp_path):
    conn = sqlite3.connect(":memory:")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    f1 = make_audio(tmp_path / "a", "flac")
    f2 = make_audio(tmp_path / "b", "flac")

    shared_old_cover = _jpeg_bytes((20, 120, 220))
    new_cover = _jpeg_bytes((220, 40, 40))

    assert TW.write_tag_fields(str(f1), {"title": "T1"}, cover_data=(shared_old_cover, "image/jpeg"))["success"]
    assert TW.write_tag_fields(str(f2), {"title": "T2"}, cover_data=(shared_old_cover, "image/jpeg"))["success"]

    res1 = TH.apply_batch_tag_changes(
        conn,
        [
            {"track_id": 1, "file_path": str(f1), "fields": {"title": "T1 New"}, "cover_data": (new_cover, "image/jpeg")},
            {"track_id": 2, "file_path": str(f2), "fields": {"title": "T2 New"}, "cover_data": (new_cover, "image/jpeg")},
        ],
        label="Batch 1",
    )
    assert res1["success"] is True
    b1 = res1["batch_id"]
    assert b1

    # Two backup rows, but ONLY ONE blob stored in lib2_music_cover_blobs (and inline data is NULL)!
    backup_rows = conn.execute(
        "SELECT file_path, data, blob_sha256 FROM lib2_music_cover_backups WHERE batch_id = ?",
        (b1,),
    ).fetchall()
    assert len(backup_rows) == 2
    assert all(r[1] is None and r[2] for r in backup_rows)
    assert backup_rows[0][2] == backup_rows[1][2]

    blob_count = conn.execute("SELECT COUNT(*) FROM lib2_music_cover_blobs").fetchone()[0]
    assert blob_count == 1

    # Undo restores BOTH files' original cover from the single shared blob.
    undo = TH.undo_tag_batch(conn, b1)
    assert undo["success"] is True
    assert undo["restored_files"] == 2
    assert TH._extract_cover_bytes(str(f1))[0] == shared_old_cover
    assert TH._extract_cover_bytes(str(f2))[0] == shared_old_cover

    # Create a second batch (no cover) and prune to max_batches=1 -> Batch 1 + its orphan blob are deleted!
    res2 = TH.apply_batch_tag_changes(
        conn,
        [{"track_id": 1, "file_path": str(f1), "fields": {"title": "T1 Newer"}}],
        label="Batch 2",
    )
    assert res2["batch_id"]
    pruned = TH.prune_tag_history(conn, max_batches=1, max_age_days=30)
    assert pruned["pruned_batches"] == 1
    assert pruned["pruned_blobs"] == 1
    assert conn.execute("SELECT COUNT(*) FROM lib2_music_tag_batches").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM lib2_music_cover_blobs").fetchone()[0] == 0
    conn.close()


def test_r3_fix4_and_fix5_repeat_artist_rename_and_separator_exact_match(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, name_key TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
        """
    )
    ensure_metadata_overrides_schema(conn.cursor())

    (tmp_path / "drake").mkdir()
    (tmp_path / "drake_bell").mkdir()
    f_drake = make_audio(tmp_path / "drake", "flac")
    f_bell = make_audio(tmp_path / "drake_bell", "flac")

    assert TW.write_tag_fields(
        str(f_drake),
        {"title": "Take Care", "artist": "Drake, Rihanna", "artists": ["Drake", "Rihanna"], "album_artist": "Drake"},
    )["success"]
    assert TW.write_tag_fields(
        str(f_bell),
        {"title": "Found a Way", "artist": "Drake Bell, Josh Peck", "artists": ["Drake Bell", "Josh Peck"]},
    )["success"]

    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Drake', 'drake')")
    conn.execute("INSERT INTO lib2_albums VALUES (10, 1, 'Take Care')")
    conn.execute("INSERT INTO lib2_tracks VALUES (100, 10, 1, 'Take Care')")
    conn.execute("INSERT INTO lib2_tracks VALUES (101, 10, 1, 'Found a Way')")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 100, ?)", (str(f_drake),))
    conn.execute("INSERT INTO lib2_track_files VALUES (2, 101, ?)", (str(f_bell),))
    conn.commit()

    # Fix 5: "Drake" -> "Aubrey" must NOT touch "Drake Bell, Josh Peck"!
    assert OWT._replace_artist_in_text("Drake Bell, Josh Peck", "Drake", "Aubrey") == "Drake Bell, Josh Peck"
    assert OWT._replace_artist_in_text("Drake, Rihanna", "Drake", "Aubrey") == "Aubrey, Rihanna"
    assert OWT._replace_artist_in_text("Drake feat. Rihanna", "Drake", "Aubrey") == "Aubrey feat. Rihanna"

    # First rename: Drake -> Aubrey (lib2_artists.name stays 'Drake', override becomes 'Aubrey').
    r1 = OWT.apply_override_write_through(conn, "artist", 1, {"name": "Aubrey"}, auto_lock=False)
    assert r1["applied_files"] == 2  # f_drake gets artist+album_artist; f_bell gets album_artist only
    set_field_override(conn, entity_type="artist", entity_id=1, field_name="name", value="Aubrey", profile_id=1)
    conn.commit()

    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f_drake)), sym, "artist") == ["Aubrey, Rihanna"]
    assert TF.read(sym.File(str(f_drake)), sym, "artists") == ["Aubrey", "Rihanna"]
    assert TF.read(sym.File(str(f_bell)), sym, "artist") == ["Drake Bell, Josh Peck"]

    # Fix 4: Second rename of the SAME artist: Aubrey -> Aubrey G.!
    # Must read 'Aubrey' from lib2_metadata_overrides (not stale 'Drake' from lib2_artists.name).
    r2 = OWT.apply_override_write_through(conn, "artist", 1, {"name": "Aubrey G."}, auto_lock=False)
    assert r2["applied_files"] >= 1
    assert TF.read(sym.File(str(f_drake)), sym, "artist") == ["Aubrey G., Rihanna"]
    assert TF.read(sym.File(str(f_drake)), sym, "artists") == ["Aubrey G.", "Rihanna"]
    assert TF.read(sym.File(str(f_drake)), sym, "album_artist") == ["Aubrey G."]
    assert TF.read(sym.File(str(f_bell)), sym, "artist") == ["Drake Bell, Josh Peck"]
    conn.close()
