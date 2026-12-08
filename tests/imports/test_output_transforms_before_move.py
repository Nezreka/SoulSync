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


def _run(tmp_path, monkeypatch, source_path, *, lossy=True, delete_original=True):
    library = tmp_path / "music" / "Artist" / "Album"
    moves = []
    seen_post = []

    monkeypatch.setattr(import_pipeline, "config_manager", types.SimpleNamespace(
        get=lambda key, default=None: {
            "post_processing.replaygain_enabled": False,
            "import.replace_lower_quality": False,
            "soulseek.download_path": str(tmp_path / "downloads"),
        }.get(key, default)))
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
