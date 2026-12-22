"""Jackett client: torrent indexers over Jackett's Torznab API (#2860).

Jackett is the other indexer manager people run instead of Prowlarr. It speaks
Torznab (Newznab's torrent dialect) per indexer:

    GET {url}/api/v2.0/indexers/{id}/results/torznab/api?apikey=...&t=search&q=...

``{id}`` is Jackett's own slug ('1337x', 'rutracker') or ``all``. Answers are
RSS with ``torznab:attr`` elements (seeders, peers, magneturl, infohash).

Everything here hands back the SAME records the Prowlarr client does
(``ProwlarrIndexer`` / ``ProwlarrSearchResult``), so the search side never has
to know which manager a release came from. The one thing that can't line up is
the indexer id: Prowlarr's are small numbers, Jackett's are slugs. A slug is
mapped to a stable number at or above ``JACKETT_ID_BASE`` (see ``numeric_id``),
far above any Prowlarr id, and the mapping is the same on every run so an id a
person saved in settings keeps meaning the same indexer.

Jackett has no indexer priority of its own, so the 1-50 priority the Indexers
card sets for a Jackett indexer is kept in SoulSync (``jackett.priorities``).

Only searches. Grabbing goes through the torrent client exactly as a Prowlarr
release does: the download link is Jackett's own /dl/ proxy URL.
"""
from __future__ import annotations

import re
import threading
import time
import xml.etree.ElementTree as ET
import zlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests as http_requests

from core.prowlarr_client import (
    DEFAULT_INDEXER_PRIORITY,
    ProwlarrIndexer,
    ProwlarrSearchError,
    ProwlarrSearchResult,
    _coerce_priority,
)
from core.settings import config_manager
from utils.logging_config import get_logger

logger = get_logger("jackett_client")

# every jackett indexer id is at or above this, prowlarr's never come near it
JACKETT_ID_BASE = 1_000_000_000
_ID_SPAN = 900_000_000

TORZNAB_NS = "http://torznab.com/schemas/2015/feed"
_DOCTYPE_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)

# the indexer list is read on every search (to turn numbers back into slugs):
# kept for a minute, which is also how soon a newly added jackett indexer shows
INDEXER_CACHE_SECONDS = 60
_cache_lock = threading.Lock()
_indexer_cache: Dict[Tuple[str, str], Tuple[float, List[Tuple[str, ProwlarrIndexer]]]] = {}


def numeric_id(slug: str) -> int:
    """The stable number a jackett slug goes by in SoulSync."""
    return JACKETT_ID_BASE + zlib.crc32(str(slug).strip().lower().encode("utf-8")) % _ID_SPAN


def is_jackett_id(value: Any) -> bool:
    try:
        return int(value) >= JACKETT_ID_BASE
    except (TypeError, ValueError):
        return False


def clear_cache() -> None:
    with _cache_lock:
        _indexer_cache.clear()


def _parse_xml(text: str) -> ET.Element:
    # no real torznab answer has a DOCTYPE, and a DOCTYPE is the only way a
    # document can define entities: refused outright (the podcast guard's rule)
    if _DOCTYPE_RE.search(text or ""):
        raise ProwlarrSearchError("Jackett sent XML with a DOCTYPE, refused")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise ProwlarrSearchError("Jackett sent something that isn't XML: %s" % exc) from None


def _torznab_error(root: ET.Element) -> Optional[str]:
    """Jackett answers a bad key or a broken indexer with <error code description>."""
    if root.tag == "error":
        return root.get("description") or ("error %s" % root.get("code"))
    return None


def _int(value: Any) -> Optional[int]:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


