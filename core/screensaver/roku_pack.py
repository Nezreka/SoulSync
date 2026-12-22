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
   or someone ran the bake by hand), when its version is this server's;
2. downloaded: ``<data folder>/screensaver-roku`` (the folder the music
   database lives in). On startup or first request, a source install
   downloads in the background the pack CI built for this
   server's own source (release ``roku-city-<version>``), checks every
   checksum, and swaps it in. A pack of another version (downloaded or
   bundled) keeps being served while the new one comes down.

The version is a hash of everything the pack is made from (the renderer, the
art, the bake), so it only changes when the city does. Stdlib only at import:
CI and the Docker build compute the version before anything is installed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("soulsync.screensaver.roku_pack")

ROOT = Path(__file__).resolve().parents[2]
SAVER_SRC = "webui/src/routes/player/-ui/screensaver"
ART = "webui/static/screensaver"
# the code the pack is made from: the renderer the bake runs and the bake
CODE_FILES = (
    f"{SAVER_SRC}/journey.ts",
    f"{SAVER_SRC}/city-life.ts",
    f"{SAVER_SRC}/city-motion.ts",
    f"{SAVER_SRC}/expeditions.ts",
    f"{SAVER_SRC}/holidays.ts",
    f"{SAVER_SRC}/weather.ts",
    f"{SAVER_SRC}/city-seasons.ts",
    f"{SAVER_SRC}/festive.ts",
    f"{SAVER_SRC}/seasonal-paint.ts",
    f"{SAVER_SRC}/street-secrets.ts",
    f"{ART}/festive.json",
    "scripts/screensaver_pack/bake_world.mjs",
    "scripts/screensaver_pack/pack.py",
)
# the scene's sidewalk props road() stamps (manifest art, not journey.json's)
PROPS = ("sleigh.png", "sp-hotdog.png", "sp-hydrant.png", "sp-mailbox.png", "sp-newsstand.png")
URL_PREFIX = "/static/screensaver/roku/"
RELEASES = "https://github.com/Nezreka/SoulSync/releases/download"
ZIP_ASSET = "soulsync-roku-city.zip"
MANIFEST_ASSET = "soulsync-roku-city.json"
MANIFEST = "pack.json"
# the pack is ~268 MB; anything far past that isn't ours
MAX_BYTES = 400 * 1024 * 1024
# after a failed download, wait this long before a request tries again
RETRY_AFTER_S = 600
# leftovers of an interrupted install older than this are swept
STALE_AFTER_S = 3600
# city.json's layout; the apps check it (format in city.json)
PACK_FORMAT = 1


