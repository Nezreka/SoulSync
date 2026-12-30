"""What a killed server left in the temp folder.

a cast, a conversion for a browser, a game and a few jobs each work in a temp
folder of their own and remove it when they're done. a server that was killed
never gets that far, and nothing looked there again: a movie's segments or an
unpacked game stayed on the disk for good.

one goes when nothing in it changed for half a day and no running program was
started with it. a second SoulSync on the same computer keeps the folder it is
working in.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import List, Optional, Set

from core import child_processes
from utils.logging_config import get_logger

logger = get_logger("temp_leftovers")

MIN_AGE_S = 12 * 3600
FIRST_S, EVERY_S = 300, 6 * 3600

# by their prefix, and the eight characters tempfile adds to it. the caches that
# are meant to stay (segments, trailers, compiled kernels) aren't here
_OURS = re.compile(
    r"(?:ss_cast_hls_|soulsync_hls_[\w-]{1,12}_|soulsync-whisper-vocals-|soulsync-m4b-|soulsync-autosync-|"
    r"soulsync-subarc-|soulsync_chd_verify_|soulsync_7z_(?:(?:file|scan)_)?|soulsync_sheet_|soulsync_chdman_dl_|ss_games_set_|"
    r"ss_gputest_|ss_gpulook_|ss-ml-|sample_render_)[a-z0-9_]{8}")
VOD_FOLDER = "soulsync_hls_vod"         # core/player/hls_vod.py: a folder of them
_VOD = re.compile(r"hls_[0-9a-f]{12}")


def _folders(root: Path, name: re.Pattern) -> List[Path]:
    """the folders in ``root`` with such a name. never a link, and on a shared
    computer never somebody else's"""
    out = []
    try:
        with os.scandir(root) as entries:
            for e in entries:
                if not name.fullmatch(e.name) or e.is_symlink() or not e.is_dir(follow_symlinks=False):
                    continue
                if hasattr(os, "getuid") and e.stat(follow_symlinks=False).st_uid != os.getuid():
                    continue
                out.append(Path(e.path))
    except OSError:
        logger.debug("couldn't look in %s", root, exc_info=True)
    return out


def _last_change(folder: Path) -> float:
    newest = folder.stat().st_mtime
    for here, _dirs, files in os.walk(folder):
        for name in files:
            try:
                newest = max(newest, os.stat(os.path.join(here, name), follow_symlinks=False).st_mtime)
            except OSError:
                continue
    return newest


def _in_use(names: Set[str]) -> Set[str]:
    """those a running program was started with: ffmpeg and the game host get
    their folder on the command line. all of them when that can't be seen"""
    try:
        import psutil
        lines = [" ".join(p.info.get("cmdline") or []) for p in psutil.process_iter(["cmdline"])]
    except Exception:  # noqa: BLE001 - not knowing is a reason to leave them
        logger.debug("couldn't list the running programs", exc_info=True)
        return set(names)
    return {n for n in names if any(n in line for line in lines)}


def sweep(root: Optional[str] = None, *, min_age_s: float = MIN_AGE_S, now: Optional[float] = None) -> int:
    """remove them; returns how many went"""
    base = Path(root or tempfile.gettempdir())
    now = time.time() if now is None else now
    old = []
    for folder in _folders(base, _OURS) + _folders(base / VOD_FOLDER, _VOD):
        try:
            if now - _last_change(folder) >= min_age_s:
                old.append(folder)
        except OSError:
            continue            # gone while we looked
    if not old:
        return 0
    busy = _in_use({f.name for f in old})
    gone = 0
    for folder in old:
        if folder.name in busy:
            continue
        shutil.rmtree(folder, ignore_errors=True)
        gone += not folder.exists()
    if gone:
        logger.info("removed %d folder(s) a stopped server left in %s", gone, base)
    return gone


def start() -> None:
    """a look soon after the start, then four times a day: right after a crash
    they're still too young to tell"""
    def loop() -> None:
        wait = FIRST_S
        while True:
            time.sleep(wait)
            wait = EVERY_S
            # a server that was still going down while this one started
            child_processes.end_leftovers()
            try:
                sweep()
            except Exception:  # noqa: BLE001 - the next look tries again
                logger.debug("looking for old temp folders failed", exc_info=True)

    threading.Thread(target=loop, name="temp-leftovers", daemon=True).start()
