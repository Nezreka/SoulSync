"""the person page's local half: what we know about someone without asking
tmdb. their titles in your library, which of those this profile hasn't
finished (up next), and who they keep working with.

all of it comes from the library's own credits table and the watch state,
so the page can draw it before tmdb answers. the tmdb half (bio, photos,
the full filmography) lives in the enrichment engine's person_detail.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from database.video_database import _watch_cols

UP_NEXT_MAX = 20
COLLABORATORS_MAX = 12

Key = Tuple[str, int]


def _qs(n: int) -> str:
    return ",".join("?" * n)


def _ts(raw: Any) -> float:
    """a server's last_viewed_at (iso text) or the player's epoch, as epoch"""
    if raw in (None, ""):
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    from core.player.progress import _parse_ts
    return _parse_ts(raw)


def person_row(conn, tmdb_id: int) -> Optional[Dict[str, Any]]:
    r = conn.execute("SELECT id, name, photo_url FROM people WHERE tmdb_id = ?",
                     (int(tmdb_id),)).fetchone()
    return {"id": r[0], "name": r[1], "photo": r[2]} if r else None


def library_titles(conn, person_id: int, server_source: Optional[str] = None) -> List[Dict[str, Any]]:
    """every library title the person has a credit on, one row per title
    with all their jobs on it. scoped to the active server like ownership is
    everywhere else (library_id_for_tmdb)."""
    out: Dict[Key, Dict[str, Any]] = {}
    for kind, table, col in (("movie", "movies", "movie_id"), ("show", "shows", "show_id")):
        sql = (f"SELECT t.id, t.tmdb_id, t.title, t.year, t.rating, c.department, c.job, c.character, "
               f"t.poster_url "
               f"FROM credits c JOIN {table} t ON t.id = c.{col} WHERE c.person_id = ?")
        args: List[Any] = [int(person_id)]
        if server_source:
            sql += " AND t.server_source = ?"
            args.append(server_source)
        sql += " ORDER BY c.sort_order"
        for r in conn.execute(sql, args):
            key = (kind, int(r[0]))
            role = r[7] if r[5] == "cast" else r[6]
            t = out.get(key)
            if t is None:
                t = out[key] = {"kind": kind, "library_id": int(r[0]), "tmdb_id": r[1],
                                "title": r[2], "year": r[3], "rating": r[4], "poster": r[8],
                                "roles": []}
            if role and role not in t["roles"]:
                t["roles"].append(role)
    return list(out.values())


def player_progress(player_db: Any, profile_id: Optional[int]) -> Tuple[set, Dict[Key, Tuple[float, float]]]:
    """(finished, started) from the player's own progress rows for movies and
    episodes: finished is a set of keys, started maps a key to
    (fraction 0..1, updated_at)."""
    finished: set = set()
    started: Dict[Key, Tuple[float, float]] = {}
    if player_db is None or profile_id is None:
        return finished, started
    from core.player import progress
    progress.ensure_schema(player_db)
    with player_db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT item_type, item_id, position_seconds, duration_seconds, finished, updated_at "
            f"FROM {progress.TABLE} WHERE profile_id = ? AND item_type IN ('movie', 'episode')",
            (int(profile_id),)).fetchall()
    for kind, item_id, pos, dur, done, at in rows:
        if not str(item_id).isdigit():
            continue
        key = (str(kind), int(item_id))
        if done:
            finished.add(key)
        elif pos and float(pos) > 0:
            frac = min(1.0, float(pos) / float(dur)) if dur else 0.0
            started[key] = (frac, float(at or 0))
    return finished, started


def watch_states(conn, titles: List[Dict[str, Any]], watcher: Optional[int],
                 finished: Iterable = (), started: Optional[Dict[Key, Tuple[float, float]]] = None) -> None:
    """put a ``watch`` on each title: {state: watched|started|new, progress,
    at}. what the library says for this profile (video_watch_state, or the
    shared columns for the owner) and what the player played itself."""
    finished = set(finished)
    started = started or {}
    movies = [t["library_id"] for t in titles if t["kind"] == "movie"]
    shows = [t["library_id"] for t in titles if t["kind"] == "show"]
    movie_state: Dict[int, Dict[str, Any]] = {}
    if movies:
        mj, mpc, mlv, mvo = _watch_cols("m", "movie", watcher)
        for r in conn.execute(
                f"SELECT m.id, COALESCE({mpc}, 0), COALESCE({mvo}, 0), {mlv}, m.runtime_minutes, m.has_file "
                f"FROM movies m{mj} WHERE m.id IN ({_qs(len(movies))})", movies):
            mid, pc, vo, lv, mins, has_file = int(r[0]), int(r[1]), int(r[2]), r[3], r[4], r[5]
            here = started.get(("movie", mid))
            if pc > 0 or ("movie", mid) in finished:
                st = {"state": "watched", "progress": 1.0}
            elif vo > 0 or here:
                frac = (vo / (mins * 60000.0)) if (vo and mins) else (here[0] if here else 0.0)
                st = {"state": "started", "progress": round(min(frac, 1.0), 3)}
            else:
                st = {"state": "new", "progress": 0.0}
            st["at"] = max(_ts(lv), here[1] if here else 0.0)
            st["playable"] = bool(has_file)
            movie_state[mid] = st
    show_state: Dict[int, Dict[str, Any]] = {}
    if shows:
        ej, epc, elv, evo = _watch_cols("e", "episode", watcher)
        per: Dict[int, Dict[str, Any]] = {}
        for r in conn.execute(
                f"SELECT e.id, e.show_id, COALESCE({epc}, 0), COALESCE({evo}, 0), {elv} "
                f"FROM episodes e{ej} WHERE e.show_id IN ({_qs(len(shows))}) "
                f"AND e.has_file = 1 AND e.season_number > 0", shows):
            eid, sid = int(r[0]), int(r[1])
            s = per.setdefault(sid, {"total": 0, "watched": 0, "going": False, "at": 0.0})
            s["total"] += 1
            if int(r[2]) > 0 or ("episode", eid) in finished:
                s["watched"] += 1
            elif int(r[3]) > 0 or ("episode", eid) in started:
                s["going"] = True
            here = started.get(("episode", eid))
            s["at"] = max(s["at"], _ts(r[4]), here[1] if here else 0.0)
        for sid in shows:
            s = per.get(sid)
            if not s or not s["total"]:
                show_state[sid] = {"state": "new", "progress": 0.0, "at": 0.0, "playable": False}
                continue
            if s["watched"] >= s["total"]:
                state = "watched"
            elif s["watched"] or s["going"]:
                state = "started"
            else:
                state = "new"
            show_state[sid] = {"state": state, "progress": round(s["watched"] / s["total"], 3),
                               "at": s["at"], "playable": True,
                               "episodes": s["total"], "episodes_watched": s["watched"]}
    for t in titles:
        st = (movie_state if t["kind"] == "movie" else show_state).get(t["library_id"])
        t["watch"] = st or {"state": "new", "progress": 0.0, "at": 0.0, "playable": False}


_STATE_RANK = {"watched": 2, "started": 1, "new": 0}


def once_per_title(titles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """a film in two libraries (the 4K copy) is one title: keep the copy
    this profile got furthest in, so a watched 4K copy doesn't put the HD
    one in up next. collaborators count it once too."""
    best: Dict[Any, Dict[str, Any]] = {}
    order: List[Any] = []
    for t in titles:
        key = (t["kind"], t.get("tmdb_id")) if t.get("tmdb_id") else (t["kind"], "lib", t["library_id"])
        prev = best.get(key)
        if prev is None:
            order.append(key)
            best[key] = t
            continue
        w, pw = t.get("watch") or {}, prev.get("watch") or {}
        if (_STATE_RANK.get(w.get("state"), 0), w.get("playable", False), w.get("at") or 0) > \
                (_STATE_RANK.get(pw.get("state"), 0), pw.get("playable", False), pw.get("at") or 0):
            best[key] = t
    return [best[k] for k in order]


def up_next(titles: List[Dict[str, Any]], limit: int = UP_NEXT_MAX) -> List[Dict[str, Any]]:
    """their titles this profile hasn't finished and can play: the ones it's
    in the middle of first (latest first), then the rest best rated first."""
    left = [t for t in titles if (t.get("watch") or {}).get("state") in ("started", "new")
            and (t.get("watch") or {}).get("playable")]
    going = sorted((t for t in left if t["watch"]["state"] == "started"),
                   key=lambda t: -(t["watch"].get("at") or 0))
    fresh = sorted((t for t in left if t["watch"]["state"] == "new"),
                   key=lambda t: (-(t.get("rating") or 0), str(t.get("title") or "")))
    return (going + fresh)[:limit]


def collaborators(conn, person_id: int, titles: List[Dict[str, Any]],
                  limit: int = COLLABORATORS_MAX) -> List[Dict[str, Any]]:
    """the people on the most of these titles with them (two or more), most
    shared first. what they mostly did there rides along (Director, Actor)."""
    movies = [t["library_id"] for t in titles if t["kind"] == "movie"]
    shows = [t["library_id"] for t in titles if t["kind"] == "show"]
    if len(movies) + len(shows) < 2:
        return []
    where, args = [], []
    if movies:
        where.append(f"c.movie_id IN ({_qs(len(movies))})")
        args += movies
    if shows:
        where.append(f"c.show_id IN ({_qs(len(shows))})")
        args += shows
    rows = conn.execute(
        "SELECT p.id, p.tmdb_id, p.name, p.photo_url, c.movie_id, c.show_id, c.department, c.job "
        f"FROM credits c JOIN people p ON p.id = c.person_id WHERE ({' OR '.join(where)}) "
        "AND c.person_id != ? AND p.tmdb_id IS NOT NULL", args + [int(person_id)]).fetchall()
    people: Dict[int, Dict[str, Any]] = {}
    for pid, tid, name, photo, mid, sid, dept, job in rows:
        p = people.setdefault(int(pid), {"tmdb_id": int(tid), "name": name, "photo": photo,
                                         "titles": set(), "jobs": {}})
        p["titles"].add(("movie", mid) if mid else ("show", sid))
        j = "Actor" if dept == "cast" else (job or "Crew")
        p["jobs"][j] = p["jobs"].get(j, 0) + 1
    picked = [p for p in people.values() if len(p["titles"]) >= 2]
    picked.sort(key=lambda p: (-len(p["titles"]), str(p["name"]).lower()))
    out = []
    for p in picked[:limit]:
        job = max(p["jobs"].items(), key=lambda kv: (kv[1], kv[0] == "Actor"))[0]
        out.append({"tmdb_id": p["tmdb_id"], "name": p["name"], "photo": p["photo"],
                    "shared": len(p["titles"]), "job": job})
    return out


def local_page(conn, tmdb_id: int, *, server_source: Optional[str] = None,
               watcher: Optional[int] = None, finished: Iterable = (),
               started: Optional[Dict[Key, Tuple[float, float]]] = None,
               allowed: Optional[Callable[[str, int], bool]] = None) -> Dict[str, Any]:
    """{name, photo, titles, up_next, collaborators}. ``allowed(kind,
    library_id)`` drops what this profile may not see (kids caps, hidden
    libraries) before anything is counted, collaborators included."""
    me = person_row(conn, tmdb_id)
    if not me:
        return {"name": None, "photo": None, "titles": [], "up_next": [], "collaborators": []}
    titles = library_titles(conn, me["id"], server_source)
    if allowed is not None:
        titles = [t for t in titles if allowed(t["kind"], t["library_id"])]
    watch_states(conn, titles, watcher, finished, started)
    titles = once_per_title(titles)
    titles.sort(key=lambda t: -(int(t.get("year") or 0)))
    return {"name": me["name"], "photo": me["photo"], "titles": titles,
            "up_next": up_next(titles), "collaborators": collaborators(conn, me["id"], titles)}


def annotate_owned(conn, credits: List[Dict[str, Any]], watcher: Optional[int],
                   finished: Iterable = (), started: Optional[Dict[Key, Tuple[float, float]]] = None,
                   today: Optional[str] = None) -> List[Dict[str, Any]]:
    """the tmdb filmography's per-profile layer: ``watch`` on each owned
    credit and ``upcoming`` on anything dated after today. returns the up
    next list built from the full filmography (the local credits table can
    miss small roles)."""
    today = today or time.strftime("%Y-%m-%d")
    owned = []
    for c in credits:
        date = str(c.get("date") or "")
        c["upcoming"] = bool(date and date > today)
        if c.get("library_id"):
            owned.append({"kind": c["kind"], "library_id": int(c["library_id"]), "_credit": c,
                          "tmdb_id": c.get("tmdb_id"), "title": c.get("title"),
                          "year": c.get("year"), "rating": c.get("rating")})
    if not owned:
        return []
    # one library title can be several credits' (two kinds never share an id)
    seen: Dict[Key, Dict[str, Any]] = {}
    for t in owned:
        seen.setdefault((t["kind"], t["library_id"]), t)
    uniq = list(seen.values())
    watch_states(conn, uniq, watcher, finished, started)
    for t in owned:
        t["_credit"]["watch"] = seen[(t["kind"], t["library_id"])]["watch"]
    out = []
    for t in up_next(uniq):
        c = t.pop("_credit")
        t["poster"] = c.get("poster")
        t["roles"] = [c["role"]] if c.get("role") else []
        out.append(t)
    return out
