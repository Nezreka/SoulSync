"""youtube for the /player app, read from what soulsync already keeps.

three sources, all in the video db:
  * the channels a profile follows (video_watchlist, kind 'channel', source
    'youtube'), with their cached meta (youtube_channel_meta);
  * the channel catalogs the follow cache keeps (youtube_channel_videos,
    youtube_video_dates for upload dates): what can play as an embed;
  * the download ledger (video_download_history, source 'youtube',
    completed and not pruned): what is on disk and plays from the library.

nothing here calls youtube. a video is "downloaded" when the ledger has it.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import quote, unquote

LATEST_MAX = 60
DOWNLOADS_MAX = 120
CHANNEL_VIDEOS_MAX = 400


def parse_duration(text: Any) -> Optional[int]:
    """'1:02:03' / '32:08' / '45' as seconds, None for anything else."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return int(text) if text > 0 else None
    parts = str(text).strip().split(":")
    if not parts or not all(p.isdigit() for p in parts) or len(parts) > 3:
        return None
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + int(p)
    return seconds or None


def thumbnail(youtube_id: str, url: Any = None) -> str:
    """the cached thumbnail, else youtube's own 16:9 still for the id.
    Signed A/B test URLs (hq720_custom_*?sqp=...) expire with 404, so
    replace those with the permanent hqdefault.jpg for the video id."""
    if isinstance(url, str) and url.startswith("https://"):
        if "i.ytimg.com/vi/" in url and ("_custom_" in url or "?sqp=" in url):
            return f"https://i.ytimg.com/vi/{youtube_id}/hqdefault.jpg"
        return url
    return f"https://i.ytimg.com/vi/{youtube_id}/mqdefault.jpg"


def downloaded_ids(conn) -> Dict[str, Dict[str, Any]]:
    """youtube id -> its ledger row, for every video still on disk."""
    from database.packed_rows import packed_rows
    out: Dict[str, Dict[str, Any]] = {}
    rows = packed_rows(conn, """
            SELECT media_id, title, channel_id, published_at, completed_at, poster_url,
                   size_bytes, quality_label
            FROM video_download_history
            WHERE source = 'youtube' AND outcome = 'completed' AND pruned_at IS NULL
              AND media_id IS NOT NULL""")
    # newest first, read as one json row (#2816)
    rows.sort(key=lambda r: r[4] or "", reverse=True)
    for r in rows:
        if r[0] not in out:
            out[r[0]] = {"title": r[1], "channel_id": r[2], "published_at": r[3],
                         "completed_at": r[4], "poster_url": r[5], "size_bytes": r[6],
                         "quality": r[7]}
    return out


def _meta(conn) -> Dict[str, Dict[str, Any]]:
    return {r[0]: {"title": r[1], "handle": r[2], "avatar": r[3], "banner": r[4],
                   "subscribers": r[5], "description": r[6]}
            for r in conn.execute("""SELECT channel_id, title, handle, avatar_url, banner_url,
                                            subscriber_count, description
                                     FROM youtube_channel_meta""")}


def followed(conn, profile_id: int) -> Dict[str, Dict[str, Any]]:
    return {r[0]: {"title": r[1], "avatar": r[2], "followed_at": r[3]}
            for r in conn.execute("""SELECT source_id, title, poster_url, date_added
                                     FROM video_watchlist
                                     WHERE kind = 'channel' AND source = 'youtube'
                                       AND state = 'follow' AND profile_id = ?
                                       AND source_id IS NOT NULL""", (int(profile_id),))}


