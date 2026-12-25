"""Emulator Cores Manager — one-click user downloads, zero bundled cores (§12).

Settled rules (docs/design-games.md §2, §12):
- **SoulSync ships ZERO emulator cores** (not even OSI-clean ones).
- Nothing downloads silently at first launch; users click Install/Update in
  Games Settings (the yt-dlp pattern), fetching from the libretro buildbot
  into persistent ``cores_folder`` (default ``config/cores``).
- Every supported core carries an audited license label, Tier classification
  (``tier1`` vs ``tier2``), architecture floor (``x86_64`` for ``lrps2``),
  and Run-Ahead serialization metadata.
- Every installed core stores its SHA-256 ``version_hash`` so save states
  are strictly version-tagged (§7).
"""

from __future__ import annotations

import json
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from core.games import core_versions as V
from core.games.settings import GamesSettings
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_cores")

BUILDBOT_BASE = "https://buildbot.libretro.com/nightly"


class CoreNotInstalledError(RuntimeError):
    """Raised when launching a game whose emulator core is not yet installed."""

    def __init__(self, system_code: str, core_id: str, message: str):
        super().__init__(message)
        self.system_code = system_code
        self.core_id = core_id


@dataclass(frozen=True)
class CoreSpec:
    core_id: str
    display_name: str
    system_codes: tuple[str, ...]
    tier: str  # "tier1" | "tier2"
    license: str
    osi_approved: bool
    arch_floor: str = "any"  # "any" | "x86_64"
    supports_run_ahead: bool = True
    default_run_ahead_frames: int = 1
    # the core's own setting for running ahead. its states aren't exact, so the
    # game host can't do it from outside: the game's picture stays black
    own_run_ahead: str = ""
    libretro_stem: str = ""
    notes: str = ""
    # draws through OpenGL / Vulkan (RETRO_ENVIRONMENT_SET_HW_RENDER), never
    # into a plain framebuffer: it needs a game host with 3D rendering
    renders_3d: bool = False
    # "required": won't start without a Vulkan game host; "preferred": uses
    # Vulkan when the host has it, OpenGL otherwise; "": never asks
    vulkan: str = ""


