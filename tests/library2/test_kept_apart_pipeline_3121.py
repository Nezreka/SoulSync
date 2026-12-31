"""a song for a playlist kept out of the library, through the real import: the
download is filed apart with nothing in the library, and saving it later runs
the same import with the kept file (core/playlists/apart.py)"""

from __future__ import annotations

import os
import types

import pytest

import core.imports.pipeline as import_pipeline
import core.runtime_state as runtime_state
from core.playlists import apart
from database.music_database import MusicDatabase
from tests.library2.test_manual_grab_pipeline import _isolated_runtime_state, _patch_common  # noqa: F401


@pytest.fixture
def run(tmp_path, monkeypatch):
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    for place in ("database.music_database", "core.imports.side_effects"):
        monkeypatch.setattr(f"{place}.get_database", lambda: db)
    monkeypatch.delenv(apart.FOLDER_ENV, raising=False)
    transfer = tmp_path / "Transfer"
    transfer.mkdir()
    _patch_common(monkeypatch, transfer)
    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=lambda *a, **k: None,
                                    web_scan_manager=None, repair_worker=None)

    def go(key, context, path):
        runtime_state.matched_downloads_context[key] = context
        import_pipeline.post_process_matched_download(key, context, path, runtime)
    monkeypatch.setitem(apart._deps, "importer", go)
    yield types.SimpleNamespace(go=go, db=db, transfer=transfer, tmp=tmp_path)
    apart._reset_for_tests()


def _context(marked=True):
    track = {"id": "sp1", "name": "River Lights", "artists": [{"name": "June Reed"}], "duration_ms": 200_000,
             "album": {"id": "al1", "name": "Night Bus", "album_type": "album", "total_tracks": 9}, "track_number": 3,
             "_dl_origin": "playlist", "_playlist_name": "Weekly mix"}
    if marked:
        track[apart.KEY] = True
    return {"search_result": {"username": "u", "filename": "u\\River Lights.flac", "title": "River Lights",
                              "artist": "June Reed", "album": "Night Bus", "is_simple_download": False},
            "track_info": track, "artist": {"name": "June Reed", "id": "ar1"},
            "album": {"name": "Night Bus", "id": "al1", "release_date": "2020-01-01", "total_tracks": 9},
            "original_search_result": {"title": "River Lights", "artist": "June Reed", "album": "Night Bus",
                                       "clean_title": "River Lights", "clean_artist": "June Reed",
                                       "clean_album": "Night Bus", "track_number": 3},
            "is_album_download": True, "has_clean_spotify_data": True, "profile_id": 1, "source": "spotify"}


def _songs(run):
    with run.db._get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE title = 'River Lights'").fetchone()[0]


def _files(folder):
    return sorted(f for _d, _s, files in os.walk(folder) for f in files)


def test_the_real_import_files_it_apart_and_saves_it_later(run, monkeypatch):
    told = []
    monkeypatch.setattr(import_pipeline, "record_library_history_download", lambda *a, **k: told.append("history"))
    monkeypatch.setattr(import_pipeline, "emit_track_downloaded", lambda *a, **k: told.append("event"))
    file = run.tmp / "in.flac"
    file.write_bytes(b"audio-bytes")
    context = _context()
    run.go("k1", context, str(file))
    assert context["_final_path"] == str(run.tmp / "_flows" / "1" / "June Reed - River Lights.flac")
    assert context["_pipeline_import_succeeded"] and context["_simple_download_completed"]
    assert _files(run.transfer) == [] and _songs(run) == 0 and told == []
    assert "k1" not in runtime_state.matched_downloads_context

    kept = apart.offer(run.db, 1, {"title": "River Lights", "artist": "June Reed"})
    assert apart.import_one(run.db, kept["apart"])
    assert [f for f in _files(run.transfer) if f.endswith(".flac")] and _songs(run) == 1
    assert "history" in told
    assert apart.offer(run.db, 1, {"title": "River Lights", "artist": "June Reed"}) is None


def test_any_other_download_goes_where_it_always_did(run):
    file = run.tmp / "in.flac"
    file.write_bytes(b"audio-bytes")
    run.go("k2", _context(marked=False), str(file))
    assert not (run.tmp / "_flows").exists() and _files(run.transfer)
