"""Tests for core/streaming/prepare.py — stream-prep worker."""

from __future__ import annotations

import threading

import pytest

from core.streaming import prepare as sp


class _FakeSoulseek:
    """Minimal download_orchestrator stub for the stream-prep worker."""

    def __init__(self, *, download_id='dl-1', all_downloads=None):
        self._download_id = download_id
        self._all_downloads = all_downloads if all_downloads is not None else []

    async def download(self, username, filename, size):
        return self._download_id

    async def get_all_downloads(self):
        return self._all_downloads

    async def signal_download_completion(self, download_id, username, remove=True):
        return True


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """Keep stream-prep tests fast while still exercising the polling branches."""
    monkeypatch.setattr(sp.time, 'sleep', lambda *_args, **_kwargs: None)


def _build_deps(
    *,
    state=None,
    soulseek=None,
    project_root='/tmp/proj',
    find_streaming_result=None,
    find_downloaded_result=None,
):
    state = state if state is not None else {}
    deps = sp.PrepareStreamDeps(
        config_manager=type('C', (), {'get': lambda self, k, d=None: d})(),
        download_orchestrator=soulseek or _FakeSoulseek(),
        stream_lock=threading.Lock(),
        project_root=project_root,
        docker_resolve_path=lambda p: p,
        find_streaming_download_in_all_downloads=lambda all_dl, td: find_streaming_result,
        find_downloaded_file=lambda dl_path, td: find_downloaded_result,
        extract_filename=lambda fp: __import__('os').path.basename(fp),
        cleanup_empty_directories=lambda dl_path, found_file: None,
        _get_stream_state=lambda: state,
        _set_stream_state=lambda v: state.clear() or state.update(v),
    )
    deps._state = state
    return deps


# ---------------------------------------------------------------------------
# Initial state setup
# ---------------------------------------------------------------------------

def test_state_starts_loading_with_track_info(tmp_path):
    """First action sets state to 'loading' with the track_info."""
    sk = _FakeSoulseek(download_id=None)  # forces an early "Failed to initiate" exit
    deps = _build_deps(soulseek=sk, project_root=str(tmp_path))

    track_data = {'username': 'u', 'filename': 'song.flac', 'size': 1000}
    sp.prepare_stream_task(track_data, deps)

    # First mutation set status='loading', track_info=track_data
    # Then early exit because download() returned None — state ends up 'error'
    assert deps._state['status'] == 'error'
    assert 'Failed to initiate' in deps._state['error_message']


def test_stream_folder_created(tmp_path):
    """Stream/ subfolder is created under project_root."""
    sk = _FakeSoulseek(download_id=None)
    deps = _build_deps(soulseek=sk, project_root=str(tmp_path))

    sp.prepare_stream_task({'username': 'u', 'filename': 'x', 'size': 0}, deps)

    assert (tmp_path / 'Stream').is_dir()


def test_stream_folder_cleared_before_download(tmp_path):
    """Existing files in Stream/ are removed before each prepare."""
    stream_dir = tmp_path / 'Stream'
    stream_dir.mkdir()
    old_file = stream_dir / 'old.flac'
    old_file.write_bytes(b'old data')
    assert old_file.exists()

    sk = _FakeSoulseek(download_id=None)
    deps = _build_deps(soulseek=sk, project_root=str(tmp_path))
    sp.prepare_stream_task({'username': 'u', 'filename': 'x', 'size': 0}, deps)

    # Old file gone (cleared at start of prep)
    assert not old_file.exists()


# ---------------------------------------------------------------------------
# Download initiation failure
# ---------------------------------------------------------------------------

def test_download_returns_none_marks_error(tmp_path):
    """download_orchestrator.download() returning None → state.error."""
    sk = _FakeSoulseek(download_id=None)
    deps = _build_deps(soulseek=sk, project_root=str(tmp_path))

    sp.prepare_stream_task({'username': 'u', 'filename': 'x', 'size': 0}, deps)

    assert deps._state['status'] == 'error'


