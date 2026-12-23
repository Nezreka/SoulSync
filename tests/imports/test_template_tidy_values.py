"""the empty-variable tidy acts on the template's own text, never inside a value."""

from __future__ import annotations

import os

import pytest

import core.imports.paths as import_paths

_DEFAULTS = {
    "file_organization.enabled": True,
    "file_organization.auto_disambiguation": False,
    "file_organization.collab_artist_mode": "first",
    "file_organization.colon_replacement": "underscore",
    "file_organization.illegal_character_replacement": "underscore",
    "file_organization.unicode_substitution": False,
}
_LIDARR = {
    "file_organization.colon_replacement": "smart",
    "file_organization.illegal_character_replacement": "lidarr",
}
_MODES = pytest.mark.parametrize("modes", [{}, _LIDARR], ids=["default", "lidarr"])
ALFA = "-Alfa Collection-"


def _ctx(**values):
    ctx = {
        "albumartist": "Artist", "artist": "Artist", "album": "Abbey Road",
        "title": "Song", "track_number": 3, "disc_number": 1, "total_discs": 1,
        "year": "", "quality": "", "disambiguation": "",
    }
    ctx.update(values)
    return ctx


def _render(template, ctx, modes=None):
    with import_paths.preview_settings({**_DEFAULTS, **(modes or {})}):
        return import_paths._replace_template_variables(template, ctx)


def _raw(template, ctx, modes):
    with import_paths.preview_settings({**_DEFAULTS, **modes}):
        return import_paths.get_file_path_from_template_raw(template, ctx)


def _configured(template, ctx, modes):
    settings = {**_DEFAULTS, **modes, "file_organization.templates": {"album_path": template}}
    with import_paths.preview_settings(settings):
        return import_paths.get_file_path_from_template(ctx, "album_path")


_ENGINES = pytest.mark.parametrize("engine", [_raw, _configured], ids=["raw", "configured"])


def _path(engine, template, ctx, modes):
    folder, name = engine(template, ctx, modes)
    for text in (folder, name):
        assert not import_paths._HELD_RE.search(text or ""), text
    return (folder.split(os.sep) if folder else []), name


_FACTS = {"_artist_facts": {"album": {"disambiguation": "-x-"}}}
_NO_FACTS = {"_artist_facts": {"album": {}}}


@_MODES
@pytest.mark.parametrize("template,values,expected", [
    ("$track - $title", {"title": "-27"}, "03 - -27"),
    ("$albumartist - $album", {"album": ALFA}, "Artist - -Alfa Collection-"),
    ("$album", {"album": ALFA}, ALFA),
    ("$track - $title", {"title": "Untitled ()"}, "03 - Untitled ()"),
    ("$albumartist - $album", {"album": "Box [] Set {}"}, "Artist - Box [] Set {}"),
    ("$track - $title", {"title": "A - - B"}, "03 - A - - B"),
    ("$artist - $disambiguation - $title", {}, "Artist - Song"),
    ("$artist - $disambiguation - $title", {"title": "-27"}, "Artist - -27"),
    # an empty variable's "-" and "()" are left for the per-segment pass
    ("$cdnum-$track", {}, "-03"),
    ("$album ($disambiguation)", {}, "Abbey Road ()"),
    ("$title [${quality}] {$year}", {}, "Song [] {}"),
    ("$cdnum-$track", {"disc_number": 2, "total_discs": 2}, "CD02-03"),
    ("$albumartist - $albumartistdisambiguation", _FACTS, "Artist - -x-"),
    ("$albumartist - $albumartistdisambiguation - $album", _NO_FACTS, "Artist - Abbey Road"),
])
def test_render_holds_values(modes, template, values, expected):
    assert _render(template, _ctx(**values), modes) == expected


def test_render_keeps_a_run_of_dashes_in_a_value():
    # the lidarr cleaner squeezes "--" itself
    assert _render("$track - $title", _ctx(title="Mix--Edit")) == "03 - Mix--Edit"


_AB = ["Artist", "Abbey Road"]


