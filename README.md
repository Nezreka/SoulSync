<a id="top"></a>

<p align="center">
  <img src="./assets/trans.png" alt="SoulSync" width="420">
</p>

<h3 align="center">Your own media ecosystem: music, movies, TV, YouTube, audiobooks and podcasts, with a player of its own.</h3>

<p align="center">
  Find it, fetch it, verify it, tag it, file it, play it, anywhere.<br>
  One self-hosted app in place of a stack of *arr apps, taggers and scripts, with its own player and free remote streaming.
</p>

<p align="center">
  <a href="https://github.com/Nezreka/SoulSync/releases"><img alt="Version" src="https://img.shields.io/github/v/release/Nezreka/SoulSync?style=flat-square&label=version&color=8b5cf6"></a>
  <a href="https://github.com/Nezreka/SoulSync/actions/workflows/dev-nightly.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/Nezreka/SoulSync/dev-nightly.yml?branch=dev&style=flat-square&label=tests"></a>
  <a href="https://hub.docker.com/r/boulderbadgedad/soulsync"><img alt="Docker pulls" src="https://img.shields.io/docker/pulls/boulderbadgedad/soulsync?style=flat-square&logo=docker&logoColor=white&color=2496ED"></a>
  <a href="https://github.com/Nezreka/SoulSync/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/Nezreka/SoulSync?style=flat-square&color=f59e0b"></a>
  <a href="https://discord.gg/wGvKqVQwmy"><img alt="Discord" src="https://img.shields.io/badge/discord-join-5865F2?style=flat-square&logo=discord&logoColor=white"></a>
  <a href="./license.txt"><img alt="License" src="https://img.shields.io/badge/license-MIT-22c55e?style=flat-square"></a>
  <a href="https://ko-fi.com/boulderbadgedad"><img alt="Ko-fi" src="https://img.shields.io/badge/support-ko--fi-ff5e5b?style=flat-square&logo=kofi&logoColor=white"></a>
</p>

<p align="center">
  <a href="https://www.ssync.net/"><b>Website</b></a> &nbsp;·&nbsp;
  <a href="#quick-start"><b>Quick start</b></a> &nbsp;·&nbsp;
  <a href="#the-player"><b>The player</b></a> &nbsp;·&nbsp;
  <a href="#remote-streaming"><b>Remote streaming</b></a> &nbsp;·&nbsp;
  <a href="#installation"><b>Install</b></a> &nbsp;·&nbsp;
  <a href="#setup-guide"><b>Setup guide</b></a> &nbsp;·&nbsp;
  <a href="https://discord.gg/wGvKqVQwmy"><b>Discord</b></a> &nbsp;·&nbsp;
  <a href="https://github.com/Nezreka/SoulSync/issues"><b>Issues</b></a>
</p>

<p align="center">
  <img src="./assets/hero.png" alt="SoulSync on desktop and mobile" width="900">
</p>

SoulSync manages your **music, movies, TV, YouTube, audiobooks and podcasts** and plays them in **its own player**, in a browser or in the **SoulSync Player app** on Android phones, tablets and Android TV. It finds what you want on Soulseek, torrent, usenet, YouTube, Tidal, Qobuz, Deezer and more, checks every file before it lands, tags and files it, and keeps your library honest. **Remote streaming is free**: pair the app with a one-time code and it streams straight from your server, with no subscription, no account to buy and no cloud in the middle. Plex, Jellyfin (or Emby) and Navidrome are welcome, and none of them is required.

## Why SoulSync

Most self-hosted media setups are a relay race: one app wants things, another searches, a third downloads, a fourth tags, a fifth serves it, and when a handoff fails nobody notices. SoulSync runs the whole race itself and keeps the receipts.

<table>
<tr>
<td width="50%" valign="top">

**It knows what you own**<br>
Every search, playlist and recommendation is checked against your real library, so "missing" means missing.

</td>
<td width="50%" valign="top">

**It checks its work**<br>
Downloads are fingerprinted, sanity checked, quality ranked and quarantined when they don't hold up. Nothing lands in your library on faith.

</td>
</tr>
<tr>
<td valign="top">

**It plays everything itself**<br>
Movies, shows, music, YouTube, audiobooks, podcasts, home videos and a live TV guide, on the web, phones, tablets and TVs, at home or away.

</td>
<td valign="top">

**It's one app for the whole house**<br>
Profiles give everyone their own taste, rows, libraries, playlists, history and limits, with templates from Adult to Kids.

</td>
</tr>
<tr>
<td valign="top">

**It explains itself**<br>
Stuck wishlist rows show exactly which releases were refused and why. Every download has an audit trail.

</td>
<td valign="top">

**It's only as big as you want it**<br>
Use one part or all of it. **Customize** in the sidebar hides what you don't use, and each profile picks its own.

</td>
</tr>
</table>

## Quick start

```bash
curl -O https://raw.githubusercontent.com/Nezreka/SoulSync/main/docker-compose.yml
docker compose up -d
# open http://localhost:8008
```

First-run setup finds your media server and download clients on its own. You don't need any of them to start: SoulSync Standalone runs without a media server, and HiFi, YouTube and Deezer need no extra software. Then press **Open the player** at the top of the sidebar. Unraid, plain Python and the release channels are under [Installation](#installation).

> [!IMPORTANT]
> If you use Soulseek, **share files in slskd** (`http://localhost:5030/shares`), music you own. Leechers get banned by the network.

## The ecosystem

SoulSync is one server with a few faces. Everything below talks to your own server and nothing else.

