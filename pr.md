# soulsync 3.7.1: `dev` -> `main`

**live tv, hardware transcoding, ai subtitles, sonic analysis, a social layer and the biggest player + app pass yet.** soulsync now tunes live tv from hdhomerun and m3u/iptv with a shared hls relay, timeshift buffer and dvr rules. video transcoding uses your actual gpu with segmented hls vod quality switching and hdr tonemapping, ai subtitles can generate, auto-sync and translate tracks, and music gets waveforms, bpm/key, sweet fades and sonic radio. the player grows plex-style title pages, play version, a guest profile, reactions while watching and "send to", and your phone can drive the tv. the android and shield tv app has a matching release (**0.6.0**) with picture in picture, widgets, android auto, play on and the social layer.

## live tv and dvr

- **hdhomerun, m3u/iptv and xmltv.** discover hdhomerun tuners on your network (or add by ip), connect m3u playlists and xmltv epg guides, and manage channel visibility, numbers and epg mapping.
- **shared hls relay and timeshift.** one tuner stream is shared across everyone watching the same channel (enforcing your tuner count), with a rolling timeshift buffer so you can pause and rewind live tv.
- **dvr rules.** schedule recordings by title or channel with new-only filtering, before/after padding, keep limits and scheduled epg refresh, landing straight in your tv or movie library.

## transcoding, hls vod and trickplay

- **hardware gpu transcoding.** probes the gpu that is actually present (nvenc, vaapi, qsv, videotoolbox), decodes and scales on the card, and falls back cleanly to cpu when a stream cannot be handled in hardware.
- **segmented hls vod and quality switching.** switch between direct play, original (hls), 1080p, 720p, 480p and 360p on the fly, with automatic hdr-to-sdr tonemapping on sdr displays. a burst of seeks past a converted stream now starts one stream, not one per step.
- **trickplay seek thumbnails.** generates and serves jellyfin-compatible `.trickplay` sprite sheets beside movies and episodes so scrubbing shows real frame previews.
- **chapters and skip markers.** skip intro, recap, credits and commercial breaks (a button, skipped on its own with a way back, or never, per profile), plus a picture for every chapter of a movie or episode.

## ai subtitles

- **dedicated ai subtitle queue.** generate missing subtitles locally with whisper, guarded by vad and line shaping, right from the player or manager.
- **auto-sync and translation.** auto-align out-of-sync `.srt` files with ffsubsync (preview before applying) and translate subtitle files to another language.

## music analysis and loudness

