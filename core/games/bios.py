"""BIOS verification checklist, smart hash scanner, upload & staging (docs/design-games.md §9).

Provide-nothing posture (Settled Rule #3):
- SoulSync NEVER downloads, fetches, bundles, or links to BIOS files.
- Users supply their own self-dumped BIOS files either by placing them in their
  mapped BIOS folder (in system subfolders like ``BIOS/PSX``, ``BIOS/PS2``, or
  flat in ``BIOS/`` root, or inside ``.zip`` archives) OR by uploading them from
  their device through the BIOS Checklist UI.
- Matching is **hash-first and location-flexible**:
    * Checks known verified MD5 hashes across all common retail revisions
      (e.g. PS1 SCPH-1001/5500/5501/5502/7001/7502/101/PSXONPSP660, PS2
      SCPH-10000 through SCPH-9000x across USA/EUR/JPN).
    * For PS1 (512 KiB) and PS2 (4 MiB) retail dumps whose specific regional
      revision isn't in the static MD5 table, verifies the authentic Sony ROM
      header signature (``Sony Computer Entertainment Inc.`` for PS1,
      ``ROMDIR`` + ``RESET`` for PS2) so any legitimate retail dump is accepted
      while corrupt/wrong-sized files are rejected.
- Each system reports:
    * ``not_required``       — cartridge/systems needing no BIOS
    * ``folder_unreachable`` — mapped BIOS root folder is unset or missing
    * ``missing``            — expected BIOS file not present
    * ``present_but_wrong``  — filename present, hash/signature invalid
    * ``verified``           — verified dump matched and ready to stage
- Never leaks full server filesystem paths to clients.
"""

from __future__ import annotations

import copy
import filecmp
import hashlib
import io
import os
import shutil
import stat
import time
import uuid
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.games.settings import GamesSettings
from core.games.systems import SYSTEM_SPECS, get_system_spec
from core.games.scan_filter import _is_excluded_name
from utils.logging_config import get_logger

logger = get_logger("games_bios")

# Max single file or zip size to inspect while scanning BIOS folders (32 MiB).
_MAX_BIOS_FILE_BYTES = 32 * 1024 * 1024
_PS1_BIOS_SIZE = 512 * 1024  # 512 KiB
_PS2_BIOS_SIZE = 4 * 1024 * 1024  # 4 MiB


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
    alternate_md5s: tuple[str, ...] = ()
    alternate_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SystemBiosSpec:
    system_code: str
    subfolder: str
    files: tuple[BiosFileSpec, ...]
    any_verified_satisfies: bool = False
    folder_aliases: tuple[str, ...] = ()
    # where its core looks inside the system folder it's given: the PS2 core
    # (pcsx2_libretro) reads pcsx2/bios, Flycast reads dc. "" is the folder
    core_dir: str = ""


