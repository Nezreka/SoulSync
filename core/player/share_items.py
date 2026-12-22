"""what a share link plays: one movie, episode or song, a season in order, a
show season by season (specials last), or an album in track order.

built as whoever the request is (the person making the link, then the link's
visitor with that person's view), so a title they can't see is never in it.
the rows are kept with the link once it's opened: plain facts about each title,
never where its file is.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

KINDS = ("movie", "show", "season", "episode", "track", "album")
MAX_ITEMS = 3000


def _video_db():
    from api.video import get_video_db
    return get_video_db()


def _minutes(value: Any) -> Optional[int]:
    try:
        return int(float(value) * 60) or None
    except (TypeError, ValueError):
        return None


def sees_video(kind: str, title_id: Any, vdb: Any = None) -> bool:
    """may this request see the movie or show at all: its kind, its rating and
    the library it sits in"""
    from api.video.kids import library_title_allowed, video_cap
    return library_title_allowed(vdb or _video_db(), kind, int(title_id), video_cap())


def _movie(movie_id: int) -> Optional[Dict[str, Any]]:
    vdb = _video_db()
    conn = vdb._get_connection()
    try:
        row = conn.execute("SELECT title, year, overview, runtime_minutes, has_file, "
                           "COALESCE(backdrop_url, '') <> '' FROM movies WHERE id = ?", (movie_id,)).fetchone()
    finally:
        conn.close()
    if row is None or not row[4] or not sees_video("movie", movie_id, vdb):
        return None
    year = str(row[1]) if row[1] else ""
    wide = ["backdrop", "movie", movie_id] if row[5] else None
    return {"title": row[0], "subtitle": year, "overview": row[2] or "", "art": ["poster", "movie", movie_id],
            "wide": wide,
            "items": [{"type": "movie", "id": str(movie_id), "title": row[0], "subtitle": year or None,
                       "duration": _minutes(row[3]), "art": ["poster", "movie", movie_id], "wide": wide}]}


def _show(show_id: int, season: Optional[int] = None, episode_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    vdb = _video_db()
    show = vdb.show_detail(show_id)
    if not show or not sees_video("show", show_id, vdb):
        return None
    # specials last, as the show page's Play does
    seasons = sorted(show.get("seasons") or [], key=lambda s: (s["season_number"] or 999, s["season_number"]))
    picked = [(s, e) for s in seasons if season is None or s["season_number"] == season
              for e in sorted(s["episodes"], key=lambda e: e["episode_number"] or 0)
              if e["owned"] and (episode_id is None or e["id"] == episode_id)][:MAX_ITEMS]
    homes = _homes(vdb, [e["id"] for _, e in picked])
    seen: Dict[int, bool] = {show_id: True}
    items: List[Dict[str, Any]] = []
    for s, e in picked:
        # another library's half of the same show is its own to see or not
        home = homes.get(e["id"], show_id)
        if home not in seen:
            seen[home] = sees_video("show", home, vdb)
        if not seen[home]:
            continue
        items.append({
            "type": "episode", "id": str(e["id"]), "title": e["title"] or f"Episode {e['episode_number']}",
            "subtitle": f"{show['title']} · S{s['season_number']} E{e['episode_number']}",
            "duration": _minutes(e["runtime_minutes"]), "home": home,
            "art": ["poster", "show", show_id],
            "wide": ["poster", "episode", e["id"]] if e["has_still"] else ["backdrop", "show", show_id],
            "parentId": str(show_id), "parentTitle": show["title"]})
    if not items:
        return None
    if episode_id is not None:
        s, e = picked[0]
        title, subtitle, overview = items[0]["title"], items[0]["subtitle"], e.get("overview")
    elif season is not None:
        name = picked[0][0]["title"] or f"Season {season}"
        title, subtitle = show["title"], f"{name} · {_count(len(items), 'episode')}"
        overview = picked[0][0].get("overview") or show.get("overview")
    else:
        seasons_in = len({s["season_number"] for s, _ in picked})
        title = show["title"]
        subtitle = f"{_count(seasons_in, 'season')} · {_count(len(items), 'episode')}"
        overview = show.get("overview")
    return {"title": title, "subtitle": subtitle, "overview": overview or "", "art": ["poster", "show", show_id],
            "wide": ["backdrop", "show", show_id], "items": items}


def _homes(vdb: Any, ids: List[int]) -> Dict[int, int]:
    """{episode: the show row it belongs to}"""
    out: Dict[int, int] = {}
    conn = vdb._get_connection()
    try:
        for i in range(0, len(ids), 500):
            some = ids[i:i + 500]
            out.update(conn.execute(f"SELECT id, show_id FROM episodes WHERE id IN ({','.join('?' * len(some))})",  # noqa: S608
                                    some).fetchall())
    finally:
        conn.close()
    return out


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _episode(episode_id: int) -> Optional[Dict[str, Any]]:
    home = _homes(_video_db(), [episode_id]).get(episode_id)
    return _show(home, episode_id=episode_id) if home is not None else None


def _songs(where: str, value: int) -> List[Dict[str, Any]]:
    """the songs with a file this request may play, in album order"""
    from core.library2.sql_util import owned_sql
    from core.library_scope import library_scope, library_scope_for_profile
    from core.player.playable import current_profile_id
    from core.player.sources.music import hides_explicit
    from core.subsonic.library import _has_overrides, track_explicit_sql
    from database.music_database import get_database
    with get_database()._get_connection() as conn, library_scope(library_scope_for_profile(current_profile_id())):
        clean = f" AND NOT {track_explicit_sql('t', 'al', _has_overrides(conn))}" if hides_explicit() else ""
        rows = conn.execute(
            "SELECT t.id, t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name), t.duration, t.track_number, "
            "t.disc_number, al.id, al.title, ar.name, al.year "
            "FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
            "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            f"WHERE {where} = ? AND {owned_sql('track', 't')}{clean} "  # noqa: S608 - built from literals
            "ORDER BY COALESCE(t.disc_number, 1), COALESCE(t.track_number, 0), t.id LIMIT ?",
            (value, MAX_ITEMS)).fetchall()
    return [{"type": "track", "id": str(r[0]), "title": r[1] or "", "subtitle": r[2] or None,
             "duration": round(r[3] / 1000) if r[3] else None, "art": ["album", "album", r[6]], "wide": None,
             "parentId": str(r[6]), "parentTitle": r[7] or "", "trackNumber": r[4], "discNumber": r[5],
             "_artist": r[8] or "", "_year": r[9]} for r in rows]


def _music(kind: str, ref_id: int) -> Optional[Dict[str, Any]]:
    from core.permissions import can
    if not can(None, "music.access"):
        return None
    songs = _songs("t.id" if kind == "track" else "al.id", ref_id)
    if not songs:
        return None
    first = songs[0]
    artist, year = first["_artist"], first["_year"]
    if kind == "track":
        title, subtitle = first["title"], " · ".join(x for x in (first["subtitle"], first["parentTitle"]) if x)
    else:
        title = first["parentTitle"]
        subtitle = " · ".join(str(x) for x in (artist, year, _count(len(songs), "song")) if x)
    items = [{k: v for k, v in s.items() if not k.startswith("_")} for s in songs]
    return {"title": title, "subtitle": subtitle, "overview": "", "art": first["art"], "wide": None, "items": items}


def build(kind: str, ref_id: Any, season: Any = None) -> Optional[Dict[str, Any]]:
    """{title, subtitle, overview, art, wide, items}, or None when there is
    nothing here this request may play"""
    try:
        ref_id = int(ref_id)
        season = int(season) if kind == "season" else None
    except (TypeError, ValueError):
        return None
    if kind == "movie":
        return _movie(ref_id)
    if kind == "show":
        return _show(ref_id)
    if kind == "season":
        return _show(ref_id, season=season)
    if kind == "episode":
        return _episode(ref_id)
    if kind in ("track", "album"):
        return _music(kind, ref_id)
    return None


def still_sees(item: Dict[str, Any]) -> bool:
    """can the person who made the link still see this title. a song is asked
    again where it plays (core/connect/may_play.py)"""
    if item["type"] == "movie":
        return sees_video("movie", item["id"])
    if item["type"] == "episode":
        return sees_video("show", item.get("home") or item["parentId"])
    return item["type"] == "track"


__all__ = ["KINDS", "build", "still_sees", "sees_video"]
