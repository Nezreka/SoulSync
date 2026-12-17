"""What stops a games wish from grabbing forever.

Dec 17: one NES Zelda wish made 4,263 downloads in seven hours. 103
distinct files, the same Soulseek file grabbed up to 376 times, every
other Zelda variant filed hundreds of times over, and the wish never
closed. Nothing counted: a failed download only blocked its file for the
catalog game it had been filed under, which kept changing, and a peer
that rejected instantly was asked again a second later.

Music and video have had these limits for a while (the music wishlist's
retry backoff, video's per-wish attempt cap and doubling search wait).
This module is the games side's version, kept pure where it can be:

- a hard budget of downloads per wish, counted on the wish itself (it
  survives Clear failed and restarts)
- a per-wish blocklist (game_wish_blocklist): a file, a checksum, or a
  peer that failed for the wish is never tried for it again
- a global breaker: more than BREAKER_MAX_GRABS downloads started in
  BREAKER_WINDOW_MIN minutes pauses all games acquisition until you resume
- a doubling search wait for wishes nothing turns up for
- variant tags, so "(Europe) (Rev 1) (Virtual Console)" is told apart from
  "(USA) (Rev A)"
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from utils.logging_config import get_logger

logger = get_logger("games_acq_guard")

#: downloads one wish may start before it stops and waits for you
WISH_ATTEMPT_BUDGET = 8
#: the breaker: this many downloads started inside the window pauses everything
BREAKER_MAX_GRABS = 30
BREAKER_WINDOW_MIN = 10
#: failures from one Soulseek peer before the wish stops asking that peer
PEER_FAIL_LIMIT = 3
#: searches that find nothing before the wait starts doubling
FREE_MISSES = 2
MAX_DELAY_HOURS = 168

_BREAKER_KEY = "acq_breaker"


def miss_delay_hours(misses: Any) -> int:
    """hours to wait after ``misses`` searches in a row turned up nothing:
    none for the first two, then 2, 4, 8 ... capped at a week"""
    try:
        n = int(misses or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= FREE_MISSES:
        return 0
    return min(MAX_DELAY_HOURS, 1 << min(n - FREE_MISSES, 20))


# ── blocklist entries ───────────────────────────────────────────────────
def ref_entry(ref_key: str) -> str:
    return f"ref:{ref_key}"


def sha1_entry(sha1: str) -> str:
    return f"sha1:{str(sha1).lower()}"


def peer_entry(username: str) -> str:
    return f"peer:{str(username).lower()}"


# ── variant tags ────────────────────────────────────────────────────────
_REGION_WORDS = frozenset({
    "usa", "europe", "japan", "world", "asia", "australia", "brazil", "canada", "china",
    "france", "germany", "hong kong", "italy", "korea", "mexico", "netherlands", "spain",
    "sweden", "taiwan", "uk", "united kingdom", "russia", "scandinavia", "latin america",
    "poland", "portugal", "denmark", "finland", "norway", "greece", "india", "israel",
    "south africa", "new zealand", "belgium", "austria", "switzerland", "ireland",
    "argentina", "chile", "unknown", "north america",
})
_LANG_RE = re.compile(r"^[a-z]{2}(?:-[a-z]{2,4})?$", re.IGNORECASE)
_TAG_RE = re.compile(r"\(([^()]*)\)")


def name_tags(name: str | None) -> tuple[frozenset[str], frozenset[str]]:
    """a No-Intro / Redump name's tags: (regions, edition). the edition is
    every tag that isn't a region or language list: revision, disc, and
    what release it is ("Virtual Console", "GameCube Edition")"""
    regions: set[str] = set()
    edition: set[str] = set()
    for raw in _TAG_RE.findall(str(name or "")):
        parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
        if not parts:
            continue
        if all(p in _REGION_WORDS for p in parts):
            regions.update(parts)
        elif all(_LANG_RE.match(p) for p in parts):
            continue
        else:
            edition.add(" ".join(raw.lower().split()))
    return frozenset(regions), frozenset(edition)


def has_tags(name: str | None) -> bool:
    return bool(_TAG_RE.search(str(name or "")))


def same_edition(a: str | None, b: str | None) -> bool:
    """the same release of a game, any region: "Chrono Cross (Japan, Asia)
    (Disc 1)" and "(USA, Canada) (Disc 1)" are; "Legend of Zelda, The
    (Europe) (Rev 1) (Virtual Console)" and "(USA) (Rev A)" aren't"""
    return name_tags(a)[1] == name_tags(b)[1]


def variant_label(name: str | None) -> str:
    """the tags of a name, as it says them: "(USA) (Rev A)" """
    return " ".join(f"({t})" for t in _TAG_RE.findall(str(name or "")))


# ── the breaker ─────────────────────────────────────────────────────────
def breaker_state(db) -> dict | None:
    """the pause, when the breaker tripped: {paused_at, reason, count,
    window_min}; None when acquisition runs"""
    try:
        raw = db.get_setting(_BREAKER_KEY)
    except Exception:  # noqa: BLE001 - unreadable reads as running
        logger.debug("games breaker state unreadable", exc_info=True)
        return None
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return state if isinstance(state, dict) and state.get("paused") else None


def trip_breaker(db, count: int, window_min: int = BREAKER_WINDOW_MIN) -> dict:
    reason = (f"{count} game downloads started in {window_min} minutes, more than the "
              f"{BREAKER_MAX_GRABS} limit. Something is looping; downloads are paused until you resume them.")
    state = {"paused": True, "paused_at": time.time(), "reason": reason,
             "count": int(count), "window_min": int(window_min)}
    db.set_setting(_BREAKER_KEY, json.dumps(state))
    logger.warning("games acquisition paused: %s", reason)
    return state


def resume(db) -> None:
    db.set_setting(_BREAKER_KEY, "")
