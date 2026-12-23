"""Games library maintenance tools (§4).

Implements the manager Tools surface from docs/design-games.md §4:
- **Library Audit**: per-system missing-from-set report + hash-drift check
  against filed copies on disk.
- **1G1R Collapser**: collapses regional clones of the same title into One Game,
  One ROM following the user's region preference order (and highest revision).
- **Deduper**: finds duplicate owned/regional copies of the same base title.
- **CHD Converter**: wraps ``chdman createcd`` / ``createdvd`` when available on
  PATH (graceful plain message when missing; never bundles binaries).
- **Migration Importer**: reads EmulationStation ``gamelist.xml`` and LaunchBox
  platform XML libraries, then routes every referenced ROM through the exact
  DAT hash-verification importer (never trusting third-party XML blindly!).
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
import zipfile
import zlib
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

from core.games.hashing import find_7z_extractor, find_chdman, hash_stream
from core.games.importer import import_folder
from core.games.organization import clean_game_title
from core.games.settings import GamesSettings
from core.games.systems import UPGRADEABLE_DISC_EXTS, is_disc_system
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_tools")

# what a file that's there and can't be read raises (a bad disk, a broken zip)
_UNREADABLE = (OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error)

_REV_NUM_RE = re.compile(r"Rev\s*(\d+|[A-Z])", re.IGNORECASE)


def _revision_score(revision: str | None) -> int:
    if not revision:
        return 0
    m = _REV_NUM_RE.search(revision)
    if not m:
        return 1
    tok = m.group(1)
    if tok.isdigit():
        return int(tok) + 1
    return ord(tok.upper()) - ord("A") + 2


def _region_rank(region: str | None, preference_order: list[str]) -> int:
    if not region:
        return len(preference_order) + 1
    low = region.lower()
    for idx, pref in enumerate(preference_order):
        if pref.lower() in low:
            return idx
    return len(preference_order)


def _hash_on_disk(path: Path, filed: dict[str, Any]):
    """the hashes of the rom itself: one indexed inside a zip is that member (the
    zip's own hash is never the rom's, and every one of them read as damaged).
    None for a 7z's, which would be unpacked whole for each"""
    member = filed.get("archive_member")
    if not member:
        with path.open("rb") as fh:
            return hash_stream(fh)
    if not zipfile.is_zipfile(path):
        return None
    with zipfile.ZipFile(path) as archive, archive.open(member) as fh:
        return hash_stream(fh)