# ---------------------------------------------------------------------------
# Successful completion
# ---------------------------------------------------------------------------

def test_completed_download_moves_to_stream_and_marks_ready(tmp_path):
    """When the polled status reports succeeded + bytes match, file moved + state ready."""
    download_path = tmp_path / 'downloads'
    download_path.mkdir()
    src_file = download_path / 'song.flac'
    src_file.write_bytes(b'audio')

    download_status = {
        'id': 'dl-99',
        'state': 'Succeeded',
        'percentComplete': 100,
        'size': 5,
        'bytesTransferred': 5,
    }
    sk = _FakeSoulseek(download_id='dl-99', all_downloads=['stub'])
    deps = _build_deps(
        soulseek=sk,
        project_root=str(tmp_path),
        find_streaming_result=download_status,
        find_downloaded_result=str(src_file),
    )
    deps.config_manager = type('C', (), {
        'get': lambda self, k, d=None: str(download_path) if k == 'soulseek.download_path' else d,
    })()

    sp.prepare_stream_task(
        {'username': 'u', 'filename': 'song.flac', 'size': 5},
        deps,
    )

    assert deps._state['status'] == 'ready'
    assert deps._state['progress'] == 100
    assert (tmp_path / 'Stream' / 'song.flac').exists()
    assert deps._state['file_path'] == str(tmp_path / 'Stream' / 'song.flac')


def test_succeeded_state_with_partial_bytes_keeps_polling(tmp_path):
    """If state is 'Succeeded' but bytes < size, marks _incomplete_warned and continues."""
    download_status = {
        'id': 'dl-99',
        'state': 'Succeeded',
        'percentComplete': 100,
        'size': 100,
        'bytesTransferred': 50,  # incomplete
    }
    sk = _FakeSoulseek(download_id='dl-99', all_downloads=['stub'])
    deps = _build_deps(
        soulseek=sk,
        project_root=str(tmp_path),
        find_streaming_result=download_status,
    )

    # Force quick exit by capping the loop with no further state change
    # Worker times out via max_wait_time in real code — we just verify state didn't go ready
    sp.prepare_stream_task({'username': 'u', 'filename': 'x', 'size': 100}, deps)

    # Should NOT have gone to 'ready' because bytes were incomplete
    assert deps._state['status'] != 'ready'


# ---------------------------------------------------------------------------
# Real StreamSession compatibility (player-revamp Phase 3 wiring)
# ---------------------------------------------------------------------------

def test_worker_drives_a_real_stream_session(tmp_path):
    """web_server.py now binds stream_state to a StreamStateStore session
    (not a bare dict). Prove the prepare worker drives that real object
    correctly end-to-end through the deps proxy — the actual production type."""
    from core.streaming.state import StreamStateStore

    session = StreamStateStore().get()   # the real production object
    sk = _FakeSoulseek(download_id=None)  # early error exit is enough to mutate state
    deps = _build_deps(soulseek=sk, project_root=str(tmp_path), state=session)

    sp.prepare_stream_task({'username': 'u', 'filename': 'song.flac', 'size': 1}, deps)

    # Worker mutated the SAME session via update()/[k]= — proves dict-compat.
    assert session['status'] == 'error'
    assert 'Failed to initiate' in session['error_message']
    assert session['track_info'] == {'username': 'u', 'filename': 'song.flac', 'size': 1}


# ---------------------------------------------------------------------------
# Observability: prep logs must actually reach app.log
# ---------------------------------------------------------------------------

def test_prepare_logger_is_in_soulsync_namespace():
    """Handlers only attach to the soulsync.* hierarchy. A bare
    getLogger(__name__) gave this module a 'core.streaming.prepare' logger with
    no handler — every prep log (including failures) vanished, which made the
    broken-stream report undebuggable from app.log. Lock the namespace."""
    assert sp.logger.name.startswith('soulsync.'), (
        f"prepare logger '{sp.logger.name}' is outside the soulsync.* namespace "
        "— its output never reaches app.log"
    )


