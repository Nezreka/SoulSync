registerDocsSection({
    id: 'sync',
    needs: 'music.playlist_sync',
    title: 'Playlist Sync',
    icon: '🔄',
    pages: [
        {
            id: 'sync-overview',
            title: 'Overview',
            lede: 'Import playlists from Spotify, YouTube, Tidal, Qobuz, Deezer, Beatport, YouTube Music, iTunes, and your media server — then mirror, refresh, and download them on a schedule.',
            body: `
The Sync page imports playlists from **Spotify**, **YouTube**, **YouTube Music**, **Tidal**, **Qobuz**, **Deezer**, **Beatport**, **iTunes** links, **ListenBrainz**, and **Last.fm** — as well as **Server Playlists** from your connected media server and track lists from files. Once imported, playlists are **mirrored** — they persist in your SoulSync instance and can be refreshed, discovered, and synced to your wishlist for downloading.

![The Sync page's Mirrored view with the mirrored playlists and source filter chips](sync-overview.jpg)

## The sync lifecycle

::: steps
1. **Import** a playlist via **+ Add playlist**: paste a link, or open a connected account and press **Import** on a playlist
2. The playlist becomes **mirrored**, saved with its track list, and you land on it under **Mirrored**
3. It **identifies itself** in the background: each track is matched to official metadata, no button needed
4. **Sync & download** pushes it to your media server and downloads what's missing
5. Optionally set up **auto-sync** so the playlist refreshes and re-syncs on a schedule
:::

Source tabs only find playlists. Everything you do with a playlist (identify, sync, download, schedule) happens on the imported copy under **Mirrored**, so there's one place to look.

> [!TIP]
> Spotify-sourced playlists are auto-discovered at confidence 1.0 during refresh — no separate discovery step needed.
`
        },
        {
            id: 'sync-spotify',
            title: 'Spotify Playlists',
            lede: 'Load your Spotify library with one click and download or sync any playlist.',
            body: `
If Spotify is connected, opening the Spotify panel from **+ Add playlist** lists your playlists with their cover art and track count.

- **Import** brings a playlist into SoulSync and opens it under **Mirrored**, where it identifies itself and **Sync & download** does the rest
- A playlist that's already in says **In SoulSync**; clicking it opens it
- **Import all** brings in every playlist that isn't in yet
- When Spotify doesn't answer, or has had too many requests, you see the last list that came through, with the reason and its time above it. Your sign-in stays. The Tidal, Qobuz and Deezer tabs do the same
- Nothing is imported until you ask: loading the list doesn't create any mirrors
- **Keep your own copy** (the button on a playlist's cover) puts it in **My Playlists** instead of Mirrored: an editable playlist that never refreshes from the source, so **Sync & download** leaves its songs as they are. Good as a base to build on. The songs remember where they came from, so identifying them stays exact. Offered on the account, link, ListenBrainz and Last.fm tabs; Beatport has its own frozen copy, **Save snapshot**

![The Spotify tab before sign-in, reporting no playlists found](sync-spotify.jpg)

> [!TIP]
> Spotify-sourced playlists are auto-discovered at confidence 1.0 during refresh — no separate discovery step needed.
`
        },
        {
            id: 'sync-spotify-public',
            title: 'Spotify Public Links',
            lede: 'Sync any public Spotify playlist or album by URL — no Spotify account or OAuth required.',
            body: `
Sync Spotify playlists and albums **without OAuth credentials**. Paste any public Spotify playlist or album URL and SoulSync will load the tracks for download. Useful when you don't want to connect a Spotify account, or want to sync from someone else's public playlist.

![The Add a playlist modal with its paste-a-link field for public playlist URLs](sync-spotify-public.jpg)

- Paste any \`open.spotify.com/playlist/...\` or \`open.spotify.com/album/...\` URL
- Works without Spotify API credentials
- Pasting a link imports it straight away and opens it under **Mirrored**; pasting one that's already in just opens it
- Previously loaded URLs appear in the history bar for quick re-access
`
        },
        {
            id: 'sync-youtube',
            title: 'YouTube Playlists',
            lede: 'Paste a YouTube playlist URL and let SoulSync parse it and match tracks to official metadata.',
            body: `
Paste a YouTube playlist URL into the input field and click **Parse Playlist**. SoulSync extracts the track list, imports it, and opens it under **Mirrored**, where each track is matched to official metadata in the background.

![Mirrored playlists filtered to YouTube, showing the Morning Run playlist](sync-youtube.jpg)

> [!WARNING]
> YouTube titles are often non-standard (e.g. "Artist - Song (Official Video)"). The [discovery pipeline](#sync-discovery) handles most of these, but edge cases may need manual fixes.
`
        },
        {
            id: 'sync-tidal',
            title: 'Tidal Playlists',
            lede: 'Load your Tidal playlists once Tidal is authenticated in Settings.',
            body: `
Requires Tidal authentication in Settings. Once connected, click **Refresh** to list your Tidal playlists, then **Import** the ones you want (or **Import all**). Refresh only lists them; nothing is fetched or mirrored until you import.

![Mirrored playlists filtered to Tidal, showing the Focus Flow playlist](sync-tidal.jpg)

Like YouTube playlists, Tidal playlists go through the [discovery pipeline](#sync-discovery) to match tracks to official metadata before syncing.

> [!NOTE]
> There is no quality selector on the sync page — download quality comes from your global quality profile in Settings → Quality.
`
        },
        {
            id: 'sync-deezer',
            title: 'Deezer Playlists',
            lede: 'Your personal Deezer playlists, loaded with the same ARL token you use for downloads.',
            body: `
If you have a **Deezer ARL token** configured (Settings → Connections → Sources), the Deezer panel, opened from **+ Add playlist**, lists your personal playlists, working just like Spotify's.

![The Deezer tab asking for an ARL token in Settings before playlists can load](sync-deezer.jpg)

- Requires an ARL token (a browser cookie from deezer.com, configured in Settings → Connections → Sources)
- **Import** loads the playlist's tracks (a big one takes a while, with progress shown) and opens it under **Mirrored**
- Tracks include full album metadata with release dates, cover art, and proper organization

> [!TIP]
> The ARL token is the same one used for Deezer downloads. If Deezer is already configured as a download source, your playlists appear automatically.
`
        },
        {
            id: 'sync-deezer-link',
            title: 'Deezer Link',
            lede: 'Import any public Deezer playlist by URL — no ARL token needed.',
            body: `
Import any public Deezer playlist by URL without needing an ARL token. Paste a Deezer playlist URL and click **Load Playlist**: SoulSync loads it, imports it and opens it under **Mirrored**.

![The Add a playlist modal with a Deezer playlist URL pasted and recognised](sync-deezer-link.jpg)

- Paste any \`deezer.com/playlist/...\` URL or raw playlist ID
- Pasting one that's already in opens it instead of loading it again
- Previously loaded URLs appear in the history bar for quick re-access
`
        },
        {
            id: 'sync-listenbrainz',
            title: 'ListenBrainz',
            lede: 'Browse and import playlists from your ListenBrainz account.',
            body: `
If ListenBrainz is configured in Settings, **+ Add playlist** opens a ListenBrainz panel:

- **Your Playlists** — playlists you've created on ListenBrainz
- **Collaborative** — playlists shared with you by other users
- **Created For You** — auto-generated playlists based on your listening history

![Mirrored playlists filtered to ListenBrainz, showing the Weekly Discovery playlist](sync-listenbrainz.jpg)

Each playlist has an **Import** button (or **Open** once it's in), and **Import all** brings in everything not in yet. Importing opens it under **Mirrored**, where it identifies itself in the background. A rolling series (Daily Jams, Weekly Jams, Weekly Exploration) is one playlist in SoulSync: importing any day or week files it under the series, and refreshing it picks up the newest one. **Last.fm Radio** works the same way.

ListenBrainz tracks are matched against Spotify/iTunes using a **4-strategy search**: direct match, swapped artist/title, album-based lookup, and extended fuzzy search. Discovered tracks sync to your library like any other playlist.
`
        },
        {
            id: 'sync-beatport',
            title: 'Beatport',
            lede: 'Deep electronic-music integration: browse charts and genres, match tracks, and download.',
            body: `
The Beatport tab provides deep integration with electronic music content across three views:

## Browse

Featured content organized into sections:

- **Hero Tracks** — featured highlight tracks
- **New Releases** — latest additions to the catalog
- **Featured Charts** — curated editorial charts
- **DJ Charts** — charts created by DJs and producers
- **Top 10 Lists** — quick top picks across genres
- **Hype Picks** — trending underground tracks

## Genre Browser

Browse 12+ electronic music genres (House, Techno, Drum & Bass, Trance, and more) with per-genre views: Top 10 tracks, staff picks, hype rankings, latest releases, and new charts.

## Charts

Top 100 and Hype charts with full track listings.

## Importing a list

Opening a chart, top 10 or release list imports it into SoulSync and lands you on it under **Mirrored**, where it identifies itself like any other playlist. Opening one that's already in just opens it. A live list (Top 100, Hype 100, a genre's top 10) stays live: refreshing the playlist pulls today's list. To keep today's version as it is, use **⋯ → Save snapshot** in the playlist's window; that saves a copy that never changes.

![The Beatport tab with its chart carousel, Top 100 and Hype entries and Top 10 lists](sync-beatport.jpg)

> [!NOTE]
> Beatport data is cached for 24 hours (not configurable). The system automation **Refresh Beatport Cache** runs every 24 hours to keep content fresh.
`
        },
        {
            id: 'sync-import-file',
            title: 'Import from File',
            lede: 'Turn a CSV, M3U, plain text track list, or NewPipe backup into mirrored playlists.',
            body: `
Import track lists from **CSV, TSV, M3U/M3U8, or plain text files**, or your playlists from a **NewPipe backup**. Drag and drop files or click to browse. SoulSync parses the file, lets you preview and map columns, then creates a mirrored playlist for discovery and download.

![The Add a playlist modal's import-from-file option for CSV, TSV, TXT and M3U files](sync-import-file.jpg)

- **CSV/TSV** — auto-detects columns; map Artist, Title, and Album from dropdowns
- **M3U/M3U8** — read automatically: artist, title, and duration come from \`#EXTINF\` lines (or the file name for simple playlists). Players disagree on the order of an \`#EXTINF\` line: most write Artist - Title, iTunes writes Title - Artist. SoulSync works out which from the file paths and shows it above the preview as **Lines read as**, where you can turn it round. Round-trips with SoulSync's own M3U export
- **Text files** — one track per line; choose Artist–Title or Title–Artist order and separator (dash, tab, pipe, etc.)
- **NewPipe backup** — the ZIP from NewPipe's *Settings → Backup and restore → Export* (or the \`newpipe.db\` inside it). Every local playlist is listed; tick the ones you want and each becomes its own mirrored playlist. Importing a newer backup later **updates** those mirrors instead of adding copies. Bookmarked YouTube playlists are only a link in the backup, so add those from the YouTube tab
- Preview parsed tracks before importing
- Name your playlist and it becomes a mirrored playlist for sync
- A file that names each song's Spotify id or ISRC (Exportify, TuneMyMusic, Soundiiz) has those songs fetched exactly instead of searched for

### Many files at once

Pick or drop as many files as you like, or a **ZIP** of them. SoulSync reads them all and lists what it found: tick the playlists you want and they go in one after the other. A file it can't read is named with the reason, and the others still go in. A TuneMyMusic table with every playlist in one file is split into its playlists.

Under **Mirrored**, importing the same file again updates the playlist it made instead of adding a second one.

### Watched folder

Admins can turn on **Watched folder** on the same page and just drop files into a folder on the server.

- Files and ZIPs right in the folder are read one at a time, the oldest first. The next one waits while three playlists are still being identified, so a hundred of them don't push everything else aside
- A file that's in moves to \`processed\`, one that can't be read to \`failed\`, with the reason in a text file beside it
- The files are the queue: after a restart it goes on where it was
- Each file becomes a mirrored playlist of the admin who turned the folder on. The same file name dropped again updates its playlist
- Left empty, the folder is \`playlist-files\` beside SoulSync's database. In Docker any other folder has to be mapped into the container first
- It can't be a folder inside your music library, your download folder or the Import folder

NewPipe backups aren't taken from the folder. Import those on the page, where you can pick from them.
`
        },
        {
            id: 'sync-mirrored',
            title: 'Mirrored Playlists',
            lede: 'Every imported playlist is saved as a mirror — refreshable, schedulable, and download-aware.',
            body: `
Every playlist you import is **mirrored**. The Mirrored tab is where playlists are managed: source-branded cards, live identification status, and download progress. A freshly imported playlist opens here, already identifying itself in the background.

- Before a playlist comes in, its preview plays any of its songs: your own file when you have it, otherwise the way a search result plays
- Re-parsing the same playlist URL updates the existing mirror — no duplicates
- Cards show live state: Discovering, Discovered, Downloading, Downloaded
- Download progress survives page refresh
- Each profile has its own mirrored playlists

![The mirrored playlist grid with source-branded cards and live status](sync-mirror.jpg)

## Where each track stands

Open a playlist and the line under its title says where its tracks are: **in library**, **wishlisted**, **need a match** or **not downloaded**. Click a part of it to see just those tracks.

- Tracks nothing has checked against your library yet show **not checked yet**. Opening the playlist checks them right then (they read **being checked…** meanwhile), so you don't have to sync first
- A track marked **not downloaded** by that check is looked at again on a later open, so a song you downloaded since shows up as **in library** without a sync
- **In library** is SoulSync's answer, your server playlist is your server's. After a sync SoulSync reads the server playlist back, and when they differ a second line says so: **not on the Jellyfin playlist** (your server doesn't have that file yet: scan the library on the server, on Plex update the library in SoulSync too, then press **Sync again**) and **share a file with another track** (two tracks matched the same file, and a server playlist holds a file once). Click either to see those tracks. A track your server hasn't scanned yet is never sent to it, and in **Find & Add** it shows as **Not on server yet** until it has been scanned
- **The same recording under another name counts.** A playlist says "Sandstorm (Radio Edit)", your library says "Sandstorm": when both are as long as each other, give or take three seconds, it's one song, for the sync, the wishlist and the player. Live versions, remixes, instrumentals and extended mixes stay songs of their own
- **A song on a soundtrack or compilation counts by who sings it.** "Go Easy" by Dua Lipa is filed under Grand Theft Auto VI, and still goes on a playlist that asks for Dua Lipa
- **A song you own isn't left off.** What the first look doesn't find is looked for once more: by its recording id (ISRC or MusicBrainz), and on the media server by its file, when the last library update hasn't reached it yet. **Download missing** and the wishlist check the recording id too, so they don't fetch a second copy of a song you have under another name. An album you want whole still gets all of its own songs
- **Wrong song? Put it right on its own row.** Point at the row and press **Pick the right song**, or click its **not downloaded** or **not on Plex yet**. On a phone, press **Select** and tick the song. Search your library, choose the right one, and **Sync now** puts it on the playlist
- **A renamed file keeps its place on a Jellyfin playlist.** Jellyfin gives a file a new id when it is renamed or moved, by Organize too. So right before a playlist is written, SoulSync asks Jellyfin which ids it doesn't know any more, looks for those files there and sends the new ids. Songs the last library update hasn't reached yet are looked up the same way, on Navidrome too
- **Sync & download** is the one button for the whole job: refresh from the source, identify, push to your server and download what's missing

## Identification

**Identify** (or **View identification**) matches each track to a song on your metadata source. In that window, **Identified** means the song was matched there. It doesn't mean you own it; that's checked when you download or sync.

- **Push to server** sends the identified songs you already have to the playlist on your media server. Nothing downloads
- **Download Missing Tracks** opens the download window. It shows straight away which songs you have and which are missing, and **Add to Wishlist** only queues the missing ones (turn on **Force Download All** to queue everything). The server playlist picks up the new songs on the next push or sync
- **Clear & re-identify** in a card's **⋯** menu throws the identification away and opens the window to run it again

## Server playlists

The **Server** tab lists the playlists on your media server. Open one to compare it with the SoulSync playlist that syncs to it: matched, missing and extra tracks side by side, with Find & Add, swap, unmatch, reorder and M3U export. When two source tracks match the same song in your library (a playlist that lists a song twice, or its album and single cuts), the server holds it once, so its count is lower than the source's with nothing missing: those rows are marked **Same song as #N**, and the **Same song** pill shows only them.

On Plex, an admin also gets **Tag in Plex**: it adds a mood (the playlist's name, or one you type) to every song on the playlist, in Plex only, never in your files. Then make a Plex smart playlist on *Mood is <tag>* and add rules on top, like dropping songs rated under three stars and adding ones rated three and up.

**Open editor** is also on a mirrored playlist and on its card in the source tab it came from. For a playlist that hasn't synced yet there is no server playlist to edit, so the editor shows each song next to the library track it will sync as instead. Swap any of them for another version you have (the extended mix over the radio edit), pick one for a song it didn't find, or mark one as *not this one* so the sync downloads it. Your picks are used when you sync.

- **Your playlist's order goes to the server**: drag songs in one of **My Playlists**, or sort it (Title, Artist, **Shuffled** and the rest) and press **Save as playlist order**, then sync. In Reconcile mode the server playlist is put in that order too, songs added on the server stay at the end. A mirrored playlist does the same with its source's order, so a Spotify playlist that gets re-ordered comes out in the new order on the server after its next sync
- **A playlist remembers how you sorted it**: the sort you picked comes back the next time you open that playlist (in this browser), and a status filter like **needs attention** stays on while you work through it in this tab
- **Adopt into My Playlists**: a playlist made on the server instead of in SoulSync offers to be adopted. It becomes one of your playlists under the same name, each track stays paired with the server track it came from (so a sync never drops one it can't match), and syncing it updates that same server playlist
- Smart playlists, and any playlist the server won't let you edit, are never offered for adoption. The server builds those, so they stay as they are
- On Jellyfin, a playlist SoulSync makes is private to the account it syncs as. To share one with everyone, open it in Jellyfin and turn on public there: later syncs update it in place and leave that alone. Playlists older versions made are public; change them the same way if you want them private
- Jellyfin 10.9 and 10.10 let no app take songs off a playlist. There SoulSync makes the playlist again whenever songs leave it or move: same name, cover, description and favorite, seen by the same people, and it stays the same playlist to Jellyfin and to SoulSync. Only who else may **edit** it has to be set again in Jellyfin. From 10.11 on (and on 10.8) nothing has to be made again
- Jellyfin shows every \`.m3u\` and \`.pls\` file in a music folder as a playlist, the ones SoulSync exports too. SoulSync never writes to one of those: a sync with the same name gets a playlist of its own beside it

## Shared playlists

One of **My Playlists** can be shared with other profiles on this server. Open it and press **Share**, pick a profile and what they can do:

- **Can edit**: they add, remove and reorder songs. The playlist shows up in their **My Playlists** and in the add-to-playlist picker
- **Can play**: they play it, shuffle it and can keep a copy of their own (**Copy to My Playlists**)
- Only you (the owner) rename it, change its cover, description and settings, sync it to your server or delete it. You can change anyone's role or take them off in **Share**
- Each song shows a small face for who added it, and the line under the title says what changed last (**Sam added 3 songs**). Open it to see who's on it and the last few changes
- Someone it was shared with can **Leave playlist** from its ⋯ menu or its card. Songs they added stay
- If your profile is deleted, the playlist goes to the editor who joined first. With no editor, it goes with your profile
- Mirrored playlists follow their source, so they can't be shared; copy one to My Playlists first. Liked Songs and request lists can't be shared either
- A kids profile on a shared playlist doesn't see your explicit songs, and a profile with its own library plays its own copies, never yours
- When login is required, a member can't see who else is on the server, so they add people by typing the profile name

## Don't count plays from this playlist

A switch in any playlist's **Settings** (yours or mirrored). Songs you play from that playlist in SoulSync's player stay out of your listening history, so they never reach your stats, Daily Mixes, recommendations, blends or Last.fm and ListenBrainz scrobbles. Good for a sleep playlist or the kids' songs. It works like a **Private session**, only for the one playlist, and it counts for everyone the playlist is shared with. Plays from a music app or the phone and TV app still count, because those don't say which playlist they came from

## Several songs at once

**Select** in an open playlist (on the Playlists page and in the player) puts a tick box on every song. Hold **Shift** to tick everything in between. Then play them, queue them, or, on a playlist you can edit, remove them, move them to the top or the end, or copy or move them to another playlist. A song that's already on the other playlist is pointed out before it goes in twice.

Every change says what it did with an **Undo** beside it, and one press puts all of it back, order included. If the playlist was changed by someone else in the meantime, it says so instead of overwriting that.

## A better copy of a song

**Get another copy** on a song's row (admins) is for a bad file or the wrong version. **Find one for me** looks the way any download does and never takes a file this song came from before. **Choose the file** shows everything that's out there, with the one you had marked. The new file takes the old one's place, so the song keeps its spot in every playlist, and the old file goes to the deleted files. When nothing turns up you still have the file you had.

## Pins and your own order

**Pin** a playlist from its **⋯** menu, on the Playlists page or in the player, and it stays at the top whatever you sort by. **Your order** is a sort of its own: drag the covers where you want them, or move them from the menu on a phone or with a remote. A new playlist comes right after the pinned ones, so it never gets lost at the end. Both are yours alone, also for a playlist you share, and the player follows the same order. **Reset your order** goes back to the usual one and keeps the pins.

## Folders

**+ New folder** on the Playlists page makes one. Drag a cover onto it, use **Move to a folder** in a playlist's **⋯** menu, or tick several with **Select** and move them together. Folders go in folders. Open one to rename, move or delete it: what was in a deleted folder moves up one level. They're the same folders the player shows, and everyone has their own. A search or a filter looks through all of them.

## When a playlist is gone at its source

When a service won't hand a playlist over any more, its card says why: **Deleted on YouTube**, **Private on Tidal now**, **Sign in to Spotify again**. Its songs stay. You're told once, and SoulSync looks again after a day, then after 2, 4 and 7 days, instead of failing on every run. When only half of a playlist loads, the refresh is dropped and your songs stay as they were. **Refresh** always looks right away, and a playlist that's back carries on as before. An account that's signed out is one message for all its playlists.

## Deleting a playlist and its files

Deleting a playlist keeps your music. An admin can tick **Also delete the songs it downloaded**, which says how many go, how much space that frees, and how many stay and why. A song only goes when this playlist brought it in and nothing else wants it. It stays when it's in another playlist, liked or rated, also added another way, on a wishlist or downloading, or when SoulSync can't be sure it came from this playlist. What goes lands in the deleted files, where you can get it back.

## Suggested songs

Open **Add songs** on one of your playlists and, before you search, **Suggested for this playlist** lists songs that sound like the ones on it, and songs by its artists and the artists like them. Each says why: **Sounds like Teardrop**, **Similar to Massive Attack**. Songs you own say **In your library**; the rest are ones SoulSync already found for Discover, so nothing is fetched while you look. A song the playlist already has never shows, nor anyone you blocked. Add one with one tap, and ask for more as often as you like

## An order that flows

Sort a playlist **By sound** and its songs come in the order they follow each other best in: sound, key and tempo, with the first one staying first. Nothing is saved until you press **Save as playlist order**. A song the analysis hasn't reached stays behind the one it's behind now

## Smart playlists

A smart playlist is rules over your library, and it keeps itself filled. **New smart playlist** on the Playlists page:

- **Match all or any** of the rules, with one level of groups, so "90s, and (rock or metal), not played this year" can be said
- **Rules**: genre, artist, album, title, label, year, added, last played, times played, times the artist was played, your rating, in Liked Songs, in or not in a playlist, length, BPM, key, file type, lossless, bitrate, explicit
- **Sounds like**: up to five songs. Only songs that sound like them get in, the closest first
- **How many**, and what picks them when more fit: shuffled, most played, date added, your rating and the rest. The most from one artist can be capped
- The songs show as you write the rules, with how many fit in all

A song that stops fitting leaves, one that fits comes in, and the rest stay where they are. It checks itself every hour and whenever you open your playlists; the **Renew Smart Playlists** automation action does it after anything else, like a library scan. Turn **Keep it up to date** off and it holds still. It syncs, plays, shares its cover and gets deleted like any other playlist. Plays, ratings and likes are your own, and it only ever finds songs your profile may play

## Keep changes made in your music apps

A switch in one of your own playlists' **Settings**, under Syncing. Normally SoulSync writes the server playlist and nothing comes back, so a song you add in a Navidrome, Plex or Jellyfin app is taken off again by the next sync. With this on, each sync reads the server playlist first: songs added there join the playlist in SoulSync, and songs removed there come off. Songs you added in SoulSync that haven't synced yet are left alone, and a song the server only renamed or re-scanned isn't treated as removed. Mirrored playlists follow their source, so they don't have it

## Cover art

A playlist uses its source's own artwork when the source has one (Spotify, Tidal, Deezer, Qobuz, YouTube, YouTube Music, iTunes and Beatport do), and keeps it current when the playlist refreshes. Without one, the card shows a collage of the playlist's album covers.

To put your own cover on any playlist (mirrored, yours, or a request list), open it and click **Change cover** on the cover: upload a JPG, PNG or WebP, pick one of its songs' artwork, or paste an image link.

- Your cover stays when the playlist refreshes, and syncs to Plex, Jellyfin or Navidrome on its next sync
- **Restore original cover** (in the same menu, the **⋯** menu, or the playlist's **Settings**) puts the source's artwork back, and the next sync sends it to your server. A playlist with no source artwork goes back to its collage
- A request list made from a playlist keeps that playlist's cover and its original

Pick **Generate cover art** from a playlist card's **⋯** menu, or the **⋯** inside an open playlist. **From the album art** (the default) is made right here from the playlist's own album covers, at once, offline and with no mark. Pick a look: **Collage**, **Big type**, **Duotone**, **Haze** or **Poster**. **AI image** reads the playlist's genres, mood and era from your library (and the playlist's name) and asks [Pollinations](https://pollinations.ai) for an image.

- It opens as a preview. **Try another** paints it again in a different style; **Use this cover** keeps it
- The playlist's name and where it's from ("Tidal playlist") go across the top. **Show name on cover** in the preview takes them off or puts them back without making a new image
- In the player, a click on a playlist's cover opens the same thing
- A generated cover is your cover like any other: it stays through refreshes, syncs to your server, and **Restore original cover** undoes it
- Free with no setup: one image every 45 seconds, with a small Pollinations mark in the corner. A key from enter.pollinations.ai in **Settings → Connections** (the Pollinations service) removes both

## Rotating playlists

Some playlists change on their own: a weekly chart, a discovery mix, a Beatport top 100. Turn on **Rotating** in a playlist's **Settings** (the gear inside the playlist, or **Settings** in its **⋯** menu) and SoulSync cleans up after it: a song this playlist downloaded is removed from your library once it leaves the playlist.

- It only touches files this playlist downloaded. Music that was already in your library is never removed
- A song is kept if it is still in any other playlist you mirror (on any profile), if you played it twice or more, or if anyone on your media server favourited it, rated it or put it in a playlist
- If SoulSync can't tell (the play count is unknown, the playlist's track list is empty), the song is kept
- The Settings row shows what it will do before you turn it on: how many downloaded songs have left, how many will be removed, and why the rest stay
- It runs through the **Expired Download Cleaner** on the Tools page, which turns on with the first rotating playlist. **Dry run** is on by default, so removals show up as findings for you to approve. Turn dry run off there to have files deleted automatically
- **Rotating keep played** in the cleaner's settings decides whether listening keeps a song. It is on by default. Turn it off and a song that left the playlist is removed however often you played it. Favourites, ratings and other playlists still keep it
- **Rotating playlist wait** in the cleaner's settings is how long a song must be gone before it is removed. The default is one day, so a sync that came back short can't cost you files
- Works on mirrored playlists and on **My Playlists**, where removing a song by hand counts as leaving. Request lists and Liked Songs can't be rotating
- Personalized playlists (Daily Mixes, Hidden Gems, Time Machine and the rest) synced by the **Personalized playlist pipeline** automation: tick **Rotating** in that automation, and each playlist it syncs cleans up after itself the same way. One you imported into your mirrored playlists uses its own Settings switch instead
- A song still in one of your personalized playlists is kept by it, rotating or not, so the cleaner's retention window never removes a song a mix is still playing you
- Use **Reconcile** or **Replace** sync mode with Rotating. **Append only** keeps every song in the server playlist, and a song in a server playlist is kept while curation signals are on

## Keep a playlist out of the library

For a mix you only want to try, or a playlist that changes every week: turn on **Keep out of the library** in its **Settings**. What it downloads from then on goes into a folder of its own instead of your music folder.

- The songs play from the playlist, in the player on any device and in music apps. They're in no artist, album or song list, and not in your statistics of the library
- **Add to library** on a song (or **Add all to library** on the playlist's page in the player) brings it in, through the same import as any download. So does liking it, adding it to your wishlist, or having it in a playlist that isn't kept out
- A song that left the playlist is deleted a day later, unless you added it
- Plex, Jellyfin and Navidrome don't get these songs, so the playlist there only has what is in your library
- Turn it off and all of its songs come into the library
- It goes for that profile's playlist alone: nobody else's profile plays or adds them. Request lists, Liked Songs and playlists with **Organize by playlist** can't be kept out
- The folder is \`_flows\`, next to SoulSync's databases. The setting \`SOULSYNC_FLOWS_DIR\` in the environment puts it somewhere else

## Arrange a mirror yourself

A mirror normally is its source: every refresh puts it back in the source's order. Turn on **Arrange it yourself** in a mirrored playlist's **Settings** and it becomes yours to curate, while it still brings in what the source adds.

- **Add songs** works like it does on your own playlists: search your library and every source, or **Can't find it? Add it by name** for a song nobody has yet. A song added by name waits as a placeholder: it is matched like any other song when it turns up, and sent to the wishlist by the usual sync
- Drag songs into any order. Your songs (marked **Yours**) and your order stay through every refresh
- A song the source adds goes in after the song before it in the source, and after anything you put right behind that one
- Remove a song the source still lists and it stays gone
- **Keep songs the source drops**: a song that leaves the source, or goes missing from its catalogue, stays (marked **Kept**) until you remove it
- Your server playlist follows this order after every sync, whatever the sync mode, and in place: it keeps its identity and artwork (Replace keeps the playlist too), and a song matched late lands in its spot, not at the end
- Songs you add only on the server: with **Append only** they stay, right after the song they followed there. Reconcile and Replace take them off as usual
- Turning it off hands the playlist back to its source on the next refresh: your songs go, the source's order comes back, and the songs you removed are forgotten

## Bootlegs, edits and unofficial remixes

Some tracks are in no catalog: a bootleg, a DJ edit, an unofficial remix. Discovery can't match them, so they wait in the **Wing It Pool**, and picking the original there would download the wrong recording. Turn on **Find uncatalogued tracks** in a playlist's **Settings** and SoulSync looks for them by the playlist's own artist and title instead.

- It searches the same sources your downloads use, on every sync and again whenever the wishlist runs, until the track turns up
- A file is only taken when its name says it is that exact version: the whole title, the credit in brackets ("MIZE Remix"), and one of the artists. A file that names another version (a different remix, live, slowed, instrumental) is passed over, and so is the original
- When the playlist gives a length, the file has to be within seven seconds of it
- The file is tagged from the playlist's text and is not looked up by name afterwards, so a remix is never retagged as the studio release
- It is off by default and set per playlist. Tracks a catalog does have are matched and downloaded as before
- A track that isn't found stays in the playlist and in the pool, where **Fix Match** still works

## Auto-sync schedules

Mirrored playlists can refresh and re-sync on a schedule from **More → Bulk schedule** in the page header:

- Pick an interval per playlist — from every hour up to weekly (1, 2, 4, 8, 12, 16, 24, 48, 72, or 168 hours)
- Weekly schedules let you choose specific days
- Scheduled runs refresh the playlist, run discovery on new tracks, and sync them to your wishlist — fully hands-free (unless you've turned off **Add missing tracks to the wishlist during sync** in Settings → Discovery → Playlists)
`
        },
        {
            id: 'sync-history',
            title: 'Sync History',
            lede: 'A log of every sync operation — what ran, when, and how it went.',
            body: `
**More → Activity** in the page header opens a modal with two tabs. **Syncs you ran** shows every playlist sync, album download, and wishlist processing operation with timestamps, track counts, and completion status; **Scheduled runs** covers auto-sync pipeline runs.

![The Activity modal's Syncs you ran tab with found, downloaded and failed counts for each run](sync-history.jpg)

- Shows playlist name, source, track count, and completion stats
- Filter by source (Spotify, YouTube, Tidal, etc.)
- Entries update in-place when the same playlist is re-synced
`
        },
        {
            id: 'sync-m3u',
            title: 'M3U Export',
            lede: 'Export any mirrored playlist as an M3U file for external players and media servers.',
            body: `
Export any mirrored playlist as an **M3U file** for use in external media players or media servers. Open **Download Missing** on a playlist and use the **📋 Export as M3U** button in the download-missing modal.

![A mirrored playlist's card menu with the Export option](sync-m3u.jpg)

M3U files reference the actual file paths in your library, so they work with any M3U-compatible player.

- **Auto-Save** — enable **Auto-save M3U file when downloading playlists** in Settings → Discovery → Playlists (the "M3U files" card) and M3U files regenerate automatically when downloading playlists
- **Manual Export** — the export button in the download-missing modal creates an M3U file on demand, even when auto-save is disabled

> [!NOTE]
> Albums are skipped — they're already grouped by your media server.
`
        },
        {
            id: 'sync-lidarr-list',
            title: 'Lidarr list',
            lede: 'Let Lidarr follow a playlist and add the artists on it.',
            body: `
If you also run Lidarr, it can follow any playlist of yours.

1. Open the playlist, then **⋯ > Lidarr list > Make a link**, and copy the link.
2. In Lidarr go to **Settings > Import Lists**, add a **Custom List** and paste the link as its **List URL**.

Lidarr reads it every six hours. The list holds the artists of the **songs you don't have**, or of **every song** if you pick that. Lidarr's lists work by artist, so it never gets single songs, and how much of an artist it downloads is set in Lidarr.

New artists are looked up on MusicBrainz one a second, so a long playlist takes a few minutes to fill in. The sheet says how many are on it, how many are still being looked up, which ones MusicBrainz can't place, and when it was last read.

- **New link** swaps the secret in the link: the old one stops working.
- **Turn off** ends it. Lidarr keeps what it already added.

> [!NOTE]
> Lidarr has to be able to reach the address in the link, so open SoulSync by its network address (not localhost) when you copy it. If **Clean library level** is on in Lidarr, pick **every song**: with songs you don't have, an artist leaves the list once you have them.
`
        },
        {
            id: 'sync-discovery',
            title: 'Discovery Pipeline',
            lede: 'How raw playlist titles become matched, official metadata ready to download.',
            body: `
For non-Spotify playlists (YouTube, Tidal, Deezer links, files), tracks need to be **discovered** before syncing. Discovery matches raw titles to official Spotify/iTunes metadata using fuzzy matching with a 0.7 confidence threshold.

![The Wing It Pool: discovery's best-effort guesses linking source tracks to catalogue metadata, held for review before they stick. Late Night Drive has 20 guesses waiting and none resolved yet](sync-discovery.jpg)

::: steps
1. Import a playlist (YouTube, Tidal, or any non-Spotify source)
2. Click **Discover** on the playlist card (or automate it with the "Discover Playlist" action)
3. SoulSync matches each track to official metadata — results are cached globally, so a track discovered once never needs re-matching
4. **Sync** the playlist — only discovered tracks are included; unmatched tracks are skipped
:::

When the playlist comes from the same service as your metadata source, discovery skips the search and looks each track up by its own id: a **Deezer** playlist with Deezer as the source, a **Spotify** playlist with Spotify, and an **Apple Music** (iTunes link) playlist with iTunes. The id is the exact track, so the search can't miss it or pick the wrong version. Apple Music ids are looked up 50 at a time in your **Storefront country** (Settings → Connections → iTunes / Apple Music); a track that store doesn't carry falls back to the normal search.

A track identification couldn't find is skipped by a download too. **Download Missing Tracks** says so first when some aren't identified: **Retry, then download** tries just those again (a lookup that failed earlier often works the second time) and carries on into the download, and **Download the rest** downloads what's identified now. **Sync & download** retries them on every run by itself.

> [!TIP]
> Chain automations for hands-free operation: Refresh Playlist → Playlist Changed → Discover → Discovery Complete → Sync.
`
        },
        {
            id: 'sync-explorer',
            needs: 'music.explorer',
            title: 'Playlist Explorer',
            lede: 'Browse every playlist across all sources in one visual tree.',
            body: `
A visual tree-based browser for exploring playlists across all sources. Navigate through your server playlists, Spotify playlists, and mirrored playlists in a unified interface.

It opens from the **Playlists** page: the tree button at the top right, beside Playlist tools. **Playlists** at the top of the explorer takes you back. It has no entry of its own in the sidebar.

![The Playlist Explorer listing every playlist with its track counts per source](sync-explorer.jpg)

Click any playlist to expand and view its tracks, then download or sync directly — without jumping between tabs.
`
        },
    ]
});
