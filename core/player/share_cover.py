"""the picture a playlist goes out with on its link: the one you gave it, the
one its service has, or four of its songs' covers. it leaves as a small jpeg
made here, so nothing but the picture does."""

from __future__ import annotations

import hashlib
import io
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, List, Mapping, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.share_cover")

SIDE = 640
MOST_BYTES = 15 * 1024 * 1024
MOST_PIXELS = 40_000_000
KEEP = 48
AGAIN_AFTER = 600.0             # one that couldn't be made is tried again then

_OWN = re.compile(r"^/api/user-playlists/(\d+)/cover(?:[?#]|$)")
_THEIRS = re.compile(r"^/api/playlist-covers/([0-9a-f]{32})(?:[?#]|$)")

_made: "OrderedDict[str, Tuple[float, Optional[bytes]]]" = OrderedDict()
_lock = threading.Lock()
_making = threading.Semaphore(2)


def _sources(playlist: Mapping[str, Any]) -> List[str]:
    """where its picture comes from: one address, or four of its songs'"""
    own = str(playlist.get("image_url") or "").strip()
    if own:
        return [own]
    from core.playlists.user_playlists import _cover_tiles
    tiles = _cover_tiles(playlist.get("cover_tiles"))
    return tiles[:4] if len(tiles) >= 4 else tiles[:1]


def stamp(playlist: Optional[Mapping[str, Any]]) -> Optional[str]:
    """changes when the picture does. None: it has none"""
    sources = _sources(playlist) if playlist else []
    if not sources:
        return None
    return hashlib.sha256("\n".join(sources).encode("utf-8")).hexdigest()[:12]


def _raw(address: str) -> Optional[bytes]:
    path: Optional[Path] = None
    own, theirs = _OWN.match(address), _THEIRS.match(address)
    if own:
        from core.playlists.user_playlists import cover_path
        path = Path(cover_path(int(own[1]), mkdir=False))
    elif theirs:
        from core.player import shared_covers
        path = shared_covers.kept(theirs[1])
    else:
        from core.image_cache import cache_key_of, get_image_cache
        key = cache_key_of(address)
        if key:
            path = get_image_cache().get(key).path
        elif address.startswith(("http://", "https://")):
            path = get_image_cache().get_url(address).path
        else:
            from core.metadata.artwork import _fetch_art_bytes
            return _fetch_art_bytes(address)[0]
    if path is None or not path.is_file() or path.stat().st_size > MOST_BYTES:
        return None
    return path.read_bytes()


def jpeg(raws: List[bytes], side: int = SIDE) -> Optional[bytes]:
    """one picture, or four as quarters, as one square jpeg. None when none
    of them is a picture"""
    from PIL import Image, ImageOps
    found = []
    for raw in raws:
        try:
            with Image.open(io.BytesIO(raw)) as opened:
                if opened.width * opened.height > MOST_PIXELS:
                    continue
                found.append(ImageOps.exif_transpose(opened).convert("RGB"))
        except Exception:  # noqa: BLE001 - not a picture is no picture
            continue
    if not found:
        return None
    if len(found) < 4:
        whole = ImageOps.fit(found[0], (side, side), method=Image.LANCZOS)
    else:
        half = side // 2
        whole = Image.new("RGB", (side, side))
        for n, img in enumerate(found[:4]):
            whole.paste(ImageOps.fit(img, (half, half), method=Image.LANCZOS), ((n % 2) * half, (n // 2) * half))
    out = io.BytesIO()
    whole.save(out, "JPEG", quality=86, optimize=True)
    return out.getvalue()


def _make(playlist: Mapping[str, Any]) -> Optional[bytes]:
    raws = []
    for address in _sources(playlist):
        try:
            raw = _raw(address)
        except Exception:  # noqa: BLE001 - one that can't be had is left out
            logger.debug("a playlist's picture couldn't be read", exc_info=True)
            raw = None
        if raw:
            raws.append(raw)
    return jpeg(raws) if raws else None


def picture(playlist: Optional[Mapping[str, Any]]) -> Optional[bytes]:
    key = stamp(playlist)
    if playlist is None or key is None:
        return None

    def there() -> Optional[Tuple[float, Optional[bytes]]]:
        with _lock:
            hit = _made.get(key)
            if hit and (hit[1] is not None or time.monotonic() - hit[0] < AGAIN_AFTER):
                _made.move_to_end(key)
                return hit
        return None
    hit = there()
    if hit is None:
        with _making:
            hit = there()
            if hit is None:
                hit = (time.monotonic(), _make(playlist))
                with _lock:
                    _made[key] = hit
                    while len(_made) > KEEP:
                        _made.popitem(last=False)
    return hit[1]


def forget() -> None:
    with _lock:
        _made.clear()


__all__ = ["SIDE", "forget", "jpeg", "picture", "stamp"]
