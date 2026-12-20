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
    "mingw-w64-ucrt-x86_64-openssl",
    "mingw-w64-ucrt-x86_64-nlohmann-json",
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

Invoke-Msys "cd '$posix' && make info && make clean && make -j`$(nproc)"

$outDir = Join-Path $here "bin\windows-x86_64"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
Copy-Item (Join-Path $here "soulsync-remote-bridge.exe") $outDir -Force

$outPosix = "$posix/bin/windows-x86_64"
Invoke-Msys ("ntldd -R '$outPosix/soulsync-remote-bridge.exe' | awk '/ucrt64/{print `$3}' | sort -u | " +
    "while read -r dll; do cp -f `"`$dll`" '$outPosix/'; done")
