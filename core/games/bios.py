"""BIOS verification checklist & staging (docs/design-games.md §9).

Provide-nothing posture (Settled Rule #3):
- SoulSync NEVER downloads, fetches, bundles, or links to BIOS files.
- Users map one BIOS root folder in Settings, organized one subfolder per
  system (``BIOS/PSX``, ``BIOS/PS2``, ``BIOS/DC``, ...).
- Each system reports:
    * ``not_required``       — cartridge/systems needing no BIOS
    * ``folder_unreachable`` — mapped BIOS root folder is unset or missing
    * ``missing``            — expected BIOS file not present
    * ``present_but_wrong``  — filename present, hash mismatch (corrupt/wrong)
    * ``verified``           — hash matches expected dump
- A system whose required BIOS is not verified will not start a play session.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.games.settings import GamesSettings
from core.games.systems import SYSTEM_SPECS, get_system_spec
from utils.logging_config import get_logger

logger = get_logger("games_bios")


class BiosNotReadyError(RuntimeError):
    """Raised when starting a session whose required BIOS is not verified."""

    def __init__(self, system_code: str, message: str, checklist: dict[str, Any]):
        super().__init__(message)
        self.system_code = system_code
        self.checklist = checklist


@dataclass(frozen=True)
class BiosFileSpec:
    filename: str
    description: str
    md5: str
    required: bool = True


@dataclass(frozen=True)
class SystemBiosSpec:
    system_code: str
    subfolder: str
    files: tuple[BiosFileSpec, ...]


# Expected BIOS filenames and MD5 hashes (documentation ONLY — never content).
SYSTEM_BIOS_SPECS: dict[str, SystemBiosSpec] = {
    "psx": SystemBiosSpec(
        system_code="psx",
        subfolder="PSX",
        files=(
            BiosFileSpec(
                filename="scph5501.bin",
                description="PlayStation BIOS (North America v3.0)",
                md5="490f666e1afb15b7362b406ed1cea246",
                required=True,
            ),
            BiosFileSpec(
                filename="scph5500.bin",
                description="PlayStation BIOS (Japan v3.0)",
                md5="8dd7d5296a650fac7319bce665a6a53c",
                required=False,
            ),
            BiosFileSpec(
                filename="scph5502.bin",
                description="PlayStation BIOS (Europe v3.0)",
                md5="32736f17079d0b2b7024407c39bd3050",
                required=False,
            ),
        ),
    ),
    "ps2": SystemBiosSpec(
        system_code="ps2",
        subfolder="PS2",
        files=(
            BiosFileSpec(
                filename="scph39001.bin",
                description="PlayStation 2 BIOS (USA v1.60)",
                md5="d5ce2c7d119f563ce04bc04dbc3a323e",
                required=True,
            ),
        ),
    ),
    "dc": SystemBiosSpec(
        system_code="dc",
        subfolder="DC",
        files=(
            BiosFileSpec(
                filename="dc_boot.bin",
                description="Dreamcast System BIOS",
                md5="e10c53c2f8b90bab96ead2d368858623",
                required=True,
            ),
        ),
    ),
    "saturn": SystemBiosSpec(
        system_code="saturn",
        subfolder="SATURN",
        files=(
            BiosFileSpec(
                filename="mpr-17933.bin",
                description="Sega Saturn BIOS (USA/Europe v1.01a)",
                md5="3240872c70984b6cbfda1586cab68dbe",
                required=True,
            ),
        ),
    ),
    "segacd": SystemBiosSpec(
        system_code="segacd",
        subfolder="SEGACD",
        files=(
            BiosFileSpec(
                filename="bios_CD_U.bin",
                description="Sega CD BIOS (USA v2.00)",
                md5="2efd74e3232ff260e371b99f84024f7f",
                required=True,
            ),
        ),
    ),
    "gba": SystemBiosSpec(
        system_code="gba",
        subfolder="GBA",
        files=(
            BiosFileSpec(
                filename="gba_bios.bin",
                description="Game Boy Advance BIOS (optional for mGBA HLE)",
                md5="a860e8c0b6d573d191e4ec7db1b1e4f6",
                required=False,
            ),
        ),
    ),
    "nds": SystemBiosSpec(
        system_code="nds",
        subfolder="NDS",
        files=(
            BiosFileSpec(
                filename="bios7.bin",
                description="Nintendo DS ARM7 BIOS",
                md5="df692a80a5b1bc90728bc3dfc76cd948",
                required=True,
            ),
            BiosFileSpec(
                filename="bios9.bin",
                description="Nintendo DS ARM9 BIOS",
                md5="a392174eb3e572fed6447e956bde4b25",
                required=True,
            ),
            BiosFileSpec(
                filename="firmware.bin",
                description="Nintendo DS Firmware",
                md5="145eaef5bd3037cbc247c213bb3da1b3",
                required=True,
            ),
        ),
    ),
    "pce": SystemBiosSpec(
        system_code="pce",
        subfolder="PCE",
        files=(
            BiosFileSpec(
                filename="syscard3.pce",
                description="PC Engine Super CD-ROM2 System v3.0 (CD titles)",
                md5="38179df8f4ac870017db21ebcbf53114",
                required=False,
            ),
        ),
    ),
}


def _file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _find_case_insensitive(folder: Path, filename: str) -> Path | None:
    direct = folder / filename
    if direct.is_file():
        return direct
    if not folder.is_dir():
        return None
    target = filename.lower()
    for child in folder.iterdir():
        if child.is_file() and child.name.lower() == target:
            return child
    return None


def check_system_bios(
    system_code: str,
    bios_root: str | Path | None,
) -> dict[str, Any]:
    """Evaluate one system's BIOS readiness without ever leaking full server paths."""
    code = str(system_code or "").strip().lower()
    sys_meta = get_system_spec(code)
    sys_name = sys_meta.name if sys_meta else code.upper()
    spec = SYSTEM_BIOS_SPECS.get(code)
    if spec is None:
        return {
            "system": code,
            "system_name": sys_name,
            "subfolder": None,
            "status": "not_required",
            "ready": True,
            "files": [],
        }

    has_required = any(f.required for f in spec.files)
    if not bios_root or not Path(bios_root).is_dir():
        return {
            "system": code,
            "system_name": sys_name,
            "subfolder": spec.subfolder,
            "status": "folder_unreachable" if has_required else "not_required",
            "ready": not has_required,
            "files": [
                {
                    "filename": f.filename,
                    "description": f.description,
                    "expected_md5": f.md5,
                    "required": f.required,
                    "status": "folder_unreachable",
                    "actual_md5": None,
                }
                for f in spec.files
            ],
        }

    sys_dir = Path(bios_root) / spec.subfolder
    file_results: list[dict[str, Any]] = []
    required_statuses: list[str] = []

    for f in spec.files:
        found = _find_case_insensitive(sys_dir, f.filename)
        if found is None:
            st = "missing"
            actual = None
        else:
            actual = _file_md5(found)
            st = "verified" if actual == f.md5.lower() else "present_but_wrong"
        file_results.append({
            "filename": f.filename,
            "description": f.description,
            "expected_md5": f.md5,
            "required": f.required,
            "status": st,
            "actual_md5": actual,
        })
        if f.required:
            required_statuses.append(st)

    if not required_statuses:
        overall = "verified" if all(r["status"] == "verified" for r in file_results) else "not_required"
        ready = True
    elif all(s == "verified" for s in required_statuses):
        overall = "verified"
        ready = True
    elif any(s == "present_but_wrong" for s in required_statuses):
        overall = "present_but_wrong"
        ready = False
    else:
        overall = "missing"
        ready = False

    return {
        "system": code,
        "system_name": sys_name,
        "subfolder": spec.subfolder,
        "status": overall,
        "ready": ready,
        "files": file_results,
    }


