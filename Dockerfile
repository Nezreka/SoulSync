# SoulSync WebUI Dockerfile
# Multi-architecture support for AMD64 and ARM64

# webui's packages alone, so the Soul City bake below takes its node_modules
# from right after npm ci, not after the build (a webui change doesn't wait on
# or rebuild the bake)
FROM --platform=$BUILDPLATFORM node:24-slim AS webui-deps

WORKDIR /app/webui

COPY webui/package.json webui/package-lock.json ./
RUN npm ci

FROM webui-deps AS webui-builder

COPY webui/ ./
RUN npm run build

# Stage 1a: Soul City's pack for the TV apps (core/screensaver/roku_pack.py,
# docs/screensaver-rendering.md "The TV apps' pack"). The bake draws the web's
# own renderer in a headless browser, so it runs in the Playwright image CI
# uses (its browsers match webui's @playwright/test), on the build platform
# only: the pack is the same for every arch. Only the pack's inputs are copied,
# so the layer cache keeps the pack until the city itself changes. Built in,
# Docker users never download it.
FROM --platform=$BUILDPLATFORM mcr.microsoft.com/playwright:v1.59.1-jammy AS roku-city-bake
WORKDIR /src
COPY --from=webui-deps /app/webui/node_modules webui/node_modules
COPY webui/src/routes/player/-ui/screensaver/ webui/src/routes/player/-ui/screensaver/
COPY webui/static/screensaver/ webui/static/screensaver/
COPY scripts/screensaver_pack/ scripts/screensaver_pack/
RUN node scripts/screensaver_pack/bake_world.mjs /src /bake

FROM --platform=$BUILDPLATFORM python:3.11-slim AS roku-city-pack
RUN pip install --no-cache-dir Pillow==12.2.0 numpy==2.2.6
WORKDIR /src
COPY core/screensaver/roku_pack.py core/screensaver/roku_pack.py
COPY webui/src/routes/player/-ui/screensaver/ webui/src/routes/player/-ui/screensaver/
COPY webui/static/screensaver/ webui/static/screensaver/
COPY scripts/screensaver_pack/ scripts/screensaver_pack/
COPY --from=roku-city-bake /bake /bake
RUN python scripts/screensaver_pack/pack.py /src /bake /pack

# Stage 1b: Native Emulator Host Sidecar (soulsync-emu-host — docs/design-games.md §6)
# Runs in parallel with webui-builder and Python builder; builds pinned libdatachannel
# + soulsync-emu-host (dlopen libretro + FFmpeg H.264/Opus/AAC + LL-HLS fMP4 + WebRTC).
# Zero emulator cores, ROMs, or BIOS files are ever bundled or linked here.
FROM python:3.11-slim AS emu-host-builder

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    cmake \
    g++ \
    gcc \
    libavcodec-dev \
    libavformat-dev \
    libavutil-dev \
    libvulkan-dev \
    libegl-dev \
    libgl-dev \
    libnice-dev \
    libopus-dev \
    libplog-dev \
    libsrtp2-dev \
    libssl-dev \
    libswresample-dev \
    libswscale-dev \
    libusrsctp-dev \
    make \
    nlohmann-json3-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

ARG LIBDATACHANNEL_VERSION=0.22.6
ARG LIBDATACHANNEL_SHA256=cfadd3155cea2546a0c4d3760cf1fec1753dc28f3b8ce703b05f33d5f129b1c5
RUN set -eu; cd /tmp; \
    python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], 'ldc.tgz')" \
        "https://github.com/paullouisageneau/libdatachannel/archive/refs/tags/v${LIBDATACHANNEL_VERSION}.tar.gz"; \
    echo "${LIBDATACHANNEL_SHA256}  ldc.tgz" | sha256sum -c -; \
    tar xzf ldc.tgz; \
    cmake -S "libdatachannel-${LIBDATACHANNEL_VERSION}" -B ldc-build \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DUSE_NICE=1 \
        -DUSE_SYSTEM_SRTP=1 \
        -DUSE_SYSTEM_USRSCTP=1 \
        -DUSE_SYSTEM_JSON=1 \
        -DUSE_SYSTEM_PLOG=1 \
        -DNO_WEBSOCKET=1 \
        -DNO_EXAMPLES=1 \
        -DNO_TESTS=1; \
    cmake --build ldc-build -j"$(nproc)"; \
    cmake --install ldc-build; \
    ldconfig; \
    rm -rf /tmp/ldc* /tmp/libdatachannel*

