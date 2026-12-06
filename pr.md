# soulsync 3.7.2: `dev` -> `main`

**ratings and reviews, music news, charts and concerts near you, resume or start over, remote access behind cgnat, one-file backups and a lot of fixes.** everyone on your server can now rate and review what they watch and listen to. discover gets a row up top for discover, charts and news, plus shows near you. the player learns resume or start over, youtube progress and autoplay, richer person pages and collections as their own home and guide rows. servers behind cgnat get a guided way in through tailscale or a cloudflare tunnel with a devices tab that says plainly what's wrong, a whole server backs up and restores from one file, and songs a browser can't decode now play.

## light mode and themes

- **light, dim, dark and oled.** every page and the player have a native light theme now, plus a softer dim and a true black oled. each profile picks its own, dark stays the default and looks exactly as it did. a theme picker sits in the dashboard footer, the sidebar weather crossfades between themes, and artwork keeps its dark overlay so titles stay readable on any theme.
- **sixteen themes.** beyond those four: nord, catppuccin, forest, high contrast, warm paper, brutalist, aero, retro 90s, synthwave, terminal, amber and game boy, each with its own styling across the app, grouped in settings > appearance.

## background work and auto quality

- **smart background work.** a governor runs the heavy jobs (song analysis, loudness, intros and credits, preview thumbnails) when the server is quiet and steps aside the moment someone is watching or the player runs dry. settings > background work shows what's running live, with pause and resume per side.
- **song analysis.** tempo, key, a waveform and where each song really starts and ends, worked out in its own process for the whole library.
- **preview thumbnails.** the scrubber shows a picture as you drag, made in the background for the videos you play. jellyfin's own are never touched, and a nas that's off isn't counted as a failure.
- **auto quality.** the web player picks the copy and the quality for the screen and connection, and steps down when it stalls. the admin decides whether 4k is ever converted (ask, allow or never). the app does the same from 0.6.7.

## ratings and reviews

- **half stars on anything the player plays.** one rating per profile per title: movies, shows, seasons, episodes, albums, songs and audiobooks. songs and albums share the music apps' own stars, so a subsonic app's rating and the player's are the same one.
- **reviews on your server.** a rating plus words, with spoiler and private switches, helpful taps, reactions and replies. title pages show the server's score beside the outside ones, how the stars fall (point at a column: "12 people gave 4★"), and your review on top.
- **rate sits with the main buttons**, beside watchlist, on every title page. it reads "★ 4½" once you've rated. songs and albums get rate… in their menus, and the stars work on a keyboard and a tv remote.
- **"how was it?" at the end.** small stars on the end screen when the credits start, never over the last scene, and a "rate it?" card after a film, episode, book or whole album. both fade after 30 seconds nobody uses them (touching, pointing or focusing holds the clock). never for youtube, the guest, a watch party, or anyone who said don't ask me.
- **safe by default.** same visibility as comments, kids get stars only unless the admin allows words, guest reads only, and admins can take a shared review down.
- **your ratings count in your taste.** 4 stars and up is a like for the artist, 2 and under counts against it, so mixes and stations hear it too.
- **your ratings page** in the sidebar, my rating and server rating sorts on movies and tv, and a reviewed on your server row on home.

## the player

