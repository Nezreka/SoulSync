"""which owned titles get a Play button in the manager (#2525).

the manager's cards and detail pages ask before they show one: a title
plays when it has a file on disk (a show: any episode with one) and the
caller's ``allowed`` (the profile's kinds, rating cap and hidden libraries,
api/video/kids.py) keeps it. ``resume`` is the ones this profile is part way
into: a movie with a saved place, a show with an episode that has one. the
guest keeps no places, so it resumes nothing.

the player's own check (core/player/playable.py) still runs on every play:
this only decides which buttons to draw.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

MAX_IDS = 200
# the same "part way" the player's Resume uses (routes/player resumeFrom)
RESUME_AFTER_SECONDS = 10


def clean_ids(raw: Any) -> list[int]:
    """the positive int ids of a list, in order, once each, at most MAX_IDS"""
    out: list[int] = []
    seen: set[int] = set()
    for value in raw if isinstance(raw, (list, tuple)) else []:
        if isinstance(value, bool):
            continue
        try:
            i = int(value)
        except (TypeError, ValueError):
            continue
        if i > 0 and i not in seen:
            seen.add(i)
            out.append(i)
        if len(out) >= MAX_IDS:
            break
    return out


def _marks(n: int) -> str:
    return ",".join("?" * n)


def with_files(conn, kind: str, ids: list[int]) -> set[int]:
    """the movies, or shows, of ``ids`` with a file to play"""
    if not ids:
        return set()
    if kind == "movie":
        sql = f"SELECT DISTINCT movie_id FROM media_files WHERE movie_id IN ({_marks(len(ids))})"
    else:
        sql = ("SELECT DISTINCT e.show_id FROM episodes e JOIN media_files f ON f.episode_id = e.id "
               f"WHERE e.show_id IN ({_marks(len(ids))})")
    return {int(r[0]) for r in conn.execute(sql, ids) if r[0] is not None}


def _started(player_conn, profile_id: int, item_type: str) -> list[int]:
    """this profile's part watched items of one type"""
    rows = player_conn.execute(
        "SELECT item_id FROM watch_progress WHERE profile_id = ? AND item_type = ? "
        "AND finished = 0 AND position_seconds > ?",
        (int(profile_id), item_type, RESUME_AFTER_SECONDS))
    return [int(r[0]) for r in rows if str(r[0]).isdigit()]


def resuming(video_conn, player_conn, profile_id: int | None,
             movies: Iterable[int], shows: Iterable[int]) -> dict:
    """{"movie": ids, "show": ids} this profile is part way into"""
    out: dict = {"movie": [], "show": []}
    movies, shows = set(movies), set(shows)
    if profile_id is None or player_conn is None or not (movies or shows):
        return out
    if movies:
        out["movie"] = sorted(movies & set(_started(player_conn, profile_id, "movie")))
    if shows:
        eps = _started(player_conn, profile_id, "episode")
        found: set[int] = set()
        for at in range(0, len(eps), 500):
            chunk = eps[at:at + 500]
            found |= {int(r[0]) for r in video_conn.execute(
                f"SELECT DISTINCT show_id FROM episodes WHERE id IN ({_marks(len(chunk))})", chunk)}
        out["show"] = sorted(shows & found)
    return out


def playable(video_conn, player_conn, profile_id: int | None, movies: Any, shows: Any,
             allowed: Callable[[str, list[int]], set[int]]) -> dict:
    """{"movie": ids, "show": ids, "resume": {"movie": ids, "show": ids}}"""
    picked: dict = {}
    for kind, raw in (("movie", movies), ("show", shows)):
        ids = clean_ids(raw)
        have = with_files(video_conn, kind, ids)
        ok = allowed(kind, [i for i in ids if i in have]) if have else set()
        picked[kind] = [i for i in ids if i in have and i in ok]
    picked["resume"] = resuming(video_conn, player_conn, profile_id, picked["movie"], picked["show"])
    return picked
