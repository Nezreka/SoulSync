<a id="top"></a>

<p align="center">
  <img src="./assets/trans.png" alt="SoulSync" width="420">
</p>

<h3 align="center">Your own media server and player: music, movies, TV, YouTube, audiobooks, podcasts and games.</h3>

<p align="center">
  Find it, check it, tag it, file it and play it. On the web, your phone and your TV, at home or away.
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
  <a href="#guides"><b>Guides</b></a> &nbsp;·&nbsp;
  <a href="https://discord.gg/wGvKqVQwmy"><b>Discord</b></a> &nbsp;·&nbsp;
  <a href="https://github.com/Nezreka/SoulSync/issues"><b>Issues</b></a>
</p>

<p align="center">
  <img src="./assets/hero.png" alt="SoulSync on desktop and mobile" width="900">
</p>

SoulSync runs on a computer in your house. It finds what you want, checks every file, tags it, files it and plays it, for everybody who lives there. It does the work of a whole stack of separate apps, or only the part you want: every side can be switched off.

It's free. No subscription, no ads, no account with us.

## Quick start

```bash
curl -O https://raw.githubusercontent.com/Nezreka/SoulSync/main/docker-compose.yml
docker compose up -d
# open http://localhost:8008
```

The first start looks for your media server and download programs by itself. You don't need either: SoulSync reads your folders on its own, and HiFi, YouTube and Deezer need no extra software. Then press **Open the player** at the top of the sidebar.

Unraid, Proxmox, plain Python and graphics cards are in the [installation guide](docs/guides/installation.md). What to connect, and how, is in the [setup guide](docs/guides/setup.md).

> [!IMPORTANT]
> If you use Soulseek, **share files in slskd** (`http://localhost:5030/shares`), music you own. Leechers get banned by the network.

## What it does

**Music**
- Keeps playlists from Spotify, Tidal, Qobuz, Deezer, YouTube, Apple Music and more in step with your library, and gets the songs you're missing.
- Downloads from Soulseek, Tidal, Qobuz, Deezer, HiFi, YouTube, SoundCloud, Lidarr, torrents and usenet, in the order you like.
- Checks every song before it comes in: is it the right recording, is it whole, is it the quality you asked for.
- Watches your artists for new releases, tags your files, and shows what your library is missing.

**Movies, TV and YouTube**
- Finds, downloads, renames and upgrades them, with quality profiles, requests and approval.
- Works with Plex, Jellyfin or Emby, or without any of them.

**The player**
- Home rows you arrange, a live guide with channels made from your library, skip intro, chapters, subtitles, casting and downloads for offline.
- Music with lyrics, radio, mixes that go over on the beat, an equalizer, and 47 skins for now playing.
- Audiobooks, podcasts, home videos, and games that stream from your server.

**Together**
- A profile for everybody, with its own taste, history and limits, and templates from Adult to Kids.
- Watch and listen together, with guests who only need a link.
- Friends on other SoulSync servers: see what they play, write to each other, follow their playlists.

**By itself**
- Automations with a visual builder, notifications wherever you want them, and small jobs that keep the library healthy.
- A history of what was downloaded, refused or changed, and why.

## The family

