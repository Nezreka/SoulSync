# Video: movies, TV & YouTube

A complete video side with its own database, pages and pipeline. Switch sides from the header. Each profile can be given music, video, or both.

## Video dashboard

- The music dashboard's layout on video: a greeting with your library's size, a scan strip, and the video enrichment workers on their own orb stage.
- **Next up**: the calendar's billboard for what airs next, each episode with its state.
- **Continue watching**, **Downloading now** (only while something is), and **Recently added** with Movies / Shows tabs.
- **This week** in the rail: how many of the episodes that aired this week you have, a meter by state, when auto-wishlist last ran, and one button to wishlist what's missing.
- **Up next** video automations, watchlist and wishlist counts, and issue / findings tiles that only appear when something needs you.

## Video library

- Movies, shows and YouTube channels from **Plex**, **Jellyfin**, or **SoulSync Standalone**, which scans your folders itself (titles from .nfo files, folder tags, names and a file hash, editions read, folders watched for changes). Incremental, full and deep scans, per-title sync, and a path resolver for mismatched Docker / NAS mounts.
- **Plex and Jellyfin as one library** (off by default): the same file is linked across both and watched state goes both ways.
- A download is in the library the moment it lands, with no wait on a server scan.
- **15 enrichment workers** fill in ratings, artwork, subtitles, anime data, streaming availability and more.
- **Bulk edit & field locks**: edits are written to SoulSync and pushed to your server, and locked fields are never overwritten by enrichment.
- **Titles shown as** your server's, the original one, or a country's (Settings, Library, Naming): the library sorts by the name it shows and search finds a title by its original or local name too. Files and searches keep the server's title.

<details>
<summary><b>The 15 enrichment workers</b></summary>

<br>

| Worker | Adds |
|---|---|
| **TMDB**, **TVDB** | Core metadata, seasons and episodes. TVDB also fills a show's missing IMDb and TMDB ids from the ids it links the series to |
| **OMDb** | IMDb, Rotten Tomatoes and Metacritic ratings |
| **fanart.tv** | Artwork |
| **OpenSubtitles** | Subtitles |
| **Trakt**, **TVmaze** | Ratings and schedules |
| **AniList** | Anime, linked by id through the anime-lists map: romaji and English names in release searches, score, studio, next episode, and the season split for anime TMDB lumps into one season (no TVDB key needed) |
| **Wikidata** | Cross-references |
| **SponsorBlock**, **DeArrow**, **Return YouTube Dislike** | YouTube extras |
| **Streaming** | Where to watch |
| **Mediastinger** | Credits scenes |
| **Awards** | Awards |

Plus a background YouTube upload-date enricher.

</details>

## Detail pages

- Trailer-backed heroes with one primary action (Play / Resume on your server, else Get) and everything else in one More menu.
- Every rating, cast and crew, where to watch, collections and acquisition history.
- Four season views, and season tools: grab, search, wishlist, monitor.
- **Play in SoulSync's player** from the manager: owned movies and shows get a **Play / Resume** button on Discover, Search and Library grid cards (on hover or keyboard focus) and on their detail pages; a show plays what's up next, a season its first unwatched episode, an episode itself. Only for titles with a file your profile may watch.
- **Your library** on every movie and show: each copy you own with its quality, codecs, audio languages, size, folder and subtitles (beside it or inside it), whether its name matches your template, and file actions (rename to template, delete to the recycle bin). Shows get every season with counts, size, a resolution mix and a monitored switch, plus the folders a show is split across.
- **Fix match** that sticks: re-point a title to the right TMDB entry and scans can't switch it back.
- Person, studio, channel and playlist pages.

## Finding things

- **Search**: enhanced search across movies, shows, people, studios and channels, raw release search across slskd, Prowlarr indexers and more, and a live **Fresh Releases** board.
- **Discover**: TMDB-powered and personal. Recommended for you, "finish your collection", charts, streaming services, moods and world cinema, and a full browse filter.
- **TV Calendar**: week, agenda and month views.
  - Every episode says where it stands: in library, downloading, wanted, failed, missing, auto-grabs on air. Movies show cinema and home release dates.
  - Aired episodes are wishlisted on their own every few hours, each once, and the page says when that last ran.
  - A per-profile **iCal feed** for your phone, readable without signing in.

## Getting things