class JackettClient:
    """Torznab searches against one Jackett server."""

    DEFAULT_TIMEOUT = 15
    DEFAULT_SEARCH_TIMEOUT = 75

    def __init__(self) -> None:
        self._load_config()

    def _load_config(self) -> None:
        self._url = (config_manager.get("jackett.url", "") or "").strip().rstrip("/")
        self._api_key = (config_manager.get("jackett.api_key", "") or "").strip()

    def reload_settings(self) -> None:
        self._load_config()
        clear_cache()

    def is_configured(self) -> bool:
        return bool(self._url and self._api_key)

    # ── requests ──────────────────────────────────────────────────────────────

    def _get(self, slug: str, params: List[tuple], timeout: Optional[int] = None) -> ET.Element:
        """One Torznab call, raising ProwlarrSearchError for every failure."""
        if not self.is_configured():
            raise ProwlarrSearchError("Jackett is not configured")
        url = f"{self._url}/api/v2.0/indexers/{slug}/results/torznab/api"
        try:
            resp = http_requests.get(url, params=[("apikey", self._api_key)] + list(params),
                                     timeout=timeout or self.DEFAULT_TIMEOUT,
                                     headers={"Accept": "application/rss+xml, application/xml"})
        except Exception as exc:  # noqa: BLE001 - said to the person as unreachable
            raise ProwlarrSearchError("Couldn't reach Jackett: %s" % exc) from None
        if getattr(resp, "status_code", 200) == 429:
            # the same bookkeeping as prowlarr's 429: one named indexer rests,
            # the others carry on; 'all' pauses every search a little
            try:
                from core.prowlarr_throttle import note_indexer_rate_limited, note_rate_limited
                retry = (getattr(resp, "headers", None) or {}).get("Retry-After")
                if slug == "all":
                    note_rate_limited(retry)
                else:
                    note_indexer_rate_limited(numeric_id(slug), retry)
            except Exception:  # noqa: BLE001 - never let bookkeeping sink a request
                logger.debug("Jackett 429 cooldown could not be recorded", exc_info=True)
            raise ProwlarrSearchError("Jackett indexer %s is rate limited" % slug)
        text = getattr(resp, "text", "") or ""
        root = _parse_xml(text) if text.strip() else None
        error = _torznab_error(root) if root is not None else None
        if error:
            raise ProwlarrSearchError("Jackett: %s" % error)
        if not getattr(resp, "ok", False):
            raise ProwlarrSearchError("Jackett answered HTTP %s" % getattr(resp, "status_code", "?"))
        if root is None:
            raise ProwlarrSearchError("Jackett sent an empty answer")
        return root

    def check_connection_sync(self) -> bool:
        try:
            root = self._get("all", [("t", "caps")])
        except ProwlarrSearchError as exc:
            logger.info("Jackett connection check failed: %s", exc)
            return False
        return root.tag == "caps"

    # ── indexers ──────────────────────────────────────────────────────────────

    def _priorities(self) -> Dict[str, int]:
        raw = config_manager.get("jackett.priorities", {}) or {}
        return {str(k).lower(): _coerce_priority(v) for k, v in raw.items()} if isinstance(raw, dict) else {}

    def indexers_with_slugs(self) -> List[Tuple[str, ProwlarrIndexer]]:
        """``[(slug, indexer)]`` for every configured jackett indexer, cached."""
        if not self.is_configured():
            return []
        key = (self._url, self._api_key)
        now = time.monotonic()
        with _cache_lock:
            hit = _indexer_cache.get(key)
            if hit and now - hit[0] < INDEXER_CACHE_SECONDS:
                return hit[1]
        root = self._get("all", [("t", "indexers"), ("configured", "true")])
        priorities = self._priorities()
        out: List[Tuple[str, ProwlarrIndexer]] = []
        for node in root.iter("indexer"):
            slug = (node.get("id") or "").strip()
            if not slug or str(node.get("configured", "true")).lower() != "true":
                continue
            cats = []
            for cat in node.iter("category"):
                n = _int(cat.get("id"))
                if n is not None:
                    cats.append(n)
            out.append((slug, ProwlarrIndexer(
                id=numeric_id(slug),
                name=(node.findtext("title") or slug).strip(),
                protocol="torrent",
                enable=True,
                privacy=(node.findtext("type") or "").strip(),
                priority=priorities.get(slug.lower(), DEFAULT_INDEXER_PRIORITY),
                categories=cats,
                capabilities={"source": "jackett", "slug": slug},
            )))
        with _cache_lock:
            _indexer_cache[key] = (now, out)
        return out

    def get_indexers_sync(self) -> List[ProwlarrIndexer]:
        return [ix for _slug, ix in self.indexers_with_slugs()]

    def slugs_for(self, ids: Sequence[int]) -> List[str]:
        """The slugs for these numbers; numbers jackett doesn't list are dropped."""
        wanted = {int(i) for i in ids}
        return [slug for slug, ix in self.indexers_with_slugs() if ix.id in wanted]

    def set_priority(self, indexer_id: int, priority: Any) -> int:
        try:
            value = int(priority)
        except (TypeError, ValueError):
            raise ValueError("priority must be a number from 1 to 50") from None
        if not 1 <= value <= 50:
            raise ValueError("priority must be a number from 1 to 50")
        slugs = self.slugs_for([indexer_id])
        if not slugs:
            raise ProwlarrSearchError("Jackett has no indexer %s" % indexer_id)
        raw = config_manager.get("jackett.priorities", {}) or {}
        saved = dict(raw) if isinstance(raw, dict) else {}
        saved[slugs[0].lower()] = value
        config_manager.set("jackett.priorities", saved)
        clear_cache()
        return value

    # ── search ────────────────────────────────────────────────────────────────

    def search_sync(
        self,
        query: str,
        categories: Sequence[int],
        slugs: Sequence[str],
        limit: int,
        search_type: str = "search",
        extra_params: Optional[Sequence[tuple]] = None,
        timeout: Optional[int] = None,
    ) -> List[ProwlarrSearchResult]:
        """One Torznab search. ``slugs`` empty means every configured indexer
        (jackett's ``all``); more than one slug is one request per slug."""
        params: List[tuple] = [("t", search_type or "search"), ("limit", int(limit or 100))]
        if query:
            params.append(("q", query))
        if categories:
            params.append(("cat", ",".join(str(int(c)) for c in categories)))
        for key, value in extra_params or []:
            if value is not None and value != "":
                params.append((key, value))
        targets = list(slugs) or ["all"]
        results: List[ProwlarrSearchResult] = []
        errors: List[str] = []
        for slug in targets:
            try:
                root = self._get(slug, params, timeout=timeout or self.DEFAULT_SEARCH_TIMEOUT)
            except ProwlarrSearchError as exc:
                errors.append(str(exc))
                continue
            results.extend(self._parse_items(root, slug if slug != "all" else None))
        if errors and not results and len(errors) == len(targets):
            raise ProwlarrSearchError(errors[0])
        return results

    def _parse_items(self, root: ET.Element, slug: Optional[str]) -> List[ProwlarrSearchResult]:
        out: List[ProwlarrSearchResult] = []
        names = {s: ix.name for s, ix in self._known_or_empty()}
        for item in root.iter("item"):
            attrs: Dict[str, str] = {}
            cats: List[int] = []
            for attr in item.findall(f"{{{TORZNAB_NS}}}attr"):
                name, value = (attr.get("name") or "").lower(), attr.get("value") or ""
                if name == "category":
                    n = _int(value)
                    if n is not None:
                        cats.append(n)
                elif name and name not in attrs:
                    attrs[name] = value
            for cat in item.findall("category"):
                n = _int(cat.text)
                if n is not None and n not in cats:
                    cats.append(n)
            tracker = item.find("jackettindexer")
            ix_slug = (tracker.get("id") if tracker is not None else None) or slug or ""
            ix_name = ((tracker.text if tracker is not None else None) or names.get(ix_slug) or ix_slug).strip()
            enclosure = item.find("enclosure")
            link = (item.findtext("link") or "").strip() or (
                enclosure.get("url") if enclosure is not None else "") or ""
            magnet = attrs.get("magneturl") or (link if link.startswith("magnet:") else "")
            size = _int(item.findtext("size")) or _int(attrs.get("size")) or (
                _int(enclosure.get("length")) if enclosure is not None else None) or 0
            seeders = _int(attrs.get("seeders"))
            peers = _int(attrs.get("peers"))
            leechers = (peers - seeders) if (peers is not None and seeders is not None and peers >= seeders) else None
            title = (item.findtext("title") or "").strip()
            guid = (item.findtext("guid") or "").strip() or link or title
            out.append(ProwlarrSearchResult(
                guid=guid,
                title=title,
                indexer_id=numeric_id(ix_slug) if ix_slug else JACKETT_ID_BASE,
                indexer_name=ix_name or "Jackett",
                protocol="torrent",
                download_url=(link if link and not link.startswith("magnet:") else None),
                magnet_uri=magnet or None,
                info_url=(item.findtext("comments") or "").strip() or None,
                size=size,
                seeders=seeders,
                leechers=leechers,
                grabs=_int(attrs.get("grabs")),
                publish_date=(item.findtext("pubDate") or "").strip() or None,
                categories=cats,
                raw={"source": "jackett", "slug": ix_slug, "attrs": attrs},
                info_hash=(attrs.get("infohash") or None),
            ))
        return out

    def _known_or_empty(self) -> List[Tuple[str, ProwlarrIndexer]]:
        # names for an 'all' answer that didn't say which tracker: from the cache only,
        # never a fresh request inside a search deadline
        key = (self._url, self._api_key)
        with _cache_lock:
            hit = _indexer_cache.get(key)
        return hit[1] if hit else []
