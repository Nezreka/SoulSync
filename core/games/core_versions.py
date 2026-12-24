"""several versions of one emulator core, side by side.

a core is rebuilt almost daily, and a new build now and then breaks a game
the one before played fine (LRPS2, December 2026: Freekstyle all black). so
a version, once installed, is never overwritten:

  * each lives in ``cores_folder/versions/<hash>/`` under its own file name,
    with a row in ``game_core_versions``;
  * one is the emulator's default (the ``game_cores`` row, as always);
  * a game can be held to another one (``game_overrides.core_version_hash``).

they come from the libretro buildbot (today's build, or a RetroArch release's)
or from a file the admin has. nothing downloads by itself.
"""

from __future__ import annotations

import hashlib
import io
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from utils.logging_config import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from core.games.cores import CoreSpec, GamesCoreManager

logger = get_logger("games_core_versions")

STABLE_BASE = "https://buildbot.libretro.com/stable"
LIBRARY_SUFFIXES = (".so", ".dll", ".dylib")
MAX_UPLOAD = 600 * 1024 * 1024
RELEASES_SHOWN = 8
_RELEASE = re.compile(r"^\d+\.\d+(\.\d+)?$")

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


class CoreInUse(ValueError):
    """a version that games are held to, or that's being played right now"""


# ── the store ────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rows(manager: GamesCoreManager, core_id: str) -> list[dict[str, Any]]:
    """the installed versions, newest first. the core installed before there
    were versions joins them here, where it is"""
    with manager.db.connect() as conn:
        current = conn.execute("SELECT * FROM game_cores WHERE core_id = ?", (core_id,)).fetchone()
        if current and current["version_hash"] and current["installed_path"]:
            conn.execute(
                "INSERT OR IGNORE INTO game_core_versions (core_id, version_hash, source, label, installed_path, "
                "installed_at) VALUES (?, ?, 'latest', ?, ?, ?)",
                (core_id, current["version_hash"], f"Daily build, installed {str(current['installed_at'] or '')[:10]}",
                 current["installed_path"], current["installed_at"] or _now()))
            conn.commit()
        found = [dict(r) for r in conn.execute(
            "SELECT * FROM game_core_versions WHERE core_id = ? ORDER BY installed_at DESC, id DESC", (core_id,))]
    return [r for r in found if Path(r["installed_path"]).is_file()]


def one(manager: GamesCoreManager, version_hash: str, core_id: str | None = None) -> dict[str, Any] | None:
    with manager.db.connect() as conn:
        r = conn.execute("SELECT * FROM game_core_versions WHERE version_hash = ?", (str(version_hash),)).fetchone()
    if r is None or (core_id and r["core_id"] != core_id) or not Path(r["installed_path"]).is_file():
        return None
    return dict(r)


def view(manager: GamesCoreManager, core_id: str) -> list[dict[str, Any]]:
    """as Settings shows them: which is the default, and the games held to each"""
    with manager.db.connect() as conn:
        current = conn.execute("SELECT version_hash FROM game_cores WHERE core_id = ?", (core_id,)).fetchone()
        held: dict[str, list[dict[str, Any]]] = {}
        for r in conn.execute("SELECT o.core_version_hash, g.id, g.name FROM game_overrides o "
                              "JOIN games g ON g.id = o.game_id WHERE o.core_version_hash IS NOT NULL ORDER BY g.name"):
            held.setdefault(r[0], []).append({"id": r[1], "name": r[2]})
    return [{"hash": r["version_hash"], "label": r["label"], "source": r["source"], "installed_at": r["installed_at"],
             "size_bytes": Path(r["installed_path"]).stat().st_size,
             "is_default": bool(current and current["version_hash"] == r["version_hash"]),
             "games": held.get(r["version_hash"], [])} for r in rows(manager, core_id)]


def checked_library(library: bytes) -> bytes:
    """a library this server can load, by how it starts: an admin's own file,
    or one out of a release, may be for another kind of computer"""
    from core.games.cores import host_platform_key
    kinds = {".dll": b"MZ", ".so": b"\x7fELF", ".dylib": b"\xcf\xfa\xed\xfe"}
    if not library.startswith(tuple(kinds.values()) + (b"\xca\xfe\xba\xbe",)):
        raise ValueError("That isn't an emulator core. Send the core's .dll or .so, or a .zip with it.")
    expected = kinds.get(host_platform_key()[2])
    if expected and not library.startswith(expected) and host_platform_key()[2] != ".dylib":
        raise ValueError("That core was made for another kind of computer than this server.")
    return library


