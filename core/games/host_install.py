"""The game host for a Windows server, installed in one click.

Play runs a native host (services/emu_host, soulsync-emu-host). The Docker
image builds it; a Windows server running SoulSync directly has nothing to
build it with. CI builds it on Windows for every change to its source and
publishes the build (the exe and the DLLs it loads) as a GitHub release tagged
``emu-host-<fingerprint>``; this module finds the build for this server's own
source, checks its checksum, and installs it where core/games/emu_host.py
looks (services/emu_host/bin/windows-x86_64).

The fingerprint is the host's source (C++, header, Makefile, build script) with
line endings normalised, so a git checkout with CRLF and CI's LF agree, and a
host never runs under a server whose source differs from the one it was built
from. Stdlib only at import: CI calls ``source_fingerprint`` before anything
else is installed.
"""

from __future__ import annotations

import hashlib
import io
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable

HOST_DIR = Path(__file__).resolve().parents[2] / "services" / "emu_host"
INSTALL_DIR = HOST_DIR / "bin" / "windows-x86_64"
SOURCE_FILES = (
    "src/main.cpp",
    "src/opus_red.hpp",
    "src/viewer_queue.hpp",
    "src/pixel_scale.hpp",
    "src/save_files.hpp",
    "src/stream_control.hpp",
    "src/hw_gl.hpp",
    "src/cuda_gl_interop.hpp",
    "src/hw_vulkan.hpp",
    "include/libretro_vulkan.h",
    "src/core_options.hpp",
    "src/controller_ports.hpp",
    "src/game_keyboard.hpp",
    "src/utf8.rc",
    "src/utf8.manifest",
    "include/libretro_host.h",
    "include/libretro.h",
    "include/libretro_min.h",
    "Makefile",
    "build-windows.ps1",
)
RELEASES = "https://github.com/Nezreka/SoulSync/releases/download"
ASSET = "soulsync-emu-host-windows-x86_64.zip"
# the bundle is ~60 MB; anything far past that isn't ours
MAX_BYTES = 400 * 1024 * 1024


def source_fingerprint(host_dir: Path = HOST_DIR) -> str:
    """the first 16 hex of a sha256 over the host's source files, in order,
    each as its name and its text with CRLF made LF"""
    h = hashlib.sha256()
    for rel in SOURCE_FILES:
        data = (host_dir / rel).read_bytes().replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()[:16]


def release_tag(fingerprint: str) -> str:
    return f"emu-host-{fingerprint}"


def asset_urls(fingerprint: str) -> tuple[str, str]:
    base = f"{RELEASES}/{release_tag(fingerprint)}/{ASSET}"
    return base, base + ".sha256"


def supported() -> bool:
    """one-click install is for a Windows x64 server (Docker has its own)"""
    import platform

    return sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")


def status() -> dict[str, Any]:
    """``in_place``, and what the host itself says: it is started once to ask"""
    from core.games.emu_host import host_vulkan_cached

    host = in_place()
    # PS3 / Xbox / Xbox 360 cores draw through Vulkan (Xbox 360 only can)
    return {**host, "vulkan": host_vulkan_cached() if host["installed"] else False}


def in_place() -> dict[str, Any]:
    """the host that's here and whether it's this server's, read from disk"""
    from core.games.emu_host import resolve_emu_host_binary

    binary = resolve_emu_host_binary()
    fp = source_fingerprint()
    stamp = INSTALL_DIR / "FINGERPRINT"
    installed_fp = stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else None
    return {
        "installed": binary is not None,
        "path": str(binary) if binary else None,
        "fingerprint": fp,
        "installed_fingerprint": installed_fp,
        # a host built from other source: the server and host may not agree.
        # one with no fingerprint at all (built by hand, or from before the
        # stamp) can't be shown to match: it's offered the update too, or the
        # card said Ready over a host without 3D and nothing could replace it.
        # only where there is one to offer: docker builds its own into the
        # image, unstamped, and read "Update ready" for good
        "outdated": binary is not None and installed_fp != fp and (installed_fp is not None or supported()),
        "can_install": supported(),
        "download_url": asset_urls(fp)[0],
    }


def _http_get(url: str, *, timeout: int = 120) -> bytes:
    import requests

    resp = requests.get(url, timeout=timeout, stream=True)
    if resp.status_code == 404:
        raise FileNotFoundError(url)
    resp.raise_for_status()
    buf = io.BytesIO()
    for chunk in resp.iter_content(chunk_size=1 << 20):
        buf.write(chunk)
        if buf.tell() > MAX_BYTES:
            raise ValueError("the download is larger than any game host build")
    return buf.getvalue()


class HostInstallError(Exception):
    """why the host couldn't be installed, in words for the page"""


def install(*, get: Callable[[str], bytes] = _http_get, dest: Path = INSTALL_DIR,
            fingerprint: str | None = None) -> dict[str, Any]:
    """download this server's build, check it, put it in place. The old host
    stays until the new one is fully unpacked and checked"""
    fp = fingerprint or source_fingerprint()
    zip_url, sum_url = asset_urls(fp)
    try:
        expected = get(sum_url).decode("ascii", "replace").split()[0].strip().lower()
        blob = get(zip_url)
    except FileNotFoundError:
        raise HostInstallError(
            "There's no game host build for this version of SoulSync yet. It's built "
            "automatically after each update; try again in a little while."
        ) from None
    except Exception as exc:
        raise HostInstallError(f"Couldn't download the game host: {exc}") from None
    got = hashlib.sha256(blob).hexdigest()
    if len(expected) != 64 or got != expected:
        raise HostInstallError("The download didn't match its checksum, so it wasn't installed.")
    # unpacked beside the install (same drive, so the swap is a rename)
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".host-", dir=dest.parent))
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if name.endswith("/"):
                    continue
                # flat: a name with a folder, a drive or a parent in it isn't ours
                if "/" in name or ":" in name or name in ("", ".", ".."):
                    raise HostInstallError(f"The download had an unexpected file ({info.filename}).")
                with zf.open(info) as src, open(staging / name, "wb") as out:
                    shutil.copyfileobj(src, out)
        if not (staging / "soulsync-emu-host.exe").is_file():
            raise HostInstallError("The download had no soulsync-emu-host.exe in it.")
        (staging / "FINGERPRINT").write_text(fp, encoding="utf-8")
        old = dest.with_name(dest.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        try:
            if dest.exists():
                dest.rename(old)
            staging.rename(dest)
        except OSError:
            # a running game holds the old host's files open on Windows
            if old.exists() and not dest.exists():
                old.rename(dest)
            raise HostInstallError("End any game that's running, then install again.") from None
        shutil.rmtree(old, ignore_errors=True)
    except zipfile.BadZipFile:
        raise HostInstallError("The download wasn't a readable zip.") from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return {**status(), "installed_now": True}


__all__ = ["HostInstallError", "install", "release_tag", "source_fingerprint", "status", "supported"]
