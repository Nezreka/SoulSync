# soulsync 3.7.3: `dev` → `main`

**tagging v2, karaoke lyrics, automix, paste a music link, a 10-band eq, a new year in listening, leaving soon and a big pile of fixes.** your files now carry the full picard field set, lyrics and the best cover, with per-field locks, previews and one-click undo, plus a tag health score and make it perfect. the music player learns word-by-word lyrics with translation, gapless and dj-style automix, song radio, a quality chip, an eq with autoeq presets and album rails. paste a spotify, tidal or youtube link anywhere and it plays, wishes or downloads. year in listening is a whole new story. on the video side, a movie can live in two libraries, leaving soon clears what nobody watches, orphaned downloads get cleaned up, and owned titles get play buttons. kids profiles can't reach explicit music by any url, the household can share one sky, backups get a folder of their own, the docker image gets a sqlite with the wal reset fix, and #2454 to #2631 are in.

## tagging v2

- **every picard field, in every container.** catalog number, barcode, release country, media, status and type, disc subtitle, original date and year, script, asin, producer, engineer, mixer and arranger credits, performer:instrument credits, the explicit flag, mood, the acoustid id, all eight musicbrainz ids and the spotify, deezer and itunes ids. mp3, flac, ogg, opus, m4a and aiff all write them where players read them, and a download's re-tag keeps lyrics, copyright and label that no source replaces.
- **lyrics in the file, properly.** plain lyrics, synced lyrics (sylt on mp3, syncedlyrics on vorbis) and word-by-word lrc kept in a `.lrc` beside the file, written atomically.
- **the best cover, never an upscale.** qobuz and tidal join the cover sources, a cover blown up from a small one is caught (minimal covers are safe), the embedded copy is capped at 1400px and cover.jpg stays full size. artists without a musicbrainz id get pictures too.
- **where each tag came from, and locks.** a track's tags tab says which sources agreed ("warp (musicbrainz + qobuz agree)"), and any single field can be locked. locks follow the file through reorganize and upgrades, and no automatic writer touches a locked field.
- **preview and undo.** re-tag shows every change per file before it writes, lets you pick which fields go, and recent batches undo in one click, multi-value tags and embedded covers included.
- **tag health and make it perfect.** album pages and settings show a 0 to 100 score and a grade. make it perfect previews and fills missing fields, ids, bpm and key, lyrics and art in the background, pauses for playback, picks up after a restart, and can be stopped.
- **classical.** work and movement from musicbrainz, and composer-first sort.
- **preferred script.** keep names in their original script, or prefer english or romanised aliases and pseudo-release tracklists.
- **edits that reach the files.** album, artist and track edit forms can write your changes to the files (off by default) and lock what you edited. renaming an artist only swaps that artist inside collab credits.
- **managed library preset.** one checklist turns on the recommended tagging and repair defaults, every one still its own switch.

## the music player

- **karaoke lyrics.** word-by-word fill, duets and background vocals, the translation under each line, romanisation for korean, japanese and cyrillic, and an offset editor that saves to the file and the `.lrc`. lyrics come from your files first, then lrclib, then local whisper. the other online sources are there, off by default, since they're unofficial and each gets the song's title, artist, album, length and isrc. ai translation through any openai-compatible endpoint, local ollama included, is opt-in too. a lookup has one time limit for the whole chain instead of up to ~54s.
- **automix.** albums play gapless, live and concept albums never fade over each other, smart fades trim dead air and long quiet outros, and dj mode matches tempo within 6% and lines up phrases with key in mind. the seek bar shows the waveform with a pin where the next song mixes in, and flow order sorts mixes and radio by sound, key and tempo. off when crossfade is 0.
- **paste a music link.** drop a spotify, apple music, tidal, qobuz, deezer, youtube, soundcloud, bandcamp, musicbrainz, discogs or song.link url into the player or manager search. it finds the song, album or playlist, says if you already own it, and offers play now, add to wishlist or download, only the ones your profile may use.
- **quality chip and a 10-band eq.** now playing shows format, bit depth, sample rate, direct or converted and the replaygain gain, and opens stats for nerds. the eq has per-device profiles, a preamp that won't clip and autoeq headphone presets.
- **song radio and sonic adventure on the web**, like the app: start radio on any song, or pick a song to end on and play the way there.
- **album rails.** featured on your playlists and you might also like under every album (kids never see an explicit one), plus share links, a play-on menu to hand playback to another screen, and an optional slow moving background.
- **youtube cards say which video they are**, the channel over the title, with a switch in look and feel. an album with no title is called untitled album, and the video seek bar ripples while it plays.