def _day(value: Any) -> Optional[str]:
    """'YYYY-MM-DD' from what the ledger or the cache holds ('20260701',
    '2026-07-01', '2026-07-01T…', a unix time), None for anything else."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        from datetime import datetime, timezone
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if len(text) == 8 and text.isdigit():
        text = f"{text[0:4]}-{text[4:6]}-{text[6:8]}"
    text = text[:10]
    if len(text) == 10 and text[4] == "-" and text[7] == "-" and text.replace("-", "").isdigit():
        return text
    return None


def _video(row, channel_title: Optional[str], ledger: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    vid = row["youtube_id"]
    on_disk = ledger.get(vid)
    return {
        "id": vid,
        "title": row["title"] or (on_disk or {}).get("title") or "",
        "channel_id": row["channel_id"],
        "channel_title": channel_title,
        "thumbnail": thumbnail(vid, row["thumbnail_url"]),
        "duration_seconds": parse_duration(row["duration"]),
        # the file's own date (yt-dlp's upload_date) is the real one; the
        # catalog's may be a guess from "2 months ago"
        "published_at": _day((on_disk or {}).get("published_at")) or _day(row["published_at"]),
        "views": row["view_count"],
        "downloaded": on_disk is not None,
    }


def _ledger_video(vid: str, entry: Dict[str, Any], channel_title: Optional[str]) -> Dict[str, Any]:
    return {
        "id": vid,
        "title": entry.get("title") or "",
        "channel_id": entry.get("channel_id"),
        "channel_title": channel_title,
        "thumbnail": thumbnail(vid, entry.get("poster_url")),
        "duration_seconds": None,
        "published_at": _day(entry.get("published_at")),
        "views": None,
        "downloaded": True,
        "downloaded_at": entry.get("completed_at"),
    }


def wanted_ids(conn, video_ids) -> Dict[str, str]:
    """youtube id -> how a missing video is on its way, like a show's missing
    episode: "downloading" while it fetches, its wishlist status once wished
    (any profile's: it's fetched for the house), "requested" while a request
    waits on approval. nothing for a video nobody asked for."""
    ids = [v for v in dict.fromkeys(video_ids) if v]
    if not ids:
        return {}
    out: Dict[str, str] = {}
    try:
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            for r in conn.execute(
                    "SELECT youtube_id FROM video_requests WHERE kind = 'youtube' "
                    "AND status = 'pending' AND youtube_id IN (%s)" % marks, chunk):
                out[r[0]] = "requested"
            for r in conn.execute(
                    "SELECT source_id, status FROM video_wishlist WHERE kind = 'video' "
                    "AND source = 'youtube' AND source_id IN (%s)" % marks, chunk):
                out[r[0]] = r[1] or "wanted"
            for r in conn.execute(
                    "SELECT media_id FROM video_downloads WHERE source = 'youtube' "
                    "AND status IN ('queued', 'downloading', 'importing', 'searching') "
                    "AND media_id IN (%s)" % marks, chunk):
                out[r[0]] = "downloading"
    except Exception:  # noqa: BLE001 - the page reads without it
        return out
    return out


def video_ids_by_channel(conn, channel_ids: Iterable[Any],
                         ledger: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, set]:
    """channel id -> every video id its page can list: the whole catalog (no
    page cap) plus the downloads the catalog doesn't have. what "mark the
    channel watched" marks and what the unwatched count counts."""
    cids = [str(c) for c in dict.fromkeys(channel_ids) if c]
    out: Dict[str, set] = {c: set() for c in cids}
    for start in range(0, len(cids), 500):
        chunk = cids[start:start + 500]
        for r in conn.execute(
                "SELECT channel_id, youtube_id FROM youtube_channel_videos WHERE channel_id IN (%s)"
                % ",".join("?" for _ in chunk), chunk):
            out[r[0]].add(r[1])
    for vid, entry in (downloaded_ids(conn) if ledger is None else ledger).items():
        if entry.get("channel_id") in out:
            out[entry["channel_id"]].add(vid)
    return out


