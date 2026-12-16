registerDocsSection({
    id: 'games',
    needs: 'games.access',
    title: 'Games',
    icon: '🎮',
    pages: [
        {
            id: 'games-overview',
            title: 'Games in SoulSync',
            lede: 'Build a verified retro library, find what you are missing, and play it in the player: the server runs the game and streams it to your screen.',
            body: `
## The short version

SoulSync's **Games** side works like music and video. A **catalog** (the No-Intro and Redump DATs) says which games exist and exactly what a good copy looks like. **Search**, the **Wishlist** and the **Watchlist** find what you're missing through Prowlarr (torrent and Usenet) and Soulseek. Every download is **checked against the catalog** before it is filed, so only real, intact copies reach your library. **Play** runs the game on your server and streams it, with your controller, to any player.

SoulSync never ships ROMs, BIOS files or emulator cores. You bring your own sources and BIOS files, and cores download in one click from the libretro buildbot.

## Setting it up

::: steps
1. **Games settings → Connections.** Turn on the sources you use (Prowlarr, Soulseek).
2. **Library → Folders.** Pick your games library folder and, for systems that need one, your BIOS folder.
3. **Emulation & BIOS.** Download the cores for the systems you play, and install the **Game host** if it isn't Ready (see below).
4. **Quality → Games.** Set your **region preference order** (USA, World, Europe, Japan by default) and your preferred disc format (CHD is recommended).
:::
`
        },
        {
            id: 'games-getting',
            title: 'Getting games',
            lede: 'How search picks a release, and why some files are refused.',
            body: `
## How a release is picked

When SoulSync searches for a game it reads every result and throws out the ones that can't be it:

- **Another game in the series.** "Twisted Metal 2" only takes releases that say 2 (or II).
- **Another system.** A PlayStation game is searched as a PlayStation game, and never takes a cartridge ROM, a No-Intro (cartridge) set, or a file too small to be a disc image.
- **A file that already failed.** A file that failed the catalog check for a game is never downloaded for it again.

Of what's left, a file **named exactly like a catalog entry** ranks first (properly named dumps nearly always pass the check), then your **region order**, your disc format, and how healthy the source is.

## The check before filing

Every download is hashed and compared with the catalog. If it matches the game you wanted, it is filed. If it matches **another region or revision of the same game**, it is filed as that one and your wish counts as done. If it matches nothing, or another game, it is refused, and SoulSync tries the next release.

## When a download stalls

SoulSync watches every download and moves on from one that's stuck. The clock is kept with the download, so a restart doesn't start it again.

A **torrent** counts as stuck when, for its settings' time:
- it never gets its metadata (a dead magnet): **20 minutes**
- it has no seeds and no peers (the client calling it stalled counts only then), or it's too slow: **45 minutes**. Too slow is its **average** speed since it last moved properly, under **1 KB/s**, so a trickle of a few bytes doesn't keep a dead torrent alive. A torrent with peers and data coming in faster than that is never given up on, however big it is. You can also set a longest time to finish (off by default; never for a full set).

A torrent waiting in your client's own queue, or paused there, isn't stuck: the clock waits with it. Time SoulSync isn't running (a restart, a reboot, a power cut) never counts, nothing is given up on in the first 10 minutes after SoulSync starts, and at most 3 a minute.

A stuck torrent is removed from the client, that release is **never grabbed again** for that game, and the next release is tried. Its data is deleted only when not a byte of it ever arrived and nothing else uses it: one that got part of the way (a rare release at 90% whose seeder is offline), a torrent you added yourself, or one another game, music or video download shares keeps its files. After **5** stuck releases for a wish (your own skips don't count), the game goes back to the Wishlist saying **Waiting for a new release**, and the next scheduled search looks again.

A Soulseek peer that leaves you queued for 30 minutes, or stops sending for 15, and a Usenet job with no progress for 2 hours, are stopped and the next release is tried the same way. A Usenet job waiting in SABnzbd's queue, or paused there, isn't stuck.

On the Downloads page each one says where it stands, like **No peers for 32 min, trying another release in 13 min**, or **Stalled, tried 3 releases**. A stuck one has **Try another**, which asks first and keeps what it downloaded; any download's menu has **Try another release now** and **Try another release and delete this one**. **Keep waiting** gives it another 6 hours. A release given up on can be let back in from its menu: **Allow this release again**, or **Allow every blocked release of this game**. **Blocked releases** on the Downloads page lists them all, even after **Clear failed**, with **Allow again** for each and **Allow all**. The times and the number of releases are in **Settings → Downloads → Games → Stuck downloads** (0 turns a rule off).

After the update that added this, nothing is given up on for an hour, and downloads already running start their clock then. A magnet that has had no metadata and not a byte since the client added it is judged from then.

## Wishlist and Watchlist

The **Wishlist** searches automatically every hour. A game it hasn't found yet waits a little longer each time: hourly on its first day, every 6 hours for its first week, then once a day. **Search now** always searches straight away.

The **Watchlist** follows series, studios and publishers and wishlists their games. It matches whole words, so a watch on the publisher **EA** doesn't pick up a studio like Team17.
`
        },
        {
            id: 'games-playing',
            title: 'Playing',
            lede: 'The server runs each game and streams it to you with very low delay.',
            body: `
## The game host

Play needs the **game host**, the program that runs a game on your server and streams it. **Games settings → Library → Emulation & BIOS → Game host** shows whether it's Ready.

- **Docker:** it's built into the image. Nothing to do.
- **Windows (running SoulSync directly):** press **Install game host**. SoulSync downloads the build made for its own version, checks it, and puts it in place. After a SoulSync update it may say **Update ready**; press it again.
- It uses your graphics card's video encoder when there is one (NVIDIA, AMD or Intel) and the processor otherwise.
- **3D systems** (PlayStation, N64, PlayStation 2, Dreamcast, GameCube, PSP) draw on your graphics card through OpenGL. On Windows that's the card's own driver. In Docker it needs the card passed to the container (the NVIDIA runtime, or \`/dev/dri\` for Intel and AMD).

## How a game looks

**Quality → Games** sets it for every game:

- **Stream quality:** 720p, 1080p (the default) or 1440p. The bandwidth follows: 8, 15 or 25 Mbps.
- **Enhanced 3D graphics:** 3D games draw sharper than the console did, matched to the stream (a PS2 game at twice its resolution for 1080p), and PlayStation polygons stop wobbling. Off draws them at the console's own resolution.
- **Console start-up intro:** the PlayStation logo or the PS2 towers play before the game, as on the real console. The first time a PS2 starts it asks for a language once, like a new console. Off goes straight to the game.

A game waits at its first frame until you're watching, so nothing (the intro included) plays before your screen is ready.

## A collection you already have (Batocera, RomM)

Games, Import starts with two choices: **Organize new games into my library** (SoulSync verifies the files in your Import folder and copies the verified ones into a library folder it can write to) or **Use a collection where it sits**. You can use both.

For a collection where it sits, **Connect a collection** walks you through it, saying at each step what it changes:

1. **Folder**: the folder holding \`snes\`, \`psx\`, \`megadrive\` and so on, as the server sees it (in Docker, the container path). SoulSync checks it can read it and says whether it's a read-only mount (that's fine).
2. **Consoles**: every folder with the console it maps to (Batocera and RomM names are known) and how many game files it holds and their size. Search by folder or console, filter by selected, with games, unknown, not supported or changed, and select or skip every visible folder at once. Folders with no games (empty, or only gamelists, docs and artwork) are hidden until **Show empty folders**; a folder SoulSync can't read is shown as an error. The bar at the bottom keeps the totals in view: folders selected, distinct consoles (several folders can be one console, with one catalog), files and size. Each choice is saved with the collection as you make it.
3. **Catalogs**: each console needs its No-Intro or Redump catalog to verify games. Missing ones are fetched in one go (a failure never stops the others and can be retried), catalogs over six months old can be refreshed too, and the consoles that are ready can go ahead without the rest. Catalogs are checksum lists, not artwork or descriptions.
4. **Index**: each verified game is recorded where it already is, zips included, and you can play it from there. The progress shows the console and file in hand, each console's progress, the whole collection's, the time so far and, once it can be trusted, the time left. **Pause** stops after the current file and **Resume** carries on from there, even after a restart; **Cancel** keeps what was indexed. You can leave the page: the job keeps going, and Import shows it again when you come back, with nothing to start again.
5. **Results**: files processed, distinct games, multi-disc sets and playlists, then per console what's new, what was already in your library, what wasn't verified and why (bad dump, hack, not in the catalog...), and what couldn't be read. The report stays after the job ends or is cancelled, and a console that didn't finish can be retried.

Your collections are kept with their folder and choices. **Edit** changes them, **Detect changes** looks again and flags folders that are new or gone, and **Rescan** indexes again: files that haven't changed aren't read twice, and a console whose files and catalog haven't changed since a pause is kept as it was. If the drive or share is away, the collection is marked unavailable and keeps every choice. Each collection has its own choices, and one indexing job runs per collection at a time.

SoulSync only reads such a collection: nothing in it is written, renamed, moved or deleted, so a read-only mount is fine. Deleting a game there only removes it from SoulSync, and redownload, upgrades and CHD conversion leave it alone. Saves, artwork and anything unpacked to play live in SoulSync's own folders. Index again any time: new games are added, and games whose files are gone are dropped (the record only, and never while the folder is away).

Scans skip artwork, video, manual and NAS folders (\`images\`, \`videos\`, \`manuals\`, \`@eaDir\`, \`#recycle\`) on their own. Add your own under Settings, Library, Import, **Skip during scans**. A long preview runs in the background: you can leave the page and come back.

## GameCube and Wii discs (RVZ)

A GameCube or Wii disc in Dolphin's compressed formats (\`.rvz\`, \`.wia\`, \`.gcz\`) is verified through the ISO it holds, the way a CHD is: **DolphinTool** (it comes with every Dolphin build) turns it back into an ISO beside the file, the ISO is checked against Redump, and the library keeps the compressed file. Put \`DolphinTool.exe\` (Windows) or \`dolphin-tool\` (Linux) in \`config/tools\` or on PATH. Without it an RVZ can't be verified, so downloads pick a plain ISO first. NKit images can never verify.

## Requests, issues and managing a game

**Game requests** follow each profile's **Game requests** permission: Auto-approve adds a game straight to the wishlist, Require approval sends it to **Games → Requests** for an admin or moderator (approving it wishlists the game and searches for it right away), and Requests off has no Get. Admins always get games straight away.

**Report a problem** on a game's page (in the Games pages and in the player) files it under **Games → Issues**: won't start, controls, slow or out of sync, graphics, saves, wrong game or version, discs, wrong details, or something else. The game's state when you reported it is kept with the report. Admins and moderators see everyone's, reply and resolve them; everyone else sees their own.

On an owned game's page an admin can **Redownload** it (its files are deleted and a fresh verified copy is fetched) or **Delete** it (every disc and a disc set's playlist). Saves and Instant Resume are always kept.

## Multi-disc games

A game on several discs (Final Fantasy IX, Resident Evil) is one game. The library lists it once with its disc count, the Wishlist gets every disc (each verified on its own) and shows how many are filed, and it counts as owned when all of them are. Play starts with every disc loaded: when the game asks for the next one, switch discs from the play screen and carry on with the same save.

An N64 cartridge in any byte order (.z64, .v64, .n64) is the same game: one of them is all it needs.

## Sessions

Each game you play is a **session** on the server.

- Starting a game that's already running for you **joins** it rather than starting it twice.
- Walk away without ending it and, after 3 minutes with nobody watching, it is **parked**: your place is saved (Instant Resume) and the server stops running it. Press Play to pick up where you were.
- The server runs at most **N games at once** (Quality → Games → Max concurrent play sessions, 2 by default). At the limit, the play screen lists what's running with **Park** and **End**, and starts your game once a slot is free.
- Only the person who started a session (or an admin) can end or park it.
`
        },
        {
            id: 'games-troubleshooting',
            title: 'Troubleshooting',
            lede: 'What the play screen means when there is no picture.',
            body: `
## "This server can't run games yet"

The game host isn't installed. An admin can install it in **Emulation & BIOS → Game host** (Windows), or run SoulSync from the Docker image.

## "This system's emulator isn't downloaded"

The core for that system isn't installed. **Open Games settings** goes to the core list.

## "This game needs 3D rendering"

The game's system draws in 3D and this server's game host can't yet. Update the game host (**Emulation & BIOS → Game host**). In Docker, pass the graphics card to the container.

## "The game couldn't start"

The game host started but the game didn't. The message under it is the host's own reason, for example a core that failed to load or a missing BIOS file.

## "Maximum concurrent sessions reached"

Park or End one of the games listed, or raise the limit (Quality → Games).

## A download says "Not <game>: this file's checksum isn't in the catalog"

The file wasn't a good copy of the game you wanted: another game, a ROM for another system, or a bad dump. It isn't filed, and SoulSync tries the next release.
`
        },
    ],
});
