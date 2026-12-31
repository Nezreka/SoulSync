"""packs the server the desktop app runs, and writes server.json, which says
what the app may accept (src/bundle.ts). three parts, so an update doesn't
bring everything again:

- python: a python of its own, the libraries, ffmpeg and deno. most of the
  size, and its key only changes when something in it does
- server: soulsync itself, new with every version
- pictures: the screensaver's art and the help's pictures, the same file for
  every system. the app fetches it when soulsync already runs

runs on the system it packs for, from a checkout with a built web ui:

    python desktop/scripts/build-server.py --version 3.8.0 --out desktop/build [--native native/wheels]

everything from outside is a fixed file with its checksum. for a newer one
change FILES, both the address and the sum. the libraries come in the versions
of requirements.txt and server-lock.txt.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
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
        # the two others have theirs in the archive
        "licence": ("https://raw.githubusercontent.com/FFmpeg/FFmpeg/n6.1.1/COPYING.GPLv3",
                    "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903"),
        "deno": (DENO.format("aarch64-apple-darwin"),
                 "ca251cc3a3e5372d6e3e45fe897f618b85b810996d23397d5c07c2581e7d0b85"),
    },
}

#: moves the key of the python part when how it's packed changes
PACKING = 1

LOCK = ROOT / "desktop" / "server-lock.txt"

#: big, and seldom different
PICTURES = ("webui/static/screensaver", "webui/static/docs")

#: what a running server has no use for. of the web ui's source it reads the
#: words and what the tvs' screensaver is made from (core/screensaver/roku_pack.py)
LEFT_OUT = re.compile(
    r"^(\.|desktop/|docs/|tests/|shots/|native/|webui/(tests|docs|scripts)/|webui/[^/]*\.(ts|json)$|webui/docs-preview\.html$)"
    r"|^webui/src/(?!i18n/locales/|routes/player/-ui/screensaver/)|^webui/src/.*\.test\.tsx?$"
    r"|^webui/static/(screensaver|docs)/"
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
        with fetch(files["licence"], cache).open("rb") as f:
            put(f, stage / "bin" / "ffmpeg-LICENSE.txt")
    (stage / "bin" / "ffmpeg-SOURCE.txt").write_text(
        "FFmpeg is free software under the GPL, a program of its own that SoulSync calls.\n"
        f"This copy: {files['ffmpeg'][0]}\nIts source: https://ffmpeg.org/download.html and the\n"
        "scripts of the project it was built by, at the address above.\n", encoding="utf-8")
    with zipfile.ZipFile(fetch(files["deno"], cache)) as z:
        put(z.open(f"deno{exe}"), stage / "bin" / f"deno{exe}", True)


def pip(python: Path, *what: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "PIP_"))}
    done = subprocess.run([str(python), "-m", "pip", "--disable-pip-version-check", *what], env=env, text=True,
                          stdout=subprocess.PIPE if what[0] == "freeze" else None)
    if done.returncode:
        raise SystemExit(f"pip {what[0]} ended with {done.returncode}")
    return done.stdout or ""


def libraries(python: Path) -> list[str]:
    add = ("install", "--no-cache-dir", "--no-compile")
    wanted = str(ROOT / "requirements.txt")
    try:
        pip(python, *add, "-r", wanted, "-c", str(LOCK))
    except SystemExit:
        say(f"{LOCK.name} doesn't fit requirements.txt any more: everything as new as it may be. write it again")
        pip(python, *add, "-r", wanted)
    # youtube changes faster than yt-dlp's releases: the image does the same
    pip(python, *add, "-U", "--pre", "yt-dlp[default]")
    return sorted(line for line in pip(python, "freeze").splitlines() if line)


def native_part(python: Path, wheels: Path, stage: Path) -> None:
    """beside web_server.py, not in python: it changes with soulsync"""
    pip(python, "install", "--no-index", "--find-links", str(wheels), "--no-deps", "--no-compile",
        "--target", str(stage / "soulsync"), "soulsync-native")
    subprocess.run([str(python), "-c", "import soulsync_native as n; assert n.API_VERSION == 1"], check=True,
                   cwd=stage / "soulsync")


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


def check(python: Path, soulsync: Path) -> None:
    for need in ("soulsync/web_server.py", "soulsync/webui/index.html", "soulsync/webui/track-detail-modal.html",
                 "soulsync/webui/static/dist/.vite/manifest.json", "soulsync/webui/src/i18n/locales/en",
                 "soulsync/webui/src/routes/player/-ui/screensaver/journey.ts", "soulsync/config/config.example.json"):
        if not (soulsync / need).exists():
            raise SystemExit(f"{need} isn't in the pack")
    long = max((p.relative_to(part).as_posix() for part in (python, soulsync) for p in part.rglob("*")), key=len)
    say(f"longest path: {len(long)}")
    if len(long) > LONGEST:
        raise SystemExit(f"too long for windows: {long}")
    for tool in ("ffmpeg", "ffprobe"):
        subprocess.run([shutil.which(tool, path=str(python / "bin")), "-hide_banner", "-version"], check=True,
                       stdout=subprocess.DEVNULL)
    subprocess.run([shutil.which("deno", path=str(python / "bin")), "--version"], check=True, stdout=subprocess.DEVNULL)


def plain(it: tarfile.TarInfo) -> tarfile.TarInfo:
    it.uid = it.gid = 0
    it.uname = it.gname = ""
    return it


def packed(folder: Path, file: Path) -> Path:
    """a tar, made small with zstd. node has it, on every system"""
    say(f"packing {file.name}")
    tar = file.with_suffix("")
    with tarfile.open(tar, "w") as t:
        for part in sorted(folder.iterdir()):
            t.add(part, arcname=part.name, filter=plain)
    if zstd := shutil.which("zstd"):
        subprocess.run([zstd, "-q", "-f", "-19", "--long=27", "-T0", str(tar), "-o", str(file)], check=True)
    else:
        subprocess.run([shutil.which("node") or "node", "-e", """
            const z = require('node:zlib'), fs = require('node:fs'), c = z.constants;
            require('node:stream').pipeline(fs.createReadStream(process.argv[1]),
              z.createZstdCompress({ params: { [c.ZSTD_c_compressionLevel]: 17, [c.ZSTD_c_windowLog]: 27 } }),
              fs.createWriteStream(process.argv[2]), (err) => { if (err) throw err; });
        """, str(tar), str(file)], check=True)
    tar.unlink()
    return file


def pictures(out: Path) -> Path:
    """byte for byte the same on every system: straight out of git, with the
    same dates, and not packed any smaller (pictures are already)"""
    made = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "archive", "HEAD", *PICTURES], cwd=ROOT, check=True,
                          capture_output=True).stdout
    file = out / "pictures.tar"
    with tarfile.open(fileobj=io.BytesIO(made)) as git, tarfile.open(file, "w", format=tarfile.GNU_FORMAT) as t:
        for it in sorted((it for it in git if it.isfile()), key=lambda it: it.name):
            clean = tarfile.TarInfo(it.name)
            clean.size, clean.mode, clean.mtime = it.size, 0o644, 1577836800
            t.addfile(clean, git.extractfile(it))
    return file


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--version", required=True)
    ask.add_argument("--out", type=Path, required=True)
    ask.add_argument("--native", type=Path, help="a folder with the wheel of native/")
    ask.add_argument("--url", default="https://github.com/Nezreka/SoulSync/releases/download/{version}/{file}")
    want = ask.parse_args()
    if not re.fullmatch(r"\w[\w.+-]*", want.version):
        raise SystemExit("that's no version")
    kind = target()
    if kind not in FILES:
        raise SystemExit(f"there's no server for {kind}")
    out = want.out.resolve()
    cache, base, server = out / "cache", out / "python", out / "server"
    cache.mkdir(parents=True, exist_ok=True)
    for stage in (base, server):
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir()

    with tarfile.open(fetch(FILES[kind]["python"], cache)) as t:
        t.extractall(base, filter="tar")
    python = base / "python" / ("python.exe" if sys.platform == "win32" else "bin/python3")
    have = libraries(python)
    slim(base)
    tools(FILES[kind], cache, base)
    code(server)
    if want.native:
        native_part(python, want.native.resolve(), server)
    # compiled now, once: the folders aren't written to later. the hash kind,
    # so what tar does to the dates doesn't matter
    subprocess.run([str(python), "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    str(base / "python"), str(server / "soulsync")], stdout=subprocess.DEVNULL, check=False)
    check(base, server)

    # soulsync keeps yt-dlp new by itself (core/ytdlp_update.py), so a newer
    # one is no reason to fetch all of this again
    same = [line for line in have if not re.match(r"yt[-_]dlp", line, re.I)]
    (out / "libraries.txt").write_text("\n".join(have) + "\n", encoding="utf-8")
    key = hashlib.sha256(json.dumps([PACKING, FILES[kind], same]).encode()).hexdigest()[:12]

    def told(name: str, key: str, file: Path, **more) -> dict:
        return {"name": name, "key": key, "file": file.name, "url": want.url.format(version=want.version, file=file.name),
                "sha256": sha256(file), "size": file.stat().st_size, **more}

    parts = [told("python", key, packed(base, out / f"SoulSync-python-{key}-{kind}.tar.zst"))]
    file = packed(server, out / f"SoulSync-server-{want.version}-{kind}.tar.zst")
    parts.append(told("soulsync", f"{want.version}-{sha256(file)[:8]}", file))
    file = pictures(out)
    key = sha256(file)[:12]
    file = file.replace(out / f"SoulSync-pictures-{key}.tar")
    parts.append(told("pictures", key, file, links=list(PICTURES)))
    (out / "server.json").write_text(json.dumps({"version": want.version, "parts": parts}, indent=2) + "\n", encoding="utf-8")
    for it in parts:
        say(f"{it['size'] / 1e6:.0f} MB {it['file']}")


if __name__ == "__main__":
    main()