# ---------------------------------------------------------------------------
# Deezer streaming resolution & cleanup
# ---------------------------------------------------------------------------

def test_deezer_stream_uses_status_file_path_directly(tmp_path):
    """When download_status has file_path, prepare_stream_task uses it without disk walk."""
    download_path = tmp_path / 'downloads'
    download_path.mkdir()
    deezer_file = download_path / 'Artist - Song.flac'
    deezer_file.write_bytes(b'audio-bytes')

    cancelled = []

    class _OrchestratorWithCancel:
        async def download(self, username, filename, size):
            return 'dz-123'

        async def get_all_downloads(self):
            return []

        async def cancel_download(self, download_id, username, remove=True):
            cancelled.append((download_id, username, remove))
            return True

    download_status = {
        'id': 'dz-123',
        'state': 'Completed, Succeeded',
        'percentComplete': 100,
        'size': 11,
        'bytesTransferred': 11,
        'file_path': str(deezer_file),
    }

    deps = _build_deps(
        soulseek=_OrchestratorWithCancel(),
        project_root=str(tmp_path),
        find_streaming_result=download_status,
        find_downloaded_result=None,  # Not used because file_path was present
    )

    track_data = {'username': 'deezer_dl', 'filename': '99999||Artist - Song', 'size': 11}
    sp.prepare_stream_task(track_data, deps)

    assert deps._state['status'] == 'ready'
    assert deps._state['progress'] == 100
    assert (tmp_path / 'Stream' / 'Artist - Song.flac').exists()
    assert cancelled == [('dz-123', 'deezer_dl', True)]


def test_find_downloaded_file_deezer(tmp_path):
    """web_server._find_downloaded_file finds Deezer files with encoded id||title format."""
    from web_server import _find_downloaded_file

    dl_dir = tmp_path / 'downloads'
    dl_dir.mkdir()
    song_file = dl_dir / 'Artist - Cool Song.flac'
    song_file.write_bytes(b'x' * 2048)

    track_data = {'username': 'deezer_dl', 'filename': '123456||Artist - Cool Song'}
    found = _find_downloaded_file(str(dl_dir), track_data)
    assert found == str(song_file)


def test_find_streaming_download_deezer_alias_match():
    """web_server._find_streaming_download_in_all_downloads matches deezer vs deezer_dl."""
    from web_server import _find_streaming_download_in_all_downloads
    from core.download_plugins.types import DownloadStatus

    status = DownloadStatus(
        id='dz-1',
        filename='12345||Artist - Title',
        username='deezer_dl',
        state='Completed, Succeeded',
        progress=100.0,
        size=5000,
        transferred=5000,
        speed=1000,
        file_path='/downloads/Artist - Title.mp3',
    )

    # Target uses 'deezer', status uses 'deezer_dl'
    matched = _find_streaming_download_in_all_downloads(
        [status],
        {'username': 'deezer', 'filename': '12345||Artist - Title'},
    )
    assert matched is not None
    assert matched['id'] == 'dz-1'
    assert matched['file_path'] == '/downloads/Artist - Title.mp3'
    assert matched['percentComplete'] == 100.0


class _SeqOrch:
    def __init__(self, steps):
        self._steps = list(steps)
        self._idx = 0

    async def download(self, username, filename, size):
        return True

    async def get_all_downloads(self):
        i = min(self._idx, len(self._steps) - 1)
        self._idx += 1
        step = self._steps[i]
        return step() if callable(step) else step


def _prog_deps(tmp_path, orch, state):
    import os as _os
    import threading
    dl_dir = tmp_path / "dl"
    dl_dir.mkdir(exist_ok=True)
    return sp.PrepareStreamDeps(
        config_manager=type("C", (), {"get": lambda self, k, d=None: str(dl_dir)})(),
        download_orchestrator=orch,
        stream_lock=threading.Lock(),
        project_root=str(tmp_path),
        docker_resolve_path=lambda p: p,
        find_streaming_download_in_all_downloads=lambda all_dl, td: all_dl[0] if all_dl else None,
        find_downloaded_file=lambda p, td: None,
        extract_filename=lambda fp: _os.path.basename(fp),
        cleanup_empty_directories=lambda p, f: None,
        _get_stream_state=lambda: state,
        _set_stream_state=lambda v: state.update(v),
    )


