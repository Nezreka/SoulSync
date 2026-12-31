"""Where each wanted title files into, and moving many at once (#2657).

The wishlist only showed a library for a second copy. A title's own wish went
wherever libraries.choose decided at grab time: a saved pick first, then the
4K profile, the libraries' rules, the default. After an import put eight
stand-up specials on a saved pick of Movies, two downloaded there before
anyone could see it.

  destinations()  every wanted title of a kind with the library it files
                  into now and why, whether a grab is on its way, whether it
                  already has files, and each library's folder, client
                  categories and quality profile.
  reassign()      pick a library for many titles at once, or hand them back
                  to the rules. the next search and retry use it; a grab
                  already on its way and files already in the library stay
                  where they are (Move to library moves files).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.wishlist_destinations")

_MAX_TITLES = 1000
WHY_WORDS = {"picked": "picked for this title", "assigned": "picked for this title",
             "profile": "its quality profile asks for 4K", "default": "the default library"}


def _why(why: str) -> str:
    if str(why or "").startswith("rule: "):
        return "matches the library's rule: " + why[len("rule: "):]
    return WHY_WORDS.get(str(why or ""), str(why or ""))


def _base(kind: str) -> str:
    """the kind of title a tab lists: the Anime tab's are shows"""
    return "movie" if kind == "movie" else "show"


def _wanted(db, kind: str, profile_id: Optional[int]) -> List[Dict[str, Any]]:
    """each wanted title once: its own wish rows only (a copy for another
    library is filed there by its card). while an anime library is usable
    'anime' is the anime shows and 'show' the rest, as the wishlist's tabs"""
    from database.video_database import anime_tmdb_sql
    wl_kind = "movie" if kind == "movie" else "episode"
    where = ["kind=?", "video_library_id IS NULL", "COALESCE(source, 'tmdb')='tmdb'"]
    args: list = [wl_kind]
    if kind == "anime":
        where.append(anime_tmdb_sql("video_wishlist.tmdb_id"))
    elif kind == "show":
        where.append("NOT " + anime_tmdb_sql("video_wishlist.tmdb_id"))
    if profile_id is not None:
        where.append("profile_id=?")
        args.append(int(profile_id))
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT tmdb_id, MAX(title) AS title, MAX(year) AS year, MAX(poster_url) AS poster_url, "
            "MAX(CASE WHEN library_id IS NOT NULL THEN 1 ELSE 0 END) AS owned, "
            "SUM(CASE WHEN status IN ('searching', 'downloading') THEN 1 ELSE 0 END) AS on_the_way, "
            "MAX(filed_library_id) AS filed "
            f"FROM video_wishlist WHERE {' AND '.join(where)} "
            "GROUP BY tmdb_id ORDER BY MAX(date_added) DESC LIMIT ?",
            (*args, _MAX_TITLES)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _on_side(db, kind: str, lib: Dict[str, Any]) -> bool:
    """while an anime library is usable the Anime tab offers Anime / Anime 4K
    and the TV tab the other tv libraries; moving a show across sides is the
    library manager's Move to library"""
    from core.video.libraries import ANIME_BUILTINS
    if kind == "movie" or not db.anime_side_on():
        return True
    return (lib.get("builtin") in ANIME_BUILTINS) == (kind == "anime")


def _libraries(db, kind: str) -> List[Dict[str, Any]]:
    """each usable library of the tab with what a grab filed there gets"""
    from core.video import quality_profile
    from core.video.libraries import client_routing, folder_for, list_libraries
    tab, kind = kind, _base(kind)
    names = {}
    try:
        names = {int(p["id"]): p.get("name") for p in quality_profile.list_profiles(db) or []}
    except Exception:   # noqa: BLE001 - a name is a label
        pass
    out = []
    for lib in list_libraries(db, kind):
        if not lib.get("usable") or not _on_side(db, tab, lib):
            continue
        folder = folder_for(lib)
        cats = {}
        for source in ("torrent", "usenet"):
            try:
                cats[source] = client_routing(db, folder, kind, source).get("category")
            except Exception:   # noqa: BLE001 - unreadable routing: the client's own
                cats[source] = None
        pid = int((lib.get("options") or {}).get("quality_profile_id") or 0)
        out.append({"id": lib["id"], "name": lib["name"], "folder": folder,
                    "torrent_category": cats["torrent"], "usenet_category": cats["usenet"],
                    "profile_id": pid, "profile_name": names.get(pid) if pid else None})
    return out


def _decide(db, kind: str, tmdb_id: int, title: Any) -> Optional[Dict[str, Any]]:
    from core.video.libraries import choose
    lib = choose(db, kind, tmdb_id=tmdb_id, title=title)
    if not lib:
        return None
    return {"id": lib["id"], "name": lib["name"], "why": lib["why"], "why_text": _why(lib["why"])}


def destinations(db, kind: str, *, profile_id: Optional[int] = None) -> Dict[str, Any]:
    """{titles: [...], libraries: [...]} for the tab ('movie', 'show' or
    'anime')"""
    titles = []
    for row in _wanted(db, kind, profile_id):
        try:
            dest = _decide(db, _base(kind), row["tmdb_id"], row["title"])
        except Exception:   # noqa: BLE001 - one title never ends the list
            logger.debug("destination for %s %s failed", kind, row["tmdb_id"], exc_info=True)
            dest = None
        titles.append({"tmdb_id": row["tmdb_id"], "title": row["title"], "year": row["year"],
                       "poster_url": row["poster_url"], "owned": bool(row["owned"]),
                       "on_the_way": int(row["on_the_way"] or 0), "destination": dest})
    return {"titles": titles, "libraries": _libraries(db, kind)}


def reassign(db, kind: str, tmdb_ids: List[int], library_id: Optional[int], *,
             adopt_profile: bool = False) -> Dict[str, Any]:
    """file these titles into ``library_id`` (None: back to automatic). each
    title's wish rows follow at once, so the library filter shows the new
    place and the next grab uses its folder and category. with
    ``adopt_profile`` the titles take the library's quality profile.
    {changed, titles: [...], on_the_way, owned}: how many have a grab on its
    way or files already, which stay where they are."""
    from core.video.libraries import assign_title, get_library
    tab, kind = kind, _base(kind)
    lib = get_library(db, library_id) if library_id else None
    if library_id and (not lib or lib.get("kind") != kind or not _on_side(db, tab, lib)):
        raise LookupError("No such %s library" % {"movie": "movie", "anime": "anime"}.get(tab, "TV"))
    pid = int((lib.get("options") or {}).get("quality_profile_id") or 0) if lib else 0
    wanted = {r["tmdb_id"]: r for r in _wanted(db, tab, None)}
    out, changed, on_the_way, owned = [], 0, 0, 0
    for tmdb in dict.fromkeys(int(t) for t in tmdb_ids):
        assign_title(db, kind, tmdb, library_id or None)
        dest = _decide(db, kind, tmdb, (wanted.get(tmdb) or {}).get("title"))
        if dest:
            db.stamp_filed_library(kind, tmdb, dest["id"])
        if adopt_profile and pid:
            db.set_title_profile_choice(kind, tmdb, pid)
        row = wanted.get(tmdb) or {}
        on_the_way += 1 if row.get("on_the_way") else 0
        owned += 1 if row.get("owned") else 0
        changed += 1
        out.append({"tmdb_id": tmdb, "destination": dest})
    return {"changed": changed, "titles": out, "on_the_way": on_the_way, "owned": owned}
