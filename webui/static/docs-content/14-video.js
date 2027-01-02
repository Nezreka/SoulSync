// Video — the full video side: overview, dashboard, search, discover, library,
// detail pages, watchlist, wishlist, downloads, requests, calendar, automations,
// YouTube, tools, import, settings, API reference. (14 + 15 merged.)

// Video: Overview — what the video side is, switching sides, servers, sources, access.
registerDocsSection({
    id: 'video-overview',
    needs: 'video',
    title: 'Video: Overview',
    icon: '🎬',
    pages: [
        {
            id: 'vid-what',
            title: 'What the Video Side Is',
            lede: 'A self-hosted movies & TV manager built into SoulSync — Sonarr/Radarr-class downloading plus overlay and collection studios.',
            body: `
SoulSync's **Video** side is a self-hosted movies & TV manager that lives inside the same app as the music side but runs as an **isolated application** — its own database, its own pages, its own API. Think of it as a Sonarr + Radarr + overlay/collection manager built into SoulSync.

![The video dashboard — the video side's home for movies and TV](vid-overview.jpg)

It connects to **Plex** or **Jellyfin** to read your movie and TV libraries, enriches every title from **TMDB**, **TVDB**, **OMDb**, **fanart.tv**, **Trakt**, **TVMaze**, **AniList** (anime) and **OpenSubtitles**, and can search, grab, organize, and upgrade downloads to fill the gaps in your collection.

::: cards
### 🎬 Movies & TV
Browse your Plex/Jellyfin library, enriched with posters, backdrops, cast, ratings, awards, and format badges (HDR, Dolby Vision, Atmos, channel layout).
### ⬇️ Arr-Class Downloading
Quality profiles, custom formats, import lists, blocklist, upgrade-until-cutoff, and a live download queue with monitored grabs.
### 👀 Watchlist & Wishlist
Follow people and studios, auto-add their upcoming titles, and track everything wanted or below cutoff in one place.
### 🖼️ Overlay & Collection Studios
A Kometa-style overlay template editor and a collection builder that write badges and collections straight back to Plex/Jellyfin.
### 🔧 Library Maintenance
Ten repair jobs that scan for problems — broken files, duplicates, metadata gaps, missing episodes, YouTube ghost files, and more — and fix them, with rich findings.
### 📺 YouTube Channels
Follow YouTube channels and playlists like shows and pull new uploads into the video download pipeline.
:::

> [!NOTE]
> The video side keeps its own database (\`video_library.db\`) completely separate from the music library. Nothing you do on the video side touches your music, and vice versa.
`
        },
        {
            id: 'vid-switch',
            title: 'Switching Sides',
            lede: 'Flip between the Music and Video apps with the side switcher — each side is its own world.',
            body: `
Use the **side switcher** in the app header (the Audio ↔ Video toggle) to flip between the Music and Video apps. Each side has its own navigation, its own pages, and its own settings.

![The side switcher in the sidebar, flipping between the Audio and Video apps](vid-switch.jpg)

A handful of pages are **shared** across both sides — **Chat**, **Issues**, and this **Help & Docs** page — so you land on the same page no matter which side you were on. Everything else is side-specific: the video sidebar shows Dashboard, Search, Discover, Library, Watchlist, Wishlist, Downloads, Requests, Calendar, Automations, Tools, and Settings for the video side.

> [!TIP]
> Your last-used side is remembered in this browser (localStorage), so you'll land right back where you left off next time you open SoulSync on this device — it's not tied to your profile.
`
        },
        {
            id: 'vid-server',
            needs: 'admin',
            title: 'Connecting a Media Server',
            lede: 'Point the video side at Plex or Jellyfin, or let SoulSync scan your own folders, and scan them in.',
            body: `
The video side reads your libraries from **Plex** or **Jellyfin**. Configure the connection under **Video → Settings**, pick which libraries to include, then run a scan to import them.

Pick a main Movies and TV library, then switch on **Scan** for any other movie or TV library on the same server (a separate **4K Movies** library on another drive, say) and every scan reads it too. A film in two scanned libraries is two copies of one title. Switching a library off stops reading it; nothing is deleted. **Anime** marks a TV library whose shows are anime, the main one included; the marks that count are the ones on the server the video side uses.

![Video server settings: the Plex/Jellyfin connection panel with server URL, token and library pickers](vid-server.jpg)

SoulSync stores a lightweight copy of every movie/show/episode row and enriches it in the background — it never modifies your server's files during a scan.

| Server | What SoulSync reads | Auth |
|--------|--------------------|------|
| **Plex** | Movie & TV libraries, watch state, collections, incremental delta via \`addedAt\` | URL + Token |
| **Jellyfin** | Movie & TV libraries, watch state, BoxSets, incremental delta via \`MinDateLastSaved\` | URL + API Key (+ user for watch state) |

## Standalone: no media server

You don't need Plex or Jellyfin. Pick **Standalone** in the server row and SoulSync scans your own **Movies** and **TV** folders (the ones set under Settings → Library) and keeps the library itself. An install with folders set and no server connected uses it automatically.

How SoulSync works out what each folder is, in order:

1. What it already knows about that folder (so a scan never asks twice, and a match you fixed stays yours).
2. An id in a \`.nfo\` file in the folder (\`movie.nfo\`, \`tvshow.nfo\`).
3. An id tag in the folder name: \`The Matrix (1999) {tmdb-603}\`, \`[imdbid-tt0133093]\`, \`{tvdb-121361}\`.
4. The folder's name and year searched on TMDB, used only when the title and year clearly match.

If the folder's name says nothing, the main file's own name is tried, then the file's fingerprint (an OpenSubtitles lookup, when the subtitles side has its API key). A title it still isn't sure of is added under its folder name and listed on the **Tools** page as unmatched for you to pick. It is never guessed.

What the scan understands:

- **Episodes** by \`S01E02\`, by air date for daily shows, and by absolute number for anime (\`Show - 127\`). The last two are placed once the show's episode list has been fetched; until then those files wait. A \`Season 1\` folder supplies the season when the name has none.
- **Two folders of one show** (\`9-1-1 Nashville\` and \`9-1-1 - Nashville\`) are one show. A folder nothing identifies joins the show in your library with exactly its title.
- **Editions**: a \`{edition-Director's Cut}\` tag or words like Extended, Unrated, Theatrical and IMAX in the file name show as a badge on that version.
- **Extras**: trailers, featurettes and \`-trailer\` style files are not counted as versions of the movie. They are listed under **Extras** on the title's page, where each one plays in place (see below).
- **Your artwork**: a \`poster.jpg\` in the title's folder is its poster until you choose another.
- **Renames and moves**: a renamed folder or file keeps its library entry, history and your choices.
- **Real file facts**: the Media Info job reads each file's actual resolution, codecs, HDR and Atmos, so a file named just \`Movie (1999).mkv\` still shows them.

New files are noticed on their own: a file dropped into a library folder shows up about half a minute after it finishes copying. A network share that can't be watched is checked every 15 minutes.

> [!NOTE]
> If a library folder can't be reached (a drive or network share that is offline), the scan stops and removes nothing.

## Plex and Jellyfin together

Connect the second server under **View configuration**, below the one you use: it doesn't become your video server. With both connected, switch on **Keep Jellyfin in step** (or **Keep Plex in step**) under the server row. The server you picked stays your library; SoulSync also reads the other one and works out which of its items are the same movies, shows and episodes.

- **Watched follows.** Mark something watched or unwatched on either server, or in SoulSync, and the other server is marked the same. If both changed in opposite directions, watched wins. Picking another Jellyfin user starts over with that person's marks and takes none away.
- **Both hear about new files.** After an import or a delete, each server is told to look, so a new episode doesn't wait for the other one's own schedule.
- **Switching keeps your library.** Pick the other server as the video server and every linked title keeps its entry, with its monitored setting, fixed match, quality profile and history. A library read that is still running for the old server stops first. If titles stay behind (linking was off, or the new server doesn't have them), the page says how many and how to take them along.

Titles are matched by the file itself first (the same file name and size on both servers), then by TMDB, TVDB or IMDb id. Nothing is matched on a guess: a title only one server has is simply not linked, and the row says how much of your library both have. The other server is read after each library scan, or right away with **Link now**.

> [!NOTE]
> The watch state that is kept in step is the server account's. A profile signed in with its own Plex account keeps its own, as before. Resume positions are not carried over.

## Extras

A movie's or show's page lists the extras in its folder, with any video source: trailers, featurettes, behind the scenes, deleted scenes, interviews, scenes and shorts. SoulSync reads the layout Plex and Jellyfin both use:

- a folder inside the title's folder named for the kind: \`Trailers\`, \`Featurettes\`, \`Behind The Scenes\`, \`Deleted Scenes\`, \`Interviews\`, \`Scenes\`, \`Shorts\`, \`Other\` (or \`Extras\`);
- a file beside the movie ending \`-trailer\`, \`-featurette\`, \`-behindthescenes\`, \`-deleted\`, \`-interview\`, \`-scene\`, \`-short\` or \`-other\`.

A show's season folders are read too. **Play** opens one right on the page.

## Downloads appear at once

With any source, a movie or episode SoulSync downloads is in the library the moment it lands: it doesn't wait for your media server to scan the file in. When Plex or Jellyfin later scans it, the server takes over that same entry, so nothing is listed twice.

## Scan types

- **Incremental** — only re-reads titles modified since the last full scan, so routine refreshes are fast.
- **Full / Deep** — re-reads everything. Use it after a big library change or if something looks out of sync.

> [!TIP]
> Run an incremental scan on a schedule (see [Video: Automations](#video-automations)) and save full scans for when you've restructured libraries or moved files around.
`
        },
        {
            id: 'vid-sources',
            needs: 'admin',
            title: 'Download Sources',
            lede: 'Indexers, download clients, and library paths — what the video side shares with music and what it keeps to itself.',
            body: `
Video downloads flow through your configured indexers and clients. Grabs are ranked by your **quality profile** and **custom formats**, then handed to the client, monitored to completion, organized into your library folder, and (optionally) your server is told to scan.

![Video download sources in Settings: the source chain and the indexers section](vid-sources.jpg)

## What's shared with the music side

Some connection settings are genuinely **shared** because they're one physical resource:

- **Prowlarr and Jackett indexers** — configured once, surfaced on the shared Indexers tab
- **Torrent / usenet download clients** — the same client instances serve both sides
- **slskd** — the shared slskd block covers both music and video

These live in the music-side config and are deliberately surfaced to the video side rather than duplicated.

## What's video-only

The video side keeps its own library paths, migrated from the legacy single video transfer path on first read:

- \`movies_path\` — where finished movie downloads are organized
- \`tv_path\` — where finished TV downloads are organized
- \`anime_path\` — optional: where finished episodes of anime-type shows are organized instead of \`tv_path\` (empty = anime goes to \`tv_path\`)
- \`youtube_path\` — where YouTube channel downloads land
- \`movies_4k_path\` / \`tv_4k_path\` / \`anime_4k_path\` — optional 4K libraries, each off until its switch is on (\`movies_4k_enabled\` / \`tv_4k_enabled\` / \`anime_4k_enabled\`); the anime one also needs \`anime_path\`

The engine routes each finished download to the library path matching its type.

In Docker, Movies, TV and YouTube start on \`/media/movies\`, \`/media/tv\` and \`/media/youtube\` when the container has those mapped (the default compose file does), the way Music starts on \`/app/Transfer\`. Like the Music folders, each is locked: hit **Unlock** to change one. A folder you've cleared or set yourself is never reset.

## Your library's folders

Plex and Jellyfin report every file at the path *they* see it under, like \`/mnt/easystore3/PLEX/MOVIES/...\`. Settings > Library > Folders (Video) > **Your library's folders** lists every folder your libraries read (asked from the server itself), each marked Movies or TV with how many files are in it.

- The folders SoulSync already reaches, like your Movies and TV output folders, are recognised from their files and ticked. You never type them twice.
- For the rest, type where SoulSync reaches each one. It checks a sample of that folder's real files right away (**48 of 50 sample files found**).
- A reached folder is a full library folder of its kind: every file in it is found, renamed to your templates, recycled on delete (into that drive's own recycle bin) and has its languages read. New downloads still go to your output folders.
- **Extra folders** (in the same section) is for folders SoulSync should also manage that the libraries it scans from your server don't include. On Standalone it's where you add more movie and TV folders to scan, like a second drive. New downloads never go there.
- A folder left blank works the way it always did.

## Stream folders

**Settings › Library › Folders › Stream folders** takes folders of **.strm** files (one link inside, the Kodi and Jellyfin way) and links to a streaming mount (FUSE tools and the like). SoulSync only reads them. Each one is matched to a title in your library by its folder and file names (an id tag like {tmdb-603} first, else the title and year, and for an episode its show and S01E02).

- A title with one shows **Stream** on its poster, next to **In Library** when you have the file too
- It plays from the stream when its file can't be reached, and the movie page's **⋯** menu has **Play from stream** for when the server is busy
- One that can't play says why under the folders: the .strm is empty, the link isn't http or https, it points at nothing, or it matched no title in your library yet
- They're read again after every library scan, and when you press **Read them again**

## 4K libraries

To keep 4K copies apart, like a separate **Movies 4K** library in Plex, switch on **Separate 4K movies folder**, **Separate 4K TV folder** and / or **Separate 4K anime folder** under Settings > Library > Folders (Video) > 4K libraries and give each a folder. Then set **Save to: 4K library** on the [quality profile](#vdl-quality) those titles use.

- New grabs of a title on that profile file into the 4K folder, from the wishlist, RSS sync, a manual grab or a manual import.
- Titles you already have stay where they are, and their upgrades land beside the copy you have, so changing a profile never duplicates a title.
- Anime keeps its own folders when the anime folder is set: an anime show on a 4K profile files into the 4K anime folder when it's on, else the anime folder, never TV 4K. The 4K anime folder needs the anime folder; without one, anime files like any other show.
- Switch a 4K folder off and it's ignored everywhere (routing, scans, health checks). Its path is kept for next time.

In Docker, map each 4K folder in your compose file (the default compose has commented \`/media/movies-4k\`, \`/media/tv-4k\` and \`/media/anime-4k\` lines) and add it to a library on your media server. See [Video: Downloads](#video-downloads) for the full pipeline.

## More libraries

Add your own movie and TV libraries, like a **Stand-Up**, **Documentaries** or **Kids** library in Plex, under Settings > Library > Folders (Video) > More libraries. Each has a name, its own folder and optional rules. The main, 4K and anime libraries are listed there too (their folders are the ones set above), so an install with no extra library works exactly as before.

A new title files into, first match wins:

1. the library picked for it: the **Library** picker in **Get** / **Manual search** (shown once a kind has two libraries), which sticks to the title
2. **Anime** for an anime show (by its type: set by hand, in a library marked anime, or TMDB's suggestion for a show not in your library; never its genre), or **Anime 4K** when its quality profile saves to 4K and the 4K anime folder is on
3. the 4K library, when its quality profile saves to 4K
4. the first library whose **rules** match: a **genre** (TMDB's, like Documentary or Family) or a **keyword** (found inside one of the title's TMDB keywords, like stand-up comedy, or in its name)
5. the **default** library for its kind (**Make default** on a library)

- **Anime** and **Anime 4K** take anime shows only: they have no rules and can't be the default. Everything else on their cards is their own (quality profile, download sources, categories, indexers, automatic search, upgrades, chapter pictures and skip markers), so anime can search its own trackers and land under its own client category. Each starts, the first time it has a folder, with the settings anime was using until then: the TV default library's for Anime, TV 4K's for Anime 4K.
- Titles you already have stay where they are, and their upgrades land beside the copy you have.
- A library that's switched off or has no folder is skipped everywhere; **Remove** keeps its folder and files, and titles picked for it go back to the rules and the default.
- A library's folder is a library folder like the main ones: scans, health checks and the download monitor know it. Map it in Docker and add it to a library on your media server.

**Quality profile per library.** Each library can set the quality profile its titles are grabbed and upgraded by (**Quality profile** on its card). A title's own profile still wins; a library left on the default uses the kind's default as before.

**The same movie in two libraries.** In a movie's **Get** window, **Also want a copy in…** adds a second copy in another library: the film in Movies (1080p) and in Movies 4K, neither replacing the other. Each copy is its own wishlist card (named with its library), hunted, grabbed and upgraded by its library's profile, and filed in its library. A copy is owned only by a file in its own library's folder (scans note which library each file sits in; on Docker, the server's folders need to be reached, see Your library's folders), so the 4K file never satisfies the 1080p wish or the other way round. Remove the copy with its **×**, or its wishlist card. Second copies are for movies; TV shows keep one copy.

**One movie, files in two libraries.** Plex and Jellyfin keep a movie's 1080p and 4K files as one movie even when they sit in different folders. SoulSync keeps it as one title too (once in the whole collection, one poster), but it's in every library its files sit in: the 1080p file in Movies and the 4K file in Movies 4K puts the movie under both library filters, in both counts, and the movie page says "In Movies and Movies 4K" with each file marked with its library. Each file follows its own library: it owns that library's wishlist row (a wish filed into Movies is owned only by the Movies file, so a 4K file never stands in for the 1080p one; a wish whose library isn't known yet follows the default library when the movie is in more than one), an upgrade only replaces the file in the library it's filed into, a move takes only that library's file (the other version stays put; move it from its own card), the per-library switches for skip markers and preview thumbnails follow the file's library, the player never offers a copy in a library the movie is already in, and one file in each library is never an "extra copy" to clean up. Memberships are worked out from the folders after every scan and whenever a folder changes in Settings, and at once when SoulSync places, moves, renames or deletes a file.

**Where a library downloads from.** **Download from** on a library's card picks the sources its automatic searches use (the wishlist, Search now, retries), in the order you click them: Usenet first then Torrent, say. None picked follows the global order in Settings > Downloads. RSS sync still runs on the global order's indexer sources, and keeps only releases from the library's own sources. **Torrent category / label** and **Usenet category** give that library's downloads their own category in the client (qBittorrent / SABnzbd / NZBGet category, Deluge / Transmission label); empty uses the client's own. Make the category in the client first: SABnzbd files an unknown one under its default. SoulSync talks to one torrent client and one usenet client (Settings > Downloads), so a library picks between those; two instances of the same client aren't supported.

**Which indexers a library searches.** Open **Indexers** on a library's card to tick the Prowlarr indexers its searches use: private 4K trackers for Movies 4K, say. None ticked searches every indexer (within the Prowlarr allowlist under Settings > Downloads > Sources), as before. The wishlist, Search now, retries, manual search in Get, and RSS sync all follow it (an EXT.to release has no indexer and is kept).

**Searching and upgrading per library.** **Search automatically** off: the wishlist drain and RSS sync leave that library's titles alone, and they're only searched when you click Search now (or Search all missing). **Upgrade what you have** off: titles you already have in that library stop being upgraded toward their profile's cutoff; missing ones are still hunted.

**Where wanted titles go.** On the wishlist, **Libraries…** (once a kind has two libraries) lists every wanted movie or show with the library it files into and why: picked for the title, a library's rule, the 4K profile, or the default. Filter it by library, tick titles and send them to another library, or back to **Automatic** (the rules and the default). It shows the folder, the client categories and the quality profile the next grab gets, and can give the titles that library's profile. A grab already on its way lands where it was headed, and files already in the library stay put (move those from the title's page). With the anime folder set, the TV and Anime tabs each list their own shows and offer their own libraries (Anime and Anime 4K on the Anime tab); move a show to the other side from the library manager.

**One library at a time.** Once a kind has two libraries, the library manager has a pill for each beside **All movies** (or **All shows**), with its count. Each library is its own view: its filters, sort and layout are kept, so switching to Stand-Up Comedy and back to Movies finds Movies as you left it. The line beside the pills says how many titles and how much space the library holds, and the selection bar says which library the picked titles are in.

**Scanning one library.** **Scan** in the library manager, and the library list in Tools (beside All Libraries, Movies Only and TV Shows Only), can scan one of your server's libraries on its own: **Incremental update**, **Full refresh** or **Deep scan**. Only that library is read. A deep scan of one library only removes titles whose files all sit in that library's own folders (the way the server sees them), so another library's titles are never marked missing, and nothing is removed when its folders aren't known. The scan names its library and kind while it runs. It waits for any scan already going.

**Renaming one library.** In the library manager, filter to a library and pick titles or files, then **Rename**: only that library's files are read (copies in other libraries are left alone and counted), with the library's template and whether it's its own or the one in Settings. Each change shows the current and new path under the library folder and whether the folder or the file name changes; a file in the way is skipped, never overwritten, and you can untick any file to leave it.

**Filtering by library.** Once a kind has two libraries, the Movies / TV list has a **Library** filter (the library its files sit in, as the last scan saw them), the wishlist has one (a copy's library, else the library picked for the title, else where its last search filed it), and so does the video Downloads list (the library a download files into).
`
        },
        {
            id: 'vid-access',
            needs: 'admin',
            title: 'Per-Profile Side Access',
            lede: 'Control which profiles can see the video side at all — enforced server-side, not just hidden in the UI.',
            body: `
With multi-profile enabled, each profile can be granted access to **Music**, **Video**, or **both** when an admin creates or edits the profile. A music-only profile can't see or reach the video side at all — the whole Video navigation is hidden and the video API rejects its requests server-side. Admins always have both sides.

> [!DANGER]
> Side access is enforced on the server, not just hidden in the UI — a music-only profile that tries to hit a \`/api/video/*\` URL directly gets a \`403\`.

See [Video: Settings](#video-settings) and [Multi-Profile](#profiles) for how to configure side access per profile.
`
        },
    ]
});

