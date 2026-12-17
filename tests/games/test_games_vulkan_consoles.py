import pytest

from core.games import bios, cores
from core.games.core_options import overrides_for
from core.games.platform_folders import guess_system
from core.games.scan_filter import iter_rom_files


@pytest.mark.parametrize("system,core,key", [
    ("ps3", "rpcs3", "rpcs3_renderer"),
    ("xbox", "xemu", "xemu_renderer"),
    ("xbox360", "xenia_edge", "xenia_graphics_api"),
])
def test_new_core(monkeypatch, system, core, key):
    assert guess_system(system)[0] == system
    spec = cores.default_core_for_system(system)
    assert spec.core_id == core and spec.renders_3d and not spec.supports_run_ahead
    for os_name, ext in [("windows", ".dll"), ("linux", ".so")]:
        monkeypatch.setattr(cores, "host_platform_key", lambda os_name=os_name, ext=ext: (os_name, "x86_64", ext))
        assert cores.buildbot_url_for(spec).endswith(f"/{os_name}/x86_64/latest/{core}_libretro{ext}.zip")
    for height in (720, 1080, 1440):
        options = overrides_for(core, {key: ["OpenGL", "Vulkan"]}, stream_height=height, enhanced=True, intro=False)
        assert options[key] == "Vulkan"
        if system == "xbox360":
            declared = {"xenia_draw_resolution_scale": ["2x", "1x"],
                        "xenia_internal_display_resolution": ["1920x1080", "1280x720"]}
            values = overrides_for(core, declared, stream_height=height, enhanced=True, intro=False)
            assert values["xenia_draw_resolution_scale"] == "1x"
            assert values["xenia_internal_display_resolution"] == "1280x720"


def test_ps3_firmware(tmp_path):
    root = tmp_path / "bios"
    root.mkdir()
    pup = root / "PS3UPDAT.PUP"
    pup.write_bytes(b"SCEUF\0\0\0")
    assert not bios.check_system_bios("ps3", root)["ready"]
    with pup.open("ab") as fh:
        fh.truncate(120 * 1024**2)
    dest = tmp_path / "system"
    assert bios.stage_verified_bios("ps3", root, dest) == [dest / "rpcs3" / pup.name]
    with pup.open("r+b") as fh:
        fh.write(b"BAD")
    assert not bios.check_system_bios("ps3", root)["ready"]


def test_xbox_disk_seed(tmp_path):
    root = tmp_path / "bios"
    root.mkdir()
    (root / "mcpx_1.0.bin").write_bytes(bytes(512))
    flash = root / "Complex_4627v1.03.bin"
    flash.write_bytes(bytes(128))
    assert not bios.check_system_bios("xbox", root)["ready"]
    flash.write_bytes(bytes(262144))
    assert bios.check_system_bios("xbox", root)["ready"]
    disk = root / "xbox_hdd.qcow2"
    disk.write_bytes(b"QFI\xfb" + bytes(100))
    dest = tmp_path / "system"
    bios.stage_verified_bios("xbox", root, dest)
    saved = dest / "xemu" / disk.name
    assert saved.read_bytes() == disk.read_bytes()
    saved.write_bytes(b"progress")
    bios.stage_verified_bios("xbox", root, dest)
    assert saved.read_bytes() == b"progress"
    assert bios.check_system_bios("xbox360", None)["ready"]


def test_disc_markers(tmp_path):
    for filename in ("ps3/game/PS3_DISC.SFB", "ps3/game/PS3_GAME/USRDIR/EBOOT.BIN",
                     "ps3/install.pkg", "ps3/install.rap", "ps3/other.iso", "xbox/test.xiso",
                     "xbox360/game/default.xex", "xbox360/game/data.bin", "xbox360/other.iso"):
        path = tmp_path / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    assert sorted(p.name for p in iter_rom_files(tmp_path)) == [
        "PS3_DISC.SFB", "default.xex", "install.pkg", "other.iso", "other.iso", "test.xiso",
    ]


def test_renderer_fallback_and_trial():
    from core.games.emu_host import _host_renderers

    assert _host_renderers('{"caps":{"hw_render":["opengl","vulkan"]}}') == ["opengl", "vulkan"]
    assert not _host_renderers('{"caps":{"hw_render":"vulkan"}}')
    assert not _host_renderers("invalid")
    for core, key in [("rpcs3", "rpcs3_renderer"), ("xemu", "xemu_renderer"), ("lrps2", "pcsx2_renderer")]:
        args = {"stream_height": 720, "enhanced": False, "intro": False}
        declared = {key: ["Vulkan", "OpenGL"]}
        assert overrides_for(core, declared, vulkan=False, **args)[key] == "OpenGL"
        assert overrides_for(core, declared, vulkan=True, lrps2_vulkan=True, **args)[key] == "Vulkan"
