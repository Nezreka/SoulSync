"""a movie or an episode from the video library, by its library id, and
one of its files (``part``, a media file id) when it has several; the
biggest otherwise, as the detail page's version picker does.

the title must be inside the profile's rating cap (an episode goes by its
show's), and an episode of an anime show is held to the anime rows. the file is read from disk when this box can reach it (the
video path resolver re-roots the server's path), else relayed from the
media server, which knows where every file lives. the codec verdict says
whether a browser can play it as it is.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

from core.player.playable import Refused, Source


def _title(conn, kind: str, item_id: int) -> Optional[Dict[str, Any]]:
    """the rating that applies and the tmdb handle the media server relay needs"""
    if kind == "movie":
        r = conn.execute(
            "SELECT content_rating, tmdb_id, runtime_minutes FROM movies WHERE id = ?", (item_id,)
        ).fetchone()
        return {"rating": r[0], "tmdb_id": r[1], "runtime_minutes": r[2]} if r else None
    r = conn.execute(
        "SELECT s.content_rating, s.tmdb_id, e.season_number, e.episode_number, e.runtime_minutes, s.id "
        "FROM episodes e JOIN shows s ON s.id = e.show_id WHERE e.id = ?", (item_id,)).fetchone()
    return {"rating": r[0], "tmdb_id": r[1], "season": r[2], "episode": r[3],
            "runtime_minutes": r[4], "show_id": r[5]} if r else None


def _track_title(kind: str, title: Dict[str, Any]) -> Optional[str]:
    if title.get("tmdb_id"):
        return f"{'movie' if kind == 'movie' else 'show'}:tmdb:{title['tmdb_id']}"
    return f"show:{title['show_id']}" if title.get("show_id") else None


def track_title(kind: str, item_id: Any) -> Optional[str]:
    """what a hand's pick of a track is kept for, without looking for a file"""
    from api.video import get_video_db
    conn = get_video_db()._get_connection()
    try:
        return _track_title(kind, _title(conn, kind, int(item_id)) or {})
    finally:
        conn.close()


def _file(conn, kind: str, item_id: int, part: Any) -> Optional[Dict[str, Any]]:
    import sqlite3
    column = "movie_id" if kind == "movie" else "episode_id"
    args: list = [item_id]
    where = f"WHERE {column} = ?"
    if part not in (None, ""):
        try:
            args.append(int(part))
        except (TypeError, ValueError):
            raise Refused(400, "bad_part", "That isn't one of its files.") from None
        where += " AND id = ?"
    full_sql = (f"SELECT id, relative_path, size_bytes, video_codec, audio_codec, runtime_seconds, "  # noqa: S608
                f"resolution, dynamic_range, audio_channels, atmos, "
                f"bit_depth, pix_fmt, interlaced, video_bitrate_kbps, audio_languages "
                f"FROM media_files {where} ORDER BY COALESCE(size_bytes, 0) DESC LIMIT 1")
    try:
        r = conn.execute(full_sql, args).fetchone()
        has_facts = True
    except sqlite3.OperationalError:
        base_sql = (f"SELECT id, relative_path, size_bytes, video_codec, audio_codec, runtime_seconds, "  # noqa: S608
                    f"resolution, dynamic_range, audio_channels, atmos "
                    f"FROM media_files {where} ORDER BY COALESCE(size_bytes, 0) DESC LIMIT 1")
        r = conn.execute(base_sql, args).fetchone()
        has_facts = False
    if not r:
        return None
    out = {"id": r[0], "path": r[1], "size": r[2], "video_codec": r[3], "audio_codec": r[4],
           "runtime": r[5], "height": _height(r[6]), "dynamic_range": r[7],
           "resolution": r[6], "audio_channels": r[8], "atmos": bool(r[9])}
    if has_facts:
        out.update({"bit_depth": r[10], "pix_fmt": r[11],
                    "interlaced": None if r[12] is None else bool(r[12]),
                    "video_bitrate_kbps": r[13], "audio_languages": r[14]})
    return out


def _height(resolution) -> int | None:
    """'1080p' -> 1080, '4k' / '2160p' -> 2160"""
    text = str(resolution or "").lower().strip()
    if text in ("4k", "uhd"):
        return 2160
    digits = text.rstrip("pi")
    return int(digits) if digits.isdigit() else None


def admit(kind: str, item_id: str) -> None:
    """the title's own checks (it exists, its rating is within this
    profile's cap), without looking for its files. raises Refused"""
    from api.video import get_video_db
    from api.video.kids import kind_allows, video_cap
    try:
        ident = int(item_id)
    except ValueError:
        raise Refused(400, "bad_id", "That isn't a library id.") from None
    conn = get_video_db()._get_connection()
    try:
        title = _title(conn, kind, ident)
    finally:
        conn.close()
    if not title:
        raise Refused(404, "not_found", "That isn't in your library.")
    if not kind_allows(video_cap(), "movie" if kind == "movie" else "show", title["rating"]):
        raise Refused(403, "restricted", "That isn't available on this profile.")