// Video: Dashboard: overview, continue watching, this week and the rail.
registerDocsSection({
    id: 'video-dashboard',
    needs: 'video.dashboard',
    title: 'Video: Dashboard',
    icon: '🎬',
    pages: [
        {
            id: 'vdash-overview',
            title: 'Overview',
            lede: 'Your home for the video side, laid out like the music dashboard: what you watch on the left, the system on the right.',
            body: `
The Video **Dashboard** uses the same layout as the music one.

![The video dashboard: a featured title up top, your watching and rails below](vdash-overview.jpg)

- **Hero**: a greeting, your movies, shows, episodes and disk size (click one for the library), and the scan strip. With the anime folder set, anime and its episodes are counted on their own and the show numbers leave them out; the scan strip counts them apart too. **Scan** picks up what changed on your server; the **⋯** menu has a deep scan, the library, the poster manager and repair.
- **Worker orbs**: every video enrichment worker on its own stage, the same animation as music. Hover to open them into a grid; click one to pause or resume it, or **Manage Workers** for the full view. Admins only: a member's hero has no orbs.
- **Next up**: the calendar's billboard for the next episodes on your watchlist, each with its state. Click one to open it on the calendar.
- **Make it yours** (admins): Overlay Studio and Collection Studio, with how much of your library has the metadata they draw on.

> [!NOTE]
> There is no health block here. System health is a state, not news, so it lives in the notification panel header.
`
        },
        {
            id: 'vdash-continue',
            title: 'Continue Watching',
            lede: 'Pick up right where you left off — partially-watched movies and next-up episodes in one rail.',
            body: `
A **Continue Watching** rail surfaces partially-watched movies and the next unwatched episode of shows in progress, drawn from the watch state SoulSync ingests from your server.

Each card jumps straight to the title's detail page with a **Next Up** call-to-action, so resuming a series is one click. Watch state syncs from Plex or Jellyfin during library scans — mark something watched in your server app and SoulSync picks it up on the next pass.

See [Watch State & History](#vdet-watch) for how watch state works per title.
`
        },
        {
            id: 'vdash-activity',
            title: 'This Week, Recently Added & the Rail',
            lede: 'Whether this week\'s episodes landed, what just arrived, and what needs you.',
            body: `
**This week** answers one question: did what aired land? It counts the episodes on your watchlist that aired in the last seven days and how many you have, with a meter by state (in library, downloading, wanted, failed, missing). Underneath: how many more air in the next seven days and when auto-wishlist last ran. If any aired episodes are missing, **Wishlist N missing** adds them in one go (not shown to profiles that have to ask first).

![The Up Next rail on the video dashboard: the next video automations to run, with the watchlist and wishlist counters. Here both counters are at zero and no runs are queued](vdash-activity.jpg)

**Recently added** shows what landed on your server, newest first, with **Movies** and **Shows** tabs (and **Anime**, with the anime folder set) when there's a mix. **Downloading now** appears only while something is in flight.

The rail also has the next **video automations** to run, your **watchlist** and **wishlist** counts, and **open issues** / **findings to review** tiles that only show up when there's something to look at.
`
        },
    ]
});

// Video: Search & Studios — searching, trending, studios.
registerDocsSection({
    id: 'video-search',
    needs: 'video.search',
    title: 'Video: Search & Studios',
    icon: '🎬',
    pages: [
        {
            id: 'vsearch-search',
            title: 'Searching',
            lede: 'One search bar across movies, TV shows, people, and studios — with ownership status on every result.',
            body: `
Search across **movies**, **TV shows**, **people**, and **studios** from one bar. Results are source-agnostic and show whether you already own a title, so you can:

![Video search results with ownership badges on the titles found](vsearch-search.jpg)

- Jump to a title's [detail page](#vdet-layout)
- Add something to your [wishlist](#vwish-wanted)
- Open a person or studio to browse their catalog

Search draws on TMDB and friends for metadata, matched against your local library so owned titles are flagged inline — no more adding something you already have.

While an anime folder is set, anime shows get a group of their own, **Anime**, right after **TV Shows**, and their cards say Anime. A show in your library goes by the side the Library page puts it on; one that isn't goes by its stored type, and one SoulSync knows nothing about by TMDB (Animation in Japanese).
`
        },
        {
            id: 'vsearch-trending',
            title: 'Trending',
            lede: "What's popular right now — a fast way to spot new releases worth adding.",
            body: `
A **Trending** feed highlights what's popular right now across movies and TV, giving you a fast way to spot new releases worth adding to your library or wishlist.

Trending is metadata-driven (what the world is watching), not library-driven — it's for discovery, not for auditing what you own. Pair it with [Discover](#video-discover) for personalized recommendations.
`
        },
        {
            id: 'vsearch-studios',
            title: 'Studios',
            lede: 'Browse production company catalogs, follow studios, and auto-catch their new releases.',
            body: `
Search for a production company (studio) and open its **Studio detail** page to browse its full filmography, paged from TMDB.

**Studio presets** give quick access to well-known studios and studio families, and you can **follow** a studio to have its new releases auto-added via the [Watchlist](#vwatch-follow).

Studios are also a discovery vector: if you love everything A24 puts out, following the studio means you never miss their next release.
`
        },
        {
            id: 'vsearch-fresh',
            title: 'Fresh Releases Board',
            lede: 'A live torrent board from EXT.to — cached, matched, and instant to open.',
            body: `
The **Releases** tab on the Search page searches release names directly: with torrents on, every torrent indexer you have in Prowlarr (private trackers included) plus EXT.to, in every category, and says which indexers answered and with how many. **Show all** lists every result past the first 25.

The **Fresh Releases** tab on the Search page is a live torrent board sourced from **EXT.to** — the Movies and TV torrent sections for Day, Week, and Month, parsed from the EXT.to homepage into rows carrying size, file count, age, seeders, and leechers.

![The Fresh Releases board before its first successful load. It is sourced from EXT.to through FlareSolverr, so until that is configured and a pull lands, the board shows this empty state](vsearch-fresh.jpg)

## How the board stays warm

Building the board on the render path used to mean sitting through a Cloudflare challenge every time you opened the tab — and matching each release against its own detail page (where the poster, IMDb id, rating, genres, and runtime live) would have made it far worse: every row is a separate challenge, and a bad minute on ext.to can cost 40 seconds a page.

So the work moved **off the render path entirely**:

::: steps
1. **Pull** — the board scraper fetches the EXT.to homepage through FlareSolverr and parses the Movies/TV tables for Day, Week, and Month.
2. **Match** — every release is matched against its own detail page (poster, IMDb id + rating, genres, runtime). Release titles are parsed for year, resolution, source, codec, audio, HDR, group, and season/episode info (packs detected).
3. **Cache** — matched details are keyed by detail URL and kept in the video database; the rendered snapshot is stored as a setting. A returning release costs nothing — each run only pays for what's genuinely new.
4. **Serve** — opening the tab reads the **last snapshot** via \`GET /api/video/downloads/fresh-releases\`, so it's instant.
:::

Two things run this same refresh (identical work, identical state):

- The **Refresh Fresh Releases** automation (hourly by default) — the \`Refresh Fresh Releases\` button on the [Automations](#vauto-shared) page
- The **Refresh** button on the tab itself — \`POST /api/video/downloads/fresh-releases/refresh\`

> [!NOTE]
> The board turns over slowly: most of one hour's pull was there the hour before, so steady-state runs are cheap. A first run on a cold cache is the expensive one. A per-run time budget (10 minutes) and a new-detail backstop keep a bad Cloudflare minute from overlapping the next tick — whatever a run defers is logged and picked up by the next one.

## Grabbing from the board

The board is **browse-only**. Grabbing goes through the **identify modal** — click a release, tell SoulSync what the title actually is (movie or episode, which one), and the exact release is handed to the normal download pipeline with the release-parser hints the row already carries (magnet URI, parsed quality, season/episode).

> [!IMPORTANT]
> The board requires **FlareSolverr** (\`flaresolverr.url\` on Settings). Without it the tab tells you so and shows nothing — the scraper can't get past EXT.to's Cloudflare challenge on its own.
`
        },
    ]
});

// Video: Discover — cinematic hero, For You & taste, More Like This & gaps, genres, preferences.
registerDocsSection({
    id: 'video-discover',
    needs: 'video.discover',
    title: 'Video: Discover',
    icon: '🎬',
    pages: [
        {
            id: 'vdisc-hero',
            title: 'Cinematic Hero',
            lede: 'A streaming-style home screen: a rotating billboard of standout titles with trailers.',
            body: `
Discover opens on a full-bleed **billboard** that rotates through standout titles with logos, backdrops, and a one-click **trailer**. It's built to feel like a streaming home screen rather than a database.

![Video Discover before a TMDB key is connected — the page asks for TMDB setup first](vdisc-hero.jpg)

Below the hero, content is organized into rails — personalized picks, recommendations, and browsable grids — so you can lean back and browse or drill straight into something specific.

While an anime folder is set, **Top 10 today** has an **Anime** row after Movies and TV Shows (the anime among today's trending TV, topped up with popular anime when fewer than ten are trending), and anime cards anywhere on the page say Anime instead of TV.
`
        },
        {
            id: 'vdisc-foryou',
            title: 'For You & Taste',
            lede: 'Personalized rows built from your library\'s taste profile — the sharper your library, the sharper the picks.',
            body: `
**For You** rows are personalized from your library's **taste** profile — the genres, people, and studios you already own most. The more SoulSync knows about your library, the sharper these get.

Taste is derived from what you actually own and watch, not from a questionnaire. A library heavy on sci-fi with a Denis Villeneuve streak will surface very different rows than a library full of 90s sitcoms.
`
        },
        {
            id: 'vdisc-more',
            title: 'More Like This & Gaps',
            lede: 'Recommendations from titles you own, plus missing entries in the franchises you\'ve started.',
            body: `
**More Like This** pulls recommendations from titles you own — similar tone, cast, crew, and genre — while **Gaps** highlights missing entries in collections and franchises you've partially collected.

Gaps are the completionist's shortcut: own 5 of 6 Mission: Impossible films and the missing one shows up here, ready to add to your [wishlist](#vwish-wanted) in one click.
`
        },
        {
            id: 'vdisc-browse',
            title: 'Genres & Browsing',
            lede: 'Genre tiles and an endless, honestly-paged grid for lean-back browsing.',
            body: `
Browse by **genre tiles** and live-filter an endless grid. The feed pages honestly (no duplicate padding) and keeps scrolling as far as you want to go.

Genre browsing respects your [preferences](#vdisc-prefs) — ignored titles stay out of the grid, and provider restrictions apply.
`
        },
        {
            id: 'vdisc-prefs',
            needs: 'admin',
            title: 'Preferences',
            lede: 'Tune Discover to your region and services — these preferences are global.',
            body: `
Tune Discover to your region and services:

- **Languages** — preferred languages for recommendations and metadata
- **Providers** — restrict recommendations to the streaming services you actually use
- **Ignored titles** — titles you never want to see again, anywhere in Discover

These preferences are **global**, not per profile — one shared set for the whole household, stored in the video database.
`
        },
    ]
});

// Video: Library — browsing & filters, manage panel, bulk operations.
registerDocsSection({
    id: 'video-library',
    needs: 'video.library',
    title: 'Video: Library',
    icon: '🎬',
    pages: [
        {
            id: 'vlib-browse',
            title: 'Browsing & Filters',
            lede: 'Your movies and shows as posters, as a table of titles, or as a table of the files themselves, with filters that find what needs a look.',
            body: `
The **Library** page shows the same library three ways. Pick one with the switch beside the search box:

- **Posters**: the wall, for browsing. **Quality badge** beside the poster size sets where SoulSync's own resolution badge shows: on every poster, **not over overlays** (posters carrying an Overlay Studio overlay keep their own logos clear), or off. It changes the page only, never the poster, and is kept per browser.
- **Titles**: a table you sort by any column: year, quality, video and audio format, subtitles, size, drive, added date and more. The column button at the right of the header picks which columns show.
- **Files**: one row per video file, with its path, size, codecs and languages.

**Needs a look.** The pills above the list are the things worth fixing, each with a count: **Missing**, **Below quality**, **Extra copies**, **Unmatched**, **No subtitles**, **Not read yet**. Click one to see only those. A pill only shows when it holds something.

![The video library as a poster wall of your movies and shows](vlib-browse.jpg)

**Filters** opens the rest: on disk or not, monitored, padlock, quality, video codec, HDR, audio and subtitle language, drive, library, quality profile, genre and year. Each filter you set becomes a chip you can remove.

**Views** saves what is on screen (side, layout, filters, sort and columns) under a name, so "4K without subtitles" or "Kids, unwatched" is one click away. Views are saved on the server, so they follow you to another browser.

**Anime.** Once the anime folder is set (Settings > Library > Folders (Video)), the library has an **Anime** tab beside Movies and Shows, with its own count, needs, columns and saved views. A show is on it when its files sit in the Anime or Anime 4K library; a show with no files yet is on it when it is anime by type (set by hand, or its server library is marked anime). **Shows** lists the rest, so every show is on exactly one tab. An anime title is still a show everywhere else: its page, bulk actions, watchlist and wishlist work as they do for any show. With no anime folder there is no Anime tab and Shows lists every show.

For a profile that is not an admin the page stays a plain poster wall, with the same Anime tab. Anime has its own switch, requests and rating limit under Settings > People, after TV shows. They start as a copy of TV's the first time the anime folder is set, and after that they stand on their own: a profile with anime off sees no Anime tab, a profile with only anime on still gets the video side, and the anime rating limit holds back anime over it whatever TV's limit is.
`
        },
        {
            id: 'vlib-manage',
            needs: 'admin',
            title: 'Manage Panel',
            lede: 'Per-title control: metadata, locks, quality profiles, monitoring, issues, and re-scans.',
            body: `
Open any title's **Manage** panel to:

![A title's Manage panel: edits are saved here, pushed to your server, and locked against scans so refreshes don't overwrite them](vdet-meta.jpg)

- Edit metadata and **lock** fields against enrichment overwrites
- Change its **quality profile**
- Mark it **monitored / unmonitored**
- Report an **issue**
- Trigger a targeted **re-scan**

Locked fields are respected by every future enrichment pass — your corrections stick. See [Metadata Edit & Lock](#vdet-meta) for details.
`
        },
        {
            id: 'vlib-bulk',
            needs: 'admin',
            title: 'Bulk Operations',
            lede: 'Act on a selection, or on everything a filter matches: rename, move, upgrade, fetch subtitles, edit details, delete.',
            body: `
Tick titles in any view (or **Select all** to take everything the filters match) and a bar appears at the bottom:

![Selecting multiple titles in the video library opens the bulk operations bar](vlib-bulk.jpg)

- **Monitor** / stop monitoring
- **Get missing** and **Look for upgrades**: adds to the Wishlist, which does the searching
- **Rename**: shows every file's old and new name first, then renames to your template
- **More**: quality profile, fetch missing subtitles, series type, add or remove a genre, content rating, add to a collection, refresh artwork, identify again, **move to another drive or library**, lock or unlock, mark watched, and delete

**Move to another drive or library** lists each library with every drive it sits on. It shows what would move and how much crosses to another drive before anything is touched. Files land where your naming template puts them under that library's folder, with their subtitles, and the title is filed there so later downloads land beside them.

**Delete** lists what goes and asks you to type the number of titles. Files go to the recycle folder.

In the **Files** view the bar acts on the files themselves: rename to template, or delete.

Large jobs run in the background with a progress bar.

### Editing one title

The pencil on a row (or on a poster) opens the title beside the list:

- **Details**: title, year, content rating, sort title, genres, studio or network, tagline, overview, quality profile, and series type for a show. A field you change is marked **Yours** and scans leave it alone; click the mark to hand it back. **Change poster** picks from every poster TMDB has.
- **Files**: every file with its format, languages and path.
- **Episodes** (shows): tick the files that are filed under the wrong episode, choose the season and the episode the run starts at, and they are filed in order and renamed to match. Specials are season 0. The plan is shown before anything changes.
- **History**: changes made to its files, each with **Undo**, and what was downloaded for it.

### History and undo

Every rename, move, delete and re-file you make is recorded. **History** at the top of the page lists them all, newest first, and **Undo** puts a file back where it was. After a bulk rename or move a line appears above the list with one **Undo** for the whole run. A deleted file comes back, owned again, as long as the recycle folder still holds it.

### The padlock

**Lock** a title once it is the way you want it. From then on:

- its details are kept (scans and metadata refreshes leave them alone)
- maintenance jobs do not raise findings for it, and mass rename skips it
- automatic upgrades never replace the copy it has
- in a bulk rename, move, delete, re-identify or upgrade it is left alone, and the result says how many were

New episodes of a locked show still arrive: that is what **monitored** controls. Anything you do to a locked title on its own (from its sheet or its page) still works.

> [!WARNING]
> Library edits, deletes, re-matches, and bulk jobs are **admin-only**. Non-admin profiles can browse everything, but mutating the library requires an admin profile.
`
        },
    ]
});

