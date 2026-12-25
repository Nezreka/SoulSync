"""Which part of the collections page a collection belongs to (#2942).

A few hundred collections in one list is a wall. Three things split it up:

* ``auto_shelf``: worked out from the collection itself. a chart is a chart, a
  rule on the studio alone is a studio. An adopted one is only a list of
  titles, so it goes by the heading it stands under on the server, then by its
  name (a genre, a studio or a network the library has).
* ``shelf`` on the definition: a name somebody typed. it wins.
* the server's own order. Plex sorts by sort title, and Kometa and people who
  do it by hand put empty "separator" collections in between ("!010_!" titles).
  Those are read as headings here, and what follows each one is under it.

Nothing here talks to a server: the listing comes in, and what's needed of it
is kept in ``collection_server_order`` so the page doesn't have to ask again.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("video.collections.shelves")

# id, title: in the order they stand on the page
SHELVES: Tuple[Tuple[str, str], ...] = (
    ("seasonal", "Seasonal"), ("charts", "Charts"), ("awards", "Awards"),
    ("streaming", "Streaming"), ("universes", "Universes"), ("franchises", "Franchises"),
    ("genres", "Genres"), ("decades", "Decades"), ("studios", "Studios"),
    ("networks", "Networks"), ("directors", "Directors"), ("people", "People"),
    ("based_on", "Based on"), ("essentials", "Essentials"), ("lists", "Lists"),
    ("other", "Everything else"),
)
TITLES = dict(SHELVES)

_CHARTS = {"tmdb_chart", "imdb_chart"}
_PEOPLE = {"actor", "writer", "producer", "composer", "person"}
# one of these on its own is what the collection is about
_BY_FIELD = {"genre": "genres", "studio": "studios", "network": "networks", "director": "directors",
             "decade": "decades", "year": "decades", "franchise": "franchises"}
_ESSENTIAL = {"resolution", "rating", "critic_rating", "imdb_rating", "rt_rating", "added", "released",
              "watched", "runtime", "source"}

# what a heading or a collection is called, whole words. the first that fits
# wins, so the narrow ones come first
_WORDS: Tuple[Tuple[str, str], ...] = (
    ("seasonal", r"seasonal|holidays?|christmas|halloween|easter|thanksgiving|valentine s?|new year s?"),
    ("awards", r"awards?|oscars?|academy|emmys?|golden globes?|baftas?|cannes|sundance|festivals?|"
               r"palme d or|berlinale|critics choice|razzies?|cesars?"),
    ("charts", r"charts?|trending|popular|top (?:rated|\d+)|most (?:watched|popular|favorited|collected)|"
               r"box office|now playing"),
    ("based_on", r"based on"),
    ("streaming", r"streaming(?: services?)?"),
    ("universes", r"univers(?:e|es)|sagas?"),
    ("franchises", r"franchises?|movie series|film series"),
    ("genres", r"genres?"),
    ("decades", r"decades?|years?"),
    ("studios", r"studios?|production compan(?:y|ies)"),
    ("networks", r"networks?|channels?"),
    ("directors", r"directors?|filmmakers?"),
    ("people", r"actors?|actress(?:es)?|cast|people|producers?|writers?|composers?"),
    ("essentials", r"resolutions?|ratings?|content ratings?|essentials?|audio|aspect ratios?"),
)
_WORDS_RE = tuple((shelf, re.compile(rf"\b(?:{words})\b")) for shelf, words in _WORDS)

_DECADE = re.compile(r"^(?:the )?(?:(?:19|20)\d0|\d0) ?s\b|^best of (?:19|20)\d\d$")

# "!010_!Charts", "  !1_!": how Kometa sorts its separators
_KOMETA_SORT = re.compile(r"^\W*\d*_!")
# "── Studios ──", "=== Genres ===", "*** Charts"
_DRAWN = re.compile(r"^\s*([^\w\s'\"(\[#&.$])\1+|([^\w\s'\")\]!?.])\2+\s*$")


def plain(text: Any) -> str:
    """lower case, no accents, one space between words"""
    folded = unicodedata.normalize("NFKD", str(text or "")).casefold()
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return " ".join(re.findall(r"\w+", folded.replace("_", " ")))


def by_words(name: Any) -> Optional[str]:
    """the shelf a heading or a name says it is, or None"""
    text = plain(name)
    if not text:
        return None
    if _DECADE.match(text):
        return "decades"
    for shelf, words in _WORDS_RE:
        if words.search(text):
            return shelf
    return None


def of_definition(row: Dict[str, Any]) -> Optional[str]:
    """the shelf the definition itself says, None when it's only a list of titles"""
    if row.get("window_start") and row.get("window_end"):
        return "seasonal"
    body = row.get("definition") or {}
    if row.get("kind") == "list":
        source = str(body.get("source") or "").lower()
        if source in _CHARTS:
            return "charts"
        if source == "tmdb_union":
            return "universes"
        if source in ("tmdb_collection", "franchise"):
            return "franchises"
        if source == "tmdb_keyword":
            return by_words(body.get("query")) or "lists"
        if source == "static":
            return None
        return by_words(row.get("name")) or "lists"
    rules = [r for r in (body.get("rules") or []) if isinstance(r, dict) and r.get("field")]
    fields = {str(r["field"]) for r in rules}
    if fields & _PEOPLE:
        return "people"
    if len(fields) == 1 and next(iter(fields)) in _BY_FIELD:
        return _BY_FIELD[next(iter(fields))]
    if fields and fields <= _ESSENTIAL:
        return "essentials"
    return None


