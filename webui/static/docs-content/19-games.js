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
## Experimental consoles

Install the matching core in Games settings. Use your own loose firmware files in the BIOS folder and rescan. PS3 (RPCS3) uses PS3UPDAT.PUP. Original Xbox (xemu) uses mcpx_1.0.bin and Complex_4627v1.03.bin. Put xbox_hdd.qcow2 there to seed a profile disk if needed. Xbox 360 (Xenia Edge) needs no BIOS and requires a Vulkan 1.1 GPU and an updated game host.

These systems need a fast server CPU and GPU. Start at 720p. Use in-game saves before exiting. Instant Resume is unavailable. Only games matched to library entries can launch.

Otherwise they're consoles like any other: **Browse by console** on Search and the console pages list them, Search, the Wishlist and the Watchlist find their games (Prowlarr's PS3, Xbox and Xbox 360 categories included), their Redump catalogs sync like the rest, and folders named \`ps3\`, \`xbox\`, \`xbox360\` (Batocera and RomM names, \`x360\`, \`rpcs3\`, \`xemu\`, \`xenia\`) are recognised when you index a collection.

**Settings → Emulation & BIOS** lists RPCS3, xemu and Xenia Edge with Download, Update and Remove like every core, and their size once installed. When this server's game host has no Vulkan, Xenia Edge's card says it can't start yet and the RPCS3 and xemu cards say they'll draw through OpenGL; the Game host card says it too. The BIOS cards list \`PS3UPDAT.PUP\` and the Xbox files with what each one is. They're checked by name, size and header, so they show no MD5.

## Updates and DLC

Scan the base game first or import the packages now and scan the game later. Match the exact console title ID, including the region. Keep the PS3 license named after the package content ID beside the PKG or in licenses or exdata. Xbox 360 accepts title updates and DLC in STFS containers. Save files and profiles are excluded.

On the game page, open Updates & DLC. Administrators can search configured download sources, install a package or remove it from shared storage. Original library files stay in place. Save and exit before changing packages. The next launch connects the profile to shared game data and keeps its saves separate. A launch waits up to 20 seconds for a new package to install. A longer install keeps going in the background and the game starts with what's already there. If installation fails, the game still starts; check the package message on the game page.

Original Xbox expansions distributed on disc are separate games. Installing Xbox Live content inside the original Xbox virtual disk is left for a future release.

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

Every download is hashed and compared with the catalog. If it matches the game you wanted, it is filed. If it matches **the same release in another region** you take (your region order), it is filed as that one and your wish counts as done. If it matches **another edition** of the game (another revision, a Virtual Console or collection release), it's filed only if that edition is on your wishlist itself; for this wish it's a miss either way. If it matches nothing, or another game, it is refused, and SoulSync tries the next release. A refused Soulseek download's file is removed from the Soulseek downloads folder (only the file that download created), and a copy identical to one you already own is never written again.

Search knows editions too: a wish for **Legend of Zelda, The (Europe) (Rev 1) (Virtual Console)** takes that entry, or the same Virtual Console release in a region you take, and refuses **(USA) (Rev A)** or a **GameCube Edition**. A PC release (**PC game**, scene groups like Razor1911 or CODEX, FitGirl, GOG, a **v1.0.7.0** version, a setup \`.exe\`) is never taken for a console, and a PS3, PS4, PS5, Xbox 360 or Xbox One release has to say which console it's for, or carry the catalog's own name.

## Limits on every wish

Each wish gets **8 downloads** to find a copy that verifies. Every file that fails for it (a wrong edition, a bad checksum, a peer that refused) is never grabbed for it again, with the checksum it had kept beside it, and a Soulseek peer that fails it 3 times is skipped. One wish has one download at a time, and once its game is filed, its other downloads stop. A wish that uses all 8 stops and says why, with a notification.

If more than **30** game downloads start within 10 minutes, something is looping: every game download is paused, the bell says so, and the Downloads page shows **Resume downloads**.

A wish nothing turns up for searches less often: after two empty searches, each one doubles its wait, up to a week. An upgrade (an ISO that could be a CHD) waits the same way.

**Downloads → Games → Wish attempts** lists every wish that has tried something: downloads used, why it stopped, and its blocklist. **Reset attempts** gives it 8 more, **Clear blocklist** lets everything it blocked be tried again, and **Stop its downloads** cancels the wish's queued and active downloads, then lists what they left: library files written more than once, copies under two names, and its files still in the Soulseek folder. It deletes nothing. **Search now** on the wishlist also starts a stopped wish again.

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
- **The picture follows your connection.** When it gets slower, the stream drops to a lower bitrate within a second or two, and climbs back when there's room again.
- **3D systems** (PlayStation, N64, PlayStation 2, Dreamcast, GameCube, PSP) draw on your graphics card through OpenGL. On Windows that's the card's own driver. In Docker it needs the card passed to the container (the NVIDIA runtime, or \`/dev/dri\` for Intel and AMD).

## Emulator versions and settings

A new build of an emulator now and then breaks a game the one before played fine: black tracks, missing textures, a crash. So SoulSync keeps versions side by side, and an admin picks which game runs on which. Everyone who plays gets the choice.

**One game on another version**

1. In the emulator core list (**Emulation & BIOS**), open **Versions & settings** on the emulator.
2. Pick **An older release** and press **Get it**, or **Use a file** for a core you have yourself.
3. Open the game's page. Under **Per-Game Play Overrides**, pick the version in **Emulator version**.

**Make default** moves every game that isn't held to a version of its own. **Update** gets today's build and makes it the default; the one before stays in the list to go back to. A version a game is held to can't be removed.

**Settings.** The same window lists every setting the emulator has, for every game on it. **Show emulator settings for this game** on a game's page changes them for that one game, and wins over the emulator's. "Default" says what it is when you leave it alone. A setting the chosen version doesn't have is skipped, so a game always starts.

> [!NOTE]
> Save states and Instant Resume only load on the version that made them. Memory cards and battery saves work on all of them, so save inside the game before you switch.

## How a game looks

**Quality → Games** sets it for every game:

- **Stream quality:** 720p, 1080p (the default) or 1440p. The bandwidth follows: 8, 15 or 25 Mbps.
- **Enhanced 3D graphics:** 3D games draw sharper than the console did, matched to the stream (a PS2 game at twice its resolution for 1080p), and PlayStation polygons stop wobbling. Off draws them at the console's own resolution.
- **PC streaming picture:** the largest picture a gaming PC sends. Automatic matches the screen you play on, up to 4K at home and 1080p over the internet. Pick a smaller one for an older graphics card or slow Wi-Fi.
- **PC streaming frame rate:** 60 a second, or up to 90 or 120 for a gaming PC on a fast screen. A screen that shows fewer gets fewer.
- **HDR in PC and PS5 streaming:** on to begin with, for screens that show HDR and games that have it. Any other screen gets the normal picture.
- **Surround sound from a PC:** 5.1 or 7.1 where you play through a receiver or a soundbar, stereo everywhere else.
- **Console start-up intro:** the PlayStation logo or the PS2 towers play before the game, as on the real console. The first time a PS2 starts it asks for a language once, like a new console. Off goes straight to the game.

A game waits at its first frame until you're watching, so nothing (the intro included) plays before your screen is ready.

In the browser, **Fullscreen** puts the game on the whole screen. Move the mouse for **Pause**, **Save state**, **Stats** and **End game**; they go away by themselves, and the screen stays awake. A paused game says so and has **Resume** on it.

Your keyboard plays as a controller. A game that came with a keyboard of its own (some Dreamcast ones) also shows **Type in the game**: turn it on and your keys type in the game. In the apps it's **Keyboard** in the in-game menu.

In the app, a TV remote's **Back** opens the in-game menu. On a Shield a controller opens it too: hold its **Select** (View, Share or Create). A short press is the game's own Select. **Start** closes the menu again.

If the connection drops, the game's last picture stays up while the player connects again by itself, for up to a minute and a half. A sign on the picture says when the connection is unsteady. If the same game is opened on another screen, this one stops and offers **Try again**.

A game's own saves (memory cards, battery saves) are written to the server's disk while you play, a few seconds after the game writes them, not only when you end it. The Super Nintendo is the exception: its default emulator writes them when the game ends, so end the game before you switch the server off.

Every profile has saves of its own. Each PlayStation and PlayStation 2 game has its own memory card too, so none fills up; a PS2 game you already played brings along what was on the old shared card. A sequel that looks for the first game's save needs the shared one: turn on **Shared Memory Cards** in the PS2 emulator's settings. GameCube, PSP, Sega CD, Dreamcast, PlayStation 3 and Xbox games keep their saves inside the console, all games together, as the real ones do, and the game's page says so. The Dreamcast's memory is shared by all profiles.

While a game streams, the server's own background work (song analysis, intros and credits, preview thumbnails, loudness, the library's tag reads) waits until it ends, so the game keeps its CPU core and the graphics card. Enrichment keeps going. If the game still runs slow, that work stays off for 2 more minutes after. **Background work → Always** (System › Tasks) turns this off. On Windows the game host also runs a step above normal priority.

## More than one player

Turn on a second controller and press a button on it: it's player 2, on the same screen. The game takes as many as it has seats for, up to four, and each controller shakes for its own player. If a controller goes away its seat is free again. In a game for one, every controller plays along as player 1.

- **In the browser**, a player's **×** in the co-op list hands their controller back to player 1. **Add a player here** lets it join again.
- **In the app**, **Controllers** in the in-game menu switches between a player each and all player 1.
- **On another screen**, a friend opens the game under **Watching now** and joins co-op from there. It works from the same profile too: when the kids share one, each TV or phone is a player of its own (Kids, Kids 2, Kids 3).
- **Super Nintendo with three or four players:** the third controller plugs in a Multitap, for the games that know it.

## Sticks and rumble

- **PlayStation:** your controller is plugged in as a DualShock, so both sticks work and it shakes in games that do.
- **Consoles without a stick** (NES, Super Nintendo, Genesis, Game Boy and so on): the left stick works as the d-pad too.
- **A DualSense in Chrome or Edge on Windows:** the browser can't shake it by itself. Press **Connect DualSense for rumble** once and pick the controller. The button is there when a game first rumbles: above the picture, and in fullscreen with the controls that come when you move the mouse (in a PC game at the top edge). Or do it before you play: click the controller's name at the top of the Games page, then **Connect for rumble**. After that every game does it by itself. Over Bluetooth, other programs may not hear the controller afterwards until you turn it off and on again.
- **A DualSense in the app:** on a Shield and most other TVs it only rumbles on a **USB cable**.

In the app, the game also waits while you're somewhere else on the phone or TV, and goes on when you're back.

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

**Check your files.** **Games → Tools → Check every file** (admins) reads every owned game again and compares it with the catalog: files that changed or broke since they were filed, files that are gone, and files that can't be read. It takes a while on a big library, runs by itself, and can be stopped.

## Multi-disc games

A game on several discs (Final Fantasy IX, Resident Evil) is one game. The library lists it once with its disc count, the Wishlist gets every disc (each verified on its own) and shows how many are filed, and it counts as owned when all of them are. Play starts with every disc loaded: when the game asks for the next one, switch discs from the play screen and carry on with the same save.

An N64 cartridge in any byte order (.z64, .v64, .n64) is the same game: one of them is all it needs.

## Sessions

Each game you play is a **session** on the server.

- Starting a game that's already running for you **joins** it rather than starting it twice.
- Walk away without ending it and, after 3 minutes with nobody watching, it is **parked**: your place is saved (Instant Resume) and the server stops running it. Press Play to pick up where you were.
- The server runs at most **N games at once** (Quality → Games → Max concurrent play sessions, 2 by default). At the limit, the play screen lists what's running with **Park** and **End**, and starts your game once a slot is free.
- Only the person who started a session (or an admin) can end or park it.
- A game being played shows in **Server Activity** for admins, with the game host's frame rate, encoder and GPU. An admin's **Stop game** there is the same as your own End: the game saves first, and the web play screen says **Session ended.**
- Games with your saves show in the player home's **Continue playing** row (web, phone and TV). If you've played in the last 2 weeks it sits right under *Continue watching*; otherwise it keeps its usual spot. A home you've arranged yourself in *Customize home* keeps your order.
`
        },
        {
            id: 'games-remote-play',
            title: 'Remote play: PS5, PS4 and PC',
            lede: 'Play your own console or PC from the Games page, a TV or a phone.',
            body: `
## Setting it up

::: steps
1. In **Settings → Library → Emulation & BIOS**, under **Remote play**, install the remote bridge.
2. Turn on Remote Play on the PlayStation, or run Sunshine or Apollo on the PC. Then press **Find consoles and PCs** and add yours.
3. Press **Pair** and follow the steps on the card. A PlayStation shows 8 digits and needs your PSN account ID (a long number, not your name). A PC takes a 4 digit PIN you make up and enter on its own page too.
:::

It then shows on the Games page and in the apps, with what it's doing now: ready, in rest mode, or who's playing. It needs none of the accounts or games the rest of Games does. **Play** wakes it first when it's asleep. A PC lists its games with their covers. A PC you paired a while ago may have to be played on once while it's on: SoulSync learns then how to wake it.

## Picture and sound

A **PC** streams in what your screen can show, up to 4K with HDR, and in 5.1 or 7.1 if you play through a receiver or a soundbar. A **PS5** streams in 1080p at 60 frames a second, with HDR and in stereo. The picture isn't converted on the way. While a PC streams in HDR, its own monitor is in HDR too.

On a TV or phone, the in-game menu has **Picture**, **HDR** and **Speakers**, each where there's something to choose. The stream starts again with your pick when you go back to the game, and that device remembers it.

**When the network is too slow** for a PC's picture, it would stand still. After a few seconds of that, SoulSync has the PC send a smaller one. The game keeps running, the picture stops for a moment more, and a line on it says what it was lowered to. For the next two hours that device starts with what fit. In the app, press **Picture** in the in-game menu to try the full one again at once.

**Rest mode**, in the app's in-game menu and beside **End game** in the browser, ends the stream and puts a PS5 or PS4 to sleep. Press it twice.

## A PC from the app

Open the in-game menu for two things a PC needs and a controller doesn't have:

- **Keyboard** puts a small keyboard over the picture and stays up until you close it. Pick keys with the D-pad and **A**, or a TV remote, or tap them on a phone. **X** deletes, **Y** is space, **LB** is Shift, **RB** shows symbols and F keys, **Start** is Enter. The sticks and triggers still work as the mouse, so you can click into a text box while it's up.
- **Mouse mode** turns the controller into a mouse: left stick moves (hold **LB** for fine control), right trigger clicks, left trigger right-clicks, right stick scrolls. On a phone without a controller, the screen becomes a trackpad. Turn it off to play with the controller again. Starting **Desktop** turns it on by itself.

A real keyboard or mouse works too, over Bluetooth or USB: connect it to the TV or phone and it's the PC's while you play.

## A PC in the browser

The mouse and keyboard are the PC's. **Mouse lock** is for games that turn the camera with the mouse: it uses the mouse's own movement, without this computer's pointer acceleration. In fullscreen, Chrome and Edge give the PC every key, Esc and Alt+Tab too: hold **Esc** to get out.

Up to four controllers work on one PC, from the browser and the app. Each shows up on it as a controller of its own.

## A PlayStation controller on a PC

To the PC every controller is an Xbox one, because every PC game knows those. A DualSense or a DualShock can be a PlayStation one instead: pick it under **Controller type** in the app's in-game menu, or with **Controller** above the picture in the browser. Games that know PlayStation controllers then show the right buttons. Some games only know Xbox controllers: if one doesn't react, switch back. You can do that while you play, and each device remembers its own.

## All of a DualSense

A PS5 game can use everything on a DualSense: rumble, adaptive triggers, motion, both fingers on the touchpad and the color of its light. So can a PC game that knows the controller, except for the triggers, once **Controller type** says PlayStation.

- **In the app**, plug it in with a **USB cable**. The TV or phone asks once whether SoulSync may use it. Over Bluetooth, Android passes on little more than the buttons and sticks.
- **In Chrome and Edge**, press **Connect DualSense for full features** above the picture and pick it. After that it connects by itself whenever a stream starts, until you press the button again.

Any other controller plays a PlayStation too. In the app its **Select** presses the touchpad, and **Create** is in the in-game menu.

## Who can play

The cog on a paired console, on the Games page or in Settings, says who may play it. Admins always can. Switch on anyone else and it shows up for them everywhere, TVs and phones included. They can only play: pairing, sharing and removing stay with admins. On a PC, whoever plays has the whole PC, so share that one with care.

**More than one PSN account?** Sign in on the console as the next person, press **Add another account** behind the cog and pair it for them. Then pick who plays as which account, and everyone gets their own games, saves and passcode.

A console plays to one screen at a time. When someone's on it, an admin can stop them or take over, and nobody else can start.

**Play on TV and phone apps** is on to begin with. Turn it off and no TV or phone plays, whoever it belongs to. A profile without a PIN is open to whoever holds that remote.
`
        },
        {
            id: 'games-existing-metadata',
            title: 'Bringing in existing metadata',
            lede: 'Reuse what Batocera, EmulationStation, ES-DE or RomM already scraped, without scraping it all again.',
            body: `
## When you need it

Only for a collection another frontend already scraped. A new collection needs none of this: SoulSync scrapes new games as usual. Open **Games → Tools → Move from another launcher** (admins).

Index the collection first (**Import → Use a collection where it sits**). Metadata only ever goes onto games SoulSync has verified against the DATs: a gamelist entry or a RomM record never adds a game, and never counts as a verified copy.

## The sources

- **Batocera / EmulationStation**: point at the share that holds \`roms/<console>/gamelist.xml\`. Media named in the XML (\`./images/...\`, \`./videos/...\`, \`./manuals/...\`) is found beside it.
- **ES-DE**: give the ROM folder, the \`gamelists\` folder and the \`downloaded_media\` folder. ES-DE names media after each game's file, and SoulSync matches them the same way, subfolders included.
- **RomM**: the server's address and a username and password, or an API token with **roms.read** and **platforms.read**. **Test connection** checks both. Pick the platforms and the SoulSync console each one is. Tell SoulSync where RomM's library is mounted for it, so RomM's games can be matched to yours (a checksum match works too). Mount RomM's resources folder as well and its artwork, videos and manuals are used in place; without it, pictures are copied from RomM. Nothing is ever written to RomM, and the password is stored encrypted and never shown again.

Paths written by another machine (\`/userdata/roms/...\`) are mapped under **Paths and media folders**: what the other system wrote, and where that is for SoulSync.

## The preview

Nothing is written until you say so. The preview matches every record to your games and tells you:

- **Matched**: a verified game you own. Matched by the file's path, a playlist's discs (\`.m3u\`), a folder, or a checksum.
- **Duplicates**: a second record for the same game (a hidden disc entry under a playlist).
- **Need review**: one file that belongs to several games. Nothing is written for these.
- **Not in library**: the file is there but isn't a verified game. Index it first.
- **Missing files** and **Unreachable**: a record whose file is gone, told apart from a folder that can't be read (a mount that's offline).
- **Media not found**: pictures, videos and manuals are checked separately; a game can match with a picture missing.
- **Conflicts**: a field you locked or edited by hand. It's kept unless you tick it to replace it.
- How many games would **still need online requests** afterwards. A complete game is never scraped again.

## Bringing it in

- **Reuse and fill gaps** (the default): bring in what's there, then ask IGDB and ScreenScraper only for what's still missing. A missing cover is fetched without touching a description that's already there.
- **Import only**: no online requests.
- **Scrape from scratch**: skip the import and scrape the matched games online. Locked fields still stay.
- **Decide later**: save the setup and change nothing.

Choose the fields and the kinds of media. **Use them where they are** reads artwork, videos and manuals from your own folders (nothing is copied; removing a game never touches them; a folder that goes offline keeps its references for when it's back). **Copy them into SoulSync** stores its own copies beside the games database (in Docker, the \`/app/data\` volume, so they survive recreating the container). Running it again updates the same games: nothing is added twice.

## Which source wins

A value you typed or locked always stays. After that the order is yours (**Which source wins**): by default a gamelist, then RomM, then online sources. A higher source replaces a lower one; a lower one only fills what's empty.

## Locks

On a game's page an admin sees **Metadata & locks**: every field with where it came from, an **Edit** button, and a lock for each field and each kind of artwork. A locked field stays through imports, re-indexing and online refreshes; editing it there is the only way to change it. **Protect curated games** locks every field of every imported game, or of a whole console, at once.

Locks belong to a catalog entry. A normal DAT update keeps them; a DAT that replaces a console's catalog outright gives its games new entries, and their metadata and locks start over.

**Fill gaps online** asks the online sources only for what owned games are missing, and says how many games that is before it starts. A field or picture the sources had nothing for isn't asked about again for 30 days.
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

## A game has black or missing textures, or runs wrong

Try another version of its emulator: see **Emulator versions and settings**. If every version shows the same, change one emulator setting at a time on the game's page, starting with the renderer.

## "The game couldn't start"

The game host started but the game didn't. The message under it is the host's own reason, for example a core that failed to load or a missing BIOS file.

## "The stream couldn't reach your device" (Docker)

The game started, but its picture travels over UDP, and in Docker's bridge network the game host only knows its container address. Publish a UDP port range and tell SoulSync about it:

1. In your compose file, under \`ports:\`, add \`- "50000-50019:50000-50019/udp"\` and recreate the container.
2. In **Settings → Connections → Games → Streaming from Docker**, set **Stream UDP ports** to \`50000-50019\`.

SoulSync then offers the stream on the address you open it at. If that's a name or a proxy, set **Stream address** to the server's LAN IP. Twenty ports cover twenty streams at once (players and watchers together). Compose users can set \`SOULSYNC_GAMES_UDP_PORTS\` and \`SOULSYNC_GAMES_ADVERTISE_ADDRESS\` instead. Or skip all of it and run the container with \`network_mode: host\`.

## "Maximum concurrent sessions reached"

Park or End one of the games listed, or raise the limit (Quality → Games).

## A download says "Not <game>: this file's checksum isn't in the catalog"

The file wasn't a good copy of the game you wanted: another game, a ROM for another system, or a bad dump. It isn't filed, and SoulSync tries the next release.
`
        },
    ],
});
