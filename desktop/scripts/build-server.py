"""packs the server the desktop app runs: a python of its own, the libraries,
ffmpeg, deno and soulsync itself, as one tar.gz, and server.json that says
what the app may accept (src/bundle.ts).

runs on the system it packs for, from a checkout with a built web ui:

    python desktop/scripts/build-server.py --version 3.7.6 --out desktop/build [--native native/wheels]

everything from outside is a fixed file with its checksum. for a newer one
change FILES, both the address and the sum.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PYTHON = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18+20261215-{}-install_only_stripped.tar.gz"
FFMPEG = "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-{}"
FFMPEG_MAC = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/{}-darwin-{}.gz"
DENO = "https://github.com/denoland/deno/releases/download/v2.9.10/deno-{}.zip"

FILES = {
    "win-x64": {
        "python": (PYTHON.format("x86_64-pc-windows-msvc"),
                   "6d08094757f2f7a0dc7bd6f64bdbd4cab2210c4ba203344cd496b1d506c0379e"),
        "ffmpeg": (FFMPEG.format("win64-gpl-shared-8.1.zip"),
                   "c857d67074b27ebbe31f22aaffea840dbf471d199c141b7fa89f1f18c28c4022"),
        "deno": (DENO.format("x86_64-pc-windows-msvc"),
                 "a450f28de01bcad49005eb4a1963883e871c19a0a1f642292882e5d079f3482d"),
    },
    "linux-x64": {
        "python": (PYTHON.format("x86_64-unknown-linux-gnu"),
                   "5f30d27b1b62ad31d6a229d8da25a8d331fecde5ee64f8aef0ed53be0dadd0a3"),
        "ffmpeg": (FFMPEG.format("linux64-gpl-shared-8.1.tar.xz"),
                   "e74164b65c9ea1487ace76af2c1ff7b3b1476bd4d62bd584b0fd986e0a8f3222"),
        "deno": (DENO.format("x86_64-unknown-linux-gnu"),
                 "8ce63c0f2940d01c56d01c24669876398f2308ace98791f0648e882e09cb2b63"),
    },
    "mac-arm64": {
        "python": (PYTHON.format("aarch64-apple-darwin"),
                   "4532afc17efb9c01267f8ff8e691b5cbd7479e5dfa77c8987043c8d6124af2c8"),
        "ffmpeg": (FFMPEG_MAC.format("ffmpeg", "arm64"),
                   "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa"),
        "ffprobe": (FFMPEG_MAC.format("ffprobe", "arm64"),
                    "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be"),
        "deno": (DENO.format("aarch64-apple-darwin"),
                 "ca251cc3a3e5372d6e3e45fe897f618b85b810996d23397d5c07c2581e7d0b85"),
    },
}

#: what a running server has no use for
LEFT_OUT = re.compile(
    r"^(\.|desktop/|docs/|tests/|shots/|native/|webui/(tests|docs|scripts)/|webui/[^/]*\.(ts|json)$|webui/docs-preview\.html$)"
    r"|^webui/src/.*(\.test\.tsx?|/__fixtures__/.*|/fixtures/.*)$"
    r"|^(Dockerfile|docker-compose\.yml|entrypoint\.sh|dev\.(py|sh)|requirements-dev\.txt|pyproject\.toml)$"
    r"|^(README|SETTINGS_PORT|pr|pr discord)\.md$")

#: a path in the pack may be this long: windows stops at 260, and the app's
#: folder in somebody's profile comes before it
LONGEST = 185


def target() -> str:
    system = {"win32": "win", "darwin": "mac"}.get(sys.platform, "linux")
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    return f"{system}-{arch}"


def say(text: str) -> None:
    print(f"· {text}", flush=True)


def fetch(what: tuple[str, str], cache: Path) -> Path:
    url, sha = what
    file = cache / f"{sha[:12]}-{url.rsplit('/', 1)[1]}"
    if not file.exists():
        say(f"fetching {url.rsplit('/', 1)[1]}")
        half = file.with_suffix(file.suffix + ".half")
        with urllib.request.urlopen(url, timeout=120) as res, half.open("wb") as out:  # noqa: S310 - fixed https addresses
            shutil.copyfileobj(res, out, 1 << 20)
        half.replace(file)
    got = sha256(file)
    if got != sha:
        file.unlink()
        raise SystemExit(f"{file.name} has the sum {got}, not {sha}")
    return file


def sha256(file: Path) -> str:
    total = hashlib.sha256()
    with file.open("rb") as f:
        while block := f.read(1 << 20):
            total.update(block)
    return total.hexdigest()


def put(source, to: Path, runs: bool = False) -> None:
    to.parent.mkdir(parents=True, exist_ok=True)
    with to.open("wb") as out:
        shutil.copyfileobj(source, out, 1 << 20)
    if runs:
        to.chmod(0o755)


def tools(files: dict, cache: Path, stage: Path) -> None:
    exe = ".exe" if sys.platform == "win32" else ""
    ffmpeg = fetch(files["ffmpeg"], cache)
    if ffmpeg.suffix == ".zip":
        with zipfile.ZipFile(ffmpeg) as z:
            for name in z.namelist():
                last = name.rsplit("/", 1)[-1]
                if re.search(r"/bin/(ffmpeg\.exe|ffprobe\.exe|[\w.-]+\.dll)$", name):
                    put(z.open(name), stage / "bin" / last)
                elif last == "LICENSE.txt":
                    put(z.open(name), stage / "bin" / "ffmpeg-LICENSE.txt")
    elif ffmpeg.name.endswith(".tar.xz"):
        # bin/ffmpeg finds its libraries in ../lib
        with tarfile.open(ffmpeg) as t:
            for it in t:
                last = it.name.rsplit("/", 1)[-1]
                if it.isfile() and re.search(r"/bin/(ffmpeg|ffprobe)$", it.name):
                    put(t.extractfile(it), stage / "bin" / last, True)
                elif it.isfile() and last == "LICENSE.txt":
                    put(t.extractfile(it), stage / "bin" / "ffmpeg-LICENSE.txt")
                elif re.search(r"/lib/lib\w+\.so(\.\d+)*$", it.name):
                    to = stage / "lib" / last
                    to.parent.mkdir(parents=True, exist_ok=True)
                    if it.issym():
                        to.symlink_to(it.linkname)
                    elif it.isfile():
                        put(t.extractfile(it), to, True)
    else:
        for name in ("ffmpeg", "ffprobe"):
            with gzip.open(fetch(files[name], cache)) as f:
                put(f, stage / "bin" / name, True)
    (stage / "bin" / "ffmpeg-SOURCE.txt").write_text(
        "FFmpeg is free software under the GPL, a program of its own that SoulSync calls.\n"
        f"This copy: {files['ffmpeg'][0]}\nIts source: https://ffmpeg.org/download.html and the\n"
        "scripts of the project it was built by, at the address above.\n", encoding="utf-8")
    with zipfile.ZipFile(fetch(files["deno"], cache)) as z:
        put(z.open(f"deno{exe}"), stage / "bin" / f"deno{exe}", True)


def libraries(python: Path, native: Path | None) -> None:
    pip = [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-compile"]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "PIP_"))}
    subprocess.run([*pip, "-r", str(ROOT / "requirements.txt")], check=True, env=env)
    # youtube changes faster than yt-dlp's releases: the image does the same
    subprocess.run([*pip, "-U", "--pre", "yt-dlp[default]"], check=True, env=env)
    if native:
        subprocess.run([*pip, "--no-index", "--find-links", str(native), "soulsync-native"], check=True, env=env)
        subprocess.run([str(python), "-c", "import soulsync_native as n; assert n.API_VERSION == 1"], check=True, env=env)


def slim(stage: Path) -> None:
    """their own test suites are a third of numpy, scipy and scikit-learn"""
    gone = 0
    for packages in stage.glob("python/**/site-packages"):
        for name in ("numpy", "scipy", "sklearn", "numba", "llvmlite", "joblib", "pandas"):
            for folder in [p for p in (packages / name).rglob("tests") if p.is_dir()]:
                gone += sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
                shutil.rmtree(folder)
    say(f"left {gone >> 20} MB of test suites out")


def code(stage: Path) -> None:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True).stdout
    names = [n for n in listed.decode().split("\0") if n and not LEFT_OUT.search(n)]
    built = ROOT / "webui" / "static" / "dist"
    if not (built / ".vite" / "manifest.json").exists():
        raise SystemExit("build the web ui first: npm ci && npm run build in webui/")
    names += [p.relative_to(ROOT).as_posix() for p in built.rglob("*") if p.is_file()]
    for name in names:
        to = stage / "soulsync" / name
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, to)
    say(f"{len(names)} files of soulsync")


def check(stage: Path) -> None:
    for need in ("soulsync/web_server.py", "soulsync/webui/index.html", "soulsync/webui/track-detail-modal.html",
                 "soulsync/webui/static/dist/.vite/manifest.json", "soulsync/webui/src/i18n/locales/en", "soulsync/config/config.example.json"):
        if not (stage / need).exists():
            raise SystemExit(f"{need} isn't in the pack")
    long = max((p.relative_to(stage).as_posix() for p in stage.rglob("*")), key=len)
    say(f"longest path: {len(long)}")
    if len(long) > LONGEST:
        raise SystemExit(f"too long for windows: {long}")
    for tool in ("ffmpeg", "ffprobe"):
        subprocess.run([shutil.which(tool, path=str(stage / "bin")), "-hide_banner", "-version"], check=True,
                       stdout=subprocess.DEVNULL)
    subprocess.run([shutil.which("deno", path=str(stage / "bin")), "--version"], check=True, stdout=subprocess.DEVNULL)


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__)
    ask.add_argument("--version", required=True)
    ask.add_argument("--out", type=Path, required=True)
    ask.add_argument("--native", type=Path, help="a folder with the wheel of native/")
    ask.add_argument("--url", default="https://github.com/Nezreka/SoulSync/releases/download/{version}/{file}")
    want = ask.parse_args()
    if not re.fullmatch(r"[\w.+-]+", want.version):
        raise SystemExit("that's no version")
    kind = target()
    if kind not in FILES:
        raise SystemExit(f"there's no server for {kind}")
    out = want.out.resolve()
    cache, stage = out / "cache", out / "server"
    cache.mkdir(parents=True, exist_ok=True)
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    with tarfile.open(fetch(FILES[kind]["python"], cache)) as t:
        t.extractall(stage, filter="tar")
    python = stage / "python" / ("python.exe" if sys.platform == "win32" else "bin/python3")
    libraries(python, want.native.resolve() if want.native else None)
    slim(stage)
    code(stage)
    tools(FILES[kind], cache, stage)
    # compiled now, once: the folder isn't written to later. the hash kind, so
    # what tar does to the dates doesn't matter
    subprocess.run([str(python), "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    str(stage / "python"), str(stage / "soulsync")], stdout=subprocess.DEVNULL, check=False)
    check(stage)
    file = out / f"SoulSync-server-{want.version}-{kind}.tar.gz"
    say(f"packing {file.name}")

    def plain(it: tarfile.TarInfo) -> tarfile.TarInfo:
        it.uid = it.gid = 0
        it.uname = it.gname = ""
        return it
    with tarfile.open(file, "w:gz", compresslevel=6) as t:
        for part in sorted(stage.iterdir()):
            t.add(part, arcname=part.name, filter=plain)
    said = {"version": want.version, "file": file.name, "url": want.url.format(version=want.version, file=file.name),
            "sha256": sha256(file), "size": file.stat().st_size}
    (out / "server.json").write_text(json.dumps(said, indent=2) + "\n", encoding="utf-8")
    say(f"{said['size'] >> 20} MB, {sum(p.stat().st_size for p in stage.rglob('*') if p.is_file()) >> 20} MB unpacked")


if __name__ == "__main__":
    main()
