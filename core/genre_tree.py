"""genre roll-up (#2373): a genre off the whitelist becomes its nearest parent
that's on it, instead of being dropped. Pop Punk -> Punk Rock, Deep House ->
House. no parent on the whitelist: dropped, as before.

the tree is beets' genres-tree.yaml (MIT, credited in genre_tree_data.json),
converted to child -> parent, with SoulSync's fixes on top (``_FIXES``) so the
copy can be refreshed from beets without losing them. the user's own
``child -> parent`` lines (``genre_whitelist.parents``) override both.

one Max genres (``genre_whitelist.max_genres``) limits every path that writes
genres: downloads, retag, enrichment, cleanup. installs that had only the
Genre Enrichment job's own limit start at that value.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("genre_tree")

# beets' tree, corrected where it's wrong (the issue's two, both verified
# against the converted copy: dance-pop sat under post-disco, contemporary r&b
# under blues)
_FIXES = {
    "dance-pop": "pop",
    "dance pop": "pop",
    "contemporary r&b": "r&b",
}

DEFAULT_MAX_GENRES = 5
MAX_GENRES_RANGE = (1, 20)
_DEPTH = 24  # a cycle in someone's overrides stops here


def _norm(genre: Any) -> str:
    from core.genre_filter import _normalize_for_match
    return _normalize_for_match(genre)


@lru_cache(maxsize=1)
def builtin_parents() -> Dict[str, str]:
    """normalized child -> normalized parent: beets' tree plus the fixes"""
    path = os.path.join(os.path.dirname(__file__), "genre_tree_data.json")
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh).get("parents", {})
    except Exception as e:  # noqa: BLE001 - no tree: nothing rolls up
        logger.warning("genre tree unreadable (%s): genres won't roll up", e)
        raw = {}
    out = {_norm(c): _norm(p) for c, p in raw.items() if _norm(c) and _norm(p)}
    out.update({_norm(c): _norm(p) for c, p in _FIXES.items()})
    return out


_LINE = re.compile(r"^\s*(.+?)\s*(?:->|→|=>|>)\s*(.+?)\s*$")


def parse_overrides(value: Any) -> Dict[str, str]:
    """the user's ``child -> parent`` lines (a list of lines, or one text)"""
    if isinstance(value, dict):
        items: Iterable[str] = (f"{k} -> {v}" for k, v in value.items())
    elif isinstance(value, str):
        items = value.splitlines()
    elif isinstance(value, list):
        items = (str(x) for x in value)
    else:
        return {}
    out: Dict[str, str] = {}
    for line in items:
        m = _LINE.match(str(line or ""))
        if not m:
            continue
        child, parent = _norm(m.group(1)), _norm(m.group(2))
        if child and parent and child != parent:
            out[child] = parent
    return out


def parents_for(config_manager: Any = None) -> Dict[str, str]:
    tree = builtin_parents()
    if config_manager is None:
        return tree
    overrides = parse_overrides(config_manager.get("genre_whitelist.parents", None))
    if not overrides:
        return tree
    merged = dict(tree)
    merged.update(overrides)
    return merged


def nearest_allowed(genre: Any, allowed: Iterable[str], parents: Dict[str, str]) -> Optional[str]:
    """the normalized nearest ancestor of ``genre`` that's in ``allowed``
    (itself counts), or None. the nearest only: Pop Punk -> Punk Rock, not
    also Rock"""
    allowed = allowed if isinstance(allowed, (set, frozenset, dict)) else set(allowed)
    node = _norm(genre)
    seen = set()
    for _ in range(_DEPTH):
        if not node or node in seen:
            return None
        if node in allowed:
            return node
        seen.add(node)
        node = parents.get(node)
    return None


def explain_rollup(original: List[str], filtered: List[str], config_manager: Any):
    """what the filter did to each genre, for a preview: ({genre: parent}
    rolled up, [genre] dropped). kept ones are in neither"""
    from core.genre_filter import DEFAULT_GENRES, _normalize_for_match
    user = config_manager.get("genre_whitelist.genres", None) if config_manager else None
    whitelist = user if isinstance(user, list) and user else DEFAULT_GENRES
    spelled = {}
    for g in whitelist:
        spelled.setdefault(_normalize_for_match(g), g)
    parents = parents_for(config_manager) if roll_up_enabled(config_manager) else None
    out_keys = {_normalize_for_match(g) for g in filtered}
    rolled: Dict[str, str] = {}
    dropped: List[str] = []
    for g in original:
        key = _normalize_for_match(g)
        if key in spelled:
            continue
        up = nearest_allowed(key, spelled, parents) if parents is not None else None
        if up is not None and up in out_keys:
            rolled[g] = spelled[up]
        else:
            dropped.append(g)
    return rolled, dropped


def roll_up_enabled(config_manager: Any) -> bool:
    if config_manager is None:
        return False
    return bool(config_manager.get("genre_whitelist.roll_up", True))


def max_genres(config_manager: Any = None) -> int:
    """the one limit on how many genres a file or entity keeps"""
    low, high = MAX_GENRES_RANGE
    candidates: List[Any] = []
    if config_manager is not None:
        candidates.append(config_manager.get("genre_whitelist.max_genres", None))
        job = config_manager.get("repair.jobs.genre_enrichment.settings", None)
        if isinstance(job, dict):
            candidates.append(job.get("max_genres"))
    for v in candidates:
        if isinstance(v, bool):
            continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if low <= n <= high:
            return n
    return DEFAULT_MAX_GENRES


__all__ = ["DEFAULT_MAX_GENRES", "builtin_parents", "explain_rollup", "max_genres", "nearest_allowed",
           "parents_for", "parse_overrides", "roll_up_enabled"]
