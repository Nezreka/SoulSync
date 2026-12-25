# SoulSync Games — design plan v2 (build-order freeze candidate)

Status: plan, written Dec 12, 2026 from a design session with Boulder. **Frozen as the build order Dec 12, 2026** after two external review rounds; building starts only on Boulder's word.
Revision history:
- v0: initial plan from the design session.
- v1: after the first external review — §6 latency/transport engineering spec, §8 handoff state machine and invariants, LRPS2 named with a headless-GPU spike, core licensing hygiene, single-title acquisition for disc systems, auto-generated .m3u for multi-disc games, user-supplied IGDB credentials settled. Load-bearing claims (LRPS2, Run-Ahead) verified against libretro's documentation before folding.
- v2: after the delta review, plus two Boulder decisions — the native emulator-host sidecar and its zero-copy boundary (§6), A/V clock sync via Dynamic Rate Control (§6), the shared encode pinned to H.264 with Opus→AAC audio transcode for HLS watchers (§6), save-state core-version tagging (§7), rumble and the Run-Ahead/multi-slot rule (§6), cores delivered through a Settings download surface (§12), the BIOS folder layout (§9), and the TURN stance (§12).
Scope owner: Boulder (creator, SoulSync). Author: Nez.

## 1. What this is

A third pillar for SoulSync, next to Audio and Video: **Games**. Retro game
library management, acquisition, and play, for systems **PS2 and prior**
(original Xbox excluded at first: huge files, weakest emulation, lowest value
in that generation). The manager sidebar already carries a controller icon in
the Audio / Video switcher; this fills that slot.

SoulSync's loop, applied a third time: **wishlist → acquire → verify →
organize → play**, all inside SoulSync's own manager and players. The
reference points are Plex Arcade (shipped this shape in 2021, later shut it
down; it was a paid add-on built around a thin licensed catalog, which is the
opposite of this design) and, for the play model, GeForce NOW plus Twitch.

## 2. Settled decisions (Boulder, Dec 12, 2026)

1. **Full loop, not manage-only.** Library management alone was rejected as
   too small. Acquisition via the existing torrent/indexer pipeline and play
   inside SoulSync's players are in scope from the start of the design.
2. **Pure server-hosted play.** The server hosts everything and runs the
   games. Clients are terminals: they send controller input and receive
   audio/video. One server-side game session produces two streams: a
   low-latency stream for the player (the GeForce NOW half) and a buffered
   stream for watchers (the Twitch half). Local/client-side emulation was
   considered and rejected by Boulder in favor of one code path, one place
   to optimize, uniform behavior on every client.
   - Accepted costs: the server CPU is the floor (one emulator instance per
     concurrent player; PS2-tier is the heavy end). Users whose server is a
     weak NAS cannot play, and that is accepted. A small stream latency tax
     applies even in the same room.
3. **Provide-nothing posture.** Identical to the audio and video sides.
   SoulSync ships the engine, the catalog data, and empty shelves. The user
   supplies: download sources (indexers/download clients), API keys,
   library folders, and BIOS files (self-dumped). No ROMs, BIOS, or keys are
   bundled or provided, ever. **Emulator cores are not bundled either, with
   no exceptions** (Boulder, Dec 12, 2026): even freely licensed cores are
   downloaded by the user themselves through the Settings surface.
   SoulSync's contribution is making that one click, not shipping cores.
4. **Rollout order: desktop player first**, locked in, then Android (phone
   and TV), then the limited Roku version (see §10).
5. **Sessions are first-class from day one** (see §8). Every play session
   registers with the server even before any social feature ships, so
   spectating, handoff, and co-op bolt onto an existing object instead of
   being retrofitted.

## 3. The catalog (two layers)

Games needs its own catalog, and it splits into two layers in a way audio
and video do not:

**Layer 1 — identity (what file is this, exactly).**
No-Intro DATs for cartridge systems, Redump DATs for disc systems. A ROM is
identified by hash (CRC32 / MD5 / SHA1) against the DATs: exact game,
region, revision. No fuzzy matching, no confidence scores. Unknown hash =
bad dump, hack, or translation, which become first-class categories.
DATs are freely published data files; SoulSync ships and updates them like
any other data. Consequence: the catalog knows the *complete* universe of
known dumps per system, so "missing" is computable everywhere (dashboard
completeness %, missing-from-set reports, wishlist-from-missing).

**Owned means the full rom set** (Boulder, Dec 12, 2026): a game counts
as owned only when *every* catalog rom for it is filed — one disc of a
two-disc game is partial progress, not ownership. Surfaces carry
roms_owned / roms_total alongside the owned flag so partial sets show
as in-progress, and dashboard completeness counts fully-owned games
only.

