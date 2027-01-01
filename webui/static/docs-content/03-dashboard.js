registerDocsSection({
    id: 'dashboard',
    needs: 'admin',
    title: 'Dashboard',
    icon: '📊',
    pages: [
        {
            id: 'dash-overview',
            needs: 'music.dashboard',
            title: 'Overview & Stats',
            lede: 'Your command center: library stats, alerts, and sync pipelines — all updating live.',
            body: `
## Layout

The dashboard is organized into bands that appear when they have something to show:

- **Header** — your greeting, library stats (tracks, albums, artists), the library line with **Quick scan**, and the **worker orbs** showing enrichment status per service. It is lit by the cover of the last song you played (off under Reduce effects and Max performance).
- **Alerts band** — the exception surface. It renders *nothing* while every core connection is healthy, and shouts only when a human is needed (a service disconnected, a scan failed, etc.).
- **Active downloads** — appears full-width while anything is downloading, with live progress.
- **Listen band** — first thing under the header: **Library Radio** (an endless shuffle of your own collection), **Flow**, and your mixes.
- **The board** — four cards, two by two: **This week** (hours listened, the seven days, top artist, discoveries, streak), the **Watchlist and Wishlist** tiles, **Playlist sync**, and **Up next**.
- **Content rails** — what's new in your library: recently added albums, new releases from watched artists. The newest card is larger.
- **Listening history** — what you've been playing, once history exists.
- **Footer** — theme, accent color and effects, for profiles that can't open Settings. An admin has them in **Settings > Appearance**.

Stats update in real time over WebSocket — no page refresh needed.

![The dashboard with library stats, worker orbs, alerts, and content rails](dash-overview.jpg)

> [!TIP]
> Click the **version number** in the sidebar footer to open the **What's New** modal with release notes. It glows when an update is available: green for routine, yellow for major, red for critical.
`
        },
        {
            id: 'dash-history',
            title: 'Download History',
            lede: 'Every downloaded and imported track, with full source provenance.',
            body: `
## Where it lives

Download history now lives on the **Active Downloads** page. Completed and failed downloads stay listed there with a persistent history — clearing the list removes the rows, never your files.

![The Active Downloads page, where finished downloads stay listed. The Recent History bar along the bottom holds the full history; it is empty here because no transfers have run yet](dash-history.jpg)

Each history entry is expandable — click to reveal source provenance details:

- **Expected vs downloaded** — what you asked for versus what the source actually provided. Mismatches are highlighted.
- **Source file** — the original filename from the peer (Soulseek) or internal ID (streaming sources).
- **AcoustID badge** — color-coded verification result: Verified (green), Failed (red), Skipped (orange), Off (gray).
- **Source badges** — download source (Soulseek / Tidal / Qobuz / YouTube / HiFi / Deezer) and quality (FLAC / MP3 / etc.).

> [!NOTE]
> The **AcoustID badge** tells you whether the audio fingerprint of the downloaded file matched the expected track — your best defense against mislabeled files.
`
        },
        {
            id: 'dash-global-search',
            needs: 'everyone',
            title: 'Global Search',
            lede: 'The floating global search bar was retired — here is what replaced it.',
            body: `
## Retired by design

The floating **"Search everything…"** bar that used to sit above the media player has been **deliberately removed**. It duplicated the Search page, and the two were easy to confuse.

![The Search page that replaced the retired floating search bar](dash-search-now.jpg)

## Where to search now

- **Search page** — the full search experience: Enhanced Search with categorized results (artists, albums, tracks), download modals, and candidate selection. See [Music Downloads](#search).
- **Docs search** — press \`/\` on this Help page to search all documentation.
- **Ctrl K** anywhere opens one search for help articles, settings, pages and actions. Type a name and its last row offers **Search music for** it. See [Search and Ctrl K](#ts-search).

> [!TIP]
> Downloads started from the Search page behave exactly like downloads started anywhere else — they appear in Active Downloads with full progress and retry controls.
`
        },
        {
            id: 'dash-workers',
            title: 'Enrichment Workers',
            lede: 'Background workers that enrich your library with metadata from every connected service.',
            body: `
## Worker orbs

The dashboard header shows a **worker orb** for each of 17 background workers. The orbs, **Manage Workers** and everything behind them are the admin's: a member's dashboard has no orbs, and the server refuses them the workers' status and controls. Hover any orb to see its current status, what item it's processing, and progress counts (e.g. "142/500 matched"). Enrichment workers run automatically in the background, enriching your library with:

::: cards
### 🟣 MusicBrainz
MBIDs for artists, albums, and tracks — enables accurate cross-referencing.
### 🔵 AudioDB
Artist descriptions, artist art, album info.
### 🟣 Deezer
Deezer IDs, genres, album metadata.
### 🎵 JioSaavn
Track, album, and artist metadata — strong for Indian and Bollywood catalogs (experimental, enable under Settings → System → Developer).
### 🟢 Spotify
Artist genres, follower counts, images, album release dates, track previews.
### 🌸 iTunes
Apple Music IDs and preview links.
### 🔴 Last.fm
Listener and play counts, bios, tags, similar artists. For an artist Last.fm has nothing for, or with no working key, it fills the bio from TheAudioDB or Wikipedia, tags from MusicBrainz, and ListenBrainz listeners and Deezer fans instead, asked again every 30 days. Last.fm's own data always comes first and is never overwritten.
### 🟡 Genius
Lyrics, descriptions, alternate names, song artwork.
### 🌊 Bandcamp
Album and track metadata from Bandcamp.
### 🩵 Tidal
Tidal IDs, artist images, album labels, explicit flags, ISRCs.
### 🔵 Qobuz
Qobuz IDs, artist images, album labels, genres, explicit flags.
### ⚫ Discogs
Genres, styles, labels, catalog numbers, community ratings.
### 🟠 Amazon
Amazon Music metadata for artists, albums, and tracks.
### 🟪 Similar Artists
Similar-artist recommendations from MusicMap.
### 🌐 Hydrabase
P2P mirror status.
### 🔧 Repair
Background library repair jobs — findings land on the Tools page.
### 🟢 SoulID
Deterministic SoulIDs generated for artists, albums, and tracks.
:::

![Worker orbs in the dashboard header with a status tooltip](dash-workers.jpg)

> [!NOTE]
> Workers ask again about a "not found" item after 30 days. When a source is down or too busy to answer, that isn't "not found": those items are asked again after 2 hours, then after twice as long each time, up to 30 days. You can pause/resume any worker from the dashboard.

## Rate limit protection

Workers include smart rate limiting for all APIs. If Spotify returns a rate limit with a long retry window, the app seamlessly switches to iTunes/Apple Music — an amber indicator appears in the sidebar, searches automatically use Apple Music, and the enrichment worker pauses. When the ban expires, everything recovers automatically. No action needed.
`
        },
        {
            id: 'dash-tools',
            needs: 'music.dashboard',
            title: 'Dashboard Sidebar',
            lede: 'Live cards for your week, sync pipelines, automations, and quick navigation.',
            body: `
## The board

Under the listen band the dashboard holds four live cards:

- **This week** — hours listened across how many tracks and how that compares with last week, a bar for each of the last seven days with its hours and the album you played most that day, **On repeat** (the three albums played most), and your top artist (with their picture), new discoveries and streak. **Full stats** opens the Stats page.
- **Watchlist and Wishlist** — two tiles that jump straight to **Watchlist** (live watched-artist count, a countdown to the next scan, and the faces of the artists you watched most recently) and **Wishlist** (live queue count and the sleeves of the songs wished for most recently). Each tile also says what its count is made of: watched artists who released something in the last 30 days and the newest release, and how many wishes are album tracks, singles or from an EP with the newest wish.
- **Playlist sync** — a ring for the share of playlist tracks in your library, with how many of how many, and a bar splitting your playlists into complete and missing tracks. Each row shows how much of that playlist you own. Sort by **Most missing**, **Last synced**, **Next run** or **Name**. Each row says what the playlist needs and when it syncs next; point at a row (or tap it) for **Listen**, **Sync**, and **Sync and download**. **Manage** opens the sync board.
- **Up next** — a line of the next hour with a mark per automation due, then the next five with how long until each. Point at a row for pause and **Run**. The **Automations** link opens the full [Automations page](#auto-overview).

For profiles that can't open Settings, the dashboard footer has the theme, accent color and effects switches. An admin finds the same ones in **Settings > Appearance**.

![Dashboard sidebar with the playlist sync rail, automations card, and quick navigation tiles](dash-tools.jpg)

> [!TIP]
> The old per-tool dashboard cards (Database Updater, Metadata Updater, Retag, repair jobs) now live on the dedicated **Tools** page, and backups in **Settings > System > Backups**.
`
        },
        {
            id: 'dash-retag',
            title: 'Retag Tool',
            lede: 'Fix incorrect metadata tags on files already in your library.',
            body: `
## Where it lives now

Retagging is now part of the **Tools** page findings workflow. When a repair scan flags tag problems, open the finding to compare **current file tags** against the **correct metadata** from Spotify or iTunes — mismatches are highlighted — then apply the fix.

The retag operation writes title, artist, album artist, album, track number, disc number, year, and genre. Cover art can optionally be re-embedded.

From an artist or album page, **Write Tags** previews the same diff. With Plex or Jellyfin as your server, tick **Sync to Plex** / **Sync to Jellyfin** to push the new title, artist, album and year to Plex right away (Jellyfin gets a library scan). Navidrome reads tag changes on its own.

**Use File Tags** goes the other way: the Library takes what your files say. It is for when you have fixed your tags by hand outside SoulSync. Open it from an album's menu or an artist's tools menu, next to Preview Retag. It reads the files and shows what would change before anything is saved:

- **Album**: year, release date and genre, taken from what most of the album's files say.
- **Track**: title, track number and disc number.
- **Which album a track is on**: a track whose tag names another album moves to that album under the same artist, and the album is created if the Library does not have it. When every file of an album names the same other title, the album is renamed instead, unless the artist already has an album of that name: then the tracks move onto it.

Everything is saved as your own edits, so a metadata refresh does not put the old values back. An empty tag never blanks a value. Artist names are left alone, and the preview lists where a file's artist differs. Files stay where they are on disk; run Rename / Organize afterwards to refile them.

Values taken from file tags stay until you let go of them. The window counts them and has a **Release** link for that album or artist, and the Library's **More** menu has **Release file tag values** for the whole library. Releasing puts each field back to what your metadata sources say, so enrichment and repairs can change it again. Edits you typed in yourself stay, and no file is changed. You can run Use File Tags again at any time, for example after editing tags outside SoulSync.

![Retag tool interface](dash-retag.jpg)

> [!TIP]
> Run a **Metadata Updater** scan from Tools first if tags look wrong everywhere — it refreshes the reference metadata that retag compares against.
`
        },
        {
            id: 'dash-backup',
            title: 'Backups',
            lede: 'Protect your database: create, download, restore, and prune backups.',
            body: `
## Where it lives now

Backups have one place: **Settings > System > Backups**, for every database SoulSync keeps (music, video, player, audiobooks). They protect your library data, watchlists, playlists, automations and settings. See [Backups](#set-db-maintenance) for all of it.

- **Back up now** — creates a timestamped copy of the database.
- **Download** — save any backup to your local machine.
- **Restore** — restore from a selected backup (your current state is backed up first, so restores are reversible).
- **Delete** — remove individual backups.
- **Rolling cleanup** — automatically keeps the newest backups of each database, five unless you change it there.

> [!TIP]
> The **Auto-Backup Database** system automation creates a backup every 3 days automatically. Adjust the interval in [Automations](#auto-system).
`
        },
        {
            id: 'dash-repair',
            title: 'Repair & Maintenance',
            lede: 'Automated repair jobs that find and fix library problems.',
            body: `
## Where it lives now

Repair and maintenance live on the **Tools** page, which has four pills:

![Tools page Operations tab with the library health score and findings cards](dash-repair.jpg)

- **Findings** — what the repair jobs found (missing tags, duplicates, dead files, …), with the library's health score. You fix them one at a time or in bulk.
- **Jobs** — what is running, **Run a check** (a few jobs queued together), the **Areas**, and every job with its schedule, switch and settings.
- **History** — every run of every job: what it checked, what it found, and why it failed if it did.
- **Tools** — scans and maintenance you start by hand: **Media Server Scan**, **Metadata Updater**, **Download Blacklist**, **Metadata Cache**, **Discovery Pool**, and more.

The **Scheduled jobs** switch at the top lets enabled jobs run on their schedules. With it off, a job only runs when you start it.

## Working through findings

Findings opens with one health score and sorts every kind of finding by what fixing it would do:

| Section | What's in it |
|---------|--------------|
| **Safe to fix** | Fixes that only write tags and data. **Fix all safe** runs them in the background. Its number is what a run takes: a row's **need you** ones stay open, like a tag that isn't blank but differs from your library, or a photo found by name alone. |
| **Needs your call** | Fixes that move, delete or replace files, start downloads, or decide something only you should (merging artists, picking an edition). Each asks first. |
| **Review only** | Things worth a look that have no automatic fix. |

**Fix automatically.** Open a kind of finding and its row has a **Fix automatically** switch. It decides what **Fix all safe** and the **Run Maintenance Job** automation's *apply fixes when the scan ends* take:

| Kind of fix | Fix automatically |
|-------------|-------------------|
| Writes library data or tags (cover art, lyrics, ReplayGain, genres, IDs, re-tag) | On, you can switch it off |
| Moves or rewrites files (Path Mismatch, Track Number Mismatch, Unknown Artist, Shows 0:00, Missing Lossy Copy) | Off, you can switch it on. A lossy copy made this way never deletes the original, even with delete original on |
| Starts downloads (Incomplete Albums, missing releases, quality upgrades) | Off, you can switch it on. Turn on Quality Below Cutoff and Quality Upgrade Review to upgrade everything below cutoff after each scan |
| Your call (artist merges, editions, file tags against the library, compilation songs) | Always waits for you |
| Removes files | Always waits for you |

Path Mismatch checks each file against your settings right before it moves, and never moves a file from one library folder into another unless you allow it for that run. Every move is recorded: Tools > Path Mismatch Moves shows each run with Undo, and Find Past Moves finds files an older run moved out of a library folder so you can move them back.

A row says **fixes itself** when you switched on a download or file type, and **waits for you** when you switched off a safe one. With any download or file type switched on, the button reads **Fix all chosen** and its question names them. A Combined Artists split that fixes itself updates the tags but never queues Reorganize. Some jobs also act on their own when their dry run is off (Library Reorganize, Track Number Repair and others); that is the job's own setting.

The section holding the worst finding comes first. Each row is one kind of finding, with its own fix-all (and dismiss-all when you point at the row) and a few covers from the albums it is about. Click a row to open that kind alone; **All findings** takes you back.

Inside one kind, each finding shows its cover, the track and artist, and for tag findings the fields that differ. Open a row for the file path, the job that found it and the full detail. **List / Albums / Artists** regroups the rows.

The view switch offers two more ways in: **Albums** is a lens on the findings that belong to an album (it says how many findings it can't show, since orphan files have no album), and **Flat list** is every finding in one list.

- **Dismiss** means "don't raise this again". Every dismiss shows an **Undo** for a few seconds, and dismissed findings can be reopened from the Dismissed view.
- **A tag finding shows both sides.** Open a Library Re-tag row and each tag is listed with the value in the file now beside the value Apply Tags would write. Nothing outside that list is touched.
- **Every change of metadata is written down.** The history of a song or an album shows what a title, year, cover or genre was before, what it became and which job or person did it, with **Undo** beside it. A value you took back isn't written again by the next job.
- **When the file is the one that's right.** An open Library Re-tag row also has **Use file tags instead**: the Library takes that file's title, track and disc number, album, year and genre, as your own edits, and the file is not changed. Artist names are left alone; when the artist is the only difference, dismiss the finding and the file is left as it is.
- **Blank tags fill themselves.** With **Fill empty tags automatically** on (the default while post-processing writes tags), SoulSync fills a tag finding's blanks on its own within a few minutes and closes it. What it filled is on the **Filled Tags** card, with **Undo**. Findings for files it leaves alone (hand-tagged, locked, read-only, still downloading) stay here.
- **Fix All on tag findings only fills.** It writes the tags that are blank in a file and never replaces a tag the file already has. A finding where the file and the library disagree stays open: open it, read both values, then **Apply Tags** or **Dismiss**. If a finding had both, the blanks are filled, the rest waits, and the row shows what was filled with **Undo the fill**. The prompt has a second answer, **Also replace tags that differ**, which asks again before it runs.
- **A different genre or year is not a fault.** The file is as often right as the catalogue (a remaster's year, "Electro" against "Electronic"), so the Library Re-tag job doesn't file those two, on their own or next to another tag, and closes the open findings that hold nothing else. To have them filed, turn on **Flag genre differences** or **Flag year differences** in the Library Re-tag job's settings. A blank genre or year is always filed.
- **Fixed tag findings keep their history.** In the Fixed view, a re-tag row shows every tag as it was and as it is now. **Undo changes** writes the old values back and reopens the finding. A cover that was embedded stays, since the old picture is not kept.
- **Delete matching…** forgets findings outright (the next scan can raise them again). It's not the same as dismiss.
- A fix that fails keeps its reason on the row, with **Retry Fix**.
- Keyboard, in any open list: \`j\`/\`k\` move, \`x\` select, \`Enter\` details, \`f\` fix, \`d\` dismiss, \`z\` undo, \`/\` search.

## Repair jobs

The background repair worker runs automated jobs on configurable schedules, including:

| Job | What it does |
|-----|--------------|
| Track Number Repair | Fixes missing/incorrect track numbers against official tracklists |
| Orphan File Detector | Finds audio files in your music library folder not tracked in the database. Each can be moved to staging to be imported, deleted, or (for a file in a music library folder) **added where it is**: the file's own tags (Picard's too) say what it is, and nothing is matched, moved or written |
| Dead File Cleaner | Finds library entries whose file no longer exists. Each finding says where SoulSync looked for the file, and when the same song is on disk under another name or another record (renamed outside SoulSync, or a media server's new id made a second record of it), where it is. Each one has **Use the file that's there**, **Re-download** and **Remove**. Use the file that's there points the record at the file a fallback finds, or makes the two records one song on the file that's there: plays, ratings, playlists, likes and ids stay with it, and nothing on disk is touched. A song with no other copy is left as it is, so it is safe as a Fix all. The scan does this by itself when the answer is clear (the same album, track number and title, colons, dashes and spaces aside). Remove takes the track out of your library and downloads nothing, for files you moved away on purpose (select several and use Fix Selected to remove them together). When most of the library is missing at once it stops and marks nothing, because that is usually a disconnected drive; the log then shows one path it can't reach and where those paths point (a folder that is there means deleted files, an old folder outside your library points at Tools > Update File Locations). A smaller group of missing files is marked even when they sit together (one artist, one import), as long as their library folder is there. If you deleted the files yourself, answer the **Unreachable Library** finding with **They are gone** and each file is listed under Dead Files |
| AcoustID Scanner | Batch audio fingerprint verification across your library. Needs an AcoustID key. With **Enable Download Verification** off in Settings, new downloads are not checked and the scheduled scan is skipped, but **Run Now** still scans, so you can check your library when you choose. **Re-download Clear Wrong Songs** (off by default) replaces a file that is clearly another song by the same artist when a scan of the whole library ends: the right song is downloaded again and the wrong file goes to the deleted-files folder, at most 25 a day. Locked and hand-tagged files, files you approved and everything less sure stay findings for you |
| Cover Art Filler | Checks the three places an album's cover lives: saved in the library, inside the audio files (when embedding art is on) and as cover.jpg in the album folder (when cover.jpg downloads are on). A cover file counts by any of its usual names in any case (cover, folder, front, album, albumart as jpg, jpeg, png or webp), and a Disc 1 / CD2 folder counts the one in the release folder above it. A saved library cover that no longer loads counts as missing. Each finding shows all three plus the cover a source found and which source, an empty box where there is none. Every box with a picture can be picked: the best one there is starts picked (the library's, then the folder's, then the one inside the files, then the found one), and the finding lists what **Apply Art** writes in each place with that pick. Apply Art puts the picked cover where one is missing; a cover you have is kept, except that picking the found cover over the library's replaces the library one. A finding for an album that has every cover closes on the next scan. **Change cover** on a finding opens the album page's picker to choose any cover instead. An artist photo is only suggested for an artist with none, and only applied with **Use for artist** |
| Metadata Gap Filler | Looks up missing ISRCs and MusicBrainz recording IDs (from the IDs a track already has, then MusicBrainz by title and artist) and saves them in the library. Files are not changed; a file only gets them when you apply its Library Re-tag finding or Fill empty tags writes a blank |
| Fake Lossless Detector | Flags suspected lossy transcodes for review; findings have no automatic repair or re-download action |
| Library Reorganize | Restructures folders to match your path templates |
| MBID Mismatch Detector | Verifies MusicBrainz IDs are still accurate |
| Album Tag Consistency | Standardizes tags across all tracks in an album, reports a compilation split into one album per track artist, and fills a MusicBrainz release id some tracks of an album are missing from the tracks that have it |
| Artist Merge Review | Shows every artist merge SoulSync made by itself, with the reason and how many albums moved: approve one to undo it. Asks about pairs that share one catalogue id and nothing else (approve to merge, dismiss to keep two). Finds artists merged by mistake, where albums under one artist are filed and tagged under another name, and splits them. An undone merge or a split is never merged again; nothing on disk is changed |
| Provider ID Check | Compares every artist's provider ids with the provider's own name for them and files a finding when an artist holds an id the provider gives another artist's name (one wrong id renames every later download credited to it). Approve to take the id off, the same as Unmatch; it goes to the library artist of that name when there is one. Dismiss when the id is right. A Deezer id with no stored name is looked up, a few a run; nothing on disk is changed |
| Compilation Songs to Original Albums | For players that filter by an album's year: finds where each song on an artist's greatest hits or best-of first came out (the studio album when the same recording is on one, otherwise the single) and, once approved, retags it and files it under that album. Off by default; it breaks compilations up, needs a MusicBrainz release id on the compilation, and leaves various-artists compilations alone |
| Metadata Check | Finds songs matched to another recording of themselves (a remix, a live take, an instrumental) with the title or length that brought along, albums whose title or year became another release's, and one run that rewrote a hundred values or more. Approve to put back what was there before. It only reads the library: no source is asked and no file is opened, and Library Re-tag and Library Reorganize bring the files along afterwards. Artists whose page at a source couldn't be read, or may belong to somebody of the same name, go back to that source's worker, up to 100 a day at Spotify and 500 at every other source. Runs once a day and only files findings |
| Use File Tags | Takes your files' tags into SoulSync. For tags you fixed outside SoulSync: finds every album whose files say something the Library does not (titles, track numbers, year, genre, which album a track is on) and, once approved, makes the Library follow the files. Off by default; nothing on disk is changed. It goes the opposite way to Library Re-tag, so only one of the two can fix itself: switching one on to fix automatically switches the other off, and applying one settles the other's open findings for the same files (the next run files them again if they still differ) |
| One Genre per Album | Finds albums whose genre in the Library and in the files is not the same, and proposes one for both. New downloads get one genre, the same in SoulSync and in the files; this is for the albums from before. Each album is decided the way a download does it now: what MusicBrainz and the other sources matched to the album say, your preferred genre source alone when it knows the album, the artist's own genres only when nobody knows the album's. A finding shows the Library's genre, the files' and the new one. Nothing changes until you apply it, and Undo puts the Library and the files back. Albums whose genre you set yourself, locked and hand-tagged albums and compilations are left alone. Off by default |
| Cache Maintenance | Cleans expired metadata cache entries, prunes old cache and log rows, merges the search indexes and folds the write-ahead log back in |
| Corrupt File Detector | Decode-tests every library FLAC (\`flac -t\`, falling back to ffmpeg) and flags physically damaged files — the only cure is a fresh download |
| Comma Artist Splitter | Finds dummy artists that are really several artists joined by separators ("Camellia, Toby Fox") and splits their tags — verifies against metadata APIs first so real separator-named acts like "Tyler, The Creator" are never split. A name the library or a provider knows as one artist ("K/DA") stays whole inside a longer credit. A wrong split is fixed on the finding: Edit split or One artist, and the name goes on the job's Keep Whole Names list so no scan or import splits it again |
| Watchlist & Wishlist Reconcile | Reconciles monitored artists with the Watchlist and monitored tracks that have no file with the Wishlist, and asks for better copies of tracks below their quality profile, a few each run |
| Empty Folder Cleaner | Finds truly-empty folders (or folders holding only OS junk like .DS_Store) in the library root — never touches a folder containing audio or cover art |
| Expired Download Cleaner | Proposes deleting watchlist/playlist-sourced downloads past their per-origin retention window; always keeps actively-mirrored playlists, watched artists, and tracks you've played more than once (optional auto-delete). Also cleans up after **Rotating** playlists: a song the playlist downloaded goes once it has left the playlist, with no retention window |
| Genre Tag Cleanup | Re-applies the strict genre whitelist to genres stored before it was enabled — one finding per artist/album with off-whitelist genres. Each finding says what rolled up to a parent (Pop Punk → Punk Rock), what was dropped and what was over **Max genres**; approve it, then run **Write Tags** to rewrite the files |
| Genre Enrichment | Adds conservatively translated genres from stored metadata and caches |
| Library Re-tag | Writes SoulSync's info into your files (the opposite of Use File Tags; only one of the two can fix itself). Rewrites tags + cover art from a fresh metadata-source pull, in place (no moves, renames, or re-matching) — dry-run findings show old → new for every track. An import fills the tags it left blank from what the library knows (genre, disc total) before it checks the file, so a fresh import doesn't file blanks as findings. Blanks the library learns about later are filled the same way while **Fill empty tags automatically** allows it (see Filled Tags), and only what differs is filed. Two spellings of one artist ("The" and case aside) are one credit |
| Live/Commentary Cleaner | Finds live performances, commentary, interviews, and spoken-word content in the library |
| Lossy Converter | Finds lossless files with no lossy copy alongside and converts them with ffmpeg using your configured codec/bitrate |
| Lyrics Filler | Finds tracks with no \`.lrc\` sidecar, checks LRClib so instrumentals are never flagged, then fetches synced lyrics — writes the \`.lrc\` and embeds them |
| ReplayGain Filler | Finds tracks with no ReplayGain loudness tag, analyzes them, and writes the tags |
| Zero-Length AAC Fixer | Finds AAC files that play but show 0:00 and can't seek (Tidal AAC saved by older versions), and fixes them in place: the audio is copied, not re-encoded, and every tag is kept. Fix All does the whole library; rescan your media server after. Tags are never written into such a file as it is (writing them could stop it playing): any re-tag, lyrics or ReplayGain write makes it a plain MP4 first the same way, or leaves the file alone if that can't be done |
| Preview Clip Cleanup | Detects ~30s preview clips (some sources deliver samples instead of full songs), compares against the expected length from the metadata source, and re-fetches the full track |
| Discography Refresh | Re-fetches watchlist artists' discographies so new releases go on the Wishlist. With **Artists** set to library it also walks every artist you own a release by (the old Discography Backfill) and files a finding for each release you don't have (Add to Wishlist on each, or turn on auto add) |
| Album Completeness | Finds albums you mostly own and wishlists the missing tracks (Fill Album). A song you already have on its single is never downloaded again |
| Duplicate Detector | Groups copies of the same song and recommends one to keep: playlist copies first, then your manual pick, then the best quality. Between two copies of the same quality the album's copy is kept over the single's. A copy in your media server's playlists stays, unless every playlist it is in also holds the kept copy. **Playlists That Never Protect** names playlists (one per \`;\`) that never keep a copy, like a smart playlist of unsorted files. With **Move Playlist Entries** on, or the switch on a finding, the removed copy's entry in a playlist the kept copy is not in is pointed at the kept copy first, in the same place; smart playlists are never changed and a copy whose entry can't move stays. The finding shows what Keep Best will do before you confirm. It also finds a release listed twice (once per media server): **auto merge catalogue** merges the pairs it can prove are the same release and leaves the rest for you |
| Quality Profile Audit | Flags library tracks below their quality profile, including ones not on the Wishlist. You decide per finding: **Wishlist & Upgrade**, or leave it. Changes nothing on its own |
| Fix Unknown Artists | Finds tracks tagged "Unknown Artist", resolves the correct artist/album/track from file tags or the metadata API, then re-tags, moves the file to the correct folder, and updates the database |
| Album Edition Review | Suggests the release edition that best matches the tracks you own |

The Library handles catalogue identity and wanted quality upgrades directly. Quality Check is now **Quality Profile Audit** (a weekly Quality Check keeps its schedule there), the Quality Upgrade Finder is retired, and Single/Album Dedup lives on as the Duplicate Detector's album-first keeper. Monitored tracks with no file reach the Wishlist through **Watchlist & Wishlist Reconcile**. The same job asks for better copies of tracks you have below their quality profile, a few each run (see Quality Profiles in Settings for how it paces itself); **Enhance Quality** asks for chosen tracks right away. There is no **Apply Quality Upgrades** automation action.

An upgrade from 3.6.1 merges each release your older media servers listed twice into one, once, right after the import (only pairs it can prove are the same release; your files and each server's link stay). Anything it can't prove waits in the Duplicate Detector.

> [!WARNING]
> **Mass orphan safety:** when the orphan detector's mass-orphan guard trips (over half the scanned files look like orphans — usually a DB↔filesystem path mismatch, not real orphans), the scan refuses to create any findings at all, so there's nothing to bulk-delete. The **"Witness Me"** type-the-phrase confirmation exists for bulk orphan deletes, but it can't trigger while the guard refuses findings.
`
        },
        {
            id: 'dash-activity',
            needs: 'music.dashboard',
            title: 'Recent Activity',
            lede: 'The dashboard has no dedicated activity feed — here is where recent events actually surface.',
            body: `
## Where recent events surface

The dashboard does not render an activity feed. Recent activity shows up in the bands that own it:

![Dashboard bands where recent activity surfaces, including alerts and listening history](dash-activity.jpg)

- **Alerts band** — exceptions that need a human (a service disconnected, a scan failed, etc.). Renders nothing while every core connection is healthy.
- **Active downloads** — downloads in progress, full-width, with live progress. Finished work moves to the history on the Active Downloads page.
- **Automations card** — recent and upcoming automation runs, in the sidebar.
- **Listening history** — what you've been playing, once history exists.

Stats and bands update in real time over WebSocket — no page refresh needed. For older history, check the application logs (see [Understanding Logs](#ts-logs)).
`
        },
        {
            id: 'dash-notifications',
            needs: 'everyone',
            title: 'Notifications',
            lede: 'The bell in the corner: what just happened, what is running, and whether anything needs you.',
            body: `
## The bell

The bell sits bottom right on every page. The red count is notes you have not seen; the small count under it is downloads in flight; a ring turns round it while a long job runs, and pointing at it says how many are running.

## The panel

- **Health** — a pill in the header counts what is down, what is a warning and what is fine. Click it for **System health**: one row per check, the worst first, with the facts of a healthy check as small labels. The **storage checks** really write, flush, read back, rename and delete a small hidden file in each music folder, and time it, so a network share that accepts writes but can't rename, or a slow or sleeping mount, shows up. They also say whether finished downloads move into the library instantly (one drive) or get copied (two drives: slower, and room for both while it runs).
- **Filters** — **All**, **Problems**, **Warnings**, **Done** and **Info**, each with how many it holds. A kind with nothing in it is not offered.
- **Running now** — a row for every long job (scans, automations, sync, imports, overlays, games indexing and catalog syncs, the library upgrade and the matching after it, the backup download) with its progress and a link to its page. Three show; the rest fold under "and N more running". **See all** opens Activity.
- **Needs you** — a job that is paused, or was stopped by a restart, with how long it ran. It waits for you to resume or cancel it in Activity; the bell does not ring for it. One does mark the bell: a library upgrade that failed, because downloads, sync and automations wait for it. Its row says why, and an admin gets **Retry now**.
- **Activity** — the list button in the header opens Activity (below). Its label says how many jobs are running.
- **New** — notes that arrived since you last closed the panel, marked with a dot. They stay new until you close it, then move under **Earlier today**, **Yesterday** or **Older**.
- **A note** — a file path is cut to the file's name in the sentence, with the whole path on its own line and **Copy path**. Three or more notes in a row that say the same thing about different things fold into one with "and N more like this". Point at a note to dismiss it.
- **Footer** — downloads in flight (click for the download manager), uptime and memory.

**Escape** closes the panel. The panel is filled from the server's journal when a page loads, so a reload does not empty it; the bin in the header clears the panel only.

## What a member sees

The panel is everyone's, but what the server is doing is the admin's. A member's panel holds their own notes, their own downloads, their own automations, their listening imports, and the library upgrade while it holds everybody up. Health, the footer (downloads across the server, uptime, memory), library scans, repair jobs, the wishlist run and the video jobs are not there, and the server refuses those feeds to a member too.

The dashboards follow the same line. A member's hero shows the size of their own library, and under it a **Browse library** button when they may open the Library page (and **Repair** when an admin gave them Tools). The media server's name and state, when it was last scanned, the database's size, the disk the video library takes, the scans, **Review downloads**, **Poster manager** and the alerts band (a server down, a Spotify ban) are the admin's. So is the **Spotify Rate Limited** window and the toasts around it: a member's searches fall back on their own, there is nothing for them to do about it.

## Activity

One place for every long job SoulSync runs, whichever page started it: indexing a games collection, syncing game catalogs, automations, library maintenance, downloads, library scans, the library upgrade, the video jobs (collection sync, artwork, cleanup, bulk edits, poster overlays) and the backup download. Open it from the bell: the list button in the header, or **See all** under Running now.

- **Running** — each job with what it is (its type), its collection or library, its state (running, queued, stopping), what it is doing now, when it started, how long it has run and how far along it is when it can say. **Open** goes to its page. Paused jobs and jobs stopped by a restart sit under **Needs you**, with how long they ran.
- **Recent** — what finished, failed or was cancelled in the last 7 days, with its summary (what it found, what went wrong). An automation shows its last run. Pick a kind of job to see only those. The server's own scheduled automations (like Clean Completed Downloads, every few minutes) are left out until an admin turns on **Show system**.
- **Pause, Resume, Cancel** — only on a job that can take them right now (a games index pauses at the next file and resumes from where it stopped; library maintenance, overlays and the backup download cancel), and only for whoever may change it. Cancel asks first.

Leaving a page, refreshing or opening another tab never loses a job or starts it again: Activity reads each job from the part of SoulSync that runs it. A refresh with Activity open opens it again. A games index cut off by a restart waits there, stopped by a restart, until you resume or cancel it.

A member sees their own jobs (their automations, their downloads) and the library upgrade; the server's other jobs, and the controls, are the admin's.

## Toasts

A note appears above the bell as it happens. Up to three stand at once, and the line along the bottom is the time left: it stops while you point at the toast. Problems stay about twice as long as good news. Click a toast to dismiss it.

## History

The clock button opens the journal the server keeps for your profile: search, the same filters with counts, days as headings, and **Load more**. The bin there clears the journal for good.
`
        },
        {
            id: 'dash-stats-deep',
            needs: 'music.stats',
            title: 'Stats in Depth',
            lede: 'Everything the Stats page measures — Listening analytics, Year in Listening, and Library health.',
            body: `
The **Stats** page has two tabs, **Listening** and **Library**, with the tab, range, and story kept in the URL (\`?tab=\`, \`?range=\`, \`?story=\`).

![Listening Stats page with play totals, activity chart, and top artists](dash-stats.jpg)

Listening data requires **Listening Stats** to be enabled in Settings → Discovery → Recommendations ("Collect listening stats from your media server") — it polls play history from your active media server (Plex, Jellyfin, or Navidrome).

## Header controls

- **Your Year** — opens the **Year in Listening** story (Listening tab only).
- **Range picker** (Listening tab only) — **7 Days**, **30 Days**, **12 Months**, **All Time**.
- **Sync now** — pulls the latest play history now; the line beside it reads "Last synced: …" or "Not synced yet". (In standalone mode this is replaced by the note "Standalone mode: manual sync unavailable".)
- **Last.fm and ListenBrainz** — each service you've configured shows its account, a status (**Checking settings…**, **Configure in Settings**, **Syncing…**, **Sync failed**, **Sync paused**, **Up to date**, **Ready to sync**), a **Sync now** / **Resume sync** / **Retry sync** link, and a progress bar while syncing. Hover the status for detail like "Last synced … · next check in …".
- **Import Spotify history**: brings in your Spotify streaming history from Spotify's privacy export. See below.

## Import your Spotify history

Ask Spotify for your data (Spotify account page → Privacy settings → Download your data). **Account data** arrives in a few days and covers the last year; **Extended streaming history** takes longer and covers every year you've used Spotify. Either works, and so does both.

On the Stats page click **Import Spotify history**, then drop the zip Spotify sent (or the \`StreamingHistory_music\`, \`Streaming_History_Audio\` or \`endsong\` json files inside it) and click **Import**.

- The file is read in your browser. Only music plays are sent to SoulSync, as plain rows (time, song, artist, album, Spotify track id). Nothing else in the export leaves your device.
- Left out: plays under 30 seconds, podcasts, audiobooks and videos, and anything you played in a Spotify **private session**.
- Each play lands in your own listening history as its own source, with its Spotify track id, so it matches the exact song in your library when the library knows that id (otherwise by title and artist).
- A play ListenBrainz or Last.fm already brought in (Spotify scrobbled it there) is linked to that play, not added twice. Importing the same export again adds nothing.
- **Count these plays in Stats and Your Year** is on by default. Turn it off to keep the history for your mixes and recommendations only: Daily Mixes, Repeat Rewind, Discover recommendations and stations still use it, while Stats, Your Year, the dashboard's week and the artist page leave it out. You can switch it later in the same window.
- When it's done you get a summary, e.g. "12,340 plays from 2015 to 2024, 3,100 artists, 9,800 matched to your library", plus what was left out.
- **Remove this import** takes every play it added back out. Plays from ListenBrainz or Last.fm stay.

The admin's import goes into the shared listening history. Anyone else's goes into their own: importing makes your listening history yours, like connecting your own ListenBrainz does, so your stats and mixes read it and nobody else's do. Who can see it follows **Share my listening** like the rest of your history. Importing needs **Listening stats** in the profile's permissions.

## Import your YouTube Music history

At [takeout.google.com](https://takeout.google.com), deselect everything, pick **YouTube and YouTube Music**, open its options and keep only **history**, and set the history format to **JSON**. Google emails a zip.

On the Stats page click **Import YouTube Music history**, then drop the zip (or the \`watch-history.json\` inside it, quicker for a big export) and click **Import**.

- The file is read in your browser. Only YouTube Music plays are sent (time, title, channel). Plain YouTube videos, searches and videos since removed stay on your device.
- Titles become a plain song and artist before matching: "Watched Schism" from "Tool - Topic" is Schism by Tool, and "Deftones - Change (Official Music Video)" on the band's own channel is Change by Deftones.
- Takeout doesn't record how long you listened, so every entry counts as a play.
- It works like the Spotify import otherwise: its own source in your own history, plays ListenBrainz or Last.fm already have are linked not doubled, the same **Count these plays in Stats and Your Year** switch (each import keeps its own), and **Remove this import** takes it back out without touching the Spotify import.

## Old plays from Jellyfin

Jellyfin only remembers when you last played a song. With its **Playback Reporting** plugin installed (Jellyfin dashboard → Plugins → Catalog), every play is written down, and SoulSync reads them on its own the next time it looks for plays. There is nothing to turn on here.

- Every play the plugin has comes in, also from before you had SoulSync, with the time it began and how long you listened. Plays under 30 seconds stay out.
- Everyone's plays go to the profile linked to their Jellyfin user. People without a profile stay out.
- A play your history already has, from Jellyfin, Last.fm, ListenBrainz or an import, isn't added twice.
- Old plays are never sent on to Last.fm or ListenBrainz.
- New plays come in an hour after they began, so a song you put on twice in a row counts twice.

Emby's plugin of the same name answers the same way, but nobody has tried it yet.

## Listening tab

Every section below follows the range picker:

- **The period, in a sentence** — the page opens on your most played artist's photo (click it for their page) beside one sentence: how many songs by how many artists for how long, the genre you played most, when you listen most, and how many of the days had music in them. Under it, five figures: **plays**, **listening time**, **artists**, **albums**, **tracks**, each with its change against the equivalent previous period ("up 12% vs previous 7 days"; nothing on All Time).
- **Listening activity** — plays over time as bars. Hover a bar for its day and count; click it for a **Listening Details** list of what you played ("Showing latest N plays").
- **When you listen** — a 7×24 weekday×hour heatmap. Click any cell for the plays in that slot. Under it: your **peak slot** (e.g. "Fri 8pm"), **day(s) in a row**, **longest streak**, and **busiest day**.
- **Top artists** — a shelf of portraits with plays, global listeners and a SoulID badge when one exists. An artist opens their page. **Show all** opens the rest.
- **Top albums** — a shelf of covers. A cover plays the album when it is in your library. **Show all** opens the rest.
- **Top tracks** — the top ten with covers and a play button (**Show all** for the rest); playing resolves against your library first, falling back to streaming search.
- **What you own and what you play** — per genre, a bar for its share of your plays over a bar for its share of your library, with the gap in points ("You play this more than you own it" / "You own this more than you play it"). The line under it names the genres you played most.
- **Recently played** — latest plays with play buttons and relative times ("5m ago").
- **Never played** — the biggest albums you own and have not started, with artist and track count.

No data yet? You'll see 📊 **"No Listening Data Yet"** — enable Listening Stats in Settings to start tracking.

## Your Year in Listening

**Your Year** opens a full-screen story (keyboard: ←/→/Space/Enter to move, Esc to close) with progress pips. Slides with no data are skipped automatically:

::: steps
1. **Opening** — "Your Year in Listening" with an artwork collage.
2. **Totals** — count-up of plays, listening time (minutes, or "N.N days"), artists, and days with music.
3. **Month by month** — a bar strip naming your loudest month and its top artist.
4. **Your number one** — hero portrait of your top artist, play count, and "Top artist in N of your M months."
5. **Top artists countdown** — ranked rows with art, name, plays.
6. **The albums you lived in** — up to 4 album cards; click one to play it.
7. **On repeat** — your top track with plays, first-played and most-recent dates.
8. **Your sound** — your top genre and its share of what you played, with the next four under it. Genres come from your library's artists.
9. **Discoveries** — up to 8 artists whose very first play in your history landed inside this year.
10. **Your longest streak** — the most days in a row with music, and when it ran.
11. **Your biggest day** — the day you played the most, how long, and who you played most that day.
12. **Every day of it** — a calendar of the whole year, one square a day, darker the more you played.
13. **When you listened** — the hour you press play most.
14. **Share card** — build a shareable year card: themes (midnight/ink/sunset/paper), layouts, up to 5 stats, toggleable runners-up and artwork.
:::

**Your soundtrack.** The story plays your most played songs of the year that you own, in full through the player, each one starting a third of the way in and fading into the next after about 40 seconds. It starts by itself only when nothing else is playing; otherwise press **Play your soundtrack** at the top. **Mute** silences it without stopping, and closing the story fades it out (a song you started yourself is left playing).

**Save your year as a playlist.** On the last slide, pick **Top 50** or **Top 100** and **Save as playlist**. It makes a playlist called **Your 2026** (the year of the story) under your playlists. Saving again updates the same playlist instead of making another one, and a renamed one keeps your name.

**Save video.** Next to Save image, **Save video** records the story as a short video ending on your card, in the card's size and theme. It records in real time (about half a minute), as mp4 where your browser can and webm otherwise, with your soundtrack in it when it's playing. With the soundtrack on, the scenes cut on its beat: the song's tempo comes from its BPM tag when it has one (else it's worked out in your browser), each scene lasts whole bars, and cuts land on bar lines. A song with no clear beat keeps the regular cuts.

**December.** From 1 December to 15 January the dashboard shows **Your 2026 is ready** with a button into the story, and you get one note in your notifications. Hide the banner with **×**; it stays hidden until next year. Each profile has its own.

The story counts the same plays as the rest of Stats: a private session never shows up in it.

## Library tab (not range-scoped)

- **Library Health**
  - **Format Breakdown** — stacked bar per audio format: FLAC (blue), MP3 (orange), Opus (purple), AAC (teal), OGG (yellow), WAV (pink), Other (gray).
  - **Unplayed Tracks** — count + percentage. **Total Duration** — summed library runtime. **Total Tracks** — count.
  - **Enrichment coverage** — per-service bars (Spotify, MusicBrainz, Deezer, Last.fm, iTunes, AudioDB, Genius, Tidal, Qobuz; JioSaavn and Bandcamp appear only with experimental features enabled).
- **Library Disk Usage** — big total plus per-format bars (format name in uppercase + bytes). The meta line reads **"N tracks measured (+M pending next Deep Scan)"** — tracks without a measured size are only filled in by a Deep Scan.

> [!NOTE]
> Disk usage has no per-folder or per-volume breakdown — the page shows totals and per-format sizes only.
- **Database Storage** — donut chart of DB tables with **Total Size** and a per-table legend.
`
        },
        {
            id: 'dash-downloads-deep',
            title: 'Active Downloads in Depth',
            lede: 'Batches, download clients, and the human review pipeline — approve, quarantine, or recover every file.',
            body: `
The **Active Downloads** page is poll-driven and has three views: **Downloads**, **Review** (labeled **Quarantine** when AcoustID isn't configured), and **Clients**.

![Active Downloads page with batches, live counts, and status filters](dash-downloads.jpg)

## Header

Live counts — **active**, **queued**, **failed**, **total** — with the active count showing combined speed + ETA.

- **Cancel All** (only while work is running) — cancelled tasks are added to the wishlist.
- **Clear finished** — completed downloads leave the list and the download history. Failed downloads and anything waiting in **Review** stay. Asks first.
- **Clear failed** (only when something failed) — failed, not-found and cancelled downloads leave the list. Nothing is retried. These rows live only in memory, so no history is touched.
- **Clear everything** — confirm dialog: "Remove ALL completed and failed downloads from the list and history? … This also clears unverified items from the verification queue. Your files stay in the library — only the download-history rows are removed."
- A failed row's **⋯** menu has **Remove from list**: that one row goes, nothing is retried. Rows of a batch that is still running stay until the batch ends, for all of these.

## Downloads view — batches

Downloads are grouped into **batches** — one triggered download job (album sync, playlist download, search result…). Live batches start expanded, finished ones folded. Each batch header shows artwork, the **batch name** (click to open the batch detail modal), source page, phase text, live ETA, a segmented progress bar, and per-batch actions: **filter icon** ("Show only this batch"), **"Download this batch next"** (re-prioritizes a queued batch), **"Cancel batch"** (✕, non-terminal batches only).

- In-flight and failed rows show in full; queued and done fold into one-line bucket summaries ("6 queued · next: …"), expandable.
- Old rows collapse into **"Earlier (N)"**; same-album history folds to one line; past 12 items a "Show N more" fold appears.
- **Recent History** fold with a **Download History** button for the full download+import history.

Status chips filter the view: **All / Active / Completed / Queued / Failed / Upgrades**. A quality upgrade (a download that replaces a file you already have) says so on its row: "Replacing MP3 320" while it's being found, "MP3 320 → FLAC" once the new file is in. **Upgrades** shows just those, whatever their status. On the artist page, a track whose upgrade is already on its way shows **↑ queued**, and the album's Upgrade button counts how many are queued.

## Clients tab — download-client management

Three sub-tabs, each with a live health pill (**checking… / connected / unreachable / not configured**) polled every 10s:

- 🎧 **Soulseek** (slskd) · 🧲 **Torrents** (qBittorrent / Transmission / Deluge / aria2) · 📰 **Usenet** (SABnzbd / NZBGet)

Clients are configured in **Settings** — an unconfigured client shows "nothing set up — configure a client in Settings and it shows up here". Rows carry a **SoulSync** chip (dispatched by SoulSync) or **external** chip (added outside SoulSync), and expand to a detail grid (state, size, speeds, ETA, seeders/peers/ratio, save path, hash, …).

- **Tracker**: a torrent row names the tracker it is on: the indexer SoulSync grabbed it from, or for anything else the tracker host your client reports (qBittorrent, Transmission, Deluge). Only the host is shown, never the announce link with your passkey.
- **Per-item controls** — pause/resume, **remove** ("Remove + delete files" vs "Remove only"), and for Soulseek transfers a cancel (✕) that cancels the transfer in slskd.
- **Toolbar** — name filter, state chips (downloading / queued / seeding / paused / stalled / completed / error / other, with counts), sort (client order, fastest first, most complete, name, largest), aggregate line ("N shown · ↓ 1.2 MB/s · ↑ 300 KB/s"), refresh, and a link opening the client's own web UI.
- **Add** — **+ add torrent** (paste a magnet link or .torrent URL) and **+ add nzb** (paste an .nzb URL).
- **Bulk** — **Pause all** / **Resume all** (respect the current filter); slskd-only **Clear completed** drops finished transfers from slskd's list, with a **downloads / uploads** view switch.

## Review tab — the human verification pipeline

Every downloaded file is verified by **AcoustID audio fingerprinting** against the expected track. Three outcomes:

### ⚠ Unverified
Imported files AcoustID could not hard-confirm (shown only when AcoustID is configured). Row badges explain why: **FORCE-IMPORTED** ("Accepted as best candidate after the retry budget was exhausted") or **ACOUSTID UNCONFIRMED** ("ambiguous / cross-script / no fingerprint match"). Expanding a row shows **Why flagged**, download source, quality, file, and download date.

Per-row actions: **▶ Play** (in the media player), **⇆ Compare** (finds the expected track on Soulseek/streaming and plays it for A/B comparison), **🔍 Audit** (full audit trail: lifecycle, embedded tags, lyrics), **✔ Approve** ("mark as human-verified — the AcoustID scanner will skip it"), **Wrong song** (deletes the file, skips that source next time, puts the song you asked for back on the wishlist and opens Interactive Search on it so you can pick the right one; close it and the wishlist keeps looking), **🗑 Delete** (wrong file: delete from disk, remove the entry, and skip that source next time).

Bulk: **✔ Approve all**, **🧹 Clean orphaned** (removes dead log rows whose file no longer exists — never deletes a file), **🗑 Delete all**, plus checkbox multi-select.

> [!TIP]
> Approve means "I listened, it's the right track" — the file is marked human-verified and nothing flags it again.

New and small releases often aren't in AcoustID at all. If you'd rather not approve those by hand, turn on **Approve songs AcoustID doesn't know** (Settings → Connections → AcoustID, off by default): a file AcoustID has no entry for skips this list when the MusicBrainz ID in its tags is the song's and its length is within 3 seconds. It shows as **Matched by ID**. A mismatch or an unclear answer still waits here.

### 🛡 Quarantine
Files that **failed** verification and were **not** imported. With **Only allow AcoustID-verified tracks** on, a file also waits here while AcoustID can't be asked about it (an outage, a rate limit): the next wishlist run checks that same file again instead of downloading the song a second time, or you approve it yourself. Trigger badges: **DURATION / INTEGRITY**, **ACOUSTID MISMATCH**, **ACOUSTID UNVERIFIED**, **BIT DEPTH FILTER**. Alternative rejected candidates for the same track fold behind "▾ N more"; **🗑 Delete all N** clears a whole candidate group. The ⋯ menu also deletes one kind at a time (in your library, not confirmed, failed integrity check, AcoustID mismatch, bit depth filter), each with its count, so you can clear the noise before going through the rest.

Per-row: Play, Compare, Audit, **✔ Approve** (re-imports this exact file into the library, marked human-verified — nothing is renamed), **⤴ Recover** (legacy sidecars without embedded context go back to Staging for manual import), **🗑 Delete** (permanent).

When your library has the song by now, **Approve** shows both copies (quality, length, size) and asks: **Replace it** (the old file goes to the deleted files), **Keep both**, or Cancel. **Approve all** doesn't ask: a better copy replaces the one you have, and one that isn't better stays in Quarantine.

Quarantine clears itself of noise:

- **Near-misses**: when a track's later candidate downloads fine, the files it quarantined on the way leave Review on their own. They go to the 🗑 Deleted recycle bin as "Near-miss, cleared from Review", so **↩ Restore** puts one back in Review. Turn it off with **Clear near-misses once the track downloads** in Settings > Downloads > Retry Logic.
- **The same file from someone else**: a Soulseek file that was the wrong length or the wrong song isn't downloaded again from another user who shares it. That counts for this song only, and **Approve** lets its copies back in. A file you pick by hand is always downloaded.
- **Automatic quality upgrades** never send anything to Review: if no candidate verifies, the file you already have stays and the rejected ones go to the recycle bin. An upgrade you start yourself still lands in Review like any download.
- **Auto-reject old items** (off by default): set **Auto-reject Review items older than (days)** in the same place and older entries move to the recycle bin as "Review item expired".

> [!TIP]
> Lots of **DURATION** quarantines that turn out to be the right song? Raise **Duration tolerance** in Settings > Library > Post-Processing so future downloads with the same small drift go straight through.

### 🗑 Deleted — the recycle bin
Files removed by repair tools and the duplicate cleaner land here instead of dying, hidden from media servers. Source chips: "Repair tool", "Duplicate cleaner", "Stalled album download". Per row: **↩ Restore** (back to where it was removed from) or **🗑 Delete permanently**.

Retention: **"keep deleted files:"** — keep forever, or auto-delete after 7 / 14 / 30 / 90 days. Bulk: **↩ Restore all**, **🗑 Empty bin**.
`
        },
        {
            id: 'dash-api-monitor',
            title: 'API Rate Monitor',
            lede: 'Live per-service API usage gauges, the limits behind them, and 24-hour call history.',
            body: `
Enrichment workers call third-party metadata APIs, and every call is tracked per service. Open a worker's rate graph from the **Manage Workers** modal — the **📈 API Graph** button ("24-hour API call history") on any worker.

![API rate monitor gauge showing a service's call rate against its limit](dash-api-monitor.jpg)

> [!NOTE]
> The old equalizer-bar grid that used to live in the Services card is retired. Rate graphs now open per-worker from the Manage Workers modal — the gauge registries and the rate detail modal in \`api-monitor.js\` are the surviving live code.

## What a gauge shows

Each gauge is one of 12 services. Bar height = **current rate ÷ limit**, where current rate is calls-per-minute over a rolling 60-second window. The detail modal header reads **"N calls/min — limit M/min"**.

Clicking a gauge opens the **rate detail modal**:

- **24-Hour Call History** — minute-bucketed canvas chart with a red limit line (data from the API rate-monitor history endpoint; 24h of history persists to \`database/api_call_history.json\`).
- **Per-Endpoint Breakdown** (Spotify only) — refreshed every second.

## When a service is down

A service that keeps failing (can't be reached, times out, or answers with server errors, five times in a row) is **paused** for a while, so nothing waits on it. The rate detail modal and the worker in **Manage Workers** then say "paused until ..." and why, with a **Resume** button. One call goes through when the pause ends, and the service unpauses when that works; otherwise the pause doubles, up to 15 minutes. 4xx answers and rate limits never count. Every service's state, gauge or not, is under [Settings → System → Tasks](#set-tasks).

## The limits

These are **self-imposed throttle ceilings** derived from each client's minimum API interval — not the providers' official published quotas:

| Service | Gauge label | Limit/min |
|---------|-------------|-----------|
| Spotify | Spotify | 171 |
| Apple Music | Apple Music | 20 |
| Deezer | Deezer | 480 |
| JioSaavn | JioSaavn | 60 |
| Last.fm | Last.fm | 30 |
| Genius | Genius | 30 |
| MusicBrainz | MusicBrainz | 60 |
| AudioDB | AudioDB | 30 |
| Tidal | Tidal | 120 |
| Qobuz | Qobuz | 60 |
| Discogs | Discogs | 60 |
| Amazon Music | Amazon Music | 120 |

The tracker also logs rate-limit **events** (bans, peaks, escalations — last 200 kept).

> [!NOTE]
> **JioSaavn**'s gauge only appears with experimental features enabled. **Similar Artists** and **Bandcamp** have no rate gauge even though the backend tracks a Bandcamp limit.
`
        },
        {
            id: 'dash-tool-config-migration',
            title: 'Config Migration',
            lede: 'Export every setting as one JSON file to move installs — or import one here.',
            body: `
**Settings > System > Backups** has a **Settings only** card: every setting of every side as one JSON file, to set up a new install the same way. **Export or import settings** opens the window below. **Admin only.**

![Config Migration modal for exporting or importing every setting as one JSON file](dash-config-migration.jpg)

## Export tab

Shows the bundle JSON in a preview pane, with:

- **Include credentials** (checkbox, off by default) — "Embed real API keys/tokens/passwords. The file becomes plaintext credentials — keep it private." Checking it pops a destructive confirm ("Include credentials? — The exported file will contain your real API keys, tokens and passwords in plain text…").
- **Copy JSON** and **Save .json** — saves \`soulsync-config-<stamp>[-with-secrets].json\`.

The footer shows the section counts (\`<N> music sections\`, \`<N> video settings\`) and whether credentials are included (yellow) or redacted. Without them the file is safe to send to somebody: every key, password, token and sign-in of the music and the video side stays out of it, and so does a list that has one in it (a notification, for example).

## Import tab

"Paste a config bundle exported from another install, or pick the .json file. Your existing credentials are never overwritten by a redacted export."

::: steps
1. Pick the \`.json\` file or paste the bundle JSON into the textarea.
2. Click **Import this config** and confirm ("Import this config? — This overwrites your current settings for both sides with the imported ones. A restart is recommended afterward.").
3. Restart SoulSync to apply everywhere.
:::

A secrets-redacted bundle never blanks your existing credentials — each setting is guarded so only present values overwrite.
`
        },
        {
            id: 'dash-tool-manual-match',
            title: 'Manual Library Match',
            lede: 'Link wishlist and playlist source tracks to library tracks you already own.',
            body: `
The **Manual Library Match** card ("Map wishlist and playlist source tracks to library tracks you already own") stops SoulSync re-downloading things you already have. Open it with **Open Library Match** (it can also launch prefilled from sync-history rows).

![Manual Library Match modal with source track and library track search panels](dash-manual-match.jpg)

## The modal

Two side-by-side search panels:

- **Source Track** (📋) — "Search wishlist & sync history…" Rows show title, artist · album, and a context/source badge.
- **Library Track** (🎵) — "Search your library…" Rows show title, artist · album, filename + bitrate.

::: steps
1. Search and select one row in **each** panel.
2. **Save Match** enables once both are selected — click it ("Saving…" → "Saved!").
3. **Cancel** closes without saving.
:::

## Existing Matches

Below the panels, the **Existing Matches** section lists every saved link (Source Track | Library Track | Source) with a ✕ **Remove match** button per row.

Matches store the library file's path, so they re-resolve after rescans — and deleting a match is scoped to your current profile (matches saved under another profile can't be removed by you).
`
        },
        {
            id: 'dash-tool-reconcile-ids',
            title: 'Reconcile IDs',
            lede: 'Import provider IDs already embedded in your files into the database.',
            body: `
The **Import IDs from File Tags** card ("Read provider IDs (Spotify, MusicBrainz, iTunes, Deezer…) already embedded in your files and fill them into the database — lets enrichment workers skip redundant API lookups. Only fills blanks; never overwrites an existing match.").

![Reconcile IDs card reading provider IDs embedded in file tags](dash-reconcile.jpg)

Card stats: **IDs Filled** / **Rows Updated** / **Conflicts** / **Unreadable**.

## What it reconciles

Embedded tag → database column pairs for **Spotify**, **iTunes**, **Deezer**, **JioSaavn**, **Tidal**, **AudioDB**, **Genius** (track/album/artist where applicable), **MusicBrainz** (album + artist only — the recording/track MBID is deliberately skipped), and **Last.fm** (track URL only).

Rules: each file is read once, read-only — nothing is written back to disk. Only blank columns are filled; a tag that disagrees with a stored ID is counted as a **conflict** and skipped; files whose tags can't be parsed count as **unreadable**.

## Running it

::: steps
1. Click **Scan Library** and confirm ("Scan every library file for embedded provider IDs and fill any that are missing in the database? Each file is read once. Existing matches are never overwritten. This can take a while on large libraries.").
2. Watch progress: "Scanning: \<filename\>" and "N / M files scanned (P%)".
3. Completion toast: "Tag import complete — N IDs filled[, M conflicts skipped]".
:::

The button shows **Starting…** then **Scanning…** (disabled while busy) — there is no stop button, and a second run while one is active is rejected. No admin gate.
`
        },
        {
            id: 'dash-tool-filled-tags',
            title: 'Filled Tags',
            lede: 'The blank tags SoulSync filled from your library on its own, and how to undo them.',
            body: `
When the library learns something after a download (enrichment finds a genre, a media server sync brings a year, an edition gives a track total), the file's tags don't change by themselves. With **Fill empty tags automatically** on (Settings → Library → Post-Processing), SoulSync writes it into the tags the file left blank, so you don't get a Library Re-tag finding per file to apply.

| Setting | What it writes |
|---|---|
| **Fill empty tags only** (the default while post-processing writes tags) | A tag that is blank in the file and known to the library: title, artist, album artist, album, year, genre, BPM, track and disc numbers and totals, the ISRC, and the IDs of the sources it is matched to (Spotify, Deezer, iTunes, MusicBrainz and the others). The switches under **Tag embedding** decide which IDs and whether the ISRC go in. A BPM of 0 counts as blank. A cover only when the file has none and the album already has one in your library. A tag the file has is never replaced |
| **Fill and update** | Also replaces tags that differ from the library, the same write as applying the finding. A genre or year difference stays alone unless **Flag genre differences** / **Flag year differences** is on |
| **Off** | Nothing. Blanks are filed as Library Re-tag findings, as before. An import does not fill blanks either |

With post-processing off, nothing is filled whatever the setting says.

**When it runs.** The Library Re-tag job fills while it compares, and files a finding only for what is left. Between jobs, the repair worker works through the open tag findings in small batches every ten minutes, never while a job or a library scan is running. **Fill Now** on the card starts a pass right away.

**What it leaves alone** (the finding stays for you): hand-tagged files and every file of their album, albums or artists locked for tags, files in the download, staging, torrent or usenet download folders (where a seeding torrent's data lives), files changed in the last ten minutes or being written by something else, files SoulSync can't write (a read-only mount), findings you dismissed, and any write whose audio check fails (then nothing is written at all).

**No loops.** SoulSync fills a tag in a file at most once. If you or another tagger clears it afterwards, it stays cleared; if you change it, your value stays.

## The card

The **Filled Tags** card (Tools → Metadata & Cache, admins only) shows how many tags were filled this week and the setting. Each run is listed (on its own, or a Library Re-tag run): **Show** lists its files with every tag before and after, **Undo** on a file or on the run puts the blanks back. A tag that was changed since the fill keeps its new value, and a cover the fill added is taken out again. What you undo is never filled again: it comes back as a Library Re-tag finding for you to decide. The Re-tag job's own **Auto apply** writes are listed and undone here too.
`
        },
        {
            id: 'dash-tool-file-locations',
            title: 'Update File Locations',
            lede: 'Moved your music library folder? Point the library at where the files are now.',
            body: `
The **Update File Locations** card (Tools → Database & Scanning, admins only) is for after you move the music library folder, for example from \`/app/Transfer\` to \`/music\` in Settings and in your docker-compose mount. Files keep playing after a move, but the library still names the old folder in the File column, Edit Track, findings and rename previews until this runs.

::: steps
1. Click **Check Locations**. Every record is read, nothing is written. The card lists each folder that moved with a count, like "12,340 files: /app/Transfer → /music", and what it would leave alone and why.
2. Untick any folder pair you don't want, then click **Update N files** and confirm. It runs in the background with a progress bar and a **Stop** button; a stopped run picks up where it left off next time.
3. Every run is listed under the buttons with an **Undo**.
:::

## What gets updated

A record moves only when its file is not where it says, the file is found in exactly one place by the same path under one of your library folders (the music library folder or a music path under Settings → Library → Folders, never the download folder), and it is the same size the library recorded. Anything else is left alone: not found anywhere, found in two places, a different size, no size recorded, or a path some other record already holds. Files are never moved or touched, and the path your media server reports for a file is never changed.

> [!NOTE]
> A library scan (Refresh & Scan, Full Refresh, Deep Scan) does the same on its own, with one more rule: the old folder has to be gone or empty. If it still has files in it, the scan leaves the records for you to check here. Those runs show up on the card too and can be undone the same way.
`
        },
        {
            id: 'dash-tool-removed-folders',
            title: 'Removed Library Folders',
            lede: 'Took a music folder out on purpose? Mark the songs that were only there as missing.',
            body: `
When a music folder goes away, SoulSync can't tell a folder you removed from a drive that's unplugged, so it keeps every song under it as owned and never marks them missing by itself. The **Removed Library Folders** card (Tools → Database & Scanning, admins only) is how you tell it the folder is gone on purpose.

Removing a folder from **Additional music libraries** in Settings → Library asks the same thing right away: **Keep as is** changes nothing, **Check folder** saves Settings and runs the check below. The card is for folders removed before that, or when you said keep and changed your mind.

::: steps
1. Click **Find Removed Folders**. It lists folders your library's records still point into that aren't in Settings any more and aren't on disk, with how many files and songs are under each.
2. Click **Check** on one. It counts the files that are still there (left alone), the ones that can't be found, the songs that have a copy in your other libraries, and the wanted songs that would be looked for again.
3. Confirm with **Mark N files missing**. Each file is checked again first: a file that's there stays, one that moved into another library folder is followed, a song with one clear copy elsewhere is joined to that copy (plays, ratings and playlists stay), and only the rest is marked missing. Wanted songs with no copy go back on the Wishlist the normal way.
:::

Nothing on disk is touched, and playlists, history and monitoring stay as they are. A folder still in Settings is never checked, and nothing under another library folder is ever counted, so a share that's only unplugged stays safe. If **Download again when deleted outside SoulSync** is off, the songs marked missing stop being wanted instead, and the check says how many.
`
        },
        {
            id: 'dash-tool-media-scan',
            title: 'Media Server Scan',
            lede: 'Manually trigger a Plex library scan for your music.',
            body: `
The **Media Server Scan** card ("Manually trigger Plex media library scan for music") has one button: **📡 Scan Library**. Card stats: **Last Scan** / **Status**.

![Media Server Scan card with last scan time and status](dash-media-scan.jpg)

> [!NOTE]
> The card only appears when your active media server is **Plex**. Jellyfin and Navidrome detect new files in real time, so no manual scan is offered for them.

## What happens when you click

::: steps
1. **Requesting scan…** — the request goes out.
2. **Scan scheduled…** — the backend schedules it with a delay (default 60s); you'll see a countdown, "Starting scan in Ns…".
3. **📡 Media scan started** — the card polls scan status every 2 seconds (up to 5 minutes) while the phase reads "Media server scanning…".
4. **✅ Media scan completed** — phase returns to idle.
:::

Progress also follows live websocket frames — only a genuine scanning → idle transition counts as completion.

After the scan, SoulSync updates its own database automatically via the **Auto-Update Database After Scan** system automation. No admin gate.
`
        },
        {
            id: 'dash-tool-duplicate-cleaner',
            title: 'Duplicate Cleaner',
            lede: 'One-click automatic duplicate removal — best copy wins, losers go to the recycle bin.',
            body: `
The **Duplicate Cleaner** card ("Detect and remove duplicate tracks in your music library folder") is fully automatic — **there are no review or keep options on the card; removal happens on click**. Card stats: **Files Scanned** / **Duplicates Found** / **Deleted** / **Space Freed**.

![Duplicate Cleaner card with files scanned, duplicates found, and space freed](dash-duplicates.jpg)

## How it decides

It scans your music library folder and groups audio files (FLAC, MP3, M4A, AAC, Opus, OGG, OGA, WAV, APE, WavPack, WMA, ALAC, AIFF, DSF, DFF) by **same directory + same filename ignoring extension**.

- **Keep rule:** best format wins — FLAC/lossless tier > OPUS/OGG > M4A/AAC > MP3/WMA; same-format ties broken by **larger file size**.
- **Losers are moved, not deleted** — into a \`.deleted/\` folder inside your music library folder with relative paths preserved, recorded in the deleted-files quarantine so they can be restored and aged by your retention policy (see the 🗑 Deleted view on [Active Downloads](#dash-downloads-deep)).

Protected from ever being flagged: intentionally created **lossy companions** (the lossy-copy feature's same-stem MP3/Opus/M4A next to a lossless source), the \`.deleted\` quarantine itself, and the atomic-publish staging tree (which holds half-downloaded albums — a textbook false duplicate).

## Running it

::: steps
1. Click **Clean Duplicates** (the button shows **Starting…**, then **Stop Cleaning** while running — a second start is rejected with "A scan is already in progress").
2. Watch the stats climb as it works.
3. Completion toast: "Cleaning complete! N files removed, X freed".
:::

> [!TIP]
> Want per-file decisions instead? The Library Maintenance findings surface offers a per-finding duplicate fix where you pick which track to keep — that's the review UI; this card is the one-click automatic version.
`
        },
        {
            id: 'dash-tool-db-updater',
            title: 'Database Updater',
            lede: 'Rebuild SoulSync’s database from your media server — incremental, full, or deep.',
            body: `
The **\<Server\> Database Updater** card (e.g. "Plex Database Updater") shows **Last Full Refresh** (date or "Never") plus stats: **Artists** / **Albums** / **Tracks** / **Size (MB)**. Starting or stopping a run **requires admin**.

![Database Updater card with library counts and the three update modes](dash-db-updater.jpg)

## The three modes

Pick from the update-type select, then click **Update Database** (the button stays as **Stop Update** while running — even during "Starting…" so a wedged start is cancellable):

- **Incremental Update** (default) — only what is new since the last update. Fast. With a media server it reads what the server added recently. On Jellyfin it also reads every song that changed there since the last update, because a renamed or moved file is a new song to Jellyfin; the first of these updates looks at your whole library once. With SoulSync Standalone it walks your music folders and adds the files the library doesn't know yet.
- **Full Refresh** — confirm dialog: "A full refresh re-reads your whole library and updates what changed. Nothing is cleared first. It can take a long time." With Standalone it also re-reads every known file's tags and quality.
- **Deep Scan** — confirm dialog: "A deep scan re-checks every track in your library… Catches what the regular scans missed · Removes tracks that are no longer there · Preserves all existing metadata and enrichment data." With a media server it adds tracks that were missed and removes ones the server no longer has. With Standalone it adds the files in your music folder the library doesn't know and records the ones that have gone missing, without re-reading every file's tags. (If you turned off "Music Library is my permanent library", files it doesn't know go to the Import folder to be matched instead.)

With Standalone, all three read **every** music folder: the main one, the extra music folders in Settings, and each profile's own library folder. A library on more than one drive is one library. A folder that can't be reached is skipped and the scan says so; nothing in it is marked missing.

Progress shows phase text plus "N / M artists (P%)"; the card stats refresh when the run lands.
`
        },
        {
            id: 'dash-tool-blacklist',
            title: 'Download Blacklist',
            lede: 'Blocked download sources that will never be used again.',
            body: `
The **Download Blacklist** card ("Blocked sources that won't be used for future downloads") holds a **per-profile** list of download sources — Soulseek users or service backends — excluded from all future download matching. Card stat: **Blocked: N**. Open it with **View Blacklist**.

![Download Blacklist card and its blocked sources list](dash-blacklist.jpg)

## How sources get blacklisted

From the **Source Info (ℹ) button on tracks in the enhanced library view** — blacklist a source that keeps delivering bad files and SoulSync will skip it in every future download.

## The modal

Lists up to 200 entries. Each row shows:

- A service icon (Soulseek 🔍, YouTube ▶️, Tidal 🌊, Qobuz 🎵, HiFi 🎧, Deezer 💜)
- Track as "artist — title"
- The blocked filename (basename shown, full path on hover) and "from \<username\>" for Soulseek entries
- A relative "ago" timestamp
- **✕ Remove** — confirm ("Remove from Blacklist — Allow this source to be used for downloads again?") lifts the block and refreshes the count.

Empty state: "No blocked sources. Sources can be blacklisted from the Source Info (ℹ) button on tracks in the enhanced library view." No admin gate.
`
        },
        {
            id: 'dash-tool-metadata-cache',
            title: 'Metadata Cache',
            lede: 'Browse, inspect, and clear the cached API responses behind enrichment.',
            body: `
The **Metadata Cache** card ("Cached API responses from Spotify & iTunes") shows stats for **Artists** / **Albums** / **Tracks** / **Hits** — summed over first-party sources only (Spotify + iTunes + Deezer + Beatport). Discogs and MusicBrainz are deliberately excluded here and appear only in Cache Health.

Expired Deezer and iTunes artists, albums and songs are served from the cache at once and renewed in the background (one at a time, gently), so a page never waits on the provider for something it already knows. Far past its time (four times its lifetime) an entry is fetched fresh as before, and Cache Maintenance keeps renewable entries that long. Spotify entries are never renewed in the background.

![Metadata Cache browser with cached artists, albums, and tracks by source](dash-metadata-cache.jpg)

## Browse Cache

The **Metadata Cache Browser** modal:

- **Stats pills** — Spotify, iTunes, Deezer, Beatport, MusicBrainz, Discogs, **Total Hits**, **Searches**.
- **Tabs:** Artists / Albums / Tracks. Filters: search box ("Filter cached metadata…"), source filter, sort (Recently Accessed / Recently Updated / Recently Added / Most Accessed / Name A-Z). 48 results per page with numbered pagination.
- Cards show image, name, genres/popularity (artists) · year·tracks·type (albums) · album·duration (tracks), source badge, and "cache age · hits×".

Clicking a card opens **Entity Detail**: hero with image/badges, a Details table of entity-specific fields, **Cache Metadata** (Cached At, Last Accessed, Access Count, TTL), and collapsible **"Show Raw JSON"** with the raw API response.

## Clear ▾

Per-source and nuclear options, each with a confirm dialog — **clearing requires admin** (stats and browsing do not):

- Clear Spotify / iTunes / Deezer / Beatport / MusicBrainz / Discogs
- **Clear Failed MB Only** — drops just the failed MusicBrainz lookups
- **Clear All** — "Clear ALL cached metadata? This removes every cached API response — lookups will have to be made again."

## Cache Health

**Cache Health** opens the status modal:

- **Verdict banner** — "Cache is healthy" (✓) / "Minor issues detected" (⚠) / "Cleanup recommended" (✕).
- **Count cards** — Total Entities, Search Results, **Junk Entries** (empty/placeholder names), **Failed MB Lookups** (clickable → opens the Failed MusicBrainz Lookups modal).
- **By Source** bars, **By Type** pills (artists/albums/tracks), **Metrics** (Average Age, Total Cache Hits, Expiring in 24h, Expiring in 7 days).
- **Clean up now** — runs the \`cache_evictor\` repair job in the background. The modal also notes the **Cache Maintenance** job clears these automatically (every 6h by default) and flags if it's switched off. It works during a library upgrade too (it never touches your library); the database tidy-up part of it waits for the next run after the upgrade.

### Failed MusicBrainz Lookups

Tabs All/Artists/Albums/Tracks with counts, "Filter by name…" search, **Clear All Failed** ("They will be retried on the next enrichment run."), and per row: **Search MB** (opens a MusicBrainz search — pick a scored result to attach it) and **Remove**. 50 rows per page.

> [!TIP]
> Cached entities expire after 30 days (search mappings after 7 days) and expired entries are auto-cleaned. Cached data keeps serving even during a Spotify rate-limit ban.
`
        },
        {
            id: 'dash-tool-discovery-pool',
            title: 'Discovery Pool',
            lede: 'See how mirrored-playlist tracks were matched — and fix the failures.',
            body: `
The **Discovery Pool** card ("View and fix matched/failed discovery results across all mirrored playlists") records how tracks in **mirrored playlists** (synced from external sources like YouTube/Spotify) were matched — "discovered" — to metadata providers. Card stats: **Matched:** / **Failed:**. Open it with **Open Discovery Pool**.

![Discovery Pool modal listing matched and failed mirrored-playlist tracks](dash-discovery-pool.jpg)

## The modal

Header shows **N Matched**, **N Failed**, and a playlist filter (All Playlists + each mirrored playlist). Two lists:

- ⚠ **Failed Tracks** ("N tracks need attention") — each row shows track name, artist, playlist badge, and **Fix Match**. The **Fix Track Match** sub-modal shows the original track with editable track/artist inputs and a **Search** button (auto-searches on open); clicking a result asks "Match to '\<name\>' by \<artists\>?" to confirm.
- ✓ **Matched Tracks** ("N cached matches") — original title → matched name with provider, a **confidence badge** (green ≥80%, amber ≥70, red below), use count (N×), **Rematch** (same search UI), and ✕ to remove the cached match ("Remove this cached match? The track will be re-discovered fresh next time.").

A "Filter tracks…" search box and ← Back navigation round it out; closing the modal refreshes the card counters. No admin gate.

> [!NOTE]
> The related **Wing It Pool** (same modal family) lists tracks Wing It auto-matched on an unverified best-effort guess — they count as "discovered", so the Discovery Pool hides them. Its modal shows "N guesses to review" / "N resolved manually" with the same Fix/Re-match flow. It has no launcher card on the Tools page.
`
        },
        {
            id: 'dash-tool-metadata-updater',
            title: 'Metadata Updater',
            lede: 'Re-check your artists against every enrichment service and push fresh art to your server.',
            body: `
The **\<Server\> Metadata Updater** card (e.g. "Plex Metadata Updater") is shown for **Plex and Jellyfin only** — hidden for anything else. It re-checks your library's artists against all connected enrichment services and pushes the results to your media server:

![Metadata Updater card pushing fresh artist art and metadata to the media server](dash-metadata-updater.jpg)

- **Artist photo**: a big square photo for artists without one. With **Photos: HD first** (the default): fanart.tv, then TheAudioDB, then Deezer, with Spotify's 640px photo as the last resort. With **Photos: Spotify first**: Spotify's photo, with the HD sources as the fallback.
- **Artist background**: the wide picture Plexamp and the Plex web app (and Jellyfin's backdrop) show behind an artist page, for artists without one. From fanart.tv, then TheAudioDB.
- Genres from your library, and on Plex, album art.
- **Biography** (Plex only): an artist with an empty summary gets the Last.fm bio your library already has. A summary with any text in it is left alone.

Pictures are tied to the artist by its MusicBrainz or Deezer id (TheAudioDB only by MusicBrainz id, never by a name alone), so a namesake's photo never lands on the wrong artist, and art the server already has is never replaced. fanart.tv needs a free key: **Settings → Connections → fanart.tv** (the video side's fanart.tv key is used when that's empty). Spotify is optional.

## Controls

- **Refresh interval** select — **6 months** / **3 months** / **1 month** (default) / **2 weeks** / **1 week** / **Full refresh**. Only artists whose metadata is older than the interval are processed (**Full refresh** = everyone); manually-ignored artists are always skipped. Disabled while running.
- **Photos** select — **HD first** / **Spotify first**: which source an artist's photo comes from first, the other being the fallback. Remembered between runs.
- **Begin Update** → **Stop Update** while running → **Stopping…** while it winds down.

## What it updates

Progress shows "Current Artist: \<name\>" and "N / M artists (P%)"; when done: "Completed: N processed, X successful, Y failed".

Per artist it refreshes: profile **photos** (uploaded to Plex/Jellyfin for artists lacking them), genres, descriptions; album **cover art**, labels, release info; track **ISRCs**, explicit flags, external IDs; and service match status. Each enrichment worker only runs if its service is authenticated. No admin gate — but if the active server has no usable client, the start is rejected.
`
        },
    ]
});
