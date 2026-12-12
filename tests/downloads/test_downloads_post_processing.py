"""Tests for core/downloads/post_processing.py — verification worker for completed downloads.

The worker is large + side-effecty. Tests cover the major control-flow
branches: missing task, cancelled, already-completed, missing
filename/username, file-found-in-transfer with + without metadata, file-
found-in-downloads with + without context, file-not-found-after-retries,
youtube special path, and top-level exception swallow.
"""

from __future__ import annotations

import os
import pytest

from core.downloads import post_processing as pp
from core.runtime_state import (
    download_tasks,
    matched_context_lock,
    matched_downloads_context,
    tasks_lock,
)


@pytest.fixture(autouse=True)
def reset_state():
    download_tasks.clear()
    matched_downloads_context.clear()
    yield
    download_tasks.clear()
    matched_downloads_context.clear()


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

class _Recorder:
    """Captures every call into a list of (name, args, kwargs)."""
    def __init__(self):
        self.calls = []

    def __call__(self, name):
        def _inner(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return None
        return _inner


def _build_deps(
    *,
    config=None,
    download_orchestrator=None,
    run_async=None,
    docker_resolve_path=None,
    extract_filename=None,
    make_context_key=None,
    find_completed_file=None,
    enhance_file_metadata=None,
    wipe_source_tags=None,
    post_process_with_verification=None,
    mark_task_completed=None,
    on_download_completed=None,
):
    rec = _Recorder()
    return pp.PostProcessDeps(
        config_manager=config or _FakeConfig(),
        download_orchestrator=download_orchestrator,
        run_async=run_async or (lambda c: None),
        docker_resolve_path=docker_resolve_path or (lambda p: p),
        extract_filename=extract_filename or (lambda f: os.path.basename(f) if f else ''),
        make_context_key=make_context_key or (lambda u, f, task_id=None: f"{u}::{f}"),
        find_completed_file=find_completed_file or (lambda *a, **kw: (None, None)),
        enhance_file_metadata=enhance_file_metadata or rec('enhance'),
        wipe_source_tags=wipe_source_tags or rec('wipe'),
        post_process_with_verification=post_process_with_verification or rec('post_process'),
        mark_task_completed=mark_task_completed or rec('mark_completed'),
        on_download_completed=on_download_completed or rec('on_complete'),
    ), rec


class _FakeConfig:
    def __init__(self, values=None):
        self._v = values or {}

    def get(self, key, default=None):
        return self._v.get(key, default)


# ---------------------------------------------------------------------------
# Branch coverage tests
# ---------------------------------------------------------------------------

def test_missing_task_returns_early_no_callbacks():
    deps, rec = _build_deps()
    pp.run_post_processing_worker('absent', 'b1', deps)
    assert rec.calls == []


def test_cancelled_task_returns_early_no_callbacks():
    download_tasks['t1'] = {'status': 'cancelled'}
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert rec.calls == []


def test_already_completed_task_returns_early():
    download_tasks['t1'] = {'status': 'completed'}
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert rec.calls == []


def test_stream_processed_task_returns_early():
    download_tasks['t1'] = {'status': 'post_processing', 'stream_processed': True}
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert rec.calls == []


def test_requeued_task_bails_without_marking_failed():
    """RACE GUARD: the monitor sets status -> 'post_processing' and submits this
    worker. If, before the worker runs, the browser-poll post-processor
    quarantines the file and requeues the next-best candidate (status ->
    'searching', username/filename cleared), this worker must bail WITHOUT
    marking failed or notifying batch completion. Otherwise it clobbers the
    in-flight retry with a false 'missing file or source information' failure
    while a parallel attempt imports the song."""
    download_tasks['t1'] = {'status': 'searching', 'track_info': {}}
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'searching'  # untouched
    assert 'error_message' not in download_tasks['t1']
    assert not any(c[0] == 'on_complete' for c in rec.calls)


def test_queued_task_bails_without_marking_failed():
    """Same race guard for a task another path reset to 'queued'."""
    download_tasks['t1'] = {'status': 'queued', 'track_info': {}}
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'queued'
    assert not any(c[0] == 'on_complete' for c in rec.calls)


def test_missing_filename_marks_failed_and_calls_on_complete():
    download_tasks['t1'] = {'status': 'post_processing', 'username': 'u1', 'track_info': {}}
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'failed'
    assert 'Post-processing failed' in download_tasks['t1']['error_message']
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls


def test_missing_username_marks_failed_and_calls_on_complete():
    download_tasks['t1'] = {'status': 'post_processing', 'filename': 'song.flac', 'track_info': {}}
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'failed'


def test_file_not_found_after_retries_marks_failed(monkeypatch):
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {},
    }
    # Skip sleeps to keep test fast
    monkeypatch.setattr(pp.time, 'sleep', lambda s: None)
    deps, rec = _build_deps()
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'failed'
    # Actionable failure: names the folder searched + the two real causes, so a
    # standalone user with a path mismatch can self-diagnose (Discord: Shdjfgatdif).
    msg = download_tasks['t1']['error_message']
    assert './downloads' in msg                    # the folder we actually searched
    assert "download path doesn't match slskd" in msg   # the config-mismatch hint
    assert 'song.flac' in msg                       # the file slskd reported
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls


