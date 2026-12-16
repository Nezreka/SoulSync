"""Soul City for the TV apps: the pack, where it comes from, how it's served.

The Roku app (and the Shield's native screensaver) draw the web player's Soul
City themselves. Their art is a *pack* baked from the web's own renderer and
art (scripts/screensaver_pack: bake_world.mjs, pack.py), served at the stable
URLs ``/static/screensaver/roku/<file>``:

* ``city.json`` the pack's index (tiles, sprites, plan, events, audio)
* ``pack.json`` its manifest: ``{"version", "files": {path: {"sha256", "size"}}}``
* ``fhd/...`` and ``hd/...`` the art at 1:1 and 2/3 (1080p and 720p)
* ``audio/city-pad.wav`` the city's mood

The pack is never committed. Where a server finds it, in order:

1. bundled: ``webui/static/screensaver/roku`` (the Docker image builds it in,
   or someone ran the bake by hand);
2. downloaded: ``<data folder>/screensaver-roku`` (the folder the music
   database lives in). A source install has no pack: the first request for
   one starts a download, in the background, of the pack CI built for this
   server's own source (release ``roku-city-<version>``), checks every
   checksum, and swaps it in. A pack of another version keeps being served
   while the new one comes down.

The version is a hash of everything the pack is made from (the renderer, the
art, the bake), so it only changes when the city does. Stdlib only at import:
CI and the Docker build compute the version before anything is installed.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("screensaver.roku_pack")

ROOT = Path(__file__).resolve().parents[2]
SAVER_SRC = "webui/src/routes/player/-ui/screensaver"
ART = "webui/static/screensaver"
# the code the pack is made from: the renderer the bake runs and the bake
CODE_FILES = (
    f"{SAVER_SRC}/journey.ts",
    f"{SAVER_SRC}/city-life.ts",
    f"{SAVER_SRC}/expeditions.ts",
    f"{SAVER_SRC}/holidays.ts",
    f"{SAVER_SRC}/weather.ts",
    "scripts/screensaver_pack/bake_world.mjs",
    "scripts/screensaver_pack/pack.py",
)
# the scene's sidewalk props road() stamps (manifest art, not journey.json's)
PROPS = ("sp-hotdog.png", "sp-hydrant.png", "sp-mailbox.png", "sp-newsstand.png")
URL_PREFIX = "/static/screensaver/roku/"
RELEASES = "https://github.com/Nezreka/SoulSync/releases/download"
ZIP_ASSET = "soulsync-roku-city.zip"
MANIFEST_ASSET = "soulsync-roku-city.json"
MANIFEST = "pack.json"
# the pack is ~66 MB; anything far past that isn't ours
MAX_BYTES = 400 * 1024 * 1024
# after a failed download, wait this long before a request tries again
RETRY_AFTER_S = 600


def _text(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def art_files(root: Path = ROOT) -> list[str]:
    """the art the pack is cut from: journey.json's list, the props, the scenes"""
    plan = json.loads((root / ART / "journey.json").read_text(encoding="utf-8"))
    names = sorted(set(plan["art"]) | set(PROPS))
    return [f"{ART}/journey.json", f"{ART}/manifest.json"] + [f"{ART}/{n}" for n in names]


def source_fingerprint(root: Path = ROOT) -> str:
    """the pack version: the first 16 hex of a sha256 over every input, in
    order, each as its path and its bytes (text with CRLF made LF, so a
    windows checkout and CI agree)"""
    h = hashlib.sha256()
    for rel in list(CODE_FILES) + art_files(root):
        data = (root / rel).read_bytes()
        if not rel.endswith(".png"):
            data = _text(data)
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()[:16]


_fingerprints: dict[str, str] = {}


def current_version(root: Path = ROOT) -> str:
    """this server's pack version, hashed once per process (the art is ~85 MB)"""
    key = str(root)
    if key not in _fingerprints:
        _fingerprints[key] = source_fingerprint(root)
    return _fingerprints[key]


def release_tag(version: str) -> str:
    return f"roku-city-{version}"


def asset_urls(version: str) -> tuple[str, str]:
    base = f"{RELEASES}/{release_tag(version)}"
    return f"{base}/{ZIP_ASSET}", f"{base}/{MANIFEST_ASSET}"


def bundled_dir(root: Path = ROOT) -> Path:
    return root / ART / "roku"


def data_dir() -> Path:
    """the server's data folder (where the music database lives)"""
    db = os.environ.get("DATABASE_PATH", "database/music_library.db")
    return Path(os.path.dirname(os.path.abspath(db)))


def downloaded_dir() -> Path:
    return data_dir() / "screensaver-roku"


def read_manifest(folder: Path) -> Optional[dict]:
    """a folder's pack.json, when it holds a pack (its index included)"""
    try:
        man = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(man, dict) or not isinstance(man.get("files"), dict):
        return None
    if not (folder / "city.json").is_file():
        return None
    return man


