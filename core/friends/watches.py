"""what you watched at a friend's place, on this server.

the friend's server records nothing about you. here:

  * a title this server has too (the same TMDB id) is marked watched on its
    own copy, the way finishing it here would: checks, next up, the media
    server and Trakt follow as they always do;
  * every finished one, owned here or not, goes into Server Activity's
    history as a play "at <friend>", so it shows in history and stats;
  * a song played there is a play in your listening history like any other,
    on your own copy when you have the song;
  * the friend's own catalog gets your checks and bars laid over it from
    what is kept here (core/friends/place.py), never from theirs.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from core.friends import place as P
from utils.logging_config import get_logger

logger = get_logger("friend_watches")

PLAYER_MIN_SECONDS = 15.0


# ── the checks on their catalog ──────────────────────────────────────────

def kept_rows(player_db, profile_id: int, friend_id: int) -> Dict[tuple, tuple]:
    """(movie|episode, their id) -> (position, duration, finished)"""
    from core.player import progress
    progress.ensure_schema(player_db)
    kinds = {P.kept_type(friend_id, k): k for k in ("movie", "episode")}
    with player_db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT item_type, item_id, position_seconds, duration_seconds, finished FROM {progress.TABLE} "
            f"WHERE profile_id = ? AND item_type IN (?, ?)", (int(profile_id), *kinds)).fetchall()
    return {(kinds[r[0]], str(r[1])): (float(r[2] or 0), r[3], bool(r[4])) for r in rows}


def overlay_catalog(data: Dict[str, Any], rows: Dict[tuple, tuple]) -> Dict[str, Any]:
    """the friend's catalog with this profile's watched ids and places, in the
    same fields this server's own catalog gives (core/player/watched_overlay.py)"""
    from core.player.watched_overlay import with_place
    watched = {"movie": [], "episode": [], "youtube": []}
    places: Dict[str, Dict[str, Any]] = {"movie": {}, "episode": {}}
    for (kind, iid), (pos, dur, done) in rows.items():
        if done:
            watched[kind].append(iid)
        elif pos >= PLAYER_MIN_SECONDS:
            places[kind][iid] = {"position_seconds": round(pos, 1),
                                 "duration_seconds": int(dur) if dur else None, "watched": False}
    out = dict(data)
    out["watched"], out["progress"] = watched, places
    if isinstance(out.get("recent_episodes"), list):
        out["recent_episodes"] = with_place(out["recent_episodes"], watched, places)
    return out


# ── a title finished there ───────────────────────────────────────────────