def test_stream_processor_completes_during_search_loop_returns_no_failure(monkeypatch):
    """If task gets marked completed by stream processor mid-retry, abort without failing."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {},
    }
    monkeypatch.setattr(pp.time, 'sleep', lambda s: None)
    call_count = [0]

    def _stream_completes_after_first_search(*a, **kw):
        call_count[0] += 1
        if call_count[0] >= 1:
            download_tasks['t1']['stream_processed'] = True
        return (None, None)

    deps, rec = _build_deps(find_completed_file=_stream_completes_after_first_search)
    pp.run_post_processing_worker('t1', 'b1', deps)
    # Worker should detect stream_processed, return early, not mark failed
    assert download_tasks['t1']['status'] == 'post_processing'  # original status preserved
    assert ('on_complete', ('b1', 't1', False), {}) not in rec.calls


def test_file_found_in_transfer_with_metadata_enhanced_skips_enhancement_and_completes():
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {'name': 'Money'},
        'metadata_enhanced': True,
    }
    matched_downloads_context['u1::song.flac'] = {'_final_processed_path': '/transfer/song.flac'}
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/song.flac', 'transfer'),
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    # No enhance call because metadata_enhanced=True
    assert not any(c[0] == 'enhance' for c in rec.calls)
    # Mark + on-complete called
    assert any(c[0] == 'mark_completed' for c in rec.calls)
    assert ('on_complete', ('b1', 't1', True), {}) in rec.calls


def test_file_found_in_transfer_no_context_writes_nothing(monkeypatch):
    """jadux #wrong-metadata: a transfer-folder file whose identity can't be
    verified (no recorded import destination) must not be written to AT ALL —
    the old tag wipe could hit a neighboring track's finished file."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {},
        'metadata_enhanced': False,
    }
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: True)
    monkeypatch.setattr(pp.time, 'sleep', lambda seconds: None)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/song.flac', 'transfer'),
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    # NO writes of any kind to an unidentified transfer file
    assert not any(c[0] == 'wipe' for c in rec.calls)
    assert not any(c[0] == 'enhance' for c in rec.calls)
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls


def _transfer_task_with_context(title, track_number=1, final_path=None):
    """Task and context with the importer's recorded destination."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'remote/original.flac',
        'username': 'u1',
        'track_info': {'name': title},
        'metadata_enhanced': False,
    }
    matched_downloads_context['u1::remote/original.flac'] = {
        'original_search_result': {'title': title, 'track_number': track_number,
                                   'album': 'Some Album'},
        'artist': {'name': 'Artist', 'id': 'a1'},
        'album': {'name': 'Some Album', 'id': 'al1'},
        '_final_processed_path': final_path or f'/transfer/{track_number:02d} - {title}.flac',
    }


def test_transfer_file_matching_expected_name_is_enhanced(monkeypatch):
    """The legit lag case (stream processor moved OUR file, flag not yet set)
    keeps working: found path matches the importer's recorded destination."""
    _transfer_task_with_context('Money', track_number=1)
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: True)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/01 - Money.flac', 'transfer'),
        enhance_file_metadata=lambda *a, **kw: True,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1'].get('metadata_enhanced') is True
    assert ('on_complete', ('b1', 't1', True), {}) in rec.calls


def test_transfer_file_with_different_extension_is_enhanced(monkeypatch):
    _transfer_task_with_context('Money', track_number=1, final_path='/transfer/01 - Money.mp3')
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: True)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/01 - Money.mp3', 'transfer'),
        enhance_file_metadata=lambda *a, **kw: True,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1'].get('metadata_enhanced') is True


