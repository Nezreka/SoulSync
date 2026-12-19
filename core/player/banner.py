"""a show's banner: its backdrop with its title logo drawn on, for the wide
episode cards (continue watching, recently added). one picture the server
makes, so the web player, the app and the roku all show the same thing.

the logo only goes on a backdrop with no words in it (pick_backdrop): a lot
of backdrops have the title printed in already, and it would show twice.
compose() is pure (bytes in, jpeg out). made banners are kept in memory a
while, keyed by the art they were made from, so a new backdrop or logo makes
a new one.
"""

from __future__ import annotations

import io
import threading
from collections import OrderedDict
from typing import Any, Callable, Optional, Tuple

from PIL import Image, ImageFilter

# how much of the card the logo may take
LOGO_MAX_W = 0.46
LOGO_MAX_H = 0.34
# its gap from the left and bottom edges, as a share of the card's width
LOGO_PAD = 0.06

_CACHE_MAX = 300
_cache: "OrderedDict[tuple, bytes]" = OrderedDict()
_lock = threading.Lock()


def cached(key: tuple) -> Optional[bytes]:
    with _lock:
        data = _cache.get(key)
        if data is not None:
            _cache.move_to_end(key)
        return data


def remember(key: tuple, data: bytes) -> None:
    with _lock:
        _cache[key] = data
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


# a show TMDB and fanart.tv had no clean backdrop for is asked again after this
RETRY_NONE_S = 14 * 86400
FANART_TV = "https://webservice.fanart.tv/v3/tv/"


def pick_backdrop(saved: Optional[str], locked: bool, tmdb_id, tvdb_id, now: float,
                  tmdb: Callable[[Any], Optional[str]],
                  fanart: Callable[[Any], Optional[str]]) -> Tuple[Optional[str], Optional[str]]:
    """(the clean backdrop to draw the logo on or None, what to save for the
    show or None to save nothing).

    a clean backdrop has no words in it, so the logo isn't shown twice. None
    means no logo: the card shows the show's own backdrop as it is. a backdrop
    the user picked (locked) is theirs: shown as it is. ``tmdb`` and
    ``fanart`` answer a url, "" for none, None when they can't say."""
    if locked:
        return None, None
    if saved and not saved.startswith("none:"):
        return saved, None
    if saved:
        try:
            if now - float(saved[5:]) < RETRY_NONE_S:
                return None, None
        except ValueError:
            pass
    said_none = False
    for ident, look in ((tmdb_id, tmdb), (tvdb_id, fanart)):
        if not ident:
            continue
        url = look(ident)
        if url:
            return url, url
        said_none = said_none or url == ""
    return None, ("none:%d" % int(now)) if said_none else None


def fanart_background(tvdb_id, api_key: str) -> Optional[str]:
    """fanart.tv's best liked show background (they carry no words), "" when
    it has none, None when it can't say"""
    if not api_key or not tvdb_id:
        return None
    import requests
    try:
        r = requests.get(FANART_TV + str(int(tvdb_id)), params={"api_key": api_key}, timeout=15)
    except Exception:   # noqa: BLE001 - asked again next time
        return None
    if r.status_code == 404:
        return ""
    if r.status_code != 200:
        return None
    try:
        arr = (r.json() or {}).get("showbackground") or []
    except ValueError:
        return None
    arr = sorted((a for a in arr if isinstance(a, dict) and a.get("url")),
                 key=lambda a: -int(a.get("likes") or 0))
    return arr[0]["url"] if arr else ""


def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    """fill w x h, cut evenly, never stretched"""
    scale = max(w / img.width, h / img.height)
    rw, rh = max(w, round(img.width * scale)), max(h, round(img.height * scale))
    img = img.resize((rw, rh), Image.LANCZOS)
    left, top = (rw - w) // 2, (rh - h) // 2
    return img.crop((left, top, left + w, top + h))


def _scrim(w: int, h: int) -> Image.Image:
    """a shade darkest at the bottom left, under the logo, gone by the top
    right: the logo reads on a bright backdrop, the picture stays itself"""
    small = Image.new("L", (64, 36))
    px = small.load()
    for y in range(36):
        for x in range(64):
            fx = 1 - x / 63
            fy = y / 35
            v = max(0.0, min(1.0, 0.75 * fx * fx + 0.85 * fy * fy * fy))
            px[x, y] = int(150 * min(1.0, v))
    return small.resize((w, h), Image.BILINEAR)


def compose(backdrop: bytes, logo: Optional[bytes], width: int = 780) -> bytes:
    """the backdrop as a 16:9 jpeg ``width`` wide, the logo on it bottom left.
    no logo, or one that won't open: the backdrop alone"""
    w = max(160, min(1600, int(width)))
    h = round(w * 9 / 16)
    base = _cover(Image.open(io.BytesIO(backdrop)).convert("RGB"), w, h)
    mark = None
    if logo:
        try:
            mark = Image.open(io.BytesIO(logo)).convert("RGBA")
            box = mark.getbbox()   # logos often come with empty margins
            if box:
                mark = mark.crop(box)
            if mark.width < 2 or mark.height < 2:
                mark = None
        except Exception:   # noqa: BLE001 - a bad logo: the backdrop alone
            mark = None
    if mark is not None:
        black = Image.new("RGB", (w, h))
        base = Image.composite(black, base, _scrim(w, h))
        scale = min(w * LOGO_MAX_W / mark.width, h * LOGO_MAX_H / mark.height)
        lw, lh = max(1, round(mark.width * scale)), max(1, round(mark.height * scale))
        mark = mark.resize((lw, lh), Image.LANCZOS)
        pad = round(w * LOGO_PAD)
        x, y = pad, h - pad - lh
        # a soft shadow from the logo's own shape, so a dark logo still reads
        blur = max(2, w // 160)
        alpha = mark.getchannel("A").point(lambda a: int(a * 0.7))
        shadow = Image.new("L", (lw + blur * 4, lh + blur * 4))
        shadow.paste(alpha, (blur * 2, blur * 2))
        shadow = shadow.filter(ImageFilter.GaussianBlur(blur))
        base.paste(Image.new("RGB", shadow.size), (x - blur * 2, y - blur * 2 + blur // 2), shadow)
        base.paste(mark, (x, y), mark)
    out = io.BytesIO()
    base.save(out, "JPEG", quality=86, optimize=True, progressive=True)
    return out.getvalue()


__all__ = ["compose", "cached", "remember", "pick_backdrop", "fanart_background"]