- **Watchlist → wishlist → download**: follow shows, people, studios and YouTube channels, with back-catalog policies.
- **Wishlist**: Movies, TV and YouTube tabs, the same design as the music one. It retries with backoff and groups what's stuck by cause: found but refused by your rules, nothing found, couldn't search, or not posted yet. Open a title to see every release the last search judged and why each was refused. Each wished movie or episode gets 5 downloads, waits longer after each one and never grabs the same release twice; a finished download whose import failed is imported again instead of grabbed again, and a run of grabs too fast pauses them with a notification.
- **Requests**: Overseerr-style. Members ask, admins and moderators approve, with the quality each person may pick, and can pick the release themselves for movies and TV (Approval settings on the Requests page). Every poster and detail page shows where a title stands (in library, partial, requested, on the way, downloading, failed), and asking twice for the same thing is refused.
- **Import lists**: TMDB, IMDb and Plex Watchlist.
- **Indexers**: Prowlarr and Jackett, either or both (structured and text queries, a TV query ladder including anime and daily shows, its indexer priority set from SoulSync and breaking ties between equal releases) and **RSS sync**.
- **Clients**: qBittorrent, Transmission, Deluge, SABnzbd, NZBGet and slskd, with seeding goals, **season packs** (also packs numbered by a DVD or another country's order, read onto TMDB's) and stall detection. A torrent holding a program or shortcut (malware dressed as a release) is refused before it downloads, and an optional speed floor / time limit gives up on downloads that keep crawling. **Download cleanup** recycles what's left in client download folders that no torrent claims (previewed first, off by default) and keeps an ignore list of names, trackers, categories and hashes the cleaners never touch.
- **Failed download handling**: a release SABnzbd or the torrent client fails is blocklisted and the next one your profile ranks is grabbed right away, with a notification only when nothing else could be taken.
- **Import folder**: drop movies, episodes or whole show folders in one folder. SoulSync works out what each is, shows the TMDB match and how sure it is, and imports on approval (or on its own for sure matches) through the same importer as downloads.
- **Import**: sample and wrong-episode rejection, ffprobe checks, templated renames (with `$audiolangs` / `$sublangs` for `[JA+EN]` style names), NFO and artwork sidecars, subtitles, disk-space guards. Plus a **release blocklist** and a **recycle bin** (the trash icon at the top of the video Library opens it).
- **Downloads page**: Downloads / Review / Clients views with live batches, a review queue and download-client management, the same setup as the music side.

## Video quality profiles

- A **16-tier ladder** with upgrade-until-cutoff and Sonarr-style **custom formats**.
- Codec, HDR and audio preferences, **audio language** (prefer or require a dubbed / MULTI release), size limits, a **preferred size** tie-break and minimum seeders.
- **One ranking everywhere**, in Radarr's order: quality tier and profile preferences, then custom formats, then tie-breaks. Manual search, Auto, the wishlist, RSS, upgrades and retries pick the same release, and every search result shows **why it ranks** where it does.
- **Per-title profiles**: pick one in Get / Manual search (even before the title is in your library; it keeps it when it lands) or the title's Manage panel, with separate defaults for new movies and new shows.
- A separate YouTube profile.

<details>
<summary><b>Manual search filters, 4K libraries, your own libraries and folders</b></summary>

<br>