def test_transfer_file_of_another_track_is_never_tagged(monkeypatch):
    """A fuzzy match to another track must not be tagged or completed."""
    _transfer_task_with_context('Jaw Breaker', track_number=233)
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: True)
    monkeypatch.setattr(pp.time, 'sleep', lambda seconds: None)
    enhanced = []
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/04 - Jawbreaker.flac', 'transfer'),
        enhance_file_metadata=lambda *a, **kw: enhanced.append(a) or True,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert enhanced == []                                   # no tag write
    assert not any(c[0] == 'wipe' for c in rec.calls)       # no wipe either
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls
    assert download_tasks['t1']['status'] == 'failed'


def test_custom_import_template_is_accepted(monkeypatch):
    final_path = '/transfer/Compilations/Big Comp/00 - Woob - Omricon.flac'
    _transfer_task_with_context('Omricon', track_number=0, final_path=final_path)
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: True)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: (final_path, 'transfer'),
        enhance_file_metadata=lambda *a, **kw: True,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert ('on_complete', ('b1', 't1', True), {}) in rec.calls


def test_unknown_number_without_recorded_path_cannot_complete_neighbor(monkeypatch):
    _transfer_task_with_context('Omricon', track_number=0)
    matched_downloads_context['u1::remote/original.flac'].pop('_final_processed_path')
    monkeypatch.setattr(pp.time, 'sleep', lambda seconds: None)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/00 - Other Song.flac', 'transfer'),
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls


def test_ambiguous_fuzzy_context_is_refused(monkeypatch):
    """Exact context key missing + MULTIPLE same-user candidate keys → refuse
    to guess (similar_keys[0] used to pick arbitrarily → wrong track's tags)."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'dir/01 - Intro.flac',
        'username': 'u1',
        'track_info': {'name': 'Intro'},
        'metadata_enhanced': False,
    }
    # Two candidates, both same user, both containing the basename
    matched_downloads_context['u1::albumA/01 - Intro.flac'] = {
        'original_search_result': {'title': 'Intro A', 'track_number': 1},
        'artist': {'name': 'A', 'id': 'a'},
        'album': {'name': 'Album A', 'id': 'alA'},
    }
    matched_downloads_context['u1::albumB/01 - Intro.flac'] = {
        'original_search_result': {'title': 'Intro B', 'track_number': 1},
        'artist': {'name': 'B', 'id': 'b'},
        'album': {'name': 'Album B', 'id': 'alB'},
    }
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: True)
    monkeypatch.setattr(pp.time, 'sleep', lambda seconds: None)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/01 - Intro.flac', 'transfer'),
        enhance_file_metadata=lambda *a, **kw: True,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    # ambiguous → no context → identity unverifiable → no writes
    assert not any(c[0] == 'enhance' for c in rec.calls)
    assert not any(c[0] == 'wipe' for c in rec.calls)


def test_unique_fuzzy_context_still_recovers(monkeypatch):
    """Exactly ONE same-user candidate → the legit recovery path still works
    (context found, expected name derived, matching file enhanced)."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'dir/01 - Money.flac',
        'username': 'u1',
        'track_info': {'name': 'Money'},
        'metadata_enhanced': False,
    }
    matched_downloads_context['u1::other-dir/01 - Money.flac'] = {
        'original_search_result': {'title': 'Money', 'track_number': 1,
                                   'album': 'Some Album'},
        'artist': {'name': 'Artist', 'id': 'a1'},
        'album': {'name': 'Some Album', 'id': 'al1'},
        '_final_processed_path': '/transfer/01 - Money.flac',
    }
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: True)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/transfer/01 - Money.flac', 'transfer'),
        enhance_file_metadata=lambda *a, **kw: True,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1'].get('metadata_enhanced') is True


def test_file_found_in_downloads_with_context_runs_post_process_with_verification():
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {'name': 'Money'},
    }
    matched_downloads_context['u1::song.flac'] = {
        'original_search_result': {'title': 'Money', 'track_number': 1},
        'artist': {'name': 'Pink Floyd', 'id': 'art1'},
        'album': {'name': 'DSOTM'},
    }
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/downloads/song.flac', 'download'),
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    # post_process_with_verification called with the context + file
    assert any(c[0] == 'post_process' for c in rec.calls)


def test_file_search_ignores_non_audio_candidates(monkeypatch):
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'Artist - Album.cue',
        'username': 'torrent',
        'track_info': {'name': 'Money'},
    }
    matched_downloads_context['torrent::Artist - Album.cue'] = {
        'original_search_result': {'title': 'Money', 'track_number': 1},
    }
    monkeypatch.setattr(pp.time, 'sleep', lambda s: None)
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/downloads/Artist - Album.cue', 'download'),
    )

    pp.run_post_processing_worker('t1', 'b1', deps)

    assert download_tasks['t1']['status'] == 'failed'
    assert not any(c[0] == 'post_process' for c in rec.calls)
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls


