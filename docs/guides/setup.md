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

Behind Docker or a remote host? See [Support/DOCKER-OAUTH-FIX.md](../../Support/DOCKER-OAUTH-FIX.md).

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
| `SOULSYNC_URL_BASE` | Serve under a sub-path. See [docs/REVERSE_PROXY_SUBPATH.md](../../docs/REVERSE_PROXY_SUBPATH.md). |
| `SOULSYNC_LOG_LEVEL` | Log verbosity |
| `SOULSYNC_GUNICORN_THREADS` | Request threads, default 32. Every open browser tab holds one for its websocket. |
| `DATABASE_PATH` | The music database, and the data folder everything else lives in. See [Where your data lives](installation.md#where-your-data-lives). |
| `VIDEO_DATABASE_PATH`, `AUDIOBOOK_DATABASE_PATH`, `GAMES_DATABASE_PATH`, `PLAYER_DATABASE_PATH` | Move one database out of the data folder |
| `SOULSYNC_CONFIG_PATH` | Where `config.json` lives |
| `SOULSYNC_AVATAR_DIR`, `SOULSYNC_PLAYLIST_COVER_DIR`, `GAMES_ART_CACHE_DIR` | Move profile pictures, playlist covers or game covers out of the data folder |
| `SOULSYNC_CONNECT_PUBLISHED_PORT` | The host port you published 8443 on, when it isn't 8443. See [Remote streaming](remote-streaming.md#remote-streaming). |
| `SOULSYNC_MUSIC_ONLY` | `1` runs music and nothing else: Movies & TV, Audiobooks, Podcasts and Games are off for everyone and none of their workers or automations start. The same switch is in **Customize** at the bottom of the sidebar. |
| `SOULSYNC_COMPRESSION` | `0` turns off SoulSync's own brotli/gzip compression of pages, JSON and web UI files (on by default). |

### 5. Sign in with OIDC (optional)

To let people sign in with Pocket ID, Authentik, Authelia, Keycloak or another OpenID Connect provider, follow [docs/guides/OIDC.md](../../docs/guides/OIDC.md).

### 6. Open the player and pair the app (optional)

1. Press **Open the player** at the top of the sidebar and run the short player setup: name the server, sort folders into libraries, choose who sees what.
2. Install the [SoulSync Player app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest) on a phone, tablet or Android TV (sideload it on a TV with a file manager or `adb install`).
3. **Settings > Devices > Add a device**, then scan the QR with the phone's camera or type the code. Check the fingerprint and pick a profile. On a TV, pick **Sign in with a code** and type the short code it shows into the player's **Settings > Link a device**.
4. For away from home, turn on **Automatic remote access** or forward TCP 8443 (and publish it in Docker). See [Remote streaming](remote-streaming.md#remote-streaming).

### More guides

[Docker](../../Support/DOCKER.md) · [Docker permissions](../../Support/DOCKER_PERMISSIONS.md) · [Reverse proxy](../../Support/REVERSE-PROXY.md) · [Unraid](../../Support/UNRAID.md) · [Import & staging](../../Support/IMPORT-STAGING-GUIDE.md) · [Automations](../../Support/AUTOMATIONS.md) · [API](../../Support/API.md)

---

[All guides](README.md) · [Back to the front page](../../README.md)
