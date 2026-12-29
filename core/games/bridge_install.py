"""One-click installer for the Remote Game Bridge (``soulsync-remote-bridge``).

Mirrors ``core/games/host_install.py``: CI builds ``services/remote_bridge``
(linking ``libdatachannel`` + ``moonlight-common-c`` + optional ``libchiaki``)
and publishes a SHA-256 verified zip tagged ``remote-bridge-<fingerprint>``.
A server installs or updates the exact build matching its own source in one
click from Games Settings -> Remote Play (or ``POST /api/games/remote/bridge/install``).

Stdlib only at import time: CI calls ``source_fingerprint()`` before installing
project dependencies.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any, Callable

BRIDGE_DIR = Path(__file__).resolve().parents[2] / "services" / "remote_bridge"
SOURCE_FILES = (
    "src/main.cpp",
    "src/bridge_core.hpp",
    "src/opus_red.hpp",
    "src/viewer_queue.hpp",
    "src/stereo_mix.hpp",
    "Makefile",
    "build-windows.ps1",
    "build-linux.sh",
)
RELEASES = "https://github.com/Nezreka/SoulSync/releases/download"
MAX_BYTES = 400 * 1024 * 1024

_caps_cache: tuple[str, dict[str, Any]] | None = None
_asking: tuple[str, threading.Thread] | None = None
_ask_lock = threading.Lock()
# whoever asks what the bridge can do waits this long for it. its first start
# reads it and two dozen libraries off the disk: a moment, or a minute on a
# drive that's busy with something else. it goes on being asked meanwhile
ASK_WAIT_S = 5.0
ASK_AT_MOST_S = 120.0
NOTHING = {"webrtc": False, "moonlight": False, "chiaki": False, "hevc": False}


class BridgeInstallError(RuntimeError):
    """Raised when the remote bridge download, verification, or install fails."""


def platform_slug() -> str | None:
    """Target archive slug for this OS/arch, or None if no prebuilt asset exists."""
    mach = platform.machine().lower()
    if sys.platform == "win32" and mach in ("amd64", "x86_64"):
        return "windows-x86_64"
    if sys.platform.startswith("linux"):
        if mach in ("x86_64", "amd64"):
            return "linux-x86_64"
        if mach in ("aarch64", "arm64"):
            return "linux-arm64"
    return None


def install_dir() -> Path:
    slug = platform_slug() or "windows-x86_64"
    return BRIDGE_DIR / "bin" / slug


def asset_name() -> str:
    slug = platform_slug() or "windows-x86_64"
    return f"soulsync-remote-bridge-{slug}.zip"


def binary_name() -> str:
    return "soulsync-remote-bridge.exe" if sys.platform == "win32" else "soulsync-remote-bridge"


def source_fingerprint(bridge_dir: Path = BRIDGE_DIR) -> str:
    """First 16 hex of sha256 over the bridge's source files with LF normalization."""
    h = hashlib.sha256()
    for rel in SOURCE_FILES:
        data = (bridge_dir / rel).read_bytes().replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()[:16]


def release_tag(fingerprint: str) -> str:
    return f"remote-bridge-{fingerprint}"


def asset_urls(fingerprint: str) -> tuple[str, str]:
    base = f"{RELEASES}/{release_tag(fingerprint)}/{asset_name()}"
    return base, base + ".sha256"


def supported() -> bool:
    return platform_slug() is not None


def resolve_bridge_binary() -> Path | None:
    """Locate an installed ``soulsync-remote-bridge`` binary, or None."""
    env_bin = os.environ.get("SOULSYNC_REMOTE_BRIDGE_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    candidates = [
        install_dir() / binary_name(),
        BRIDGE_DIR / binary_name(),
        Path("/opt/remote_bridge/bin") / binary_name(),
    ]
    for path in candidates:
        if path.is_file():
            return path
    found = shutil.which(binary_name())
    return Path(found) if found else None


def probe_caps(binary: Path | None = None) -> dict[str, Any]:
    """Run ``soulsync-remote-bridge --caps`` once and cache its reported
    capabilities. ``loading`` is set while it hasn't answered yet: what it can't
    do and what isn't known yet are two things."""
    global _asking
    exe = binary or resolve_bridge_binary()
    if exe is None:
        return dict(NOTHING)
    # by the file, not its name alone: an update puts a new build in its place
    key = str(exe)
    with contextlib.suppress(OSError):
        st = exe.stat()
        key = f"{exe}|{st.st_mtime_ns}|{st.st_size}"
    if _caps_cache and _caps_cache[0] == key:
        return dict(_caps_cache[1])
    with _ask_lock:
        if _asking is None or _asking[0] != key or not _asking[1].is_alive():
            _asking = (key, threading.Thread(target=_ask, args=(exe, key), name="remote-bridge-caps", daemon=True))
            _asking[1].start()
        asking = _asking[1]
    asking.join(ASK_WAIT_S)
    if _caps_cache and _caps_cache[0] == key:
        return dict(_caps_cache[1])
    return {**NOTHING, "loading": True} if asking.is_alive() else dict(NOTHING)