## year in listening

- **a whole new story.** every chapter has its own look and motion that moves to the beat, auto-play with tappable pips, swipe on a phone, and a soundtrack of up to six of your songs.
- **music videos behind it.** your #1 artist, #1 song and a picked trading card play their video behind the slide, with its own sound button that quiets the soundtrack.
- **more to play with.** a top artist race, holographic trading cards, a top song quiz, a time machine with your listening age, a receipt, listening place scenes, your year as a book, and a keepsake card studio with layouts, themes and textures.
- **it plays (#2483).** the soundtrack went to the player by the wrong id and a browser that wants a click first said playback failed. the songs carry their real ids now, a refused autoplay waits for your click (iphones too), and broken pictures show an initial. thanks @Cryptic5002.
- **navidrome covers load again (#2520).** the cover url was normalized twice and sent back to navidrome, so every cover 404'd. thanks @mpaugam, and @SHANNWD for the same fix (#2521).

## kids and profiles

- **what a kids profile can't play, no route shows it.** one place answers "may this profile see this", and a test walks every media route as a kids profile. it found 15 that still showed explicit or over-cap rows (album and artist pages, versions, files, exports, the discovery map, stats charts). they answer restricted or leave the row out now, and similar songs and sonic adventure only use what the profile can play.
- **no more "music side isn't part of your profile" on every load (#2472).** the toast is only for a permission that really just changed. thanks @PapaBearDoes.

## weather

- **share the household sky.** a switch in settings > sidebar weather (admins, off by default): profiles with no town of their own see the install's weather and holidays. a member's own town still wins.
- **the app's sky.** an admin's paired tv or phone shows the household weather, and a phone away from home can show the weather where it is (rounded to about 11 km, saved nowhere). the settings line says "updated 11:43 am" and never hangs on loading.

## watch party, podcasts and audiobooks

- **soulsync player 0.8.3: watch parties on a tv remote.** starting a party, the lobby and the party controls during the video are rebuilt for the remote, a party started from a show plays its next episode, and pause and resume follow the room's rules. it pairs with this release.
- **finish together starts where you left off.** the start point lives with the party, so a guest starting it by majority on any device starts there, not at 0:00.
- **podcast episodes play in the apps**, and big feeds (a 13 MB acast one) load.
- **audiobook pages for the players**, with the blurb, the rest of the series in order and more by the author.

## downloads

- **torrent and usenet grabs from search import.** a release picked in basic search was sent to the client and then nothing ever imported it. it shows on the downloads page now, the monitor sees it finish, and every audio file comes in. an album grab matches each file to its album track (flac over mp3, the real take over "take 2") and leaves the rest out, and a plain pick lands as-is under artist/album. the originals stay in the client, and the card says how many came in and why any didn't.
- **search downloads import with no page open (#2518).** a basic search grab or a hand-searched wishlist song only imported while a browser polled. a server sweep does it now, backs off when an import keeps failing and gives up after five tries with a card that says not imported. thanks @cremonies.
- **no more ghost files in the library root.** a release track was copied into the library root under its raw name and tagged there, so navidrome and the folder watcher caught it half done. copies, import-folder matches and acquisitions are finished in a hidden staging folder (with ignore files for plex, jellyfin and navidrome) and land with one rename. the 16-bit downsample and the lossy copy run before the move. leftovers go to the recycle bin after 6 hours, never deleted.
- **one status read per torrent client (#2513, #2527).** every download asked qbittorrent about itself every couple of seconds; with 20 to 30 grabs that queued up and the downloads page showed stale rows while the clients tab was right. one shared read covers them all, one login per expired session, a failed read is "can't tell" and never "gone", and a qbittorrent restart no longer fails every grab. a finished torrent waiting for a seed slot is done, not queued.
- **a slow slskd isn't an empty one (#2500).** a timed-out read came back as "no downloads", so rows were failed while slskd was still working. it's unknown now and rows wait; only a refused connection or api key fails over.
- **mirrored playlists you can arrange (#2506).** arrange it yourself in a mirror's settings: add songs or placeholders, drag them anywhere, and your songs and order survive every refresh while new source songs slot in. the server playlist follows the order. thanks @Gitarist2018.
- **a playlist keeps its last sort and filter (#2511).** thanks @cremonies.
- **quality.** a target can have a highest sample rate, so one upconverted 24/192 copy doesn't push out every real one (#2481), the lossless check catches 96 and 192 khz fakes and the library job uses it (#2482), and the lossy copy can convert aac, opus and vorbis downloads too, deleting the original only once the copy reads as audio (#2496). thanks @PfannkuchenWolf and @SeadogsBooty.
- **quarantine (#2519).** deleting a quarantined copy settles the song it was for, and a kept existing copy clears its wish, unless the wish was for something better. thanks @cremonies.
- **lidarr hands over the song a task wants**, not the album's track 1, thanks @savemosca (#2470), and **the download monitor starts again** after its last batch was cleaned up, thanks @nick2000713 (#2462).
- **no automatic disc folders** is a choice now (keep $disc in the name). thanks @TaunGadd (#2509).

## metadata and library

- **a preferred genre source (#2487)** and one spelling per genre, so a library stops mixing apple's and deezer's words. media server syncs rank after every provider.
- **deezer as primary (#2486).** contributors once each, guests reach the library, the album's own artist, and a "while spotify is unavailable" pick that says when it switches.
- **lidarr-style names (#2454).** colons, symbols and dots like lidarr, and `$albumartistthe` moves "the" to the end. thanks @DCFrost.
- **a navidrome library reads as its real folder (#2480)**, not its first two artists.
- **same-named releases stay on the synced one (#2475)**, songs from a partly owned album keep their track total (#2474), re-tag job findings leave a quiet year alone (#2476), scanned songs get their length (#2465), discogs discographies keep their eps (#2489), and a qobuz mirror isn't wiped by a failed page (#2484). thanks @PfannkuchenWolf, @XBadFellaX, @chasecaleb, @Randomname653 and @Gambit-Checkmate (#2485).
- **a track whose file is gone takes the file the server plays**, and alac is measured as lossless. thanks @savemosca (#2471).
- **cache health's clean up now works during an upgrade (#2478).** thanks @wishx.
- **more libraries (genre sorted).** after the secondary one, add as many as you want, each with a name, a folder and its own rules: a genre (classical takes baroque and opera through the genre tree), whole words like karaoke, music no metadata source knows, or holiday. first match wins and you set the order. presets for classical, karaoke, underground and holiday. preview then move files what you already have, and a move to another drive copies, checks every file and only then deletes the originals, finishing or undoing itself after a restart. thanks DriedOunce7 on discord.
- **re-tag keeps the version (#2549).** a full retag or a media server sync could strip "(Instrumental)" from a title, so a playlist wanting the instrumental called it missing. re-tag, make it perfect and the sync keep a version word now, and a song renamed that way takes its title back from a verified file, on the record with an undo. thanks @cremonies.

## music apps and unowned songs

- **unowned listens count (#2514).** a finished listen of an unowned song reaches history, stats and scrobbling.
- **guest artists are real artists (#2512).** an artist credited only on songs shows in the artist list, search, info and top songs.
- **the library scrolls (#2548).** artists, albums and songs load as you scroll, no more pages, and stay quick on huge libraries. thanks @cremonies.
- **top chart actions (#2545).** a song you don't own plays a preview from your stream source, and every song gets add to playlist, wishlist and download. thanks @cremonies.
- **search play (#2547).** the whole number column plays the track, it used to open the download window. thanks @cremonies.
- **titles in another script play (#2515)**, "*asterisk" for "＊〜アスタリスク〜", from the artist's own upload. thanks @SHANNWD for the matching fixes (#2522, #2524).
- **the fast start lets yt-dlp pick its youtube clients (#2457)**, english versions nobody asked for are skipped (#2459, thanks @hedigrrr1), preloads don't count as plays (#2460), a broken stream link leaves the cache (#2463), and a promoted song keeps its artists and cover (#2497). thanks @PfannkuchenWolf.

## video

- **a movie in two libraries (#2501).** a 1080p in movies and a 4k in movies 4k is in both, filters and counts read every library, and each file answers for its own library's wish and upgrades. thanks @SeadogsBooty.
- **leaving soon (#2503).** rules put titles on a dated list (last watched, added, size, library, requested), shown on the title page, in a leaving soon collection and in a notification. watching, requesting or marking keep takes it off. at the date it goes to the recycle bin, never a permanent delete, and undo brings it back. off by default, with a preview.
- **download cleanup (#2502).** a torrent holding a program or shortcut is refused before it reaches the client, slow downloads can move to the next release (off by default), orphaned downloads no client claims can be recycled with a preview, and an ignore list keeps names, trackers and categories out of all of it.
- **play buttons (#2525).** owned movies, shows, seasons and episodes get play or resume on cards, title pages and the library grid, only when the profile can play it. thanks @QT3496.
- **the recycle bin is hidden (#2526).** it was a plain ss_recycle folder that plex and soulsync indexed as a show called "ss recycle". it's `.ss_recycle` with ignore files now, the old one moves over, and scans skip it.
- **requests.** an approval searches right away (#2468), a request says what it's doing and when it's searched next (#2467), a finished seerr request is told available and stays that way, and an approved request stays wanted and shows on the admin's wishlist (#2516, #2517). thanks @SeadogsBooty.
- **music only means music only (#2523).** a jellyfin connected for music counted as a video server, so a music-only install scanned 9,508 videos and made thumbnails. once every profile hides movies & tv, an admin can pause the video side's background work. thanks @gskinner.
- **naming per library and resolution labels (#2466)**, a sort menu in every library view (#2469), movie and show page layouts per profile (#2498), and a deep scan that can reconcile a library that really shrank (#2488).
- **overlays (#2490 to #2495).** one status word with airing, the new poster shows on soulsync's own pages, the quality badge can stay off an overlaid poster, and overlay studio gets a rendered preview on real titles. thanks @SeadogsBooty.
- **a colon in the title finds releases again (#2504)**, season and episode wording and bare e01 packs parse, and the day's new episodes read in order.

## music apps go further

- **artists and albums you don't own (#2564).** a new switch under music apps (needs on the fly): search lists deezer's artists and albums after yours, an artist you don't have opens with their releases, top songs and picture, an album you don't have plays on the fly (a song you own plays from your copy), and your own artists' pages list what you're missing. browsing never downloads or touches the library or watchlist, and a star is just a favourite. thanks @PfannkuchenWolf.
- **an album's missing tracks (#2563).** show missing album tracks puts the gaps in their place, playable on the fly, by the same rule as the missing list. starring one wants that exact track for that album. built from @PfannkuchenWolf's prototype.
- **more discover lists as playlists (#2566).** on repeat, repeat rewind, your blends, the mood mixes and one per because you listen to artist are soulsync discovery kinds now, so apps get them and they renew daily. 1 or 2 stars on an on-the-fly recommendation in an app counts as less like this. thanks @PfannkuchenWolf.
- **keep changes made in your music apps (#2561).** a switch on your own playlist: songs added or removed in a navidrome, plex or jellyfin app come back on the next sync instead of being undone. thanks @cremonies.

## playlists and discover

- **suggested songs (#2550).** add songs on your playlist suggests songs by its artists and the ones like them, owned and not, before you search. thanks @cremonies.
- **the playlist popup gets you songs (#2554).** tick songs or take them all and download or wishlist them from the same window. thanks @cremonies.
- **discover's deezer playlists open first (#2555)** instead of mirroring on click. thanks @cremonies.
- **a song from search lands on the wishlist once (#2557)**, and one song never wishlists its whole album. thanks @cremonies.
- **a song you have reads as kept (#2551)**, not "on your wishlist, keeps upgrading". thanks @cremonies.

## tags, replaygain and video

- **genre enrichment that applies (#2552).** "rap/hip hop" matches by its halves, and a finding that's still ambiguous asks which genre instead of failing. thanks @cremonies.
- **replaygain without the download wait (#2553).** write replaygain tags now has measure right after each download under it. off, the background check tags new songs, nights only if background work says so. thanks @cremonies.
- **stream folders (#2565).** .strm files and stream symlinks beside your library, read only: matched titles show stream next to in library, play from it when the file can't be reached, and the movie page has play from stream. thanks @QT3496.
- **an audio language fallback (#2556).** untagged and multi can read as unknown, the original audio with subtitles in your language is an accepted fallback, language before quality, and a check after download leaves a miss unfiled for a look. all opt in. thanks @SeadogsBooty.
- **video wishlist.** search now and pick a release from everyone's view and on every poster, for whoever wants it (#2560), and long titles and who asked wrap instead of cutting off (#2559). thanks @SeadogsBooty.
- **full screen fits a 4:3 show (#2567)**, and fit, fill and stretch work there. thanks @QT3496.

## backups and the database

- **sqlite 3.54.1 in the docker image (#2584).** debian's 3.46.1 doesn't carry the upstream fix for the rare wal reset corruption, so the image builds 3.54.1 itself with debian's own options, plus the sqlite3 tool the database repair uses. testing it turned up a lock watchdog that would freeze on the new sqlite, fixed too. thanks @SeadogsBooty.
- **a backup folder and how many to keep (#2587, #2588).** settings > system > backups can send backups to another drive or a nas (empty keeps them beside each database, as before) and sets one number kept for manual and scheduled backups alike. a folder soulsync can't write to is refused, never a silent fallback. thanks @SeadogsBooty.
- **download everything finishes on a busy library (#2585)** and can be cancelled while it's being prepared (#2589). the copy restarted every time anything else wrote, so an 8 gb library never got there. thanks @SeadogsBooty.
- **database backups run when a side is paused (#2586).** the pause is for downloads and media work. thanks @SeadogsBooty.
- **lock contention on big libraries (#2579 to #2583).** the lock watchdog names the real holder instead of a writer waiting behind it, a wishlist add from a watchlist scan waits out a lock instead of being dropped, the acquisition reconciler says a busy database once per streak, the automation switch sets the state you asked for so a slow answer and a retry can't flip it back, and imports stop refetching the whole artist list every second. thanks @SeadogsBooty.
- **setup saves on a fresh install (#2578).** the guest profile, on from the first boot, made setup's first save come back profile_required.

## big libraries

thanks @rogerr90 for seven prs (#2617 to #2623) from running a 1.2 million file library.

- **repair jobs finish on huge libraries (#2618).** seven whole-library jobs read every file into memory at once and were killed before they ended. they read a chunk of whole albums at a time now, save their place per chunk so a restart goes on where it was, and past 100k files judge only the albums that changed since their last run, with a whole pass every 30 days. the cover art job asks for each artist's photo once per run instead of once per album.
- **shorter write locks (#2619).** six places held the database write lock through slow work (a network call, disk reads, a whole matching pass), and the lock watchdog blamed a progress count that held no lock at all. each one saves before the slow part now, and the unmapped artist sweep runs its library-wide passes every 30 minutes instead of every couple of minutes while downloads run.
- **navidrome library updates on a big library (#2620).** the album census pages by newest and runs once a day with progress and stop, albums that never map aren't processed again every hour, post-scan tag reads survive a restart, and a failed weekly deep scan waits for its interval instead of starting again 15 minutes after every restart.
- **less memory and fewer whole-table reads (#2617).** the could-be-better count, the fold index, the alias index, the hourly upgrade reconcile, the quarantine filter and the download history lookup each stopped holding or rereading whole tables.
- **the wishlist keeps moving (#2621).** a cycle takes at most 300 tracks, least-tried first, its library checks have a time budget, a failed attempt counts the moment it fails, and post-processing stops walking the whole music folder after a minute.
- **no more hour-long hangs (#2625 to #2628, #2630).** the wishlist cleanup that runs after a library update, and its button, check a bounded batch per run and never stack on each other. give back saves each row before it fingerprints the next file instead of holding the write lock for 40 seconds a round. the lock watchdog frees a write left open by a thread that has ended, and its full report goes to its own file in logs first, so a console nobody reads can't swallow it. a paused background ffmpeg is ended after 15 minutes and its file waits for the next pass instead of staying frozen, and a low memory pause lifts once memory is back without waiting for a quiet cpu. thanks @katdotmov for the detailed reports.
- **an opt-in sweep of old soulseek leftovers (#2622)**, never inside a library folder, and **no error for an import without a year (#2623).**

## and more

- **keep only the songs you like (#2594).** "stop wanting the missing songs" in an album's menu takes the songs you don't have off the wishlist, and they stay off through scans, new releases and the watchlist. they read "not wanted" in the tracklist; a heart takes them back. thanks @SeadogsBooty.
- **readmeabook requests filled by soulsync (#2592).** keep requesting audiobooks in readmeabook: soulsync reads its requests with an admin api token and files each one for the asker's profile, the wishlist or a request for you, and readmeabook marks it available once its scan finds the book. soulsync never approves anything there. thanks @SeadogsBooty.
- **pick up torrents added to the client by hand (#2570).** a torrent you add yourself to soulsync's video category, or a library's own, shows on downloads and imports into that library like a grab. sure matches only, it keeps seeding, and it's off until you switch it on. thanks @SeadogsBooty.
- **windows plex paths on linux (#2571).** every movie landed in the first library because a windows path has no folder on linux. thanks @Gamttae for the fix (#2577) and @SeadogsBooty for tracking it down.
- **custom format scores stay with their profile (#2455).** thanks @Gamttae (#2572).
- **conversions stop holding their slots (#2575).** a paused or closed player kept its conversion slot until a restart; a full house now frees the one nobody is watching, and the player picks a cut stream back up where it was.
- **unowned music in apps (#2574).** owned non-ascii names aren't listed again, a song only plays your copy when it's the same length, searched songs link their album, and album info answers for unowned albums. thanks @PfannkuchenWolf.
- **re-tag switched off stays off (#2576)**, a song you delete isn't wanted and downloaded again (#2591), and a deleted listenbrainz series playlist stays deleted (#2590). thanks @cremonies.
- **artist cards say what you still want.** a song you un-hearted, deleted on purpose or never wanted, isn't a gap anymore: the card reads n wanted or nothing wanted, the list rows keep the full counts, and watching an artist no longer flips its card to complete. like unmonitoring in lidarr.
- **clean up the tracklist.** an album that held songs from earlier matches beside its musicbrainz release (a second track 1, a second track 2) can drop them from its menu. a song with a file or one you hearted stays.
- **the requests button stays while anything is on the way (#2593).** it hid until something waited for an answer, so an admin with requests on the way lost it everywhere but the page itself. video and music. thanks @SeadogsBooty.
- **pick who's signing in from your plex home (#2612).** sign in with plex shows everyone in your plex home with their pictures, asks for the pin when they have one, and signs in as them. each person lands on their own profile by their own plex account, and a managed user never gets the home admin's rights. thanks @SeadogsBooty.
- **big installs stay quick (#2613, #2614, #2615).** the wishlist reads once and shares it, with a proper index and no repeat schema checks. discover's warmer only warms the admin and people seen lately on a big install, waits out the library upgrade and steps aside while a page loads. the deezer genre backfill stopped rescanning the whole metadata cache on every boot, and the dashboard tiles read the wishlist once. thanks @SeadogsBooty for the detailed logs.
- **readmeabook goes further (#2602, #2604, #2605, #2606).** readmeabook users map to soulsync profiles by their id, a request from someone unmatched is held instead of landing on a fallback profile, requests stuck searching can be taken over, and the connection test counts what soulsync would actually import. thanks @SeadogsBooty.
- **the wrong-song check never retags on its own (#2609, #2610, #2611).** fix all took every acoustid guess as right, samples and shared beats included, and refiled the song under a new artist. each one now waits for you to pick retag, re-download or delete, and a collab files under the artist you already have.
- **more fixes.** a blocked beatport says so and points at flaresolverr (#2608, thanks @kkoocheki), a reopened setup never blanks the saved passwords and keys (#2607, #2598), a backup on a nas is checked beside the database then moved over (#2599), a musicbrainz wishlist match only counts once it's saved (#2601), genius ids stored as bytes text are read back (#2600), the audiobook wishlist never shows empty while music stats are slow (#2603), the player matches what you own by kind and tmdb id (#2596, thanks @QT3496), and fix all stops retrying the same findings forever: re-identify findings count as skipped, findings for a file that moved to another track or an album that's gone retire, a fixed tag is checked against what the library holds now, and a dead cover link no longer comes back right after it was cleared (#2624, thanks @the-hang-man for the detailed report), a beatport flaresolverr session whose browser tab crashed is replaced with a fresh one instead of 403ing forever (#2629), and amazon music enrichment won't resume without a self-hosted t2tunes url and pauses itself on the dead public host (#2631).
- **phone layouts (#2569).** settings rows, stop messages, the setup checklist, the episode toggle, the downloads chips, import cards, the wishlist bar and the library's more menu all fit a phone again.

- **settings.** typing the secondary folder adds one library, not one per letter (#2473, thanks @cremonies), cut-off settings pills fade and the open one scrolls into view, and dead files say re-download or remove and that nothing on disk goes (#2505).
- **plex's scan check reads live state (#2507)**, so the scan automation stops waiting 30 minutes after plex is done. thanks @Gitarist2018, and @SHANNWD for the same fix (#2510).
- **tidal matches songs from the matched album (#2456)**, and upgrade track resolves its song again (#2461).
- **the bell opens at once.** background work showed after ~20s; it shows the last counts right away and never freezes.
- **the support sheet** explains the player app, metasync and the companion, each with how to get it.
- **chat edits in #general really edit**, sample studio's zoomed waveform fills the width and lines up with the playhead, and the downloads card has its padding back (thanks @zhyph, #2479).