def home(conn, profile_id: int, finished: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """the youtube page: followed channels (and any channel you have
    downloads from), the newest uploads across followed channels, and the
    newest downloads. with this profile's finished ids each channel says how
    many of its videos are left (unwatched_count), like a show."""
    meta = _meta(conn)
    follows = followed(conn, profile_id)
    ledger = downloaded_ids(conn)

    counts = {r[0]: (r[1], r[2]) for r in conn.execute("""
        SELECT v.channel_id, COUNT(*), MAX(d.published_at)
        FROM youtube_channel_videos v LEFT JOIN youtube_video_dates d ON d.youtube_id = v.youtube_id
        GROUP BY v.channel_id""")}
    on_disk_by_channel: Dict[str, int] = {}
    for entry in ledger.values():
        cid = entry.get("channel_id")
        if cid:
            on_disk_by_channel[cid] = on_disk_by_channel.get(cid, 0) + 1

    channel_ids = list(dict.fromkeys([*follows.keys(), *on_disk_by_channel.keys()]))
    channels = []
    for cid in channel_ids:
        m = meta.get(cid, {})
        f = follows.get(cid, {})
        total, latest = counts.get(cid, (0, None))
        channels.append({
            "id": cid,
            "title": m.get("title") or f.get("title") or cid,
            "handle": m.get("handle"),
            "avatar": m.get("avatar") or f.get("avatar"),
            "banner": m.get("banner"),
            "subscribers": m.get("subscribers"),
            "followed": cid in follows,
            "video_count": total,
            "downloaded_count": on_disk_by_channel.get(cid, 0),
            "latest_at": latest,
        })
    if finished is not None and channels:
        done = set(finished)
        ids = video_ids_by_channel(conn, [c["id"] for c in channels], ledger)
        for c in channels:
            mine = ids.get(c["id"], set())
            c["unwatched_count"] = len(mine - done)
    channels.sort(key=lambda c: (c["latest_at"] or ""), reverse=True)
    titles = {c["id"]: c["title"] for c in channels}

    latest: List[Dict[str, Any]] = []
    if follows:
        ids = list(follows)
        rows = conn.execute(
            """SELECT v.channel_id, v.youtube_id, v.title, v.thumbnail_url, v.duration, v.view_count,
                      d.published_at
               FROM youtube_channel_videos v JOIN youtube_video_dates d ON d.youtube_id = v.youtube_id
               WHERE v.channel_id IN (%s) AND d.published_at IS NOT NULL
               ORDER BY d.published_at DESC LIMIT ?""" % ",".join("?" for _ in ids),
            [*ids, LATEST_MAX]).fetchall()
        latest = [_video(r, titles.get(r["channel_id"]), ledger) for r in rows]

    downloads = [_ledger_video(vid, entry, titles.get(entry.get("channel_id")) or
                               (meta.get(entry.get("channel_id") or "", {}).get("title")))
                 for vid, entry in list(ledger.items())[:DOWNLOADS_MAX]]
    # durations for downloads come from the channel catalog when it has them
    if downloads:
        ids = [d["id"] for d in downloads]
        found = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT youtube_id, duration, view_count FROM youtube_channel_videos WHERE youtube_id IN (%s)"
            % ",".join("?" for _ in ids), ids)}
        for d in downloads:
            hit = found.get(d["id"])
            if hit:
                d["duration_seconds"] = parse_duration(hit[0])
                d["views"] = hit[1]

    return {"channels": channels, "latest": latest, "downloads": downloads}