def add(manager: GamesCoreManager, spec: CoreSpec, library: bytes, *, source: str, label: str,
        make_default: bool) -> dict[str, Any]:
    """file one version. the same build twice is one version"""
    from core.games.cores import host_platform_key
    rows(manager, spec.core_id)     # what was there before versions keeps its place
    digest = hashlib.sha256(library).hexdigest()
    folder = (manager.cores_dir.resolve() / "versions" / digest[:16])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{spec.libretro_stem}{host_platform_key()[2]}"
    known = one(manager, digest, spec.core_id)
    if known is None:
        from core.games.core_options import read_ahead
        tmp = path.with_suffix(".part")
        tmp.write_bytes(library)
        tmp.replace(path)
        with manager.db.connect() as conn:
            conn.execute("DELETE FROM game_core_versions WHERE version_hash = ?", (digest,))
            conn.execute("INSERT INTO game_core_versions (core_id, version_hash, source, label, installed_path, "
                         "installed_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (spec.core_id, digest, source, label[:80], str(path), _now()))
            conn.commit()
        logger.info("core %s: version %s installed (%s)", spec.core_id, digest[:12], label)
        read_ahead(path)
    if make_default or manager.get_installed_core(spec.core_id) is None:
        set_default(manager, spec, digest)
    return one(manager, digest, spec.core_id) or {}


def set_default(manager: GamesCoreManager, spec: CoreSpec, version_hash: str) -> None:
    row = one(manager, version_hash, spec.core_id)
    if row is None:
        raise ValueError("That version isn't installed.")
    with manager.db.connect() as conn:
        conn.execute(
            "INSERT INTO game_cores (core_id, system_code, installed_path, version_hash, update_available, "
            "serialization_verified, installed_at, updated_at) VALUES (?, ?, ?, ?, 0, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(core_id) DO UPDATE SET installed_path = excluded.installed_path, "
            "version_hash = excluded.version_hash, update_available = 0, "
            "serialization_verified = excluded.serialization_verified, installed_at = excluded.installed_at, "
            "updated_at = CURRENT_TIMESTAMP",
            (spec.core_id, spec.system_codes[0], row["installed_path"], version_hash,
             1 if spec.supports_run_ahead else 0, row["installed_at"]))
        conn.commit()


def _playing(manager: GamesCoreManager, version_hash: str) -> bool:
    with manager.db.connect() as conn:
        return conn.execute("SELECT 1 FROM game_sessions WHERE core_version_hash = ? AND state IN "
                            "('playing', 'paused') LIMIT 1", (version_hash,)).fetchone() is not None


def _delete_files(row: dict[str, Any]) -> None:
    path = Path(row["installed_path"])
    path.unlink(missing_ok=True)
    path.with_name(path.stem + ".options.json").unlink(missing_ok=True)
    if path.parent.parent.name == "versions":
        shutil.rmtree(path.parent, ignore_errors=True)


def remove(manager: GamesCoreManager, spec: CoreSpec, version_hash: str) -> None:
    """one version. not while a game is held to it or being played on it; the
    default's place goes to the newest one left"""
    mine = next((v for v in view(manager, spec.core_id) if v["hash"] == version_hash), None)
    row = one(manager, version_hash, spec.core_id)
    if mine is None or row is None:
        raise ValueError("That version isn't installed.")
    if mine["games"]:
        names = ", ".join(g["name"] for g in mine["games"][:3])
        raise CoreInUse(f"{names}{' and more' if len(mine['games']) > 3 else ''} runs on this version. "
                        "Pick another one for it first.")
    if _playing(manager, version_hash):
        raise CoreInUse("Someone is playing on this version right now.")
    _delete_files(row)
    with manager.db.connect() as conn:
        conn.execute("DELETE FROM game_core_versions WHERE version_hash = ?", (version_hash,))
        if mine["is_default"]:
            conn.execute("DELETE FROM game_cores WHERE core_id = ?", (spec.core_id,))
        conn.commit()
    if mine["is_default"]:
        left = rows(manager, spec.core_id)
        if left:
            set_default(manager, spec, left[0]["version_hash"])


def remove_all(manager: GamesCoreManager, core_id: str) -> None:
    """every version. not under somebody's running game: on Linux the file
    went, and its next start or save state had no core to go with"""
    if any(_playing(manager, row["version_hash"]) for row in rows(manager, core_id)):
        raise CoreInUse("Someone is playing on this emulator right now.")
    for row in rows(manager, core_id):
        _delete_files(row)
    with manager.db.connect() as conn:
        conn.execute("UPDATE game_overrides SET core_version_hash = NULL WHERE core_version_hash IN "
                     "(SELECT version_hash FROM game_core_versions WHERE core_id = ?)", (core_id,))
        conn.execute("DELETE FROM game_core_versions WHERE core_id = ?", (core_id,))
        conn.commit()


# ── where they come from ─────────────────────────────────────────────────

def library_in(payload: bytes, spec: CoreSpec) -> bytes:
    """the core inside a download or an admin's file: the library, or a zip of it"""
    if not zipfile.is_zipfile(io.BytesIO(payload)):
        return payload
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        members = [i for i in zf.infolist() if not i.is_dir() and i.filename.lower().endswith(LIBRARY_SUFFIXES)]
        if not members:
            raise ValueError(f"downloaded archive for {spec.core_id} contains no dynamic core library")
        named = [i for i in members if Path(i.filename).stem == spec.libretro_stem]
        pick = (named or members)[0]
        if pick.file_size > MAX_UPLOAD:
            raise ValueError("That core is too big.")
        return zf.read(pick)


def built_on(headers: Any) -> str:
    """"Daily build, 2026-12-21" by the file's own date"""
    try:
        return f"Daily build, {parsedate_to_datetime(headers.get('Last-Modified')).date().isoformat()}"
    except Exception:  # noqa: BLE001 - no date, or a stand-in without headers
        return f"Daily build, {_now()[:10]}"


def releases(http: Any) -> list[str]:
    """the RetroArch releases whose cores can be had, newest first"""
    resp = http.get(f"{STABLE_BASE}/", timeout=20)
    resp.raise_for_status()
    found = {m for m in re.findall(r"/stable/(\d+\.\d+(?:\.\d+)?)/", resp.text)}
    return sorted(found, key=lambda v: tuple(int(p) for p in v.split(".")), reverse=True)[:RELEASES_SHOWN]


def from_release(manager: GamesCoreManager, spec: CoreSpec, release: str, progress: Any = None) -> bytes:
    """one core out of a release's set. libretro only has the whole set, a
    couple of hundred MB: it is downloaded to a scratch folder, and gone after"""
    from core.games.cores import host_platform_key
    from core.games.hashing import find_7z_extractor
    if not _RELEASE.match(str(release or "")):
        raise ValueError("Pick a release from the list.")
    tool = find_7z_extractor()
    if tool is None:
        raise ValueError("This server has nothing that opens .7z files (install 7-Zip or bsdtar).")
    os_seg, arch, ext = host_platform_key()
    url = f"{STABLE_BASE}/{release}/{os_seg}/{arch}/RetroArch_cores.7z"
    base = manager.cores_dir.resolve()
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base, prefix=".release-") as scratch:
        packed = Path(scratch) / "cores.7z"
        with manager._http.get(url, timeout=60, stream=True) as resp:
            if resp.status_code == 404:
                raise ValueError(f"RetroArch {release} has no cores for this kind of server.")
            resp.raise_for_status()
            total, done = int(resp.headers.get("Content-Length") or 0), 0
            with packed.open("wb") as fh:
                for chunk in resp.iter_content(1024 * 1024):
                    fh.write(chunk)
                    done += len(chunk)
                    if progress and total:
                        progress(done / total)
        kind, binary = tool
        name = f"{spec.libretro_stem}{ext}"
        cmd = ([binary, "e", "-y", f"-o{scratch}", str(packed), "-r", name] if kind == "7z"
               else [binary, "-xf", str(packed), "-C", scratch, f"*{name}"])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=600)
        hit = next(Path(scratch).rglob(name), None)
        if hit is None:
            logger.warning("core %s not taken out of release %s: %s", spec.core_id, release, (proc.stderr or "")[-200:])
            raise ValueError(f"RetroArch {release} doesn't include {spec.display_name}.")
        return hit.read_bytes()


