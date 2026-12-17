"""$media: the disc's format from the album's per-disc list, else its MEDIA tag, else "Unknown".

empty on a single-disc album, so a "$media $disc" folder vanishes like a "$disc" one."""

from __future__ import annotations

import os
from collections import OrderedDict
from types import SimpleNamespace

import pytest
from mutagen._vorbis import VCommentDict
from mutagen.flac import FLAC

import core.imports.paths as import_paths
import core.imports.pipeline as import_pipeline
import core.metadata.musicbrainz_tags as musicbrainz_tags
from core.downloads.atomic_album_publish import to_final_path
from core.imports import in_flight
from core.imports.file_integrity import IntegrityResult
from core.metadata import source as ms


def _ctx(disc_number=2, total_discs=2, media=None, media_tag=None, **extra):
    ctx = {
        "albumartist": "The Beatles", "artist": "The Beatles",
        "album": "The Beatles", "title": "Birthday",
        "track_number": 1, "disc_number": disc_number, "total_discs": total_discs,
        "year": "1968", "quality": "FLAC",
    }
    if media is not None:
        ctx["media"] = media
    if media_tag is not None:
        ctx["media_tag"] = media_tag
    ctx.update(extra)
    return ctx


def _render(template, **kw):
    folder, filename = import_paths.get_file_path_from_template_raw(template, _ctx(**kw))
    return folder.replace(os.sep, "/"), filename


DISC_FOLDER = "$albumartist/$album/$media $disc/$track - $title"


@pytest.mark.parametrize("media,tag,total,disc,folder", [
    (["CD", "Digital Media"], None, 2, 2, "Digital Media 02"),
    (["CD", "Digital Media"], None, 2, 1, "CD 01"),
    (None, None, 2, 2, "Unknown 02"),
    ([], None, 2, 2, "Unknown 02"),
    # the tag fills a list entry that is missing, skipped or blank; the list wins otherwise
    (["CD", "CD"], "Digital Media", 2, 3, "Digital Media 03"),
    (["CD", None, "CD"], "Digital Media", 2, 2, "Digital Media 02"),
    (["CD", None, "CD"], None, 2, 2, "Unknown 02"),
    (None, "Vinyl", 2, 2, "Vinyl 02"),
    (["CD", ""], "Digital Media", 2, 2, "Digital Media 02"),
    (["CD", "  "], None, 2, 2, "Unknown 02"),
    (["CD", "CD"], "Digital Media", 2, 2, "CD 02"),
    # the release's medium count says single or multi-disc, not the total
    (["CD", "CD"], None, 1, 2, "CD 02"),
    (["CD", "Vinyl"], None, 1, 1, "CD 01"),
    ([None, "CD"], "CD", 2, 2, ""),
    (["CD"], None, 1, 1, ""),
    (None, "CD", 1, 1, ""),
])
def test_media_disc_folder(media, tag, total, disc, folder):
    assert _render(DISC_FOLDER, media=media, media_tag=tag, total_discs=total, disc_number=disc) == (
        f"The Beatles/The Beatles/{folder}".rstrip("/"), "01 - Birthday")


@pytest.mark.parametrize("tail,media,discs,folder,name", [
    ("${media}-$discnum/$track - $title", ["CD", "SHM-CD"], 2, "SHM-CD-2", "01 - Birthday"),
    ("$media $discnum-$track $title", ["CD", "CD"], 2, "", "CD 2-01 Birthday"),
    # single disc: the value goes, and a label left dangling with it, as with $disc
    ("$disc/$track - $title", None, 1, "", "01 - Birthday"),
    ("Disc $media/$track - $title", ["CD"], 1, "", "01 - Birthday"),
    ("${media} $track $title", ["CD"], 1, "", "01 Birthday"),
])
def test_media_in_other_templates(tail, media, discs, folder, name):
    assert _render("$albumartist/$album/" + tail, media=media, disc_number=discs, total_discs=discs) == (
        f"The Beatles/The Beatles/{folder}".rstrip("/"), name)


def test_the_value_is_cleaned_like_any_other_value():
    vinyl = '12" Vinyl: A/B'
    media_folder = _render("$media/$track - $title", media=["CD", vinyl])[0]
    assert media_folder == _render("$label/$track - $title", label=vinyl)[0]
    assert "/" not in media_folder


