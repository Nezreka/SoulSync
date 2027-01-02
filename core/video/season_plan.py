"""what "Grab season" asks for first: one pack, or the episodes one by one.

the button went episode by episode whatever the season pack preference said
(#3005), while the wishlist followed it (#2345). the rule here is the
wishlist's: a pack for enough missing episodes of a season that is done airing.
"""

from __future__ import annotations

from typing import List

PACK, EPISODES = "pack", "episodes"
# nobody chose: the episodes, and a pack when a wholly missing season found
# none of them (#2368)
DEFAULT_PLAN = [EPISODES, PACK]


def season_plan(mode: str, missing: int, min_missing: int, *,
                airing: bool = False, series_type: str = "") -> List[str]:
    """the steps in order, each tried when the one before found nothing"""
    if mode == "episodes_only":
        return [EPISODES]
    # daily shows number their own way, and a pack of a season that still airs
    # can't exist yet. the wishlist keeps anime out as well, nobody looks at
    # what it takes; here somebody pressed the button, and anime comes in packs
    # more than anything (#3225)
    fits = (missing >= max(2, min_missing) and not airing
            and str(series_type or "").lower() != "daily")
    if fits and mode == "packs_only":
        return [PACK]
    if fits and mode == "prefer_packs":
        return [PACK, EPISODES]
    return list(DEFAULT_PLAN)