def _ask(exe: Path, key: str) -> None:
    global _caps_cache
    with contextlib.suppress(Exception):
        proc = subprocess.run(  # noqa: S603
            [str(exe), "--caps"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=ASK_AT_MOST_S,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            caps = data.get("caps") if isinstance(data, dict) else {}
            if isinstance(caps, dict):
                out = {
                    "webrtc": bool(caps.get("webrtc")),
                    "moonlight": bool(caps.get("moonlight")),
                    "chiaki": bool(caps.get("chiaki")),
                    "hevc": bool(caps.get("hevc")),
                    # it takes the keys over stdin, and more controllers than one
                    "secrets_stdin": bool(caps.get("secrets_stdin")),
                    "pads": int(caps.get("pads") or 1),
                    # a picture in HDR, a PC's surround sound, rest mode for a
                    # PlayStation
                    "hdr": bool(caps.get("hdr")),
                    "surround": bool(caps.get("surround")),
                    "rest": bool(caps.get("rest")),
                    # a PC's stream that's too much for the network comes back
                    # smaller while the player stays connected
                    "eases": bool(caps.get("eases")),
                    # a PC can be told that a controller is a PlayStation one
                    "pad_kinds": bool(caps.get("pad_kinds")),
                }
                _caps_cache = (key, out)


def status() -> dict[str, Any]:
    """``in_place``, and what the bridge itself says it can stream"""
    return {**in_place(), "caps": probe_caps()}


def in_place() -> dict[str, Any]:
    """the bridge that's here and whether it's this server's, read from disk"""
    binary = resolve_bridge_binary()
    fp = source_fingerprint()
    stamp = install_dir() / "FINGERPRINT"
    installed_fp = stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else None
    return {
        "installed": binary is not None,
        "path": str(binary) if binary else None,
        "fingerprint": fp,
        "installed_fingerprint": installed_fp,
        "outdated": binary is not None and installed_fp is not None and installed_fp != fp,
        "can_install": supported(),
        "platform": platform_slug(),
        "download_url": asset_urls(fp)[0],
    }


def _http_get(url: str, *, timeout: int = 120) -> bytes:
    import requests

    try:
        resp = requests.get(url, timeout=timeout, stream=True)
    except requests.RequestException as exc:
        raise BridgeInstallError(f"Could not reach GitHub releases: {exc}") from exc
    if resp.status_code == 404:
        raise BridgeInstallError(
            "No prebuilt remote bridge release exists yet for this server version. "
            "Wait for the Remote Bridge build workflow to publish it, or build services/remote_bridge locally."
        )
    if resp.status_code != 200:
        raise BridgeInstallError(f"Remote bridge download failed (HTTP {resp.status_code}).")
    buf = io.BytesIO()
    total = 0
    for chunk in resp.iter_content(chunk_size=131072):
        if not chunk:
            continue
        total += len(chunk)
        if total > MAX_BYTES:
            raise BridgeInstallError("Remote bridge archive exceeded maximum expected size.")
        buf.write(chunk)
    return buf.getvalue()


def install(
    *,
    fetch: Callable[[str], bytes] | None = None,
    dest: Path | None = None,
) -> dict[str, Any]:
    """Download, SHA-256 verify, and atomically install the matching remote bridge build."""
    global _caps_cache
    getter = fetch or _http_get
    fp = source_fingerprint()
    zip_url, sha_url = asset_urls(fp)

    sha_raw = getter(sha_url).decode("ascii", errors="replace").strip()
    expected = sha_raw.split()[0].lower() if sha_raw else ""
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise BridgeInstallError("Invalid SHA-256 checksum file for remote bridge release.")

    blob = getter(zip_url)
    actual = hashlib.sha256(blob).hexdigest().lower()
    if actual != expected:
        raise BridgeInstallError(f"Checksum mismatch for remote bridge archive (expected {expected[:12]}, got {actual[:12]}).")

    target = dest or install_dir()
    target.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".bridge-stage-") as stage_raw:
        stage = Path(stage_raw)
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    rel = Path(info.filename)
                    if rel.is_absolute() or ".." in rel.parts:
                        raise BridgeInstallError(f"Unsafe path in bridge archive: {info.filename!r}")
                    out_file = stage / rel
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(out_file, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        except zipfile.BadZipFile as exc:
            raise BridgeInstallError(f"Corrupt remote bridge zip archive: {exc}") from exc

        exe = stage / binary_name()
        if not exe.is_file():
            raise BridgeInstallError(f"Remote bridge archive did not contain {binary_name()}.")
        if sys.platform != "win32":
            os.chmod(exe, 0o755)
        (stage / "FINGERPRINT").write_text(fp + "\n", encoding="ascii")

        if target.exists():
            backup = target.with_name(target.name + ".old")
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            shutil.move(str(target), str(backup))
            try:
                shutil.move(str(stage), str(target))
            except Exception:
                shutil.move(str(backup), str(target))
                raise
            shutil.rmtree(backup, ignore_errors=True)
        else:
            shutil.move(str(stage), str(target))

    _caps_cache = None
    return status()
