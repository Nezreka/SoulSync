"""what an approved movie or tv request is actually doing (#2467).

"On the way" said nothing about whether soulsync had searched, found nothing,
turned every release down, or was downloading. each approved row that hasn't
arrived gets ``search``:

  stage            importing | downloading | not_released | refused |
                   not_found | waiting | gave_up
  searches         fruitless searches in a row (the wishlist's counter)
  last_search_at   when it was last searched (utc, like every other stamp)
  refusal          why the best release found was turned down, when one was
  next_search_at   when the wishlist automation will search it again (utc),
                   None while it's off or when no search is coming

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


# a search is coming only for these: downloading, importing and not-out-yet
# rows aren't searched, and a given-up one never is again
_SEARCHED_NEXT = ("waiting", "not_found", "refused")


def next_search_at(searches: int, last_search_at: Optional[str], drain_next: Optional[str]) -> Optional[str]:
    """the later of the drain's next run and the row's backoff
    (core/video/wishlist_backoff.py), as a naive utc stamp"""
    if not drain_next:
        return None
    from datetime import datetime, timedelta

    from core.video.wishlist_backoff import retry_delay_hours
    due = None
    delay = retry_delay_hours(searches)
    if last_search_at and delay:
        try:
            due = datetime.strptime(str(last_search_at)[:19], "%Y-%m-%d %H:%M:%S") + timedelta(hours=delay)
        except ValueError:
            due = None
    try:
        drain = datetime.strptime(str(drain_next)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    if due is None or drain >= due:
        return drain.strftime("%Y-%m-%d %H:%M:%S")
    # due between runs: the first run at or after it. the drain repeats on
    # its own clock, so the run that takes it is the next one past `due`
    return due.strftime("%Y-%m-%d %H:%M:%S")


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
    drains: Dict[str, Optional[str]] = {}

    def drain_next(kind: str) -> Optional[str]:
        media = "movie" if kind == "movie" else "episode"
        if media not in drains:
            try:
                from core.automation.handlers.video_process_wishlist import drain_next_run
                drains[media] = drain_next_run(media)
            except Exception:  # noqa: BLE001 - no next search shown
                logger.debug("request progress: drain schedule unreadable", exc_info=True)
                drains[media] = None
        return drains[media]

    # Older database adapters expose only the single-request method.
    states = None
    if hasattr(db, "request_search_states"):
        try:
            states = db.request_search_states(want)
        except Exception:  # noqa: BLE001 - this annotation is optional
            logger.debug("request progress: search states unreadable", exc_info=True)
            states = [{} for _ in want]

    for i, r in enumerate(want):
        kind, tid = r["kind"], int(r["tmdb_id"])
        sn, en = r.get("season_number"), r.get("episode_number")
        try:
            if states is not None:
                search = states[i]
            else:
                search = db.request_search_state(kind, tid, profile_id=int(r.get("profile_id") or 1),
                                                 season_number=sn, episode_number=en) or {}
        except Exception:  # noqa: BLE001
            logger.debug("request progress: search state unreadable", exc_info=True)
            search = {}
        stage = stage_of(r.get("state"), search,
                         downloading=_downloading(keys, kind, tid, sn, en),
                         importing=_downloading(importing_keys, kind, tid, sn, en))
        searches = int(search.get("searches") or 0)
        r["search"] = {
            "stage": stage,
            "searches": searches,
            "last_search_at": search.get("last_search_at"),
            "refusal": search.get("refusal"),
            "next_search_at": (next_search_at(searches, search.get("last_search_at"), drain_next(kind))
                               if stage in _SEARCHED_NEXT else None),
        }
