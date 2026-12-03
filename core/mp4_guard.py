"""Never write tags into a fragmented MP4 as it is.

A streamed download saved as it came (Tidal's AAC, some other sources) is a
fragmented MP4: its audio sits in moof/mdat fragments that point at byte
offsets in the file. Writing tags grows the header and shifts every byte
after it, and mutagen fixes the offsets a plain MP4 uses (stco/co64) but not
a fragment's. The file can stop playing.

Downloads are already remuxed into a plain MP4 before tagging
(core/downloads/mp4_remux.py). This covers every other writer (a re-tag,
lyrics, ReplayGain, album consistency, a file that was in the library
before): ``MP4.save`` on a fragmented file remuxes it into a plain MP4 first
(the stream copy keeps the audio; the writer's own tags are then saved onto
it), and when that can't be done the write is refused and the file left
exactly as it was.
"""

from __future__ import annotations

import struct
import threading
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("mp4_guard")

_installed = False
_lock = threading.Lock()


class FragmentedMP4(Exception):
    """a fragmented MP4 that couldn't be made plain, so its tags weren't written"""


def is_fragmented(path: Any) -> bool:
    """an MP4 with a top-level moof box (read from the box headers only)"""
    try:
        with open(str(path), "rb") as fh:
            size_total = fh.seek(0, 2)
            pos = 0
            for _ in range(10_000):
                if pos + 8 > size_total:
                    return False
                fh.seek(pos)
                head = fh.read(8)
                if len(head) < 8:
                    return False
                size, kind = struct.unpack(">I4s", head)
                if kind == b"moof":
                    return True
                if size == 1:          # 64-bit size follows
                    big = fh.read(8)
                    if len(big) < 8:
                        return False
                    size = struct.unpack(">Q", big)[0]
                elif size == 0:        # runs to the end of the file
                    return False
                if size < 8:
                    return False
                pos += size
    except OSError:
        return False
    return False


def _ffmpeg() -> Optional[str]:
    try:
        from core.podcast_post_processor import find_ffmpeg_binary
        return find_ffmpeg_binary()
    except Exception:  # noqa: BLE001
        return None


def install() -> None:
    """wrap mutagen's MP4.save once (idempotent)"""
    global _installed
    with _lock:
        if _installed:
            return
        try:
            from mutagen.mp4 import MP4
        except Exception:  # noqa: BLE001 - no mutagen, nothing to guard
            return
        original = MP4.save

        def save(self, *args, **kwargs):
            target = args[0] if args else kwargs.get("filething") or kwargs.get("filename") or self.filename
            path = getattr(target, "name", target)
            if path and is_fragmented(path):
                from core.downloads.mp4_remux import remux_to_plain_mp4
                if not remux_to_plain_mp4(path, _ffmpeg()):
                    logger.warning("not writing tags into %s: it's a fragmented MP4 and couldn't be made "
                                   "plain (writing could break its audio)", path)
                    raise FragmentedMP4(f"{path} is a fragmented MP4; its tags weren't written")
                logger.info("made %s a plain MP4 before writing its tags", path)
            return original(self, *args, **kwargs)

        save.__wrapped__ = original  # type: ignore[attr-defined]
        MP4.save = save
        _installed = True
