"""The settings each emulator core runs with (libretro "core options").

The game host answers a core's GET_VARIABLE from a JSON file the server
writes per session. What goes in it:

  - the renderer: prefer Vulkan on newer systems when the driver is ready
  - the internal resolution, matched to the stream (Enhanced 3D graphics): a
    PS2 drawn at 2x for a 1080p stream, a PS1 at 3x
  - the console's start-up intro, on or off (Console start-up intro)
  - a memory card per game (PS2, Dreamcast, Sega CD), in the player's own
    saves, not one for all games (core/games/console_memory.py)
  - fixes that only make a game look better (PS1 PGXP: no wobbling polygons)

Keys and values are never guessed into the file: the host lists what a core
declares (``--list-options``), that list is cached beside the core, and only
an override the core declared, with a value it offers, is sent. A core
version that renames an option just doesn't get that override. A core that
couldn't be listed gets the memory card per game and the admin's settings: a
session without them ran on the shared card, and the game's saves were gone.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from core.games import console_memory
from utils.logging_config import get_logger

logger = get_logger("games_core_options")

#: a new core's very first load took a busy disk over a minute. any later one
#: takes a third of a second
LIST_TIMEOUT_S = 120.0

# the stream's height -> each core's internal resolution, best first. a list
# because a core may spell a value differently between versions; the first
# one the core offers is used
_RESOLUTION = {
    "swanstation": {
        "swanstation_GPU_ResolutionScale": {720: ["2"], 1080: ["3"], 1440: ["4"]},
    },
    "lrps2": {
        "pcsx2_upscale_multiplier": {720: ["2x"], 1080: ["2x"], 1440: ["4x", "3x"]},
    },
    "mupen64plus_next": {
        "mupen64plus-43screensize": {720: ["960x720"], 1080: ["1440x1080"], 1440: ["1920x1440"]},
        "mupen64plus-169screensize": {720: ["1280x720"], 1080: ["1920x1080"], 1440: ["2560x1440"]},
    },
    "flycast": {
        "flycast_internal_resolution": {720: ["960x720"], 1080: ["1440x1080"], 1440: ["1920x1440"]},
        "reicast_internal_resolution": {720: ["960x720"], 1080: ["1440x1080"], 1440: ["1920x1440"]},
    },
    "ppsspp": {
        "ppsspp_internal_resolution": {720: ["1440x816", "960x544"], 1080: ["1920x1088"], 1440: ["2400x1360"]},
    },
    "dolphin": {
        "dolphin_efb_scale": {720: ["x2", "2"], 1080: ["x3", "3"], 1440: ["x4", "4"]},
    },
}

# always: the renderer the host can give, and fixes with no downside
_ALWAYS = {
    "rpcs3": {"rpcs3_renderer": ["Vulkan", "OpenGL"], "rpcs3_resolution_scale": ["100"]},
    "xemu": {"xemu_renderer": ["Vulkan", "OpenGL"]},
    "xenia_edge": {
        "xenia_graphics_api": ["Vulkan"],
        "xenia_draw_resolution_scale": ["1x", "1"],
        "xenia_internal_display_resolution": ["1280x720"],
    },
    "swanstation": {
        "swanstation_GPU_Renderer": ["OpenGL"],
        "swanstation_GPU_TrueColor": ["true"],
    },
    "lrps2": {
        "pcsx2_renderer": ["OpenGL"],
    },
    "mupen64plus_next": {
        "mupen64plus-rdp-plugin": ["gliden64"],
    },
    "flycast": {},
    "ppsspp": {
        "ppsspp_backend": ["opengl"],
    },
    "dolphin": {
        "dolphin_renderer": ["Hardware", "OGL"],
    },
}

# only with Enhanced 3D graphics: PS1 geometry corrected (PGXP)
_ENHANCED = {
    "swanstation": {
        "swanstation_GPU_PGXPEnable": ["true"],
    },
}

# the console's own start-up intro: (key, value that shows it, value that skips it)
_INTRO = {
    "swanstation": ("swanstation_BIOS_PatchFastBoot", "false", "true"),
    "lrps2": ("pcsx2_fastboot", "disabled", "enabled"),
}


def _cache_path(core_path: Path) -> Path:
    return core_path.with_name(core_path.stem + ".options.json")


def declared_options(core_path: str | Path, *, system_dir: str | Path | None = None) -> dict[str, list[str]] | None:
    """describe_options as {key: [values]}, None when the host can't say"""
    listed = describe_options(core_path, system_dir=system_dir)
    return None if listed is None else {o["key"]: o["values"] for o in listed}