| | |
|---|---|
| **The manager** | The web app at `http://<server>:8008`. Search, downloads, library, automations, people and settings. |
| <a id="the-player"></a>**[The player](docs/guides/player.md)** | The app for watching and listening, at `/player` in any browser. |
| **[Android app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest)** | The player for Android phones, tablets, Android TV, Shield and Fire TV. |
| **[Roku app](https://github.com/Nezreka/soulsync-roku)** | The player for Roku TVs and sticks. |
| **[Desktop app](https://github.com/Nezreka/SoulSync/releases/latest)** | For Windows, Mac and Linux. Opens your server, or runs a whole SoulSync right there. |
| <a id="music-apps-subsonic"></a>**[Other music apps](docs/guides/remote-streaming.md#music-apps-subsonic)** | Symfonium, Feishin, Amperfy, Music Assistant and other Subsonic apps play your library too. |
| <a id="companion-browser-extension"></a>**[Browser extension](docs/guides/companion.md)** | Shows what you own while you look around on Spotify, YouTube or Bandcamp. |
| **[Plugins](Support/PLUGINS.md)** | Small programs that add rows, pages or sources. Five come with SoulSync. |
| **[Processync](https://github.com/Nezreka/processync)** | Lets a spare computer do the heavy work, like finding intros and measuring songs. |
| <a id="metasync--soulsync-charts"></a>**[MetaSync](docs/guides/metasync.md)** | Optional. Connects your server to others for friends, shared playlists, charts and Hear. |

## What leaves your house

Your media stays on your server, and none of it goes through us. When you're away from home, your phone or TV talks [straight to your server](docs/guides/remote-streaming.md).

SoulSync does ask the services you use for covers, lyrics and release dates, and the sources you pick for downloads. MetaSync is off until you install it. Your profile, your listening and your playlists are shared only when you say so.

<a id="whats-inside"></a>

## Guides

| Guide | What's in it |
|---|---|
| <a id="installation"></a>**[Installation](docs/guides/installation.md)** | Docker, Unraid, Proxmox, Python, graphics cards, where your data lives |
| <a id="setup-guide"></a>**[Setup](docs/guides/setup.md)** | slskd, Spotify, folders, signing in, pairing the app |
| **[The player](docs/guides/player.md)** | Every page of it, sharing, watch parties, downloads |
| <a id="remote-streaming"></a>**[Remote streaming](docs/guides/remote-streaming.md)** | Away from home, friend servers, workers, music apps |
| <a id="music"></a>**[Music](docs/guides/music.md)** | Playlists, downloads, quality, tags, tools, discover, podcasts and audiobooks |
| <a id="video-movies-tv--youtube"></a>**[Movies, TV and YouTube](docs/guides/video.md)** | Library, requests, quality profiles, collections, channels |
| <a id="platform"></a>**[Everything around it](docs/guides/platform.md)** | Automations, profiles, security, games, chat, plugins, API |
| **[MetaSync](docs/guides/metasync.md)** | Charts, friends, Hear, and exactly what is sent |
| <a id="architecture"></a>**[Architecture](docs/guides/architecture.md)** | How the pieces fit together |

For programmers: the [API](Support/API.md), [plugins](Support/PLUGINS.md) and [automations](Support/AUTOMATIONS.md). Behind a proxy: [reverse proxy](Support/REVERSE-PROXY.md) and [OIDC](docs/guides/OIDC.md).

## How SoulSync is built

I'm an experienced backend developer with decent front-end experience, and most of SoulSync's code is written with Claude. I decide what gets built, review every change, and run it on my own library before it ships. More than 45,000 tests run on every push to `dev`, and nothing reaches `main` until they're green.

It's mostly one person, with help from a handful of contributors who brought real standards to the codebase. If something feels off, confusing or broken, open an issue or say so in Discord. That feedback is how it gets better.

## Contributing

`dev` is where work goes, `main` is what's released.

1. Fork, then branch from `dev`: `git checkout -b fix/your-change dev`
2. Make the change, with tests.
3. Open a PR against **`dev`**, not `main`, and wait for the checks to go green.

They run ruff, `scripts/check_imports.py`, pyright, pytest, the web UI's lint and build, and vitest. More on that in [local development](docs/guides/installation.md#local-development). Bugs and ideas go into an [issue](https://github.com/Nezreka/SoulSync/issues), and for help [Discord](https://discord.gg/wGvKqVQwmy) is fastest.

## Using SoulSync responsibly

SoulSync is a tool for managing and playing media you have the right to use. You're responsible for what you download and share with it, for following the laws where you live, and for the terms of the services you connect it to.

## License

MIT. See [license.txt](license.txt).

<p align="center">
  If SoulSync saves you time, consider <a href="https://ko-fi.com/boulderbadgedad">supporting it on Ko-fi</a>.
</p>
