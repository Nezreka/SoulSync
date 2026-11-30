"""which of the home rows' titles this profile has watched: the movies, the
recently added episodes and the youtube downloads. the catalog itself is one
shared, cached read for everyone; this is the small per-profile layer the
apps lay over it (a check on the card, Plex's way).

watched is what the library says for the profile (video_watch_state, or the
shared columns for the server owner) or what the player finished itself."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from database.video_database import _watch_cols


def _finished_here(player_db: Any, profile_id: Optional[int]) -> Dict[str, set]:
    from core.player import progress
    out: Dict[str, set] = {"movie": set(), "episode": set(), "youtube": set()}
    if profile_id is None:
        return out
    progress.ensure_schema(player_db)
    with player_db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT item_type, item_id FROM {progress.TABLE} WHERE profile_id = ? AND finished = 1 "
            "AND item_type IN ('movie', 'episode', 'youtube')",
            (int(profile_id),),
        ).fetchall()
    for kind, item_id in rows:
        out[str(kind)].add(str(item_id))
    return out


def _ids_in(conn, sql: str, ids: List[int]) -> set:
    found: set = set()
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        found.update(str(r[0]) for r in conn.execute(sql.format(q=",".join("?" * len(chunk))), chunk))
    return found


def watched_overlay(video_db: Any, player_db: Any, watcher_rows: Optional[int], profile_id: Optional[int],
                    episode_ids: Iterable[Any] = (), youtube_ids: Iterable[Any] = ()) -> Dict[str, List[str]]:
    """{"movie": [...], "episode": [...], "youtube": [...]} as id strings.
    movies are every watched one (the movie rows are the whole catalogue);
    episodes and youtube only among the ids asked about (the home rows')."""
    here = _finished_here(player_db, profile_id)
    eps = sorted({int(e) for e in episode_ids if str(e).isdigit()})
    yts = {str(y) for y in youtube_ids if y not in (None, "")}
    conn = video_db._get_connection()
    try:
        mj, mpc, _lv, _vo = _watch_cols("m", "movie", watcher_rows)
        movies = {str(r[0]) for r in conn.execute(
            f"SELECT m.id FROM movies m{mj} WHERE COALESCE({mpc}, 0) > 0")}
        episodes: set = set()
        if eps:
            ej, epc, _lv, _vo = _watch_cols("e", "episode", watcher_rows)
            episodes = _ids_in(conn, f"SELECT e.id FROM episodes e{ej} WHERE e.id IN ({{q}}) "
                                     f"AND COALESCE({epc}, 0) > 0", eps)
    finally:
        conn.close()
    movies |= here["movie"]
    episodes |= {e for e in here["episode"] if e.isdigit() and int(e) in set(eps)}
    youtube = yts & here["youtube"]
    return {"movie": sorted(movies, key=int), "episode": sorted(episodes, key=int), "youtube": sorted(youtube)}
