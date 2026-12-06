"""a multi-disc album whose template keeps every disc in one folder reuses it.

#1009 skips the existing-album-folder reuse (#829) for multi-disc albums,
because their discs normally live in separate folders. A template that puts the
disc in the FILE NAME ("$album - $cdnum - $track - $title") keeps every disc
in one folder, so skipping reuse there split the album instead: a missing
track whose release carried another $year (a 2012 remaster of a 1995 album)
got a second "(2012)" album folder next to the "(1995)" one.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import core.imports.paths as import_paths
from core.imports.paths import (
    build_final_path_for_track,
    looks_like_disc_folder,
    template_keeps_discs_in_one_folder,
)

ONE_FOLDER = "$albumartist/$albumartist - ($year) $album/$album - $cdnum - $track - $title"
DISC_FOLDER = "$albumartist/$albumartist - ($year) $album/Disc $disc/$track - $title"
AUTO_DISC_FOLDER = "$albumartist/$albumartist - ($year) $album/$track - $title"


class _Config:
    def __init__(self, values):
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)

    def get_active_media_server(self):
        return "primary"


class _FakeDb:
    def __init__(self, files):
        self._files = files

    def get_album_by_spotify_album_id(self, sid):
        return None

    def check_album_exists_with_editions(self, title, artist, **kw):
        return SimpleNamespace(id=1, title="Album"), 0.95

    def get_tracks_by_album(self, album_id):
        return [SimpleNamespace(file_path=f) for f in self._files]


def _setup(monkeypatch, tmp_path, template):
    config = _Config({
        "soulseek.transfer_path": str(tmp_path),
        "file_organization.enabled": True,
        "file_organization.templates": {
            "album_path": template, "single_path": template, "compilation_path": template,
        },
        "file_organization.collab_artist_mode": "first",
    })
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: config)
    monkeypatch.setattr(import_paths, "_get_album_tracks_for_source", lambda *a: None)
    folder = tmp_path / "Artist" / "Artist - (1995) Album"
    folder.mkdir(parents=True)
    files = []
    for name in ("Album - CD01 - 01 - First.flac", "Album - CD02 - 01 - Second.flac"):
        (folder / name).write_text("x")
        files.append(str(folder / name))
    import database.music_database as music_database
    monkeypatch.setattr(music_database, "get_database", lambda: _FakeDb(files))
    return folder


def _path(tmp_path):
    context = {
        "artist": {"name": "Artist"},
        "album": {"name": "Album", "id": "a1", "release_date": "2012-05-01",
                  "total_tracks": 20, "total_discs": 2, "total_discs_declared": True,
                  "album_type": "album", "artists": [{"name": "Artist"}]},
        "track_info": {"name": "Missing", "id": "t5", "track_number": 5,
                       "disc_number": 2, "artists": [{"name": "Artist"}]},
        "original_search_result": {"title": "Missing", "clean_title": "Missing",
                                   "clean_album": "Album", "artist": "Artist"},
        "source": "deezer", "is_album_download": True,
    }
    path, _ = build_final_path_for_track(
        context, {"name": "Artist"},
        {"is_album": True, "album_name": "Album", "track_number": 5,
         "disc_number": 2, "album_type": "album"},
        ".flac", create_dirs=False)
    return os.path.relpath(path, tmp_path).split(os.sep)


def test_one_folder_template_detection():
    assert template_keeps_discs_in_one_folder(ONE_FOLDER)
    assert template_keeps_discs_in_one_folder("$album/${cdnum}$track - $title")
    assert not template_keeps_discs_in_one_folder(DISC_FOLDER)
    assert not template_keeps_discs_in_one_folder(AUTO_DISC_FOLDER)
    assert not template_keeps_discs_in_one_folder("$album/CD$disc/$disc-$track - $title")
    assert not template_keeps_discs_in_one_folder("")


def test_a_missing_track_joins_the_albums_one_folder(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, ONE_FOLDER)
    assert _path(tmp_path) == ["Artist", "Artist - (1995) Album", "Album - CD02 - 05 - Missing.flac"]


def test_disc_folder_templates_keep_the_1009_skip(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, DISC_FOLDER)
    assert _path(tmp_path)[:3] == ["Artist", "Artist - (2012) Album", "Disc 02"]


def test_auto_disc_folder_templates_keep_the_1009_skip(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, AUTO_DISC_FOLDER)
    assert _path(tmp_path)[:3] == ["Artist", "Artist - (2012) Album", "Disc 2"]


def test_disc_folder_names():
    assert looks_like_disc_folder("/music/Artist/Album/Disc 1")
    assert looks_like_disc_folder("/music/Artist/Album/CD02")
    assert looks_like_disc_folder("/music/Artist/Album/disk-3")
    assert looks_like_disc_folder("/music/Artist/Album/Side 1", disc_label="Side")
    assert not looks_like_disc_folder("/music/Artist/Artist - (1995) Album")
    assert not looks_like_disc_folder("/music/Artist/Album 2")
    assert not looks_like_disc_folder("/music/Artist/1999")


def test_an_album_started_in_disc_folders_never_files_disc_2_in_disc_1(monkeypatch, tmp_path):
    """the album was started under an old per-disc layout, so its one folder
    on disk is "Disc 1". the template now keeps discs in one folder, and a
    disc 2 track used to be reused straight into "Disc 1"."""
    _setup(monkeypatch, tmp_path, ONE_FOLDER)
    disc_one = tmp_path / "Artist" / "Artist - (1995) Album" / "Disc 1"
    disc_one.mkdir()
    files = []
    for name in ("01 - First.flac", "02 - Second.flac"):
        (disc_one / name).write_text("x")
        files.append(str(disc_one / name))
    import database.music_database as music_database
    monkeypatch.setattr(music_database, "get_database", lambda: _FakeDb(files))
    assert _path(tmp_path) == ["Artist", "Artist - (2012) Album", "Album - CD02 - 05 - Missing.flac"]
