import logging
import sys
import types

import pytest

import core.imports.pipeline as import_pipeline
import core.imports.paths as import_paths
import core.runtime_state as runtime_state


@pytest.fixture(autouse=True)
def _no_download_left_behind():
    """a download these tests start must not wait for the next file's tests"""
    before = dict(runtime_state.matched_downloads_context)
    yield
    runtime_state.matched_downloads_context.clear()
    runtime_state.matched_downloads_context.update(before)


class _Config:
    def __init__(self, transfer_path):
        self.transfer_path = transfer_path

    def get(self, key, default=None):
        if key == "soulseek.transfer_path":
            return self.transfer_path
        if key in {"post_processing.replaygain_enabled", "lossy_copy.enabled", "lossy_copy.delete_original", "import.replace_lower_quality"}:
            return False
        return default


class _FakeAcoustidVerifier:
    def quick_check_available(self):
        return False, "disabled"


class _ImmediateThread:
    def __init__(self, target=None, daemon=None):
        self._target = target

    def start(self):
        if self._target:
            self._target()


def test_fill_only_simple_download_tags_skips_fields_with_real_existing_values(monkeypatch):
    """The simple-download tagger must FILL blank/placeholder fields, never
    overwrite a real existing tag — search titles come straight from the
    user's request and Soulseek filenames are often messy, so the file's
    own tag (when present) wins."""
    monkeypatch.setattr(
        import_pipeline, "read_file_tags",
        lambda path: {
            "title": "Real Title", "artist": None, "album": "[Unknown Album]",
            "error": None,
        },
    )
    result = import_pipeline._fill_only_simple_download_tags(
        "/fake/dest.flac",
        {"title": "Messy Filename Title", "artist_name": "Parsed Artist", "album_title": "Real Album"},
    )
    # title: file already has a real value → dropped.
    # artist_name: file has no artist at all → filled.
    # album_title: file's album is a placeholder → filled.
    assert result == {"artist_name": "Parsed Artist", "album_title": "Real Album"}


def test_fill_only_simple_download_tags_keeps_all_fields_when_file_is_blank(monkeypatch):
    monkeypatch.setattr(
        import_pipeline, "read_file_tags",
        lambda path: {"title": None, "artist": None, "album": None, "error": None},
    )
    simple_tags = {"title": "Title", "artist_name": "Artist", "album_title": "Album"}
    result = import_pipeline._fill_only_simple_download_tags("/fake/dest.flac", simple_tags)
    assert result == simple_tags


def test_fill_only_simple_download_tags_skips_write_when_file_unreadable(monkeypatch):
    """When the file's current tags can't be determined at all, don't guess
    — skip tagging entirely rather than risk clobbering an unknown value."""
    monkeypatch.setattr(
        import_pipeline, "read_file_tags",
        lambda path: {"error": "Could not read file with Mutagen"},
    )
    result = import_pipeline._fill_only_simple_download_tags(
        "/fake/dest.flac", {"title": "Title", "artist_name": "Artist"},
    )
    assert result == {}


def test_fill_only_simple_download_tags_empty_input_short_circuits(monkeypatch):
    calls = []
    monkeypatch.setattr(import_pipeline, "read_file_tags", lambda path: calls.append(path) or {})
    assert import_pipeline._fill_only_simple_download_tags("/fake/dest.flac", {}) == {}
    assert calls == []   # never even reads the file when there's nothing to fill


def test_post_move_recovery_reconciles_real_destination_without_append_only_replay(
    tmp_path, monkeypatch,
):
    """A failure after the move must not leave a physical DB orphan."""
    destination = tmp_path / "Library" / "Artist" / "Track.flac"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"audio")
    context = {"_final_processed_path": str(destination)}
    calls = []

    import core.acquisition.pipeline_callback as acquisition_callback
    import core.library2.autolink as autolink

    monkeypatch.setattr(
        import_pipeline,
        "record_soulsync_library_entry",
        lambda ctx, artist, album: calls.append(("legacy", artist, album)),
    )
    monkeypatch.setattr(
        autolink,
        "link_download_into_library_v2",
        lambda ctx, **_kwargs: (
            calls.append(("lib2", ctx["_final_processed_path"])) or 123
        ),
    )
    monkeypatch.setattr(
        acquisition_callback,
        "notify_pipeline_import_success",
        lambda ctx: calls.append(("acquisition",)),
    )
    monkeypatch.setattr(
        acquisition_callback,
        "notify_manual_grab_import_success",
        lambda ctx: calls.append(("correlated_grab",)),
    )

    recovered = import_pipeline._recover_moved_file_bookkeeping(
        context,
        {"name": "Artist"},
        {"album_name": "Album"},
    )

    assert recovered is True
    assert context["_post_move_recovered"] is True
    assert calls == [
        ("legacy", {"name": "Artist"}, {"album_name": "Album"}),
        ("lib2", str(destination)),
        ("acquisition",),
        ("correlated_grab",),
    ]


def test_post_move_recovery_requires_a_real_destination(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        import_pipeline,
        "record_soulsync_library_entry",
        lambda *args: calls.append(args),
    )

    recovered = import_pipeline._recover_moved_file_bookkeeping(
        {"_final_processed_path": str(tmp_path / "missing.flac")},
    )

    assert recovered is False
    assert calls == []


def test_reorganize_post_move_recovery_never_registers_a_second_file(
    tmp_path, monkeypatch,
):
    destination = tmp_path / "Transfer" / "Artist" / "Track.flac"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"audio")
    context = {
        "_final_processed_path": str(destination),
        "_library_reorganize": True,
    }
    calls = []
    monkeypatch.setattr(
        import_pipeline,
        "record_soulsync_library_entry",
        lambda *args: calls.append(("legacy", args)),
    )

    recovered = import_pipeline._recover_moved_file_bookkeeping(context)

    assert recovered is True
    assert context["_post_move_recovered"] is True
    assert calls == []


def test_reorganize_completion_skips_download_catalogue_and_events(monkeypatch):
    calls = []
    for name in (
        "record_download_provenance",
        "record_soulsync_library_entry",
        "require_library_v2_registration",
        "emit_track_downloaded",
        "record_library_history_download",
    ):
        monkeypatch.setattr(
            import_pipeline, name,
            lambda *args, _name=name, **kwargs: calls.append(_name),
        )

    ran = import_pipeline._record_completed_import_side_effects(
        {"_library_reorganize": True}, {"name": "Artist"},
        {"album_name": "Album"}, None,
    )

    assert ran is False
    assert calls == []


def test_regular_import_completion_keeps_catalogue_and_events(monkeypatch):
    calls = []
    for name in (
        "record_download_provenance",
        "record_soulsync_library_entry",
        "require_library_v2_registration",
        "emit_track_downloaded",
        "record_library_history_download",
    ):
        monkeypatch.setattr(
            import_pipeline, name,
            lambda *args, _name=name, **kwargs: calls.append(_name),
        )

    ran = import_pipeline._record_completed_import_side_effects(
        {}, {"name": "Artist"}, {"album_name": "Album"}, None,
    )

    assert ran is True
    assert calls == [
        "record_download_provenance",
        "record_soulsync_library_entry",
        "require_library_v2_registration",
        "emit_track_downloaded",
        "record_library_history_download",
    ]


def test_existing_destination_is_not_success_when_library_registration_fails(
    tmp_path, monkeypatch,
):
    destination = tmp_path / "Library" / "Track.flac"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"audio")
    context = {"_final_processed_path": str(destination)}
    monkeypatch.setattr(
        import_pipeline, "_recover_moved_file_bookkeeping", lambda *args: False,
    )

    confirmed = import_pipeline._confirm_existing_file_bookkeeping(context)

    assert confirmed is False
    assert context.get("_pipeline_import_succeeded") is not True
    assert "Library" in context["_context_failure_msg"]