def identify(kind: str, item_id: str, ask: Callable[[str], Optional[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """{tmdb_id, title, year, season, episode, show} of the friend's title,
    asked of the friend (ask(path) -> its json, or None)"""
    if kind == "movie":
        d = ask(f"/api/video/detail/movie/{int(item_id)}")
        return {"tmdb_id": d.get("tmdb_id"), "title": d.get("title") or "", "year": d.get("year")} if d else None
    if kind == "episode":
        ctx = ask(f"/api/player/episode/{int(item_id)}/context")
        if not ctx or not ctx.get("show_id"):
            return None
        show = ask(f"/api/video/detail/show/{int(ctx['show_id'])}") or {}
        return {"tmdb_id": show.get("tmdb_id"), "show": show.get("title") or "", "year": show.get("year"),
                "season": ctx.get("season_number"), "episode": ctx.get("episode_number"),
                "title": next((e.get("title") for s in show.get("seasons") or [] for e in s.get("episodes") or []
                               if e.get("season_number") == ctx.get("season_number")
                               and e.get("episode_number") == ctx.get("episode_number")), "") or ""}
    return None


def own_copy(video_db, kind: str, found: Dict[str, Any]) -> Optional[int]:
    """this server's own movie or episode with the same TMDB id, or None"""
    tmdb = found.get("tmdb_id")
    if not tmdb:
        return None
    try:
        if kind == "movie":
            hit = video_db.owned_by_tmdb_ids("movie", [int(tmdb)])
            return int(hit[0]["id"]) if hit else None
        show = video_db.owned_by_tmdb_ids("show", [int(tmdb)])
        if not show or found.get("season") is None or found.get("episode") is None:
            return None
        eid = video_db.episode_id_for(int(show[0]["id"]), found["season"], found["episode"])
        return int(eid) if eid else None
    except Exception:  # noqa: BLE001 - not finding it is no failure
        logger.debug("own copy lookup failed", exc_info=True)
        return None


def history_row(friend_name: str, profile: Dict[str, Any], kind: str, found: Dict[str, Any],
                duration: Optional[float], *, now: Optional[float] = None) -> Dict[str, Any]:
    """one finished play, as Server Activity's history keeps them"""
    now = time.time() if now is None else now
    secs = float(duration or 0)
    show = kind == "episode"
    key = str(uuid.uuid4())
    return {
        "play_key": f"friend:{key}", "group_key": f"friend:{key}", "source": "friend", "server": "friend",
        "server_name": friend_name, "kind": kind, "title": found.get("title") or "",
        "grandparent_title": found.get("show") if show else None, "year": found.get("year"),
        "season": found.get("season") if show else None, "episode": found.get("episode") if show else None,
        "subtitle": f"at {friend_name}", "user": str(profile.get("name") or ""), "user_id": str(profile.get("id")),
        "player_product": "SoulSync", "player_name": f"at {friend_name}", "remote": 1,
        "started_at": now - secs, "stopped_at": now, "last_seen": now,
        "duration_ms": int(secs * 1000) or None, "position_ms": int(secs * 1000) or None,
        "max_position_ms": int(secs * 1000) or None, "percent": 100, "played_ms": int(secs * 1000),
        "paused_ms": 0, "buffering_ms": 0, "pause_count": 0, "buffer_count": 0, "sent_kb": 0,
    }


def record(friend: Dict[str, Any], profile: Dict[str, Any], kind: str, item_id: str, duration: Optional[float], *,
           ask: Callable[[str], Optional[Dict[str, Any]]], video_db, mark: Callable[[str, int], Any],
           write: Callable[[List[tuple]], None]) -> Dict[str, Any]:
    """the whole of it, once per finish: what it is, your own copy marked, the
    history row. {found, own_id}"""
    found = identify(kind, item_id, ask) or {}
    own = own_copy(video_db, kind, found) if found else None
    if own is not None:
        try:
            mark(kind, own)
        except Exception:  # noqa: BLE001 - history still records it
            logger.debug("marking the own copy failed", exc_info=True)
    if found:
        write([("play", history_row(friend["name"], profile, kind, found, duration))])
    return {"found": found, "own_id": own}


# ── a song played there ──────────────────────────────────────────────────

def own_song(db, title: str, artist: str) -> Optional[int]:
    """this server's own copy of a song, by title and artist, when whoever is
    asking may see it; None otherwise"""
    from core.profile_visibility import visible_ids
    try:
        hit = next(iter(db.resolve_library_tracks([(title, artist)]).values()), None)
        if hit is None:
            return None
        with db._get_connection() as conn:
            ok = visible_ids("track", [hit["id"]], music_conn=conn, require_owned=True)
        return int(hit["id"]) if int(hit["id"]) in ok else None
    except Exception:  # noqa: BLE001 - the play counts without it
        logger.debug("own song lookup failed", exc_info=True)
        return None


def heard(db, profile_id: int, track: Dict[str, Any], duration_ms: Any) -> Dict[str, Any]:
    """a play in this profile's listening history. the friend's number for the
    song is some other song's here, so only its names come along"""
    from datetime import datetime, timezone

    from core.playback.record_play import record_play
    title, artist = str(track.get("title") or "").strip(), str(track.get("artist") or "").strip()
    play: Dict[str, Any] = {"title": title, "artist": artist, "album": str(track.get("album") or "").strip()}
    own = own_song(db, title, artist) if title and artist else None
    if own is not None:
        play["lib2_track_id"] = own
    out = record_play(db, profile_id, play, played_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                      duration_ms=duration_ms or 0)
    return {"play_id": out["play_id"], "skipped": out["skipped"]}


__all__ = ["own_song", "heard", "kept_rows", "overlay_catalog", "identify", "own_copy", "history_row", "record"]
