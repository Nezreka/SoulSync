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

import hashlib
import io
import platform
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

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


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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
        download_url: str | None = None,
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

        url = download_url or buildbot_url_for(spec)
        resp = self._http.get(url, timeout=60)
        resp.raise_for_status()
        payload = resp.content
        if not payload:
            raise ValueError(f"empty response downloading {spec.core_id}")

        target_dir = self.cores_dir.resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        _, _, ext = host_platform_key()
        dest = (target_dir / f"{spec.libretro_stem}{ext}").resolve()
        dest.relative_to(target_dir)

        if zipfile.is_zipfile(io.BytesIO(payload)):
            with zipfile.ZipFile(io.BytesIO(payload)) as zf:
                members = [
                    i for i in zf.infolist()
                    if not i.is_dir() and i.filename.lower().endswith((".so", ".dll", ".dylib"))
                ]
                if not members:
                    raise ValueError(f"downloaded archive for {spec.core_id} contains no dynamic core library")
                data = zf.read(members[0])
                dest.write_bytes(data)
        else:
            dest.write_bytes(payload)

        version_hash = _sha256_file(dest)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_cores "
                "(core_id, system_code, installed_path, version_hash, update_available, "
                "serialization_verified, installed_at, updated_at) "
                "VALUES (?, ?, ?, ?, 0, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(core_id) DO UPDATE SET "
                "installed_path = excluded.installed_path, "
                "version_hash = excluded.version_hash, "
                "update_available = 0, "
                "serialization_verified = excluded.serialization_verified, "
                "installed_at = excluded.installed_at, "
                "updated_at = CURRENT_TIMESTAMP",
                (
                    spec.core_id,
                    spec.system_codes[0],
                    str(dest),
                    version_hash,
                    1 if spec.supports_run_ahead else 0,
                    now,
                ),
            )
            conn.commit()
        logger.info("Installed core %s (sha256=%s)", spec.core_id, version_hash[:12])
        return next(c for c in self.list_cores(machine=machine) if c["core_id"] == spec.core_id)

    def remove_core(self, core_id: str) -> bool:
        installed = self._installed_map()
        row = installed.get(core_id)
        if row is None:
            return False
        if row.get("installed_path"):
            Path(row["installed_path"]).unlink(missing_ok=True)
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
        return d

    def set_game_override(self, game_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        if self.db.get_game(game_id) is None:
            raise ValueError(f"game {game_id} not found")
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

        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_overrides "
                "(game_id, core_id, run_ahead_frames, run_ahead_second_instance, crt_shader, updated_at) "
                "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(game_id) DO UPDATE SET "
                "core_id = excluded.core_id, "
                "run_ahead_frames = excluded.run_ahead_frames, "
                "run_ahead_second_instance = excluded.run_ahead_second_instance, "
                "crt_shader = excluded.crt_shader, "
                "updated_at = CURRENT_TIMESTAMP",
                (int(game_id), core_id, ra_frames, second, shader),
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
        return {
            "spec": spec,
            "installed_path": installed["installed_path"],
            "version_hash": installed["version_hash"],
            "serialization_verified": bool(installed["serialization_verified"]),
            "override": override,
        }