def test_verification_wrapper_handles_simple_download(tmp_path, monkeypatch):
    transfer_root = tmp_path / "Transfer"
    transfer_root.mkdir()
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"audio")

    context_key = "ctx-1"
    task_id = "task-1"
    batch_id = "batch-1"
    context = {
        "search_result": {
            "is_simple_download": True,
            "filename": "Album Folder/source.flac",
            "album": "Album Folder",
        },
        "track_info": {},
        "original_search_result": {},
        "is_album_download": False,
        "task_id": task_id,
        "batch_id": batch_id,
        "_skip_quarantine_check": "acoustid",
    }

    mark_calls = []
    completion_calls = []
    scan_calls = []
    scan_scopes = []
    activity_calls = []
    wishlist_calls = []

    original_matched_context = dict(runtime_state.matched_downloads_context)
    original_download_tasks = dict(runtime_state.download_tasks)
    original_download_batches = dict(runtime_state.download_batches)
    original_processed_ids = set(runtime_state.processed_download_ids)
    original_post_locks = dict(runtime_state.post_process_locks)

    runtime_state.matched_downloads_context.clear()
    runtime_state.download_tasks.clear()
    runtime_state.download_batches.clear()
    runtime_state.processed_download_ids.clear()
    runtime_state.post_process_locks.clear()

    runtime = types.SimpleNamespace(
        automation_engine=None,
        on_download_completed=lambda batch, task, success: completion_calls.append((batch, task, success)),
        web_scan_manager=types.SimpleNamespace(
            request_scan=lambda reason, scope="full": (scan_calls.append(reason),
                                                       scan_scopes.append(scope))),
        repair_worker=None,
    )

    fake_acoustid = types.ModuleType("core.acoustid_verification")
    fake_acoustid.AcoustIDVerification = _FakeAcoustidVerifier
    fake_acoustid.VerificationResult = types.SimpleNamespace(FAIL="FAIL")

    monkeypatch.setitem(sys.modules, "core.acoustid_verification", fake_acoustid)
    # The integrity layer would reject these 5-byte fixture files; bypass
    # it since these tests cover plumbing (notification + metadata_runtime
    # forwarding), not integrity behavior.
    from core.imports.file_integrity import IntegrityResult
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks={"size_bytes": 5, "actual_length_s": 0}))
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: _Config(str(transfer_root)))
    monkeypatch.setattr(import_pipeline, "add_activity_item", lambda *args, **kwargs: activity_calls.append((args, kwargs)))
    monkeypatch.setattr(import_pipeline, "emit_track_downloaded", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "record_library_history_download", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "record_download_provenance", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "check_and_remove_from_wishlist",
                        lambda context, **kw: wishlist_calls.append((dict(context), kw)))
    monkeypatch.setattr(import_pipeline, "_mark_task_completed", lambda task, track_info: mark_calls.append((task, track_info)))
    monkeypatch.setattr(import_pipeline.threading, "Thread", _ImmediateThread)
    check_events = []
    monkeypatch.setattr(
        import_pipeline,
        "_journal_pipeline_check",
        lambda _context, **event: check_events.append(event) or True,
    )

    runtime_state.matched_downloads_context[context_key] = context
    runtime_state.download_tasks[task_id] = {"track_info": {}, "status": "running"}

    try:
        import_pipeline.post_process_matched_download_with_verification(
            context_key,
            context,
            str(source_path),
            task_id,
            batch_id,
            runtime,
        )

        expected_path = transfer_root / "Album Folder" / "source.flac"
        assert expected_path.exists()
        assert not source_path.exists()
        assert context["_simple_download_completed"] is True
        assert context["_final_path"] == str(expected_path)
        assert mark_calls == [(task_id, {})]
        assert completion_calls == [(batch_id, task_id, True)]
        assert context_key not in runtime_state.matched_downloads_context
        assert scan_calls == ["Simple download completed"]
        assert scan_scopes == ["downloads"]   # only the changed folders (#1978)
        assert wishlist_calls
        _wl_context, _wl_kwargs = wishlist_calls[0]
        assert _wl_context["search_result"]["is_simple_download"] is True
        # #1289: the removal is handed the library path the file actually landed
        # at, so its guard can prove the request was satisfied.
        assert _wl_kwargs["published_path"] == str(expected_path)
        assert activity_calls
        acoustic = [
            event for event in check_events if event["check"] == "acoustic_id"
        ]
        assert len(acoustic) == 1
        assert acoustic[0]["status"] == "skipped"
        assert acoustic[0]["reason_code"] == "user_override"
        assert acoustic[0]["actor"] == "user"
        assert context["_acoustid_result"] == "skip"
    finally:
        runtime_state.matched_downloads_context.clear()
        runtime_state.matched_downloads_context.update(original_matched_context)
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks.update(original_download_tasks)
        runtime_state.download_batches.clear()
        runtime_state.download_batches.update(original_download_batches)
        runtime_state.processed_download_ids.clear()
        runtime_state.processed_download_ids.update(original_processed_ids)
        runtime_state.post_process_locks.clear()
        runtime_state.post_process_locks.update(original_post_locks)


def test_post_process_matched_download_forwards_separate_metadata_runtime(tmp_path, monkeypatch):
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"audio")
    target_path = tmp_path / "Album Folder" / "track.flac"

    runtime = types.SimpleNamespace(
        automation_engine=None,
        on_download_completed=None,
        web_scan_manager=None,
        repair_worker=None,
    )
    metadata_runtime = types.SimpleNamespace(marker="metadata-runtime")
    seen = {}

    monkeypatch.setattr(import_pipeline, "config_manager", types.SimpleNamespace(
        get=lambda key, default=None: {
            "post_processing.replaygain_enabled": False,
            "lossy_copy.enabled": False,
            "lossy_copy.delete_original": False,
            "import.replace_lower_quality": False,
            "soulseek.download_path": str(tmp_path / "downloads"),
        }.get(key, default)
    ))
    monkeypatch.setattr(import_pipeline, "normalize_import_context", lambda context: context)
    monkeypatch.setattr(import_pipeline, "get_import_track_info", lambda context: {"_playlist_folder_mode": True, "_playlist_name": "Playlist"})
    monkeypatch.setattr(import_pipeline, "get_import_original_search", lambda context: {"title": "Track", "album": "Album"})
    monkeypatch.setattr(import_pipeline, "get_import_context_artist", lambda context: {"name": "Artist"})
    monkeypatch.setattr(import_pipeline, "get_import_has_clean_metadata", lambda context: True)
    monkeypatch.setattr(
        import_pipeline,
        "build_import_album_info",
        lambda context, force_album=False: {
            "is_album": True,
            "album_name": "Album",
            "track_number": 1,
            "disc_number": 1,
            "clean_track_name": "Track",
            "source": "spotify",
        },
    )
    monkeypatch.setattr(import_pipeline, "resolve_album_group", lambda artist_context, album_info, original_album: album_info["album_name"])
    monkeypatch.setattr(import_pipeline, "get_import_clean_title", lambda *args, **kwargs: "Track")
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda file_path, **_k: "")
    monkeypatch.setattr(import_pipeline, "check_flac_bit_depth", lambda *args, **kwargs: None)
    # Bypass integrity check — the 5-byte fixture would fail it; this test
    # exercises the metadata-runtime forwarding path, not file integrity.
    from core.imports.file_integrity import IntegrityResult
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks={}))
    monkeypatch.setattr(import_pipeline, "build_final_path_for_track", lambda *args, **kwargs: (str(target_path), None))

    def _capture_enhance(file_path, context, artist, album_info, runtime=None):
        seen["runtime"] = runtime
        return True

    monkeypatch.setattr(import_pipeline, "enhance_file_metadata", _capture_enhance)
    monkeypatch.setattr(import_pipeline, "safe_move_file", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "download_cover_art", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "generate_lrc_file", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "downsample_hires_flac", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "create_lossy_copy", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "cleanup_empty_directories", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "emit_track_downloaded", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "record_library_history_download", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "record_download_provenance", lambda *args, **kwargs: None)
    library_calls = []

    def _record_library(context, artist_context, album_info):
        library_calls.append((context, artist_context, album_info))

    monkeypatch.setattr(import_pipeline, "record_soulsync_library_entry", _record_library)
    monkeypatch.setattr(import_pipeline, "check_and_remove_from_wishlist", lambda *args, **kwargs: None)

    context = {
        "track_info": {"_playlist_folder_mode": True, "_playlist_name": "Playlist"},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": False,
    }

    import_pipeline.post_process_matched_download(
        "ctx-1",
        context,
        str(source_path),
        runtime,
        metadata_runtime=metadata_runtime,
    )

    assert seen["runtime"] is metadata_runtime
    assert len(library_calls) == 1
    assert library_calls[0][2]["album_name"] == "Album"