// Video: Detail Pages — layout, watch state, metadata edit & lock, quality & series type, people & studios.
registerDocsSection({
    id: 'video-detail',
    needs: 'video',
    title: 'Video: Detail Pages',
    icon: '🎬',
    pages: [
        {
            id: 'vdet-layout',
            title: 'Movie & Show Pages',
            lede: 'Every title gets a rich detail page: art, cast, ratings, format badges, and full season breakdowns.',
            body: `
Every title has a rich **detail page**:

![A movie detail page: art, ratings, format badges and the copies you own](vdet-movie.jpg)

![A show detail page with season cards and episode counts](vdet-show.jpg)

**Customize page** (top right) sets how this profile's movie pages, or show pages, are laid out: **Standard** is the cinematic page, **Expanded** gives the backdrop the whole screen and the full story, and **Compact** is a slim header straight to the seasons, episodes and files. Or set each part yourself: the backdrop's height, the title or logo's size, the story (whole, a few lines or hidden) and the ratings, awards, crew and links (shown or hidden). Movies and shows keep their own, each profile keeps its own, and every pick saves at once.

- Hero art, overview, cast & crew
- Ratings, awards, and a post-credits / stinger flag
- Format badges (HDR, Dolby Vision, Atmos, channel layout)
- For shows: a full **season / episode** breakdown

Movies and shows can come from either Plex or Jellyfin and render the same way.

The hero keeps one main action: **Play / Resume** in SoulSync's own player when you own it and your profile can play it, otherwise **Get**. A show plays what's up next for you, and the button reads **Resume** when you're part way in. **Play on Plex / Jellyfin** stays beside it and opens the title on your media server. In the episode list, a season's **▶ Play season** (or **Continue season**) starts its first unwatched episode, and an episode's thumbnail plays that episode.

Owned cards on Discover, Search and the Library grid show a **▶** on hover or keyboard focus (always on touch screens) that does the same; the card itself still opens the details. The button only appears for titles with a file on disk that your profile may watch: kids rating limits and hidden libraries apply. Trailer and the follow toggle (watchlist for an airing show, wishlist for a movie you don't own) sit beside it, and everything else is in one **More** menu, grouped into **Get**, **Library** (edit details, change poster, sync with server, mark watched, files and match) and **Open on** (IMDb, TMDB, TVDB, Letterboxd, official site). An episode's **⋯** menu marks just that episode watched or unwatched, and the season's **⋯** marks the whole season; both sync to your server like the show-wide toggle.

The synopsis shows three lines; **More** opens the rest in place. Every score in the ratings row opens its own site (IMDb, Rotten Tomatoes, Metacritic, Trakt, TVmaze, AniList). Below the tabs, cast comes first, then the collection and **More Like This**, videos and photos, then one **About** section with the facts (release, runtime, rating, network, budget, language, the languages subtitles exist in, with the ones you grab listed first), the studios, and keywords. An anime also gets its other names (romaji and Japanese), the studio that animated it, the next episode's countdown while it airs, and a link to each season on AniList, on a search preview too. When TMDB lumps an anime into one long season (Jujutsu Kaisen's 59 episodes), the episode list is split into the seasons TVDB, your server and release names use, from TVDB when you have a key and from AniList's seasons when you don't. If your server numbers the show TMDB's way, SoulSync keeps its numbering. **Where to Watch** shows one tile per service. The side-scrolling rows have arrows when you hover them.

A show's numbers count like you'd read them: **Specials** and episodes that haven't aired yet are never "missing", so a show with every aired episode reads **Complete**. Specials sit after the real seasons. **Hide specials** above the episode list takes them out of the season list, and this browser remembers it; they stay in the show and can still be grabbed. When you get a whole show, specials start unticked, so only the real seasons are picked until you tick them.

If a page can't load (the title left your library, YouTube didn't return a channel or playlist, or the server didn't answer), it says which, with **Try again** and, for YouTube, **Open on YouTube**.

A movie has **Manual search…** in its **⋯** menu, in your library or not: the same release picker an episode has, for when you want one particular version.

A show has **Manual search…** in its **⋯** menu too. It opens on the season you're looking at, with a picker at the top: **Whole series** looks for complete-series packs, **Season** for that season's packs plus its single episodes, **Episode** for one episode you pick from the list. The query box follows the pick (\`Severance\`, \`Severance S02\`, \`Severance S02E05\`) and you can still edit it. Every result says what it covers and how much of it you already have (**You have 4 of 10**, **In your library**), and a Soulseek pack marks each file you have. A pack grabs as a pack and lands episode by episode, a single episode grabs as that episode. An episode search also asks the way the wishlist does: by air date for a daily show, by absolute number for anime, and by the scene's own season and episode when it numbers the show differently. The season and episode menus open the same picker.

On a show, each episode row shows **Missing** or **Upcoming** only when there's a gap. A missing episode gets one **Get** button, and the rest (manual search, wishlist, download again for an upgrade, subtitles) is in the row's **⋯** menu. The season bar works the same way: **Grab season** plus a menu with manual search, wishlist, monitoring and clear failures. **Grab season** follows the **Season pack preference** of the show, else of its quality profile. With **Prefer packs** it looks for one season pack first, when enough episodes are missing and the season is done airing, and grabs each episode on its own when there's no pack. **Prefer episodes** is the other way round, and **Packs only** and **Episodes only** never try the other. Anime follows the same preference here; only the wishlist's own searches take anime episode by episode, and a daily show is always asked for that way first. What no source has goes on your wishlist. To pick a pack yourself, use the season's search.

**Grab whole show**, in a show's **Get** window under **Choose release**, does that for every ticked episode you're missing. When you have none of the show yet it looks for the full series as one pack first, then goes season by season. An anime batch that names its episodes instead of its seasons (*Hunter x Hunter 001-148*) counts as the full series when the show has no more episodes than that. Untick episodes to leave them out. Specials start unticked.
`
        },
        {
            id: 'vdet-library',
            needs: 'admin',
            title: 'Your Library on a Title',
            lede: 'Every copy you own of a title: where it lives, how good it is, and what you can do with it.',
            body: `
A title in your library is one page, with no tabs: what you own and what you can do with it are part of the page itself.

![The Your Library tab on a title's detail page, listing the copies you own](vdet-library.jpg)

Under the buttons in the hero, one line says what you have. For a **movie**: your best copy's resolution, how many copies and how big, whether it meets the quality target of its profile, when it was added and what it is matched to. For a **show**: how many aired episodes you have, their size, the quality mix, the target and the match. **Quality and download settings**, **Fix match** and **File history** sit at the end of the line, after the **Lock** button.

The line ends with **Up to date** and **Refresh**. The page opens from what SoulSync already knows, then asks whichever source has gone stale, in the background, and redraws in place only if something moved:

| Asked | For | How often |
|-------|-----|-----------|
| Your media server | This one title's files and watch state | Every 10 minutes |
| The metadata provider | A show that ended or came back, new and renamed episodes, moved air dates, a movie's release date or collection | Daily for a show still running or a movie within 90 days of release, otherwise every 14 days |
| Ratings | The scores | Every 3 days while a title is new or running, otherwise every 30 days |

Point at **Up to date** to see when each was last asked. **Refresh** asks all three now. A refresh only fills blanks and moves the facts that change; it never overwrites a detail you edited. If your media server no longer has the title, the page says so under **Needs attention** and removes nothing: **Sync with server**, in the **More** menu, does that.

**Lock** is the [padlock](#vlib-manage): once a title is the way you want it, lock it and maintenance jobs, mass rename, automatic upgrades and scans leave it and its files alone. What you do on this page still goes through, and new episodes still arrive.

**File history** lists every rename, move and delete made by hand to this title's files, newest first, each with **Undo**. A deleted file comes back while the recycle bin still holds it.

**Needs attention** comes next, only when something is wrong. A movie's **Files** follow; a show's files are in its **Episodes** list.

**Needs attention** lists every problem with the title, each with its fix beside it. The section is not shown at all when there is nothing. A download that is stuck or on its way is a row here too.

| It says | The fix |
|---------|---------|
| *Files below your target* | **Look for upgrades** puts the movie, or exactly those episodes, on the wishlist and searches now. A better copy replaces the file when one turns up. |
| *Aired episodes missing* | **Get missing** wishlists them and searches now. |
| *Extra copies* | **Keep the best…** shows which copy of each movie or episode stays (the highest resolution, then the largest) and which go. Nothing is removed until you press the button, and removed copies go to the recycle bin. |
| *Split across folders* | **Bring together…** moves the show into one of its folders. See below. |
| *Not named by your template* | **Rename** or **Rename all**. |
| *Not matched* | **Find the right title**. |

**Files**: one card per copy, two side by side so copies can be compared, the best one first and outlined. The card leads with the resolution, the quality tag, size and runtime, then four facts: **Picture** (HDR or Dolby Vision, codec), **Sound** (format, Atmos, languages), **Subtitles** (how many, in the file or beside it, and which) and **Where** (drive and folder). Under those, the file name and whether it matches your [naming template](#vlib-manage), with **Rename** when it doesn't. The foot says when it was downloaded and from which indexer (hover for the release), or that there is no download on record. On a show, each episode's row carries its file as one line (resolution, source, HDR, audio, size, and a chip when it is below your target or has more than one copy); open the episode to see the cards above its guest stars. The **⋯** menu on each file:

| Action | What it does |
|--------|--------------|
| **Find an upgrade / Manual search** | The manual search for that movie or that one episode. |
| **Move to another episode…** | For a file filed under the wrong episode. Pick the right one; where SoulSync can reach the file it is renamed for the new episode so your media server agrees. |
| **Rename to template** | Renames the file to what your template says, where it sits. Subtitles and sidecars move with it, nothing is overwritten, and the stored path follows. |
| **Search subtitles** | The manual subtitle search, for that file. |
| **Make subtitles with AI…** | Your server listens to the file's audio and writes subtitles in the language you pick (see [AI subtitles](#vlib-ai-subtitles)). Shows its place in line, progress and about how long. |
| **Copy path** | The path as your media server reports it. |
| **Delete to recycle bin** | Shows the file and what is left, then moves it to the recycle bin. If it was the last copy the title shows as missing. For an episode, **Stop hunting this episode** in the same window keeps a monitored season from fetching it again. A file outside your library folders is refused rather than deleted for good. |

Every change on the page leaves a line at the foot of it saying what happened, with **Undo**. It stays for half a minute; after that the same undo is in **File history**.

> [!NOTE]
> A file on a drive only your media server can see (a different Docker mount or NAS path) still shows everything the server reports, but it can't be renamed or deleted from SoulSync. The page says so instead of guessing.

**Delete Show / Delete Movie** (admins, in the page's **More** menu) takes the whole title out of your library and stops it coming back. It unfollows it and clears its wishlist entries for every profile, cancels its downloads in progress, declines pending requests for it (the people who asked are told), closes its repair findings, hides it from Discover, moves its folder into the recycle bin as one entry (so it restores in one step), asks your media server to rescan, and forgets it. Torrents your client is still seeding are left alone; your seeding rules, or you, remove them. The first dialog lists exactly what will happen; the second asks you to type the title. A title with files outside your library folders is refused rather than deleted for good. Restoring the folder brings the files back, not the follow or the wishlist.

For a **show**, the season you are looking at says what's there, its size and its resolution mix on one line, with a **Monitored** switch beside them and **Grab**, **Manual search**, **Wishlist** and **Clear failures** in its menu.

The same menu manages the season's files:

| In the season's menu | What it does |
|----------------------|--------------|
| **Rename files…** | Shows each file's name now and the name your template gives it, then renames them. Files already named right, and files only your media server can see, are counted and left alone. |
| **Renumber episodes…** | For a season filed under the wrong numbers. Tick the files, say which season and which episode the run starts at, and they are filed in order and renamed to match. Specials are season 0. The plan is shown before anything is filed. |
| **Delete files…** | Lists every file in the season with its size and says how many episodes would be left with no copy, then moves them to the recycle bin. |

Tick episodes (the box under an episode's number, shown when you point at a row), or the box at the start of the season line for every episode that has a file, to act on several at once. A bar appears above the list with **Look for upgrades**, **Rename…**, **Renumber…**, **Stop hunting** (or **Hunt again**) and **Delete…**.

**Hunting one episode.** A monitored season hunts every missing episode in it. To leave one out, open the episode's menu and pick **Stop hunting this episode**; the row then says *Not hunted*. **Hunt this episode** turns it back on. Nothing on disk changes either way.

**Move to another drive or library…** (in the page's **More** menu, beside a movie's files, and over **Where it lives**) moves the title's files, named by your template. A library can sit on many drives: the main library is its own folder plus your additional folders and the server folders you mapped under Settings > Library > Folders (Video). The window lists each library with every drive it has and the free space on each. Pick another drive of the same library to shift the title there, or another library to move it and file it under that library. New episodes of a show follow it to wherever its files are. It shows how many files move, how much has to be copied to another drive and whether there is room, before anything moves. **More** also has **Rename files…** for every file of the title.

**Moving one copy.** When a movie has more than one file, each file's menu has **Move this copy…**: that file moves, the others (a 4K edition, say) stay where they are, and the movie stays filed where it was. The window offers the destination library's own quality profile when it has one, and warns when a hardlinked file (one a torrent may still seed) would cross to another drive, since the copy there isn't linked any more; a move on the same drive keeps the link. When files move, the media server is asked to look again.

**Where it lives** lists the folders the show's files are in, each with its drive, file count and size. When a show is split, part of it forked off somewhere else, usually an upgrade that couldn't find the original. **Bring together…** asks which folder to keep and shows what would move before anything does: how many files, how much has to be copied because it sits on another drive, and the free space there. Files keep their names and land in that folder's season folders, subtitles go along, and nothing is overwritten. A copy to another drive only takes its real name once it is complete, so a move that is interrupted leaves the original where it was. The move runs in the background; you can close the window, come back to its progress, or stop it after the current file.

**Match** shows the TMDB, IMDb and TVDB ids the title is matched to. **Fix match** searches TMDB (a title, a title and year, or a pasted TMDB id) and re-points the title. The ids are locked, so a library scan can't switch them back, and if your server named the title differently, SoulSync takes TMDB's name and year. **Use the server's match again** undoes it.

Subtitle language overrides and the acquisition history for the title are further down the same page.

`
        },
        {
            id: 'vlib-ai-subtitles',
            title: 'AI Subtitles',
            lede: 'Subtitles your server makes from the audio when no provider has them, replaced by a real one as soon as one turns up.',
            body: `
When no provider has subtitles in a language, SoulSync can make them from the audio with Whisper, on your server: nothing is sent anywhere. Install a model in **Settings → Library → Subtitles** (tiny 78 MB up to large-v3-turbo 1.6 GB; the page says what this server is, suggests a model, and **Quick test** measures how fast it runs here). Then:

- **By hand**: **Generate subtitles** in the player's subtitle menu (or the bottom of **Find subtitles**), or **Make subtitles with AI…** in a file's **⋯** menu. Someone waiting in the player goes first in line.
- **On their own**: switch on **Make subtitles with AI when none can be found**. A wanted language no provider filled within the wait (a day by default) gets AI subtitles. Never for a forced track: a transcript is every line.

What it does better: it picks the audio track in your language (never a commentary), knows the language from the track's tag or by listening across the whole film instead of the opening music, skips silence and music, throws out the lines Whisper is known to make up ("thanks for watching", the same line forty times), and shapes the words into real subtitles: two lines of about 42 characters, timed to the words, slow enough to read. If the result looks made up it is thrown away rather than written. English can be made from any language.

The file is named **Movie.ai.en.srt**: Plex and Emby read the language from the last part of the name, Jellyfin and Kodi show "ai" as the track's name, and the player marks it **(AI)**. It's a stand-in: the first real subtitle that clears your minimum score replaces it, and the AI file goes to the recycle bin. Background AI work waits while someone is watching (subtitles someone asked for keep going), and a server restart picks a job up where it was. With an NVIDIA card, run the \`:cuda\` image (\`docker build --build-arg WHISPER_CUDA=1\`) with \`--gpus all\`.

**Subtitle timing.** In the player's subtitle menu, **Show earlier** and **Show later** move the lines by a tenth of a second (or a second). It's saved for that subtitle file and your profile on the server, so the app and every browser use it; a new subtitle file starts back in sync.
`
        },
        {
            id: 'vdet-watch',
            title: 'Watch State & History',
            lede: 'Per-episode watch state from your server, a Next Up CTA, and a full per-title history.',
            body: `
SoulSync ingests per-episode and per-movie **watch state** from your server:

![Season cards on a show page, each with its watched-progress bar](vdet-watch.jpg)

- Drives the **Continue Watching** rail on the [dashboard](#vdash-continue)
- Powers a **Next Up** call-to-action on show pages
- Lets you toggle **watched / unwatched** right on the page

**Whose watch state.** The scan reads watch state through the server's own account, so it is the server owner's. Each profile linked to its own Plex account (Connect with Plex, or a linked Plex Home user) gets its own: after every Plex scan SoulSync reads that account's watched and in-progress titles with its own token, and that profile's rail, Next Up, watched checks and library filters follow it. Its watched toggle marks the title played on its own Plex account. A profile with no linked account has no watch state, and no watched toggle. The admin with no linked account sees the server owner's.

The **acquisition history** at the bottom of the title's page ([your library on a title](#vdet-library)) shows grabs, imports, and upgrades over time — useful for answering "when did this land, and from where?"
`
        },
        {
            id: 'vdet-meta',
            needs: 'admin',
            title: 'Metadata Edit & Lock',
            lede: 'Fix any field and lock it — enrichment will never overwrite your corrections.',
            body: `
Edit any metadata field and **lock** it so enrichment never overwrites your change. You can also **refresh art** to pull fresh posters/backdrops, or pick a specific poster from the available options.

![The metadata edit panel on a title's detail page](vdet-meta.jpg)

> [!WARNING]
> A re-match changes the title's identity and can update its name and art — but it does **not** silently wipe your locked fields. Locked means locked.

A re-point from the **Matches** list (or **Fix match** in the [library line](#vdet-library) of the title's page) is locked too: the next scan keeps it even if your server still reports the old match.

On a TMDB page for something you own but SoulSync didn't recognise, **More → I have this** links it to your copy. An unmatched copy is re-identified as that title on the spot; a copy matched to a different title asks first.

When the copy isn't in the library at all yet, the same dialog has **Locate the file** and **Import a file**. Locate lets you browse your video library folders (or paste a path as SoulSync sees it, which on Docker is the container's path), pick the file and, for a show, the season and episode. It's added as this title where it is: nothing is renamed, moved or copied, and a copy you already have stays beside it. Import takes a finished file from the import folder or a download folder and runs it through the importer as this title: your naming template, the library your rules pick (or one you choose), and the upgrade rules, so a file that isn't better than your copy is refused rather than written over. The original is kept by default (a hardlink where the disk allows, else a copy); pick Move to move it. Both show the file's quality, the copies you have and any problem before anything happens. On a library page the same two are under **More**.

Episodes are treated as facts: a scan that no longer sees an episode **demotes** it to missing rather than deleting the row, so your history and watch state survive server hiccups.
`
        },
        {
            id: 'vdet-quality',
            needs: 'admin',
            title: 'Per-Title Quality & Series Type',
            lede: 'Give individual titles their own quality profile and tell shows how their numbering works.',
            body: `
Assign a title its own **quality profile** ("this show is always 1080p, that movie is 4K"). Pick it from the title's Manage panel, or right in **Get** / **Manual search** with the **Profile** picker, even for a title that isn't in your library yet: the pick judges that search and grab, sticks to the title's wishlist entries, and the title keeps it when it lands, so its upgrades use it too.

![A title's quality badge on its detail page, showing it meets your 1080p target](vdet-quality.jpg)

**What a search asks for.** **Get** (Choose release), **Manual search** and the wishlist ask your indexers the same way, whether you own the title or not: its own name, its english and original-language names when they differ (\`Le Fabuleux Destin d'Amélie Poulain\` as well as \`Amélie\`), and its TMDB, IMDb and TVDB ids for the indexers that search by id. A release named by any of those passes the title check, and so does one named in any language TMDB has the title in (\`Rocco et ses frères\` for *Rocco and His Brothers*). A one-word name in another language (\`Oben\` for *Up*) only counts when the release carries the right year. A few extra words after the name, like the director's, pass when the release's year is the title's own year; sequel words (\`Part Two\`, \`Vol 2\`, \`II\`) never do.

**Edit the query.** Manual search opens with its query in a box at the top (\`Primal S02E03\`, \`Dune 2021\`). Leave it and the usual search runs, with the title's ids. Change it (add \`MULTi\`, a group, another spelling) and press **Search**: every source gets exactly what you typed, nothing added, and the results are still judged against the title. What you typed counts as one of the title's names for that search, still checked against its year.

**Filter and sort the results.** Every manual search (movie, show, season or episode) has a bar over its results: type to narrow by name, group or indexer, sort by best match, size, age, quality, format score, seeders, indexer or grabs, and open **Filters** to build conditions (resolution is 1080, codec is HEVC, group contains MeGusta, size less than 1 GB, language contains japanese) matched on all or any of them. **Language** reads the audio language tags in a release's name, by name or code, and **dual** or **multi** finds the dual audio ones; a release with no language tag is usually the original audio only. Name a filter to save it for every later search on your profile. The head says how many results there are, how many meet your profile and how many match your filter. It only changes what you see: Auto and the wishlist still rank releases by your profile.

**When a grab fails and SoulSync takes the next release**, the card you grabbed lists what it tried after (each release and whether it downloaded or failed too), and the result card of the release that replaced it is marked *Grabbed instead* or *Downloaded instead*. The episode row shows the newest attempt.

A title with no profile of its own uses its kind's default: set **New movies use** and **New shows use** under Settings > Quality (both start on **Default**). With the anime folder set, **New anime use** is there too (and **New 4K anime use** while Anime 4K is on): it is the Anime library's own quality profile, the same setting as on its card, and an anime show falls back to New shows use when it has none. Set a show's **series type** so numbering and matching behave correctly:

| Series type | For |
|-------------|-----|
| **Standard** | Regular season/episode shows |
| **Daily** | Talk shows, soaps — date-based episodes. Searched by air date, also by the host's short name the scene uses (\`Jimmy Kimmel 2026.12.15\` for Jimmy Kimmel Live!, \`Seth Meyers\` for Late Night with Seth Meyers), and by id with the date where the indexer supports it. A release under the short name counts only with the exact air date |
| **Anime** | Absolute numbering and anime-specific matching |

Both the quality profile and series type ride the download pipeline for every future grab and upgrade of that title. See [Quality Profiles & Formats](#vdl-quality).

**Packs numbered another way.** Some shows are cut differently than TMDB has them: Dragon Ball Z Kai is 6 seasons in one country and 3 in another, and a DVD release can split seasons its own way. A season pack numbered like that would land on the wrong episodes. In a show's **Details**, **Packs numbered by** lists the other orders TMDB keeps for the show (DVD, story arc, another country's seasons), and TVDB's (aired, DVD, absolute, alternate) when you have a TVDB key. Pick the one your packs follow and their SxxEyy is read through it: each file goes in where your library has that episode, found by the day it aired. The library, the guide and watch state keep the seasons they have, TMDB's or TVDB's. A file numbered past what that order lists is left in the download, never filed by its raw numbers. **The library's own numbering** (the default) turns it off. The order is read once when you pick it and kept with the show.

**Keeping a show in another season order.** The packs setting only reads packs. To have the show itself the way its DVDs or TVDB cut it, open it in the library manager and pick under **Season order**, in its **Details**. SoulSync lists every file's new name first. **Use this order** then renames the files with their subtitles and nfo files, changes the seasons in your library, and sets Plex or Jellyfin to the same order. Wishes, requests and watched marks move along. It doesn't start while a file is in the way, and if something fails on the way everything is put back. **The usual order** undoes it at any time.

- Releases keep their usual numbers, so each episode is searched by the number it came out with, and a pack's files land where your order has them. A season whose episodes came out in several seasons can't be searched as one pack: search the whole show or an episode
- **Plex** can show the orders in its own list (TVDB's aired, DVD and absolute, TMDB's own). **Jellyfin** shows the orders of the source that comes first for episodes in the library's settings: TheMovieDb, or its TheTVDB plugin. Orders your server can't show are greyed out, with the reason
- After the change your server has to find the renamed files. Until it has, the library stays as it is
- An episode the order doesn't list counts on after the one before it. New episodes do too, and if the order is changed later, the same place offers you the changes
- A show with stream links, or one that's on a linked Plex and Jellyfin both, can't be changed

**Files that are in already.** When you pick an order, SoulSync lists the show's files that went in by their pack's own numbers and where the order has each one (*S04E01 to S02E12*). The ones it knows came out of a pack are ticked. For the rest only you can tell, so they start unticked. **Move** files them under the right episodes and renames them to match, seasons that only existed because of the wrong numbers go away, and **Undo** puts it all back.
`
        },
        {
            id: 'vdet-people',
            title: 'People & Studios',
            lede: 'Actor and director filmographies, studio catalogs — and follow buttons that feed your watchlist.',
            body: `
**Person** pages show an actor or director's filmography with what you own highlighted. **Studio** pages show a production company's catalog.

From either, you can **follow** them straight into your [watchlist](#vwatch-follow) — so the next project from a director you love, or the next release from a studio you track, gets picked up automatically by release scanning.
`
        },
    ]
});

// Video: Watchlist — following people & studios, per-follow settings, release scanning.
registerDocsSection({
    id: 'video-watchlist',
    needs: 'video.watchlist',
    title: 'Video: Watchlist',
    icon: '🎬',
    pages: [
        {
            id: 'vwatch-follow',
            title: 'Following People & Studios',
            lede: 'Tell SoulSync who to keep an eye on — their new titles flow into your wishlist automatically.',
            body: `
The video **Watchlist** is how you tell SoulSync "keep an eye on this." Follow an **actor**, **director**, or **studio** and their upcoming and newly-released titles are automatically added to your [Wishlist](#vwish-wanted) so the download pipeline can go find them.

![The video watchlist: followed shows, people and studios with airing chips and episode counts](vwatch-follow.jpg)

Follow from anywhere a follow button appears: [detail pages](#vdet-people), [studio pages](#vsearch-studios), or search results.

## The Watchlist page

Four tabs: **Shows**, **People**, **Studios** and **Channels** (YouTube channels and playlists), each with its count. The line under the title says what the tab holds; on Shows it says how many aired episodes are missing across how many shows.

With the anime folder set there is an **Anime** tab right after Shows, and Shows leaves anime out. A show you follow is on Anime when it is anime by the library's rule (its files sit in the Anime or Anime 4K library, or, with no files yet, it is anime by type); an airing show you own is judged by its own library row. Anime has the same chips, sort and line under the title as Shows. The **Watchlist** button in the sidebar gets a second, outlined badge for anime beside the usual one, and the two add up to the whole list.

**Shows** holds every show you follow plus every airing show you own. The chips narrow it:

- **Missing episodes**: shows in your library where an episode has aired, is monitored, and has no file.
- **Up to date**: shows in your library with nothing aired missing.
- **Not in library**: shows you follow that your library does not have yet.

A poster only speaks up for an exception. A show with a gap gets a bar along the bottom of its poster and a line like **6 missing · 9 of 15** under its name; a show with nothing missing just shows its episode count. **Ended** and **Upcoming** shows carry a small label, airing ones do not, since nearly everything here is airing. Unaired and unmonitored episodes never count as missing.

Sort by **A to Z**, **Recently added**, or **Most missing** (Shows only) to put the shows furthest behind first. The search box filters whichever tab you are on, Channels included.

Hover a card for its controls: the eye unfollows, the download button opens Get, and people and studios have a cog for their back-catalog window. On a touch screen the controls are always shown.
`
        },
        {
            id: 'vwatch-settings',
            title: 'Per-Follow Settings',
            lede: 'Fine-tune each follow: how far back to reach into their catalog.',
            body: `
Each follow has one setting: the **back-catalog window** (\`lookback_years\`) — how far back to reach into their catalog. \`0\` is forward-only (upcoming and new releases), \`N\` reaches N years back, and \`-1\` is everything.

This keeps a prolific studio from flooding your wishlist while still catching the titles you care about.

> [!NOTE]
> Person scans are **movies only** — shows are followed through the watchlist's own show automations, not through person follows. There is no movies/TV/both choice per follow.
`
        },
        {
            id: 'vwatch-scan',
            title: 'Release Scanning',
            lede: 'Scheduled scans walk your follows, find what\'s new, and write it into the wishlist.',
            body: `
A scan automation walks your follows on a schedule, finds anything new, and writes it into the wishlist with poster art and season metadata — so entries render correctly and are ready to grab.

You can also trigger a check on demand when you're impatient about a specific release. Scan frequency and behavior are configurable under [Video: Automations](#video-automations).
`
        },
    ]
});

