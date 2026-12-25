"""the library path only ever gets the finished file (storm, discord).

a 16-bit downsample or a lossy copy used to run on the file after it took its
final name: a media server saw the hi-res file, then the lossy one, and with
"keep lossy only" a lossless file that vanished again. on a copy SoulSync owns
(downloads, hidden staging) the transforms run before the move now.
"""

from __future__ import annotations

import os
import types

import core.imports.pipeline as import_pipeline
from core.imports.file_integrity import IntegrityResult


def _run(tmp_path, monkeypatch, source_path, *, lossy=True, delete_original=True,
         config=None, existing=None, existing_tagged=False):
    library = tmp_path / "music" / "Artist" / "Album"
    moves = []
    seen_post = []
    retired = []
    if existing:
        library.mkdir(parents=True, exist_ok=True)
        (library / existing).write_bytes(b"the library's copy")
    settings = {
        "post_processing.replaygain_enabled": False,
        "import.replace_lower_quality": False,
        "soulseek.download_path": str(tmp_path / "downloads"),
    }
    settings.update(config or {})
    monkeypatch.setattr(import_pipeline, "config_manager", types.SimpleNamespace(
        get=lambda key, default=None: settings.get(key, default)))
    monkeypatch.setattr(import_pipeline, "_replacement_length_is_safe", lambda *a, **k: True)

    def retire(path, reason, context):
        retired.append((os.path.basename(path), reason))
        os.remove(path)

    monkeypatch.setattr(import_pipeline, "_retire_replaced_library_file", retire)
    import mutagen
    monkeypatch.setattr(mutagen, "File", lambda path: types.SimpleNamespace(
        tags={"a": 1, "b": 2, "c": 3, "d": 4}) if existing_tagged else None)
    monkeypatch.setattr(import_pipeline, "_resolve_context_quality_profile", lambda context: {
        "lossy_copy_enabled": lossy, "lossy_copy_codec": "mp3", "lossy_copy_bitrate": "320",
        "lossy_copy_delete_original": delete_original, "downsample_enabled": False})
    monkeypatch.setattr(import_pipeline, "normalize_import_context", lambda context: context)
    monkeypatch.setattr(import_pipeline, "get_import_track_info", lambda context: {})
    monkeypatch.setattr(import_pipeline, "get_import_original_search", lambda context: {"title": "Track", "album": "Album"})
    monkeypatch.setattr(import_pipeline, "get_import_context_artist", lambda context: {"name": "Artist"})
    monkeypatch.setattr(import_pipeline, "get_import_has_clean_metadata", lambda context: True)
    monkeypatch.setattr(import_pipeline, "build_import_album_info", lambda context, force_album=False: {
        "is_album": True, "album_name": "Album", "track_number": 1, "disc_number": 1,
        "clean_track_name": "Track", "source": "spotify"})
    monkeypatch.setattr(import_pipeline, "resolve_album_group", lambda a, info, o: info["album_name"])
    monkeypatch.setattr(import_pipeline, "get_import_clean_title", lambda *a, **k: "Track")
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda file_path, **_k: "")
    monkeypatch.setattr(import_pipeline, "check_flac_bit_depth", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "check_audio_integrity", lambda *_a, **_kw: IntegrityResult(ok=True, checks={}))
    monkeypatch.setattr(import_pipeline, "build_final_path_for_track",
                        lambda context, artist, album, ext, **k: (str(library / f"01 - Track{ext}"), None))
    monkeypatch.setattr(import_pipeline, "enhance_file_metadata", lambda *a, **k: True)
    monkeypatch.setattr(import_pipeline, "probe_audio_quality", lambda path: None, raising=False)
    monkeypatch.setattr(import_pipeline, "downsample_hires_flac", lambda *a, **k: None)

    def fake_lossy(path, settings=None):
        seen_post.append(path)
        if not settings or not settings.get("enabled"):
            return None
        out = os.path.splitext(path)[0] + ".mp3"
        with open(out, "wb") as handle:
            handle.write(b"lossy")
        if settings.get("delete_original"):
            os.remove(path)
        return out

    monkeypatch.setattr(import_pipeline, "create_lossy_copy", fake_lossy)

    def watching_move(src, dst):
        # what a media server scanning the album folder finds at this moment
        visible = sorted(os.listdir(library)) if library.exists() else []
        moves.append((os.path.basename(src), os.path.basename(dst), visible))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)

    monkeypatch.setattr(import_pipeline, "safe_move_file", watching_move)
    for name in ("download_cover_art", "generate_lrc_file", "cleanup_empty_directories",
                 "emit_track_downloaded", "record_library_history_download",
                 "record_download_provenance", "record_soulsync_library_entry",
                 "check_and_remove_from_wishlist"):
        monkeypatch.setattr(import_pipeline, name, lambda *a, **k: None)
    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {"track_info": {}, "original_search_result": {"title": "Track", "album": "Album"},
               "is_album_download": False}
    import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)
    context["_retired"] = retired
    return library, moves, seen_post, context


def test_keep_lossy_only_lands_the_finished_mp3_and_never_the_flac(tmp_path, monkeypatch):
    source = tmp_path / "downloads" / "user" / "01 Track.flac"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"lossless")
    library, moves, seen, context = _run(tmp_path, monkeypatch, source)

    assert [(src, dst) for src, dst, _v in moves] == [("01 Track.mp3", "01 - Track.mp3")]
    assert all(not v for _s, _d, v in moves)               # nothing there before it
    assert sorted(os.listdir(library)) == ["01 - Track.mp3"]
    assert len(seen) == 1                                    # converted once, before the move
    assert context.get("_output_transforms_done") is True


