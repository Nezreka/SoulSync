"""#3001: $date names a folder by the whole release date, as Picard does.

sources know different amounts of it, so it's the date as far as it is real,
and a value that is no date at all (#745) leaves nothing behind.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

import core.imports.paths as import_paths
from core.imports.path_preview import SCENARIOS, preview_paths

ALBUM = "$albumartist/($date) $album/$track - $title"


@pytest.mark.parametrize("said,want", [
    ("2019-05-17", "2019-05-17"),
    ("2019-05-17T07:00:00Z", "2019-05-17"),  # itunes
    ("2019-05-17 00:00:00", "2019-05-17"),
    ("2019-05", "2019-05"),
    ("2019", "2019"),  # discogs
    (2019, "2019"),
    ("2019-00-00", "2019"),
    ("2019-05-00", "2019-05"),
    ("2019-13-01", "2019"),
    ("2019-02-30", "2019-02"),
    ("2020-02-29", "2020-02-29"),
    ("2019-02-29", "2019-02"),
    ("20190517", "2019"),
    ("2019-0517", "2019"),
    ("2019-05-171", "2019-05"),
    ("2019/05/17", "2019"),
    ("Mantras (Deluxe)", ""),
    ("0000-00-00", ""),
    ("1800-01-01", ""),
    ("", ""),
    (None, ""),
])
def test_as_much_of_the_date_as_is_real(said, want):
    assert import_paths._extract_date_from_release_date(said) == want
    # never another year than $year's
    assert want[:4] == import_paths._extract_year_from_release_date(said)


def _render(template, **extra):
    ctx = {"albumartist": "Artist", "artist": "Artist", "album": "Album", "title": "Song",
           "track_number": 1, "disc_number": 1, "total_discs": 1, "quality": "", **extra}
    folder, name = import_paths.get_file_path_from_template_raw(template, ctx)
    return folder.replace(os.sep, "/") + "/" + name


@pytest.mark.parametrize("template", [ALBUM, ALBUM.replace("$date", "${date}")])
def test_in_a_folder(template):
    assert _render(template, date="2019-05-17", year="2019") == "Artist/(2019-05-17) Album/01 - Song"
    assert _render(template, date="2019-05", year="2019") == "Artist/(2019-05) Album/01 - Song"
    # a caller that only has the year (a playlist file next to the album)
    assert _render(template, year="2019") == "Artist/(2019) Album/01 - Song"
    # nothing known: the empty brackets go, as they do for $year
    assert _render(template) == "Artist/Album/01 - Song"


def test_an_album_called_date_is_left_alone():
    assert _render(ALBUM, album="$date", date="2019-05-17") == "Artist/(2019-05-17) $date/01 - Song"


@pytest.fixture
def importer(monkeypatch, tmp_path):
    values = {
        "soulseek.transfer_path": str(tmp_path / "Transfer"),
        "file_organization.enabled": True,
        "file_organization.templates": {
            "album_path": ALBUM, "single_path": "$albumartist/($date) $title/$title"},
    }
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: SimpleNamespace(
        get=lambda key, default=None: values.get(key, default),
        get_active_media_server=lambda: "plex"))
    monkeypatch.setattr(import_paths, "_get_album_tracks_for_source", lambda *a: None)

    def go(release_date, kind="album", tracks=10):
        album = {"name": "Album One", "id": "a1", "release_date": release_date, "total_tracks": tracks,
                 "total_discs": 1, "album_type": kind, "artists": [{"name": "Artist One"}]}
        track = {"name": "Song One", "id": "t1", "track_number": 1, "disc_number": 1,
                 "artists": [{"name": "Artist One"}]}
        info = {"is_album": kind == "album", "album_name": "Album One", "track_number": 1, "disc_number": 1}
        path, _ = import_paths.build_final_path_for_track(
            {"artist": {"name": "Artist One"}, "album": album, "track_info": track, "source": "deezer",
             "original_search_result": {"title": "Song One", "clean_title": "Song One",
                                        "clean_album": "Album One", "clean_artist": "Artist One",
                                        "artists": [{"name": "Artist One"}]},
             "is_album_download": False},
            {"name": "Artist One"}, info if kind == "album" else None, ".flac")
        return os.path.relpath(path, tmp_path / "Transfer").replace(os.sep, "/")
    return go


def test_an_import_files_by_the_albums_date(importer):
    assert importer("2019-05-17") == "Artist One/(2019-05-17) Album One/01 - Song One.flac"
    assert importer("2019") == "Artist One/(2019) Album One/01 - Song One.flac"
    assert importer("Album One") == "Artist One/Album One/01 - Song One.flac"


def test_a_single_too(importer):
    assert importer("2019-05-17", kind="single", tracks=1).startswith("Artist One/(2019-05-17) ")


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_the_settings_example_shows_a_date_of_that_year(scenario):
    def example(var, key):
        out = preview_paths({"album_path": f"$albumartist/{var}/$title", "compilation_path": f"$album/{var}/$title",
                             "single_path": f"$artist/{var}/$title"}, {}, scenario)["paths"][key]
        return out.split("/")[1]
    for key in ("album_path", "compilation_path", "single_path"):
        date, year = example("$date", key), example("$year", key)
        assert date.startswith(year + "-"), (key, date, year)


def test_the_playlist_files_own_copy_knows_it(monkeypatch):
    """web_server keeps a second replacer for the folder an M3U goes in"""
    import web_server
    ctx = {"albumartist": "Artist", "artist": "Artist", "album": "Album", "title": "placeholder",
           "track_number": 1, "disc_number": 1, "quality": ""}
    for template in (ALBUM, ALBUM.replace("$date", "${date}")):
        folder, _ = web_server._get_file_path_from_template_raw(template, {**ctx, "year": "2019"})
        assert folder.replace(os.sep, "/") == "Artist/(2019) Album"
        folder, _ = web_server._get_file_path_from_template_raw(
            template, {**ctx, "year": "2019", "date": "2019-05-17"})
        assert folder.replace(os.sep, "/") == "Artist/(2019-05-17) Album"
