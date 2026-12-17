"""Which files a ROM scan opens (#2733, #2734, #2741, #2744).

A Batocera / RomM / EmulationStation folder holds far more than ROMs: an
SNES tree of 6,960 files had 890 ROM candidates and 6,070 pictures, videos,
manuals and metadata files, and every one was read and hashed. Worse, a
"[b]" in "Example [b]-thumb.png" made the picture a "bad dump".

One walk for every ROM scan (import preview and import, downloads, set
packs): it prunes media and NAS folders before going into them and skips
files that are never ROMs, without opening anything. A file with an
unknown extension is still scanned, so an oddly named dump isn't lost.
Users add their own folder names, globs and extensions (``scan_exclusions``
in Games settings). Nothing excluded is moved, deleted or counted.
"""

from __future__ import annotations

import fnmatch
import os
from collections.abc import Iterable, Iterator
from pathlib import Path

# folders a frontend or a NAS keeps beside the ROMs
EXCLUDED_DIRS = frozenset({
    "images", "image", "videos", "video", "manuals", "manual", "media", "snap", "snaps",
    "screenshots", "screenshot", "boxart", "boxarts", "covers", "cover", "marquees",
    "marquee", "wheel", "wheels", "titles", "fanart", "downloaded_images",
    "downloaded_videos", "downloaded_media", "thumbnails", "artwork",
    "@eadir", "#recycle", "#snapshot", "$recycle.bin", "system volume information",
    "lost+found",
})

# extensions no console's ROM ever uses (careful: .md is a Mega Drive ROM,
# .bin a disc track, .img a disc image, .dat a few systems' data)
EXCLUDED_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg", ".ico",
    ".mp4", ".mkv", ".avi", ".webm", ".mov", ".m4v", ".wmv", ".flv",
    ".mp3", ".ogg", ".flac", ".wav", ".m4a", ".opus",
    ".pdf", ".txt", ".nfo", ".xml", ".json", ".html", ".htm", ".doc", ".docx", ".rtf",
    ".db", ".ini", ".cfg", ".log", ".lnk", ".url", ".torrent", ".part", ".tmp",
    ".srm", ".sav", ".state", ".rtc", ".mcr", ".cht",
    ".rap", ".dkey", ".key",
    ".sfv", ".md5", ".sha1",
})


def _is_excluded_name(name: str) -> bool:
    low = name.lower()
    return (
        low.endswith("@synoeastream")
        or low.startswith("._")
        or low in {".ds_store", "thumbs.db", "desktop.ini"}
    )


def is_rom_candidate_name(name: str, extra_exts: Iterable[str] = ()) -> bool:
    """could a file of this name be a ROM, a disc or an archive of them"""
    if _is_excluded_name(name):
        return False
    ext = os.path.splitext(name)[1].lower()
    return ext not in EXCLUDED_EXTS and ext not in set(extra_exts)


def parse_exclusions(raw: str | Iterable[str] | None) -> tuple[set[str], set[str], list[str]]:
    """a user's exclusions -> (folder names, extensions, relative globs). an
    entry with a '/' or a wildcard is a glob, '.ext' an extension, else a
    folder name"""
    if raw is None:
        return set(), set(), []
    items = raw.replace("\n", ",").split(",") if isinstance(raw, str) else list(raw)
    dirs: set[str] = set()
    exts: set[str] = set()
    globs: list[str] = []
    for item in items:
        s = str(item).strip()
        if not s:
            continue
        if s.startswith(".") and "/" not in s and "*" not in s:
            exts.add(s.lower())
        elif "/" in s.rstrip("/") or any(c in s for c in "*?["):
            globs.append(s.lower())
        else:
            dirs.add(s.rstrip("/").lower())
    return dirs, exts, globs


def iter_rom_files(
    root: str | Path,
    exclusions: str | Iterable[str] | None = None,
    *,
    errors: list[str] | None = None,
) -> Iterator[Path]:
    """every file under ``root`` a ROM scan should open, sorted, pruning
    excluded folders before descending (a single file is yielded as is).
    ``errors`` collects the folders that couldn't be listed (permission,
    I/O, a stale network handle): without it they're skipped silently"""
    root = Path(root)
    if root.is_file():
        yield root
        return
    if not root.is_dir():
        return
    user_dirs, user_exts, user_globs = parse_exclusions(exclusions)
    found: list[Path] = []
    def onerror(err: OSError) -> None:
        if errors is not None:
            where = os.path.relpath(err.filename, root) if err.filename else "."
            errors.append(f"{where.replace(os.sep, '/')}: {err.strerror or err}")

    extracted: dict[Path, str] = {}
    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        dirnames[:] = [
            d for d in dirnames
            if d.lower() not in EXCLUDED_DIRS
            and d.lower() not in user_dirs
            and not d.startswith(".")
            and not any(fnmatch.fnmatch((rel_dir + d).lower(), g.rstrip("/")) for g in user_globs)
        ]
        # descend extracted games for add-ons only, regardless of folder name
        folder = Path(dirpath)
        mode = extracted.pop(folder, None)
        marker = None
        if not mode:
            names = {n.lower(): n for n in filenames}
            if "ps3_disc.sfb" in names:
                mode, marker = "ps3", names["ps3_disc.sfb"]
            elif "default.xex" in names:
                mode, marker = "xbox360", names["default.xex"]
            elif folder.name.lower() == "ps3_game" and "param.sfo" in names:
                mode, marker = "ps3", names["param.sfo"]
            elif folder.name.lower() == "usrdir" and "eboot.bin" in names:
                mode, marker = "ps3", names["eboot.bin"]
        if mode:
            extracted.update({folder / d: mode for d in dirnames})
        for name in filenames:
            if not is_rom_candidate_name(name, user_exts):
                continue
            rel = (rel_dir + name).lower()
            if any(fnmatch.fnmatch(rel, g) for g in user_globs):
                continue
            path = Path(dirpath) / name
            try:
                if not path.is_file():
                    continue
                if mode and name != marker:
                    if mode == "ps3" and not name.lower().endswith(".pkg"):
                        continue
                    if mode == "xbox360":
                        with path.open("rb") as fh:
                            if fh.read(4) not in (b"CON ", b"LIVE", b"PIRS"):
                                continue
                found.append(path)
            except OSError as err:  # a stale handle or an I/O error on one file
                if errors is not None:
                    errors.append(f"{(rel_dir + name)}: {err.strerror or err}")
    yield from sorted(found)
