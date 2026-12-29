"""CritiqueBrainz community album & artist reviews (CC-licensed MetaBrainz API).

Fetches popularity-sorted community reviews for a MusicBrainz release-group
or artist MBID, strips markdown cleanly into short readable excerpts, caches
responses for 7 days, and always includes a direct "Write a review" link.
"""

from __future__ import annotations

from collections import OrderedDict
import re
import threading
import time
from typing import Any, Dict, List, Optional

import requests

from core.outage import call as outage_call
from utils.logging_config import get_logger

logger = get_logger("metadata.critiquebrainz")

CRITIQUEBRAINZ_API = "https://critiquebrainz.org/ws/1/review/"
CRITIQUEBRAINZ_WEB = "https://critiquebrainz.org"

_MBID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_MARKUP_RE = re.compile(r"[#*_`~>]+")
_WS_RE = re.compile(r"\s+")

_CACHE_TTL_S = 7 * 86_400
_CACHE_MAX = 512
_CACHE_LOCK = threading.Lock()
_CACHE: OrderedDict[tuple[str, str, str, int], tuple[float, Dict[str, Any]]] = OrderedDict()


def strip_markdown(text: str, *, max_chars: int = 180) -> str:
    """Turn CritiqueBrainz markdown into a clean plain-text excerpt."""
    cleaned = _MD_LINK_RE.sub(r"\1", str(text or ""))
    cleaned = _MD_MARKUP_RE.sub(" ", cleaned)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(".,;:!?-")
    return (clipped or cleaned[: max_chars - 1]) + "…"


def write_review_url(entity_mbid: str, entity_type: str = "release_group") -> str:
    kind = "artist" if entity_type == "artist" else "release_group"
    return f"{CRITIQUEBRAINZ_WEB}/review/write?entity={entity_mbid}&entity_type={kind}"


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def fetch_reviews(
    entity_mbid: str,
    *,
    entity_type: str = "release_group",
    language: str = "",
    limit: int = 10,
    timeout: int = 10,
) -> Dict[str, Any]:
    """Return top popularity-sorted CritiqueBrainz reviews for a release group or artist."""
    mbid = str(entity_mbid or "").strip().lower()
    kind = "artist" if entity_type == "artist" else "release_group"
    if not _MBID_RE.fullmatch(mbid):
        return {"reviews": [], "total": 0, "write_url": None, "error": "Invalid MusicBrainz ID"}

    lang = str(language or "").strip().lower()[:8]
    capped = max(1, min(25, int(limit or 10)))
    cache_key = (mbid, kind, lang, capped)
    now = time.time()

    with _CACHE_LOCK:
        hit = _CACHE.get(cache_key)
        if hit and now - hit[0] < _CACHE_TTL_S:
            _CACHE.move_to_end(cache_key)
            return hit[1]

    params: Dict[str, Any] = {
        "entity_id": mbid,
        "entity_type": kind,
        "sort": "popularity",
        "limit": capped,
    }
    if lang:
        params["language"] = lang

    write_url = write_review_url(mbid, kind)
    try:
        resp = outage_call(
            "critiquebrainz",
            requests.get,
            CRITIQUEBRAINZ_API,
            params=params,
            headers={"Accept": "application/json", "User-Agent": "SoulSync"},
            timeout=timeout,
        )
        if resp.status_code == 404:
            payload = {"reviews": [], "total": 0, "write_url": write_url}
        elif resp.status_code >= 400:
            return {
                "reviews": [],
                "total": 0,
                "write_url": write_url,
                "error": f"CritiqueBrainz returned HTTP {resp.status_code}",
            }
        else:
            data = resp.json() or {}
            reviews: List[Dict[str, Any]] = []
            for item in data.get("reviews") or []:
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("id") or "").strip()
                if not rid:
                    continue
                user = item.get("user") or {}
                author = str(user.get("display_name") or user.get("name") or "Anonymous").strip()
                raw_text = str(item.get("text") or "").strip()
                rating = item.get("rating")
                rating_val: Optional[int] = (
                    int(rating) if isinstance(rating, (int, float)) and not isinstance(rating, bool) else None
                )
                reviews.append({
                    "id": rid,
                    "rating": rating_val,
                    "author": author,
                    "language": str(item.get("language") or ""),
                    "created": str(item.get("created") or ""),
                    "excerpt": strip_markdown(raw_text),
                    "text": raw_text,
                    "url": f"{CRITIQUEBRAINZ_WEB}/review/{rid}",
                })
            payload = {
                "reviews": reviews,
                "total": int(data.get("count") or len(reviews)),
                "write_url": write_url,
            }
    except Exception as exc:  # noqa: BLE001
        logger.debug("CritiqueBrainz lookup failed for %s: %s", mbid, exc)
        return {"reviews": [], "total": 0, "write_url": write_url, "error": str(exc)}

    with _CACHE_LOCK:
        _CACHE[cache_key] = (now, payload)
        _CACHE.move_to_end(cache_key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return payload
