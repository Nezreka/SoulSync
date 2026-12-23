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


# ── the new consoles everywhere the games side lists consoles ──────────────

NEW = ("ps3", "xbox", "xbox360")


@pytest.mark.parametrize("folder,code", [
    ("ps3", "ps3"), ("PlayStation 3", "ps3"), ("playstation3", "ps3"), ("rpcs3", "ps3"),
    ("xbox", "xbox"), ("Original Xbox", "xbox"), ("xemu", "xbox"),
    ("xbox360", "xbox360"), ("Xbox 360", "xbox360"), ("x360", "xbox360"), ("xenia", "xbox360"),
])
def test_collection_folders_name_the_new_consoles(folder, code):
    assert guess_system(folder) == (code, [code])


def test_every_frontend_preset_knows_them_and_xbox_one_stays_out():
    from core.games.platform_folders import KNOWN_UNSUPPORTED, PRESETS

    for preset in ("batocera", "romm", "common"):
        for code in NEW:
            assert PRESETS[preset][code] == code, (preset, code)
    assert guess_system("xbox-one")[0] is None
    assert "xbox-one" in KNOWN_UNSUPPORTED and not set(NEW) & KNOWN_UNSUPPORTED


def test_the_registry_treats_them_as_redump_disc_systems_with_their_own_categories():
    from core.games.dat import libretro_dat_urls
    from core.games.systems import (canonical_system_code, get_system_spec, is_disc_system,
                                    is_system_excluded, newznab_categories_for)

    cats = {"ps3": 1080, "xbox": 1040, "xbox360": 1050}
    for code in NEW:
        assert is_disc_system(code) and not is_system_excluded(code)
        assert cats[code] in newznab_categories_for(code)
        assert any("/metadat/redump/" in u for u in libretro_dat_urls(get_system_spec(code)))
    assert canonical_system_code("x360") == "xbox360"
    assert canonical_system_code("PlayStation3") == "ps3"
    assert is_system_excluded("xbox-one")


def _cand(title, filename, size):
    from core.games.search import GameSearchCandidate

    return GameSearchCandidate(source="soulseek", release_title=title, filename=filename,
                               size_bytes=size, ref_key=f"s:{filename}")


def _accepted(cands, game, system):
    from core.games.search import evaluate_and_rank_candidates

    ranked = evaluate_and_rank_candidates(cands, game_name=game, system_code=system,
                                          region_preferences=["USA", "World", "Europe", "Japan"])
    return {c.filename: (c.accepted, c.reject_reason) for c in ranked}


def test_search_takes_a_release_tagged_for_the_console_it_wants():
    # "Xbox 360" after the title is the console, not a spin-off subtitle
    got = _accepted([_cand("Halo 3 (USA) Xbox 360", "Halo 3 (USA).iso", 7_000_000_000)], "Halo 3 (USA)", "xbox360")
    assert got["Halo 3 (USA).iso"][0], got
    got = _accepted([_cand("Halo (USA) XBOX", "Halo (USA).iso", 3_000_000_000)], "Halo (USA)", "xbox")
    assert got["Halo (USA).iso"][0], got
    got = _accepted([_cand("Demon's Souls (USA) PS3 BLUS30443", "Demon's Souls (USA).iso", 6_000_000_000)],
                    "Demon's Souls (USA)", "ps3")
    assert got["Demon's Souls (USA).iso"][0], got


def test_search_keeps_the_two_xboxes_and_the_playstations_apart():
    got = _accepted([_cand("Halo 3 (USA) Xbox 360", "Halo 3 (USA).iso", 7_000_000_000)], "Halo 3 (USA)", "xbox")
    assert not got["Halo 3 (USA).iso"][0]
    got = _accepted([_cand("Halo (USA) XBOX", "Halo (USA).iso", 3_000_000_000)], "Halo (USA)", "xbox360")
    assert not got["Halo (USA).iso"][0]
    got = _accepted([_cand("Ratchet & Clank (USA) PS2", "Ratchet & Clank (USA).iso", 3_000_000_000)],
                    "Ratchet & Clank (USA)", "ps3")
    assert not got["Ratchet & Clank (USA).iso"][0]


def test_search_size_limits_fit_each_disc():
    big = _accepted([_cand("Halo 3 (USA) Xbox 360", "Halo 3 (USA).iso", 12_000_000_000)], "Halo 3 (USA)", "xbox360")
    assert big["Halo 3 (USA).iso"][1].startswith("too big for a XBOX360 game")
    bluray = _accepted([_cand("The Last of Us (USA) PS3", "The Last of Us (USA).iso", 40_000_000_000)],
                       "The Last of Us (USA)", "ps3")
    assert bluray["The Last of Us (USA).iso"][0], bluray


def test_firmware_cards_explain_each_file_and_carry_no_md5(tmp_path):
    root = tmp_path / "bios"
    root.mkdir()
    ps3 = {f["filename"]: f for f in bios.check_system_bios("ps3", root)["files"]}
    xbox = {f["filename"]: f for f in bios.check_system_bios("xbox", root)["files"]}
    assert "100 to 512 MB" in ps3["PS3UPDAT.PUP"]["description"]
    assert "512 bytes" in xbox["mcpx_1.0.bin"]["description"]
    assert "256 KiB or 1 MiB" in xbox["Complex_4627v1.03.bin"]["description"]
    assert not xbox["xbox_hdd.qcow2"]["required"]
    # checked by name, size and header: the page shows no MD5 to copy
    assert all(f["expected_md5"] == "" for f in [*ps3.values(), *xbox.values()])


def test_vulkan_answer_is_asked_once_per_host_build(tmp_path, monkeypatch):
    import core.games.emu_host as emu_host

    host = tmp_path / "soulsync-emu-host"
    host.write_bytes(b"x")
    probes = []
    monkeypatch.setattr(emu_host, "resolve_emu_host_binary", lambda: host)
    monkeypatch.setattr(emu_host, "host_has_vulkan", lambda: probes.append(1) or True)
    monkeypatch.setattr(emu_host, "_VULKAN_CACHE", {})
    assert emu_host.host_vulkan_cached() and emu_host.host_vulkan_cached()
    assert len(probes) == 1
    import os
    os.utime(host, (1, 1))
    assert emu_host.host_vulkan_cached() and len(probes) == 2
    monkeypatch.setattr(emu_host, "resolve_emu_host_binary", lambda: None)
    assert emu_host.host_vulkan_cached() is False


def test_game_host_status_says_whether_it_has_vulkan(monkeypatch, tmp_path):
    import core.games.emu_host as emu_host
    from core.games import host_install

    monkeypatch.setattr(emu_host, "resolve_emu_host_binary", lambda: tmp_path / "host")
    monkeypatch.setattr(emu_host, "host_vulkan_cached", lambda: False)
    assert host_install.status()["vulkan"] is False
    monkeypatch.setattr(emu_host, "host_vulkan_cached", lambda: True)
    assert host_install.status()["vulkan"] is True