- **waveforms, bpm, key and sweet fades.** analyzes tracks for waveforms, tempo, camelot key and transition points, powering sonic similarity (track radio) and sonic adventure paths.
- **volume levelling everywhere.** replaygain loudness levelling across playback, writing new measurements into files as replaygain tags.
- **holiday music (#2332).** christmas and holiday tracks stay out of everyday mixes until they are in season, and holiday or rule-matched albums can route to a secondary folder.

## reactions, send to and comments

- **react while you watch.** 18 animated reactions (noto animated emoji, cc by 4.0). yours bursts up the screen; other people's float up the edge at the moment they made them, with their name. the busy moments become a ridge over the seek bar you can jump to. everyone's, only yours, or off, per profile.
- **send to.** send anyone on the server a film, episode, song or album, or one moment in it ("the bank scene, 1:02:05"), with a note and a reaction. it lands in their notifications and on home under **sent to you**, opens at the moment, and they can answer with a reaction. you hear when they've watched it, unless they turn that off.
- **comment threads.** comments take reactions and one level of replies, and the author hears about both.
- **safe by default.** someone who can't watch a title (a rating limit, a hidden library) is left out of a send and named. a kid's profile sends no free text, and the guest takes no part.

## the player

- **plex-style title pages.** movie and show pages with scores, chips, reviews (every tmdb review now), extras and cleaner related rows, a title you don't own opens its own page, and a show page tells missing episodes from ones not aired yet.
- **play version.** every copy of a title across your libraries, so you can pick the 4k or the other cut.
- **the panel under the picture.** marks, comments, the season's episodes and the title page's rows, without leaving the video.
- **a guest profile.** a built-in guest that watches and listens and keeps nothing: no history, no progress, no requests. off when login is required.
- **play on.** your phone drives the tv app: play something there, pause, seek, skip, add it to up next, or bring what the tv plays back to the phone at the same spot.
- **auto-play next and video playlists.** finishing an episode or collection movie automatically queues what is next, and you can build and play your own video playlists.
- **two-way plex and jellyfin continue watching.** in-progress movies and episodes from plex or jellyfin merge into continue watching (with plex on deck next-up episodes, one per show), items finished elsewhere drop out, brief accidental taps don't count, and resume offsets + watched marks push back to plex and jellyfin.
- **home.** watched checks on the rows, season posters on episode and youtube rows, overlay studio posters on recently added episodes, rows up to 50 items, and recently added music that shows at once.
- **in-app trailers.** server-side trailer stream proxy plays trailers inside the native player on web, mobile and tv.
- **search.** includes live channels, video playlists and music playlists, with a quick search endpoint and a shuffle of the whole library in a moment.
- **fast discover mixes.** for-you and holiday mixes warm in the background (~120-250 ms instead of blocking).

## the soulsync player app (0.6.0)

a new release of the android and android tv (shield) app is out to match 3.7.1:

- **apk (always the newest):** https://github.com/Nezreka/soulsync-mobile-app/releases/latest
- **repo:** https://github.com/Nezreka/soulsync-mobile-app

what is new since 0.5.5:
- **reactions, send to and comment threads**, the share card, and the sent to you row.
- **play on**: drive the tv from your phone, add to its up next, or watch on this phone from where the tv is.
- **picture in picture**, a now playing **widget**, a continue watching **widget**, long-press **shortcuts** and a **quick settings tile**.
- **android auto**: your library, playlists and recent plays in the car, with album covers.
- **the lock screen**: like and shuffle for music, a sharp cover, and videos in the shade and on the lock screen too.
- **skip intro, recap and credits**, a sleep timer that keeps going with the sheet closed (with end of this one and a fade), and **voice search**.
- **plex-style pages**: season view instead of episode pages, play version, the panel under the picture, who's watching on launch, the guest profile.
- **youtube channels as shows** (years as seasons) on tv and phone.
- **pair on the home network without connect.ssync.net**, and a renewed server certificate no longer unpairs a device.
- **tv polish**: the sidebar never scrolls the page, back goes page, home, sidebar, leave, and a pile of focus fixes.
- needs 3.7.1 on the server.

## playlists and discovery

- **your playlist's order reaches the server (#2374)**, a sort can become the order, and a mirror's server playlist follows its source's order too.
- **rotating personalized playlists (#2351).** daily mixes and the rest can rotate like mirrors, and a mix's songs keep their downloads while it serves them.
- **apple music mirrors match by their apple id (#2377)**, and so do songs added to your own playlists from an itunes result.
- **admins and admin api keys can mirror a playlist for another profile (#2379)**, and read a profile's mirrors.
- **playlist pipeline for every profile (#2378).** an admin's all-playlists pipeline or refresh can cover every profile, each synced as its owner; a member's own schedule or paused playlist always wins.

## downloads, clients and library

- **multiple download client instances (#2336).** add multiple qbittorrent, sabnzbd, nzbget, transmission or deluge instances and route them per library.
- **whole-album quality upgrades.** per-profile option (off by default) to upgrade whole albums together.
- **hybrid priority mode (#2330).** runs every query on a source before moving to the next.
- **subsonic on-the-fly streaming (#2341).** stream unowned tracks through subsonic apps and promote them straight to the wishlist.
- **give back to musicbrainz and acoustid (#2335).** opt-in submission of verified fingerprints and metadata improvements.
- **genres roll up (#2373).** a genre off your whitelist becomes its nearest parent instead of being dropped, with one max genres for every path.
- **native rating logos (#2327)** in overlay studio, and failed video download rows say why, lined up and without terminal colours.
- **quarantine** deletes one kind at a time, **usenet** tracks of one release share one client job (#2371), and the clients speed total counts only transfers moving now (#2364).
- **library views** pick the lock, the rename count and the play stats per view, and a scan never invents "unknown artist".

## video

- **grab season** wishlists what it can't find and tries a season pack (#2368, #2369), with season pack preferences and size caps (#2345).
- **languages (#2366).** a file in none of your languages says so, with a search for one that is.
- **title names (#2367).** search a title under the name your countries know it by, and choose which title the library shows.
- **missing episodes** already asked for say so on the show page.
- **soulseek video** finds a finished file slskd saved under a new name, removes a download refused as not an upgrade, and never grabs again what a title refused at import. an extras or specials folder doesn't name the show.

## the server and setup

- **the remote access port is gated.** a browser on the remote port gets no profile picker; tokenless browsers are refused unless require login is on.
- **pairing.** pair on the home network without connect.ssync.net, docker compose bridge ips (#2348), a stale 429 pairing status clears (#2349), and a new phone can pair again.
- **folder checks** say who soulsync runs as, who owns a folder, and spot files inside it that soulsync can't change (root-owned songs, say).
- **umbrel.** an umbrel app package in `templates/umbrel`.
- **metadata updater** never puts a stranger's photo on an artist (theaudiodb only by musicbrainz id), and spotify first is a choice again.

## performance and fixes

- **big-library db speedups.** six covering and partial sqlite indexes, ttl caches on library health, neglected albums and genre stats, collections that answer at once, and opening an album never waits on the write lock.
- **re-tag findings close.** isrc, bpm and source id rows verify (#2381), and cover rows heal: a stale navidrome cover id is found again, and a cover art archive link with no art takes the release group's or stops being offered (#2383).
- **the expired download cleaner** keeps hand-picked downloads that carry an old wishlist batch label (#2382).
- **matching and library fixes.** spaced japanese and fullwidth matching (#2352), stale musicbrainz disambiguation tags cleared (#2350), an artist's own youtube channel lends its @handle as an alias (#2353), a record label is a name not an object, the daily mixes can be switched off (#2376), multi-mbid sanitization (#2344), non-latin titles (#2329), playlists match the album a track names (#2331), jellyfin playlists never emptied (#2334), bulk deletes (#2333, #2339), failed video download removal (#2337), profile menu scroll and search (#2338), flac `artist.nfo` (#2343), ai subtitles from a file card (#2363), the soulseek download path (#2357), and pairing checks reachability before showing a code (#2328).
- **downloads.** soulseek says a refused search was refused instead of "no match", prowlarr indexers it backed off are left out of the per-indexer search, an imported soulseek audiobook leaves no copy behind, the watchlist honours the similar artists pause, and soundcloud uploads can be wishlisted through the api.
- **docker and video.** search-all no longer replaces a file with equal quality, mode `000` import permissions are fixed without thread races, and docker ships a writable `yt-dlp` overlay.