# Expected BIOS filenames and verified MD5 hashes (documentation ONLY — never content).
SYSTEM_BIOS_SPECS: dict[str, SystemBiosSpec] = {
    "ps3": SystemBiosSpec("ps3", "ps3", (
        BiosFileSpec("PS3UPDAT.PUP", "PS3 system software update file, 100 to 512 MB. RPCS3 installs it on first launch. Checked by its SCEUF header and size", ""),
    ), core_dir="rpcs3"),
    "xbox": SystemBiosSpec("xbox", "xbox", (
        BiosFileSpec("mcpx_1.0.bin", "MCPX 1.0 boot ROM dumped from your Xbox, exactly 512 bytes. Checked by size", ""),
        BiosFileSpec("Complex_4627v1.03.bin", "Xbox flash ROM (the BIOS), 256 KiB or 1 MiB. Checked by size", ""),
        BiosFileSpec("xbox_hdd.qcow2", "Optional xemu hard disk image to start from. It is copied once, then your saves live in the copy", "", required=False),
    ), core_dir="xemu"),
    "psx": SystemBiosSpec(
        system_code="psx",
        subfolder="PSX",
        any_verified_satisfies=True,
        folder_aliases=("psx", "ps1", "playstation", "sony playstation"),
        files=(
            BiosFileSpec(
                filename="scph5501.bin",
                description="PlayStation BIOS (North America v3.0 — or any verified retail PS1 BIOS)",
                md5="490f666e1afb15b7362b406ed1cea246",
                required=True,
                # in the order they'd stand in for it: American, then the
                # region-free ones, then the other regions
                alternate_md5s=(
                    "924e392ed05558ffdb115408c263dccf",  # scph1001.bin (USA v2.2)
                    "1e68c231d0896b7eadcad1d7d8e76129",  # scph7001.bin (USA v4.1)
                    "6e3735ff4c7dc899ee98981385f6f3d0",  # scph101.bin (PSone USA v4.5)
                    "dc2b9bf8da62ec93e868cfd29f0d067d",  # scph1001 alt
                    "c53ca5908936d412331790f4426c6c33",  # psxonpsp660.bin (from a PSP)
                    "81bbe60ba7a3d1cea1d48c14cbcc647b",  # ps1_rom.bin (from a PS3)
                    "32736f17079d0b2b7024407c39bd3050",  # scph5502.bin (EUR v3.0)
                    "b9d9a0286c33dc6b7237bb13cd46fdee",  # scph7502.bin (EUR v4.1)
                    "e56ec1b027e2fe8a49217d9678f7f6bb",  # scph5502 alt
                    "8dd7d5296a650fac7319bce665a6a53c",  # scph5500.bin (JPN v3.0)
                ),
                alternate_names=(
                    "scph1001.bin",
                    "scph7001.bin",
                    "scph7502.bin",
                    "scph101.bin",
                    "psxonpsp660.bin",
                    "scph-5501.bin",
                    "scph-1001.bin",
                ),
            ),
            BiosFileSpec(
                filename="scph5500.bin",
                description="PlayStation BIOS (Japan v3.0)",
                md5="8dd7d5296a650fac7319bce665a6a53c",
                required=False,
                alternate_names=("scph-5500.bin",),
            ),
            BiosFileSpec(
                filename="scph5502.bin",
                description="PlayStation BIOS (Europe v3.0)",
                md5="32736f17079d0b2b7024407c39bd3050",
                required=False,
                alternate_md5s=(
                    "b9d9a0286c33dc6b7237bb13cd46fdee",  # scph7502.bin (EUR v4.1)
                    "e56ec1b027e2fe8a49217d9678f7f6bb",  # scph5502 alt
                ),
                alternate_names=("scph-5502.bin", "scph7502.bin"),
            ),
        ),
    ),
    "ps2": SystemBiosSpec(
        system_code="ps2",
        subfolder="PS2",
        any_verified_satisfies=True,
        core_dir="pcsx2/bios",
        folder_aliases=("ps2", "playstation 2", "pcsx2", "lrps2"),
        files=(
            BiosFileSpec(
                filename="scph39001.bin",
                description="PlayStation 2 BIOS (USA/EUR/JPN — any verified 4 MB retail PS2 BIOS)",
                md5="d5ce2c7d119f563ce04bc04dbc3a323e",
                required=True,
                alternate_md5s=(
                    "d333558cc14561c1fdc334c75d5f37b7",  # scph70012.bin (USA v2.00)
                    "9a9e8ed7668e6adfc8f7766c08ab9cd0",  # scph70004.bin (EUR v2.00)
                    "28922c703cc7d2cf856f177f2985b3a9",  # scph30004r.bin (EUR v1.60)
                    "71261b1710722a1d198a359b329b9204",  # scph75001.bin (USA v2.20)
                    "a17706d83515153b89701f310265522d",  # scph77001.bin (USA v2.20)
                    "4e03e7c2d06253c1732f372826c16629",  # scph90001.bin (USA v2.30)
                    "9b528c45f422284444a2f431886f6062",  # scph50000.bin (JPN v1.70)
                    "9f0540903a8d45f2c27a57c6c4f973d9",  # scph50004.bin (EUR v1.70)
                    "21038400dc633070a78ad53090c53017",  # scph10000.bin (JPN v1.00)
                    "3faf7c064a4984f53e2ef5e80ed543bc",  # scph39001 alt
                ),
                alternate_names=(
                    "scph-39001.bin",
                    "scph70012.bin",
                    "scph-70012.bin",
                    "scph77001.bin",
                    "scph90001.bin",
                    "scph70004.bin",
                    "scph30004r.bin",
                    "scph50001.bin",
                    "scph10000.bin",
                ),
            ),
        ),
    ),
    "dc": SystemBiosSpec(
        system_code="dc",
        subfolder="DC",
        core_dir="dc",
        folder_aliases=("dc", "dreamcast", "sega dreamcast"),
        files=(
            BiosFileSpec(
                filename="dc_boot.bin",
                description="Dreamcast System BIOS",
                md5="e10c53c2f8b90bab96ead2d368858623",
                required=True,
                alternate_md5s=("f2cd29d09f3e29984b0c5d87e22c5f9b",),
            ),
        ),
    ),
    "saturn": SystemBiosSpec(
        system_code="saturn",
        subfolder="SATURN",
        any_verified_satisfies=True,
        folder_aliases=("saturn", "sega saturn"),
        files=(
            BiosFileSpec(
                filename="mpr-17933.bin",
                description="Sega Saturn BIOS (USA/Europe v1.01a)",
                md5="3240872c70984b6cbfda1586cab68dbe",
                required=True,
                alternate_md5s=("af5828fdff51384f99b3c4926be27762",),  # saturn_bios.bin
                alternate_names=("saturn_bios.bin",),
            ),
            BiosFileSpec(
                filename="sega_101.bin",
                description="Sega Saturn BIOS (Japan v1.01), for Japanese games",
                md5="85ec9ca47d8f6807718151cbcca8b964",
                required=False,
            ),
        ),
    ),
    "segacd": SystemBiosSpec(
        system_code="segacd",
        subfolder="SEGACD",
        any_verified_satisfies=True,
        folder_aliases=("segacd", "sega cd", "mega-cd", "megacd"),
        files=(
            BiosFileSpec(
                filename="bios_CD_U.bin",
                description="Sega CD BIOS (USA), for American games",
                md5="2efd74e3232ff260e371b99f84024f7f",
                required=True,
                alternate_md5s=("854b9150240a198070150e4566ae1290",),  # another USA revision
            ),
            BiosFileSpec(
                filename="bios_CD_E.bin",
                description="Mega-CD BIOS (Europe), for European games",
                md5="e66fa1dc5820d254611fdcdba0662372",
                required=False,
            ),
            BiosFileSpec(
                filename="bios_CD_J.bin",
                description="Mega-CD BIOS (Japan), for Japanese games",
                md5="278a9397d192149e84e820ac621a8edd",
                required=False,
            ),
        ),
    ),
    "gba": SystemBiosSpec(
        system_code="gba",
        subfolder="GBA",
        folder_aliases=("gba", "game boy advance"),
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
        folder_aliases=("nds", "ds", "nintendo ds"),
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
            # optional: melonDS boots games without it. a firmware dump is
            # different on every console (it holds the owner's name, settings
            # and wi-fi), so it's checked by its header, not a hash list (#2731)
            BiosFileSpec(
                filename="firmware.bin",
                description="Nintendo DS Firmware (optional)",
                md5="145eaef5bd3037cbc247c213bb3da1b3",
                required=False,
                alternate_md5s=("a04a3d2b95a468b4349746f0e39e904d",),
            ),
        ),
    ),
    "pce": SystemBiosSpec(
        system_code="pce",
        subfolder="PCE",
        folder_aliases=("pce", "pc engine", "turbografx-16", "tg16"),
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

def _build_md5_index() -> dict[str, tuple[str, str]]:
    """md5 -> (system_code, canonical_filename). A file belongs to the slot that
    is made for it: the main one, which any region can stand in for, comes last."""
    index: dict[str, tuple[str, str]] = {}
    files = [(code, f) for code, spec in SYSTEM_BIOS_SPECS.items() for f in spec.files]
    for code, f in files:
        if f.md5:
            index.setdefault(f.md5.lower(), (code, f.filename))
    for code, f in sorted(files, key=lambda cf: cf[1].required):
        for alt in f.alternate_md5s:
            index.setdefault(alt.lower(), (code, f.filename))
    return index


_MD5_INDEX: dict[str, tuple[str, str]] = _build_md5_index()


def _md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest().lower()


def _file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _write_whole(target: Path, fill: Any) -> None:
    """``fill(tmp)`` writes the file beside ``target``, which it then becomes:
    nobody ever reads half of one, and a read-only one is replaced too."""
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        fill(tmp)
        if target.exists() and not os.access(target, os.W_OK):
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_whole(source: Path, target: Path) -> None:
    """A copy with the source's date but not its read-only mark (a NAS share or a
    file off a disc has one, and the next copy over it would be refused)."""
    def fill(tmp: Path) -> None:
        shutil.copyfile(source, tmp)
        st = source.stat()
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))

    _write_whole(target, fill)


