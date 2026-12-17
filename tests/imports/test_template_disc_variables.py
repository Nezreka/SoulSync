"""Disc variables must behave the same in a FOLDER segment as in the filename.

The settings page documents exactly one filename-only variable, ``$quality``.
But the per-segment cleanup also stripped ``$disc`` and ``$discnum`` out of
folder parts, while ``$cdnum`` and the ``${...}`` bracket forms were substituted
globally and therefore did work. The result was three different behaviours for
one family of variables, none of them documented:

    $albumartist/$album/$disc/$track - $title        -> the folder vanished
    $albumartist/$album/Disc $discnum/$track - $title-> a folder literally "Disc"
    $albumartist/$album/$cdnum/$track - $title       -> "CD01"          (worked)
    $albumartist/$album/${discnum}/$track - $title   -> "1"             (worked)

"a folder literally named Disc" is the worst of them: every disc of the album
collides in one folder, silently.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

import core.imports.paths as import_paths
from core.metadata.musicbrainz_tags import media_by_disc


def _ctx(disc_number=2, total_discs=2):
    return {
        "albumartist": "Sawano Hiroyuki", "artist": "Sawano Hiroyuki",
        "album": "AoT OST", "title": "Apetitan",
        "track_number": 3, "disc_number": disc_number, "total_discs": total_discs,
        "year": "2017", "quality": "FLAC",
    }


def _folder(template, **kw):
    return import_paths.get_file_path_from_template_raw(template, _ctx(**kw))[0]


def _filename(template, **kw):
    return import_paths.get_file_path_from_template_raw(template, _ctx(**kw))[1]


# ── multi-disc: the folder segment gets the value ────────────────────────────

def test_bare_disc_works_in_a_folder_segment():
    assert _folder("$albumartist/$album/$disc/$track - $title") \
        == "Sawano Hiroyuki/AoT OST/02"


def test_bare_discnum_works_in_a_folder_segment():
    assert _folder("$albumartist/$album/Disc $discnum/$track - $title") \
        == "Sawano Hiroyuki/AoT OST/Disc 2"


def test_cdnum_is_unchanged():
    assert _folder("$albumartist/$album/$cdnum/$track - $title") \
        == "Sawano Hiroyuki/AoT OST/CD02"


def test_bracket_forms_are_unchanged():
    assert _folder("$albumartist/$album/${discnum}/$track - $title") \
        == "Sawano Hiroyuki/AoT OST/2"


# ── single disc: the segment disappears, exactly like $cdnum already did ─────

def test_disc_folders_vanish_on_a_single_disc_album():
    for template in ("$albumartist/$album/$disc/$track - $title",
                     "$albumartist/$album/$cdnum/$track - $title"):
        assert _folder(template, disc_number=1, total_discs=1) \
            == "Sawano Hiroyuki/AoT OST", template


def test_a_label_left_alone_by_an_empty_disc_number_is_dropped_whole():
    """"Disc $discnum" with nothing to fill in must not leave a folder called
    "Disc" that every disc of the album then shares."""
    assert _folder("$albumartist/$album/Disc $discnum/$track - $title",
                   disc_number=1, total_discs=1) == "Sawano Hiroyuki/AoT OST"


# ── the filename side keeps working ─────────────────────────────────────────

def test_the_filename_still_substitutes_disc():
    assert _filename("$albumartist/$album/$disc-$track - $title") == "02-03 - Apetitan"
    assert _filename("$albumartist/$album/$disc-$track - $title",
                     disc_number=1, total_discs=1) == "03 - Apetitan"


def test_quality_works_in_a_folder_too():
    """hrk_hrk: $albumartist/$year. $album. $quality/$track. $title gave a
    folder with no quality; it was stripped from folders as filename-only."""
    assert _folder("$albumartist/$year. $album. $quality/$track. $title").replace("\\", "/") \
        == "Sawano Hiroyuki/2017. AoT OST. FLAC"
    assert _folder("$albumartist/${quality}/$album/$track - $title").replace("\\", "/") \
        == "Sawano Hiroyuki/FLAC/AoT OST"
    assert _filename("$albumartist/$album/$track - $title [$quality]") \
        == "03 - Apetitan [FLAC]"


def test_folder_quality_is_the_albums_and_the_file_keeps_its_own():
    ctx = _ctx()
    ctx["quality"] = "FLAC 24bit/96kHz"
    ctx["album_quality"] = "FLAC 16bit/44.1kHz"
    folder, filename = import_paths.get_file_path_from_template_raw(
        "$albumartist/$album [$quality]/$track - $title [${quality}]", ctx)
    assert folder.replace("\\", "/") == "Sawano Hiroyuki/AoT OST [FLAC 16bit_44.1kHz]"
    assert filename == "03 - Apetitan [FLAC 24bit_96kHz]"


def test_an_album_pins_its_first_quality(monkeypatch):
    monkeypatch.setattr(import_paths, "_ALBUM_QUALITY_PINS", {})
    key = ("sawano hiroyuki", "aot ost", "2017", "")
    assert import_paths.pin_album_quality(key, "FLAC 16bit") == "FLAC 16bit"
    assert import_paths.pin_album_quality(key, "MP3 320") == "FLAC 16bit"
    assert import_paths.pin_album_quality(("x", "y", "", ""), "MP3 320") == "MP3 320"
    assert import_paths.pin_album_quality(key, "") == ""


# ── every spelling of a disc variable, not just the bare ones ────────────────
#
# `${disc}`, `${discnum}` and `$cdnum` are substituted globally, before the path
# is split into segments, so by the time the segment cleanup looked for "$disc"
# they were already gone and the dangling-label drop never fired. A label next
# to one of those on a single-disc album was left standing:
#
#     $artist/$album/Disc ${discnum}/...  ->  A/B/Disc
#     $artist/$album/CD $cdnum/...        ->  A/B/CD
#
# which is the same collapse-every-disc-into-one-folder problem the bare form
# had, and the settings page now tells users all three forms work in a folder.

def test_a_bracket_form_label_is_dropped_on_a_single_disc_album():
    assert _folder("$albumartist/$album/Disc ${discnum}/$track - $title",
                   disc_number=1, total_discs=1) == "Sawano Hiroyuki/AoT OST"


def test_a_cdnum_label_is_dropped_on_a_single_disc_album():
    assert _folder("$albumartist/$album/CD $cdnum/$track - $title",
                   disc_number=1, total_discs=1) == "Sawano Hiroyuki/AoT OST"


def test_those_forms_still_render_on_a_multi_disc_album():
    assert _folder("$albumartist/$album/Disc ${discnum}/$track - $title") \
        == "Sawano Hiroyuki/AoT OST/Disc 2"
    assert _folder("$albumartist/$album/CD $cdnum/$track - $title") \
        == "Sawano Hiroyuki/AoT OST/CD CD02"


def test_a_template_without_any_disc_variable_keeps_a_literal_label():
    """The drop is scoped to templates that actually use a disc variable, so a
    folder someone deliberately called "CD" is never swallowed."""
    assert _folder("$albumartist/CD/$album/$track - $title",
                   disc_number=1, total_discs=1) == "Sawano Hiroyuki/CD/AoT OST"


# ── the release's medium count decides, as lidarr's does ────────────────────
# with the release's per-disc formats on the album, the number of media says single or
# multi-disc, not the track's disc number. with no list, disc 2+ is still multi-disc (#981).

ONE_MEDIUM_NUMBERED_3 = media_by_disc({"media": [{"position": 3, "format": "CD"}]})
TWO_MEDIA = media_by_disc({"media": [{"position": 1, "format": "CD"}, {"position": 2, "format": "CD"}]})


def _render(template, media=None, disc_number=3, total_discs=3):
    ctx = _ctx(disc_number=disc_number, total_discs=total_discs)
    if media is not None:
        ctx["media"] = media
    folder, name = import_paths.get_file_path_from_template_raw(template, ctx)
    return [part for part in folder.split(os.sep) if part], name


def test_one_medium_numbered_3_counts_one_disc():
    assert ONE_MEDIUM_NUMBERED_3 == [None, None, "CD"]
    assert import_paths.medium_count(ONE_MEDIUM_NUMBERED_3) == 1
    assert import_paths.is_multi_disc(ONE_MEDIUM_NUMBERED_3, 3, 3) is False
    assert import_paths.media_value(ONE_MEDIUM_NUMBERED_3, "CD", 3, 3) == ""


@pytest.mark.parametrize("template", [
    "$albumartist/$album/$media $disc/$track - $title",
    "$albumartist/$album/Disc $disc/$track - $title",
    "$albumartist/$album/Disc $discnum/$track - $title",
    "$albumartist/$album/Disc ${discnum}/$track - $title",
    "$albumartist/$album/$cdnum/$track - $title",
    "$albumartist/$album/${media}/$track - $title",
])
def test_known_count_of_one_drops_the_disc_folder_of_a_disc_3_track(template):
    assert _render(template, ONE_MEDIUM_NUMBERED_3) == (["Sawano Hiroyuki", "AoT OST"], "03 - Apetitan")


@pytest.mark.parametrize("variable,name", [
    ("$disc", "03 - Apetitan"), ("$discnum", "03 - Apetitan"), ("$cdnum", "03 - Apetitan"), ("$media", "03 - Apetitan"),
    # the always-on form still says where the track sits
    ("$discalways", "03-03 - Apetitan"),
])
def test_known_count_of_one_empties_the_disc_variables_in_the_name(variable, name):
    assert _render(f"$album/{variable}-$track - $title", ONE_MEDIUM_NUMBERED_3)[1] == name


def test_known_count_of_two_is_multi_disc_for_a_disc_1_track():
    for media in (TWO_MEDIA, ["", ""]):
        assert _render("$albumartist/$album/Disc $discnum/$track - $title", media, 1, 1)[0] == ["Sawano Hiroyuki", "AoT OST", "Disc 1"]
        assert _render("$album/$cdnum-$disc-$track - $title", media, 1, 1)[1] == "CD01-01-03 - Apetitan"
    assert _render("$albumartist/$album/$media $disc/$track - $title", TWO_MEDIA, 1, 1)[0] == ["Sawano Hiroyuki", "AoT OST", "CD 01"]


def test_a_skipped_disc_does_not_count():
    media = media_by_disc({"media": [{"position": 1, "format": "CD"}, {"position": 3, "format": "Vinyl"}]})
    assert media == ["CD", None, "Vinyl"]
    assert import_paths.medium_count(media) == 2
    assert _render("$albumartist/$album/$media $disc/$track - $title", media)[0] == ["Sawano Hiroyuki", "AoT OST", "Vinyl 03"]


@pytest.mark.parametrize("media", [None, []])
def test_unknown_count_keeps_981(media):
    assert _render("$albumartist/$album/Disc $discnum/$track - $title", media, 2, 1)[0] == ["Sawano Hiroyuki", "AoT OST", "Disc 2"]
    assert _render("$album/$disc-$track - $title", media, 2, 1)[1] == "02-03 - Apetitan"
    assert import_paths.is_multi_disc(media, 1, 2) is True
    assert import_paths.medium_count(media) is None


# the path builder's album branch: the automatic disc folder and album-folder reuse follow the same count

AUTO_DISC = "$albumartist/$albumartist - ($year) $album/$track - $title"
ONE_FOLDER = "$albumartist/$albumartist - ($year) $album/$album - $cdnum - $track - $title"


def _config(values):
    return SimpleNamespace(get=lambda key, default=None: values.get(key, default),
                           get_active_media_server=lambda: "primary")


def _album_setup(monkeypatch, tmp_path, template, existing=False):
    import database.music_database as music_database

    config = _config({"soulseek.transfer_path": str(tmp_path), "file_organization.enabled": True,
                      "file_organization.templates": {"album_path": template}, "file_organization.collab_artist_mode": "first"})
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: config)
    monkeypatch.setattr(import_paths, "_get_album_tracks_for_source", lambda *a: None)
    files = []
    if existing:
        folder = tmp_path / "Artist" / "Artist - (1995) Album"
        folder.mkdir(parents=True)
        for name in ("Album - 01 - First.flac", "Album - 02 - Second.flac"):
            (folder / name).write_text("x")
            files.append(str(folder / name))
    db = SimpleNamespace(
        get_album_by_spotify_album_id=lambda sid: None,
        check_album_exists_with_editions=lambda title, artist, **kw: (SimpleNamespace(id=1, title="Album"), 0.95),
        get_tracks_by_album=lambda album_id: [SimpleNamespace(file_path=f) for f in files])
    monkeypatch.setattr(music_database, "get_database", lambda: db)


def _album_path(tmp_path, media=None, disc_number=3):
    album = {"name": "Album", "id": "a1", "release_date": "2012-05-01", "total_tracks": 20, "total_discs": 1,
             "album_type": "album", "artists": [{"name": "Artist"}]}
    if media is not None:
        album["media"] = media
    context = {
        "artist": {"name": "Artist"}, "album": album, "source": "deezer", "is_album_download": True,
        "track_info": {"name": "Missing", "id": "t5", "track_number": 5, "disc_number": disc_number, "artists": [{"name": "Artist"}]},
        "original_search_result": {"title": "Missing", "clean_title": "Missing", "clean_album": "Album", "artist": "Artist"},
    }
    path, _ = import_paths.build_final_path_for_track(
        context, {"name": "Artist"},
        {"is_album": True, "album_name": "Album", "track_number": 5, "disc_number": disc_number, "album_type": "album"},
        ".flac", create_dirs=False)
    return os.path.relpath(path, tmp_path).split(os.sep)


@pytest.mark.parametrize("template,existing,media,disc,expected", [
    (AUTO_DISC, False, ONE_MEDIUM_NUMBERED_3, 3, ["Artist", "Artist - (2012) Album", "05 - Missing.flac"]),
    (AUTO_DISC, False, None, 3, ["Artist", "Artist - (2012) Album", "Disc 3", "05 - Missing.flac"]),
    (AUTO_DISC, False, [], 3, ["Artist", "Artist - (2012) Album", "Disc 3", "05 - Missing.flac"]),
    # a source's raw release in the album context: its medium dicts aren't formats, so no count
    (AUTO_DISC, False, [{"position": 3, "format": "CD", "tracks": []}], 3,
     ["Artist", "Artist - (2012) Album", "Disc 3", "05 - Missing.flac"]),
    (AUTO_DISC, False, TWO_MEDIA, 1, ["Artist", "Artist - (2012) Album", "Disc 1", "05 - Missing.flac"]),
    # the album's existing folder is reused, but not for a multi-disc track
    (AUTO_DISC, True, ONE_MEDIUM_NUMBERED_3, 3, ["Artist", "Artist - (1995) Album", "05 - Missing.flac"]),
    (AUTO_DISC, True, None, 3, ["Artist", "Artist - (2012) Album", "Disc 3", "05 - Missing.flac"]),
    (ONE_FOLDER, True, ONE_MEDIUM_NUMBERED_3, 3, ["Artist", "Artist - (1995) Album", "Album - 05 - Missing.flac"]),
    # a one-folder template keeps two media together too, the disc in the name
    (ONE_FOLDER, True, TWO_MEDIA, 2, ["Artist", "Artist - (1995) Album", "Album - CD02 - 05 - Missing.flac"]),
])
def test_album_branch_follows_the_medium_count(monkeypatch, tmp_path, template, existing, media, disc, expected):
    _album_setup(monkeypatch, tmp_path, template, existing)
    assert _album_path(tmp_path, media, disc) == expected


def test_a_customized_single_template_follows_the_medium_count(monkeypatch, tmp_path):
    config = _config({"soulseek.transfer_path": str(tmp_path), "file_organization.enabled": True,
                      "file_organization.templates": {"single_path": "$albumartist/$album/Disc $disc/$title"}})
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: config)

    def single(media):
        album = {"name": "Maxi", "id": "s1", "release_date": "2012-05-01", "total_tracks": 4, "total_discs": 1,
                 "album_type": "single", "artists": [{"name": "Artist"}]}
        if media is not None:
            album["media"] = media
        context = {
            "artist": {"name": "Artist"}, "album": album, "source": "deezer",
            "track_info": {"name": "Remix", "id": "t2", "track_number": 2, "disc_number": 3, "artists": [{"name": "Artist"}]},
            "original_search_result": {"title": "Remix", "clean_title": "Remix", "clean_album": "Maxi", "artist": "Artist"},
        }
        path, _ = import_paths.build_final_path_for_track(
            context, {"name": "Artist"},
            {"is_album": True, "album_name": "Maxi", "track_number": 2, "disc_number": 3, "album_type": "single"},
            ".flac", create_dirs=False)
        return os.path.relpath(path, tmp_path).split(os.sep)

    assert single(ONE_MEDIUM_NUMBERED_3) == ["Artist", "Maxi", "Remix.flac"]
    assert single(None) == ["Artist", "Maxi", "Disc 03", "Remix.flac"]
