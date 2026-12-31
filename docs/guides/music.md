# Music

## Dashboard

<p align="center"><img src="../../assets/dashboard.png" alt="The music dashboard" width="900"></p>

The home screen is split in two: your music on the left, the machine on the right.

- **Hero** with a greeting, your library size, one-click **Quick Scan** and a menu for deep scans, match verification, repair and database backups.
- **Worker orbs**: every enrichment worker lives on its own animated stage. They drift while resting, pulse when busy, turn red on errors, and fly home into a grid of controls when you hover.
- **Library Radio** and **Your Mixes**, **Recently Added / Fresh Releases / SoulSync Charts** (when [MetaSync](metasync.md#metasync--soulsync-charts) is connected), and **Recently Played** (tap a song to play it again; repeats fold into one card).
- **Playlist sync health**: one honest number for how much of your playlists you own, the playlists missing the most, sorting by missing / last synced / next run / name, and running syncs pinned to the top.
- **Up next**: the next automations to fire, with run and pause on hover.
- An **alerts band** that stays invisible until a connection actually breaks.

## Playlist sync

Bring a playlist in from anywhere, keep a mirror of it, and keep your media server's copy in step on a schedule.

- **Add playlist**: paste any link and SoulSync works out the service and imports it. Or open a connected account and press **Import** (or **Import all**), drop a CSV / TSV / TXT / M3U file and map its columns, drop a hundred of them or a ZIP at once, let a watched folder take them in by itself, or bring over a NewPipe backup. You land on the imported playlist under Mirrored, already identifying itself in the background.
- **Mirrored library**: every playlist as a card whose artwork carries its state (a coverage ring, a pulse while syncing, desaturated when something's wrong). Filter by *Needs attention / Working / Discovered / Scheduled*, search, sort, bulk delete.
- **Smart playlists**: rules over your library (genre, year, plays, last played, rating, BPM, key, file type and more, all or any, with groups, plus up to five songs it should sound like) that keep a playlist filled by themselves, with the songs shown as you write them.
- **Several songs at once**: tick songs to play, queue, move, copy or remove them together, with one **Undo** for all of it.
- **Get another copy** of a song right from the playlist when the file is bad or the wrong version. It keeps its place everywhere.
- **Lidarr can follow a playlist**: each playlist can have a private link for Lidarr's Custom List, with the artists of the songs you don't have (or all of them).
- **Pins and your own order**: keep playlists at the top and drag the rest where you want them, per person, the same in the player.
- **Playlist folders**: put playlists in folders, and folders in folders, in the player and on the Playlists page. Drag a playlist onto one, use its menu, or move several at once. Everyone has their own.
- **A setlist as a playlist**: paste a show from setlist.fm into the player (**Playlists > Add by link**, or the search box) and you get it in the order they played it. Paste the artist's page and you get everything on their current tour, read again whenever your playlists refresh. A cover is credited to who wrote it, so it's found. Needs a free setlist.fm key (Settings > Connections > Concerts).
- **A playlist for a drive**: share driving directions from Google Maps and paste the link the same way. You get music by artists from the towns on the way, about where you pass them, as long as the drive. No keys. OpenStreetMap works out the route, so it sees where you start and end; SoulSync keeps neither the link nor an address.
- **Says when a playlist is gone**: deleted, private or signed out at its service, in words on the card. The songs stay.
- **Delete a playlist with the songs it downloaded**, when nothing else wants them. They go to the deleted files, not for good.
- **Suggested songs** for each of your playlists, by sound and by artist, each saying why, and an order **By sound** that lets every song lead into the next.
- **Discovery**: matches each source track to real metadata with live progress. Fix any match by hand (including by MusicBrainz ID), retry the failures, or let **Wing It** make best-effort guesses that you can review later in the **Wing It Pool**.
- **Sync modes**: *Replace*, *Reconcile* (edit in place, keep the server playlist's image and description) or *Append*.
- **Schedules**: per playlist, from hourly to weekly, or on a drag-and-drop **Auto-Sync board** with a live pipeline monitor and run history. A scheduled pipeline does refresh → discover → sync → download missing, unattended.
- **Server playlists**: a side-by-side **compare editor** for Plex / Jellyfin / Navidrome (matched, missing, extra). Swap versions, find and add, unmatch a wrong pairing while keeping the track, reorder to match the source, export M3U.
- **Renamed files stay on your playlists**: Jellyfin takes a renamed or moved file for a new song. SoulSync looks up its new id before it writes a playlist, and in every library update. Tried on Jellyfin 10.8 to 12. After Organize, an undo or a fixed file path moved files, any media server is asked for one scan, so it finds them again right away.
- **One song under two names of its cut**: "Sandstorm" on a playlist is your "Sandstorm (Radio Edit)" when both are as long as each other, so it syncs instead of being downloaded again. Live versions, remixes and extended mixes stay songs of their own.
- **Export** any playlist to Spotify, Deezer, ListenBrainz or a JSPF file.

<details>
<summary><b>More playlist features</b>: Beatport, bootlegs and remixes, rotating playlists, cover art</summary>

<br>

- **Adopt a server playlist**: a playlist made on the server can be adopted into My Playlists to manage it here (smart playlists stay the server's).
- **Shared playlists**: **Share** one of My Playlists with other profiles on the server as an *editor* (adds, removes and reorders songs) or a *viewer* (plays it). Each song shows who added it, the playlist shows the latest changes ("Sam added 3 songs"), members can leave or keep their own copy, and if the owner's profile is deleted the playlist goes to the editor who joined first. Only the owner renames, syncs or deletes it. Mirrored playlists follow their source, so they stay single-owner. A kids profile on a shared playlist doesn't see the owner's explicit songs, and a profile with its own library plays its own copies.
- **Keep changes made in your music apps**: a switch in your own playlist's Settings. Songs added to or removed from it in a Navidrome, Plex or Jellyfin app come back to SoulSync on the next sync instead of being undone.
- **Don't count plays from this playlist**: a switch in any playlist's Settings (yours or mirrored), for sleep or kids playlists. Songs played from it stay out of your listening history, stats, mixes and Last.fm / ListenBrainz scrobbles, the same way a private session does.
- **Beatport**: Top 100, Hype 100, top 10 lists and releases, and a full genre browser.
- **Organize by playlist**: optionally download a playlist into its own folder.
- **Bootlegs, edits and unofficial remixes**: turn on *Find uncatalogued tracks* in a playlist's Settings and the tracks no catalog has are searched for by the playlist's own artist and title on every sync. A file is only taken when its name says it is that exact version, so the original never stands in for a remix of it, and it is tagged from the playlist.
- **Rotating playlists**: turn on *Rotating* in a playlist's Settings and a song it downloaded is removed once it leaves the playlist. Anything you played, favourited, rated or still have in another playlist is kept, and removals wait for your approval until you turn dry run off.
- **Playlists outside the library**: turn on *Keep out of the library* in a playlist's Settings (or keep a mix that way) and what it downloads goes into a folder of its own. The songs play from the playlist, in the player and in music apps, and come into the library when you like or add one. A song that left the playlist is deleted a day later. Plex, Jellyfin and Navidrome don't see them.
- **Playlist covers**: playlists keep their source's own artwork, and any playlist (mirrored, yours, or a request list) can take your own cover: upload one, use a song's artwork, or paste a link. *Restore original cover* puts the source's back. Your cover survives refreshes and syncs to Plex, Jellyfin or Navidrome.
- **Cover art**: *Generate cover art* in any playlist's ⋯ menu, or a click on the cover in the player, makes one. Five looks are drawn on your server from the playlist's own album covers (a collage, big type, duotone, haze, poster), with no key and no waiting. **AI image** paints one from its genres, mood and era with [Pollinations](https://pollinations.ai): free with no key (one image every 45s, small Pollinations mark), or add a key in Settings to lift both. Try another, show the playlist's name on it or not, or use your own picture. It survives refreshes and syncs to your server.

</details>

## Search & downloads

One search box with three modes, and a note button that identifies what is playing.

- **Identify a song**: the note button in the search field records a short clip (or takes an audio file you drop in) and asks Shazam to name it, then opens the song's usual analysis box with Add to Wishlist. The clip goes to Shazam, a third-party service; SoulSync does not keep it. Microphone capture needs an https address; over plain http the button offers the file path instead.
- **Catalog**: search Spotify, Apple Music, Deezer, Discogs, MusicBrainz or Amazon, or **All sources** at once with the same release shown once. What you already have comes first, songs and albums included, ready to play before any source answers. Results show *In library* and *In wishlist*; albums open a download-missing view, artists and labels open their pages.
- **Videos**: official music videos from YouTube, downloaded straight into your library.
- **Files**: search a download source directly (like classic Soulseek), filter by format and quality, then choose how it comes in:

| Mode | What happens |
|---|---|
| **Download as-is** | Untouched, into your music library folder |
| **Enriched download** *(recommended)* | Each file is matched to a real release, tagged, given cover art and filed |
| **Tag it yourself** | For bootlegs, live sets and mixtapes |

Paste a YouTube link (a video, a short, a music.youtube.com song or a playlist) into the Files box and it shows exactly that video instead of searching. A playlist lists its videos (up to 200) to download all or just the ones you tick.

### Sources

Use one, or build a **hybrid chain** in the order you prefer. If a source can't meet your quality profile, SoulSync falls through to the next.

| Source | Notes |
|---|---|
| **Soulseek** | via slskd. Whole-album grabs from one peer (**Only take whole albums** passes over a folder that misses a song), peer quality scoring, search throttling, free-disk guard. When slskd loses its Soulseek login (a ban, a reconnect), downloads wait for it with a banner and a **Soulseek Logged Out** automation trigger, then resume from the same peer |
| **Tidal** | device-flow login, up to FLAC 24-bit Hi-Res |
| **Qobuz** | up to Hi-Res Max (24-bit/192 kHz) |
| **Deezer** | ARL token, FLAC → MP3 320 → MP3 128 fallback |
| **HiFi** | free lossless via public instances, no account, automatic failover |
| **YouTube** | yt-dlp, cookies supported; can keep yt-dlp up to date by itself |
| **SoundCloud** | anonymous; a free account's token gets the original file when the uploader allows downloads |
| **Lidarr** | hand an album to Lidarr's indexers: an album request is one lookup (by MusicBrainz release group when known), one add and one search, then SoulSync imports the tracks. In a hybrid chain a "Whole album via Lidarr" switch in the download dialogs and the wishlist picks Lidarr or the next source |
| **Torrent** | Prowlarr and/or Jackett search; qBittorrent, Transmission, Deluge or aria2; seeding goals; archive extraction; an option to start SoulSync's torrents on a qBittorrent that adds them stopped |
| **Usenet** | Prowlarr search; SABnzbd or NZBGet, sent the NZB file itself (no Prowlarr link or api key in their queue); remote path mappings |

> [!NOTE]
> Amazon Music is retired as a download source. The public proxy it relied on is gone, and saved chains drop it on their own.

**Download pacing.** Some services watch how much an account streams. Qobuz, Tidal, Deezer, HiFi, SoundCloud and YouTube can each start at most one track every N minutes (a source's settings, then **Download pacing**). Off by default. A search, or a track that fails before it starts streaming, doesn't count; once a stream starts, the wait stands even if it fails. In a hybrid chain the next source takes the track while one cools down; in best-quality mode the track waits for the better file unless another source has one as good. A track only that source has waits for it and starts by itself when the time is up, oldest first, through a restart too. Waiting tracks show on the Downloads page with when they start, and cancel from there.

### Downloads page

Live batches with speed and ETA, "download this next", and a step-by-step detail sheet on every download (found, downloaded, verified, imported).

- Manual search on failed tracks, and play straight from finished ones.
- Per-track audit trails: lifecycle, embedded tags, lyrics.
- A **Review** queue for anything that needs a human.
- A **Clients** pane that manages slskd, your torrent client and your usenet client from one place.
- **Your own torrents are left alone**: one that was in your client before SoulSync wanted it is never removed or limited, and a private tracker's stalled torrent keeps running.
- **Bad files aren't tried twice**: a download that was broken or the wrong song is skipped for 90 days, until you ask for it by hand.

## Quality, verification & tagging

- **Quality profiles**: named profiles built from a ranked ladder of formats, bit depths, sample rates and bitrates, with a cutoff. Start from *Audiophile*, *Balanced* or *Space Saver*, then assign profiles per playlist, artist or wishlist item. **Upgrade until cutoff** keeps chasing a better copy, and a file is only ever replaced by a measured upgrade. **Upgrade whole albums** does it per album instead: the complete release from one source, checked file by file, swapped in all at once or not at all.
- **Verification**: AcoustID fingerprinting (link your AcoustID account once in Settings: lookups need it from 1 January 2027), real-audio checks with ffmpeg (catches padded previews), a full read of every download in any format (one with sound missing is quarantined and the next candidate tried), silence, duration (with an adjustable tolerance) and integrity guards, and a **fake-lossless** detector. Songs AcoustID has no entry for wait in Review, or are approved by their MusicBrainz ID and length if you turn that on.
- **Give back** (opt-in, off by default): send what SoulSync identified back to the open databases it uses. AcoustID fingerprints with their MusicBrainz recording for songs it is sure of (matched by fingerprint or MusicBrainz tags, lengths agreeing), ISRCs from your tags that a MusicBrainz recording lacks (under your MusicBrainz account), and an **Add to MusicBrainz** button that opens MusicBrainz's add release form filled in for albums it doesn't have, for you to check and submit. Slow, under your own accounts, never sent twice.
- **Quarantine & review**: anything that fails is held with its reason and uploader. Approve it, recover it to staging, or delete it. Removed files go to a **recycle bin** with configurable retention. The trash icon at the top of the Library opens it. Review stays quiet on its own: near-misses leave once a later candidate for the same track imports, automatic quality upgrades never send anything to Review (your current file stays), and old items can age out after N days (off by default). All of it lands in the recycle bin, restorable.
- **Genres**: strict genre filtering keeps only the genres on your list. One that isn't becomes its nearest parent that is (Pop Punk → Punk Rock, Deep House → House, from beets' genre tree plus your own `child -> parent` lines) instead of being dropped, and one **Max genres** limit applies to downloads, Write Tags, Genre Enrichment and Genre Tag Cleanup alike.
- **Tagging**: Picard-style **MusicBrainz release preflight** pins one release per album so every track agrees. Tags are written with mutagen (ID3v2.4, FLAC, Vorbis, MP4), enriched in the order you choose. What the library learns later (a genre, a year, a track total) is filled into the tags a file left blank on its own, never over a tag the file has, and every fill can be undone from **Tools → Filled Tags** (**Fill empty tags automatically**: fill only, fill and update, or off).
- **Extras**: preferred-source cover art with a minimum size, synced lyrics from LRClib, **ReplayGain 2.0** (track + album; Opus gets RFC 7845 R128 tags), optional lossy copies (MP3 / Opus / AAC), and **atomic album publishing** so half-downloaded albums never appear in your server.
- **File organization**: templates for albums, singles, compilations, playlists, music videos, podcasts and audiobooks (`$albumartist/$album/$track - $title` and friends). Every template shows the path it makes right under it as you type.

<details>
<summary><b>More on naming templates</b>: release labels, explicit badges, same-name artists, lookalike characters, Lidarr's layout</summary>

<br>

- **Release labels**: beets-compatible `$atypes`, so `[2017][EP][Live] Audiotree Live` and a plain `[2019] Tokyo` come out of the same template.
- **Explicit and clean**: `$explicit` / `$contentrating` badges (`[E]`, `[C]`) so explicit and clean versions never share a filename.
- **Artists that share a name**: `$albumartistclash` / `$albumartistinfo` / `$albumartistcomposite` (MusicBrainz disambiguation, else country and genre) so two artists called Nirvana get their own folders.
- **One name per artist**: downloads are filed and tagged under the name your library uses, found by id, so a source that still says "Machine Gun Kelly" files into your `mgk/` folder, and an iTunes "Δέσποινα Βανδή" into your `Despina Vandi/` one. Set your own name per artist in **Artist Settings**.
- **Lookalike characters**: an opt-in mode keeps `AC∕DC` and `What's Going On？` instead of underscoring them.
- **Lidarr's layout**: **Colons in names** picks how a colon is written (`Vol. 4_ Live` by default, or Smart's `Vol. 4 - Live`), and **Other symbols in names** set to Lidarr style writes `AC+DC` instead of `AC_DC` and a run of the same dot, dash, underscore or space as one. `$albumartistthe` moves a leading The, A or An to the end (`Beatles, The`) and `$albumartisttheletter` gives the first letter or digit among its first two characters, else `_` (`B`). Lidarr's default artist folder is `{Artist Name}`; with Smart and Lidarr style, `$albumartisttheletter/$albumartistthe/$album ($year)/$albumartist - $album - $track - $title` gives the artist and album folders of its custom Artist Folder Format `{Artist NameFirstCharacter}/{Artist NameThe}`, while disc folders and file names follow SoulSync's own settings, which can now match Lidarr's too: `$media` is the disc's format (`CD`, `Digital Media`, `12" Vinyl`), so `$media $disc` is Lidarr's multi-disc folder `{Medium Format} {medium:00}` (`CD 01`), and Lidarr style trims and squeezes each folder and file name by Lidarr's rules.
- **Live preview**: the path under each template updates as you type, for a plain, explicit or multi-disc release, an artist that shares its name, or a name full of symbols.

</details>

## Discover

A personal front page shaped by your library, your listening and your watchlist.

- **Start Here**: a "next best move" card plus zones for *For You*, *New & Missing*, *Your Taste Map* and *Browse & Build*.
- **Mixes for right now**: what you play on a Tuesday morning or a Saturday night, a style and decade you've been in lately, the best of an artist you're on, old favourites you haven't played in a year, and songs you own by artists you love and have never heard.
- **Sounds of your library**: your own songs sorted into scenes by how they sound, a fresh shelf every week, the ones nearest your taste first.
- **Don't learn my taste from this**: a song, an artist, a playlist or a mix (the kids' songs, a sleep playlist) stops shaping what you're recommended. Its plays still count in your stats, and it can come back any time.
- **Your Mixes**: *Fresh Tape* (new from artists you follow), *The Archives* (your Spotify Discover Weekly, refreshed weekly), *Hidden Gems*, *Popular Picks*, *Discovery Shuffle*, *Your Listening Mix*, and decade *Time Machine* mixes. Download or sync any of them to your server.
- **Upcoming concerts**: a Discover shelf and a full list of every concert within your radius by artists you watch, own, play or are recommended, your own artists first, each saying why, from one area search the inbox shares. Your area is a city or postal code you type, never your IP. Exports to your calendar, one show or all of them.
- **Further out**: artists one step past your recommendations, each saying which of them it comes via. The adventurousness dial sets how far it reaches.
- **Build a mix**: describe a mix once (seed artists, genres, tags, genres it never has, years, tempo, songs it should sound like, deep cuts, and how much comes from your library, discovery, trending, new releases, your recent listening and your country's chart), see the songs as you change it and why each is there, and it renews itself daily, weekly on the days and hour you pick, or on any automation trigger. Every renewal is new: last time's songs rest. Keep it as a playlist and that playlist renews, syncs and downloads with it. One-tap starters fill it in from your own listening.
- **A full Discover from day one**: a new profile sees trending picks from Deezer's genre charts, SoulSync Charts and Beatport, each saying where it came from, plus a banner to connect ListenBrainz or Last.fm or **pick five artists you love**. Picks seed that profile's recommendations straight away instead of waiting for a scan.
- **Adventurousness dial**: drag from "safe" to "deep cuts" and the recommendations re-rank live. Each profile has its own dial; one that never turned it follows the default set in Settings.
- **Shelves**: Recommended artists, Because you listen to…, New releases for you, New in your genres, Albums you're missing, More from your labels, Deep cuts.
- **More like this, less like this, not now**: on every recommendation. Your answers move the artist, and after a few of them the kind of music too, everywhere: recommendations, mixes, radio and the pool playlists. What you play a lot is left alone.
- **What you love counts**: Liked Songs, songs you starred or rated highly on your media server, and the artists on your Watchlist seed recommendations, Daily Mixes and stations next to what you play, per profile, weighed against your own play counts.
- **Holiday music in season**: Christmas songs found by their album's genre, title or a flag you set on an artist, album or track stay out of mixes, radio and generated playlists outside the season you pick (Nov 15 to Jan 6 by default, or always, or never). In season a Holiday mix shows up, and an optional Holiday genre tag lets Navidrome and AudioMuse filter them too.
- **Secondary library**: holiday albums (or a genre or album title you choose) are filed in a folder of their own, decided per album so one is never split, with a preview-first move for the albums you already have. Your media server can show that folder as its own library, and SoulSync still counts it as owned when the server account loses access, with a warning after the scan.
- **More libraries**: as many more folders as you want after the secondary one (classical, karaoke, an underground library for music no metadata source matched), each with its own rules: genre with parent genres (baroque counts for classical), whole words in the title, artist or genre, or no metadata match (only once enrichment looked and found nothing). Asked in your order, the first match wins. Preview, then Move files the albums you already have in the background, copy-checked across drives.
- **Stations**: endless artist radio, or a stable 40-track snapshot you can download or sync.
- **Outside picks**: **Deezer Curated** editorial playlists (no key needed), **ListenBrainz** recommendations, what **listeners like you** played last month and you haven't, and **Last.fm Radio**.
- **Music news**: stories from 72 music sites (Pitchfork, NME, Stereogum, XXL, Metal Injection, Mixmag and more, in groups you can narrow to), with **For you** showing the ones about your artists: your Watchlist, the artists you play most, and your library, aliases included. One-word names like Tool or Low only count when the site tags them or the story clearly means the band. Stories about artists you watch or play land in your inbox. Headlines link out, and admins can turn feeds off or add their own.
- **SoulSync Charts**: what the SoulSync network is wishlisting, keeping and playing this week, as playlists that open ready to sync (needs [MetaSync](metasync.md#metasync--soulsync-charts), and the shelf hides itself without it).
- **Build a playlist** from 1 to 5 seed artists.
- **Artist Map & Artist Web**: your library as a full-screen map. By genre, by who sounds like whom, with the artists you're missing around it, your Watchlist, any genre, or outward from one artist. Search it, hear a preview, watch somebody or start their radio, and see who lies between any two artists.
- **Playlist Explorer**: turn any playlist into a tree of its artists and albums, then wishlist the gaps.

## Library & artist pages

- **Library**: every artist, filterable by letter, watch state, and which metadata sources each one is (or isn't) matched to. Export as JSON / CSV / text / M3U.
- **Songs**: every song you own, searchable by title from any library view. Each one shows its album and file quality so copies are easy to tell apart. Play it, add it to a playlist, and (admins) delete it.
- **Fix a wrong match** by pasting the artist's link or ID from Spotify, Apple Music, Deezer, Discogs, Tidal, Qobuz and more. The watchlist follows the fix.
- **Open in Picard**: an admin can hand an album or songs to MusicBrainz Picard from their menu. When Picard runs on another computer, you get links it understands instead.
- **Artist pages**: full discography with ownership, and live records, compilations, soundtracks, remixes and spoken word in sections of their own. Live completion bars for albums / EPs / singles, a bio, tags and listener numbers (Last.fm first; without a working key, TheAudioDB or Wikipedia, MusicBrainz, ListenBrainz and Deezer fill in and say so), top tracks, a flame on each album's most played tracks (Last.fm), similar artists, who is in the band and the bands someone is in (MusicBrainz), a **music video player**, and **concerts** (Ticketmaster dates and Setlist.fm setlists you can play from your own library).
- **Gap-fill** pulls in releases your other metadata sources know about.
- **Every kind of music file**: FLAC, ALAC, WAV, AIFF, WavPack, APE, DSD (DSF and DFF), MP3, AAC, Ogg, Opus and WMA are found, imported and read with their tags.
- **Live folder watching**: copy an album in, retag it elsewhere, rename or delete files by hand, and the Library catches up a few seconds later, one album at a time, with no scan. Moved files keep their plays, padlocks and history (undoable from Tools). Local disks are watched live, network shares checked on a timer; temp files, half-finished copies and SoulSync's own writes are ignored, and a drive that goes away is never read as a mass delete. Settings → Library → Folders shows every watched folder and how.
- **Your media server's folders** (Settings → Library → Folders → Music): every folder Plex, Jellyfin or Navidrome keeps music in, whether SoulSync scans it, and how much of it SoulSync can read directly (a sample of real files from each folder). A folder SoulSync sees but doesn't scan adds as a library folder in one click; one it can't see says why, with the compose volume line in Docker. Names don't have to match: SoulSync finds `/data/music` as its own `/music` on its own, and a folder override covers the rare setup it can't work out. Help warns when SoulSync can read less than half of the server's music.
- **Use a file you have**: fill a missing song from your library, your folders or the computer you're sitting at instead of downloading it, or put your own file in place of the one a song has. It's listened to and checked first, and a replaced file waits in the recycle bin.
- **Play the best copy**: the same recording on two releases (a 128 kbps MP3 on a compilation, a FLAC on the album) plays from the better file everywhere, and a playlist sent to your media server uses it too. Only exact matches count (same recording id, artist, title, version, explicit flag and length), files never change, and it's off until you turn it on.
- **Label pages**: a label's full catalog with owned / missing filters. Follow a label for new releases or its whole backlog.

<details>
<summary><b>Admin tools on an artist page</b>: enhanced view, fix matches, the review padlock</summary>

<br>

- **Enhanced view**: inline tag editing, bulk BPM / mood / style edits, and writing tags to files with a diff preview. **Use File Tags** takes the Library's metadata from your files instead (fields, album year, and which album a track is on) and can release those values again later. Also ReplayGain, reorganize with a path preview (the artist page counts the files a rename would move, per album), move an album to another artist (the files move, nothing is left behind), fill a wanted or missing track from a file you already have (**Use a file I have**, on an album's missing row or a wishlist row: pick a track from your library, it moves and is retagged with no copy, or a file from your library, music, import or downloads folders, it goes through the normal import; every pick is fingerprinted first and one that sounds like another song needs "use it anyway"; a file in a read-only folder is linked where it is) or copy one and keep the original (**Copy a track here**), re-identify a track, remove a leftover row with no file that a retag left beside the song, redownload with source picking, and delete (database only, or files too).
- **One artist under two names**: **Link alias** shows both names as one artist. **Move the music here** goes further: the other name's albums become this artist's, new downloads and imports under it are filed and tagged as this artist, and the window goes on to the tag and folder previews for the files you already have. A search that finds nothing tries the linked name too. Unlinking brings the albums back.
- **Fix matches**: change artwork from any source, inspect the database record, and forget wrong matches per source.
- **Other versions writes the edition into your files**: pick an album's edition and the preview shows, file by file, the tags that change (track and disc numbers, disc count, date, MusicBrainz release id, label, barcode). **Switch and retag files** writes them after a confirm. Files are matched by recording first, then number and title together, never by number alone; a file that can't be placed for sure keeps its tags and is listed. Old release tags the new edition lacks come out. Read-only folders, files outside the library, download folders, hand-tagged files and files changed since the preview are left alone. Runs in the background, tells Plex / Jellyfin / Navidrome, and undoes from **Tools > Filled tags**.
- **Lock what you have reviewed**: the padlock on an album or artist marks it reviewed and keeps every automated job off it: scans, enrichment, repair jobs, retags, reorganize and upgrades. Switch off any part you still want handled. Missing tracks still download, a missing or damaged file is still reported, and anything you do by hand still works. The sheet shows what the lock kept away and whether a file changed since your review. Filter artists by **Reviewed** / **Not reviewed**, and the Albums view by **Locked** / **Unlocked** (Filters button, alongside the Wishlist and metadata filters).

</details>

## Watchlist & wishlist

- **Watchlist**: follow artists and labels, and SoulSync scans for new releases on a schedule.
  - Per-artist rules: albums, EPs, singles, live albums, live tracks, remixes, compilations.
  - MusicBrainz release status (Official, Promotion, Bootleg, ...), library wide or per artist.
  - One edition per album (the original release or the most complete), with clean copies left out.
  - Lookback windows, scan source and auto-download.
  - The **Artist Inspector** shows linked IDs per provider and recent releases, and a **Blocklist** keeps out things you never want.
- **Wishlist**: everything wanted, retried automatically with progressive backoff.
  - Browse it as a **Nebula** (an orb per artist, grouped by what's stuck: no match found, or downloaded then rejected) or a dense list.
  - Open an artist to see why each track failed in plain words, retry it, or pick a source by hand.
  - Export it as CSV or JSON (the video wishlist too: everything, movies, TV shows or anime).
- **Requests**: Overseerr-style, for music too. Profiles without download rights add to their wishlist like anyone else, and the scheduled run only downloads what an admin or a moderator approved. Per kind (music, movies, TV, audiobooks), approved requests can wait for you to pick the exact release instead of grabbing the best match. The songs a playlist sync asks for arrive as one request under the playlist's name, approved whole or song by song. Asks waiting on you turn the Requests badge amber and put a "needs your attention" row with a Review button on the dashboard.

## Import

An inbox for everything in your staging folder, with a Picard-style matcher.

- Drag files or folders into the browser to upload them.
- SoulSync identifies each folder by exact IDs first (Spotify links in tags, ISRCs), then tags, filenames and AcoustID.
- A **confidence line** decides what imports on its own, what waits for review and what needs identifying.
- The matcher lines each file up against a release's tracks, with length and quality side by side, so mismatches are obvious before anything moves. Drag to re-pair, and fingerprint a folder when tags lie.

## Tools & library maintenance

- **Library health score** with a findings inbox that turns thousands of findings into a few decisions, and **Fix all safe** for metadata-only repairs. A **Fix automatically** switch per kind of finding picks what fixes itself (downloads and file moves only when you switch them on).
- Findings sorted by what a fix would do (safe, needs your call, review only), **undo** on every dismiss, and keyboard triage (`j` / `k` / `f` / `d`).
- **Over 40 maintenance jobs**, each with its own schedule.
- **Database updater** (incremental, full refresh or deep scan), manual library matching, a metadata cache browser, and **config export/import** (optionally with credentials).
- **Backups** on one page under Settings > System: every database (music, video, player, audiobooks, games) with what each backup holds, back up now, restore and delete. Each backup is checked, the newest five are kept, a restore verifies first and keeps what was there, and the encryption key file can be downloaded. A damaged database is reported in the bell and can be **repaired** in place, or restored from the newest healthy backup.
- **Everything in one file**: one zip with every database, every profile's in-game saves, profile pictures and playlist covers, and a manifest with a checksum for each file, streamed to your browser. The encryption key goes in only when you tick it. **Restore from a file** uploads it in pieces (a big library is fine), checks every file, each database and the key, shows what would change, and after you confirm swaps it in at the next start with what was there kept. Moving SoulSync to a new server is one download and one upload.
- **Tasks** under Settings > System: every background worker on the music and video side in one list, running, idle, paused or failed, what it's on, its last run, and **stuck** when it has gone far longer than its own normal. Pause, resume, stop and clear stuck right there.
- **One Activity view**: running jobs and recent history from every job system (games, automations, repair, downloads, scans, video jobs, overlays, backups) in a drawer you open from any page.
- **Server Comparison** (admins): SoulSync's artist, album and track counts next to your media server's, with what's linked and what isn't. **Read the Server** reads every track the server has, **Only on the server** and **Not linked** list the difference, and **Link** writes only the confident matches.
- **Outage pauses**: a service that keeps failing (MusicBrainz, Deezer, ListenBrainz, Last.fm, Spotify, Apple Music, Discogs, AudioDB, the Cover Art Archive, fanart.tv, Ticketmaster, setlist.fm, CritiqueBrainz, OpenStreetMap, Wikidata, Amazon Music) is paused for a while instead of every request waiting out its timeout, and the enrichment workers wait instead of marking your library "not found". One call checks when the pause ends; the API monitor and Tasks say until when, with a **Resume** button.
- **Update file locations** after moving the music library folder: the library's records follow the files to the new folder (checked, grouped by folder, undoable; scans do it on their own once the old folder is gone).
- **Path mismatch moves you can undo**: a path fix plans the move again from today's settings before anything moves, never files a song outside your library folders, moves between library folders only when you allow it, and keeps every run under **Tools > Path Mismatch Moves** with undo.
- **Removed library folders**: take a music folder out on purpose and SoulSync asks whether to keep its songs or check the folder. The check shows what's still there, what you have a copy of elsewhere and what would be looked for again, then marks only what's really gone as missing. Folders removed before that are listed under Tools.

<details>
<summary><b>What the maintenance jobs cover</b></summary>

<br>

| Area | Jobs |
|---|---|
| **Files** | dead and orphan files, corrupt-file detection, fake-lossless detection, short preview tracks, empty folders, path drift |
| **Duplicates** | duplicate detection, single/album dedup |
| **Tags & metadata** | AcoustID scanning, metadata gaps, MBID mismatches, album tag consistency, track numbers, release years, unknown-artist and comma-artist fixes, genre cleanup and enrichment, BPM backfill |
| **Fillers** | cover art, lyrics, ReplayGain, artist NFO files |
| **Collection** | album completeness, discography backfill, quality upgrades, quality profile audit |
| **Bulk changes** | lossy conversion, reorganize, re-tag |

A dead file whose song is still on disk (renamed outside SoulSync, or a second record a media server's new id made) says where SoulSync looked and where the song is, and **Use the file that's there** makes them one, keeping plays, ratings and playlists; scans do it by themselves when the match is clear. Library Re-tag writes SoulSync's info into your files and Use File Tags takes your files' tags into SoulSync: only one of the two can fix itself.

</details>

## Listening stats & scrobbling

- **Listening stats**: plays, time, top artists / albums / tracks, genres, when you listen, streaks, and how much of what you own you actually play.
- **Your Year**: a full-screen, Wrapped-style story of your year, with your streak, biggest day, top genre and a calendar of every day, played over your own top songs in full. Save it as a "Your <year>" playlist, export the card as an image or the whole story as a video cut on the beat of your soundtrack, and from December 1 the dashboard tells you it's ready.
- **Scrobbling** to Last.fm and ListenBrainz from Plex, Jellyfin, Navidrome and the web player. ListenBrainz is the recommended one: from 1 December 2026 Last.fm API keys need a Last.fm Pro subscription for everything but scrobbling. The players, the apps and the TVs also send **now playing** when a song starts, and a play is sent the moment it counts (half the song or 4 minutes) instead of in the next batch. Self-hosted **Maloja** and **Koito** work through the ListenBrainz card, with one-click address buttons.
- **Last.fm is optional**: without a key, or with one Last.fm no longer accepts, top tracks, similar artists, Radio and Your Artists fill in from ListenBrainz, Deezer and your own plays, the album flame ranks tracks on ListenBrainz listens (ListenBrainz top tracks need a connected ListenBrainz account), and earlier Last.fm answers stay cached.
- **Discord status**: the song you're playing, with its cover and how far in it is, on your Discord profile, from the web player, the sidebar player, the apps and the TVs. Off until you turn it on, and nothing shows in a private session. On the computer SoulSync runs on it's one switch; for Discord on another computer you download one small Python file and run it there.
- **Per-profile**: a profile with its own Plex account, Jellyfin user, ListenBrainz or Last.fm gets its own stats and recommendations, and can scrobble its plays to its own account.
- **History import** from Last.fm, ListenBrainz, Maloja and Koito, and **Spotify streaming history** from Spotify's privacy export (account data or extended history). The export is read in your browser and only music plays are sent; plays under 30 seconds, podcasts and private-session plays stay out. Plays already in your history from ListenBrainz or Last.fm aren't doubled, it can count in Stats and Your Year or feed only your mixes and recommendations, and **Remove this import** takes it back out. **Jellyfin** with its Playback Reporting plugin brings every old play too, on its own. **YouTube Music history** comes in the same way from a Google Takeout (watch-history.json): only YouTube Music plays, turned into song and artist, with its own stats switch.
- **You and this artist**: on every artist page you've played, your plays, your rank for them, first and last listened, a year of plays per month, and the songs of theirs you play most.

## Sample Studio

Turn your library into a sample pack.

- Chop any track on a waveform, with BPM, a beat grid and onset points analyzed in the background.
- Shift pitch by up to 12 semitones either way, or type a target BPM to tempo-match a chop.
- Split a track into drums, vocals, bass and everything else, then chop from a single stem.
- Save chops to a stash as WAV or FLAC, and export the whole stash as a ZIP for your DAW.

## Podcasts & audiobooks

- **Podcasts**: discover via Apple Podcasts search or add any RSS feed (private and Patreon feeds included), OPML import/export, show notes and transcripts, and a watchlist that auto-downloads new episodes and cleans up old ones.
- **Audiobooks**: browse Audible's catalogue by genre, series, author and narrator, follow authors for new books, and fetch releases from Soulseek, torrent or usenet. SoulSync looks inside each release before downloading, matches your existing books to catalogue editions (across extra folders on other drives too), and keeps its own wishlist, blocklist and recycle bin.
- Both play in [the player](player.md#music-audiobooks--podcasts), on the web and in the app.

---

[All guides](README.md) · [Back to the front page](../../README.md)