def _detect_authentic_sony_bios_bytes(data: bytes) -> tuple[str, str, str] | None:
    """Detect authentic retail PS1 (512 KiB) or PS2 (4 MiB) BIOS dumps by ROM header signature.

    Returns ``(system_code, canonical_filename, note)`` or ``None``.
    Strictly validates exact retail ROM size + authentic Sony ROM markers so
    arbitrary/corrupt files never pass.
    """
    size = len(data)
    if size == _PS1_BIOS_SIZE:
        # Retail PS1 System ROMs carry Sony Computer Entertainment kernel strings.
        if (
            b"Sony Computer Entertainment" in data
            or b"System ROM Version" in data
            or b"CEX-3000" in data
        ):
            return ("psx", "scph5501.bin", "Authentic 512 KiB PS1 System ROM")
    elif size == _PS2_BIOS_SIZE:
        # Retail PS2 BIOS dumps carry the PS2 ROMDIR filesystem table (RESET + ROMDIR).
        if b"ROMDIR\x00" in data and b"RESET\x00" in data:
            return ("ps2", "scph39001.bin", "Authentic 4 MiB PS2 ROMDIR BIOS")
    return None


def _detect_authentic_sony_bios_file(path: Path) -> tuple[str, str, str] | None:
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size not in (_PS1_BIOS_SIZE, _PS2_BIOS_SIZE):
        return None
    try:
        return _detect_authentic_sony_bios_bytes(path.read_bytes())
    except OSError:
        return None


def _firmware_slot(name: str, size: int, head: bytes) -> tuple[str, str] | None:
    name = Path(name).name.lower()
    if name == "ps3updat.pup" and 100 * 1024**2 <= size <= 512 * 1024**2 and head.startswith(b"SCEUF\0\0\0"):
        return "ps3", "PS3UPDAT.PUP"
    if name == "mcpx_1.0.bin" and size == 512:
        return "xbox", "mcpx_1.0.bin"
    if name == "complex_4627v1.03.bin" and size in (262144, 1048576):
        return "xbox", "Complex_4627v1.03.bin"
    if name == "xbox_hdd.qcow2" and size >= 104 and head.startswith(b"QFI\xfb"):
        return "xbox", "xbox_hdd.qcow2"
    return None


