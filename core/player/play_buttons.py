"""which owned titles get a Play button in the manager (#2525).

the manager's cards and detail pages ask before they show one: a title
plays when it has a file on disk (a show: any episode with one) and the
caller's ``allowed`` (the profile's kinds, rating cap, hidden libraries and
the player's own library visibility, api/player.py) keeps it.

``resume`` is the ones this profile is part way into, by the same rules as
Continue watching (core/player/watched_overlay.home_overlay): the newer of
the player's place and the media server's, under the profile's watch scope,
a tap under 15 seconds in the player (10 on the server) not counting. a
show resumes when any of its episodes has a place. the guest keeps none.

the player's own check (core/player/playable.py) still runs on every play:
this only decides which buttons to draw.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

MAX_IDS = 200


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


def _episode_candidates(video_db, player_db, watcher_rows, profile_id: int,
                        shows: list[int]) -> dict[int, int]:
    """{episode id: show id} for the episodes of ``shows`` that may have a
    place: one the player saved, or one the media server holds. home_overlay
    then decides by Continue watching's rules."""
    from core.player import progress
    from database.video_database import _watch_cols
    started: set[int] = set()
    progress.ensure_schema(player_db)
    with player_db._get_connection() as pconn:
        for r in pconn.execute(
                f"SELECT item_id FROM {progress.TABLE} WHERE profile_id = ? AND item_type = 'episode' "
                "AND finished = 0 AND position_seconds > 0", (int(profile_id),)):
            if str(r[0]).isdigit():
                started.add(int(r[0]))
    out: dict[int, int] = {}
    ej, _epc, _elv, evo = _watch_cols("e", "episode", watcher_rows)
    conn = video_db._get_connection()
    try:
        q = _marks(len(shows))
        for r in conn.execute(f"SELECT e.id, e.show_id FROM episodes e{ej} "
                              f"WHERE e.show_id IN ({q}) AND COALESCE({evo}, 0) > 0", shows):
            out[int(r[0])] = int(r[1])
        eps = sorted(started)
        for at in range(0, len(eps), 500):
            chunk = eps[at:at + 500]
            for r in conn.execute(f"SELECT id, show_id FROM episodes WHERE id IN ({_marks(len(chunk))}) "
                                  f"AND show_id IN ({q})", [*chunk, *shows]):
                out[int(r[0])] = int(r[1])
    finally:
        conn.close()
    return out


def resuming(video_db, player_db, watcher_rows, profile_id: Optional[int],
             movies: Iterable[int], shows: Iterable[int]) -> dict:
    """{"movie": ids, "show": ids} this profile is part way into"""
    from core.player.watched_overlay import home_overlay
    out: dict = {"movie": [], "show": []}
    movies, shows = sorted(set(movies)), sorted(set(shows))
    if profile_id is None or not (movies or shows):
        return out
    eps = _episode_candidates(video_db, player_db, watcher_rows, profile_id, shows) if shows else {}
    _watched, places = home_overlay(video_db, player_db, watcher_rows, profile_id,
                                    movie_ids=movies, episode_ids=list(eps))
    out["movie"] = sorted(int(m) for m in (places.get("movie") or {}) if int(m) in set(movies))
    out["show"] = sorted({eps[int(e)] for e in (places.get("episode") or {}) if int(e) in eps})
    return out


def playable(video_db, player_db, watcher_rows, profile_id: Optional[int], movies: Any, shows: Any,
             allowed: Callable[[str, list[int]], set[int]]) -> dict:
    """{"movie": ids, "show": ids, "resume": {"movie": ids, "show": ids}}"""
    picked: dict = {}
    conn = video_db._get_connection()
    try:
        for kind, raw in (("movie", movies), ("show", shows)):
            ids = clean_ids(raw)
            have = with_files(conn, kind, ids)
            ok = allowed(kind, [i for i in ids if i in have]) if have else set()
            picked[kind] = [i for i in ids if i in have and i in ok]
    finally:
        conn.close()
    picked["resume"] = resuming(video_db, player_db, watcher_rows, profile_id,
                                picked["movie"], picked["show"])
    return picked