- **resume or start over.** a title you're partway through shows resume 42:10 and start over side by side. resuming shows a small "resumed at 42:10 · start over" chip for a few seconds, and a card's menu has play from beginning. start over keeps your old spot until you've really moved on, so tapping it by mistake doesn't wipe continue watching. a per-profile setting asks every time instead, and the next episode playing on its own resumes after 10 seconds when nobody answers.
- **youtube like a show.** youtube cards show the watched bar and check, videos and whole channels can be marked watched, channel pages get an unwatched tab, and a finished video plays on into the channel's next one with the same up next card and autoplay setting as episodes. youtube counts as watched at 92%.
- **person pages show everything.** up next for you from their work, every photo and the scenes they're tagged in, the filmography by department with sorts and filters, who they work with most, career at a glance, links out, request on titles you don't have, and follow.
- **collections on home and in the guide.** every collection has show on home and show in guide switches. by default pinned and seasonal ones go to both, the trending charts go to home, and franchises and studios go to the guide. home also shows every collection now, not the last few edited, and the trending presets say movies or shows.
- **report an issue from a title page.** movies, shows, seasons and episodes file into settings > issues, naming the copy it's about.
- **one music queue across your devices.** music opens with "continue from <device>" when a phone, car or another browser left a queue, and one browser plays one thing at a time.
- **now playing rests like a screen saver** after 45 s with no input and keeps the screen awake while music plays.
- **audio sync is kept per file**, so fixing one copy's sync doesn't shift the next thing you watch.
- **songs a browser can't play now play.** alac, aiff, wma, ape, wavpack and dsd files are converted once for the browser (flac for lossless, kept bit for bit, aac for wma), cached beside the database with a size cap, so seeking works and the next play starts at once. the next songs in the queue get ready ahead, and settings > converting shows the cache and can empty it.
- **bilingual lyrics** read as one line with the translation under it, with a switch to hide it.
- **a playlist goes next or to the end of the queue**, the whole of it, from its page.
- **a card's menu offers add to watchlist or remove**, the one that fits, never both.
- **fixes.** continue watching opens a youtube video on its channel page at that video, the year sort on albums sorts by year, and a missing picture steps aside.

## discover

- **discover, charts and news in one row up top.** each is its own page with its own link, and the sidebar keeps discover lit on all three. each can be hidden on its own.
- **charts.** your country's most played songs and albums, top ten on discover and all 100 on /charts, with how each moved since yesterday, its peak and days on the chart. albums and switching countries no longer load forever.
- **music news.** 72 music sites in 13 groups matched to your artists: for you and top stories, artist pages list their newest stories, and you can get a notification when an artist you watch is in the news. a site that fails is only called out after it keeps failing, not after one timeout.
- **concerts near you.** one area search finds every show nearby by artists you watch, own, play or get recommended. it lives on discover's upcoming concerts shelf, see all opens the full page, and entering a city or zip shows results right away.
- **further out.** artists one step past your recommendations, with a dial from safe to adventurous.
- **blocked genres.** genres you never want recommended. music you own is never hidden.
- **mix recipes** get never-these genres, deep cuts, new releases, recent listening, your country's chart, a set day and hour, one-tap starters and an automation action.
- **release calendar** (/releases): your artists' releases, out lately and coming, on the calendar's month, week and agenda views.

## remote access and security

- **reach from anywhere, even behind cgnat.** settings > devices says in plain words whether the outside can reach your server and why not (cgnat, a second router, no port open). when it can't, two free guided ways in with live checks: tailscale (found on this machine, the app tries it after home) and a cloudflare tunnel (only saved once the server proves the address leads to it). nothing calls a tailscale or cloudflare api.
- **the app works from anywhere on the local certificate**, so a new server no longer waits on let's encrypt for remote streaming or home pairing. browsers from outside still need sign-in and the public certificate.
- **confirm it's you.** api keys, invites, pairing codes, backups, restores, password and pin changes and the other sensitive settings ask for your password (or pin, or a fresh oidc sign-in) once every 15 minutes.
- **your own api keys** per profile (read, playback, requests or admin, never above the profile), **auth proxy profiles**, and an **oidc public client** with sign-out.
- **turning on sign-in works with the guest profile.** the guest was counted as someone who needs a password. now turning on sign-in switches guest off, and offers it back if you turn sign-in off again.
- **the devices tab, set out plainly.** one line at the top says whether your devices can reach this server from outside and, if not, why and what to do ("only at home right now: your router isn't forwarding the port", with ask the router again). then your devices, reach from outside, music apps, people, and the technical details behind a click. nothing was taken away.
- **a router that misses one answer no longer shuts remote for half an hour.** soulsync asks again in a minute, then less often, and says so in app.log.
- **oidc: the required group can be several**, case doesn't count, and an ldap style name (`cn=music,ou=groups,dc=home`) stays one group.

## backups, tasks and help

- **everything in one file.** settings > backups downloads one zip with every database, profile pictures and playlist covers, with a checked manifest. restoring uploads it in pieces, shows what changes, checks every file, and swaps it in at the next start, keeping what was there.
- **tasks.** settings > system > tasks lists every background worker, what it's on, for how long, its last run, and marks stuck ones in red with their own controls.
- **one breaker per outside service.** when musicbrainz, deezer, last.fm, spotify and friends go down, soulsync pauses calls to that service instead of every worker timing out and marking your library "not found". the tasks view shows what's paused and has a resume button.
- **problems** in the help sheet groups the log's warnings and errors, with the health finding that explains each one, and browser errors get reported too. a new app.jsonl sits next to app.log with request and job ids.
- **storage checks** that really write, read, rename and delete in each music folder, and say whether downloads move or copy into the library.

