"""which of the home rows' titles this profile has watched, and where it is
in the ones it started: the movies, the recently added episodes and the
youtube downloads. the catalog itself is one shared, cached read for everyone;
this is the small per-profile layer the apps lay over it (a check on the card
once it's watched, a bar while it's part watched, Plex's way).

watched is what the library says for the profile (video_watch_state, or the
shared columns for the server owner) or what the player finished itself. the
place is the newer of the player's own (watch_progress) and the media
server's resume point, with the same rules the Continue rail uses
(progress.merge_media_server_continue), so the bar and the rail agree."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from database.video_database import _watch_cols

# the Continue rail's floors: a tap under these isn't a place (core/player/progress.py)
PLAYER_MIN_SECONDS = 15.0
SERVER_MIN_SECONDS = 10.0


def _player_rows(player_db: Any, profile_id: Optional[int]) -> Dict[Tuple[str, str], tuple]:
    """(kind, id) -> (position, duration, finished, updated_at) for this
    profile's movies and episodes, and its finished youtube. one read on the
    table's (profile_id, item_type, ...) key."""
    from core.player import progress
    if profile_id is None:
        return {}
    progress.ensure_schema(player_db)
    with player_db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT item_type, item_id, position_seconds, duration_seconds, finished, updated_at "
            f"FROM {progress.TABLE} WHERE profile_id = ? AND (item_type IN ('movie', 'episode') "
            "OR (item_type = 'youtube' AND finished = 1))",
            (int(profile_id),),
        ).fetchall()
    return {(str(r[0]), str(r[1])): (float(r[2] or 0), r[3], bool(r[4]), float(r[5] or 0)) for r in rows}


def _rows_in(conn, sql: str, ids: List[int]) -> list:
    found: list = []
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        found.extend(conn.execute(sql.format(q=",".join("?" * len(chunk))), chunk).fetchall())
    return found


def _place(mine: Optional[tuple], server: Optional[tuple]) -> Optional[Dict[str, Any]]:
    """where the profile is in one title, or None when it isn't part way.
    mine: the player's row. server: (play_count, offset_ms, last_viewed_at,
    runtime_minutes) from the library."""
    from core.player.progress import _parse_ts, is_effectively_finished
    runtime = float(server[3]) * 60 if server and server[3] else None
    best: Optional[Tuple[float, float, Optional[float]]] = None  # (when, position, duration)
    if mine and not mine[2] and mine[0] >= PLAYER_MIN_SECONDS:
        dur = float(mine[1]) if mine[1] else runtime
        best = (mine[3], mine[0], dur)
        # finished on the media server after the player's last save: done there
        if server and int(server[0] or 0) > 0 and not int(server[1] or 0) and _parse_ts(server[2]) > mine[3]:
            best = None
    if server and int(server[1] or 0) > 0:
        pos = float(server[1]) / 1000.0
        when = _parse_ts(server[2])
        finished_here_later = mine is not None and mine[2] and mine[3] >= when
        if (pos >= SERVER_MIN_SECONDS and not is_effectively_finished(pos, runtime)
                and not finished_here_later and (best is None or when > best[0])):
            best = (when, pos, runtime)
    if best is None:
        return None
    return {"position_seconds": round(best[1], 1),
            "duration_seconds": int(best[2]) if best[2] else None, "watched": False}


