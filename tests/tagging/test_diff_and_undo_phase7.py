"""Phase 7 tests: side-by-side per-file diff (every field + cover art + lock status),
selective apply, and one-click batch undo (tags + cover art restore/clear)."""
from __future__ import annotations

import io
import sqlite3

import mutagen
import pytest
from PIL import Image

from core import tag_writer as TW
from core.metadata import field_locks as FL
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import PNG_1PX, make_audio


def _jpeg_cover(color) -> bytes:
    img = Image.new("RGB", (64, 64), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


@pytest.fixture()
def history_db(tmp_path, monkeypatch):
    db_path = tmp_path / "history.db"
    conn = sqlite3.connect(str(db_path))
    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))
    yield conn
    conn.close()
    FL.invalidate()


def test_preview_side_by_side_respects_locks_and_does_not_modify_file(tmp_path, history_db):
    path = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(path), {"title": "Old Title", "label": "Warp", "mood": "Calm"})["success"]
    FL.lock_field(history_db, str(path), "label")
    history_db.commit()

    before_bytes = path.read_bytes()
    preview = TH.preview_file_tag_changes(
        str(path),
        {"title": "New Title", "label": "Other Label", "catalognumber": "WARP-99"},
        clear=("mood",),
        cover_data=(PNG_1PX, "image/png"),
        conn=history_db,
    )
    assert path.read_bytes() == before_bytes
    assert preview["available"] is True

    by_field = {c["field"]: c for c in preview["changes"]}
    assert by_field["title"]["changed"] is True
    assert by_field["title"]["before"] == ["Old Title"]
    assert by_field["title"]["after"] == ["New Title"]
    assert by_field["label"]["locked"] is True
    assert by_field["label"]["changed"] is False
    assert by_field["catalognumber"]["action"] == "add"
    assert by_field["mood"]["action"] == "clear"
    assert preview["cover_change"]["changed"] is True
    assert preview["cover_change"]["action"] == "add"


def test_selective_apply_writes_only_chosen_fields(tmp_path, history_db):
    path = make_audio(tmp_path, "mp3")
    assert TW.write_tag_fields(str(path), {"title": "Orig", "label": "OldLbl", "composer": "OldComp"})["success"]

    res = TH.apply_batch_tag_changes(
        history_db,
        [{"file_path": str(path), "track_id": 10, "fields": {"label": "NewLbl", "composer": "NewComp", "mood": "Bright"}}],
        label="Selective pass",
        selected_fields={"label"},
    )
    history_db.commit()
    assert res["success"] is True
    assert res["applied_files"] == 1
    assert res["changed_fields"] == 1

    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    assert TF.read(audio, symbols, "label") == ["NewLbl"]
    assert TF.read(audio, symbols, "composer") == ["OldComp"]
    assert TF.read(audio, symbols, "mood") == []


@pytest.mark.parametrize("container", ["mp3", "flac", "m4a"])
def test_batch_apply_and_one_click_undo_restores_tags_and_covers(tmp_path, history_db, container):
    # File 1: has existing cover + tags; we replace cover, replace label, add catalognumber.
    f1 = make_audio(tmp_path / "f1", container) if (tmp_path / "f1").mkdir() or True else None
    old_cover = _jpeg_cover((200, 30, 30))
    new_cover = _jpeg_cover((30, 80, 220))
    assert TW.write_tag_fields(
        str(f1),
        {"title": "Song 1", "label": "Original Label", "producer": "Original Prod"},
        cover_data=(old_cover, "image/jpeg"),
    )["success"]

    # File 2: no cover initially; we add a cover + synced_lyrics.
    (tmp_path / "f2").mkdir()
    f2 = make_audio(tmp_path / "f2", container)
    assert TW.write_tag_fields(str(f2), {"title": "Song 2"})["success"]

    res = TH.apply_batch_tag_changes(
        history_db,
        [
            {
                "file_path": str(f1),
                "track_id": 1,
                "fields": {"label": "New Label", "producer": "New Prod", "catalognumber": "CAT-77"},
                "cover_data": (new_cover, "image/jpeg"),
            },
            {
                "file_path": str(f2),
                "track_id": 2,
                "fields": {"explicit": "1", "synced_lyrics": "[00:01.00]Hello"},
                "cover_data": (new_cover, "image/jpeg"),
            },
        ],
        label="Make it perfect batch",
    )
    history_db.commit()
    assert res["success"] is True
    assert res["applied_files"] == 2
    batch_id = res["batch_id"]
    assert batch_id is not None

    symbols = get_mutagen_symbols()
    assert TF.read(mutagen.File(str(f1)), symbols, "label") == ["New Label"]
    assert TF.read(mutagen.File(str(f1)), symbols, "catalognumber") == ["CAT-77"]
    assert TH._extract_cover_bytes(str(f1))[0] == new_cover
    assert TH._extract_cover_bytes(str(f2))[0] == new_cover

    batches = TH.list_tag_batches(history_db)
    assert len(batches) == 1 and batches[0]["batch_id"] == batch_id and batches[0]["undone_at"] is None

    # One-click undo restores EVERY tag and cover on both files!
    undone = TH.undo_tag_batch(history_db, batch_id)
    history_db.commit()
    assert undone["success"] is True
    assert undone["restored_files"] == 2

    a1 = mutagen.File(str(f1))
    assert TF.read(a1, symbols, "label") == ["Original Label"]
    assert TF.read(a1, symbols, "producer") == ["Original Prod"]
    assert TF.read(a1, symbols, "catalognumber") == []
    assert TH._extract_cover_bytes(str(f1))[0] == old_cover

    a2 = mutagen.File(str(f2))
    assert TF.read(a2, symbols, "explicit") == []
    assert TF.read(a2, symbols, "synced_lyrics") == []
    assert TH._extract_cover_bytes(str(f2))[0] is None

    # Second undo is a safe idempotent no-op.
    again = TH.undo_tag_batch(history_db, batch_id)
    assert again["success"] is True
    assert again.get("already_undone") is True


