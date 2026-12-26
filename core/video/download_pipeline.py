"""Pure helpers for the video download pipeline: locate a finished file in the
download dir and work out where it should move to.

slskd writes a completed download somewhere under the shared download folder (it
mirrors the remote folder structure), so we locate the file by basename. Kept pure
(filesystem access is injected) so it's unit-tested without touching disk.

Isolated: stdlib only; no music imports.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable


def basename_of(path: Any) -> str:
    """Final path segment, handling both / and \\ separators (slskd uses Windows-style)."""
    return str(path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


# slskd saves a file whose name is already taken as ``<stem>_<ticks><ext>``
# (core.downloads.file_finder strips the same suffix on the music side).
_SLSKD_DEDUP_SUFFIX = re.compile(r"_\d{10,}(?=\.[^./]+$)")


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def find_completed_file(download_dir: str, filename: str, lister: Callable,
                        mtime: Callable[[str], float] = _mtime,
                        size: Callable[[str], int] | None = None) -> str | None:
    """Find the downloaded file on disk by basename. ``lister(dir)`` yields candidate
    full paths (injected: os.walk-based in the monitor, a list in tests).

    A copy slskd renamed because the name was taken (``movie_639…mkv``) counts as
    a match: looking only for the exact name never found it, so the download
    looked lost, was searched for again and left another copy behind. With
    several matches, one under the remote folder wins, then the newest (the
    transfer that just finished), then the largest. Music quarantine and
    slskd's incomplete folder are never a match."""
    base = basename_of(filename)
    if not base or not download_dir:
        return None
    matches = [p for p in lister(download_dir)
               if "/ss_quarantine/" not in str(p).replace("\\", "/")
               and base in (basename_of(p), _SLSKD_DEDUP_SUFFIX.sub("", basename_of(p), count=1))]
    # slskd keeps a transfer in progress (or one cut off) under an
    # "incomplete" folder, often inside the downloads folder: a leftover there
    # is never the finished file, however its path reads
    matches = [p for p in matches if not _in_incomplete_dir(p, download_dir)]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    size = size or _size_or_zero
    remote_dir = basename_of(str(filename).replace("\\", "/").rsplit("/", 1)[0]) \
        if "/" in str(filename).replace("\\", "/") else ""

    def rank(p):
        parent = basename_of(str(p).replace("\\", "/").rsplit("/", 1)[0])
        return (bool(remote_dir) and parent == remote_dir, mtime(p), size(p))
    return max(matches, key=rank)


def _size_or_zero(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _in_incomplete_dir(path: str, download_dir: str) -> bool:
    """True when ``path`` sits in a folder named incomplete below the downloads
    folder (slskd's in-progress area)"""
    try:
        rel = os.path.relpath(str(path), str(download_dir))
    except ValueError:
        return False
    parts = [x.casefold() for x in re.split(r"[\\/]+", rel) if x]
    return "incomplete" in parts[:-1]


def dest_path_for(target_dir: str, src_path: str) -> str:
    """Where a finished file moves to inside its library folder (flat, by basename)."""
    return os.path.join(str(target_dir or ""), basename_of(src_path))


def tv_root_for(series_type: Any, tv_root: Any, anime_root: Any) -> str:
    """The TV library folder for a show of this series type: the anime folder
    for an anime show when one is set, else the TV folder. An empty anime
    folder means the setting is off and every show goes to the TV folder,
    exactly as before it existed. Pure."""
    anime = str(anime_root or "").strip()
    if anime and str(series_type or "").strip().lower() == "anime":
        return anime
    return str(tv_root or "")


def target_dir_for(kind: str, paths: dict, series_type: Any = None,
                   library: Any = None) -> str:
    """Pick the library folder for a download's kind. ``paths`` = the config dict
    (library_roots.output_paths: movies/tv/anime/youtube, and the 4K folders,
    '' while switched off). ``series_type`` is the show's effective type
    (standard / daily / anime); TV downloads of an anime show go to
    ``anime_path`` when it is set (see ``tv_root_for``). ``library`` is the
    title's quality profile's choice: '4k' files into that kind's 4K library
    when it's on, else the main one. Anime keeps its own folders either way:
    the Anime 4K one by quality when it's on, else the anime folder."""
    paths = paths or {}
    k = str(kind or "").lower()
    four_k = str(library or "").strip().lower() == "4k"
    if k == "movie":
        if four_k and paths.get("movies_4k_path"):
            return paths["movies_4k_path"]
        return paths.get("movies_path") or ""
    if k in ("show", "tv", "episode", "season", "series"):
        anime = str(paths.get("anime_path") or "").strip()
        if anime and str(series_type or "").strip().lower() == "anime":
            if four_k and paths.get("anime_4k_path"):
                return paths["anime_4k_path"]
            return anime
        if four_k and paths.get("tv_4k_path"):
            return paths["tv_4k_path"]
        return tv_root_for(series_type, paths.get("tv_path"), paths.get("anime_path"))
    if k == "youtube":
        return paths.get("youtube_path") or ""
    return ""


__all__ = ["basename_of", "find_completed_file", "dest_path_for", "target_dir_for", "tv_root_for"]
