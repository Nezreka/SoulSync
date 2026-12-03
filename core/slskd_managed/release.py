"""getting slskd: the official release from github, checked, unpacked.

what is checked, plainly:
  - the release list comes from api.github.com over https, for the
    slskd/slskd repository only, and only the asset named for this os and
    cpu (slskd-<version>-<os>-<cpu>.zip) is taken;
  - its address has to be a github.com/slskd/slskd/releases/download/ one;
  - github publishes a sha256 for every release asset (the `digest` field).
    the zip is hashed while it downloads and has to match that sha256 and
    the size github gives, or it is thrown away. no digest, no install.
  - slskd publishes no signature and no build attestation, so that sha256
    proves the bytes are the ones github holds for that release, not who
    built them.
  - the sha256 of the zip and of the slskd program inside it are written to
    install.json. the program is hashed again before every start, so a file
    changed on disk afterwards is caught.

the zip is unpacked into its own folder first (no absolute paths, no .., no
links, a size cap), then renamed into place.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import zipfile
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("slskd_managed.release")

REPO = "slskd/slskd"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
# the zips are ~55 MB; anything far past that is not slskd
MAX_ZIP_BYTES = 250 * 1024 * 1024
MAX_UNPACKED_BYTES = 800 * 1024 * 1024
_TIMEOUT = (10, 60)
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")


class ReleaseError(Exception):
    """getting slskd failed; the message is said to the person as it is."""


class VerifyError(ReleaseError):
    """the download didn't match what github says it is."""


class Unsupported(ReleaseError):
    """no slskd build for this os or cpu."""


def _is_musl() -> bool:
    try:
        libc, _ver = platform.libc_ver()
        if libc == "glibc":
            return False
    except Exception:  # noqa: BLE001
        logger.debug("ignored", exc_info=True)
    return any(os.path.exists(p) for p in ("/lib/ld-musl-x86_64.so.1", "/lib/ld-musl-aarch64.so.1",
                                               "/lib/ld-musl-armhf.so.1"))