// Video: Wishlist — wanted & cutoff-unmet, search now & status, upgrade until cutoff.
registerDocsSection({
    id: 'video-wishlist',
    needs: 'video.wishlist',
    title: 'Video: Wishlist',
    icon: '🎬',
    pages: [
        {
            id: 'vwish-wanted',
            title: 'Wanted & Cutoff-Unmet',
            lede: 'Everything the video side wants but doesn\'t have at the quality you asked for.',
            body: `
The **Wishlist** is everything the video side wants but doesn't have at the quality you asked for:

![The video wishlist, Movies tab — wanted titles and still-hunting stats](vwish-wanted.jpg)

- **Wanted** — titles you don't own yet
- **Cutoff-unmet** — titles you own below their profile's cutoff quality

It's the video equivalent of a Sonarr/Radarr "Wanted" queue: the single list the download pipeline works through.

The page has three tabs — **Movies**, **TV** and **YouTube** — and looks and works like the music wishlist. Movies show as posters; shows and channels show as orbs.

With the anime folder set there is an **Anime** tab right after TV, and TV leaves anime out: a show is on Anime when it is anime by the library's rule (its files sit in the Anime or Anime 4K library, or, with no files yet, it is anime by type). Each tab's **Clear all**, **Export** and **Library** filter act on that tab alone; **Search all missing** still searches everything. The **Wishlist** button in the sidebar gets a second, outlined badge for anime episodes beside the usual one, and the two add up to the whole list.

## Grouped by what's wrong

Everything is grouped by what's holding it up, worst first:

- **Found, but turned down** — a release that *is* this title came back, and one of your rules (quality tiers, size cap, blocklist) refused it. This is the one you can act on.
- **Nothing found** — no source had a release that was this title
- **Couldn't search** — a source isn't set up or is down, so nothing was looked for
- **Keeps coming back empty** — searched three times or more, with no receipt saying why yet
- **Not posted yet** — the show is out there, this episode simply isn't yet (a wait, not a fault)
- **Downloading now**, **Still hunting**, **Upgrading**, **Not out yet**, **Not followed** and **Done** for everything that's fine

A show or channel sits in the group of its worst episode. **⚠ Failing** narrows the page to the stuck ones.

Click a poster or orb and a panel opens beside it (a drawer on a tablet, a bottom sheet on a phone). It says in plain words why the title is stuck, and lists every season and episode with **Search**, a **⋯** menu for **Pick a release** and **Retry with all sources**, and remove. Click an episode to open its synopsis, guest cast and **what the last search found** — every release each source returned and the rule that turned it down.

## Export

**⋯ → Export…** saves the wishlist as **CSV** or **JSON**: everything, **Movies** only, **TV shows** only or (with the anime folder set) **Anime** only, previewed before you copy or download it. One row per wanted movie, episode or YouTube video, with its type, title, year, season and episode, air date, TMDB id, status and when it was added.
`
        },
        {
            id: 'vwish-search',
            title: 'Search Now & Status',
            lede: 'Kick off an immediate hunt for a title — and see honestly where every entry stands.',
            body: `
**Search Now** kicks off an immediate hunt for a wishlist entry instead of waiting for the next automation pass.

![The wishlist toolbar: filters, the Failing toggle and Search all missing](vwish-search.jpg)

Status is shown honestly — searching, found, grabbed, failed with an attempt counter — so you always know where each title stands. Missing art can be backfilled for movies and shows in bulk, so the wishlist stays visually complete even for titles added from bare metadata.
`
        },
        {
            id: 'vwish-upgrade',
            needs: 'admin',
            title: 'Upgrade Until Cutoff',
            lede: 'Below-cutoff titles stay wanted until a strictly better release appears — then upgrade in place.',
            body: `
Titles below their profile's cutoff stay on the wishlist and are re-grabbed only when a **strictly better** release appears — no churn on sidegrades.

When an upgrade lands, it **replaces the file in place** in the real library folder using the video path resolver — so you upgrade quality without duplicating files or breaking your server's paths. Once a title meets its cutoff, it leaves the wishlist for good (until you raise the cutoff).
`
        },
    ]
});

registerDocsSection({
    id: 'video-downloads',
    needs: 'video.downloads',
    title: 'Video: Downloads',
    icon: '🎬',
    pages: [
        {
            id: 'vdl-queue',
            title: 'The Download Queue',
            lede: 'A live view of everything in flight — per-item speed, ETA, progress, and state.',
            body: `
The **Downloads** page is the mission-control view for video acquisition. Every grab shows live speed, ETA, progress, and state. From here you can grab a release manually, retry a failed one, cancel, or clear completed items.

![The video downloads page, with recent grabs and failed items to retry](vdl-queue.jpg)

## How a grab flows

::: steps
1. **Search** — find releases for a movie, episode, season, or pack from the detail page or wishlist.
2. **Evaluate** — each candidate is ranked against your [quality profile](#vdl-quality) and custom formats before it's accepted.
3. **Download** — the winning release goes to your download client (torrent, Usenet, or Soulseek) and is monitored to completion.
4. **Organize** — finished files are renamed and moved into your library according to your [organization settings](#vdl-organize), then your media server is told to scan.
:::

**Torrents keep seeding without taking the disk twice.** A torrent's file is never moved out from under your client. With **Hardlink torrents instead of copying** on (Settings > Library > Video organization, on by default), it goes into your library as a hardlink: the library and the torrent share one file, so a 40 GB film uses 40 GB, not 80. When the seeding rules later remove the torrent's data, the library keeps the film. A hardlink needs the download and library folders on one mount. In Docker that means one volume holding both (\`-v /data:/data\`, with the torrents in \`/data/torrents\` and the library in \`/data/media\`): two volumes (\`-v /data/torrents:/downloads -v /data/media:/library\`) are two mounts even on one disk, and a link between them can't be made. Then the file is copied, and SoulSync says so: the setting's row shows *Hardlinks aren't possible here: /downloads and /library are on different mounts. Mount a common parent folder into the container.*, Help & health lists **Torrents are copied, not hardlinked**, and the log says it once per pair of folders.

**Check hardlinks** (under the setting) makes a real hardlink from the download folder into each library folder and says whether it worked. Leave the folder box empty to test the folder your last torrent came from (or your path mappings), or type the folder your client saves to as SoulSync sees it.

Each finished download says how it went in: open it on the Downloads page and **Placed** reads *Hardlinked*, *Copied* (with why) or *Moved*. A hardlinked film shows up in both the torrent folder and the library: that's one file under two names, not two copies. \`ls -li\` shows the same inode number on both, and \`du\` counts it once.

> [!NOTE]
> Grabbing from the download modal's read-only lookups is open to any video-enabled profile. Actions that actually start a download require the profile's **download permission**; changing profiles, formats, and client config is admin-only.

## Queue actions

| Action | What it does |
|--------|--------------|
| **Grab** | Queue the selected release for download |
| **Retry** | Re-attempt a failed or stalled grab |
| **Block and retry failed** | (menu, admin) Blocklist every failed release and grab the next best release for each, one title at a time |
| **Cancel** | Stop an in-flight download and remove it from the queue |
| **Clear** | Remove completed items from the queue view |

The **Clients** view (Torrents / Usenet / Soulseek tabs) shows per-client health and throughput so you can see at a glance which download path is doing the work.
`
        },
        {
            id: 'vdl-quality',
            needs: 'admin',
            title: 'Quality Profiles & Formats',
            lede: 'Radarr-class quality ladders with cutoffs, plus scored custom formats that steer the ranker.',
            body: `
## Quality profiles

A **quality profile** is an ordered ladder of allowed qualities — for example, HDTV-720p → WEBDL-1080p → WEBDL-2160p → Bluray-2160p. Two settings control upgrades:

![Video quality profiles in Settings: the full quality ladder with accept toggles and an upgrade-until target](vdl-quality.jpg)

- **Allowed qualities** — which rungs of the ladder are acceptable at all.
- **Cutoff** — once a file at or above the cutoff is in your library, SoulSync stops looking for upgrades. Items below the cutoff stay on the wishlist with an "upgrade watch" flag until something better arrives.

## Audio language

For dubbed or MULTI copies, pick one or more **audio languages** on the profile and a mode:

- **Prefer**: releases tagged with one of your languages (FRENCH, VFF, TRUEFRENCH, GERMAN, iTA, LATINO and so on) or with MULTI / Dual Audio rank first, even over a higher resolution.
- **Require**: a release tagged only with other languages is skipped.

The scene only tags audio that isn't English, so a release with no language tag reads as English. With English on your list it counts as a match and is never ranked below one that spells out ENGLISH. With only other languages on your list it's the English original, so Prefer ranks it below a dub and Require skips it. Subtitle-only tags like VOSTFR or SUBFRENCH never count as audio.

For shows and films first made in another language, a few more settings under the languages (all off until you change them):

- **No language tag**: **Unknown** stops an untagged release from counting as English, so it gets no head start and the file decides
- **MULTI / dual audio**: **Unknown** does the same for MULTI, which never says which tracks it has
- **Original audio with subtitles**: when your language isn't out, the original audio with full subtitles in the language you pick is acceptable. It ranks below a release in your language, and Require doesn't skip it
- **Language before quality**: a release in your language beats a better quality tier. Size caps, rejects and enabled tiers still apply
- **Check the file after download**: the file's own audio and subtitle tracks are read before it's filed. One with neither your language nor the fallback isn't filed: the wish stays wanted, that release is skipped next time, and the file waits on the **Import** page for a look. A forced subtitle track (signs and foreign lines only) doesn't count, subtitles that came with the release do, and so do ones SoulSync fetches when subtitle downloads are on for that language

## How releases are ranked

Every search ranks releases the same way: the title's search modal, Auto, the wishlist's Search now, the hourly wishlist run, RSS sync, upgrades and the retry after a failed download. Among releases that meet the profile it compares, in order:

1. **Quality**: the tier's place on your ladder (move a tier up and it ranks higher), plus the profile's preferences: codec, HDR, audio, repack and audio language.
2. **Custom formats**: the summed format score.
3. **Tie-breaks**: lossless or Atmos audio, then how close the size is to your **preferred size**.
4. Then free slots or seeders, then the bigger file.

A later step only matters when everything above it ties, so a +100 format beats a release that only differs by an ENGLISH tag, Atmos or size, and never beats a better quality tier. Each result in a search has **Why this rank**, which lists every factor and its points.

**Preferred size** (per movie and per episode, off by default) sits beside the max size: releases closest to it win a tie. It never rejects anything, and it can't be set past the max size.

**Separate sizes for anime** (on a profile used for TV or both, once there is an anime library) gives anime its own max and preferred episode size and its own season pack limits. They start from the TV numbers. Off, the TV sizes count for anime too. A profile used only for anime has no switch: its sizes are anime's already.

## Used for

A named profile is **Used for** Movies, TV, Anime or Both. The request sheet, Get and Manual search for members, and Seerr apps only offer the profiles that fit the title: a movie gets Movies and Both, a TV show gets TV and Both, an anime show gets Anime, TV and Both. **Anime** is there once the anime folder is set. The Default profile is always Both.

## Save to

**Save to** picks the library new titles on the profile are filed in: **Main library**, or **4K library** once that folder is switched on in Settings > Library > Folders. Until then a 4K profile files into the main folder. See [4K libraries](#vid-sources). An anime show with no profile of its own goes to Anime 4K when Anime 4K is switched on and the profile under **New shows use** saves to 4K, and to Anime otherwise.

## Custom formats

**Custom formats** are scored release matchers layered on top of the profile. They nudge the ranker toward releases you like (a preferred release group, a specific HDR flavor, TrueHD audio) and away from ones you don't (extras, mislabeled scene tags). Positive scores boost a release; negative scores penalize it. Formats rank right after quality, so a modest score like +100 for a preferred group is enough: it doesn't need inflating to outweigh a language tag or a bigger file.

## Per-title overrides

Quality isn't one-size-fits-all — see [Per-Title Quality & Series Type](#vdet-quality) for how individual movies and shows carry their own quality profile and series-type setting, overriding the global default.

> [!WARNING]
> Quality profile and custom format reads are open to any video-enabled profile (the download modal needs them to queue a grab); only **writes** are admin-only. Download-client credentials are admin-only for both reads and writes — those reads can expose tokens.

YouTube grabs use their own separate quality selector rather than the movie/TV ladder.
`
        },
        {
            id: 'vdl-lists',
            needs: 'admin',
            title: 'Import Lists',
            lede: 'Turn lists you curate elsewhere — TMDB, IMDb, Plex Watchlist — into titles SoulSync goes and gets.',
            body: `
**Import lists** sync an external list into your video acquisition lists. SoulSync periodically pulls each list in — movies go to the video wishlist, shows are followed on the watchlist with the list's monitor policy — and the pipeline then searches for and downloads them.

## Supported sources

- **tmdb_list** — a public TMDB list id
- **tmdb_chart** — a living chart (trending_movies, top_shows, …)
- **imdb_list** — an IMDb list id. IMDb has stopped letting programs read its lists, so these find nothing until it does again. The same list on TMDB or MDBList works
- **plex_watchlist** — your Plex account's watchlist

## Setting one up

::: steps
1. Open **Video → Settings → Downloads** (admin) and add a list: choose the source and paste the list URL or identifier.
2. Pick the quality profile new titles should use.
3. Save — the next sync imports any titles you don't already have (movies as wishlist items, shows as watchlist follows).
:::

> [!TIP]
> Import lists are a great way to share curation duties: let a partner maintain a TMDB list and your library fills itself in.

There's no per-list schedule — syncing runs through the **Sync Import Lists** automation block, so you decide the cadence with an automation on a schedule. Import-list configuration is admin-only.
`
        },
        {
            id: 'vdl-blocklist',
            needs: 'admin',
            title: 'Blocklist & Recycle Bin',
            lede: 'Bad releases get quarantined automatically — and replaced files are kept, not destroyed.',
            body: `
## Blocklist

When a grab turns out to be a bad file — corrupt, mislabeled, wrong title — SoulSync **blocklists** that specific release (by source + filename). The blocklist is honored at every stage:

![The downloads Review tab, with the recycle bin and blocklist](vdl-blocklist.jpg)

- The **ranker** filters blocked releases out of future searches.
- **Retry** and automatic re-queries skip them.
- A **manual grab** always overrides the blocklist, in case you know better.

## When the download client fails a release

When SABnzbd or the torrent client reports a movie or episode as failed, or a torrent stalls, SoulSync blocklists that release and searches again straight away, so the next release your quality profile ranks is grabbed: the next one from the same group at the same quality first, then lower qualities the profile still accepts. You get the **download failed** notification only when it gives up:

- no other release your profile accepts was found (the item stays on the wishlist), or
- 5 releases of the same title (or episode) failed in 2 days. A client that fails everything, like a full disk or a wrong category, would otherwise blocklist every release there is, so it stops and asks you to check the client.

The replaced job is taken out of the client with its partial files, so a stalled torrent doesn't keep going next to its replacement; one it gave up on stays for you to look at. A job the client simply lost (deleted by hand, connection trouble) isn't treated as a bad release. **Cancel** on a torrent or usenet download takes it out of the client too. Turn it off with **When a video download fails, grab the next best release** in Settings, on the usenet client's card.

**Releases that hold programs.** A torrent whose files include a program or shortcut (an \`.exe\`, \`.lnk\`, \`.zipx\`, \`.bat\`, \`.scr\`, \`.msi\`…) is malware dressed as a release. It's refused before it reaches the client, from the .torrent's own file list: blocklisted, and the next release grabbed. SoulSync only ever imports video files, so one never reached your library, but it used to download whole first. On by default; **Refuse releases that hold programs or shortcuts** in Settings > Downloads turns it off. A magnet has no file list until the client fetches it, so it goes through as before. A "visit our site" \`.url\` or a \`.txt\` doesn't count. A full Blu-ray or DVD disc image (a BDMV or VIDEO_TS folder) is refused as well, named as a disc image rather than malware, since SoulSync can't import one.

**Downloads that crawl.** The stall check catches a download that stops. **Give up on downloads slower than** (KB/s) and **Or that would take longer than** (hours) catch one that keeps crawling: a torrent or usenet job under the speed, or with its time left past the limit, for half an hour straight goes to the next release like a failed one (the 5-in-2-days limit applies). Both 0 (off) by default; a dip back up, pausing the job, or a restart of SoulSync starts the half hour again. SABnzbd doesn't report each job's own speed, so the speed floor never applies to SABnzbd jobs (the time limit does).

**Download cleanup** (Tools > Management, admins) holds the rest:

- **Orphaned downloads.** Files and folders in your torrent clients' download folders that none of your clients claims any more: a torrent removed without its data, a cancelled grab, a client set up again. Every client's torrents count together, so two clients sharing a folder never take each other's files, and a file still downloading under its \`.!qB\` or \`.part\` name belongs to its torrent. **Find** lists them (name, size, age, folder), touches nothing and ticks nothing: you pick what goes. **Recycle** moves it into a \`.soulsync_recycle\` folder inside that download folder, never a delete; the daily **Empty recycle bin** pass clears it after the recycle keep days, and **Put back** returns one until then. Only entries unchanged for the days you pick (14 by default). Never taken: a download SoulSync is still working on, a folder a client uses (its default, temp or incomplete folder, a category or label folder, any torrent's own folder) or anything holding one, and other apps' folders in a shared download folder (Soulseek, usenet, music downloads, your libraries). A download folder that is, or sits inside, one of those other folders (the shared default where Soulseek and torrents use one folder, or a torrent saved into a library) isn't looked in at all. A client's paths are read only as they are, through the completed path you set for that client, or through a remote path mapping in Settings > Downloads, never guessed. Find lists each folder it didn't look in and what it's shared with, and names any finished torrent your client says is in error (its files gone or its disk unreadable; tracker warnings don't count), so you can remove it there if its files are gone. A client you never set up (no address) is skipped. If any client can't be asked what it has (or is set up without its address), a torrent doesn't say where it's saved or its folder can't be reached, or a finished torrent isn't in the folder its path points to, nothing is judged at all and Find says why. The **Orphaned Downloads** job in Library Maintenance does the same on a schedule; it's off until you switch it on.
- **Never touch.** Release names (or a whole word of one, like a group), trackers or indexers, client categories and torrent hashes, one a line. A release that matches is never refused for holding programs, never given up on as slow or stalled, and its files are never taken as orphaned. Empty by default.

## Recycle bin

When an upgrade replaces an existing file, the old file isn't deleted outright — it lands in a **recycle bin** first. If the "upgrade" turns out to be worse, you can recover the original.

The bin is a hidden \`.ss_recycle\` folder inside each library, with \`.plexignore\`, \`.ignore\` and \`.ndignore\` files in it so Plex, Jellyfin and Navidrome skip it. SoulSync's own scans never read it, or its other working folders, as media. A visible \`ss_recycle\` folder from an older version is moved into the hidden one the first time the bin is read, entry by entry, so nothing is lost and restore still works. A title your media server already indexed from the old folder (a show called "Ss Recycle") is forgotten at the next scan; its files stay in the bin. If you set your own recycle folder, keep it outside every folder your media server scans: SoulSync doesn't write ignore files into a folder you chose.

> [!NOTE]
> Blocklist management is admin-gated, since it affects what the whole server will download.
`
        },
        {
            id: 'vdl-history',
            title: 'History',
            lede: 'A permanent archive of every grab and its outcome.',
            body: `
The **History** view archives every grab with its outcome — what was grabbed, when, from which source, and whether it succeeded. It's the paper trail for your library: useful for auditing, for figuring out why a title never arrived, and for spotting patterns in failing sources.

![Video download history, with completed grabs and failed attempts](vdl-history.jpg)

After a download completes, a lightweight post-download scan probes your media server first and skips a full library crawl when it can already see the newest grab — faster imports, less churn.
`
        },
        {
            id: 'vdl-organize',
            needs: 'admin',
            title: 'Organization & Rename',
            lede: 'Naming schemes, folder layout, and mass rename with a preview before you commit.',
            body: `
## Naming & folders

Set your **naming scheme** (how files and folders are named — title, year, edition tags, season/episode patterns) and your **folder layout** once, and every import follows it. Consistent naming keeps Plex/Jellyfin matching clean. **Colons in titles** picks what a ':' becomes, since file systems don't allow one: deleted (Dexter Resurrection, the default), smart (Dexter - Resurrection, and 12:30 becomes 12-30), space dash space, or a dash. Mass Rename brings files you already have in line.

**\`$absolute\`** in an episode template is the episode's absolute number, its place in the show's aired order with specials left out, at three digits: \`Frieren - S01E05 - 005\` (wider past 999, \`005-006\` for a two-episode file). A special has none, so it is named without it and the separator before it goes too.

**Anime episode template** names the episodes of an anime show (set to anime by hand, or in a library marked anime) by its own template, so anime can carry \`$absolute\` while every other show keeps the episode template. Left empty, anime is named like any other show.

**Two shows with one name** never share a folder. The first one in the library keeps the plain folder (\`The Office\`); a later show whose title renders to that same folder is filed with its year (\`The Office (2001)\`), or with its TMDB id when the year is the same too. SoulSync knows a folder is another show's from the library, from its own finished downloads, and from the folder's \`tvshow.nfo\`, so this holds before your media server has scanned anything.

## Mass rename

Already have a library with messy names? **Mass rename** shows you a full preview of what every file *would* become under your current scheme, and only applies the changes when you confirm. Nothing is renamed blind.

## When imports fail

Sometimes a completed download can't be placed automatically — ambiguous match, unexpected folder layout. Those land in [Failed Imports](#vimp-failed), where an admin can manually place each file into the right title or dismiss it.
`
        },
    ]
});