def _file_limit(name: str) -> int:
    if name.lower() == "ps3updat.pup":
        return 512 * 1024**2
    if name.lower() == "xbox_hdd.qcow2":
        return 64 * 1024**3
    return _MAX_BIOS_FILE_BYTES


def classify_bios_bytes(filename: str, data: bytes) -> dict[str, Any] | None:
    """Identify a user-supplied BIOS file purely by MD5 hash or authentic PS1/PS2 ROM signature."""
    md5 = _md5_bytes(data)
    slot = _firmware_slot(filename, len(data), data[:8])
    if slot:
        system, canonical = slot
        return {"system": system, "canonical_filename": canonical, "subfolder": system,
                "md5": md5, "matched_by": "file_format", "note": "File format checked, hash not authenticated"}
    hit = _MD5_INDEX.get(md5)
    if hit is not None:
        sys_code, canonical = hit
        return {
            "system": sys_code,
            "canonical_filename": canonical,
            "subfolder": SYSTEM_BIOS_SPECS[sys_code].subfolder,
            "md5": md5,
            "matched_by": "md5",
            "note": f"Verified MD5 match for {SYSTEM_BIOS_SPECS[sys_code].subfolder}",
        }
    sony = _detect_authentic_sony_bios_bytes(data)
    if sony is not None:
        sys_code, canonical, note = sony
        return {
            "system": sys_code,
            "canonical_filename": canonical,
            "subfolder": SYSTEM_BIOS_SPECS[sys_code].subfolder,
            "md5": md5,
            "matched_by": "rom_signature",
            "note": note,
        }
    if _is_ds_firmware_bytes(data[:16], len(data)):
        return {
            "system": "nds",
            "canonical_filename": "firmware.bin",
            "subfolder": SYSTEM_BIOS_SPECS["nds"].subfolder,
            "md5": md5,
            "matched_by": "firmware_header",
            "note": "A Nintendo DS firmware dump (each console has its own)",
        }
    return None


@dataclass
class _ScannedEntry:
    rel_path: str
    filename: str
    size: int
    md5: str
    path: Path | None  # None when inside a .zip archive
    zip_path: Path | None = None
    zip_member: str | None = None
    sony_match: tuple[str, str, str] | None = None
    ds_firmware: bool = False
    slot: tuple[str, str] | None = None


# a DS firmware dump: 256 KB (DS, DS Lite), 128 KB (DSi in DS mode) or 512 KB
# (iQue), with its identifier at 0x08: Nintendo's "MAC" + a model byte, or
# a nocash "XBOO" replacement
_DS_FIRMWARE_SIZES = (131072, 262144, 524288)


def _is_ds_firmware_bytes(head: bytes, size: int) -> bool:
    return size in _DS_FIRMWARE_SIZES and (head[8:11] == b"MAC" or head[8:12] == b"XBOO")


def _is_ds_firmware_file(path: Path, size: int) -> bool:
    if size not in _DS_FIRMWARE_SIZES:
        return False
    try:
        with path.open("rb") as fh:
            return _is_ds_firmware_bytes(fh.read(16), size)
    except OSError:
        return False


# folders a NAS keeps for itself, never BIOS (#2744)
_NAS_DIRS = frozenset({"@eadir", "#recycle", "#snapshot", "$recycle.bin", "system volume information"})

# each file's scan result while it's unchanged: (root, path, size, mtime_ns)
# -> its entries. a slow NFS tree is read once, then only what changed (#2745)
_ENTRY_CACHE: dict[tuple[str, str, int, int], list] = {}


# what a damaged, locked or oddly packed zip member raises
_UNREADABLE = (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, zlib.error)