**Layer 2 — metadata (descriptions, art, ratings).**
A stack, like music's multi-source model:
- **IGDB** (primary structured data): summary, genres, release dates,
  ratings, companies, player counts and multiplayer modes (these gate
  co-op offers, §8). Accessed via Twitch client credentials, user-supplied
  per the provide-nothing posture.
- **ScreenScraper** (primary art): boxart by region, 3D boxes, screenshots,
  title screens, manuals. Supports lookup *by ROM hash*, so the layer-1
  hash fetches art directly. Crowd-funded and rate-limited; users register
  their own free account (the ES-DE/Skraper model) for usable quotas.
- **LaunchBox GamesDB / TheGamesDB**: fallbacks.
- **SteamGridDB**: clear logos and hero art.
- **libretro thumbnail packs**: direct-download boxart/screenshots keyed to
  No-Intro names; zero-API art fallback for identified ROMs.

**Required setup (Boulder, Dec 12, 2026):** the IGDB credentials and the
ScreenScraper account are **required steps in the Games setup flow**, not
optional extras. Enabling the Games side walks the user through library
folders, the Twitch app credentials, and the ScreenScraper account; until
they are in, Games stays in a finish-setup state rather than presenting a
bare library with no descriptions, ratings, player counts, or art. The
DAT layer needs no setup (it ships and updates itself). libretro
thumbnails remain the automatic art gap-filler behind ScreenScraper, not
a substitute for the account. The requirement lands at P1 (the library
UI); P0's identity layer works account-free.

SoulSync builds a local catalog DB: game entries keyed to DAT identity,
enriched from IGDB, art resolved ScreenScraper-first. Once a game is in the
catalog, every hash-identical copy resolves to it instantly.

## 4. Manager side (mirrors Audio / Video structure)

- **Dashboard**: per-system library stats and completeness (owned vs known
  catalog), total size, recently added, recently played (from session
  history), Continue Playing shelf (games with server-side saves/states),
  wishlist and download activity, missing-BIOS warnings.
- **Library**: per-system browse, boxart grid, owned / missing / region
  filters. Game detail page: art, description, ratings, your copies
  (regions, revisions, verified status), your saves and states, Play.
- **Search**: searches the catalog, not just local shelves. Every title
  shows all versions across systems/regions; owned badged; the rest are
  one click to the wishlist.
- **Wishlist**: the acquisition engine (§5). Also handles upgrades:
  verified dump over a loose one, CHD over ISO. Monitored/unmonitored,
  region preference respected.
- **Watchlist**: follows things that still move in a retro catalog.
  (a) A series, developer, or publisher (the "artist" analogue; the video
  side already follows studios). New entries wishlist themselves.
  (b) The scene: fan translations, ROM hacks, homebrew. Watch a game for
  its hacks; watch a Japanese exclusive for its translation.
  (c) The DATs: newly surfaced dumps (prototypes, previously undumped
  revisions, redumps) matching a watch wishlist themselves on DAT updates.
- **Downloads**: the existing downloads surface with a games filter, plus
  two games-specific job types: set extractions (§5) and hash-verification
  results (passed / failed).
- **Import**: point at a folder of loose ROMs; hash-scan, identify, rename,
  file. Clean import of existing No-Intro sets; migration reads of
  EmulationStation gamelist.xml / LaunchBox libraries; BIOS folder import.
  This is the onboarding door, as music import is on the audio side.
- **Tools**: DAT manager and library audit (missing-from-set per system),
  deduper, 1G1R collapser (one game, one ROM, region preference order),
  CHD converter, rename/organize with the existing $-template system, BIOS
  checker, save manager (browse/backup/restore saves and states), missing-
  art scrape queue.
- **Automations**: auto-scrape art/metadata for new additions; auto-verify
  downloads against DATs with auto-retry from another source on failure;
  auto-compress disc games to CHD on arrival; auto-extract wishlist titles
  from set torrents and clear the set; DAT updates trigger a library
  re-audit and watchlist matching; scheduled save backups; missing-BIOS
  and corrupt-ROM (hash drift) health alerts.
- **Settings**: systems on/off, per-system folders, region preference
  order, format preferences (CHD vs ISO, zipped vs loose), ScreenScraper
  account, IGDB credentials, DAT update behavior, per-system download
  rules, session limits (max concurrent play sessions), the **emulator
  cores manager** (per-core download/update, §12), the **BIOS root
  folder** mapping (§9), and optional user-supplied TURN credentials
  (§12).

## 5. Acquisition pipeline