def test_file_found_in_downloads_no_context_marks_completed_directly():
    """No matched context for the file → just mark completed since file exists."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {'name': 'Money'},
    }
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/downloads/song.flac', 'download'),
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    # No post_process call (no context)
    assert not any(c[0] == 'post_process' for c in rec.calls)
    # Mark + on-complete called
    assert any(c[0] == 'mark_completed' for c in rec.calls)
    assert ('on_complete', ('b1', 't1', True), {}) in rec.calls


def test_processing_exception_marks_failed_and_calls_on_complete():
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {'name': 'Money'},
    }
    matched_downloads_context['u1::song.flac'] = {'original_search_result': {}}

    def _exploding_post_process(*a, **kw):
        raise RuntimeError("post-process boom")

    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: ('/downloads/song.flac', 'download'),
        post_process_with_verification=_exploding_post_process,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'failed'
    assert 'Post-processing failed' in download_tasks['t1']['error_message']
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls


def test_critical_outer_exception_marks_failed():
    """Top-level exception (e.g. broken deps) still marks task failed."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {},
    }

    def _broken_resolve(p):
        raise RuntimeError("config dead")

    deps, rec = _build_deps(docker_resolve_path=_broken_resolve)
    # Must NOT raise
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'failed'
    assert 'Critical post-processing error' in download_tasks['t1']['error_message']
    assert ('on_complete', ('b1', 't1', False), {}) in rec.calls


def test_youtube_task_uses_get_download_status_to_resolve_path(monkeypatch):
    """YouTube downloads use a different filename scheme — worker queries soulseek client for real path."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'vid_id||Money',
        'username': 'youtube',
        'download_id': 'dl-yt-1',
        'track_info': {},
    }

    class _FakeStatus:
        file_path = '/downloads/Money.mp3'

    class _FakeYTClient:
        def get_download_status(self, dl_id):
            assert dl_id == 'dl-yt-1'
            return _FakeStatus()

    # File exists on disk (mock)
    monkeypatch.setattr(pp.os.path, 'exists', lambda p: p == '/downloads/Money.mp3')

    deps, rec = _build_deps(
        download_orchestrator=_FakeYTClient(),
        run_async=lambda coro: coro,  # not async — direct call
    )
    pp.run_post_processing_worker('t1', 'b1', deps)
    # mark_completed should fire (file resolved from YouTube status)
    assert any(c[0] == 'mark_completed' for c in rec.calls)


def _release_copies(transfer_dir):
    """the copies handed to the import: each in its own folder under the
    library's hidden staging folder, never loose in the library root"""
    return sorted((transfer_dir / '.soulsync_atomic_staging' / '.release-copies').glob('*/*'))


def _root_audio(transfer_dir):
    return [p for p in transfer_dir.glob('*') if p.is_file() and not p.name.startswith('.')]


@pytest.mark.parametrize('source', ['torrent', 'usenet'])
@pytest.mark.parametrize('include_original', [True, False])
def test_release_never_imports_another_song_with_requested_title_in_qualifier(tmp_path, source, include_original):
    release_dir = tmp_path / 'release'
    release_dir.mkdir()
    original = release_dir / '04._Michael_Jackson_-_Thriller.flac'
    unrelated = release_dir / '15._Michael_Jackson_-_Billie_Jean_2008_Kanye_West_Mix_(Thriller_25th_Anniversary_Remix).flac'
    unrelated.write_bytes(b'wrong song')
    audio_files = [str(unrelated)]
    if include_original:
        original.write_bytes(b'requested song')
        audio_files.append(str(original))
    transfer_dir = tmp_path / 'transfer'
    filename = 'candidate||Michael Jackson - Thriller 25'
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': filename,
        'username': source,
        'download_id': 'release-1',
        'track_info': {'name': 'Thriller', 'artists': [{'name': 'Michael Jackson'}]},
    }

    class _ReleaseClient:
        def get_download_status(self, download_id):
            from types import SimpleNamespace
            assert download_id == 'release-1'
            return SimpleNamespace(file_path=str(unrelated), audio_files=audio_files)

    deps, _ = _build_deps(
        config=_FakeConfig({'soulseek.transfer_path': str(transfer_dir)}),
        download_orchestrator=_ReleaseClient(),
        run_async=lambda status: status,
    )
    pp.run_post_processing_worker('t1', 'b1', deps)

    assert not _root_audio(transfer_dir) if transfer_dir.exists() else True
    copies = _release_copies(transfer_dir)
    assert all(c.name != unrelated.name for c in copies)
    if include_original:
        assert [c.read_bytes() for c in copies if c.name == original.name] == [b'requested song']
    else:
        assert download_tasks['t1']['status'] == 'failed'
        assert not copies


