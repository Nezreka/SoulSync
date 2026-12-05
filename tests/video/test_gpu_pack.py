"""#2442: the GPU pack. offered only where it would help, installs into a
temp folder and moves into place (a half pack is never loaded), refuses
without the disk room, reports pip's failure in plain words, and a finished
pack is what the preload searches."""
import os
import subprocess
import types

import pytest

from core.video.subtitles.ai import engine, gpu_pack, hardware



@pytest.fixture(autouse=True)
def _models_here(tmp_path, monkeypatch):
    from core.video.subtitles.providers import whisper as whisper_mod
    whisper_mod.set_models_dir_override(tmp_path / "whisper_models")
    monkeypatch.setattr(gpu_pack, "_state", {"state": "idle", "error": None, "started": None})
    monkeypatch.setattr(engine, "unload_model", lambda: None)
    # the linux paths, whatever machine runs the tests
    monkeypatch.setattr(gpu_pack, "_windows", lambda: False)
    monkeypatch.setattr(hardware, "_windows", lambda: False)
    yield
    whisper_mod.set_models_dir_override(None)


CARD_NO_LIBS = {"gpu": "NVIDIA GeForce RTX 3060", "cuda": False, "cuda_devices": 1}


def test_offered_for_a_card_without_the_libraries():
    assert gpu_pack.status(CARD_NO_LIBS)["offer"] is True


def test_not_offered_without_a_card_or_once_it_works():
    assert gpu_pack.status({"gpu": None, "cuda": False, "cuda_devices": 0})["offer"] is False
    assert gpu_pack.status({"gpu": "RTX", "cuda": True, "cuda_devices": 1})["offer"] is False


def test_refuses_without_room(monkeypatch):
    monkeypatch.setattr(gpu_pack.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=1024 ** 3))
    ok, why = gpu_pack.start_install()
    assert not ok and "5 GB" in why
    assert gpu_pack.status(CARD_NO_LIBS)["state"] == "idle"


def _fake_pip(monkeypatch, *, ok=True, libs=True):
    def run(cmd, **kw):
        target = cmd[cmd.index("--target") + 1]
        if libs:
            os.makedirs(os.path.join(target, "nvidia", "cublas", "lib"), exist_ok=True)
            open(os.path.join(target, "nvidia", "cublas", "lib", "libcublas.so.12"), "w").close()
        return subprocess.CompletedProcess(cmd, 0 if ok else 1, "", "" if ok else "ERROR: No matching distribution found")
    monkeypatch.setattr(gpu_pack.subprocess, "run", run)


def test_a_finished_install_lands_whole_and_the_preload_finds_it(monkeypatch):
    _fake_pip(monkeypatch)
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: {"cuda": True, "gpu": "RTX"})
    gpu_pack._install()
    assert gpu_pack.installed()
    assert not (gpu_pack.pack_dir().parent / "gpu_libs.partial").exists()
    assert gpu_pack.lib_roots() == [str(gpu_pack.pack_dir() / "nvidia")]
    assert gpu_pack.status({"cuda": True})["state"] == "idle"


def test_a_pip_failure_leaves_nothing_and_says_why(monkeypatch):
    _fake_pip(monkeypatch, ok=False, libs=False)
    gpu_pack._install()
    st = gpu_pack.status(CARD_NO_LIBS)
    assert st["state"] == "failed" and "No matching distribution" in st["error"]
    assert not gpu_pack.installed()
    assert not (gpu_pack.pack_dir().parent / "gpu_libs.partial").exists()


def test_installed_but_still_unusable_is_a_failure_not_silence(monkeypatch):
    _fake_pip(monkeypatch)
    monkeypatch.setattr(hardware, "detect",
                        lambda refresh=False: {"cuda": False, "cuda_problem": "your NVIDIA card is visible, but libcudnn.so.9 isn't installed"})
    gpu_pack._install()
    assert "libcudnn.so.9" in gpu_pack.status(CARD_NO_LIBS)["error"]


def test_the_preload_searches_the_pack(monkeypatch):
    _fake_pip(monkeypatch)
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: {"cuda": True})
    gpu_pack._install()
    loaded = []
    import ctypes
    monkeypatch.setattr(ctypes, "CDLL", lambda path, mode=0: loaded.append(path))
    hardware.reset_cuda_preload()
    hardware.preload_cuda_libs()
    assert any(p.endswith("libcublas.so.12") and "gpu_libs" in p for p in loaded)


def test_remove_drops_it(monkeypatch):
    _fake_pip(monkeypatch)
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: {"cuda": True})
    gpu_pack._install()
    assert gpu_pack.remove() is True
    assert not gpu_pack.installed()
