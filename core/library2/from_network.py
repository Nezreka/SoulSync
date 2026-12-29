"""what MetaSync knows about an album or an artist where the library knows nothing.

a blank genre list or label on a page is filled from the depot
(core/metasync_depot, answers MetaSync gave before), under a key of its own so
the page can say where it's from. it's only shown: tagging and importing decide
for themselves what they take. nothing in the depot yet: MetaSync is asked in
the background, and the next look has it.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.from_network")

_TABLES = {"album": "lib2_albums", "artist": "lib2_artists"}
_BLANKS = {"album": ("genres", "label"), "artist": ("genres",)}
MOST_GENRES = 5


def _words(rows: List[Dict[str, Any]], kind: str) -> List[str]:
    """the values somebody stands behind, strongest first"""
    from core import metasync_depot as depot
    out: List[str] = []
    for r in rows:
        value = r["value"]
        if r["is_local"] or r["effective_tier"] == depot.TIER_UNVERIFIED and depot.is_network_reflected(r):
            continue
        for word in value if isinstance(value, list) else [value]:
            word = str(word).strip() if isinstance(word, (str, int)) else ""
            if word and word.lower() not in {w.lower() for w in out}:
                out.append(word)
    return out[:MOST_GENRES if kind == "genres" else 1]


def fill(db: Any, config: Any, kind: str, id: int, data: Dict[str, Any]) -> None:
    """``data["from_network"] = {"genres": [...], "label": "..."}``, only what's
    blank and known. never raises: a page without it is the page as it was"""
    blank = [f for f in _BLANKS[kind] if not data.get(f)]
    if not blank or config is None or config.get("metasync.depot_enabled", True) is False:
        return
    try:
        from core import metasync_depot as depot
        if depot.is_idle(db, config.get):
            return
        with db._get_connection() as conn:
            row = conn.execute(f"SELECT soul_id, genres_locked FROM {_TABLES[kind]} WHERE id = ?", (int(id),)).fetchone()
        subject: Optional[str] = row[0] if row else None
        if not subject:
            return
        if row[1]:                          # emptied by hand, and it stays that way
            blank = [f for f in blank if f != "genres"]
        found: Dict[str, Any] = {}
        for field in blank:
            words = _words(depot.get_fields(db, subject, field), field)
            if words:
                found[field] = words if field == "genres" else words[0]
        if found:
            data["from_network"] = found
        if len(found) < len(blank):
            depot.ask_network_soon(db, config.get, {kind: [subject]})
    except Exception as exc:  # noqa: BLE001 - see above
        logger.debug("nothing from metasync for %s %s: %s", kind, id, exc)


__all__ = ["fill"]