# ---------------------------------------------------------------------------
# §16.3(a) scan-order track-number fallback must only fire for genuine
# album-bundle downloads (files staged into one directory dedicated to that
# album). A plain/non-bundle download lands in a SHARED flat directory that
# can hold unrelated in-flight downloads at the same time — applying the
# fallback there would compute a track's position among files from a
# different download entirely.
# ---------------------------------------------------------------------------

def _wire_post_process_common(monkeypatch, tmp_path, target_path, *, track_number, is_album_download, album_name="Album", is_album=None):
    monkeypatch.setattr(import_pipeline, "config_manager", types.SimpleNamespace(
        get=lambda key, default=None: {
            "post_processing.replaygain_enabled": False,
            "lossy_copy.enabled": False,
            "lossy_copy.delete_original": False,
            "import.replace_lower_quality": False,
            "soulseek.download_path": str(tmp_path / "downloads"),
        }.get(key, default)
    ))
    monkeypatch.setattr(import_pipeline, "normalize_import_context", lambda context: context)
    monkeypatch.setattr(import_pipeline, "transfer_root_for_context",
                        lambda context: str(tmp_path / "Transfer"))
    monkeypatch.setattr(import_pipeline, "get_import_track_info", lambda context: {})
    monkeypatch.setattr(import_pipeline, "get_import_original_search", lambda context: {"title": "Track", "album": "Album"})
    monkeypatch.setattr(import_pipeline, "get_import_context_artist", lambda context: {"name": "Artist"})
    monkeypatch.setattr(import_pipeline, "get_import_has_clean_metadata", lambda context: True)
    monkeypatch.setattr(
        import_pipeline,
        "build_import_album_info",
        lambda context, force_album=False: {
            "is_album": is_album_download if is_album is None else is_album,
            "album_name": album_name,
            "track_number": track_number,
            "disc_number": 1,
            "clean_track_name": "Track",
            "source": "unknown",
        },
    )
    monkeypatch.setattr(import_pipeline, "resolve_album_group", lambda artist_context, album_info, original_album: album_info["album_name"])
    monkeypatch.setattr(import_pipeline, "get_import_clean_title", lambda *args, **kwargs: "Track")
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda file_path, **_k: "")
    monkeypatch.setattr(import_pipeline, "check_flac_bit_depth", lambda *args, **kwargs: None)
    from core.imports.file_integrity import IntegrityResult
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks={}))
    monkeypatch.setattr(import_pipeline, "build_final_path_for_track", lambda *args, **kwargs: (str(target_path), None))
    monkeypatch.setattr(import_pipeline, "enhance_file_metadata", lambda *args, **kwargs: True)
    monkeypatch.setattr(import_pipeline, "safe_move_file", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "download_cover_art", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "generate_lrc_file", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "downsample_hires_flac", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "create_lossy_copy", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "cleanup_empty_directories", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "emit_track_downloaded", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "record_library_history_download", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "record_download_provenance", lambda *args, **kwargs: None)
    monkeypatch.setattr(import_pipeline, "check_and_remove_from_wishlist", lambda *args, **kwargs: None)
    library_calls = []
    monkeypatch.setattr(import_pipeline, "record_soulsync_library_entry",
                        lambda context, artist_context, album_info: library_calls.append(album_info))
    return library_calls


def test_replacement_move_failure_keeps_existing_library_file(tmp_path, monkeypatch):
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"new audio")
    target_path = tmp_path / "Library" / "track.flac"
    target_path.parent.mkdir()
    target_path.write_bytes(b"known good audio")
    _wire_post_process_common(
        monkeypatch, tmp_path, target_path, track_number=1, is_album_download=True,
    )
    monkeypatch.setattr(import_pipeline, "_replacement_length_is_safe", lambda *_args: True)

    def fail_move(_src, _dst):
        assert target_path.read_bytes() == b"known good audio"
        raise OSError("injected move failure")

    monkeypatch.setattr(import_pipeline, "safe_move_file", fail_move)
    context = {
        "track_info": {},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": True,
    }
    runtime = types.SimpleNamespace(
        automation_engine=None, on_download_completed=None,
        web_scan_manager=None, repair_worker=None,
    )

    import_pipeline.post_process_matched_download(
        "replacement-failure", context, str(source_path), runtime,
    )

    assert source_path.read_bytes() == b"new audio"
    assert target_path.read_bytes() == b"known good audio"
    assert "injected move failure" in context["_context_failure_msg"]
    assert context.get("_pipeline_import_succeeded") is not True


class _UpgradeDatabase:
    class _Connection:
        def close(self):
            pass

    def _get_connection(self):
        return self._Connection()


def _wire_server_upgrade(monkeypatch, context, old_path, decision):
    from core.imports.upgrade_intent import attach_upgrade_intent, issue_upgrade_intent

    attach_upgrade_intent(
        context, issue_upgrade_intent(decision.track_id, origin="test"))
    snapshot = import_pipeline._UpgradeSnapshot(
        track_id=decision.track_id,
        primary_id=1,
        primary_path=str(old_path),
        primary_resolved_path=str(old_path),
        profile={},
        profile_fingerprint="profile",
    )
    monkeypatch.setattr(import_pipeline, "_load_upgrade_snapshot", lambda _track_id: snapshot)
    monkeypatch.setattr(
        import_pipeline, "_prepare_upgrade_artifact",
        lambda path, _context, _profile: (path, []),
    )
    monkeypatch.setattr(import_pipeline, "_decide_snapshot_upgrade", lambda *_args: decision)
    monkeypatch.setattr(import_pipeline, "_upgrade_snapshot_still_current", lambda _snapshot: True)


def test_verified_cross_format_upgrade_retires_exactly_the_previous_file(
    tmp_path, monkeypatch,
):
    from core.library2.quality_eval import UpgradeDecision

    source_path = tmp_path / "incoming.flac"
    source_path.write_bytes(b"new flac")
    old_path = tmp_path / "Library" / "track.mp3"
    old_path.parent.mkdir()
    old_path.write_bytes(b"old mp3")
    target_path = old_path.with_suffix(".flac")
    _wire_post_process_common(
        monkeypatch, tmp_path, target_path, track_number=1, is_album_download=True)
    monkeypatch.setattr(import_pipeline.time, "sleep", lambda _seconds: None)
    decision = UpgradeDecision(
        True, True, "upgrade", 9, profile_id=1,
        existing_path=str(old_path), existing_resolved_path=str(old_path),
    )

    def move(src, dst):
        target_path.parent.mkdir(parents=True, exist_ok=True)
        import os
        os.replace(src, dst)

    monkeypatch.setattr(import_pipeline, "safe_move_file", move)
    context = {
        "track_info": {"source_info": {"upgrade_check": True, "lib2_track_id": 9}},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": True,
        "_skip_quarantine_check": "acoustid",
    }
    _wire_server_upgrade(monkeypatch, context, old_path, decision)
    # what the release measured is kept for its other songs (#3175)
    noted = []
    monkeypatch.setattr(import_pipeline, "_note_measured_release", noted.append)
    runtime = types.SimpleNamespace(
        automation_engine=None, on_download_completed=None,
        web_scan_manager=None, repair_worker=None,
    )

    import_pipeline.post_process_matched_download(
        "verified-upgrade", context, str(source_path), runtime)

    assert noted == [context]
    assert target_path.read_bytes() == b"new flac"
    assert not old_path.exists()
    assert not source_path.exists()
    assert context["_replaced_file_paths"] == [str(old_path)]
    # replaced, not destroyed: the old file waits in the deleted-files folder
    assert list((tmp_path / "Transfer" / ".deleted").rglob("track.mp3"))