- **Manual search** opens with its query prefilled in a box you can edit, like Prowlarr: change it and every source searches exactly what you typed.
- **Manual search results** can be filtered (conditions on resolution, codec, group, size, age, indexer, format score and more, matched on all or any), sorted, and saved as named filters per profile. A failed grab shows which release replaced it. **Colons in titles** can become " - " instead of being dropped.
- **Optional 4K libraries**: a separate Movies 4K and TV 4K folder, off until you switch them on. A profile set to save to the 4K library files new titles there.
- **Your own libraries**: add movie and TV libraries (Stand-Up, Documentaries, Kids), each with its own folder.
  - A title files into the library picked for it in Get / Manual search, else the first one whose genre or keyword rules match it, else the default library for its kind.
  - The main and 4K folders are libraries too, so nothing changes until you add one.
  - Each library can have its own default quality profile, and a movie can be wanted in two libraries at once (Movies and Movies 4K) as two copies that never replace each other.
  - A movie whose files sit in two libraries (Plex's one movie with a 1080p and a 4K file) is in both: the library filters and counts, the movie page, ownership, upgrades and cleanup all follow each file's own library.
  - A library can search its own sources in its own order (Usenet then Torrent, say), give its downloads their own client category, and search only the Prowlarr indexers you tick for it.
  - Automatic search and upgrades can be switched off per library, and the Movies / TV list, the wishlist and the Downloads list filter by library.
- **Your library's folders**: every folder your Plex / Jellyfin libraries read, Movies or TV, asked from the server. The ones SoulSync already reaches are ticked. Tell it where it reaches the rest (checked against a sample of real files) and each becomes a full library folder: files found, renamed to your templates, recycled into that drive's own bin, languages read.

</details>

## Library manager

The Library page is your movies and shows three ways: posters, a sortable table of titles with the columns you pick, and a table of the files themselves. With an anime folder set, anime gets a tab of its own beside Shows (on the video Watchlist and Wishlist too, each with its own count), and the dashboard, the stats API and the automation results count it apart.

- **Filters that manage**: missing, below your quality target, extra copies, unmatched, no subtitles, unmonitored, unwatched, locked, and by resolution, codec, HDR, audio and subtitle language, drive, library, quality profile, genre and year. Save any set as a named **view**.
- **Bulk operations** on a selection or on everything a filter matches, each with a preview where it changes files.
- **An editor for every title**: details with per-field locks, poster, quality profile, series type, and for a show an **Episodes** tab that files a run of episode files under the right season and episode (specials are season 0) and renames them to match.
- **History and undo**: every rename, move, delete and re-file made by hand is listed, and one click puts it back, a whole bulk run at once. A deleted file comes back owned while the recycle folder still holds it.
- **The padlock**: lock a title once it is the way you want it, and maintenance jobs, mass rename and automatic upgrades leave it and its files alone.
- **Shelf Life**: a 0 to 100 keep-or-cut score for every movie and show, from who watches it, how hard it is to replace, how well regarded it is, its size for its runtime and whether someone asked for it. Titles under your line show up for review, **Free up space** picks the lowest until you get the space you asked for, and every title is checked again right before it goes to the recycle bin. Off until you turn it on.

<details>
<summary><b>Bulk operations, self-refreshing pages and managing a title from its own page</b></summary>

<br>

- **Bulk operations in full**: rename with a preview, **move to another drive or library** (a library can sit on many drives, and each is offered with its free space), quality profile, look for upgrades, get missing, fetch subtitles, identify again, genres, content rating, series type, collections, and delete with a preview and a typed count.
- **A page that keeps itself current**: opening a movie or show asks whichever source has gone stale, in the background.
  - Your media server is asked about that one title (files and watch state).
  - The metadata provider is asked what changed since it was matched: a show that ended or came back, new and renamed episodes, moved air dates, a movie's release date or collection.
  - Ratings are refreshed too. Each source has its own clock, and a title still airing or just released is asked about more often than a settled one.
  - The page redraws in place only if something moved, and **Refresh** asks all three now.
- **Manage a title from its own page**: a movie's or show's page carries the padlock, its **file history** with undo, and **Move to another drive or library**.
  - A show's season has **Rename files**, **Renumber episodes** and **Delete files**, each showing what it will do first.
  - Tick episodes (or the whole season) to rename, renumber, delete, look for upgrades, or **stop hunting** them, and stop the hunt for a single episode from its menu.
  - A delete can stop the hunt for the episodes it empties, so a file you threw out is not fetched again.
  - Every change leaves an **Undo** at the foot of the page.

</details>

## Making it yours

- **Overlay Studio**: a Kometa-style visual poster editor. Layers, dynamic fields (resolution, HDR, codecs, ratings, awards, streaming service…) and per-scope rules. Always rendered from a clean base, so overlays never stack and can be undone.
- **Collection Studio**: smart-filter and list collections from TMDB, IMDb, Trakt and MDBList, with presets, seasonal windows, generated artwork, and wishlisting missing members. Any collection can get its own row on the player's home and its own live channel in the Guide (Show on Home / Show in Guide, with sensible defaults by kind). Filter, sort and clean up what's already on the server, and move from Kometa: SoulSync reads its `config.yml`, shows what would change, and keeps the same Plex collections up to date from then on, with an undo.
- **Poster Manager** for TMDB posters, including textless ones.
- **Maintenance jobs**: broken files, duplicates, naming, quality upgrades, watched cleanup and more, on the same Tools page as music (health score, findings inbox, fix-all in the background). Plus backups and mass rename. A name that uses an id the title has none stored for (`{imdb-$imdbid}`) is left alone rather than renamed without its tag, and the naming check says which titles wait on an id.
- **[Server Activity](player.md#server-activity)**: what's playing on SoulSync's player, Plex, Jellyfin and game streams in one drawer, with its own history and stats.
- **Watch Together** in chat: vote on a title and watch together, or start a [watch party](player.md#watch-parties--watching-now) in the player.

## YouTube

- Follow channels and playlists as TV shows, with no API key.
- Per-channel resolution, codec, length and title filters, and retention.
- **Downloads that check out**: each video is built in the server's temp folder and checked (the file adds up and the length agrees) before it's filed. A broken one is downloaded again once, never filed, and the **YouTube broken files** repair job finds older ones and replaces them only with a copy that checks out.
- Everything lands as a Plex "TV by date" show, and each channel is a library in SoulSync with its files, what needs attention, delete with undo and clean now.

---

[All guides](README.md) · [Back to the front page](../../README.md)
