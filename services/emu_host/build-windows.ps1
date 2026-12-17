<#
  Builds the game host (soulsync-emu-host.exe) for a Windows server.

  Uses MSYS2's UCRT64 toolchain: gcc, FFmpeg (NVENC / AMF / QuickSync
  encoders included), opus, OpenSSL and nlohmann-json as MSYS2 packages.
  libdatachannel (WebRTC) isn't packaged by MSYS2, so it's built once from
  its source at the version the Docker image pins, with its bundled parts,
  and installed into MSYS2. The result lands in bin\windows-x86_64 with
  every DLL it needs beside it, where SoulSync finds it (core/games/emu_host.py).

  Usage (PowerShell, from anywhere):
    .\services\emu_host\build-windows.ps1                 # MSYS2 at C:\msys64 or D:\msys64
    .\services\emu_host\build-windows.ps1 -Msys D:\tools\msys64

  MSYS2 itself: https://www.msys2.org (any install folder; pass -Msys if it
  isn't C:\msys64 or D:\msys64).
#>
param(
    [string]$Msys = "",
    [switch]$SkipPackages,
    # rebuild libdatachannel even if MSYS2 already has it
    [switch]$RebuildWebrtc
)
# the version the Docker image builds (Dockerfile: LIBDATACHANNEL_VERSION)
$LibDataChannelVersion = "0.22.6"
$ErrorActionPreference = "Stop"

if (-not $Msys) {
    foreach ($c in @($env:MSYS2_ROOT, "C:\msys64", "D:\msys64")) {
        if ($c -and (Test-Path (Join-Path $c "usr\bin\bash.exe"))) { $Msys = $c; break }
    }
}
$bash = Join-Path $Msys "usr\bin\bash.exe"
if (-not $Msys -or -not (Test-Path $bash)) {
    Write-Host "MSYS2 wasn't found. Install it from https://www.msys2.org (or: winget install MSYS2.MSYS2)," -ForegroundColor Yellow
    Write-Host "then run this again (add -Msys <folder> if it isn't C:\msys64 or D:\msys64)." -ForegroundColor Yellow
    exit 1
}

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
# the host's folder as MSYS2 sees it: E:\a b\c -> /e/a b/c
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
    "mingw-w64-ucrt-x86_64-vulkan-headers",
    "mingw-w64-ucrt-x86_64-vulkan-loader",
    "mingw-w64-ucrt-x86_64-pkgconf",
    "mingw-w64-ucrt-x86_64-ffmpeg",
    "mingw-w64-ucrt-x86_64-opus",
    "mingw-w64-ucrt-x86_64-openssl",
    "mingw-w64-ucrt-x86_64-cmake",
    "mingw-w64-ucrt-x86_64-ninja",
    "mingw-w64-ucrt-x86_64-nlohmann-json",
    "git",
    "mingw-w64-ucrt-x86_64-ntldd"
) -join " "

if (-not $SkipPackages) {
    Write-Host "== MSYS2 packages" -ForegroundColor Cyan
    Invoke-Msys "pacman -Sy --noconfirm --needed $packages"
}

# libdatachannel: once, into the MSYS2 prefix (headers in include/rtc, the DLL in bin)
$haveRtc = Test-Path (Join-Path $Msys "ucrt64\include\rtc\rtc.hpp")
if ($RebuildWebrtc -or -not $haveRtc) {
    Write-Host "== libdatachannel $LibDataChannelVersion (WebRTC)" -ForegroundColor Cyan
    $src = "$posix/build/libdatachannel"
    Invoke-Msys ("rm -rf '$src' && mkdir -p '$posix/build' && " +
        "git clone --quiet --depth 1 --branch v$LibDataChannelVersion --recurse-submodules --shallow-submodules " +
        "https://github.com/paullouisageneau/libdatachannel.git '$src'")
    Invoke-Msys ("cmake -S '$src' -B '$src/out' -G Ninja -DCMAKE_BUILD_TYPE=Release " +
        "-DCMAKE_INSTALL_PREFIX=`$MINGW_PREFIX -DNO_WEBSOCKET=ON -DNO_EXAMPLES=ON -DNO_TESTS=ON " +
        # CMake 4 refuses the bundled plog/usrsctp's old cmake_minimum_required
        "-DCMAKE_POLICY_VERSION_MINIMUM=3.5 " +
        "-DUSE_SYSTEM_JSON=ON && cmake --build '$src/out' && cmake --install '$src/out'")
} else {
    Write-Host "== libdatachannel already in MSYS2 (-RebuildWebrtc to rebuild)" -ForegroundColor Cyan
}

Write-Host "== build" -ForegroundColor Cyan
Invoke-Msys "cd '$posix' && make info && make clean && make -j`$(nproc) && make test-core"

# everything the exe loads from the UCRT64 prefix, copied beside it: the
# server needs no MSYS2 on PATH to run it
Write-Host "== bundle" -ForegroundColor Cyan
$out = Join-Path $here "bin\windows-x86_64"
New-Item -ItemType Directory -Force -Path $out | Out-Null
Copy-Item -Force (Join-Path $here "soulsync-emu-host.exe") $out
$prefix = (Join-Path $Msys "ucrt64\bin").ToLower()
$deps = & $bash -lc "ntldd -R '$posix/soulsync-emu-host.exe'"
$copied = 0
foreach ($line in $deps) {
    if ($line -match "=>\s+(.+?\.dll)\s+\(") {
        $dll = $Matches[1].Trim()
        if ($dll.ToLower().StartsWith($prefix) -and (Test-Path $dll)) {
            Copy-Item -Force $dll $out
            $copied++
        }
    }
}
Write-Host "bundled $copied DLLs into $out"

# the host starts and says it's ready (no core given: the control loop only)
Write-Host "== start check" -ForegroundColor Cyan
$exe = Join-Path $out "soulsync-emu-host.exe"
$psi = New-Object System.Diagnostics.ProcessStartInfo $exe
$psi.WorkingDirectory = $out
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.UseShellExecute = $false
$p = [System.Diagnostics.Process]::Start($psi)
$first = $p.StandardOutput.ReadLine()
$p.StandardInput.WriteLine('{"cmd":"stop"}')
$p.WaitForExit(5000) | Out-Null
if ($first -notmatch '"ready":true') { throw "the host didn't say it was ready: $first" }
Write-Host "ok: $first" -ForegroundColor Green
Write-Host "SoulSync finds it at $exe (restart a running play session to use it)."