registerDocsSection({
    id: 'video-requests',
    needs: 'video',
    title: 'Video: Requests',
    icon: '🎬',
    pages: [
        {
            id: 'vreq-flow',
            title: 'Request → Approve → Wishlist',
            lede: 'Let non-admin members ask for movies and shows; admins approve with one click.',
            body: `
The **Requests** system gives every member a voice in what gets added. A member searches for a movie or show and submits a request; an admin reviews the queue and either **approves** it — movies drop straight onto the wishlist, shows go to the watchlist — or **denies** it.

![The requests page: waiting requests with one-click approve buttons](vreq-flow.jpg)

## How it works

::: steps
1. **Member requests** — any video-enabled profile can submit a request for a title.
2. **Admin reviews** — the queue shows pending requests with a counts badge so admins never miss one.
3. **Approve or deny** — approving adds the title to acquisition immediately (movie → wishlist, show → watchlist with the monitor policy expanded); denying closes the request.
4. **Clean up** — resolved requests can be cleared from the queue; a member can withdraw their own request at any time.
:::

> [!NOTE]
> Members submit requests and see their own. Viewing everyone's requests and approving/denying are **admin** actions.

This is the video equivalent of the music side's request flow — one shared pattern for household curation.

## Where a title stands

Every poster on the video side (Search, Discover, people, studios, More like this) wears one badge that says where the title stands, for everyone, not just you:

| Badge | Means |
|---|---|
| **In Library** | It's on your server. |
| **Partial** | A show with some aired episodes on your server. |
| **Requested** | Someone asked and it's waiting for an admin. |
| **Approved / Wishlisted / Watchlisted** | It's on its way. |
| **Searching / Downloading** | A download is running. The badge follows it. |
| **Failed** | It's still wanted but the last download didn't work. |

The detail page shows the same thing above its buttons, with how far a download is, what each season has for a show, and who asked. Admins see names; members see their own ask and "someone" for everyone else's. **Your requests** there opens the Requests page, where you can follow every ask you made.

Asking for something already on its way is refused, so the queue never gets a duplicate. If someone else already asked and it's still waiting, **Ask too** adds you to that request (it doesn't use up your request limit) so you hear when it's decided. The Seerr compatible API reports the same status.

## Once it's here, and while it's not

A request is for the title, not for a quality. A movie or an episode reads **In your library** as soon as its file is there, and moves to **Available**. When the file came in below its quality profile's cutoff, the profile keeps looking for a better copy: the row says **In your library · looking for a better copy**, and that search is the upgrade, not the request. A show request counts the seasons it asked for (every season when it asked for none), and an episode that already has its file isn't counted as missing while its upgrade is looked for.

An approved request goes onto the wishlist of whoever asked, where the wishlist automation searches it and retries it until it lands. A show arrives once an episode of the seasons it asked for has its file. **New episodes too** in the request decides what comes after: on, the show joins the watchlist of whoever asked and new episodes keep coming; off, only the seasons asked for do (it starts off when you ask for the first season, to try a show out). Whoever approves can change it. If a movie or episode request's wish drops off the wishlist without its asker taking it off (a library change, say), it's put back once, still held when it was approved to be picked by hand, and the request's history says **Back on the wishlist**; the wishlist automation does this on its own runs. A request that gave up stays given up.

Taking an approved request's title off your own wishlist stops it: it isn't put back, it reads **Taken off the wishlist** with no next search, and its history says so. One that dropped off again after its one put-back reads **No longer on the wishlist**. Withdrawing an approved request that hasn't arrived takes its wish off the asker's wishlist too, unless another of their requests still wants the title.

Admins and moderators see every profile's wishlist: on **Wishlist**, set **Whose** to **Everyone's**. Each title shows once, with whose wishlists it's on and who asked for it (and **via Seerr** when it came from there), and a request held for a release pick has its own **Waiting for a pick** group. From that view you can **Search now** or **Pick a release** for a title (on its panel, or on the poster when you hover it): the search runs for the person who wants it, into their library with their quality profile, and when several people want it the panel asks **For** whom. Removing stays with each person's own view, or the request on **Requests**. A member sees only their own asks named.

## Anime

With the anime folder set, an anime show is asked for as anime. Its Request button follows the profile's anime requests switch (Settings > People, after TV shows), the sheet says **Anime** or **Anime episode**, and the quality list is anime's (profiles Used for Anime, TV or Both), starting on the profile's anime default or, without one, the anime library's default quality profile. The ask counts against the anime request limit. Get and Manual search, a movie night grab and the calendar's Get missing hold an anime show to the same anime quality rows. It is still filed as the show or the episode, so it is approved, picked and followed like any other show.

The Requests page keeps anime apart: the filter has **Anime** and **Anime episodes** beside Movies, TV Shows and Episodes, anime rows say so, and Requests under **Wanted** gets a second count for the anime asks waiting (the first counts the rest). **Approval settings** gets an **Anime** row. It starts on TV's choice and keeps its own once you save it.
`
        },
    ]
});

registerDocsSection({
    id: 'video-calendar',
    needs: 'video.calendar',
    title: 'Video: Calendar',
    icon: '🎬',
    pages: [
        {
            id: 'vcal-grid',
            title: 'Week, Agenda & Month',
            lede: 'Every episode and movie release, each one showing where it stands.',
            body: `
The **Calendar** shows what airs this week for the shows you follow, plus release dates for the movies on your wishlist. Up top, **Next up** shows the next three episodes as one billboard; hover one to open it out.

![The video calendar week view, with airing episodes and their states](vcal-grid.jpg)

Three views, with ‹ › and **Today** to move around (or the ← → and T keys):

- **Week**: seven columns, grouped by time of day. A whole season dropped on one day is a single card (*S2 · E1–19 · 19 eps*).
- **Agenda**: one list with episode stills and a line saying why each is in its state. On the current week it starts at today; earlier days fold away.
- **Month**: a six-week grid, one line per show per day. Click a day to open it in the agenda.

**Watchlist** shows the shows you follow plus every airing show you haven't muted; **All library** shows every airing show you own. Followed shows that aren't in your library yet appear too, marked *Not in your library*. Specials (season 0) are hidden unless you turn on **Show specials** in the ⋯ menu.
`
        },
        {
            id: 'vcal-states',
            title: 'Episode States',
            lede: 'Every card says whether you have it, are getting it, or nothing is.',
            body: `
| State | Means |
|---|---|
| **In library** | The file is on your server |
| **Downloading** | Being fetched now; the card shows its percent |
| **Queued** | Waiting for a download slot |
| **Wanted** | On your wishlist and being searched |
| **Failed** | Searched, and nothing passed your quality profile. Open it to **Retry now** |
| **Missing** | Aired, and nothing is looking for it |
| **Auto** / Upcoming | Hasn't aired. *Auto* means the airing automation will grab it after it airs |
| **Not monitored** | You told SoulSync to stop looking for it |

![A calendar card close-up: an aired episode marked Missing](vcal-states.jpg)

The chips above the calendar count each state and filter to it. When aired episodes are **Missing**, a bar offers to wishlist all of them at once. Click any episode for details: an admin can **Ignore** one (stop monitoring it), and anyone with download rights can wishlist or retry it.

The line at the right says when air dates were last refreshed from TMDB and when the auto-wishlist last ran, so a quiet calendar and a stalled automation never look the same. The page refreshes itself every 15 seconds while something is downloading, every few minutes otherwise, and whenever you come back to it.
`
        },
        {
            id: 'vcal-auto',
            needs: 'admin',
            title: 'Auto-Wishlist for Airings',
            lede: 'How aired episodes reach your wishlist without you.',
            body: `
**Auto-Wishlist Episodes Airing Today** runs every 4 hours. Each run looks back a week and adds every aired, monitored episode you don't own for the shows you follow, **once each**. An episode you remove from the wishlist isn't added back.

![The calendar's auto-wishlist banner and the Auto state card](vcal-auto.jpg)

Looking back a week means a run the server missed (asleep, restarting) costs a few hours, not a day, and an episode TMDB lists late, like a streaming season posted on release day, still gets picked up. **Refresh Airing TV Schedules** re-pulls air dates from TMDB every night, so the calendar and the automation both see new and moved episodes.

Unaired episodes aren't added ahead of time: they show as **Auto** until they air. RSS sync then grabs them as soon as a release is posted.
`
        },
        {
            id: 'vcal-movie',
            title: 'Movie Lane',
            lede: 'Release dates for the movies on your wishlist.',
            body: `
Movies on your wishlist appear on the day they reach **cinemas** and the day they're **available** at home (digital or physical). A film that skips cinemas gets one entry. Each movie shows its state like an episode does: wanted, downloading, failed or in your library.
`
        },
        {
            id: 'vcal-ical',
            title: 'iCal Feed',
            lede: 'Subscribe to upcoming airings and releases from any calendar app.',
            body: `
Open the ⋯ menu and choose **Subscribe in a calendar app**. Copy the link into Google Calendar, Apple Calendar or Outlook ("add calendar from URL").

![The Subscribe in a calendar app dialog with the .ics feed link](vcal-ical.jpg)

The link has your own token in it, so a calendar app can read it without signing in, and it shows your calendar: your follows, your profile's rating limits. Treat it like a password. **Reset link** makes a new one and the old one stops working.

The feed covers the next 14 days; add \`days=60\` to the link for up to 60. Episodes with a known air time are timed events, everything else is all-day.
`
        },
    ]
});

registerDocsSection({
    id: 'video-automations',
    needs: 'admin',
    title: 'Video: Automations',
    icon: '🎬',
    pages: [
        {
            id: 'vauto-shared',
            title: 'Shared System Automations',
            lede: 'The same automation engine as the music side — scheduled tasks and event workflows for video.',
            body: `
The video side surfaces the same **system automation engine** the music side uses: scheduled tasks and event-driven workflows, minus the music-only kinds (Beatport, user, playlist triggers). SoulSync seeds **28 system automations** for video — all enabled, all editable or deletable.

## The page

Video's Automations page is the same page the music side has, showing video's automations only. Four pills along the top:

- **Overview**: the next 24 hours drawn as a lane of runs, what is up next, what needs attention, and what ran last with what each one did.
- **All automations**: every video automation in sections (Operations, your own groups, My Automations, Maintenance). The chips above narrow it to Needs attention, Scheduled, Event-driven or Switched off, and the search box and the two filters narrow it further. Click a row to open it: when it runs, what it does, its last runs, and Run now, Edit and Run history. The switch on the row turns that one automation on or off.
- **Activity**: the last 24 hours by automation with failures first, and the last week by day.
- **Guides**: one-click pipelines, single recipes, tips and the block reference, all written for video.

**Automations on** at the top right is the video side's master switch. It starts paused on a new install. While it is paused nothing runs on a schedule or an event, each automation keeps its own switch, and Run now still works. It does not touch the music side.

**New automation** opens the builder with video's own triggers and actions. The **Auto-Update Overlays** row also has **Configure overlays**, which opens the same per-scope overlay settings the Overlay Studio uses.

![Video automations: the shared system automations with their schedules and run counts](vauto-shared.jpg)

## Seeded video system automations

| Name | Schedule | What it does |
|------|----------|--------------|
| **Auto-Scan Video After Downloads** | On *Video Download Batch Done* | Scans the server for new downloads, waits for it to finish, then fires *Video Library Scan Done* |
| **Auto-Update Video Database After Scan** | On *Video Library Scan Done* | Reads newly-indexed media from the server into SoulSync |
| **Auto-Update Video Database (Hourly)** | Every hour | Incremental server read so manual additions appear within the hour |
| **Refresh Airing TV Schedules** | Daily 23:00 | Re-pulls TMDB episode schedules (air dates, stills) for still-airing watchlisted shows |
| **Auto-Wishlist Episodes Airing Today** | Every 4 hours | Wishes every episode that aired in the last week for followed shows, once each; prunes ended/canceled shows |
| **Refresh Stale Metadata** | Every 6 hours | Re-pulls the stalest matched movies & shows (up to 500/run, skipping anything refreshed in the last 30 days) |
| **Auto-Update Overlays** | Daily 04:00 | Renders + pushes enabled overlay templates onto server artwork |
| **Sync Collections** | Daily 04:30 | Resolves + pushes every enabled collection to the server |
| **Clean Up Plex Images** | Every 7 days | Clears Plex's stale cached artwork so replaced posters/overlays actually show |
| **Clean Search History** | Every hour | Removes old Soulseek searches |
| **Clean Completed Downloads** | Every 5 minutes | Clears completed downloads and empties directories |
| **Full Cleanup** | Every 12 hours | Clears quarantine, download queue, import folder, and search history in one sweep |
| **Auto-Backup Database** | Every 3 days | Timestamped backup of the video library database |
| **Auto-Deep Scan TV Library** | Weekly, Mon 02:00 | Full reconcile of the TV library — re-reads every show, drops what the server no longer has |
| **Auto-Deep Scan Movie Library** | Weekly, Tue 02:00 | Full reconcile of the movie library |
| **Auto-Scan Watchlist People** | Daily 03:00 | Wishes every movie a followed person acted in or directed that you don't own |
| **Auto-Scan Watchlist Studios** | Daily 03:30 | Wishes every movie a followed studio produced that you don't own |
| **Auto-Scan Watchlist Channels** | Every 6 hours | Wishes new long-form uploads from followed YouTube channels (Shorts excluded) |
| **Auto-Scan Watchlist Playlists** | Every 6 hours | Wishes newly-added videos from followed YouTube playlists |
| **Auto-Process Movie Wishlist** | Every hour | Grabs wished, released movies from Soulseek per your quality profile |
| **Auto-Process Episode Wishlist** | Every hour | Grabs wished episodes from Soulseek per your quality profile |
| **Auto-Process YouTube Wishlist** | Every hour | Downloads wished YouTube videos via yt-dlp |
| **RSS Sync (Instant Grabs)** | Every 15 minutes | Pulls indexer RSS via Prowlarr and instantly grabs wishlist matches — no waiting for the hourly drain |
| **Seeding Sweep** | Every 30 minutes | Removes completed torrents that hit your seed ratio/time goal (library copy untouched) |
| **Refresh Fresh Releases** | Every hour | Warms the [Fresh Releases board](#vsearch-fresh) — pulls the EXT.to board and matches new releases to their detail pages |
| **Sync Import Lists** | Every 6 hours | Imports TMDB/IMDb charts and lists + your Plex watchlist into acquisition |
| **Auto-Clean Old YouTube Episodes** | Daily 04:00 | Deletes downloaded channel episodes outside each channel's keep window |
| **Empty Recycle Bin** | Daily 04:30 | Permanently deletes recycled files older than the keep window |

> [!TIP]
> Stagger-heavy schedules (watchlist scans, wishlist drains, seeding sweep) already have startup delays baked in so a restart doesn't fire everything at once.

## The 30 video action blocks

Every action below is a DO block you can drop into your own automations. Config shown as *field (default)*.

| Action | What it does | Key config |
|--------|--------------|------------|
| **Scan Video Library** | Tell the media server to rescan your movie/TV sections, then read what it found into SoulSync | Mode (Full), Library (Movies + TV) |
| **Index New Video Files** | Make sure new downloads are in your library: your media server is asked to index them (skipped if it already has them) and SoulSync waits; with Standalone they are already in. Then fires *Video Library Scan Done* | Library (all), Skip if present (on), Grace 2 min, Max wait 60 min, Fallback wait 120 sec |
| **Update Video Database** | Read newly-indexed media from the server into SoulSync | Mode (Incremental), Library (all) |
| **Update Video Database (Hourly)** | Same incremental read for an hourly schedule — pair with a 1-hour Schedule trigger | — |
| **Deep Scan TV Library** | Full reconcile of TV: re-read every show, drop what the server no longer has (never touches movies) | — |
| **Deep Scan Movie Library** | Full reconcile of the movie library (never touches TV) | — |
| **Refresh Airing TV Schedules** | Re-pull TMDB episode schedules for still-airing watchlisted shows — run a couple hours before the airing run | — |
| **Refresh Stale Metadata** | Rolling freshness pass over the stalest matched titles (ratings, overviews, art, air dates); never clobbers your locked data | Items per run (500), Skip movies/shows refreshed within 30 days |
| **Clean Old YouTube Episodes** | Delete downloaded channel episodes outside each channel's keep window (history kept so they're never re-downloaded) | — |
| **Empty Recycle Bin** | Permanently delete recycled files older than the keep window in Settings → Library → Import and files | — |
| **Wishlist Aired Episodes** | Add every episode that aired in the last week (followed shows) to the wishlist, once each, so a removed one stays removed; optionally prune ended/canceled shows | Prune ended shows (on) |
| **Scan Watchlist People** | Wishlist every movie a followed person acted in or directed that you don't own | — |
| **Scan Watchlist Studios** | Wishlist every movie a followed studio produced that you don't own | — |
| **Scan Watchlist Channels** | Wishlist new long-form uploads from followed YouTube channels | — |
| **Scan Watchlist Playlists** | Wishlist newly-added videos from followed YouTube playlists (each becomes its own show) | — |
| **Process Movie Wishlist** | Auto-grab wished, released movies from Soulseek per your quality profile | Max simultaneous searches (3) |
| **Process Episode Wishlist** | Auto-grab wished episodes from Soulseek per your quality profile | Max simultaneous searches (3) |
| **RSS Sync (Instant Grabs)** | Instantly grab wishlist matches from indexer RSS (needs torrent/Usenet + Prowlarr) | — |
| **Refresh Fresh Releases** | Keep Search → Fresh Releases warm: pull the EXT.to board, match releases to detail pages (poster, IMDb, rating) | Max new releases to match per run (40) |
| **Sync Import Lists** | TMDB lists/charts, IMDb lists, and your Plex watchlist enter acquisition automatically | — |
| **Seeding Sweep** | Remove completed torrents at your seed ratio/time goal — the client's copy only, library copy never touched | — |
| **Process YouTube Wishlist** | Download wished YouTube videos via yt-dlp into channel/year/date shows | Max simultaneous downloads (3) |
| **Clean Search History** | Remove old Soulseek searches | — |
| **Clean Completed Downloads** | Clear completed downloads and empty directories | — |
| **Full Cleanup** | Quarantine + download queue + import folder + search history in one sweep | — |
| **Backup Database** | Timestamped backup of the video library database | — |
| **Apply Overlays** | Render + push enabled overlay templates onto server artwork | — |
| **Sync Collections** | Resolve + push every enabled collection to the server | — |
| **Clean Up Plex Images** | Clear Plex's stale cached artwork so replaced posters/overlays actually show | — |
| **Run Maintenance Job** | Force-run one [Library Maintenance](#vtool-repair) job (or all enabled due jobs) | Job (All enabled jobs) |

If you already know the [music automations](#auto-overview), the video side works identically — same builder, same signals, same history view.
`
        },
        {
            id: 'vauto-events',
            title: 'Event Triggers',
            lede: 'Chain workflows off video events: a grab starts, a scan finishes, a download completes.',
            body: `
The video builder exposes **19 video-only event triggers**, plus the shared ones (Schedule, Daily Time, Weekly Schedule, Monthly Schedule, App Started, Signal Received, Issue Reported, Issue Status Changed, Issue Reply, Webhook Received — the same blocks the music side uses).

![The automation builder's trigger palette, including video download events](vauto-events.jpg)

Triggers with conditions let you filter (e.g. only fire when \`kind\` is \`movie\`, or when a finding's severity is \`critical\`). Every trigger also exposes its variables — \`{title}\`, \`{quality}\`, \`{season}\`, … — for use in notification message templates.

| Trigger | Fires when | Key config (conditions) |
|---------|-----------|-------------------------|
| **Release Grabbed** | A release is handed to a download client (Soulseek / torrent / Usenet) — fires at grab time with the release name, long before anything lands in the library | title, kind (movie / show / youtube), quality, source |
| **Video Download Batch Done** | A batch of video downloads finishes | — |
| **Video Library Scan Done** | The media server finishes rescanning your video sections | — |
| **Request Filed** | A user files a request on the Requests page | title, kind, requester |
| **Request Approved** | An admin approves a request and the title enters acquisition | title, kind, requester |
| **Request Declined** | An admin declines a request | title, kind, requester |
| **Request Arrived** | A title somebody requested shows up in the library | title, kind, requester |
| **Video Downloaded** | One movie, episode, or YouTube video finishes downloading and lands in the library | title, kind, channel, quality |
| **Video Download Failed** | A download gives up for good (after retries) — the item goes back on the wishlist | title, kind, error |
| **Video Import Failed** | A file downloads fine but can't be placed (sample, wrong episode, not an upgrade) and needs manual import | title, kind, error |
| **Quality Upgrade Landed** | A download **replaced** an existing library copy with a better one | title, kind |
| **Maintenance Finding Raised** | A Library Maintenance job raises a **new** finding — condition on severity \`critical\` for outage alerts | job_id, finding_type, severity, title |
| **Maintenance Scan Done** | A Library Maintenance job finishes a scan | job_id, status |
| **Video Wishlist Item Added** | Something is added to the video wishlist (a movie, one or more episodes, or YouTube videos) | title, kind |
| **Video Watchlist Follow** | A show, person, channel, or playlist is followed on the watchlist | title, kind |
| **Video Watchlist Unfollow** | A show, person, channel, or playlist is unfollowed | title, kind |
| **Collections Synced** | A collections sync pass finishes (manual or the nightly automation) | — |
| **Overlays Applied** | An overlay apply pass finishes | — |
| **Video Database Updated** | SoulSync finishes reading the server's library into its database | — |

::: steps
1. Pick a trigger — e.g. **Video Downloaded** to react to every finished download.
2. Add conditions — e.g. only when \`kind\` is \`episode\` and \`quality\` is below your target.
3. Add a DO action — e.g. **Refresh Stale Metadata**, or **Fire Signal** to hand off to a second automation.
4. Add THEN steps — notify yourself on Discord, run a script, fire a signal.
:::

> [!TIP]
> The classic post-download chain is already seeded for you: **Auto-Scan Video After Downloads** (Video Download Batch Done → Index New Video Files) and **Auto-Update Video Database After Scan** (Video Library Scan Done → Update Video Database). Chain your own steps after them — e.g. *Video Database Updated → Apply Overlays → Discord*.

See [Automations](#auto-overview) for the full builder reference.
`
        },
    ]
});

