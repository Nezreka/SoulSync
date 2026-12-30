"""movies and shows for plugins, seen with the eyes of one person: a kind they
have no access to isn't there, and neither is a title over their rating limit or
in a library that is hidden from them.
"""

from __future__ import annotations

import json
from contextlib import closing
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

KINDS = ("movie", "show")
SORTS = {"title": "COALESCE(NULLIF(t.sort_title, ''), t.title) COLLATE NOCASE, t.id",
         "added": "t.added_at DESC, t.id DESC", "year": "t.year DESC, t.title COLLATE NOCASE",
         "rating": "COALESCE(t.imdb_rating, t.rating) DESC, t.id", "random": "RANDOM()"}
_TABLES = {"movie": "movies", "show": "shows"}


class Nothing(Exception):  # noqa: N818
    """this person has no movies and shows here. the words are for the plugin"""


class Eyes(NamedTuple):
    profile: int
    videos: Any             # the video database
    rules: Any              # core.profile_visibility.ProfileRules
    admin: bool = False


def eyes(db: Any, profile: int) -> Eyes:
    from api.video import get_video_db
    from api.video.kids import _with_hidden_libraries, feed_cap
    from core import sides
    from core.permissions import is_admin_row
    from core.profile_visibility import ProfileRules
    if sides.is_off("video"):
        raise Nothing("Movies and shows are switched off on this server")
    row = db.get_profile(int(profile))
    cap, sees = feed_cap(row)
    if not sees:
        raise Nothing("This profile has no movies and shows")
    cap = _with_hidden_libraries(cap, {"is_admin": is_admin_row(row), "profile_id": int(profile)})
    return Eyes(int(profile), get_video_db(), ProfileRules(profile_id=int(profile), video_cap=cap), is_admin_row(row))


def visible(who: Eyes, kind: str, ids: Iterable[int]) -> set:
    from core.profile_visibility import visible_ids
    return visible_ids(kind, ids, rules=who.rules, video_db=who.videos)


def _list(raw: Any) -> List[str]:
    return [str(g) for g in json.loads(raw or "[]") if g]