def _scan_bios_root(bios_root: Path) -> list[_ScannedEntry]:
    """Recursively scan ``bios_root`` (up to depth 4) including ``.zip`` files."""
    entries: list[_ScannedEntry] = []
    if not bios_root.is_dir():
        return entries

    def _walk(folder: Path, depth: int) -> None:
        if depth > 4:
            return
        try:
            # a listing says what each entry is: asking a share again about
            # every file made three more round trips each
            with os.scandir(folder) as listing:
                found = sorted(listing, key=lambda e: e.name.lower())
        except OSError:
            return
        for item in found:
            if item.name.startswith(".") or _is_excluded_name(item.name):
                # Synology @SynoEAStream, macOS ._ files (#2744)
                continue
            child = folder / item.name
            try:
                if item.is_dir():
                    if item.name.lower() not in _NAS_DIRS:
                        _walk(child, depth + 1)
                    continue
                if not item.is_file():
                    continue
                st = item.stat()
            except OSError:
                continue
            size = st.st_size
            if size <= 0 or size > _file_limit(child.name):
                continue
            # an unchanged file isn't read again (#2745)
            key = (str(bios_root), str(child), size, st.st_mtime_ns)
            hit = _ENTRY_CACHE.get(key)
            if hit is not None:
                entries.extend(hit)
                continue
            start = len(entries)
            try:
                _read_entry(child, size)
            except OSError as exc:
                # one file the server may not read says nothing of the others
                logger.info("BIOS check: %s can't be read: %s", child.name, exc)
                del entries[start:]
                continue
            if len(_ENTRY_CACHE) > 20000:
                _ENTRY_CACHE.clear()
            _ENTRY_CACHE[key] = entries[start:]

    def _read_entry(child: Path, size: int) -> None:
        rel = child.relative_to(bios_root).as_posix()
        if child.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(child, "r") as zf:
                    for info in zf.infolist():
                        if info.is_dir() or info.file_size <= 0 or info.file_size > _MAX_BIOS_FILE_BYTES:
                            continue
                        try:
                            data = zf.read(info)
                        except _UNREADABLE as exc:
                            logger.info("BIOS check: %s in %s can't be read: %s", info.filename, child.name, exc)
                            continue
                        entries.append(
                            _ScannedEntry(
                                rel_path=f"{rel}::{info.filename}",
                                filename=Path(info.filename).name,
                                size=len(data),
                                md5=_md5_bytes(data),
                                path=None,
                                zip_path=child,
                                zip_member=info.filename,
                                slot=_firmware_slot(info.filename, len(data), data[:8]),
                                sony_match=_detect_authentic_sony_bios_bytes(data),
                                ds_firmware=_is_ds_firmware_bytes(data[:16], len(data)),
                            )
                        )
            except zipfile.BadZipFile:
                entries.append(
                    _ScannedEntry(
                        rel_path=rel,
                        filename=child.name,
                        size=size,
                        md5=_file_md5(child),
                        path=child,
                    )
                )
            return

        with child.open("rb") as fh:
            slot = _firmware_slot(child.name, size, fh.read(8))
        entries.append(
            _ScannedEntry(
                rel_path=rel,
                slot=slot,
                filename=child.name,
                size=size,
                # a console's hard disk or system software (up to 64 GB) goes by its header
                md5=_file_md5(child) if size <= _MAX_BIOS_FILE_BYTES else "",
                path=child,
                sony_match=_detect_authentic_sony_bios_file(child),
                ds_firmware=_is_ds_firmware_file(child, size),
            )
        )

    _walk(bios_root, 0)
    return entries


def _all_valid_md5s(fspec: BiosFileSpec) -> list[str]:
    """best first: the file itself, then what can stand in for it"""
    return [m.lower() for m in (fspec.md5, *fspec.alternate_md5s) if m]


def _all_known_names(fspec: BiosFileSpec) -> set[str]:
    return {fspec.filename.lower(), *(n.lower() for n in fspec.alternate_names)}