def channel(conn, channel_id: str, profile_id: int) -> Optional[Dict[str, Any]]:
    meta = _meta(conn).get(channel_id)
    follows = followed(conn, profile_id)
    ledger = downloaded_ids(conn)
    rows = conn.execute(
        """SELECT v.channel_id, v.youtube_id, v.title, v.thumbnail_url, v.duration, v.view_count,
                  d.published_at
           FROM youtube_channel_videos v LEFT JOIN youtube_video_dates d ON d.youtube_id = v.youtube_id
           WHERE v.channel_id = ?
           ORDER BY d.published_at IS NULL, d.published_at DESC LIMIT ?""",
        (channel_id, CHANNEL_VIDEOS_MAX)).fetchall()
    on_disk = {vid: e for vid, e in ledger.items() if e.get("channel_id") == channel_id}
    if meta is None and not rows and not on_disk and channel_id not in follows:
        return None
    title = (meta or {}).get("title") or follows.get(channel_id, {}).get("title") or channel_id
    videos = [_video(r, title, ledger) for r in rows]
    seen = {v["id"] for v in videos}
    # downloads the catalog cache doesn't list (older uploads) still belong here
    videos += [_ledger_video(vid, e, title) for vid, e in on_disk.items() if vid not in seen]
    # a video not on disk is missing, the way a show's episode is: say when
    # it's already on its way so the app shows that instead of a request
    wanted = wanted_ids(conn, [v["id"] for v in videos if not v["downloaded"]])
    for v in videos:
        if not v["downloaded"]:
            v["wanted"] = wanted.get(v["id"])
    return {
        "channel": {
            "id": channel_id,
            "title": title,
            "handle": (meta or {}).get("handle"),
            "avatar": (meta or {}).get("avatar") or follows.get(channel_id, {}).get("avatar"),
            "banner": (meta or {}).get("banner"),
            "subscribers": (meta or {}).get("subscribers"),
            "description": (meta or {}).get("description"),
            "followed": channel_id in follows,
            "downloaded_count": len(on_disk),
        },
        "videos": videos,
    }


def with_progress(player_db: Any, profile_id: Optional[int], videos: List[Dict[str, Any]]) -> None:
    """where this profile is in each video, so a card can draw its bar like a
    movie's: position_seconds while it's part watched (0 otherwise) and
    watched once it's finished. one read for the whole list. a video the
    catalog has no length for takes the one the player saved."""
    from core.player import progress
    found = progress.positions(player_db, profile_id, "youtube", [v.get("id") for v in videos])
    for v in videos:
        row = found.get(str(v.get("id")))
        done = bool(row and row["finished"])
        v["watched"] = done
        v["position_seconds"] = 0 if not row or done else round(row["position_seconds"], 1)
        if row and not v.get("duration_seconds") and row["duration_seconds"]:
            v["duration_seconds"] = int(row["duration_seconds"])


def video_href(video_id: str, channel_id: Optional[str]) -> Optional[str]:
    """where a youtube video opens in the player: its channel, on that video.
    there's no page for a video on its own, so no channel means no link."""
    if not video_id or not channel_id:
        return None
    return f"/player/youtube/{quote(str(channel_id), safe='')}?video={quote(str(video_id), safe='')}"


def channel_ids(conn, video_ids: Iterable[Any]) -> Dict[str, str]:
    """youtube id -> its channel id, from the download ledger first, then
    the follow cache's channel catalogs."""
    ids = [str(v) for v in dict.fromkeys(video_ids) if v]
    out: Dict[str, str] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        for r in conn.execute(
                "SELECT media_id, channel_id FROM video_download_history WHERE source = 'youtube' "
                "AND channel_id IS NOT NULL AND channel_id != '' AND media_id IN (%s) "
                "ORDER BY completed_at" % marks, chunk):
            out[r[0]] = r[1]
        missing = [v for v in chunk if v not in out]
        if not missing:
            continue
        marks = ",".join("?" for _ in missing)
        for r in conn.execute(
                "SELECT youtube_id, channel_id FROM youtube_channel_videos "
                "WHERE youtube_id IN (%s)" % marks, missing):
            out.setdefault(r[0], r[1])
    return out


