"""a member's asks, counted per kind (music, movies, TV, anime).

each kind has its own request limit (music.request_limit,
movies.request_limit, tv.request_limit, anime.request_limit): "5 movie asks
a week" is five movies, and a show or an album never spends it. an ask
counts toward:

  music    albums and tracks (grouped the way core.requests.music groups
           them) and music videos, from the music db's ask log
  movies   movie requests
  tv       show, season and episode requests, and YouTube videos (a
           channel's episode). a profile with no TV at all counts YouTube
           toward movies, so it never lands on a limit they can't see
  anime    show, season and episode requests of shows on the anime side.
           while the anime rows are live (core.permission_store) a show ask
           counts toward anime or TV by its show (one lookup for the window,
           db.anime_side_refs), and one whose request is gone (so whose
           show can't be told) counts toward both. before that an anime ask
           is a show ask, so both limits see every one and neither hands out
           a free one

every place that checks or shows a limit asks here, so "3 of 5 movie asks
left" is the same number on the Requests page, the ask sheet, Seerr, the
background scans and the People list.

a count that can't be read is None, and every caller treats None as a full
limit: an unreadable count never hands out a free ask.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Tuple

from core import permissions as P
from utils.logging_config import get_logger

logger = get_logger("requests.asks")

KINDS = P.LIMIT_KINDS

# the video request kinds behind each video limit (youtube placed per profile)
_VIDEO_KINDS = {"movies": ("movie",), "tv": ("show", "season", "episode"),
                "anime": ("show", "season", "episode")}
_SHOW_KINDS = ("show", "season", "episode")


def kinds_shown(anime_side: bool) -> Tuple[str, ...]:
    """the kinds a limit list shows: anime only while there is an anime library."""
    return tuple(k for k in KINDS if anime_side or k != "anime")


def _music_db(db=None):
    if db is not None:
        return db
    from core.permission_store import profile_db
    return profile_db()


def _video_db(db=None):
    if db is not None:
        return db
    from api.video import get_video_db
    return get_video_db()


def video_kinds(kind: str, perms: Optional[Mapping[str, Any]] = None) -> Tuple[str, ...]:
    """the video request kinds that count toward the movies or tv limit."""
    out = _VIDEO_KINDS[kind]
    if P.ask_limit_kind("youtube", perms) == kind:
        out = out + ("youtube",)
    return out


def music_asks_used(profile_id, days, music_db=None) -> Optional[int]:
    """album and track asks plus music video requests, in the last ``days`` days."""
    try:
        db = _music_db(music_db)
        conn = db._get_connection()
        try:
            used = len(db.music_request_asks_since(conn.cursor(), int(profile_id), int(days)))
        finally:
            conn.close()
        return used + int(db.count_music_video_requests_since(int(profile_id), int(days)) or 0)
    except Exception:  # noqa: BLE001 - see the module doc: None is a full limit
        logger.warning("music ask count failed for profile %s", profile_id, exc_info=True)
        return None


def _anime_rows_live() -> bool:
    try:
        from core.permission_store import anime_rows_live
        return bool(anime_rows_live())
    except Exception:  # noqa: BLE001 - can't say: every show ask counts toward both
        return False


def _split_show_asks(db, profile_id, days, kind: str, kinds: Tuple[str, ...]) -> int:
    """the asks toward tv or anime once a show ask counts toward its own
    show's kind: (kind, show tmdb id) for each logged ask in the window,
    joined to its request (the log keeps no tmdb id; request ids are never
    reused), the shows placed in one lookup. an ask of no known kind, or a
    show ask whose request is gone, counts toward both. raises when it
    can't be read."""
    marks = ",".join("?" * len(kinds))
    conn = db._get_connection()
    try:
        rows = conn.execute(
            "SELECT l.kind, r.tmdb_id FROM video_request_log l "
            "LEFT JOIN video_requests r ON r.id = l.request_id "
            "WHERE l.profile_id = ? AND l.created_at >= datetime('now', ?) "
            "AND (l.kind IS NULL OR l.kind IN (%s))" % marks,
            [int(profile_id), "-%d days" % int(days), *kinds]).fetchall()
    finally:
        conn.close()
    shows = {int(t) for k, t in rows if k in _SHOW_KINDS and t}
    anime = set(db.anime_side_refs(tmdb_ids=sorted(shows))["tmdb_ids"]) if shows else set()
    used = 0
    for k, t in rows:
        if k not in _SHOW_KINDS or not t:
            used += 1                    # unknown kind, youtube, or a show that can't be told
        elif (int(t) in anime) == (kind == "anime"):
            used += 1
    return used


def video_asks_used(profile_id, days, kind: str, video_db=None,
                    perms: Optional[Mapping[str, Any]] = None) -> Optional[int]:
    """movie asks (kind 'movies'), show, episode and YouTube asks ('tv'), or
    show and episode asks ('anime'). while the anime rows are live a show
    ask counts toward tv or anime by its show (_split_show_asks)."""
    try:
        db = _video_db(video_db)
        if kind in ("tv", "anime") and _anime_rows_live():
            return _split_show_asks(db, profile_id, days, kind, video_kinds(kind, perms))
        used = db.count_video_requests_since(
            int(profile_id), int(days), kinds=video_kinds(kind, perms))
        return None if used is None else int(used)
    except Exception:  # noqa: BLE001
        logger.warning("video ask count failed for profile %s", profile_id, exc_info=True)
        return None


def asks_used(profile_id, days, kind: str, *, perms: Optional[Mapping[str, Any]] = None,
              music_db: Any = None, video_db: Any = None) -> Optional[int]:
    """the asks this profile made in the window toward one kind's limit."""
    if kind not in KINDS:
        raise ValueError("asks_used(): kind is one of %s" % ", ".join(KINDS))
    if kind == "music":
        return music_asks_used(profile_id, days, music_db)
    return video_asks_used(profile_id, days, kind, video_db, perms)


def quota_for(perms: Optional[Mapping[str, Any]], kind: str, *,
              is_admin: bool = False) -> Optional[Dict[str, int]]:
    """{limit, days} when this kind is limited for the map, else None
    (admins and n 0 are never counted)."""
    if is_admin:
        return None
    lim = P.limit_of(perms, kind)
    if lim["n"] <= 0:
        return None
    return {"limit": lim["n"], "days": lim["days"]}


def status(profile_id, perms: Optional[Mapping[str, Any]], kind: str, *, is_admin: bool = False,
           music_db: Any = None, video_db: Any = None) -> Optional[Dict[str, Any]]:
    """{kind, limit, days, used, remaining} for one kind, None when it isn't
    limited. an unreadable count reads as the whole limit spent."""
    quota = quota_for(perms, kind, is_admin=is_admin)
    if quota is None:
        return None
    used = asks_used(profile_id, quota["days"], kind, perms=perms, music_db=music_db, video_db=video_db)
    used = quota["limit"] if used is None else int(used)
    return {"kind": kind, "limit": quota["limit"], "days": quota["days"], "used": used,
            "remaining": max(0, quota["limit"] - used)}


__all__ = ["KINDS", "kinds_shown", "video_kinds", "music_asks_used", "video_asks_used", "asks_used", "quota_for", "status"]
