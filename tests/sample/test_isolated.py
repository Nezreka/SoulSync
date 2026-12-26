"""M11: native audio analysis runs in a child process, so a numba segfault
fails one analysis instead of killing the server."""

import os
import subprocess
import sys
import time

import pytest

from core.analysis import kernel_cache
from core.sample import isolated


@pytest.fixture(autouse=True)
def _no_child_left():
    yield
    with isolated._LOCK:
        if isolated._REAPER is not None:
            isolated._REAPER.cancel()
            isolated._REAPER = None
        isolated._stop_child_locked()


def _wait_for(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not check() and time.monotonic() < deadline:
        time.sleep(0.05)
    return check()


def test_an_analysis_error_comes_back_as_an_exception():
    with pytest.raises(RuntimeError):
        isolated.analyze_track_isolated("/nonexistent/track.wav")


def _dying():
    # dies mid-request, the way a segfault in the analysis would
    return subprocess.Popen(
        [sys.executable, "-c", "import os, sys; sys.stdin.readline(); os._exit(139)"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


def test_a_crashed_child_is_followed_by_one_without_its_compiled_code(monkeypatch, tmp_path):
    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(isolated, "_CHILD", _dying())
    monkeypatch.setattr(isolated, "_KERNELS", kernel_cache.claim())
    (tmp_path / "1" / "beat.nbc").write_bytes(b"half of each")
    # the same request, answered by the next one
    with pytest.raises(RuntimeError, match="audio file not found"):
        isolated.analyze_track_isolated("/any.wav")
    assert not (tmp_path / "1" / "beat.nbc").exists()


def test_a_crashed_child_fails_only_its_request(monkeypatch):
    made = []
    with monkeypatch.context() as m:
        def child():
            made.append(_dying())
            m.setattr(isolated, "_CHILD", made[-1])
            return made[-1]
        m.setattr(isolated, "_child", child)
        with pytest.raises(RuntimeError, match="crashed"):
            isolated.analyze_track_isolated("/any.wav")
        assert len(made) == 2 and isolated._CHILD is None
    # ...and the next request gets a fresh child that answers again
    with pytest.raises(RuntimeError, match="audio file not found"):
        isolated.analyze_track_isolated("/nonexistent/track.wav")


def test_an_idle_child_exits_and_the_next_request_starts_a_fresh_one(monkeypatch):
    # #1938: librosa, numba and llvm stay resident in the child after an
    # analysis, so an idle child gives its memory back by exiting
    monkeypatch.setattr(isolated, "IDLE_EXIT_S", 0.3)
    with pytest.raises(RuntimeError):
        isolated.analyze_track_isolated("/nonexistent/track.wav")
    first = isolated._CHILD
    assert first is not None and first.poll() is None

    assert _wait_for(lambda: isolated._CHILD is None)
    assert first.wait(timeout=5) == 0   # closed its input and left, not killed

    with pytest.raises(RuntimeError, match="audio file not found"):
        isolated.analyze_track_isolated("/nonexistent/track.wav")
    assert isolated._CHILD is not None and isolated._CHILD is not first


def test_a_child_in_use_is_never_reaped(monkeypatch):
    # a backfill's tracks come one after another: one child for the batch
    monkeypatch.setattr(isolated, "IDLE_EXIT_S", 0.6)
    children = set()
    for _ in range(6):
        with pytest.raises(RuntimeError):
            isolated.analyze_track_isolated("/nonexistent/track.wav")
        children.add(isolated._CHILD.pid)
        time.sleep(0.2)
    assert len(children) == 1


def test_zero_keeps_the_child(monkeypatch):
    monkeypatch.setattr(isolated, "IDLE_EXIT_S", 0)
    with pytest.raises(RuntimeError):
        isolated.analyze_track_isolated("/nonexistent/track.wav")
    time.sleep(0.4)
    assert isolated._REAPER is None
    assert isolated._CHILD is not None and isolated._CHILD.poll() is None


def test_the_child_gets_a_numba_cache_it_can_write(monkeypatch, tmp_path):
    # a fresh child loads compiled kernels instead of recompiling them; numba's
    # default sits beside librosa, which a container can't write
    seen = {}
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        seen["env"] = kwargs.get("env") or {}
        return real_popen(*args, **kwargs)

    monkeypatch.delenv("NUMBA_CACHE_DIR", raising=False)
    monkeypatch.setattr(isolated.subprocess, "Popen", popen)
    with pytest.raises(RuntimeError):
        isolated.analyze_track_isolated("/nonexistent/track.wav")
    folder = seen["env"]["NUMBA_CACHE_DIR"]
    assert os.path.basename(os.path.dirname(folder)) == "soulsync-numba-cache" and os.path.isdir(folder)

    with isolated._LOCK:
        isolated._stop_child_locked()
    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path))
    with pytest.raises(RuntimeError):
        isolated.analyze_track_isolated("/nonexistent/track.wav")
    assert seen["env"]["NUMBA_CACHE_DIR"] == str(tmp_path / "1")    # in the one that was set


def test_backfill_and_studio_share_a_child_but_only_studio_gets_markers(tmp_path):
    import numpy as np
    import soundfile as sf

    path = str(tmp_path / "beats.wav")
    clicks = np.zeros(22050 * 12, dtype=np.float32)
    clicks[::11025] = 0.8
    sf.write(path, clicks, 22050)
    tempo = isolated.analyze_track_isolated(path, bpm_only=True)
    child = isolated._CHILD
    full = isolated.analyze_track_isolated(path)
    assert isolated._CHILD is child
    assert full["onsets"] and "key" in full
    assert tempo == {"bpm": full["bpm"], "bpm_sure": full["bpm_sure"]}