Reuses the video side's machinery: Prowlarr indexers → torrent/usenet
clients → import, **and Soulseek (slskd)**. Soulseek is a general
SoulSync acquisition source — music, audiobooks, and video all acquire
through it — so games ride it the same way (correction recorded
Dec 12, 2026: the frozen v2 text omitted Soulseek; Boulder corrected
it). A Soulseek grab enters the pipeline at the same hash-verification
step as any other source. Games-specific steps:

1. Wishlist entry (game + system + region preference) triggers indexer
   searches and Soulseek searches.
2. Cartridge ROMs usually travel as **full sets**, not single games. For
   cartridge systems the pipeline grabs the set the wanted title lives
   in, **extracts only the wanted titles** (the season-pack pattern from
   TV), and clears the set per the user's seeding rules. **Disc systems
   are the opposite**: Redump full sets run to hundreds of gigabytes or
   multiple terabytes, so for PS1/PS2/GameCube **single-title search is
   the primary path** and set extraction is not used.
3. Every acquired file is **hash-verified against the DAT** before filing.
   A failed hash is a failed download: retry from another source, never
   file an unverified dump as verified.
4. Verified files are renamed/organized via the $-template system into the
   per-system library folders.

## 6. Play: the server-hosted model

- **Emulator host**: a dedicated **native sidecar binary**
  (`soulsync-emu-host`, C++ or Rust), spawned **per session** (a crashing
  core takes down one session, never the server). The main SoulSync
  backend is Python and must never touch the frame path: calling libretro
  via ctypes or piping raw 1080p60 frames over IPC to an external encoder
  would blow the latency budget before WebRTC sees a frame. Everything
  latency-sensitive lives inside the sidecar: `dlopen(core)` → GPU
  upscale → zero-copy hardware encode → WebRTC RTP + DataChannel, plus
  the fMP4 remux output for watchers. The Python server controls the
  sidecar over a local Unix socket / gRPC (session lifecycle, slot
  bindings, disc swaps); control traffic is not latency-critical, frames
  are, and frames never leave the native process. Core per system,
  chosen in settings, overridable per game.
- **System tiers** (by server cost): Tier 1, cartridge/handheld through
  PS1/N64 (light, several concurrent sessions feasible). Tier 2, PS2 /
  GameCube / Dreamcast (heavy; the concurrency ceiling lives here).
- **Encoding**: hardware encode where available (NVENC / QuickSync / AMF),
  software fallback. The GPU's job is the encode and any rendering upscale;
  emulation itself is CPU-bound (single-thread-heavy). This is stated
  plainly in user-facing requirements: server CPU is the spec that matters.
- **Transports**: the player stream is WebRTC. **Input rides a WebRTC
  DataChannel configured unreliable and unordered** (`ordered: false,
  maxRetransmits: 0`), never a WebSocket: one dropped Wi-Fi packet on TCP
  causes head-of-line blocking that players feel as stuck directions.
  Clients send full controller-state snapshots (button bitmask, quantized
  axes, monotonic sequence number) at 60–120 Hz; the server drops stale
  packets. Signaling for remote ("near device") play reuses the existing
  `connect.ssync.net` rendezvous for WebRTC ICE, so connections go direct
  UDP peer-to-peer whenever NAT permits instead of hairpinning a relay.
- **One encode, two consumers, by remux**: the session encode runs with a
  **fixed IDR keyframe interval (2 s)**. The player consumes it over
  WebRTC; watchers consume the *same* encoded units remuxed into LL-HLS /
  fMP4 segments (near-zero extra CPU/GPU). No second encode for watchers.
  **Codec pinning makes the remux legal**: WebRTC may negotiate VP8/VP9/
  AV1 with a browser, none of which remux into a universal HLS stream, so
  the shared session video encode is **pinned to H.264** (no B-frames,
  2 s IDR), which every target (WebRTC, Android, Roku) hardware-decodes.
  Audio differs by consumer and cannot be unified: WebRTC mandates Opus,
  Roku HLS expects AAC, and Opus does not remux into Roku HLS. So video
  stays a pure remux, and a **lightweight CPU audio transcode (Opus →
  AAC) runs only while at least one HLS watcher is attached**. (This pin
  also settles the v1 4:4:4 question: WebRTC H.264 here is 4:2:0; there
  is no 4:4:4 path for browser clients.)