registerDocsSection({
    id: 'video-youtube',
    needs: 'video.youtube',
    title: 'Video: YouTube Channels',
    icon: '🎬',
    pages: [
        {
            id: 'vyt-follow',
            title: 'Following Channels',
            lede: 'Follow a YouTube channel like a show — new uploads flow through the normal download pipeline.',
            body: `
Follow a **YouTube channel** (or a specific **playlist**) the way you'd follow a TV show. SoulSync uses yt-dlp to track new uploads and bridges them into the video wishlist/watchlist, so channel videos flow through the same download pipeline as everything else.

![The YouTube Channels tab before a media server is connected — no channels pulled in yet](vyt-follow.jpg)

It's visual-first: channels get artwork and a proper detail page showing their videos, what you own, and what's still available.

## The channel page

Videos show as a **grid** of thumbnails, like YouTube's own Videos tab: title, views, date, length, and a **Downloaded** or **In wishlist** badge. Click a thumbnail to play it. Each card has a download button for videos you don't have, and a **⋯** menu with wishlist, download again and Open on YouTube. Prefer the old wide rows? The **Grid / List** switch next to the sort menu remembers your choice.

Upload years show as pills above the videos, and search, sort and the Downloaded / Not downloaded / length filters work in both layouts. **Grab year** downloads every missing video in the selected year. A playlist page has no years: **Grab all** downloads every missing video in it.

A channel without a banner uses a blurred version of its most-viewed video as the page backdrop. The first six playlists are listed under the videos, with **Show all** for the rest.

### Your library on the channel page

For an admin, a channel you've downloaded from is a library you manage, the same as a show:

- **The line under the title** says how many videos are on disk, their total size, the quality mix when it's known, and what the channel's retention keeps. **Quality, retention and download settings** opens the channel's settings
- **Needs attention** lists what's wrong: files gone from disk (**Get them again** downloads them fresh), wished videos that keep failing or were removed from YouTube, videos retention removes next (**Clean now** removes them without waiting for the nightly clean), and new uploads switched off
- **Your files** shows each downloaded video with its thumbnail, upload date, file name and size, newest first. **Find a video** searches them. Pick some, or use **Delete all**: **Delete** moves the files to the recycle bin and SoulSync remembers the videos so it never downloads them again; **Delete and get again** lets them download again. Every delete offers **Undo** for a little while
- **Where it lives** shows the channel's folder, with **Copy path**

## Per-channel settings

Each followed channel (or playlist) has its own settings, under **More → Channel settings** on the channel's page (or the cog on the watchlist):

- **Download new uploads** (channels): on by default. Off keeps the channel followed but downloads nothing on its own; pick videos from the channel page. Turning it off also takes back what the follow and the scan wished that hasn't downloaded yet.
- **Custom name** — a display-name override
- **Quality** — a per-channel quality override (blank uses the global default)
- **Title include / exclude** filters and a **minimum minutes** length (channels only)
- **Retention** — blank or "all" means keep everything
- **Retry policy** and **archive recheck days** — how failed pulls are retried and how often archived videos are rechecked

> [!NOTE]
> Starting a download from a channel requires the profile's **download permission**; following and browsing are open to any video-enabled profile.
`
        },
        {
            id: 'vyt-import',
            title: 'Import Subscriptions',
            lede: 'Bulk-import your existing YouTube subscriptions with a preview first.',
            body: `
Already subscribed to dozens of channels on YouTube? Don't re-follow them one by one.

::: steps
1. Open the YouTube section and choose **Import Subscriptions**.
2. Paste (or upload) your **ytdl-sub / Kometa subscription file** — SoulSync shows a **preview** of every channel it found.
3. Hit **Import** — everything in the file is followed at once (there's nothing to pick and choose; already-followed channels are skipped untouched).
4. Watch live progress as the background job adds each channel and wishes its recent videos.
:::

You can adjust per-channel settings after import from each channel's page.
`
        },
        {
            id: 'vyt-downloaded',
            title: 'Downloaded State',
            lede: 'Honest ownership tracking: what you have versus what is still available.',
            body: `
Ownership is tracked by your **actual download history**, so a channel's video list honestly shows what you already have versus what's still available — no guessing, no phantom entries.

To avoid mismatches between YouTube's ever-shifting metadata and your files, the extractor's title at download time is treated as authoritative for matching.
`
        },
    ]
});

registerDocsSection({
    id: 'video-tools',
    needs: 'admin',
    title: 'Video: Tools',
    icon: '🎬',
    pages: [
        {
            id: 'vtool-overlays',
            title: 'Overlay Studio',
            lede: 'A visual, Kometa-style overlay template editor with live preview.',
            body: `
**Overlay Studio** is a visual editor for poster overlays, Kometa-style. Design **badge templates** — resolution, HDR flavor, ratings, audio codec, awards, custom text, logo packs — on a live preview canvas, assign templates to filtered sets of titles, and **apply** them. SoulSync renders the overlays with Pillow and writes them straight back to your Plex/Jellyfin posters.

![Overlay Studio: badge templates with per-type settings for movies, shows, seasons and episodes](vtool-overlays.jpg)

**Status** reads one word whatever the provider calls it: **Airing** (a season is mid-run: an episode came out in the last 14 days and the next one is due within 14), **Returning** (renewed or continuing, between seasons), **Upcoming** (planned, in production or nothing out yet), **Ended**, **Canceled**, and **Released** for movies. TMDB's "Returning Series" and TVDB's "continuing" both read as Returning, so a layer shown only when Status is Returning appears on every such show. Airing is worked out from the episodes' air dates each time overlays are applied, so with Auto-Update Overlays on a banner moves from Airing to Returning on its own when a season ends. It needs the next episode on record in the show's episode list (the one the calendar uses); until it is, the show reads as Returning. A template with no rule on Airing treats an airing show as Returning, so templates made before Airing existed keep their banners. A status logo can be named for either word (returning.png or returning_series.png). The stored status is never changed.

**Rendered** (over the canvas) shows the poster as it gets written: a layer whose rule doesn't match the sample or the real title you picked, and a badge with nothing to show (no Rotten Tomatoes score, say), are hidden instead of faded. They stay in the Layers panel and nothing about the template changes. **On real titles** draws your template on a few library posters with each title's own data, the way it's applied; switch it to **Sample values** to fill what a title doesn't have and see the whole design. Gallery cards use sample values.

When you want the originals back, the **cleanup** tool removes overlays again. Applying, removing or resetting an overlay also updates the poster on SoulSync's own pages, no scan needed.

> [!WARNING]
> The Overlay Studio is a management surface — **admin-only** for both reads and writes.
`
        },
        {
            id: 'vtool-collections',
            title: 'Collection Manager',
            lede: 'Smart collections synced to Plex Collections or Jellyfin BoxSets, with generated posters.',
            body: `
Build **collections** two ways:

![Collection Studio, with smart collections synced to your server](vtool-collections.jpg)

- **Smart filters** — "all 4K sci-fi from the 80s", "every Oscar Best Picture winner you own" — membership updates itself.
- **Hand-picked** — curate the exact titles yourself.

Then **sync** them to your server as Plex **Collections** or Jellyfin **BoxSets**, complete with auto-generated posters.

## Gap filling

The manager shows you what's *missing* from a collection — and lets you **wishlist the gaps in one click**. You can also import/export collection definitions and **adopt** collections that already exist on the server.

## Collections already on your server

**Collections** lists everything SoulSync manages, as posters (the slider sets their size) or as a list. With more than a handful they start out in groups: **Type** sorts them into seasonal, charts, franchises, studios, networks, directors and so on, **Library** by the library they're in, and **Server headings** the way your server shows them. The names under the toolbar jump to a group, and a click on a group's title folds it away. Sort, grouping, view and folded groups are remembered.

Tick a poster to select it, **Shift**-click another to take everything between. Then **Move to a group**: pick one or type a new name, and your own groups come first on the page. **Sort automatically** puts them back. You can also turn the daily sync on or pause it for all of them, or delete them from SoulSync.

If your server's list is split up by empty collections, the way Kometa's separators do, those are read as headings and each collection is shown under the one it follows. **Choose headings** corrects what was read, or makes any other collection a heading. **As on the server** in the sort menu keeps the server's own order.

**On server** lists every collection your server has, SoulSync's, Kometa's or yours. Narrow it by library, smart or regular, who manages it, how many items it holds and title; filters add up, and clicking a badge on a row filters by it. Sort by title, item count, type or who manages it.

Click a row to select it, **Shift**-click another to take everything between, and use the arrow keys, Space and Ctrl+A if you'd rather not use the mouse. Select all takes only what the filters show, and anything selected that a filter now hides is counted at the bottom. **Adopt** hands collections to SoulSync as they are: a fixed list of what they hold that day. **Keep up to date** (Plex) finds what they could follow instead, see below. **Delete** names what goes first, and never touches the movies and shows inside.

Adopting and deleting run in the background. The bar at the bottom shows how many are done and which one it's on, and you can leave the page: it keeps going, shows in **Activity**, and the bar is there again when you come back. When it's done you get a list of anything it left alone or couldn't read, with the reason.

### Keep collections up to date

On Plex, a collection somebody else made can get something to follow, and stay the same collection: its poster, name, description, order and place, and everything in it. New titles then get in by themselves every night.

1. Tick collections under **On server** and press **Keep up to date**. SoulSync looks at what each one holds. If that's one franchise, genre, studio, network, director or decade, that's what it will follow.
2. Look at the plan: what each one would follow and which titles that adds, by name. **Good to go** is ticked. **Look at these first** has the ones where something would really change, and says what.
3. Choose. **Keep it all, and add what's missing** never takes anything out. **Follow the list exactly** also takes out what isn't on the list. Without **Update them every night** they only change when you press Sync.

Smart collections and empty ones (headings) are left alone. What a collection was is written down before anything changes: **Undo** right after, or **Moved before** later, puts back what it held and followed. Missing titles are never put on your wishlist by this.

## Reviewing a Kometa setup

**More, Review Kometa configuration** goes from Kometa's files to SoulSync in five steps. The bar at the top shows where you are and what each step still has open. Every step says whether it only reads or can change Plex, and you can go back and forth without losing anything.

1. **Files** starts from \`config.yml\` alone. It lists every file the configuration reads and asks only for the ones it needs: upload them together, one at a time, or point it at a folder. Files Kometa ships are recognised, web addresses are fetched only when you press Fetch, and artwork is never needed. If the Kometa folder is on the server, type its path; keys and tokens stay there.
2. **What's in it** shows which collections SoulSync can follow whole, which would lose settings, which only Kometa can run (open one to see why), and which to check because a template decides what they're made of. **Plex's own** are smart collections and headings: they go on without Kometa. Templates are filled in the way Kometa does it, and the packs Kometa ships are opened up: universes, charts, franchises, streaming, seasonal and *based on* show their collections with your own settings applied (left out, renamed, region, limits).
3. **Match with Plex** puts each one beside the Plex collection with the same title: in Plex, possible, not in Plex, more than one, title not known and no section. **Possible** means the title is there but a template or variable is behind it: say yes to all of them at once, or open a row and confirm it, or choose the Plex collection yourself. Titles only a Kometa run can put together are never counted as missing.

Up to here it's a review: your answers stay in it and in the downloaded report, and nothing in Plex, Kometa or SoulSync changes.

### Moving from Kometa to SoulSync

The last two steps hand the collections that are in Plex already over to SoulSync, one by one or all at once. They stay the same collections: nothing is made twice and nothing is deleted. It works like **Keep collections up to date** above, with the plan first, and a way back. Each one follows the list or rules from your Kometa files, and where those say nothing SoulSync has, SoulSync looks at what's in the collection.

**Choose and move**, step 4: press **Check** to see what would change, which changes nothing. Then choose and press **Move**.

**What's left**, step 5, shows how many have moved, which still need Kometa, and what to take out of Kometa's files: which definitions to delete from your own, and the lines to paste for Kometa's packs. Until that's done both of them change the same collections. **Moved before** puts any of them back to what it was.

If your configuration has Kometa delete collections it has no definition for (\`delete_collections\`), it warns you to turn that off first.

Not yet: label filters (streaming, seasonal, *based on*), a season's start and end, collections of episodes, and Kometa's overlays, playlists and metadata files. Those go on with Kometa.

A list collection (franchise, universe, chart, keyword or imported list) can also **wishlist its missing titles on every sync** — the *Wishlist members I don't own* box in the editor, or *Wishlist the movies I'm missing* when creating from a preset pack. It's always off unless you tick it, and the picker tells you how many titles that means before you create anything. Imported collections always land with it off.

## Artwork

Each collection's card shows art from one of four **sources**, picked in the editor under *Presentation*, *Artwork source*:

- **Follow server**: the poster your server shows for the collection, a custom or Kometa poster included. When you change it on the server, the card follows on the next sync. On Plex, a collection with no poster chosen shows Plex's own member composite.
- **Automatic**: a poster chosen on the server when there is one, else the SoulSync collage.
- **Generated**: the SoulSync collage (or the real franchise, studio or director art, the *Auto artwork* button). Rendering one in the editor switches the source to Generated.
- **Custom**: a poster URL you set by hand (*Custom poster URL*). Typing one switches the source to Custom, and syncs and refreshes keep it. It's kept in its own slot, apart from the collage, so switching between Custom and Generated loses neither.

**Default** is Follow server for collections you **adopted** from the server, Generated for collections SoulSync made, and Custom when a poster URL was set by hand. The default for adopted collections can be changed in *More*, *Artwork from server*. The editor shows which source is active and what the card is showing.

The source only decides what SoulSync shows. Choosing one **never uploads anything to the server**: an adopted collection's poster on Plex or Jellyfin is never touched. Only collections SoulSync made push their Generated or Custom poster to the server on sync, as before, and Generated only ever pushes the collage, never a hand-set URL.

An adopted collection keeps the server's own presentation too. Adopting reads its sort order and summary from the server, and a sync only sends the sort, summary, pin or mode you changed in SoulSync afterwards. An adopted collection you don't edit is never written to.

The nightly sync's poster pass shares the lock with *Artwork from server*: while a manual refresh runs, the sync skips its pass, and its progress shows the same way.

**Artwork from server** (*More*, *Artwork from server*) reads the current poster of every collection linked to your server, in one go: all collections or the ones you selected, movies, shows or both, and optionally only the ones with missing artwork or a generated collage. *Preview* shows what would update, what's unchanged and what's skipped and why, without downloading anything. *Refresh artwork* then runs in the background with live progress, and lists every collection that was updated, skipped or failed, with the reason and a *Retry failed* button. Posters set by hand are left alone unless you tick *Also replace posters set by hand*. If the server can't be reached or a download fails, the last good poster is kept. Nothing is written to the server, and members and rules are never touched. A collection's editor has a *From server* button for just that one.

Changes are spotted cheaply: one listing of the server gives each collection's poster key (Plex's thumb path with its timestamp, Jellyfin's image tag), and only a poster whose key moved is downloaded. A second run with unchanged posters downloads and changes nothing. The images are cached beside the video database in *video_poster_assets/collections*.

The bulk *Refresh artwork* (re-render the SoulSync collages) only renders collections whose source is Generated, or Follow server and Automatic ones whose server has no poster.

## Home and the Guide

Every collection has two switches in the editor, under *In the SoulSync player*:

- **Show on Home**: the collection gets its own row on the player's home page (web, phone and TV), titled with its name, posters in its sort order, *See all* opens the collection. The rows sit together right after the *Collections* row, pinned ones first. A row only shows when the profile can see at least 3 of its titles, so the kids cap still holds. When two home rows would share a name (a movie and a TV *Trending This Week*), the row title says which: *Trending movies this week* and *Trending shows this week*.
- **Show in Guide**: the collection becomes a live TV channel in the Guide, on the web and in the app alike. Switch one off and its channel just goes, even if someone added it to their lineup.

Each switch is **Default**, **On** or **Off**. Default follows the kind of collection: pinned ones and seasonal ones (while in season) get both, the two *Trending* charts get a home row, franchises and studios get a channel, and people, networks, themes, the other charts and lists get neither. The editor shows what the default is right now, e.g. *Default (on)*.

Admins can also flip both from the player's *All collections* page: each card's menu has *Show on Home*, *Show in the Guide* and, once you've chosen, *back to default*. Each profile can still hide or move a collection's row in *Customize home*.

The chart presets are named by kind now (*Trending Movies This Week*, *Top Rated Shows*). Charts made from the old presets that still have the old name and the preset's own settings were renamed once; anything you renamed or changed was left alone.

Each collection hands a title to the wishlist **once**. Remove it from the wishlist (or delete the movie) and the nightly sync won't add it back; the collection's *wishlist all* button is the way to re-add on purpose. To stop a collection acquiring entirely, untick its wishlist box, untick *Include in daily sync*, or delete it.

> [!WARNING]
> The Collection Manager is **admin-only** for both reads and writes.
`
        },
        {
            id: 'vtool-repair',
            title: 'Library Maintenance',
            lede: 'Repair jobs that find library problems and fix them — individually or in bulk.',
            body: `
**Library Maintenance** runs eleven repair jobs that scan the video library for problems. Each job produces rich, lazy-loaded **findings** you can fix individually, fix in bulk, resolve, or dismiss — with a full run history and live progress while jobs execute. Run jobs on demand, on their schedule, or from an automation via the **Run Maintenance Job** action (chain it with the *Maintenance Finding Raised* trigger for alerts).

![Video Library Maintenance: run a check and work through the findings buckets](vtool-repair.jpg)

The video **Tools** page is the same page as music's: **Findings**, **Jobs** and **History** for library maintenance (admins only), and **Tools** (Library Scan, Server Scan, the Overlay and Collection Studios and Mass Rename). Findings work the same way on both sides, see [Repair & Maintenance](#dash-repair).

On the video side, **Fix all safe** only runs fixes that change SoulSync's own data. Anything that renames or recycles a file (Naming, Watched Cleanup) or starts a download (Missing Episodes, Collections, Quality Upgrades, Broken Files, Missing Subtitles), and Wrong Matches (which title a file is, your call), is left for you to fix by type, and a file-changing fix asks before it runs. Duplicate Copies stays review-only.

| Job | What it scans | What approving a finding does |
|-----|---------------|------------------------------|
| **Missing Episodes** | Every library show, one finding per show listing its aired, monitored, un-owned episodes (specials opt-in; ended shows included for back-catalog gaps). The finding is keyed to the missing set, so a changed set raises a fresh finding and retires the stale one. | Sends the episodes to the video wishlist (poster + per-episode stills/overviews from a cached TMDB fetch); the wishlist drain downloads them. |
| **Complete the Collection** | Owned movies grouped by TMDB collection; one finding per franchise with the gap ("The Matrix Collection — you have 2 of 4"). Unreleased members don't count as missing. | Missing films go to the movie wishlist (poster + year); the wishlist drain downloads them. |
| **Quality Upgrade** | Each owned movie/episode's **best** file judged against your quality profile with the same seam the Download modal uses. Stays quiet when you chase-the-best (no cutoff configured). | A real upgrade grab — the drain's own search/pick/enqueue seams run for that one title (the drain itself refuses owned titles, so upgrades can't ride it). |
| **Broken Files** | A cheap corruption heuristic, no ffmpeg: probed runtime vs the movie's known runtime (a 138-minute film whose file runs 61 minutes is truncated); anything under 5 MB is a stub. Warning severity — these *look* owned but won't play through. | A replacement grab through the same seams as Quality Upgrades; the import pipeline swaps the file in. |
| **Metadata Gaps** | Owned movies that are unmatched (TMDB never identified them) or missing overview / genres / poster / backdrop. Fields you deliberately blanked and **locked** are respected. One finding per movie listing exactly what's missing. | Re-queues the TMDB match when unmatched, then runs the detail page's art/credits refresh — gap-fill only, never clobbers. |
| **Duplicate Copies** | Three signals: the same \`tmdb_id\` owned as two library rows, one movie carrying 2+ version files, and one episode carrying 2+ files. Every finding names the **drive** each copy sits on. | Varies by finding — review the drives and keep the copy you want. |
| **Wishlist Audit** | Wishlist rows the pipeline will never act on: the target is already owned **and done** (owned copy meets the cutoff, or its quality is unreadable so the upgrader can't judge it). Owned-but-below-cutoff rows are deliberately left alone so upgrade-until can chase them. | Removes the row. The owned copy is untouched. |
| **YouTube Ghost Files** | The download-ledger rows whose file is gone from disk (deleted on the server side). Without this, badges lie and retention counts overcount. Two fix modes: **prune** (stamp \`pruned_at\` — remembered, never re-downloaded) or **forget** (delete the row — becomes eligible again). Files are never touched; DB-only. Safety: unreachable YouTube root (down SMB mount) hard-errors instead of flagging everything; mass-missing (over half of 5+ checked files gone at once) asks rather than assuming. | Prune or forget the ghost row. |
| **Watched Cleanup** | Movies watched at least once whose last watch is older than your \`watched_days\` (optionally also never-watched movies sitting \`unwatched_days\`, off by default). Watch-state changes ride the incremental scan, so candidates appear without a deep scan. Movies with no watch date are skipped, not guessed. With profiles linked to their own Plex accounts, a movie waits until every viewer who watched anything in the last \`active_days\` (default 90; the owner counts too) has seen it, the age runs from the last of those watches, anyone part-way through holds it back, and the finding names who watched and who wasn't counted. | Moves the file to the **recycle bin** (never a hard delete) and marks the row file-less. |
| **Naming Conformance** | Renders the **current** organization template for every owned movie/episode file and flags paths that differ — the Sonarr/Radarr "preview rename" gap, since templates only ever applied to new imports. The findings list *is* the preview (current → new); bulk select = mass rename. Safety: unlocatable files are skipped, occupied destinations are per-finding errors (never overwritten), and DB paths aren't rewritten here — the next scan reconciles them after the server notices. | Renames the file (plus same-stem sidecars and subtitles) into place. |
| **Missing Subtitles** | Every library movie and episode, checked for your subtitle languages (per-title overrides and the forced toggle included) the same way new imports are: any sidecar next to the video counts whatever it's named, and so do embedded tracks. Weekly by default. With **Dry Run** off (the default) it queues what's missing straight away and the run's *Fixed* count is how many it queued; with Dry Run on it raises one finding per movie or show instead. Needs Download subtitles on. | Queues the still-missing subtitles (re-checked at approve time); the subtitle worker fetches them within the daily quota. |
| **Shelf Life** | Every movie and show, scored 0 to 100 for how much it has earned its space (see [Shelf Life](#vtool-repair) below). Off by default. | Deletes the whole title the way Delete Title does, to the recycle bin, only with the title typed; checked again first. |

### Shelf Life

**Shelf Life** scores every movie and show from 0 to 100 for how much it has earned its space on disk. Higher means keep. A title under the **Threshold** is flagged for you to look at. Nothing is deleted until you say so. The job is **off until you turn it on**, and its scores show as a badge in the Library manager and on each title's page (admins only).

The score mixes five signals, each also 0 to 100. A signal with no data counts as 50, so missing data never drags a title down.

| Signal | What it reads |
|---|---|
| **Watching** | How many people watched it, how recently and how often: everyone on your Plex and Jellyfin servers, from the play log, not only SoulSync's profiles. A title nobody has watched starts at 50 and halves for every year it sits. |
| **Hard to replace** | How few streaming services carry it in your region, and how many grabs failed before it landed. |
| **Cultural value** | Critic and audience ratings, weighed by how many votes stand behind them, awards, a lift for a well rated old title, and a lift for a devoted following on Trakt lists. |
| **Size for its runtime** | Gigabytes per hour against your library's median. |
| **Requests** | Asked for and watched by whoever asked keeps it; asked for and never watched counts against it once the grace runs out. |

**Presets** decide how many of the 100 points each signal carries: **Balanced** (Watching 40, Hard to replace 20, Cultural value 20, Size 10, Requests 10), **Space First** (oversized copies sink faster) and **Collector** (rare and well regarded titles hold on even when nobody watches them).

**Never flagged, whatever the score**: anything playing or paused on any server, anything someone left part-way within Active Days, a show with an episode watched within Active Days, anything with the padlock, anything marked **Keep**, a request its requester hasn't watched yet, a followed show still airing (a show whose status isn't known yet counts as airing), and anything newer than New Arrival Days.

**A title is all its copies.** Two rows for one film on the same server (a Movies and a Movies 4K library, say) are one title: a watch or a padlock on either copy holds both, and the size shown is every copy, because deleting the title takes them all.

**Keep** a title from its page and it is never flagged while kept, even after a rescan or a re-add.

**Free up space** opens on the open findings, lowest score first. Type how many GB you want back and it picks the fewest titles that reach it; it never reaches over the line to make the number, it says how short it falls. One typed phrase (\`delete 14 titles\`) confirms the batch. Each title goes the way Delete Title does it: acquisition stopped, the folder to the **recycle bin**, and the title hidden from Discover. **Fix all** never deletes anything.

**Checked again right before a delete.** Findings come from a daily scan, so when you plan or delete, every title is gathered and scored again with the settings as they are now. Anything watched, kept, locked or requested since, or no longer under today's line, is left out and the cleanup says why. While the job is switched off, its findings stay in the list but nothing can be deleted from them.

> [!NOTE]
> The first start after upgrading re-queues every already-enriched title once for the Trakt and streaming data Shelf Life reads. The enrichment page shows those titles as pending for a few hours on a big library. That is expected; nothing broke.

### Leaving Soon

**Leaving Soon** (Tools > Management, admins) is the loop Maintainerr runs: rules put titles nobody watches on a dated list, everyone gets a grace period to watch them, then each leaves the way its rule says. It's **off until you switch it on**, and a new rule starts off.

- **Rules.** A rule is for movies or for shows and matches every condition or any. The conditions are the smart collection ones (genre, year, ratings, studio or network, content rating, date added, released, watched, resolution, ...) plus **Last watched** (never, in the last N days, not in the last N days; the server's watch and every profile's own), **Date added more than N days ago**, **Size (GB)**, **Library** (any library its files sit in) and **Requested**.
- **Never picked:** a locked title (the padlock), one marked **Keep**, one someone is part-way through, one requested and not watched yet by whoever asked (someone else watching it doesn't count), and one with an approved request that hasn't been marked arrived yet.
- **The date.** A picked title gets a date, its rule's **grace period** (1 to 365 days) from now. It's on its page ("Leaving Jan 3"), in a **Leaving Soon (SoulSync)** collection SoulSync keeps on Plex or Jellyfin (taken off the server again when you switch Leaving Soon off), and someone who has been watching a show on the list lately gets the leaving-soon notification with the date (starting a movie already keeps it). The date is kept as a real date, so a restart never moves it. A longer grace period on the rule moves its dates out; a shorter one moves them in, but never closer than 3 days away. Changing a rule from unfollowing or unwishing to deleting gives its titles a fresh full grace period from that day, and the notification goes out again with the new date.
- **Kept.** Until the date a title comes off the list when anyone watches, starts or requests it, it's locked or marked Keep, it no longer matches its rule, or its rule is switched off or deleted. **Keep** on the list keeps it for good: no rule takes it again.
- **At the date** it's checked once more, and SoulSync asks Plex or Jellyfin what's playing: a title someone is watching right then stays, and when the server can't be asked everything waits for the next run. Then its rule's action happens: **Delete to the recycle bin** (never a permanent delete: with the recycle bin off, or a folder with nowhere to be recycled to, nothing is touched and the list says why), **Stop following it**, or **Take it off the wishlist** (its downloads cancelled too; a show stays followed, that's Stop following). **Stop following** a show unfollows it for every profile and stops hunting its episodes; Undo puts both back. A request is never declined because a title left on a schedule. A torrent your client already had before SoulSync grabbed it never loses its files when SoulSync removes it, whether that's a slow download, Delete Title or the Downloads page. A rule limited to one library (a **Library** condition) takes only that library's version: a movie in 1080p and 4K loses just the one the rule is about, and the wishlist entry hunting that version goes too, so it isn't grabbed straight back. In a match-any rule the libraries it names count the same way. Otherwise the whole title goes, the way Delete Title does it. Who's watching is asked again right before each title.
- **Undo.** A title that went to the recycle bin is put back where it was, and an unfollowed one is followed again; either way it's marked Keep. A version that left on its own is back in the library at once, with its wishlist entry. A whole title comes back with the next scan, and its follows and wishlist entries are put back once that scan has read it in, so nothing downloads it again in between. A removal that stopped part way can be undone too. Undo works while the recycle bin still holds the files (**recycle keep days** in Settings, 7 unless you changed it). A wishlist that was cleared by the Take it off the wishlist action can't be put back.
- **Preview** is a dry run: every title a rule (or every rule that's on) would put on the list now and its date, with nothing changed. **Run now** does one pass; otherwise it runs every 6 hours.

> [!TIP]
> Run maintenance after big imports or server migrations. It's the fastest way to reconcile the database with what's actually on disk.
`
        },
        {
            id: 'vtool-enrichment',
            title: 'Enrichment',
            lede: 'Background workers that fill in metadata from TMDB, TVDB, OMDb, fanart.tv, and more.',
            body: `
Background **enrichment workers** fill in metadata from TMDB, TVDB, OMDb, fanart.tv, OpenSubtitles, Return-YouTube-Dislike, SponsorBlock, and more.

![Metadata enrichment in Operations advanced mode: media info and metadata gap jobs](vtool-enrichment.jpg)

From the Enrichment view you can:

- Watch **per-service coverage** and status
- **Pause / resume** a service
- **Re-prioritize** which services run first
- **Test credentials** for a service
- Inspect **unmatched items** and **manually re-match** a stubborn title
`
        },
        {
            id: 'vtool-activity',
            title: 'Server Activity',
            lede: 'What is playing on Plex, Jellyfin, the player and in games, how it plays and why, with your own play history and stats.',
            body: `
The **activity button** at the bottom right opens Server Activity from any page. It is one drawer with three tabs. Only admins see it: the button, the drawer and its endpoints are hidden from other profiles.

**Now playing** shows the server at a glance (streams, bandwidth against your upload, transcoders and CPU, and a 10 minute bandwidth line), then one card per stream. A card says who is playing what, on which device and from where, and how it plays: **Direct Play**, **Direct Stream** or **Transcode**. Open a card to see the file next to what is being sent, the reason it is converted in plain words (marked when SoulSync worked it out because Plex gives none), and the transcoder, connection, player and session. Music shows the audio quality, and audiobooks show the chapter and the whole book. From an open card you can **stop the stream with a message** on Plex (needs Plex Pass) and Jellyfin, **send a message** on Jellyfin, and open the title in SoulSync.

**Game streams** show here too: the game and its system (GTA San Andreas · PS2), its box art, who is playing and on which device, how long, and whether it is playing, paused or **waiting for viewer** (the game is up and its player hasn't connected yet). Where a video says how it plays, a game shows the game host's own numbers: the frame rate it emulates at against the game's own, the frame rate it sends, the encoder and the GPU. **Stop game** runs the game's own Exit: SoulSync saves the game first (Instant Resume and the memory card), then ends it, and the web player says **Session ended.** A game can't show a message, so the stop sheet has none. Game streams don't go in History or Stats.

**History** and **Stats** widen the drawer. History is SoulSync's own play log: how long, how well and from where, with back to back episodes and album tracks folded into one row that opens to a timeline. Filter by kind, person, playback, server, dates or search. Plex's own history fills in the time before SoulSync started recording. **Stats** sums up 7 days, 30 days, 90 days or a year: hours per day, how plays played and why they were converted, when people play, players, places, people and the most played films, shows, artists and books. With the anime folder set, anime has its own hours (and can be what most of the time went to) and a shelf of its own, and TV and Shows leave it out.

> [!TIP]
> **Settings > Connections > Server Activity** has your upload speed (for the bandwidth bar), the location lookup for remote viewers (asks plex.tv, like Tautulli), how long to keep the play log (forever by default) with a button to clear it, and the ready-made stop messages.
`
        },
        {
            id: 'vtool-backups',
            title: 'Backups',
            lede: 'On-demand or scheduled backups of the video database — restore or download when needed.',
            body: `
Backups of the video database are in **Settings > System > Backups**, with every other database's. Take one there, download one, or restore one; the nightly automation keeps a rolling set.

> [!DANGER]
> A restore **replaces the entire database** — and it's **staged, not instant**: the swap happens on the next restart, with the current database set aside (kept, not deleted). Backup endpoints are admin-only, and you should verify a backup's integrity before restoring over a live system.
`
        },
    ]
});

