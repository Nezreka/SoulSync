registerDocsSection({
    id: 'library',
    needs: 'music.library',
    title: 'Music Library',
    icon: '📚',
    pages: [
        {
            id: 'lib-standard',
            title: 'Standard View',
            lede: 'Browse your collection by artist, with rich filtering and service match badges.',
            body: `
The Library page shows every artist in your collection as cards with images, album and track counts, and **service badges** — Spotify, MusicBrainz, Deezer, Discogs, AudioDB, iTunes, Last.fm, Genius, Tidal, Qobuz — indicating which services have matched each artist.

![Library artist grid](lib-standard.jpg)

## Browsing

- **Search bar** — find artists by name. When it matches songs, the best few show above the results, with a link into all of them
- **Artists / Albums / Songs** — three views of the same library. **Songs** lists every song you can see, searchable by title or artist (the match is highlighted), sorted A–Z, by artist, by album, newest first or recently added
  - **Click a song** to play it and the songs after it; the playing one shows moving bars. **Play all** queues up to 500 of what you're looking at, in order. **Shuffle** plays your whole library, or everything you filtered it to, each song once before any comes back
  - **♥** saves a song to Liked Songs; the playlist button files it; **⋯** plays it next, adds it to the queue, opens its album or artist
  - **Filters**: **Duplicates** (songs you have more than one copy of), **Lossless**, and **Could be better** (below their quality profile, from Library Maintenance)
  - **N copies** opens the copies side by side, best file first (lossless, then bitrate), each playable; admins can **Keep this one** and remove the rest, from the library or from disk
  - **Tick songs** (or shift-click a range) to play, queue, add to a playlist, like or (admins) delete them together
  - On a big library a broad search or filter counts up to 1,000 songs and says "1,000+"
- **No page numbers**: artists, albums and songs load the next batch as you scroll near the bottom, the same size as before, so a big library stays quick. The list keeps about 450 at a time: scroll on and the top drops off, scroll back up (or **Load earlier**) and it comes back, so even a huge library never slows the page. **Load more** under the list does the same from the keyboard, and **Try again** shows if a batch fails. A new sort or filter starts the list over from the top
- **Alphabet navigation** (A–Z, #) — jump through large collections
- **Watchlist filter** — All, Watched, or Unwatched artists
- **Metadata source filter** — find artists unmatched to a specific service (e.g. "No Discogs") or matched to one (e.g. "Has Spotify")
- **Reviewed filter** — All, Not reviewed, or Reviewed. An artist is reviewed when every album of theirs with files is locked
- **Locked filter** (albums view) — All, Unlocked, or Locked, to find albums you have or haven't reviewed yet
- **Collection**: each artist card says only whether there is anything you still want: **N wanted** (click it to see them) or **Nothing wanted**. A song you un-hearted, say one you deleted on purpose or a bonus track you never wanted, is not a gap, the same as unmonitoring in Lidarr. Table rows show owned / expected tracks with a bar, green when complete, amber when tracks are missing. For a Watchlist artist, expected follows their collection settings, so a release they leave out never counts as missing. For anyone else it's the albums you have: every track of each release you hold something of, plus anything you asked for, so one track of a 14 track album reads 1 / 14. An artist whose release sizes were never looked up says **Not checked** instead of complete. Click **N missing** to see those tracks: in Wanted for a Watchlist artist, on the artist's page for anyone else
- **Leftover rows**: when a retag or re-identify moves a file onto another row of its album, the old row is left with no file at the same position. A library scan and an artist's **Refresh & Scan** fold it into the row that has the file (its plays come along), so the album counts right again. A locked album keeps them until you act, and you can remove one yourself from its **⋯** menu with **Remove This Row**. A row alone at its position is a missing track and stays
- **Use a file I have** (was **Move a track here**): a missing track's **⋯** menu (admins), the folder button on a wishlist row, or the button of that name in a song's Interactive Search, fills the track from a file you already have instead of downloading it. **Your library** finds a track you have somewhere else, a stray single say: it starts with the missing title, and you pick the track by its album, path and quality. **Your folders** opens your library, music, import and downloads folders (browse them, or search by file name). Nothing outside those folders can be picked. **This computer** takes a file from the computer or phone you're sitting at: choose it, or drop it anywhere in the window (1 GB at most, no SoulSync folder needed), and listen to it there before you decide. It's sent to SoulSync and imported like a folder file, yours stays where it is, and it's thrown away on the server when you close the window without using it. Every pick is checked first: AcoustID listens to it and says it's this song, it couldn't confirm it, or it sounds like another song (and which one), next to the wanted track's length and the file's format, quality and length. A file that sounds like another song can still be used, but only after **Use it anyway** and a confirm. A library track **moves**, it never copies: the old row goes (its plays, history and playlist spots come along), its album leaves the library when nothing else is on it, the file is retagged for this album and filed into its folder by your naming template (left where it is when file organization is off). A folder file is **imported** like a download: tagged, named by your template, filed into the album, and the original leaves its folder unless you tick **Keep the original where it is**. A file in a read-only folder is **linked where it is**: never moved, renamed or retagged. Either way the wishlist entry goes and your media server is told. A locked album has to be unlocked first. A track that **has** a file offers **Use my own file instead** in the same menu: a file from this computer or your folders takes its place. You see both side by side, and whether your quality profile ranks yours higher, and it asks before anything changes. The old file goes to the recycle bin, from where it can be restored. **Reassign to another artist** on an album also moves now: the originals go once the re-import lands, with their old row and an album left empty
- **Copy a track here** (was **I Have This**): the same ⋯ menu, for when you want the track in both places, a song on a single and on the album say. It copies the file through the import pipeline into the slot and leaves the original where it is. Use **Use a file I have** when the old copy should go.
- **Collection filters** live in the Filters menu: complete or incomplete, missing count and completion ranges, and artists only credited on other people's tracks. Sort by completion, missing tracks, could be better or incomplete albums, and turn any sort around with the arrow
- **Overview** opens a summary above the list: artists, tracks owned, complete and incomplete collections, tracks missing, could be better, and Watchlist artists
- **Card size** slider in the toolbar, separate for artist and album cards (and posters on the video library), with a reset. The list also remembers its view, sort, filters and scroll when you come back from an artist or an album, with the batches you had already loaded (songs too)
- **Select artists** with the checkbox on a card or row (shift-click for a range, or select what's shown or everything that matches). The bar can add or remove them from the Watchlist, run Automatic Search, refresh discographies, lock or unlock, and change the quality profile. It runs in the background, shows done, skipped and failed, and asks first before undoing anything, or before anything at all on 50 or more artists

#### Reviewed and locked

The **padlock** on an album or an artist is for when you have gone through it and it is right. Locking it does two things: it counts as reviewed, and nothing automated changes it after that.

- **What is left alone** is a set of switches, all on by default: tags in the files, artwork, library details, file names and folders, the release match, and quality upgrades. Switch one off to keep that part handled for you
- **What a lock does not stop**: missing tracks still download, and a missing or damaged file is still reported on the Tools page (marked **Locked**). **Fix all** passes a locked finding over; the button on the finding itself still works
- **Your own hands are never blocked** — editing, retagging or reorganizing a locked album from its page works as before
- **Kept away** lists the jobs the lock turned back, so you can see it working
- **Changed since your review** shows when a file of a locked album was replaced, renamed, added or removed outside SoulSync. **Mark reviewed again** clears it
- **Lock and next** (on the album page) locks the album and opens the artist's next album that is not reviewed. On the artist page the padlock on an album row locks it and you stay on the page, so you can go down the list. The artist's toolbar shows the count, e.g. "14 of 20 reviewed". The toolbar padlock and the **N to rename** count can be hidden in View Settings > Artist page, which also picks what My Library and Discovery each show (You and the artist, You play most, Similar Artists, Concerts)
- **An artist's lock** covers the artist (photo, details, folder, match). Albums are locked one by one, so a new release still gets tagged; locking an artist offers **And all current albums**
- **Changing a cover or artist photo** keeps the original. The first time a pick replaces \`cover.jpg\` (each disc folder's) or \`artist.jpg\`, the file that was there is copied into SoulSync's own data folder, not your music folders, and later picks never replace that copy. **Revert to original** in the picker puts it back on disk and on your media server, and hands the art back to the server.
- Locking needs the admin profile. Everyone sees the padlock on what is locked

Click any artist card to open their detail page: albums, EPs, and singles as cards with completion percentages. Live records, compilations, soundtracks, remixes, demos and spoken word each get a section of their own under Albums, EPs and Singles, so the studio albums are not buried: the **Show** pills are those sections, each with its count, and a kind the artist has nothing of is not listed. A release is placed by its MusicBrainz release type when that is known (SoulSync looks it up in the background for every album it has matched), and by its title until then. Filter by section, featured releases, or status (owned, missing). **View on** buttons at the top link the artist on each matched external service.
`
        },
        {
            id: 'lib-enhanced',
            needs: 'admin',
            title: 'Library Management',
            lede: 'Manage catalogue metadata and physical file versions in the Library.',
            body: `
Management actions are part of the Library page; there is no separate Enhanced toggle.

![Library v2 management view with the track table](lib-enhanced.jpg)

Catalogue tracks and their physical files are managed separately. **File versions** shows the copies held for a track, and **Recording duplicates** reviews linked single/album recordings. Removal actions preview the selected catalogue entries and file paths before applying changes. Available actions depend on your profile permissions and selected library.

**Preview Rename / Organize** shows where each file would go under your naming template before anything moves. You don't have to open it to find out: on the artist page an album row shows **N to rename** when some of its files are not where the template puts them, the artist's toolbar shows the total, and the album's track table marks those files in the **File path** column. Click the count to open the preview. The check runs after the page loads and only while file organization is on and the template is valid.

**After files have moved**, by Organize, an undo or a fixed file path, SoulSync asks your media server for one scan, so it finds the songs at their new places and playlists can sync them again. It waits until Organize has nothing left to do. On Plex, Jellyfin and Navidrome only the changed folders are scanned when there aren't too many of them. If you scan yourself, turn off the automation **Auto-Scan After Downloads**: it stands for this scan too.

**With Navidrome**, a song keeps its plays, stars and playlist places through one change between two scans: new tags, or a new place. So when a file SoulSync just tagged is about to move (or one that just moved is about to get new tags), SoulSync has Navidrome scan first and says **Waiting for Navidrome to read the new tags** meanwhile. Starting a scan takes an admin account under Settings → Connections. Without one, or when Navidrome doesn't answer, the files move right away and such a song can start again at zero plays there.

**One artist under two names** ("Dolphin" and "Дельфин"): open the artist you want to keep, click **Link alias** and search for the other one. **Only show them together** leaves both with their own albums, folders and tags. **Move the music here** makes the other name's albums this artist's, and new downloads and imports under that name are filed and tagged as this artist too. Your files aren't changed by the move: the window goes on to the tag and folder previews, where you see every change first. When a search finds nothing under an artist's name, the linked names are tried as well. The ✕ on the name unlinks it and brings its albums back.

**Folder and tag name** (Artist Settings) shows what new downloads of an artist are filed and tagged as. A download goes under the name your library uses for that artist, found by its Deezer, Spotify or MusicBrainz id, even when the download source spells it another way: if your library calls Machine Gun Kelly **mgk** and Deezer still says Machine Gun Kelly, new releases land in \`mgk/\` and are tagged mgk. A name in another script counts too: when iTunes says **Δέσποινα Βανδή** and your library has **Despina Vandi** (her usual Latin spelling, or one of the MusicBrainz aliases SoulSync stores), the download joins Despina Vandi. Playlist sync and the "already owned" check look an artist up under those names as well. A featured artist keeps its own name. Type a name there to set it yourself (it is also the name SoulSync shows, the same one Edit Metadata sets). Files you already have stay where they are: **Preview rename** and **Preview retag** bring them in line. A name a different artist in your library already uses is refused, so two different artists never share a folder.

On an album's track list, a small **flame** next to a title marks the album's most played tracks on Last.fm: up to three that clearly stand out from the rest. It needs the Last.fm worker to have enriched the album's tracks, and an album where the plays are close together shows none. When Last.fm knows too few of the album's tracks (no key, or a key without Last.fm Pro from December 2026), the flame ranks them on **ListenBrainz** listens instead: the Last.fm worker asks ListenBrainz for the artist's most played recordings once a month and keeps the counts. The two are never mixed on one album, and hovering the flame says which one it is.

## You and this artist

Under an artist's header, once you have played them, **You and <artist>** shows your own listening: how many plays, where they rank among the artists you play ("Your #3 artist of 410"), when you first listened, when you last played them, and your plays per month over the last year. Next to it, **You play most** lists the five songs of theirs you play most, each with its play count and when you last played it; a song in your library opens its album.

It reads your own listening history (yours when you have your own ListenBrainz, Last.fm, media-server account or imported Spotify history, else the shared one), and counts a play when it names the artist, one of their linked aliases, or is linked to one of their library tracks, so a play filed under "Artist feat. Someone" still counts when it matched their song. Spotify history kept for taste only isn't counted here.
`
        },
        {
            id: 'lib-matching',
            needs: 'admin',
            title: 'Service Matching',
            lede: 'Link your artists, albums, and tracks to external services for richer metadata.',
            body: `
The Library exposes provider links and matching actions on catalogue entities. The available services depend on the entity and its stored provider IDs.

![Provider badges on a library artist: MusicBrainz is linked, while Deezer, iTunes, AudioDB and Discogs have no stored ID yet](lib-matching.jpg)

- Click any chip to **manually search and link** the correct external ID when automatic matching gets it wrong
- **Paste a link or an ID** instead of a name when several artists share one (eleven called "1905"): open the right one on that service, copy its address, and paste it. Works for Spotify, MusicBrainz, Deezer, iTunes/Apple Music, Discogs, Tidal, Qobuz, Amazon, AudioDB, JioSaavn, Last.fm and Bandcamp links, and Genius IDs. A paste that doesn't resolve falls back to a normal search
- **A match SoulSync makes by itself has to be yours**: the service names the artist (or another name of theirs), or your songs are on that release, by title and length. When it can't tell, there is no match and it tries again later. It never changes one you made by hand
- Fixing an artist's match also fixes it on **your watchlist**, so new releases are scanned for the right artist. Only your own watchlist changes, and never onto an ID another watched artist already uses
- **Clean up the tracklist…** in an album's **⋯** menu lists the songs the album holds that its MusicBrainz release doesn't, left over from earlier matches and downloads (a second track 1, a second track 2). They're all ticked; untick any to keep and **Remove** drops the rest. A song with a file, or one you hearted, is never listed.
- **Stop wanting the missing songs…** in an album's **⋯** menu takes the songs of that album you don't have off your Wishlist, for when you keep only the songs you like. Each one is your own choice, like un-hearting it: scans, new releases and the Watchlist leave it alone, and your files and the artist's Watchlist don't change. Those songs read **not wanted** in the tracklist; a song's heart, or the album's, wants them again.
- **Other versions…** in an album's **⋯** menu is the edition picker (like Picard's): it lists the album's releases from its MusicBrainz release group and the same-titled releases on your primary source, each with its track count, date, country, format and label, the current one marked. When the album's artist has no release of that title, it lists the ones your own songs are on (found by their ISRC) and others of the same title, each with whose it is: that is how a soundtrack filed under one of its singers, or an album under half its credit, gets its real release. A search box finds one that is not listed: this artist's releases first, everybody else's after them. Picking a release of another artist files the album under them, and says so before you confirm; an album they already have of it is offered as a merge. Pick one to see what changes (track count, how your files line up) and confirm: the album then follows that release, the same as a manual match on its chip. The preview also lists what changes in each file's tags (track and disc numbers, disc count, date, the MusicBrainz release id, label, barcode), old and new. **Switch and retag files** points the album at the version and writes that into the files after a confirm; **Switch to this version** changes the library only, and **Retag files** on the current version writes it later. A file is matched to its track by its recording first, then by number and title together, never by number alone: one that can't be placed for sure keeps its tags and is listed. Release tags the new version doesn't have (an old barcode or catalogue number) come out. Files in a read-only folder, outside your library folders, in a download folder, hand-tagged or changed since the preview are left alone and named. The write runs in the background, tells your media server like Write Tags does, and lands in **Tools > Filled tags** as an "Edition switch" run: **Undo** there (or in the dialog right after) puts the old tags back. The album keeps the version; switch back to move it
- Run per-service **enrichment** from the Enrich dropdown to pull in metadata from a specific source
- Matched services show as clickable badges linking to the entity on that service's website

Good matches are the foundation of everything downstream — discovery, similar artists, and metadata quality all depend on correct service links.
`
        },
        {
            id: 'lib-tags',
            needs: 'admin',
            title: 'Write Tags to File',
            lede: 'Sync your database metadata into the actual audio file tags.',
            body: `
::: steps
1. Open a track's **⋯** menu and choose **Write tags to file** — or an album's **⋯** menu and choose **Write all tags to files** — or select tracks and use the bulk bar's **Write tags**.
2. A **tag preview modal** shows a diff table: current file tags vs. database values.
3. Optionally enable **Embed cover art** and **Sync to server**.
4. Click **Write Tags** to apply the changes to the file.
:::

![Tag preview modal](lib-tags.jpg)

Supports MP3, FLAC, OGG, Opus, M4A, and AIFF via Mutagen with Picard-compatible tags (release fields, TIPL/TMCL credits, explicit advisory, synced lyrics, and MusicBrainz/source IDs). After writing, optional server sync pushes metadata to Plex (per-track update), Jellyfin (library scan), or Navidrome (auto-detects changes).

- **Editions of one album**: when MusicBrainz knows the album, its release group id is written too (\`MUSICBRAINZ_RELEASEGROUPID\`). It's the same for every edition, so a media server can show them as one album. A value the file already has stays. Files from before get it with **Write tags** or a Library Re-tag finding.
- **Per-field locks and provenance**: open a track's **Tags** tab to see which sources agreed on each field and lock or unlock any individual tag. Locks follow the track across Reorganize and quality upgrades so automatic writers never overwrite a locked field.
- **One-click tag undo**: recent Re-tag, Make it perfect, and write-through batches appear in the Re-tag modal with one-click **Undo**, restoring previous multi-value tags and embedded covers. Cover backups are deduplicated and pruned automatically.
- **Whose cover and date** an album keeps: a refresh asks every connected source, but the cover follows your cover art order (the one downloads use) and the date your metadata source order. A source outside the order, and a Discogs or MusicBrainz pressing's date, only fill an album that has none.
- **Whose picture an artist keeps**: normally the first source that has one. **Preferred artist picture sources** in Settings → Library lists the sources by name; put them in your order and a better one replaces a lower one, the media server's or one from a source you didn't list. Artists you already have follow over the next days: **Metadata Check** in Library Maintenance sends up to 100 a day to Spotify and 500 to every other source, so leave it switched on. A picture you chose yourself always stays.
- **Album Tag Health and Make it perfect**: album detail headers show a 0 to 100 Tag Health score and letter grade. Click **Make it perfect** to preview and apply missing catalogue fields, IDs, BPM/key, lyrics, and artwork in the background.
- **Write UI metadata edits to files**: Album, Artist, and Track edit forms include opt-in checkboxes (off by default) to write your edits to the audio files in the background and optionally lock the edited fields. Artist renames swap only that artist's name inside collaboration credits and multi-value ARTISTS tags.
`
        },
        {
            id: 'lib-bulk',
            needs: 'admin',
            title: 'Bulk Operations',
            lede: 'Select tracks across albums and act on all of them at once.',
            body: `
Select tracks across multiple albums using the checkboxes. The bulk bar appears showing the selection count with actions:

- **Edit Selected** — apply the same field changes to all selected tracks
- **Write Tags** — batch write tags to all selected tracks with live progress
- **Clear Selection** — deselect all

![Bulk operations bar](lib-bulk.jpg)
`
        },
        {
            id: 'lib-missing',
            needs: 'music.get=download',
            title: 'Download Missing Tracks',
            lede: 'Fill gaps in albums without leaving the library.',
            body: `
From any album card showing missing tracks, click **Download Missing** to open a modal listing every track not in your library. Select tracks, choose a download source, and start the download — progress is tracked per track with status indicators.

![Album with missing tracks and the Download Missing action](lib-missing.jpg)

**Multi-disc albums** are handled automatically: tracks organize into \`Disc N/\` subfolders within the album directory, preventing track number collisions (Disc 1 Track 1 vs Disc 2 Track 1). Disc structure is detected from Spotify or iTunes metadata.
`
        },
        {
            id: 'lib-coverage',
            title: "Your Media Server's Folders",
            lede: 'Which of your media server\'s music folders SoulSync can read, and what to do about the rest.',
            body: `
SoulSync reads your music straight from disk, from its **library folders**: the Music Library Folder and any **Additional Music Libraries**. Your media server may keep music in more places than that. **Settings → Library → Folders → Music → Your media server's folders** lists every music folder Plex, Jellyfin or Navidrome uses and says, for each one, whether SoulSync scans it.

At the top is one number: how much of the media server's music SoulSync can read directly. It is measured, not guessed: up to 40 real files from each folder are opened, and their size is checked against what SoulSync recorded. A big library costs a few lookups per folder, never a full scan.

Each folder is one of these:

| What it says | What it means | What to do |
|---|---|---|
| **SoulSync sees this folder as /music, and scans it** | Covered. The names don't have to match: SoulSync finds Plex's \`/data/music\` as its own \`/music\` by the folder names they share | Nothing |
| **...but only scans part of it** | A library folder sits inside it, the rest isn't scanned | Add the rest, or the whole folder, as a library folder |
| **...but it isn't one of its library folders** | SoulSync can read it but doesn't scan it | **Add as a library folder** (one click) |
| **SoulSync can't see this folder** | The drive or share isn't mounted into SoulSync | Mount it. In Docker the row shows the volume line to add to your compose file, then add the right-hand folder as a library folder |

**Why some files failed** lists a few sampled files and the reason: the folder isn't there, the file isn't there (the folder may be the wrong one), SoulSync isn't allowed to read it, or the size doesn't match.

Navidrome doesn't say which folders it uses, so its folders are worked out from its track paths. If Navidrome sends paths that start at the artist folder, turn on **Report Real Path** for the SoulSync user.

### Server comparison

**Server Comparison** (Tools, admins): SoulSync's artist, album and track counts beside your media server's, the difference, and when each side was measured. A count the server can't give says Not available, never 0. Every comparison is kept, and a deep scan or full refresh keeps SoulSync's counts before and after it. **Read the Server** lists every track the server has; then **Not linked** shows SoulSync tracks the server's id was never recorded for, and **Only on the server** shows the server's tracks SoulSync has no link to. **Find Matches** says what each unlinked track is on the server (the same file, one of several, or nothing), and **Link** writes the same ones only. Files, tags and other servers' links are never changed.

### Folder overrides

When SoulSync can't work out a folder on its own (two mounts that share no folder names), open **SoulSync sees it somewhere else** on that row, type the folder as SoulSync sees it, press **Try it** to sample it, then **Save**. That saves a folder override. Every media server path SoulSync turns into its own asks the overrides first, then what it learned itself. The longest matching folder wins, and an override whose folder is missing is skipped. An override only renames a folder: the drive still has to be mounted into SoulSync.

Help warns when SoulSync can read less than half of the media server's music.
`
        },
        {
            id: 'lib-secondary',
            title: 'Secondary Library',
            lede: 'Holiday music, kids\' music or anything else filed in a folder of its own.',
            body: `
Some music belongs in its own media server library: holiday music listeners only see in December, kids' music, a second collection. **Settings → Library → Folders → Music → Secondary library** (off by default) files matching albums in a separate folder instead of the Music Library Folder.

**The rules** (any one is enough):
- **Holiday music**: an album with a Christmas or holiday genre, a holiday album title (A Very Special Christmas), or your **Holiday music** flag on the album or artist. Names never count: Billie Holiday, Madonna's Holiday, Green Day's Holiday
- **Genre contains**: words split by | or commas, checked against the album's genres and the artist's main genre
- **Album title matches**: whole words split by | or commas, like \`christmas|xmas\`

**The album decides, never the track.** Only what is true of every track counts, so one carol on a pop record leaves the record where it is, and an album you already have stays where its files are when more of its tracks download. An album is never split across two folders.

**New downloads** keep your naming template: only the folder they land in changes. A profile with a library of its own, Lidarr imports and artists filed as audiobooks keep their own folders.

**Albums you already have**: **Preview** lists the albums in your Music Library Folder that match, and **Move** moves each album's folder to the same place inside the secondary folder (nothing is overwritten), updates SoulSync's paths and asks your media server to rescan. An album whose files sit loose in an artist folder next to other albums is listed as a shared folder and left alone.

**Your media server**: add the secondary folder to it as its own library. Listener accounts can lose access off season. **SoulSync's own media server account must keep access all year** (on Navidrome an admin always sees every library). SoulSync adds the folder to its Additional Music Libraries and counts albums in it as owned from its own files, so the wishlist and watchlist never download them again, even while the server can't see them. After each scan it checks: when the folder has music but the server returned none of it, you get a notification, a banner on the card and a warning in Help.

The folder must be outside the Music Library Folder, or the main library would show the same albums.
`
        },
        {
            id: 'lib-more-libraries',
            title: 'More Libraries',
            lede: 'Classical, karaoke, music no metadata source knows: as many folders as you want, each with its own rules.',
            body: `
**Settings → Library → Folders → Music → More libraries** adds libraries after the secondary one. Each has a name, a folder and its own rules. **Add a library** starts from a preset you can change after: **Classical**, **Karaoke**, **Underground**, **Holiday** or **Empty**.

**The rules** (any one is enough):
- **Genre is**: words split by | or commas, checked against the album's genres and the artist's main genre, and their parent genres from the genre tree. So \`classical\` also takes baroque, opera and chamber music. A genre counts whole: neoclassical darkwave is not classical. Your own Genre parents lines count too
- **Words**: whole words in the album title, the album artist or a genre, like \`karaoke|instrumental\`. Karaokee or Instrumentality never count
- **No metadata match**: albums the metadata sources were asked about and none knew. A download or import that was matched from its own file tags because no source found it, or one filed under Unknown Artist. For albums you already have: no id on the album or any of its tracks, and both your primary metadata source and MusicBrainz have looked and found nothing. An album they have not both looked at yet, or one a source failed to answer for, never counts
- **Holiday music**: the same holiday rule as the secondary library

**Order matters.** The secondary library is asked first, then these from the top. The first library whose rules match takes the album, so a Christmas karaoke album goes to Holiday when Holiday is asked first. The up and down arrows change the order.

Everything else works like the secondary library: the album decides, never the track; an album you already have stays where its files are when more of its tracks download; the naming template is kept; **Preview** then **Move** files the albums you already have, for that library only, and nothing moves until you ask. Move takes exactly the albums the preview listed and runs in the background, counting as it goes. Moving to another drive copies each album into a hidden folder, checks every file arrived whole, puts it in place and only then deletes the original files it copied. A restart in the middle finishes or undoes the move on the next start. A track that downloads while its album moves goes to the new library, and a file that turns up in the old folder during the move is left there and counted. An old file another program still has open is removed later, at the next start or scan; each folder joins your Additional Music Libraries, counts as owned even when the media server can't see it, and is checked after each scan.

Each folder must be outside the Music Library Folder, every profile's own library, the audiobook, download, import and Lidarr folders, and every library asked before it that is on. A library whose folder clashes stays off and says why on its row. There can be up to 20. Turning a library off leaves its folder and files where they are, and Reorganize keeps them there. Removing one leaves the folder in your Additional Music Libraries, and from then on Reorganize files its albums like any other music folder's, into the Music Library Folder.
`
        },
        {
            id: 'lib-watch',
            title: 'Live Folder Watching',
            lede: 'Music you add, retag, move or delete by hand shows up on its own, one album at a time.',
            body: `
SoulSync watches your music library folders: the Music Library Folder, each profile's own library folder and every **Additional Music Library**. Copy an album in, retag one in another tagger, rename a folder or delete a few tracks, and the Library catches up a few seconds after the copy finishes. No scan needed. An open Library page refreshes by itself.

## What happens on a change

- **One album, one rescan.** Changes are gathered per album folder (a \`CD1\` or \`Disc 2\` folder counts as its album), and the folder is read once it has been quiet for a few seconds and its files have stopped growing. Copying 15 tracks is one rescan, not 15.
- **New files** are added to the Library in place, with their identity from their tags. Nothing found this way is downloaded, upgraded or added to the Wishlist.
- **Changed files** (new tags, a better copy) are read again, the same as **Refresh & Scan** on the artist page.
- **Moved or renamed files keep their record**, so plays, padlocks, history and download records follow them. A move counts when the system reports the rename, or when a file gone from its old place turns up somewhere else with the same size and the same tags (and only one file fits). Every move is listed under **Tools → Update File Locations** and can be undone there.
- **Deleted files** are marked as possibly missing at once. The next library scan confirms it, the same two-step rule every scan follows.
- A change in the **Import folder** starts the auto-import right away instead of at its next check.

## What is left alone

- Files SoulSync is writing itself: imports, tag writes, reorganize, repairs and deletes.
- Half-copied and temp files (\`.part\`, \`.tmp\`, \`~\`, browser and download client partials), hidden files and folders, and NAS system folders like \`@eaDir\` and \`#recycle\`.
- A folder that disappears as a whole. That is a drive or share that is away, not a deleted library: nothing in it is marked missing, and watching starts again when it is back. Many files vanishing from one album batch at once is held back the same way.
- Everything while a full library refresh is running; the changes wait for it.

## Live or on a timer

**Settings → Library → Folders → Watching for changes** lists every watched folder and how it is watched:

| It says | Why |
|---|---|
| **Live** | A local disk: the system reports changes as they happen |
| **Checked every 15 min** | A network share (SMB, NFS, a Windows \`\\\\server\\share\` path or mapped drive, Docker Desktop's host folders), where change reports don't arrive reliably. Each check reads the folders' listings, and the sizes and dates of a twelfth of the files, so an edit in place is found within twelve checks |
| **Not reachable** | The folder or its drive is away |
| **Off** | Turned off for that folder |

Each folder has its own choice: **Automatic**, **Live**, **On a timer** or **Off**. **Check network shares every** sets the timer. The switch at the top turns watching off everywhere.

A library with more folders than Linux lets one program watch live (\`fs.inotify.max_user_watches\`) is checked on a timer instead, and its row says so. Raise that limit on the host to watch it live. Live watching uses the \`watchdog\` package, which the Docker image includes; without it every folder is checked on a timer.

## Play the best copy of a song

**Settings → Library → Folders → Best copy**, off until you turn it on. A song you have twice, say as a 128 kbps MP3 on a compilation and as a FLAC on the album, plays the FLAC: in the web player, the /player app, the TV and phone apps, music apps over Subsonic, and on playlists SoulSync sends to your media server. Both files and both albums stay as they are; nothing is moved, deleted, retagged or downloaded.

It only swaps when it is sure the two are the same recording, so it can miss an upgrade but never plays the wrong song. All of these must hold:

- they share a MusicBrainz recording id, or an ISRC that no MusicBrainz id in the group contradicts (providers reuse ISRCs, so the code alone is not enough);
- the same artist, and the same title once version words are put aside;
- the same version words: a live take, remix, radio edit, remaster, mono, clean or explicit version is never swapped for another;
- both lengths are known and within two seconds of each other.

Better means lossless over lossy, then bit depth, sample rate and bitrate. A file you picked by hand as a song's primary copy keeps playing. A copy your profile can't play is never picked. A playlist on your media server only changes when the better copy is already in the same server library; otherwise it keeps the copy that works. The groups are rebuilt in the background every six hours while the switch is on.
`
        },
        {
            id: 'lib-smart-delete',
            needs: 'admin',
            title: 'Remove Entries and Files',
            lede: 'Remove tracks from the database only, or from disk as well — with a deliberate choice each time.',
            body: `
The Library previews the affected entries and file paths before removal:

![Remove dialog offering database-only removal or deleting the files too](lib-delete.jpg)

- **Remove from library database only** — removes the selected library records and keeps the physical files on disk.
- **Permanently delete files** — removes the corresponding records and disk files after explicit confirmation. Paths outside configured Music Library Paths, or on unavailable storage, are blocked.

Before you delete a song, an album or an artist, the dialog says which of your playlists have it. A song with another copy that stays isn't counted, because the playlists go on playing that one.

File-removal operations are recorded in the deletion journal. Permanent deletion cannot be undone by reopening a finding. Maintenance fixes that move files into the deleted-files quarantine are recorded as quarantine operations instead; the confirmation for that action describes the move.
`
        },
        {
            id: 'lib-redownload',
            needs: 'admin',
            title: 'Track Redownload',
            lede: 'Replace a track with a better copy from a different source or quality.',
            body: `
A 3-step wizard guides you through redownloading a specific track:

::: steps
1. **Choose metadata source** — confirm the correct track identity (Spotify, iTunes, or Deezer match).
2. **Choose download source** — search across all configured download sources (Soulseek, Tidal, Qobuz, YouTube, HiFi, Deezer) and pick a specific result.
3. **Download & replace** — the new file replaces the existing one with updated metadata and tags. The one you had is marked in the list, and if the download fails it says so and your file stays.
:::
`
        },
        {
            id: 'lib-issues',
            needs: 'everyone',
            title: 'Library Issues',
            lede: 'Problems people reported by hand — the manual issue tracker.',
            body: `
The Issues page is the **manual issue tracker**: nothing here is ever written by a scan — every row is a problem reported by a person (profiles can file them from library pages and the player). Automated scan findings live in **Library Maintenance** on the Tools page, a deliberately separate surface.

![Library Issues page with reported problems and status counters](lib-issues.jpg)

Issues are grouped by category — wrong track, wrong metadata, wrong cover, wrong artist, wrong album, duplicate tracks, missing tracks, audio quality, incomplete album, other — each with a status (**open**, **in progress**, **resolved**, **dismissed**) and a priority (**low**, **normal**, **high**). Filter by status and category to work through them, and update issues individually or in bulk.

> [!NOTE]
> The **"witness me"** type-the-phrase confirmation doesn't live here — it gates bulk orphan deletes in **Library Maintenance**: a delete targeting more than 20 orphan findings where at least one finding carries the backend's \`mass_orphan\` flag. But the current backend never sets that flag — when the orphan-file scan trips its mass-orphan guard (over half the scanned files look like orphans, which usually means a DB↔filesystem path mismatch rather than real orphans), it refuses to create any findings at all, so the confirmation can't trigger today.
`
        },
    ]
});
