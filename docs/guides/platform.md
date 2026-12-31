# Platform

## Automations

A visual **WHEN → DO → THEN** builder shared by music and video.

| Step | What you can use |
|---|---|
| **When** | Schedules (interval, daily, weekly and monthly times, app start). Events (downloads, quarantines, new releases, watchlist changes, playlist syncs, imports, maintenance findings). External (webhooks and signals from other automations). |
| **Do** | Process wishlist, scan watchlist, run a full **playlist pipeline**, update the database, import listening history, run maintenance, clean up, back up, search & download, or run your own scripts. |
| **Then** | Discord, Telegram, Pushbullet, ntfy, Gotify, a webhook, a script, or a signal that chains into another automation, with per-step conditions and `{variables}` (download and import events carry the file's `{path}`, `{album_path}`, `{profile}` and its MusicBrainz and library ids). |

- **One page to see it working**: the next 24 hours as a timeline, what needs attention (counted over the last day, not just the last run), the playlists that sync themselves, and an Activity view of what every automation did.
- **Notes that land**: every outgoing note (automation steps and the video side's Connections) is written to an outbox first. One that fails because the other end is down or busy tries again (1, 2, 4, 8 and 16 minutes later); one that still fails, or can't work (a 404, a bad token), waits on Activity with the reason and a **Replay** button for admins. A run says when a note is queued to retry instead of calling it sent.
- **Secrets kept secret**: webhook URLs, tokens, passwords and custom header values are encrypted at rest with the same key as every other saved credential, shown masked in the app and the API, and kept as they were when you save without retyping them. Existing configs are encrypted on start.
- **Automation Hub**: install ready-made pipelines in one click, such as *Playlist Pipeline (All-in-One)*, *New Music Pipeline*, *Nightly Operations*, *Quality Assurance Pipeline* and *Full Hands-Free Pipeline*.

## Profiles & access

- **Profiles** with avatars, PINs and a home page.
- **People and access** (Settings > People): one place for who can do what.
  - **Global policy**: the most any member can have. Admins are never limited.
  - **Templates**: Adult, Teen, Kids, Guest and your own. Change a template and everyone following it changes too.
  - **Personal changes**: only what differs from someone's template is kept, with reset per row, per category or all at once.
  - **The editor** shows where every value comes from (their template, a change of their own, or the policy holding it down) and sums it up as "What Maya can do".
  - **Per media type**: Download right away, Ask first or Can't request for music, movies, TV, audiobooks and podcasts separately, with movies and TV as separate switches (a TV-only profile works everywhere).
  - **Request quality**: which quality profiles each person can ask for, per movies and TV, which ones always need your OK (4K always asks), and what they start on. One allowed means no menu.
  - **Moderators**: a member who approves and declines other people's requests and manages issues, never settings, people or tools.
  - **A request limit per kind**: music, movies and TV each have their own (YouTube counts with TV), and the People list shows asks used per person, per kind.
  - **Members see only what they can use**, with a "What you can do" card on their own account page. That covers help too: Help & Docs and the help search show a member only the guides for what they can use, the notification panel holds their own notes, downloads and automations (the server's health, numbers and jobs are the admin's, and so are the enrichment workers and Manage Workers on both dashboards), and library actions that download right away (Automatic Search, Enhance Quality) are there only for a profile that may download.
  - **Import from Plex**: a profile for everyone your Plex server is shared with, picked one by one or all at once, with their Plex name and picture, on the template you choose. Each is linked to their Plex account, so Sign in with Plex lands on it and Seerr apps can ask for them before they ever sign in; anyone already here is never imported twice.
  - Add person, invites, Plex imports and Plex / OIDC sign-ups start from a template. Every route on the server checks the same rules, and so do automations, scans, Seerr apps and other background adds.
- **Per-profile everything**: watchlists, wishlists, playlists, queues, listening history, the player's rows, sidebar and notifications, and which libraries each profile sees. A shared device switches profiles behind the profile's PIN.
- **My Account** for non-admins: their own Spotify, Tidal, ListenBrainz and Last.fm, and their own media-server identity (Plex Home user, Jellyfin / Navidrome login).
- **Make SoulSync yours**: every profile picks what shows up, from **Customize** at the bottom of the sidebar (or Settings → Appearance). Start from **Simple** or **Everything**, then switch single parts on or off. Each template has its own Sidebar & look, and admins can set it for one person and lock it. An admin can turn a whole side (Music, Movies & TV, Games, Audiobooks, Podcasts) off for everyone with one switch, or everything but the music with **Music only**: nothing of it runs or loads, and **Free up space** removes what it built (after a backup), never your media.
- **A personal library on the shared pool**: a profile set to personal sees only its own music (what it asked for, liked, keeps in playlists or played lately) in the player, music apps and mixes, while the files stay one pool on disk.
- **Own library per profile** (Plex / Jellyfin / Navidrome 0.58+): a profile can have its own folder and server library. On Navidrome the profile picks its library under its own Navidrome login; its scans read only that library and its playlists are written as that user.
- **Content caps**: G / PG / PG-13 / R per profile for movies, with TV following it or set on its own, and hide explicit music.
- **Devices and music apps** (Settings > Devices): pair the SoulSync Player app or a Subsonic music app to one profile, play only. Search and filter a long list, and unpair the ones nobody uses any more together. See [Remote streaming](remote-streaming.md#remote-streaming).

### Security

- An admin PIN with brute-force limits, or full **username/password login** with recovery questions.
- Each server has its own identity (`server_key` next to the database) and a **server fingerprint** under Settings > System > Security that paired apps show too. Database backups carry it, encrypted: keep backups private, and never run a restored copy next to the original.
- Sign in with Plex (a Plex Home shows everyone in it, with their PIN when they have one, and each lands on their own profile) or with your own OIDC provider, or **OIDC only**, which turns every other sign-in off. If the provider is ever down, `SOULSYNC_OIDC_ONLY_OVERRIDE=off` and a restart let the admin back in with their password. Setup and troubleshooting: [docs/guides/OIDC.md](../../docs/guides/OIDC.md).
- OIDC works with a **public client** (no secret, PKCE S256), signs you out at the provider too (its `end_session_endpoint`), and can make people in an admin group admins when they sign in, only if you turn that on (leaving the group doesn't take it away).
- Or trust a forward-auth header from Authelia, Authentik or oauth2-proxy, from your proxy's address only. Link a proxy username to a profile once (you, or the person with their password or PIN) and the proxy signs them straight in. New proxy users can get their own profile on the sign-up template or a template per group, admin only through an admin groups setting you fill in, and a sign-out address so signing out doesn't sign you straight back in.
- **Confirm it's you**: API keys, invites, backup downloads and restores, deleting a profile, making someone an admin and security changes ask for your password, PIN or a fresh OIDC sign-in again (one confirm lasts 15 minutes by default).
- **Your own API keys**: every profile can have keys that act as it and never as more (read, playback, requests, or admin for admins), shown once and revocable in My Account. Members get them when you turn that on, and with one another app can show and change their own wishlist and watchlist and search for what to add. Admin keys from Settings keep working as before.
- Reverse-proxy and sub-path aware.

<details>
<summary><b>How Customize works</b></summary>

<br>

- **Simple** is music, Discover, playlists and import. **Everything** is everything.
- Parts you can switch: Discover, playlist sync, Explorer, Import, stats, music videos, Sample Studio, podcasts, audiobooks, the video side (or just its Discover and Calendar), chat, automations and tools.
- Hidden parts leave the sidebar, the dashboard and the tabs that lead to them, but keep working, unless an admin pauses podcast or audiobook jobs once every profile has hidden them.
- A link to a hidden part still opens, with a note that brings it back in one click.
- First-run setup starts you off with what you said SoulSync is for, and profiles from before ask once, right above the Customize button.
- Search, library, watchlist, wishlist, downloads and settings never hide.
- What someone can open at all is their permissions (Settings > People). Customize only decides what shows of that.
- Each template's **Sidebar & look** is what its followers see. Admins can set it for one person in their editor. With **Let them change it** off, they see exactly what you set and Customize goes away for them.

</details>

## Games

Retro games, played in the browser and the apps from your own server.

- **A verified library**: every dump is checked against No-Intro and Redump DATs before it's filed, so a game is the real thing and lands under its own region and revision. Import a folder, or index a Batocera, RomM or EmulationStation collection **where it sits**, read only (zips and 7z too), step by step: review the consoles found, fetch the catalogs they need, then follow the indexing from any visit to Import, pause and resume it (even across a restart) and keep a per-console report of what was found.
- **Bring in what you already scraped**: a Batocera, EmulationStation or ES-DE collection's gamelists, or a RomM server (read only, over its API), previewed against your verified games first: titles, descriptions, release info, companies, genres, players, artwork, videos and manuals. Media is used where it sits or copied, online sources are asked only for what's still missing, and fields you lock or edit by hand are never overwritten.
- **Get what you're missing**: search Prowlarr and Soulseek from any game's page, ranked by your region order and disc format, with a wishlist that keeps looking and a watchlist for a series, a developer or a publisher. A download that verifies as another game, or another edition of the one you wished for, is refused and its file removed. Each wish gets 8 downloads and never grabs a file, checksum or failing peer twice; a run of downloads too fast pauses them all with a notification, and the Downloads page shows every wish's attempts and blocklist. PC releases are never taken for a console.
- **Experimental PS3, Xbox and Xbox 360**: install RPCS3, xemu or Xenia Edge in Games settings. Supply PS3UPDAT.PUP for PS3, or mcpx_1.0.bin and Complex_4627v1.03.bin for Xbox. Keep an xbox_hdd.qcow2 seed available for xemu builds that require one. Xbox 360 needs no BIOS. Use a fast x86-64 CPU and a GPU with a Vulkan driver. Save in game before exiting. They show up everywhere the other consoles do: Browse by console, Search, Wishlist, Watchlist, Import and collection indexing. See [setup and limitations](../../docs/games-vulkan.md).
- **PS3 and Xbox 360 updates and DLC**: drop the PKG (with its .rap license) or STFS package next to the game or in an updates folder and SoulSync attaches it to the game by title ID. The game page lists them under Updates & DLC, with install, remove and a scoped search. They install once into shared storage and every profile gets them at launch, with its own saves.
- **Play from the server**: the game runs on SoulSync and streams to the browser, the app and the TV app over WebRTC, with your controller, keyboard or, on a phone, on-screen controls laid out like that console's pad. Save states, Instant Resume where you left off (never over a newer in-game save, and also after an update or restart of SoulSync), multi-disc games with a Next disc button, a second controller is player 2, a friend can join for co-op from another screen (on the same profile too, so four kids on one profile are four players), and **handoff** moves the game to another screen where you left it. A game that takes a keyboard (some Dreamcast ones) offers one: **Keyboard** in the app's in-game menu, on a TV too, or **Type in the game** in the browser.
- **Game mode**: while a game streams, heavy background work waits (network work keeps going) so the emulator keeps its CPU and GPU.
- **Every game keeps its own save**, on the server and per profile, with backups to go back to. A PlayStation, PS2 or Dreamcast game has a memory card of its own and a Sega CD game a memory of its own, so games don't fill up each other's card or touch each other's saves. An admin can have a console's games share one again in the emulator's settings.
- **Remote play**: pair your PS5, PS4 or a PC running Sunshine or Apollo and play it from the Games page, a TV or a phone. A PC streams in up to 4K with HDR and 5.1 or 7.1 sound, a PS5 in 1080p with HDR, as far as the screen and speakers in front of you take it. A PlayStation controller can be one on the PC too, with its own buttons in the games that know it. Pair a console once per PSN account and choose who plays as whom.
- **Watch live games**: anyone on the server can watch a game someone's playing from **Watching now**, on the web, the app, the TV app and Roku, unless their age rating rules the game out. Playing needs Games access; watching doesn't.
- **Requests and issues** work the way they do for music and video, and the admin decides who may play, request and download, per profile.
- **Cores, BIOS and the game host** are managed from the games settings: install a core, upload or organise BIOS files, update the host built for your server.

## Chat & arcade

Soulseek rooms and private messages through slskd, in a Discord-style layout.

- Channels and threads, replies, reactions, mentions, pins, GIFs, link previews and file sharing.
- `/np`, `/want`, `/poll` and friends.
- **Room activities**: a shared YouTube **jukebox** with voting, **Watch Together**, polls and trivia.
- **Arcade**: chess, Connect 4, Battleship, Othello and Gomoku, plus a slot machine. Everyone's client computes the same game state from the room messages, so no game server is needed, with room-vs-player voting and commit-reveal boards so nobody can cheat.
- Browse a peer's shares and download from them.

## API & webhooks

| | |
|---|---|
| **REST API** | `/api/v1` covers library, search, wishlist, watchlist, downloads, playlists, discover, settings, profiles and video. Keys are hashed at rest and rate limited. |
| **Inbound request webhook** | `POST /api/v1/request` with a query and SoulSync searches, matches and downloads it. Good for Discord bots and shortcuts. |
| **MCP server** | `/mcp`, so Claude and other AI apps can search, check your library, download, look after the library (maintenance jobs, findings, metadata history) and change settings through SoulSync with an API key. A read-only key can look but not change anything. |
| **Lidarr compatible API** | `/lidarr`, so request apps that only speak Lidarr (Singarr, MusicSeerr 1.x) can send their album requests to SoulSync instead. |
| **Seerr compatible API** | `/seerr`, so apps built for Seerr (Jellyseerr, Overseerr), like Litefin's Jellyfin plugin, can browse and request movies and shows through SoulSync's video side. Or keep Seerr in front with SoulSync in place of Radarr and Sonarr: Seerr's webhook sends each request to SoulSync, which files it for the matching profile and tells Seerr when it's approved, declined and available. |
| **ReadMeABook** | Keep requesting audiobooks in [ReadMeABook](https://github.com/kikootwo/ReadMeABook) and let SoulSync fill them: it reads ReadMeABook's requests with an admin API token and files each one for the asker's profile (the wishlist, or a request for you when the profile asks first). Map ReadMeABook users to profiles in Settings; someone unmatched is held until you do. ReadMeABook marks the request available itself once its library scan finds the book. |
| **Plugins** | Small Python programs that add rows, pages, menu entries, search results, playlists out of links, songs for a radio or a download source. They can also hear what plays and control your own players. Five come with SoulSync: artist news from music magazines, the soundtrack on a movie's page, lights that follow the movie (Home Assistant or any webhook), a movie picker, and album birthdays. An admin adds those with one click, or any other from GitHub or a zip, in **Settings > Plugins** and says what it may do. Each runs in its own process and is switched off when it keeps breaking. How to write one: [Support/PLUGINS.md](../../Support/PLUGINS.md). |

The MCP server, the Lidarr and Seerr compatible APIs and ReadMeABook are off until you turn them on in **Settings → System → API**. Full reference: [Support/API.md](../../Support/API.md), including [MCP for AI clients](../../Support/API.md#mcp-for-ai-clients).

## Help

- The **?** (or `?`, `F1`) opens a help panel beside the page you are on: live answers for that page, the articles worth reading, and three short tours.
- **Ctrl K** anywhere searches help articles, settings, pages and actions in one list.
- **Health** (admins) checks services, folders, disk, path mapping, workers, the video side and updates, with a fix beside each problem.
- **Report a problem** builds a redacted diagnostics bundle you can read line by line, then opens a prefilled GitHub issue, copies a Discord message or saves a file. **Logs** downloads any log, or all of them as a zip, secrets removed.
- **Problems** (admins) groups the log's warnings and errors: the same error is one problem with how often and when, the latest line and its stack, and a link to the Health check or the article that explains it. **Show lines** shows every line of it, and a line's request or job id shows everything that one web request, download, automation run, repair job or enrichment item wrote. **Mark reviewed** puts it away until it happens again. Errors in the browser (a page crashing, a failed promise) land in the same log and the same list, with the profile's name only.
- **Copy prompt** in Problems gives an AI helper the version, the open problems and read-only links into the help pages. The links carry their own token, never your API key: it opens nothing but the help pages' reads, lasts an hour, and the next prompt or **Stop the links now** ends it.
- Next to `app.log` SoulSync writes `app.jsonl`, the same log as one JSON line each with a request id, a job id and a fingerprint (10 MB x 2 backups, secrets removed). Every response carries its request id in `X-Request-ID`.

## Mobile, PWA & theming

- Fully responsive, and installable as a **PWA** (cover art cached for speed, never stale pages).
- For phones, tablets and TVs, the **[SoulSync Player app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest)** (Android and Android TV) plays everything, with downloads for offline. See [The player](player.md#the-player).
- **Languages**: pick one in Settings > Appearance. English and Russian ship built in, and a language pack (plain JSON) can be uploaded there for the whole server or one profile, or dropped into `config/i18n/`.
- Accent colours (presets or any custom colour), a sidebar visualizer, background particles, worker orbs, and **Reduce visual effects** / **Max performance** switches for low-power devices (kept per device).

---

[All guides](README.md) · [Back to the front page](../../README.md)