def _text(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def art_files(root: Path = ROOT) -> list[str]:
    """the art the pack is cut from: journey.json's list, the props, the scenes"""
    plan = json.loads((root / ART / "journey.json").read_text(encoding="utf-8"))
    names = sorted(set(plan["art"]) | set(PROPS))
    names = sorted(set(names) | {p.name for p in (root / ART).glob('fest-*.png')})
    return [f"{ART}/journey.json", f"{ART}/manifest.json"] + [f"{ART}/{n}" for n in names]


# the image's own copy of the pack scripts (Dockerfile). /app/scripts is the
# user scripts volume, and a volume made by an older image hides the scripts
# a newer one ships: every pack check failed with FileNotFoundError (#2890)
PACK_SCRIPTS = "scripts/screensaver_pack/"
IMAGE_PACK_SCRIPTS = "share/screensaver_pack/"


def _input(root: Path, rel: str) -> Path:
    """an input's file. the fingerprint still hashes ``rel``, so the version
    is the same wherever the file is read from"""
    path = root / rel
    if rel.startswith(PACK_SCRIPTS) and not path.exists():
        shipped = root / IMAGE_PACK_SCRIPTS / rel[len(PACK_SCRIPTS):]
        if shipped.exists():
            return shipped
    return path


def source_fingerprint(root: Path = ROOT) -> str:
    """the pack version: the first 16 hex of a sha256 over every input, in
    order, each as its path and its bytes (text with CRLF made LF, so a
    windows checkout and CI agree)"""
    h = hashlib.sha256()
    for rel in list(CODE_FILES) + art_files(root):
        data = _input(root, rel).read_bytes()
        if not rel.endswith(".png"):
            data = _text(data)
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()[:16]


def _inputs_stamp(root: Path) -> tuple:
    """every input's (path, mtime, size): cheap to take, and it moves when a
    file does"""
    out = []
    for rel in list(CODE_FILES) + art_files(root):
        st = _input(root, rel).stat()
        out.append((rel, st.st_mtime_ns, st.st_size))
    return tuple(out)


_version_lock = threading.Lock()
_fingerprints: dict[str, tuple[tuple, str]] = {}


def current_version(root: Path = ROOT) -> str:
    """this server's pack version. the art is ~85 MB, so it's hashed again only
    when an input's mtime or size moves, and parallel first requests wait for
    one hash instead of each taking their own"""
    key = str(root)
    with _version_lock:
        stamp = _inputs_stamp(root)
        have = _fingerprints.get(key)
        if have is None or have[0] != stamp:
            _fingerprints[key] = (stamp, source_fingerprint(root))
        return _fingerprints[key][1]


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


_manifest_lock = threading.Lock()
_manifests: dict[str, tuple[tuple, Optional[dict]]] = {}


def read_manifest(folder: Path) -> Optional[dict]:
    """a folder's pack.json, when it holds a pack (its index included). every
    request asks, so the parse is kept until pack.json's mtime or size moves"""
    path = folder / MANIFEST
    try:
        st = path.stat()
    except OSError:
        return None
    if not (folder / "city.json").is_file():
        return None
    stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
    key = str(path)
    with _manifest_lock:
        hit = _manifests.get(key)
        if hit is not None and hit[0] == stamp:
            return hit[1]
    try:
        man = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        man = None
    if not isinstance(man, dict) or not isinstance(man.get("files"), dict):
        man = None
    with _manifest_lock:
        _manifests[key] = (stamp, man)
    return man


# ── the download ──────────────────────────────────────────────────────────


class PackError(Exception):
    """why the pack couldn't be put in place, in plain words"""


def _http_get(url: str, to: Optional[Path] = None, *, timeout: int = 120) -> Optional[bytes]:
    """``url``'s bytes, or, given ``to``, streamed into that file (the zip is
    ~268 MB: it never sits in memory)"""
    import requests

    resp = requests.get(url, timeout=timeout, stream=True)
    if resp.status_code == 404:
        raise FileNotFoundError(url)
    resp.raise_for_status()
    size, chunks = 0, []
    fh = open(to, "wb") if to is not None else None
    try:
        for chunk in resp.iter_content(chunk_size=1 << 20):
            size += len(chunk)
            if size > MAX_BYTES:
                raise PackError("the download is larger than any Soul City pack")
            if fh is not None:
                fh.write(chunk)
            else:
                chunks.append(chunk)
    finally:
        if fh is not None:
            fh.close()
    return None if fh is not None else b"".join(chunks)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _sweep(parent: Path, dest: Path, *, now: Optional[float] = None) -> None:
    """an install that was cut off (a restart mid-download) leaves its staging
    folder, its zip or the pack it was replacing: drop the ones over an hour old"""
    now = time.time() if now is None else now
    stale = list(parent.glob(".roku-pack-*")) + [dest.with_name(dest.name + ".old")]
    for path in stale:
        try:
            if now - path.stat().st_mtime < STALE_AFTER_S:
                continue
        except OSError:
            continue
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


def _safe_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or ":" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def install(version: str, dest: Path, *, get: Callable[..., Optional[bytes]] = _http_get) -> dict:
    """download the pack built for ``version``, check every checksum, swap it
    into ``dest``. whatever was there stays until the new one is checked.
    ``get(url)`` returns a url's bytes; ``get(url, to)`` writes them to a file"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    _sweep(dest.parent, dest)
    zip_url, man_url = asset_urls(version)
    blob = dest.parent / f".roku-pack-{uuid.uuid4().hex}.zip"
    staging: Optional[Path] = None
    try:
        try:
            release = json.loads(get(man_url).decode("utf-8"))
            get(zip_url, blob)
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
        if _sha256_file(blob) != want_zip:
            raise PackError("The download didn't match its checksum, so it wasn't installed.")
        files = release.get("files") or {}
        staging = Path(tempfile.mkdtemp(prefix=".roku-pack-", dir=dest.parent))
        try:
            with zipfile.ZipFile(blob) as zf:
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
        man = read_manifest(staging)
        if man is None:
            raise PackError("The download had no pack index.")
        # pack.json has no checksum of its own: it must say what the checked
        # release says, or the route would see another version and fetch again
        if man.get("version") != version or man.get("files") != files:
            raise PackError("The pack's own manifest disagrees with its release, so it wasn't installed.")
        old = dest.with_name(dest.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        had = dest.exists()
        if had:
            dest.rename(old)
        try:
            staging.rename(dest)
        except OSError as exc:
            if had:
                old.rename(dest)  # put the pack that was there back
            raise PackError(f"Couldn't put the Soul City pack in place: {exc}") from None
        staging = None
        shutil.rmtree(old, ignore_errors=True)
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        blob.unlink(missing_ok=True)
    return {"version": version, "files": len(files)}


# ── what the route asks ───────────────────────────────────────────────────

_lock = threading.Lock()
_state: dict[str, Any] = {"status": "idle", "error": None, "failed_at": 0.0, "thread": None}


def _run(version: str, dest: Path, get: Callable[..., Optional[bytes]]) -> None:
    try:
        install(version, dest, get=get)
        logger.info("soul city pack %s installed in %s", version, dest)
        with _lock:
            _state.update(status="idle", error=None)
    except Exception as exc:  # noqa: BLE001 - kept as words for the route
        logger.warning("Soul City pack %s unavailable: %s Retry in %ss.", version, exc, RETRY_AFTER_S)
        with _lock:
            _state.update(status="failed", error=str(exc), failed_at=time.monotonic())


def start_download(version: str, dest: Path, *, get: Optional[Callable[..., Optional[bytes]]] = None) -> bool:
    """start the background download unless one runs, or one just failed.
    never waits for it"""
    with _lock:
        if _state["status"] == "downloading":
            return False
        if (
            _state["status"] == "failed"
            and _state.get("version") == version
            and time.monotonic() - _state["failed_at"] < RETRY_AFTER_S
        ):
            return False
        _state.update(status="downloading", version=version, error=None)
        t = threading.Thread(target=_run, args=(version, dest, get or _http_get), name="roku-city-pack", daemon=True)
        _state["thread"] = t
        t.start()
    return True


def music_mp3(folder: Path, rel: str, *, run: Optional[Callable[..., Any]] = None) -> Optional[Path]:
    """the pack's music as mp3, for a ``.mp3`` the pack doesn't carry: made once
    from its ``.wav`` with ffmpeg and kept under the data folder per pack
    version. rokus wouldn't play the pack's pcm wav at all (no sound with the
    saver's sound on, Dec 17); every roku plays mp3. None when there is no
    such wav, no ffmpeg, or the convert fails"""
    if not rel.endswith(".mp3") or ".." in rel.split("/"):
        return None
    wav = folder / (rel[:-4] + ".wav")
    if not wav.is_file():
        return None
    version = (read_manifest(folder) or {}).get("version") or "unversioned"
    out = data_dir() / "screensaver-roku-mp3" / str(version) / rel
    if out.is_file() and out.stat().st_size > 0:
        return out
    exe = shutil.which("ffmpeg")
    if not exe:
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    cmd = [exe, "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(wav),
           "-codec:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", str(tmp)]
    import subprocess
    try:
        (run or subprocess.run)(cmd, check=True, timeout=120,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not tmp.is_file() or tmp.stat().st_size == 0:
            return None
        os.replace(tmp, out)
        return out
    except Exception:   # noqa: BLE001 - no mp3 means the app tries the wav
        logger.warning("soul city music: couldn't make %s from %s", rel, wav, exc_info=True)
        try:
            tmp.unlink()
        except OSError:
            pass
        return None


def locate(rel: str, *, version: Optional[str] = None, root: Path = ROOT, get: Optional[Callable[..., Optional[bytes]]] = None) -> tuple[Optional[Path], dict]:
    """(the folder to serve ``rel`` from, the pack's status). the pack of this
    server's version wins, bundled or downloaded. without one, the download
    starts in the background and a pack of another version, if there is
    one, is served meanwhile"""
    bundled = bundled_dir(root)
    in_bundle = read_manifest(bundled)
    want = version or current_version(root)
    if in_bundle is not None and in_bundle.get("version") == want:
        return bundled, {"status": "ready", "source": "bundled"}
    dest = downloaded_dir()
    have = read_manifest(dest)
    if have is not None and have.get("version") == want:
        return dest, {"status": "ready", "source": "downloaded"}
    start_download(want, dest, get=get)
    if have is not None:
        return dest, {"status": "updating", "source": "downloaded"}
    if in_bundle is not None:
        return bundled, {"status": "updating", "source": "bundled"}
    with _lock:
        status, error = _state["status"], _state["error"]
    return None, {"status": "failed" if status == "failed" else "downloading", "error": error}


def refresh_until_ready(*, pause: Callable[[float], None] = time.sleep) -> None:
    """Warm the exact source version off the startup path, even without a TV polling.

    CI may still be baking this commit. Keep the previous pack available and
    re-evaluate the source on each retry rather than pinning a failed version.
    """
    while True:
        try:
            want = current_version()
            folder, state = locate(MANIFEST, version=want)
            if state["status"] == "ready":
                logger.info("Soul City pack %s ready (%s)", want, state["source"])
                return
            previous = (read_manifest(folder) or {}).get("version") if folder else None
            logger.info("Soul City pack requested=%s serving=%s", want, previous or "none")
            with _lock:
                worker = _state["thread"]
            if worker is not None:
                worker.join()
            with _lock:
                if _state["status"] != "failed" or _state.get("version") != want:
                    continue
        except Exception:
            logger.exception("Soul City pack check failed; retrying in %ss", RETRY_AFTER_S)
        pause(RETRY_AFTER_S)


def _reset_for_tests() -> None:
    with _lock:
        t = _state.get("thread")
    if t is not None:
        t.join(timeout=10)
    with _lock:
        _state.update(status="idle", error=None, failed_at=0.0, thread=None, version=None)
    with _manifest_lock:
        _manifests.clear()
    with _version_lock:
        _fingerprints.clear()


__all__ = [
    "PACK_FORMAT",
    "PackError",
    "URL_PREFIX",
    "asset_urls",
    "install",
    "locate",
    "read_manifest",
    "refresh_until_ready",
    "release_tag",
    "source_fingerprint",
    "start_download",
]
