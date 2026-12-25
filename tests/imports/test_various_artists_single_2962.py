"""#2962: a single by various artists got a "Various Artists" artist folder,
next to the compilations folder an album by them goes to."""

import os

import pytest

import core.imports.paths as import_paths
from core.library_reorganize import _build_post_process_context
from tests.credit_knowledge_fakes import knowledge
from tests.imports.test_release_album_artist_2133_2135 import _Config


def _folder(monkeypatch, tmp_path, album_type, artist="Various Artists", **templates):
    config = _Config({"soulseek.transfer_path": str(tmp_path), "file_organization.enabled": True,
                      "file_organization.templates": {
                          "album_path": "$albumartist/$albumartist - $album/$track - $title",
                          "compilation_path": "Compilations/$album ($albumtype)/$track - $title", **templates},
                      "file_organization.collab_artist_mode": "first"})
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: config)
    monkeypatch.setattr(import_paths, "_get_album_tracks_for_source", lambda *a: None)
    monkeypatch.setattr(import_paths, "credit_knowledge", knowledge(is_artist=lambda n: False, is_act=lambda n: False))
    context = _build_post_process_context(
        {"id": "", "name": "Changer", "release_date": "2025-02-25", "album_type": album_type,
         "total_tracks": 5 if album_type == "ep" else 3},
        {"name": "Changer", "track_number": 1, "disc_number": 1, "artists": [{"name": "Someone"}]},
        artist, "Changer", 1, record_type=album_type)
    context["_no_album_folder_reuse"] = True
    path, _ = import_paths.build_final_path_for_track(
        context, context["spotify_artist"],
        {"is_album": True, "album_name": "Changer", "track_number": 1, "disc_number": 1, "album_type": album_type},
        ".opus", create_dirs=False)
    return os.path.relpath(path, tmp_path).replace(os.sep, "/").split("/")[:2]


@pytest.mark.parametrize("album_type, shown", [("album", "Compilation"), ("single", "Single"), ("ep", "EP"),
                                               ("compilation", "Compilation")])
def test_every_release_by_various_artists_is_filed_together(monkeypatch, tmp_path, album_type, shown):
    assert _folder(monkeypatch, tmp_path, album_type) == ["Compilations", f"Changer ({shown})"]


def test_a_single_by_one_artist_is_not(monkeypatch, tmp_path):
    assert _folder(monkeypatch, tmp_path, "single", artist="Somebody")[0] != "Compilations"
