"""what the tv home's hero plays while focus rests on a title (Dec 16).

the apps (android tv, roku) start a muted clip in the hero's art once focus
has rested on a movie, show or episode for a moment. which clip is this
module's call, so every app shows the same thing:

* part way in (30 s or more): the 30 s before the resume point. Play then
  carries on from the moment shown.
* a show whose next episode is unstarted (or under 30 s in): the last 30 s
  of the episode watched before it, labelled "Previously" (the 30 s before
  its credits when the credits are marked). Play starts the next episode
  from the top.
* anything else: its trailer, when tmdb has one. Play starts from the start.
* no trailer: nothing (the art stays). never a guessed clip from the film:
  a random moment of something unwatched is a spoiler.

a downloaded youtube video has no trailer: part way in it plays the 30 s
before the resume point like a film, otherwise its own first 30 s ("start";
a video's opening spoils nothing). Play starts from the start. one that
isn't downloaded plays from youtube's embed, so it has no clip (the art).

the place is the newer of the player's own and the media server's, by the
rules the continue rail and home's bars use (watched_overlay._place). the
guest records nothing, so it gets trailers only.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

CLIP_SECONDS = 30.0
# under this a place isn't worth a clip of its own (the trailer plays instead)
RESUME_MIN_SECONDS = 30.0
# a credits marker this early is a cold open's, not the end's
CREDITS_MIN_SECONDS = 60.0

RESUME = "resume"
PREVIOUSLY = "previously"
TRAILER = "trailer"
START = "start"
NONE = "none"


def resume_clip(resume_s: float) -> Tuple[float, float]:
    """the 30 s before a resume point (from 0 when it's closer than that)"""
    end = max(0.0, float(resume_s))
    return round(max(0.0, end - CLIP_SECONDS), 3), round(end, 3)


def tail_clip(duration_s: Optional[float], credits_start_s: Optional[float] = None) -> Optional[Tuple[float, float]]:
    """an episode's last 30 s before its credits (before its end when they
    aren't marked). None when its length isn't known: a guessed end could
    land anywhere"""
    if not duration_s or duration_s <= CLIP_SECONDS:
        return None
    end = float(duration_s)
    if credits_start_s is not None and CREDITS_MIN_SECONDS <= float(credits_start_s) < end:
        end = float(credits_start_s)
    return round(max(0.0, end - CLIP_SECONDS), 3), round(end, 3)


def plan(target: Optional[Tuple[str, str]], resume_s: float = 0.0,
         previous: Optional[Dict[str, Any]] = None, trailer_key: Optional[str] = None) -> Dict[str, Any]:
    """the preview for one hero title. pure.

    target: (item_type, item_id) Play plays (the movie, or the episode a show
    is on), None for a show with nothing to continue. resume_s: the target's
    place. previous: {"item_id", "start", "end"} for the episode watched
    before an episode target. trailer_key: tmdb's youtube key.

    {"mode", "label", "clip", "trailer", "play"}: clip {item_type, item_id,
    start, end} for resume and previously; trailer {key, url} for trailer;
    play {item_type, item_id, start} or None (the title's page instead)."""
    out: Dict[str, Any] = {"mode": NONE, "label": None, "clip": None, "trailer": None, "play": None}
    if target is not None:
        out["play"] = {"item_type": target[0], "item_id": str(target[1]), "start": 0.0}
    if target is not None and resume_s >= RESUME_MIN_SECONDS:
        start, end = resume_clip(resume_s)
        out.update(mode=RESUME,
                   clip={"item_type": target[0], "item_id": str(target[1]), "start": start, "end": end})
        out["play"]["start"] = end
        return out
    if target is not None and target[0] == "episode" and previous:
        out.update(mode=PREVIOUSLY, label="Previously",
                   clip={"item_type": "episode", "item_id": str(previous["item_id"]),
                         "start": previous["start"], "end": previous["end"]})
        return out
    if trailer_key:
        out.update(mode=TRAILER, trailer={"key": trailer_key, "url": f"/api/player/trailer/{trailer_key}/stream"})
    return out


def youtube_plan(video_id: str, resume_s: float = 0.0, duration_s: Optional[float] = None,
                 downloaded: bool = True) -> Dict[str, Any]:
    """the preview for a youtube video. pure. part way in (30 s or more):
    the 30 s before the place, Play carries on from it. otherwise its first
    30 s (all of it when it's shorter), Play starts from the top. not
    downloaded: no clip"""
    out: Dict[str, Any] = {"mode": NONE, "label": None, "clip": None, "trailer": None, "play": None}
    if not downloaded:
        return out
    vid = str(video_id)
    out["play"] = {"item_type": "youtube", "item_id": vid, "start": 0.0}
    if resume_s >= RESUME_MIN_SECONDS:
        start, end = resume_clip(resume_s)
        out.update(mode=RESUME, clip={"item_type": "youtube", "item_id": vid, "start": start, "end": end})
        out["play"]["start"] = end
        return out
    end = CLIP_SECONDS
    if duration_s and float(duration_s) > 0:
        end = min(CLIP_SECONDS, float(duration_s))
    out.update(mode=START, clip={"item_type": "youtube", "item_id": vid, "start": 0.0, "end": round(end, 3)})
    return out


# ── reads ────────────────────────────────────────────────────────────────

def _mine(player_db: Any, profile_id: Optional[int], kind: str, item_id: Any) -> Optional[tuple]:
    """the player's own row for one title: (position, duration, finished,
    updated_at), the shape watched_overlay._place reads"""
    from core.player import progress
    if profile_id is None or player_db is None:
        return None
    row = progress.get(player_db, int(profile_id), kind, str(item_id))
    if not row:
        return None
    from core.player.progress import _parse_ts
    return (float(row.get("position_seconds") or 0), row.get("duration_seconds"),
            bool(row.get("finished")), _parse_ts(row.get("updated_at")))


def _server(conn, watcher_rows: Optional[int], kind: str, item_id: Any) -> Optional[tuple]:
    """the library's watch state for one movie or episode: (play_count,
    offset_ms, last_viewed_at, runtime_minutes)"""
    from database.video_database import _watch_cols
    table, alias = ("movies", "m") if kind == "movie" else ("episodes", "e")
    join, pc, lv, vo = _watch_cols(alias, kind, watcher_rows)
    r = conn.execute(f"SELECT {pc}, {vo}, {lv}, {alias}.runtime_minutes FROM {table} {alias}{join} "  # noqa: S608
                     f"WHERE {alias}.id = ?", (int(item_id),)).fetchone()
    return tuple(r) if r else None


def place_seconds(video_db: Any, player_db: Any, watcher_rows: Optional[int], profile_id: Optional[int],
                  kind: str, item_id: Any) -> float:
    """where this profile is in one movie or episode, 0 when it isn't part way"""
    from core.player.watched_overlay import _place
    conn = video_db._get_connection()
    try:
        server = _server(conn, watcher_rows, kind, item_id)
    finally:
        conn.close()
    got = _place(_mine(player_db, profile_id, kind, item_id), server)
    return float(got["position_seconds"]) if got else 0.0


def _episode_rows(conn, watcher_rows: Optional[int], show_id: int) -> list:
    """a show's owned episodes in airing order (specials last), with the
    profile's play count"""
    from database.video_database import _watch_cols
    join, pc, _lv, _vo = _watch_cols("e", "episode", watcher_rows)
    return conn.execute(
        f"SELECT e.id, {pc}, e.runtime_minutes FROM episodes e{join} "  # noqa: S608
        "WHERE e.show_id = ? AND e.has_file = 1 "
        "ORDER BY (e.season_number = 0), e.season_number, e.episode_number", (int(show_id),)).fetchall()


def show_of_episode(video_db: Any, episode_id: Any) -> Optional[int]:
    conn = video_db._get_connection()
    try:
        r = conn.execute("SELECT show_id FROM episodes WHERE id = ?", (int(episode_id),)).fetchone()
    finally:
        conn.close()
    return int(r[0]) if r else None


def _episode_length(video_db: Any, episode_id: int, runtime_minutes: Any,
                    player_duration: Any) -> Tuple[Optional[float], Optional[float]]:
    """(duration, credits start) of an episode's file, off what's stored: the
    file's probed length, else the player's saved one, else the listed
    runtime. the credits marker when the file has one. no file is read"""
    duration: Optional[float] = None
    credits: Optional[float] = None
    try:
        from core.video.markers import merge, service, store
        ids = service.item_file_ids(video_db, "episode", episode_id)
        if ids:
            with store.connect(video_db) as conn:
                r = conn.execute("SELECT runtime_seconds FROM media_files WHERE id = ?", (ids[0],)).fetchone()
            if r and r[0]:
                duration = float(r[0])
            marks = merge.best(service.candidates(video_db, ids[0], None, duration),
                               store.suppressed(video_db, ids[0]), duration)
            starts = [float(m["start"]) for m in marks if m.get("kind") == "credits"]
            credits = min(starts) if starts else None
    except Exception:  # noqa: BLE001 - no markers is the end of the file
        from utils.logging_config import get_logger
        get_logger("hero_preview").debug("episode %s length unreadable", episode_id, exc_info=True)
    if duration is None and player_duration:
        duration = float(player_duration)
    if duration is None and runtime_minutes:
        duration = float(runtime_minutes) * 60.0
    return duration, credits


def previous_clip(video_db: Any, player_db: Any, watcher_rows: Optional[int], profile_id: Optional[int],
                  episode_id: Any) -> Optional[Dict[str, Any]]:
    """the end of the episode just before this one, when this profile watched
    it: {"item_id", "start", "end"}. None for a first episode, one the
    profile skipped (its ending would spoil it), or one whose length isn't known"""
    show_id = show_of_episode(video_db, episode_id)
    if show_id is None:
        return None
    conn = video_db._get_connection()
    try:
        rows = _episode_rows(conn, watcher_rows, show_id)
    finally:
        conn.close()
    ids = [int(r[0]) for r in rows]
    if int(episode_id) not in ids:
        return None
    i = ids.index(int(episode_id))
    if i == 0:
        return None
    prev_id, prev_plays, prev_runtime = int(rows[i - 1][0]), rows[i - 1][1], rows[i - 1][2]
    mine = _mine(player_db, profile_id, "episode", prev_id)
    finished_here = bool(mine and mine[2])
    if not (int(prev_plays or 0) > 0 or finished_here):
        return None
    duration, credits = _episode_length(video_db, prev_id, prev_runtime, mine[1] if mine else None)
    window = tail_clip(duration, credits)
    if window is None:
        return None
    return {"item_id": str(prev_id), "start": window[0], "end": window[1]}


def build(video_db: Any, player_db: Any, *, kind: str, item_id: int, profile_id: Optional[int],
          watcher_rows: Optional[int], guest: bool = False,
          trailer_for: Callable[[str, int], Optional[str]] = lambda k, i: None) -> Dict[str, Any]:
    """the plan for a movie, show or episode of the library. trailer_for
    (kind, id) -> tmdb key is asked only when the plan comes to a trailer"""
    target: Optional[Tuple[str, str]] = None
    resume_s = 0.0
    previous = None
    trailer_kind, trailer_id = kind, int(item_id)
    if kind == "movie":
        target = ("movie", str(item_id))
    elif kind == "episode":
        target = ("episode", str(item_id))
        show_id = show_of_episode(video_db, item_id)
        if show_id is None:
            return plan(None)
        trailer_kind, trailer_id = "show", show_id
    elif kind == "show":
        nu = None if guest else video_db.show_next_up(int(item_id), watcher=watcher_rows)
        if nu and nu.get("episode_id"):
            target = ("episode", str(nu["episode_id"]))
    if target is not None and not guest:
        resume_s = place_seconds(video_db, player_db, watcher_rows, profile_id, target[0], target[1])
        if target[0] == "episode" and resume_s < RESUME_MIN_SECONDS:
            previous = previous_clip(video_db, player_db, watcher_rows, profile_id, target[1])
    if resume_s >= RESUME_MIN_SECONDS or previous:
        return plan(target, resume_s, previous)
    return plan(target, resume_s, None, trailer_for(trailer_kind, trailer_id))


def youtube_file(video_db: Any, video_id: str) -> Tuple[bool, Optional[float]]:
    """(downloaded, its listed length) for a youtube video: the download
    ledger's completed, unpruned row, as the player's youtube source reads it"""
    conn = video_db._get_connection()
    try:
        row = conn.execute(
            "SELECT 1 FROM video_download_history "
            "WHERE source = 'youtube' AND outcome = 'completed' AND pruned_at IS NULL "
            "AND media_id = ? AND dest_path IS NOT NULL LIMIT 1", (str(video_id),)).fetchone()
        if not row:
            return False, None
        try:
            d = conn.execute("SELECT duration FROM youtube_channel_videos WHERE youtube_id = ? LIMIT 1",
                             (str(video_id),)).fetchone()
        except Exception:  # noqa: BLE001 - no catalog row is an unknown length
            d = None
    finally:
        conn.close()
    # the catalog keeps the badge text ("12:34")
    from core.player.youtube import parse_duration
    secs = parse_duration(d[0]) if d else None
    return True, (float(secs) if secs else None)


def build_youtube(video_db: Any, player_db: Any, *, video_id: str, profile_id: Optional[int],
                  guest: bool = False) -> Dict[str, Any]:
    """the plan for a youtube video. its place is the player's own (no media
    server tracks youtube); a finished video starts over. the guest records
    nothing, so it gets the opening"""
    downloaded, length = youtube_file(video_db, video_id)
    if not downloaded:
        return youtube_plan(video_id, downloaded=False)
    resume_s = 0.0
    if not guest:
        mine = _mine(player_db, profile_id, "youtube", video_id)
        if mine and not mine[2]:
            resume_s = mine[0]
        if length is None and mine and mine[1]:
            length = float(mine[1])
    return youtube_plan(video_id, resume_s, length)


def public_plan(p: Dict[str, Any], signed_trailer: Optional[str] = None) -> Dict[str, Any]:
    """the plan as the route answers it: the trailer's signed twin (for a
    player that can't send headers, roku) beside its plain address"""
    out = dict(p)
    if out.get("trailer") and signed_trailer:
        out["trailer"] = dict(out["trailer"], stream_url=signed_trailer)
    return out


__all__: List[str] = [
    "CLIP_SECONDS", "RESUME_MIN_SECONDS", "RESUME", "PREVIOUSLY", "TRAILER", "START", "NONE",
    "resume_clip", "tail_clip", "plan", "youtube_plan", "place_seconds", "previous_clip", "build",
    "youtube_file", "build_youtube", "public_plan",
]
