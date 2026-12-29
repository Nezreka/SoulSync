""""Use a file I have" in place of a copy the track has, through the real
import: the old file is put away like an upgrade's, the new one is the track's."""

from __future__ import annotations

import os
import shutil
import types

import pytest

from core import library_scope
from core.library2 import use_my_file as umf
from tests.imports.test_approve_over_copy_3040 import _in_library, home, lib  # noqa: F401
from tests.library2.test_two_libraries_upgrade import _tone

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture
def replace(home, monkeypatch):  # noqa: F811
    """link a file to "One" for real. returns what link said and what was retired"""
    import core.imports.pipeline as pipeline
    from core.library.missing_track_import import MissingTrackImportDeps, import_file_into_album_slot
    from tests.imports.test_import_pipeline import _wire_post_process_common

    settings = {"soulseek.download_path": str(home.tmp / "downloads"),
                "soulseek.transfer_path": home.lib.shared}
    config = types.SimpleNamespace(get=lambda key, default=None: settings.get(key, default),
                                   get_active_media_server=lambda: "soulsync")
    retired = []
    monkeypatch.setattr("database.music_database.get_database", lambda: home.db)

    def retire(path, reason, _context):
        retired.append((path, reason))
        os.remove(path)

    def move(src, dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)

    def run(source, target_name, integrity=None, **how):
        target = os.path.join(home.lib.shared, "A", "B", target_name)
        _wire_post_process_common(monkeypatch, home.tmp, target, track_number=1, is_album_download=False)
        if integrity is not None:
            monkeypatch.setattr(pipeline, "check_audio_integrity", lambda *_a, **_k: integrity)
        monkeypatch.setattr(pipeline.time, "sleep", lambda _s: None)
        monkeypatch.setattr(pipeline, "safe_move_file", move)
        monkeypatch.setattr(pipeline, "_retire_replaced_library_file", retire)
        runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                        web_scan_manager=None, repair_worker=None)
        deps = MissingTrackImportDeps(
            database=home.db, config_manager=config,
            post_process_fn=lambda key, context, path: pipeline.post_process_matched_download(
                key, context, path, runtime),
            resolve_library_file_path_fn=lambda path: path, docker_resolve_path_fn=lambda path: path,
            sync_tracks_to_server_fn=lambda *_a, **_k: None, service_id_columns={})

        def bring_in(album_id, path, expected, *, target_track_id=None, context_extra=None):
            return import_file_into_album_slot(album_id, path, expected, deps,
                                               target_track_id=target_track_id, context_extra=context_extra)
        with library_scope.library_scope("shared"):
            run.window = umf.check(home.db, home.track, path=source, config_manager=config, replace=True,
                                   verifier=types.SimpleNamespace(
                                       quick_check_available=lambda: (False, "AcoustID is off")))
            said = umf.link(home.db, home.track, path=source, config_manager=config, import_fn=bring_in,
                            verifier=types.SimpleNamespace(
                                quick_check_available=lambda: (False, "AcoustID is off")), **how)
        return said, target, retired
    umf.reset_for_tests()
    return run


def _rows(home):  # noqa: F811
    """the files the track has now"""
    with home.db._get_connection() as conn:
        return {row["path"]: dict(row) for row in conn.execute(
            "SELECT * FROM lib2_track_files WHERE track_id=? AND COALESCE(file_state,'active')='active'",
            (home.track,))}


@pytest.mark.parametrize("had, brings, args, better", [
    ("01 - One.m4a", "01 - One.flac", (), True),
    ("01 - One.flac", "01 - One.mp3", ("-b:a", "128k", "-t", "2"), False),  # a lesser one, since they asked
    ("01 - One.flac", "01 - One.flac", ("-ar", "96000"), None),             # one with the same name
])
def test_the_new_file_takes_the_old_ones_place(home, replace, had, brings, args, better):  # noqa: F811
    old = _in_library(home, had)
    mine = str(home.tmp / "downloads" / "mine" / brings)
    _tone(mine, *args)
    size = os.path.getsize(mine)
    said, target, retired = replace(mine, brings, replace=True, keep_original=True)
    has = replace.window["replaces"]
    assert has["name"] == had and has["format"] in {"FLAC", "AAC", "M4A"}
    assert better is None or has["better"] is better
    assert said["replaced"] is True and os.path.exists(target)
    assert [path for path, _why in retired] == [old]
    (path, row), = _rows(home).items()
    assert path == target and row["is_primary"] == 1
    # what's in the file, not what was known about the old one
    assert row["sample_rate"] == (96000 if "96000" in args else 44100)
    assert row["format"] == brings.rsplit(".", 1)[1] and row["size"] == os.path.getsize(target)
    assert os.path.exists(mine) and os.path.getsize(mine) == size


def test_a_file_the_import_refuses_leaves_the_old_one_alone(home, replace, monkeypatch):  # noqa: F811
    old = _in_library(home)
    broken = home.tmp / "downloads" / "broken.flac"
    broken.write_bytes(b"not music at all" * 40)
    import core.imports.pipeline as pipeline
    from core.imports.file_integrity import IntegrityResult
    monkeypatch.setattr(pipeline, "move_to_quarantine", lambda path, *_a, **_k: path)
    with pytest.raises(umf.UseFileError):
        replace(str(broken), "01 - One.flac", replace=True,
                integrity=IntegrityResult(ok=False, reason="not a song"))
    assert os.path.exists(old) and list(_rows(home)) == [old] and broken.exists()