@_ENGINES
@_MODES
@pytest.mark.parametrize("template,values,folders,name", [
    ("$albumartist/$album/$track - $title", {"title": "-27"}, _AB, "03 - -27"),
    ("$albumartist/$album/$title", {"title": "-27"}, _AB, "-27"),
    ("$albumartist/$title/$track", {"title": "-27"}, ["Artist", "-27"], "03"),
    ("$title", {"title": "-27"}, [], "-27"),
    ("$albumartist/$album/$track - $title", {"album": "Untitled ()", "title": "Untitled ()"},
     ["Artist", "Untitled ()"], "03 - Untitled ()"),
    ("$albumartist/$album/$track - $title", {"album": "Box [] Set {}", "title": "Live [] {}"},
     ["Artist", "Box [] Set {}"], "03 - Live [] {}"),
    ("$albumartist/$album/$track - $title", {"album": "A - - B", "title": "C - - D"},
     ["Artist", "A - - B"], "03 - C - - D"),
    ("$albumartist/$album/$cdnum-$track - $title", {"title": "-27"}, _AB, "03 - -27"),
    ("$albumartist/$album/$cdnum-$track", {}, _AB, "03"),
    ("$albumartist/$cdnum-$track/$title", {"title": "-27"}, ["Artist", "03"], "-27"),
    ("$albumartist/$album/$cdnum-$track", {"disc_number": 2, "total_discs": 2}, _AB, "CD02-03"),
    ("$albumartist/$album ($disambiguation)/$track", {"disambiguation": "mono"},
     ["Artist", "Abbey Road (mono)"], "03"),
    ("$albumartist/$album [$quality] {$year}/$track - $title [$quality] {$year}",
     {"title": "-27"}, _AB, "03 - -27"),
    ("$albumartist/[$year]$album/$track - $title {${quality}}", {"title": "-27"}, _AB, "03 - -27"),
    ("$albumartist/$album [$quality] {$year}/$track - $title [$quality]",
     {"quality": "FLAC", "year": "1969"}, ["Artist", "Abbey Road [FLAC] {1969}"], "03 - Song [FLAC]"),
    ("$albumartist/$albumartist - $disambiguation - $album/$track - $disambiguation - $title",
     {"title": "-27"}, ["Artist", "Artist - Abbey Road"], "03 - -27"),
    ("$albumartist/$album/Disc $discnum - $quality/$disc-$track - $title",
     {"disc_number": 2, "total_discs": 2, "quality": "FLAC"},
     ["Artist", "Abbey Road", "Disc 2 - FLAC"], "02-03 - Song"),
    ("$albumartist/$album/Disc $discnum - $quality/$disc-$track - $title", {}, _AB, "03 - Song"),
])
def test_path_holds_values(engine, modes, template, values, folders, name):
    assert _path(engine, template, _ctx(**values), modes) == (folders, name)


@_ENGINES
@_MODES
@pytest.mark.parametrize("template,folders,name", [
    ("$albumartist/$album/$track - $title", ["Artist", "{}"], "03 - Song"),
    ("$albumartist/$albumartist - $album/$track", ["Artist", "Artist - {}"], "03"),
    ("$albumartist/x/$album", ["Artist", "x"], "{}"),
    ("$album", [], "{}"),
    ("$albumartist/$album ($disambiguation)/$track", ["Artist", "{}"], "03"),
    ("$albumartist/x/$album ($disambiguation)", ["Artist", "x"], "{}"),
])
def test_an_albums_edge_dashes_survive(engine, modes, template, folders, name):
    # lidarr-style symbols trim a component's trailing separators, as lidarr does
    album = "-Alfa Collection" if modes else ALFA
    expected = ([f.format(album) for f in folders], name.format(album))
    assert _path(engine, template, _ctx(album=ALFA), modes) == expected


@_ENGINES
@pytest.mark.parametrize("template,values,folders,name", [
    ("$albumartist/$album/$track - $title", {"album": "Mix--Up", "title": "-- Intro --"},
     ["Artist", "Mix--Up"], "03 - -- Intro --"),
    # an album called "Vol" is a value, not a dangling disc label
    ("$albumartist/$album/Disc $discnum/$track", {"album": "Vol"}, ["Artist", "Vol"], "03"),
])
def test_path_holds_values_default_naming(engine, template, values, folders, name):
    assert _path(engine, template, _ctx(**values), {}) == (folders, name)


@pytest.mark.parametrize("args,expected", [
    (("[][EP][Live] Audiotree Live", "", "", False), "[EP][Live] Audiotree Live"),
    ((" - Album () - ", "", "", False), "Album"),
    (("$quality", "", "", False, "-FLAC-"), "-FLAC-"),
    (("[$quality]", "", "", False, ""), ""),
    (("Disc $discnum", "", "", True), ""),
    (("Disc $discnum", "02", "2", True), "Disc 2"),
])
def test_segment_cleaner(args, expected):
    assert import_paths._clean_folder_segment(*args) == expected