def link_items(conn, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """point every youtube row's meta.href at its channel, on that video.
    the app saves plain /player/youtube and older web saves had no video, so
    this goes by what the server knows, not what the client sent. parent_id
    gets the channel too, the app opens the channel off it. rows of other
    types are left alone."""
    yt = [it for it in items if isinstance(it, dict) and it.get("item_type") == "youtube" and it.get("item_id")]
    if not yt:
        return items
    known = channel_ids(conn, [it["item_id"] for it in yt])
    for it in yt:
        meta = it.get("meta") if isinstance(it.get("meta"), dict) else {}
        vid = str(it["item_id"])
        channel = known.get(vid) or meta.get("parent_id") or _channel_in(meta.get("href"))
        href = video_href(vid, channel)
        if not href:
            continue
        it["meta"] = {**meta, "href": href, "parent_id": channel}
    return items


def _channel_in(href: Any) -> Optional[str]:
    """the channel a saved /player/youtube/<channel> link names"""
    if not isinstance(href, str) or not href.startswith("/player/youtube/"):
        return None
    rest = href[len("/player/youtube/"):].split("?", 1)[0].split("#", 1)[0].strip("/")
    return unquote(rest) or None


def _dated(conn, ledger: Dict[str, Dict[str, Any]], ids: List[str]) -> Dict[str, Optional[str]]:
    """youtube id -> its upload day: the file's own date first, then the cache's"""
    out = {vid: _day((ledger.get(vid) or {}).get("published_at")) for vid in ids}
    missing = [vid for vid, day in out.items() if day is None]
    for start in range(0, len(missing), 500):
        chunk = missing[start:start + 500]
        for r in conn.execute(
                "SELECT youtube_id, published_at FROM youtube_video_dates WHERE youtube_id IN (%s)"
                % ",".join("?" for _ in chunk), chunk):
            out[r[0]] = _day(r[1])
    return out


def up_next(conn, video_id: str, watched: Iterable[str], *, limit: int = 20) -> Dict[str, Any]:
    """what plays after a youtube video, the way the next episode follows one.

    only its own channel, only what's on disk (an embed can't play on in the
    player), never one this profile finished. catch-up order: the uploads
    newer than this one, oldest first, then the older ones, newest first. so
    an old video leads to the one after it, and the newest leads back to the
    newest you haven't seen."""
    vid = str(video_id or "")
    cap = max(1, min(50, int(limit or 20)))
    ledger = downloaded_ids(conn)
    channel_id = (ledger.get(vid) or {}).get("channel_id") or channel_ids(conn, [vid]).get(vid)
    if not vid or not channel_id:
        return {"reason": "none", "items": []}
    seen = {str(w) for w in watched}
    mine = [v for v, e in ledger.items() if e.get("channel_id") == channel_id]
    days = _dated(conn, ledger, [vid, *mine])
    # same-day uploads need some order both ways round: the id breaks the tie
    here = (days.get(vid) or "", vid)
    newer = sorted((v for v in mine if (days.get(v) or "", v) > here), key=lambda v: (days.get(v) or "", v))
    older = sorted((v for v in mine if (days.get(v) or "", v) < here), key=lambda v: (days.get(v) or "", v),
                   reverse=True)
    picks = [v for v in [*newer, *older] if v != vid and v not in seen][:cap]
    if not picks:
        return {"reason": "none", "items": []}
    meta = _meta(conn).get(channel_id) or {}
    title = meta.get("title") or followed_title(conn, channel_id) or ""
    lengths = {r[0]: parse_duration(r[1]) for r in conn.execute(
        "SELECT youtube_id, duration FROM youtube_channel_videos WHERE youtube_id IN (%s)"
        % ",".join("?" for _ in picks), picks)}
    items = [{
        "item_type": "youtube",
        "item_id": v,
        "title": ledger[v].get("title") or "",
        "subtitle": title,
        "artwork": thumbnail(v, ledger[v].get("poster_url")),
        "duration_s": float(lengths.get(v) or 0),
        "parent_id": channel_id,
        "parent_title": title,
        "published_at": days.get(v),
    } for v in picks]
    return {"reason": "next_video", "label": title, "items": items}


def followed_title(conn, channel_id: str) -> Optional[str]:
    """a channel's name off any profile's follow, for one with no cached meta"""
    row = conn.execute(
        "SELECT title FROM video_watchlist WHERE kind = 'channel' AND source = 'youtube' "
        "AND source_id = ? AND title IS NOT NULL LIMIT 1", (channel_id,)).fetchone()
    return row[0] if row else None
