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
from urllib.parse import quote

from core.games.systems import GameSystemSpec, system_code_for_dat_header
from utils.logging_config import get_logger

logger = get_logger("games_dat")

_PAREN_GROUP_RE = re.compile(r"\(([^)]*)\)")
_REVISION_RE = re.compile(r"^Rev\s+(.+)$")
_CMP_TOKEN_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()]+)')

LIBRETRO_RAW_BASE = "https://raw.githubusercontent.com/libretro/libretro-database/master"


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
    return system_code_for_dat_header(header_name)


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


def _tokenize_clrmamepro(text: str) -> list[str]:
    tokens: list[str] = []
    for m in _CMP_TOKEN_RE.finditer(text):
        quoted, paren, bare = m.groups()
        if quoted is not None:
            tokens.append(quoted.replace('\\"', '"').replace("\\\\", "\\"))
        elif paren is not None:
            tokens.append(paren)
        elif bare is not None:
            tokens.append(bare)
    return tokens


def _parse_clrmamepro_block(tokens: list[str], idx: int) -> tuple[list[tuple[str, object]], int]:
    """Parse key/value pairs inside a parenthesized ClrMamePro block starting after '('."""
    items: list[tuple[str, object]] = []
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if tok == ")":
            return items, idx + 1
        key = tok.lower()
        idx += 1
        if idx >= n:
            break
        if tokens[idx] == "(":
            sub, idx = _parse_clrmamepro_block(tokens, idx + 1)
            items.append((key, sub))
        elif tokens[idx] == ")":
            continue
        else:
            items.append((key, tokens[idx]))
            idx += 1
    return items, idx


def _parse_clrmamepro_dat(path: Path, raw_text: str) -> DatFile:
    """Parse a ClrMamePro text DAT (No-Intro / Redump / libretro-database)."""
    tokens = _tokenize_clrmamepro(raw_text)
    idx = 0
    n = len(tokens)
    system_name = ""
    games_by_name: dict[str, DatGame] = {}
    roms_seen: dict[str, set[str]] = {}

    while idx < n:
        key = tokens[idx].lower()
        idx += 1
        if idx < n and tokens[idx] == "(":
            block, idx = _parse_clrmamepro_block(tokens, idx + 1)
        else:
            continue

        if key == "clrmamepro":
            for bk, bv in block:
                if bk == "name" and isinstance(bv, str) and bv.strip():
                    system_name = bv.strip()
                    break
        elif key in ("game", "machine"):
            gname = ""
            rom_blocks: list[list[tuple[str, object]]] = []
            for bk, bv in block:
                if bk == "name" and isinstance(bv, str) and not gname:
                    gname = bv.strip()
                elif bk == "rom" and isinstance(bv, list):
                    rom_blocks.append(bv)
            if not gname or not rom_blocks:
                continue

            parsed_roms: list[DatRom] = []
            for rb in rom_blocks:
                fields: dict[str, str] = {}
                for rk, rv in rb:
                    if isinstance(rv, str) and rk not in fields:
                        fields[rk] = rv
                rom_name = (fields.get("name") or "").strip()
                if not rom_name:
                    continue
                try:
                    validate_rom_name(rom_name)
                except ValueError:
                    continue
                size_raw = fields.get("size")
                parsed_roms.append(DatRom(
                    name=rom_name,
                    size=int(size_raw) if size_raw and size_raw.strip().isdigit() else None,
                    crc32=_hash_or_none(fields.get("crc") or fields.get("crc32")),
                    md5=_hash_or_none(fields.get("md5")),
                    sha1=_hash_or_none(fields.get("sha1")),
                ))
            if not parsed_roms:
                continue

            existing = games_by_name.get(gname)
            if existing is None:
                region, revision = parse_dat_name(gname)
                existing = DatGame(name=gname, region=region, revision=revision, roms=[])
                games_by_name[gname] = existing
                roms_seen[gname] = set()
            seen = roms_seen[gname]
            for rom in parsed_roms:
                if rom.name not in seen:
                    seen.add(rom.name)
                    existing.roms.append(rom)

    if not system_name:
        system_name = path.stem.strip()
    if not system_name:
        raise ValueError(f"{path}: not a DAT file (no header name)")
    games = list(games_by_name.values())
    if not games:
        raise ValueError(f"{path}: DAT contains no games — refusing to ingest an empty catalog")
    logger.info("Parsed ClrMamePro DAT %s: %s, %d games", path, system_name, len(games))
    return DatFile(system_name=system_name, system_code=system_code_for(system_name), games=games)


def libretro_dat_urls(spec: GameSystemSpec) -> list[str]:
    """Candidate raw GitHub URLs in libretro-database for a system's official DAT."""
    urls: list[str] = []
    for header in spec.dat_headers:
        encoded = quote(f"{header}.dat", safe="")
        urls.append(f"{LIBRETRO_RAW_BASE}/metadat/{spec.dat_source}/{encoded}")
        urls.append(f"{LIBRETRO_RAW_BASE}/dat/{encoded}")
    return urls


def download_system_dat(
    spec: GameSystemSpec,
    dest_dir: str | Path,
    *,
    http=None,
    timeout: float = 25.0,
) -> Path:
    """Download one system's official No-Intro/Redump DAT from libretro-database."""
    import requests as _requests

    out_dir = Path(dest_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{spec.code}.dat"
    last_error = "no DAT URL succeeded"

    for url in libretro_dat_urls(spec):
        try:
            if http is not None:
                resp = http.get(url, timeout=timeout)
            else:
                resp = _requests.get(url, timeout=timeout)
            status = int(getattr(resp, "status_code", 0) or 0)
            if status != 200:
                last_error = f"HTTP {status} from {url}"
                continue
            text = resp.text if isinstance(getattr(resp, "text", None), str) else resp.content.decode("utf-8", errors="replace")
            if "rom (" not in text and "<rom " not in text:
                last_error = f"empty or unrecognized DAT from {url}"
                continue
            tmp = target.with_suffix(".dat.tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(target)
            logger.info("Downloaded %s DAT (%d bytes) from %s", spec.code, len(text), url)
            return target
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
            continue

    raise RuntimeError(f"Could not download DAT for {spec.code}: {last_error}")


def parse_dat(path: str | Path) -> DatFile:
    """Parse one DAT file (Logiqx XML or ClrMamePro text) into a DatFile.

    Raises ValueError on a file that is not a DAT (no header name, or a
    game with no roms) — a bad DAT must fail loudly at ingest, never
    half-load a catalog.
    """
    dat_path = Path(path)
    raw = dat_path.read_text(encoding="utf-8-sig", errors="replace")
    stripped = raw.lstrip()
    if stripped and not stripped.startswith("<"):
        return _parse_clrmamepro_dat(dat_path, raw)

    tree = ET.parse(dat_path)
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