registerDocsSection({
    id: 'video-import',
    needs: 'admin',
    title: 'Video: Import',
    icon: '🎬',
    pages: [
        {
            id: 'vimp-folder',
            title: 'Import Folder',
            lede: 'Drop movies and episodes in one folder and SoulSync files them into your libraries.',
            body: `
The video side's answer to the music **Import** page. Set an **Import folder** under **Settings → Library → Video folders**, then drop movie or episode files (or whole folders) in it. Open **Import** in the sidebar to see what SoulSync found.

For each file or folder it reads the names with the same release parser the downloads use, then finds the title on TMDB:

- a loose file with \`S02E03\` in its name is that **episode**,
- a folder whose files carry episode numbers is a **show** (every season in it),
- anything else is a **movie** (the largest video in a folder, never the sample).

Each entry shows the title it matched and how sure it is: **Sure match** (the title and year agree), **Check the match**, or **No match**. Press **Import** to bring it in as shown, or **Change…** to pick the right title (and the season and episode for a loose file).

Imports go through the same importer a finished download uses: your naming template, the Movies / TV / anime / 4K library the title belongs in, upgrade and replace rules, subtitles beside the file, NFO and artwork, the wishlist and the download history. A file the importer refuses (a sample, not an upgrade) moves to **Needs a hand** below, where you can place it by hand.

> [!TIP]
> Tick **Import sure matches automatically** and a sure match is imported on its own once it has finished copying in, like the music side's auto-import. Anything SoulSync isn't sure about waits for you.

> Tick **Pick up torrents added to the client by hand** and a torrent you add yourself to SoulSync's video category in the download client (or a library's own category) shows on Downloads and is imported like one SoulSync grabbed, into that library. Only a sure match is taken; anything else is listed under the switch for you to import by hand. Torrents in other categories are never looked at, and a picked-up torrent's files are never deleted, so it keeps seeding.

> [!NOTE]
> Keep the import folder apart from your download folder. Imported files leave the folder; what's left (an nfo, a sample) stays for you to clear.
`
        },
        {
            id: 'vimp-failed',
            title: 'Needs a Hand',
            lede: 'When a download can\'t be placed automatically, put it where it belongs by hand.',
            body: `
When a completed download (or an import folder file) can't be placed into the library automatically (a sample, a wrong episode, not an upgrade), it lands under **Needs a hand** on the Import page. From there you can:

- **Place** it manually into the correct title, or
- **Place a whole pack**: a season or complete-series pack opens on **Whole pack**. Pick the show (and a season, or leave it blank for every season) and every file is matched to its episode by its file name, or
- **Dismiss** it if it doesn't belong in your library.

**A pack whose files carry only a number** (\`Hellsing Ultimate 10\`, \`[Group] Kids On The Slope - 1080p - 06\`, \`07 - Title\`) is read by the show's episode list, and a show that isn't in your library yet gets its list from TMDB. When the show has one season the number is the episode. An anime is counted through all its seasons. For any other show with several seasons the number doesn't say which one, so SoulSync doesn't guess: place it again and fill in the season. When two files have the same number (\`Show 01\` and \`Show Movie 1\`), the one named like the rest of the pack is the episode, and the other stays in the download.

**A pack that holds more than episodes.** Some packs carry the whole show: every season, the specials, the movies and a bonus folder (*South Park - S01 à S28 + Films + Bonus*). Each file goes where it belongs:

- **Episodes** go to the show, season by season. When the release's name covers several seasons (S01 à S28, Saisons 1 à 5, COMPLETE, INTEGRALE) and you grabbed it from one season's search, the other seasons go in when you follow them: monitored in your library, or with an episode on your wishlist. The rest stay in the download, and the row lists them as not monitored. A season you pick yourself under **Whole pack** in Needs a hand stays that season. Anime and daily shows are numbered by the show's episode list (\`One Piece - 1071\`, a date), never mistaken for movies. Absolute numbers are read only for an anime show, or a pack with no SxxEyy names at all, and never in a Films folder: a movie called \`Show 2\` is not episode 2, and a file that names its SxxEyy always keeps that slot. A dated file whose date isn't in the show's list, and a special or OVA (\`Christmas Special 2\`), are never read by their numbers: they stay in the download, counted on the row.
- **Specials** (S00E03, or a numbered file in a Bonus folder) go to season 0 when you follow season 0, or when you place the pack by hand.
- **Movies**: a file with no episode number but a title and a year in its name (\`Films/South Park Bigger Longer and Uncut (1999).mkv\`) is looked up on TMDB. Only a confident match counts: one result with that name and a year within one. It is then imported as that movie, with your movie naming, into your movie library, and gets its own row on the Downloads page. A movie with no year in its name, no confident match, or TMDB not set up waits in **Needs a hand** as its own movie row (once, however often the pack is placed), the file left where it is. A file named like the show itself, a name ending in an episode number (\`Show - 12\`), or a run of more than three year-named files outside a Films folder is never taken for a movie, and one pack looks up at most six movies.
- **Extras** (Bonus, Extras, Featurettes, Behind The Scenes, Deleted Scenes, Trailers) go into the show's folder, in the extras folders Plex and Jellyfin read: \`Featurettes\`, \`Behind The Scenes\`, \`Deleted Scenes\`, \`Trailers\`, and \`Other\` for bonus and extras. A torrent's extras are hardlinked like its episodes. Two extras with one name (a Making of in two seasons) both go in, the second as \`Making of (2)\`. When no episode of the show went in, there's no show folder to put them in: they stay in the download and the row says so. Samples are still skipped, inside an Extras folder too.

Open the pack's row on the Downloads page to see what went where: **In the library** (episodes, specials, movies, extras), **Movies**, **Extras**, **Needs a hand** and **Not placed**, each with the file and why.

A download you added to the client yourself can be matched from **Downloads → Clients → Match & import**. Pick **Whole show** for a complete-series pack (INTEGRALE, COMPLETE, S01-S05): no season or episode to choose, each file is matched by its name.

> [!NOTE]
> Placing files changes the library on disk, so the Import page is **admin-only**.
`
        },
    ]
});

registerDocsSection({
    id: 'video-settings',
    needs: 'admin',
    title: 'Video: Settings',
    icon: '🎬',
    pages: [
        {
            id: 'vset-server',
            title: 'Server & Libraries',
            lede: 'Connect Plex/Jellyfin, test it, and choose which libraries the video side manages.',
            body: `
Configure your **Plex / Jellyfin connection**, test it, and pick which **libraries** the video side manages. For Jellyfin you can select which user's watch state to read.

![Video library settings: folders, organization, post-processing and import](vset-server.jpg)

Server and library configuration lives on the admin-only Settings page — the connection details are sensitive, so reads are gated too.
`
        },
        {
            id: 'vset-services',
            title: 'Enrichment Services & Keys',
            lede: 'API keys for TMDB, TVDB, OMDb, fanart.tv — plus indexer and download-client credentials.',
            body: `
Enter API keys for **TMDB, TVDB, OMDb, fanart.tv, OpenSubtitles, SubDL, SubSource** and the rest, set **service priority** (which source wins when several have the answer), and manage **indexer / download-client credentials** (Usenet, torrents, Soulseek).

![Video enrichment services in Settings, under the TMDB/TVDB keys banner](vset-services.jpg)

> [!WARNING]
> These endpoints return raw tokens, so they're **admin-gated for both reads and writes**.
`
        },
        {
            id: 'vset-titles',
            title: 'Titles Shown As',
            lede: 'Show movies and shows by your server\'s title, the original one, or the name a country knows them by.',
            body: `
**Settings › Library › Naming**, with **Movies and TV** picked, has **Titles shown as**: your server's title (the default), the **original title**, or **the title in** a country (How to Train Your Dragon is "Dragons" in France). It is the same on the music and video sides.

The names come from TMDB and fill in over a few minutes. A film made in that country goes by its original title there, and working titles are never used. A title without a name keeps your server's.

Only what you see changes: the library, the library manager, the detail pages and the player. The library sorts by the name it shows, and searching finds a title by its original name or the picked country's too. File names and searches keep your server's title; to also search under a country's names, pick it under **Downloads › Behaviour**.
`
        },
        {
            id: 'vset-subtitles',
            title: 'Subtitles',
            lede: 'Bazarr built in: fetch only what is missing, upgrade what is weak, and keep forced tracks alongside full ones.',
            body: `
Turn on **Download subtitles** (Settings → Library → Subtitles) and every import gets external \`.srt\` files for your **subtitle languages**, written next to the video as \`<video>.<lang>.srt\`. Per-movie and per-show language overrides live on the detail pages.

![Library, Subtitles on the video side: the languages, the hearing-impaired preference, forced tracks and what counts as already having one](vset-subtitles.jpg)

**Providers.** OpenSubtitles, SubDL and SubSource (free API keys, each with a **Test** button), **Embedded** (extracts a text track already inside the file) and optional **Whisper**: [AI subtitles](#vlib-ai-subtitles) made on your server when none of them has a language. Drag the **provider chain** to set the order. Candidates are scored hash-first: a subtitle timed for your exact file beats one that only shares the release name, and anything under the minimum score is never downloaded.

**Already have it.** Before fetching, SoulSync checks what the video already has, the same way Bazarr does:

- any sidecar named after the video: \`.en.srt\`, \`.eng.srt\`, \`.English.srt\`, \`.pt-BR.srt\`, with \`.hi\` / \`.sdh\` / \`.cc\` for hearing-impaired and \`.forced\` for forced. An unlabeled \`movie.srt\` gets its language detected from the text.
- the file's **embedded tracks**, unless you switch **Count embedded subtitles** off. You can also ignore PGS, VobSub or ASS tracks if your players can't show them.

A hearing-impaired track counts for a plain request. A forced track never does, because it only has the foreign-language lines.

**Forced subtitles.** Switch on **Also grab forced subtitles** to fetch a \`<video>.<lang>.forced.srt\` per language as well: just the lines for scenes in another language, for watching without full subtitles. Most titles have none, so these often stay missing. Whisper never makes forced tracks.

**Retries and upgrades.** Misses retry in the background with backoff (1h, 2h, 4h … up to a week) within a per-provider **daily quota**. Downloaded subtitles are re-checked every 24h: if a clearly better one appears (it beats the current score by the upgrade delta) it replaces the old one, and if the subtitle disappeared from disk it's fetched again. Your own picks from **Search subtitles** (the **CC** button on a detail page) are never auto-replaced. When the file already has the language, as a sidecar or inside the video, **Search subtitles** says so, and those count as having it, so SoulSync does not keep searching. A track inside the video with no language tag counts by its title (Français, English SDH). Picture subtitles (PGS, VobSub) count too, but can't be saved as a separate file.

**Your existing library.** New imports are covered automatically. For everything you already own (including titles added straight to Plex or Jellyfin), turn on the **Missing Subtitles** job on the **Tools** page. It checks the whole library on a schedule (weekly by default) with the rules above and queues what's missing; titles that already have subtitles are just recorded as had. Turn on its **Dry Run** setting to review first: you get one finding per movie or show, and approving one queues it.
`
        },
        {
            id: 'vset-notify',
            title: 'Notifications',
            lede: 'Get pinged when grabs land, imports finish, and upgrades arrive.',
            body: `
Wire up event **notifications** for grabs, imports, and upgrades: Discord, a webhook (it gets the raw event as JSON), Telegram, ntfy, Gotify or Pushbullet. Send a **test** to verify delivery before you rely on it. They live on **Settings › Connections › Notifications**, on either side of the app. Music sends its own from **Automations** with a Notify step.

They go out the same way automation notes do: a note that fails because the other end is down or busy tries again a few times, and one that still fails waits on the video **Automations** page under **Activity**, with the reason and a **Replay** button.

URLs and tokens are encrypted where they're saved and show masked here. Leave a masked field alone to keep it; **Test** uses the saved one.

![Notification settings live on the Notifications pill of Connections](vset-notify.jpg)

> [!WARNING]
> Notification config exposes webhook URLs and bot tokens, so it's **admin-only**.
`
        },
    ]
});

