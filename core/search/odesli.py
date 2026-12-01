"""song.link / album.link share links, opened up.

A song.link or album.link page (Odesli) names one song or album and links it
on every service. The link itself carries no id SoulSync can read
(``song.link/s/…`` is short for a page, not a track), so it is asked once,
and the same release's links on the services SoulSync knows (Spotify, Apple
Music, Deezer, Tidal, Amazon, Bandcamp) go through the normal link handling.

Odesli's public API needs no key and allows about 10 lookups a minute, so
answers are kept for an hour. Only the pasted link is sent.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from utils.logging_config import get_logger

logger = get_logger("search.odesli")

API_URL = "https://api.song.link/v1-alpha.1/links"
TIMEOUT_SECONDS = 8
_HOSTS = frozenset({"song.link", "album.link", "odesli.co", "artist.link"})

# Odesli's platform names, in the order SoulSync tries them
PLATFORM_ORDER = ("spotify", "appleMusic", "itunes", "deezer", "tidal", "amazonMusic", "bandcamp")

_CACHE_SECONDS = 3600
_CACHE_SIZE = 256
_cache: "OrderedDict[str, tuple]" = OrderedDict()
_lock = threading.Lock()


def is_share_link(text: Any) -> bool:
    """A song.link / album.link / odesli.co link (not one that merely mentions it)."""
    raw = str(text or "").strip()
    if not raw or " " in raw:
        return False
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = (urlparse(raw).hostname or "").lower()
    except ValueError:
        return False
    host = host[4:] if host.startswith("www.") else host
    return host in _HOSTS


def links_from_answer(answer: Any) -> List[str]:
    """The service links in an Odesli answer, in PLATFORM_ORDER."""
    by_platform = (answer or {}).get("linksByPlatform") if isinstance(answer, dict) else None
    if not isinstance(by_platform, dict):
        return []
    out: List[str] = []
    for platform in PLATFORM_ORDER:
        url = (by_platform.get(platform) or {}).get("url") if isinstance(by_platform.get(platform), dict) else None
        if isinstance(url, str) and url.startswith("http") and url not in out:
            out.append(url)
    return out


def _fetch(url: str) -> Optional[Dict[str, Any]]:
    import requests
    resp = requests.get(API_URL, params={"url": url}, timeout=TIMEOUT_SECONDS,
                        headers={"User-Agent": "SoulSync", "Accept": "application/json"})
    if resp.status_code == 429:
        logger.info("song.link is busy (too many lookups), try again in a minute")
        return None
    if not resp.ok:
        logger.info("song.link couldn't open %s (HTTP %s)", url, resp.status_code)
        return None
    return resp.json()


def expand(text: Any, fetch: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None) -> List[str]:
    """The service links for a share link, best first; [] when it isn't one or
    song.link can't say. Never raises."""
    if not is_share_link(text):
        return []
    url = str(text).strip()
    if "://" not in url:
        url = "https://" + url
    now = time.time()
    with _lock:
        hit = _cache.get(url)
        if hit and now - hit[0] < _CACHE_SECONDS:
            _cache.move_to_end(url)
            return list(hit[1])
    try:
        answer = (fetch or _fetch)(url)
    except Exception as e:  # noqa: BLE001 - a lookup that fails is a miss
        logger.info("song.link lookup failed for %s: %s", url, type(e).__name__)
        return []
    links = links_from_answer(answer)
    if answer is not None:
        # a real answer (even an empty one) is kept; a failed lookup is not
        with _lock:
            _cache[url] = (now, links)
            _cache.move_to_end(url)
            while len(_cache) > _CACHE_SIZE:
                _cache.popitem(last=False)
    return links


def _reset_for_tests() -> None:
    with _lock:
        _cache.clear()