CORE_CATALOG: tuple[CoreSpec, ...] = (
    CoreSpec(
        core_id="bsnes",
        display_name="bsnes (Accurate SNES)",
        system_codes=("snes",),
        tier="tier1",
        license="GPL-3.0",
        osi_approved=True,
        supports_run_ahead=True,
        default_run_ahead_frames=2,
        own_run_ahead="bsnes_run_ahead_frames",
        libretro_stem="bsnes_libretro",
    ),
    CoreSpec(
        core_id="snes9x",
        display_name="Snes9x (SNES)",
        system_codes=("snes",),
        tier="tier1",
        license="Non-Commercial (Snes9x)",
        osi_approved=False,
        supports_run_ahead=True,
        default_run_ahead_frames=2,
        libretro_stem="snes9x_libretro",
        notes="Non-commercial license; dynamic dlopen only, user-downloaded.",
    ),
    CoreSpec(
        core_id="fceumm",
        display_name="FCEUmm (NES)",
        system_codes=("nes",),
        tier="tier1",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=True,
        default_run_ahead_frames=1,
        libretro_stem="fceumm_libretro",
    ),
    CoreSpec(
        core_id="mupen64plus_next",
        display_name="Mupen64Plus-Next (N64)",
        system_codes=("n64",),
        tier="tier1",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="mupen64plus_next_libretro",
        renders_3d=True,
    ),
    CoreSpec(
        core_id="gambatte",
        display_name="Gambatte (GB / GBC)",
        system_codes=("gb", "gbc"),
        tier="tier1",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=True,
        default_run_ahead_frames=1,
        libretro_stem="gambatte_libretro",
    ),
    CoreSpec(
        core_id="mgba",
        display_name="mGBA (GBA / GB / GBC)",
        system_codes=("gba", "gb", "gbc"),
        tier="tier1",
        license="MPL-2.0",
        osi_approved=True,
        supports_run_ahead=True,
        default_run_ahead_frames=1,
        libretro_stem="mgba_libretro",
    ),
    CoreSpec(
        core_id="melonds",
        display_name="melonDS (Nintendo DS)",
        system_codes=("nds",),
        tier="tier1",
        license="GPL-3.0",
        osi_approved=True,
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="melonds_libretro",
    ),
    CoreSpec(
        core_id="genesis_plus_gx",
        display_name="Genesis Plus GX (Genesis / SMS / GG / Sega CD)",
        system_codes=("genesis", "sms", "gg", "segacd"),
        tier="tier1",
        license="Non-Commercial (Genesis Plus GX)",
        osi_approved=False,
        supports_run_ahead=True,
        default_run_ahead_frames=1,
        libretro_stem="genesis_plus_gx_libretro",
        notes="Non-commercial license; dynamic dlopen only, user-downloaded.",
    ),
    CoreSpec(
        core_id="beetle_pce_fast",
        display_name="Beetle PCE Fast (TurboGrafx-16 / PC Engine)",
        system_codes=("pce",),
        tier="tier1",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=True,
        default_run_ahead_frames=1,
        libretro_stem="mednafen_pce_fast_libretro",
    ),
    CoreSpec(
        core_id="stella",
        display_name="Stella (Atari 2600)",
        system_codes=("atari2600",),
        tier="tier1",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=True,
        default_run_ahead_frames=1,
        libretro_stem="stella_libretro",
    ),
    CoreSpec(
        core_id="swanstation",
        display_name="SwanStation (PlayStation)",
        system_codes=("psx",),
        tier="tier1",
        license="GPL-3.0",
        osi_approved=True,
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="swanstation_libretro",
    ),
    CoreSpec(
        core_id="beetle_saturn",
        display_name="Beetle Saturn (Sega Saturn)",
        system_codes=("saturn",),
        tier="tier1",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="mednafen_saturn_libretro",
    ),
    CoreSpec(
        core_id="ppsspp",
        display_name="PPSSPP (PlayStation Portable)",
        system_codes=("psp",),
        tier="tier2",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="ppsspp_libretro",
        renders_3d=True,
    ),
    CoreSpec(
        core_id="flycast",
        display_name="Flycast (Dreamcast)",
        system_codes=("dc",),
        tier="tier2",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="flycast_libretro",
        renders_3d=True,
    ),
    CoreSpec(
        core_id="dolphin",
        display_name="Dolphin (GameCube)",
        system_codes=("gc",),
        tier="tier2",
        license="GPL-2.0",
        osi_approved=True,
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="dolphin_libretro",
        renders_3d=True,
    ),
    CoreSpec(
        core_id="rpcs3", display_name="RPCS3", system_codes=("ps3",),
        tier="tier2", license="GPL-2.0", osi_approved=True, arch_floor="x86_64",
        supports_run_ahead=False, default_run_ahead_frames=0, renders_3d=True,
        libretro_stem="rpcs3_libretro", notes="PS3UPDAT.PUP required. Vulkan or OpenGL 4.5.",
        vulkan="preferred",
    ),
    CoreSpec(
        core_id="xemu", display_name="xemu", system_codes=("xbox",),
        tier="tier2", license="GPL-2.0", osi_approved=True, arch_floor="x86_64",
        supports_run_ahead=False, default_run_ahead_frames=0, renders_3d=True,
        libretro_stem="xemu_libretro", notes="Experimental. Requires MCPX and flash ROM.",
        vulkan="preferred",
    ),
    CoreSpec(
        core_id="xenia_edge", display_name="Xenia Edge", system_codes=("xbox360",),
        tier="tier2", license="BSD", osi_approved=True, arch_floor="x86_64",
        supports_run_ahead=False, default_run_ahead_frames=0, renders_3d=True,
        libretro_stem="xenia_edge_libretro", notes="Vulkan 1.1 required. No firmware required.",
        vulkan="required",
    ),
    CoreSpec(
        core_id="lrps2",
        display_name="LRPS2 (PlayStation 2 — x86-64 Vulkan)",
        system_codes=("ps2",),
        tier="tier2",
        license="GPL-3.0",
        osi_approved=True,
        arch_floor="x86_64",
        supports_run_ahead=False,
        default_run_ahead_frames=0,
        libretro_stem="pcsx2_libretro",
        notes="x86-64 only; requires headless Vulkan GPU (ParaLLEl-GS) per §12.",
        renders_3d=True,
    ),
)

_CORES_BY_ID: dict[str, CoreSpec] = {c.core_id: c for c in CORE_CATALOG}


def host_platform_key() -> tuple[str, str, str]:
    """Return ``(os_segment, arch_segment, shared_ext)`` for libretro buildbot."""
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        arch = "x86_64"
    elif machine in ("aarch64", "arm64"):
        arch = "aarch64"
    else:
        arch = machine or "x86_64"

    if sys_name == "windows":
        return "windows", arch, ".dll"
    if sys_name == "darwin":
        return "apple/osx", arch, ".dylib"
    return "linux", arch, ".so"


def buildbot_url_for(spec: CoreSpec) -> str:
    os_seg, arch, ext = host_platform_key()
    return f"{BUILDBOT_BASE}/{os_seg}/{arch}/latest/{spec.libretro_stem}{ext}.zip"


def get_core_spec(core_id: str) -> CoreSpec | None:
    return _CORES_BY_ID.get(str(core_id or "").strip().lower())


def default_core_for_system(system_code: str) -> CoreSpec | None:
    code = str(system_code or "").strip().lower()
    for spec in CORE_CATALOG:
        if code in spec.system_codes:
            return spec
    return None


