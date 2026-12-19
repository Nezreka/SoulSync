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

import os
from collections.abc import Iterable
from pathlib import Path

from core.games.scan_filter import EXCLUDED_DIRS, is_rom_candidate_name, parse_exclusions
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
        "psp": "psp", "ps3": "ps3", "xbox": "xbox", "xbox360": "xbox360",
    },
    "romm": {
        "nes": "nes", "famicom": "nes", "snes": "snes", "sfam": "snes", "n64": "n64",
        "gb": "gb", "gbc": "gbc", "gba": "gba", "nds": "nds", "sms": "sms",
        "genesis-slash-megadrive": "genesis", "gamegear": "gg",
        "turbografx16--1": "pce", "turbografx-16-slash-pc-engine": "pce",
        "atari2600": "atari2600", "ps": "psx", "ps2": "ps2", "ngc": "gc", "dc": "dc",
        "saturn": "saturn", "segacd": "segacd", "psp": "psp",
        "ps3": "ps3", "xbox": "xbox", "xbox360": "xbox360",
    },
    "common": {
        "genesis": "genesis", "megadrive": "genesis", "md": "genesis",
        "gc": "gc", "gamecube": "gc", "ngc": "gc", "dc": "dc", "dreamcast": "dc",
        "pce": "pce", "tg16": "pce", "turbografx16": "pce", "pcengine": "pce",
        "sms": "sms", "mastersystem": "sms", "gg": "gg", "gamegear": "gg",
        "ps1": "psx", "psx": "psx", "playstation": "psx", "ps": "psx",
        "ps2": "ps2", "playstation2": "ps2", "psp": "psp",
        "ps3": "ps3", "playstation3": "ps3", "rpcs3": "ps3",
        "xbox": "xbox", "originalxbox": "xbox", "xemu": "xbox",
        "xbox360": "xbox360", "x360": "xbox360", "xenia": "xbox360",
        "segacd": "segacd", "megacd": "segacd", "sega cd": "segacd",
        "saturn": "saturn", "atari2600": "atari2600", "2600": "atari2600",
        "famicom": "nes", "superfamicom": "snes", "sfc": "snes",
    },
}

# names frontends use for consoles SoulSync can't play or catalog: shown as
# unsupported, never guessed at
KNOWN_UNSUPPORTED = frozenset({
    "xbox-one", "switch", "wii", "wiiu", "3ds", "n3ds", "vita", "psvita",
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


# what a NAS or an OS leaves in a folder: never a game, never "metadata"
# a frontend wrote, so it doesn't count at all (#2771)
_FS_METADATA_DIRS = frozenset({
    "@eadir", "#recycle", "#snapshot", "$recycle.bin", "system volume information",
    "lost+found", ".trash", ".trashes", ".spotlight-v100", ".fseventsd",
})
_FS_METADATA_FILES = frozenset({".ds_store", "thumbs.db", "desktop.ini", ".directory"})


def _fs_metadata(name: str) -> bool:
    low = name.lower()
    return (
        low.startswith(".")
        or low in _FS_METADATA_FILES
        or low in _FS_METADATA_DIRS
        or low.endswith("@synoeastream")
    )


def inventory_folder(folder: str | Path, exclusions: str | Iterable[str] | None = None) -> dict:
    """what a platform folder holds, without opening a file (#2770 #2771):
    game candidates (count and bytes, the same files a scan would hash),
    frontend metadata (gamelists, docs, artwork, media folders) and the
    sub-folders it couldn't read. NAS / OS metadata is left out entirely.
    ``content`` is games, metadata (no candidates, only metadata), empty or
    error (the folder itself can't be read)"""
    user_dirs, user_exts, _globs = parse_exclusions(exclusions)
    files = size = meta = 0
    errors: list[str] = []
    base = Path(folder)
    stack: list[tuple[Path, bool]] = [(base, False)]  # (dir, inside a media folder)
    while stack:
        current, in_media = stack.pop()
        try:
            with os.scandir(current) as entries:
                listed = list(entries)
        except OSError as err:
            rel = os.path.relpath(current, base).replace(os.sep, "/")
            errors.append(f"{'.' if rel == '.' else rel}: {err.strerror or 'cannot be read'}")
            continue
        for entry in listed:
            name = entry.name
            if _fs_metadata(name):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            if is_dir:
                low = name.lower()
                if low in user_dirs:
                    continue
                stack.append((Path(entry.path), in_media or low in EXCLUDED_DIRS))
                continue
            if in_media or not is_rom_candidate_name(name, user_exts):
                meta += 1
                continue
            files += 1
            try:
                size += entry.stat().st_size
            except OSError:
                pass
    if errors and errors[0].startswith(".:"):
        content = "error"
    elif files:
        content = "games"
    elif meta:
        content = "metadata"
    else:
        content = "empty"
    return {"files": files, "bytes": size, "meta_files": meta, "content": content, "errors": errors[:20]}


def platform_base(root: str | Path) -> Path:
    """the folder holding the platform folders: root, or root/roms"""
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"not a folder: {root}")
    if (base / "roms").is_dir():
        base = base / "roms"
    return base


def detect_platforms(
    root: str | Path,
    overrides: dict[str, str] | None = None,
    *,
    inventory: bool = False,
    exclusions: str | Iterable[str] | None = None,
) -> dict:
    """the platform folders directly under ``root`` (or under root/roms).
    ``inventory`` also counts each folder's game candidates, their size and
    its metadata files (no hashing)"""
    base = platform_base(root)
    try:
        children = sorted(base.iterdir(), key=lambda p: p.name.lower())
    except OSError as err:
        raise ValueError(f"can't read {base}: {err.strerror or err}") from err
    folders = []
    for child in children:
        if child.name.startswith(("@", "#")) or _fs_metadata(child.name):
            continue
        try:
            if not child.is_dir():
                continue
        except OSError:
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
        row = {
            "folder": child.name,
            "path": str(child),
            "system": code,
            "options": options,
            "state": state,
            "chosen": chosen,
        }
        if inventory:
            row.update(inventory_folder(child, exclusions))
        folders.append(row)
    return {
        "root": str(base),
        "folders": folders,
        "systems": sorted({f["system"] for f in folders if f["system"]}),
    }