@pytest.mark.parametrize('filename,expected_title', [
    ('Artist - Angel Eyes.flac', 'Angel'),
    ('Artist - Thriller (Live).flac', 'Thriller'),
    ('Artist - Thriller.flac', 'Thriller (Live)'),
])
def test_release_file_score_rejects_substrings_and_different_recordings(filename, expected_title):
    assert pp._release_audio_match_score(filename, expected_title, 'Artist') < 0.80


@pytest.mark.parametrize('filename,expected_title', [
    ('Artist - Thriller (2008 Remastered).flac', 'Thriller'),
    ('Artist - Thriller - Remastered 2008.flac', 'Thriller'),
    ('Artist - Thriller.flac', 'Thriller - Remastered 2008'),
])
def test_release_file_score_still_accepts_remastered_original(filename, expected_title):
    assert pp._release_audio_match_score(filename, expected_title, 'Artist') >= 0.80


def test_torrent_release_copies_best_matching_audio_to_transfer(tmp_path):
    release_dir = tmp_path / 'release'
    release_dir.mkdir()
    wrong = release_dir / '01 - Intro.flac'
    right = release_dir / '02 - Money.flac'
    wrong.write_bytes(b'wrong')
    right.write_bytes(b'right')
    transfer_dir = tmp_path / 'transfer'

    filename = 'magnet:?xt=abc||Artist - Album'
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': filename,
        'username': 'torrent',
        'download_id': 'dl-torrent-1',
        'track_info': {'name': 'Money', 'artists': [{'name': 'Artist'}]},
    }
    matched_downloads_context[f'torrent::{filename}'] = {
        'original_search_result': {'title': 'Money', 'track_number': 2},
    }

    class _FakeStatus:
        file_path = str(wrong)
        audio_files = [str(wrong), str(right)]

    class _FakeTorrentClient:
        def get_download_status(self, dl_id):
            assert dl_id == 'dl-torrent-1'
            return _FakeStatus()

    deps, rec = _build_deps(
        config=_FakeConfig({'soulseek.transfer_path': str(transfer_dir)}),
        download_orchestrator=_FakeTorrentClient(),
        run_async=lambda coro: coro,
    )

    pp.run_post_processing_worker('t1', 'b1', deps)

    handed = [c[1][2] for c in rec.calls if c[0] == 'post_process']
    assert len(handed) == 1 and os.path.basename(handed[0]) == '02 - Money.flac'
    # the copy the import got sat in the library's hidden staging folder,
    # never the library root (#storm: Navidrome saw it there and kept a ghost)
    assert '.soulsync_atomic_staging' in handed[0] and '.release-copies' in handed[0]
    assert not (transfer_dir / '02 - Money.flac').exists()
    # the stand-in import took nothing, so the copy and its folder are gone;
    # the release keeps its original
    assert not os.path.exists(handed[0]) and not os.path.exists(os.path.dirname(handed[0]))
    assert right.exists()


def test_torrent_release_prefers_task_title_over_release_context(tmp_path):
    release_dir = tmp_path / 'release'
    release_dir.mkdir()
    wrong = release_dir / '09.Harry Styles - Pop.flac'
    right = release_dir / '10.Harry Styles - American Girls.flac'
    wrong.write_bytes(b'wrong')
    right.write_bytes(b'right')
    transfer_dir = tmp_path / 'transfer'

    filename = 'http://prowlarr/download?id=1||Harry Styles - Kiss All The Time'
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': filename,
        'username': 'torrent',
        'download_id': 'dl-torrent-1',
        'track_info': {'name': 'American Girls', 'artists': [{'name': 'Harry Styles'}]},
    }
    matched_downloads_context[f'torrent::{filename}'] = {
        'original_search_result': {'title': 'Pop', 'clean_title': 'Pop', 'track_number': 9},
    }

    class _FakeStatus:
        file_path = str(wrong)
        audio_files = [str(wrong), str(right)]

    class _FakeTorrentClient:
        def get_download_status(self, dl_id):
            assert dl_id == 'dl-torrent-1'
            return _FakeStatus()

    deps, rec = _build_deps(
        config=_FakeConfig({'soulseek.transfer_path': str(transfer_dir)}),
        download_orchestrator=_FakeTorrentClient(),
        run_async=lambda coro: coro,
    )

    pp.run_post_processing_worker('t1', 'b1', deps)

    handed = [c[1][2] for c in rec.calls if c[0] == 'post_process']
    assert [os.path.basename(h) for h in handed] == ['10.Harry Styles - American Girls.flac']
    assert '.release-copies' in handed[0]
    assert not os.path.exists(handed[0])   # handed to the import, not taken, not left behind
    assert not _root_audio(transfer_dir)


