<#
  Builds soulsync-remote-bridge.exe for a Windows server via MSYS2 UCRT64.
  Mirrors services/emu_host/build-windows.ps1 and stages the binary + runtime
  DLLs into services/remote_bridge/bin/windows-x86_64.
#>
param(
    [string]$Msys = "",
    [switch]$SkipPackages
)

$LibDataChannelVersion = "0.22.6"
# Pinned moonlight-common-c commit verified against src/Limelight.h
$MoonlightCommonCommit = "ab8181cabaea5deb69d4c7d3911a04ecdfa4e114"
# Pinned chiaki-ng commit (v1.10.1, AGPL-3.0-only with OpenSSL exception) verified against lib/include/chiaki/session.h
$ChiakiNgCommit = "f30da0aaeb96fc0026cc03683153f682352e7d7c"
$ErrorActionPreference = "Stop"

if (-not $Msys) {
    foreach ($c in @($env:MSYS2_ROOT, "C:\msys64", "D:\msys64")) {
        if ($c -and (Test-Path (Join-Path $c "usr\bin\bash.exe"))) { $Msys = $c; break }
    }
}
$bash = Join-Path $Msys "usr\bin\bash.exe"
if (-not $Msys -or -not (Test-Path $bash)) {
    Write-Host "MSYS2 not found. Install from https://www.msys2.org or pass -Msys <dir>." -ForegroundColor Yellow
    exit 1
}

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$posix = "/" + $here.Substring(0, 1).ToLower() + ($here.Substring(2) -replace "\\", "/")

$env:MSYSTEM = "UCRT64"
$env:CHERE_INVOKING = "1"
function Invoke-Msys([string]$cmd) {
    & $bash -lc $cmd
    if ($LASTEXITCODE -ne 0) { throw "MSYS2 step failed ($LASTEXITCODE): $cmd" }
}

$packages = @(
    "make",
    "mingw-w64-ucrt-x86_64-gcc",
    "mingw-w64-ucrt-x86_64-cmake",
    "mingw-w64-ucrt-x86_64-ninja",
    "mingw-w64-ucrt-x86_64-pkgconf",
    "mingw-w64-ucrt-x86_64-openssl",
    "mingw-w64-ucrt-x86_64-opus",
    "mingw-w64-ucrt-x86_64-nlohmann-json",
    "mingw-w64-ucrt-x86_64-json-c",
    "mingw-w64-ucrt-x86_64-miniupnpc",
    "mingw-w64-ucrt-x86_64-libevent",
    "mingw-w64-ucrt-x86_64-protobuf",
    "mingw-w64-ucrt-x86_64-python",
    "mingw-w64-ucrt-x86_64-python-protobuf",
    "git",
    "mingw-w64-ucrt-x86_64-ntldd"
) -join " "

if (-not $SkipPackages) {
    Invoke-Msys "pacman -Sy --noconfirm --needed $packages"
}

$haveRtc = Test-Path (Join-Path $Msys "ucrt64\include\rtc\rtc.hpp")
if (-not $haveRtc) {
    $src = "$posix/build/libdatachannel"
    Invoke-Msys ("rm -rf '$src' && mkdir -p '$posix/build' && " +
        "git clone --quiet --depth 1 --branch v$LibDataChannelVersion --recurse-submodules --shallow-submodules " +
        "https://github.com/paullouisageneau/libdatachannel.git '$src'")
    Invoke-Msys ("cmake -S '$src' -B '$src/out' -G Ninja -DCMAKE_BUILD_TYPE=Release " +
        "-DCMAKE_INSTALL_PREFIX=`$MINGW_PREFIX -DNO_WEBSOCKET=ON -DNO_EXAMPLES=ON -DNO_TESTS=ON " +
        "-DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DUSE_SYSTEM_JSON=ON && cmake --build '$src/out' && cmake --install '$src/out'")
}

$haveMoonlight = Test-Path (Join-Path $Msys "ucrt64\include\Limelight.h")
if (-not $haveMoonlight) {
    $msrc = "$posix/build/moonlight-common-c"
    Invoke-Msys ("rm -rf '$msrc' && mkdir -p '$msrc' && cd '$msrc' && " +
        "git init -q && git remote add origin https://github.com/moonlight-stream/moonlight-common-c.git && " +
        "git fetch --quiet --depth 1 origin $MoonlightCommonCommit && " +
        "git checkout --quiet FETCH_HEAD && " +
        "git submodule update --init --recursive --depth 1")
    Invoke-Msys ("cmake -S '$msrc' -B '$msrc/out' -G Ninja -DCMAKE_BUILD_TYPE=Release " +
        "-DCMAKE_INSTALL_PREFIX=`$MINGW_PREFIX -DBUILD_SHARED_LIBS=ON && " +
        "cmake --build '$msrc/out' && cmake --install '$msrc/out' && " +
        "cp -f '$msrc/src/Limelight.h' `"`$MINGW_PREFIX/include/Limelight.h`" && " +
        "cp -f '$msrc/out/libmoonlight-common-c.dll' `"`$MINGW_PREFIX/bin/`" && " +
        "cp -f '$msrc/out/libmoonlight-common-c.dll.a' `"`$MINGW_PREFIX/lib/`"")
}