def full_bios_checklist(settings: GamesSettings) -> dict[str, Any]:
    """Checklist across all supported systems + folder reachability verdict."""
    bios_root = settings.bios_folder
    reachable = bool(bios_root and Path(bios_root).is_dir())
    systems = [check_system_bios(spec.code, bios_root) for spec in SYSTEM_SPECS]
    warnings = [
        {
            "system": row["system"],
            "system_name": row["system_name"],
            "subfolder": row["subfolder"],
            "status": row["status"],
        }
        for row in systems
        if not row["ready"]
    ]
    return {
        "configured": bool(bios_root),
        "folder_reachable": reachable,
        "systems": systems,
        "warnings": warnings,
    }


def stage_verified_bios(
    system_code: str,
    bios_root: str | Path | None,
    staging_dir: str | Path,
) -> list[Path]:
    """Copy verified BIOS files for ``system_code`` into the core's staging folder.

    Raises :class:`BiosNotReadyError` if any required BIOS file is missing,
    unreachable, or hash-mismatched.
    """
    verdict = check_system_bios(system_code, bios_root)
    if not verdict["ready"]:
        bad_names = [
            f"{f['filename']} ({f['status']}; expected MD5 {f['expected_md5']})"
            for f in verdict["files"]
            if f["required"] and f["status"] != "verified"
        ]
        msg = (
            f"BIOS folder is unreachable for {verdict['system_name']} — configure BIOS root folder in Settings"
            if verdict["status"] == "folder_unreachable"
            else f"Required BIOS not verified for {verdict['system_name']}: {', '.join(bad_names)}"
        )
        raise BiosNotReadyError(verdict["system"], msg, verdict)

    spec = SYSTEM_BIOS_SPECS.get(verdict["system"])
    if spec is None or not bios_root:
        return []

    dest_dir = Path(staging_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    sys_dir = Path(bios_root) / spec.subfolder
    staged: list[Path] = []
    for f in spec.files:
        found = _find_case_insensitive(sys_dir, f.filename)
        if found is None:
            continue
        if _file_md5(found) != f.md5.lower():
            continue
        target = dest_dir / f.filename
        shutil.copy2(found, target)
        staged.append(target)
    return staged