def test_cross_format_upgrade_rolls_back_when_previous_file_cannot_be_retired(
    tmp_path, monkeypatch,
):
    from core.library2.quality_eval import UpgradeDecision

    source_path = tmp_path / "incoming.flac"
    source_path.write_bytes(b"new flac")
    old_path = tmp_path / "Library" / "track.mp3"
    old_path.parent.mkdir()
    old_path.write_bytes(b"old mp3")
    target_path = old_path.with_suffix(".flac")
    _wire_post_process_common(
        monkeypatch, tmp_path, target_path, track_number=1, is_album_download=True)
    monkeypatch.setattr(import_pipeline.time, "sleep", lambda _seconds: None)
    decision = UpgradeDecision(
        True, True, "upgrade", 9, profile_id=1,
        existing_path=str(old_path), existing_resolved_path=str(old_path),
    )

    import os
    monkeypatch.setattr(import_pipeline, "safe_move_file", os.replace)
    def fail_old_retirement(path, _reason, _context):
        raise OSError("library read-only")

    monkeypatch.setattr(import_pipeline, "_retire_replaced_library_file", fail_old_retirement)
    context = {
        "track_info": {"source_info": {"upgrade_check": True, "lib2_track_id": 9}},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": True,
        "_skip_quarantine_check": "acoustid",
    }
    _wire_server_upgrade(monkeypatch, context, old_path, decision)
    runtime = types.SimpleNamespace(
        automation_engine=None, on_download_completed=None,
        web_scan_manager=None, repair_worker=None,
    )

    import_pipeline.post_process_matched_download(
        "rollback-upgrade", context, str(source_path), runtime)

    assert old_path.read_bytes() == b"old mp3"
    assert source_path.read_bytes() == b"new flac"
    assert not target_path.exists()
    assert "Could not retire previous upgrade file" in context["_context_failure_msg"]
    assert context.get("_replaced_file_paths") is None


def test_rejected_upgrade_keeps_old_and_incoming_when_quarantine_fails(
    tmp_path, monkeypatch,
):
    from core.library2.quality_eval import UpgradeDecision

    source_path = tmp_path / "incoming.mp3"
    source_path.write_bytes(b"same quality")
    old_path = tmp_path / "Library" / "track.mp3"
    old_path.parent.mkdir()
    old_path.write_bytes(b"known good")
    _wire_post_process_common(
        monkeypatch, tmp_path, old_path, track_number=1, is_album_download=True)
    monkeypatch.setattr(import_pipeline.time, "sleep", lambda _seconds: None)
    decision = UpgradeDecision(
        True, False, "not strictly better", 9, profile_id=1,
        existing_path=str(old_path), existing_resolved_path=str(old_path),
    )
    monkeypatch.setattr(
        import_pipeline, "move_to_quarantine",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("quarantine offline")),
    )
    context = {
        "track_info": {"source_info": {"upgrade_check": True, "lib2_track_id": 9}},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": True,
        "_skip_quarantine_check": "acoustid",
    }
    _wire_server_upgrade(monkeypatch, context, old_path, decision)
    runtime = types.SimpleNamespace(
        automation_engine=None, on_download_completed=None,
        web_scan_manager=None, repair_worker=None,
    )

    import_pipeline.post_process_matched_download(
        "rejected-upgrade", context, str(source_path), runtime)

    assert old_path.read_bytes() == b"known good"
    assert source_path.read_bytes() == b"same quality"
    assert context["_upgrade_rejected"] is True
    assert "not strictly better" in context["_upgrade_failure_msg"]


def test_scan_order_fallback_used_for_album_bundle_download(tmp_path, monkeypatch):
    """A genuine album-bundle download (files staged into one directory
    dedicated to this album) with no per-track number from any source
    SHOULD use the scan-order fallback instead of collapsing to track 1."""
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"audio")
    target_path = tmp_path / "Album Folder" / "track.flac"

    library_calls = _wire_post_process_common(
        monkeypatch, tmp_path, target_path, track_number=0, is_album_download=True)
    import core.imports.track_number as track_number_module
    monkeypatch.setattr(track_number_module, "track_number_from_directory_order",
                        lambda file_path: 7)

    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {
        "track_info": {},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": True,
    }
    import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)

    assert library_calls[0]["track_number"] == 7


def test_scan_order_fallback_not_used_for_plain_download(tmp_path, monkeypatch):
    """A plain (non-bundle) download lands in a SHARED flat directory that
    can hold unrelated in-flight downloads at the same time — the
    scan-order fallback must NOT be attempted there, since it would compute
    a position among files from a different download entirely. Falls back
    to the old constant-1 default instead."""
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"audio")
    target_path = tmp_path / "Album Folder" / "track.flac"

    library_calls = _wire_post_process_common(
        monkeypatch, tmp_path, target_path, track_number=0, is_album_download=False)
    import core.imports.track_number as track_number_module
    fallback_calls = []
    monkeypatch.setattr(
        track_number_module, "track_number_from_directory_order",
        lambda file_path: fallback_calls.append(file_path) or 7,
    )

    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {
        "track_info": {},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": False,
    }
    import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)

    assert fallback_calls == []
    assert library_calls[0]["track_number"] == 0


def test_unknown_compilation_track_number_does_not_claim_first_position(tmp_path, monkeypatch):
    source_path = tmp_path / "Omricon.mp3"
    source_path.write_bytes(b"audio")
    library_calls = _wire_post_process_common(
        monkeypatch, tmp_path, tmp_path / "Omricon.mp3",
        track_number=0, is_album_download=True,
    )
    import core.imports.track_number as track_number_module
    monkeypatch.setattr(track_number_module, "track_number_from_directory_order", lambda path: None)
    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {
        "album": {"name": "Magnatron 2.0", "album_type": "compilation"},
        "track_info": {"name": "Omricon"},
        "original_search_result": {"title": "Omricon"},
        "is_album_download": True,
    }

    import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)

    assert library_calls[0]["track_number"] == 0


# ---------------------------------------------------------------------------
# The duration reference a deliberately-preferred version is measured against
# ---------------------------------------------------------------------------

def _run_with_duration(tmp_path, monkeypatch, context_extra):
    """Post-process one file and report the expected duration the integrity
    check was handed."""
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"audio")
    target_path = tmp_path / "Album Folder" / "track.flac"
    _wire_post_process_common(
        monkeypatch, tmp_path, target_path, track_number=1, is_album_download=False)
    # the source says 3:20; the extended mix we went and fetched runs 6:20
    monkeypatch.setattr(import_pipeline, "get_import_track_info",
                        lambda context: {"duration_ms": 200_000})

    from core.imports.file_integrity import IntegrityResult
    seen = []

    def _capture(path, expected_ms, **_kw):
        seen.append(expected_ms)
        return IntegrityResult(ok=True, checks={})

    monkeypatch.setattr(import_pipeline, "check_audio_integrity", _capture)

    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {"track_info": {}, "original_search_result": {"title": "Track", "album": "Album"}}
    context.update(context_extra)
    import_pipeline.post_process_matched_download("ctx", context, str(source_path), runtime)
    return seen


def test_an_ordinary_download_is_measured_against_the_source(tmp_path, monkeypatch):
    assert _run_with_duration(tmp_path, monkeypatch, {}) == [200_000]


def test_a_preferred_version_is_measured_against_the_peers_length(tmp_path, monkeypatch):
    """Settings → prefer a version. The file is a different recording on
    purpose, so the source's 3:20 describes the other cut — measuring against it
    quarantines every file the setting went and found. The download stamps the
    length the peer advertised, which still catches a truncated transfer.

    This pins the WIRING. The reference itself is decided by
    ``duration_reference_for_context`` and unit-tested in
    tests/test_preferred_version.py; without this the pipeline could stop
    calling it and every one of those tests would still pass."""
    seen = _run_with_duration(tmp_path, monkeypatch, {
        '_preferred_version_taken': 'extended',
        '_preferred_version_duration_ms': 380_000,
    })
    assert seen == [380_000]


def test_a_preferred_version_with_no_advertised_length_skips_the_leg(tmp_path, monkeypatch):
    """The peer advertised nothing, so there is no honest reference. Skip the
    duration leg rather than guess — size and parse legs still run."""
    seen = _run_with_duration(tmp_path, monkeypatch, {
        '_preferred_version_taken': 'extended',
        '_preferred_version_duration_ms': None,
    })
    assert seen == [None]