# ── a release takes a while: it runs on a thread, the page asks after it ──

def job(core_id: str) -> dict[str, Any] | None:
    with _jobs_lock:
        found = _jobs.get(core_id)
        return dict(found) if found else None


def start_release(manager: GamesCoreManager, spec: CoreSpec, release: str) -> dict[str, Any]:
    with _jobs_lock:
        running = _jobs.get(spec.core_id)
        if running and running["state"] == "running":
            return dict(running)
        state = _jobs[spec.core_id] = {"state": "running", "release": release, "progress": 0.0, "error": None}

    def note(fraction: float) -> None:
        state["progress"] = round(min(1.0, fraction), 3)

    def work() -> None:
        try:
            library = from_release(manager, spec, release, note)
            add(manager, spec, checked_library(library), source="stable", label=f"RetroArch {release}", make_default=False)
            state["state"] = "done"
        except ValueError as exc:
            state.update(state="failed", error=str(exc))
        except Exception:  # noqa: BLE001 - said on the page, detailed in the log
            logger.exception("core %s: release %s failed", spec.core_id, release)
            state.update(state="failed", error="The download didn't finish. Try again.")
    threading.Thread(target=work, daemon=True, name="CoreRelease").start()
    return dict(state)


__all__ = ["CoreInUse", "MAX_UPLOAD", "checked_library", "rows", "one", "view", "add", "set_default", "remove", "remove_all", "library_in",
           "built_on", "releases", "from_release", "job", "start_release"]