def test_a_kept_lossless_file_and_its_lossy_copy_both_land_finished(tmp_path, monkeypatch):
    source = tmp_path / "downloads" / "user" / "01 Track.flac"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"lossless")
    library, moves, seen, _context = _run(tmp_path, monkeypatch, source, delete_original=False)

    assert [(src, dst) for src, dst, _v in moves] == [
        ("01 Track.flac", "01 - Track.flac"), ("01 Track.mp3", "01 - Track.mp3")]
    assert sorted(os.listdir(library)) == ["01 - Track.flac", "01 - Track.mp3"]
    assert len(seen) == 1


def test_a_users_own_file_is_never_converted_before_its_import_is_certain(tmp_path, monkeypatch):
    """the import folder (or a manual import) holds the user's original: it is
    only converted after it moved, the old order"""
    source = tmp_path / "import" / "01 Track.flac"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"lossless")
    library, moves, seen, context = _run(tmp_path, monkeypatch, source)

    assert [(src, dst) for src, dst, _v in moves][0] == ("01 Track.flac", "01 - Track.flac")
    assert not context.get("_output_transforms_done")


def _download(tmp_path, name="01 Track.flac", folder=("downloads", "user")):
    source = tmp_path.joinpath(*folder) / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"lossless")
    return source


def test_lossy_only_never_files_an_mp3_beside_the_librarys_flac(tmp_path, monkeypatch):
    """the library has Song.flac (tagged) and the import, made lossy-only
    before the move, is now Song.mp3: protection judges against the flac and
    keeps it. both used to be filed"""
    source = _download(tmp_path)
    library, moves, _seen, context = _run(tmp_path, monkeypatch, source,
                                          existing="01 - Track.flac", existing_tagged=True)
    assert moves == []
    assert sorted(os.listdir(library)) == ["01 - Track.flac"]
    assert context.get("_kept_existing_library_file") is True


def test_lossy_only_replacing_the_librarys_flac_retires_it(tmp_path, monkeypatch):
    """the library's Song.flac has no tags, so it may be replaced: the mp3
    lands and the flac is retired (restorable), never left beside it"""
    source = _download(tmp_path)
    library, moves, _seen, context = _run(tmp_path, monkeypatch, source,
                                          existing="01 - Track.flac", existing_tagged=False)
    assert [(src, dst) for src, dst, _v in moves] == [("01 Track.mp3", "01 - Track.mp3")]
    assert sorted(os.listdir(library)) == ["01 - Track.mp3"]
    assert context["_retired"] == [("01 - Track.flac", "no_metadata_overwrite")]


def test_an_import_folder_inside_downloads_is_still_the_users(tmp_path, monkeypatch):
    """#976's unraid layout: /downloads/import. a file there is the user's,
    so it is never converted before its import is certain"""
    source = _download(tmp_path, folder=("downloads", "import"))
    _library, moves, _seen, context = _run(
        tmp_path, monkeypatch, source, config={"import.staging_path": str(tmp_path / "downloads" / "import")})
    assert moves[0][:2] == ("01 Track.flac", "01 - Track.flac")
    assert not context.get("_output_transforms_done")


def test_an_import_that_keeps_the_librarys_file_leaves_no_lossy_copy_behind(tmp_path, monkeypatch):
    """kept-lossless with a lossy copy beside it, and the library keeps its
    own file: the lossy copy made in downloads goes too"""
    source = _download(tmp_path)
    library, moves, _seen, context = _run(tmp_path, monkeypatch, source, delete_original=False,
                                          existing="01 - Track.flac", existing_tagged=True)
    assert moves == []
    assert context.get("_kept_existing_library_file") is True
    assert not (source.parent / "01 Track.mp3").exists()


def test_the_lossy_copy_gets_the_replaygain_tags_too(tmp_path, monkeypatch):
    import core.replaygain as rg
    written = []
    monkeypatch.setattr(rg, "is_ffmpeg_available", lambda: True)
    monkeypatch.setattr(rg, "analyze_track", lambda path: (-12.0, -1.0))
    monkeypatch.setattr(rg, "get_target_lufs", lambda cm=None: -18.0)
    monkeypatch.setattr(rg, "write_replaygain_tags", lambda path, gain, peak, *, new_track_gain=False: written.append(
        (os.path.basename(path), gain, new_track_gain)))
    source = _download(tmp_path)
    _run(tmp_path, monkeypatch, source, delete_original=False,
         config={"post_processing.replaygain_enabled": True})
    # measured without the album: both lose an album gain they came with (#2961)
    assert written == [("01 - Track.flac", -6.0, True), ("01 - Track.mp3", -6.0, True)]


def test_replaygain_can_wait_for_the_background_check(tmp_path, monkeypatch):
    """#2553: tags on, but not measured at download time. the background
    loudness check measures and writes them later"""
    import core.replaygain as rg
    analyzed = []
    monkeypatch.setattr(rg, "is_ffmpeg_available", lambda: True)
    monkeypatch.setattr(rg, "analyze_track", lambda path: analyzed.append(path) or (-12.0, -1.0))
    monkeypatch.setattr(rg, "get_target_lufs", lambda cm=None: -18.0)
    monkeypatch.setattr(rg, "write_replaygain_tags", lambda path, gain, peak, **kw: None)
    source = _download(tmp_path)
    _run(tmp_path, monkeypatch, source, delete_original=False,
         config={"post_processing.replaygain_enabled": True,
                 "post_processing.replaygain_at_download": False})
    assert analyzed == []