WORKDIR /src/emu_host
COPY services/emu_host/ ./
RUN make info && make -j"$(nproc)" soulsync-emu-host && \
    mkdir -p /opt/emu_host/bin /opt/emu_host/lib && \
    cp soulsync-emu-host /opt/emu_host/bin/soulsync-emu-host && \
    cp -P /usr/local/lib/libdatachannel.so* /opt/emu_host/lib/

# Build on the target architecture. Only the stable-ABI extension enters
# the Python image. No Rust toolchain or Python headers needed at runtime.
FROM rust:1.93-slim AS native-builder
WORKDIR /native
COPY native/Cargo.toml native/Cargo.lock ./
COPY native/src/ src/
RUN PYO3_NO_PYTHON=1 cargo build --locked --release --features pyo3/extension-module

FROM python:3.11-slim AS native-check
COPY --from=native-builder /native/target/release/libsoulsync_native.so /native/soulsync_native.abi3.so
RUN PYTHONPATH=/native python -c "import soulsync_native as n; assert n.API_VERSION == 1 and n.ratio('tide', 'diet') == 0.25"

# Stage 1: Builder — install Python dependencies with compilation tools
FROM python:3.11-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libc6-dev \
    libffi-dev \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

# SQLite with the WAL-reset corruption fix (#2584). Debian trixie's 3.46.1 doesn't
# have it (fixed upstream in 3.51.3, sqlite.org/wal.html#walresetbug), and
# soulsync writes from many threads in WAL mode with a checkpoint worker, the
# case it hits. built with Debian's compile options so nothing else changes;
# the runtime stage puts it in front of Debian's copy. the sha256 is of the
# tarball whose sqlite3.c matches the SHA3-256 sqlite.org lists for 3.54.1
# the sqlite3 tool is built from the same source: the database repair (.recover)
# runs it, and Debian's refuses to start against a newer library
ARG SQLITE_YEAR=2026
ARG SQLITE_VERSION=3540100
ARG SQLITE_SHA256=926ef8d3eab93fbf6e06011901273eec076b25594a4e1cdadd50c987f4f6d64e
RUN set -e; cd /tmp; \
    python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], 'sqlite.tgz')" \
        "https://www.sqlite.org/${SQLITE_YEAR}/sqlite-autoconf-${SQLITE_VERSION}.tar.gz"; \
    echo "${SQLITE_SHA256}  sqlite.tgz" | sha256sum -c -; \
    tar xzf sqlite.tgz; cd sqlite-autoconf-${SQLITE_VERSION}; \
    OPTS="-DSQLITE_THREADSAFE=1 -DSQLITE_USE_URI=1 -DSQLITE_SECURE_DELETE -DHAVE_ISNAN \
        -DSQLITE_ALLOW_ROWID_IN_VIEW -DSQLITE_ENABLE_DBPAGE_VTAB -DSQLITE_ENABLE_LOAD_EXTENSION \
        -DSQLITE_ENABLE_COLUMN_METADATA -DSQLITE_ENABLE_DBSTAT_VTAB \
        -DSQLITE_ENABLE_FTS3 -DSQLITE_ENABLE_FTS3_PARENTHESIS -DSQLITE_ENABLE_FTS3_TOKENIZER \
        -DSQLITE_ENABLE_FTS4 -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_MATH_FUNCTIONS \
        -DSQLITE_ENABLE_PREUPDATE_HOOK -DSQLITE_ENABLE_RTREE -DSQLITE_ENABLE_SESSION \
        -DSQLITE_ENABLE_STMTVTAB -DSQLITE_ENABLE_UNLOCK_NOTIFY -DSQLITE_ENABLE_UPDATE_DELETE_LIMIT \
        -DSQLITE_LIKE_DOESNT_MATCH_BLOBS -DSQLITE_SOUNDEX -DSQLITE_DIRECT_OVERFLOW_READ \
        -DSQLITE_DEFAULT_RECURSIVE_TRIGGERS=1 -DSQLITE_MAX_SCHEMA_RETRY=25 \
        -DSQLITE_MAX_VARIABLE_NUMBER=250000 -DSQLITE_MAX_DEFAULT_PAGE_SIZE=32768"; \
    mkdir -p /opt/sqlite/lib /opt/sqlite/bin; \
    gcc -O2 -fPIC -shared $OPTS sqlite3.c -o /opt/sqlite/lib/libsqlite3.so.0 \
        -Wl,-soname,libsqlite3.so.0 -lpthread -ldl -lm; \
    gcc -O2 $OPTS shell.c sqlite3.c -o /opt/sqlite/bin/sqlite3 -lpthread -ldl -lm; \
    cd /tmp; rm -rf /tmp/sqlite*