def test_configured_template_renders_the_same(monkeypatch):
    config = {"file_organization.templates": {"album_path": DISC_FOLDER}}
    monkeypatch.setattr(import_paths, "_get_config_manager",
                        lambda: SimpleNamespace(get=lambda key, default=None: config.get(key, default)))

    def folder(**kw):
        return (import_paths.get_file_path_from_template(_ctx(**kw), "album_path")[0] or "").replace(os.sep, "/")

    assert folder(media=["CD", "Digital Media"]) == "The Beatles/The Beatles/Digital Media 02"
    assert folder(disc_number=1, total_discs=1, media=["CD"]) == "The Beatles/The Beatles"


# -- the disc family ----------------------------------------------------------

@pytest.mark.parametrize("template", ["$album/$media/$title", "$album/${media}/$title"])
def test_media_alone_keeps_the_auto_disc_folder(template):
    # two CDs share one format: without a disc variable their tracks 01 would collide
    assert import_paths.template_uses_disc_family(template) is True
    assert import_paths.template_uses_disc_variable(template) is False
    assert import_paths.auto_disc_folder(template, 2, 2, "Disc") == "Disc 2"


@pytest.mark.parametrize("template", ["$album/$media $disc/$title", "$album/${media}-$discnum/$title",
                                      "$album/$media/$cdnum $title"])
def test_media_with_a_disc_variable_places_the_disc(template):
    assert import_paths.auto_disc_folder(template, 2, 2, "Disc") == ""


def test_media_alone_files_two_cds_apart():
    template = "$album/$media/$track - $title"
    for disc in (1, 2):
        assert _render(template, disc_number=disc, media=["CD", "CD"])[0] == "The Beatles/CD"
        assert import_paths.auto_disc_folder(template, 2, disc, "Disc") == f"Disc {disc}"


def test_media_does_not_keep_the_discs_in_one_folder():
    assert import_paths.template_keeps_discs_in_one_folder("$album/$media $track $title") is False
    assert import_paths.template_keeps_discs_in_one_folder("$album/$media/$track $title") is False
    assert import_paths.template_keeps_discs_in_one_folder("$album/$media $disc$track $title") is True
    # a $media folder splits discs of different formats
    assert import_paths.template_keeps_discs_in_one_folder("$album/$media/$disc$track $title") is False


def test_template_without_media_is_untouched():
    assert import_paths.template_uses_disc_family("$album/$title") is False
    assert _render("$albumartist/$album/$track - $title", media=["CD", "CD"]) == ("The Beatles/The Beatles", "01 - Birthday")


@pytest.mark.parametrize("media,tag,total,disc,expected", [
    (["CD", "Vinyl"], "", 2, 2, "Vinyl"),
    (("CD", "CD"), "Cassette", 2, 3, "Cassette"),
    (["CD", None, "Vinyl"], "Cassette", 1, 2, "Cassette"),
    ([], "", 3, 1, "Unknown"),
    (None, None, 2, 1, "Unknown"),
    (["CD"], "CD", 1, 1, ""),
    ("CD", "", 2, 2, "Unknown"),
    # one medium numbered 2 or 3: single-disc, whatever the disc number says
    ([None, "CD"], "CD", 2, 2, ""),
    ([None, None, "CD"], "Vinyl", 3, 3, ""),
    # two media: multi-disc on disc 1 too, whatever the total says
    (["CD", "Vinyl"], "", 1, 1, "CD"),
    (["CD", None, "Vinyl"], "", 1, 3, "Vinyl"),
])
def test_media_value(media, tag, total, disc, expected):
    assert import_paths.media_value(media, tag, total, disc) == expected


@pytest.mark.parametrize("media,count", [
    (None, None), ([], None), ("CD", None), ([None, None], None),
    (["CD"], 1), ([None, None, "CD"], 1), (["CD", None, ""], 2), (("CD", "CD"), 2),
])
def test_medium_count(media, count):
    assert import_paths.medium_count(media) == count


def test_album_context_list_keeps_a_skipped_disc_for_the_count():
    assert import_paths._media_list([None, " CD ", "", 0]) == [None, "CD", "", ""]
    assert import_paths._media_list("CD") == []