def _evaluate_system_from_entries(
    code: str,
    bios_root: Path,
    entries: list[_ScannedEntry],
) -> tuple[dict[str, Any], set[str]]:
    """Evaluate one system using pre-scanned entries; returns ``(result, matched_rel_paths)``."""
    sys_meta = get_system_spec(code)
    sys_name = sys_meta.name if sys_meta else code.upper()
    spec = SYSTEM_BIOS_SPECS.get(code)
    if spec is None:
        return (
            {
                "system": code,
                "system_name": sys_name,
                "subfolder": None,
                "status": "not_required",
                "ready": True,
                "files": [],
            },
            set(),
        )

    matched_rels: set[str] = set()
    file_results: list[dict[str, Any]] = []
    required_statuses: list[str] = []

    for f in spec.files:
        valid_md5s = _all_valid_md5s(f)
        known_names = _all_known_names(f)

        # 1) Exact MD5 match anywhere in bios_root: the right region before any
        # that stands in for it, then a loose file before one in a zip
        md5_hits = [e for e in entries if e.md5 in valid_md5s]
        md5_hits.sort(key=lambda e: (valid_md5s.index(e.md5), e.path is None, not e.rel_path.lower().startswith(f"{spec.subfolder.lower()}/"), e.rel_path))
        chosen: _ScannedEntry | None = md5_hits[0] if md5_hits else None
        matched_by: str | None = "md5" if chosen else None

        if code in ("ps3", "xbox"):
            chosen = next((e for e in entries if e.slot == (code, f.filename)), None)
            if chosen:
                matched_by = "file_format"

        # 2) Authentic Sony PS1/PS2 ROM signature match for required primary slot
        if chosen is None and f.required and code in ("psx", "ps2"):
            sony_hits = [e for e in entries if e.sony_match and e.sony_match[0] == code]
            sony_hits.sort(key=lambda e: (e.filename.lower() != f.filename.lower(), e.path is None, not e.rel_path.lower().startswith(f"{spec.subfolder.lower()}/"), e.rel_path))
            if sony_hits:
                chosen = sony_hits[0]
                matched_by = "rom_signature"

        # 2b) a DS firmware dump: unique per console, so its header vouches for it
        if chosen is None and code == "nds" and f.filename == "firmware.bin":
            fw_hits = [e for e in entries if e.ds_firmware and e.filename.lower() in known_names]
            fw_hits.sort(key=lambda e: (e.path is None, not e.rel_path.lower().startswith(f"{spec.subfolder.lower()}/"), e.rel_path))
            if fw_hits:
                chosen = fw_hits[0]
                matched_by = "firmware_header"

        if chosen is not None:
            matched_rels.add(chosen.rel_path)
            in_expected_subfolder = chosen.path is not None and chosen.rel_path.lower().startswith(
                f"{spec.subfolder.lower()}/"
            )
            file_results.append({
                "filename": f.filename,
                "description": f.description,
                "expected_md5": f.md5,
                "required": f.required,
                "status": "verified",
                "actual_md5": chosen.md5,
                "matched_filename": chosen.filename,
                "matched_location": chosen.rel_path,
                "matched_by": matched_by,
                "in_zip": chosen.path is None,
                "needs_organize": not in_expected_subfolder,
            })
            if f.required:
                required_statuses.append("verified")
            continue

        # 3) No valid hash/signature matched — check if user placed a file with the expected filename
        name_hits = [
            e
            for e in entries
            if e.filename.lower() in known_names
            and (
                e.rel_path.lower().startswith(f"{spec.subfolder.lower()}/")
                or "/" not in e.rel_path
                or any(
                    e.rel_path.lower().startswith(f"{alias}/")
                    for alias in spec.folder_aliases
                )
            )
        ]
        if name_hits:
            wrong_entry = name_hits[0]
            matched_rels.add(wrong_entry.rel_path)
            st = "present_but_wrong"
            file_results.append({
                "filename": f.filename,
                "description": f.description,
                "expected_md5": f.md5,
                "required": f.required,
                "status": st,
                "actual_md5": wrong_entry.md5,
                "matched_filename": wrong_entry.filename,
                "matched_location": wrong_entry.rel_path,
                "matched_by": None,
                "in_zip": wrong_entry.path is None,
                "needs_organize": False,
            })
            if f.required:
                required_statuses.append(st)
        else:
            file_results.append({
                "filename": f.filename,
                "description": f.description,
                "expected_md5": f.md5,
                "required": f.required,
                "status": "missing",
                "actual_md5": None,
                "matched_filename": None,
                "matched_location": None,
                "matched_by": None,
                "in_zip": False,
                "needs_organize": False,
            })
            if f.required:
                required_statuses.append("missing")

    if not required_statuses:
        overall = "verified" if any(r["status"] == "verified" for r in file_results) else "not_required"
        ready = True
    elif spec.any_verified_satisfies and any(r["status"] == "verified" for r in file_results):
        overall = "verified"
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

    return (
        {
            "system": code,
            "system_name": sys_name,
            "subfolder": spec.subfolder,
            "status": overall,
            "ready": ready,
            "files": file_results,
        },
        matched_rels,
    )


# what the console and title pages were last told: (system, folder) -> (when, answer).
# the folder is often on a share, and one that's away can take many seconds to say so
_PAGE_ANSWERS: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
PAGE_ANSWER_S = 30.0


def page_bios(system_code: str, bios_root: str | Path | None) -> dict[str, Any]:
    """``check_system_bios`` for a page: at most half a minute old. Starting a
    game and the BIOS page itself always look for themselves."""
    key = (str(system_code or "").strip().lower(), str(bios_root or ""))
    held = _PAGE_ANSWERS.get(key)
    if held is None or time.monotonic() - held[0] > PAGE_ANSWER_S:
        answer = check_system_bios(system_code, bios_root)
        held = (time.monotonic(), answer)
        _PAGE_ANSWERS[key] = held
    return copy.deepcopy(held[1])


def check_system_bios(
    system_code: str,
    bios_root: str | Path | None,
) -> dict[str, Any]:
    """Evaluate one system's BIOS readiness without ever leaking full server paths."""
    return _check_system(system_code, bios_root)[0]


def _check_system(
    system_code: str, bios_root: str | Path | None
) -> tuple[dict[str, Any], list[_ScannedEntry]]:
    code = str(system_code or "").strip().lower()
    code = {"gc": "gc", "gamecube": "gc", "dc": "dc", "dreamcast": "dc", "ps1": "psx"}.get(code, code)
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
        }, []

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
                    "matched_filename": None,
                    "matched_location": None,
                    "matched_by": None,
                    "in_zip": False,
                    "needs_organize": False,
                }
                for f in spec.files
            ],
        }, []

    root_path = Path(bios_root)
    entries = _scan_bios_root(root_path)
    result, _ = _evaluate_system_from_entries(code, root_path, entries)
    return result, entries


