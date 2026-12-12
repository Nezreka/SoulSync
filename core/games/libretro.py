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
}

# Art kind → pack folder.
CATEGORIES = {
    "boxart": "Named_Boxarts",
    "screenshot": "Named_Snaps",
    "title_screen": "Named_Titles",
}

_BASE = "https://raw.githubusercontent.com/libretro-thumbnails"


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
    return f"{_BASE}/{repo}/master/{category}/{quote(stem + '.png', safe='')}"
