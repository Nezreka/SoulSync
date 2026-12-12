"""Regression tests for every finding in scrap/TAGGING_V2_REVIEW.md (Claude's review).

Each test fails without its corresponding fix:
- Bug 2: metadata-overrides PATCH/PUT default write_to_files=False and auto_lock=False.
- Bug 3: artist rename writes `artist` on that artist's tracks and `album_artist` ONLY
  on that artist's albums (never overwrites album_artist on guest/compilation tracks).
- Bug 4: write-through runs as a background job with no DB write txn open across file I/O.
- Bug 5: field locks & undo history resolve by track_id first, survive Reorganize/moves,
  apply to download tagging (`enhance_file_metadata`) before moving to library path,
  and honour `cover_art` lock in `enhance_file_metadata`.
- Secondary: `embed_art_max_size` code default is 0 (existing installs unchanged),
  `write_cover_sidecar_atomic` writes JPEG bytes into `cover.jpg`, and
  `classical.is_classical_track` / `apply_classical_tags` never misclassify pop/darkwave
  or put a composer in `artistsort` when `artist` is someone else.
"""

from __future__ import annotations

import io
import shutil
import sqlite3
from types import SimpleNamespace

from PIL import Image

from core import tag_writer as TW
from core.library2 import override_write_through as OWT
from core.library2.track_files import repoint_file_path
from core.metadata import classical as CL
from core.metadata import cover_art as CA
from core.metadata import enrichment as ENR
from core.metadata import field_locks as FL
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def _make_png(w: int, h: int, color=(40, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def test_bug3_artist_rename_does_not_clobber_compilation_or_guest_album_artist(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
        """
    )
    for d in ("own", "guest_on_comp", "other_on_own_album"):
        (tmp_path / d).mkdir()
    f_own = make_audio(tmp_path / "own", "flac")
    f_guest = make_audio(tmp_path / "guest_on_comp", "flac")
    f_other = make_audio(tmp_path / "other_on_own_album", "flac")

    assert TW.write_tag_fields(str(f_own), {"artist": "Old Name", "album_artist": "Old Name"})["success"]
    assert TW.write_tag_fields(str(f_guest), {"artist": "Old Name", "album_artist": "Various Artists"})["success"]
    assert TW.write_tag_fields(str(f_other), {"artist": "Guest Singer", "album_artist": "Old Name"})["success"]

    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Old Name')")
    conn.execute("INSERT INTO lib2_artists VALUES (2, 'Various Artists')")
    conn.execute("INSERT INTO lib2_artists VALUES (3, 'Guest Singer')")
    conn.execute("INSERT INTO lib2_albums VALUES (10, 1, 'Own Album')")
    conn.execute("INSERT INTO lib2_albums VALUES (20, 2, 'Now 99 Compilation')")
    # Track 100: artist=1 on album=10 (artist=1) -> BOTH artist and album_artist update.
    conn.execute("INSERT INTO lib2_tracks VALUES (100, 10, 1, 'Solo Track')")
    # Track 101: artist=1 on compilation album=20 (artist=2) -> ONLY artist updates!
    conn.execute("INSERT INTO lib2_tracks VALUES (101, 20, 1, 'Guest Track')")
    # Track 102: artist=3 on album=10 (artist=1) -> ONLY album_artist updates!
    conn.execute("INSERT INTO lib2_tracks VALUES (102, 10, 3, 'Collab Track')")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 100, ?)", (str(f_own),))
    conn.execute("INSERT INTO lib2_track_files VALUES (2, 101, ?)", (str(f_guest),))
    conn.execute("INSERT INTO lib2_track_files VALUES (3, 102, ?)", (str(f_other),))
    conn.commit()

    res = OWT.apply_override_write_through(conn, "artist", 1, {"name": "New Name"}, auto_lock=False)
    assert res["applied_files"] == 3

    sym = get_mutagen_symbols()
    # Own track: both updated.
    a_own = sym.File(str(f_own))
    assert TF.read(a_own, sym, "artist") == ["New Name"]
    assert TF.read(a_own, sym, "album_artist") == ["New Name"]
    # Guest track on compilation: artist updated, album_artist STILL Various Artists!
    a_guest = sym.File(str(f_guest))
    assert TF.read(a_guest, sym, "artist") == ["New Name"]
    assert TF.read(a_guest, sym, "album_artist") == ["Various Artists"]
    # Other artist's track on artist 1's album: album_artist updated, artist STILL Guest Singer!
    a_other = sym.File(str(f_other))
    assert TF.read(a_other, sym, "artist") == ["Guest Singer"]
    assert TF.read(a_other, sym, "album_artist") == ["New Name"]
    conn.close()


def test_bug4_write_through_runs_in_background_job_outside_request_txn(tmp_path):
    db_path = tmp_path / "test_wt.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
        """
    )
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"title": "Before"})["success"]
    conn.execute("INSERT INTO lib2_artists VALUES (1, 'A')")
    conn.execute("INSERT INTO lib2_albums VALUES (1, 1, 'Alb')")
    conn.execute("INSERT INTO lib2_tracks VALUES (42, 1, 1, 'Before')")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 42, ?)", (str(f),))
    conn.commit()
    conn.close()

    job = OWT.start_override_write_through_job(
        lambda: sqlite3.connect(str(db_path)),
        "track",
        42,
        {"title": "After"},
        auto_lock=False,
    )
    job["thread"].join(timeout=10.0)
    status = OWT.get_write_through_job(job["job_id"])
    assert status is not None
    assert status["status"] == "completed"
    assert status["result"]["applied_files"] == 1
    assert status["result"]["batch_id"]
    assert status["result"]["locked_fields"] == []

    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f)), sym, "title") == ["After"]


