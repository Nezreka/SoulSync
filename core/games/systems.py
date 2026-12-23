"""Games system registry — cartridge and disc consoles.

Defines every supported retro system's acquisition traits so the pipeline
treats cartridge and disc systems differently by construction
(docs/design-games.md §5):

- **Cartridge systems** (No-Intro DATs): ROMs frequently travel as full
  sets. Set extraction is enabled — grab the set, extract only the wanted
  titles, clear the set per seeding rules.
- **Disc systems** (Redump DATs: PS1, PS2, PS3, Xbox, Xbox 360, GameCube,
  Dreamcast, Saturn, Sega CD, PSP): Redump full sets run to hundreds of GB to TBs, so
  single-title search is the primary path and set extraction is disabled.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MEDIA_CARTRIDGE = "cartridge"
MEDIA_DISC = "disc"

DAT_NO_INTRO = "no-intro"
DAT_REDUMP = "redump"

# Disc formats eligible for ISO -> CHD upgrade (docs/design-games.md §4 + §9).
UPGRADEABLE_DISC_EXTS = frozenset({".iso", ".bin", ".cue", ".img", ".mdf", ".gdi", ".gcm"})
PREFERRED_DISC_EXTS = frozenset({".chd", ".rvz"})

# Archive containers that may carry cartridge or single-title ROMs.
ARCHIVE_EXTS = frozenset({".zip", ".7z", ".rar"})

EXCLUDED_SYSTEM_CODES = frozenset({"xbox-one", "xbox-series"})


@dataclass(frozen=True)
class GameSystemSpec:
    code: str
    name: str
    media_kind: str
    dat_source: str
    dat_headers: tuple[str, ...]
    extensions: tuple[str, ...]
    aliases: tuple[str, ...]
    newznab_categories: tuple[int, ...] = (1000, 1090, 4050)

    @property
    def is_disc(self) -> bool:
        return self.media_kind == MEDIA_DISC

    @property
    def is_cartridge(self) -> bool:
        return self.media_kind == MEDIA_CARTRIDGE

    @property
    def allows_set_extraction(self) -> bool:
        """True only for cartridge systems; Redump disc sets are never extracted."""
        return self.media_kind == MEDIA_CARTRIDGE


SYSTEM_SPECS: tuple[GameSystemSpec, ...] = (
    # ── Cartridge / handheld systems (No-Intro) ─────────────────────────
    GameSystemSpec(
        code="nes",
        name="Nintendo Entertainment System",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=(
            "Nintendo - Nintendo Entertainment System",
            "Nintendo - Nintendo Entertainment System (Headered)",
            "Nintendo - Nintendo Entertainment System (Headerless)",
        ),
        extensions=(".nes", ".fds", ".unf", ".unif"),
        aliases=("NES", "Nintendo Entertainment System", "Famicom"),
    ),
    GameSystemSpec(
        code="snes",
        name="Super Nintendo Entertainment System",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Nintendo - Super Nintendo Entertainment System",),
        extensions=(".sfc", ".smc"),
        aliases=("SNES", "Super Nintendo", "Super Famicom"),
    ),
    GameSystemSpec(
        code="n64",
        name="Nintendo 64",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=(
            "Nintendo - Nintendo 64",
            "Nintendo - Nintendo 64 (BigEndian)",
            "Nintendo - Nintendo 64 (ByteSwapped)",
        ),
        extensions=(".z64", ".n64", ".v64"),
        aliases=("N64", "Nintendo 64"),
    ),
    GameSystemSpec(
        code="gb",
        name="Game Boy",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Nintendo - Game Boy",),
        extensions=(".gb",),
        aliases=("GB", "Game Boy", "GameBoy"),
    ),
    GameSystemSpec(
        code="gbc",
        name="Game Boy Color",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Nintendo - Game Boy Color",),
        extensions=(".gbc",),
        aliases=("GBC", "Game Boy Color"),
    ),
    GameSystemSpec(
        code="gba",
        name="Game Boy Advance",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Nintendo - Game Boy Advance",),
        extensions=(".gba",),
        aliases=("GBA", "Game Boy Advance"),
    ),
    GameSystemSpec(
        code="nds",
        name="Nintendo DS",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=(
            "Nintendo - Nintendo DS",
            "Nintendo - Nintendo DS (Decrypted)",
        ),
        extensions=(".nds",),
        aliases=("NDS", "Nintendo DS"),
        newznab_categories=(1000, 1010, 1090, 4050),
    ),
    GameSystemSpec(
        code="sms",
        name="Sega Master System",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Sega - Master System - Mark III",),
        extensions=(".sms",),
        aliases=("SMS", "Master System", "Sega Master System"),
    ),
    GameSystemSpec(
        code="genesis",
        name="Sega Genesis / Mega Drive",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Sega - Mega Drive - Genesis",),
        extensions=(".md", ".gen", ".smd", ".bin"),
        aliases=("Genesis", "Mega Drive", "Sega Genesis", "Sega Mega Drive"),
    ),
    GameSystemSpec(
        code="gg",
        name="Sega Game Gear",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Sega - Game Gear",),
        extensions=(".gg",),
        aliases=("Game Gear", "Sega Game Gear", "GG"),
    ),
    GameSystemSpec(
        code="pce",
        name="TurboGrafx-16 / PC Engine",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("NEC - PC Engine - TurboGrafx 16", "NEC - PC Engine - TurboGrafx-16"),
        extensions=(".pce",),
        aliases=("TurboGrafx-16", "PC Engine", "PCE", "TG16"),
    ),
    GameSystemSpec(
        code="atari2600",
        name="Atari 2600",
        media_kind=MEDIA_CARTRIDGE,
        dat_source=DAT_NO_INTRO,
        dat_headers=("Atari - 2600",),
        extensions=(".a26", ".bin"),
        aliases=("Atari 2600", "2600"),
    ),
    # ── Disc systems (Redump, PS2 & prior — NO full-set extraction) ────
    GameSystemSpec(
        code="psx",
        name="Sony PlayStation",
        media_kind=MEDIA_DISC,
        dat_source=DAT_REDUMP,
        dat_headers=("Sony - PlayStation",),
        extensions=(".chd", ".bin", ".cue", ".iso", ".pbp", ".img", ".ccd", ".ecm", ".mdf", ".mds"),
        aliases=("PS1", "PSX", "PlayStation", "Sony PlayStation"),
        newznab_categories=(1000, 1080, 1090, 4050),
    ),
    GameSystemSpec(
        code="ps3", name="Sony PlayStation 3", media_kind=MEDIA_DISC, dat_source=DAT_REDUMP,
        dat_headers=("Sony - PlayStation 3",), extensions=(".iso", ".pkg", ".sfb", ".sfo", ".bin", ".self", ".elf"),
        aliases=("PS3", "PlayStation 3", "Sony PlayStation 3"),
        newznab_categories=(1000, 1080, 1090, 4050),
    ),
    GameSystemSpec(
        code="xbox", name="Microsoft Xbox", media_kind=MEDIA_DISC, dat_source=DAT_REDUMP,
        dat_headers=("Microsoft - Xbox",), extensions=(".iso", ".xiso", ".chd", ".bin"),
        aliases=("Xbox", "Original Xbox", "Microsoft Xbox", "original-xbox", "microsoft-xbox"),
        newznab_categories=(1000, 1040, 1090, 4050),
    ),
    GameSystemSpec(
        code="xbox360", name="Microsoft Xbox 360", media_kind=MEDIA_DISC, dat_source=DAT_REDUMP,
        dat_headers=("Microsoft - Xbox 360",), extensions=(".iso", ".xex", ".zar", ".xcp"),
        aliases=("Xbox 360", "Xbox360", "Microsoft Xbox 360", "X360"),
        newznab_categories=(1000, 1050, 1090, 4050),
    ),
    GameSystemSpec(
        code="ps2",
        name="Sony PlayStation 2",
        media_kind=MEDIA_DISC,
        dat_source=DAT_REDUMP,
        dat_headers=("Sony - PlayStation 2",),
        extensions=(".chd", ".iso", ".bin", ".cue", ".mdf", ".mds", ".img"),
        aliases=("PS2", "PlayStation 2", "Sony PlayStation 2"),
        newznab_categories=(1000, 1080, 1090, 4050),
    ),
    GameSystemSpec(
        code="gc",
        name="Nintendo GameCube",
        media_kind=MEDIA_DISC,
        dat_source=DAT_REDUMP,
        dat_headers=("Nintendo - GameCube",),
        extensions=(".rvz", ".wia", ".gcz", ".iso", ".gcm", ".ciso", ".chd"),
        aliases=("GameCube", "GCN", "GC", "Nintendo GameCube"),
    ),
    GameSystemSpec(
        code="dc",
        name="Sega Dreamcast",
        media_kind=MEDIA_DISC,
        dat_source=DAT_REDUMP,
        dat_headers=("Sega - Dreamcast",),
        extensions=(".chd", ".gdi", ".cdi", ".bin", ".cue"),
        aliases=("Dreamcast", "Sega Dreamcast", "DC"),
    ),
    GameSystemSpec(
        code="saturn",
        name="Sega Saturn",
        media_kind=MEDIA_DISC,
        dat_source=DAT_REDUMP,
        dat_headers=("Sega - Saturn",),
        extensions=(".chd", ".bin", ".cue", ".iso", ".img", ".mdf", ".mds"),
        aliases=("Saturn", "Sega Saturn"),
    ),
    GameSystemSpec(
        code="segacd",
        name="Sega CD / Mega-CD",
        media_kind=MEDIA_DISC,
        dat_source=DAT_REDUMP,
        dat_headers=("Sega - Mega-CD - Sega CD",),
        extensions=(".chd", ".bin", ".cue", ".iso", ".img", ".mdf", ".mds"),
        aliases=("Sega CD", "Mega-CD", "Mega CD"),
    ),
    GameSystemSpec(
        code="psp",
        name="Sony PlayStation Portable",
        media_kind=MEDIA_DISC,
        dat_source=DAT_REDUMP,
        dat_headers=("Sony - PlayStation Portable",),
        extensions=(".chd", ".iso", ".cso"),
        aliases=("PSP", "PlayStation Portable"),
        newznab_categories=(1000, 1020, 1090, 4050),
    ),
)

_BY_CODE: dict[str, GameSystemSpec] = {spec.code: spec for spec in SYSTEM_SPECS}
_BY_HEADER: dict[str, GameSystemSpec] = {
    header: spec for spec in SYSTEM_SPECS for header in spec.dat_headers
}


_CODE_ALIASES: dict[str, str] = {
    "gamecube": "gc",
    "gcn": "gc",
    "dreamcast": "dc",
    "ps1": "psx",
    "megadrive": "genesis",
    "md": "genesis",
    "tg16": "pce",
    "sfc": "snes",
    "fc": "nes",
    "x360": "xbox360",
    "playstation3": "ps3",
}


def get_system_spec(code: str | None) -> GameSystemSpec | None:
    if not code:
        return None
    norm = str(code).strip().lower()
    norm = _CODE_ALIASES.get(norm, norm)
    return _BY_CODE.get(norm)


def canonical_system_code(code: str | None) -> str:
    """the catalog's own code for a console: IGDB's "gamecube" is "gc". a
    download filed under the alias looked for a "gamecube" catalog and
    failed with "No DAT catalog ingested" (Super Mario Sunshine)"""
    spec = get_system_spec(code)
    return spec.code if spec is not None else str(code or "").strip().lower()


def is_system_excluded(code: str | None) -> bool:
    if not code:
        return False
    norm = re.sub(r"[^a-z0-9]+", "-", str(code).strip().lower()).strip("-")
    return norm in EXCLUDED_SYSTEM_CODES


def is_disc_system(code: str | None) -> bool:
    spec = get_system_spec(code)
    return bool(spec and spec.is_disc)


def is_cartridge_system(code: str | None) -> bool:
    spec = get_system_spec(code)
    if spec is None:
        return not is_system_excluded(code)
    return spec.is_cartridge


def allows_set_extraction(code: str | None) -> bool:
    """Cartridge systems support full-set extraction; disc systems never do."""
    if is_system_excluded(code):
        return False
    spec = get_system_spec(code)
    if spec is None:
        return True
    return spec.allows_set_extraction


def dat_source_for(code: str | None) -> str:
    spec = get_system_spec(code)
    return spec.dat_source if spec else DAT_NO_INTRO


def system_code_for_dat_header(header_name: str) -> str:
    spec = _BY_HEADER.get(header_name.strip())
    if spec is not None:
        return spec.code
    slug = re.sub(r"[^a-z0-9]+", "-", header_name.lower()).strip("-")
    return slug or "unknown"


def valid_extensions_for(code: str | None, *, include_archives: bool = True) -> frozenset[str]:
    spec = get_system_spec(code)
    exts = set(spec.extensions) if spec else set()
    if include_archives:
        exts.update(ARCHIVE_EXTS)
    return frozenset(exts)


def search_aliases_for(code: str | None, system_name: str | None = None) -> tuple[str, ...]:
    spec = get_system_spec(code)
    if spec is not None:
        return spec.aliases
    if system_name:
        return (system_name, str(code or "").upper())
    return (str(code or "").upper(),)


def newznab_categories_for(code: str | None) -> list[int]:
    spec = get_system_spec(code)
    if spec is not None:
        return list(spec.newznab_categories)
    return [1000, 1090, 4050]
