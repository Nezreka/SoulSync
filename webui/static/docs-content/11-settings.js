registerDocsSection({
    id: 'settings',
    needs: 'admin',
    title: 'Settings',
    icon: '⚙️',
    pages: [
        {
            id: 'set-services',
            title: 'Service Credentials',
            lede: 'Connect the services SoulSync uses for metadata, matching, and enrichment.',
            body: `
SoulSync needs credentials for the services it queries for metadata and enrichment. The Settings search finds any setting by name — handy when you're not sure which tab it lives under.

Settings save themselves a moment after you change them. The status at the top right says **All changes saved**, **Save now** while a change is waiting (click it to save straight away), or **Retry save** if a save failed. Rather save by hand? Turn off **Save settings as I change them** under System, General. Changes then wait for the save button, and leaving Settings without saving drops them.

![Connections, Servers and services: the service tiles grouped under Metadata, Scrobbling and Extras, each with its status in words](settings-services.jpg)

## Service list

- **Spotify** — Client ID, Client Secret, and Redirect URI (from the Spotify Developer Dashboard). Powers metadata, discovery, and playlist sync. Redirect URIs must be **HTTPS** for anything that isn't a loopback address (NAS, Docker, remote host) — see [Connecting services](#gs-connecting).
- **slskd** — slskd URL and API key, entered in the Soulseek sheet (Downloads › Sources). Powers Soulseek downloading.
- **Tidal** — Client ID, Client Secret, and Redirect URI. Log in with the Authenticate button — it opens Tidal's authorization page in the browser, and the callback is just a success page: close the window and you're connected.
- **Last.fm** — API key, API secret, and your username. Powers scrobbling, similar artists, and listening-history import. From 1 December 2026 a Last.fm API key needs a **Last.fm Pro** subscription; a key without one is refused, and the card says so. Scrobbling still works with it. For the rest SoulSync fills in from free sources: top tracks from ListenBrainz (needs a connected ListenBrainz account) or Deezer, similar artists from ListenBrainz or Deezer, similar tracks and Radio from Deezer, Your Artists from ListenBrainz or your own plays. Artist pages still get a bio, tags and numbers: the bio from TheAudioDB or Wikipedia, tags from MusicBrainz, ListenBrainz listeners and Deezer fans, with a small note under the bio saying where it came from. Answers are kept for a while and Last.fm data you already have is kept, so a key that lapses keeps what it already knew. The refused key is tried again every few hours, so subscribing puts Last.fm first again on its own (or click **Test**). History import has no stand-in: import from ListenBrainz instead.
- **Genius** — Client access token for lyrics.
- **Pollinations** — Optional API key for playlist cover art. Works without one (one image every 45 seconds, with their mark).
- **Qobuz** — Email and password, or a pasted auth token when login hits a CAPTCHA. Powers metadata enrichment and Qobuz downloads.
- **HiFi** — no credentials at all. Free lossless downloads from community-run hifi-api instances, which you add and health-check in the HiFi sheet (Downloads › Sources).
- **Deezer** — App ID, App Secret, and Redirect URI (OAuth), or an ARL token for playlist access and downloads. Powers favorites, playlists, and Deezer downloads, and plays [songs you don't own](#player-queue).
- **Discogs** — Personal access token for release metadata.
- **AcoustID** — audio fingerprinting and download verification. From 1 January 2027 AcoustID only answers when your own AcoustID account is linked. Paste the user API key from your acoustid.org account page into the AcoustID card. Once SoulSync ships its own application key, the card also has **Link account**: acoustid.org opens, you sign in (MusicBrainz, Google or an email address) and approve SoulSync, and it sends you back to Settings. The card shows the code too, with a copy button, for typing at acoustid.org/link on another device, and says Linked once you approve. SoulSync's own application key is used unless you set one of your own: AcoustID rate limits each application key across everyone using it, so your own key gets a limit of its own. Linking uses your own key too when it is saved first; an account linked before you saved it keeps SoulSync's key, and the card says to link again. A lookup AcoustID turns away for its rate limit is tried again a few times before the file is left for the AcoustID Scanner. Without a linked account after the cutoff, fingerprinting stops and says so (on the card, in scans and in the log) instead of failing quietly.
- **ListenBrainz** — User token (username optional) for listening-history import and scrobbling. The recommended scrobbler: free and open, no subscription. Self-hosted **Maloja** or **Koito**? Click its button under the card to fill in the address (it keeps the server you typed, else localhost on its usual port), then paste that server's API key as the token. History sync from Stats reads each one's own history.

Each service is a tile on **Connections › Servers and services**, with its status in words beside the dot. Click a tile to open its sheet; **Test** is at the foot of the sheet.
`
        },
        {
            id: 'set-giveback',
            title: 'Give back to MusicBrainz and AcoustID',
            lede: 'Send what SoulSync identified back to the open databases it names your music with. Off until you turn it on.',
            body: `
**Connections › Give back** has three switches, all off until you turn them on. Everything goes under your own accounts, a little at a time, and nothing is ever sent twice.

- **Send fingerprints**: AcoustID fingerprints, each with its MusicBrainz recording, the same submission Picard makes. Only for songs SoulSync is sure of: the file matched by fingerprint at import (or its MusicBrainz track tag names the recording), no tag names a different recording, it never failed a fingerprint check, and its length agrees with the song's to within three seconds. A name match alone never counts. Needs your AcoustID account linked on the AcoustID card. At most 20 fingerprints in one request every 15 minutes or so.
- **Send ISRCs**: when a file SoulSync is sure of carries an ISRC in its tags that its MusicBrainz recording lacks, SoulSync adds it under your MusicBrainz account (**Connect** opens MusicBrainz; approve SoulSync, then paste the code it shows). It checks each recording first and skips ISRCs MusicBrainz already has. One request a second at most. This needs SoulSync registered as a MusicBrainz application; until a release ships with that, the card says so.
- **Show albums to add**: lists albums SoulSync found on Spotify, Deezer, Apple Music, Tidal, Qobuz or Bandcamp that MusicBrainz didn't have when SoulSync looked. **Add to MusicBrainz** opens MusicBrainz's add release form already filled in (title, artist, type, date, label, barcode, track list with lengths, and the source page as a link). You check it against the source, fix what is wrong and submit it yourself. SoulSync never edits MusicBrainz on its own.

**Given so far** counts what each part has sent. **Send now** runs a batch without waiting for the next turn, at the same pace.

> MusicBrainz only takes ISRCs, barcodes, tags and ratings from apps; anything else is a person's edit. That is why albums open the form for you instead of being added automatically.
`
        },
        {
            id: 'set-media',
            title: 'Media Servers',
            lede: 'Connect Plex, Jellyfin, or Navidrome — or run standalone — for library scans and streaming.',
            body: `
Connect your media server to enable library scans, metadata syncing, and in-app playback.

![Media server settings: server connections for Plex, Jellyfin, Navidrome, Music Assistant and standalone](settings-media-server.jpg)

## Plex

One **Plex Server URL** field — no separate port. Paste a token, or use **Link to Plex** and enter the PIN at plex.tv/link. After linking, pick which music library to read from the dropdown.

## Jellyfin

One **Jellyfin Server URL** field and an **API Key**. After connecting, pick the user and the music library from dropdowns — there is no device ID to enter.

## Navidrome

**Navidrome Server URL**, username, and password. Navidrome auto-detects changes, so manual scans are rarely needed — the connection is still required for in-app playback and track scrobbling.

After downloads, Navidrome 0.58 or newer only scans the album folders that changed. That needs an admin account here; without one, or on an older version, it scans the whole library. Folders with new tags go in with the next of those scans.

**Least time between scans** (under the server picker, for every media server): on a very large library even that can be often. With 60 minutes, everything downloaded in an hour goes in one scan. A manual or scheduled scan never waits.

To see every edition of an album as one album in Navidrome, put \`PID.Album = "musicbrainz_releasegroupid|albumartistid,album"\` in its config file. SoulSync writes that id into the files of every album MusicBrainz knows. Navidrome then scans the whole library again; stars, ratings and play counts of the songs stay.

## Standalone

No media server at all: SoulSync itself is the player and library manager. Import your existing files into the Import Folder and let SoulSync organize them into your Music Library Folder.

> [!NOTE]
> Exactly one server can be **active** at a time — switching re-points scans, playback, and sync. The scans themselves run from the **Tools** page: *Library Scan* pulls the server's library into SoulSync, *Server Scan* tells the server to rescan its own folders.
`
        },
        {
            id: 'set-download',
            title: 'Downloads',
            lede: 'Download sources, modes, quality fallback, and queue behavior.',
            body: `
## Download source modes

| Mode | Behavior |
|------|----------|
| **Soulseek** | Search Soulseek for each track via slskd |
| **YouTube** | Download from YouTube — codec (MP3 / Opus / AAC) and bitrate are configurable, default MP3 320 |
| **Tidal** | Download from Tidal at your chosen quality |
| **Qobuz** | Download from Qobuz at your chosen quality |
| **HiFi** | Free lossless downloads via community-run hifi-api instances — no account needed |
| **Deezer** | Download from Deezer (ARL token) |
| **Lidarr** | Hand off to your Lidarr server. An album goes to Lidarr as one album: one lookup, one add, one search, then SoulSync imports the tracks |
| **SoundCloud** | Download from SoundCloud, nothing to set up. Optional: paste a free account's oauth_token to get the original file when the uploader allows downloads |
| **Torrent** | Search via Prowlarr indexers through your torrent client |
| **Usenet** | Search via Prowlarr indexers through your usenet client |
| **Hybrid** | Drag sources into a priority chain — SoulSync works down the list and uses the first source that returns a match |

For **Usenet**, SoulSync downloads each NZB from Prowlarr itself and hands SABnzbd or NZBGet the file, the way Sonarr does. Their queue shows the release name straight away, never a "Trying to fetch NZB" entry or the Prowlarr link with your api key, and they don't need to reach Prowlarr. If the NZB can't be fetched, nothing is sent to the client and the grab fails with the reason (for example the indexer's HTTP error).

**When a Usenet download stalls.** A music download that makes no progress for 30 minutes is given up on: the job and its partial data come out of SABnzbd or NZBGet and the next release is tried. A job that waits behind others, a client you paused, a post that is still spreading and unpacking don't count as stalled, and a job another download still needs stays. Under Settings > Downloads > Policies > Shared, **Stalled usenet timeout** sets the minutes (0 turns it off) and **When a usenet download stalls** can pause the job in the client instead.

**Fake lossless files are skipped.** A Soulseek file that says FLAC (or ALAC, WAV and the like) but whose size works out under 128 kbit/s for its length can't be real lossless audio: a stub, a cut-off upload or a mislabelled file. It's skipped before downloading, and the download's review lists it as **too small for lossless** with the number. Real lossless never gets that low, even quiet solo piano. A file whose size or length isn't known is kept, and streaming sources aren't checked (their sizes are estimates).

**How an album uses the order.** Soulseek (one user's whole folder), Torrent, Usenet and Lidarr can fetch a whole album in one go; the others go track by track. An album takes the whole-album sources at the top of the order, in turn, until one gets it. When a Usenet release turns out broken (parts missing, a repair that fails, a password), the next one that fits is tried, three in all, before the next source has its turn; a broken one is passed over for 90 days. The first track-by-track source ends that list, so with Soulseek, Deezer, Torrent, an album tries Soulseek's folders and never a torrent. Any tracks still missing then come one at a time from your track-by-track sources (Torrent and Usenet aren't used one track at a time for an album: each grab would be the whole release again). A Soulseek folder with most of the songs counts as the album. With **Only take whole albums** in the Soulseek settings it has to have every one of them; when nobody shares all of it, the songs are searched one by one.

**Album order.** Under the music order, **Albums use their own order** lets whole albums take the same sources in another order: Soulseek, Torrent, Usenet first for albums while singles keep Soulseek, Deezer, Torrent. It only rearranges the sources the music order has on, never adds one, and the line under it says what an album will try. Album upgrades follow it too. Off, albums use the music order.

**One song from an album torrent.** When the best torrent for a single song is a whole album or discography, SoulSync tells qBittorrent, Transmission or Deluge to download only that song (and the cover art) instead of gigabytes you didn't ask for. It only does this when it can name the song's file for sure: a torrent holding an archive, or a song title that matches no file or more than one, downloads whole like before. A torrent your client already had is never trimmed, and a quality profile that also imports the album's other tracks from the release always downloads it whole. A private tracker's torrent always downloads whole too (those trackers count a partial download as a hit and run), and SoulSync still imports only the song you asked for. aria2 always downloads whole.

**Torrents that were already yours.** If a torrent SoulSync wants is in your client already, SoulSync takes the song from it and leaves the torrent alone: never removed, never limited, never swept when seed goals are met. A private tracker's torrent that stalls is left running in the client when SoulSync gives up on it and goes on to the next release, so it doesn't count as a hit and run.

**What counts as the song.** A torrent or NZB has to hold audio, and for one song it has to hold that song: a music video, or a release without the song in it, is refused before anything downloads. File names are read the way people write them ("AC-DC", "Beyonce", "02_the_song"), and a name with punctuation or accents is searched with and without them.

**A file that failed isn't tried again.** When a download turns out to be broken or the wrong song, SoulSync remembers that exact file for 90 days and picks another one. Asking for the song again by hand (**Retry now** on the wishlist, or picking the file yourself) clears that, so your word always goes first.

**More than one download client.** Under **Download clients** on the Downloads page, **Your download clients** lists the default torrent and usenet clients (set up in the Torrent and Usenet sheets) and any more you add: **Torrent client** or **Usenet client** takes a name, the client (qBittorrent, Transmission, Deluge, aria2, SABnzbd, NZBGet), its address and login, and its own category, save path and completed path. **Test** checks it answers. **Where each library downloads** lets Music, Audiobooks and every movie and TV library pick a client: a 4K library to its own Deluge, stand-up to a second qBittorrent, audiobooks to their own. A movie or TV library can also set its own category, save path and completed path; audiobooks their category (their folder stays the audiobook download folder); music uses the client's own category and folders. A library with nothing set uses the default clients. Every download remembers its client, so progress, import, cancel and seeding all go to the right one. Removing a client puts the libraries that used it back on the default.

**A shared qBittorrent.** If your qBittorrent is set to add torrents stopped, or to stop them once the metadata is in, everything SoulSync adds sits there and never downloads. Turn on **Start the torrents SoulSync adds** in the torrent client section and SoulSync's torrents start anyway, while what other apps add keeps your qBittorrent setting. It is off by default and only applies to qBittorrent.

**Jackett.** Use Jackett instead of Prowlarr, or as well. Under Settings > Downloads > Indexers, **Jackett connection** takes your Jackett address and the API key from the top of the Jackett page; **Test and load Jackett indexers** checks it and lists its indexers with Prowlarr's, marked **Jackett**. Every torrent search (music, video, audiobooks and games) then asks Jackett's indexers too, and with both set up one being down never costs you the other's results. The indexer ticks, per-library indexer picks, pacing and resting below all cover Jackett's indexers. Jackett has no priority of its own, so the priority on a Jackett indexer is kept in SoulSync. Jackett has no usenet: usenet still needs Prowlarr.

**Pacing indexer searches.** Prowlarr passes every search straight to your indexers, so SoulSync spaces them out: 2 seconds between searches and at most 20 a minute by default, one budget for music and video together. Both are in the Prowlarr section as **Seconds between searches** and **Searches per minute, at most**. Raise the first if a tracker answers 429 Too Many Requests or Prowlarr marks an indexer unhealthy; a tracker that asks for 11 seconds between requests wants 12 or more. 0 turns either one off. A manual search waits its turn behind background searches.

**An indexer that says "too many downloads" rests.** Many indexers cap downloads per hour or per day and answer 429 when you're over. When one turns down a grab like that (or a search sent to it alone), only that indexer rests: for as long as it asks, else 15 minutes, never more than a day. Searches leave it out, and a release it shares with another indexer is taken from the other one. The indexer list in the Prowlarr section shows **resting until 14:05** on it. Rests reset when SoulSync restarts.

**Lidarr in a hybrid chain.** When the chain has Lidarr and another source, the download dialogs and the wishlist's selection bar show **Whole album via Lidarr**. On, the album goes to Lidarr, which grabs the whole release. Off, Lidarr is skipped and the next source gets the tracks. **Whole album via Lidarr, on by default** in the Lidarr settings sets where the switch starts, and it is what automatic wishlist runs use. If Lidarr finds nothing to grab within 10 minutes the album moves on to the next source; a grab that is running is waited on for up to 6 hours. In Lidarr Only mode a miss ends the album there.

**Where Lidarr's tracks land.** Lidarr already keeps the whole album in its own root folder. If that folder is also your library, the copy SoulSync imports is a second one: set **Lidarr imports folder** in the Lidarr settings to send SoulSync's copies somewhere else. **Lidarr download folder** is where SoulSync copies a track out of Lidarr before importing it (empty uses the Soulseek download folder).

The order lives on **Downloads › Sources**: one list per kind (Music, Video, Audiobooks), tried top to bottom. Drag a row by its grip, or use its **⋯** menu (move it up or down, or stop using it) or the arrow keys. Sources you are not using sit under **Not used**; **Use** adds one at the bottom. One source in the order means "that source only"; two or more means hybrid. Click a source to open its sheet and set it up; a source that is not set up yet is skipped until it is.

## Paths

- **Download folder** — where new downloads land before processing. Match this to your slskd download folder.
- **Music library folder** — your finished, organized library, filed into Artist/Album folders.
- **Import Folder** — the folder the import watcher scans for files to bring in.

> [!WARNING]
> In Docker, all three must be **container paths** — the compose defaults are \`/app/downloads\`, \`/app/Transfer\`, and \`/app/Staging\`. Map your host folders to those in the compose file.

Every folder on the Folders card is checked as you type, with one line under it:

- **Ready**, with the free space left on that drive.
- **Doesn't exist yet**: SoulSync creates it on first use.
- **Can't write here**: check the folder's owner, or \`PUID\` / \`PGID\` in Docker.
- **A Windows path in Docker**, or **the same folder as another row**.
- **Inside your download folder** (or the other way round): keep downloads and libraries side by side, not nested, or half-finished files get scanned.
- **Not on a mapped volume** (Docker): files there live inside the container and are lost when it's recreated.

The Video tab adds optional **4K libraries** and **More libraries** for your own movie and TV libraries (see [Video: 4K libraries](#vid-sources)) and, in Docker, the compose volume lines for every folder you've set, ready to copy.

## Behavior

These live on other tabs, not Downloads:

- **Storefront Country (iTunes)** — on the **Connections** tab, under the iTunes / Apple Music service card: which store region to search, with fallback options if a release isn't available in your region
- **Lossy copy** — on the **Quality** tab ("Create lossy copy of downloaded FLAC files"): optionally keep a lossy copy of each downloaded FLAC alongside the original
- **Also convert lossy downloads** (Quality, with the lossy copy on; off by default): an AAC, Opus or Vorbis download is converted to the lossy copy's format too, at no more than its own bitrate, and the quality check judges it by what it becomes, so an AAC 320 passes an MP3-320-only list instead of being quarantined. A converted file is never counted as better than the file it came from, so it never stops a real upgrade, and a file already in that format is left alone
- **Keep yt-dlp up to date** — in the YouTube sheet too, off by default. YouTube changes often, and an old yt-dlp is nearly always why its downloads start failing with 403. With this on SoulSync looks for a newer build once a day, tries it, and uses it after the next restart; the sheet says when one is ready. If the new one doesn't start, the one from before comes back. **Release channel** picks nightly (recommended) or stable, and **Update yt-dlp** does it now
- **YouTube cookies** — on **Downloads › Sources**, in the YouTube sheet ("Browser cookies" / "Paste cookies.txt"): authenticate with a browser profile or a \`cookies.txt\` file when YouTube rate-limits anonymous downloads

![Downloads, Sources: the music order as a list, Soulseek tried first, then YouTube, then Qobuz, each row saying its place](settings-downloads.jpg)
`
        },
        {
            id: 'set-processing',
            title: 'Processing & Organization',
            lede: 'How downloads are verified, enhanced, tagged, and filed.',
            body: `
![Processing settings: post-processing options for verification, artwork sources, lyrics and ReplayGain](settings-processing.jpg)

## Verification & enhancement

- **AcoustID verification** — fingerprints each download and quarantines files that don't match the expected track. A song AcoustID has no entry for is imported and waits in Review, unless **Approve songs AcoustID doesn't know** is on (Connections › AcoustID, off by default): then it's kept without asking when the MusicBrainz ID in its tags is the song's and its length is within 3 seconds, and shows as **Matched by ID**. That checks the ID and the length, not the sound, so a cover or a live take of the same length would get in too. The AcoustID Scanner keeps checking those songs, and a quality profile that only allows AcoustID-verified tracks still quarantines them
- **Duration tolerance** (Library › Tags and artwork): how far a file's length can drift from the expected length before it's quarantined. **0 = auto**: 3s short (5s for tracks over 10 minutes) or 15s long. Raise it if good files keep landing in quarantine for being a few seconds off, which is common with CD rips (pregaps, trimmed silence) and alternate masters. A set value applies both ways, so anything under 15 also tightens the long side. Max 60

- **While Spotify is unavailable** (Connections › Metadata source, shown when Spotify is the primary source): during a Spotify rate limit or after its sign-in lapses, metadata comes from Deezer (the default), iTunes or MusicBrainz until Spotify is back. The switch and the return are written to the log once each, so an import made during a ban can be traced
- **Preferred genre source and one spelling per genre** (Library › Tags and artwork, Genres): when several sources have genres for an album or artist, the one you pick keeps its genres (then Discogs, Spotify, Deezer, Last.fm, iTunes and TheAudioDB), so a library doesn't mix two vocabularies. Its genres come in where the album or artist is matched on that source, when its enrichment or **Refresh metadata** runs; until then the best ranked source's stay, and a media server's genres rank after every source. Off (the default), the last source that has genres wins, as before. **One spelling per genre** writes the same genre one way whoever named it: Electro as Electronic, Film Scores and Game Scores as Soundtrack, Hip Hop and Rap/Hip Hop as Hip-Hop, R&B/Soul and RnB as R&B.
- **Fill empty tags automatically** (Library › Tags and artwork, Library files): when the library learns something after a download (a genre, a year, a BPM, a track total, an ISRC or a source's ID), SoulSync writes it into the tags the file left blank. **Fill empty tags only** (the default) never replaces a tag the file has; **Fill and update** also replaces tags that differ from the library; **Off** leaves them as Library Re-tag findings. Hand-tagged and locked albums, files still downloading or seeding, and read-only files are left alone, and every fill can be undone from **Tools → Filled Tags**
- **Preferred script** (Library › Tags and artwork, Tag options): keep artist and release names in their **Original script** (default), or prefer **English** or **Romanised (Latin)** MusicBrainz aliases and Pseudo-Release tracklists
- **Tag health and Make it perfect** (Library › Tags and artwork): shows a 0 to 100 library Tag Health score, letter grade, and pending issue counts, with a paged preview and a background **Make it perfect** run that pauses automatically for playback, resumes when clear, and picks back up automatically after a server restart. The score starts at 100 and deducts up to 40 points per open issue category based on \`min(40, 100 * share affected * weight)\` (for example, 7.7% of tracks out of sync at weight 2 deducts ~15 points for 85 / B)
- **Managed library preset** (Library › Tags and artwork): one checklist to turn on the recommended tagging and repair defaults (album tag consistency, release-year repair, metadata gap filler, ReplayGain, missing lyrics, single-to-album, and more). Uncheck anything you want to skip; every setting stays individually switchable
- **Online lyrics sources and AI translation** (Library › Tags and artwork): local \`.elrc\` / \`.lrc\` sidecars and embedded tags always come first. When a song has no local lyrics, SoulSync walks your enabled online sources in order (LRCLIB, Paxsenix, LyricsPlus, BetterLyrics, lrc.red, NetEase, Musixmatch; only LRCLIB is on until you turn others on, and each one you turn on is sent the song's title, artist, album, length and ISRC), cached and rate-limited, the whole lookup capped at the time the player allows, matching by ISRC first then duration within 2s and preferring word-by-word karaoke over line-synced over plain text. Local Whisper stays the last resort. Turning on **AI lyrics translation** lets the player translate lyrics through any OpenAI-compatible endpoint (including local Ollama, no key needed) and cache the result per track and language; romanisation for Korean, Japanese kana and Cyrillic works offline too
- **Measure loudness in the background** (Library › Tags and artwork, Loudness): songs with no ReplayGain are measured with ffmpeg, one at a time, so the player can level them. On by default; off stops the measuring, and what was measured stays and still goes into the files when **Write ReplayGain tags** is on. Albums downloaded song by song get their album gain here too, worked out from the songs' own gains; it is redone when another song of the album arrives, and an album gain another tagger wrote is left alone
- **Write ReplayGain tags** (Library › Processing): ReplayGain goes into your files. **Measure right after each download** under it is on by default; turn it off and new songs wait for the background check, which runs when **Background work** (System › Tasks) lets it, so **Nights only** keeps all the measuring and tagging between 1 and 7 am

## Organization

- **Path templates** — customize how artists, albums, and tracks are named and nested (e.g. \`$albumartist/$album/$track - $title\`). Variables use \`$name\` syntax: \`$albumartist\`, \`$artist\`, \`$album\`, \`$track\`, \`$title\`, \`$year\`, \`$date\` (the whole release date, like \`2019-05-17\`, or as much of it as the source knows: \`2019-05\`, or only \`2019\`), \`$discnum\`, \`$media\` (the disc's format from MusicBrainz, like \`CD\`, \`Digital Media\` or \`12" Vinyl\`; empty on a single-disc album like \`$disc\`, \`Unknown\` on a multi-disc one with no known format), \`$explicit\` (\`[E]\` on explicit tracks), \`$contentrating\` (\`[E]\` or \`[C]\`), \`$albumartistinfo\` / \`$albumartistcomposite\` / \`$albumartistclash\` (MusicBrainz's note, country or genre, to keep same-named artists apart), \`$albumartistthe\` / \`$albumartisttheletter\` (the album artist with a leading The moved to the end, and its first letter), and more
- **Artist names**: \`$artist\` and \`$albumartist\` use the name your library has for the artist, found by id, so a source that spells them differently (Deezer's "Machine Gun Kelly" for a library's "mgk") doesn't start a second folder. The same goes for a name in another script: iTunes' "Δέσποινα Βανδή" files under a library's "Despina Vandi" (its usual Latin spelling, or a MusicBrainz alias your library stored). Set your own name in the artist's **Artist Settings > Folder and tag name**
- **Live preview** — under each template is the path it makes for an example release, updated as you type and before you save. Switch the example between **Standard**, **Explicit**, **Multi-disc**, **Shared artist name** and **Symbols** to see the content rating badges, the disc folder, the artist notes and the symbol replacements come out. It runs through the same code a real download does, so what it shows is what you get
- **A template that would not work** (a missing folder, a variable SoulSync doesn't know) is marked on its own field with the reason, and is not saved until you fix it. Every other setting on the page still saves as usual, and the save status takes you to the field
- **Singles with several tracks**: a release your source calls a single can hold more than one track. On a customized Single Path Template each one keeps its own \`$track\` and \`$disc\`.
- **Explicit and clean versions** (Filtering): **Prefer explicit versions when matching** ranks explicit files above clean ones and never skips anything. **Never download clean versions** goes further: a file marked Clean, Censored, Edited or Radio Edit is not picked at all unless the track is that cut itself, and the track waits on your Wishlist until a real one turns up.
- **Multi-disc labels** — the **Multi-Disc Folder Label** setting controls the subfolder added automatically on multi-disc albums; put a disc variable (\`$disc\`, \`$discnum\` or \`$cdnum\`) in your template instead to take over (\`$media\` alone doesn't, since two CDs share one format). Lidarr's multi-disc folder \`{Medium Format} {medium:00}\` is \`$media $disc\` (\`CD 01\`); with \`$media\` in the template, the release's number of discs decides whether the album is multi-disc when it is known
- **Lookalike characters** — Windows doesn't allow \`: ? / \\ " * | < >\` in names, so by default they become \`_\` (\`AC_DC\`). Turn on **Keep symbols in names with lookalike characters** and they become lookalikes that work on every system instead (\`AC∕DC\`, \`What's Going On？\`), and a trailing dot is kept (\`DAMN․\`). **Colons in names** set to anything but Underscore and **Other symbols in names** set to Lidarr style come first, so lookalikes cover only what those leave, such as a trailing dot. New downloads use it right away; run Reorganize to rename what's already in your library
- **Lidarr-style names** — **Colons in names** sets how a colon is written: Underscore (\`Vol. 4_ Live\`, the default), Delete (\`Vol. 4 Live\`), Smart (Lidarr's rule: \`Vol. 4 - Live\`, \`12:30\` becomes \`12-30\`, and a colon at the end gives \`Title-\`), Space dash space (\`Vol. 4 - Live\`) or Dash (\`Vol. 4- Live\`). **Other symbols in names** set to Lidarr style writes \`/\` and \`\\\` as \`+\` (\`AC+DC\`), \`?\` as \`!\` and \`*\` as \`-\`, and drops \`< > | "\`. In each value a template fills in, it also writes a run of the same dot, dash, underscore or space as one (\`...\` as \`.\`, \`__init__\` as \`_init_\`), trims leading dots and spaces, and keeps a title's final dot inside a folder name (\`DAMN. (2017)\`); a folder or file name still never ends in a dot. It also follows Lidarr's other rules: a track title loses trailing spaces, dots and \`?\` first; \`$albumartisttheletter\` uses Lidarr's letter table (\`Ø\` as \`O\`, \`Æ\` as \`A\`; \`坂\` and \`웅\` stay as they are; a name starting with a symbol uses the next letter, else \`_\`); an artist-only folder is trimmed of spaces and dots at both ends, and every other folder and the file name of a trailing \`-\`, \`.\` or \`_\` (a leading dash stays). With lookalike characters on, Underscore gives the lookalike instead. \`$albumartistthe\` moves a leading The, A or An to the end (\`Beatles, The\`, \`Beatles, The (UK)\`) and \`$albumartisttheletter\` is its first character if that is a letter or digit, else the second, else \`_\` (\`B\`, \`1\` for The 1975, \`_\` for !!!). Lidarr's default artist folder is \`{Artist Name}\`; with Smart and Lidarr style, \`$albumartisttheletter/$albumartistthe/$album ($year)/$albumartist - $album - $track - $title\` gives the artist and album folders Lidarr makes with the custom Artist Folder Format \`{Artist NameFirstCharacter}/{Artist NameThe}\`. Disc folders and file names follow SoulSync's own settings, and with Smart, Lidarr style and \`$media $disc\` for the disc folder they come out as Lidarr's do too. Music video names keep their own rules: they follow neither setting, nor the lookalike switch. New downloads use them right away; run Reorganize to rename what's already in your library
- **Detect multi-artist compilations** — file soundtracks and compilations under Various Artists instead of whichever contributor happened to be first
- Singles and EPs by Various Artists use the **compilation** file template as well, so everything by Various Artists is filed in one place

## Performance

- **Search timeout** (Downloads › Behaviour) — how long to spend searching per track before giving up
- **Lookback period** (Discovery → Recommendations): how far back the discovery engine looks for new releases
- **Keep songs for** (Discovery → Recommendations): how long a song stays in the discovery pool, a year unless you change it. On a small install the pool can be the biggest part of the database and of every backup. The setting is \`discover.pool_keep_days\`, any number from 30 to 3650
`
        },
        {
            id: 'set-quality',
            title: 'Quality Profiles',
            lede: 'Define exactly what "good enough" means for your downloads.',
            body: `
Quality profiles define which formats are acceptable for downloads, and when a file is "good enough" to stop upgrading:

- **Quality priority** (first is most preferred; drag a row, or use its ⋯ menu or the arrow keys) — the ranked list of format targets (e.g. FLAC first, then MP3 320); a download source that matches no target is skipped
- **Upgrade until** — **Any accepted target** stops once a file matches any target; **Selected target or better** keeps replacing lower-quality files until they reach the selected cutoff target or better. Within one lossy format on the same target, a new file needs at least a fifth more bitrate (128 to 160 kbps counts, 139 to 153 doesn't). A file AcoustID has verified is not replaced by one AcoustID could not confirm: that download goes to Quarantine, where you can still approve it
- **Upgrade whole albums** (off by default) — an album with a track below the cutoff is upgraded as one release from one source (a Soulseek folder from one user, a torrent, usenet or Lidarr release, or the album on Qobuz, Tidal or Deezer). Every file is checked first (all your tracks and nothing extra, the same lengths, a clean decode, your cutoff), then the old files are swapped out in one go and go to the deleted-files folder. If no complete album passes, the album stays as it is, the reason shows in the activity feed and under the setting, and its tracks are never downloaded one at a time
- **Quick presets** — one-click starting points for common quality setups

![Quality profile settings: the format priority ladder, upgrade rules and quick presets](dl-quality-profiles.jpg)

Quality profiles are checked during downloads and auto-import. The Library evaluates monitored tracks against their upgrade cutoff and sends the ones with no file to the Wishlist through **Watchlist & Wishlist Reconcile**.

**Automatic upgrades.** A file below its profile (a 128 kbps fallback under a 320 kbps target, say) is asked for again by the same job, with a memory so it cannot loop:

- **A few at a time.** *Upgrades per run* on the job (default 5, hourly) is how many tracks are asked for each run; 0 turns automatic upgrades off. The rest wait their turn.
- **A growing wait.** A track that found nothing better is not asked for again for *Upgrade retry days* (default 7), then twice that, up to 90 days. A new file starts the count over.
- **A short stay.** An upgrade search that found nothing in 12 hours leaves the Wishlist until its next turn.
- **Only a better copy is downloaded.** A candidate whose quality is known and no better than your file is skipped, and so is the streaming source that just delivered that file, which can only deliver it again. Whatever does arrive is measured against the profile before it replaces anything.
- **An album is fetched once to find out.** A Usenet or torrent release is usually a whole album, and its title often doesn't say how good it is. What it measured is remembered for 90 days, for the album's other songs and for reposts of about the same size.
- **A file that cannot be measured is left alone**, since nothing can be shown to be better than it.

**Enhance Quality** asks for chosen tracks right away, without the wait. The **Quality Profile Audit** repair job flags library files below their profile for review; the old Quality Upgrade Finder is retired.
`
        },
        {
            id: 'set-other',
            title: 'Miscellaneous',
            lede: 'Appearance, API keys, logging, extra libraries, and the remaining toggles.',
            body: `
![Appearance settings: accent color, visualizer and interface toggles](settings-other.jpg)

## Appearance

One page: the accent color (a preset or your own), the sidebar visualizer, the effects, and the sidebar weather. Changes apply at once, no restart needed. **Reduce visual effects** and **Max performance** are kept per device, so a slow machine can go light on its own.

## Discovery

Three pills. **Recommendations**: how adventurous they are, listening stats, and the discovery pool's lookback period, how long it keeps a song, and hemisphere. **Playlists**: the server playlist sync mode, missing tracks to the wishlist, and every M3U setting. **Import lists** (video side): the TMDB, IMDb and Plex lists that add movies and shows on their own.

## REST API keys

Under **System › API**. Generate API keys for external integrations. A key is either **admin** (full rights, the default) or **read** (can look, can't change anything). Guard admin keys like passwords and revoke any you no longer use. Keys are shown once at creation. See the API docs for endpoint details.

![The SoulSync API settings: REST API keys, the inbound request endpoint, and the MCP and Lidarr compatible API switches](api-keys.jpg)

The API pill has three more cards, each a switch that is off by default:

- **MCP for AI clients** answers at \`/mcp\`, so Claude and other AI apps can drive SoulSync with one of these keys. See [MCP for AI clients](#api-mcp).
- **Lidarr compatible API** answers at \`/lidarr\`, so request apps that only speak Lidarr can use SoulSync. Pick which profile's wishlist their requests land on. See [Lidarr compatible API](#api-lidarr).
- **Seerr compatible API** answers at \`/seerr\`, so Seerr apps like Litefin can browse and request movies and shows. Pick the profile Jellyfin users with no profile of their own request as. With Seerr in front of SoulSync instead of Radarr and Sonarr, add **Your Seerr URL** and its **Seerr API key** (with **Test**) so requests are read in full from Seerr and approvals and availability go back to it. See [Seerr compatible API](#api-seerr).
- **ReadMeABook** fills audiobook requests made in ReadMeABook. Add its URL and an admin **API token** (Settings, API tokens in ReadMeABook; it starts with \`rmab_\`), pick the profile requests are filed as when ReadMeABook doesn't say who asked (nothing is filed until you pick one), and **Test**. Every minute SoulSync reads the requests still waiting and files each one for the asker's profile, matched by Plex account and then by name: on the audiobook wishlist when the profile gets books right away, as a request for you when it asks first, nothing when it can't get books. Each request is handled once. SoulSync never approves anything in ReadMeABook; its library scan marks the request available once the book lands (its Plex audiobook library needs the Audnexus agent). Remove ReadMeABook's indexers and download client and turn off its auto approve, or both apps download the book.

## Log level

Under **System › General**, as Debug / Info / Warning / Error segments; it applies at once. Controls verbosity: Error, Warning, Info, or Debug. Raise to Debug when troubleshooting; drop back to Info afterward to keep log files small.

## Watching for changes

On **Library › Folders**. It starts off; turn it on and music you add, retag, move or delete by hand in a library folder shows up without a scan, and the Import folder starts the auto-import as soon as files land. Local disks are watched live; network shares are checked on a timer (**Check network shares every**, 15 minutes by default). Every folder is listed with how it is watched, and each one can be set to Automatic, Live, On a timer or Off. See [Live Folder Watching](#lib-watch).

## Additional music libraries

On **Library › Folders**. Your **Music library folder** is already covered — you don't need to repeat it here. Register only *extra* **music** folders SoulSync should also read and index: a second collection, an archive drive, or a folder your media server sees at a different path than SoulSync can. They're used for tag writing, streaming, and file detection. Podcasts and audiobooks have their own folder fields — don't point an additional library at those.

> [!TIP]
> Docker users: mount the extra folder(s) into the container with read-write access, then add the container-side path here (e.g. \`/music2\`).

## Read-only folders

Each extra folder has a **Read-only** switch, for music that isn't SoulSync's to change: a shared NAS folder, another app's library (Lidarr's, say), a collection you keep by hand. SoulSync still reads, plays, matches and catalogues it, and shows it in your library like any other folder. It never changes a file in it:

- no tags, ReplayGain values, embedded covers, lyrics (.lrc), cover.jpg, artist.jpg or .nfo files are written there
- nothing in it is renamed, moved, upgraded to a better copy or deleted, by any tool, job or cleaner
- the Tools page doesn't report fixes that would have to change those files (a missing track still shows: it downloads into your music library folder)

The guard covers everything SoulSync runs, not a list of places that remember to check: any attempt to write into the folder is refused the way a read-only drive refuses it. A folder that holds your music library folder, the download folder or the staging folder can't be read-only (every import would fail): it's left writable and the log says why. A read-only Docker mount (\`:ro\`) works too, and doesn't need the switch.

## Coming from Lidarr

**Library › Folders › Coming from Lidarr** brings a Lidarr setup in, using the Lidarr address and API key from **Downloads › Lidarr**. Lidarr is only read, never changed.

1. **Look at Lidarr** lists its root folders (how many artists each holds, whether SoulSync can see it), its artists and how many monitored albums it's still missing.
2. Pick the folders to add. Each is **read-only** by default, so SoulSync never touches Lidarr's files while both run; switch it off when SoulSync should take the folder over. In Docker, type the path SoulSync sees the folder at.
3. Pick which artists join your watchlist: **Monitored**, **All** or **None**. They're added by their MusicBrainz id; the watchlist's discography backfill then fills what's missing.
4. **Bring it in** adds the folders, starts a scan and adds the artists. Running it again adds nothing twice.

## Other toggles

- **Replace lower quality files on import** (Quality tab) — when importing a file SoulSync already has, keep the better copy automatically
`
        },
        {
            id: 'set-plugins',
            title: 'Plugins',
            lede: 'Small programs that add something to SoulSync.',
            body: `
A plugin can add rows to the player's pages, a page of its own, entries in menus, results in search, playlists out of links, songs for a radio, or a source to download from. **Settings > Plugins** is for admins only.

> [!WARNING]
> **A plugin is a program that runs on your server**, and it can do what any program there can do. Asking what it wants and keeping it in a process of its own protects against mistakes, not against bad intentions. Only install plugins from people you trust.

## Ready to use

These come with SoulSync. **Add** shows what one wants to do, and it's in. They need no account and no key, and are updated together with SoulSync.

- **Artist news**: what music magazines write about the artists you play, on Home and on an artist's page. Its settings have the list of magazines. Any address of an RSS feed works.
- **Film music**: the soundtrack on the page of a movie or show, and the movie on the page of its soundtrack. One you don't have can be asked for.
- **Lights and webhooks**: tells Home Assistant, or anything else that takes a webhook, when something starts, pauses and ends. In Home Assistant, make an automation with the trigger **Webhook** and put its address into the settings. **Test** sends one, so you see whether it arrives.
- **Movie night**: say what you feel like and how long it may be, and it picks a movie or show you haven't seen.
- **Album birthdays**: albums of your library that turn 10, 20, 25, 30, 40, 50 or 60 this year.

## Adding one from somebody else

Under **Add one from somebody else**, type a GitHub address or pick a zip file. You see its name, who made it and everything it wants to do, each with a switch. Only what you leave on is allowed. Your profile needs a PIN or a password first, because without one anybody in your network could install some.

**Find some on GitHub** lists the ones people marked as a plugin for SoulSync. Nobody checks those, so the warning above counts for them too.

SoulSync looks once a day whether there is a newer version and says so on the plugin. It never updates by itself, and what a new version wants for the first time starts switched off.

## When one makes trouble

- A plugin that breaks three times in a row is switched off. Its page says why, and **Log** shows what it wrote.
- **Safe mode** at the top switches all of them off at once. If you can't reach the page, start SoulSync with \`SOULSYNC_SAFE_MODE=1\`.
- **Take it out**, at the end of its page, deletes its files, its settings and what it kept.

## Who can use them

**Plugins** is a permission in **Settings > People**. Children's profiles and guests start without it. A plugin only gets to know what the person using it may see. Hearing what people play is a switch of its own when you add one: private sessions, guests and playlists kept out of the history are never told. It can only control the players of the person using it, and what somebody asks a plugin to download becomes a request where their profile needs approval.

## Writing one

The guide is in [Support/PLUGINS.md](https://github.com/Nezreka/SoulSync/blob/main/Support/PLUGINS.md). **Make your own** has a key for a day, for an AI app that speaks MCP: it can read the guide, write a plugin and try it, and nothing else. What it writes stays off until you switch it on.
`
        },
        {
            id: 'set-db-maintenance',
            title: 'Database Maintenance',
            lede: 'Backups, vacuuming, and cache management to keep SoulSync healthy.',
            body: `
![System, Maintenance: the database's size, free space, write-ahead log, Tidy up and Show biggest tables](settings-maintenance.jpg)

## Backups

Backups live under **Settings > System > Backups**: every database (music, video, player, audiobooks, games) with its backups, back up now, download, restore and delete. Each backup is checked, and a restore checks first and keeps what was there. Scheduled backups run through the Backup Database system automation.

With the games side on, a backup also takes every profile's in-game saves: \`games_saves.zip.backup_<date>\`, in the backup folder or beside the games database. Save states stay out, they're large, and so does the original Xbox's hard disk. To put saves back, stop SoulSync and unzip it into the saves folder (\`games_saves\` in the data folder, unless you picked another in the games settings).

**Keeping backups** sets how many backups of each database are kept (five unless changed; manual and scheduled backups keep the same number) and the **Backup folder**: leave it empty to keep backups beside each database, or give a folder on another drive or a NAS (in Docker, mount it into the container first). Backups made before a folder was picked stay listed and can still be restored. A folder SoulSync can't write to is refused, and a backup never falls back to the database's own drive. A backup bound for another drive is made and checked beside the database first, then copied over in one pass and read back before it counts, so a backup on a NAS doesn't wait on the network for its check (this needs room for one more copy of the database beside it; without it, the backup is made straight in the folder). Restoring a backup from a NAS works from a local copy the same way. **Compress older music backups** packs every music backup but the newest to about a sixth of its size, in the background and once it has passed its check; the packed file is read back before the plain one goes. Restoring one unpacks it beside the database first, so that needs room for a whole copy. Backups you kept on purpose stay as they are. **Download everything** can be cancelled while it is being prepared: it stops at its next step (a database check that is already running finishes first), removes its own copies and leaves the databases and backups as they were.

### Everything in one file

**Download** makes one zip of everything a rescan can't bring back: every database, every profile's in-game saves, profile pictures and playlist covers, a \`README.txt\` and a \`manifest.json\` with the version, each database's schema, and a size and checksum for every file. The databases are copied and checked on the server first (a big library takes a few minutes, and needs free space for the copies), then the zip streams to your browser.

Save states and the original Xbox's hard disk stay out of it: they're large. So do your games, BIOS files, emulator cores and the game host, which a new server gets the way this one did. Game covers download again by themselves. If the saves folder can't be reached, or a running game holds a save, the page and the zip's README say what's missing.

**Put the encryption key in it** decides whether the key file goes in too. Every login and API key saved in Settings is locked with that key. With it in, a restore on another server has them all, and anyone with the zip can read them. Without it, the zip's README says a key is needed, and on another server they have to be entered again (or bring the key file over: **Download the key** further down the page).

**Restore from a file** takes a zip from here, or one database backup file. It uploads in pieces, so an 11 GB library is fine, and nothing changes until you confirm:

- every file is checked against its checksum, and a zip with anything the manifest doesn't list is refused
- each database is checked (\`quick_check\`), and one from a newer SoulSync is refused: update first
- the key is tried on the saved logins, and you are told whether they come back
- you see each database's size and version, now and in the backup, before you confirm

A full backup is swapped in the next time SoulSync starts, before anything opens a database. What is there now is kept beside it as \`<file>.pre-restore_<date>\` (the newest three are kept), and if any file can't be moved, everything is put back as it was. In-game saves go into the saves folder picked in the backup's games settings, or into this server's own when that folder isn't here (the page says so). The saves that were there are kept in the same folder, in \`saves.pre-restore_<date>\`. **Restart SoulSync to finish.** A music database on its own is restored right away, the way the Restore button on its backups does it.

> [!WARNING]
> **A backup is a secret.** It holds this server's identity (the key behind the **Server fingerprint** under Settings > System > Security), encrypted with the same \`.encryption_key\` as your saved passwords. Keep backups and that key private. A backup restored on another machine together with its \`.encryption_key\` answers as the same server, so **never run a restored copy next to the original**: shut the old one down first, or paired devices end up talking to whichever one answered last.

## VACUUM

Over time the database accumulates unused space from deleted rows. **Settings → System → Maintenance** holds these. **Compact database** (in the danger zone, a VACUUM) rewrites the database file to reclaim that space. Back up first: it needs up to twice the size of the database free on the database's own disk (SoulSync refuses to start it without that), and the database is locked while it runs, which on a very large library can take a long time. **Incremental vacuum** is a mode you switch on (its **Turn on** button): after a one-time full compact, freed pages are handed back in slices by Cache Maintenance.

## Tidy up and table sizes

**Tidy up** drops old rows from caches and logs that keep their own retention (never listening history or library data), merges the full-text search indexes, refreshes the query planner's stats and folds the write-ahead log back into the database. It doesn't lock the library for long and is safe to run any time; the Cache Maintenance repair job does the same on its schedule. **Show biggest tables** measures what takes the room; it reads the whole file, so it runs in the background and the list fills in when it's done. The **Write-ahead log** line shows the size of the \`-wal\` file; SoulSync folds it back every 10 minutes and caps it at 64 MB after each fold.

Tuning for big libraries can be changed with environment variables: \`SOULSYNC_DB_CACHE_MB\` (page cache per connection, 8 by default), \`SOULSYNC_DB_WAL_LIMIT_MB\` (64), \`SOULSYNC_DB_MMAP_MB\` (0, off) and \`SOULSYNC_DB_CHECKPOINT_MINUTES\` (10, 0 turns it off).

On Linux and in Docker SoulSync hands freed memory back to the system, so a page that read a big library doesn't leave the container at its peak. \`SOULSYNC_MALLOC_ARENAS\` (2) is how many heaps it keeps to; 0 leaves memory to the system's own defaults.

## Cache management

The **Metadata Cache Browser** on the Tools page shows the cached API responses from metadata searches. Clear them when they grow too large or go stale — SoulSync rebuilds caches on demand.

> [!TIP]
> Most of this runs itself via the [system automations](#auto-system) — backups, search-history cleanup, and full cleanup on a schedule. Come here when you want to run something now or change the cadence.
`
        },
        {
            id: 'set-tasks',
            title: 'Background Tasks',
            lede: 'Everything SoulSync runs in the background on one page, and the outside services it calls.',
            body: `
**Settings → System → Tasks** (admins only) lists every background worker on the music and video side: the enrichment workers, library and video maintenance, running automations, the wishlist and watchlist runs, the database and metadata updates, auto import, loudness, skip markers, the video scan, AI subtitles, and the audio analysis process (with its memory use). **Everything / Music / Video** narrows the list.

Each row says:

- **Running**, **Idle**, **Paused**, **Waiting** (its outside service is paused, see below) or **Failed** (it never started, or its thread stopped).
- What it is on right now, how long it has been at it, and how long it usually takes. A worker that has finished something says when.
- **Stuck** in red when it has been on one item, or one run, far longer than its own normal: an item 20 times longer than its average (at least 10 minutes), a run 3 times longer than its last one (at least 30 minutes), or 6 hours when there is nothing to compare with. The database update counts as stuck after 15 minutes with no progress.

The buttons are the ones each worker already has: **Pause** and **Resume**, **Stop** for a running maintenance job, the database update, the metadata update or the video scan (it asks first), and **Clear stuck** for a wishlist or watchlist run whose flag outlived it. A worker with no control of its own gets none here.

## Outside services

At the top, **Outside services** says whether every service SoulSync calls (MusicBrainz, Deezer, ListenBrainz, Last.fm, Spotify, Apple Music, Discogs, AudioDB, Ticketmaster, setlist.fm, the Cover Art Archive, fanart.tv, Amazon Music) is answering.

When one keeps failing (it can't be reached, it times out, or it answers with server errors, five times in a row over at least ten seconds) SoulSync **pauses** it: calls to it fail at once with "paused until ..." instead of each one waiting out a timeout, and the enrichment workers that need it wait instead of marking your library "not found". The pause starts at 30 seconds. When it runs out one call goes through to check; if that works the service is back, if not the pause doubles, up to 15 minutes (30 for Amazon Music). **Resume** unpauses it at once.

A service saying "no such thing" (a 404) or "slow down" (a 429, or anything that asks to retry later) never counts: those are answers, and each service's own rate limiting already handles them. Spotify's rate-limit ban works as before.
`
        },
    ]
});