def test_torrent_release_without_matching_file_does_not_fallback_to_generic_search(tmp_path):
    release_dir = tmp_path / 'release'
    release_dir.mkdir()
    wrong = release_dir / '09.Harry Styles - Pop.flac'
    wrong.write_bytes(b'wrong')
    transfer_dir = tmp_path / 'transfer'

    filename = 'http://prowlarr/download?id=1||Harry Styles - Kiss All The Time'
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': filename,
        'username': 'torrent',
        'download_id': 'dl-torrent-1',
        'track_info': {'name': 'American Girls', 'artists': [{'name': 'Harry Styles'}]},
    }
    matched_downloads_context[f'torrent::{filename}'] = {
        'original_search_result': {'title': 'Pop', 'clean_title': 'Pop', 'track_number': 9},
    }

    class _FakeStatus:
        file_path = str(wrong)
        audio_files = [str(wrong)]

    class _FakeTorrentClient:
        def get_download_status(self, dl_id):
            assert dl_id == 'dl-torrent-1'
            return _FakeStatus()

    def _unexpected_search(*args, **kwargs):
        raise AssertionError("torrent releases should not fall back to generic file search")

    deps, rec = _build_deps(
        config=_FakeConfig({'soulseek.transfer_path': str(transfer_dir)}),
        download_orchestrator=_FakeTorrentClient(),
        run_async=lambda coro: coro,
        find_completed_file=_unexpected_search,
    )

    pp.run_post_processing_worker('t1', 'b1', deps)

    assert download_tasks['t1']['status'] == 'failed'
    assert 'No matching audio file' in download_tasks['t1']['error_message']
    assert any(c[0] == 'on_complete' and c[1] == ('b1', 't1', False) for c in rec.calls)
    assert not list(transfer_dir.glob('*'))


def test_fuzzy_context_matching_when_exact_key_missing(monkeypatch):
    """When exact key isn't in matched_downloads_context, worker tries fuzzy match
    constrained to same Soulseek username."""
    download_tasks['t1'] = {
        'status': 'post_processing',
        'filename': 'song.flac',
        'username': 'u1',
        'track_info': {},
    }
    # Different exact key but same user + filename substring
    matched_downloads_context['u1::folder/song.flac'] = {
        'original_search_result': {'title': 'Money', 'track_number': 1},
    }
    deps, rec = _build_deps(
        find_completed_file=lambda *a, **kw: (None, None),  # file not found
    )
    monkeypatch.setattr(pp.time, 'sleep', lambda s: None)
    # Won't find file → marks failed. But the fuzzy match log path executes.
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'failed'


@pytest.mark.parametrize('requested_imported', [True, False])
def test_album_tracks_follow_only_a_successful_requested_import(tmp_path, monkeypatch, requested_imported):
    from types import SimpleNamespace
    from core.downloads import release_import
    release = tmp_path / 'release'
    release.mkdir()
    song, other = release / '01 - Song.flac', release / '02 - Other.flac'
    song.write_bytes(b'song')
    other.write_bytes(b'other')
    filename = 'nzb://id||Artist - Album'
    download_tasks['t1'] = {'status': 'post_processing', 'filename': filename, 'username': 'usenet',
                            'track_info': {'name': 'Song', 'artists': [{'name': 'Artist'}]}}
    context = {'artist': {'name': 'Artist'}}
    matched_downloads_context[f'usenet::{filename}'] = context
    order = []

    def requested_import(key, ctx, path, task_id, batch_id):
        order.append(('requested', os.path.basename(path)))
        if requested_imported:
            ctx['_pipeline_import_succeeded'] = True

    def album_tracks(key, ctx, files, requested, transfer, process, copy):
        order.append(('album', sorted(os.path.basename(f.path) for f in files), os.path.basename(requested.path)))
        assert ctx is context and process is deps.process_release_file
        return 1

    monkeypatch.setattr(release_import, 'import_album_tracks', album_tracks)
    deps, rec = _build_deps(
        config=_FakeConfig({'soulseek.transfer_path': str(tmp_path / 'transfer')}),
        download_orchestrator=SimpleNamespace(get_download_status=lambda id: SimpleNamespace(
            file_path=str(song), audio_files=[str(song), str(other)])),
        run_async=lambda status: status,
        post_process_with_verification=requested_import,
    )
    deps.process_release_file = lambda *a: None
    pp.run_post_processing_worker('t1', 'b1', deps)
    expected = [('requested', '01 - Song.flac')]
    if requested_imported:
        expected.append(('album', ['01 - Song.flac', '02 - Other.flac'], '01 - Song.flac'))
    assert order == expected


