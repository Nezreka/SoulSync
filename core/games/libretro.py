"""libretro thumbnail packs — the zero-API art fallback (P1a).

Docs/design-games.md §3: direct-download boxart/screenshots keyed to
No-Intro names, the gap-filler behind ScreenScraper. The packs live in
the libretro-thumbnails GitHub org, one repo per system, with the
canonical rom name (extension dropped) as the file name under
Named_Boxarts / Named_Snaps / Named_Titles. No account, no key, no
quota — just a URL per (system, rom name, kind); whether the pack
actually holds that title is answered by fetching it (the art cache
treats a 404 as a miss, not an error).
"""

from __future__ import annotations

import re
from urllib.parse import quote

# System code → libretro-thumbnails repo name.
SYSTEM_REPOS = {
    "snes": "Nintendo_-_Super_Nintendo_Entertainment_System",
    "nes": "Nintendo_-_Nintendo_Entertainment_System",
    "gb": "Nintendo_-_Game_Boy",
    "gbc": "Nintendo_-_Game_Boy_Color",
    "gba": "Nintendo_-_Game_Boy_Advance",
    "n64": "Nintendo_-_Nintendo_64",
    "genesis": "Sega_-_Mega_Drive_-_Genesis",
    "psx": "Sony_-_PlayStation",
    "ps2": "Sony_-_PlayStation_2",
    "ps3": "Sony_-_PlayStation_3",
    "psp": "Sony_-_PlayStation_Portable",
    "gc": "Nintendo_-_GameCube",
    "nds": "Nintendo_-_Nintendo_DS",
    "xbox": "Microsoft_-_Xbox",
    "xbox360": "Microsoft_-_Xbox_360",
    "sms": "Sega_-_Master_System_-_Mark_III",
    "gg": "Sega_-_Game_Gear",
    "pce": "NEC_-_PC_Engine_-_TurboGrafx_16",
    "atari2600": "Atari_-_2600",
    "dc": "Sega_-_Dreamcast",
    "saturn": "Sega_-_Saturn",
    "segacd": "Sega_-_Mega-CD_-_Sega_CD",
}

# Art kind → pack folder.
CATEGORIES = {
    "boxart": "Named_Boxarts",
    "screenshot": "Named_Snaps",
    "title_screen": "Named_Titles",
}

_BASE = "https://raw.githubusercontent.com/libretro-thumbnails"

# the packs file these characters as "_" (libretro's thumbnail naming rule:
# "Ocarina of Time & Master Quest" is "Ocarina of Time _ Master Quest")
_UNSAFE_RE = re.compile(r'[&*/:`<>?\\|"]')
_REGION_RE = re.compile(r"^(?P<title>[^(]+?) \((?P<regions>[^)]*,[^)]*)\)")


def thumbnail_url(system: str, rom_name: str, kind: str) -> str | None:
    """The pack URL for one rom's art, or None when unmapped.

    ``rom_name`` is the canonical DAT rom name (``Alpha Quest
    (USA).sfc``); the pack files it under the same name with a .png
    extension. None means this system or kind has no pack mapping —
    the caller simply has no libretro fallback for it.
    """
    repo = SYSTEM_REPOS.get(system)
    category = CATEGORIES.get(kind)
    if repo is None or category is None:
        return None
    stem = rom_name.rsplit(".", 1)[0] if "." in rom_name else rom_name
    stem = _UNSAFE_RE.sub("_", stem)
    return f"{_BASE}/{repo}/master/{category}/{quote(stem + '.png', safe='')}"


def thumbnail_urls(system: str, rom_name: str, kind: str) -> list[str]:
    """The pack URLs to try for one rom's art, best first.

    The exact name first. A multi-region release the pack only files
    under its first region (``(USA, Canada)`` kept as ``(USA)``) gets
    that name as a second try. Empty when the system or kind is unmapped.
    """
    url = thumbnail_url(system, rom_name, kind)
    if url is None:
        return []
    urls = [url]
    m = _REGION_RE.match(rom_name)
    if m:
        first = m.group("regions").split(",")[0].strip()
        alt = thumbnail_url(system, f"{m.group('title')} ({first}).png", kind)
        if alt and alt not in urls:
            urls.append(alt)
    return urls