def checked(listed: list[dict[str, Any]], wanted: Any) -> dict[str, str]:
    """an admin's own settings for a core: keys it has, values it offers.
    one left at the core's own default isn't kept. raises ValueError"""
    if not isinstance(wanted, dict):
        raise ValueError("settings are {name: value}")
    by_key = {o["key"]: o for o in listed}
    out: dict[str, str] = {}
    for key, value in wanted.items():
        if value is None or value == "":
            continue
        option = by_key.get(str(key))
        if option is None:
            raise ValueError(f"this core has no setting called {key!r}")
        if str(value) not in option["values"]:
            raise ValueError(f"{option['label'] or key} can't be {value!r}")
        out[str(key)] = str(value)
    return out


def still_offered(declared: dict[str, list[str]] | None, saved: dict[str, str]) -> dict[str, str]:
    """the saved settings this core version still has: another version may
    have dropped one or renamed its values, and a game must still start. all
    of them when it couldn't be listed: they were checked as they were saved"""
    if declared is None:
        return dict(saved)
    return {k: v for k, v in saved.items() if v in declared.get(k, ())}


def read_ahead(core_path: str | Path) -> None:
    """a new core's settings, read now instead of while its first player waits"""
    threading.Thread(target=describe_options, args=(core_path,), name="CoreSettings", daemon=True).start()


def describe_options(core_path: str | Path, *, system_dir: str | Path | None = None) -> list[dict[str, Any]] | None:
    """[{key, label, default, values}] the core declares, cached beside it until
    the core file changes; None when the game host can't say (not installed, an old
    build without --list-options, a core that won't load)."""
    from core.games.emu_host import resolve_emu_host_binary

    core = Path(core_path)
    if not core.is_file():
        return None
    try:
        stat = core.stat()
    except OSError:
        return None
    stamp = f"{stat.st_size}:{int(stat.st_mtime)}"
    cache = _cache_path(core)
    try:
        cached = json.loads(cache.read_text(encoding="utf-8"))
        if cached.get("stamp") == stamp and isinstance(cached.get("listed"), list):
            return cached["listed"]
    except (OSError, ValueError):
        pass

    binary = resolve_emu_host_binary()
    if binary is None:
        return None
    cmd = [str(binary), "--list-options", "--core", str(core)]
    if system_dir:
        cmd += ["--system-dir", str(system_dir)]
    try:
        done = subprocess.run(
            cmd,
            # an older host without --list-options would start a session and wait on stdin
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=LIST_TIMEOUT_S,
            cwd=str(binary.resolve().parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Couldn't list %s's options: %s", core.name, exc)
        return None
    first = (done.stdout or "").splitlines()[0] if done.stdout else ""
    try:
        answer = json.loads(first)
    except ValueError:
        # a host from before --list-options starts a session instead and says ready
        return None
    if not isinstance(answer, dict) or not answer.get("ok") or not isinstance(answer.get("options"), list):
        return None
    listed = [
        {"key": str(o["key"]), "label": str(o.get("label") or ""), "default": str(o.get("default") or ""),
         "values": [str(v) for v in (o.get("values") or [])]}
        for o in answer["options"]
        if isinstance(o, dict) and o.get("key")
    ]
    try:
        cache.write_text(json.dumps({"stamp": stamp, "listed": listed}), encoding="utf-8")
    except OSError:
        pass  # read again next time
    return listed


def _pick(declared: dict[str, list[str]], key: str, candidates: list[str]) -> str | None:
    """the first candidate the core offers for key (exact, else a value that
    starts with it: dolphin's "x3 (1920x1584)"), or None"""
    values = declared.get(key)
    if values is None:
        return None
    if not values:
        return None
    for want in candidates:
        if want in values:
            return want
    for want in candidates:
        for have in values:
            if have.lower().startswith(want.lower()):
                return have
    return None


def overrides_for(
    core_id: str,
    declared: dict[str, list[str]] | None,
    *,
    stream_height: int,
    enhanced: bool,
    intro: bool,
    vulkan: bool = True,
    lrps2_vulkan: bool = False,
) -> dict[str, str]:
    """the options file for one session of core_id: only keys and values
    the core declared"""
    own_saves = console_memory.settings(core_id)
    if declared is None:
        return own_saves
    out: dict[str, str] = {}

    def put(key: str, candidates: list[str]) -> None:
        value = _pick(declared, key, candidates)
        if value is not None:
            out[key] = value

    for key, candidates in _ALWAYS.get(core_id, {}).items():
        if key in {"rpcs3_renderer", "xemu_renderer"} and not vulkan:
            candidates = ["OpenGL"]
        if key == "pcsx2_renderer" and vulkan and lrps2_vulkan:
            candidates = ["Vulkan", "OpenGL"]
        put(key, candidates)
    for key, value in own_saves.items():
        put(key, [value])
    if enhanced:
        for key, by_height in _RESOLUTION.get(core_id, {}).items():
            put(key, by_height.get(stream_height) or by_height[1080])
        for key, candidates in _ENHANCED.get(core_id, {}).items():
            put(key, candidates)
    if core_id in _INTRO:
        key, show, skip = _INTRO[core_id]
        put(key, [show if intro else skip])
    return out
