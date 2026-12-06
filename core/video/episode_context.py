"""what a wishlisted episode carries so its card looks like every other one:
the episode's title, overview, air date and still, the season's poster, and
the show's poster.

a request from the app that downloads straight away put an episode on the
wishlist with only its season and episode numbers (the app sends no poster),
so the card had no art and no title. every path that wishes for episodes
fills them from here, from TMDB, one season fetch per season.

never raises: TMDB down is a card with less on it, not a failed wish."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.episode_context")

_FIELDS = ("title", "overview", "air_date", "still_url")


def _engine():
    from core.video.enrichment.engine import get_video_enrichment_engine
    return get_video_enrichment_engine()


def fill_episode_context(tmdb_id: Any, episodes: List[Dict[str, Any]],
                         engine: Optional[Callable[[], Any]] = None) -> List[Dict[str, Any]]:
    """the same episodes with what TMDB knows filled in where they lack it
    (a value already there is kept). each season is fetched once."""
    if not episodes:
        return episodes
    get = engine or _engine
    seasons: Dict[int, Optional[Dict[str, Any]]] = {}
    out = []
    for e in episodes:
        e = dict(e)
        try:
            sn, en = int(e["season_number"]), int(e["episode_number"])
        except (KeyError, TypeError, ValueError):
            out.append(e)
            continue
        if sn not in seasons:
            try:
                seasons[sn] = get().tmdb_season(int(tmdb_id), sn)
            except Exception:  # noqa: BLE001 - less on the card, never a failed wish
                logger.debug("episode context: season %s of %s unreadable", sn, tmdb_id, exc_info=True)
                seasons[sn] = None
        season = seasons[sn] or {}
        if not e.get("season_poster_url") and season.get("poster_url"):
            e["season_poster_url"] = season["poster_url"]
        row = next((r for r in season.get("episodes") or [] if r.get("episode_number") == en), None)
        if row:
            for field in _FIELDS:
                if not e.get(field) and row.get(field):
                    e[field] = row[field]
        out.append(e)
    return out


def show_poster(tmdb_id: Any, engine: Optional[Callable[[], Any]] = None) -> Optional[str]:
    """the show's poster, or None.

    a show in the library answers TMDB with a redirect to its library title,
    and that was read as "no poster": every episode wished for a show you
    have part of (the usual reason to wish one) landed with an initials
    circle. a library show gets its library poster, the same url the
    manager's own wishlist adds store."""
    try:
        d = (engine or _engine)().tmdb_detail("show", int(tmdb_id))
    except Exception:  # noqa: BLE001
        logger.debug("episode context: show %s unreadable", tmdb_id, exc_info=True)
        return None
    if not d:
        return None
    redirect = d.get("redirect")
    if redirect:
        lib_id = redirect.get("id") if isinstance(redirect, dict) else None
        if redirect.get("source") == "library" and lib_id is not None:
            return f"/api/video/poster/show/{int(lib_id)}"
        return None
    return d.get("poster_url") or None


__all__ = ["fill_episode_context", "show_poster"]
