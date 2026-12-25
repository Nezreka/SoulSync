"""The settings a core runs with: the renderer the host can give, a resolution
matched to the stream, the console's start-up intro. Only keys and values the
core itself declared are ever sent."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from core.games import core_options
from core.games.core_options import declared_options, describe_options, overrides_for

PS2 = {
    "pcsx2_renderer": ["Auto", "OpenGL", "D3D11", "D3D12", "Vulkan", "paraLLEl-GS"],
    "pcsx2_upscale_multiplier": ["1x (Native)", "2x", "4x", "8x"],
    "pcsx2_fastboot": ["enabled", "disabled"],
    "pcsx2_bios": [],
}
PS1 = {
    "swanstation_GPU_Renderer": ["Auto", "D3D11", "OpenGL", "Vulkan", "Software"],
    "swanstation_GPU_ResolutionScale": [str(n) for n in range(1, 11)],
    "swanstation_GPU_PGXPEnable": ["true", "false"],
    "swanstation_GPU_TrueColor": ["true", "false"],
    "swanstation_BIOS_PatchFastBoot": ["true", "false"],
}


def test_ps2_at_1080p_with_the_intro():
    out = overrides_for("lrps2", PS2, stream_height=1080, enhanced=True, intro=True)
    assert out == {"pcsx2_renderer": "OpenGL", "pcsx2_upscale_multiplier": "2x", "pcsx2_fastboot": "disabled"}


def test_ps2_at_1440p_takes_the_next_scale_the_core_has():
    # no 3x on this core: 4x is the first it offers
    out = overrides_for("lrps2", PS2, stream_height=1440, enhanced=True, intro=False)
    assert out["pcsx2_upscale_multiplier"] == "4x"
    assert out["pcsx2_fastboot"] == "enabled"


def test_native_graphics_leave_the_resolution_alone():
    out = overrides_for("lrps2", PS2, stream_height=1080, enhanced=False, intro=True)
    assert "pcsx2_upscale_multiplier" not in out
    assert out["pcsx2_renderer"] == "OpenGL"


def test_ps1_upscales_and_straightens_polygons():
    out = overrides_for("swanstation", PS1, stream_height=1080, enhanced=True, intro=True)
    assert out == {
        "swanstation_GPU_Renderer": "OpenGL",
        "swanstation_GPU_TrueColor": "true",
        "swanstation_GPU_ResolutionScale": "3",
        "swanstation_GPU_PGXPEnable": "true",
        "swanstation_BIOS_PatchFastBoot": "false",
    }


def test_nothing_the_core_didnt_declare_is_sent():
    # a core version that renamed its options gets none of ours
    assert overrides_for("lrps2", {"pcsx2_other": ["a"]}, stream_height=1080, enhanced=True, intro=True) == {}
    # nor a value it doesn't offer
    assert overrides_for("lrps2", {"pcsx2_renderer": ["Vulkan"]}, stream_height=1080, enhanced=True,
                         intro=True) == {}
    # and no list at all is no settings, but for the one a game's saves need
    assert overrides_for("swanstation", None, stream_height=1080, enhanced=True, intro=True) == {}
    assert overrides_for("lrps2", None, stream_height=1080, enhanced=True, intro=True) == {
        "pcsx2_shared_memory_cards": "disabled"}


def test_a_value_spelled_with_its_size_is_matched_by_its_start():
    declared = {"dolphin_efb_scale": ["x1 (640 x 528)", "x2 (1280 x 1056)", "x3 (1920 x 1584)"]}
    out = overrides_for("dolphin", declared, stream_height=1080, enhanced=True, intro=True)
    assert out == {"dolphin_efb_scale": "x3 (1920 x 1584)"}


# ── the listing, from the host ──

FAKE_LISTER = r'''
import json, sys
args = sys.argv[1:]
open(args[args.index("--core") + 1] + ".calls", "a").write("x")
if "--list-options" in args:
    print(json.dumps({"ok": True, "options": [
        {"key": "pcsx2_renderer", "values": ["Auto", "OpenGL"], "default": "Auto"},
        {"key": "pcsx2_fastboot", "values": ["enabled", "disabled"], "default": "enabled"},
    ]}), flush=True)
else:
    print(json.dumps({"ok": True, "ready": True}), flush=True)
'''

OLD_HOST = r'''
import json, sys
print(json.dumps({"ok": True, "ready": True}), flush=True)
sys.stdin.read()
'''

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake host is a shebang script (POSIX)")


def _host(tmp_path: Path, monkeypatch, body: str) -> None:
    script = tmp_path / "soulsync-emu-host"
    script.write_text("#!/usr/bin/env python3\n" + body)
    script.chmod(0o755)
    monkeypatch.setenv("SOULSYNC_EMU_HOST_BIN", str(script))


@posix_only
def test_the_listing_is_read_once_and_kept_beside_the_core(tmp_path, monkeypatch):
    _host(tmp_path, monkeypatch, FAKE_LISTER)
    core = tmp_path / "pcsx2_libretro.so"
    core.write_bytes(b"core")
    first = declared_options(core)
    assert first == {"pcsx2_renderer": ["Auto", "OpenGL"], "pcsx2_fastboot": ["enabled", "disabled"]}
    assert declared_options(core) == first
    assert (tmp_path / "pcsx2_libretro.so.calls").read_text() == "x"  # the host ran once
    assert json.loads((tmp_path / "pcsx2_libretro.options.json").read_text())["listed"] == describe_options(core)


@posix_only
def test_a_new_core_file_is_listed_again(tmp_path, monkeypatch):
    _host(tmp_path, monkeypatch, FAKE_LISTER)
    core = tmp_path / "pcsx2_libretro.so"
    core.write_bytes(b"core")
    declared_options(core)
    core.write_bytes(b"a newer core")
    declared_options(core)
    assert (tmp_path / "pcsx2_libretro.so.calls").read_text() == "xx"


@posix_only
def test_a_host_from_before_the_listing_is_no_list_not_a_hang(tmp_path, monkeypatch):
    _host(tmp_path, monkeypatch, OLD_HOST)
    monkeypatch.setattr(core_options, "LIST_TIMEOUT_S", 5.0)
    core = tmp_path / "pcsx2_libretro.so"
    core.write_bytes(b"core")
    assert declared_options(core) is None


def test_no_host_is_no_list(tmp_path, monkeypatch):
    monkeypatch.setattr("core.games.emu_host.resolve_emu_host_binary", lambda: None)
    core = tmp_path / "pcsx2_libretro.so"
    core.write_bytes(b"core")
    assert declared_options(core) is None