def home_overlay(video_db: Any, player_db: Any, watcher_rows: Optional[int], profile_id: Optional[int],
                 movie_ids: Optional[Iterable[Any]] = None, episode_ids: Iterable[Any] = (),
                 youtube_ids: Iterable[Any] = ()) -> Tuple[Dict[str, List[str]], Dict[str, Dict[str, Any]]]:
    """(watched, progress).

    watched: {"movie": [...], "episode": [...], "youtube": [...]} as id
    strings. movies are every watched one (the movie rows are the whole
    catalogue); episodes and youtube only among the ids asked about.

    progress: {"movie": {id: place}, "episode": {id: place}} with place
    {"position_seconds", "duration_seconds", "watched": false} for the titles
    part watched (a rewatch in progress included), the same three fields a
    youtube video and a recently added episode carry. movies only among movie_ids when given.

    one scan of movies, one read of the asked episodes (500 ids a query) and
    one read of the player's rows, whatever the library's size."""
    here = _player_rows(player_db, profile_id)
    eps = sorted({int(e) for e in episode_ids if str(e).isdigit()})
    yts = {str(y) for y in youtube_ids if y not in (None, "")}
    conn = video_db._get_connection()
    try:
        mj, mpc, mlv, mvo = _watch_cols("m", "movie", watcher_rows)
        # every watched movie: one json row, not one a movie (#2816)
        from database.packed_rows import packed_rows
        movie_rows = packed_rows(
            conn, f"SELECT m.id, {mpc}, {mvo}, {mlv}, m.runtime_minutes FROM movies m{mj} "
                  f"WHERE COALESCE({mpc}, 0) > 0 OR COALESCE({mvo}, 0) > 0")
        episode_rows: list = []
        if eps:
            ej, epc, elv, evo = _watch_cols("e", "episode", watcher_rows)
            episode_rows = _rows_in(conn, f"SELECT e.id, {epc}, {evo}, {elv}, e.runtime_minutes "
                                          f"FROM episodes e{ej} WHERE e.id IN ({{q}})", eps)
    finally:
        conn.close()

    watched: Dict[str, set] = {"movie": set(), "episode": set()}
    places: Dict[str, Dict[str, Any]] = {"movie": {}, "episode": {}}
    wanted_movies = None if movie_ids is None else {str(m) for m in movie_ids}
    ep_set = {str(e) for e in eps}
    for kind, rows, wanted in (("movie", movie_rows, wanted_movies), ("episode", episode_rows, ep_set)):
        server = {str(r[0]): tuple(r[1:]) for r in rows}
        for iid, r in server.items():
            if int(r[0] or 0) > 0:
                watched[kind].add(iid)
        mine_ids = {i for (k, i) in here if k == kind}
        for (k, iid), row in here.items():
            if k == kind and row[2]:
                watched[kind].add(iid)
        for iid in set(server) | mine_ids:
            if wanted is not None and iid not in wanted:
                continue
            place = _place(here.get((kind, iid)), server.get(iid))
            if place:
                places[kind][iid] = place
    watched["episode"] &= ep_set
    youtube = yts & {i for (k, i), row in here.items() if k == "youtube" and row[2]}

    def ids(s: set) -> List[str]:
        return sorted((i for i in s if i.isdigit()), key=int)

    return ({"movie": ids(watched["movie"]), "episode": ids(watched["episode"]), "youtube": sorted(youtube)},
            places)


def watched_overlay(video_db: Any, player_db: Any, watcher_rows: Optional[int], profile_id: Optional[int],
                    episode_ids: Iterable[Any] = (), youtube_ids: Iterable[Any] = ()) -> Dict[str, List[str]]:
    """the watched ids alone (home_overlay's first half)"""
    return home_overlay(video_db, player_db, watcher_rows, profile_id,
                        episode_ids=episode_ids, youtube_ids=youtube_ids)[0]


def youtube_places(videos: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """the part watched youtube videos (already carrying their place from
    youtube.with_progress) as progress entries, keyed like the movies'"""
    return {str(v.get("id")): {"position_seconds": v["position_seconds"],
                               "duration_seconds": v.get("duration_seconds") or None, "watched": False}
            for v in videos if isinstance(v, dict) and v.get("position_seconds") and not v.get("watched")}


def with_place(episodes: List[Dict[str, Any]], watched: Dict[str, List[str]],
               places: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """copies of the recently added episodes with this profile's place on
    each, the way a youtube video carries it: position_seconds (0 unless part
    watched), duration_seconds and watched (false while a rewatch is part way).
    the rows are the shared cache's, so they're copied, never written."""
    done = set(watched.get("episode") or ())
    eps = places.get("episode") or {}
    out = []
    for e in episodes:
        e = dict(e)
        place = eps.get(str(e.get("id")))
        e["position_seconds"] = place["position_seconds"] if place else 0
        e["duration_seconds"] = (place and place["duration_seconds"]) or e.get("runtime_seconds") or None
        e["watched"] = not place and str(e.get("id")) in done
        out.append(e)
    return out