# ---------------------------------------------------------------------------
# Quarantine entry-id propagation through the verification wrapper
# (the wrapper pops task_id out of context, so _mark_task_quarantined can't
# write to the task directly — it stashes on context and the wrapper applies it)
# ---------------------------------------------------------------------------

def test_quality_gate_runs_before_acoustid(tmp_path, monkeypatch):
    """The quality check must run BEFORE AcoustID: a wrong-quality file is
    quarantined with trigger='quality' and AcoustID is never fingerprinted (so
    quality is known on every quarantine entry, and no wasted AcoustID call)."""
    src = tmp_path / "source.flac"
    src.write_bytes(b"fLaC")

    # Reach the quality gate: bypass integrity + silence guards.
    from core.imports.file_integrity import IntegrityResult
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks={}))
    monkeypatch.setattr(import_pipeline, "detect_broken_audio", lambda *_a, **_kw: None)

    # Wrong quality → rejection.
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda fp, **_k: "FLAC 16bit/44.1kHz")
    monkeypatch.setattr(import_pipeline, "check_quality_target", lambda fp, ctx: "Quality mismatch: FLAC 16bit")

    triggers = []
    monkeypatch.setattr(import_pipeline, "move_to_quarantine",
                        lambda fp, ctx, reason, eng, trigger=None: triggers.append(trigger) or "/q/x.flac.quarantined")
    monkeypatch.setattr(import_pipeline, "_mark_task_quarantined", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "_requeue_quarantined_task_for_retry", lambda *a, **k: False)
    journal = []
    monkeypatch.setattr(
        import_pipeline,
        "_journal_pipeline_check",
        lambda _context, **event: journal.append(event) or True,
    )

    # Spy: AcoustID must NOT be constructed when quality already rejected.
    acoustid_constructed = []
    fake_mod = types.SimpleNamespace(
        AcoustIDVerification=lambda *a, **k: acoustid_constructed.append(True),
        VerificationResult=types.SimpleNamespace(FAIL="fail"),
    )
    monkeypatch.setitem(sys.modules, "core.acoustid_verification", fake_mod)

    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {"track_info": {}, "task_id": None, "batch_id": None}

    import_pipeline.post_process_matched_download("ctx", context, str(src), runtime)

    assert triggers == ["quality"]            # quarantined for quality
    assert acoustid_constructed == []         # AcoustID never ran
    assert context.get("_audio_quality") == "FLAC 16bit/44.1kHz"  # recorded for the sidecar
    assert [(event["check"], event["status"], event["reason_code"])
            for event in journal] == [
        ("quality", "failed", "quality_not_allowed"),
        ("acoustic_id", "not_run", "blocked_by_quality"),
    ]


def test_mark_task_quarantined_stashes_entry_id_when_task_id_absent():
    ctx = {}  # wrapper popped task_id before the inner pipeline ran
    import_pipeline._mark_task_quarantined(ctx, "/q/20260514_120000_song.flac.quarantined")
    assert ctx["_quarantine_entry_id"] == "20260514_120000_song"


def test_mark_task_quarantined_sets_on_task_and_stashes_when_present():
    original = dict(runtime_state.download_tasks)
    try:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks["t1"] = {"status": "running"}
        ctx = {"task_id": "t1"}
        import_pipeline._mark_task_quarantined(ctx, "/q/20260514_120000_song.flac.quarantined")
        assert runtime_state.download_tasks["t1"]["quarantine_entry_id"] == "20260514_120000_song"
        assert ctx["_quarantine_entry_id"] == "20260514_120000_song"
    finally:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks.update(original)


def test_mark_task_quarantined_noop_without_path():
    ctx = {"task_id": "t1"}
    import_pipeline._mark_task_quarantined(ctx, None)
    assert "_quarantine_entry_id" not in ctx


def test_verification_wrapper_applies_quarantine_entry_id_on_integrity_failure(monkeypatch):
    # End-to-end of the fix: the inner pipeline (mocked) quarantines on
    # integrity failure and — because the wrapper popped task_id — stashes the
    # entry id on context. The wrapper must apply it to the real task so the UI
    # can manage the quarantined file.
    task_id, batch_id, context_key = "qtask-1", "qbatch-1", "qctx-1"
    context = {"track_info": {}, "task_id": task_id, "batch_id": batch_id}

    def _fake_inner(ck, ctx, fp, runtime, metadata_runtime=None):
        ctx["_integrity_failure_msg"] = "Duration mismatch: file is 231.0s, expected 271.0s"
        ctx["_quarantine_entry_id"] = "20260514_120000_song"

    monkeypatch.setattr(import_pipeline, "post_process_matched_download", _fake_inner)

    original = dict(runtime_state.download_tasks)
    original_ctx = dict(runtime_state.matched_downloads_context)
    try:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks[task_id] = {"track_info": {}, "status": "running"}
        runtime_state.matched_downloads_context.clear()
        runtime_state.matched_downloads_context[context_key] = context

        completion = []
        runtime = types.SimpleNamespace(
            automation_engine=None,
            on_download_completed=lambda b, t, success: completion.append((b, t, success)),
            web_scan_manager=None,
            repair_worker=None,
        )
        import_pipeline.post_process_matched_download_with_verification(
            context_key, context, "/tmp/source.flac", task_id, batch_id, runtime,
        )

        t = runtime_state.download_tasks[task_id]
        assert t["status"] == "failed"
        assert t["error_message"] == "File integrity check failed: Duration mismatch: file is 231.0s, expected 271.0s"
        assert t["quarantine_entry_id"] == "20260514_120000_song"  # the fix
        assert completion == [(batch_id, task_id, False)]
    finally:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks.update(original)
        runtime_state.matched_downloads_context.clear()
        runtime_state.matched_downloads_context.update(original_ctx)


def test_verification_wrapper_persists_final_path_for_playback_queue(tmp_path, monkeypatch):
    """A completed playback-prefetch task must expose its imported path.

    The queue status endpoint only turns a ``missing`` player row into a ready
    row when ``final_file_path`` is present.  The verification wrapper owns
    task completion, so it must copy the path produced by the inner importer.
    """
    task_id, batch_id, context_key = "play-task", "play-batch", "play-context"
    final_path = tmp_path / "Library" / "Artist" / "Album" / "01 - Track.flac"
    final_path.parent.mkdir(parents=True)
    final_path.write_bytes(b"audio")
    context = {
        "track_info": {"name": "Track"},
        "task_id": task_id,
        "batch_id": batch_id,
    }

    def _fake_inner(_key, inner_context, _source, _runtime, metadata_runtime=None):
        inner_context["_final_processed_path"] = str(final_path)
        # On this branch a file on disk is only half an import: the wrapper
        # refuses to report success unless the inner pipeline set this after a
        # strict Library-v2 registration (L2-002). A stub that skips it is
        # standing in for a FAILED import, not a completed one.
        inner_context["_pipeline_import_succeeded"] = True

    monkeypatch.setattr(import_pipeline, "post_process_matched_download", _fake_inner)

    original_tasks = dict(runtime_state.download_tasks)
    original_contexts = dict(runtime_state.matched_downloads_context)
    try:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks[task_id] = {
            "track_info": context["track_info"],
            "status": "post_processing",
            "playlist_id": "playback_queue",
        }
        runtime_state.matched_downloads_context.clear()
        runtime_state.matched_downloads_context[context_key] = context
        completion = []
        runtime = types.SimpleNamespace(
            automation_engine=None,
            on_download_completed=lambda b, t, success: completion.append((b, t, success)),
            web_scan_manager=None,
            repair_worker=None,
        )

        import_pipeline.post_process_matched_download_with_verification(
            context_key,
            context,
            "/downloads/Artist - Track.flac",
            task_id,
            batch_id,
            runtime,
        )

        task = runtime_state.download_tasks[task_id]
        assert task["status"] == "completed"
        assert task["final_file_path"] == str(final_path)
        assert completion == [(batch_id, task_id, True)]
    finally:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks.update(original_tasks)
        runtime_state.matched_downloads_context.clear()
        runtime_state.matched_downloads_context.update(original_contexts)