def full_bios_checklist(settings: GamesSettings) -> dict[str, Any]:
    """Checklist across all supported systems + folder reachability + unrecognized diagnostics."""
    _PAGE_ANSWERS.clear()  # somebody is looking at the BIOS files: the pages look again too
    bios_root = settings.bios_folder
    reachable = bool(bios_root and Path(bios_root).is_dir())

    if reachable and bios_root:
        root_path = Path(bios_root)
        entries = _scan_bios_root(root_path)
        systems: list[dict[str, Any]] = []
        all_matched: set[str] = set()
        for spec in SYSTEM_SPECS:
            res, matched = _evaluate_system_from_entries(spec.code, root_path, entries)
            systems.append(res)
            all_matched.update(matched)

        loose_verified_dupes: set[str] = set()
        known_files: set[str] = set()
        for e in entries:
            if e.rel_path in all_matched or e.path is None:
                continue
            hit_sys = _MD5_INDEX.get(e.md5)
            if hit_sys is not None:
                sys_code = hit_sys[0]
            elif e.sony_match is not None:
                sys_code = e.sony_match[0]
            else:
                continue
            known_files.add(e.rel_path)
            # another region or revision in its console's own folder is at home
            if not e.rel_path.lower().startswith(f"{SYSTEM_BIOS_SPECS[sys_code].subfolder.lower()}/"):
                loose_verified_dupes.add(e.rel_path)

        unrecognized = [
            {
                "filename": e.filename,
                "location": e.rel_path,
                "size": e.size,
                "md5": e.md5,
                "in_zip": e.path is None,
            }
            for e in entries
            if e.rel_path not in all_matched and e.rel_path not in known_files
        ][:50]
        needs_organize = bool(loose_verified_dupes) or any(
            f.get("needs_organize")
            for row in systems
            for f in row.get("files") or []
            if f.get("status") == "verified"
        )
    else:
        systems = [check_system_bios(spec.code, bios_root) for spec in SYSTEM_SPECS]
        unrecognized = []
        needs_organize = False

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
        "unrecognized_files": unrecognized,
        "needs_organize": needs_organize,
    }


def _place_for(dest_dir: Path, canonical: str, md5: str, own_name: str) -> Path:
    """Where a verified file goes: the name its core knows, unless another good one
    (another region or revision) has that name already. Both are kept then: files
    are known by what's in them, not by name."""
    dest = dest_dir / canonical
    if not dest.is_file():
        return dest
    held = dest.read_bytes()
    if _md5_bytes(held) == md5 or classify_bios_bytes(dest.name, held) is None:
        return dest
    own = dest_dir / own_name
    if own_name.lower() != canonical.lower() and (not own.is_file() or _file_md5(own) == md5):
        return own
    return dest_dir / f"{dest.stem}-{md5[:8]}{dest.suffix}"


def upload_user_bios_files(
    settings: GamesSettings,
    uploads: list[tuple[str, bytes]],
) -> dict[str, Any]:
    """Verify and store user-supplied BIOS files (or .zip archives) into ``bios_folder``.

    Strictly respects Settled Rule #3: only processes files uploaded directly by
    the user from their own device; never downloads anything externally.
    """
    bios_root_raw = settings.bios_folder
    if not bios_root_raw:
        raise ValueError("Configure your BIOS folder in Settings → Library → Folders → Games first.")
    bios_root = Path(bios_root_raw).resolve()
    bios_root.mkdir(parents=True, exist_ok=True)

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    def _handle_one(name: str, data: bytes) -> None:
        if not data:
            rejected.append({"filename": name, "reason": "Empty file", "md5": None})
            return
        if len(data) > (_file_limit(name) if name.lower() == "ps3updat.pup" else _MAX_BIOS_FILE_BYTES):
            rejected.append({"filename": name, "reason": "File exceeds 32 MB limit", "md5": None})
            return
        hit = classify_bios_bytes(name, data)
        if hit is None:
            rejected.append({
                "filename": name,
                "reason": "Hash did not match any supported console BIOS",
                "md5": _md5_bytes(data),
                "size": len(data),
            })
            return
        dest_dir = (bios_root / hit["subfolder"]).resolve()
        dest_dir.relative_to(bios_root)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / hit["canonical_filename"]
        if hit["matched_by"] in ("md5", "rom_signature"):
            dest = _place_for(dest_dir, hit["canonical_filename"], hit["md5"], name)
        dest = dest.resolve()
        dest.relative_to(dest_dir)
        _write_whole(dest, lambda tmp: tmp.write_bytes(data))
        accepted.append({
            "uploaded_name": name,
            "system": hit["system"],
            "subfolder": hit["subfolder"],
            "saved_as": f"{hit['subfolder']}/{dest.name}",
            "md5": hit["md5"],
            "matched_by": hit["matched_by"],
            "note": hit["note"],
        })

    for raw_name, raw_bytes in uploads:
        safe_name = Path(raw_name or "bios.bin").name
        if safe_name.lower().endswith(".zip") and zipfile.is_zipfile(io.BytesIO(raw_bytes)):
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                members = [m for m in zf.infolist() if not m.is_dir() and m.file_size > 0]
                if not members:
                    rejected.append({"filename": safe_name, "reason": "Zip archive was empty", "md5": None})
                    continue
                for info in members:
                    member = Path(info.filename).name
                    # as big as it says it is, before it's unpacked
                    if info.file_size > _file_limit(member):
                        rejected.append({"filename": member, "reason": "File exceeds 32 MB limit", "md5": None})
                        continue
                    try:
                        data = zf.read(info)
                    except _UNREADABLE as exc:
                        locked = "password" in str(exc).lower()
                        rejected.append({
                            "filename": member,
                            "reason": "It's locked with a password" if locked else "It couldn't be unpacked",
                            "md5": None,
                        })
                        continue
                    _handle_one(member, data)
        else:
            _handle_one(safe_name, raw_bytes)

    return {
        "accepted": accepted,
        "rejected": rejected,
        "checklist": full_bios_checklist(settings),
    }