## notifications and automations

- **one outbox for every note.** a discord outage or a 503 no longer loses a note: it retries for about half an hour, and the ones that never got out are listed under automations activity with a replay button. webhook urls and tokens are encrypted and masked.
- **video connections** can use ntfy, gotify and pushbullet too.
- **download and import events** carry the path, album folder, profile and library ids.

## playlists and listening

- **share your playlists** with other profiles as an editor or a viewer, with who added each song and a short activity log.
- **don't count plays** from a playlist (sleep or kids playlists stay out of history, stats, taste and scrobbles).
- **playlist covers made here** from the playlist's own album art.
- **import youtube music history** from a google takeout, and the year video now cuts on the beat of your soundtrack.
- **music apps** get aac and flac streams and top songs by artist id, and frequent and recent albums read only your own plays.
- **listenbrainz listens** carry the song's musicbrainz ids.

## library and downloads

- **coming from lidarr.** bring in lidarr's root folders (read-only by default) and its artists as your watchlist. lidarr is only read.
- **read-only library folders.** soulsync reads, plays and catalogues them and never changes a file there, guarded in one place so no writer can forget.
- **a folder rescan storm is gone.** on windows, reading a file counts as a change, so anything that read the library (a repair job, the loudness worker, a player) started a rescan, and the rescan held the database for seconds. reads are ignored now, a rescan of an untouched file writes nothing, and open pages only hear about files that changed.
- **picking a cover keeps the original**, and revert puts it back.
- **downloads.** albums can take the sources in their own order, a soulseek "flac" too small to be lossless is skipped, one song from an album torrent downloads just that song, seeding torrents land in the library as hardlinks, and a prowlarr indexer that answers 429 rests on its own.
- **song.link and album.link** links open their song or album.
- **use a file i have.** from a wanted or missing song, link a file you already have instead of downloading it: one from your library, or anywhere in your music, import or download folders. it's fingerprinted first and says whether it's really that song; a file that sounds like another one needs a "use it anyway". read-only folders are linked in place.
- **switching an album's edition can retag its files.** other versions shows the tag changes per file before anything is written, matches files by recording id first and never by number alone, skips read-only, hand-tagged and busy files, and can be undone from filled tags.
- **download pacing per streaming source (#2414).** off by default: give qobuz, tidal, deezer or another streaming source a cooldown between song starts, so an account isn't flagged for pulling too much at once. only a real stream start counts. in hybrid mode the next source takes over while one cools; a song only that source has waits in line and starts by itself when it's free (oldest first, cancellable, kept across a restart), and in best quality mode it waits for the better file instead of settling. the downloads page says "waiting for qobuz, starts in 23 min".
- **private trackers: no hit and run.** a private torrent always downloads whole, and only the song you asked for is imported.
- **shuffle on your songs** with nothing filtered draws from the whole library, not the first 500, and the library has **numbered pages**.
- **two long titles never land on one file.** a name cut to fit gets a short hash of the whole name.
- **multi-disc albums** reuse the album folder when the template keeps discs in one folder. thanks @fuzzcrash (#2384).
- **soulseek artist folders filed in kana** pass the artist check. thanks @Beehtrix (#2392, #2394).

## download settings

- **one place for downloads (#2415).** settings > downloads is now sources, clients, indexers, library downloads, policies and filtering. prowlarr has its own indexers pill, each library picks its download client and folder, and seeding, stalls and usenet cleanup sit together under policies. nothing was lost, it moved. audiobook usenet cleanup after import now actually runs. thanks @SeadogsBooty for the idea.

## requests

- **a fuller requests page (#2416).** each request shows who asked and when (every requester when several people ask for the same thing), who approved it or last changed it, its quality profile, target library, requested seasons and where it came from (soulsync or seerr). sort and filter by requester, kind, library and profile, hover a date for the exact time, and open a request's history: asked, approved, declined, downloading, available. thanks @SeadogsBooty for the idea.

## fixes

- **video.** the wrong-match check now uses the imdb id first and a year gate (the super was matched to super mario), and its first run only lists what it found. a french film's french name is its original (#2401), manual search leaves out other titles' releases (#2399) and shows season pack details (#2395), a pack grabbed again shows as downloading (#2397), and episode rows and failed download rows fit a phone (#2396, #2398).
- **download clients (#2336).** settings now has the download clients section, and video, audiobooks, torrent and usenet music go to the instance their library is routed to.
- **acoustid.** your own app key gets its own rate limit and a one-click link uses it (#2390, #2411), and the scan reads the library a page at a time and saves progress (#2404).
- **metadata and import.** album batches pick the right edition (#2391), a hand-set track artist beats the import's guests (#2388), a replaced album artist takes the credited name (#2389), artist.nfo and pictures no longer hang (#2393), and a disc 2 track never joins an old disc 1 folder.
- **settings.** connections shows metasync, give back and notifications on both sides (#2403, #2406), the music and video settings use the same titles (#2405, #2407), the i no longer repeats the line above it (#2402), and every sheet moves the floating buttons off its foot (#2409).
- **the public api's settings hide every secret.** `GET /api/v1/settings` only hid its own short list, so the deezer arl, torrent and usenet passwords and other saved secrets went out to any api key. it now hides everything soulsync keeps encrypted. if you've handed api keys to anything you don't fully trust, rotating those secrets is a good idea.
- **watched bars on home.** movie and episode cards on home and every row now show how far you got and a check once watched, like youtube cards already did. a rewatch shows the bar, not the check. the app does the same from 0.6.4.
- **browser playback (#2417).** a wav a browser can refuse (24 or 32 bit, float, more than two channels) plays from a lossless copy like aiff does. plain 16 bit wavs still play as they are, and your files are never touched.
- **deezer export (#2419).** exporting a playlist to deezer failed with an internal error. soulsync sent a field deezer doesn't take; it now sends the one it expects.
- **unowned songs in music apps (#2422 to #2425).** with show unowned songs on, music app search finds unowned songs from the whole catalogue, they start playing while they download, daily mixes carry their discovery songs, and radio and instant mix blend unowned songs in. a song you're still being shown is never pruned, one listen counts once, at the scrobble for apps that scrobble so feishin loading the next song early doesn't count it, including apps that send their calls as form posts (#2439, #2440), the fast start only plays a close match (title in any script, any of a collab's artists, length) (#2437), deezer and itunes songs keep their own id, and profiles with no music or hidden explicit songs get no unowned songs (#2432 to #2436), and the background copy of an unowned song now actually downloads (#2431). thanks @PfannkuchenWolf.
- **release dates players can read (#2426).** the full release date goes into the date tag, so feishin and navidrome sort recent releases, and an originaldate already in a file gets the full date when it's the same year. one is never made from a reissue's own date. the release year repair handles singles too.
- **lyrics from whisper (#2427).** songs with no lyrics online can get them from whisper, the same engine as video subtitles: a switch in settings > library, a library action, and the lyrics filler falls back to it. existing lyrics are never replaced.
- **request front ends act for whoever asked (#2429, #2430).** an admin key can start an immediate, album-grouped download of another profile's wishlist tracks (`POST /api/v1/wishlist/process` with `track_ids` and `profile_id`, or `download_missing`), and library-check shows that profile's wishlist. members still only get their own. thanks @Miista.
- **lidarr's copy can go after import (#2441).** a new "delete lidarr's copy after import" switch (off by default) has the cleanup delete lidarr's own files too, for a root folder that's only a download area, so albums stop piling up twice. it never applies while lidarr imports every download. thanks @Miista.
- **whisper lyrics hear songs (#2448) and run on the gpu (#2442).** lyrics used the video subtitle settings, whose speech detector misses singing over a band, so a song came back with a line or two and "no vocals detected". songs skip it now (a "skip the quiet parts first" switch brings it back, set looser for music), a sung line whisper is sure of is kept, settings > library > tags picks the model and language for lyrics, and the full large-v3 joins the models (turbo and distil drop lines in songs). library > subtitles shows on the music side too, and where an nvidia card is there but its cuda libraries aren't, one click downloads them beside the models: no container change, no restart. and a new "separate the vocals first" switch (off by default) splits each song with sample studio's separator and transcribes only the vocals, so the band stops drowning the words.
- **tidal albums come out whole (#2443).** an album download finds the album on tidal once and takes each song by its exact id, so an album that's whole on tidal no longer comes out half mp3, and a result shows the quality the song is really offered in.
- **the lossless check reads three slices (#2444).** one quiet intro no longer reads as a transcode, a file from tidal, qobuz, deezer or amazon is never quarantined (only noted), and the check can be turned off per quality profile or everywhere.
- **wishlist runs started by hand check your library too (#2445).** a run from the wishlist page or `POST /api/v1/wishlist/process` skipped the owned check the timer has, and downloaded a second copy of a song you already had. thanks @Miista.
- **mirrored playlists refresh every day (#2308).** a built-in daily job reads every mirror with a source behind it again, so songs added on spotify later arrive.
- **converted video plays with sound on the shield.** an xvid .avi's mp3 was copied into the converted stream and android tv's decoder stopped at the first packet. converted streams carry aac now.
- **shuffle my library stays in the profile's lane.** a kids profile's shuffle could hand out a song from an explicit album, which then refused to play. it only picks songs the profile may play now.
- **episodes requested in the player land with their details.** their wishlist rows had no title, air date or picture, and the art backfill fills ones already missing them.
- **show pages** show the bar on a part-watched episode, and the **notifications tray** gives running work and notes their own share of room.
- **switching an album's edition keeps its original date** when musicbrainz has none for the release group.
- **the version notes read in light mode.** the big version number in the corner was a white outline on white.
- **sonic adventure and radio from any song.** pick where to end and the app plays the way there, song by song, from your server's sonic analysis (`/api/player/music/adventure`). a big library is only a few percent analysed for weeks, so a start, end or radio seed the analysis hasn't reached is analysed on the spot (a few seconds) and joins the index at once. a radio or journey has each song once, even when you own it on two releases.
- **kids only see what they can play.** the songs list, search, the albums list and recently added hid nothing from a profile that hides explicit music, so taps did nothing and queues stopped dead on songs the stream then refused. library shuffle draws only what the profile may play too.
- **downloads can't spawn ghost albums.** a download copied into a transfer folder that is your library sat there a few seconds while it was tagged; the folder watcher adopted it as a loose song on a "various artists" album, then the move left that album pointing at nothing. the watcher now leaves files the pipeline is working on alone.
- **recently added albums is back on the web player's for you tab** (it read a list that took 5s+ on a big library, so it came late or not at all), and **the flow card has pictures** (the albums you play most).
- **pairing behind docker and proxies.** `SOULSYNC_CONNECT_PUBLISHED_PORT` tells the app the port docker publishes (`28443:8443`), the pairing qr is always black on white (light mode drew it inverted), and the app says in plain words what's wrong.
- **player app 0.7.5 and 0.7.6.** radio from any song, sonic adventure, play next for one song, an equalizer with twelve presets and your own curve, plex-style smart filters for movies and shows, chapters with pictures in the player, songs that won't play are skipped, and a tv details panel that keeps the remote.

## tags and repairs

- **tags land where players read them.** composer, grouping, conductor, remixer, lyricist, language, work and movement were written as custom tags most players ignore, key went to the wrong field and compilation was the text "true", so a re-downloaded mp3 lost composer, grouping and bpm. they're written in the standard frames now, and every reader still reads the old spots, so nothing tagged before reads less. golden snapshots of every writer in every container keep it that way, and the tag view shows the record label on flac, ogg and opus.
- **one writer for library files (#2449).** track number repair, album release year, mbid mismatch, album tag consistency, compilation origins and the loudness worker used to write files themselves. they fix the library now and re-tag / reorganize bring the files, so hand-tagged files and locked albums are respected and re-tag and reorganize can't race on one file (a tag save after a move put a file back at its old path). retired settings: album release year's "update date tag", "prefer original year" and "rename folders", and track number repair's "reorganize files". thanks @nick2000713.
- **an album you picked keeps its name (#2451).** downloading an ep or compilation filed every track under its own single or original album, so one release became a pile of singles. thanks @mvanhorn.
- **season packs with a site in the title tag import (#2450).** "PSArips.com | MobLand.S02E01..." in the file's own title was read as the show, so all ten episodes were refused.
- **Update yt-dlp works on installs built with uv (#2452).** the proxmox community script makes its venv with uv, which has no pip, so the button always failed. it now installs through uv when pip is missing. thanks @PfannkuchenWolf for the diagnosis and the diff.
- **torrent and usenet clients work when the type was never saved (#2453).** the dropdown showed qBittorrent (or SABnzbd) but an older saved config had no type, so Test said "pick a torrent client" and no torrent was ever sent. a client with a URL and no type is now the one the dropdown shows, the source tile says why a test failed instead of just "Connection failed.", and the server log records it. thanks @auggie246.
- **episodes wished from the player look like any other wish.** missing episodes of a show you own landed with an initials circle instead of the show poster; they now carry the library poster, and rows that already landed get it on the next wishlist visit.
- **the player knows what you already asked for.** a missing episode says WANTED, REQUESTED or DOWNLOADING and its button says so, and a title page's Request button says On your wishlist, Requested or Downloading before you click, by the same rule the manager uses.
- **Top 10 and top rated rows are real.** the library ranked tmdb averages with no votes behind them, so the Top 10 was all 10.0s from a handful of votes. ratings are now weighed by votes (trakt, IMDb), on the web player and the app, and a film in two libraries is one card.
- **playlist covers show in the app.** the app was refused the cover of a playlist you made, so Vibes drew an empty square.
- **a show your media server split in two reads as one.** Plex can keep one show as two (the same series in differently named folders on two drives). each copy's page showed the other's seasons as missing, and Get all asked for episodes you had. a show page now counts every copy's episodes and plays them from where they are.
- **kids see no explicit album art on their mixes.** a profile that hides explicit songs already never played them, but its Flow and daily mix covers could show a parental advisory album. covers now come from the songs it can play.
- **the calendar knows what's already wished.** an episode someone in the house had wished still showed as Missing, with a Request button, on another profile's calendar. it now says Wanted everywhere, like the show page.
- **the app's sidebar can show your weather and holidays.** the app may read the profile's sidebar weather, so the player app paints the same sky as the manager.
- **a member sees their own requested downloads (#2438).** a movie or show downloading from a member's wishlist (a request from litefin or seerr, say) now shows on their downloads page; the automatic grab never recorded whose wish it was. thanks thibs.
- **scripts without a token (#2428).** on a single-user install, 3.7.1's built-in guest profile made every call without a session or api key fail with 401. a switched-off guest no longer counts as a second profile, so cron jobs and health checks work again. thanks @JoeKarlsson.
- **play queue in music apps (#2421).** saving the play queue failed as soon as it held an on-the-fly song. savePlayQueue and savePlayQueueByIndex now keep them, and getPlayQueue gives them back. thanks @PfannkuchenWolf.
- **deezer placeholder artists (#2420).** the album catalogue backfill turned deezer's combined "a, b, c & d" placeholder into a real library artist. it now splits it, only links artists you already have, and never mints the placeholder. thanks @PfannkuchenWolf.
- **one decision for artist credits (#2153, #2372).** every place that reads an artist credit asks one kernel now, so a duo at the front of a list ("krept & konan, abra cadabra") and names with " x " ("a1 x j1") land on the right artist. an artist's name has one key, compilations heal in the catalogue, and files are only written through re-tag and reorganize. thanks @nick2000713 for sticking with this one.
- **season buttons on phones (#2418).** a show's season rows ran off the screen and the floating buttons covered the last one. the buttons now wrap under the season name and the list scrolls clear.
- **last played stays put.** the library's last played date was cleared every 30 minutes by the play count sync. it now only writes what changed, and a one-time pass fills it back in from your listening history.
- **faster and smoother.** the first load of a page draws from data sent with it, settings no longer searches the disk for ffmpeg on every load, the devices tab shows your devices at once, and the hourly database tidy-up and the retry cleanup hold the database for a moment instead of up to 40 seconds.
- **music apps.** feishin no longer shows a jukebox error on every start (#2412), and a compilation song is its performer's, with that artist opening on the albums they're on.
- **and more.** loudness has an off switch and what it measures reaches the files (#2408), jellyfin 12.1 playlists no longer empty (#2400), a quarantined grab fails instead of parking forever (#2387), tags are never written into a fragmented mp4 as it is, expired cached albums are served at once and renewed in the background, and song.link works again after odesli's public api went away.
