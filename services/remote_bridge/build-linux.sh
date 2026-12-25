#!/usr/bin/env bash
# Builds soulsync-remote-bridge for Linux (x86_64 or arm64) with pinned
# libdatachannel, moonlight-common-c, and chiaki-ng (lib-only, AGPL-3.0-only
# with OpenSSL exception), and stages a self-contained bundle with $ORIGIN RPATH
# into services/remote_bridge/bin/linux-<arch>.
set -euo pipefail

LIBDATACHANNEL_VERSION="0.22.6"
MOONLIGHT_COMMON_COMMIT="ab8181cabaea5deb69d4c7d3911a04ecdfa4e114"
CHIAKI_NG_COMMIT="f30da0aaeb96fc0026cc03683153f682352e7d7c"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) SLUG="linux-x86_64" ;;
  aarch64|arm64) SLUG="linux-arm64" ;;
  *) echo "Unsupported Linux architecture: $ARCH" >&2; exit 1 ;;
esac

SKIP_PACKAGES="${SKIP_PACKAGES:-0}"
if [ "$SKIP_PACKAGES" != "1" ]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends \
    build-essential \
    ca-certificates \
    cmake \
    git \
    libevent-dev \
    libexpat1-dev \
    libidn2-dev \
    libjson-c-dev \
    libminiupnpc-dev \
    libopus-dev \
    libssl-dev \
    ninja-build \
    nlohmann-json3-dev \
    patchelf \
    pkg-config \
    protobuf-compiler \
    python3 \
    python3-protobuf \
    zip \
    zlib1g-dev
fi

BUILD_ROOT="$HERE/build/$SLUG"
mkdir -p "$BUILD_ROOT"
JOBS="$(nproc)"

# 1. libdatachannel
if [ ! -f /usr/local/include/rtc/rtc.hpp ]; then
  LDC_SRC="$BUILD_ROOT/libdatachannel"
  rm -rf "$LDC_SRC"
  git clone --quiet --depth 1 --branch "v${LIBDATACHANNEL_VERSION}" \
    --recurse-submodules --shallow-submodules \
    https://github.com/paullouisageneau/libdatachannel.git "$LDC_SRC"
  cmake -S "$LDC_SRC" -B "$LDC_SRC/out" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX=/usr/local \
    -DNO_WEBSOCKET=ON -DNO_EXAMPLES=ON -DNO_TESTS=ON \
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DUSE_SYSTEM_JSON=ON
  cmake --build "$LDC_SRC/out" -j"$JOBS"
  cmake --install "$LDC_SRC/out"
fi

# 2. moonlight-common-c (pinned)
if [ ! -f /usr/local/include/Limelight.h ]; then
  ML_SRC="$BUILD_ROOT/moonlight-common-c"
  rm -rf "$ML_SRC" && mkdir -p "$ML_SRC"
  (
    cd "$ML_SRC"
    git init -q
    git remote add origin https://github.com/moonlight-stream/moonlight-common-c.git
    git fetch --quiet --depth 1 origin "$MOONLIGHT_COMMON_COMMIT"
    git checkout --quiet FETCH_HEAD
    git submodule update --init --recursive --depth 1
  )
  cmake -S "$ML_SRC" -B "$ML_SRC/out" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX=/usr/local -DBUILD_SHARED_LIBS=ON
  cmake --build "$ML_SRC/out" -j"$JOBS"
  cmake --install "$ML_SRC/out"
  cp -f "$ML_SRC/src/Limelight.h" /usr/local/include/Limelight.h
  cp -a "$ML_SRC/out"/libmoonlight-common-c.so* /usr/local/lib/
fi

