# Experimental console streaming

Install a matching server and game host. The server runs the emulator and streams to the existing web, Android and TV players. Install each core from Games settings. Start with a 720p stream and a recent x86-64 CPU. Expect game-dependent performance and longer first boots while firmware and shaders are prepared.

| System | Core | BIOS folder inputs | Graphics |
|---|---|---|---|
| PS3 | [RPCS3](https://docs.libretro.com/library/rpcs3/) | [Sony system software](https://www.playstation.com/en-us/support/hardware/ps3/system-software/) named PS3UPDAT.PUP | Vulkan preferred, OpenGL 4.5 fallback |
| Xbox | [xemu](https://docs.libretro.com/library/xemu/) | mcpx_1.0.bin (512 bytes), Complex_4627v1.03.bin (256 KiB or 1 MiB), xbox_hdd.qcow2 seed | Vulkan preferred, OpenGL 4.0 fallback |
| Xbox 360 | [Xenia Edge](https://docs.libretro.com/library/xenia_edge/) | None | Vulkan 1.1 required |

Use loose files in the configured BIOS folder. Rescan after changes. Checks here cover names, sizes and recognizable PUP and QCOW headers. Supply trusted files. The [xemu core metadata](https://github.com/libretro/libretro-core-info/blob/master/xemu_libretro.info) describes automatic disk creation, while its setup guide lists a required disk. Supply a clean disk before first use for builds that need it. Existing profile disks are never replaced by staged seeds.

The system folder lives under games saves in systems/profile_N/<system>. RPCS3 installs firmware from rpcs3/PS3UPDAT.PUP there. xemu uses the xemu subfolder. Back up the entire saves tree with all sessions stopped. Allow disk space for a separate install and writable storage per profile. Save inside the game before exiting. These cores currently document no save states, so Instant Resume and manual snapshots cannot be relied on. Exit stops the host and preserves the core's files.

## Media and catalog limits

Use a matching DAT for each system. Redump identifies complete disc dumps by hash. Keep extracted games in place with their directory structure intact. The scanner recognizes PS3_DISC.SFB, PS3_GAME/PARAM.SFO, USRDIR/EBOOT.BIN and Xbox 360 default.xex as launch markers. Keep any required license beside its PS3 package. Sidecars are excluded from standalone scans. These markers and packages need their own matching DAT entries. A folder marker cannot verify the original disc, and a catalog match alone does not guarantee the core will boot the media. Xenia Edge lists ISO, XEX, ZAR, XCP and M3U. Raw Games on Demand directories have no verified launch route.

## Host setup

Build with Vulkan headers, loader and pkg-config. On Linux, expose /dev/dri/renderD* with render permissions and the correct Vulkan ICD. For NVIDIA containers use the NVIDIA Container Toolkit, GPU access and driver capabilities graphics,video,compute,utility. Ensure the container sees the matching driver ICD. Software Vulkan is suitable for a smoke test only. Run soulsync-emu-host --caps in the server environment. A Vulkan entry means the probe could create a headless context. Each core may have additional feature requirements.

Run `make test-vulkan` in `services/emu_host` with a Vulkan driver. For timing, run
`SOULSYNC_VK_BENCH=1 make test-vulkan` in a POSIX or MSYS2 shell. It reports median
and p95 for 60 reads of a synthetic 720p image at each size after one warmup.
Compare the same GPU, driver, power mode and background load. These numbers exclude
game rendering, video encoding, network transit and display time.

The host keeps one synchronous readback slot so the core can reuse its image
when refresh returns. A fence covers the submitted batch and the queue lock
is released before waiting. Readback prefers CPU-cached memory, invalidates
noncoherent mappings after the fence and copies uncached mappings sequentially.
Avoid per-pixel access to write-combined memory, even if it is host coherent.

When the stream size differs from the image size, the host copies the core's
8-bit RGBA/BGRA bytes into a reusable UNORM image and filters into a BGRA target
on the GPU. The copy prevents unintended sRGB conversion. Unsupported formats
for scaling or unavailable targets fall back to native-size readback and FFmpeg
scaling. NVENC still receives frames through host memory.

Readback time includes upstream GPU work pending at the fence. Encoding runs on
a separate thread and may overlap the next frame. Do not subtract encode time
from frame time to estimate core processing. Compare game FPS, send FPS and
client FPS separately, and record cold startup separately from steady play.

## Hardware acceptance before release

1. Record the host fingerprint, GPU driver, installed core hashes, CPU and output settings. On the Ryzen 7 3700X and GTX 1080, run two or three owned games per console including a light and a demanding PS3 title.
2. For each, log startup time, renderer, emulation FPS against target, send FPS, readback and encode time, stalls, audio, controller input and GPU utilization. Compare under the existing Windows priority policy. Check that game mode defers competing work.
3. Save in game, exit and reopen. Verify progress and profile isolation. Try manual state saving and confirm unsupported states never replace an existing save. Join as a spectator and stop from Server Activity.
4. Replay the same LRPS2 scene on OpenGL, then restart the server with SOULSYNC_LRPS2_VULKAN=1. Confirm the renderer in telemetry before comparing timings. Remove the variable to restore the default.

These hardware tests remain pending. The synthetic image test exercises the host interface independently of the three production cores.