@pytest.mark.parametrize("template,kw,expected", [
    ("$albumartist/$album/$media ${discnum}", {"media": ["CD", "Digital Media"]}, "The Beatles/The Beatles/Digital Media 2"),
    ("$albumartist/${media}", {"media_tag": "Vinyl"}, "The Beatles/Vinyl"),
    ("$albumartist/$media", {}, "The Beatles/Unknown"),
    ("$albumartist/$album/$media", {"disc_number": 1, "total_discs": 1, "media": ["CD"]}, "The Beatles/The Beatles/"),
])
def test_m3u_folder_renders_media(template, kw, expected):
    import web_server

    assert web_server._apply_path_template(template, _ctx(**kw)) == expected


# -- at import: the release tagging fetched names each disc ---------------------

@pytest.mark.parametrize("release,expected", [
    # disc 3 isn't on the release: its entry is None, so it doesn't count
    ({"media": [{"position": 2, "format": "Digital Media"}, {"position": 1, "format": "CD"},
                {"position": 4, "format": '12" Vinyl'}]}, ["CD", "Digital Media", None, '12" Vinyl']),
    ({"media": [{"position": 1, "format": "CD"}, {"position": 2}, {"position": 3, "format": None}]}, ["CD", "", ""]),
    ({"media": [{"format": "CD"}, {"format": "SACD"}]}, ["CD", "SACD"]),
    ({"media": [{"position": None, "format": "CD"}, {"position": "2", "format": "SACD"}]}, ["CD", "SACD"]),
    (None, []), ({}, []), ({"media": None}, []), ({"media": []}, []), ({"media": ["CD"]}, []),
])
def test_import_media_by_disc(release, expected):
    assert musicbrainz_tags.media_by_disc(release) == expected


WHITE_ALBUM = "white-album"


def _two_disc_release():
    return {
        "id": WHITE_ALBUM, "title": "The Beatles", "date": "1968-11-22", "status": "Official",
        "artist-credit": [{"name": "The Beatles",
                           "artist": {"id": "beatles", "name": "The Beatles", "sort-name": "Beatles, The"}}],
        "release-group": {"id": "white-group", "primary-type": "Album", "first-release-date": "1968-11-22"},
        "media": [
            {"position": 1, "format": "CD", "tracks": [
                {"id": "d1t1", "position": 1, "title": "Back in the U.S.S.R.", "recording": {"id": "rec-ussr"}}]},
            {"position": 2, "format": "Digital Media", "tracks": [
                {"id": "d2t1", "position": 1, "title": "Birthday", "recording": {"id": "rec-birthday"}}]},
        ],
    }


def test_import_release_tags_still_name_the_first_medium():
    tags = musicbrainz_tags.release_tags(_two_disc_release())
    assert tags["MEDIA"] == "CD"
    assert tags["TOTALDISCS"] == "2"


def _cached_release(monkeypatch):
    fetched = []
    client = SimpleNamespace(
        get_release=lambda *a, **k: fetched.append(a) or {},
        get_recording=lambda *a, **k: {})
    settings = {"musicbrainz.embed_tags": True, "beatport.embed_tags": False,
                "metasync.depot_enabled": False,
                "metadata_enhancement.post_process_order": ["musicbrainz"]}
    monkeypatch.setattr(ms, "get_config_manager", lambda: SimpleNamespace(
        get=lambda key, default=None: settings.get(key, default)))
    monkeypatch.setattr(ms, "get_database", lambda: None)
    monkeypatch.setattr(ms, "mb_release_cache", OrderedDict())
    monkeypatch.setattr(ms, "mb_release_detail_cache", OrderedDict({WHITE_ALBUM: _two_disc_release()}))
    runtime = SimpleNamespace(mb_worker=SimpleNamespace(mb_service=SimpleNamespace(mb_client=client)))
    return runtime, fetched


def _tag_with_musicbrainz(context, runtime):
    audio = FLAC.__new__(FLAC)
    audio.tags = VCommentDict()
    metadata = {"title": "Birthday", "artist": "The Beatles", "album_artist": "The Beatles",
                "album": "The Beatles", "track_number": 1, "disc_number": 2,
                "musicbrainz_release_id": WHITE_ALBUM}
    ms.embed_source_ids(audio, metadata, context, runtime=runtime)


