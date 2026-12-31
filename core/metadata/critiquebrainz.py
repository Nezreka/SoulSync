"""what people wrote about an album or an artist on critiquebrainz.

the reviews are creative commons: whoever shows one names its author, where it
came from and its licence. answers are kept a week, a failed lookup never is.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

import requests

from core import provider_cache
from core.metadata.liner_notes import mbid
from core.outage import call as outage_call
from utils.logging_config import get_logger

logger = get_logger("metadata.critiquebrainz")

API = "https://critiquebrainz.org/ws/1/review/"
WEB = "https://critiquebrainz.org"
EXCERPT = 320

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_MARKUP_RE = re.compile(r"[#*_`~>]+")
_WS_RE = re.compile(r"\s+")
_TTL_S = 7 * provider_cache.DAY


def strip_markdown(text: Any, *, max_chars: int = EXCERPT) -> str:
    cleaned = _MD_LINK_RE.sub(r"\1", str(text or ""))
    cleaned = _WS_RE.sub(" ", _MD_MARKUP_RE.sub("", cleaned)).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[:max_chars - 1].rsplit(" ", 1)[0].rstrip(".,;:!?-") + "…"


def _review(item: Any) -> Optional[Dict[str, Any]]:
    rid = str(item.get("id") or "").strip() if isinstance(item, dict) else ""
    text = strip_markdown(item.get("text")) if rid else ""
    rating = item.get("rating") if rid else None
    rating = int(rating) if isinstance(rating, (int, float)) and not isinstance(rating, bool) else None
    if not text and rating is None:
        return None
    user = item.get("user") if isinstance(item.get("user"), dict) else {}
    return {"id": rid, "rating": rating, "text": text, "url": f"{WEB}/review/{rid}",
            "author": str(user.get("display_name") or "Anonymous").strip(),
            "source": str(item.get("source") or "").strip() or None,
            "licence": str(item.get("license_id") or "").strip() or None,
            "licence_url": str(item.get("info_url") or "").strip() or None}


def fetch_reviews(entity: Any, *, entity_type: str = "release_group", limit: int = 5) -> Dict[str, Any]:
    """``{reviews, total, rating, ratings, write_url}`` for a musicbrainz release
    group or artist; ``failed`` when critiquebrainz didn't answer"""
    about = mbid(entity)
    kind = "artist" if entity_type == "artist" else "release_group"
    if not about:
        return {"reviews": [], "total": 0, "rating": None, "ratings": 0, "write_url": None}

    def fetch():
        answer = outage_call("critiquebrainz", requests.get, API, params={
            "entity_id": about, "entity_type": kind, "sort": "popularity", "limit": limit},
            headers={"Accept": "application/json", "User-Agent": "SoulSync"}, timeout=10)
        if answer.status_code == 404:
            return {"reviews": [], "total": 0, "rating": None, "ratings": 0}
        answer.raise_for_status()
        data = answer.json() or {}
        average = data.get("average_rating") if isinstance(data.get("average_rating"), dict) else {}
        reviews = [r for r in map(_review, data.get("reviews") or []) if r]
        return {"reviews": reviews, "total": int(data.get("count") or len(reviews)),
                "rating": average.get("rating"), "ratings": int(average.get("count") or 0)}

    found, how = provider_cache.cached("critiquebrainz", "reviews", {"id": about, "kind": kind, "limit": limit},
                                       _TTL_S, fetch)
    out = dict(found or {"reviews": [], "total": 0, "rating": None, "ratings": 0})
    if found is None and how == "none":
        out["failed"] = True
    out["write_url"] = f"{WEB}/review/write/{kind}/{about}/"
    return out


__all__ = ["fetch_reviews", "strip_markdown"]
