"""the owned video library in one compact read, for the /player app.

the guide builds channels out of what's on disk (genre, network, decade, kids)
and needs real runtimes to schedule them. the library list routes page, carry
no runtime and no added date, so this reads the few columns the player needs
in one pass. owned only: a channel never airs something that isn't there.

it has to hold up on a big library (9k films, 100k+ owned episodes), so:
  * every query is one pass over a table (no per-row subqueries);
  * every big read comes back as one JSON row (database/packed_rows.py):
    row by row, each row waited for the GIL behind the music side's busy
    threads and the catalog took minutes to build (#2816);
  * rows are positional lists, with the field order in MOVIE_FIELDS and
    SHOW_FIELDS (the player decodes them, -lib/catalog.ts);
  * a show carries a sample of its owned episodes spread across its run,
    not all of them: enough for a channel to air something different every
    half hour, at a size a TV browser can parse.

every function takes an open video-db connection. the route filters the
result by what the profile may see (kinds and rating caps).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from core.player import card_art
from core.sides import lazy_module
from database.packed_rows import packed_rows

display_titles = lazy_module("core.video.display_titles")   # on first use (#2783)

EPISODE_SAMPLE = 10
RECENT_EPISODES = 50
# a show's newest episodes the row carries; the rest are counted (new_in_show)
RECENT_PER_SHOW = 10
# episode files read looking for RECENT_EPISODES shows, at most
RECENT_SCAN_MAX = 6000
YOUTUBE_MAX = 3000

MOVIE_FIELDS = ("id", "title", "year", "runtime_seconds", "content_rating", "rating",
                "genre_ids", "added_at", "has_poster", "has_backdrop", "studio", "tmdb_id",
                "collection_id", "collection", "library_id")
SHOW_FIELDS = ("id", "title", "year", "network", "content_rating", "rating", "genre_ids",
               "added_at", "has_poster", "has_backdrop", "episode_count", "episodes", "tmdb_id",
               "library_id")


# a rating the rows can rank by. tmdb's average on its own counts a title two
# people gave 10 the same as one a hundred thousand did: the library's Top 10
# was all 10.0s nobody had heard of (Dec 5: "The Girl in the Woods", 4.5 on
# IMDb, 10 on tmdb). trakt's average is weighed by its votes toward a middle
# score and averaged with IMDb's. IMDb alone goes halfway to the middle, and
# tmdb alone, with nothing to say how many voted, counts for a quarter.
PRIOR_VOTES = 250
PRIOR_MEAN = 6.5


def trusted_rating(tmdb: Any, imdb: Any = None, trakt: Any = None,
                   trakt_votes: Any = None) -> Optional[float]:
    """the rating a card shows and the rows rank by, or None"""
    try:
        has_imdb = bool(imdb) and float(imdb) > 0
        if trakt and trakt_votes and float(trakt) > 0 and int(trakt_votes) > 0:
            v = int(trakt_votes)
            weighed = (v * float(trakt) + PRIOR_VOTES * PRIOR_MEAN) / (v + PRIOR_VOTES)
            return round((weighed + float(imdb)) / 2 if has_imdb else weighed, 1)
        if has_imdb:
            # IMDb with no trakt votes beside it: an unreleased or barely seen
            # title ("WAR (2026)" at 9.0) goes halfway to the middle
            return round((float(imdb) + PRIOR_MEAN) / 2, 1)
        if tmdb and float(tmdb) > 0:
            return round((float(tmdb) + 3 * PRIOR_MEAN) / 4, 1)
    except (TypeError, ValueError):
        return None
    return None


def _vote_columns(conn, table: str) -> str:
    """imdb_rating, trakt_rating, trakt_votes, or NULLs on a database older
    than those columns"""
    have = {r[0] for r in packed_rows(conn, "SELECT name FROM pragma_table_info(?)", (table,))}
    return ", ".join(c if c in have else "NULL" for c in ("imdb_rating", "trakt_rating", "trakt_votes"))


def _genre_map(conn, table: str, key: str) -> Dict[int, List[int]]:
    out: Dict[int, List[int]] = {}
    for row in packed_rows(conn, f"SELECT {key}, genre_id FROM {table}"):  # noqa: S608 - fixed names
        out.setdefault(row[0], []).append(row[1])
    return out


def genre_names(conn) -> Dict[int, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT id, name FROM genres")}


LibraryOf = Optional[Callable[[str, Any], Any]]


def owned_movies(conn, library_of: LibraryOf = None) -> List[list]:
    """``library_of(kind, file path)`` names the player library a title is in
    (core/player/libraries.py); without one the field is None."""
    files: Dict[int, Tuple[Any, Any, Any]] = {}
    for r in packed_rows(conn, """
            SELECT movie_id, MAX(runtime_seconds), MAX(added_at), MAX(relative_path) FROM media_files
            WHERE movie_id IS NOT NULL GROUP BY movie_id"""):
        files[r[0]] = (r[1], r[2], r[3])
    genres = _genre_map(conn, "movie_genres", "movie_id")
    # the title Settings picks to show (#2367); {} keeps the server's
    shown = display_titles.name_map(conn, "movie")
    out = []
    votes = _vote_columns(conn, "movies")
    for r in packed_rows(conn, f"""
            SELECT id, title, year, runtime_minutes, content_rating, rating, added_at,
                   poster_url IS NOT NULL, backdrop_url IS NOT NULL, studio, tmdb_id,
                   tmdb_collection_id, tmdb_collection_name, {votes}
            FROM movies WHERE has_file = 1"""):  # noqa: S608 - fixed column names
        file_seconds, file_added, file_path = files.get(r[0], (None, None, None))
        seconds = file_seconds or ((r[3] or 0) * 60) or None
        out.append([r[0], shown.get(r[10], r[1]) if shown else r[1], r[2],
                    int(seconds) if seconds else None, r[4],
                    trusted_rating(r[5], r[13], r[14], r[15]), genres.get(r[0], []),
                    file_added or r[6], 1 if r[7] else 0, 1 if r[8] else 0, r[9], r[10],
                    # the franchise (0 means tmdb says none)
                    r[11] or None, r[12] if r[11] else None,
                    library_of("movie", file_path) if library_of else None])
    return out


def sample_evenly(items: list, n: int) -> list:
    """n items spread across the list, first and last included, in order."""
    if len(items) <= n:
        return list(items)
    if n <= 1:
        return items[:1]
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


def owned_shows(conn, sample: int = EPISODE_SAMPLE, library_of: LibraryOf = None) -> List[list]:
    """shows with an owned episode. each carries its owned episode count and a
    sample of those episodes as [episode_id, season, episode, seconds, title,
    has_still], in airing order. has_still (1/0) lets the live rows show the
    episode airing, not its show (#2819)."""
    shows: Dict[int, list] = {}
    votes = _vote_columns(conn, "shows")
    for r in packed_rows(conn, f"""
            SELECT id, title, year, network, content_rating, rating, added_at, runtime_minutes,
                   poster_url IS NOT NULL, backdrop_url IS NOT NULL, tmdb_id, {votes}
            FROM shows"""):  # noqa: S608 - fixed column names
        shows[r[0]] = r
    episodes: Dict[int, list] = {}
    rows = packed_rows(conn, """
            SELECT show_id, id, season_number, episode_number, runtime_minutes, title,
                   still_url IS NOT NULL AND still_url <> ''
            FROM episodes WHERE has_file = 1""")
    # airing order, specials last. sorted here: a json_group_array keeps the
    # order its rows come in, which an ORDER BY in the inner query doesn't pin
    rows.sort(key=lambda r: (r[0], r[2] == 0, r[2], r[3]))
    for r in rows:
        episodes.setdefault(r[0], []).append(r)
    genres = _genre_map(conn, "show_genres", "show_id")
    shown = display_titles.name_map(conn, "show")
    paths: Dict[int, Any] = {}
    if library_of:
        from core.player.libraries import title_paths
        paths = title_paths(conn, "show")
    out = []
    for show_id, eps in episodes.items():
        s = shows.get(show_id)
        if s is None:
            continue
        fallback = (s[7] or 0) * 60
        picked = [[e[1], e[2], e[3], ((e[4] or 0) * 60) or fallback or None, e[5] or "",
                   1 if e[6] else 0]
                  for e in sample_evenly(eps, sample)]
        out.append([s[0], shown.get(s[10], s[1]) if shown else s[1], s[2], s[3], s[4],
                    trusted_rating(s[5], s[11], s[12], s[13]),
                    genres.get(show_id, []), s[6], 1 if s[8] else 0, 1 if s[9] else 0,
                    # a card's "24 ep" is the show, not its specials (#3031)
                    sum(1 for e in eps if e[2] != 0) or len(eps), picked, s[10],
                    library_of("show", paths.get(show_id)) if library_of else None])
    return out


def _overlaid(conn, show_ids, season_ids) -> set:
    """{(kind, id)} of these shows and seasons with an overlay studio poster on
    them. empty when the overlay tables aren't there"""
    out = set()
    for kind, ids in (("show", show_ids), ("season", season_ids)):
        ids = [int(i) for i in ids if i is not None]
        if not ids:
            continue
        try:
            for (item_id,) in conn.execute(
                    "SELECT item_id FROM overlay_apply WHERE kind=? AND item_id IN (%s)"
                    % ",".join("?" for _ in ids), (kind, *ids)):
                out.add((kind, int(item_id)))
        except Exception:   # noqa: BLE001 - no overlay tables: plain posters
            return out
    return out


def recent_episodes(conn, limit: int = RECENT_EPISODES, per_show: int = RECENT_PER_SHOW,
                    scan_max: int = RECENT_SCAN_MAX) -> List[Dict[str, Any]]:
    """the newest episode files, newest first, one row per episode, reaching
    back far enough to cover the newest ``limit`` shows. the home rows draw one
    card a show, so a season landing at once used to fill the whole list and
    leave a handful of cards (Dec 10). each show keeps its ``per_show`` newest
    episodes; its first row says how many landed in all (``new_in_show``).
    one top-n read over media_files, stopped at the show past the limit, then
    a lookup for just the kept episodes."""
    seen: Dict[int, str] = {}
    counted: set = set()
    per: Dict[int, int] = {}
    newest = packed_rows(conn, """
            SELECT mf.episode_id, mf.added_at, e.show_id FROM media_files mf
            JOIN episodes e ON e.id = mf.episode_id
            WHERE mf.episode_id IS NOT NULL
            ORDER BY mf.added_at DESC LIMIT ?""", (int(scan_max),))
    # newest first (stable, so ties keep the order sqlite gave them)
    newest.sort(key=lambda r: r[1] or "", reverse=True)
    for r in newest:
        episode_id, added_at, show_id = r[0], r[1], r[2]
        # a second file of the same episode (another version) isn't another episode
        if episode_id in counted:
            continue
        if show_id not in per:
            if len(per) >= limit:
                break
            per[show_id] = 0
        counted.add(episode_id)
        per[show_id] += 1
        if per[show_id] <= per_show:
            seen[episode_id] = added_at
    if not seen:
        return []
    ids = list(seen)
    rows = {r[0]: r for r in packed_rows(
        conn, """SELECT e.id, e.show_id, s.title, s.content_rating, e.season_number, e.episode_number,
                  e.title, e.still_url IS NOT NULL AND e.still_url <> '', e.runtime_minutes,
                  se.id, se.poster_url IS NOT NULL, e.air_date, e.overview,
                  s.backdrop_url IS NOT NULL AND s.backdrop_url <> '',
                  s.poster_url IS NOT NULL AND s.poster_url <> ''
           FROM episodes e
           JOIN shows s ON s.id = e.show_id
           LEFT JOIN seasons se ON se.show_id = e.show_id AND se.season_number = e.season_number
           WHERE e.id IN (%s)""" % ",".join("?" for _ in ids), ids)}
    overlaid = _overlaid(conn, {r[1] for r in rows.values()}, {r[9] for r in rows.values() if r[9]})
    shown: Dict[int, str] = {}
    names = display_titles.name_map(conn, "show")
    if names:
        sids = sorted({r[1] for r in rows.values()})
        shown = {r[0]: names[r[1]] for r in conn.execute(
            "SELECT id, tmdb_id FROM shows WHERE id IN (%s)" % ",".join("?" for _ in sids), sids)
            if r[1] in names}
    out = []
    firsts: set = set()
    for episode_id in ids:
        r = rows.get(episode_id)
        if r is None:
            continue
        # the show's newest row carries its count (the rows past per_show included)
        new_in_show = per.get(r[1], 1) if r[1] not in firsts else None
        firsts.add(r[1])
        season_poster = bool(r[10]) and (("season", r[9]) in overlaid or ("show", r[1]) not in overlaid)
        out.append({**card_art.episode_art(r[0], r[1], r[9], r[7], r[13], season_poster, r[14]),"new_in_show": new_in_show, "id": r[0], "show_id": r[1], "show_title": shown.get(r[1], r[2]), "content_rating": r[3],
                    "season_number": r[4], "episode_number": r[5], "title": r[6],
                    "has_still": bool(r[7]), "added_at": seen[episode_id],
                    # the guide airs a new episode as a premiere: it needs its length
                    "runtime_seconds": (r[8] * 60) if r[8] else None,
                    "season_id": r[9],
                    # whether the card shows the season's poster. a show with
                    # an overlay studio poster shows that one instead, unless
                    # its season has its own: the badges you made on every
                    # surface, as plex shows them. every client already falls
                    # back to the show's poster on false
                    "has_season_poster": season_poster,
                    "air_date": r[11],
                    "overview": r[12]})
    return out


def _clean_yt_avatar(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    if "yt3.googleusercontent.com/" in url and url.endswith("=s0"):
        return url[:-3] + "=s512"
    return url


def downloaded_youtube(conn, limit: int = YOUTUBE_MAX) -> List[Dict[str, Any]]:
    """youtube videos on disk (the download ledger), newest download first,
    with the duration and channel the follow cache knows."""
    from core.player import youtube

    ledger = list(youtube.downloaded_ids(conn).items())[:int(limit)]
    if not ledger:
        return []
    ids = [vid for vid, _ in ledger]
    found: Dict[str, Any] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for r in conn.execute(
                "SELECT youtube_id, duration, thumbnail_url, view_count FROM youtube_channel_videos "
                "WHERE youtube_id IN (%s)" % ",".join("?" for _ in chunk), chunk):
            found[r[0]] = (r[1], r[2], r[3])
    chan_meta = {
        r[0]: (r[1], _clean_yt_avatar(r[2]))
        for r in conn.execute("SELECT channel_id, title, avatar_url FROM youtube_channel_meta")
    }
    out = []
    for vid, entry in ledger:
        duration, thumb, view_count = found.get(vid, (None, None, None))
        ch_title, ch_avatar = chan_meta.get(entry.get("channel_id") or "", (None, None))
        out.append({"id": vid, "youtube_id": vid, "title": entry.get("title") or "",
                    "duration_seconds": youtube.parse_duration(duration),
                    "published_at": entry.get("published_at"),
                    "thumbnail_url": youtube.thumbnail(vid, thumb or entry.get("poster_url")),
                    "channel_id": entry.get("channel_id"),
                    "channel_title": ch_title,
                    "channel_avatar": ch_avatar,
                    "season_poster": f"/api/player/youtube-poster/{vid}",
                    "view_count": view_count,
                    "quality": entry.get("quality"),
                    "added_at": entry.get("completed_at")})
    return out


def read_all(conn, sees_movies: bool, sees_shows: bool, sees_youtube: bool,
             library_of: LibraryOf = None) -> Dict[str, Any]:
    # titles added since the last pass get their names in the background
    if display_titles.read_mode(conn):
        display_titles.maybe_backfill()
    return {
        "genres": genre_names(conn) if (sees_movies or sees_shows) else {},
        "movies": owned_movies(conn, library_of) if sees_movies else [],
        "shows": owned_shows(conn, library_of=library_of) if sees_shows else [],
        "recent_episodes": recent_episodes(conn) if sees_shows else [],
        "youtube": downloaded_youtube(conn) if sees_youtube else [],
    }
