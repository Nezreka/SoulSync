"""#2442: the nvidia container runtime mounts the driver, so ctranslate2
counts the card, but without cublas/cudnn the first real job dies ("Library
libcublas.so.12 is not found"). the card must not count as usable, and a
model that loads on the gpu but can't run there falls back to the cpu."""
import sys
import types

import pytest

from core.video.subtitles.ai import engine, hardware


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(hardware, "_cache", {})
    monkeypatch.setattr(hardware, "_gpu_name", lambda: "NVIDIA GeForce RTX 3060")
    engine.unload_model()
    yield
    engine.unload_model()


def _ct2(monkeypatch, devices):
    fake = types.SimpleNamespace(get_cuda_device_count=lambda: devices,
                                 get_supported_compute_types=lambda dev: {"int8_float16", "float16"})
    monkeypatch.setitem(sys.modules, "ctranslate2", fake)
    import importlib.util
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *a: object() if name in ("ctranslate2", "faster_whisper") else real(name, *a))


def test_a_card_without_the_math_libraries_is_not_cuda(monkeypatch):
    _ct2(monkeypatch, 1)
    monkeypatch.setattr(hardware, "cuda_math_missing", lambda: "libcublas.so.12")
    info = hardware.detect(refresh=True)
    assert info["cuda"] is False
    assert "libcublas.so.12" in info["cuda_problem"]
    assert info["gpu"] == "NVIDIA GeForce RTX 3060"


def test_a_card_with_them_is_cuda(monkeypatch):
    _ct2(monkeypatch, 1)
    monkeypatch.setattr(hardware, "cuda_math_missing", lambda: None)
    assert hardware.detect(refresh=True)["cuda"] is True


class _Model:
    made: list = []

    def __init__(self, model_dir, device="cpu", compute_type="int8", **kw):
        self.device = device
        _Model.made.append((device, compute_type))

    def transcribe(self, audio, **kw):
        if self.device == "cuda":
            def boom():
                raise RuntimeError("Library libcublas.so.12 is not found or cannot be loaded")
                yield  # a generator that raises on the first step
            return boom(), None
        return iter(()), None


def _whisper(monkeypatch, cuda_ok):
    _Model.made = []
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=_Model))
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: {"cuda": True})
    monkeypatch.setattr(engine, "_cuda_compute_types", lambda: ["int8_float16", "float16"])
    if cuda_ok:
        monkeypatch.setattr(engine, "_gpu_smoke_test", lambda model: None)


def test_a_gpu_that_fails_its_first_job_falls_back_to_the_cpu(monkeypatch):
    _whisper(monkeypatch, cuda_ok=False)
    model, device = engine.load_model("/models/small", device_pref="auto")
    assert device == "cpu" and model.device == "cpu"
    assert ("cpu", "int8") in _Model.made


def test_a_working_gpu_stays_on_the_gpu(monkeypatch):
    _whisper(monkeypatch, cuda_ok=True)
    _model, device = engine.load_model("/models/small", device_pref="auto")
    assert device == "cuda"
