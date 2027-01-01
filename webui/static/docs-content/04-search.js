registerDocsSection({
    id: 'search',
    needs: 'music.search',
    title: 'Music Downloads',
    icon: '⬇️',
    pages: [
        {
            id: 'search-enhanced',
            title: 'Enhanced Search',
            lede: 'The default way to find music — type an artist, album, or track and browse categorized results from your metadata sources.',
            body: `
Type an artist, album, or track name and results appear in a categorized dropdown as you type. Results come from your primary metadata source (Deezer by default).

## Browse tiles

With nothing typed, the page offers browse tiles (Top trending, New releases and six genres). They show what's charting on Deezer right now (its public charts, no account needed, refreshed every few hours), with a genre tile blending its Deezer genres. When Deezer is off, unreachable or has nothing for a tile (Ambient has no Deezer genre), the tile falls back to what your own metadata sources know. Everything opens in the normal result cards, so preview and download work the same.

## Paste a link

Paste a Spotify, Apple Music, Deezer or MusicBrainz link (or a MusicBrainz id) into the search box and SoulSync opens that exact song, album or artist on its own service. A **song.link** or **album.link** link works too: SoulSync opens that page once, reads which song or album it is, and opens it on Spotify, Apple Music or Deezer, whichever you have set up. Only the pasted link is opened, and what it says is kept for an hour.

## Result categories

- **In Your Library** — the artists, albums and songs you have, there before the source has answered. Play an album or a song right from it. Several words match across title and artist ("abbey road beatles"), a song you name comes first, then what you play most. Its own pill lists them all. An album you have complete isn't listed again under the source's results
- **Artists** — artist cards with images and genre tags
- **Albums** — full albums with cover art, year, and track count
- **Singles & EPs** — shorter releases grouped separately
- **Tracks** — individual songs

## What you can do from results

- Click an **artist** to open their full discography, with download buttons on every release
- Click an **album** to open the download modal with per-track selection
- Click a **track** to open the download modal for that specific song
- **Play tracks** — the play button on a track result (the whole number column, on browse tiles too, always shown on a touch screen) plays your library copy when you have it, otherwise streams it from **Settings > Downloads > Stream and preview source** before you commit to a download. Clicking the rest of the row opens the download window
- **Mode tabs** — switch what you search with the tabs above the results: **Catalog** (metadata search), **Videos**, or **Files** (raw file search). Within Catalog, pick the metadata source from the **Search with** dropdown (Spotify, iTunes, Deezer, and more). Each source has its own catalog, so a track missing on one may appear on another
- **All sources** — the first entry in **Search with** asks every source you have set up at the same moment and shows one list. Results appear as each source answers, and a line above them says who has answered and who is still searching. The same artist, album or track found on several sources is shown once, with a small logo for each source that has it; it opens from your primary source when that source has it. What several sources agree on is listed first. Two releases only share a card when artist, title, kind (album against single or EP), year and length all line up, so a remaster, a deluxe edition or a remix keeps its own card. It is never the default: pick it when one source comes up short

![Enhanced Search results for Neon Orchard, grouped into library matches, artists, albums, singles and tracks](dl-enhanced-search.jpg)

> [!TIP]
> If a search comes up empty, try **All sources** or a different metadata source in the **Search with** dropdown first — catalogs differ between Spotify, iTunes, and Deezer, especially for regional or older releases.
`
        },
        {
            id: 'search-basic',
            title: 'Basic Search',
            lede: 'Query your download sources directly and see exactly what files are available — format, bitrate, uploader, and availability.',
            body: `
Switch to the **Files** tab to query your configured download source directly. Instead of metadata-first results, you see the raw files available with full detail: format, bitrate, quality score, file size, uploader name, upload speed, and availability. A source chip row above the results lets you pick which configured source to search; with nothing picked, the search uses the orchestrator's default — your single source, or the first source in your hybrid chain.

**YouTube on the Files tab.** Pick YouTube as the source and you get YouTube Music's catalog songs first, then the plain videos the catalog doesn't list: a live set, a session, a performance that only exists on someone's channel. Each video shows once. Or paste a YouTube video or playlist link into the box to see exactly that video. YouTube downloads are always audio only, and **Download** opens the usual chooser: as-is, matched to a release, or **Tag it yourself** (type the artist, title and album, and the file lands on that artist's page).

## Filters

Narrow results by:

- **Type** — All, Albums, or Tracks
- **Format** — FLAC, MP3, OGG, AAC, WMA
- **Sort** — Relevance, Quality, Size, Name, Uploader, Bitrate, or Duration

![The search entry view with the Catalog, Videos and Files tabs, a source picker and browse tiles](dl-basic-search.jpg)

> [!NOTE]
> Basic Search is ideal when you care about the *file* rather than the *release* — for example, hunting a specific lossless rip or checking what's actually shared for an obscure album.
`
        },
        {
            id: 'search-sources',
            needs: 'admin',
            title: 'Download Sources',
            lede: 'Ten download sources plus Hybrid mode — configure them in Settings and let SoulSync pick the best one.',
            body: `
SoulSync downloads from multiple sources. Connect each source and set their try-order (the hybrid chain) in **Settings → Downloads → Sources**. Each has different strengths:

| Source | Description | Best for |
|--------|-------------|----------|
| **Soulseek** | P2P network via slskd — the largest selection of lossless and rare music | FLAC, rare tracks, DJ sets |
| **YouTube** | Audio extraction from YouTube videos | Live performances, remixes, tracks not on Soulseek |
| **Tidal** | Streaming rip (requires auth) | Guaranteed quality, official releases |
| **Qobuz** | Hi-Res streaming rip (requires auth) | Audiophile quality, up to 24-bit/192kHz |
| **HiFi** | Free lossless via community-run API instances | No account needed, good FLAC availability |
| **Deezer** | Streaming rip via ARL token | Large catalog, easy setup, FLAC with HiFi subscription |
| **Lidarr** | Your Lidarr instance as a download backend | Hands-off automated library management |
| **SoundCloud** | Public SoundCloud streams, no account needed | Free, easy setup |
| **Torrent** | Full releases via your torrent client and Prowlarr indexers | Complete discographies and packs |
| **Usenet** | Full releases via your Usenet client and Prowlarr indexers | Fast, complete releases |
| **Hybrid** | Tries your primary source first, then falls back through alternates automatically | Best overall success rate |

A Torrent or Usenet hit is one whole release. Downloading it from search shows it on the Downloads page like any other download, and once your client finishes it, every song in the release is imported the same way a Soulseek download is, while the originals stay in the client for seeding. Grabbed for an album in your library, only the files that are that album's songs are imported; any other file in the release is left out, never filed under the wrong song. Each song goes in once: a release with both FLAC and MP3 copies keeps the FLAC, and songs from another album in a discography are left out (a Deluxe or Remastered tag still counts as the album). Downloaded as-is, a release lands under Artist/Album, never loose in your library: a discography lands as its albums, each under its own artist, a compilation tagged Various Artists lands under that, and CD1/Disc 2 folders stay one album. Albums that share a name (four self-titled Peter Gabriel albums) each get their own folder, named with their year. A whole-disc image with a .cue sheet is skipped (split it into tracks first), and a release of more than 300 songs is too big for as-is: grab it for an album instead, or import it from the Import page. The songs are copied out of the client, so there must be room for them on your library's drive; the client keeps seeding the originals, and Seed Rules won't remove a release while it is being copied. The download says what happened: how many songs were imported, and the reason for any that weren't. When some songs didn't make it, the row shows that as a warning, not a plain success. A Usenet job is only removed from the client (Remove Completed) when every song of it came in. A release that failed isn't retried from the Downloads page: search for it again to grab it.

Torrent and Usenet search each Prowlarr indexer on its own, so one slow or broken indexer never costs you the others' results. When some indexers fail, a note above the results names them (click **Details** for each one's error), so you know the list may be missing releases.

![Downloads, Sources: the music order, Soulseek tried first, then YouTube, then Qobuz](dl-sources.jpg)

Soulseek answers some titles with nothing, however many people share the song. When every search for a song by two or more artists comes back empty, SoulSync asks Soulseek once more with the artists' names alone and picks the song out of what comes back.

> [!TIP]
> **Hybrid mode** is recommended for most users. It tries your primary source first, then falls back through your configured priority order. Order all sources via drag-and-drop in Settings → Downloads.

## Download pacing

Some services watch how much an account streams. Every streaming source (Qobuz, Tidal, Deezer, HiFi, SoundCloud, YouTube) has a **Download pacing** section in its settings sheet (Settings → Downloads → Sources, the source's **Settings**): **Start at most one track every N minutes**. 0 is off, and off is the default.

- A search costs nothing, and neither does a track that fails before it starts streaming. Once a stream starts, the wait stands, even if the download then fails or you cancel it.
- **One source:** the next track waits and starts when the time is up.
- **Hybrid:** the sources after the cooling one are tried in order. When none of them has the track, it waits for the cooling source and starts by itself when it is free. Nothing goes back to the wishlist for this.
- **Best-quality search mode:** when the best file is on the cooling source, the track waits for it rather than taking a worse file elsewhere. A file just as good on another source is taken at once.
- Waiting tracks start oldest first, one at a time, and keep waiting through a restart.
- They show on the **Downloads** page as **Waiting for Qobuz, starts in 23 min**, with a cancel button. The source's sheet says **Cooling down until 14:32** and how many wait, and Settings → System → Tasks lists it under **Downloads**.
- With pacing on for YouTube, a whole-album YouTube Music download goes track by track instead, so each start is paced.

## YouTube settings

YouTube has its own options in Settings:

- **Cookies** — bypass bot detection; also unlocks Premium audio if your account has it
- **Download delay** — seconds between requests, to stay under rate limits
- **Re-encode YouTube audio** — MP3 320 by default
- **Download whole albums from YouTube Music** — off by default. For an album download, SoulSync finds the album on YouTube Music and fetches its playlist instead of searching song by song, which rescues albums whose songs never appear in a song search. The artist and album title must both match, and any miss falls back to the normal track-by-track search. Some albums need YouTube Music Premium cookies

On Docker, use **Paste cookies.txt**: Netscape/Mozilla format only (tab-separated rows). Paste the whole file from a "Get cookies.txt LOCALLY" browser extension — the header line alone is not enough.

## Streaming source quality

Tidal, Qobuz, HiFi, and Deezer have no per-source quality setting in SoulSync — they all follow your global **Quality Profile** (Settings → Quality). The profile's ranked targets decide which tier each source requests for a track.
`
        },
        {
            id: 'search-downloading',
            needs: 'music.get',
            title: 'Downloading Music',
            lede: 'Pick an album or track, choose exactly what you want, and watch each track move through the pipeline.',
            body: `
When you select an album or track to download, a modal appears with:

- **Album hero** — cover art, title, artist, year, track count
- **Track list** with checkboxes to select or deselect individual tracks
- **Download progress** with per-track status indicators: searching, downloading, processing, complete, failed

![The album download modal with the per-track checklist and quality profile picker](dl-downloading.jpg)

Downloads can be started from many places: Enhanced Search results, artist discography pages, the Download Missing modal, wishlist auto-processing, and playlist sync.

A restart doesn't lose a running download: the songs that hadn't come yet go on the wishlist when SoulSync starts again (for downloads of the last 7 days), and Activity says how many. Songs you cancelled stay cancelled.

## Download candidate selection

If a download fails — or no suitable file is found — you can open the cached search candidates and **manually pick an alternative file** from a different user. This recovers failed downloads without restarting the entire search.

**Interactive Search** (on a failed download in Active Downloads, or a wishlist item) shows every source's hits side by side, by song name, with why each one was or wasn't taken:

- **▶** on a hit plays it in the media player first, so you can hear what you'd be getting. It doesn't pick it. Torrent and Usenet hits are whole releases, so they have nothing to play
- **Edit search** (wishlist) retypes the title or artist and searches again, for when the wishlist row itself is wrong

![Download candidate selection](dl-candidates.jpg)

> [!TIP]
> Candidate selection is also useful when the automatic pick isn't quite right — for example, grabbing a different pressing or a higher-bitrate version of the same track.
`
        },
        {
            id: 'search-postprocess',
            needs: 'admin',
            title: 'Post-Processing Pipeline',
            lede: 'Every download is verified, tagged, organized, and scanned into your library automatically.',
            body: `
After a file finishes downloading, it moves through an automatic pipeline before appearing in your library:

::: steps
1. **Damage check** — the file is read once from start to end, in any format. One that broke off or got scrambled has sound missing, even when its size and length look right: it's **quarantined** and the next candidate is tried. A file with a small fault that still plays in full is kept. Files you import yourself aren't checked. **Settings > Quality > Checks and imports** turns it off.
2. **AcoustID fingerprint verification** — if AcoustID is configured, the file is fingerprinted and compared against the expected track. Title and artist are fuzzy-matched (title ≥ 70% similarity, artist ≥ 60%). Files that fail verification are **quarantined** instead of added to your library. AcoustID is skipped for streaming sources (Tidal, Qobuz, Deezer, HiFi) since those download by exact track ID — but streaming search results are still verified by artist/title matching *before* download to prevent wrong-track matches.
3. **Metadata tagging** — the file is tagged with official metadata: title, artist, album artist, album, track and disc numbers, year, genre, and composer. What the release is (album, EP, single) comes from MusicBrainz; when it doesn't know the release, from the service the song's info came from. Tags are written with Mutagen (supports MP3, FLAC, OGG, M4A).
4. **Cover art embedding** — album artwork is downloaded from the metadata source and embedded directly into the audio file.
5. **File organization** — the file is renamed and moved to your output path following customizable templates. Separate templates exist for albums, singles, and playlists. Available variables include \`$artist\`, \`$album\`, \`$title\`, \`$track\`, \`$year\`, \`$date\` (the whole release date, like \`2019-05-17\`), \`$quality\`, and \`$albumtype\` (resolves to Album, Single, EP, or Compilation). For **multi-disc albums**, a \`Disc N/\` subfolder is created automatically when the album has more than one disc — or use \`$disc\` (zero-padded "01") / \`$discnum\` (unpadded "1") in your template for manual control. Both drop out on a single-disc album, so its files are not stamped "01-". If you want the disc on every album, one disc or five, use \`$discalways\` ("01") or \`$discnumalways\` ("1").
6. **Lyrics (LRC)** — synced lyrics are fetched from the LRClib API and saved as \`.lrc\` sidecar files next to the audio. Compatible players (foobar2000, MusicBee, Plex, etc.) display time-synced lyrics automatically, falling back to plain-text lyrics when synced versions aren't available.
7. **Lossy copy** — if enabled in settings, a lower-bitrate copy is created alongside the original (useful for mobile device syncing).
8. **Media server scan** — your media server (Plex/Jellyfin) is notified to scan for the new file. Navidrome auto-detects changes.
:::

![The pipeline is configured in Settings, on the Library tab: the post-processing master toggle, cover art and lyrics options, and per-service tag embedding](settings-processing.jpg)

> [!NOTE]
> **Quarantine**: files that fail AcoustID verification are moved to a quarantine folder instead of your library. Review quarantined files and manually approve or delete them. The automation engine can notify you when files are quarantined.
`
        },
        {
            id: 'search-quality',
            needs: 'admin',
            title: 'Quality Profiles',
            lede: 'Tell SoulSync what "good enough" means — from strict audiophile to space-saving.',
            body: `
Configure your quality preferences in **Settings → Quality → Music Quality**. Quick presets:

| Preset | Priority |
|--------|----------|
| **Audiophile** | FLAC 24-bit only — no fallback |
| **Balanced** | FLAC hi-res → 16-bit → MP3 320 / 256 / 192 |
| **Space Saver** | MP3 320 → 256 → 192 |

Each format has configurable bitrate ranges and a priority order. Enable **Fallback** ("Accept off-list quality when nothing in the list is available") to accept a quality outside your ranked targets when nothing in the list is available.

![The Quality Profiles panel with the default profile and its upgrade rules](dl-quality-profiles.jpg)

> [!TIP]
> **Streaming source quality**: Tidal, Qobuz, HiFi, and Deezer follow this same profile — there are no separate per-source quality settings. Pick **Audiophile** when you never want a lossy file.
`
        },
        {
            id: 'search-manager',
            needs: 'music.downloads',
            title: 'Download Manager',
            lede: 'Every active and completed download in one place, with live progress and per-track status.',
            body: `
Open the **Active Downloads** page to see all active and completed downloads. Each download shows real-time progress: track name, format, speed, ETA, and a cancel button.

![The Active Downloads page with no transfers running](dl-manager.jpg)

Use **Clear Completed** on the Active Downloads page to clean up finished items and keep the list tidy.

## Statuses you'll see

- **Searching** — looking for the track on your download sources
- **Downloading** — file transfer in progress, with speed and ETA
- **Processing** — moving through the [post-processing pipeline](#search-postprocess)
- **Complete** — in your library
- **Failed** — couldn't be downloaded; check the error or try [candidate selection](#search-downloading)
`
        },
    ]
});