def auto_shelf(row: Dict[str, Any], *, heading: Any = None, known: Optional[Dict[str, str]] = None) -> str:
    """the shelf of one collection when nobody chose. ``known`` is
    {plain name: shelf} of the genres, studios and networks in the library"""
    found = of_definition(row) or by_words(heading)
    if found:
        return found
    name = plain(row.get("name"))
    if known:
        for text in (name, re.sub(r" (?:collection|movies|shows|films|tv)$", "", name)):
            if text in known:
                return known[text]
    return by_words(row.get("name")) or "other"


def known_names(hints: Dict[str, Iterable[str]]) -> Dict[str, str]:
    """{plain name: shelf} out of ``collection_name_hints``. a name that is
    several (a studio with a network) is what comes first here"""
    out: Dict[str, str] = {}
    for shelf in ("genres", "networks", "studios"):
        for name in (hints or {}).get(shelf) or ():
            key = plain(name)
            if key:
                out.setdefault(key, shelf)
    return out


def put_on_shelves(rows: List[Dict[str, Any]], hints: Dict[str, Iterable[str]]) -> List[Dict[str, Any]]:
    """each definition row (with its ``definition``) gets ``auto_shelf`` and
    ``shelf_title``, the group's name: the one it was put in, or the worked out
    one's"""
    known = known_names(hints)
    for row in rows:
        row["auto_shelf"] = auto_shelf(row, heading=row.get("server_heading"), known=known)
        row["shelf_title"] = row.get("shelf") or TITLES[row["auto_shelf"]]
    return rows


def refresh_order(db, source=None) -> int:
    """list the server's collections and keep their order. returns how many,
    raises what the server raises"""
    if source is None:
        from core.video.collections.sync import get_collection_source
        source = get_collection_source()
    if source is None or not hasattr(source, "list_collections"):
        return 0
    return db.remember_server_collections(source.server_name, source.list_collections())


def refresh_order_quietly(db, source=None) -> None:
    """after a sync or an adoption, where it's only a nicety"""
    try:
        refresh_order(db, source)
    except Exception:  # noqa: BLE001 - the last known order stays
        logger.debug("the server's collection order wasn't read", exc_info=True)


def is_heading(col: Dict[str, Any]) -> bool:
    """a separator: drawn or sorted as one, and with nothing in it. a smart
    collection and one with titles is never one, whatever it's called"""
    if col.get("smart") or int(col.get("count") or 0) > 1:
        return False
    name = str(col.get("name") or "")
    if _KOMETA_SORT.match(str(col.get("sort_title") or "")) and (
            plain(name).endswith("collections") or _DRAWN.search(name)):
        return True
    return bool(_DRAWN.search(name))


def heading_title(name: Any) -> str:
    """"── Studio Collections ──" is "Studio Collections" """
    text = re.sub(r"^[\W_]+|[\W_]+$", "", str(name or ""))
    return text or str(name or "").strip()


def _sort_key(col: Dict[str, Any]) -> Tuple[str, str]:
    """how Plex lines them up: the sort title, whatever the case, the name when
    it has none"""
    name = str(col.get("name") or "")
    return (str(col.get("sort_title") or name).casefold(), name.casefold())


def lay_out(listing: Iterable[Dict[str, Any]], marked: Optional[Dict[str, bool]] = None) -> List[Dict[str, Any]]:
    """the server's collections in the order the server shows them, library by
    library: each with ``place`` (its number), ``is_heading`` and ``heading``
    (the one above it, None before the first). ``marked`` is {server id: bool},
    what somebody said about a heading by hand"""
    marked = marked or {}
    libraries: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for col in listing:
        libraries.setdefault((str(col.get("media_type") or ""), str(col.get("section") or "")), []).append(col)
    out: List[Dict[str, Any]] = []
    for library in sorted(libraries):
        above: Optional[str] = None
        for col in sorted(libraries[library], key=_sort_key):
            chosen = marked.get(str(col.get("server_id")))
            heads = is_heading(col) if chosen is None else bool(chosen)
            if heads:
                above = heading_title(col.get("name"))
            out.append({**col, "place": len(out), "is_heading": heads, "heading": None if heads else above})
    return out