# ---------------------------------------------------------------------------
# Next-best-candidate retry on AcoustID / integrity quarantine. When a
# verification or integrity check quarantines the wrong/broken file, the wrapper
# asks the monitor to re-run the worker on the next candidate (skipping the bad
# source) instead of failing the task outright.
# ---------------------------------------------------------------------------

def _wire_retry_engine(monkeypatch):
    """Wire monitor's retry globals to capture the worker re-submission."""
    import core.downloads.monitor as monitor

    submitted = []

    class _Exec:
        def submit(self, fn, *args):
            submitted.append(args)

    monkeypatch.setattr(monitor, "missing_download_executor", _Exec())
    monkeypatch.setattr(monitor, "_download_track_worker", lambda task_id, batch_id: None)
    monkeypatch.setattr(monitor, "MAX_QUARANTINE_RETRIES", 5)

    # Pin the retry toggle ON instead of reading the runner's ambient config —
    # CI's fresh default config vs a dev's lived-in config.json must not
    # decide whether these tests pass (they did: 7 failures, CI-only).
    real_get = monitor.config_manager.get

    def _pinned_get(key, default=None):
        if key == "post_processing.retry_next_candidate_on_mismatch":
            return True
        return real_get(key, default)

    monkeypatch.setattr(monitor.config_manager, "get", _pinned_get)
    return submitted


def _patch_config(monkeypatch, overrides):
    """Override specific config keys for the monitor's config_manager reads."""
    import core.downloads.monitor as monitor

    real_get = monitor.config_manager.get

    def fake_get(key, default=None):
        if key in overrides:
            return overrides[key]
        return real_get(key, default)

    monkeypatch.setattr(monitor.config_manager, "get", fake_get)


def _run_wrapper_with_quarantine(monkeypatch, flag_setter, task_extra=None):
    task_id, batch_id, context_key = "rtask", "rbatch", "rctx"
    context = {"track_info": {}, "task_id": task_id, "batch_id": batch_id}

    monkeypatch.setattr(import_pipeline, "post_process_matched_download", flag_setter)

    original = dict(runtime_state.download_tasks)
    original_ctx = dict(runtime_state.matched_downloads_context)
    try:
        runtime_state.download_tasks.clear()
        task = {
            "track_info": {}, "status": "downloading",
            "username": "hifi", "filename": "123||A - B", "used_sources": set(),
        }
        if task_extra:
            task.update(task_extra)
        runtime_state.download_tasks[task_id] = task
        runtime_state.matched_downloads_context.clear()
        runtime_state.matched_downloads_context[context_key] = context

        completion = []
        runtime = types.SimpleNamespace(
            automation_engine=None,
            on_download_completed=lambda b, t, success: completion.append((b, t, success)),
            web_scan_manager=None,
            repair_worker=None,
        )
        import_pipeline.post_process_matched_download_with_verification(
            context_key, context, "/tmp/source.flac", task_id, batch_id, runtime,
        )
        return dict(runtime_state.download_tasks[task_id]), completion, context_key
    finally:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks.update(original)
        runtime_state.matched_downloads_context.clear()
        runtime_state.matched_downloads_context.update(original_ctx)


def test_acoustid_mismatch_requeues_next_candidate(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)

    def _fake_inner(ck, ctx, fp, runtime, metadata_runtime=None):
        ctx["_acoustid_quarantined"] = True
        ctx["_acoustid_failure_msg"] = "wrong song"

    task, completion, context_key = _run_wrapper_with_quarantine(monkeypatch, _fake_inner)

    # Task goes back to searching for the next candidate — NOT failed.
    assert task["status"] == "searching"
    assert task["quarantine_retry_count"] == 1
    # The quarantined source is flagged so the re-run won't re-pick it.
    assert "hifi_123||A - B" in task["used_sources"]
    # Stale download identity cleared; worker re-submitted; no batch failure.
    assert "download_id" not in task and "username" not in task
    assert submitted == [("rtask", "rbatch")]
    assert completion == []
    # Old context cleaned up (the re-run builds a fresh one for the new pick).
    assert context_key not in runtime_state.matched_downloads_context


def test_a_file_acoustid_was_not_asked_about_burns_no_candidate(monkeypatch):
    """the outage isn't the file's fault, and the next one could be asked about
    just as little: it waits for the person, and nothing blocks it for later"""
    submitted = _wire_retry_engine(monkeypatch)
    blocked = []
    monkeypatch.setattr(import_pipeline, "_record_failed_download_blocklist", lambda *a: blocked.append(a))

    def _fake_inner(ck, ctx, fp, runtime, metadata_runtime=None):
        ctx["_acoustid_quarantined"] = ctx["_acoustid_not_asked"] = True
        ctx["_acoustid_failure_msg"] = "AcoustID could not be asked"
        ctx["_quarantine_entry_id"] = "entry-1"

    task, completion, _ = _run_wrapper_with_quarantine(monkeypatch, _fake_inner)
    assert task["status"] == "failed" and task["quarantine_entry_id"] == "entry-1"
    assert submitted == [] and blocked == []
    assert completion == [("rbatch", "rtask", False)]


def test_requeue_flags_quarantine_retry_for_cached_first(monkeypatch):
    _wire_retry_engine(monkeypatch)

    def _fake_inner(ck, ctx, fp, runtime, metadata_runtime=None):
        ctx["_acoustid_quarantined"] = True
        ctx["_acoustid_failure_msg"] = "wrong song"

    task, _, _ = _run_wrapper_with_quarantine(monkeypatch, _fake_inner)

    # The re-run is flagged so the worker walks cached candidates before
    # re-searching (cached-first), rather than re-running the full search.
    assert task["_quarantine_retry"] is True


def test_integrity_mismatch_requeues_next_candidate(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)

    def _fake_inner(ck, ctx, fp, runtime, metadata_runtime=None):
        ctx["_integrity_failure_msg"] = "Duration mismatch: file is 231.0s, expected 271.0s"

    task, completion, _ = _run_wrapper_with_quarantine(monkeypatch, _fake_inner)

    assert task["status"] == "searching"
    assert task["quarantine_retry_count"] == 1
    assert submitted == [("rtask", "rbatch")]
    assert completion == []


def test_manual_pick_does_not_requeue_on_mismatch(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)

    def _fake_inner(ck, ctx, fp, runtime, metadata_runtime=None):
        ctx["_integrity_failure_msg"] = "Duration mismatch"

    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _fake_inner, task_extra={"_user_manual_pick": True},
    )

    # User explicitly chose this file — fail it, don't silently swap.
    assert task["status"] == "failed"
    assert submitted == []
    assert completion == [("rbatch", "rtask", False)]


def test_retry_budget_exhausted_fails_task(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    import core.downloads.monitor as monitor
    monkeypatch.setattr(monitor, "MAX_QUARANTINE_RETRIES", 2)

    def _fake_inner(ck, ctx, fp, runtime, metadata_runtime=None):
        ctx["_acoustid_quarantined"] = True
        ctx["_acoustid_failure_msg"] = "wrong song"

    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _fake_inner, task_extra={"quarantine_retry_count": 2},
    )

    # Cap reached — fall through to normal failure handling.
    assert task["status"] == "failed"
    assert submitted == []
    assert completion == [("rbatch", "rtask", False)]


def _acoustid_quarantine(ck, ctx, fp, runtime, metadata_runtime=None):
    ctx["_acoustid_quarantined"] = True
    ctx["_acoustid_failure_msg"] = "wrong song"


def test_exhaustive_mode_uses_per_source_budget(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    # query_count=2 → budget for source 'hifi' = 2 * 5 = 10; first failure retries.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine, task_extra={"query_count": 2},
    )

    assert task["status"] == "searching"
    # Per-source budget tracked separately from the legacy global counter.
    assert task["quarantine_retry_counts_by_source"] == {"hifi": 1}
    assert task["quarantine_retry_count"] == 1
    assert "hifi_123||A - B" in task["used_sources"]
    assert submitted == [("rtask", "rbatch")]
    assert completion == []