def organize_bios_folder(settings: GamesSettings) -> dict[str, Any]:
    """Move verified loose BIOS files (and extract from .zips) into ``BIOS/<SUBFOLDER>/<canonical>``.

    Loose source files are removed ONLY after the destination file exists on disk
    and passes MD5 verification, so nothing is ever lost on SMB/network shares.
    """
    bios_root_raw = settings.bios_folder
    if not bios_root_raw or not Path(bios_root_raw).is_dir():
        raise ValueError("BIOS folder is not configured or unreachable.")
    bios_root = Path(bios_root_raw).resolve()
    entries = _scan_bios_root(bios_root)
    organized: list[dict[str, Any]] = []

    for e in entries:
        hit_sys = _MD5_INDEX.get(e.md5)
        if hit_sys is not None:
            sys_code, canonical = hit_sys
        elif e.slot is not None:
            sys_code, canonical = e.slot
        elif e.sony_match is not None:
            sys_code, canonical, _ = e.sony_match
        else:
            continue
        subfolder = SYSTEM_BIOS_SPECS[sys_code].subfolder
        dest_dir = (bios_root / subfolder).resolve()
        dest_dir.relative_to(bios_root)
        at_home = e.path is not None and e.rel_path.lower().startswith(f"{subfolder.lower()}/")
        if at_home and (dest_dir / canonical).is_file():
            continue
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / canonical
        if e.slot is None:
            dest = _place_for(dest_dir, canonical, e.md5, e.filename)
        dest = dest.resolve()
        dest.relative_to(dest_dir)
        target_rel = f"{subfolder}/{dest.name}"

        if e.path is not None:
            if not dest.is_file():
                _copy_whole(e.path, dest)
            # Verify destination integrity before removing the loose original
            if dest.is_file() and filecmp.cmp(e.path, dest, shallow=False):
                if e.path.resolve() != dest:
                    e.path.unlink(missing_ok=True)
                organized.append({
                    "source": e.rel_path,
                    "saved_as": target_rel,
                    "system": sys_code,
                    "md5": e.md5,
                    "action": "moved",
                })
        elif e.zip_path is not None and e.zip_member is not None:
            if dest.is_file():
                continue
            with zipfile.ZipFile(e.zip_path, "r") as zf:
                data = zf.read(e.zip_member)
            _write_whole(dest, lambda tmp, data=data: tmp.write_bytes(data))
            organized.append({
                "source": e.rel_path,
                "saved_as": target_rel,
                "system": sys_code,
                "md5": e.md5,
                "action": "extracted",
            })

    return {
        "organized": organized,
        "count": len(organized),
        "checklist": full_bios_checklist(settings),
    }


def _already_staged(entry: _ScannedEntry, target: Path) -> bool:
    """The same file is there from last time: a start doesn't copy it again (and a
    game that's running keeps the one it has open)."""
    try:
        there = target.stat()
        if there.st_size != entry.size:
            return False
        if entry.md5:
            return _file_md5(target) == entry.md5
        return entry.path is not None and abs(there.st_mtime - entry.path.stat().st_mtime) < 2
    except OSError:
        return False


def stage_verified_bios(
    system_code: str,
    bios_root: str | Path | None,
    staging_dir: str | Path,
) -> list[Path]:
    """Copy verified BIOS files for ``system_code`` into the core's staging folder.

    Raises :class:`BiosNotReadyError` if any required BIOS file is missing,
    unreachable, or hash-mismatched.
    """
    verdict, entries = _check_system(system_code, bios_root)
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

    entries_by_rel = {e.rel_path: e for e in entries}
    dest_dir = Path(staging_dir) / spec.core_dir if spec.core_dir else Path(staging_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    staged: list[Path] = []

    for f in verdict["files"]:
        if f["status"] != "verified" or not f.get("matched_location"):
            continue
        entry = entries_by_rel.get(f["matched_location"])
        if entry is None:
            continue
        target = dest_dir / f["filename"]
        if target.name == "xbox_hdd.qcow2" and target.exists():
            continue
        if _already_staged(entry, target):
            staged.append(target)
            continue
        if entry.path is not None:
            _copy_whole(entry.path, target)
        elif entry.zip_path is not None and entry.zip_member is not None:
            with zipfile.ZipFile(entry.zip_path, "r") as zf:
                data = zf.read(entry.zip_member)
            _write_whole(target, lambda tmp, data=data: tmp.write_bytes(data))
        else:
            continue
        staged.append(target)
    return staged
