"""A server's copy of a movie whose file was moved away (#2663).

Moving a title's folder into another library leaves the media server with two
items until its trash is emptied: the new one, and the old one, still listing
the file at its old path. Each scan read both as owned, so the title showed
twice and the old library still claimed it.

After a scan, a movie row whose every file is gone from disk counts as no
copy at all, but only when that is certain and there is a real copy to fall
back on:

  * the file's path maps to a local one through the drive map (or is local
    already), under a library folder that is online right now (it lists, and
    holds something), and nothing is at that path;
  * another row of the same server, for the same TMDB id, has a file that is
    there.

Its file rows go and it is marked fileless. The row itself stays, with its
history and the person's choices, until the server lets go of it (a deep
scan prunes it then). A path that can't be mapped, or a folder that is
offline, says nothing, so an unplugged drive never loses a copy.
"""

from __future__ import annotations

import os
from typing import Dict, List

from utils.logging_config import get_logger

logger = get_logger("video.stale_copies")

PRESENT, GONE, UNKNOWN = "present", "gone", "unknown"


def _online(root: str, cache: Dict[str, bool]) -> bool:
    """a library folder that answers and holds something: an empty mount
    point is a drive that isn't there"""
    if root not in cache:
        try:
            with os.scandir(root) as entries:
                cache[root] = any(True for _ in entries)
        except OSError:
            cache[root] = False
    return cache[root]


def _local(stored: str, entries) -> str:
    from core.video import drive_map
    mapped = drive_map.map_path(entries, stored) if entries else None
    if mapped:
        return mapped
    text = str(stored or "")
    # a path of this machine's kind is the place itself; a server's windows
    # path seen from linux is not
    if os.path.isabs(text) and not (os.name != "nt" and len(text) > 1 and text[1] == ":"):
        return text
    return ""


def file_state(stored: str, roots: List[str], entries, cache: Dict[str, bool]) -> str:
    """PRESENT, GONE, or UNKNOWN when the place can't be told for sure"""
    from core.video.library_roots import containing_root
    local = _local(stored, entries)
    if not local:
        return UNKNOWN
    root = containing_root(local, roots)
    if not root or not _online(root, cache):
        return UNKNOWN
    return PRESENT if os.path.exists(local) else GONE


def stale_movies(db, server_source: str, *, roots=None, entries=None) -> List[int]:
    """this server's movie rows that are left-behind copies (see the module doc)"""
    if not server_source or server_source == "soulsync":
        return []
    rows = db.movie_files_sharing_tmdb(server_source)
    if not rows:
        return []
    if roots is None:
        from core.video.path_resolver import video_base_dirs
        roots = video_base_dirs(db)
    if entries is None:
        from core.video import drive_map
        entries = drive_map.load(db)
    cache: Dict[str, bool] = {}
    groups: Dict[int, Dict[int, List[str]]] = {}
    for r in rows:
        state = file_state(r["relative_path"], roots, entries, cache)
        groups.setdefault(r["tmdb_id"], {}).setdefault(r["movie_id"], []).append(state)
    stale: List[int] = []
    for movies in groups.values():
        real = {mid for mid, states in movies.items() if PRESENT in states}
        if not real:
            continue
        stale += [mid for mid, states in movies.items()
                  if mid not in real and states and all(s == GONE for s in states)]
    return sorted(stale)


def forget_stale_movies(db, server_source: str) -> int:
    """mark the left-behind copies fileless. how many rows changed"""
    ids = stale_movies(db, server_source)
    if not ids:
        return 0
    n = db.forget_movie_files(ids)
    logger.info("video scan: %d movie row(s) of %s only list files moved away; "
                "counted as no copy until the server lets go of them", n, server_source)
    return n