# Create virtualenv and install dependencies
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# AI subtitles on an NVIDIA GPU (the :cuda tag): the cuBLAS and cuDNN 9 libraries
# for CUDA 12 that CTranslate2 needs, as pip wheels (~2 GB, so never in the
# default image). SoulSync loads them itself; no LD_LIBRARY_PATH needed.
#   docker build --build-arg WHISPER_CUDA=1 -t soulsync:cuda .
# then run with --gpus all (the NVIDIA container toolkit on the host).
ARG WHISPER_CUDA=0
RUN if [ "$WHISPER_CUDA" = "1" ]; then \
        pip install --no-cache-dir nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"; \
    fi

# yt-dlp must track YouTube faster than its stable channel ships — stable can
# lag months behind a breaking YouTube change while extraction is broken
# ("Requested format is not available"). Build images with the NIGHTLY channel.
# COMMIT_SHA is referenced in the RUN so CI's layer cache (cache-from: gha)
# busts on every new commit — otherwise this layer could pin a stale "nightly"
# for months, silently defeating its purpose.
ARG COMMIT_SHA=""
RUN echo "yt-dlp nightly for build ${COMMIT_SHA}" && \
    pip install --no-cache-dir -U --pre "yt-dlp[default]"

# Stage 2: Runtime — only runtime dependencies, no build tools
FROM python:3.11-slim

