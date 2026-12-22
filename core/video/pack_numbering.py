"""Packs numbered another way than TMDB (#2861).

Dragon Ball Z Kai is 6 seasons in one country and 3 in another, a DVD release
cuts a show differently from its broadcast. The library stays on TMDB's
numbering; a show can say its PACKS are numbered by one of the other orderings
TMDB keeps for it (an "episode group"), and a pack's own SxxEyy is translated
onto TMDB's before anything is placed.

The translation is built once, when the choice is saved, and kept on the show
(``shows.pack_numbering``) as JSON::

    {"id": "<group id>", "name": "DVD order", "map": [[ps, pe, s, e], ...]}

so an import never waits on, or depends on, TMDB being reachable.

How a group's seasons are numbered: TMDB gives each one an ``order``. A group
named like specials is season 0. The rest keep their order, shifted up by one
when they start at 0 (most groups that have no specials group count from 0:
order 0 is "Season 1"). Episodes are numbered from 1 by their order within
their group.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

_SPECIALS = re.compile(r"^\s*(specials?|extras?|bonus|ova|season\s*0+)\b", re.IGNORECASE)

# TMDB's group types, for the picker
GROUP_TYPES = {1: "Original air date", 2: "Absolute", 3: "DVD", 4: "Digital",
               5: "Story arc", 6: "Production", 7: "TV"}


def describe_groups(raw: List[dict]) -> List[dict]:
    """TMDB's group list, trimmed for the picker."""
    out = []
    for g in raw or []:
        try:
            gtype = int(g.get("type") or 0)
        except (TypeError, ValueError):
            gtype = 0
        out.append({
            "id": str(g.get("id")),
            "name": str(g.get("name") or "").strip() or GROUP_TYPES.get(gtype, "Another order"),
            "type": gtype,
            "type_name": GROUP_TYPES.get(gtype, ""),
            "seasons": int(g.get("group_count") or 0),
            "episodes": int(g.get("episode_count") or 0),
            "description": str(g.get("description") or "").strip(),
        })
    return out


def build(group: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The stored translation for one TMDB episode group, or None when it
    maps no episodes."""
    if not isinstance(group, dict):
        return None
    seasons = [g for g in (group.get("groups") or []) if isinstance(g, dict)]
    regular = [g for g in seasons if not _SPECIALS.match(str(g.get("name") or ""))]
    orders = [int(g.get("order") or 0) for g in regular]
    shift = 1 if orders and min(orders) == 0 else 0
    rows: List[List[int]] = []
    seen = set()
    for g in seasons:
        if _SPECIALS.match(str(g.get("name") or "")):
            pack_season = 0
        else:
            pack_season = int(g.get("order") or 0) + shift
        eps = sorted((e for e in (g.get("episodes") or []) if isinstance(e, dict)),
                     key=lambda e: int(e.get("order") or 0))
        for i, e in enumerate(eps, start=1):
            s, n = e.get("season_number"), e.get("episode_number")
            if s is None or n is None or (pack_season, i) in seen:
                continue
            seen.add((pack_season, i))
            rows.append([pack_season, i, int(s), int(n)])
    if not rows:
        return None
    return {"id": str(group.get("id") or ""), "name": str(group.get("name") or "").strip(),
            "map": rows}


def dumps(numbering: Optional[Dict[str, Any]]) -> Optional[str]:
    return json.dumps(numbering, separators=(",", ":")) if numbering else None


def loads(raw: Any) -> Optional[Dict[str, Any]]:
    """The stored JSON back, or None for nothing or anything unreadable."""
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("map"), list):
        return None
    return data


def translation(numbering: Optional[Dict[str, Any]]) -> Optional[Dict[Tuple[int, int], Tuple[int, int]]]:
    """{(pack season, pack episode): (tmdb season, tmdb episode)} or None."""
    data = loads(numbering) if not isinstance(numbering, dict) else numbering
    if not data:
        return None
    out: Dict[Tuple[int, int], Tuple[int, int]] = {}
    for row in data.get("map") or []:
        try:
            ps, pe, s, e = (int(x) for x in row)
        except (TypeError, ValueError):
            continue
        out[(ps, pe)] = (s, e)
    return out or None
