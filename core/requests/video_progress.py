"""what an approved movie or tv request is actually doing (#2467).

"On the way" said nothing about whether soulsync had searched, found nothing,
turned every release down, or was downloading. each approved row that hasn't
arrived gets ``search``:

  stage            importing | downloading | not_released | refused |
                   not_found | waiting | gave_up
  searches         fruitless searches in a row (the wishlist's counter)
  last_search_at   when it was last searched (utc, like every other stamp)
  refusal          why the best release found was turned down, when one was

everything here is read from what the wishlist and the downloads table
already record; nothing new is stored.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("requests.video_progress")

# a request still on its way (or partly, or given up on) is worth explaining
_EXPLAINED = ("on_the_way", "partial", "failed")


def _downloading(keys: set, kind: str, tmdb_id: int, season=None, episode=None) -> bool:
    tid = str(tmdb_id)
    for k in keys:
        if k[1] != tid:
            continue
        if kind == "movie":
            if k[0] == "movie":
                return True
        elif k[0] in ("episode", "season"):
            if kind != "episode":
                return True
            if k[0] == "season" and int(k[2]) == int(season or 0):
                return True
            if k[0] == "episode" and (int(k[2]), int(k[3])) == (int(season or 0), int(episode or 0)):
                return True
    return False


def stage_of(state: Optional[str], search: Dict[str, Any], *, downloading: bool, importing: bool) -> str:
    """the one word for where it is, most telling first"""
    if importing:
        return "importing"
    if downloading:
        return "downloading"
    if state == "failed":
        return "gave_up"
    if search.get("wanted", 0) and search.get("unreleased", 0) >= search.get("wanted", 0):
        return "not_released"
    if search.get("refusal"):
        return "refused"
    if search.get("searches", 0) > 0:
        return "not_found"
    return "waiting"


def annotate(db, rows: Iterable[Dict[str, Any]], active: Optional[List[Dict[str, Any]]] = None) -> None:
    want = [r for r in rows or () if r.get("status") == "approved" and r.get("state") in _EXPLAINED
            and r.get("acquisition") != "manual" and not r.get("awaiting_selection")
            and r.get("kind") in ("movie", "show", "episode")]
    if not want:
        return
    try:
        from core.automation.handlers.video_process_wishlist import active_download_keys
        active = db.get_active_video_downloads() if active is None else active
        keys = active_download_keys(active)
        importing_keys = active_download_keys([d for d in active if d.get("status") == "importing"])
    except Exception:  # noqa: BLE001 - the words fall back to what was there
        logger.debug("request progress: active downloads unreadable", exc_info=True)
        keys, importing_keys = set(), set()
    for r in want:
        kind, tid = r["kind"], int(r["tmdb_id"])
        sn, en = r.get("season_number"), r.get("episode_number")
        try:
            search = db.request_search_state(kind, tid, profile_id=int(r.get("profile_id") or 1),
                                             season_number=sn, episode_number=en) or {}
        except Exception:  # noqa: BLE001
            logger.debug("request progress: search state unreadable", exc_info=True)
            search = {}
        r["search"] = {
            "stage": stage_of(r.get("state"), search,
                              downloading=_downloading(keys, kind, tid, sn, en),
                              importing=_downloading(importing_keys, kind, tid, sn, en)),
            "searches": int(search.get("searches") or 0),
            "last_search_at": search.get("last_search_at"),
            "refusal": search.get("refusal"),
        }
