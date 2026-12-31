# Guides

Everything SoulSync can do, one page per part. New here? Start with [installation](installation.md) and [setup](setup.md).

**[Installation](installation.md)**<br>
[On your computer (Windows, Mac, Linux)](installation.md#on-your-computer-windows-mac-linux) · [Docker (recommended)](installation.md#docker-recommended) · [Release channels](installation.md#release-channels) · [GPU video conversion](installation.md#gpu-video-conversion) · [Unraid](installation.md#unraid) · [Proxmox](installation.md#proxmox) · [Python (no Docker)](installation.md#python-no-docker) · [Local development](installation.md#local-development)

**[Setup](setup.md)**<br>
[What you need](setup.md#what-you-need) · [Connect slskd (optional)](setup.md#1-connect-slskd-optional) · [Connect Spotify (optional)](setup.md#2-connect-spotify-optional) · [Configure SoulSync](setup.md#3-configure-soulsync) · [Docker paths](setup.md#4-docker-paths) · [Sign in with OIDC (optional)](setup.md#5-sign-in-with-oidc-optional) · [Open the player and pair the app (optional)](setup.md#6-open-the-player-and-pair-the-app-optional) · [More guides](setup.md#more-guides)

**[The player](player.md)**<br>
[Setup & libraries](player.md#setup--libraries) · [Home & rows you arrange](player.md#home--rows-you-arrange) · [Watching](player.md#watching) · [Music, audiobooks & podcasts](player.md#music-audiobooks--podcasts) · [Live guide](player.md#live-guide) · [Watch parties & watching now](player.md#watch-parties--watching-now) · [Reactions & send to](player.md#reactions--send-to) · [One-time share links](player.md#one-time-share-links) · [Downloads & offline](player.md#downloads--offline) · [Notifications](player.md#notifications) · [Home videos](player.md#home-videos) · [Server Activity](player.md#server-activity)

**[Remote streaming](remote-streaming.md)**<br>
[How pairing works](remote-streaming.md#how-pairing-works) · [What you need away from home](remote-streaming.md#what-you-need-away-from-home) · [When your internet provider blocks incoming connections](remote-streaming.md#when-your-internet-provider-blocks-incoming-connections) · [Friend servers](remote-streaming.md#friend-servers) · [Workers](remote-streaming.md#workers) · [Remote access certificates](remote-streaming.md#remote-access-certificates) · [Browsers and music apps](remote-streaming.md#browsers-and-music-apps) · [What a paired device can do](remote-streaming.md#what-a-paired-device-can-do)

**[Music](music.md)**<br>
[Dashboard](music.md#dashboard) · [Playlist sync](music.md#playlist-sync) · [Search & downloads](music.md#search--downloads) · [Quality, verification & tagging](music.md#quality-verification--tagging) · [Discover](music.md#discover) · [Library & artist pages](music.md#library--artist-pages) · [Watchlist & wishlist](music.md#watchlist--wishlist) · [Import](music.md#import) · [Tools & library maintenance](music.md#tools--library-maintenance) · [Listening stats & scrobbling](music.md#listening-stats--scrobbling) · [Sample Studio](music.md#sample-studio) · [Podcasts & audiobooks](music.md#podcasts--audiobooks)

**[Movies, TV and YouTube](video.md)**<br>
[Video dashboard](video.md#video-dashboard) · [Video library](video.md#video-library) · [Detail pages](video.md#detail-pages) · [Finding things](video.md#finding-things) · [Getting things](video.md#getting-things) · [Video quality profiles](video.md#video-quality-profiles) · [Library manager](video.md#library-manager) · [Making it yours](video.md#making-it-yours) · [YouTube](video.md#youtube)

**[Everything around it](platform.md)**<br>
[Automations](platform.md#automations) · [Profiles & access](platform.md#profiles--access) · [Games](platform.md#games) · [Chat & arcade](platform.md#chat--arcade) · [API & webhooks](platform.md#api--webhooks) · [Help](platform.md#help) · [Mobile, PWA & theming](platform.md#mobile-pwa--theming)

**[Browser extension](companion.md)**

**[MetaSync](metasync.md)**<br>
[How it flows](metasync.md#how-it-flows) · [Hear: what's this song?](metasync.md#hear-whats-this-song) · [The charts](metasync.md#the-charts)

**[Architecture](architecture.md)**

**[Sign in with OIDC](OIDC.md)** · [Reverse proxy](../../Support/REVERSE-PROXY.md) · [Automations](../../Support/AUTOMATIONS.md) · [Plugins](../../Support/PLUGINS.md) · [API](../../Support/API.md)

## At a glance

| | |
|---|---|
| **Player** | Its own web player, apps for Android, Android TV, Fire TV and Roku, and a desktop app: rows you arrange, libraries (4K, Kids, Anime, home videos), a live guide with channels, watch parties, Chromecast, chapters with pictures and skip intro, previews on the TV home, the Soul City screensaver, downloads for offline, notifications |
| **Remote streaming** | Free. Pair with a one-time code, then direct, certificate-pinned HTTPS between the app and your server. No subscription and no media through any cloud |
| **Download sources** | Soulseek (slskd), Tidal, Qobuz, Deezer, HiFi, YouTube, SoundCloud, Lidarr, Torrent (via Prowlarr or Jackett), Usenet (via Prowlarr), a friend's server and plugins. One source or a drag-ordered hybrid chain. |
| **Metadata** | Spotify (with or without an account), Apple Music / iTunes, Deezer, Discogs, MusicBrainz, plus 14 background enrichment workers |
| **Media servers** | Plex, Jellyfin / Emby, Navidrome, or **SoulSync Standalone** (no server needed) |
| **Playlist sources** | Spotify, Tidal, Qobuz, Deezer, YouTube, YouTube Music, Apple Music links, ListenBrainz, Last.fm, Beatport, SoulSync's own mixes, CSV / TSV / TXT / M3U files, and NewPipe backups |
| **Video** | Movies, TV and YouTube channels with TMDB / TVDB, Prowlarr, qBittorrent / Transmission / Deluge / SABnzbd / NZBGet, Plex, Jellyfin, or **Standalone** (SoulSync scans your own folders, no server needed). Plex and Jellyfin can be linked as one library with watched kept in step |
| **Audiobooks & podcasts** | Audible's catalogue with Soulseek / torrent / usenet fetching, RSS and Apple Podcasts with auto-download, both playable in the player |
| **Automation** | Visual WHEN → DO → THEN builder, more than 150 triggers and actions, Discord / Telegram / Pushbullet / ntfy / Gotify / webhook notifications that retry until they land |
| **Games** | A retro library verified against No-Intro and Redump, Prowlarr and Soulseek downloads that stop when they should, and games that stream from your server over WebRTC with co-op, handoff and Instant Resume. PS3, Xbox and Xbox 360 are experimental |
| **Network (optional)** | **MetaSync** companion: share anonymous weekly taste signals with other SoulSync installs and get **SoulSync Charts** back as ready-to-sync playlists |
| **Runs on** | Docker (amd64 + arm64), Unraid, Proxmox (community script), or plain Python 3.11 |

---

[Back to the front page](../../README.md)
