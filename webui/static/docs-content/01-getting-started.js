registerDocsSection({
    id: 'getting-started',
    needs: 'admin',
    title: 'Getting Started',
    icon: '🚀',
    pages: [
        {
            id: 'gs-overview',
            needs: 'everyone',
            title: 'Overview',
            lede: 'SoulSync is a self-hosted platform that downloads, syncs, and manages your music and video libraries — all from one app.',
            body: `
## What SoulSync does

SoulSync connects to **Spotify**, **Apple Music/iTunes**, **Deezer**, **Discogs**, **Tidal**, **Qobuz**, **YouTube**, and **Beatport** for metadata, and downloads from **Soulseek**, **YouTube**, **Tidal**, **Qobuz**, **HiFi**, and **Deezer**. Your library is served through **Plex**, **Jellyfin/Emby**, or **Navidrome**. It also manages **movies, TV shows, and YouTube channels** on its dedicated video side.

![The dashboard home: the greeting hero with the worker orbs, a disconnected-Plex alert, the Finish setting up checklist, and Playlist Sync at 98%](gs-overview.jpg)

::: cards
### 🎵 Download Music
Search and download tracks in FLAC, MP3, and more from 10 sources (Soulseek, YouTube, Tidal, Qobuz, HiFi, Deezer, Lidarr, SoundCloud, Torrent, and Usenet), with automatic metadata tagging and file organization.
### 🔄 Playlist Sync
Mirror playlists from Spotify, YouTube, Tidal, and Beatport. Missing tracks flow into your wishlist and download automatically.
### 📚 Library Management
Browse, edit, and enrich your music library with metadata from 9 services. Write corrected tags directly to your audio files.
### 🤖 Automations
Schedule tasks, chain workflows with signals, and get notified via Discord, Pushbullet, Telegram, ntfy, Gotify, or a generic webhook.
### ✨ Artist Discovery
Discover new artists via similar-artist recommendations, seasonal playlists, genre exploration, and time-machine browsing.
### 👀 Watchlist
Follow artists and automatically scan for new releases. New tracks land in your wishlist for download.
### 🎬 Movies & TV
A full video side: search, discover, track, and download movies, shows, and YouTube channels with its own calendar and collections.
:::

## Music and video, side by side

SoulSync has two sides that share one login:

- **Music side** — downloads, playlist sync, library, discover, automations, and everything in these docs under the music sections.
- **Video side** — movies, TV shows, and YouTube channels, with its own dashboard, search, discover, library, calendar, and tools.

Switch sides with the toggle in the sidebar. Profiles can be limited to one side or given both — see [Per-Profile Side Access](#vid-access).

> [!TIP]
> New here? Run through the [setup wizard](#gs-first-setup) first, then pick a [quick-start guide](#wf-first) that matches what you want to do.
`
        },
        {
            id: 'gs-first-setup',
            title: 'First-Time Setup',
            lede: 'Get from a fresh install to a working library in about five minutes.',
            body: `
## The setup wizard

The first time you open SoulSync, setup takes over the screen. While the welcome page is up it looks around on its own: whether it's running in Docker, and which of Plex, Jellyfin, Navidrome, slskd, Prowlarr, qBittorrent and SABnzbd it can reach (including compose service names like \`slskd\` or \`prowlarr\`). Most steps then start with the answer filled in.

::: steps
1. **Your account**: name the admin profile and choose how SoulSync is unlocked. Leave it open on a private network, lock it with a PIN, or turn on usernames and passwords if it faces the internet.
2. **What it's for**: music, movies and TV, YouTube channels, podcasts, audiobooks. Later steps only ask about what you pick.
3. **Media server**: Plex signs in with a code at plex.tv/link (no token hunting); Jellyfin and Navidrome take their address and key. Once connected you pick the music, movies and TV libraries by name, with their sizes. Or choose **No server** and SoulSync keeps the library itself.
4. **Folders**: every folder is checked as you type: does it exist, can SoulSync write there, how much space is free, and where your media server reads the same library from. Docker installs start on the container paths, other installs on folders next to the app.
5. **Download sources**: an ordered list, tried top to bottom. HiFi and YouTube are already in because they need no account; Soulseek goes first when slskd was found. Tidal and Qobuz sign in right here. Pick a quality preset (Audiophile, Balanced or Space saver) on the same page.
6. **Metadata and accounts**: the main catalogue (Deezer, Apple Music or Spotify) and optional Spotify, ListenBrainz and Last.fm accounts.
7. **Movies and TV** (if picked): a TMDB key, Prowlarr and a download client, each with its own check.
8. **Make it yours**: the artists you play most on your server come pre-picked to follow, and you can paste a playlist link to mirror.
9. **Ready**: everything is saved and checked for real. Anything amber has a **Fix** button that jumps back to its step.
:::

**Finish later** closes setup without saving; it comes back next time, where you left off (passwords and keys are never kept in the browser). Whatever you skip shows up as a **Finish setting up** checklist on the dashboard, and ticks itself off when you do it anywhere in the app.

While your library has no music yet, the dashboard also shows **Get your first music**: search for something, paste a playlist link, bring in files you have (they are tagged and moved into your library), or put artists on your Watchlist. **Show me how** walks you through the first download. With a media server, scan it first. The card leaves with the first song.

> [!TIP]
> Moving to a new machine? **Restore from a SoulSync backup** on the welcome page loads a config export and skips setup.

To see setup again without touching your install, open **Settings → System → Developer → Setup preview**. It runs the real flow, saves nothing, and keeps a Preview tag in the corner.

![The Finish setting up checklist on the dashboard, with the five first-run steps](gs-first-setup.jpg)

## The four things SoulSync needs

If you skipped the wizard (or want to double-check), open **Settings** and confirm these:

::: steps
1. **Download source** — connect at least one: Soulseek (slskd), YouTube, Tidal, Qobuz, HiFi, or Deezer. Soulseek offers the best quality selection; the others work as alternatives or fallbacks in Hybrid mode.
2. **Media server** — connect Plex, Jellyfin, or Navidrome so SoulSync knows where your library lives and can trigger scans.
3. **Spotify (recommended)** — connect Spotify for the richest metadata. Create an app at [developer.spotify.com](https://developer.spotify.com), enter your Client ID and Secret, then click Authenticate.
4. **Folders** — set your input and output paths under **Settings → Library → Folders**. The output path must be a folder your media server monitors. See [Folder Setup](#gs-folders) — this is where most setup problems come from.
:::

> [!TIP]
> You can start using SoulSync with just one download source. Spotify and other services add metadata enrichment but aren't strictly required — iTunes/Apple Music and Deezer are always available as free fallbacks.

## What to do next

1. **Download one album** — verifies your folders and post-processing work end to end ([guide](#wf-download)).
2. **Add 5–10 artists to your Watchlist** — seeds discovery recommendations and new-release scanning.
3. **Glance at Automations** — system automations like auto-scan watchlist and auto-backup are ready to enable.
4. **Explore Discover** — once your watchlist has artists, recommendations and playlists appear here.
`
        },
        {
            id: 'gs-connecting',
            title: 'Connecting Services',
            lede: 'Every service SoulSync integrates with, what it is for, and what credentials it needs.',
            body: `
## Service reference

| Service | Purpose | Auth required |
|---------|---------|---------------|
| **Spotify** | Metadata source (artists, albums, tracks, cover art, genres) — selectable as primary, needs auth | OAuth — Client ID + Secret |
| **iTunes / Apple Music** | Fallback metadata source, always free, no auth needed | None |
| **Soulseek (slskd)** | Download source — P2P network, best for lossless and rare music | URL + API key |
| **YouTube** | Download source — audio extraction via yt-dlp | Optional: cookies for age-restricted content |
| **Tidal** | Download source + playlist import + enrichment | OAuth — Client ID + Secret |
| **Qobuz** | Download source + enrichment | Username + Password, or auth token |
| **HiFi** | Download source — free lossless via community API | None |
| **Deezer** | Default primary metadata source + download source + user playlists | ARL cookie token |
| **Discogs** | Enrichment — genres, styles, labels, catalog numbers, community ratings | Personal Access Token (free) |
| **Plex** | Media server — library scanning, metadata sync, audio streaming | URL + Token |
| **Jellyfin / Emby** | Media server — library scanning, playlist sync, audio streaming | URL + API Key |
| **Navidrome** | Media server — auto-detects changes, audio streaming | URL + Username + Password |
| **Last.fm** | Enrichment — listener stats, tags, bios, similar artists | API Key |
| **Genius** | Enrichment — lyrics, descriptions, alternate names | Access Token |
| **AcoustID** | Audio fingerprint verification of downloads | Your linked AcoustID account (from 2027) |
| **ListenBrainz** | Listening history and recommendations | Token |

![The Services panel in Settings: a card for every integration, each showing whether it is configured, not set up, or needs no key](gs-connecting.jpg)

> [!NOTE]
> Enrichment workers run automatically in the background once services are connected. Hover the worker orbs in the dashboard header to see what each one is doing — see [Enrichment Workers](#dash-workers).

## Tips per service

- **Spotify** — create the app at [developer.spotify.com](https://developer.spotify.com/dashboard), then paste the Client ID and Secret into SoulSync and click Authenticate. The **Redirect URI** in SoulSync must also be registered in the Spotify dashboard and match **exactly** (scheme, host, port, path). Spotify only allows plain \`http://\` for loopback addresses — use \`http://127.0.0.1:8888/callback\` when SoulSync runs on the same machine as your browser (note: \`localhost\` is rejected, use the literal IP). **NAS / Docker / remote server:** Spotify requires **HTTPS** for anything that isn't loopback. Put an HTTPS proxy in front of SoulSync, paste the proxy's URL (e.g. \`https://<your-host>/callback\`) into the **Redirect URI** field under Settings → Connections → Spotify, and register that exact same URI in the Spotify dashboard. With Tailscale: \`sudo docker exec tailscale tailscale serve --bg --https=443 http://127.0.0.1:8008/\` — this assumes the tailscale container can reach SoulSync at 127.0.0.1:8008 (host networking, or SoulSync running on the host); otherwise substitute SoulSync's container address — then register \`https://<nas-name>.<tailnet>.ts.net/callback\`. The dashboard edit can be done from any browser, but click Authenticate from one that can reach the URL. Signing in again always replaces the old sign-in, so you can change the account or the Spotify app at any time.
- **slskd** — SoulSync talks to slskd over HTTP. In Docker, use the container name (e.g. \`http://slskd:5030\`); outside Docker, \`http://localhost:5030\`. Paste the API key from slskd's own config.
- **Deezer ARL** — copy the \`arl\` cookie value while logged into deezer.com in your browser's dev tools.
- **Qobuz** — username + password works for most accounts; if login fails, a user auth token captured from the Qobuz web player's dev tools also works.
- **Discogs / Last.fm / Genius / AcoustID** — all offer free API keys/tokens from their developer pages; they only power enrichment, so connect them whenever convenient.
`
        },
        {
            id: 'gs-interface',
            needs: 'everyone',
            title: 'Understanding the Interface',
            lede: 'How SoulSync is laid out and where everything lives.',
            body: `
## Layout

SoulSync uses a **sidebar navigation** layout. The left sidebar holds links to every page, a media player at the bottom, and service status indicators. The main content area changes with the selected page. A **music/video toggle** in the sidebar switches between the two sides of the app.

![App layout with the sidebar navigation, media player, and main content area](gs-interface.jpg)

Pages that belong together share one sidebar entry, on every side of the app, with tabs at the top of the page to move between them:

- **Wanted**: Wishlist, Watchlist and Requests
- **Downloads**: Downloads and Import
- **Maintenance**: Tools, Automations and Issues

The entry's count is the one that needs you most; each tab has its own. If your profile can only open one of an entry's pages, the sidebar shows that page by its own name.

## Music side pages

- **Dashboard** — system overview, library stats, worker orbs
- **Sync** — import and manage playlists from Spotify, YouTube, Tidal, Deezer, Beatport, ListenBrainz
- **Search** — find and download music via enhanced or basic search
- **Discover** — new artists, curated playlists, genre browsers, time machine, artist map
- **Wanted**
  - **Wishlist** — the songs SoulSync is still looking for, and retries until it has them
  - **Watchlist** — the artists, labels and shows you follow; their new releases go on the Wishlist
  - **Requests** — what other profiles asked for, waiting for a yes
- **Downloads**
  - **Downloads** — live download queue with progress, candidates, and retries
  - **Import** — import existing files with album/track matching
- **Library** — browse and manage your collection, standard or enhanced views
- **Playlist Explorer** — build and explore playlists from your library (opens from the Playlists page)
- **Stats** — listening stats and history
- **Podcasts / Audiobooks** — spoken-word libraries
- **Maintenance**
  - **Tools** — what the repair jobs found, the jobs themselves, and scans you start by hand
  - **Automations** — scheduled tasks and event-driven workflows
  - **Issues** — problems people reported by hand
- **Settings** — services, download preferences, quality profiles, backups, and more

## Show only what you use

That's a lot of pages, and most people use a few. **Customize**, at the bottom of the sidebar, opens **Make SoulSync yours**. Pick **Simple** (music, Discover, playlists and import) or **Everything**, then switch single parts on or off. A part you switch off leaves the sidebar, the dashboard and the tabs that lead to it. It keeps working in the background, and it comes back with the same switch. Those switches are yours alone. **For the whole server**, at the top, an admin turns Music, Movies & TV, Games, Audiobooks or Podcasts off for everyone, and then nothing of it runs at all. Here for the music alone? **Music only** turns the other four off at once. Each profile picks its own, and an admin can set it for someone and lock it. See [Show Only What You Use](#prof-features).

## Video side pages

- **Video Dashboard, Search, Discover, Library** — the movie/TV equivalents of the music pages
- **Watchlist / Wishlist** — followed people, studios, and wanted titles
- **Downloads** — video download queue, import lists, blocklist
- **Calendar** — upcoming episode air dates and movie releases, plus an iCal feed
- **Tools** — overlay studio, collection manager, library maintenance

## Service Status

The bottom of the sidebar shows an admin what the side they're on runs on, each with a light: green is set up, red isn't.

- **Music**: the metadata source, the media server and the download source
- **Video**: TMDB / TVDB, the media server and the download order
- **Games**: IGDB / ScreenScraper, the game host and the download order. An amber light means an update for the game host or the remote play bridge waits in Settings

Click a line to see more and to get to its place in Settings. The bolt next to a line tests the connection.

## Version and updates

Click the **version number** in the sidebar footer to open the **What's New** modal with release notes for every feature and fix. SoulSync automatically checks for updates by comparing your running version against the latest GitHub commit — the version button glows when an update is available (green for routine, yellow for major, red for critical). Docker users are notified when a new image is available.

> [!TIP]
> Press \`?\` or \`F1\` anywhere, or click the **?** at the bottom right, to open help beside the page you are on. \`Ctrl K\` searches help, settings, pages and actions from anywhere. See [The Help Button](#ts-help).
`
        },
        {
            id: 'gs-folders',
            title: 'Folder Setup (Downloads & Music Library)',
            lede: 'The three folders SoulSync uses — and the Docker pitfalls that cause most setup issues.',
            body: `
## The three folders

SoulSync uses **three folders** to manage your music files. **Most setup issues come from incorrect folder configuration** — especially in Docker. Read this section carefully.

> [!WARNING]
> **Docker users — there are TWO steps, not one!**
>
> **Step 1:** Map your volumes in \`docker-compose.yml\` — this makes folders *accessible* to the container.
> **Step 2:** Configure the paths in **SoulSync Settings → Library → Folders** — this tells the app *where to look*.
>
> Setting up docker-compose volumes alone is **not enough**. If you skip Step 2, downloads will complete but nothing will reach your music library folder, post-processing will fail silently, and tracks will re-download repeatedly.

| Folder | Default (Docker) | Purpose |
|--------|------------------|---------|
| **Download folder** | \`/app/downloads\` | Where slskd/YouTube/Tidal/Qobuz initially saves files. A **temporary holding area** — files should not stay here. |
| **Music library folder** | \`/app/Transfer\` | Where post-processed files are moved after tagging and renaming. This **must** be the folder your media server monitors. In Docker this is the \`/app/Transfer\` mount. |
| **Import Folder** | \`/app/Staging\` | For the Import feature only. Drop audio files here to import them via the Import page. |

![Settings folder paths for downloads, library output, and import](gs-folders.jpg)

## How files flow

> [!NOTE]
> **The complete download-to-library pipeline:**
>
> **1.** You search for music in SoulSync and click download
> **2.** SoulSync tells slskd to download the file → slskd saves it to its download folder
> **3.** SoulSync detects the completed download in the **Download folder**
> **4.** Post-processing runs: AcoustID verification → metadata tagging → cover art embedding → lyrics fetch
> **5.** File is renamed and organized (e.g. \`Artist/Album/01 - Title.flac\`)
> **6.** File is moved from **Download folder** → **Music library folder**
> **7.** Media server scan is triggered → file appears in your library
>
> **If any step fails, the pipeline stops.** The most common failure point is Step 3 — SoulSync can't find the file because the Download folder doesn't match where slskd actually saved it.

## Docker: the full picture

![Docker volume mapping note inside the folder settings](gs-folder-docker.jpg)

In Docker, every app runs in its own isolated container with its own filesystem. **Volume mounts** in docker-compose create "bridges" between your host folders and the container — but SoulSync doesn't automatically know where those bridges go. You tell it via the Settings page.

> [!NOTE]
> **HOST (your server)**
> \`/mnt/data/slskd-downloads/\` ← where slskd saves files on your server
> \`/mnt/media/music/\` ← where Plex/Jellyfin/Navidrome watches
>
> **docker-compose.yml (the bridges)**
> \`/mnt/data/slskd-downloads:/app/downloads\`
> \`/mnt/media/music:/app/Transfer\`
>
> **CONTAINER (what SoulSync sees)**
> \`/app/downloads/\` ← same files as \`/mnt/data/slskd-downloads/\`
> \`/app/Transfer/\` ← same files as \`/mnt/media/music/\`
>
> **SoulSync Settings (what you enter in the app)**
> Download folder: \`/app/downloads\` · Music library folder: \`/app/Transfer\`

## The #1 mistake: not configuring app settings

Many users set up docker-compose volumes correctly but **never open SoulSync Settings to configure the paths**. The app defaults may not match your volume mounts. Go to **Settings → Library → Folders** and verify:

- **Download folder** matches where slskd puts completed files *inside the container* (usually \`/app/downloads\`)
- **Music library folder** matches where you mounted your media library *inside the container* (usually \`/app/Transfer\`)

> [!WARNING]
> "I set up my docker-compose but nothing transfers" almost always means the app settings weren't configured. Docker-compose makes the folders accessible. The app settings tell SoulSync where to look. **Both are required.**

## The #2 mistake: Download folder doesn't match slskd

The **Download folder** in SoulSync must point to the **exact same physical folder** where slskd saves its completed downloads.

> [!NOTE]
> **Both SoulSync and slskd must see the same input folder.**
>
> **slskd container:**
> - slskd downloads to \`/downloads/complete\` inside its own container
> - slskd docker-compose: \`- /mnt/data/slskd-downloads:/downloads/complete\`
>
> **SoulSync container:**
> - SoulSync docker-compose: \`- /mnt/data/slskd-downloads:/app/downloads\` (same host folder!)
> - SoulSync Setting: Download folder = \`/app/downloads\`
>
> **The key:** both containers mount the **same host folder** (\`/mnt/data/slskd-downloads\`). The container-internal paths can differ — what matters is they point to the same physical directory on your server.

## The #3 mistake: using host paths in Settings

In Docker, paths entered in SoulSync's Settings must be **container-side paths** (the right side of the \`:\` in your volume mount), **not** host paths (the left side). SoulSync runs inside the container and can only see its own filesystem.

|  | Setting value | Result |
|--|---------------|--------|
| ✅ | \`/app/downloads\` | Correct — container-side path (right side of \`:\`) |
| ✅ | \`/app/Transfer\` | Correct — container-side path (right side of \`:\`) |
| ❌ | \`/mnt/data/slskd-downloads\` | Wrong — host path (left side of \`:\`), doesn't exist in the container |
| ❌ | \`./downloads\` | Wrong — relative path, use the full container path |

## Music library folder = your media server's music folder

Your Music library folder must ultimately point to the same physical directory your media server monitors.

> [!TIP]
> **Example with Plex:**
> - Plex monitors \`/mnt/media/music\` on the host
> - SoulSync docker-compose: \`- /mnt/media/music:/app/Transfer:rw\`
> - SoulSync Settings: Music library folder = \`/app/Transfer\`
>
> **Result:** SoulSync writes to \`/app/Transfer\` in the container → appears at \`/mnt/media/music\` on the host → Plex sees it and adds it to your library.

**The hidden staging folder.** Your media server only ever sees a finished file at its final Artist/Album path. Anything SoulSync is still working on (a torrent or usenet track being tagged, an album waiting for its last track, a whole-album upgrade) sits in \`.soulsync_atomic_staging\` inside the music library folder, so the last step is a rename on the same drive and nothing half done is ever scanned. The folder holds \`.ignore\`, \`.ndignore\` and \`.plexignore\` files so Jellyfin, Navidrome and Plex skip it even with hidden folders turned on. Leave it there: SoulSync clears what a restart left behind on its own.

## Moving the music library folder

To move it (say from \`/app/Transfer\` to \`/music\`), change both halves: the volume mount in docker-compose and **Settings → Library → Folders → Music library folder**. Restart the container. Your files keep playing straight away, but the library still remembers the old locations until you run **Tools → Update File Locations** (check, then update). A library scan also catches up on its own once the old folder is gone. Only the library's records change, never the files, and a run can be undone from the same card.

## Complete docker-compose example (slskd + SoulSync)

\`\`\`yaml
services:
  slskd:
    image: slskd/slskd:latest
    volumes:
      # slskd saves completed downloads here
      - /mnt/data/slskd-downloads:/downloads
      - /docker/slskd/config:/app

  soulsync:
    image: boulderbadgedad/soulsync:latest
    volumes:
      # SAME host folder as slskd — this is the key!
      - /mnt/data/slskd-downloads:/app/downloads
      # Your media server's music folder
      - /mnt/media/music:/app/Transfer:rw
      # Config, logs, staging, database
      - /docker/soulsync/config:/app/config
      - /docker/soulsync/logs:/app/logs
      - /docker/soulsync/staging:/app/Staging
      - soulsync_database:/app/data

# Then in SoulSync Settings:
# Download folder: /app/downloads
# Music library folder: /app/Transfer
\`\`\`

## Setup checklist

Go through every item — if you miss any single one, the pipeline breaks:

::: steps
1. **slskd's folder is mounted in SoulSync's container** — both containers must mount the **same host directory**. The host paths (left side of \`:\`) must be identical.
2. **Media server's music folder is mounted as your music library folder** — mount the folder your Plex/Jellyfin/Navidrome monitors as \`/app/Transfer\` with \`:rw\` permissions.
3. **SoulSync Settings are configured** — open **Settings → Library → Folders**. Set Download folder to \`/app/downloads\` and Music library folder to \`/app/Transfer\` (or whatever container paths you used on the right side of \`:\`).
4. **slskd URL and API key are set** — in **Settings → Downloads → Sources**, open **Soulseek** and enter your slskd URL (e.g. \`http://slskd:5030\`) and API key.
5. **PUID/PGID match your host user** — run \`id\` on your host and set those values in docker-compose. Both slskd and SoulSync should use the same PUID/PGID.
6. **Test with one track** — download a single track and watch the logs. If it downloads but never reaches your music library folder, the paths are wrong.
:::

## Permissions

If paths are correct but files still won't move into your music library folder, it's usually permissions. SoulSync needs **read + write** access to all three folders.

- Set \`PUID\` and \`PGID\` in docker-compose to match the user owning your music folders (run \`id\` on your host — usually 1000/1000)
- Ensure the music library folder is writable: \`chmod -R 755 /mnt/media/music\` (your actual host path)
- If using multiple containers (slskd + SoulSync), both must use the **same PUID/PGID**
- NFS/CIFS mounts may need extra permissions — test with a local folder first to isolate the issue
- **Some files owned by root** (\`ls -ln\` shows 0 for some songs and 1000 for others, often after another container wrote them as root): SoulSync can add new albums but can't retag, move or delete those. Give the whole folder to SoulSync's user: \`sudo chown -R 1000:1000 /mnt/media/music\` (your PUID:PGID and host path). The folder check in **Settings → Library → Folders** names who SoulSync runs as, who owns the folder, and how many files inside it can't change.

## Verifying your setup

::: steps
1. **Verify downloads are visible:** \`docker exec soulsync ls -la /app/downloads\` — you should see slskd's files. If empty or "No such file or directory", the volume mount is wrong.
2. **Verify the music library folder is writable:** \`docker exec soulsync touch /app/Transfer/test.txt && echo "OK"\` — then confirm \`test.txt\` appears in your media server's music folder on the host. Delete it after.
3. **Verify permissions:** \`docker exec soulsync id\` — uid/gid should match your PUID/PGID.
4. **Verify app settings:** open Settings → Library → Folders. Confirm Download folder and Music library folder show container paths (like \`/app/downloads\`), not host paths.
5. **Test a single download** — search for a track, download it, watch the logs. Enable DEBUG logging in Settings for full detail.
:::

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| Files download but never reach the music library folder | App settings not configured — volumes are set but Settings still have defaults | Open **Settings → Library → Folders** and set the Download Folder and Music Library Folder to your **container-side** mount paths |
| Post-processing log is empty | Download folder doesn't match where slskd saves files in the container | Run \`docker exec soulsync ls /app/downloads\` — the Download folder in Settings must match exactly |
| Same tracks downloading repeatedly | Post-processing fails so SoulSync thinks the track never completed | Fix folder paths first; once post-processing works, files move to the music library folder and are recognized |
| Files not renamed properly | Post-processing isn't running (path mismatch) or organization disabled | Verify file organization is on in **Settings → Library → Naming**; fix the Download folder first |
| Permission denied in logs | Container user can't write to the music library folder | Set PUID/PGID to match the host owner; \`chmod -R 755\` the music library folder on the host |
| Media server doesn't see new files | Music library folder doesn't map to the monitored folder | Ensure the **host path** in your SoulSync volume mount is the folder Plex/Jellyfin/Navidrome watches |
| File paths still show the old folder after moving the library | The library remembers where files were, not where they are now | Run **Tools → Update File Locations**: check, then update. See [Moving the music library folder](#gs-folders) |
| slskd works alone but not via SoulSync | slskd's folder and SoulSync's Download folder are different physical locations | Both containers must mount the **same host directory** — check the left side of \`:\` in both |

> [!TIP]
> **Still stuck?** Enable DEBUG logging in Settings, download a single track, and check \`logs/app.log\`. If the post-processing log is empty, the issue is almost certainly a path mismatch — SoulSync never found the file to process.
`
        },
        {
            id: 'gs-docker',
            title: 'Docker & Deployment',
            lede: 'Installing SoulSync with Docker, Unraid, or plain Python — plus release channels and environment variables.',
            body: `
## Docker (recommended)

\`\`\`bash
curl -O https://raw.githubusercontent.com/Nezreka/SoulSync/main/docker-compose.yml
docker compose up -d
# open http://localhost:8008
\`\`\`

The image runs as a non-root user with \`PUID\` / \`PGID\` / \`UMASK\` support, and bundles ffmpeg, fpcalc (AcoustID), Deno, and a current yt-dlp.

| Port | Used for |
|------|----------|
| \`8008\` | Web UI and API |
| \`8888\` | Spotify OAuth callback |
| \`8889\` | Tidal OAuth callback |

## Release channels

| Channel | Image | What it is |
|---------|-------|------------|
| **Stable** | \`boulderbadgedad/soulsync:latest\` | Promoted from \`dev\` to \`main\` when a release is ready. Recommended. |
| **Pinned** | \`boulderbadgedad/soulsync:3.4.5\` | A permanent tag for each stable release |
| **Dev** | \`ghcr.io/nezreka/soulsync:dev\` | Rebuilt on every push to \`dev\` — newest features, occasional rough edges |
| **Nightly** | \`ghcr.io/nezreka/soulsync:nightly\` | Built at 04:00 UTC when \`dev\` changed that day |

To switch channels, change \`image:\` in \`docker-compose.yml\`, then \`docker compose pull && docker compose up -d\`.

## Unraid

Install from **Community Applications**, or add the template manually:

\`\`\`
https://raw.githubusercontent.com/Nezreka/SoulSync/main/templates/soulsync.xml
\`\`\`

Set \`PUID\` / \`PGID\` to match your share permissions (default 99 / 100). For the dev channel, change the container's **Repository** to \`ghcr.io/nezreka/soulsync:dev\`.

## Python (no Docker)

\`\`\`bash
git clone https://github.com/Nezreka/SoulSync
cd SoulSync
python -m pip install -r requirements.txt

# build the web UI (Docker does this for you)
cd webui && npm ci && npm run build && cd ..

gunicorn -c gunicorn.conf.py wsgi:application
# open http://localhost:8008
\`\`\`

Requires Python 3.11.

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| \`DATABASE_PATH\` | \`database/music_library.db\` | **File path** of the SQLite music database (Docker: \`/app/data/music_library.db\`). Mount a named volume here to persist data — never a host path (SQLite corruption risk). |
| \`VIDEO_DATABASE_PATH\` / \`AUDIOBOOK_DATABASE_PATH\` / \`GAMES_DATABASE_PATH\` / \`PLAYER_DATABASE_PATH\` | beside the music database | Move one database somewhere else. Unset, each sits in the data folder (the folder \`DATABASE_PATH\` is in). Docker sets all four on \`/app/data\`. |
| \`SOULSYNC_CONFIG_PATH\` | \`config/config.json\` | **File path** of \`config.json\`. The encryption key (\`.encryption_key\`) lives next to the database, not in config. |
| \`SOULSYNC_COMMIT_SHA\` | (auto) | Baked in at build time. Used for update detection against GitHub's latest commit. |
| \`PUID\` / \`PGID\` / \`UMASK\` | — | Run-as user/group and file creation mask. Match these to your host user. |

## Key volume mounts

| Mount | Container path | What goes here |
|-------|---------------|----------------|
| slskd downloads | \`/app/downloads\` | Same physical folder slskd writes completed downloads to |
| Music library | \`/app/Transfer\` | Your media server's monitored music folder (\`:rw\`) |
| Staging | \`/app/Staging\` | (Optional) Drop files here for the Import feature |
| Config | \`/app/config\` | \`config.json\`, read once on the very first start. Settings live in the database |
| Logs | \`/app/logs\` | \`app.log\`, post-processing logs |
| Database | \`/app/data\` | database + \`.encryption_key\` + \`server_key\` (sit next to the db, not in config) — **Named volume only** — never a host path |

> [!WARNING]
> **Database volume:** always use a named volume (\`soulsync_database:/app/data\`), never a host path mount. Host path mounts can cause SQLite corruption, especially on networked filesystems or when permissions don't align.

> [!NOTE]
> **Without Docker, where your data lives:** one data folder, the folder \`DATABASE_PATH\` points into (\`database/\` in the app folder when it is unset). It holds every database, \`.encryption_key\`, \`server_key\`, \`player-cache/\` and every automatic backup. If your updates replace the app folder (a Proxmox script, an unpacked release), set \`DATABASE_PATH\` outside it. Before 3.7.4 the video and audiobook databases and the encryption key stayed in the app folder's \`database/\` even then; 3.7.4 moves them into the data folder when it starts (checked copy, old file renamed \`.migrated\`, never overwriting, and System Health says when two copies differ). To recover from an update that emptied your video library: stop SoulSync, copy the old \`video_library.db\` (with its \`-wal\`), \`audiobooks.db\`, \`.encryption_key\` and the \`*.backup_*\` files into the data folder, start it again. Profile pictures (\`avatars/\`), playlist covers (\`playlist_covers/\`) and game saves (\`games_saves/\`) live there too from 3.7.4: they are copied on first start from \`storage/\` and \`config/games_saves/\` (old folders renamed \`.migrated\`). In Docker they now sit on the \`/app/data\` volume, so profile pictures and covers survive a recreate.

> [!NOTE]
> **Podman / rootless Docker:** supported — the entrypoint handles permission alignment automatically.
>
> **Config migration:** when upgrading from older versions, SoulSync automatically migrates \`config.json\` settings into the database on first startup. No manual migration needed. After that the file is not read again: change settings in the browser, editing \`config.json\` does nothing.
`
        },
    ]
});
