"""The guide's channel list and each channel's broadcast options: a port of
webui/src/routes/player/-lib/guide-assembly.ts, guide-schedule.ts and
premieres.ts, plus the guide page's own glue (which playlists make
channels, the daily page of songs). Parity-tested against the TypeScript.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.player.guide import channels as C
from core.player.guide.schedule import GuideClock

PLAYLIST_CHANNELS = 8
MUSIC_POOL = 300


def first_playlists(playlists: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """the playlists that become channels: the first eight with three songs or more"""
    return [p for p in playlists if (p.get("track_count") or 0) > 2][:PLAYLIST_CHANNELS]


def music_pool_path(date_string: str) -> str:
    """the songs the Music channel airs today, from all over the library: drawn by
    id with the day as the seed. it was one page of the songs list, and a page
    deep in 300k songs held every guide build up for most of a minute. guide.tsx
    asks the same way"""
    from urllib.parse import quote
    return f"/api/library/v2/songs/shuffle?count={MUSIC_POOL}&seed={quote(f'music|{date_string}')}&view=guide"


def js_date_string(ms: float, tz) -> str:
    """Date.prototype.toDateString(): 'Sun Dec 13 2026'"""
    import datetime as _dt
    t = _dt.datetime.fromtimestamp(ms / 1000, tz)
    return t.strftime("%a %b ") + f"{t.day:02d} {t.year:04d}"


def music_pool_tracks(songs: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """useMusicPool's mapping of a songs page"""
    out = []
    for song in songs:
        duration = song.get("duration")
        album = song.get("album_id")
        out.append({"id": song.get("id"), "title": song.get("title"), "artist": song.get("artist_name"),
                    "seconds": duration / 1000 if duration else None,
                    "href": f"/player/music/album/{album}" if album else None,
                    "art": C.album_art(album)})
    return out


def guide_channel_list(parts: Dict[str, Any], now_ms: float, local_tz=None) -> List[Dict[str, Any]]:
    """guideChannelList: every channel the guide could show, before the lineup"""
    ep_cache: Dict[int, List[Dict[str, Any]]] = {}
    catalog = parts["catalog"]
    out = C.auto_channels(catalog, now_ms, local_tz, ep_cache=ep_cache)
    if parts.get("studioCollections"):
        out += C.studio_collection_channels(parts["studioCollections"], catalog, ep_cache)
    music = C.music_type_channel(parts.get("musicPool") or [])
    if music:
        out.insert(min(3, len(out)), music)
    for p in parts.get("playlists") or []:
        songs = [t for t in p.get("songs") or [] if t.get("track_id") is not None]
        channel = C.playlist_channel({"id": p["id"], "name": p["name"], "tracks": [
            {"id": t["track_id"], "title": t.get("title"), "artist": t.get("artist"),
             "seconds": t["duration_ms"] / 1000 if t.get("duration_ms") else None,
             "art": C.album_art(t["album_id"]) if t.get("album_id") else None}
            for t in songs]})
        if channel:
            out.append(channel)
    for season in parts.get("seasons") or []:
        channel = C.season_channel(season, catalog)
        if channel:
            out.append(channel)
    for mc in parts.get("musicChannels") or []:
        channel = C.server_music_channel(mc)
        if channel:
            out.append(channel)
    marathons = parts.get("marathons") or {}
    people_for: Callable[[Dict[str, Any]], Any] = parts.get("peopleFor") or (lambda spec: None)
    for saved in parts.get("made") or []:
        spec = saved["spec"]
        channel = C.spec_channel(saved, catalog, parts["today"],
                                 marathons.get(spec.get("show")) if spec.get("show") else None,
                                 people_for(spec), ep_cache, marathons)
        if channel:
            out.append(channel)
    return out


# ── broadcast options (guide-schedule.ts, premieres.ts) ────────────────────

def shared_commercials(cfg: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not cfg or not cfg.get("enabled") or not cfg.get("clips"):
        return None
    clips = cfg["clips"]
    key = f"1:{cfg.get('era')}:{cfg.get('mode')}:{len(clips)}:{clips[0].get('id') or ''}:{clips[-1].get('id') or ''}"
    return {"enabled": True, "era": cfg.get("era"), "mode": cfg.get("mode"), "clips": clips, "key": key}


def _premiere_item(p: Dict[str, Any]) -> Dict[str, Any]:
    show = p.get("kind") == "episode"
    owner = (p.get("show_id") if p.get("show_id") is not None else p.get("id")) if show else p.get("id")
    return {"key": p.get("key"), "title": p.get("title"),
            "subtitle": p.get("subtitle") if p.get("subtitle") is not None else None,
            "seconds": p.get("seconds"),
            "href": f"/player/tv/{owner}" if show else f"/player/movies/{owner}",
            "art": C.poster_url("show" if show else "movie", owner) if p.get("has_poster") else None,
            "wide": p.get("landscape_url") or None,
            "kind": "episode" if show else "movie"}


def premieres_for(server: Optional[Sequence[Dict[str, Any]]], channels: Sequence[Dict[str, Any]]):
    out: Dict[str, List[Dict[str, Any]]] = {}
    if not server:
        return out
    hosts = {c["id"] for c in channels if not c.get("music") and not c.get("ordered")}
    for p in server:
        home = next((h for h in p.get("homes") or [] if h in hosts), None)
        seconds = p.get("seconds")
        at = p.get("at")
        if not home or not (isinstance(seconds, (int, float)) and seconds > 0) \
                or not (isinstance(at, (int, float)) and math.isfinite(at)):
            continue
        out.setdefault(home, []).append({"item": _premiere_item(p), "at": at})
    return out


def schedule_options(today: float, commercials, premieres, clock: GuideClock) -> Dict[str, Any]:
    """guideScheduleOptions"""
    out = {"daypart": True, "blocks": 1, "rotateShows": True, "today": clock.start_of_day(today),
           "commercials": commercials}
    if premieres:
        out["premieres"] = premieres
    return out


def scheduled_channels(lined: Sequence[Dict[str, Any]], today: float, commercials, premieres,
                       clock: GuideClock) -> List[Dict[str, Any]]:
    """scheduledChannels: the shown channels, numbered, each video channel
    with its shared broadcast options"""
    visible = [c for c in lined if not c.get("hidden")]
    homes = premieres_for(premieres, lined)
    out = []
    for c in C.number_channels(visible):
        if c.get("music"):
            out.append(c)
        else:
            options = schedule_options(today, commercials, homes.get(c["id"]), clock)
            # a made channel's own say in how it airs (picks, how often, blocks)
            if c.get("air"):
                options = {**options, **c["air"]}
            out.append({**c, "schedule": options})
    return out