- **Input**: clients send gamepad state (Gamepad API on desktop/web,
  native controllers on Android). Keyboard mapping on desktop. A core that
  takes a keyboard says so (`keyboard` in the host's stats): the client then
  sends `{"type":"key","vk","down","mods"}` on the input channel, the same
  message a PC's bridge takes, and the host plugs a keyboard into the last
  free port (`services/emu_host/src/game_keyboard.hpp`). Per-profile
  controller profiles. **Rumble flows back**: the libretro rumble
  interface's weak/strong motor events are sent to the driving client
  over the same DataChannel (Chromium `vibrationActuator`, native
  haptics on Android), a few bytes per event that make N64/PS1/PS2/GC
  feel local.
- **Latency budget** (LAN, Tier 1): target end-to-end input-to-photon
  under ~80 ms. An *untuned* browser WebRTC pipeline typically lands at
  100–180 ms even on wired LAN, so sub-80 is an engineering requirement,
  not a default. Required tuning, every hop: input polled on its own
  high-frequency loop (not the render loop) and sampled as late as
  possible before the core runs a frame; zero-copy GPU capture into the
  hardware encoder (Vulkan/DMA-BUF → NVENC/QSV/VA-API), zero B-frames,
  low-latency preset; `playoutDelayHint = 0` on Chromium receivers;
  10 ms Opus audio frames; hardware-decoded video element; TV Game Mode
  documented for Android TV. Latency is graded per participant (see
  preflight, §8); bandwidth affects picture quality, not responsiveness,
  and the UI copy must not conflate them.
- **Clock sync (Dynamic Rate Control)**: retro hardware does not run at
  60.000 Hz (SNES ≈ 60.0988 Hz, GB/GBA ≈ 59.7275 Hz, PAL ≈ 50 Hz), but
  the stream and client displays run at a fixed refresh. Feeding a
  59.73 Hz core into a 60.00 Hz stream without correction produces
  periodic repeated/dropped frames and audio buffer drift — pops every
  few seconds, forever. The sidecar therefore implements RetroArch-style
  **Dynamic Rate Control**: frame pacing locks to the stream's target
  refresh (60.00 / 50.00 Hz) and a tiny audio resampling skew
  (typically ±0.5%) keeps the audio buffer centered. Zero crackle, zero
  micro-stutter, imperceptible pitch effect.
- **Run-Ahead (Tier 1 latency weapon)**: libretro Run-Ahead runs 1–2
  frames ahead and rolls back on input, erasing the game's *internal*
  input lag and thereby offsetting the stream pipeline's tax; a streamed
  Tier 1 game with Run-Ahead can feel as responsive as local play. Rules:
  the frame count is a **per-game** value (measured per title, e.g.
  SMW = 2), exposed as a per-game/per-system setting, default on for
  Tier 1; it is **gated on clean, fast core serialization** (Run-Ahead is
  built on save states; cores that fail the serialization check get it
  disabled for that core); second-instance mode where a core's audio
  state doesn't survive state loads. Cost is real CPU: the core runs
  frames multiple times, which the concurrency budget (§6) must count.
  Only a core libretro lists as `deterministic` (`savestate_features`)
  is saved and loaded around its frames. bsnes isn't one, its games
  stayed black: the host turns bsnes's own run-ahead up and down
  instead (`own_run_ahead` in `core/games/cores.py`).
  **Multi-slot rule**: Run-Ahead re-simulates frames when input changes;
  with more than one controller slot active, a jittery remote player's
  late packets would trigger repeated rollbacks and CPU spikes, so
  Run-Ahead is **auto-disabled (or capped at 1 frame) whenever more
  than one slot is bound**.
- **Pre-encode scaling**: before encoding, frames are integer-upscaled
  on the GPU to the stream resolution (nearest-neighbor or sharp-
  bilinear; optional subtle CRT/scanline shader). Encoding crisp 1080p
  edges beats letting a client upscale a compressed 240p stream, and it
  avoids 4:2:0 chroma smearing of pixel art at the source.
- **Adaptive bitrate with quality floors**: on LAN, lock high bitrate
  (15–25 Mbps at 1080p60). On constrained paths, WebRTC congestion
  control (TWCC) sheds bitrate before frame rate: 60 fps responsiveness
  outranks resolution, GeForce NOW "Competitive" style.
- **Instant Resume**: when a session pauses or parks, the server
  snapshots a resume state. Continue Playing boots the core and loads
  the state: click-to-gameplay target under 2 s (the anti-GFN rig
  spin-up).
- **Telemetry HUD**: an opt-in overlay (desktop hotkey / controller
  combo) showing RTT, decode time, jitter, packet loss, bitrate, and
  server CPU/GPU encode load, so "it feels laggy" becomes a diagnosable
  report.
- **Concurrency governance**: max concurrent sessions setting; when the
  cap is hit, new sessions queue or refuse with a plain message. Session
  CPU cost is surfaced on the dashboard.
- **Stream rate control (Dec 16)**: the client reports loss (after NACK)
  and round trip once a second; the host's RateController holds through
  2-10% loss, cuts on heavy loss or a rising queue, climbs back to the
  rate that last worked in under 10 s (and, once a squeezed link is past
  what worked by a quarter for 5 s, climbs x1.25 a second instead of 8%
  a step), floor 300 kbps; below 1.5 Mbps for 3 s the stream drops to two
  thirds of its height, below 700 kbps for 3 s more to half height at
  half the frame rate, and steps back up as the link recovers. A standing
  queue only cuts when the receiver got 70% of what was sent; a high flat
  round trip with far less arriving is a new path (wifi to LTE) and the
  round trip's base starts again. A new peer starts with nothing learnt from
  the last. The encoder gets the target in ~25% steps: a raise at most once
  per 2 s on NVENC, a cut at most once per 0.5 s.
- **HLS sound has no holes (Dec 16)**: fMP4 lays samples end to end, so a
  stall's jump in the sound's timestamps left it that far behind the
  picture (7.2 s seen). The AAC track starts at the first frame's instant
  (silence up to the first sound), a stall's gap is filled with silence,
  and past 10 s the playlist starts again (a new init.mp4 after a
  discontinuity, a new AAC encoder).
  - **Follow-up, option (a): bitrate changes without an IDR on NVENC.**
    FFmpeg's `reconfig_encoder` (nvenc.c, around lines 2864-2866) sets
    `resetEncoder` and `forceIDR` on every bitrate change, so each change
    is an IDR; today's steps and the 2 s spacing keep that rare and the
    one-frame VBV keeps those IDRs small. NVENC itself can change average
    and max bitrate in place (`nvEncReconfigureEncoder` with
    `resetEncoder = 0, forceIDR = 0`) when the encoder reports
    `NV_ENC_CAPS_SUPPORT_DYN_BITRATE_CHANGE`. The fix is a small patch to
    our FFmpeg build (or a direct NVENC session): check that cap once,
    reconfigure without reset/IDR when only the rate changed, and keep the
    reset for size or codec changes. Then the 2 s spacing can go and the
    controller's target can be applied every report.
  - AMF can't change bitrate on an open encoder and QSV's change drains
    and resets the session (untested here): both keep the configured
    bitrate and the HUD says "fixed".

## 7. Saves and save states

- Battery saves (SRAM) and save states live **on the server**, per profile
  per game. Start on one client, continue on another.
- Five cores write a game's save themselves, in a file named after the
  game's: bsnes (`.srm`, only as the game is unloaded), melonDS (`.sav`),
  LRPS2 (`.ps2`), Flycast (`.A1.bin`, `.B1.bin` to `.D1.bin` for the other
  controllers' units) and Genesis Plus GX for a Sega CD disc (`.brm`, only as
  it's unloaded). `saves.ready_save` finds that file under an older name, on
  the other core of the same console or on the memory all games used to share
  before the game starts, and keeps a backup of whatever it replaces.
- A PS2, Dreamcast or Sega CD game has a memory card of its own
  (`core/games/console_memory.py`). The cores' default is one for all games:
  it fills up, and a Dreamcast's is part of every save state, so going on
  with one game undid what another had saved since. The setting for it is
  sent even when a core couldn't be listed in time. An admin can have the
  games share one again; a Dreamcast game then goes on from Instant Resume
  only when nobody saved on the shared unit since.
- GameCube, PSP, PS3, Xbox and Xbox 360 keep all their games' saves in the
  console. The save manager says where instead of "nothing yet"
  (`save_kind`), and the app's own backup takes them, all but the original
  Xbox's hard disk.
- SRAM is the durable layer. Save states are core- and core-version-
  specific; a core upgrade can orphan old states, so states are treated as
  convenience, SRAM as truth, and the save manager says so.
- **Every state is version-tagged**: save states, Instant Resume
  snapshots, and insurance states all carry `{core_id,
  core_version_hash}`. On load (including Continue Playing), a hash
  mismatch means the state is **skipped cleanly and the game boots from
  SRAM**, with a brief toast ("Core updated — resumed from last in-game
  save"). A mismatched state is never fed to the core: unserializing a
  foreign-version state can segfault libretro cores. This is also the
  user experience of updating a core in Settings (§12): old states retire
  quietly, saves survive.
- Scheduled backups of saves; restore from the Tools save manager.
- **Insurance state**: the moment control changes hands (§8), the server
  silently snapshots a save state. The host can restore it to undo
  anything the helper did. This is what makes handoff trustworthy.

## 8. Sessions and social play

A **session object** exists from the first playable build: game, host
profile, host client, start time, state (playing / paused / parked),
viewer list, controller slot bindings, save linkage. It powers:

- **Watching Now**: live sessions appear alongside video sessions, with
  game, player, viewer count, and Join. Scope is profiles on one household
  server (family/friends), not public audiences.
- **Spectating**: Join as watcher → buffered stream. No input. Available
  on every client including Roku (§10).
- **Session chat**: the existing SoulSync chat system, session-scoped,
  plus quick responses for remote-less viewers ("I can help", reactions).
  The help request is one of these quick actions.
- **Help / handoff**: the pass-the-controller flow.
  1. Host taps **Ask for help**, or a watcher taps **Request control**.
  2. A watcher accepts → **preflight** before control moves: controller
     connected and live (a "press A to confirm" test, not merely paired),
     latency grade (too slow = watch-only, with a plain reason).
  3. Control passes. Exactly one driver at a time; a banner names the
     driver. An **insurance state** is snapshotted at the handoff.
  4. **Host reclaim is instant**: any real input on the host's own
     controller takes control back immediately, no menus.
  5. **Idle rule**: no input from the guest for 60 s returns control to
     the host, with a warning at 45 s ("returning in 15 s — move to
     stay"). Auto-return only if the host is still present; otherwise the
     session parks. Guest disconnect returns control immediately.

  Handoff is implemented as an **explicit state machine**, not ad-hoc
  flags: `HOST_DRIVING → HELP_OPEN` (host still drives; cancel, host
  input, or a short timeout closes it) `→ PREFLIGHT_LOCKED` (first
  acceptor runs the controller + latency checks) `→ GUEST_DRIVING →
  HOST_DRIVING` (host reclaim / idle / disconnect) or `→ PARKED` (host
  gone + guest idle). Five invariants are mandatory:
  1. **Zero-input frame on every transition**: on any driver change the
     server injects one all-inputs-zeroed frame before reading the new
     driver, so a button the previous driver was holding never sticks.
  2. **Reclaim threshold**: host reclaim (step 4) triggers on any digital
     button press, or an analog axis past 50% deflection held >120 ms —
     so a resting thumb on a worn stick cannot accidentally reclaim.
  3. **`handoff_epoch` fencing**: a server-side counter increments on
     every transition; input packets carry the epoch and stale-epoch
     packets are dropped (in-flight packets from the previous driver can
     land 10–30 ms after a transfer).
  4. **Insurance states are RAM-buffered**: the §7 snapshot is taken into
     memory on the handoff tick and flushed to disk asynchronously; a
     synchronous Tier 2 state write can stall the emulation thread for
     50–300 ms.
  5. **Insurance ring buffer**: keep the last 2–3 insurance snapshots per
     session, so back-to-back handoffs to different guests never
     overwrite the pre-handoff checkpoint.
- **Co-op**: controller **slots** 2–4 bind additional input sources,
  local (second controller on the host client) or remote (another profile,
  elsewhere). The catalog's player-count data (IGDB) gates what Join
  offers: 1-player games offer Watch / Handoff only; multiplayer games
  add Join as P2..P4. The host owns the session: pause, states, ending,
  booting a slot. Progress and saves belong to the host's profile. A guest
  dropping leaves a quiet slot; the game carries on. A host drop ends the
  session.
- **Permissions**: per-profile settings for who may watch, request
  control, and join slots (e.g., kids' profiles restricted), set by the
  server admin.

## 9. BIOS and formats

- BIOS files are user-supplied (Decision 3), with **no easy path by
  design**: SoulSync never downloads, fetches, or links to BIOS files.
  The user maps **one BIOS root folder** in Settings (a volume in Docker
  Compose for Docker installs), organized **one subfolder per system**
  (`BIOS/PSX`, `BIOS/PS2`, …) holding the files they dumped themselves.
  SoulSync's checklist per system reports: **not required** (most
  cartridge systems need no BIOS), **missing**, **present but wrong**
  (right name, hash mismatch — corrupt or wrong file), or **verified**
  (hash matches the expected dump). If the mapped folder itself is
  unreachable, the checklist says that instead of reporting every file
  missing. SoulSync stages verified files from the user's folders into
  the locations each core expects; the user's folder stays the tidy
  warehouse. A system whose required BIOS is not verified shows exactly
  which file is expected (name and hash — documentation, not content)
  and will not start a session until satisfied.
- Disc games: **CHD is the preferred format** (compressed, single-file,
  multi-disc friendly); ISO/BIN-CUE accepted and convertible via Tools.
  Multi-disc games get a server-side disc-swap action in the session UI.
  The organizer **auto-generates an `.m3u` playlist for every multi-disc
  game and sessions always launch the `.m3u`**: libretro cores key
  memory-card/SRAM filenames to the loaded file, so launching discs
  individually would orphan the save at the disc swap; the `.m3u` keeps
  one unified save across all discs.
- Cartridge games: loose or zipped per user preference; headered formats
  (e.g., iNES) hashed per DAT convention (header handling defined per
  system in the DAT layer, not improvised per file).

## 10. Clients and rollout

Capability matrix under the server-hosted model:

| Client | Play | Watch | Manage |
|---|---|---|---|
| Desktop player (web) | yes | yes | yes |
| Android phone | yes | yes | yes |
| Android TV | yes | yes | yes |
| Roku | **no** | yes | yes |

**Why Roku cannot play, under any model**: local emulation is impossible
(BrightScript/SceneGraph cannot host emulator cores), and interactive
streaming is impossible (Roku's video pipeline is buffered, Netflix-style;
there is no low-latency decode path or WebRTC, and channels cannot pair
game controllers). Watching works because spectating tolerates buffer
delay, which is what Roku video is built for. Roku is therefore the
watch-and-manage client, settled, not a temporary limitation.

**Rollout order (Decision 4):**
1. **Desktop player first.** Biggest debugging surface, real controllers
   via the Gamepad API, no app packaging friction. Build the full loop
   here: catalog, library, wishlist/acquisition, play, sessions, social.
   Lock it in.
2. **Android port** (phone, then TV): the terminal client re-implemented
   natively; the server side does not change.
3. **Roku limited version**: library browse/manage and spectating inside
   the existing Roku app; no play controls beyond session viewing.

## 11. Phased plan with gates

**Implementation standard (Boulder, Dec 12, 2026):** SoulSync already has
established standards for design, layout, the settings page, module
structure, and testing. The Games pillar follows them exactly: existing
patterns are studied and mirrored, never reinvented. New code fits in
like everything else does, and every phase is tested to the repo's
existing standard before it is called done.

- **P0 — Identity foundation.** DAT ingestion (No-Intro first), local
  catalog schema, hash scanner, import of one cartridge system (SNES is
  the test case), rename/organize. *Gate*: a known SNES No-Intro set
  identifies at 100% for verified dumps; unknown files are classified
  (bad dump / hack / translation / unknown), never silently mismatched.
- **P1 — Catalog and library.** IGDB enrichment, ScreenScraper art (with
  libretro packs fallback), library + detail UI, dashboard, search.
  *Gate*: a cold import of a mixed folder produces a browsable, art-
  covered library with no manual fixes for mainstream titles.
- **P2 — Acquisition.** Wishlist → Prowlarr → torrent/usenet, plus
  Soulseek → set extraction → hash verify → file; downloads integration. *Gate*: wishlisting a game
  the test server does not own ends with a verified, filed copy (or a
  truthful "not found"), with no unverified file ever filed as verified.
- **P3 — Play on desktop.** Emulator host, Tier 1 systems, WebRTC player
  stream, input pipeline, session object, server-side saves/states,
  Continue Playing, Run-Ahead and Instant Resume. *Gate*: LAN
  input-to-photon under ~80 ms on Tier 1 **measured glass-to-glass with
  a 240 fps camera** against a test ROM that flips the screen on button
  press (`getStats()` RTT alone does not count: it misses decode, jitter
  buffer, and scanout); a save made on desktop resumes on a second
  client; Continue Playing reaches gameplay in under 2 s from a parked
  session.
- **P4 — Tier 2 and social.** PS2/GameCube tier (subject to the core
  spike, §12), Watching Now, spectating, session chat/quick responses,
  handoff (preflight, insurance state, idle return, host reclaim), co-op
  slots. *Gate*: a full help flow (request → preflight → drive → idle
  return → insurance restore) demonstrated end to end; a remote P2 joins
  a co-op session from a second client.
- **P5 — Ports.** Android phone + TV terminal; Roku watch/manage.
  *Gate*: feature-parity checklist against the desktop build, minus
  Roku's documented exclusions.

Tools and automations (§4) land incrementally inside P1–P4 rather than as
their own phase.

## 12. Risks, spikes, and open questions

- **PS2 core viability (spike before P4)**: the core is **LRPS2**, the
  current libretro PS2 core (a maintained PCSX2 fork; GameIndex.yaml
  compatibility database embedded; ParaLLEl-GS Vulkan compute renderer).
  Verified against libretro's documentation Dec 12, 2026. The spike must
  prove three server-hosting constraints:
  1. **Architecture floor**: LRPS2 ships **x86-64 only** (no stable ARM
     build; an arm64 port exists in-tree but is experimental). Tier 2 is
     therefore x86-64-server-only, a harder floor than Tier 1's.
  2. **Headless GPU in Docker**: ParaLLEl-GS is Vulkan-only and slow on
     integrated graphics; the spike must prove headless Vulkan rendering
     plus hardware encode inside SoulSync's Docker container (`/dev/dri`
     / NVIDIA Container Toolkit, no display server).
  3. **One host architecture**: LRPS2 is spiked *inside* the libretro
     host. Wrapping standalone PCSX2 in a second capture/input harness
     would break Decision 2's single code path and double the saves,
     disc-swap, and input-routing surface. **If the spike fails, PS2 is
     deferred, not dual-hosted.** This gates the PS2 promise
     specifically, not the pillar.
- **Core licensing**: several widely used libretro cores carry
  **non-commercial** licenses (mainline Snes9x is the famous case).
  Rules: cores are loaded **dynamically only** (`dlopen`), never
  statically linked into SoulSync; **no cores are bundled at all** in the
  Docker image or any other SoulSync distribution, restricted or
  otherwise. **Delivery is the yt-dlp pattern** (Boulder,
  Dec 12, 2026): cores are downloaded by the user from a **Settings
  surface** — per-system core status (installed / missing / update
  available) with click-to-download and click-to-update, fetching from
  the libretro buildbot into the user's persistent `/config/cores`
  volume. Nothing downloads silently at first launch; launching a game
  whose core is missing routes to that Settings page with a plain
  message. There is **no pre-bundled default set, not even for OSI-clean
  cores**: bsnes, mGBA, Flycast, Dolphin, and LRPS2 are one-click
  downloads in the manager like everything else. A per-core license
  audit is part of adding any core to the supported list the manager
  offers.
- **ScreenScraper terms/quotas**: per-user accounts keep SoulSync out of
  shared-quota trouble; verify current API terms before P1 commits to it
  as the primary art source.
- **IGDB credentials (settled)**: **user-supplied** Twitch app
  credentials, per Decision 3. A shared shipped client ID would be a
  single point of failure for rate limits and revocation across the
  whole install base. Settings includes a guided 3-step walkthrough to
  the Twitch Developer Console to soften the setup friction. The
  credentials (and the ScreenScraper account) are a **required** Games
  setup step, per §3's required-setup decision.
- **Legal posture**: emulation is legal; the design keeps SoulSync a
  tool (nothing bundled, user-supplied sources/keys/BIOS, hash
  verification). Nintendo is an aggressive enforcer; the clean posture is
  a design requirement, not a courtesy. No ROM sources are indexed,
  hosted, or recommended by SoulSync itself.
- **Server load honesty**: session CPU costs vary by core and host; the
  dashboard must show measured cost, and marketing copy must state the
  server CPU requirement plainly.
- **TURN stance (recorded)**: direct WebRTC P2P via `connect.ssync.net`
  signaling covers most NATs, but symmetric NATs (hotel Wi-Fi, some
  carrier-grade NAT, corporate networks) defeat direct ICE. Default is
  P2P-only at zero relay cost; Settings offers an **optional
  user-supplied TURN (coturn) credential** for users who want the
  fallback — their server, their cost, per Decision 3. Documentation
  notes Tailscale/WireGuard as the no-TURN workaround.
- **Open**: disc-swap UX polish for streamed sessions (the .m3u rule in
  §9 settles the save side); whether watchlist scene sources
  (hack/translation feeds) have APIs stable enough to automate or start
  as manual links. (Resolved earlier: input transport = unreliable
  DataChannel; watcher rendition = fixed-IDR remux of the player encode;
  IGDB credentials = user-supplied; 4:4:4 = closed by the §6 H.264 pin.)

## 13. Alternatives considered

- **Manage-only library** (LaunchBox/RomM shape): rejected by Boulder;
  removes the acquisition and play loop that makes this SoulSync.
- **Local/hybrid play** (clients run cores where able): rejected by
  Boulder for the pure server-hosted model (Decision 2), accepting the
  server-CPU floor and the weak-server lockout in exchange for one code
  path and uniform social features.
- **Original Xbox in scope**: deferred; revisit after Tier 2 proves out.

*End of plan v2 — frozen as the build order Dec 12, 2026. Remaining
unknowns are the §12 open items and the LRPS2 headless-GPU spike; none
of them block P0–P2.*

*Operational references: see `Support/LATENCY-MEASUREMENT.md` for F9 HUD
frame arrival-to-display metrics, 240 fps camera Latency Test instructions,
`SOULSYNC_EMU_ZERO_COPY=1` NVIDIA CUDA/GL capture A/B benchmarking, and PS5
Remote Play `remote_play_quality` / WebHID DualSense notes.*
