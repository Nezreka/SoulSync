"""A song's file sent from the browser, for "Use a file I have".

it arrives in pieces (a proxy in front of a docker install often refuses a big
body) and waits in its own folder beside the database until it's linked or the
window closes. not in the import folder: the import watcher would take it from
there and file it by itself.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from typing import Any, Dict, Optional

from core.library2.use_my_file import AUDIO_EXTENSIONS, UseFileError
from utils.logging_config import get_logger

logger = get_logger("library2.own_file_upload")

MAX_BYTES = 1024 * 1024 * 1024
# left on the disk when the file is in, sqlite lives on the same one
KEEP_FREE = 512 * 1024 * 1024
# a closed tab says nothing, so whatever nobody touched for this long goes
FORGET_AFTER = 6 * 3600

_ID = re.compile(r"^[0-9a-f]{16,64}$")
_PART = "arriving.part"


def folder() -> str:
    from core.data_dir import data_path
    return data_path("own_files")


def _place(upload: Any) -> str:
    if not isinstance(upload, str) or not _ID.match(upload):
        raise UseFileError("That upload isn't known", 400)
    return os.path.join(folder(), upload)


def _file_name(name: Any) -> str:
    """the file's own name, safe on any disk. only the ending decides anything"""
    base = re.split(r"[\\/]", str(name or ""))[-1]
    stem, ext = os.path.splitext(base)
    if ext.lower() not in AUDIO_EXTENSIONS:
        raise UseFileError("That isn't an audio file", 400)
    stem = re.sub(r'[<>:"|?*\x00-\x1f]', "_", stem).strip(". ")
    # 255 bytes is all a name may have on linux
    stem = stem.encode("utf-8")[:180].decode("utf-8", "ignore").strip(". ")
    return f"song {stem}".strip() + ext.lower()


def _whole(value: Any) -> Optional[int]:
    text = str(value if value is not None else "")
    return int(text) if text.isascii() and text.isdigit() else None


def take_piece(upload: Any, *, name: Any, size: Any, offset: Any, piece: Any) -> Dict[str, Any]:
    """one piece, written where it belongs. sending a piece again (the answer
    got lost) writes over the first try instead of growing the file"""
    place, file_name = _place(upload), _file_name(name)
    size, offset = _whole(size), _whole(offset)
    if not size or offset is None or offset >= size:
        raise UseFileError("That piece doesn't fit the file", 400)
    if size > MAX_BYTES:
        raise UseFileError("That file is over 1 GB", 413)
    if offset == 0:
        forget_old()
        os.makedirs(place, exist_ok=True)
        free = shutil.disk_usage(place).free
        if free < size + KEEP_FREE:
            forget(upload)
            raise UseFileError("There isn't enough room on the server's disk for that file", 507)
    part = os.path.join(place, _PART)
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if offset > have or (offset and not os.path.isfile(part)):
        raise UseFileError("A piece of that file is missing, send it again", 409)
    with open(part, "r+b" if have else "wb") as handle:
        handle.seek(offset)
        handle.truncate()
        piece.save(handle)
        now = handle.tell()
    if now > size:
        forget(upload)
        raise UseFileError("That piece doesn't fit the file", 400)
    if now < size:
        return {"success": True, "received": now, "done": False}
    os.replace(part, os.path.join(place, file_name))
    return {"success": True, "received": now, "done": True}


def path_of(upload: Any) -> str:
    """the whole file behind an upload"""
    place = _place(upload)
    try:
        names = [n for n in os.listdir(place) if n != _PART]
    except OSError:
        names = []
    if len(names) != 1:
        raise UseFileError("That file isn't here any more, choose it again", 404)
    return os.path.join(place, names[0])


def forget(upload: Any) -> None:
    place = _place(upload)
    if os.path.isdir(place):
        shutil.rmtree(place, ignore_errors=True)


def forget_old(now: Optional[float] = None) -> int:
    """uploads whose window was never closed properly"""
    before = (time.time() if now is None else now) - FORGET_AFTER
    gone = 0
    try:
        entries = list(os.scandir(folder()))
    except OSError:
        return 0
    for entry in entries:
        try:
            if not _ID.match(entry.name) or not entry.is_dir(follow_symlinks=False):
                continue
            times = [entry.stat().st_mtime] + [f.stat().st_mtime for f in os.scandir(entry.path)]
        except OSError:
            continue
        if max(times) < before:
            shutil.rmtree(entry.path, ignore_errors=True)
            gone += 1
    return gone


__all__ = ["folder", "forget", "forget_old", "path_of", "take_piece"]
