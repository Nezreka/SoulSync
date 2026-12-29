# Third-party notices

SoulSync is MIT licensed (see `license.txt`), except for the parts listed here.

## chiaki-ng (AGPL-3.0-only with the OpenSSL exception)

PlayStation 5 / PS4 Remote Play only accepts registration, wakeup and streaming done exactly the way Sony's own client does it. SoulSync uses the implementation from [chiaki-ng](https://github.com/streetpea/chiaki-ng), which is licensed under the GNU Affero General Public License v3.0 only, with an exception for linking OpenSSL.

These parts of SoulSync are derived from chiaki-ng and are licensed AGPL-3.0-only (with the same OpenSSL exception), not MIT:

- `core/games/chiaki_protocol.py`: console registration, ported from chiaki-ng `lib/src/regist.c` and `lib/src/rpcrypt.c`
- `core/games/chiaki_regist_keys.py`: registration key tables, from chiaki-ng `lib/src/rpcrypt.c`
- `services/remote_bridge/` when it is built with chiaki-ng's library linked in (PlayStation streaming)

The rest of SoulSync talks to these parts as separate pieces (a Python module for pairing, and the bridge as its own program over a local connection) and stays MIT.

The full AGPL-3.0 text is at https://www.gnu.org/licenses/agpl-3.0.txt. The source of every AGPL part is in this repository.

## Console photos

The consoles on the remote play cards, in `webui/static/img/consoles/photo/`, trimmed and resized:

- `ps5.webp`: [PlayStation 5 and DualSense](https://commons.wikimedia.org/wiki/File:PlayStation_5_and_DualSense_with_transparent_background_(cropped).png) by Osh33m, retouched by Soberian, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The trimmed copy is under the same license.
- `ps4.webp`: [PlayStation 4](https://commons.wikimedia.org/wiki/File:PS4-Console-wDS4.png) by Evan-Amos, public domain.

## MilkDrop visuals

The MilkDrop visual in the players is drawn by [Butterchurn](https://github.com/jberg/butterchurn), with presets from [butterchurn-presets](https://github.com/jberg/butterchurn-presets), both by Jordan Berg and under the MIT license. The presets were made by the MilkDrop community; each one's name says by whom. MilkDrop itself is by Ryan Geiss.

## What the desktop app brings along

The app for your computer (`desktop/`) is SoulSync's own code, MIT like the rest. When it runs a server, it fetches these programs with it. They stay programs of their own that SoulSync starts:

- [FFmpeg](https://ffmpeg.org), under the GNU General Public License v3.0. The builds are from [BtbN](https://github.com/BtbN/FFmpeg-Builds) (Windows, Linux) and [ffmpeg-static](https://github.com/eugeneware/ffmpeg-static) (Mac). Its licence and where its source is lie beside it.
- [Python](https://www.python.org), under the PSF licence, as packed by [python-build-standalone](https://github.com/astral-sh/python-build-standalone), with the libraries of `requirements.txt`. Each one's licence is in its own folder.
- [Deno](https://github.com/denoland/deno), MIT, which yt-dlp needs for YouTube.

The window is [Electron](https://github.com/electron/electron), MIT. The licences of Chromium's parts are in `LICENSES.chromium.html` beside the app.