# 3. chiaki-ng lib only (pinned, GUI/CLI/SDL/FFmpeg/Opus decoding all OFF)
if [ ! -f /usr/local/include/chiaki/session.h ]; then
  CH_SRC="$BUILD_ROOT/chiaki-ng"
  rm -rf "$CH_SRC" && mkdir -p "$CH_SRC"
  (
    cd "$CH_SRC"
    git init -q
    git remote add origin https://github.com/streetpea/chiaki-ng.git
    git fetch --quiet --depth 1 origin "$CHIAKI_NG_COMMIT"
    git checkout --quiet FETCH_HEAD
    git submodule update --init --depth 1 \
      third-party/nanopb third-party/gf-complete third-party/jerasure third-party/curl
    # room for a whole busy picture (chiaki asks for 100 KB, one 30 Mbps burst
    # is more): what doesn't fit is dropped and the picture breaks. linux gives
    # up to net.core.rmem_max of it
    sed -i 's/const int rcvbuf_val = takion->a_rwnd;/const int rcvbuf_val = 4194304;/' lib/src/takion.c
    grep -q 'const int rcvbuf_val = 4194304;' lib/src/takion.c
    # a PS5 answers this in a millisecond, or never: then a new connection does
    # it, and chiaki waits five seconds before it tries one
    sed -i '/chiaki_recv_http_header(ctrl->sock/s/CTRL_EXPECT_TIMEOUT/ctrl_request_retry ? CTRL_EXPECT_TIMEOUT : 700/' lib/src/ctrl.c
    grep -q 'ctrl_request_retry ? CTRL_EXPECT_TIMEOUT : 700' lib/src/ctrl.c
  )
  cmake -S "$CH_SRC" -B "$CH_SRC/out" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
    -DBUILD_SHARED_LIBS=ON \
    -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
    -DPYTHON_EXECUTABLE="$(command -v python3)" \
    -DPython_EXECUTABLE="$(command -v python3)" \
    -DCHIAKI_ENABLE_TESTS=OFF -DCHIAKI_ENABLE_CLI=OFF -DCHIAKI_ENABLE_GUI=OFF \
    -DCHIAKI_ENABLE_ANDROID=OFF -DCHIAKI_ENABLE_BOREALIS=OFF \
    -DCHIAKI_ENABLE_SETSU=OFF -DCHIAKI_ENABLE_STEAMDECK_NATIVE=OFF \
    -DCHIAKI_ENABLE_SPEEX=OFF -DCHIAKI_ENABLE_FFMPEG_DECODER=OFF \
    -DCHIAKI_ENABLE_PI_DECODER=OFF -DCHIAKI_ENABLE_STEAM_SHORTCUT=OFF \
    -DCHIAKI_LIB_ENABLE_OPUS=OFF \
    -DCHIAKI_USE_SYSTEM_CURL=OFF -DCHIAKI_USE_SYSTEM_NANOPB=OFF -DCHIAKI_USE_SYSTEM_JERASURE=OFF
  cmake --build "$CH_SRC/out" --target chiaki-lib -j"$JOBS"
  rm -rf /usr/local/include/chiaki
  cp -r "$CH_SRC/lib/include/chiaki" /usr/local/include/chiaki
  cp -f "$CH_SRC/out/lib/include/chiaki/config.h" /usr/local/include/chiaki/config.h
  cp -a "$CH_SRC/out/lib"/libchiaki.so* /usr/local/lib/
fi

ldconfig

# 4. Build soulsync-remote-bridge
(
  cd "$HERE"
  make info
  make clean
  make -j"$JOBS"
)

# 5. Stage standalone bundle with private shared libs and $ORIGIN RPATH
OUT_DIR="$HERE/bin/$SLUG"
rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR/lib"
cp -f "$HERE/soulsync-remote-bridge" "$OUT_DIR/soulsync-remote-bridge"
cp -f "$HERE/LICENSE-AGPL-3.0-OpenSSL.txt" "$OUT_DIR/"
cp -f "$HERE/NOTICE.md" "$OUT_DIR/"

# Copy non-base-system shared libraries needed at runtime (so the bundle runs on
# minimal Docker images like python:3.11-slim without extra apt packages).
copy_deps() {
  local bin="$1"
  ldd "$bin" | awk '/=> \//{print $3}' | sort -u | while read -r so; do
    [ -f "$so" ] || continue
    local base
    base="$(basename "$so")"
    case "$base" in
      linux-vdso.so*|ld-linux*.so*|libc.so*|libm.so*|libpthread.so*|libdl.so*|librt.so*|libresolv.so*|libgcc_s.so*|libstdc++.so*)
        continue ;;
    esac
    if [ ! -f "$OUT_DIR/lib/$base" ]; then
      cp -L -f "$so" "$OUT_DIR/lib/$base"
      chmod 0755 "$OUT_DIR/lib/$base"
      patchelf --set-rpath '$ORIGIN' "$OUT_DIR/lib/$base" 2>/dev/null || true
    fi
  done
}

copy_deps "$OUT_DIR/soulsync-remote-bridge"
# One transitive pass over bundled .so files so nested deps (e.g. libjson-c / libevent) are captured.
for so in "$OUT_DIR"/lib/*.so*; do
  [ -f "$so" ] && copy_deps "$so"
done

patchelf --set-rpath '$ORIGIN/lib:$ORIGIN' "$OUT_DIR/soulsync-remote-bridge"
chmod 0755 "$OUT_DIR/soulsync-remote-bridge"

echo "Staged Linux bridge bundle in $OUT_DIR:"
ls -lh "$OUT_DIR" "$OUT_DIR/lib"