# ── the download ──────────────────────────────────────────────────────────


class PackError(Exception):
    """why the pack couldn't be put in place, in plain words"""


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
            raise PackError("the download is larger than any Soul City pack")
    return buf.getvalue()


def _safe_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or ":" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def install(version: str, dest: Path, *, get: Callable[[str], bytes] = _http_get) -> dict:
    """download the pack built for ``version``, check every checksum, swap it
    into ``dest``. whatever was there stays until the new one is checked"""
    zip_url, man_url = asset_urls(version)
    try:
        release = json.loads(get(man_url).decode("utf-8"))
        blob = get(zip_url)
    except FileNotFoundError:
        raise PackError(
            "There's no Soul City pack for this version of SoulSync yet. It's built automatically after each update; it'll be fetched again in a while."
        ) from None
    except PackError:
        raise
    except Exception as exc:  # noqa: BLE001 - any transport failure is a retry later
        raise PackError(f"Couldn't download the Soul City pack: {exc}") from None
    if release.get("version") != version:
        raise PackError("The pack on the release is for another version of SoulSync.")
    want_zip = (release.get("zip") or {}).get("sha256", "")
    if hashlib.sha256(blob).hexdigest() != want_zip:
        raise PackError("The download didn't match its checksum, so it wasn't installed.")
    files = release.get("files") or {}
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".roku-pack-", dir=dest.parent))
    try:
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                names = [i.filename for i in zf.infolist() if not i.filename.endswith("/")]
                if set(names) != set(files) | {MANIFEST}:
                    raise PackError("The download didn't hold the files its manifest lists.")
                for name in names:
                    if not _safe_name(name):
                        raise PackError(f"The download had an unexpected file ({name}).")
                    data = zf.read(name)
                    if name != MANIFEST and hashlib.sha256(data).hexdigest() != files[name]["sha256"]:
                        raise PackError(f"{name} didn't match its checksum, so the pack wasn't installed.")
                    out = staging / name
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(data)
        except zipfile.BadZipFile:
            raise PackError("The download wasn't a readable zip.") from None
        if read_manifest(staging) is None:
            raise PackError("The download had no pack index.")
        old = dest.with_name(dest.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            dest.rename(old)
        staging.rename(dest)
        shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return {"version": version, "files": len(files)}


# ── what the route asks ───────────────────────────────────────────────────

_lock = threading.Lock()
_state: dict[str, Any] = {"status": "idle", "error": None, "failed_at": 0.0, "thread": None}


def _run(version: str, dest: Path, get: Callable[[str], bytes]) -> None:
    try:
        install(version, dest, get=get)
        logger.info("soul city pack %s installed in %s", version, dest)
        with _lock:
            _state.update(status="idle", error=None)
    except Exception as exc:  # noqa: BLE001 - kept as words for the route
        logger.warning("soul city pack %s: %s", version, exc)
        with _lock:
            _state.update(status="failed", error=str(exc), failed_at=time.monotonic())


def start_download(version: str, dest: Path, *, get: Optional[Callable[[str], bytes]] = None) -> bool:
    """start the background download unless one runs, or one just failed.
    never waits for it"""
    with _lock:
        if _state["status"] == "downloading":
            return False
        if _state["status"] == "failed" and time.monotonic() - _state["failed_at"] < RETRY_AFTER_S:
            return False
        _state.update(status="downloading", error=None)
        t = threading.Thread(target=_run, args=(version, dest, get or _http_get), name="roku-city-pack", daemon=True)
        _state["thread"] = t
    t.start()
    return True


def locate(rel: str, *, version: Optional[str] = None, root: Path = ROOT, get: Optional[Callable[[str], bytes]] = None) -> tuple[Optional[Path], dict]:
    """(the folder to serve ``rel`` from, the pack's status). a missing pack,
    or one of another version, starts the download in the background"""
    bundled = bundled_dir(root)
    if read_manifest(bundled) is not None:
        return bundled, {"status": "ready", "source": "bundled"}
    want = version or current_version(root)
    dest = downloaded_dir()
    have = read_manifest(dest)
    if have is not None:
        if have.get("version") != want:
            start_download(want, dest, get=get)
            return dest, {"status": "updating", "source": "downloaded"}
        return dest, {"status": "ready", "source": "downloaded"}
    start_download(want, dest, get=get)
    with _lock:
        status, error = _state["status"], _state["error"]
    return None, {"status": "failed" if status == "failed" else "downloading", "error": error}


def _reset_for_tests() -> None:
    with _lock:
        t = _state.get("thread")
    if t is not None:
        t.join(timeout=10)
    with _lock:
        _state.update(status="idle", error=None, failed_at=0.0, thread=None)


__all__ = [
    "PackError",
    "URL_PREFIX",
    "asset_urls",
    "install",
    "locate",
    "read_manifest",
    "release_tag",
    "source_fingerprint",
    "start_download",
]
