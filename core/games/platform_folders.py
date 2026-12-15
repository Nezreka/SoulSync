"""Platform folder names other frontends use, mapped to SoulSync consoles
(#2740 #2742).

A Batocera, RomM or EmulationStation collection is ``roms/<platform>/``,
and the folder names differ from SoulSync's codes (megadrive for genesis,
gamecube or gc, dreamcast or dc). ``detect_platforms`` looks at a library
root's folders and says which console each one is, which are ambiguous,
and which SoulSync doesn't support, so DAT catalogs can be synced for what
the library holds and folders can be scanned without renaming anything.
A user's own per-folder choice always wins over the presets.
"""

from __future__ import annotations

from pathlib import Path

from core.games.systems import SYSTEM_SPECS

# folder name -> SoulSync code. Batocera's names first, then RomM's (igdb
# slugs) and common EmulationStation / RetroArch spellings
PRESETS: dict[str, dict[str, str]] = {
    "batocera": {
        "nes": "nes", "fds": "nes", "snes": "snes", "sfc": "snes", "n64": "n64",
        "gb": "gb", "gbc": "gbc", "gba": "gba", "nds": "nds",
        "mastersystem": "sms", "megadrive": "genesis", "gamegear": "gg",
        "pcengine": "pce", "atari2600": "atari2600", "psx": "psx", "ps2": "ps2",
        "gamecube": "gc", "dreamcast": "dc", "saturn": "saturn", "segacd": "segacd",
        "psp": "psp",
    },
    "romm": {
        "nes": "nes", "famicom": "nes", "snes": "snes", "sfam": "snes", "n64": "n64",
        "gb": "gb", "gbc": "gbc", "gba": "gba", "nds": "nds", "sms": "sms",
        "genesis-slash-megadrive": "genesis", "gamegear": "gg",
        "turbografx16--1": "pce", "turbografx-16-slash-pc-engine": "pce",
        "atari2600": "atari2600", "ps": "psx", "ps2": "ps2", "ngc": "gc", "dc": "dc",
        "saturn": "saturn", "segacd": "segacd", "psp": "psp",
    },
    "common": {
        "genesis": "genesis", "megadrive": "genesis", "md": "genesis",
        "gc": "gc", "gamecube": "gc", "ngc": "gc", "dc": "dc", "dreamcast": "dc",
        "pce": "pce", "tg16": "pce", "turbografx16": "pce", "pcengine": "pce",
        "sms": "sms", "mastersystem": "sms", "gg": "gg", "gamegear": "gg",
        "ps1": "psx", "psx": "psx", "playstation": "psx", "ps": "psx",
        "ps2": "ps2", "playstation2": "ps2", "psp": "psp",
        "segacd": "segacd", "megacd": "segacd", "sega cd": "segacd",
        "saturn": "saturn", "atari2600": "atari2600", "2600": "atari2600",
        "famicom": "nes", "superfamicom": "snes", "sfc": "snes",
    },
}

# names frontends use for consoles SoulSync can't play or catalog: shown as
# unsupported, never guessed at
KNOWN_UNSUPPORTED = frozenset({
    "xbox", "xbox360", "ps3", "switch", "wii", "wiiu", "3ds", "n3ds", "vita", "psvita",
    "arcade", "mame", "fbneo", "neogeo", "amiga", "c64", "dos", "scummvm", "ports",
    "32x", "sega32x", "virtualboy", "ngp", "ngpc", "wonderswan", "wonderswancolor",
    "atari7800", "atari5200", "lynx", "jaguar", "3do", "msx", "zxspectrum",
})


def _norm(name: str) -> str:
    return name.strip().lower()


def guess_system(folder_name: str, overrides: dict[str, str] | None = None) -> tuple[str | None, list[str]]:
    """(the console, or None; every console the name could mean). a user's
    override wins; a name that maps to two consoles is left for the user"""
    name = _norm(folder_name)
    if overrides and name in {_norm(k) for k in overrides}:
        code = next(v for k, v in overrides.items() if _norm(k) == name)
        return (code or None), ([code] if code else [])
    codes = {spec.code for spec in SYSTEM_SPECS}
    hits: set[str] = set()
    if name in codes:
        hits.add(name)
    for table in PRESETS.values():
        if name in table:
            hits.add(table[name])
    for spec in SYSTEM_SPECS:
        if name in {_norm(a) for a in spec.aliases}:
            hits.add(spec.code)
    ordered = sorted(hits)
    return (ordered[0] if len(ordered) == 1 else None), ordered


def detect_platforms(root: str | Path, overrides: dict[str, str] | None = None) -> dict:
    """the platform folders directly under ``root`` (or under root/roms)"""
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"not a folder: {root}")
    if (base / "roms").is_dir():
        base = base / "roms"
    folders = []
    for child in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith((".", "@", "#")):
            continue
        code, options = guess_system(child.name, overrides)
        chosen = overrides is not None and _norm(child.name) in {_norm(k) for k in overrides}
        if chosen and not code:
            state = "skipped"
        elif code:
            state = "mapped"
        elif len(options) > 1:
            state = "ambiguous"
        elif _norm(child.name) in KNOWN_UNSUPPORTED:
            state = "unsupported"
        else:
            state = "unknown"
        folders.append({
            "folder": child.name,
            "path": str(child),
            "system": code,
            "options": options,
            "state": state,
            "chosen": chosen,
        })
    return {
        "root": str(base),
        "folders": folders,
        "systems": sorted({f["system"] for f in folders if f["system"]}),
    }
