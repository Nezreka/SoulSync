"""the folder an analysis process keeps numba's compiled code in: never two
processes in one (core/analysis/kernel_cache.py)"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from core.analysis import kernel_cache as K

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path / "kernels"))
    return tmp_path / "kernels"


def test_two_at_once_never_share_and_the_next_one_finds_it_warm(base):
    a, b = K.claim(), K.claim()
    assert a.path == str(base / "1") and b.path == str(base / "2")
    (base / "1" / "compiled.nbc").write_bytes(b"x")
    a.release()
    c = K.claim()
    assert c.path == a.path and os.listdir(c.path) == ["compiled.nbc"]
    b.release()
    c.release()


def test_another_server_on_this_machine_counts_too(base):
    """and a server that died doesn't keep its folder"""
    held = subprocess.Popen(
        [sys.executable, "-c", "import sys; from core.analysis import kernel_cache as K; f = K.claim(); "
                               "print(f.path, flush=True); sys.stdin.read()"],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert held.stdout.readline().strip() == str(base / "1")
        mine = K.claim()
        assert mine.path == str(base / "2")
        mine.release()
    finally:
        held.kill()
        held.wait(timeout=10)
    again = K.claim()
    assert again.path == str(base / "1")
    again.release()


def test_what_a_crash_left_behind_goes(base):
    folder = K.claim()
    (base / "1" / "librosa_1").mkdir()
    (base / "1" / "librosa_1" / "beat.nbc").write_bytes(b"x")
    folder.forget()
    folder.release()
    again = K.claim()
    assert again.path == folder.path and os.listdir(again.path) == []
    again.release()


def test_with_every_folder_taken_the_next_gets_one_thats_thrown_away(base, monkeypatch):
    monkeypatch.setattr(K, "FOLDERS", 1)
    first, extra = K.claim(), K.claim()
    assert extra.path != first.path and os.path.isdir(extra.path)
    assert os.path.dirname(extra.path) != str(base)
    extra.release()
    assert not os.path.exists(extra.path) and os.path.isdir(first.path)
    first.release()


def test_a_folder_that_cant_be_made_is_no_reason_to_fail(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("in the way")
    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path / "file"))
    folder = K.claim()
    assert os.path.isdir(folder.path)
    folder.release()
    assert not os.path.exists(folder.path)