def audit_library(
    db: GamesDatabase, *, system: str | None = None, verify_hashes: bool = False,
    progress: Callable[[int, int], None] | None = None, should_stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Per-system missing-from-set audit and optional on-disk hash-drift check
    (which reads every file: ``progress(done, total)`` in games, and
    ``should_stop()`` ends it early)."""
    systems = db.list_systems()
    if system:
        systems = [s for s in systems if s["code"] == system]

    report_systems: list[dict[str, Any]] = []
    hash_drift: list[dict[str, Any]] = []
    missing_on_disk: list[dict[str, Any]] = []
    unreadable: list[dict[str, Any]] = []

    catalogs = [(s, db.list_games(s["id"])) for s in systems]
    total = sum(1 for _, games in catalogs for g in games if g["roms_owned"] > 0) if verify_hashes else 0
    done = 0
    stopped = False
    for sys_row, games in catalogs:
        owned = [g for g in games if g["owned"]]
        partial = [g for g in games if not g["owned"] and g["roms_owned"] > 0]
        missing = [g for g in games if g["roms_owned"] == 0]

        if verify_hashes:
            for g in (*owned, *partial):
                if stopped or (should_stop is not None and should_stop()):
                    stopped = True
                    break
                if progress is not None:
                    progress(done, total)
                done += 1
                for filed in db.owned_files_for_game(g["id"]):
                    p = Path(filed["path"])
                    if not p.is_file():
                        missing_on_disk.append({
                            "game_id": g["id"],
                            "game_name": g["name"],
                            "system": sys_row["code"],
                            "rom_name": filed["rom_name"],
                        })
                        continue
                    if filed.get("sha1"):
                        try:
                            actual = _hash_on_disk(p, filed)
                        except (*_UNREADABLE, KeyError) as exc:
                            logger.warning("library check: %s can't be read: %s", p, exc)
                            unreadable.append({"game_id": g["id"], "game_name": g["name"],
                                               "system": sys_row["code"], "rom_name": filed["rom_name"],
                                               "error": str(exc)})
                            continue
                        if actual is None:
                            continue
                        if actual.sha1.lower() != str(filed["sha1"]).lower():
                            hash_drift.append({
                                "game_id": g["id"],
                                "game_name": g["name"],
                                "system": sys_row["code"],
                                "rom_name": filed["rom_name"],
                                "expected_sha1": filed["sha1"],
                                "actual_sha1": actual.sha1,
                            })

        report_systems.append({
            "code": sys_row["code"],
            "name": sys_row["name"],
            "total_games": len(games),
            "owned_games": len(owned),
            "partial_games": len(partial),
            "missing_games": len(missing),
            "missing_titles": [
                {"id": g["id"], "name": g["name"], "region": g["region"]}
                for g in missing[:100]
            ],
        })

    if progress is not None and verify_hashes:
        progress(done, total)
    return {
        "systems": report_systems,
        "hash_drift": hash_drift,
        "missing_on_disk": missing_on_disk,
        "unreadable": unreadable,
        "healthy": not hash_drift and not missing_on_disk and not unreadable,
    }


def compute_1g1r(
    db: GamesDatabase,
    system: str,
    *,
    region_preferences: list[str] | None = None,
    owned_only: bool = False,
) -> dict[str, Any]:
    """Collapse regional clones into One Game, One ROM by region preference & revision."""
    sys_id = db.system_id_for_code(system)
    if sys_id is None:
        raise ValueError(f"unknown system: {system!r}")
    prefs = list(region_preferences or ["USA", "World", "Europe", "Japan"])
    games = db.list_games(sys_id)
    if owned_only:
        games = [g for g in games if g["owned"]]

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for g in games:
        key = clean_game_title(g["name"]).lower()
        groups[key].append(g)

    kept: list[dict[str, Any]] = []
    collapsed: list[dict[str, Any]] = []

    for _title_key, variants in sorted(groups.items()):
        variants.sort(
            key=lambda g: (
                _region_rank(g.get("region"), prefs),
                -_revision_score(g.get("revision")),
                0 if g.get("owned") else 1,
                g["name"],
            )
        )
        winner = variants[0]
        kept.append({
            "id": winner["id"],
            "name": winner["name"],
            "region": winner["region"],
            "revision": winner["revision"],
            "owned": winner["owned"],
        })
        for loser in variants[1:]:
            collapsed.append({
                "id": loser["id"],
                "name": loser["name"],
                "region": loser["region"],
                "revision": loser["revision"],
                "owned": loser["owned"],
                "superseded_by": winner["name"],
            })

    return {
        "system": system,
        "region_preferences": prefs,
        "total_input": len(games),
        "kept_count": len(kept),
        "collapsed_count": len(collapsed),
        "kept": kept,
        "collapsed": collapsed,
    }


def find_duplicates(
    db: GamesDatabase, *, system: str | None = None, region_preferences: list[str] | None = None
) -> dict[str, Any]:
    """Identify duplicate owned variants (multiple regions/revisions of the same title)."""
    systems = db.list_systems()
    if system:
        systems = [s for s in systems if s["code"] == system]
    prefs = list(region_preferences or ["USA", "World", "Europe", "Japan"])
    groups: list[dict[str, Any]] = []
    for sys_row in systems:
        res = compute_1g1r(db, sys_row["code"], region_preferences=prefs, owned_only=True)
        by_winner: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in res["collapsed"]:
            by_winner[item["superseded_by"]].append(item)
        for winner_name, dupes in by_winner.items():
            groups.append({
                "system": sys_row["code"],
                "recommended_keep": winner_name,
                "duplicates": dupes,
            })
    return {"groups": groups, "duplicate_count": sum(len(g["duplicates"]) for g in groups)}


def convert_game_to_chd(
    db: GamesDatabase,
    game_id: int,
    *,
    chdman_bin: str | None = None,
    runner=subprocess.run,
) -> dict[str, Any]:
    """Convert an owned ISO/CUE/GDI disc game to compressed CHD via user's ``chdman``."""
    game = db.get_game(game_id)
    if game is None:
        raise ValueError(f"game {game_id} not found")
    if not is_disc_system(game["system"]):
        raise ValueError(f"system {game['system']!r} is not a disc system")
    binary = find_chdman(chdman_bin)
    if not binary:
        return {
            "ok": False,
            "error": (
                "chdman is not installed on this server "
                "(install it in Settings -> Library -> Emulation & BIOS or install mame-tools)"
            ),
        }

    owned = db.owned_files_for_game(game_id)
    convertible = [
        row for row in owned if Path(row["path"]).suffix.lower() in UPGRADEABLE_DISC_EXTS
        and not row.get("external")  # a read-only collection is never converted (#2738)
    ]
    if not convertible:
        return {"ok": True, "converted": 0, "message": "Already in CHD/RVZ or no convertible disc files"}

    converted = 0
    errors: list[str] = []
    for row in convertible:
        src = Path(row["path"])
        if not src.is_file():
            errors.append(f"source missing: {src.name}")
            continue
        dest = src.with_suffix(".chd")
        subcmd = "createdvd" if game["system"] == "ps2" and src.suffix.lower() == ".iso" else "createcd"
        proc = runner(
            [binary, subcmd, "-i", str(src), "-o", str(dest)],
            capture_output=True,
            text=True,
            check=False,
        )
        if getattr(proc, "returncode", 1) != 0 or not dest.is_file():
            errors.append(f"chdman failed on {src.name}: {getattr(proc, 'stderr', '')[:200]}")
            dest.unlink(missing_ok=True)
            continue
        with dest.open("rb") as fh:
            h = hash_stream(fh)
        db.record_owned_file(row["rom_id"], str(dest), size=h.size, sha1=h.sha1)
        src.unlink(missing_ok=True)
        converted += 1

    return {"ok": not errors, "converted": converted, "errors": errors}


_MAME_LATEST_RELEASE_URL = "https://api.github.com/repos/mamedev/mame/releases/latest"
_CHDMAN_VER_RE = re.compile(r"manager\s+([0-9]+(?:\.[0-9]+)+)", re.IGNORECASE)
_SEVENZ_SIG = b"7z\xbc\xaf\x27\x1c"


def _platform_key() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def _chdman_install_hint(plat: str) -> str:
    if plat == "windows":
        return "scoop bucket add games && scoop install games/chdman"
    if plat == "macos":
        return "brew install rom-tools"
    return "sudo apt install mame-tools"


def _probe_chdman_version(binary: str, runner=None) -> str | None:
    run_fn = runner or subprocess.run
    try:
        proc = run_fn(
            [binary],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        banner = f"{getattr(proc, 'stdout', '') or ''}\n{getattr(proc, 'stderr', '') or ''}"
        m = _CHDMAN_VER_RE.search(banner)
        if m:
            return m.group(1)
        for line in banner.splitlines():
            clean = line.strip()
            if "chdman" in clean.lower():
                return clean[:80]
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def chdman_status(
    *,
    chdman_bin: str | None = None,
    runner=None,
) -> dict[str, Any]:
    """Return safe, path-free ``chdman`` readiness status for the UI."""
    plat = _platform_key()
    binary = find_chdman(chdman_bin)
    source: str | None = None
    version: str | None = None
    if binary:
        resolved = Path(binary).resolve()
        managed_roots = (
            Path("config/tools").resolve(),
            Path("tools").resolve(),
        )
        if any(resolved.parent == root for root in managed_roots):
            source = "managed"
        else:
            source = "system"
        version = _probe_chdman_version(binary, runner=runner)

    arch = platform.machine().lower()
    can_install = plat == "windows" and arch in ("amd64", "x86_64", "arm64", "aarch64")
    return {
        "installed": bool(binary),
        "source": source,
        "version": version,
        "platform": plat,
        "can_install": can_install,
        "install_hint": _chdman_install_hint(plat),
    }


def _pick_mame_windows_asset(assets: list[dict[str, Any]], arch: str) -> dict[str, Any] | None:
    """Pick the official MAME Windows binary SFX asset matching host architecture."""
    is_arm = arch in ("arm64", "aarch64")
    candidates: list[dict[str, Any]] = []
    for asset in assets:
        name = str(asset.get("name") or "").lower()
        url = str(asset.get("browser_download_url") or "")
        if not url or not name.endswith(".exe"):
            continue
        if name.endswith(".s.exe") or "src" in name or "source" in name:
            continue
        if not name.startswith("mame"):
            continue
        if is_arm and "arm64" in name:
            candidates.append(asset)
        elif not is_arm and ("x64" in name or "64bit" in name):
            candidates.append(asset)
    return candidates[0] if candidates else None


def _extract_chdman_from_sfx(sfx_path: Path, out_dir: Path, runner=None) -> Path:
    """Extract only ``chdman.exe`` from a MAME 7z-SFX ``.exe`` without executing it."""
    run_fn = runner or subprocess.run
    extractor = find_7z_extractor()
    if extractor is None:
        raise RuntimeError(
            "Neither 7z nor Windows tar/bsdtar is available to extract chdman.exe from MAME release"
        )
    kind, binary = extractor
    if kind == "7z":
        proc = run_fn(
            [binary, "e", "-y", f"-o{out_dir}", str(sfx_path), "chdman.exe"],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        if getattr(proc, "returncode", 1) != 0:
            err = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "")).strip()
            raise RuntimeError(f"7z failed extracting chdman.exe: {err[-200:]}")
    else:
        # Strip the PE SFX stub up to the 7z signature so bsdtar/Windows tar reads it natively.
        with sfx_path.open("rb") as fh:
            head = fh.read(4 * 1024 * 1024)
            sig_offset = head.find(_SEVENZ_SIG)
            if sig_offset < 0:
                raise RuntimeError("Downloaded MAME package does not contain a 7z archive header")
            sliced = out_dir / "_mame_payload.7z"
            fh.seek(sig_offset)
            with sliced.open("wb") as out_fh:
                shutil.copyfileobj(fh, out_fh, length=1024 * 1024)
        try:
            proc = run_fn(
                [binary, "-xf", str(sliced), "-C", str(out_dir), "chdman.exe"],
                capture_output=True,
                text=True,
                check=False,
                timeout=180,
            )
            if getattr(proc, "returncode", 1) != 0:
                err = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "")).strip()
                raise RuntimeError(f"tar/bsdtar failed extracting chdman.exe: {err[-200:]}")
        finally:
            sliced.unlink(missing_ok=True)

    extracted = out_dir / "chdman.exe"
    if not extracted.is_file() or extracted.stat().st_size < 1024:
        # Check nested subdirectory just in case
        nested = next((p for p in out_dir.rglob("chdman.exe") if p.is_file()), None)
        if nested is None or nested.stat().st_size < 1024:
            raise RuntimeError("chdman.exe was not found inside the MAME release archive")
        extracted = nested
    return extracted