def asset_suffix(system: Optional[str] = None, machine: Optional[str] = None,
                 musl: Optional[bool] = None) -> str:
    """the os-cpu part of slskd's zip names: win-x64, linux-arm64, osx-arm64..."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    if machine in ("amd64", "x86_64", "x64"):
        cpu = "x64"
    elif machine in ("arm64", "aarch64", "armv8", "armv8l"):
        cpu = "arm64"
    elif machine.startswith("armv7") or machine in ("arm", "armhf", "armv6l"):
        cpu = "arm"
    else:
        raise Unsupported(f"slskd has no build for this cpu ({machine or 'unknown'})")
    if system == "windows":
        if cpu == "arm":
            raise Unsupported("slskd has no build for 32-bit arm windows")
        return f"win-{cpu}"
    if system == "darwin":
        if cpu == "arm":
            raise Unsupported("slskd has no build for this mac")
        return f"osx-{cpu}"
    if system == "linux":
        if musl is None:
            musl = _is_musl()
        return f"linux-musl-{cpu}" if musl else f"linux-{cpu}"
    raise Unsupported(f"slskd has no build for {system or 'this system'}")


def exe_name(system: Optional[str] = None) -> str:
    return "slskd.exe" if (system or platform.system()).lower() == "windows" else "slskd"


def version_key(version: str):
    try:
        return tuple(int(p) for p in version.split("."))
    except (ValueError, AttributeError):
        return (0,)


def latest_release(session, suffix: str) -> Dict[str, Any]:
    """the newest stable release and this machine's asset in it:
    {version, asset, url, size, sha256, notes_url}"""
    try:
        resp = session.get(LATEST_URL, timeout=_TIMEOUT,
                           headers={"Accept": "application/vnd.github+json",
                                    "User-Agent": "SoulSync"})
    except Exception as exc:  # noqa: BLE001
        raise ReleaseError(f"couldn't reach github: {exc.__class__.__name__}") from exc
    if resp.status_code != 200:
        raise ReleaseError(f"github answered {resp.status_code} for the slskd releases")
    try:
        data = resp.json()
    except ValueError as exc:
        raise ReleaseError("github sent something that isn't a release list") from exc
    return pick_asset(data, suffix)


def pick_asset(data: Dict[str, Any], suffix: str) -> Dict[str, Any]:
    tag = str(data.get("tag_name") or "").lstrip("v")
    if not _VERSION.match(tag):
        raise ReleaseError(f"the newest slskd release has an odd version ({tag or 'none'})")
    if data.get("prerelease") or data.get("draft"):
        raise ReleaseError("the newest slskd release is a test build")
    want = f"slskd-{tag}-{suffix}.zip"
    for asset in data.get("assets") or []:
        if asset.get("name") != want:
            continue
        url = str(asset.get("browser_download_url") or "")
        if not url.startswith(DOWNLOAD_PREFIX + f"{tag}/"):
            raise VerifyError(f"{want} isn't served from slskd's own releases")
        digest = str(asset.get("digest") or "")
        if not digest.startswith("sha256:") or not re.fullmatch(r"[0-9a-f]{64}", digest[7:]):
            raise VerifyError(f"github gives no sha256 for {want}, so it can't be checked")
        size = int(asset.get("size") or 0)
        if size <= 0 or size > MAX_ZIP_BYTES:
            raise VerifyError(f"{want} has an odd size ({size} bytes)")
        return {"version": tag, "asset": want, "url": url, "size": size,
                "sha256": digest[7:], "notes_url": data.get("html_url") or ""}
    raise Unsupported(f"slskd {tag} has no {suffix} build")


def download(session, release: Dict[str, Any], dest: str,
             progress: Optional[Callable[[int, int], None]] = None) -> str:
    """download the zip to dest, hashing as it comes. returns the sha256;
    raises VerifyError (and leaves nothing behind) when it doesn't match."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    digest = hashlib.sha256()
    got = 0
    total = int(release["size"])
    try:
        with session.get(release["url"], stream=True, timeout=_TIMEOUT,
                         headers={"User-Agent": "SoulSync"}) as resp:
            if resp.status_code != 200:
                raise ReleaseError(f"github answered {resp.status_code} for {release['asset']}")
            # redirects go to github's own download host; the hash is what
            # proves the bytes either way
            with open(part, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if not chunk:
                        continue
                    got += len(chunk)
                    if got > MAX_ZIP_BYTES or got > total:
                        raise VerifyError(f"{release['asset']} is bigger than github says")
                    digest.update(chunk)
                    fh.write(chunk)
                    if progress:
                        progress(got, total)
        if got != total:
            raise VerifyError(f"{release['asset']} came in short ({got} of {total} bytes)")
        actual = digest.hexdigest()
        if actual != release["sha256"]:
            raise VerifyError(f"{release['asset']} doesn't match github's sha256, not installed")
        os.replace(part, dest)
        return actual
    except ReleaseError:
        _rm(part)
        raise
    except Exception as exc:  # noqa: BLE001
        _rm(part)
        raise ReleaseError(f"downloading {release['asset']} failed: {exc.__class__.__name__}") from exc


def _rm(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_member(name: str) -> bool:
    norm = name.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return False
    return ".." not in norm.split("/")


def unpack(zip_path: str, dest_dir: str, system: Optional[str] = None) -> str:
    """unpack into dest_dir (which must not exist yet). returns the program's
    path. a bad zip leaves nothing behind."""
    if os.path.exists(dest_dir):
        raise ReleaseError(f"{os.path.basename(dest_dir)} is already unpacked")
    work = dest_dir + ".partial"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            total = 0
            for info in zf.infolist():
                if not _safe_member(info.filename):
                    raise VerifyError(f"the zip has an unsafe path in it ({info.filename})")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise VerifyError(f"the zip has a link in it ({info.filename})")
                total += info.file_size
                if total > MAX_UNPACKED_BYTES:
                    raise VerifyError("the zip unpacks far bigger than slskd is")
            zf.extractall(work)
        exe = os.path.join(work, exe_name(system))
        if not os.path.isfile(exe):
            raise VerifyError(f"the zip has no {exe_name(system)} in it")
        if exe_name(system) == "slskd":
            os.chmod(exe, 0o755)
        os.replace(work, dest_dir)
    except zipfile.BadZipFile as exc:
        shutil.rmtree(work, ignore_errors=True)
        raise VerifyError("the download isn't a working zip") from exc
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return os.path.join(dest_dir, exe_name(system))


def write_install_record(folder: str, record: Dict[str, Any]) -> None:
    with open(os.path.join(folder, "install.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2)


def read_install_record(folder: str) -> Optional[Dict[str, Any]]:
    try:
        with open(os.path.join(folder, "install.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def install(session, release: Dict[str, Any], versions_dir: str, *,
            system: Optional[str] = None,
            progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
    """download, check and unpack one release into versions_dir/<version>.
    returns its install record."""
    version = release["version"]
    folder = os.path.join(versions_dir, version)
    existing = read_install_record(folder)
    if existing and os.path.isfile(program_path(folder, existing)):
        return existing
    shutil.rmtree(folder, ignore_errors=True)
    zip_path = os.path.join(versions_dir, release["asset"])
    zip_sha = download(session, release, zip_path, progress)
    try:
        exe = unpack(zip_path, folder, system)
    finally:
        _rm(zip_path)
    record = {
        "version": version,
        "asset": release["asset"],
        "url": release["url"],
        "zip_sha256": zip_sha,
        "program": os.path.basename(exe),
        "exe_sha256": file_sha256(exe),
        "verified": "sha256 of the zip matched the sha256 github publishes for this release asset",
    }
    write_install_record(folder, record)
    logger.info("slskd %s installed (%s, sha256 %s)", version, release["asset"], zip_sha)
    return record


def program_path(folder: str, record: Dict[str, Any]) -> str:
    name = os.path.basename(str(record.get("program") or exe_name()))
    return os.path.join(folder, name)


def check_installed(folder: str, record: Dict[str, Any]) -> str:
    """the program is still the one that was installed. returns its path;
    raises VerifyError."""
    exe = program_path(folder, record)
    if not os.path.isfile(exe):
        raise VerifyError(f"slskd {record.get('version')} is missing its program file")
    if file_sha256(exe) != record.get("exe_sha256"):
        raise VerifyError(f"slskd {record.get('version')} was changed on disk since it was installed")
    return exe
