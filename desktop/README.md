# SoulSync on your computer

A window for the SoulSync you have, or a whole one that runs right here. Electron and plain TypeScript; the pages come from the server, this only adds what a browser can't do.

| Where | What |
|---|---|
| `src/main.ts` | the window, the servers it knows, starting and ending |
| `src/address.ts` | which address answers for a server, and proof that it is that server (`/api/devices/whoami`) |
| `src/bundle.ts`, `src/server.ts` | fetching the packed server and running it. It comes in three parts (the libraries, SoulSync, the pictures), and an update only brings what changed |
| `src/tray.ts` | the icon beside the clock, its mini player (`/player/mini`) and the taskbar buttons |
| `src/preload.ts` | the only thing a page gets to see: `window.soulsyncDesktop` |
| `src/discord.ts` | the song on the Discord of this computer |
| `ui/` | the first page: which server? |
| `scripts/build-server.py` | packs the server with a Python of its own, the libraries, ffmpeg and deno |
| `server-lock.txt` | the versions of what the libraries bring along, so they only move on purpose. `build/libraries.txt` of a build is what to write there |

## Working on it

```bash
cd desktop
npm ci
npm test
npm start
```

`npm start` opens a server you have. To run one from the app, pack it first (that needs a built web UI, `npm ci && npm run build` in `webui/`):

```bash
python desktop/scripts/build-server.py --version 0.0.0 --out desktop/build
cd desktop && SOULSYNC_SERVER_PARTS=build npm start
```

`SOULSYNC_DESKTOP_HOME=<folder>` keeps everything of a try in one folder, away from the real one.

## How a page and the app talk

The page may call the names in `FROM_SERVER` in `main.ts`, and only while it comes from the server that's open. Pages of other sites (a sign-in on the way, a link) get nothing. The page's side is `webui/src/platform/desktop.ts` and `webui/src/features/desktop/host.ts`; an older server without them still has its window, media keys and tray buttons, because `preload.ts` listens to the browser's own media session.

## Builds

`.github/workflows/desktop.yml` builds for the three systems, starts each one for real, and puts the files on a release when it's published.

FFmpeg is free software under the GPL. It's a program of its own that SoulSync calls, and its licence and the address of its source are beside it in `bin/`.