def locate(kind: str, item_id: str, part: Any = None) -> Source:
    from api.video import get_video_db
    from api.video.kids import kind_allows, kind_visible, title_cap_kind, video_cap
    from core.video.direct_play import direct_play_verdict, mime_for
    from core.video.path_resolver import resolve_video_file_path, video_base_dirs

    try:
        ident = int(item_id)
    except ValueError:
        raise Refused(400, "bad_id", "That isn't a library id.") from None
    db = get_video_db()
    conn = db._get_connection()
    try:
        title = _title(conn, kind, ident)
        if not title:
            raise Refused(404, "not_found", "That isn't in your library.")
        # over the cap is refused before anything about its files is read.
        # an episode goes by its show, an anime show's by the anime rows
        cap = video_cap()
        held = "movie" if kind == "movie" else title_cap_kind(db, cap, "show", library_id=title["show_id"])
        if not kind_visible(cap, held):
            raise Refused(403, "not_allowed", "That isn't part of your profile.")
        if not kind_allows(cap, held, title["rating"]):
            raise Refused(403, "restricted", "That isn't available on this profile.")
        # #2565: 'stream' asks for the stream folder's copy on purpose (a busy
        # server, a file that's elsewhere); without a file it's the fallback
        f = None if str(part or "") == "stream" else _file(conn, kind, ident, part)
    finally:
        conn.close()
    if not f:
        streamed = _stream_source(db, kind, ident, title)
        if streamed:
            return streamed
        raise Refused(404, "no_file", "There's no file for that yet.")

    verdict = direct_play_verdict(f["path"], f["video_codec"], f["audio_codec"])
    duration = float(f["runtime"]) if f["runtime"] else None
    if not duration and title.get("runtime_minutes"):
        try:
            mins = float(title["runtime_minutes"])
            if mins > 0:
                duration = mins * 60.0
        except (TypeError, ValueError):
            pass
    local = resolve_video_file_path(f["path"], video_base_dirs(db), size_bytes=f["size"])
    if not duration and local:
        from core.player.sources.youtube import _probe_duration
        duration = _probe_duration(local)
    # what stats for nerds shows about the file (never where it is)
    extra = {"file_id": f["id"], "file": {"height": f["height"], "size_bytes": f["size"],
                                          "dynamic_range": f["dynamic_range"],
                                          "runtime_seconds": duration or f["runtime"]}}
    private = {"video_codec": f["video_codec"], "audio_codec": f["audio_codec"],
               "height": f["height"], "dynamic_range": f["dynamic_range"],
               # what a hand's pick of a track is kept for: the show, in every library it's in
               "track_title": _track_title(kind, title), "audio_languages": f.get("audio_languages"),
               # the player's quality badges (core/player/quality_badges)
               "resolution": f["resolution"], "audio_channels": f["audio_channels"], "atmos": f["atmos"],
               # its loudness is kept by file name + size (core/video/loudness)
               "file_name": re.split(r"[\\/]", str(f["path"] or ""))[-1], "size_bytes": f["size"],
               # persisted probe facts (NULL until first probe writes them back)
               "bit_depth": f.get("bit_depth"), "pix_fmt": f.get("pix_fmt"),
               "interlaced": f.get("interlaced"), "video_bitrate_kbps": f.get("video_bitrate_kbps")}
    if local:
        return Source("file", mime_for(local), path=local, duration=duration, verdict=verdict,
                      extra=extra, private=private)

    from core.video.media_stream import server_stream_target
    target = server_stream_target(
        db, kind, tmdb_id=title["tmdb_id"], season=title.get("season"), episode=title.get("episode"),
        want_size=f["size"], want_path=f["path"])
    if target and target.get("url"):
        extra["via"] = target.get("server")
        return Source("relay", mime_for(f["path"]), url=target["url"], duration=duration,
                      verdict=verdict, extra=extra, private=private)
    streamed = _stream_source(db, kind, ident, title)
    if streamed:
        return streamed
    why = (target or {}).get("error") or "your media server had no file for it"
    raise Refused(404, "no_file", f"SoulSync can't reach the file, and {why}.")


def _stream_source(db, kind: str, ident: int, title: Dict[str, Any]) -> Optional[Source]:
    """the title's stream folder pointer as a source (#2565), or None. a
    .strm url plays through the relay, a link or a .strm path as a file. one
    that can't play says why instead of a plain no file"""
    from core.video.direct_play import mime_for
    from core.video.stream_links import stream_for
    try:
        link = stream_for(db, "movie" if kind == "movie" else "episode", ident)
    except Exception:  # noqa: BLE001 - an install without stream folders
        return None
    if not link:
        return None
    if link["state"] != "ok":
        raise Refused(404, "stream_broken", f"Its stream can't play: {link['error'] or link['state']}.")
    target = str(link["target"] or "")
    duration = None
    try:
        mins = float(title.get("runtime_minutes") or 0)
        duration = mins * 60.0 if mins > 0 else None
    except (TypeError, ValueError):
        pass
    extra = {"via": "stream", "stream": {"type": link["type"]}}
    if target.lower().startswith(("http://", "https://")):
        mime = mime_for(target.split("?", 1)[0])
        # a stream url names no container more often than not: mp4 is the safe guess
        return Source("relay", "video/mp4" if mime == "application/octet-stream" else mime, url=target,
                      duration=duration, extra=extra, private={})
    if not os.path.isfile(target):
        raise Refused(404, "stream_broken", "Its stream points at a file that isn't there.")
    return Source("file", mime_for(target), path=target, duration=duration, extra=extra, private={})