def test_bug5_locks_and_undo_survive_reorganize_move_and_download_staging(tmp_path, monkeypatch):
    db_path = tmp_path / "locks_move.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_track_files (
            id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
            file_state TEXT DEFAULT 'active', updated_at TIMESTAMP
        );
        """
    )
    orig_dir = tmp_path / "old_dir"
    new_dir = tmp_path / "reorganized_dir"
    staging_dir = tmp_path / "downloads_staging"
    for d in (orig_dir, new_dir, staging_dir):
        d.mkdir()

    orig_file = make_audio(orig_dir, "flac")
    assert TW.write_tag_fields(str(orig_file), {"title": "Orig", "label": "Hand Locked"})["success"]
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (1, 77, ?)", (str(orig_file),))

    # Record a Phase 7 batch edit on orig_file (with track_id=77) AND lock 'label' on track_id=77.
    apply_res = TH.apply_batch_tag_changes(
        conn,
        [{"track_id": 77, "file_path": str(orig_file), "fields": {"title": "Edited Title"}}],
        label="Edit before reorganize",
    )
    assert apply_res["batch_id"]
    FL.lock_field(conn, str(orig_file), "label", track_id=77, reason="manual")
    conn.commit()

    # Reorganize moves the file to a brand-new folder and filename!
    moved_file = new_dir / "01 - Track (Moved).flac"
    shutil.move(str(orig_file), str(moved_file))
    assert repoint_file_path(conn, str(orig_file), str(moved_file), track_id=77) == 1
    conn.commit()

    # 1. Lock lookup by track_id OR new path finds 'label' locked.
    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))
    assert FL.is_field_locked(str(moved_file), "label") is True
    # Even a download sitting in a totally different staging path honors the lock via track_id=77!
    staged_file = make_audio(staging_dir, "flac")
    assert TW.write_tag_fields(str(staged_file), {"label": "Staged Locked"}, force_locked=True)["success"]
    assert FL.is_field_locked(str(staged_file), "label", track_id=77) is True
    TW.write_tag_fields(str(staged_file), {"label": "Overwritten", "mood": "Warm"}, track_id=77)
    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(staged_file)), sym, "label") == ["Staged Locked"]
    assert TF.read(sym.File(str(staged_file)), sym, "mood") == ["Warm"]

    # 2. Re-tag on the moved file preserves locked 'label'.
    TW.write_tags_to_file(
        str(moved_file),
        {"track_id": 77, "title": "Retagged", "label": "Wrong Label"},
        embed_cover=False,
    )
    assert TF.read(sym.File(str(moved_file)), sym, "label") == ["Hand Locked"]

    # 3. Undo of the batch created BEFORE Reorganize still finds and restores moved_file!
    undo = TH.undo_tag_batch(conn, apply_res["batch_id"])
    assert undo["success"] is True
    assert undo["restored_files"] == 1
    assert TF.read(sym.File(str(moved_file)), sym, "title") == ["Orig"]
    conn.close()


def test_bug5_enrichment_honours_cover_art_lock_by_track_id(tmp_path, monkeypatch):
    db_path = tmp_path / "enr_cover_lock.db"
    conn = sqlite3.connect(str(db_path))
    staged = make_audio(tmp_path, "flac")
    original_cover = _make_png(600, 600, color=(200, 20, 20))
    assert TW.write_tag_fields(
        str(staged), {"title": "Song"}, cover_data=(original_cover, "image/png"), force_locked=True
    )["success"]

    # Lock cover_art on track_id=99 at its library path (different from staged path).
    FL.lock_field(conn, str(tmp_path / "library" / "song.flac"), "cover_art", track_id=99)
    conn.commit()
    conn.close()

    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))
    embed_called = {"n": 0}
    monkeypatch.setattr(
        ENR, "embed_album_art_metadata",
        lambda *a, **k: (embed_called.__setitem__("n", embed_called["n"] + 1) or True),
    )
    monkeypatch.setattr(
        ENR, "extract_source_metadata",
        lambda *a, **k: {"title": "Song", "artist": "Artist", "album": "Album", "album_artist": "Artist"},
    )
    monkeypatch.setattr(ENR, "embed_source_ids", lambda *a, **k: None)

    ok = ENR.enhance_file_metadata(
        str(staged),
        context={"track_id": 99},
        artist={"name": "Artist"},
        album_info={"album_name": "Album"},
    )
    assert ok is True
    # Cover art lock prevented embed_album_art_metadata from replacing the cover!
    assert embed_called["n"] == 0
    sym = get_mutagen_symbols()
    audio = sym.File(str(staged))
    assert len(audio.pictures) == 1
    assert audio.pictures[0].data == original_cover


def test_embed_art_max_size_existing_install_default_is_zero_and_cover_jpg_is_jpeg(tmp_path, monkeypatch):
    # Existing install whose config lacks embed_art_max_size keeps original size (no silent shrink).
    monkeypatch.setattr(
        "core.metadata.common.get_config_manager",
        lambda: SimpleNamespace(get=lambda key, default=None: default),
    )
    f = make_audio(tmp_path, "flac")
    big_png = _make_png(1800, 1800)
    assert TW.write_tag_fields(str(f), {"title": "Big"}, cover_data=(big_png, "image/png"))["success"]
    sym = get_mutagen_symbols()
    pic = sym.File(str(f)).pictures[0]
    assert pic.width == 1800 and pic.height == 1800

    # write_cover_sidecar_atomic transcodes PNG bytes to real JPEG when saving cover.jpg.
    out_path = CA.write_cover_sidecar_atomic(str(tmp_path), big_png, "cover.jpg")
    written_bytes = open(out_path, "rb").read()
    assert CA.sniff_image_mime(written_bytes) == CA.JPEG


def test_classical_detection_and_sort_safety():
    # Pop song with MB work + composer MUST NOT be treated as classical!
    pop_with_work = {
        "genre": "Pop",
        "artist": "Rihanna",
        "album_artist": "Rihanna",
        "work": "Umbrella",
        "composer": ["The-Dream", "Christopher Stewart"],
    }
    assert CL.is_classical_track(pop_with_work) is False
    out_pop = CL.apply_classical_tags(pop_with_work, composer_first_sort=True)
    assert "artistsort" not in out_pop
    assert "albumartistsort" not in out_pop

    # Darkwave/metal/electronic genres previously in CLASSICAL_GENRES must NOT trigger classical.
    for non_classical in ("Romantic", "Minimalism", "Neoclassical"):
        assert CL.is_classical_track({"genre": non_classical}) is False

    # True classical track performed by an orchestra: NEVER put Beethoven in artistsort
    # when artist is "Wiener Philharmoniker" (breaks Plex/Navidrome grouping)!
    symphony = {
        "genre": "Classical",
        "artist": "Wiener Philharmoniker",
        "album_artist": "Wiener Philharmoniker",
        "work": "Symphony No. 5",
        "composer": ["Ludwig van Beethoven"],
        "composer_sort": ["Beethoven, Ludwig van"],
    }
    assert CL.is_classical_track(symphony) is True
    out_sym = CL.apply_classical_tags(symphony, composer_first_sort=True)
    assert out_sym["grouping"] == "Symphony No. 5"
    assert "artistsort" not in out_sym
    assert "albumartistsort" not in out_sym

    # Only when composer_as_album_artist=True does album_artist + albumartistsort become composer.
    out_comp = CL.apply_classical_tags(
        symphony, composer_first_sort=True, composer_as_album_artist=True
    )
    assert out_comp["album_artist"] == "Ludwig van Beethoven"
    assert out_comp["albumartistsort"] == "Beethoven, Ludwig van"
    assert "artistsort" not in out_comp


def test_bug2_metadata_override_routes_default_write_to_files_and_autolock_false(tmp_path):
    """PATCH and PUT /api/library/v2/metadata-overrides/... must NOT rewrite files
    or lock fields when write_to_files / auto_lock are omitted (the current UI's shape)."""
    from flask import Flask
    from api.library_v2 import register_library_v2_routes
    from core.library2.metadata_overrides import ensure_metadata_overrides_schema

    db_path = tmp_path / "override_defaults.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, title TEXT);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
        """
    )
    ensure_metadata_overrides_schema(conn.cursor())
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"title": "Original File Title"})["success"]
    conn.execute("INSERT INTO lib2_artists VALUES (1, 'A')")
    conn.execute("INSERT INTO lib2_albums VALUES (1, 1, 'Alb')")
    conn.execute("INSERT INTO lib2_tracks VALUES (10, 1, 1, 'Original File Title')")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 10, ?)", (str(f),))
    conn.commit()
    conn.close()

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    app = Flask(__name__)
    register_library_v2_routes(
        app, get_database=lambda: _DB(), config_get=lambda k, d=None: d
    )
    client = app.test_client()

    # PATCH without write_to_files / auto_lock -> DB override saved, file untouched, no lock.
    resp = client.patch(
        "/api/library/v2/metadata-overrides/track/10",
        json={"set": {"title": "UI Edited Title"}},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert "write_job" not in body

    # PUT without write_to_files / auto_lock -> DB override saved, file untouched, no lock.
    resp2 = client.put(
        "/api/library/v2/metadata-overrides/track/10/title",
        json={"value": "UI Edited Title 2"},
    )
    assert resp2.status_code == 200
    assert "write_job" not in resp2.get_json()

    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f)), sym, "title") == ["Original File Title"]
    check_conn = sqlite3.connect(str(db_path))
    assert FL.is_field_locked(str(f), "title", conn=check_conn, track_id=10) is False
    check_conn.close()