| Part | What it is |
|---|---|
| **The manager** | The SoulSync web app at `http://<server>:8008`: search, downloads, playlist sync, library, tools, automations, settings and people. Where you run the place. |
| **[The player](#the-player)** | A Plex-style watch-and-listen app at `/player`: home, movies, TV, music, YouTube, audiobooks, podcasts, home videos and a live guide, for every profile. Runs in any browser. |
| **[SoulSync Player app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest)** | The player as a native Android app for phones, tablets and Android TV (Shield included), with downloads for offline, games streamed from your server and the Soul City screensaver. Paired from Settings > Devices, then [streams directly from your server](#remote-streaming), at home or away. |
| **[SoulSync for Roku](https://github.com/Nezreka/soulsync-roku)** | The player on Roku TVs and sticks, installed in developer mode and paired the same way: your rows, movies, TV, music, the live guide and Soul City. |
| **[Music apps](#music-apps-subsonic)** | A Subsonic / OpenSubsonic API at `/rest`, so Symfonium, Feishin, Amperfy, Music Assistant and friends play your library as one profile. |
| **[SoulSync Companion](#companion-browser-extension)** | A Chrome and Firefox extension that shows what you own while you browse Spotify, YouTube, Bandcamp and others, and wishlists in one click. |
| **[MetaSync](#metasync--soulsync-charts)** | An optional companion program that shares anonymous weekly taste signals with other installs and brings back **SoulSync Charts**. Off unless you install it. |

## At a glance

| | |
|---|---|
| **Player** | Its own web player, Android / Android TV app and Roku app: rows you arrange, libraries (4K, Kids, Anime, home videos), a live guide with channels, watch parties, Chromecast, chapters with pictures and skip intro, previews on the TV home, the Soul City screensaver, downloads for offline, notifications |
| **Remote streaming** | Free. Pair with a one-time code, then direct, certificate-pinned HTTPS between the app and your server. No subscription and no media through any cloud |
| **Download sources** | Soulseek (slskd), Tidal, Qobuz, Deezer, HiFi, YouTube, SoundCloud, Lidarr, Torrent (via Prowlarr or Jackett) and Usenet (via Prowlarr). One source or a drag-ordered hybrid chain. |
| **Metadata** | Spotify (with or without an account), Apple Music / iTunes, Deezer, Discogs, MusicBrainz, plus 14 background enrichment workers |
| **Media servers** | Plex, Jellyfin / Emby, Navidrome, or **SoulSync Standalone** (no server needed) |
| **Playlist sources** | Spotify, Tidal, Qobuz, Deezer, YouTube, YouTube Music, SoundCloud and Apple Music links, ListenBrainz, Last.fm, Beatport, SoulSync's own mixes, CSV / TSV / TXT / M3U files, and NewPipe backups |
| **Video** | Movies, TV and YouTube channels with TMDB / TVDB, Prowlarr, qBittorrent / Transmission / Deluge / SABnzbd / NZBGet, Plex, Jellyfin, or **Standalone** (SoulSync scans your own folders, no server needed). Plex and Jellyfin can be linked as one library with watched kept in step |
| **Audiobooks & podcasts** | Audible's catalogue with Soulseek / torrent / usenet fetching, RSS and Apple Podcasts with auto-download, both playable in the player |
| **Automation** | Visual WHEN → DO → THEN builder, 60+ triggers and actions, Discord / Telegram / Pushbullet / ntfy / Gotify / webhook notifications that retry until they land |
| **Games** | A retro library verified against No-Intro and Redump, Prowlarr and Soulseek downloads that stop when they should, and games that stream from your server over WebRTC with co-op, handoff and Instant Resume. PS3, Xbox and Xbox 360 are experimental |
| **Network (optional)** | **MetaSync** companion: share anonymous weekly taste signals with other SoulSync installs and get **SoulSync Charts** back as ready-to-sync playlists |
| **Runs on** | Docker (amd64 + arm64), Unraid, Proxmox (community script), or plain Python 3.11 |

## What's inside

<table>
<tr>
<th width="25%">Player</th>
<th width="25%">Music</th>
<th width="25%">Video</th>
<th width="25%">Platform</th>
</tr>
<tr>
<td valign="top">

[Overview](#the-player)<br>
[Setup & libraries](#setup--libraries)<br>
[Home & rows](#home--rows-you-arrange)<br>
[Watching](#watching)<br>
[Music, audiobooks & podcasts](#music-audiobooks--podcasts)<br>
[Live guide](#live-guide)<br>
[Watch parties](#watch-parties--watching-now)<br>
[Downloads & offline](#downloads--offline)<br>
[Notifications](#notifications)<br>
[Home videos](#home-videos)<br>
[Server Activity](#server-activity)<br>
[Remote streaming](#remote-streaming)

</td>
<td valign="top">

[Dashboard](#dashboard)<br>
[Playlist sync](#playlist-sync)<br>
[Search & downloads](#search--downloads)<br>
[Quality, verification & tagging](#quality-verification--tagging)<br>
[Discover](#discover)<br>
[Library & artist pages](#library--artist-pages)<br>
[Watchlist & wishlist](#watchlist--wishlist)<br>
[Import](#import)<br>
[Tools & library maintenance](#tools--library-maintenance)<br>
[Listening stats & scrobbling](#listening-stats--scrobbling)<br>
[Sample Studio](#sample-studio)<br>
[Podcasts & audiobooks](#podcasts--audiobooks)

</td>
<td valign="top">

[Overview](#video-movies-tv--youtube)<br>
[Video dashboard](#video-dashboard)<br>
[Video library](#video-library)<br>
[Detail pages](#detail-pages)<br>
[Finding things](#finding-things)<br>
[Getting things](#getting-things)<br>
[Video quality profiles](#video-quality-profiles)<br>
[Library manager](#library-manager)<br>
[Making it yours](#making-it-yours)<br>
[YouTube](#youtube)

</td>
<td valign="top">

[Automations](#automations)<br>
[Profiles & access](#profiles--access)<br>
[Games](#games)<br>
[Chat & arcade](#chat--arcade)<br>
[API & webhooks](#api--webhooks)<br>
[Help](#help)<br>
[Mobile, PWA & theming](#mobile-pwa--theming)<br>
[Companion browser extension](#companion-browser-extension)<br>
[MetaSync & SoulSync Charts](#metasync--soulsync-charts)

</td>
</tr>
</table>

**Running it:** [Installation](#installation) · [Setup guide](#setup-guide) · [Architecture](#architecture) · [How SoulSync is built](#how-soulsync-is-built) · [Contributing](#contributing) · [Using SoulSync responsibly](#using-soulsync-responsibly) · [License](#license)

---

# The player

<a id="player--radio"></a>

SoulSync has its own watch-and-listen app, like a Plex or Jellyfin client, playing straight from your SoulSync server. Open it with **Open the player** at the top of the sidebar, or go to `/player`. It runs in any browser, and the **[SoulSync Player app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest)** brings the same pages to Android phones, tablets and Android TV (Android 8.0 or newer, server on 3.7.0 or newer).

Every page is there: **Home, Movies, TV, Music, YouTube, Audiobooks, Podcasts, Home videos and the Guide**, plus Watchlist, Watching now, a release calendar, Downloads, and pages for people, studios, networks, collections and keywords.

- **Watchlist sync**: keep your watchlist in step with your own Plex watchlist or your Jellyfin or Emby favorites (Settings > Watchlist sync). Each person links their own account; titles match by TMDB id; bring in, send out or both ways; the first sync shows what would change first. Titles you don't own can sit on your watchlist too, and saving one never downloads or requests it.

## Setup & libraries

- **First-run setup**: the first time, an admin names the server, sorts folders into libraries, and sets the sidebar order and what is hidden for everyone. Members see a "being set up" screen until then. It can be run again from the player's settings.
- **Libraries**: a library is a named group of folders. You start with Movies and TV Shows, and can move a drive into a new one (4K, Kids, Anime), rename it and give it its own page in the sidebar.
- **Hidden means hidden**: a library hidden from a profile is gone from its search, rows, the guide and direct links. Rating limits and hidden explicit music apply everywhere too.
- **Your sidebar**: each profile orders and hides the sidebar's places. The server's order is the default.
- **Background work that steps aside**: intros, loudness, song analysis and preview thumbnails are worked out in the background. Instead of stopping whenever anyone plays anything (or never stopping, like Plex), SoulSync watches the machine: a conversion on the CPU or a player that starts buffering pauses the heavy work on the spot, mid-file, and it carries on once there's room again. A song playing or a direct play doesn't stop it. A game streaming from the server does (game mode): the emulator needs its core and the graphics card, so heavy work and loudness wait until the game ends, in every mode but always, and a game that runs slow keeps them off a while longer. Choose Smart, when nobody is playing, nights only or always in setup's **Extras** step, and watch it live at the top of the web UI's notification pane. Song analysis runs in its own process: if a song crashes it, hangs or eats more than 2 GB (`background_work.analysis_memory_mb`), only that song fails and the server keeps going. It takes about 500 MB and waits when that much isn't free (in a container: under the container's own limit).

## Home & rows you arrange

- **One row layout per profile** for Home, Movies, TV, Music and YouTube: reorder, hide, pick a style, for this screen or all of them. Arrange a page in a browser and the app follows.
- **Extra rows** that stay off until you want them: new releases, top 10, by decade, studios, quick watches, most played and more. A library's page has its own layout.
- **A home that knows your libraries**: "Recently added in" and "Continue in" rows for any library, a film you have in two libraries shown once with a 4K chip, and **On this day** for home videos filmed on today's date.
- **Card previews**: rest on a movie or show (mouse or remote) and the card opens with its backdrop, year, length, rating and overview. A right-click menu on every card.
- **Home previews on the TV**: rest on a title on the Android TV or Roku home and a muted clip plays in the art: the 30 seconds before where you stopped, the end of the last episode marked **Previously**, or the trailer. Play carries on from the moment shown. Never a random scene from something you haven't seen. Clips play the file as it is; only a Continue Watching title the TV can't play as it is (a 4K AV1 YouTube download) gets a short 720p conversion, and not while a game streams or the converter is busy. Wi-Fi only by default, off in Player settings.
- **Pictures made for each card**: Continue Watching shows the episode's own still, a movie its backdrop, live TV the episode on now, and a poster that's the only picture shows whole over a blur of itself instead of cropped.
- **Soul City screensaver**: leave the player or a TV app idle and it drives through Soul City, a six district town with traffic, a harbour, a steam railway, lit windows, your local daylight and weather, real moon phases and Continue Watching on its billboards. Snow and autumn leaves follow the season, and holidays (the Fourth of July, Halloween, Thanksgiving, Christmas) get two weeks of their own. **Toybox '98** is a pick away: a toy-high ride along the shelves of a handmade bedroom, with a marble run, a puppet duet and a tiny arcade. The TV apps draw Soul City natively from an art pack the server hands them.
- **People pages**: an actor's or director's page has up next for you (their titles you haven't finished), every photo and the scenes they're in in a full screen viewer, the filmography by department with sorts and filters, who they work with most, career at a glance, links out (IMDb, Wikipedia, socials), and Follow for their new work.

## Watching

- **Plays anything**: files a browser can't play are converted on the fly by the server, with seeking. Safari, iPhones and iPads get theirs in pieces (HLS), the only way they play it. Free hardware conversion (NVIDIA, Intel Quick Sync, VA-API for Intel and AMD, Apple, AMD AMF, Raspberry Pi): decoded, scaled and encoded on the GPU, and a GPU that fails hands the stream to the CPU before you notice (a file the card can't decode, like AV1 on a GTX 1080, decodes on the CPU and still encodes on the card, so 4K stays 4K). Only what has to change is converted, and a picked quality caps copied video too.
- **Chapters and skip intro**: a file's own chapter marks show in the chapter menu, and a chapter named intro, recap or credits gets a skip button. Nothing is guessed.
- **Chapter pictures**: every movie and episode with chapters gets a picture per chapter, made in the background while nobody's watching. Never a black frame or a fade: a few moments are tried and the sharpest well-lit one wins. They show in the player's chapter strip, over the seek bar as you scrub, and in a Chapters row on the detail page that plays from any chapter. Kept in the image cache, never beside your files; switch it off per library.
- **Skip intro, recap and credits**: SoulSync finds intros by matching a season's episodes (one new episode works, it uses the season before), credits by the end song and the picture (movies too, with a hint when a scene follows them), and recaps if you want. It also reads Plex's and Jellyfin's markers, Kodi `.edl` files and chapter names, and can save its own as `.edl` beside each video. Each profile picks ask, skip automatically or never for each, and the next episode can count down from the credits. Admins can adjust or remove any marker from the title's page.
- **Auto quality**: the default. Each screen says what it plays and how fast its connection to the server is, and the server picks the copy that plays as it is (another library's 1080p copy before converting the 4K one), or else the least converting. A copy with a better picture wins when only its sound has to be converted, which costs next to nothing, and a copy without your language steps back for one that has it. Keeps stalling, and it steps down a rung at the same spot, converting the file already playing rather than switching to another copy (which could sit on a sleeping drive). Converting a 4K file asks first: convert, play the original, or get a smaller copy, once per movie (a step-down never asks again); admins can set it to always convert or never, and never also covers a 1080p or 720p picked by hand.
- **Preview thumbnails**: a picture every 10 seconds above the seek bar. Made in the background for new videos by default (or new and played, or everything) per library, skipping only B-frames, so a two-hour film takes under a minute and a few MB. They go beside the video in Jellyfin's layout (so each reads the other's) and move with it on a rename, or into SoulSync's folder when a drive is short of room or you'd rather leave your media folders alone. A video Jellyfin already made thumbnails for is left as it is, never redone or overwritten.
- **Find subtitles while you watch** from SoulSync's own subtitle providers, best match first. The one you pick is saved beside the video and switched on at once.
- **AI subtitles, made on your server**: when no provider has a language, SoulSync listens to the audio itself (Whisper, from tiny to large-v3-turbo, on the CPU or an NVIDIA card) and writes proper subtitles: two lines at most, timed to the words, with made-up lines ("thanks for watching", repeats, music) thrown out. Ask for them in the player or on a title, or let it fill gaps on its own after a day of waiting. They're named `Movie.ai.en.srt` so Plex, Jellyfin, Emby and Kodi still read the language, and the first real subtitle that turns up replaces them. Nothing leaves your server.
- **Your language, on every screen**: a film or show starts in the language you pick (Settings, You, Languages; English until you say otherwise, or the one this server downloads its films in), even when the file opens with another one, and skips past commentary tracks. Subtitles come on by themselves when it's spoken in a language that isn't yours, always, or never. Switch a track while you watch and that show remembers it, episode after episode, on the web, phone, TV and Roku.
- **Subtitle timing you set once**: nudge a subtitle earlier or later and it's saved for that subtitle file and your profile, in the browser and the app.
- **The end of a video**: the next episode counts down, what you were in the middle of sits beside it, and a long unattended run asks "are you still watching?". A YouTube video plays on into its channel's next one the same way: after an older upload comes the next newer one, after the newest comes the newest you haven't seen, and finished ones are skipped. Autoplay next off, the card waits for a press. Same on the web, phone and TV.
- **Casting**: Chromecast plays anything, with files the TV can't decode converted on the way.
- **Resume or start over**: a title you're partway through shows **Resume 42:10** and **Start over**, a resume shows "Resumed at 42:10 · Start over" for a few seconds, the player has a Start over button and every card's menu has **Play from beginning**. Start over keeps your old place until you get back to it or watch two minutes, so a quick look doesn't wipe Continue Watching. Turn on **Ask to resume or start over** (Settings, You, Playback) to be asked every time.
- **Info and stats**: an info sheet on every item says what it is and what file it is. **Stats for nerds** shows the stream live: the file, direct play or converted (and why), the tracks in use, dropped frames and buffer.
- **Detail pages** with trailers, title logos, cast, extras (trailers, featurettes and deleted scenes beside a title play in place), and albums that name the songs you don't have yet.
- **Ask for what you don't have**: a profile that may download gets it at once, one that asks files a request, under the server's quotas and rules. **Report issue** works on anything.
- **A seek bar that shows it's playing**: the part of a video you've watched ripples while it plays and lies flat when you pause, hover or drag, so the exact spot reads. Still for anyone who asks their system for less motion. Same on the web and TV.
- **Comments and moments**: leave a comment on a title for others on the server, and mark a moment on the seek bar that others can jump to.

## Music, audiobooks & podcasts

- **A music hub** with artists, albums, playlists, your mixes and artist mixes, a full now-playing view with word-by-word karaoke lyrics (multi-source fallback across LRCLIB, Paxsenix, LyricsPlus, BetterLyrics, lrc.red, NetEase and Musixmatch with local Whisper as last resort, duet alignment, background vocals, bilingual translations, optional OpenAI-compatible / Ollama AI translation, romanisation, and a live timing-offset editor that saves to the file and `.lrc`), a queue, and visuals that move to the song.
- **Paste any link, anywhere**: paste a Spotify, Apple Music, Tidal, Qobuz, Deezer, YouTube, SoundCloud, Bandcamp, MusicBrainz, Discogs or song.link URL into the player search bar, the manager search box, or `POST /api/v1/links/resolve`. SoulSync resolves tracks, albums and playlists across catalogs with clear multi-catalog fallback, checks whether it's already in your library, and offers one-click Play now, Add to wishlist, or Download now.
- **The music keeps going**: when your queue is about to run out, songs like the last few you heard are added (a switch in the player's settings). A song you add yourself plays before those.
- **Songs you don't have play too**: an album, playlist or mix plays its missing songs from your own Qobuz, Tidal or Deezer login or the web, in full when title, artist and length fit, else a 30 second clip, with **Get it** beside them. An artist's page lists the releases you don't have, and those play too. Nothing is downloaded, and a switch turns it off.
- **People here**: what someone else on the server plays, as playlists, when they turned that on.
- **Song radio and sonic adventures**: **Start radio** on any song (its menu, or the spark on now playing) plays the songs that sound like it, by artists like its own, weighed by what you play, and never ends. It's the same radio in the sidebar player, stations and music apps. From the song playing, it keeps playing and the radio replaces what was queued after it. **Sonic adventure** picks a song to end on and plays the way there: the songs between sound like the path from one to the other. Same on the web, phone and TV.
- **A DJ in the player**: one button that picks what plays next from your own library, by how the songs sound. **Bridge** puts a song between every two that leads from one to the next, **Sound-alikes** the nearest one after every song, **Two in a row** gives every artist a second song, **Same mood**, **Same artist** and **Same years** stay with the song that's playing while your queue waits, and **Surprise me** takes another way each time. Switch whenever you like, or ask for other songs. Its songs are marked in the queue, yours stay where they are, and off takes its songs out again.
- **Volume levelling** from the ReplayGain SoulSync already measures: Off, Track, Album or Smart (album levels while an album plays in order, song levels on shuffle and playlists), a target loudness, a pre-amp and clipping prevention from each song's peak. Songs without ReplayGain are measured in the background, the moment they're played first (a Settings switch turns that off). Set per profile in Settings, You, Music; Subsonic apps get the same gains.
- **Quality chip, 10-band EQ and Play-on**: Now Playing shows the format, bit depth, sample rate, path (Direct or Converted) and ReplayGain gain in a tappable chip that opens Stats for Nerds; includes a live equalizer with per-device profiles (Headphones, Speakers, Car, Studio): ten sliders and bundled AutoEQ presets, or a parametric curve of up to 32 bands: search thousands of headphones measured by AutoEq by name, load an AutoEq, PEQdB, squig.link or Equalizer APO file, or drag the bands yourself, all kept with your profile; effect dials beside it (deep bass, punch, air, width, room and balance) that never clip; a one-tap Devices menu to hand playback to another paired screen; an optional slow moving background (off by default, respects reduced motion); share links on albums and playlists; and "Featured on your playlists" and "You might also like" rails under every album.
- **Every song plays in the browser**: ALAC, AIFF, WMA, APE, WavPack, DSD and anything else Chrome or Firefox won't play is converted once on your server and kept, then plays and seeks like any file. Lossless stays lossless (FLAC at the same sample rate and bit depth), only what a browser can't play is touched (an AAC .m4a, MP3, FLAC, Opus or WAV never is), and the next songs in the queue are got ready ahead so gapless and crossfade still work. The cache sits beside the databases, never in your music folders, and keeps under a size you pick (5 GB to start), songs played longest ago going first. Chromecast gets the same copy. Safari and iPhones get FLAC in an MP4 (the same audio, not encoded), so skipping lands where you tapped.
- **Music quality per browser**: the original file, or a 320, 256 or 128 kbps copy your server makes for a slow or metered connection, with its own choice for mobile data. Now Playing shows what you hear and what it was made from (`AAC 256k · from FLAC 24/96`).
- **Every song analysed**: tempo, key, a waveform and where each song really starts and ends, worked out in the background for the whole library (new songs first, then what people here play, and a song you play jumps the queue). A BPM or key tag already in the file wins (on a test of 400 songs the tags agreed with the providers 98% of the time, the analysis 67%, or 87% allowing half and double tempo); the analysis fills the rest. A confident answer can be written into files missing the tag: new files only by default, never a hand-tagged one.
- **AutoMix and Flow**: sample-accurate gapless playback for albums (consecutive album tracks and continuous live or concept albums never fade over each other), **Smart Fades** that trim dead silence and long quiet outros using each song's analysed cue points, and a **Beat mix** that really mixes: your server lays the next song's beats and bars on this one's (up to 6% of tempo, half and double time too, the pitch stays), lets the bass change hands halfway, and eases back to the new song's own tempo. 16 beats when the keys go together, 8 when they don't, and songs with no steady beat just fade. The seek bar shows the waveform with a subtle pin where the next track mixes in, and **Flow order** in Up Next reorders mixes and radio by sound, key and tempo while keeping the playing song put. A playlist sorts **By sound** the same way, and **Keep this order** saves it.
- **A queue you can change**: drag songs in the player's bar or in full screen (or move them with the keyboard), take one out, or clear everything that's next, each with an undo. One you like is kept as a playlist with a click.
- **Several songs at once**: tick songs in any list, then play them, queue them or put them on a playlist.
- **Playlists in the sidebar**: drag a song, the ticked ones or a whole album onto one to add it, with an undo.
- **Songs that would fit**: under every playlist of yours, with why each one fits. Hear one or add it with a click.
- **A sleep timer that fades**: the last half minute gets quieter and quieter instead of stopping mid-song.
- **Even sound**, on by itself: loud scenes come down and quiet ones up while you watch, so nobody holds the remote through an action film. **Night** does it harder, for when people sleep. Nothing has to be scanned first, so it works on Live TV and on loud adverts too.
- **Clear voices**: speech up, music and effects down. Films in surround have a speaker just for voices, and that's what it lifts.
- **Level video loudness**: very quiet films and very loud videos brought to one level, measured in the background (nothing is written into the files). A few seconds per file are enough, so a big library is ready in days.
- **Audiobooks and podcasts** with chapters, resume and progress kept across every screen.
- **YouTube**: a video you downloaded plays in the player with resume and queue; one you haven't plays in YouTube's own embed. Channels work like shows: each video shows where you got to or a watched check, the menu marks it watched or unwatched, a channel marks all its videos at once (it asks first), says how many are left on its card, and its page can show just the unwatched ones.
- **Mark watched or unwatched at every level**: a film, an episode, a season, a whole show, a YouTube video or channel, an audiobook, a podcast episode or a whole podcast, a home video, from its More menu on the web, phone, TV and Roku. Either way it starts from the beginning next time, and Continue Watching lets it go (the media server's resume point too).
- **Endless song**: one more stop on the repeat button. The song never ends: it jumps between moments of itself that sound alike, on the beat, where you can't hear it.
- **Watch an endless song**: the **Endless ring** draws the song as a circle, with an arc for every place it can jump to. It lights up as it plays, you see the next jump coming, and a tap on the ring goes there. Pick it with the other visuals while Endless song is on.
- **Who made it**: an album's page names its performers, writers, producers and engineers from MusicBrainz, what its songs sample and who sampled them. Click a name to see everything they worked on, your own songs and albums first.
- **What people wrote**: reviews of an album or artist from CritiqueBrainz on their pages, with a link to write your own.
- **Explore**: cities, record labels, producers, years and the artists around one you play, closest to your taste first. Every card opens as a mix. What's close is worked out on your own server.
- **Favorites**: a star on any album or artist, in your library or not, and a **Favorites** tab on the Music page. It's the same star your music apps set, and it's yours alone.
- **Coming soon**: an artist's page counts down to releases that are announced but not out, and one click has SoulSync get them on release day. The release calendar can do that for them too.
- **Other editions** of an album are a pick on its page: the standard one, the deluxe, the anniversary reissue, each saying whether you have it.
- **Your other browsers**: music playing in another tab or on another computer of yours shows in the player. Pause it, skip, seek, turn it down and see its queue from here, or move it here at the same moment.
- **Radio from anything**: a song, an album, an artist or a playlist starts one, in both players.
- **Shuffle everything**: the whole library, or whatever you filtered it to, each song once before any repeats.
- **Play when it's ready**: a song or album on its way plays the moment it's in, or goes in the queue when something is on.
- **Pick your output**: headphones or speakers per browser, remembered, back to the default when they're unplugged.
- **Volume from 0 to 150%** in the web player, on a TV, a phone and a Roku, where video and music each keep their own. On a TV Dolby and DTS reach your receiver untouched at 100%, and only the sound is converted at any other volume.
- **Plays count**: a song played in the player is a play in your stats, mixes and scrobbles.
- **MilkDrop**: the Winamp visuals, 470 presets, next to SoulSync's own in the web player and the sidebar player. It moves on by itself on the beat (or with each song, or never), **H** is the next one, and you can keep to your favourites. Nothing of it is downloaded until you pick it.
- **Skins for Now Playing**: 47 looks in the web player, from a turntable, a cassette and a tape machine to level meters, a radio dial, a snow globe or just the cover. Five of them are a whole 1995 desktop, with menus, a pixelated cover and a monitor that plays a maze, pipes or lamps to the music. Five more are a pocket player with a click wheel: your whole library, the volume and the song are under one thumb, and there's a game of bricks. The last five are a stack of hi-fi: a disc deck, an equalizer and an amplifier, where every slider and knob does something to the sound. They're real controls: put the needle somewhere else, wind the tape, turn the dial. Change the colours, letters and background of any of them, save it as a file, or share it with everyone on your server.
- **The manager's sidebar player** is still there for music while you work, and the two share the sound: music goes on when you switch between the manager and the player, and starting something on one side stops the other. It has a Now Playing view with album-colour glow, synced lyrics, visualizers, crossfade, a sleep timer and OS media controls; a reorderable queue that can **auto-download** tracks you don't own yet, volume levelling from each song's measured loudness; and **Radio mode**, **Artist Radio** and **Library Radio** (an endless shuffle of your own collection).

## Live guide

- **Channels from your own library** that run on the server's clock, so every device shows the same thing airing. Tune in at the minute it's on, then channel up and down like a TV (page up / down, a remote's channel keys, or type a channel number).
- **Make channels**: hand-pick exactly what's on it (shows, only some seasons if you like, films and YouTube channels in any mix) and how often each airs, or add everything matching genres, decades, studios, networks, people, a film series, a lowest score, only what's new or kids only, with a keep-off list. Say how it airs: everything taking turns, shuffled or in order, episodes back to back, films only in the evening. A live preview shows the next hours as the guide will air them, and starters (Saturday morning cartoons, movie night, comfort TV, one show start to finish) get you going. Admins make them for everyone, anyone can make their own, and each profile arranges its own lineup.
- **Seasonal channels** come on by themselves around each holiday and go again after it: every Christmas movie you own, every Christmas episode of every show, Hallmark Christmas, Christmas romance, cartoons and classics, a version for kids of each movie channel (PG and under), a channel of nothing but Christmas music, and the same for Halloween, Thanksgiving, Hanukkah, New Year's, Valentine's Day, St. Patrick's Day, Easter and the Fourth of July. An admin can keep them on all year or turn them off.
- **Premieres** are decided by the server, YouTube can be a channel source, and **retro commercial breaks** are an opt-in.
- **Built on the server**: one schedule per profile, cached and the same on every screen to the minute, so a TV with hundreds of channels never builds it itself.
- **Reads like a TV guide**: station logos, Live, New and Premiere marks, category colours, a program preview, group filters with per-profile group access, a channel number column and a column you can resize. Live TV from an HDHomeRun or M3U source plays on the guide's own timeline, with a pick of which sources show and stream stats.
- **Favorite channels**: star a channel and Home gets a **Favorite channels** row under *On Live TV right now*, with what's on each favorite now, on every screen of the profile.
- **Reminders** ring on whichever screen you have open, set on the TV and heard on the phone. Faces on a channel show who else is watching, and you can join them where they are.

## Watch parties & watching now

- **Watching now** shows everyone sharing what they watch on this server, and "watching the same thing" starts a party in one click.
- **Watch parties**: a waiting room with seats, ready checks and lobby music from your library, a synced countdown, live chat and reactions on screen, a break button, scheduled premieres, and everyone steers.
- **Listen together**: the same for music. Everyone hears the same song at the same moment, each on their own device, from one queue. The host says who may add songs and who only suggests them. The host can also make a link (or show its code) that lets anyone in by name, in a browser and with no account: they hear the party's songs, chat and suggest, nothing else, and the link ends with the party. Or make it a **jukebox**: only one device plays, everyone else picks songs on their own phone, and they take turns.

## Reactions & send to

- **React while you watch**: 18 animated reactions (Noto Animated Emoji). Yours bursts up the screen; other people's float up the edge at the moment they made them, and the busy moments are a ridge over the seek bar you can jump to. Everyone's, only yours, or off, per profile.
- **Send to**: send anyone on the server a film, an episode, a song or an album, or one moment in it ("the bank scene, 1:02:05"), with a note and a reaction. It lands in their notifications and on their Home under **Sent to you**, opens straight at the moment, and they can answer with a reaction. You hear when they've watched it, unless they turn that off.
- **Comments** take reactions and replies. A kid's profile sends no free text and never gets something it can't watch; the guest takes no part.
- **Ratings and reviews**: half stars on films, shows, seasons, episodes, albums, songs, audiobooks and podcasts, set with **Rate** beside Watchlist on the title page, **Rate…** in any song's or album's menu, or right in the player: "How was it?" with small stars when a movie's or episode's credits start (or when it ends), beside up next without holding it, and a small "rate it?" card when anything else finishes (turn both off in Settings). Songs and albums share their stars with your music apps. Title pages show **On your server** beside the outside scores and a **Reviews** section: newest, most helpful or friends first, spoilers blurred until tapped, private or shared, with reactions, replies and a Helpful tap. **Your ratings** lists everything you rated, Movies and TV sort by **My rating** or **Server rating**, and Home has a quiet **Reviewed on your server** row. Your high ratings count toward your music mixes. Kids rate with stars only unless the admin allows words; admins can take any review down.
- **Skip intro, recap and credits** in the app and the web player, from the server's markers: a button, skipped on its own with a way back, or never.

## One-time share links

Give someone with no account one film, show, season, episode, album or song. Open the ⋯ menu on it (or **One-time link** on an album's page), pick **Share a one-time link** and send what it makes.

- **It opens once.** The page shows what was shared and a Play button. Whoever presses Play first has it, and nobody else can open it. Looking at the page, or a chat app making a preview of it, doesn't use it up.
- **24 hours to open it, then 24 hours to watch.** As often as they like, for as long as that browser tab stays open. A refresh is fine; closing the tab ends it.
- **It's the same web player with only that in it**, in order: an album's songs, a season's episodes, or a whole show season by season. There is no sidebar, search, library or manager behind it, and the server refuses everything else for that link.
- **It follows the person who made it.** Libraries hidden from them, their age limit and their right to share all count, at the moment it plays. The quality limit for watching away from home counts too. Nothing they play is recorded.
- **An admin decides who can make them**: turn on **Share links** in a person's permissions. Admins always can.
- **Player Settings > Shared links** lists yours, says when one was opened and what's playing, and **End** stops it (admins see everyone's).
- For someone outside your home the server needs an address that works from outside ([remote access](#remote-streaming)). The share window says so when it doesn't have one, and warns you when the server doesn't ask anyone to sign in.

### Let them download it

Making a link to a song, an album or a **Play from here** playlist, tick **Let them download the files**. The page then has a Download button on every song and one for all of it as a ZIP: the files as they are, nothing converted. It's off unless you tick it, it needs **Downloads from share links** in your permissions, and **Player Settings > Shared links** switches it off again. What somebody saved stays with them.

Someone with a SoulSync of their own can copy it straight into their library: **Music > Playlists > Shared > Add by link**, paste, **Copy its files here**. The songs land in their Import folder, whole albums at a time, without the ones they have.

Friends' copies and these downloads share one speed limit and the same few places, so a big ZIP doesn't take your whole connection.

### A playlist, for as long as you like

**Share a link** on one of your playlists makes a link that keeps working until you end it. It's in the player, and on the playlist's own window in the manager (**Playlists**). The picture you gave the playlist goes with it. Pick what it gives:

- **List only**: the songs, artists and albums, and nothing plays.
- **Play from here**: they play it from your server. Everyone who opens it gets 24 hours, and can open it again after that.

It shows the playlist as it is now, so a song you add today is there today. In **Player Settings > Shared links**, **New link** swaps the address for a new one: the old address, and whatever was playing from it, stops. Sharing the same playlist again also ends the link before it.

### Publish a playlist to the catalog

With MetaSync connected (a version that has the catalog), a playlist you share can go in a public catalog that every SoulSync server can search. Tick **Publish to the MetaSync catalog** in the share window, and give it tags of your own there (workout, christmas) for people to find it by; its main genres are added for you. Up to 10 playlists of one server can be in it. Everyone who finds it sees its songs, your profile's name, and your server's name and address, and a **Play from here** link lets them listen from your server, so publish a **List only** link if you don't want that. Untick it or end the link and it's taken out.

To find one, open **Social** in the manager's sidebar, or **Playlists** in the player, and pick **Catalog**. The newest are there right away. Search by playlist, person, artist or song, pick a genre or a tag, or put the ones that fit your library first. Open one to see its songs, with a tick on those you have, then:

- **Mirror it**: it becomes a playlist here and changes when they change it. It can download what you don't have, like any mirrored playlist.
- **Copy it**: its songs as they are now, as a playlist of your own.
- **Follow** is there instead of Mirror when it plays from their server.

### Social

**Social** is next to Chat in the manager's sidebar, on the music, video and games side. Your friends, the catalog, the playlists you follow on other servers, the links you gave out and your own profile are all there, the same as in the player.

### Friends on other servers

With MetaSync connected (a version that has profiles), **Friends**, in the player and on the manager's **Social** page, lets people on different SoulSync servers find each other. Make a profile with a name of your own, pick what it shows, and swap friend codes or search. You see what a friend is playing, how close your tastes are and which of their artists you don't have, you can follow the playlists they published, and one button makes a playlist from both of you. Your page wears one of six templates (from a city at night to cream paper) with an accent colour of your choice. Everybody in the house with a profile shows up there too, without MetaSync.

Nothing is shared until you make a profile and switch it on. What you're playing is its own switch, off at first, and a private session is never shown. If a profile has no Last.fm or ListenBrainz of its own, what it plays is counted with the rest of the house, so its top plays aren't sent. Delete the profile and it's taken off MetaSync too. Children's profiles don't have it, and an admin can take the right **Friends on other servers** from any profile.

**Messages.** You can write to a friend, from their card, their page or **Messages** next to your friends. What you write is sealed on your server and opened on theirs, so nobody in between can read it: MetaSync carries a closed box and forgets it once it arrived. It says whether a message was sent, delivered or read (a switch, if you'd rather not say when you've read something), and one that nobody picked up in 30 days says so. Your history stays on your own server and in its backups until you clear it. It arrives within seconds while your friend has SoulSync open, and within a minute or so when they don't. Text only, up to 4,000 characters, between two friends. Both servers need a MetaSync that has messages. A profile you had before starts with them off: **Friends > Messages** turns them on. The phone and TV app has the same under Social, from 1.0.31.

### Follow a playlist from another server

Got a playlist link from someone who runs their own SoulSync? In the player, **Playlists > Add by link** and paste it. SoulSync shows what it is before you follow it.

- **List only** becomes a playlist here. It's matched to your library, refreshes every day with your other mirrored playlists, and can download what you don't have, like any of them.
- **Play from here** keeps nothing on your server. The songs play from theirs, in your own player and queue, for as long as the link works. Your profile needs the right to play songs that aren't in your library, and a profile that hides explicit music can't follow one. The web player only for now.
- **Only for this server** makes yours the only SoulSync that can follow the link. Whoever shared it sees that in **Shared links**, and can open it to everyone again. The link's own page keeps working for anyone who has it.
- If the link ends or their server is off, the card says so. A playlist you copied stays with all its songs, and **Stop following** leaves it as one of your own.
- An admin can also follow a server at home or on the same Tailscale network. Everyone else needs a public address.

## Downloads & offline

- **A Download button on everything**: movie, episode, season, show, album, playlist, audiobook and podcast, saying where it already is (**Waiting**, **60%**, **On Pixel 8**, **Downloaded**).
- **Pick a quality with real sizes**: the original, or a smaller copy the server makes first (1080p / 720p / 480p, or 320 / 256 / 128 kbps), never above the source. Subtitles and chapters come along.
- **An album is one ZIP** on this computer: the songs and the cover in the album's folder, sent as it's made, so there's no wait. A switch goes back to separate files.
- **To this computer or to a phone**: a phone picks the download up the next time the app is online, and keeps going with the app closed, with Wi-Fi only and a storage limit.
- **Smart downloads**: keep the next 1, 3 or 5 episodes ready and delete what's watched, keep a playlist in step, keep a podcast's newest episodes.
- **Offline play** on phones and tablets sends plays, positions and watched marks back when it reconnects. The **Downloads** page manages every device's downloads from any screen, and the TV app sends things to a phone.
- **Admins decide** who may download (Users & Downloads), whether members get smaller copies, how many copies are made at once and how much disk they may use.

## Notifications

- A bell in the player, browser notifications if you allow them, and system notifications in the app, fetched from your own server (nothing goes through Google).
- Outgoing notes to your own services: the video side's **Connections** (Discord, a webhook, Telegram, ntfy, Gotify, Pushbullet) and any automation's Then steps, sent through the same outbox with retries (see [Automations](#automations)).
- New episodes of shows you watch (one a day per show), well-reviewed films (never more than 3 a week), watchlist titles that arrived, finished requests, season premieres, watch party invites, things people sent you and replies to what you said or sent, and admin messages, plus new albums and home video memories if you like.
- Every kind is a switch per profile, with quiet hours and a daily digest. Hidden libraries and rating limits apply.

## Home videos

Clips from your phone or camera (a Plex "Other videos" or Jellyfin "Home videos" library, or a folder on disk) as a library of their own: On this day, folders as albums, a month-by-month timeline. Never looked up or renamed: named and dated from the clip itself, with your own names, dates, pictures and notes kept through every rescan. Set up from Player setup, and on phones and TVs too.

## Server Activity

What's playing on SoulSync's own player, Plex, Jellyfin and live game streams in one drawer (admins only, options under Settings, Connections):

- The file against what's sent, why a stream is converted in plain words, the transcoder, where a remote viewer is, and chapter and whole-book progress for audiobooks.
- **Stop a stream with a message** on Plex, Jellyfin, SoulSync's player or the app. On SoulSync's own player and app, a message can also go without stopping anything.
- **Game streams** show who plays which game on which system and device, with the game host's own numbers (emulating against the game's frame rate, sending, encoder, GPU). Stopping one runs the game's own Exit, so it saves before it ends.
- SoulSync keeps its own play log (forever by default, with a retention setting and a clear button), so **History** and **Stats** show how long, how well and from where, with Plex's own history filling in the time before.

<p align="right"><a href="#top">↑ back to top</a></p>

---

# Remote streaming

Watch and listen away from home for free. There is no paid tier, no account to buy, and your media never passes through anyone's cloud.

To report abuse involving a `connect.ssync.net` address, email admin@ssync.net (see [ssync.net/privacy](https://ssync.net/privacy)).

<p align="center">
  <img src="https://raw.githubusercontent.com/Nezreka/soulsync-mobile-app/main/docs/soulsync-connect-architecture.jpg" alt="How SoulSync Connect pairs the app and then streams directly" width="820">
</p>

## How pairing works

1. **Your server checks in.** SoulSync keeps one outgoing connection to the pairing service at `connect.ssync.net`, and gets itself a free Let's Encrypt certificate for its own name there. No port is opened for this.
2. **Add a device.** In **Settings > Devices > Add a device**, SoulSync shows a one-time code (`XXXX-XXXX-XXXX-XXXX`, 10 minutes, used once) and a QR. A phone's camera opens the app with the code filled in. On a TV, or anywhere typing a long code is a chore, choose **Sign in with a code** in the app instead: it shows a short code (`ABC-123`) and you type that into **Settings > Devices > Paired devices**, or into **Settings > Link a device** in the player or in the app on a phone that's already paired. Admins can let everyone link their own devices there; the device then joins as whoever approved it.
3. **The app finds your server.** The pairing service only ever sees a hash of the code. Your server answers with its addresses and certificate fingerprint sealed for that one app (HPKE, RFC 9180) and signed with the server's own key, so the service can't read or change them.
4. **Check the fingerprint.** The app shows the server's 12-character fingerprint, the same one shown under **This server** in Settings > Devices > Reach from outside. Pick a profile (with its PIN or password), and the app pins the server's certificate.
5. **Then it's direct.** Browsing, artwork and every stream go straight between the app and your server over HTTPS, home addresses first, your public address when you're out. If the pairing service is down, playback carries on.

## What you need away from home

At home, nothing: the app uses your home network address. Outside, your router has to let the app reach SoulSync's streaming port (TCP `8443`). Pick one:

- **Automatic remote access (UPnP / NAT-PMP)** in Settings > Devices > Reach from outside. Off by default. When your router answers, SoulSync opens the port, renews it and says which one is active (it steps to another port if the router's own admin page sits on 8443).
- **Forward TCP 8443** on your router to the SoulSync machine yourself.

In Docker, publish the port as well (`- "8443:8443"` under `ports:`); the default compose file only publishes 8008. Publishing it on another host port (`- "28443:8443"`)? Tell SoulSync with `SOULSYNC_CONNECT_PUBLISHED_PORT=28443` under `environment:`, so the app is told to dial 28443, not 8443.

**Check reachability** in Settings > Devices > Reach from outside fetches a one-time link through your remote address, and shows the same link as a QR to open on your phone with Wi-Fi off, so you see it reach the server from outside. If your internet provider gives you no public address of your own (CGNAT), no port forward will work; Tailscale or a Cloudflare Tunnel (below) still does, for the app too.

<a id="remote-access-blocked"></a>

## When your internet provider blocks incoming connections

**Settings > Devices > Reach from outside** says whether the outside can get to your server, and if not, why, in plain words: your provider shares one public address between many homes (CGNAT), a second router sits in front of yours, or no port is open yet. SoulSync works this out on its own: it asks your router for its internet address (read only, nothing is opened) and compares it with the address the pairing service sees. Then it offers two free ways around it, each a short guide with live checks:

- **Tailscale** (best for most people, video included): a private network between your own devices. SoulSync spots Tailscale on the server by itself (its `100.x` address, and the MagicDNS name when the `tailscale` command is there), checks your phone or TV shows up on the same account, and gives you a test link to open on your phone with Wi-Fi off. The SoulSync app then tries the server's Tailscale address whenever home doesn't answer, under the same pinned certificate as at home, so nothing else changes. In Docker, install Tailscale on the host (simplest), or run it as a sidecar with SoulSync on `network_mode: service:tailscale`.
- **Cloudflare Tunnel**: a public https address through your own free Cloudflare account and a domain you own. `cloudflared` runs next to SoulSync, and a public hostname points at SoulSync's web port (`localhost:8008`, or `soulsync:8008` in Docker). Paste the address into the card: SoulSync fetches it and only saves it once the answer is signed with this server's own key, so a typo or someone else's server can't slip in. Cloudflare's terms don't allow streaming video through a free tunnel, so use it for music, audiobooks and browsing, and Tailscale for movies and shows. The app uses the tunnel last, after home, the direct address and Tailscale.

Through a tunnel, SoulSync treats every request as coming from the internet: with **Require login** off, a browser gets a short notice instead of the profile picker (paired apps and music apps work as normal), and home pairing doesn't answer there. Nothing here talks to Tailscale's or Cloudflare's servers, and nothing costs money.

## Friend servers

Link your SoulSync with a friend's in **Settings > Devices > Friend servers**: one of you makes a code, the other types it, and the two servers talk straight to each other. Linking shares nothing until you tick it.

- **Visit each other's libraries** from the server switcher on the web, in the app, on Android TV and on Roku: the movie, TV and music libraries you each picked, under the age, speed and stream limits you set. Your place in a movie and your play counts stay on your own server, and a friend never sees your playlists, likes, wishlists or history.
- **Their music in your lists.** Switch it on per friend and the artists, albums and songs you don't have stand among your own in Music, search and shuffle, marked with their name, in music apps too. They play straight from the friend, nothing is copied, your own copy always comes first, and what a friend shows you is never passed on to anyone else.
- **Keep a copy** (off until the friend turns it on): **Copy to our server** on a friend's title asks their admin, or starts on its own if they allow that. Movies come in about as fast as they play and songs at four times that, inside daily limits and one upload cap the friend sets, then your server names, tags and files them like any download.
- **Let the wishlist look there too.** Tick a friend and the wishlist searches what they have after all your own sources, or wherever you put them in the order.

## Workers

A spare computer at home can take heavy work off your server: song analysis (bpm, key, waveform, how a song sounds), measuring loudness, finding intros, recaps and credits, making preview thumbnails, and fingerprinting songs for Hear (several at once). Run [**Processync**](https://github.com/Nezreka/processync) on it and point it at SoulSync: it shows a short code, you approve it in **Settings > Devices > Workers**, compare the fingerprint, and switch it on.

- A worker borrows one song, film or episode at a time and hands back what it worked out. It keeps nothing of your library, and its key opens nothing else on the server.
- Each kind of work has its own switch there. What you turned off for the server itself, or for a library, workers leave alone too.
- Workers keep going while somebody watches or listens, and outside the hours you gave the server's own background work: that's what they're for. Only the bytes of a whole film go out slower then.
- The server goes on working too, and the two never take the same file. When a worker goes away in the middle of one, it's back in the pile after a few minutes. A file one worker can't do is left to the others and the server.

## Remote access certificates

Home pairing works right away, and so does the app away from home. Until your server has its public certificate it serves a local one it made itself. The app is fine with that: it never trusts a certificate because a CA signed it, it pins exactly the one your server's signed answer names, and keeps trusting that key when the public certificate shows up.

A browser away from home needs two things: **Require sign-in** turned on in Settings > Security (without it SoulSync turns browsers away on that port), and the public certificate from Let's Encrypt (until then the browser shows a certificate warning). Settings > Devices says which one is missing. Casting to a Chromecast uses your home address until the public certificate is there.

Every SoulSync server gets its name under the shared ssync.net, so they share one Let's Encrypt allowance for new certificates. That allowance is several thousand a week now, so a new server gets its certificate in a few minutes. If a limit is ever hit, SoulSync waits it out by itself and Settings > Devices says how long. Renewals don't count against it, so once a server has its certificate it keeps it.

Later each server will count on its own, once ssync.net is on the Public Suffix List: [publicsuffix/list#3703](https://github.com/publicsuffix/list/pull/3703).

## Browsers and music apps

The web player and the manager are ordinary web pages, so outside your home they need an address you give them:

- Your own domain with a reverse proxy (Caddy, nginx, Traefik) and a certificate, a forwarded port behind https, a **Cloudflare Tunnel**, or **Tailscale** (see [above](#remote-access-blocked); Tailscale addresses are listed by themselves).
- Put it in **Settings > Devices > Reach from outside** as the **Remote address**, and any others (a Tailscale name, say) as **Extra addresses**. A plain `http://` remote address gets a loud warning.

<a id="music-apps-subsonic"></a>

**Music apps** (Subsonic / OpenSubsonic API at `/rest`): **Settings > Devices > Music apps** gives one profile its own app password and API key (shown once, with a QR). Browsing, search, album lists, streaming with on-the-fly MP3, Opus or AAC conversion (and FLAC from ALAC, WAV or AIFF files), top songs ranked by your own plays, offline downloads, lyrics, cover art, stars (they are Liked Songs), ratings, playlists (yours editable, mirrored ones and Daily Mixes read-only, Daily Mixes can be switched off), the play queue, and plays recorded like the web player's. Each app sees only its own profile, hidden explicit music stays hidden, and files SoulSync can't read can be played through your media server if you turn that on.

## What a paired device can do

- It acts as the profile it picked, **only to play**: browse, stream, lyrics, artwork, plays, favorites, playlists, the queue, and games (play, watch, save states, co-op). Never settings, downloads admin, people or API keys, even on an admin's profile.
- **Use music apps** is a permission, off on the Kids template, and turning it off stops a device that already picked that profile.
- **Unpair** any device at once. Signing out everywhere, a new password or turning a profile off unpairs its devices too.
- Codes and device tokens are never stored as themselves, only their hashes.

<p align="right"><a href="#top">↑ back to top</a></p>

---

# Music

## Dashboard

<p align="center"><img src="./assets/dashboard.png" alt="The music dashboard" width="900"></p>

The home screen is split in two: your music on the left, the machine on the right.

- **Hero** with a greeting, your library size, one-click **Quick Scan** and a menu for deep scans, match verification, repair and database backups.
- **Worker orbs**: every enrichment worker lives on its own animated stage. They drift while resting, pulse when busy, turn red on errors, and fly home into a grid of controls when you hover.
- **Library Radio** and **Your Mixes**, **Recently Added / Fresh Releases / SoulSync Charts** (when [MetaSync](#metasync--soulsync-charts) is connected), and **Recently Played** (tap a song to play it again; repeats fold into one card).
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
- **SoundCloud playlists**: paste the link of a playlist (a "set") on the Playlists page (**+ Add playlist**) or in the player, private share links too. It's read again whenever your playlists refresh. A song no catalog knows, like a remix or an edit, is fetched as exactly that upload when SoundCloud is one of your download sources. No account needed; your likes can't be read.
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
| **Usenet** | Prowlarr search; SABnzbd or NZBGet, sent the NZB file itself (no Prowlarr link or api key in their queue); a download that stalls is taken out of the client and the next release is tried; remote path mappings |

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
- **Genres**: strict genre filtering keeps only the genres on your list. One that isn't becomes its nearest parent that is (Pop Punk → Punk Rock, Deep House → House, from beets' genre tree plus your own `child -> parent` lines) instead of being dropped, and one **Max genres** limit applies to downloads, Write Tags, Genre Enrichment and Genre Tag Cleanup alike. An album gets **one genre** when it comes in, and the library and its files hold the same one; **One Genre per Album** on the Tools page does it for the music you already had, with undo.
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
- **SoulSync Charts**: what the SoulSync network is wishlisting, keeping and playing this week, as playlists that open ready to sync (needs [MetaSync](#metasync--soulsync-charts), and the shelf hides itself without it).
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
| **Tags & metadata** | AcoustID scanning, metadata gaps, MBID mismatches, album tag consistency, track numbers, release years, unknown-artist and comma-artist fixes, genre cleanup and enrichment, one genre per album for the library and its files, BPM backfill |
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
- Both play in [the player](#music-audiobooks--podcasts), on the web and in the app.

<p align="right"><a href="#top">↑ back to top</a></p>

---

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
- **Clients**: qBittorrent, Transmission, Deluge, SABnzbd, NZBGet and slskd, with seeding goals, **season packs** (also packs numbered by a DVD or another country's order, read onto TMDB's) and stall detection. A show can also be kept in another **season order**, like its DVDs': files, library and media server change together, and back. A torrent holding a program or shortcut (malware dressed as a release) is refused before it downloads, and an optional speed floor / time limit gives up on downloads that keep crawling. **Download cleanup** recycles what's left in client download folders that no torrent claims (previewed first, off by default) and keeps an ignore list of names, trackers, categories and hashes the cleaners never touch.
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
- **[Server Activity](#server-activity)**: what's playing on SoulSync's player, Plex, Jellyfin and game streams in one drawer, with its own history and stats.
- **Watch Together** in chat: vote on a title and watch together, or start a [watch party](#watch-parties--watching-now) in the player.

## YouTube

- Follow channels and playlists as TV shows, with no API key.
- Per-channel resolution, codec, length and title filters, and retention.
- **Downloads that check out**: each video is built in the server's temp folder and checked (the file adds up and the length agrees) before it's filed. A broken one is downloaded again once, never filed, and the **YouTube broken files** repair job finds older ones and replaces them only with a copy that checks out.
- Everything lands as a Plex "TV by date" show, and each channel is a library in SoulSync with its files, what needs attention, delete with undo and clean now.

<p align="right"><a href="#top">↑ back to top</a></p>

---

# Platform

## Automations

A visual **WHEN → DO → THEN** builder shared by music and video.

| Step | What you can use |
|---|---|
| **When** | Schedules (interval, daily, weekly and monthly times, app start). Events (downloads, quarantines, new releases, watchlist changes, playlist syncs, imports, maintenance findings). External (webhooks and signals from other automations). |
| **Do** | Process wishlist, scan watchlist, run a full **playlist pipeline**, update the database, import listening history, run maintenance, clean up, back up, search & download, or run your own scripts. |
| **Then** | Discord, Telegram, Pushbullet, ntfy, Gotify, a webhook, a script, or a signal that chains into another automation, with per-step conditions and `{variables}` (download and import events carry the file's `{path}`, `{album_path}`, `{profile}` and its MusicBrainz and library ids). |

- **One page to see it working**: the next 24 hours as a timeline, what needs attention (counted over the last day, not just the last run), the playlists that sync themselves, and an Activity view of what every automation did.
- **Notes that land**: every outgoing note (automation steps and the video side's Connections) is written to an outbox first. One that fails because the other end is down or busy tries again (1, 2, 4, 8 and 16 minutes later); one that still fails, or can't work (a 404, a bad token), waits on Activity with the reason and a **Replay** button for admins. A run says when a note is queued to retry instead of calling it sent.
- **Secrets kept secret**: webhook URLs, tokens, passwords and custom header values are encrypted at rest with the same key as every other saved credential, shown masked in the app and the API, and kept as they were when you save without retyping them. Existing configs are encrypted on start.
- **Automation Hub**: install ready-made pipelines in one click, such as *Playlist Pipeline (All-in-One)*, *New Music Pipeline*, *Nightly Operations*, *Quality Assurance Pipeline* and *Full Hands-Free Pipeline*.

## Profiles & access

- **Profiles** with avatars, PINs and a home page.
- **People and access** (Settings > People): one place for who can do what.
  - **Global policy**: the most any member can have. Admins are never limited.
  - **Templates**: Adult, Teen, Kids, Guest and your own. Change a template and everyone following it changes too.
  - **Personal changes**: only what differs from someone's template is kept, with reset per row, per category or all at once.
  - **The editor** shows where every value comes from (their template, a change of their own, or the policy holding it down) and sums it up as "What Maya can do".
  - **Per media type**: Download right away, Ask first or Can't request for music, movies, TV, audiobooks and podcasts separately, with movies and TV as separate switches (a TV-only profile works everywhere).
  - **Request quality**: which quality profiles each person can ask for, per movies and TV, which ones always need your OK (4K always asks), and what they start on. One allowed means no menu.
  - **Moderators**: a member who approves and declines other people's requests and manages issues, never settings, people or tools.
  - **A request limit per kind**: music, movies and TV each have their own (YouTube counts with TV), and the People list shows asks used per person, per kind.
  - **Members see only what they can use**, with a "What you can do" card on their own account page. That covers help too: Help & Docs and the help search show a member only the guides for what they can use, the notification panel holds their own notes, downloads and automations (the server's health, numbers and jobs are the admin's, and so are the enrichment workers and Manage Workers on both dashboards), and library actions that download right away (Automatic Search, Enhance Quality) are there only for a profile that may download.
  - **Import from Plex**: a profile for everyone your Plex server is shared with, picked one by one or all at once, with their Plex name and picture, on the template you choose. Each is linked to their Plex account, so Sign in with Plex lands on it and Seerr apps can ask for them before they ever sign in; anyone already here is never imported twice.
  - Add person, invites, Plex imports and Plex / OIDC sign-ups start from a template. Every route on the server checks the same rules, and so do automations, scans, Seerr apps and other background adds.
- **Per-profile everything**: watchlists, wishlists, playlists, queues, listening history, the player's rows, sidebar and notifications, and which libraries each profile sees. A shared device switches profiles behind the profile's PIN.
- **My Account** for non-admins: their own Spotify, Tidal, ListenBrainz and Last.fm, and their own media-server identity (Plex Home user, Jellyfin / Navidrome login).
- **Make SoulSync yours**: every profile picks what shows up, from **Customize** at the bottom of the sidebar (or Settings → Appearance). Start from **Simple** or **Everything**, then switch single parts on or off. Each template has its own Sidebar & look, and admins can set it for one person and lock it. An admin can turn a whole side (Music, Movies & TV, Games, Audiobooks, Podcasts) off for everyone with one switch, or everything but the music with **Music only**: nothing of it runs or loads, and **Free up space** removes what it built (after a backup), never your media.
- **A personal library on the shared pool**: a profile set to personal sees only its own music (what it asked for, liked, keeps in playlists or played lately) in the player, music apps and mixes, while the files stay one pool on disk.
- **Own library per profile** (Plex / Jellyfin / Navidrome 0.58+): a profile can have its own folder and server library. On Navidrome the profile picks its library under its own Navidrome login; its scans read only that library and its playlists are written as that user.
- **Content caps**: G / PG / PG-13 / R per profile for movies, with TV following it or set on its own, and hide explicit music.
- **Devices and music apps** (Settings > Devices): pair the SoulSync Player app or a Subsonic music app to one profile, play only. Search and filter a long list, and unpair the ones nobody uses any more together. See [Remote streaming](#remote-streaming).

### Security

- An admin PIN with brute-force limits, or full **username/password login** with recovery questions.
- Each server has its own identity (`server_key` next to the database) and a **server fingerprint** under Settings > System > Security that paired apps show too. Database backups carry it, encrypted: keep backups private, and never run a restored copy next to the original.
- Sign in with Plex (a Plex Home shows everyone in it, with their PIN when they have one, and each lands on their own profile) or with your own OIDC provider, or **OIDC only**, which turns every other sign-in off. If the provider is ever down, `SOULSYNC_OIDC_ONLY_OVERRIDE=off` and a restart let the admin back in with their password. Setup and troubleshooting: [docs/guides/OIDC.md](docs/guides/OIDC.md).
- OIDC works with a **public client** (no secret, PKCE S256), signs you out at the provider too (its `end_session_endpoint`), and can make people in an admin group admins when they sign in, only if you turn that on (leaving the group doesn't take it away).
- Or trust a forward-auth header from Authelia, Authentik or oauth2-proxy, from your proxy's address only. Link a proxy username to a profile once (you, or the person with their password or PIN) and the proxy signs them straight in. New proxy users can get their own profile on the sign-up template or a template per group, admin only through an admin groups setting you fill in, and a sign-out address so signing out doesn't sign you straight back in.
- **Confirm it's you**: API keys, invites, backup downloads and restores, deleting a profile, making someone an admin and security changes ask for your password, PIN or a fresh OIDC sign-in again (one confirm lasts 15 minutes by default).
- **Your own API keys**: every profile can have keys that act as it and never as more (read, playback, requests, or admin for admins), shown once and revocable in My Account. Members get them when you turn that on, and with one another app can show and change their own wishlist and watchlist and search for what to add. Admin keys from Settings keep working as before.
- Reverse-proxy and sub-path aware.

<details>
<summary><b>How Customize works</b></summary>

<br>

- **Simple** is music, Discover, playlists and import. **Everything** is everything.
- Parts you can switch: Discover, playlist sync, Explorer, Import, stats, music videos, Sample Studio, podcasts, audiobooks, the video side (or just its Discover and Calendar), chat, automations and tools.
- Hidden parts leave the sidebar, the dashboard and the tabs that lead to them, but keep working, unless an admin pauses podcast or audiobook jobs once every profile has hidden them.
- A link to a hidden part still opens, with a note that brings it back in one click.
- First-run setup starts you off with what you said SoulSync is for, and profiles from before ask once, right above the Customize button.
- Search, library, watchlist, wishlist, downloads and settings never hide.
- What someone can open at all is their permissions (Settings > People). Customize only decides what shows of that.
- Each template's **Sidebar & look** is what its followers see. Admins can set it for one person in their editor. With **Let them change it** off, they see exactly what you set and Customize goes away for them.

</details>

## Games

Retro games, played in the browser and the apps from your own server.

- **A verified library**: every dump is checked against No-Intro and Redump DATs before it's filed, so a game is the real thing and lands under its own region and revision. Import a folder, or index a Batocera, RomM or EmulationStation collection **where it sits**, read only (zips and 7z too), step by step: review the consoles found, fetch the catalogs they need, then follow the indexing from any visit to Import, pause and resume it (even across a restart) and keep a per-console report of what was found.
- **Bring in what you already scraped**: a Batocera, EmulationStation or ES-DE collection's gamelists, or a RomM server (read only, over its API), previewed against your verified games first: titles, descriptions, release info, companies, genres, players, artwork, videos and manuals. Media is used where it sits or copied, online sources are asked only for what's still missing, and fields you lock or edit by hand are never overwritten.
- **Get what you're missing**: search Prowlarr and Soulseek from any game's page, ranked by your region order and disc format, with a wishlist that keeps looking and a watchlist for a series, a developer or a publisher. A download that verifies as another game, or another edition of the one you wished for, is refused and its file removed. Each wish gets 8 downloads and never grabs a file, checksum or failing peer twice; a run of downloads too fast pauses them all with a notification, and the Downloads page shows every wish's attempts and blocklist. PC releases are never taken for a console.
- **Experimental PS3, Xbox and Xbox 360**: install RPCS3, xemu or Xenia Edge in Games settings. Supply PS3UPDAT.PUP for PS3, or mcpx_1.0.bin and Complex_4627v1.03.bin for Xbox. Keep an xbox_hdd.qcow2 seed available for xemu builds that require one. Xbox 360 needs no BIOS. Use a fast x86-64 CPU and a GPU with a Vulkan driver. Save in game before exiting. They show up everywhere the other consoles do: Browse by console, Search, Wishlist, Watchlist, Import and collection indexing. See [setup and limitations](docs/games-vulkan.md).
- **PS3 and Xbox 360 updates and DLC**: drop the PKG (with its .rap license) or STFS package next to the game or in an updates folder and SoulSync attaches it to the game by title ID. The game page lists them under Updates & DLC, with install, remove and a scoped search. They install once into shared storage and every profile gets them at launch, with its own saves.
- **Play from the server**: the game runs on SoulSync and streams to the browser, the app and the TV app over WebRTC, with your controller, keyboard or, on a phone, on-screen controls laid out like that console's pad. Save states, Instant Resume where you left off (never over a newer in-game save, and also after an update or restart of SoulSync), multi-disc games with a Next disc button, a second controller is player 2, a friend can join for co-op from another screen (on the same profile too, so four kids on one profile are four players), and **handoff** moves the game to another screen where you left it. A game that takes a keyboard (some Dreamcast ones) offers one: **Keyboard** in the app's in-game menu, on a TV too, or **Type in the game** in the browser.
- **Game mode**: while a game streams, heavy background work waits (network work keeps going) so the emulator keeps its CPU and GPU.
- **Every game keeps its own save**, on the server and per profile, with backups to go back to. A PlayStation, PS2 or Dreamcast game has a memory card of its own and a Sega CD game a memory of its own, so games don't fill up each other's card or touch each other's saves. An admin can have a console's games share one again in the emulator's settings.
- **Remote play**: pair your PS5, PS4 or a PC running Sunshine or Apollo and play it from the Games page, a TV or a phone. A PC streams in up to 4K with HDR and 5.1 or 7.1 sound, a PS5 in 1080p with HDR, as far as the screen and speakers in front of you take it. A PlayStation controller can be one on the PC too, with its own buttons in the games that know it. Pair a console once per PSN account and choose who plays as whom.
- **Watch live games**: anyone on the server can watch a game someone's playing from **Watching now**, on the web, the app, the TV app and Roku, unless their age rating rules the game out. Playing needs Games access; watching doesn't.
- **Requests and issues** work the way they do for music and video, and the admin decides who may play, request and download, per profile.
- **Cores, BIOS and the game host** are managed from the games settings: install a core, upload or organise BIOS files, update the host built for your server.

## Chat & arcade

Soulseek rooms and private messages through slskd, in a Discord-style layout.

- Channels and threads, replies, reactions, mentions, pins, GIFs, link previews and file sharing.
- `/np`, `/want`, `/poll` and friends.
- **Room activities**: a shared YouTube **jukebox** with voting, **Watch Together**, polls and trivia.
- **Arcade**: chess, Connect 4, Battleship, Othello and Gomoku, plus a slot machine. Everyone's client computes the same game state from the room messages, so no game server is needed, with room-vs-player voting and commit-reveal boards so nobody can cheat.
- Browse a peer's shares and download from them.

## API & webhooks

| | |
|---|---|
| **REST API** | `/api/v1` covers library, search, wishlist, watchlist, downloads, playlists, discover, settings, profiles and video. Keys are hashed at rest and rate limited. |
| **Inbound request webhook** | `POST /api/v1/request` with a query and SoulSync searches, matches and downloads it. Good for Discord bots and shortcuts. |
| **MCP server** | `/mcp`, so Claude and other AI apps can search, check your library, download, look after the library (maintenance jobs, findings, metadata history) and change settings through SoulSync with an API key. A read-only key can look but not change anything. |
| **Lidarr compatible API** | `/lidarr`, so request apps that only speak Lidarr (Singarr, MusicSeerr 1.x) can send their album requests to SoulSync instead. |
| **Seerr compatible API** | `/seerr`, so apps built for Seerr (Jellyseerr, Overseerr), like Litefin's Jellyfin plugin, can browse and request movies and shows through SoulSync's video side. Or keep Seerr in front with SoulSync in place of Radarr and Sonarr: Seerr's webhook sends each request to SoulSync, which files it for the matching profile and tells Seerr when it's approved, declined and available. |
| **ReadMeABook** | Keep requesting audiobooks in [ReadMeABook](https://github.com/kikootwo/ReadMeABook) and let SoulSync fill them: it reads ReadMeABook's requests with an admin API token and files each one for the asker's profile (the wishlist, or a request for you when the profile asks first). Map ReadMeABook users to profiles in Settings; someone unmatched is held until you do. ReadMeABook marks the request available itself once its library scan finds the book. |
| **Plugins** | Small Python programs that add rows, pages, menu entries, search results, playlists out of links, songs for a radio or a download source. They can also hear what plays and control your own players. Five come with SoulSync: artist news from music magazines, the soundtrack on a movie's page, lights that follow the movie (Home Assistant or any webhook), a movie picker, and album birthdays. An admin adds those with one click, or any other from GitHub or a zip, in **Settings > Plugins** and says what it may do. Each runs in its own process and is switched off when it keeps breaking. How to write one: [Support/PLUGINS.md](Support/PLUGINS.md). |

The MCP server, the Lidarr and Seerr compatible APIs and ReadMeABook are off until you turn them on in **Settings → System → API**. Full reference: [Support/API.md](Support/API.md), including [MCP for AI clients](Support/API.md#mcp-for-ai-clients).

## Help

- The **?** (or `?`, `F1`) opens a help panel beside the page you are on: live answers for that page, the articles worth reading, and three short tours.
- **Ctrl K** anywhere searches help articles, settings, pages and actions in one list.
- **Health** (admins) checks services, folders, disk, path mapping, workers, the video side and updates, with a fix beside each problem.
- **Report a problem** builds a redacted diagnostics bundle you can read line by line, then opens a prefilled GitHub issue, copies a Discord message or saves a file. **Logs** downloads any log, or all of them as a zip, secrets removed.
- **Problems** (admins) groups the log's warnings and errors: the same error is one problem with how often and when, the latest line and its stack, and a link to the Health check or the article that explains it. **Show lines** shows every line of it, and a line's request or job id shows everything that one web request, download, automation run, repair job or enrichment item wrote. **Mark reviewed** puts it away until it happens again. Errors in the browser (a page crashing, a failed promise) land in the same log and the same list, with the profile's name only.
- **Copy prompt** in Problems gives an AI helper the version, the open problems and read-only links into the help pages. The links carry their own token, never your API key: it opens nothing but the help pages' reads, lasts an hour, and the next prompt or **Stop the links now** ends it.
- Next to `app.log` SoulSync writes `app.jsonl`, the same log as one JSON line each with a request id, a job id and a fingerprint (10 MB x 2 backups, secrets removed). Every response carries its request id in `X-Request-ID`.

## Mobile, PWA & theming

- Fully responsive, and installable as a **PWA** (cover art cached for speed, never stale pages).
- For phones, tablets and TVs, the **[SoulSync Player app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest)** (Android and Android TV) plays everything, with downloads for offline. See [The player](#the-player).
- **Languages**: pick one in Settings > Appearance. English and Russian ship built in, and a language pack (plain JSON) can be uploaded there for the whole server or one profile, or dropped into `config/i18n/`.
- Accent colours (presets or any custom colour), a sidebar visualizer, background particles, worker orbs, and **Reduce visual effects** / **Max performance** switches for low-power devices (kept per device).

## Companion browser extension

**[SoulSync Companion](https://github.com/Nezreka/soulsync-extension)** puts your server's knowledge on the pages where you discover music. While browsing Spotify, Deezer, YouTube, Bandcamp, SoundCloud or Tidal, small pills next to artists, albums, tracks and playlists show your real library state: **✓ In library**, **＋ Wishlist**, **👁 Watching**. One click wishlists a track, watches an artist, or saves a whole playlist straight to your server. Chrome and Firefox, one Manifest V3 codebase.

<p align="center">
  <img src="https://raw.githubusercontent.com/Nezreka/soulsync-extension/main/docs/images/popup-now-playing.png" alt="SoulSync Companion popup" width="420">
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Nezreka/soulsync-extension/main/docs/images/badges-spotify-artists.png" alt="SoulSync Companion badges on Spotify" width="720">
</p>

## MetaSync & SoulSync Charts

**[MetaSync](https://github.com/Nezreka/MetaSync)** is an optional companion program that runs next to SoulSync. Its first network is **SIN, the SoulSync Intelligence Network**: SoulSync installs that share small, anonymous taste signals once a week and get shared charts back.

> [!NOTE]
> SoulSync works exactly the same without it. Nothing is shared until you install MetaSync, join a pool **and** turn off Dry run.

### How it flows

1. **Weekly read, on your machine.** Early each Monday your MetaSync node reads last week's activity from SoulSync's local API: what you watchlisted, wishlisted, added and downloaded, plus what you listened to if you turned that on.
2. **One report a week, the only thing that leaves.** The node turns the week into yes/no signals keyed only by MusicBrainz IDs, such as "this install wishlisted album X". No titles, file paths, play counts or library listings.
3. **Counted on arrival.** The pool adds +1 to each album's count for the week and keeps nothing else from the report.
4. **Only crowds count.** An album appears in a chart only once **15 or more different installs** reported it that week. Below that it's never shown to anyone, and those counts are deleted after 3 weeks.
5. **Charts are built once, for everyone.** Each charted album contributes its 2 most popular songs by ListenBrainz's public statistics.
6. **SoulSync shows them.** The *Refresh MetaSync Charts* system automation asks your node for the charts once a day, matches every song in the background, and shows a chart only when every song in it is matched.

### Hear: what's this song?

Hold your phone up to a song and your own library says what it is, in a few seconds. No account and no other company: SoulSync gives every song a small fingerprint, MetaSync keeps them, and the app asks your server. It needs a MetaSync and an app version that have Hear.

- **Settings > Connections > MetaSync > Hear** has the switches and how far along it is. It works through the library in the background, new songs first, and makes room for whoever is playing something.
- It takes about 140 KB a song on MetaSync's computer, so 10,000 songs are 1.4 GB. Up to 50,000 songs it starts by itself. A bigger library waits until you switch it on.
- **Ask other servers too** (off) also asks the other SoulSyncs about a song you don't have. They get the fingerprint of a few seconds, never the sound, and can tell that somebody is hearing that song.
- **Like it or put it on your wishlist** right under the answer. SoulSync looks up the exact recording and its album first, and adds nothing when it isn't sure.
- The sound your phone records goes to your server and nowhere else, and it's dropped as soon as there's an answer.

### The charts

| Chart | What puts an album on it |
|---|---|
| **Trending in SoulSync** | Wishlisted or grabbed this week compared with the 3 weeks before, so a riser beats a steady seller |
| **Most Wanted** | Wishlisted, or still hunted after a week |
| **Just Landed** | Newly added to libraries this week |
| **Loved & Kept** | Kept past 14 days, minus albums people deleted |
| **Rising** | Demand at least doubled since last week |
| **Breakout Artists** | Artists whose watchlist adds at least doubled (20+ installs) |
| **On Repeat** | Played by 15+ installs that share listening signals |
| **Top Tracks · from ListenBrainz** | ListenBrainz's public weekly song chart, at most 2 songs per artist |

Charts are 25 albums and 50 songs, best songs first, and also come in **genre and decade editions** ("Trending: Hip Hop", "Trending: 2020s") once 8 charted albums share a tag. While the network is young, Trending and Just Landed fill empty slots from ListenBrainz's public charts, and the name says so ("Trending · SoulSync + ListenBrainz").

They show as a **SoulSync Charts** tab on the dashboard and a **SoulSync Charts** shelf on Discover. **Charts are offers, never orders**: opening one gives your profile its own playlist on the Sync page with the matches already in it, and nothing reaches your media server, wishlist or downloads until you press **Sync & download** (or turn on Auto-Sync for it). When the chart updates, your copy updates in place and keeps its matches, and if a chart leaves the network your copy stays yours.

<details>
<summary><b>What gets shared</b>: the nine signals and their defaults</summary>

<br>

Nine one-bit signals per album, artist or song per week, covering the last full week. "Played it 40 times" and "played it 3 times" look the same.

| Signal | Means | Default |
|---|---|---|
| `watchlist_add` | You started watching this artist this week | On |
| `wishlist_add` | You wishlisted this album this week | On |
| `hunt_demand` | Wishlisted 7+ days ago and still not downloaded | On |
| `recent_add` | The album landed in your library this week | On |
| `import_keep` | The album reached 14 days in your library (sent once per album, ever) | On |
| `download_grab` | You re-grabbed, upgraded or gap-filled an album you already had | On |
| `download_churn` | Downloaded 14+ days ago, then removed, confirmed by two weekly checks | **Off** (*Share drop signals*) |
| `listen_album` | You played 3+ different songs from the album this week, your 50 most played at most | **Off** (*Share listening signals*) |
| `listen_track` | You played this song on 2+ different days this week, your 50 most played at most | **Off** (*Share track listening signals*) |

- With listening signals off, MetaSync doesn't read your listening history at all.
- With them on, SoulSync only hands over the shared listening history, so a profile with its own listening account is never included.
- If one kind of event happens more than 500 times in a week (a bulk import, a drive remount), that kind isn't reported that week, so a report can never become a copy of your library.
- The node's **Payload preview** page shows the exact report before anything is sent.

</details>

<details>
<summary><b>Privacy, as built</b></summary>

<br>

- **Counted, not stored.** The pool keeps per-week totals per album, never your report and never which installs sent what.
- **No week-to-week tracking.** Each report carries a token that changes every week, only to stop a double send.
- **Keys stay yours.** The portal stores only key hashes, your node signs every request, and your pool key only works from the one node you approved. Revoking the key or unbinding the node cuts access on the very next request.
- **Members can't publish.** Nodes can only send their own signals and read charts. Only the official composer builds them.
- **Honest limits.** The pool sees a request arrive from an IP like any website (it doesn't store it), it briefly holds one week's report while counting it, and counts above 15 are public by design. The full data map is [DATA.md](https://github.com/Nezreka/MetaSync/blob/main/DATA.md) in the MetaSync repository.

</details>

<details>
<summary><b>Setting it up</b></summary>

<br>

1. **Get a pool key** at [metasync.ssync.net](https://metasync.ssync.net). It's shown once, and the portal only stores a hash of it.
2. **Run the node**: with our `docker-compose.yml` it's `docker compose --profile metasync up -d`, without Docker `python3 run.py` from the MetaSync repo. Open `http://localhost:8790` and set an admin password.
3. **Connect it**: **Settings → Connections → MetaSync → Connect**. SoulSync finds the node and shows a pairing code, approve it on the MetaSync dashboard and the two swap keys. Connecting joins nothing, it only lets the two programs on your machine talk.
4. **Join the pool**: paste your pool key into the same section. SoulSync hands it to the node and never contacts the pool itself.
5. **Approve the node** on the portal the first time it shows *waiting for approval*, checking the fingerprint matches the node's dashboard.
6. **Check the report, then send it**: the node starts in **Dry run** and only shows the report on its Payload preview page. Turn Dry run off when you're happy, and it reports once a week on its own.

To leave, **Disconnect** in the same section revokes the key SoulSync gave the node, and revoking your pool key or unbinding the node on the portal leaves the network completely. Help & Docs has a full **MetaSync** section with a flow chart and troubleshooting for every message the charts automation can show.

</details>

<p align="right"><a href="#top">↑ back to top</a></p>

---

# Installation

### On your computer (Windows, Mac, Linux)

Get the desktop app from the [newest release](https://github.com/Nezreka/SoulSync/releases/latest): `SoulSync-…-win-x64.exe`, `-mac-arm64.dmg`, `-linux-x86_64.AppImage` or `.deb`. It opens the SoulSync you already have, at home and away, or runs a whole one right there, without Docker or Python. It plays on beside the clock with a small player of its own, and your song shows up on Discord.

It isn't signed by Microsoft or Apple, so the first start asks: **More info → Run anyway** on Windows, **System Settings → Privacy & Security → Open Anyway** on a Mac. How it's built is in [desktop/README.md](desktop/README.md).

### Docker (recommended)

```bash
curl -O https://raw.githubusercontent.com/Nezreka/SoulSync/main/docker-compose.yml
docker compose up -d
# open http://localhost:8008
```

The image runs as a non-root user with `PUID` / `PGID` / `UMASK` support, and bundles ffmpeg, fpcalc (AcoustID), Deno and a current yt-dlp.

| Port | Used for |
|---|---|
| `8008` | Web UI and API |
| `8888` | Spotify OAuth callback |
| `8889` | Tidal OAuth callback |
| `8443` | SoulSync Connect: the HTTPS port the SoulSync Player app streams from. Not in the default compose file; add `- "8443:8443"` to use the app. See [Remote streaming](#remote-streaming). |

### Release channels

| Channel | Image | What it is |
|---|---|---|
| **Stable** | `boulderbadgedad/soulsync:latest` | Promoted from `dev` to `main` when a release is ready. Recommended. |
| **Pinned** | `boulderbadgedad/soulsync:3.7.3` or `ghcr.io/nezreka/soulsync:3.7.3` | A permanent tag for each stable release |
| **Dev** | `ghcr.io/nezreka/soulsync:dev` | Rebuilt on every push to `dev`. New features first, occasional rough edges |
| **Nightly** | `ghcr.io/nezreka/soulsync:nightly` | Built at 04:00 UTC when `dev` changed that day |
| **Snapshot** | `ghcr.io/nezreka/soulsync:dev-YYYYMMDD-<sha>` | An exact dev build to pin to |

To switch, change `image:` in `docker-compose.yml`, then `docker compose pull && docker compose up -d`.

### GPU video conversion

The player converts video a screen can't play as it streams, on a GPU when there is one. No subscription. In Docker:

- **Intel or AMD**: add `devices: - /dev/dri:/dev/dri` to the soulsync service. The image ships the free VA-API and Quick Sync drivers and joins the card's group on its own (any host gid), still running as your `PUID`.
- **NVIDIA**: install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) on the host, then add `runtime: nvidia` with `NVIDIA_DRIVER_CAPABILITIES=compute,video,utility`, or the `deploy` GPU block. Both are in `docker-compose.yml`, commented.
- Older Intel chips (before Ice Lake) may need Debian's non-free driver to encode: build with `--build-arg INTEL_NONFREE=1`.

Then open the player's **Settings → Converting** and press **Test GPU**. It says what it found, and why anything didn't work. `docker exec soulsync-webui vainfo` lists what an Intel or AMD card offers.

### Unraid

Install from **Community Applications**, or add the template manually:

```
https://raw.githubusercontent.com/Nezreka/SoulSync/main/templates/soulsync.xml
```

Set `PUID` / `PGID` to match your share permissions (default 99 / 100). For the dev channel, change the container's **Repository** to `ghcr.io/nezreka/soulsync:dev`. See [Support/UNRAID.md](Support/UNRAID.md).

### Proxmox

The Proxmox VE community scripts can install SoulSync in an LXC. That's a native install (Python, no Docker) maintained by the script's authors, and the data folder notes under [Where your data lives](#where-your-data-lives) apply to it.

> [!IMPORTANT]
> Updating a native install from **3.7.3 or older**? Back up the `database/` folder (e.g. `/opt/soulsync/database`) first. 3.7.4 moves everything into the data folder on its first start and keeps the originals, but a copy of your own is the safe way in.

### Python (no Docker)

```bash
git clone https://github.com/Nezreka/SoulSync
cd SoulSync
python -m pip install -r requirements.txt

# build the web UI (Docker does this for you)
cd webui && npm ci && npm run build && cd ..

gunicorn -c gunicorn.conf.py wsgi:application
# open http://localhost:8008
```

> [!WARNING]
> After every `git pull`, rebuild the web UI (`cd webui && npm ci && npm run build`) before restarting. If `webui/static/dist/.vite/manifest.json` is missing or stale, pages won't load correctly.

#### Optional native acceleration

Docker includes a Rust extension for matching, folder polling, waveform peaks, onset detection, tempo and key scoring, video skip markers and subtitle scoring. Python installs can [use a prebuilt wheel or build locally](native/README.md). The extension is optional. Set `SOULSYNC_NATIVE=0` and restart to use the Python implementations.

#### Where your data lives

Everything SoulSync keeps goes in one data folder: the folder `DATABASE_PATH` points into. Unset, that's `database/` in the app folder, which is fine for a `git pull` install. If your updates replace the app folder (a Proxmox script, an unpacked release), set `DATABASE_PATH` to a file outside it, e.g. `/opt/soulsync/data/music_library.db`.

That folder holds `music_library.db`, `video_library.db`, `audiobooks.db`, `games_library.db`, `player.db`, `.encryption_key` (every saved login is encrypted with it), `server_key`, `api_call_history.json`, `player-cache/`, profile pictures (`avatars/`), playlist covers (`playlist_covers/`), the songs of playlists you keep out of the library (`_flows/`), game saves (`games_saves/`, unless you picked a Saves folder in the games settings), game covers (`games_art/`) and every automatic backup (`*.backup_*`). `VIDEO_DATABASE_PATH`, `AUDIOBOOK_DATABASE_PATH`, `GAMES_DATABASE_PATH` and `PLAYER_DATABASE_PATH` still move one database somewhere else, and `SOULSYNC_AVATAR_DIR` / `SOULSYNC_PLAYLIST_COVER_DIR` / `SOULSYNC_FLOWS_DIR` move those folders. `config/` keeps `config.json`, emulator cores and DATs; `storage/` keeps only caches.

Profile pictures and playlist covers used to be in `storage/`, game saves in `config/games_saves/`. 3.7.4 copies them into the data folder on its first start (each file checked, the old folder renamed `.migrated`, never deleted). In Docker that means they now live on the `/app/data` volume: profile pictures and covers survive a container recreate for the first time, and game saves move from `/app/config/games_saves` to `/app/data/games_saves`. Nothing to change in your compose file. Game covers used to be in `storage/games_art/`, which a new container starts without: they're kept in the data folder now, and one that's gone downloads again when it's next shown. If a folder can't be copied (not enough room), it stays in use where it is and System Health says so.

Before 3.7.4 the video and audiobook databases, the encryption key and a few other files stayed in the app folder's `database/` even with `DATABASE_PATH` set elsewhere, so an update that replaced the app folder took them with it. 3.7.4 moves anything an older version left there into the data folder when it starts: each database is copied, checked and put in place, and the old file is renamed `<name>.migrated`. It never overwrites a file the data folder already has (System Health names both copies), and it won't start a side with an empty database while one with data is still in the old place (System Health says which file to restore).

**Lost your video library on an update?** If you have the old `database/` folder (a snapshot, a backup), stop SoulSync, copy `video_library.db` (and its `-wal` file if there is one), `audiobooks.db`, `.encryption_key` and the `*.backup_*` files into the data folder over the empty ones, then start it. Or drop them back into the app folder's `database/` with no copy in the data folder, and SoulSync moves them on start.

For YouTube streaming and music videos on bare metal you also need:

- **Deno**: yt-dlp needs a JavaScript runtime (`winget install DenoLand.Deno`, or see [deno.com](https://docs.deno.com/runtime/)).
- **yt-dlp** when YouTube changes break things: Settings > Downloads > Sources > YouTube updates it, or keeps it updated by itself (a newer build is tried, then used after the next restart). By hand: `python -m pip install -U --pre "yt-dlp[default]"`.

Soul City on the TV apps (the Roku app's screensaver, the Shield's) needs its art pack, about 66 MB. Docker images have it built in. A source install downloads it by itself the first time a TV asks: the pack built for your exact version, from the GitHub release `roku-city-<version>`, checked against its checksums and kept in your data folder (`database/screensaver-roku`, beside the music database). Until it's in, the TV shows its sky and a line saying the city is on its way. Nothing to do on your side but leave the server online for a minute. See [docs/screensaver-rendering.md](docs/screensaver-rendering.md).

### Local development

Two terminals, so the backend and Vite reload independently:

```bash
# backend (restarts on Python changes)
python -m pip install -r requirements-dev.txt
gunicorn -c gunicorn.dev.conf.py wsgi:application
```

```bash
# frontend (hot reload)
cd webui && npm ci && npm run dev
```

`python dev.py` starts both on any OS (`./dev.sh` on Unix). Run tests with `python -m pytest`, and see [webui/README.md](webui/README.md) for frontend notes.

---

# Setup guide

### What you need

| | |
|---|---|
| **Nothing else, to start** | SoulSync Standalone works without a media server, and HiFi, YouTube and Deezer need no extra software. |
| **slskd** | Only if you want Soulseek. [Releases](https://github.com/slskd/slskd/releases). |
| **Spotify API credentials** | Optional, but the best source for discovery ([dashboard](https://developer.spotify.com/dashboard)). Without them SoulSync uses Spotify's public data, Apple Music and Deezer. |
| **A media server** | Optional: Plex, Jellyfin or Navidrome. |
| **Prowlarr** | Plus a torrent or usenet client, for the torrent / usenet sources and the video side. |
| **TMDB and TVDB keys** | For the video side. |
| **The SoulSync Player app** | Optional, Android 8.0 or newer. [Download the APK](https://github.com/Nezreka/soulsync-mobile-app/releases/latest). |

### 1. Connect slskd (optional)

1. Add an API key in slskd's `settings.yml` under `web > authentication > api_keys`, then restart slskd.
2. In SoulSync: **Settings → Downloads → Sources → Soulseek**, paste the URL and key (or use **Auto-detect**).
3. **Share some files in slskd.** Leechers get banned by the network.

### 2. Connect Spotify (optional)

1. Create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard).
2. Add the redirect URI `http://127.0.0.1:8888/callback`.
3. Paste the Client ID and Secret into **Settings → Connections → Spotify**.

Behind Docker or a remote host? See [Support/DOCKER-OAUTH-FIX.md](Support/DOCKER-OAUTH-FIX.md).

### 3. Configure SoulSync

Open `http://localhost:8008`. Setup does most of it for you:

- It finds your media server, slskd, Prowlarr and download clients on its own, and signs in to Plex, Tidal and Qobuz.
- It checks every folder and connection for real. The folder settings keep checking as you type: free space, write access, nesting, unmapped Docker volumes.
- It leaves a **Finish setting up** checklist on the dashboard for anything you skip.
- With no music yet, the dashboard says how to get some: search, paste a playlist link, bring in files you have, or put artists on your Watchlist. The card leaves with the first song.

Everything else lives in **Settings**:

| Tab | What to set |
|---|---|
| **Connections** | Your media server. Use your machine's real IP, not `localhost` (inside Docker that means the container itself). |
| **Downloads** | Your sources and their order (one source, or a hybrid chain), and how downloads behave. |
| **Quality** | Pick a preset or build a quality profile. |
| **Library** | Your folders and file-naming templates. |

Settings save as you change them. If you'd rather press save yourself, turn off **Save settings as I change them** under **System → General**.

### 4. Docker paths

| What | Container path | Notes |
|---|---|---|
| Config | `/app/config` | |
| Logs | `/app/logs` | |
| Databases | `/app/data` | Use a **named volume** (`soulsync_database:/app/data`). Bind-mounting a host path here can hide files the app needs. |
| Downloads | `/app/downloads` | The same folder slskd and your clients download to |
| Music library folder | `/app/Transfer` | Where organized music is filed. Set Settings → Library → Folders → Music library folder to this path |
| Import | `/app/Staging` | Optional, for importing music you already have |
| Music videos | `/app/MusicVideos` | Optional |
| Podcasts / audiobooks | `/app/podcasts`, `/app/audiobooks` | Optional |
| Video | `/media/movies`, `/media/tv`, `/media/youtube` | Optional, for the video side |
| Video extras | `/media/anime`, `/media/movies-4k`, `/media/tv-4k`, `/media/anime-4k` | Optional: the anime and 4K libraries, commented out in the compose file |

If your media server keeps music on more drives than SoulSync's library folder, mount those into SoulSync too and add them as library folders. **Settings → Library → Folders → Music → Your media server's folders** lists every folder the server uses and which ones SoulSync can't read yet.

**Environment variables**

| Variable | Used for |
|---|---|
| `PUID`, `PGID`, `UMASK` | File ownership and permissions |
| `TZ` | Your timezone |
| `SOULSYNC_URL_BASE` | Serve under a sub-path. See [docs/REVERSE_PROXY_SUBPATH.md](docs/REVERSE_PROXY_SUBPATH.md). |
| `SOULSYNC_LOG_LEVEL` | Log verbosity |
| `SOULSYNC_GUNICORN_THREADS` | Request threads, default 32. Every open browser tab holds one for its websocket. |
| `DATABASE_PATH` | The music database, and the data folder everything else lives in. See [Where your data lives](#where-your-data-lives). |
| `VIDEO_DATABASE_PATH`, `AUDIOBOOK_DATABASE_PATH`, `GAMES_DATABASE_PATH`, `PLAYER_DATABASE_PATH` | Move one database out of the data folder |
| `SOULSYNC_CONFIG_PATH` | Where `config.json` lives |
| `SOULSYNC_AVATAR_DIR`, `SOULSYNC_PLAYLIST_COVER_DIR`, `GAMES_ART_CACHE_DIR` | Move profile pictures, playlist covers or game covers out of the data folder |
| `SOULSYNC_CONNECT_PUBLISHED_PORT` | The host port you published 8443 on, when it isn't 8443. See [Remote streaming](#remote-streaming). |
| `SOULSYNC_MUSIC_ONLY` | `1` runs music and nothing else: Movies & TV, Audiobooks, Podcasts and Games are off for everyone and none of their workers or automations start. The same switch is in **Customize** at the bottom of the sidebar. |
| `SOULSYNC_COMPRESSION` | `0` turns off SoulSync's own brotli/gzip compression of pages, JSON and web UI files (on by default). |

### 5. Sign in with OIDC (optional)

To let people sign in with Pocket ID, Authentik, Authelia, Keycloak or another OpenID Connect provider, follow [docs/guides/OIDC.md](docs/guides/OIDC.md).

### 6. Open the player and pair the app (optional)

1. Press **Open the player** at the top of the sidebar and run the short player setup: name the server, sort folders into libraries, choose who sees what.
2. Install the [SoulSync Player app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest) on a phone, tablet or Android TV (sideload it on a TV with a file manager or `adb install`).
3. **Settings > Devices > Add a device**, then scan the QR with the phone's camera or type the code. Check the fingerprint and pick a profile. On a TV, pick **Sign in with a code** and type the short code it shows into **Paired devices**, or into **Settings > Link a device** in the player or the phone app.
4. For away from home, turn on **Automatic remote access** or forward TCP 8443 (and publish it in Docker). See [Remote streaming](#remote-streaming).

### More guides

[Docker](Support/DOCKER.md) · [Docker permissions](Support/DOCKER_PERMISSIONS.md) · [Reverse proxy](Support/REVERSE-PROXY.md) · [Unraid](Support/UNRAID.md) · [Import & staging](Support/IMPORT-STAGING-GUIDE.md) · [Automations](Support/AUTOMATIONS.md) · [API](Support/API.md)

---

# Architecture

| Layer | What it is |
|---|---|
| **Backend** | Python 3.11, Flask + Flask-SocketIO on Gunicorn, SQLite in WAL mode (separate music, video, player and audiobook databases). Settings live in the database, and secrets are encrypted at rest. |
| **Frontend** | A React 19 + TypeScript app (TanStack Router and Query, Vite) running alongside the original vanilla-JS shell, which is being migrated page by page. The player and chat are React end to end. Live updates arrive over WebSockets. |
| **Player app** | A native Android and Android TV client (Kotlin, Jetpack Compose, Media3 ExoPlayer) in [soulsync-mobile-app](https://github.com/Nezreka/soulsync-mobile-app). |

**Core pieces**

- **Matching engine**: version-aware fuzzy matching, aliases, cross-script names, and manual overrides that always win.
- **Download orchestrator**: 10 sources, a hybrid chain, quality-profile ranking, album bundles, retries.
- **Import pipeline**: verification, quarantine, MusicBrainz preflight, tagging, art, lyrics, ReplayGain, atomic publish. A clean-up for what finished imports left in the import folder.
- **Enrichment workers**: 14 music and 15 video, each yielding to user activity.
- **Automation engine**: event bus, signal chains, cycle guards.
- **SoulID**: deterministic cross-instance IDs for artists, albums and tracks.
- **SoulSync Connect**: the server's own Ed25519 identity, one-time device codes, sealed pairing answers through a blind relay, an automatic certificate, and play-only device tokens.

---

# How SoulSync is built

I'm an experienced backend developer with decent front-end experience, and most of SoulSync's code is written with Claude. I decide what gets built, review every change, and run it on my own library before it ships. A test suite of about 34,000 tests runs on every push to `dev`, and nothing reaches `main` until it's green.

It's mostly one person, with help from a handful of contributors who brought real standards to the codebase. If something feels off, confusing or broken, open an issue or say so in Discord. That feedback is how it gets better.

---

# Contributing

SoulSync uses a `dev` → `main` flow:

| Branch | Role |
|---|---|
| **`main`** | Releases. `:latest` builds from here, and it only receives merges from `dev`. |
| **`dev`** | Integration. `:dev` and nightly images build from here. |
| **Feature branches** | Branch from `dev`, and open PRs against `dev`. |

To open a PR:

1. Fork, then branch from `dev`: `git checkout -b fix/your-change dev`
2. Make the change, with tests.
3. Open a PR against **`dev`** (not `main`).
4. CI runs ruff, `scripts/check_imports.py`, pyright on the packages in `pyrightconfig.json`, pytest, the web UI lint, `npm run unused` and build, and vitest. Wait for green.
5. A maintainer reviews and merges.

Ruff config lives in `pyproject.toml`. It's intentionally lenient: it catches real bugs, not style nits.

**Bugs and ideas**: open a [GitHub issue](https://github.com/Nezreka/SoulSync/issues). For help, [Discord](https://discord.gg/wGvKqVQwmy) is fastest.

---

# Using SoulSync responsibly

SoulSync is a tool for managing and playing media you have the right to use. You're responsible for what you download and share with it, for following the laws where you live, and for the terms of the services you connect it to.

# License

MIT. See [license.txt](license.txt).

<p align="center">
  If SoulSync saves you time, consider <a href="https://ko-fi.com/boulderbadgedad">supporting it on Ko-fi</a>.
</p>

<p align="center"><a href="#top">↑ back to top</a></p>
