"""Which provider's genres an album or artist keeps (#2487).

Album genres came from whichever provider ran last and had any, so a library
mixed two vocabularies (Apple's "Electronic", Deezer's "Electro"). Every
provider write of genres now records who wrote them (``genres_source``), and
with a genre source order set (Settings > Library > Genres), a provider only
replaces genres written by one that ranks the same or lower. Genres written
before this (no source recorded) can always be replaced, once. An enrichment
worker, which otherwise fills empty fields only, replaces a lower ranked
source's too, and leaves those without a source alone (#3211).

With no order set (the default) nothing changes: the last provider that has
genres wins, as before, and only the source is recorded.

An album whose genres one decision settled for the library and its files
(``genres_decided``, #3217, core/library2/one_genre.py) keeps them: only a
source the settings name takes it over, or any provider when all there was were
the artist's genres.

``unify_names`` (off by default) spells the cross-provider pairs one way, so
Electro and Electronic are one genre whoever wrote them.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, List, Optional, Sequence

ORDER_KEY = "genre_whitelist.source_order"          # a full order, set by hand
PREFERRED_KEY = "genre_whitelist.preferred_source"   # the settings page: one source first
UNIFY_KEY = "genre_whitelist.unify_names"

# the ranking used after the providers the order names (and for the default
# order the settings page offers): core/metadata/genre_enrichment's confidence
CONFIDENCE_ORDER = ("discogs", "spotify", "deezer", "lastfm", "itunes", "audiodb",
                    "musicbrainz", "tidal", "qobuz")

# the same genre as two providers spell it -> one spelling
UNIFIED_NAMES = {
    "electro": "Electronic",
    "films/games": "Soundtrack",
    "film scores": "Soundtrack",
    "film score": "Soundtrack",
    "game scores": "Soundtrack",
    "video game": "Soundtrack",
    "video game music": "Soundtrack",
    "soundtracks": "Soundtrack",
    "hip hop": "Hip-Hop",
    "hip-hop/rap": "Hip-Hop",
    "rap/hip hop": "Hip-Hop",
    "r&b/soul": "R&B",
    "rnb": "R&B",
}


def _config():
    try:
        from core.settings import config_manager
        return config_manager
    except Exception:  # noqa: BLE001 - no settings: the defaults
        return None


def source_order(config_manager: Any = None) -> List[str]:
    """the providers in preference order, [] when no order is set"""
    cfg = config_manager or _config()
    raw = cfg.get(ORDER_KEY, None) if cfg is not None else None
    if not isinstance(raw, (list, tuple)) or not raw:
        preferred = str((cfg.get(PREFERRED_KEY, "") if cfg is not None else "") or "").strip().lower()
        if not preferred:
            return []
        raw = [preferred, *[p for p in CONFIDENCE_ORDER if p != preferred]]
    out: List[str] = []
    for item in raw:
        name = str(item or "").strip().lower()
        if name and name not in out:
            out.append(name)
    return out


def named_order(config_manager: Any = None) -> List[str]:
    """only the sources the settings name, first one first: the ones a person
    asked for, without the order the rest are ranked in"""
    cfg = config_manager or _config()
    raw = cfg.get(ORDER_KEY, None) if cfg is not None else None
    if isinstance(raw, (list, tuple)) and raw:
        return source_order(cfg)
    return source_order(cfg)[:1]


def gives_way(conn, table: str, entity_id: int, provider: Optional[str], *, config_manager: Any = None) -> bool:
    """may ``provider`` write this row's genres, or were they decided (#3217)"""
    if table != "lib2_albums" or "genres_decided" not in {
            r[1] for r in conn.execute("PRAGMA table_info(lib2_albums)").fetchall()}:
        return True
    row = conn.execute("SELECT genres, genres_source, genres_decided FROM lib2_albums WHERE id=?",
                       (int(entity_id),)).fetchone()
    if row is None or not row[2] or row[0] in (None, "", "[]"):
        return True
    asks, wrote = str(provider or "").strip().lower(), str(row[1] or "").strip().lower()
    if wrote == "artist" and asks in CONFIDENCE_ORDER:
        return True
    named = named_order(config_manager)
    return asks in named and (wrote not in named or named.index(asks) <= named.index(wrote))