def titles(who: Eyes, kind: str, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    """what is known of these, without the ones this person doesn't see"""
    seen = visible(who, kind, ids)
    if not seen:
        return {}
    table = _TABLES[kind]
    maker = "t.studio" if kind == "movie" else "t.network"
    here = "t.has_file" if kind == "movie" else (
        "EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = t.id AND e.has_file = 1)")
    with closing(who.videos._get_connection()) as conn:
        rows = conn.execute(
            f"SELECT t.id, t.title, t.year, t.overview, t.runtime_minutes, t.content_rating, "
            f"COALESCE(t.imdb_rating, t.rating), {maker}, t.tmdb_id, t.imdb_id, {here}, t.added_at, "
            f"(SELECT json_group_array(g.name) FROM {kind}_genres mg JOIN genres g ON g.id = mg.genre_id "
            f" WHERE mg.{kind}_id = t.id) "
            f"FROM {table} t WHERE t.id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(seen)),)).fetchall()
    return {int(r[0]): {
        "kind": kind, "id": int(r[0]), "title": r[1] or "", "year": r[2], "overview": r[3] or "",
        "minutes": r[4], "age_rating": r[5] or None, "rating": r[6],
        "studio" if kind == "movie" else "network": r[7] or None, "tmdb_id": r[8], "imdb_id": r[9] or None,
        "here": bool(r[10]), "added_at": r[11], "genres": _list(r[12])} for r in rows}


def _seen(who: Eyes, kind: str) -> List[int]:
    """the movies they watched, here or on the media server, and the shows they began"""
    from core.player.guide_data import watched_ids
    from core.video.watch_scope import watcher_for
    from database.player_database import get_player_database
    done = watched_ids(who.videos, watcher_for(who.profile, who.admin).rows, get_player_database(), who.profile)
    if kind == "movie":
        return done["movies"]
    with closing(who.videos._get_connection()) as conn:
        return [int(r[0]) for r in conn.execute(
            "SELECT DISTINCT show_id FROM episodes WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(done["episodes"]),))]


def listing(who: Eyes, kind: str, *, sort: str = "title", genre: str = "", year: Optional[int] = None,
            words: str = "", minutes: Optional[int] = None, rating: Optional[float] = None, unwatched: bool = False,
            limit: int = 50) -> List[Dict[str, Any]]:
    where, args = ["t.server_id IS NOT NULL", "TRIM(t.server_id) != ''"], []
    if minutes:
        where.append("t.runtime_minutes BETWEEN 1 AND ?")
        args.append(minutes)
    if rating:
        # one nobody rated isn't a bad one
        where.append("COALESCE(t.imdb_rating, t.rating, 10) >= ?")
        args.append(rating)
    if unwatched:
        where.append("t.id NOT IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(_seen(who, kind)))
    if genre:
        where.append(f"EXISTS (SELECT 1 FROM {kind}_genres mg JOIN genres g ON g.id = mg.genre_id "
                     f"WHERE mg.{kind}_id = t.id AND g.name = ? COLLATE NOCASE)")
        args.append(genre)
    if year:
        where.append("t.year = ?")
        args.append(year)
    if words:
        where.append("t.title LIKE ? ESCAPE '\\'")
        args.append("%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    with closing(who.videos._get_connection()) as conn:
        ids = [int(r[0]) for r in conn.execute(
            f"SELECT t.id FROM {_TABLES[kind]} t WHERE {' AND '.join(where)} ORDER BY {SORTS[sort]}", args)]
    found: List[Dict[str, Any]] = []
    for at in range(0, len(ids), 200):
        some = ids[at:at + 200]
        known = titles(who, kind, some)
        found += [known[i] for i in some if i in known]
        if len(found) >= limit:
            break
    return found[:limit]


def movie(who: Eyes, ident: int) -> Optional[Dict[str, Any]]:
    known = titles(who, "movie", [ident]).get(ident)
    more = who.videos.movie_detail(ident) if known else None
    if not known or not more:
        return None
    return {**known, "released": more.get("release_date"), **_people(more)}


def show(who: Eyes, ident: int) -> Optional[Dict[str, Any]]:
    known = titles(who, "show", [ident]).get(ident)
    more = who.videos.show_detail(ident) if known else None
    if not known or not more:
        return None
    return {**known, **_people(more), "seasons": [
        {"number": s.get("season_number"), "episodes": [
            {"id": e.get("id"), "number": e.get("episode_number"), "title": e.get("title") or "",
             "aired": e.get("air_date"), "here": bool(e.get("owned") or e.get("has_file"))}
            for e in s.get("episodes") or []]} for s in more.get("seasons") or []]}


def _people(more: Dict[str, Any]) -> Dict[str, Any]:
    cast = [{"name": c.get("name"), "as": c.get("character") or None} for c in (more.get("cast") or [])[:15]]
    return {"cast": cast, "directors": [c.get("name") for c in more.get("crew") or []
                                        if str(c.get("job") or "").lower() == "director"]}


def episodes(who: Eyes, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    seen = visible(who, "episode", ids)
    if not seen:
        return {}
    with closing(who.videos._get_connection()) as conn:
        rows = conn.execute(
            "SELECT e.id, e.title, e.season_number, e.episode_number, e.show_id, s.title FROM episodes e "
            "JOIN shows s ON s.id = e.show_id WHERE e.id IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted(seen)),)).fetchall()
    return {int(r[0]): {"kind": "episode", "id": int(r[0]), "title": r[1] or f"Episode {r[3]}", "season": r[2],
                        "episode": r[3], "show_id": r[4], "show": r[5] or ""} for r in rows}


def watched(who: Eyes, limit: int) -> List[Dict[str, Any]]:
    """what they finished in the player, newest first"""
    from core.player.progress import finished_at
    from database.player_database import get_player_database
    done = [(kind, int(ident), at) for (kind, ident), at in finished_at(get_player_database(), who.profile).items()
            if str(ident).isdigit()]
    done = sorted(done, key=lambda d: -d[2])[:limit]
    known = {"movie": titles(who, "movie", [i for k, i, _ in done if k == "movie"]),
             "episode": episodes(who, [i for k, i, _ in done if k == "episode"])}
    out = []
    for kind, ident, at in done:
        if one := known[kind].get(ident):
            keep = ("kind", "id", "title", "year", "genres", "season", "episode", "show", "show_id")
            out.append({**{k: one[k] for k in keep if k in one}, "watched_at": at})
    return out
