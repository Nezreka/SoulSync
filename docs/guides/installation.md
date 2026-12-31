# Installation

### On your computer (Windows, Mac, Linux)

Get the desktop app from the [newest release](https://github.com/Nezreka/SoulSync/releases/latest): `SoulSync-…-win-x64.exe`, `-mac-arm64.dmg`, `-linux-x86_64.AppImage` or `.deb`. It opens the SoulSync you already have, at home and away, or runs a whole one right there, without Docker or Python. It plays on beside the clock with a small player of its own, and your song shows up on Discord.

It isn't signed by Microsoft or Apple, so the first start asks: **More info → Run anyway** on Windows, **System Settings → Privacy & Security → Open Anyway** on a Mac. How it's built is in [desktop/README.md](../../desktop/README.md).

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
| `8443` | SoulSync Connect: the HTTPS port the SoulSync Player app streams from. Not in the default compose file; add `- "8443:8443"` to use the app. See [Remote streaming](remote-streaming.md#remote-streaming). |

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

Set `PUID` / `PGID` to match your share permissions (default 99 / 100). For the dev channel, change the container's **Repository** to `ghcr.io/nezreka/soulsync:dev`. See [Support/UNRAID.md](../../Support/UNRAID.md).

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

Docker includes a Rust extension for matching, folder polling, waveform peaks, onset detection, tempo and key scoring, video skip markers and subtitle scoring. Python installs can [use a prebuilt wheel or build locally](../../native/README.md). The extension is optional. Set `SOULSYNC_NATIVE=0` and restart to use the Python implementations.

#### Where your data lives

Everything SoulSync keeps goes in one data folder: the folder `DATABASE_PATH` points into. Unset, that's `database/` in the app folder, which is fine for a `git pull` install. If your updates replace the app folder (a Proxmox script, an unpacked release), set `DATABASE_PATH` to a file outside it, e.g. `/opt/soulsync/data/music_library.db`.

That folder holds `music_library.db`, `video_library.db`, `audiobooks.db`, `games_library.db`, `player.db`, `.encryption_key` (every saved login is encrypted with it), `server_key`, `api_call_history.json`, `player-cache/`, profile pictures (`avatars/`), playlist covers (`playlist_covers/`), the songs of playlists you keep out of the library (`_flows/`), game saves (`games_saves/`, unless you picked a Saves folder in the games settings), game covers (`games_art/`) and every automatic backup (`*.backup_*`). `VIDEO_DATABASE_PATH`, `AUDIOBOOK_DATABASE_PATH`, `GAMES_DATABASE_PATH` and `PLAYER_DATABASE_PATH` still move one database somewhere else, and `SOULSYNC_AVATAR_DIR` / `SOULSYNC_PLAYLIST_COVER_DIR` / `SOULSYNC_FLOWS_DIR` move those folders. `config/` keeps `config.json`, emulator cores and DATs; `storage/` keeps only caches.

Profile pictures and playlist covers used to be in `storage/`, game saves in `config/games_saves/`. 3.7.4 copies them into the data folder on its first start (each file checked, the old folder renamed `.migrated`, never deleted). In Docker that means they now live on the `/app/data` volume: profile pictures and covers survive a container recreate for the first time, and game saves move from `/app/config/games_saves` to `/app/data/games_saves`. Nothing to change in your compose file. Game covers used to be in `storage/games_art/`, which a new container starts without: they're kept in the data folder now, and one that's gone downloads again when it's next shown. If a folder can't be copied (not enough room), it stays in use where it is and System Health says so.

Before 3.7.4 the video and audiobook databases, the encryption key and a few other files stayed in the app folder's `database/` even with `DATABASE_PATH` set elsewhere, so an update that replaced the app folder took them with it. 3.7.4 moves anything an older version left there into the data folder when it starts: each database is copied, checked and put in place, and the old file is renamed `<name>.migrated`. It never overwrites a file the data folder already has (System Health names both copies), and it won't start a side with an empty database while one with data is still in the old place (System Health says which file to restore).

**Lost your video library on an update?** If you have the old `database/` folder (a snapshot, a backup), stop SoulSync, copy `video_library.db` (and its `-wal` file if there is one), `audiobooks.db`, `.encryption_key` and the `*.backup_*` files into the data folder over the empty ones, then start it. Or drop them back into the app folder's `database/` with no copy in the data folder, and SoulSync moves them on start.

For YouTube streaming and music videos on bare metal you also need:

- **Deno**: yt-dlp needs a JavaScript runtime (`winget install DenoLand.Deno`, or see [deno.com](https://docs.deno.com/runtime/)).
- **yt-dlp** when YouTube changes break things: Settings > Downloads > Sources > YouTube updates it, or keeps it updated by itself (a newer build is tried, then used after the next restart). By hand: `python -m pip install -U --pre "yt-dlp[default]"`.

Soul City on the TV apps (the Roku app's screensaver, the Shield's) needs its art pack, about 66 MB. Docker images have it built in. A source install downloads it by itself the first time a TV asks: the pack built for your exact version, from the GitHub release `roku-city-<version>`, checked against its checksums and kept in your data folder (`database/screensaver-roku`, beside the music database). Until it's in, the TV shows its sky and a line saying the city is on its way. Nothing to do on your side but leave the server online for a minute. See [docs/screensaver-rendering.md](../../docs/screensaver-rendering.md).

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

`python dev.py` starts both on any OS (`./dev.sh` on Unix). Run tests with `python -m pytest`, and see [webui/README.md](../../webui/README.md) for frontend notes.

---

[All guides](README.md) · [Back to the front page](../../README.md)