registerDocsSection({
    id: 'hydrabase',
    needs: 'admin',
    title: 'Hydrabase',
    icon: '🌐',
    pages: [
        {
            id: 'hydra-overview',
            title: 'What Hydrabase Is',
            lede: 'A P2P metadata network: search metadata over a shared WebSocket instead of Spotify/iTunes.',
            body: `
Hydrabase is a **P2P metadata client**. It sends search requests over a shared WebSocket connection and returns results normalized to the same Track / Artist / Album types the Spotify and iTunes clients use — so the rest of the app can't tell the difference.

![The Hydrabase page with its connection status, API Calls console and Response panel](hydra-overview.jpg)

When enabled and connected, it **replaces Spotify/iTunes as the primary metadata source for searches** (the app calls it "Hydrabase (P2P mirror)" in places).

Two halves:

- **The client** — queries the Hydrabase P2P network for tracks, artists, albums, discographies, and album tracks, with nonce-correlated requests and an 8-second timeout.
- **The mirror worker** — a background worker that intercepts your search queries and mirrors them to the Hydrabase P2P network. Fire-and-forget: responses are received (the protocol requires it) but discarded.

> [!NOTE]
> **Metadata only — no downloads.** Hydrabase never touches files. Soulseek downloading is a completely separate path; there is zero overlap in the code.

The dedicated Hydrabase page is **dev-mode only** — its nav item is hidden until dev mode is activated. Everyday use (as a metadata source) needs no dev mode: just the connection in Settings.
`
        },
        {
            id: 'hydra-page',
            title: 'The Hydrabase Page',
            lede: 'Dev-mode console: connect, fire raw API calls, and compare sources side by side.',
            body: `
![The Hydrabase console's API payload editors, Response panel and Network card](hydra-console.jpg)

## Connecting

The header shows a status span (**Disconnected** in gray by default) and a **Connect** button. Below it, the **Connection Config** card holds **WebSocket URL** (default \`ws://localhost:4545\`) and **API Key** ("Your Hydrabase API key"). Connecting requires both — otherwise you get a **"URL and API key required"** toast.

| Status | Meaning |
|--------|---------|
| **Disconnected** (gray) | Idle, no connection |
| **Connecting...** (orange) | Connection attempt in flight |
| **Connected** (accent) | Live WebSocket; button flips to **Disconnect** |
| **Failed** (red) | Connect or send failed |

On connect the API key travels as the \`x-api-key\` WebSocket header; the URL, key, and auto-connect flag are saved. **Disconnecting** from the page tears everything down: status back to Disconnected, dev mode disabled ("Disconnected — dev mode disabled"), the Hydrabase nav item hidden again, and you're sent back to Settings.

## Raw API calls

The left **API Calls** panel has five cards — **Tracks**, **Albums**, **Artists**, **Discography**, **Album Tracks** — each with an editable JSON payload textarea and a **Send** button. Default payload shape: \`{ "request": { "type": "track", "query": "" }, "nonce": 0 }\` (type varies per card). Sending validates the JSON, auto-fills \`nonce\` with the current timestamp when it's unset or zero, shows **"Sending..."**, then pretty-prints the parsed response in the right-hand **Response** panel ("API responses will appear here" until the first call).

## Network and comparisons

- **Network** card — aggregate peer count (**"Peers: --"** until connected, then **"Peers: N"**). There is no per-peer list UI.
- **Source Comparisons** card — **Refresh** button plus the explainer: "When Hydrabase is the active metadata source, searches are compared against Spotify and iTunes in the background." Each comparison renders one timestamped 3-column grid — **Hydrabase** / **Spotify** / Deezer-or-iTunes — with per-source counts as \`{tracks}T / {artists}A / {albums}Al\`. Empty state: "No comparisons yet. Search with Hydrabase active to generate comparisons." The last 50 comparisons are kept, newest first.

> [!TIP]
> The page pre-fills your saved URL and API key on every visit and loads comparisons automatically — you don't need to hit Refresh unless you want a fresh pull.
`
        },
        {
            id: 'hydra-network',
            title: 'Network & Mirroring',
            lede: 'How Hydrabase plugs into search, what the mirror worker does, and the Settings behind it all.',
            body: `
![Hydrabase connection settings with the WebSocket URL, API key and auto-connect options](hydra-settings.jpg)

## As the active metadata source

Hydrabase becomes the primary source when the WebSocket is connected **and** dev mode is enabled. Then searches query Hydrabase first, and every search also triggers a background comparison against Spotify and your fallback source (iTunes or Deezer) — that's what feeds the Source Comparisons card.

## The mirror worker

When Hydrabase is **not** the primary source, the search orchestrator still enqueues every search query into the Hydrabase worker as track / album / artist lookups — mirroring your searches to the P2P network. The worker is deliberately dumb:

- Fire-and-forget: responses are received but discarded
- Queue capped at 1000 (oldest dropped when full)
- 0.5s rate limit between sends
- Items silently dropped while disconnected
- Keeps stats: sent, dropped, errors

Worker controls (\`GET /api/hydrabase-worker/status\`, \`POST /api/hydrabase-worker/pause\`, \`POST /api/hydrabase-worker/resume\`) surface on the dashboard's worker orb — not on the Hydrabase page itself.

## Settings → Connections → Hydrabase

- **WebSocket URL** and **API Key** inputs (saved with the rest of Settings)
- **Auto-connect on startup** checkbox — on server start, SoulSync opens the WebSocket (with reconnect backoff 30s → 60s → 120s → max 300s). Explicitly does **not** auto-enable dev mode — that stays a manual choice; the connection alone still serves fallback and search-tab use.
- **Connect** button — saves settings first, then toggles the connection. Connecting adds a **"Hydrabase (P2P)"** option to the **Primary metadata source** dropdown; disconnecting removes it (resetting the dropdown to iTunes if it was selected).
- Status line: **"URL and API Key required"**, **Disconnected**, **Connected** (green), or the error text.

The connection test reports **"Hydrabase connected"** or **"Hydrabase not connected. Configure URL + API key and click Connect."**, and the diagnostics from [Report a problem](#ts-debug) include a \`hydrabase_connected\` flag.

> [!NOTE]
> There are no bandwidth caps, sharing toggles, or privacy switches anywhere in the Hydrabase UI or settings — the only knobs are connect/disconnect, auto-connect, the raw API sender, and worker pause/resume.
`
        },
    ]
});