registerDocsSection({
    id: 'video-api',
    needs: 'admin',
    title: 'Video: API Reference',
    icon: '🎬',
    pages: [
        {
            id: 'vapi-auth',
            title: 'Auth Model',
            lede: 'Session-authenticated internal API — your browser session, not API keys.',
            body: `
The video API lives under \`/api/video\` and is **session-authenticated** — it uses your logged-in browser session and active profile, *not* the \`sk_\` API keys the public [REST API](#api-auth) uses. It's the app's own internal API — separate from the key-authenticated public video v1 surface (\`/api/v1/video/*\`, documented under [Video](#api-video)).

![The video side's Connections settings, where the services behind the API are configured](vapi-surfaces.jpg)

A single blueprint-level gate enforces these rules on every request:

| Rule | Effect |
|------|--------|
| **Side access** | A non-admin profile without video access gets \`403\` on *every* \`/api/video/*\` route. |
| **Admin-only surfaces** | Management & credential endpoints (overlays, collections, repair, import, server/library config, Soulseek, enrichment config, notifications, backups) require an admin profile for *both* reads and writes — their GETs can leak tokens or expose server config. |
| **Admin-only writes** | Config the Settings page writes but content views legitimately read (server presence, quality tiers, library metadata edits, monitor, blocklist, poster set, per-title quality/series-type, per-show sync) is gated on writes only. |
| **Download permission** | Actions that trigger a download (grab, retry, YouTube download, wishlist/watchlist add) require the profile's \`can_download\` flag. |

> [!NOTE]
> The tables below are a route reference for the session-authenticated internal \`/api/video\` surface — these act on your logged-in browser session, not an API key, so there's no in-page "try it" runner for them. The key-authenticated video v1 surface (\`/api/v1/video/*\`, documented under [Video](#api-video)) **is** covered by the Try It runner in the API explorer at the bottom of the API Reference pages.
`
        },
        {
            id: 'vapi-content',
            title: 'Library, Detail & Discover',
            lede: 'Read-only content endpoints — open to any video-enabled profile.',
            body: `
Base path: \`/api/video\`. Read-only content endpoints, open to any video-enabled profile.

![The video library poster wall — the collection the content endpoints serve](vlib-browse.jpg)

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/dashboard\` | Dashboard tiles: stats + recent (continue-watching and health are separate endpoints) |
| GET | \`/library\` | Owned movies & shows with filters, sort, pagination |
| GET | \`/library/resolutions\`, \`/library/genres\` | Facet values for the library filters |
| GET | \`/detail/{kind}/{id}\` | Full detail record (seasons/episodes for shows) |
| GET | \`/detail/{kind}/{id}/history\`, \`/extras\` | Per-title grab/import history and extras |
| GET | \`/tmdb/{kind}/{tmdb_id}\`, \`/episode/...\`, \`/person/{id}\` | Live TMDB lookups for detail, seasons, episodes, people |
| GET | \`/search\`, \`/search/studios\`, \`/trending\` | Search movies/shows/people/studios; trending feed |
| GET | \`/studio/{id}\`, \`/studio/{id}/movies\`, \`/studio/presets\` | Studio detail, paged filmography, preset studios |
| GET | \`/discover/hero\`, \`/discover/foryou\`, \`/discover/taste\`, \`/discover/morelike\`, \`/discover/gaps\`, \`/discover/genres\`, \`/discover/list\`, \`/discover/trailer\` | Discover feed surfaces |
| GET/POST | \`/discover/ignore\` | The Not interested list |
| GET/POST | \`/discover/languages\`, \`/discover/providers-pref\` | Global discover preferences (writes are admin only, they apply to everyone) |
| GET | \`/calendar\`, \`/calendar/followed\` | The window with each episode's state; followed shows not in the library |
| POST | \`/calendar/wishlist-missing\` | Wishlist every missing episode in a window |
| GET/POST | \`/calendar/feed-url\` | This profile's iCal link (POST makes a new one) |
| GET | \`/calendar/feed/<token>.ics\` | The iCal feed calendar apps subscribe to |
| GET | \`/poster/{kind}/{id}\`, \`/backdrop/...\`, \`/img\` | Poster/backdrop/art proxy |
`
        },
        {
            id: 'vapi-acquire',
            title: 'Downloads, Wishlist & Watchlist',
            lede: 'Acquisition endpoints. Download triggers need can_download; config writes need admin.',
            body: `
Base path: \`/api/video\`. Download *triggers* require \`can_download\`; config writes and library mutations require admin.

![The video downloads page — the acquisition surface behind the download endpoints](vdl-queue.jpg)

| Method | Path | Purpose | Auth |
|--------|------|---------|------|
| GET | \`/downloads/active\`, \`/downloads/status\`, \`/downloads/history\` | Live queue & history. A member gets the grabs they started; an admin everyone's. Each queue row carries \`can_cancel\` | video |
| POST | \`/downloads/search\`, \`/downloads/evaluate\` | Find & rank releases (a kids profile only for a title under its rating cap) | video |
| POST | \`/downloads/grab\`, \`/downloads/grab-pack\`, \`/downloads/retry\` | Queue a grab / retry | can_download |
| POST | \`/downloads/cancel\` | Cancel a download. A member only one they started (403 otherwise); an automatic grab is the admin's | video |
| POST | \`/downloads/clear\` | Clear queue items (\`{scope: "failed"}\` clears only failed + cancelled; \`{scope: "everything"}\` clears completed + failed + cancelled; import failures always stay for Manual import) | admin |
| POST | \`/downloads/remove\` | Take one failed or cancelled row off the list, no retry | admin |
| DELETE/POST | \`/downloads/history/{id}\`, \`/downloads/history/clear\` | Forget one grab / clear the history | admin |
| GET/POST | \`/downloads/quality\`, \`/downloads/quality/profiles\`, \`/downloads/quality/formats\` | Quality profiles & custom formats | admin (write) |
| PUT | \`/downloads/quality/profiles/{id}/media-type\` | What a profile is Used for: \`movie\`, \`tv\`, \`anime\` (only with the anime folder set, \`400\` otherwise) or \`null\` for both | admin |
| GET/POST | \`/downloads/config\`, \`/downloads/config/import-lists\` | Download & import-list config | admin (write) |
| GET/POST/DELETE | \`/downloads/blocklist\` | Release blocklist | video (GET open); admin (writes) |
| GET/POST | \`/downloads/slskd\` | Soulseek credentials/config | admin |
| GET | \`/wishlist\`, \`/wishlist/counts\` | Wanted & cutoff-unmet | video |
| POST | \`/wishlist/search\`, \`/wishlist/search-all\` | Search Now for wishlist items | can_download |
| POST | \`/wishlist/add\` | Add to wishlist | can_download |
| POST | \`/wishlist/remove\`, \`/wishlist/clear\` | Remove / clear wishlist | can_download |
| POST | \`/wishlist/backfill-art\` | Backfill missing wishlist art | video |
| GET | \`/watchlist\`, \`/watchlist/counts\` | Followed people/studios | video |
| POST | \`/watchlist/add\` | Follow a person/studio | can_download |
| POST | \`/watchlist/remove\` | Unfollow a person/studio | can_download |
| POST | \`/watchlist/person/{id}/settings\`, \`/watchlist/studio/{id}/settings\` | Per-follow settings | can_download |
| POST | \`/requests\` | Submit a member request. The request limit counts every ask made in its window, so withdrawing or clearing one doesn't hand it back. \`kind: "anime"\` asks for an anime show (or, with \`season\` and \`episode\`, one of its episodes) under the anime rows; a show that isn't anime is \`400\` | video |
| GET | \`/requests\`, \`/requests/counts\`, \`/requests/options\` | The list (each show or episode row carries \`anime\`), the nav badge counts (\`anime\` while the anime folder is set), what the request sheet may offer (\`?kind=anime\` answers from the anime rows) | video |
| POST | \`/requests/{id}/approve\`, \`/requests/{id}/deny\` | Approve / deny a request | admin |
| DELETE | \`/requests/{id}\` | Withdraw your own request (admins: any) | video |
| POST | \`/scan/request\`, \`/scan/server\`, \`/scan/stop\` | Trigger / stop a library scan | admin |
| POST | \`/monitor\`, \`/bulk/start\` | Monitor toggle & bulk jobs | admin |
| PUT/POST | \`/detail/{kind}/{id}/metadata\`, \`/lock\`, \`/quality-profile\`, \`/series-type\`, \`/watched\` | Edit / lock / configure a title (watched is open; it marks the caller's own watch state, 409 when the profile has no linked account) | admin (watched: video) |
`
        },
        {
            id: 'vapi-manage',
            title: 'Studios: Overlays, Collections & Repair',
            lede: 'Management surfaces — admin-only for every method.',
            body: `
Base path: \`/api/video\`. **Admin-only** for every method.

![Overlay Studio — one of the admin-only management surfaces](vtool-overlays.jpg)

| Method | Path | Purpose |
|--------|------|---------|
| GET/POST/PUT/DELETE | \`/overlays/templates...\` | Overlay template CRUD, duplicate, thumbnails |
| GET/PUT | \`/overlays/assignments\` | Assign templates to filtered title sets |
| POST | \`/overlays/apply\`, \`/overlays/cleanup\`, \`/overlays/filter/preview\` | Render & write overlays to the server; remove them |
| GET/POST | \`/overlays/logopack\`, \`/overlays/upload\`, \`/overlays/preview\` | Logo packs, uploads, preview filmstrip |
| GET/POST/PUT/DELETE | \`/collections...\` | Collection CRUD, presets, preview, members, missing |
| POST | \`/collections/bulk\` | Put many in a group, or turn them on or off: \`{ids, shelf?, enabled?}\` |
| GET/POST | \`/collections/order\`, \`/collections/order/refresh\` | The server's collections in its own order; read them again |
| PUT | \`/collections/headings\` | Say whether a server collection is a heading: \`{server_id, heading}\` |
| POST | \`/collections/{id}/sync\`, \`/collections/sync\`, \`/collections/server/adopt\` | Sync collections to Plex/Jellyfin; adopt existing |
| POST | \`/collections/convert/plan\`, \`/collections/convert\`, \`/collections/convert/undo\` | Give server collections a rule or list to follow, in place (Plex): look first, do it, put it back |
| GET | \`/collections/convert/status\`, \`/collections/convert/history\` | How that's going; what can be put back |
| POST | \`/collections/{id}/wishlist_missing\`, \`/collections/posters/regenerate\` | Wishlist gaps; regenerate posters |
| GET/PUT | \`/collections/artwork/default\` | The artwork source adopted collections default to |
| POST | \`/collections/artwork/server/preview\`, \`/collections/artwork/server/refresh\` · GET \`/collections/artwork/server/status\` | Artwork from server: preview, start the background refresh, follow it |
| GET/POST/PUT | \`/repair/jobs...\`, \`/repair/status\`, \`/repair/toggle\`, \`/repair/pause\`, \`/repair/resume\` | Library Maintenance jobs & scheduler |
| GET/POST | \`/repair/findings...\` | Findings: list (type, search, sort), counts, fix, resolve, dismiss, reopen, bulk, clear |
| GET | \`/repair/findings/groups\`, \`/repair/finding-types\` | Findings folded by type; the type catalog (label, verb, fixable, touches files, downloads) |
| POST | \`/repair/findings/bulk-fix-start\`, \`/repair/bulk-fix/stop\` · GET \`/repair/bulk-fix/status\` | Fix all in the background (by type, or safe only) |
| GET/POST | \`/import/failed\`, \`/import/{id}/place\`, \`/import/{id}/dismiss\` | Manual import of failed downloads |
| GET | \`/backups\` | List backups |
| POST | \`/backups\` | Create a backup |
| POST | \`/backups/restore\` | Stage a restore (applies on next restart) |
| DELETE | \`/backups/restore\` | Cancel a staged restore |
| GET | \`/backups/<name>/download\` | Download a backup file |
`
        },
        {
            id: 'vapi-settings',
            title: 'Settings & Enrichment',
            lede: 'Server, library, enrichment, and notification config.',
            body: `
Base path: \`/api/video\`. Credential-exposing endpoints are **admin (any method)**; content-read config is admin-on-write.

![Enrichment service settings — the configuration the settings endpoints manage](vset-services.jpg)

| Method | Path | Purpose | Auth |
|--------|------|---------|------|
| GET | \`/server\` | Media-server connection | open (any video profile) |
| POST | \`/server\` | Media-server connection | admin |
| GET/POST | \`/server-config\`, \`/server-config/test\` | Media-server connection | admin |
| GET/POST | \`/libraries\`, \`/jellyfin/users\`, \`/jellyfin/user\` | Managed libraries & Jellyfin user | admin |
| GET/POST | \`/enrichment/config\`, \`/enrichment/priority\`, \`/enrichment/retry-all-failed\` | Enrichment services & priority | admin |
| GET/POST | \`/notifications\`, \`/notifications/test\` | Notification config & test | admin |
| GET/POST | \`/downloads/config\` | Download client & naming config | admin (write) |
`
        },
        {
            id: 'vapi-youtube',
            title: 'YouTube',
            lede: 'Channel/playlist following and downloads.',
            body: `
Channel/playlist following and downloads under \`/api/video/youtube\`.

![The YouTube Channels tab — the surface behind the YouTube endpoints](vyt-follow.jpg)

| Method | Path | Purpose | Auth |
|--------|------|---------|------|
| GET | \`/youtube/channels\`, \`/youtube/channel/{id}\`, \`/youtube/wishlist\` | Followed channels & their videos | video |
| GET | \`/youtube/search\`, \`/youtube/resolve\`, \`/youtube/video/{id}\`, \`/youtube/playlist/{id}\` | Search & resolve YouTube content | video |
| POST | \`/youtube/follow\`, \`/youtube/playlist/follow\` | Follow a channel or playlist (its new uploads are wishlisted) | can_download |
| POST | \`/youtube/unfollow\`, \`/youtube/playlist/unfollow\` | Unfollow a channel or playlist | video |
| POST | \`/youtube/subscriptions/preview\` | Read a subscriptions file | video |
| POST | \`/youtube/subscriptions/import\` | Bulk-import subscriptions | can_download |
| POST | \`/youtube/download\`, \`/youtube/wishlist/add\` | Download a video / add to wishlist | can_download |
| GET/POST | \`/youtube/channel/{id}/settings\` | Per-channel pull settings | video (GET); can_download (POST) |
`
        },
        {
            id: 'vapi-bulk',
            title: 'Bulk Ops, Rename, Recycle, Watch & Issues',
            lede: 'The rest of the video API: bulk metadata, mass rename, recycle bin, Fresh Releases, watch party, overlay assets, and issues.',
            body: `
Base path: \`/api/video\`. Session-authenticated like the rest of this surface (see [Auth Model](#vapi-auth)).

![Bulk selection in the video library — the surface behind the bulk endpoints](vlib-bulk.jpg)

## Bulk metadata operations

The library grid's multi-select action bar. Items go through the same edit-and-lock engine as the Manage sidebar, so bulk edits push to the server and survive scans.

| Method | Path | Purpose | Auth |
|--------|------|---------|------|
| POST | \`/bulk/start\` | Start a bulk job: \`{kind, ids[], action, params}\`. Only one bulk op runs at a time — \`409\` if busy | admin |
| GET | \`/bulk/status\` | Job state (polling fallback for the bell) | admin |

Bulk actions: \`content_rating\`, \`genre_add\`, \`genre_remove\`, \`monitored\`, \`watched\`, \`refresh_art\`. The \`collection_add\` action runs **inline** (one write, no job) and needs \`kind\` \`movie\`/\`show\` plus \`params.collection_id\`.

## Hardlink check

Whether a seeding torrent can go into the library as a hardlink (#2763). **Admin-only.**

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/organization/hardlinks\` | What the last torrent import did: \`{success, last: {ok, message, download_dir, library_dir} or null}\` (#2763) |
| POST | \`/organization/hardlinks/check\` | Make a real hardlink from each download folder into each library folder: \`{download_dir?}\` → \`{success, ok, results: [{ok, message, download_dir, library_dir, download_mount, library_mount, error}]}\` |

## Mass rename

Preview and apply the current organization templates to existing files (the API behind [Naming Conformance](#vtool-repair) and the mass-rename UI). Scanning a big library resolves every stored path against the filesystem, so the preview runs on a background worker and the UI polls.

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/organization/rename/preview\` | Kick off (or report) the preview → \`{success, ready, done, total, entries?, unresolved?, error?}\` |
| GET | \`/organization/rename/preview/status\` | Poll the in-flight preview without starting a new one |
| POST | \`/organization/rename/apply\` | Apply renames from a fresh preview: \`{keys?: [...]}\` — omitted keys means everything the preview found. \`409\` if a run is already in progress |

**Admin-only, any method** — renaming the library is management.

## Recycle bin

Every video delete lands here first (upgrade replaces, YouTube retention, watched cleanup). Browse, restore, or purge. Restore and purge are admin only.

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/downloads/recycle\` | List entries → \`{items, total_size, keep_days, recycle_enabled}\` (keep window defaults to 7 days) |
| POST | \`/downloads/recycle/restore\` | Restore one entry \`{trash_dir, name}\`, or everything with \`{all: true}\` |
| POST | \`/downloads/recycle/purge\` | Permanently delete one entry, or empty the bin with \`{all: true}\` |

## Fresh Releases, release detail, quality evaluate

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/downloads/fresh-releases\` | The stored [Fresh Releases board](#vsearch-fresh): reads the **last snapshot**, never the network, so the tab opens instantly → \`{source: "EXT.to", sections, total, fetched_at}\`. Errors when FlareSolverr isn't configured or no board exists yet |
| POST | \`/downloads/fresh-releases/refresh\` | Refresh the board **now** (the tab's Refresh button) — identical work to the hourly automation; reports \`{running: true}\` if one is already in flight |
| GET | \`/downloads/detail?url=\` | The facts behind one EXT.to release (poster, IMDb id, rating, genres, runtime). Cache-first; add \`fetch=1\` for a live lookup on a miss |
| POST | \`/downloads/evaluate\` | Judge an owned file against your quality profile: \`{file: {resolution, video_codec, …}}\` → \`{meets, resolution_label, reasons[]}\`. Powers the Download modal's *"In your library · … (below your target)"* line |

## SponsorBlock segments

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/youtube/video/{video_id}/segments\` | Crowd segments stored for a video (sponsor / intro / outro / …) so the player can offer skips. \`[]\` until the SponsorBlock enrichment worker processes it |

## Watch party (watch together)

Watch Together runs on what someone can actually play. The chat page's ballot is a deterministic fold over the room's protocol bus — every client sees the same nominations, but **ownership is personal**: each SoulSync checks its own library and renders Play or Grab. "Owned" means a real playable file, not mere library presence.

| Method | Path | Purpose | Auth |
|--------|------|---------|------|
| GET | \`/watch/library?q=\` | Nominate picker: owned titles matching the query (2+ chars). Rows carry \`art\` (local poster proxy) and \`po\` (bus-safe TMDB CDN URL or null — a tokened server URL never rides the public bus) | video |
| POST | \`/watch/owned\` | \`{items: [{kd: "m"/"t", id, s?, e?}]}\` → \`{owned: {"m:603": true, "t:1399:1x1": false, …}}\` | video |
| GET | \`/watch/playable?kd=&id=&s=&e=\` | Whether **this box** can stream the party's pick to a browser (direct-play verdict) — asked before playback so the room gets an honest answer | video |
| GET | \`/watch/stream?kd=&id=&s=&e=\` | Byte-serves the party's file with Range/206 support (seeking is how a latecomer joins mid-showing). Local file, or proxied from the media server — the upstream URL carries the server token and is **never exposed to the browser** | video |
| POST | \`/watch/grab\` | \`{kd, id, s?, e?, ti?, y?, po?}\` → hydrated wishlist add + immediate manual search (envelopes stay lean; hydration happens here) | can_download |

> [!NOTE]
> The client names a **title** (kind + TMDB id + season/episode), never a path — the path comes from the library row and is re-rooted through the path resolver, so no request shape can point these endpoints at an arbitrary file. Kids profiles get \`403\` on over-cap titles.

## Overlay assets

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/overlays/logo/{field}/{value}\` | The drop-in-pack logo for a field value, so the editor previews the real mark. \`404\` when no pack/match — the editor falls back to text |
| GET | \`/overlays/logopack\` | What logo art is installed (powers the palette gate) + install job state |
| POST | \`/overlays/logopack/install\` | Copy Kometa's public logo set into the local drop-in folders (opt-in, user-initiated). Returns immediately — poll \`/overlays/logopack\` |
| GET | \`/overlays/preview/random?kind=\` | A random owned item for the editor's preview ("surprise me"); \`kind=poster/season/episode\` |
| GET | \`/overlays/preview/search?kind=&q=\` | Search seasons/episodes to preview a Season/Episode template on a real one |

All \`/overlays/*\` endpoints are **admin, any method**.

## Issues

Problem reports from the people using the library (filed against a movie, show, or episode). They feed the **Issue Reported / Issue Status Changed / Issue Reply** automation triggers.

| Method | Path | Purpose |
|--------|------|---------|
| GET | \`/issues?status=&category=&entity_type=&limit=&offset=\` | List issues (reporter identity is admin-only) |
| POST | \`/issues\` | File an issue: \`{entity_type: "movie"/"show"/"episode", entity_id, category, …}\` |
| GET | \`/issues/{id}\` | Issue detail |
| PUT | \`/issues/{id}\` | Update — owners may edit their own title/description; admins can move status |
| DELETE | \`/issues/{id}\` | Delete (admin) |
| POST | \`/issues/bulk\` | Admin bulk: \`{ids, status?/priority?}\` or \`{ids, delete: true}\` |
| POST | \`/issues/{id}/comments\` | Reply on an issue |
| GET | \`/issues/counts\`, \`/issues/categories\` | Counts and the category list |

Categories: \`wrong_match\`, \`wrong_metadata\`, \`wrong_poster\`, \`bad_quality\`, \`audio_issue\`, \`subtitle_issue\`, \`playback_issue\`, \`missing_content\`, \`duplicate\`, \`other\`.
`
        },
    ]
});