def test_failed_album_tracks_import_keeps_the_request_completed(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core.downloads import release_import
    song = tmp_path / '01 - Song.flac'
    song.write_bytes(b'song')
    filename = 'nzb://id||Artist - Album'
    download_tasks['t1'] = {'status': 'post_processing', 'filename': filename, 'username': 'usenet',
                            'track_info': {'name': 'Song', 'artists': [{'name': 'Artist'}]}}
    matched_downloads_context[f'usenet::{filename}'] = {'artist': {'name': 'Artist'}}

    def requested_import(key, ctx, path, task_id, batch_id):
        ctx['_pipeline_import_succeeded'] = True
        download_tasks[task_id]['status'] = 'completed'

    def broken(*args):
        raise RuntimeError('catalogue exploded')

    monkeypatch.setattr(release_import, 'import_album_tracks', broken)
    deps, rec = _build_deps(
        config=_FakeConfig({'soulseek.transfer_path': str(tmp_path / 'transfer')}),
        download_orchestrator=SimpleNamespace(get_download_status=lambda id: SimpleNamespace(
            file_path=str(song), audio_files=[str(song)])),
        run_async=lambda status: status,
        post_process_with_verification=requested_import,
    )
    deps.process_release_file = lambda *a: None
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'completed'
    assert not any(call[0] == 'on_complete' and call[1][-1] is False for call in rec.calls)



# ── Remove Completed: a usenet track grab hands its job over once IMPORTED ────

def _release_task(tmp_path, monkeypatch, source, *, matching=True, imported=True,
                  album_tracks=None):
    """A torrent/usenet track task whose release holds the requested file.
    ``imported``: whether the requested track's import succeeds. ``album_tracks``:
    None (the profile takes no other tracks), 'ok', 'incomplete' or 'raises'."""
    from types import SimpleNamespace
    from core.downloads import release_import
    release_dir = tmp_path / 'release'
    release_dir.mkdir()
    right = release_dir / '02 - Money.flac'
    other = release_dir / '01 - Intro.flac'
    other.write_bytes(b'intro')
    files = [str(other)]
    if matching:
        right.write_bytes(b'right')
        files.append(str(right))
    filename = 'candidate||Artist - Album'
    download_tasks['t1'] = {
        'status': 'post_processing', 'filename': filename, 'username': source,
        'download_id': 'release-9',
        'track_info': {'name': 'Money', 'artists': [{'name': 'Artist'}]},
    }
    matched_downloads_context[f'{source}::{filename}'] = {'artist': {'name': 'Artist'}}

    def requested_import(key, ctx, path, task_id, batch_id):
        if imported:
            ctx['_pipeline_import_succeeded'] = True
            download_tasks[task_id]['status'] = 'completed'

    def extra_tracks(key, ctx, *args):
        if album_tracks == 'raises':
            raise RuntimeError('catalogue exploded')
        if album_tracks == 'incomplete':
            ctx['_album_tracks_incomplete'] = True
        return 1

    monkeypatch.setattr(release_import, 'import_album_tracks', extra_tracks)
    deps, _ = _build_deps(
        config=_FakeConfig({'soulseek.transfer_path': str(tmp_path / 'transfer')}),
        download_orchestrator=SimpleNamespace(get_download_status=lambda id: SimpleNamespace(
            file_path=files[0], audio_files=files)),
        run_async=lambda status: status,
        post_process_with_verification=requested_import,
    )
    deps.process_release_file = (lambda *a: None) if album_tracks else None
    return deps


def _handed(monkeypatch):
    import core.download_plugins.usenet as usenet
    handed = []
    monkeypatch.setattr(usenet, 'remove_imported_usenet_job', lambda dl_id: handed.append(dl_id) or True)
    return handed


@pytest.mark.parametrize('source', ['torrent', 'usenet'])
def test_an_imported_usenet_track_hands_its_job_to_remove_completed(tmp_path, monkeypatch, source):
    handed = _handed(monkeypatch)
    deps = _release_task(tmp_path, monkeypatch, source)
    pp.run_post_processing_worker('t1', 'b1', deps)
    # the stand-in import "succeeded" without moving it (the library kept its
    # own file): the copy and its staging folder go, nothing in the root
    assert _release_copies(tmp_path / 'transfer') == []
    assert not (tmp_path / 'transfer' / '02 - Money.flac').exists()
    assert (tmp_path / 'release' / '02 - Money.flac').exists()
    # one job per usenet track grab; a torrent keeps seeding and is never handed over
    assert handed == (['release-9'] if source == 'usenet' else [])


def test_a_track_whose_import_failed_keeps_its_job(tmp_path, monkeypatch):
    # an integrity failure, a quarantine, a rejected match: the release's files
    # stay in the client for the retry or a manual import
    handed = _handed(monkeypatch)
    deps = _release_task(tmp_path, monkeypatch, 'usenet', imported=False)
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert handed == []


@pytest.mark.parametrize('album_tracks, removed', [('ok', True), ('incomplete', False),
                                                   ('raises', False)])
def test_the_job_waits_for_every_album_track_the_profile_takes(tmp_path, monkeypatch,
                                                                album_tracks, removed):
    handed = _handed(monkeypatch)
    deps = _release_task(tmp_path, monkeypatch, 'usenet', album_tracks=album_tracks)
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'completed'
    assert handed == (['release-9'] if removed else [])


def test_a_usenet_track_with_no_matching_file_keeps_its_job(tmp_path, monkeypatch):
    handed = _handed(monkeypatch)
    deps = _release_task(tmp_path, monkeypatch, 'usenet', matching=False)
    pp.run_post_processing_worker('t1', 'b1', deps)
    assert download_tasks['t1']['status'] == 'failed'
    assert handed == []


def test_a_remove_completed_error_never_breaks_the_import(tmp_path, monkeypatch):
    import core.download_plugins.usenet as usenet

    def boom(dl_id):
        raise RuntimeError('client down')
    monkeypatch.setattr(usenet, 'remove_imported_usenet_job', boom)
    deps = _release_task(tmp_path, monkeypatch, 'usenet')
    pp.run_post_processing_worker('t1', 'b1', deps)
    # the stand-in import "succeeded" without moving it (the library kept its
    # own file): the copy and its staging folder go, nothing in the root
    assert _release_copies(tmp_path / 'transfer') == []
    assert not (tmp_path / 'transfer' / '02 - Money.flac').exists()
    assert (tmp_path / 'release' / '02 - Money.flac').exists()
    assert download_tasks['t1']['status'] == 'completed'


@pytest.mark.parametrize('source', ['torrent', 'usenet'])
def test_a_release_track_is_never_visible_until_it_is_finished(tmp_path, monkeypatch, source):
    """storm (discord, dec 8): a release's track was copied into the library
    root under its raw name ("/music/02 Baby I Don't Know Oh Oh.flac"), tagged
    there and only then filed into Artist/Album. Navidrome scanned the root in
    between and kept a "missing file" ghost, and the folder watcher recorded
    the root copy as a library track. The import gets the copy inside the
    library's hidden staging folder, tags it there, and the only thing a media
    server ever sees is the finished file at its final path."""
    from core.imports.file_ops import safe_move_file

    library = tmp_path / 'transfer'
    final = library / 'Artist' / 'Album' / '02 - Money.flac'
    seen = []

    def visible():
        # what a media server scanning right now finds: dot-folders skipped
        if not library.exists():
            return []
        return sorted(str(p.relative_to(library)).replace('\\', '/') for p in library.rglob('*')
                      if p.is_file() and not any(x.startswith('.') for x in p.relative_to(library).parts))

    def real_import(key, ctx, path, task_id, batch_id):
        seen.append(('handed', path, visible()))
        with open(path, 'ab') as handle:          # tag it where it is
            handle.write(b' tagged')
        seen.append(('tagged', path, visible()))
        safe_move_file(path, str(final))           # then file it
        ctx['_pipeline_import_succeeded'] = True
        download_tasks[task_id]['status'] = 'completed'

    deps = _release_task(tmp_path, monkeypatch, source)
    deps.post_process_with_verification = real_import
    pp.run_post_processing_worker('t1', 'b1', deps)

    assert [step for step, _path, _v in seen] == ['handed', 'tagged']
    for _step, path, visible_then in seen:
        assert '.soulsync_atomic_staging' in path and '.release-copies' in path
        assert visible_then == []                  # nothing loose, nothing half done
    assert visible() == ['Artist/Album/02 - Money.flac']
    assert final.read_bytes() == b'right tagged'
    assert (tmp_path / 'release' / '02 - Money.flac').read_bytes() == b'right'   # still seeding
    # the copy's own staging folder went with it
    copies = library / '.soulsync_atomic_staging' / '.release-copies'
    assert not copies.exists() or not any(copies.iterdir())