def arch_supported(spec: CoreSpec, *, machine: str | None = None) -> bool:
    if spec.arch_floor == "any":
        return True
    m = (machine or platform.machine() or "").lower()
    return m in ("x86_64", "amd64")


def _settings_of(raw: Any) -> dict[str, str]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


class GamesCoreManager:
    """Manages user-downloaded libretro cores and per-game core overrides."""

    def __init__(
        self,
        db: GamesDatabase,
        settings: GamesSettings,
        *,
        cores_dir: str | Path | None = None,
        http=None,
    ):
        self.db = db
        self.settings = settings
        self._cores_dir = Path(cores_dir) if cores_dir else None
        self._http = http or requests

    @property
    def cores_dir(self) -> Path:
        if self._cores_dir is not None:
            return self._cores_dir
        configured = self.settings.cores_folder
        return Path(configured) if configured else Path("config/cores")

    def _installed_map(self) -> dict[str, dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM game_cores").fetchall()
        return {str(r["core_id"]): dict(r) for r in rows}

    def list_cores(
        self, *, system: str | None = None, machine: str | None = None,
        host_vulkan: bool | None = None,
    ) -> list[dict[str, Any]]:
        installed = self._installed_map()
        out: list[dict[str, Any]] = []
        specs = [s for s in CORE_CATALOG if not system or system.lower() in s.system_codes]
        # the game host says whether it renders through Vulkan (caps
        # hw_render): asked once, and only when a listed core cares
        if host_vulkan is None and any(s.vulkan for s in specs):
            from core.games.emu_host import host_vulkan_cached

            host_vulkan = host_vulkan_cached()
        for spec in specs:
            row = installed.get(spec.core_id)
            path_ok = bool(row and row.get("installed_path") and Path(row["installed_path"]).is_file())
            if path_ok and row and row.get("update_available"):
                status = "update_available"
            elif path_ok:
                status = "installed"
            else:
                status = "missing"
            out.append({
                "core_id": spec.core_id,
                "display_name": spec.display_name,
                "systems": list(spec.system_codes),
                "tier": spec.tier,
                "license": spec.license,
                "osi_approved": spec.osi_approved,
                "arch_floor": spec.arch_floor,
                "arch_supported": arch_supported(spec, machine=machine),
                "supports_run_ahead": spec.supports_run_ahead,
                "default_run_ahead_frames": spec.default_run_ahead_frames,
                "notes": spec.notes,
                "status": status,
                "version_hash": row["version_hash"] if (row and path_ok) else None,
                "serialization_verified": bool(row["serialization_verified"]) if (row and path_ok) else False,
                "installed_at": row["installed_at"] if (row and path_ok) else None,
                "size_bytes": Path(row["installed_path"]).stat().st_size if (row and path_ok) else None,
                "vulkan": spec.vulkan or None,
                "host_vulkan": bool(host_vulkan) if spec.vulkan else None,
            })
        return out

    def install_core(
        self,
        core_id: str,
        *,
        machine: str | None = None,
    ) -> dict[str, Any]:
        """Download and install/update one libretro core into ``cores_dir``."""
        spec = get_core_spec(core_id)
        if spec is None:
            raise ValueError(f"unknown core: {core_id!r}")
        if not arch_supported(spec, machine=machine):
            raise ValueError(
                f"core {spec.core_id!r} requires {spec.arch_floor} server architecture"
            )

        resp = self._http.get(buildbot_url_for(spec), timeout=60)
        resp.raise_for_status()
        payload = resp.content
        if not payload:
            raise ValueError(f"empty response downloading {spec.core_id}")
        try:
            library = V.checked_library(V.library_in(payload, spec))
        except ValueError as exc:
            # an error page or half a file would have become everyone's default
            raise ValueError(f"The download of {spec.display_name} isn't a core this server can run: {exc}") from exc
        # its own folder, never over the one before: a game held to that one
        # keeps it, and so do the save states made on it
        V.add(self, spec, library, source="latest",
              label=V.built_on(getattr(resp, "headers", None)), make_default=True)
        return next(c for c in self.list_cores(machine=machine) if c["core_id"] == spec.core_id)

    def remove_core(self, core_id: str) -> bool:
        installed = self._installed_map()
        row = installed.get(core_id)
        if row is None:
            return False
        V.remove_all(self, core_id)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM game_cores WHERE core_id = ?", (core_id,))
            conn.commit()
        return True

    def get_installed_core(self, core_id: str) -> dict[str, Any] | None:
        row = self._installed_map().get(core_id)
        if not row or not row.get("installed_path"):
            return None
        if not Path(row["installed_path"]).is_file():
            return None
        return row

    def get_game_override(self, game_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_overrides WHERE game_id = ?", (int(game_id),)
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["run_ahead_second_instance"] = bool(d.get("run_ahead_second_instance"))
        d["core_settings"] = _settings_of(d.pop("core_settings_json", None))
        return d

    # ── an emulator's own settings ──

    def core_settings(self, core_id: str) -> dict[str, str]:
        """the admin's settings for every game on this core"""
        with self.db.connect() as conn:
            row = conn.execute("SELECT settings_json FROM game_core_settings WHERE core_id = ?", (core_id,)).fetchone()
        return _settings_of(row[0] if row else None)

    def save_core_settings(self, core_id: str, settings: dict[str, str]) -> None:
        with self.db.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO game_core_settings (core_id, settings_json) VALUES (?, ?)",
                         (core_id, json.dumps(settings, sort_keys=True)))
            conn.commit()

    def set_game_override(self, game_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        if self.db.get_game(game_id) is None:
            raise ValueError(f"game {game_id} not found")
        # what isn't sent stays as it is: the core picker knows nothing of the
        # settings, and must not clear them
        before = self.get_game_override(game_id) or {}
        if "core_id" in fields and "core_version_hash" not in fields and (fields["core_id"] or None) != before.get("core_id"):
            # another emulator: a version and settings of the last one mean nothing to it
            fields = {"core_version_hash": None, "core_settings": {}, **fields}
        fields = {**{k: before.get(k) for k in ("core_id", "run_ahead_frames", "run_ahead_second_instance",
                                                "crt_shader", "core_version_hash", "core_settings")}, **fields}
        core_id = fields.get("core_id")
        if core_id is not None and core_id != "":
            if get_core_spec(str(core_id)) is None:
                raise ValueError(f"unknown core: {core_id!r}")
        else:
            core_id = None

        ra_raw = fields.get("run_ahead_frames")
        ra_frames = None if ra_raw in (None, "") else max(0, min(4, int(ra_raw)))
        second = 1 if fields.get("run_ahead_second_instance") else 0
        shader = str(fields.get("crt_shader") or "integer").strip().lower()
        if shader not in ("integer", "sharp_bilinear", "subtle_scanlines", "none"):
            shader = "integer"

        version = fields.get("core_version_hash") or None
        if version is not None:
            held = V.one(self, str(version))
            if held is None:
                raise ValueError("That version isn't installed any more.")
            core_id = held["core_id"]       # a version names its emulator
        settings = fields.get("core_settings") or {}

        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_overrides "
                "(game_id, core_id, run_ahead_frames, run_ahead_second_instance, crt_shader, "
                "core_version_hash, core_settings_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(game_id) DO UPDATE SET "
                "core_id = excluded.core_id, "
                "run_ahead_frames = excluded.run_ahead_frames, "
                "run_ahead_second_instance = excluded.run_ahead_second_instance, "
                "crt_shader = excluded.crt_shader, "
                "core_version_hash = excluded.core_version_hash, "
                "core_settings_json = excluded.core_settings_json, "
                "updated_at = CURRENT_TIMESTAMP",
                (int(game_id), core_id, ra_frames, second, shader, version,
                 json.dumps(settings, sort_keys=True) if settings else None),
            )
            conn.commit()
        return self.get_game_override(game_id) or {}

    def resolve_core_for_game(self, game_id: int, system_code: str) -> dict[str, Any]:
        """Resolve and require an installed core for ``game_id`` / ``system_code``."""
        override = self.get_game_override(game_id)
        chosen_id = (override or {}).get("core_id")
        if not chosen_id:
            spec = default_core_for_system(system_code)
            if spec is None:
                raise CoreNotInstalledError(
                    system_code, "", f"No emulator core is registered for system {system_code!r}."
                )
            chosen_id = spec.core_id
        spec = get_core_spec(chosen_id)
        if spec is None:
            raise CoreNotInstalledError(system_code, chosen_id, f"Unknown core {chosen_id!r}.")
        installed = self.get_installed_core(chosen_id)
        if installed is None:
            raise CoreNotInstalledError(
                system_code,
                chosen_id,
                f"Emulator core {spec.display_name} is not installed. Download it in Games Settings → Emulator Cores.",
            )
        held = (override or {}).get("core_version_hash")
        if held:
            version = V.one(self, held, spec.core_id)
            if version is None:
                logger.warning("game %s is held to a version of %s that isn't installed: using the default",
                               game_id, spec.core_id)
            else:
                installed = {**installed, "installed_path": version["installed_path"], "version_hash": held}
        return {
            "spec": spec,
            # what the admin set for the emulator, then for this game
            "settings": {**self.core_settings(spec.core_id), **((override or {}).get("core_settings") or {})},
            "installed_path": installed["installed_path"],
            "version_hash": installed["version_hash"],
            "serialization_verified": bool(installed["serialization_verified"]),
            "override": override,
        }
