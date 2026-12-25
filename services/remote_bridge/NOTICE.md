# SoulSync Remote Game Bridge — Licensing & Third-Party Notice

`soulsync-remote-bridge` (`services/remote_bridge/`) is a standalone sidecar executable that translates PlayStation Remote Play (via `chiaki-ng` / `libchiaki`) and PC/Steam Remote Play (via `moonlight-common-c`) directly into WebRTC media (via `libdatachannel`) with zero video re-encoding.

## License of `soulsync-remote-bridge`

Because `soulsync-remote-bridge` links **`chiaki-ng`** (`libchiaki`), which is licensed under **AGPL-3.0-only with the OpenSSL exception**, the combined `soulsync-remote-bridge` binary and its source under `services/remote_bridge/` are distributed under **AGPL-3.0-only with the OpenSSL exception**.

The full license text is included alongside this notice in `LICENSE-AGPL-3.0-OpenSSL.txt`.

The rest of SoulSync (the Python server and WebUI) remains MIT-licensed (see `license.txt` at the repository root); it spawns `soulsync-remote-bridge` as a separate optional process and communicates with it exclusively over stdin/stdout NDJSON messages.

## Linked Third-Party Libraries

- **chiaki-ng (`libchiaki`)** — PlayStation 5 / PlayStation 4 Remote Play protocol library
  - Upstream: https://github.com/streetpea/chiaki-ng
  - Pinned release/commit: `v1.10.1` (`f30da0aaeb96fc0026cc03683153f682352e7d7c`)
  - License: `LicenseRef-AGPL-3.0-only-OpenSSL` (AGPL-3.0-only with OpenSSL exception)
- **moonlight-common-c** — NVIDIA GameStream / Sunshine / Apollo client library
  - Upstream: https://github.com/moonlight-stream/moonlight-common-c
  - Pinned commit: `ab8181cabaea5deb69d4c7d3911a04ecdfa4e114`
  - License: GPL-3.0-only
- **libdatachannel** — C++ WebRTC DataChannels, Media Transport, and WebSockets library
  - Upstream: https://github.com/paullouisageneau/libdatachannel
  - Pinned release: `v0.22.6`
  - License: MPL-2.0
- **libopus** — Opus audio codec, for a surround stream that somebody hears in stereo
  - Upstream: https://opus-codec.org
  - From the build platform's own packages (MSYS2 `opus`, Debian `libopus0`)
  - License: BSD-3-Clause
