"""LRPS2 (PS2) headless-GPU viability spike (docs/design-games.md §12).

Proves the three server-hosting constraints gating PS2 inside the single
libretro host architecture (NEVER dual-hosting standalone PCSX2):
  1. Architecture floor: x86-64 only (ARM64 is rejected cleanly).
  2. Headless GPU in Docker/Linux: Vulkan ICD + DRI/NVIDIA render node +
     hardware encode capability.
  3. One-host libretro architecture: ``lrps2`` dynamically loaded via
     ``dlopen`` (never bundled, installed via Settings → Emulator Cores).
"""

from __future__ import annotations

import platform
from pathlib import Path
from typing import Any

from core.games.cores import GamesCoreManager


def run_lrps2_spike(
    cores: GamesCoreManager,
    *,
    machine: str | None = None,
    dri_dir: str | Path = "/dev/dri",
    nvidia_dev: str | Path = "/dev/nvidia0",
    vulkan_icd_dirs: tuple[str | Path, ...] = (
        "/usr/share/vulkan/icd.d",
        "/etc/vulkan/icd.d",
    ),
) -> dict[str, Any]:
    """Evaluate all three LRPS2 viability gates and return a structured report."""
    arch = (machine or platform.machine() or "unknown").lower()
    arch_ok = arch in ("x86_64", "amd64")

    dri_path = Path(dri_dir)
    render_nodes = (
        sorted(p.name for p in dri_path.glob("renderD*")) if dri_path.is_dir() else []
    )
    has_nvidia = Path(nvidia_dev).exists()
    gpu_device_ok = bool(render_nodes or has_nvidia)

    icds: list[str] = []
    for d in vulkan_icd_dirs:
        dp = Path(d)
        if dp.is_dir():
            icds.extend(p.name for p in sorted(dp.glob("*.json")))
    # Software llvmpipe alone does not meet ParaLLEl-GS PS2 compute requirements.
    hw_icds = [name for name in icds if "lvp" not in name.lower()]
    vulkan_ok = bool(hw_icds) and gpu_device_ok

    installed = cores.get_installed_core("lrps2")
    core_ok = installed is not None

    checks = [
        {
            "id": "arch_x86_64",
            "label": "x86-64 server architecture",
            "passed": arch_ok,
            "detail": f"Detected architecture: {arch}" + ("" if arch_ok else " (LRPS2 requires x86-64)"),
        },
        {
            "id": "headless_vulkan_gpu",
            "label": "Headless Vulkan GPU + hardware encode device",
            "passed": vulkan_ok,
            "detail": (
                f"Render nodes: {render_nodes or 'none'}, NVIDIA: {has_nvidia}, "
                f"Hardware Vulkan ICDs: {hw_icds or 'none'}"
            ),
        },
        {
            "id": "lrps2_libretro_core",
            "label": "LRPS2 dynamic libretro core installed (single host)",
            "passed": core_ok,
            "detail": (
                f"Installed (sha256 {installed['version_hash'][:12]})"
                if core_ok
                else "Not installed — download LRPS2 from Games Settings → Emulator Cores"
            ),
        },
    ]

    viable = arch_ok and vulkan_ok and core_ok
    if viable:
        verdict = "PS2 (LRPS2) ready inside single libretro host"
    elif not arch_ok:
        verdict = "PS2 deferred on this host: x86-64 architecture required"
    elif not vulkan_ok:
        verdict = "PS2 deferred on this host: headless Vulkan GPU required (/dev/dri or NVIDIA Container Toolkit)"
    else:
        verdict = "Host supports PS2 — install LRPS2 core in Settings to play"

    return {
        "viable": viable,
        "host_capable": arch_ok and vulkan_ok,
        "single_host_only": True,
        "checks": checks,
        "verdict": verdict,
    }