# Install runtime-only system dependencies (no gcc/build tools).
# unzip is needed by the Deno installer below.
# flac: the Corrupt File Detector's preferred decode test (`flac -t` also
# verifies the STREAMINFO MD5 — catches damage that still decodes; #1000).
# rubberband-cli: sample studio renders saved chops with it. without it the
# pitch/tempo falls back to librosa, which smears drum hits.
# libarchive-tools: bsdtar, for the RAR/7z subtitle archives subsource still
# serves (zip is read in python; without bsdtar a RAR is just a miss).
# libnice10 / libsrtp2-1 / libusrsctp2: runtime libs for soulsync-emu-host WebRTC.
# libegl1 / libgl1 / libegl-mesa0 / libgl1-mesa-dri: the game host's 3D (N64,
# PS2, Dreamcast, GameCube, PSP, upscaled PS1) through EGL. an NVIDIA card
# brings its own driver through the nvidia runtime; Intel and AMD use mesa's
# over /dev/dri. without a GPU the host says 3D isn't available here.
# mame-tools: chdman, used by Games Tools for lossless disc -> CHD conversion.
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    gosu \
    ffmpeg \
    flac \
    libarchive-tools \
    libchromaprint-tools \
    libvulkan1 \
    mesa-vulkan-drivers \
    libegl1 \
    libegl-mesa0 \
    libgl1 \
    libgl1-mesa-dri \
    libnice10 \
    libsrtp2-1 \
    libusrsctp2 \
    mame-tools \
    rubberband-cli \
    unzip \
    && rm -rf /var/lib/apt/lists/*

# GPU video conversion for the player (free drivers from Debian main only).
# ffmpeg above already has nvenc, vaapi and qsv built in; these are the
# user-space drivers it needs to reach the card through /dev/dri:
#   mesa-va-drivers        AMD (and other mesa GPUs) over VA-API, amd64 + arm64
#   intel-media-va-driver  Intel Broadwell and newer over VA-API (amd64)
#   i965-va-driver         older Intel (Sandy Bridge to Coffee Lake) (amd64)
#   libmfx-gen1.2          Intel Quick Sync runtime, Tiger Lake and newer (amd64)
#   vainfo                 `docker exec soulsync-webui vainfo` shows what the card offers
# NVIDIA needs nothing here: the nvidia container runtime mounts its driver
# (see docker-compose.yml). about 60 MB on amd64, mostly mesa and the intel
# driver. the free intel driver leaves out some shader kernels, so a few
# older Intel chips decode but can't encode on it; build with
# --build-arg INTEL_NONFREE=1 for Debian's non-free driver instead.
ARG INTEL_NONFREE=0
RUN set -e; \
    PKGS="mesa-va-drivers vainfo"; \
    if [ "$(dpkg --print-architecture)" = "amd64" ]; then \
        if [ "$INTEL_NONFREE" = "1" ]; then \
            sed -i 's/^Components: main$/Components: main non-free non-free-firmware/' /etc/apt/sources.list.d/debian.sources; \
            PKGS="$PKGS intel-media-va-driver-non-free"; \
        else \
            PKGS="$PKGS intel-media-va-driver"; \
        fi; \
        PKGS="$PKGS i965-va-driver libmfx-gen1.2"; \
    fi; \
    apt-get update && apt-get install -y --no-install-recommends $PKGS && \
    rm -rf /var/lib/apt/lists/*

# Deno — JavaScript runtime for yt-dlp. YouTube gates its downloadable formats
# behind JS challenges (nsig); without a JS runtime, yt-dlp's extraction is
# deprecated and streams / music-video downloads fail with "Requested format
# is not available". Deno is yt-dlp's default-enabled runtime; the official
# installer auto-detects amd64/arm64. `deno --version` fails the build early
# if the install ever breaks.
RUN curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh && \
    deno --version

# the fixed SQLite (#2584), ahead of Debian's: python's sqlite3 and the sqlite3
# tool both load it. the build stops here if python doesn't get it
COPY --from=builder /opt/sqlite/lib/libsqlite3.so.0 /usr/local/lib/libsqlite3.so.0
COPY --from=builder /opt/sqlite/bin/sqlite3 /usr/local/bin/sqlite3
# Native server-hosted Games emulator sidecar + libdatachannel runtime library
COPY --from=emu-host-builder /opt/emu_host/lib/libdatachannel.so* /usr/local/lib/
COPY --from=emu-host-builder /opt/emu_host/bin/soulsync-emu-host /usr/local/bin/soulsync-emu-host
# /usr/local/lib first on every platform: debian reads /etc/ld.so.conf.d in
# name order, and on arm64 aarch64-linux-gnu.conf sorts before libc.conf (which
# lists /usr/local/lib), so its own 3.46.1 won there (dev nightly, dec 11)
RUN echo /usr/local/lib > /etc/ld.so.conf.d/00-soulsync-sqlite.conf && ldconfig && python -c "import sqlite3; v = tuple(map(int, sqlite3.sqlite_version.split('.'))); \
print('sqlite', sqlite3.sqlite_version); assert v >= (3, 51, 3), 'sqlite without the WAL-reset fix'" && \
    sqlite3 :memory: "select 'sqlite3 tool ' || sqlite_version()" && \
    ! ldd /usr/local/bin/soulsync-emu-host | grep -q "not found" && \
    echo '{"cmd":"stats"}' | /usr/local/bin/soulsync-emu-host | grep -q '"webrtc_available":true'

# Copy pre-built virtualenv from builder
COPY --from=builder /opt/venv /opt/venv
COPY --from=native-check /native/soulsync_native.abi3.so /opt/venv/lib/python3.11/site-packages/
ENV VIRTUAL_ENV=/opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Set working directory
WORKDIR /app

# Create non-root user for security
RUN useradd --create-home --shell /bin/bash --uid 1000 soulsync

# Build-time commit SHA for update detection.
# Placed here rather than at the top of this stage: the value changes on every
# commit, so every layer below it is rebuilt every build. Above the source COPY it
# costs nothing, since that COPY invalidates the rest anyway, and it leaves the
# venv copy, the apt install and the Deno install cacheable.
ARG COMMIT_SHA=""
ENV SOULSYNC_COMMIT_SHA=${COMMIT_SHA}

# Copy application code with ownership baked in.
# Using `COPY --chown` instead of `COPY` + `chown -R /app` avoids an
# extra image layer that duplicates the entire /app tree just to flip
# ownership bits — Docker layers are immutable, so chown -R rewrites
# every file into a new layer. On a clean repo that's small; if any
# bulky workspace file slips in (e.g. auto-downloaded ffmpeg binaries
# in tools/), it gets counted twice in the image. Cin caught this on
# 2026-05-08 — see the .dockerignore comment for the same incident.
COPY --chown=soulsync:soulsync . .
COPY --chown=soulsync:soulsync --from=webui-builder /app/webui/static/dist /app/webui/static/dist
COPY --chown=soulsync:soulsync --from=roku-city-pack /pack /app/webui/static/screensaver/roku
# /app/scripts is the user scripts volume: one made by an older image hides
# the scripts this one ships. the screensaver pack's own scripts (the app
# fingerprints them) get a copy outside it (#2890, core/screensaver/roku_pack.py)
COPY --chown=soulsync:soulsync scripts/screensaver_pack/ /app/share/screensaver_pack/

# .br and .gz copies of every web UI text file (js, css, svg, json...), at max
# compression: the server sends them to browsers that take them, so the first
# load is about a fifth of the bytes. it runs by path and imports nothing from
# the app. the server ignores any copy older than its file, so a copy can't go
# stale
RUN python core/webui/precompress.py /app/webui/static

# Create runtime mount-point directories the app expects to exist.
# NOTE: /app/data is for database FILES, /app/database is the Python package
# NOTE: /app/Staging is required even though most users bind-mount it —
# the entrypoint mkdir runs early and is gated by `set -e`, so a missing
# pre-baked directory would crash the container into a restart loop on
# rootless Docker/Podman where in-container "root" can't write to /app.
# Pre-baking the dir here makes the entrypoint mkdir a guaranteed no-op.
# NOTE: /app/Stream is the transient single-file streaming cache used by
# the basic-search "Play" flow (cleared per use, never persistent). It's
# created lazily by `core/streaming/prepare.py` via `os.makedirs`, which
# fails silently on rootless Docker where the soulsync UID can't write
# to /app — playback then errors out with no obvious cause. Pre-baking
# at build time (when the layer is owned by root) avoids that path.
# NOTE: /app/storage is the PRIVATE album-bundle staging area for the
# torrent / usenet whole-release flow (download_source.album_bundle_staging_path
# defaults to 'storage/album_bundle_staging'). Like /app/Stream it's created
# lazily at runtime via mkdir(parents=True); without pre-baking it owned by
# soulsync, the album-bundle copy fails with "[Errno 13] Permission denied:
# 'storage'" because /app itself is root-owned and the soulsync UID can't
# create a top-level dir there.
# NOTE: /app/podcasts, /app/audiobooks and /app/Playlists are the default
# podcast, audiobook and playlist folders. not pre-baked, the first podcast
# download or playlist folder failed with permission denied (#2111).
RUN mkdir -p /app/config /app/data /app/logs /app/downloads /app/Transfer /app/Staging /app/Stream /app/storage /app/MusicVideos /app/scripts /app/podcasts /app/audiobooks /app/Playlists /app/games && \
    chown soulsync:soulsync /app/config /app/data /app/logs /app/downloads /app/Transfer /app/Staging /app/Stream /app/storage /app/MusicVideos /app/scripts /app/podcasts /app/audiobooks /app/Playlists /app/games

# Create defaults directory and copy template files
# These will be used by entrypoint.sh to initialize empty volumes
RUN mkdir -p /defaults && \
    cp /app/config/config.example.json /defaults/config.json && \
    chmod 644 /defaults/config.json

# Create volume mount points
# NOTE: Changed /app/database to /app/data to avoid overwriting Python package
VOLUME ["/app/config", "/app/data", "/app/logs", "/app/downloads", "/app/Transfer", "/app/MusicVideos", "/app/scripts"]

# Copy and set up entrypoint script
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Note: Don't switch to soulsync user yet - entrypoint needs root to change UIDs
# The entrypoint script will switch to soulsync after setting up permissions

# Expose port
EXPOSE 8008

# Health check: /api/startup-status, a lightweight JSON endpoint, NOT / :
# rendering the index template on every probe was a steady idle-CPU cost
# (#1905). It is answered by wsgi's startup wrapper before any auth gate, so
# it is 200 in every auth mode, 200 while SoulSync is still starting (a big
# library's backup and upgrade can take a long while, and every other /api
# path answers 503 then, which marked the container unhealthy and got it
# restarted mid-upgrade by autoheal and friends), and 503 only when startup
# failed. Deliberate trade-off: this is a liveness probe (the process answers
# HTTP), it does not exercise template rendering.
# --max-time: Docker does not reliably kill a check that outruns --timeout, so
# a slow answer left one curl (and its connection) behind every 30s until the
# worker ran out of threads and file descriptors
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f --max-time 5 http://localhost:8008/api/startup-status || exit 1

# Set environment variables
ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1
ENV DATABASE_PATH=/app/data/music_library.db
# The video side's DB + its poster-asset store (assets.default_root derives from
# this path) MUST live in the persisted volume too — without it, every container
# recreate wiped video_library.db (watchlists, collections, overlays, issues,
# the YouTube ownership ledger).
ENV VIDEO_DATABASE_PATH=/app/data/video_library.db
# Same for audiobooks: without it database/audiobooks.db lived in the image
# layer and every recreate wiped the audiobook wishlist and download history.
ENV AUDIOBOOK_DATABASE_PATH=/app/data/audiobooks.db
# And the player's own db (watch progress, favorite channels, home layouts).
ENV PLAYER_DATABASE_PATH=/app/data/player.db
# And games (the catalog, wishlist, downloads, sessions). Without it the games
# db fell back to /app/database inside the image and failed to open (#2708).
ENV GAMES_DATABASE_PATH=/app/data/games_library.db
ENV PUID=1000
ENV PGID=1000
ENV UMASK=022

# Set entrypoint and default command
ENTRYPOINT ["/entrypoint.sh"]
CMD ["gunicorn", "-c", "gunicorn.conf.py", "wsgi:application"]