def test_exhaustive_source_budget_exhausted_fails(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    # hifi already at its full budget (query_count 2 * 5 = 10) → fail, no retry.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"query_count": 2, "quarantine_retry_counts_by_source": {"hifi": 10}},
    )

    assert task["status"] == "failed"
    assert submitted == []
    assert completion == [("rbatch", "rtask", False)]


def test_exhaustive_budget_is_separate_per_source(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    # soulseek is already maxed, but the failing download is on hifi — hifi has
    # its own fresh budget, so the task still retries.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"query_count": 1, "quarantine_retry_counts_by_source": {"soulseek": 5}},
    )

    assert task["status"] == "searching"
    assert task["quarantine_retry_counts_by_source"] == {"soulseek": 5, "hifi": 1}
    assert submitted == [("rtask", "rbatch")]


def test_exhaustive_soulseek_peer_resolves_to_soulseek(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    # A Soulseek peer name (not a streaming source) is bucketed under 'soulseek'.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"username": "DjPeer", "filename": "f.flac", "query_count": 1},
    )

    assert task["status"] == "searching"
    assert task["quarantine_retry_counts_by_source"] == {"soulseek": 1}


@pytest.mark.parametrize("source", ["torrent", "usenet"])
def test_exhaustive_release_source_keeps_its_own_budget(monkeypatch, source):
    _wire_retry_engine(monkeypatch)
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    task, _completion, _ = _run_wrapper_with_quarantine(
        monkeypatch,
        _acoustid_quarantine,
        task_extra={
            "username": source,
            "filename": "release-reference",
            "query_count": 1,
        },
    )

    assert task["quarantine_retry_counts_by_source"] == {source: 1}


def test_exhaustive_budget_defaults_query_count_to_one(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 1,
    })

    # No query_count on the task → budget defaults to 1 * 1 = 1; hifi already at 1.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"quarantine_retry_counts_by_source": {"hifi": 1}},
    )

    assert task["status"] == "failed"
    assert submitted == []


def test_exhaustive_absolute_ceiling_guards_runaway(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    import core.downloads.monitor as monitor
    monkeypatch.setattr(monitor, "MAX_TOTAL_QUARANTINE_RETRIES", 3)
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 1000,  # per-source budget effectively unbounded
    })

    # Per-source budget is huge, but the absolute total ceiling (3) still fires.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"query_count": 1, "quarantine_retry_count": 3,
                    "quarantine_retry_counts_by_source": {"hifi": 0}},
    )

    assert task["status"] == "failed"
    assert submitted == []


def _wire_orchestrator(monkeypatch, mode, hybrid_order):
    """Wire monitor's download_orchestrator so per-source budget exhaustion can
    decide whether another source remains to fall back to."""
    import core.downloads.monitor as monitor
    orch = types.SimpleNamespace(mode=mode, hybrid_order=list(hybrid_order))
    monkeypatch.setattr(monitor, "download_orchestrator", orch)
    return orch


def test_exhaustive_exhausted_source_switches_in_hybrid(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    _wire_orchestrator(monkeypatch, "hybrid", ["soulseek", "hifi"])
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    # soulseek's budget (query_count 2 * 5 = 10) is spent. In hybrid mode the
    # task switches to the next source instead of failing the whole track.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"username": "DjPeer", "query_count": 2,
                    "quarantine_retry_counts_by_source": {"soulseek": 10}},
    )

    assert task["status"] == "searching"
    # The spent source is flagged so the worker excludes it from the next search.
    assert task["exhausted_download_sources"] == {"soulseek"}
    # Its per-source counter is NOT pushed past budget — the source is simply done.
    assert task["quarantine_retry_counts_by_source"]["soulseek"] == 10
    assert submitted == [("rtask", "rbatch")]
    assert completion == []


def test_exhaustive_all_sources_exhausted_fails_in_hybrid(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    _wire_orchestrator(monkeypatch, "hybrid", ["soulseek", "hifi"])
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    # soulseek was exhausted on an earlier attempt; now hifi spends its last
    # budget too — no fallback source remains, so the task finally fails.
    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"username": "hifi", "query_count": 2,
                    "exhausted_download_sources": {"soulseek"},
                    "quarantine_retry_counts_by_source": {"hifi": 10}},
    )

    assert task["status"] == "failed"
    assert submitted == []
    assert completion == [("rbatch", "rtask", False)]


def test_exhaustive_single_source_exhausted_fails(monkeypatch):
    submitted = _wire_retry_engine(monkeypatch)
    # Single-source mode: nothing to fall back to once the budget is spent.
    _wire_orchestrator(monkeypatch, "soulseek", [])
    _patch_config(monkeypatch, {
        "post_processing.retry_exhaustive": True,
        "post_processing.retries_per_query": 5,
    })

    task, completion, _ = _run_wrapper_with_quarantine(
        monkeypatch, _acoustid_quarantine,
        task_extra={"username": "DjPeer", "query_count": 2,
                    "quarantine_retry_counts_by_source": {"soulseek": 10}},
    )

    assert task["status"] == "failed"
    assert submitted == []
    assert completion == [("rbatch", "rtask", False)]


def test_quarantine_failure_preserves_file_instead_of_deleting(tmp_path, monkeypatch):
    """REGRESSION: when move_to_quarantine itself FAILS (e.g. a cross-device move on
    a NAS), the rejected file must be LEFT IN PLACE for retry — never deleted.

    Deleting a download we couldn't even quarantine is data loss that forces a
    re-download (Discord: Shdjfgatdif). The task is still marked failed + the batch
    still notified — only the destructive os.remove is gone. Drives the real pipeline
    through the integrity-rejection path with quarantine forced to raise."""
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"audio")

    context_key, task_id, batch_id = "ctx-q", "task-q", "batch-q"
    context = {
        "search_result": {"is_simple_download": True, "filename": "Album/source.flac", "album": "Album"},
        "track_info": {}, "original_search_result": {}, "is_album_download": False,
        "task_id": task_id, "batch_id": batch_id,
    }
    completion_calls = []

    snap = (dict(runtime_state.matched_downloads_context), dict(runtime_state.download_tasks),
            dict(runtime_state.download_batches), set(runtime_state.processed_download_ids),
            dict(runtime_state.post_process_locks))
    for d in (runtime_state.matched_downloads_context, runtime_state.download_tasks,
              runtime_state.download_batches, runtime_state.processed_download_ids,
              runtime_state.post_process_locks):
        d.clear()

    runtime = types.SimpleNamespace(
        automation_engine=None,
        on_download_completed=lambda b, t, success: completion_calls.append((b, t, success)),
        web_scan_manager=types.SimpleNamespace(request_scan=lambda r: None),
        repair_worker=None,
    )
    fake_acoustid = types.ModuleType("core.acoustid_verification")
    fake_acoustid.AcoustIDVerification = _FakeAcoustidVerifier
    fake_acoustid.VerificationResult = types.SimpleNamespace(FAIL="FAIL")
    monkeypatch.setitem(sys.modules, "core.acoustid_verification", fake_acoustid)

    from core.imports.file_integrity import IntegrityResult
    # Integrity FAILS → enters the quarantine block.
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_k: IntegrityResult(ok=False, reason="broken (test)", checks={}))
    # The quarantine MOVE itself raises → exercises the except branch (the fix).
    def _boom(*_a, **_k):
        raise OSError("cross-device link not permitted (simulated NAS)")
    monkeypatch.setattr(import_pipeline, "move_to_quarantine", _boom)
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: _Config(str(tmp_path / "Transfer")))
    monkeypatch.setattr(import_pipeline, "add_activity_item", lambda *a, **k: None)

    runtime_state.matched_downloads_context[context_key] = context
    runtime_state.download_tasks[task_id] = {"track_info": {}, "status": "running"}

    try:
        import_pipeline.post_process_matched_download_with_verification(
            context_key, context, str(source_path), task_id, batch_id, runtime)

        # THE regression: a file we couldn't quarantine is preserved, not deleted.
        # it stays on disk, in its folder, with its bytes. it is renamed so the
        # retry's file lookup can't pick the rejected file up a second time.
        aside = tmp_path / "source.flac.rejected"
        assert aside.exists() and aside.read_bytes() == b"audio", \
            "file must be KEPT (set aside, not deleted) when quarantine fails"
        assert not source_path.exists()
        # Downstream still correct — task failed, batch notified of failure.
        assert runtime_state.download_tasks[task_id]["status"] == "failed"
        assert completion_calls == [(batch_id, task_id, False)]
    finally:
        for d, original in zip(
            (runtime_state.matched_downloads_context, runtime_state.download_tasks,
             runtime_state.download_batches, runtime_state.processed_download_ids,
             runtime_state.post_process_locks), snap):
            d.clear()
            d.update(original)


