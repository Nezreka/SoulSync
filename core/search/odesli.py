"""song.link / album.link share links, opened up.

A song.link or album.link page (Odesli) names one song or album and links it
on every service. The same release's links on the services SoulSync knows
(Spotify, Apple Music, Deezer, Tidal, Amazon, Bandcamp) then go through the
normal link handling.

- a short link names the service and id itself: ``song.link/s/<id>`` is a
  Spotify track, ``album.link/i/<id>`` an Apple Music album (a country code
  may come first, ``song.link/us/i/<id>``). that link goes first; the page's
  other services follow, for a setup without that service.
- any other share page is opened once and its links read from the page's own
  data (Odesli closed its public api in 2026: PUBLIC_API_ACCESS_DEPRECATED).
  answers are kept for an hour. only the pasted link is fetched.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from utils.logging_config import get_logger

logger = get_logger("search.odesli")

TIMEOUT_SECONDS = 10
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


_KIND_BY_HOST = {"song.link": "track", "album.link": "album", "artist.link": "artist"}
_SPOTIFY_PATH = {"track": "track", "album": "album", "artist": "artist"}
_APPLE_PATH = {"track": "song", "album": "album", "artist": "artist"}
_SPOTIFY_ID = re.compile(r"^[A-Za-z0-9]{22}$")


def _parts(text: str):
    raw = text.strip()
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    return raw, host, [p for p in parsed.path.split("/") if p]


def short_link(text: Any) -> Optional[str]:
    """The service link a short share link stands for, read off the link
    itself (no lookup), else None."""
    if not is_share_link(text):
        return None
    _raw, host, parts = _parts(str(text))
    kind = _KIND_BY_HOST.get(host)
    if kind is None:
        return None
    if len(parts) == 3 and len(parts[0]) == 2 and parts[0].isalpha():
        parts = parts[1:]            # a country first: /us/i/<id>
    if len(parts) != 2:
        return None
    code, ident = parts[0].lower(), parts[1]
    if code == "s" and _SPOTIFY_ID.match(ident):
        return f"https://open.spotify.com/{_SPOTIFY_PATH[kind]}/{ident}"
    if code == "i" and ident.isdigit():
        return f"https://music.apple.com/us/{_APPLE_PATH[kind]}/{ident}"
    return None


def answer_from_page(html: str) -> Optional[Dict[str, Any]]:
    """{'linksByPlatform': {platform: {'url': …}}} from a share page's own
    data (its __NEXT_DATA__), or None when the page doesn't carry it."""
    found = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html or "", re.S)
    if not found:
        return None
    try:
        data = json.loads(found.group(1))
        sections = data["props"]["pageProps"]["pageData"]["sections"]
    except (ValueError, KeyError, TypeError):
        return None
    by_platform: Dict[str, Dict[str, str]] = {}
    for section in sections if isinstance(sections, list) else []:
        for link in (section.get("links") or []) if isinstance(section, dict) else []:
            if not isinstance(link, dict):
                continue
            platform, url = link.get("platform"), link.get("url")
            if isinstance(platform, str) and isinstance(url, str) and platform not in by_platform:
                by_platform[platform] = {"url": url}
    return {"linksByPlatform": by_platform}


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
    """Open the share page once and read its links."""
    import requests
    resp = requests.get(url, timeout=TIMEOUT_SECONDS,
                        headers={"User-Agent": "Mozilla/5.0 (SoulSync)", "Accept": "text/html"})
    if resp.status_code == 429:
        logger.info("song.link is busy (too many lookups), try again in a minute")
        return None
    if not resp.ok:
        logger.info("song.link couldn't open %s (HTTP %s)", url, resp.status_code)
        return None
    answer = answer_from_page(resp.text)
    if answer is None:
        logger.info("song.link's page for %s didn't carry its links", url)
    return answer


def expand(text: Any, fetch: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None) -> List[str]:
    """The service links for a share link, best first; [] when it isn't one or
    song.link can't say. Never raises."""
    if not is_share_link(text):
        return []
    # a short link's own service first (no lookup needed for it), then the
    # page's other services, for a setup without that one
    short = short_link(text)
    page = _page_links(_parts(str(text))[0], fetch)
    return ([short] if short else []) + [u for u in page if u != short]


def _page_links(url: str, fetch) -> List[str]:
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