def test_build_tag_diff_includes_phase3_and_phase4_fields():
    diff = TW.build_tag_diff(
        {"title": "Song", "label": "Old", "producer": "OldP"},
        {"title": "Song", "label": "Warp", "producer": "Nigel Godrich", "catalognumber": "WARP-1", "explicit": "1"},
    )
    by_key = {d["file_key"]: d for d in diff}
    assert by_key["label"]["changed"] is True
    assert by_key["producer"]["changed"] is True
    assert by_key["catalognumber"]["changed"] is True
    assert by_key["explicit"]["changed"] is True


def test_phase7_tag_history_http_routes_end_to_end(tmp_path):
    """End-to-end Flask API test for preview, selective apply, list batches, and one-click undo."""
    from flask import Flask
    from api.library_v2 import register_library_v2_routes

    db_path = tmp_path / "tag_history_api.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_track_files (
            id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
            file_state TEXT DEFAULT 'active', is_primary INTEGER DEFAULT 1,
            library_key TEXT DEFAULT 'shared', profile_rank INTEGER DEFAULT 0,
            format TEXT DEFAULT 'flac', bitrate INTEGER DEFAULT 1000,
            bit_depth INTEGER DEFAULT 16, sample_rate INTEGER DEFAULT 44100,
            size_bytes INTEGER DEFAULT 1000, owner_profile_id INTEGER
        );
        """
    )
    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"title": "Before Title", "label": "Before Label"})["success"]
    conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (1, 55, ?)", (str(f),))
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

    # 1. Preview by track_id without touching disk.
    r_prev = client.post(
        "/api/library/v2/tag-history/preview",
        json={"files": [{"track_id": 55, "fields": {"title": "After Title", "label": "After Label"}}]},
    )
    assert r_prev.status_code == 200
    prev_body = r_prev.get_json()
    assert prev_body["success"] is True
    assert len(prev_body["previews"]) == 1
    assert prev_body["previews"][0]["available"] is True

    # 2. Selective apply (only 'title', leaving 'label' untouched).
    r_apply = client.post(
        "/api/library/v2/tag-history/apply",
        json={
            "label": "API test batch",
            "selected_fields": ["title"],
            "files": [{"track_id": 55, "fields": {"title": "After Title", "label": "After Label"}}],
        },
    )
    assert r_apply.status_code == 200
    apply_body = r_apply.get_json()
    assert apply_body["success"] is True
    assert apply_body["applied_files"] == 1
    batch_id = apply_body["batch_id"]
    assert batch_id

    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f)), sym, "title") == ["After Title"]
    assert TF.read(sym.File(str(f)), sym, "label") == ["Before Label"]

    # 3. List batches includes our new batch.
    r_list = client.get("/api/library/v2/tag-history/batches")
    assert r_list.status_code == 200
    batches = r_list.get_json()["batches"]
    assert any(b["batch_id"] == batch_id and b["label"] == "API test batch" for b in batches)

    # 4. One-click undo restores 'Before Title'.
    r_undo = client.post(f"/api/library/v2/tag-history/batches/{batch_id}/undo")
    assert r_undo.status_code == 200
    undo_body = r_undo.get_json()
    assert undo_body["success"] is True
    assert undo_body["restored_files"] == 1
    assert TF.read(sym.File(str(f)), sym, "title") == ["Before Title"]
