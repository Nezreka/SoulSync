"""the smaller copies of the hand-written scripts and stylesheets.

`npm run build` writes them to static/dist/small (webui/scripts/small-static.mjs)
with the sum of the file each was made from. a copy is served in its file's
place only while that sum fits: a file edited since the build, or an older
build beside newer sources, is served as it is.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from typing import Dict, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("webui.small_static")

FOLDER = os.path.join("dist", "small")
KINDS = (".js", ".css")

_lock = threading.Lock()
#: small.json by its path: (mtime, sums)
_sums: Dict[str, Tuple[int, Dict[str, str]]] = {}
#: (file, mtime, size) -> whether the build's sum fits it
_fits: Dict[Tuple[str, int, int, str], bool] = {}


def _sums_of(static_folder: str) -> Dict[str, str]:
    path = os.path.join(static_folder, FOLDER, "small.json")
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return {}
    known = _sums.get(path)
    if known and known[0] == mtime:
        return known[1]
    try:
        with open(path, encoding="utf-8") as fh:
            sums = json.load(fh)
        if not isinstance(sums, dict):
            sums = {}
    except (OSError, ValueError) as exc:
        logger.debug("no small copies: %s", exc)
        sums = {}
    with _lock:
        _sums[path] = (mtime, sums)
        _fits.clear()
    return sums


def small_copy(static_folder: Optional[str], filename: str) -> Optional[str]:
    """the copy to send for this static file, or None for the file itself"""
    if not static_folder or not filename.endswith(KINDS):
        return None
    name = filename.replace("\\", "/")
    # a name with ".." or a doubled slash is never a key of the build's list
    wanted = _sums_of(static_folder).get(name)
    if not wanted:
        return None
    source = os.path.join(static_folder, *name.split("/"))
    copy = os.path.join(static_folder, FOLDER, *name.split("/"))
    try:
        st = os.stat(source)
        key = (source, st.st_mtime_ns, st.st_size, wanted)
        fits = _fits.get(key)
        if fits is None:
            with open(source, "rb") as fh:
                fits = hashlib.sha256(fh.read()).hexdigest() == wanted
            with _lock:
                _fits[key] = fits
        return copy if fits and os.path.isfile(copy) else None
    except OSError:
        return None


__all__ = ["small_copy"]
