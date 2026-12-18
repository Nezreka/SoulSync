"""the picture a movie or episode card shows, by the card's shape (#2819).

a wide card wants a landscape picture: for an episode, its show's banner
(the backdrop with the title logo on it, api/video/poster.py), else its own
still; a movie's backdrop. a poster card wants the poster: the
season's for an episode, else the show's. the server picks, so the web
player, the app and the roku all draw the same thing and only choose by
shape: ``landscape_url`` for a wide card, ``poster_url`` for a tall one.
``landscape_url`` is None when the title has no landscape picture at all;
then a wide card shows the poster fitted, not stretched or cut.

one read a kind for the whole list, never a query a row.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Tuple

STILL_W = 500
BACKDROP_W = 780
POSTER_W = 342


def still(episode_id: Any) -> str:
    return f"/api/video/poster/episode/{int(episode_id)}?w={STILL_W}"


def backdrop(kind: str, item_id: Any) -> str:
    return f"/api/video/backdrop/{kind}/{int(item_id)}?w={BACKDROP_W}"


def banner(show_id: Any) -> str:
    return f"/api/video/banner/show/{int(show_id)}?w={BACKDROP_W}"


def poster(kind: str, item_id: Any) -> str:
    return f"/api/video/poster/{kind}/{int(item_id)}?w={POSTER_W}"


def episode_art(episode_id: Any, show_id: Any, season_id: Any, has_still: Any,
                has_backdrop: Any, has_season_poster: Any, has_poster: Any = True) -> Dict[str, Optional[str]]:
    """the fields for one episode, from what its rows say they have"""
    # the show's banner, not the episode's still: a row of episodes reads as
    # the shows they're from, like plex and the streaming apps
    landscape = banner(show_id) if has_backdrop else still(episode_id) if has_still else None
    tall = (poster("season", season_id) if has_season_poster and season_id
            else poster("show", show_id) if has_poster else None)
    return {"landscape_url": landscape, "poster_url": tall,
            "still_url": still(episode_id) if has_still else None}


def movie_art(movie_id: Any, has_backdrop: Any, has_poster: Any) -> Dict[str, Optional[str]]:
    return {"landscape_url": backdrop("movie", movie_id) if has_backdrop else None,
            "poster_url": poster("movie", movie_id) if has_poster else None}


def _ints(values: Iterable[Any]) -> list:
    out = []
    for v in values:
        try:
            out.append(int(v))
        except (TypeError, ValueError):
            continue
    return sorted(set(out))


def lookup(conn: Any, movie_ids: Iterable[Any] = (), episode_ids: Iterable[Any] = ()
           ) -> Dict[Tuple[str, str], Dict[str, Optional[str]]]:
    """{(kind, id as text): fields} for these movies and episodes"""
    out: Dict[Tuple[str, str], Dict[str, Optional[str]]] = {}
    mids = _ints(movie_ids)
    for start in range(0, len(mids), 500):
        chunk = mids[start:start + 500]
        for r in conn.execute(
                "SELECT id, backdrop_url IS NOT NULL AND backdrop_url <> '', "
                "poster_url IS NOT NULL AND poster_url <> '' FROM movies WHERE id IN (%s)"
                % ",".join("?" for _ in chunk), chunk):
            out[("movie", str(r[0]))] = movie_art(r[0], r[1], r[2])
    eids = _ints(episode_ids)
    for start in range(0, len(eids), 500):
        chunk = eids[start:start + 500]
        # the season by show and number, as the catalog finds it: season_id
        # isn't filled in on every scan
        for r in conn.execute(
                "SELECT e.id, e.show_id, se.id, e.still_url IS NOT NULL AND e.still_url <> '', "
                "s.backdrop_url IS NOT NULL AND s.backdrop_url <> '', "
                "se.poster_url IS NOT NULL AND se.poster_url <> '', "
                "s.poster_url IS NOT NULL AND s.poster_url <> '' "
                "FROM episodes e JOIN shows s ON s.id = e.show_id "
                "LEFT JOIN seasons se ON se.show_id = e.show_id AND se.season_number = e.season_number "
                "WHERE e.id IN (%s)" % ",".join("?" for _ in chunk), chunk):
            out[("episode", str(r[0]))] = episode_art(r[0], r[1], r[2], r[3], r[4], r[5], r[6])
    return out


def attach(rows: list, video_db: Any) -> list:
    """progress rows (core/player/progress.py) with their card art fields.
    a row the video db doesn't know keeps what it had; never fails the rail."""
    want = [r for r in rows if r.get("item_type") in ("movie", "episode")]
    if not want or video_db is None:
        return rows
    try:
        conn = video_db._get_connection()
        try:
            found = lookup(conn,
                           [r.get("item_id") for r in want if r.get("item_type") == "movie"],
                           [r.get("item_id") for r in want if r.get("item_type") == "episode"])
        finally:
            conn.close()
    except Exception as exc:   # noqa: BLE001 - the rail still draws from its own meta
        import logging
        logging.getLogger("player.card_art").debug("card art skipped: %s", exc)
        return rows
    for r in want:
        art = found.get((r.get("item_type"), str(r.get("item_id"))))
        if art:
            r.update(art)
    return rows


__all__ = ["attach", "lookup", "episode_art", "movie_art", "still", "backdrop", "banner", "poster"]
