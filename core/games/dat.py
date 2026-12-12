"""No-Intro DAT parsing — the games catalog's layer-1 source of truth.

A DAT is an XML file listing every known dump for one system: each
``<game>`` carries the canonical No-Intro name and one or more ``<rom>``
entries with the dump's size and CRC32/MD5/SHA1. Identity is exact-hash
only (docs/design-games.md §3); this module only reads DATs into plain
dataclasses — storing them is database/games_database.py's job.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from utils.logging_config import get_logger

logger = get_logger("games_dat")

# No-Intro header names → SoulSync system codes. Only the systems P0
# knows are listed; anything else falls back to a slug of the header
# name so a future DAT still ingests under a stable code.
_SYSTEM_CODES = {
    "Nintendo - Super Nintendo Entertainment System": "snes",
}

_PAREN_GROUP_RE = re.compile(r"\(([^)]*)\)")
_REVISION_RE = re.compile(r"^Rev\s+(.+)$")


@dataclass
class DatRom:
    name: str
    size: int | None
    crc32: str | None
    md5: str | None
    sha1: str | None


@dataclass
class DatGame:
    name: str
    region: str | None
    revision: str | None
    roms: list[DatRom] = field(default_factory=list)


@dataclass
class DatFile:
    system_name: str
    system_code: str
    games: list[DatGame] = field(default_factory=list)


def system_code_for(header_name: str) -> str:
    """The system code for a DAT header name (slug fallback)."""
    if header_name in _SYSTEM_CODES:
        return _SYSTEM_CODES[header_name]
    slug = re.sub(r"[^a-z0-9]+", "-", header_name.lower()).strip("-")
    return slug or "unknown"


def parse_dat_name(name: str) -> tuple[str | None, str | None]:
    """Split a canonical DAT game name into (region, revision).

    No-Intro names carry their facts in parenthesised tags:
    ``Game (USA) (Rev 1)``. The first tag that is not a revision is the
    region; a ``Rev …`` tag is the revision. Other tags (language,
    edition) stay part of the name and are not interpreted here.
    """
    region: str | None = None
    revision: str | None = None
    for group in _PAREN_GROUP_RE.findall(name):
        group = group.strip()
        rev = _REVISION_RE.match(group)
        if rev:
            if revision is None:
                revision = f"Rev {rev.group(1).strip()}"
            continue
        if region is None:
            region = group
    return region, revision


def _hash_or_none(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip().lower()
    return value or None


def validate_rom_name(name: str) -> None:
    """Require a rom name to be a bare filename, or raise ValueError.

    Rom names are used as filesystem paths when verified dumps are
    filed into the library. A name with a directory component
    (``sub/rom.sfc``), a parent reference (``../rom.sfc``), or an
    absolute path must fail here, at ingest — not midway through an
    import, writing outside the library root.
    """
    if (
        not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or Path(name).name != name
        or Path(name).is_absolute()
    ):
        raise ValueError(f"DAT rom name is not a bare filename: {name!r}")


def parse_dat(path: str | Path) -> DatFile:
    """Parse one DAT XML file into a DatFile.

    Raises ValueError on a file that is not a DAT (no header name, or a
    game with no roms) — a bad DAT must fail loudly at ingest, never
    half-load a catalog.
    """
    tree = ET.parse(path)
    root = tree.getroot()
    header = root.find("header")
    system_name = ""
    if header is not None:
        name_el = header.find("name")
        if name_el is not None and name_el.text:
            system_name = name_el.text.strip()
    if not system_name:
        raise ValueError(f"{path}: not a DAT file (no header name)")

    games: list[DatGame] = []
    for game_el in root.iter("game"):
        game_name = (game_el.get("name") or "").strip()
        if not game_name:
            continue
        roms: list[DatRom] = []
        for rom_el in game_el.findall("rom"):
            size_raw = rom_el.get("size")
            rom_name = (rom_el.get("name") or "").strip()
            validate_rom_name(rom_name)
            roms.append(DatRom(
                name=rom_name,
                size=int(size_raw) if size_raw and size_raw.strip().isdigit() else None,
                crc32=_hash_or_none(rom_el.get("crc")),
                md5=_hash_or_none(rom_el.get("md5")),
                sha1=_hash_or_none(rom_el.get("sha1")),
            ))
        if not roms:
            raise ValueError(f"{path}: game {game_name!r} has no rom entries")
        region, revision = parse_dat_name(game_name)
        games.append(DatGame(name=game_name, region=region, revision=revision, roms=roms))

    if not games:
        raise ValueError(f"{path}: DAT contains no games — refusing to ingest an empty catalog")

    logger.info("Parsed DAT %s: %s, %d games", path, system_name, len(games))
    return DatFile(system_name=system_name, system_code=system_code_for(system_name), games=games)