$haveChiaki = Test-Path (Join-Path $Msys "ucrt64\include\chiaki\session.h")
if (-not $haveChiaki) {
    $csrc = "$posix/build/chiaki-ng"
    Invoke-Msys ("rm -rf '$csrc' && mkdir -p '$csrc' && cd '$csrc' && " +
        "git init -q && git config core.autocrlf false && git config core.eol lf && " +
        "git remote add origin https://github.com/streetpea/chiaki-ng.git && " +
        "git fetch --quiet --depth 1 origin $ChiakiNgCommit && " +
        "git -c core.autocrlf=false -c core.eol=lf checkout --quiet FETCH_HEAD && " +
        "git -c core.autocrlf=false -c core.eol=lf submodule update --init --depth 1 " +
        "third-party/nanopb third-party/gf-complete third-party/jerasure third-party/curl && " +
        # room for a whole busy picture (chiaki asks for 100 KB, one 30 Mbps
        # burst is more): what doesn't fit is dropped and the picture breaks
        "sed -i 's/const int rcvbuf_val = takion->a_rwnd;/const int rcvbuf_val = 4194304;/' lib/src/takion.c && " +
        "grep -q 'const int rcvbuf_val = 4194304;' lib/src/takion.c && " +
        # a PS5 answers this in a millisecond, or never: then a new connection
        # does it, and chiaki waits five seconds before it tries one
        "sed -i '/chiaki_recv_http_header(ctrl->sock/s/CTRL_EXPECT_TIMEOUT/ctrl_request_retry ? CTRL_EXPECT_TIMEOUT : 700/' lib/src/ctrl.c && " +
        "grep -q 'ctrl_request_retry ? CTRL_EXPECT_TIMEOUT : 700' lib/src/ctrl.c")
    Invoke-Msys ("cmake -S '$csrc' -B '$csrc/out' -G Ninja -DCMAKE_BUILD_TYPE=Release " +
        "-DCMAKE_POLICY_VERSION_MINIMUM=3.5 " +
        "-DBUILD_SHARED_LIBS=ON " +
        "-DCMAKE_SHARED_LINKER_FLAGS='-Wl,--export-all-symbols' " +
        "-DPYTHON_EXECUTABLE=`"`$MINGW_PREFIX/bin/python3.exe`" " +
        "-DPython_EXECUTABLE=`"`$MINGW_PREFIX/bin/python3.exe`" " +
        "-DCHIAKI_ENABLE_TESTS=OFF -DCHIAKI_ENABLE_CLI=OFF -DCHIAKI_ENABLE_GUI=OFF " +
        "-DCHIAKI_ENABLE_ANDROID=OFF -DCHIAKI_ENABLE_BOREALIS=OFF " +
        "-DCHIAKI_ENABLE_SETSU=OFF -DCHIAKI_ENABLE_STEAMDECK_NATIVE=OFF " +
        "-DCHIAKI_ENABLE_SPEEX=OFF -DCHIAKI_ENABLE_FFMPEG_DECODER=OFF " +
        "-DCHIAKI_ENABLE_PI_DECODER=OFF -DCHIAKI_ENABLE_STEAM_SHORTCUT=OFF " +
        "-DCHIAKI_LIB_ENABLE_OPUS=OFF " +
        "-DCHIAKI_USE_SYSTEM_CURL=OFF -DCHIAKI_USE_SYSTEM_NANOPB=OFF -DCHIAKI_USE_SYSTEM_JERASURE=OFF && " +
        "cmake --build '$csrc/out' --target chiaki-lib && " +
        "rm -rf `"`$MINGW_PREFIX/include/chiaki`" && " +
        "cp -r '$csrc/lib/include/chiaki' `"`$MINGW_PREFIX/include/chiaki`" && " +
        "cp -f '$csrc/out/lib/include/chiaki/config.h' `"`$MINGW_PREFIX/include/chiaki/config.h`" && " +
        "cp -f '$csrc/out/lib/libchiaki.dll' `"`$MINGW_PREFIX/bin/`" && " +
        "cp -f '$csrc/out/lib/libchiaki.dll.a' `"`$MINGW_PREFIX/lib/`"")
}

Invoke-Msys "cd '$posix' && make info && make clean && make -j`$(nproc)"

$outDir = Join-Path $here "bin\windows-x86_64"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
Copy-Item (Join-Path $here "soulsync-remote-bridge.exe") $outDir -Force
Copy-Item (Join-Path $here "LICENSE-AGPL-3.0-OpenSSL.txt") $outDir -Force
Copy-Item (Join-Path $here "NOTICE.md") $outDir -Force

$outPosix = "$posix/bin/windows-x86_64"
Invoke-Msys ("ntldd -R '$outPosix/soulsync-remote-bridge.exe' | awk '/ucrt64/{print `$3}' | sort -u | " +
    "while read -r dll; do cp -f `"`$dll`" '$outPosix/'; done")