def _tagging(runtime):
    def enhance(file_path, context, artist, album_info, runtime=None, _mb=runtime):
        _tag_with_musicbrainz(context, _mb)
        return True
    return enhance


def test_import_tagging_leaves_each_discs_format_on_the_context(monkeypatch):
    runtime, fetched = _cached_release(monkeypatch)
    context = {"track_info": {}, "original_search_result": {}}
    _tag_with_musicbrainz(context, runtime)

    assert context["_release_media"] == ["CD", "Digital Media"]
    assert fetched == []
    assert context["_embedded_id_tags"]["MEDIA"] == "CD"
    assert context["_embedded_id_tags"]["TOTALDISCS"] == "2"


def _import_birthday(tmp_path, monkeypatch, template, enhance, disc_number=2, total_discs=2, batch=None):
    """one track through the import pipeline and real path builder; ``batch`` turns atomic publish on"""
    library = tmp_path / "music"
    source = tmp_path / "downloads" / "user" / "01 Birthday.flac"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"lossless")
    settings = {
        "soulseek.transfer_path": str(library),
        "soulseek.download_path": str(tmp_path / "downloads"),
        "file_organization.enabled": True,
        "file_organization.templates": {"album_path": template},
        "post_processing.replaygain_enabled": False,
        "import.replace_lower_quality": False,
        "album_downloads.atomic_publish": batch is not None,
    }
    config = SimpleNamespace(get=lambda key, default=None: settings.get(key, default),
                             get_active_media_server=lambda: "primary")
    monkeypatch.setattr(import_pipeline, "config_manager", config)
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: config)
    monkeypatch.setattr(import_paths, "_get_album_tracks_for_source", lambda *a: None)
    monkeypatch.setattr(import_pipeline.time, "sleep", lambda seconds: None)

    built, moves = [], []
    real_build = import_pipeline.build_final_path_for_track

    def build(context, artist, album_info, ext, **kwargs):
        path, is_replace = real_build(context, artist, album_info, ext, **kwargs)
        built.append(os.path.relpath(path, library).replace(os.sep, "/"))
        return path, is_replace

    monkeypatch.setattr(import_pipeline, "build_final_path_for_track", build)
    monkeypatch.setattr(import_pipeline, "enhance_file_metadata", enhance)
    monkeypatch.setattr(import_pipeline, "_resolve_context_quality_profile", lambda context: {})
    monkeypatch.setattr(import_pipeline, "normalize_import_context", lambda context: context)
    monkeypatch.setattr(import_pipeline, "get_import_track_info", lambda context: {})
    monkeypatch.setattr(import_pipeline, "get_import_original_search",
                        lambda context: {"title": "Birthday", "album": "The Beatles"})
    monkeypatch.setattr(import_pipeline, "get_import_context_artist", lambda context: {"name": "The Beatles"})
    monkeypatch.setattr(import_pipeline, "get_import_has_clean_metadata", lambda context: True)
    monkeypatch.setattr(import_pipeline, "build_import_album_info", lambda context, force_album=False: {
        "is_album": True, "album_name": "The Beatles", "track_number": 1, "disc_number": disc_number,
        "clean_track_name": "Birthday", "source": "deezer"})
    monkeypatch.setattr(import_pipeline, "resolve_album_group", lambda a, info, o: info["album_name"])
    monkeypatch.setattr(import_pipeline, "get_import_clean_title", lambda *a, **k: "Birthday")
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda file_path, **_k: "")
    monkeypatch.setattr(import_pipeline, "check_flac_bit_depth", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks={}))

    def move(src, dst):
        moves.append(os.path.relpath(dst, library).replace(os.sep, "/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)

    monkeypatch.setattr(import_pipeline, "safe_move_file", move)
    for name in ("download_cover_art", "generate_lrc_file", "cleanup_empty_directories",
                 "emit_track_downloaded", "record_library_history_download",
                 "record_download_provenance", "record_soulsync_library_entry",
                 "require_library_v2_registration", "check_and_remove_from_wishlist"):
        monkeypatch.setattr(import_pipeline, name, lambda *a, **k: None)
    runtime = SimpleNamespace(automation_engine=None, on_download_completed=None,
                              web_scan_manager=None, repair_worker=None)
    context = {
        "source": "deezer",
        "artist": {"name": "The Beatles"},
        "album": {"name": "The Beatles", "id": "white", "release_date": "1968-11-22",
                  "total_tracks": 30, "total_discs": total_discs, "total_discs_declared": True,
                  "album_type": "album", "artists": [{"name": "The Beatles"}]},
        "track_info": {"name": "Birthday", "id": "birthday", "track_number": 1,
                       "disc_number": disc_number, "artists": [{"name": "The Beatles"}]},
        "original_search_result": {"title": "Birthday", "clean_title": "Birthday",
                                   "clean_album": "The Beatles", "artist": "The Beatles"},
        "is_album_download": False,
    }
    if batch is not None:
        # the verification wrapper hands the batch on under this key
        monkeypatch.setattr(import_pipeline, "download_batches", {"media-batch": batch})
        context["_atomic_publish_batch_id"] = "media-batch"
    import_pipeline.post_process_matched_download("media-import", context, str(source), runtime)
    return context, built, moves, library


def test_import_files_the_track_under_its_discs_format_after_tagging(tmp_path, monkeypatch):
    runtime, fetched = _cached_release(monkeypatch)
    context, built, moves, library = _import_birthday(tmp_path, monkeypatch, DISC_FOLDER, _tagging(runtime))
    album = library / "The Beatles" / "The Beatles"

    # built before tagging knows the format, then rebuilt once it does
    assert built == ["The Beatles/The Beatles/Unknown 02/01 - Birthday.flac",
                     "The Beatles/The Beatles/Digital Media 02/01 - Birthday.flac"]
    assert moves == built[1:]
    assert context["_final_processed_path"] == str(album / "Digital Media 02" / "01 - Birthday.flac")
    assert context["album"]["media"] == context["_release_media"] == ["CD", "Digital Media"]
    assert fetched == []
    # the first guess leaves no folder and no in-flight hold
    assert not (album / "Unknown 02").exists()
    assert not in_flight.is_held(str(album / "Unknown 02" / "01 - Birthday.flac"))
    assert not in_flight.is_held(context["_final_processed_path"])


def test_import_with_no_release_takes_the_files_media_tag(tmp_path, monkeypatch):
    monkeypatch.setattr(musicbrainz_tags, "tagged_media", lambda path: "CD")
    context, built, moves, library = _import_birthday(tmp_path, monkeypatch, DISC_FOLDER, lambda *a, **k: False)

    assert built == ["The Beatles/The Beatles/Unknown 02/01 - Birthday.flac",
                     "The Beatles/The Beatles/CD 02/01 - Birthday.flac"]
    assert moves == built[1:]
    assert context["album"]["media_tag"] == "CD"
    assert "media" not in context["album"]
    assert not (library / "The Beatles" / "The Beatles" / "Unknown 02").exists()


def test_import_with_no_release_and_no_tag_does_not_rebuild(tmp_path, monkeypatch):
    monkeypatch.setattr(musicbrainz_tags, "tagged_media", lambda path: "")
    _context, built, moves, _library = _import_birthday(tmp_path, monkeypatch, DISC_FOLDER, lambda *a, **k: False)

    assert built == ["The Beatles/The Beatles/Unknown 02/01 - Birthday.flac"]
    assert moves == built


def test_import_without_media_in_the_template_does_not_rebuild(tmp_path, monkeypatch):
    runtime, _fetched = _cached_release(monkeypatch)
    context, built, moves, _library = _import_birthday(
        tmp_path, monkeypatch, "$albumartist/$album/Disc $disc/$track - $title", _tagging(runtime))

    assert context["_release_media"] == ["CD", "Digital Media"]
    assert built == ["The Beatles/The Beatles/Disc 02/01 - Birthday.flac"]
    assert moves == built
    assert "media" not in context["album"]


def test_import_rebuilds_a_disc_1_track_the_medium_count_makes_multi_disc(tmp_path, monkeypatch):
    runtime, _fetched = _cached_release(monkeypatch)
    context, built, moves, library = _import_birthday(
        tmp_path, monkeypatch, DISC_FOLDER, _tagging(runtime), disc_number=1, total_discs=1)

    assert built == ["The Beatles/The Beatles/01 - Birthday.flac",
                     "The Beatles/The Beatles/CD 01/01 - Birthday.flac"]
    assert moves == built[1:]
    assert context["_final_processed_path"] == str(
        library / "The Beatles" / "The Beatles" / "CD 01" / "01 - Birthday.flac")


# atomic publish judges the folder the track is filed in: with $media, the one named after tagging

def _staging_judged(monkeypatch, library):
    judged = []
    real_stage = import_pipeline._maybe_stage_album_track

    def stage(context, final_path):
        judged.append(os.path.relpath(final_path, library).replace(os.sep, "/"))
        return real_stage(context, final_path)

    monkeypatch.setattr(import_pipeline, "_maybe_stage_album_track", stage)
    return judged


def test_atomic_publish_fills_an_owned_disc_folder_in_place(tmp_path, monkeypatch):
    # "CD 01" already holds audio, so the track publishes on its own though "Unknown 01" does not exist
    runtime, _fetched = _cached_release(monkeypatch)
    owned = tmp_path / "music" / "The Beatles" / "The Beatles" / "CD 01"
    owned.mkdir(parents=True)
    (owned / "02 - Dear Prudence.flac").write_bytes(b"owned")
    judged = _staging_judged(monkeypatch, tmp_path / "music")
    batch = {"is_album_download": True}

    _context, built, moves, _library = _import_birthday(
        tmp_path, monkeypatch, DISC_FOLDER, _tagging(runtime), disc_number=1, batch=batch)

    assert batch["_atomic_active"] is False
    assert built == ["The Beatles/The Beatles/Unknown 01/01 - Birthday.flac",
                     "The Beatles/The Beatles/CD 01/01 - Birthday.flac"]
    assert moves == judged == built[1:]


def test_atomic_publish_stages_a_new_album_under_the_folder_tagging_names(tmp_path, monkeypatch):
    runtime, _fetched = _cached_release(monkeypatch)
    judged = _staging_judged(monkeypatch, tmp_path / "music")
    batch = {"is_album_download": True}

    context, _built, moves, library = _import_birthday(
        tmp_path, monkeypatch, DISC_FOLDER, _tagging(runtime), disc_number=1, batch=batch)

    assert judged == ["The Beatles/The Beatles/CD 01/01 - Birthday.flac"]
    assert batch["_atomic_active"] is True
    assert len(moves) == 1 and moves[0].startswith(".soulsync_atomic_staging/")
    assert os.path.normpath(to_final_path(
        context["_final_processed_path"], batch["_atomic_staging_root"], str(library))) == os.path.normpath(
        str(library / "The Beatles" / "The Beatles" / "CD 01" / "01 - Birthday.flac"))


def test_atomic_publish_without_a_rebuild_judges_the_first_build_once(tmp_path, monkeypatch):
    judged = _staging_judged(monkeypatch, tmp_path / "music")
    batch = {"is_album_download": True}

    _context, built, moves, _library = _import_birthday(
        tmp_path, monkeypatch, DISC_FOLDER, lambda *a, **k: True, batch=batch)

    assert built == ["The Beatles/The Beatles/Unknown 02/01 - Birthday.flac"]
    assert judged == built
    assert batch["_atomic_active"] is True
    assert len(moves) == 1 and moves[0].startswith(".soulsync_atomic_staging/")


def test_atomic_publish_without_media_in_the_template_judges_before_tagging(tmp_path, monkeypatch):
    runtime, _fetched = _cached_release(monkeypatch)
    order = []
    judged = _staging_judged(monkeypatch, tmp_path / "music")
    tag = _tagging(runtime)

    def enhance(*a, **k):
        order.append(list(judged))
        return tag(*a, **k)

    _context, built, _moves, _library = _import_birthday(
        tmp_path, monkeypatch, "$albumartist/$album/Disc $disc/$track - $title", enhance,
        batch={"is_album_download": True})

    assert order == [["The Beatles/The Beatles/Disc 02/01 - Birthday.flac"]]
    assert judged == built