def test_replacement_move_failure_keeps_existing_library_file(tmp_path, monkeypatch):
    source_path = tmp_path / "source.flac"
    source_path.write_bytes(b"new audio")
    target_path = tmp_path / "Library" / "track.flac"
    target_path.parent.mkdir()
    target_path.write_bytes(b"known good audio")
    _wire_post_process_common(
        monkeypatch, tmp_path, target_path,
        track_number=1, is_album_download=True,
    )
    monkeypatch.setattr(import_pipeline, "_replacement_length_is_safe", lambda *_: True)

    def fail_move(_src, _dst):
        assert target_path.read_bytes() == b"known good audio"
        raise OSError("injected move failure")

    monkeypatch.setattr(import_pipeline, "safe_move_file", fail_move)
    context = {
        "track_info": {},
        "original_search_result": {"title": "Track", "album": "Album"},
        "is_album_download": True,
    }
    runtime = types.SimpleNamespace(
        automation_engine=None, on_download_completed=None,
        web_scan_manager=None, repair_worker=None,
    )
    import_pipeline.post_process_matched_download(
        "replacement-failure", context, str(source_path), runtime,
    )

    assert source_path.read_bytes() == b"new audio"
    assert target_path.read_bytes() == b"known good audio"
    assert "injected move failure" in context["_context_failure_msg"]
    assert context.get("_pipeline_import_succeeded") is not True


# ---------------------------------------------------------------------------
# Album-less playlist entries (paste-link playlists, discovery-pool rows,
# TXT imports): the context carries only the 'Unknown Album' placeholder,
# so album_info arrives with no name. Post-processing must recover the
# album from the downloaded file's own tags instead of filing/tagging the
# track under the placeholder.
# ---------------------------------------------------------------------------

def _write_tagged_flac(path, album, album_artist=None):
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    streaminfo[10:18] = ((44100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, "big")
    path.write_bytes(b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo))
    from mutagen.flac import FLAC

    audio = FLAC(str(path))
    if album is not None:
        audio["album"] = [album]
    if album_artist is not None:
        audio["albumartist"] = [album_artist]
    audio["title"] = ["Track"]
    audio.save()


def test_post_process_recovers_album_from_file_tags_when_context_has_none(tmp_path, monkeypatch):
    source_path = tmp_path / "source.flac"
    _write_tagged_flac(source_path, "What the Brothers Sang")
    target_path = tmp_path / "Album Folder" / "track.flac"

    library_calls = _wire_post_process_common(
        monkeypatch, tmp_path, target_path,
        track_number=13, is_album_download=False, album_name="", is_album=False,
    )
    monkeypatch.setattr(import_pipeline, "detect_album_info_web", lambda *a, **k: None)

    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {
        "track_info": {},
        "original_search_result": {"title": "Track", "album": "Unknown Album"},
        "is_album_download": False,
    }
    import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)

    assert library_calls, "post-processing never reached the library entry"
    assert library_calls[0]["album_name"] == "What the Brothers Sang"
    assert library_calls[0]["is_album"] is True


def test_post_process_does_not_adopt_a_various_artists_compilation_album(tmp_path, monkeypatch):
    """The file's album tag is only adopted when the file's album artist
    agrees. A various-artists compilation's name on an album-less entry
    would file the track under its own artist with the compilation's
    name, scattering the compilation across per-artist folders."""
    source_path = tmp_path / "source.flac"
    _write_tagged_flac(source_path, "Now That's What I Call Music! 85", album_artist="Various Artists")
    target_path = tmp_path / "Album Folder" / "track.flac"

    library_calls = _wire_post_process_common(
        monkeypatch, tmp_path, target_path,
        track_number=3, is_album_download=False, album_name="", is_album=False,
    )
    monkeypatch.setattr(import_pipeline, "detect_album_info_web", lambda *a, **k: None)

    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {
        "track_info": {},
        "original_search_result": {"title": "Track", "album": "Unknown Album", "artist": "Dawn McCarthy"},
        "is_album_download": False,
    }
    import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)

    assert library_calls, "post-processing never reached the library entry"
    assert library_calls[0]["album_name"] != "Now That's What I Call Music! 85"
    assert library_calls[0]["is_album"] is False


def test_post_process_demotes_an_unnamed_album_to_a_single(tmp_path, monkeypatch):
    """An album-flagged context whose only album name was the placeholder,
    with an untagged file (nothing to recover), must not reach the filing
    path as an album with an empty name — it files as a single under the
    track title instead."""
    source_path = tmp_path / "source.flac"
    _write_tagged_flac(source_path, None)
    target_path = tmp_path / "Album Folder" / "track.flac"

    library_calls = _wire_post_process_common(
        monkeypatch, tmp_path, target_path,
        track_number=1, is_album_download=False, album_name="Unknown Album", is_album=True,
    )
    monkeypatch.setattr(import_pipeline, "detect_album_info_web", lambda *a, **k: None)

    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {
        "track_info": {},
        "original_search_result": {"title": "Track", "album": "Unknown Album"},
        "is_album_download": False,
    }
    import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)

    assert library_calls, "post-processing never reached the library entry"
    assert library_calls[0]["is_album"] is False
    assert library_calls[0]["album_name"] == "Track"


def test_post_process_does_not_adopt_junk_or_self_named_file_albums(tmp_path, monkeypatch):
    """Two file tags that must not become the track's album: junk
    placeholders Soulseek files carry ('Unknown'), and the single
    convention album == title, which is not album evidence."""
    for album_tag in ("Unknown", "Track"):
        source_path = tmp_path / f"source-{album_tag}.flac"
        _write_tagged_flac(source_path, album_tag)
        target_path = tmp_path / "Album Folder" / f"track-{album_tag}.flac"

        library_calls = _wire_post_process_common(
            monkeypatch, tmp_path, target_path,
            track_number=3, is_album_download=False, album_name="", is_album=False,
        )
        monkeypatch.setattr(import_pipeline, "detect_album_info_web", lambda *a, **k: None)

        runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                        web_scan_manager=None, repair_worker=None)
        context = {
            "track_info": {},
            "original_search_result": {"title": "Track", "album": "Unknown Album", "artist": "Dawn McCarthy"},
            "is_album_download": False,
        }
        import_pipeline.post_process_matched_download("ctx-1", context, str(source_path), runtime)

        assert library_calls, "post-processing never reached the library entry"
        assert library_calls[0]["album_name"] != album_tag
        assert library_calls[0]["is_album"] is False


# ── no length known for the track: the peer's listed length stands in ───────

def test_an_unknown_track_length_falls_back_to_what_the_peer_listed():
    from core.imports.file_integrity import duration_reference_for_context
    assert duration_reference_for_context(None, {'_advertised_duration_ms': 241_000}) == 241_000
    assert duration_reference_for_context(0, {'_advertised_duration_ms': 241_000}) == 241_000


def test_a_known_track_length_is_never_replaced_by_the_peers():
    from core.imports.file_integrity import duration_reference_for_context
    assert duration_reference_for_context(200_000, {'_advertised_duration_ms': 30_000}) == 200_000


def test_nothing_listed_or_a_length_in_seconds_is_no_reference():
    from core.imports.file_integrity import duration_reference_for_context
    assert duration_reference_for_context(None, {}) is None
    assert duration_reference_for_context(None, {'_advertised_duration_ms': 241}) is None
    assert duration_reference_for_context(None, None) is None
