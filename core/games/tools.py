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

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

from core.games.hashing import hash_stream
from core.games.importer import import_folder
from core.games.organization import clean_game_title
from core.games.settings import GamesSettings
from core.games.systems import UPGRADEABLE_DISC_EXTS, is_disc_system
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_tools")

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


def audit_library(
    db: GamesDatabase, *, system: str | None = None, verify_hashes: bool = False
) -> dict[str, Any]:
    """Per-system missing-from-set audit and optional on-disk hash-drift check."""
    systems = db.list_systems()
    if system:
        systems = [s for s in systems if s["code"] == system]

    report_systems: list[dict[str, Any]] = []
    hash_drift: list[dict[str, Any]] = []
    missing_on_disk: list[dict[str, Any]] = []

    for sys_row in systems:
        games = db.list_games(sys_row["id"])
        owned = [g for g in games if g["owned"]]
        partial = [g for g in games if not g["owned"] and g["roms_owned"] > 0]
        missing = [g for g in games if g["roms_owned"] == 0]

        if verify_hashes:
            for g in (*owned, *partial):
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
                        with p.open("rb") as fh:
                            actual = hash_stream(fh)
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

    return {
        "systems": report_systems,
        "hash_drift": hash_drift,
        "missing_on_disk": missing_on_disk,
        "healthy": not hash_drift and not missing_on_disk,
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
    binary = chdman_bin or shutil.which("chdman")
    if not binary:
        return {
            "ok": False,
            "error": "chdman is not installed on this server (install mame-tools to enable CHD conversion)",
        }

    owned = db.owned_files_for_game(game_id)
    convertible = [
        row for row in owned if Path(row["path"]).suffix.lower() in UPGRADEABLE_DISC_EXTS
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
        rep = import_folder(db, folder, library_root, system)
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