def install_chdman(
    dest_dir: str | Path = Path("config/tools"),
    *,
    http=None,
    runner=None,
) -> dict[str, Any]:
    """Download official ``chdman.exe`` on demand into persistent ``config/tools/`` (Windows).

    Mirrors SoulSync's on-demand Emulator Cores / yt-dlp pattern: zero bundled
    binaries, never runs silently at startup, and leaves the repo root clean.
    """
    existing = chdman_status(runner=runner)
    if existing["installed"]:
        return {"ok": True, "already_installed": True, **existing}

    plat = _platform_key()
    if plat != "windows":
        return {
            "ok": False,
            "error": (
                f"Automatic chdman install is only supported on Windows; "
                f"on {plat}, run: {existing['install_hint']}"
            ),
            **existing,
        }

    arch = platform.machine().lower()
    if arch not in ("amd64", "x86_64", "arm64", "aarch64"):
        return {
            "ok": False,
            "error": f"Unsupported Windows architecture for automatic chdman install: {arch}",
            **existing,
        }

    client = http or requests
    headers = {"User-Agent": "SoulSync-Games/1.0", "Accept": "application/vnd.github+json"}
    try:
        rel_resp = client.get(_MAME_LATEST_RELEASE_URL, headers=headers, timeout=20)
        rel_resp.raise_for_status()
        release = rel_resp.json()
    except Exception as exc:
        return {"ok": False, "error": f"Could not query latest MAME release: {exc}", **existing}

    asset = _pick_mame_windows_asset(release.get("assets") or [], arch)
    if asset is None:
        return {
            "ok": False,
            "error": "No matching Windows binary asset found in the latest MAME release",
            **existing,
        }

    download_url = str(asset["browser_download_url"])
    target_dir = Path(dest_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_bin = target_dir / "chdman.exe"

    with tempfile.TemporaryDirectory(prefix="soulsync_chdman_dl_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        sfx_path = tmp_path / str(asset.get("name") or "mame_release.exe")
        try:
            with client.get(download_url, headers=headers, stream=True, timeout=180) as dl_resp:
                dl_resp.raise_for_status()
                with sfx_path.open("wb") as out_fh:
                    for chunk in dl_resp.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            out_fh.write(chunk)
        except Exception as exc:
            return {"ok": False, "error": f"Failed downloading MAME release: {exc}", **existing}

        try:
            extracted = _extract_chdman_from_sfx(sfx_path, tmp_path, runner=runner)
        except Exception as exc:
            return {"ok": False, "error": str(exc), **existing}

        # Verify the extracted binary responds like chdman before moving it into place.
        ver = _probe_chdman_version(str(extracted), runner=runner)
        if not ver:
            return {
                "ok": False,
                "error": "Extracted chdman.exe failed self-check",
                **existing,
            }

        fd, stage_name = tempfile.mkstemp(prefix=".chdman_tmp_", suffix=".exe", dir=str(target_dir))
        os.close(fd)
        stage_path = Path(stage_name)
        try:
            shutil.copy2(str(extracted), str(stage_path))
            os.replace(str(stage_path), str(target_bin))
        except Exception as exc:
            stage_path.unlink(missing_ok=True)
            return {"ok": False, "error": f"Could not save chdman.exe: {exc}", **existing}

    status = chdman_status(chdman_bin=str(target_bin), runner=runner)
    logger.info("Installed chdman %s into %s", status.get("version") or "unknown", target_bin)
    return {"ok": True, "already_installed": False, **status}


def migrate_frontend_library(
    db: GamesDatabase,
    settings: GamesSettings,
    *,
    xml_path: str | Path,
    system: str,
    frontend: str = "emulationstation",
) -> dict[str, Any]:
    """Read EmulationStation ``gamelist.xml`` or LaunchBox XML and import verified ROMs.

    External XMLs are treated only as pointers to ROM folders; every file is
    hashed and verified against SoulSync's DAT catalog before filing.
    """
    library_root = settings.library_folder
    if not library_root:
        raise ValueError("no games library folder is configured")
    manifest = Path(xml_path)
    if not manifest.is_file():
        raise ValueError(f"migration file not found: {xml_path}")

    tree = ET.parse(manifest)
    root = tree.getroot()
    kind = str(frontend or "emulationstation").strip().lower()
    base_dir = manifest.parent

    folders: set[Path] = set()
    referenced_paths: set[Path] = set()
    entries_found = 0

    if kind == "emulationstation":
        for game_el in root.findall(".//game"):
            path_el = game_el.find("path")
            if path_el is not None and path_el.text:
                entries_found += 1
                rom_path = (base_dir / path_el.text.strip()).resolve()
                referenced_paths.add(rom_path)
                if rom_path.parent.is_dir():
                    folders.add(rom_path.parent)
    elif kind == "launchbox":
        for game_el in root.findall(".//Game"):
            path_el = game_el.find("ApplicationPath")
            if path_el is not None and path_el.text:
                entries_found += 1
                raw = Path(path_el.text.strip())
                rom_path = raw if raw.is_absolute() else (base_dir / raw).resolve()
                referenced_paths.add(rom_path)
                if rom_path.parent.is_dir():
                    folders.add(rom_path.parent)
    else:
        raise ValueError(f"unsupported frontend format: {frontend!r} (expected emulationstation or launchbox)")

    manifest_resolved = manifest.resolve()
    imported_count = already_count = skipped_count = failed_count = 0
    for folder in sorted(folders):
        rep = import_folder(db, folder, library_root, system, exclusions=settings.scan_exclusions,
                            template=settings.organization_template, colon_replacement=settings.colon_replacement)
        imported_count += len(rep.imported)
        already_count += len(rep.already_present)
        skipped_items = [
            item
            for item in rep.skipped
            if item.path.resolve() != manifest_resolved
            and (not referenced_paths or item.path.resolve() in referenced_paths)
        ]
        skipped_count += len(skipped_items)
        failed_count += len(rep.failed)

    return {
        "frontend": kind,
        "system": system,
        "entries_parsed": entries_found,
        "folders_scanned": len(folders),
        "counts": {
            "imported": imported_count,
            "already_present": already_count,
            "skipped": skipped_count,
            "failed": failed_count,
        },
    }