def unify_on(config_manager: Any = None) -> bool:
    cfg = config_manager or _config()
    return bool(cfg.get(UNIFY_KEY, False)) if cfg is not None else False


def rank(provider: Optional[str], order: Sequence[str]) -> int:
    """lower is preferred: the order first, then the confidence order"""
    name = str(provider or "").strip().lower()
    if name in order:
        return order.index(name)
    tail = [p for p in CONFIDENCE_ORDER if p not in order]
    return len(order) + (tail.index(name) if name in tail else len(tail))


def may_replace(existing_source: Optional[str], provider: Optional[str],
                order: Sequence[str]) -> bool:
    """may ``provider`` replace genres ``existing_source`` wrote"""
    if not order or not existing_source or not provider:
        return True
    return rank(provider, order) <= rank(existing_source, order)


def outranks(conn, table: str, entity_id: int, provider: Optional[str], *, config_manager: Any = None) -> bool:
    """do a worker's genres replace the ones there? only with an order set, and
    only those of a source the order puts below ``provider``"""
    order = source_order(config_manager)
    if not provider or "genres_source" not in {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}:
        return False
    row = conn.execute(f"SELECT genres_source FROM {table} WHERE id=?", (int(entity_id),)).fetchone()
    wrote = str((row[0] if row is not None else "") or "").strip()
    if table == "lib2_albums" and wrote == "artist":
        return True         # the artist's genres only kept the place (#3217)
    if not order:
        return False
    return bool(wrote) and rank(provider, order) < rank(wrote, order)


def unify(names: Iterable[Any]) -> List[str]:
    """each name in its one spelling, each once, in order"""
    out: List[str] = []
    seen = set()
    for name in names or ():
        text = str(name or "").strip()
        if not text:
            continue
        text = UNIFIED_NAMES.get(text.casefold(), text)
        if text.casefold() not in seen:
            seen.add(text.casefold())
            out.append(text)
    return out


def genres_for_write(conn, table: str, entity_id: int, provider: Optional[str], names: Any,
                     *, config_manager: Any = None) -> Optional[str]:
    """the JSON to write as ``table``'s genres for this provider's answer, or
    None when the order says the genres already there win"""
    if names is None:
        return None
    if isinstance(names, str):
        try:
            parsed = json.loads(names)
            names = parsed if isinstance(parsed, list) else [names]
        except (TypeError, ValueError):
            names = [names]
    names = list(names)
    if not gives_way(conn, table, entity_id, provider, config_manager=config_manager):
        return None
    order = source_order(config_manager)
    if order and provider:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if "genres_source" in cols:
            row = conn.execute(f"SELECT genres_source FROM {table} WHERE id=?", (int(entity_id),)).fetchone()
            if row is not None and not may_replace(row[0], provider, order):
                return None
    if unify_on(config_manager):
        names = unify(names)
    return json.dumps(names)


def record_source(conn, table: str, entity_id: int, provider: Optional[str]) -> None:
    """who wrote this row's genres; a locked row keeps what it had"""
    if not provider:
        return
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if "genres_source" not in cols:
        return
    lock = " AND COALESCE(genres_locked,0)=0" if "genres_locked" in cols else ""
    conn.execute(f"UPDATE {table} SET genres_source=? WHERE id=?{lock}",
                 (str(provider).strip().lower(), int(entity_id)))


__all__ = ["ORDER_KEY", "PREFERRED_KEY", "UNIFY_KEY", "CONFIDENCE_ORDER", "UNIFIED_NAMES", "source_order",
           "named_order", "gives_way", "unify_on", "rank", "may_replace", "outranks", "unify", "genres_for_write", "record_source"]