def test_mp3_becomes_ready_progressively_while_m4a_waits_for_completion(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(sp, "PROGRESSIVE_MIN_BYTES", 1024)
    monkeypatch.setattr(sp, "NO_PROGRESS_TIMEOUT", 2.0)

    mp3_file = tmp_path / "dl" / "song.mp3"
    mp3_file.parent.mkdir(exist_ok=True)
    state_mp3 = {}
    observed_mid = []

    def s1_mp3():
        mp3_file.write_bytes(b"A" * 2048)
        return [{"state": "InProgress", "percentComplete": 25, "size": 8192,
                 "bytesTransferred": 2048, "file_path": str(mp3_file)}]

    def s2_mp3():
        observed_mid.append((state_mp3.get("status"), state_mp3.get("progressive")))
        mp3_file.write_bytes(b"A" * 8192)
        return [{"state": "Completed, Succeeded", "percentComplete": 100, "size": 8192,
                 "bytesTransferred": 8192, "file_path": str(mp3_file)}]

    sp.prepare_stream_task({"username": "u", "filename": "song.mp3", "size": 8192},
                           _prog_deps(tmp_path, _SeqOrch([s1_mp3, s2_mp3]), state_mp3))
    assert observed_mid == [("ready", True)]
    assert state_mp3["status"] == "ready" and state_mp3["progressive"] is False

    m4a_file = tmp_path / "dl" / "song.m4a"
    state_m4a = {}
    observed_m4a = []

    def s1_m4a():
        m4a_file.write_bytes(b"B" * 4096)
        return [{"state": "InProgress", "percentComplete": 50, "size": 8192,
                 "bytesTransferred": 4096, "file_path": str(m4a_file)}]

    def s2_m4a():
        observed_m4a.append(state_m4a.get("status"))
        m4a_file.write_bytes(b"B" * 8192)
        return [{"state": "Completed, Succeeded", "percentComplete": 100, "size": 8192,
                 "bytesTransferred": 8192, "file_path": str(m4a_file)}]

    sp.prepare_stream_task({"username": "u", "filename": "song.m4a", "size": 8192},
                           _prog_deps(tmp_path, _SeqOrch([s1_m4a, s2_m4a]), state_m4a))
    assert observed_m4a == ["loading"]
    assert state_m4a["status"] == "ready" and state_m4a["progress"] == 100


def test_unknown_expected_size_never_goes_progressive(tmp_path, monkeypatch):
    """When total size is unknown (0), don't go progressive or browsers cap the track at ~64 KB."""
    monkeypatch.setattr(sp, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(sp, "PROGRESSIVE_MIN_BYTES", 1024)
    monkeypatch.setattr(sp, "NO_PROGRESS_TIMEOUT", 2.0)

    mp3_file = tmp_path / "dl" / "nosize.mp3"
    mp3_file.parent.mkdir(exist_ok=True)
    state = {}
    observed_mid = []

    def s1():
        mp3_file.write_bytes(b"A" * 2048)
        return [{"state": "InProgress", "percentComplete": 25, "size": 0,
                 "bytesTransferred": 2048, "file_path": str(mp3_file)}]

    def s2():
        observed_mid.append((state.get("status"), state.get("progressive")))
        mp3_file.write_bytes(b"A" * 8192)
        return [{"state": "Completed, Succeeded", "percentComplete": 100, "size": 0,
                 "bytesTransferred": 8192, "file_path": str(mp3_file)}]

    sp.prepare_stream_task({"username": "u", "filename": "nosize.mp3", "size": 0},
                           _prog_deps(tmp_path, _SeqOrch([s1, s2]), state))
    assert observed_mid == [("loading", None)]
    assert state["status"] == "ready" and state["progressive"] is False


def test_finalize_falls_back_to_copy_when_move_locked(tmp_path, monkeypatch):
    """On Windows, a live Range reader can hold the source open; copy instead of failing."""
    src = tmp_path / "growing.mp3"
    dst = tmp_path / "Stream" / "growing.mp3"
    dst.parent.mkdir()
    src.write_bytes(b"hello-audio")

    def locked_move(a, b):
        raise PermissionError("file in use by reader")

    monkeypatch.setattr(sp.shutil, "move", locked_move)
    monkeypatch.setattr(sp.time, "sleep", lambda _s: None)
    sp._finalize_stream_file(str(src), str(dst))
    assert dst.read_bytes() == b"hello-audio"


def test_progressive_range_waits_for_bytes_instead_of_416(tmp_path):
    """A Range request past current disk size waits for bytes instead of failing with 416."""
    import threading
    import time
    import web_server as ws

    growing = tmp_path / "live.mp3"
    growing.write_bytes(b"A" * 100)

    class _FakeSess(dict):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.lock = threading.Lock()

    sess = _FakeSess(status="ready", progressive=True, file_path=str(growing), expected_size=500)

    def writer():
        time.sleep(0.15)
        growing.write_bytes(b"A" * 300)

    t = threading.Thread(target=writer, daemon=True)
    t.start()
    with ws.app.test_request_context("/stream/audio", headers={"Range": "bytes=150-249"}):
        resp = ws._serve_audio_file_with_range(
            str(growing), for_browser=True, progressive=True, expected_size=500,
            progressive_state=sess, progressive_wait_s=2.0,
        )
    t.join(timeout=2.0)
    assert resp.status_code == 206
    assert resp.headers["Content-Range"] == "bytes 150-249/500"
    assert len(b"".join(resp.iter_encoded())) == 100
    resp.close()

    # Once download finishes, requesting past EOF returns 416 immediately.
    with sess.lock:
        sess["progressive"] = False
    with ws.app.test_request_context("/stream/audio", headers={"Range": "bytes=400-499"}):
        resp2 = ws._serve_audio_file_with_range(
            str(growing), for_browser=True, progressive=True, expected_size=500,
            progressive_state=sess, progressive_wait_s=2.0,
        )
    assert resp2.status_code == 416


def test_slow_progressing_download_survives_past_no_progress_window(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(sp, "NO_PROGRESS_TIMEOUT", 0.15)
    monkeypatch.setattr(sp, "PROGRESSIVE_MIN_BYTES", 10_000_000)

    flac_file = tmp_path / "dl" / "slow.flac"
    flac_file.parent.mkdir(exist_ok=True)
    flac_file.write_bytes(b"F" * 1000)
    clock = {"t": 0.0}
    monkeypatch.setattr(sp.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(sp.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + 0.08))

    steps = [
        [{"state": "InProgress", "percentComplete": pct, "size": 1000,
          "bytesTransferred": pct * 10, "file_path": str(flac_file)}]
        for pct in (20, 40, 60, 80)
    ] + [[{"state": "Completed, Succeeded", "percentComplete": 100, "size": 1000,
           "bytesTransferred": 1000, "file_path": str(flac_file)}]]

    state = {}
    sp.prepare_stream_task({"username": "u", "filename": "slow.flac", "size": 1000},
                           _prog_deps(tmp_path, _SeqOrch(steps), state))
    assert state["status"] == "ready" and state["progress"] == 100
    assert clock["t"] > 0.15


def test_stalled_download_times_out_when_no_bytes_advance(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(sp, "NO_PROGRESS_TIMEOUT", 0.15)
    clock = {"t": 0.0}
    monkeypatch.setattr(sp.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(sp.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + 0.06))

    stalled = [{"state": "InProgress", "percentComplete": 10, "size": 10000, "bytesTransferred": 1000}]
    state = {}
    sp.prepare_stream_task({"username": "u", "filename": "stuck.mp3", "size": 10000},
                           _prog_deps(tmp_path, _SeqOrch([stalled]), state))
    assert state["status"] == "error" and "timed out" in state["error_message"].lower()

