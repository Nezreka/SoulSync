"""the GPU pack: the NVIDIA libraries Whisper needs to run on a graphics card,
downloaded once into the data folder from Settings (#2442).

the plain image leaves them out (about 2 GB, and most servers have no NVIDIA
card). the nvidia container runtime mounts the driver alone, so a card shows
up but the first job dies with "Library libcublas.so.12 is not found". this
installs cublas and cudnn as pip wheels next to the whisper models, where they
outlive image updates, and hardware.preload_cuda_libs loads them from there.
no compose change, no restart.

linux only; the windows build finds its own."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("video.subtitles.ai.gpu_pack")

# cublas 12 and cudnn 9: what ctranslate2 4.x is built against (the same two
# the Dockerfile's WHISPER_CUDA build installs)
PACKAGES = ("nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*")
# room for the wheels and the unpacked libraries side by side
NEEDS_FREE_BYTES = 5 * 1024 ** 3
MARKER = ".soulsync-gpu-pack"
INSTALL_TIMEOUT_S = 60 * 60

def _windows() -> bool:
    """a seam: the tests run the linux paths on any machine"""
    return os.name == "nt"


_lock = threading.Lock()
_state: Dict[str, Any] = {"state": "idle", "error": None, "started": None}


def pack_dir() -> Path:
    """beside the whisper models, so it lives wherever they do"""
    from core.video.subtitles.providers import whisper as whisper_mod
    return whisper_mod.models_dir().parent / "gpu_libs"


def lib_roots() -> list:
    """the nvidia/ folders a finished pack holds (for the preload)"""
    root = pack_dir() / "nvidia"
    return [str(root)] if (pack_dir() / MARKER).exists() and root.is_dir() else []


def installed() -> bool:
    return bool(lib_roots())


def _size(path: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


def status(hw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{offer, installed, state, error, size_bytes, why}. ``offer`` is true
    only where the pack would help: linux, a card the driver shows, and the
    libraries missing."""
    from . import hardware
    hw = hw if hw is not None else hardware.detect()
    with _lock:
        st = dict(_state)
    have = installed()
    card = bool(hw.get("gpu") or hw.get("cuda_devices"))
    offer = not _windows() and card and not hw.get("cuda") and not have
    return {
        "offer": offer or st["state"] in ("installing", "failed"),
        "installed": have,
        "state": st["state"],
        "error": st["error"],
        "size_bytes": _size(pack_dir()) if have else 0,
        "working": bool(hw.get("cuda")),
    }


def start_install() -> tuple:
    """(ok, reason). runs pip on its own thread into a temp folder, then
    moves it into place, so a half-finished pack is never loaded."""
    if _windows():
        return False, "the GPU pack is for the Linux and Docker server"
    with _lock:
        if _state["state"] == "installing":
            return False, "the GPU pack is already downloading"
        dest = pack_dir()
        dest.parent.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(dest.parent).free
        if free < NEEDS_FREE_BYTES:
            return False, "the GPU pack needs about 5 GB free next to the Whisper models (%.1f GB free)" % (free / 1024 ** 3)
        _state.update(state="installing", error=None, started=time.time())
    threading.Thread(target=_install, name="gpu-pack-install", daemon=True).start()
    return True, None


def _install() -> None:
    dest = pack_dir()
    tmp = dest.parent / (dest.name + ".partial")
    try:
        shutil.rmtree(tmp, ignore_errors=True)
        cmd = [sys.executable, "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
               "--target", str(tmp), *PACKAGES]
        logger.info("gpu pack: installing %s", " ".join(PACKAGES))
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=INSTALL_TIMEOUT_S)
        if out.returncode != 0:
            tail = (out.stderr or out.stdout or "").strip().splitlines()[-3:]
            raise RuntimeError("pip couldn't install it: %s" % " ".join(tail)[:300])
        if not (tmp / "nvidia").is_dir():
            raise RuntimeError("the download finished without the NVIDIA libraries")
        (tmp / MARKER).write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
        _after_change()
        from . import hardware
        hw = hardware.detect(refresh=True)
        if not hw.get("cuda"):
            raise RuntimeError(hw.get("cuda_problem") or "the card still can't be used")
        logger.info("gpu pack: installed, %s", hardware.summary(hw))
        with _lock:
            _state.update(state="idle", error=None)
    except subprocess.TimeoutExpired:
        _fail(tmp, "the download took over an hour and was stopped")
    except Exception as e:  # noqa: BLE001
        logger.warning("gpu pack: install failed", exc_info=True)
        _fail(tmp, str(e))


def _fail(tmp: Path, why: str) -> None:
    shutil.rmtree(tmp, ignore_errors=True)
    with _lock:
        _state.update(state="failed", error=why)


def _after_change() -> None:
    """the next detect and the next model load see the new libraries"""
    from . import engine, hardware
    hardware.reset_cuda_preload()
    engine.unload_model()


def remove() -> bool:
    """drops the pack. libraries already loaded stay in memory until the
    server restarts, so a removal says so"""
    with _lock:
        if _state["state"] == "installing":
            raise RuntimeError("the GPU pack is still downloading")
        _state.update(state="idle", error=None)
    had = pack_dir().exists()
    shutil.rmtree(pack_dir(), ignore_errors=True)
    from . import hardware
    hardware.detect(refresh=True)
    return had
