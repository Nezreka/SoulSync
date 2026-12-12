"""what a player shows on one library book's page: the shelf around it and,
when the book is matched to the catalogue, its story.

the library row carries title, people, series and runtime. the blurb, the
release date and the listener rating live in the catalogue record. the shelf
pieces (the rest of the series in reading order, more by the same author)
come from the library itself, so they only ever name books you can play.

pure: the caller hands in the rows and the catalogue record (or None), so a
missing or slow catalogue only costs the blurb, never the page.
"""

from __future__ import annotations

import html
import re
from typing import Any, Callable, Dict, Iterable, List, Optional

BY_AUTHOR_LIMIT = 12

_TAG = re.compile(r"<[^>]+>")
_PARAGRAPH = re.compile(r"<\s*/\s*(p|div)\s*>", re.IGNORECASE)
_BREAK = re.compile(r"<\s*(br|/li)\s*/?\s*>", re.IGNORECASE)
_SPACES = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def plain_text(raw: Any) -> str:
    """catalogue blurbs are html ("<p>Carl's <i>doomsday</i>...</p>"). a tv
    draws text, so: paragraphs kept as blank lines, tags dropped, entities
    decoded, runs of spaces folded"""
    text = str(raw or "")
    if not text.strip():
        return ""
    text = _PARAGRAPH.sub("\n\n", text)
    text = _BREAK.sub("\n", text)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", text).strip()


def sequence_number(raw: Any) -> Optional[float]:
    """"6", "6.5", "Book 6" -> a number to order a series by; None when there
    is none ("" or "Prequel")"""
    m = re.search(r"\d+(?:\.\d+)?", str(raw or ""))
    return float(m.group(0)) if m else None


def _same(a: Any, b: Any) -> bool:
    return bool(str(a or "").strip()) and str(a or "").strip().casefold() == str(b or "").strip().casefold()


def _series_order(row: Dict[str, Any]):
    n = sequence_number(row.get("series_sequence"))
    # numbered books first in reading order, then the unnumbered by title
    return (n is None, n if n is not None else 0.0, str(row.get("title") or "").casefold())


def build_about(row: Dict[str, Any], library: Iterable[Dict[str, Any]],
                catalog: Optional[Dict[str, Any]], member: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Dict[str, Any]:
    """{book, about, series, by_author} for one library row. ``member`` turns
    a library row into what a member may see (the api's allowlist)."""
    shelf = [r for r in library if r.get("asin") != row.get("asin")]
    series_name = row.get("series_title")
    series = sorted((r for r in shelf if _same(r.get("series_title"), series_name)), key=_series_order)
    in_series = {r.get("asin") for r in series}
    by_author = [r for r in shelf
                 if _same(r.get("author"), row.get("author")) and r.get("asin") not in in_series]
    by_author.sort(key=lambda r: str(r.get("imported_at") or ""), reverse=True)

    about: Dict[str, Any] = {}
    if catalog:
        rating = catalog.get("rating") or {}
        about = {
            "summary": plain_text(catalog.get("summary") or catalog.get("short_summary")),
            "subtitle": catalog.get("subtitle") or None,
            "publisher": catalog.get("publisher") or None,
            "release_date": catalog.get("release_date") or None,
            "language": catalog.get("language") or None,
            "genres": [g for g in (catalog.get("genres") or []) if g][:4],
            "rating": ({"average": rating.get("average"), "count": int(rating.get("count") or 0)}
                       if rating.get("average") else None),
        }
    return {
        "book": member(row),
        "about": about,
        # the book itself sits in its place, so the row reads "1 2 [3] 4"
        "series": [member(r) for r in sorted([*series, row], key=_series_order)] if series else [],
        "by_author": [member(r) for r in by_author[:BY_AUTHOR_LIMIT]],
    }
