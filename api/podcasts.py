"""Podcasts API Blueprint — exposes endpoints for podcast discovery, RSS feed ingestion,
and background episode downloads.

Endpoints:
  - GET  /api/podcasts/search: Search podcasts by query string via iTunes Search API.
  - GET  /api/podcasts/featured: Return curated/trending podcasts across genres (cached).
  - GET  /api/podcasts/show: Fetch full RSS feed and episodes for a show.
  - POST /api/podcasts/download: Queue an episode download in the background.
  - GET  /api/podcasts/downloads: Retrieve status of all active and completed downloads.
  - GET  /api/podcasts/audio-proxy: Stream audio with range-request forwarding for CORS fallback.

Self-contained and purely additive. Does not modify any existing tables or routes.
"""

from __future__ import annotations

from core.connect.device_access import device_playback

import hashlib
import html
import os
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from typing import Any, Dict, List, Optional
import xml.etree.ElementTree as ET
from urllib.parse import urljoin

from core.podcast_ingest_guard import (
    MAX_OPML_BYTES,
    MAX_REDIRECTS,
    check_url,
    has_fetchable_scheme,
    parse_xml_safely,
)

import requests
from flask import Blueprint, Response, jsonify, request

from core.podcast_client import (
    PodcastEpisode,
    PodcastShow,
    get_podcast_client,
)
from core.podcast_download_client import PodcastDownloadClient
from core.runtime_state import download_batches, download_tasks, tasks_lock
from utils.logging_config import get_logger
from core.permissions import requires
from core.profile_context import admin_only, is_admin_request

logger = get_logger("podcasts.api")

# ---------------------------------------------------------------------------
# Download Manager State
# ---------------------------------------------------------------------------

_download_lock = threading.Lock()
_downloads: Dict[str, Dict[str, Any]] = {}
_download_client: Optional[PodcastDownloadClient] = None

# how many episodes download at once. every queued episode used to get its
# own thread the moment it was queued; the batch's max_concurrent was a
# number nobody read, and one scan across a few shows with a backlog opened
# every download at the same time. the rest now wait in line as "queued".
DEFAULT_MAX_CONCURRENT_DOWNLOADS = 3
_download_slots: Optional[threading.BoundedSemaphore] = None
_download_slots_size = 0
_download_slots_lock = threading.Lock()


def _max_concurrent_downloads() -> int:
    try:
        from core.settings import config_manager
        value = int(config_manager.get("podcasts.max_concurrent_downloads",
                                       DEFAULT_MAX_CONCURRENT_DOWNLOADS) or 0)
    except Exception:
        value = DEFAULT_MAX_CONCURRENT_DOWNLOADS
    return max(1, min(10, value))


def _download_slot_semaphore() -> threading.BoundedSemaphore:
    """the shared limiter, rebuilt if the setting changed since it was made."""
    global _download_slots, _download_slots_size
    size = _max_concurrent_downloads()
    with _download_slots_lock:
        if _download_slots is None or _download_slots_size != size:
            _download_slots = threading.BoundedSemaphore(size)
            _download_slots_size = size
        return _download_slots

# Cache for featured, search results, and parsed show feeds
_featured_cache: Dict[str, Dict[str, Any]] = {}
_show_cache: Dict[str, Dict[str, Any]] = {}
_CACHE_TTL = 3600.0  # 1 hour in seconds
_SHOW_CACHE_TTL = 900.0  # 15 minutes in seconds


def _db():
    try:
        from database.music_database import get_database
        return get_database()
    except Exception:
        return None


def _get_download_client() -> PodcastDownloadClient:
    global _download_client
    if _download_client is None:
        _download_client = PodcastDownloadClient()
    return _download_client


def _make_download_id(enclosure_url: str, guid: str = "") -> str:
    seed = (guid or enclosure_url or str(time.time())).encode("utf-8")
    return hashlib.sha256(seed).hexdigest()[:16]


_podcast_track_counter = 0
_podcast_track_counter_lock = threading.Lock()


def _next_podcast_track_index() -> int:
    global _podcast_track_counter
    with _podcast_track_counter_lock:
        _podcast_track_counter += 1
        return _podcast_track_counter


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------

def episode_to_dict(ep: PodcastEpisode) -> Dict[str, Any]:
    return {
        "guid": ep.guid,
        "title": ep.title,
        "enclosure_url": ep.enclosure_url,
        "enclosure_type": ep.enclosure_type,
        "enclosure_length": ep.enclosure_length,
        "pub_date": ep.pub_date.isoformat() if ep.pub_date else None,
        "duration_seconds": ep.duration_seconds,
        "description": ep.description,
        "show_notes": ep.show_notes,
        "season": ep.season,
        "episode_number": ep.episode_number,
        "episode_type": ep.episode_type,
        "artwork_url": ep.artwork_url,
        "chapter_url": ep.chapter_url,
        "transcript_url": ep.transcript_url,
        "show_title": getattr(ep, "show_title", None),
        "author": getattr(ep, "author", None),
    }


def show_to_dict(show: PodcastShow, include_episodes: bool = True) -> Dict[str, Any]:
    d = {
        "title": show.title,
        "author": show.author,
        "description": show.description,
        "artwork_url": show.artwork_url,
        "feed_url": show.feed_url,
        "itunes_id": show.itunes_id,
        "website": show.website,
        "language": show.language,
        "explicit": show.explicit,
        "categories": show.categories,
        "episode_count": show.episode_count,
    }
    if include_episodes:
        d["episodes"] = [episode_to_dict(ep) for ep in show.episodes]
    else:
        d["episodes"] = []
    return d


def _request_episode(data: Dict[str, Any]):
    """file an Ask first profile's episode as a request for an admin (#2188)."""
    from core.profile_context import get_current_profile_id
    from core.requests.media import PODCAST, episode_key, episode_on_disk, episode_payload

    db = _db()
    if db is None:
        return jsonify({"success": False, "error": "database unavailable"}), 500
    payload = episode_payload(data)
    key = episode_key(payload)
    if episode_on_disk(db, payload):
        return jsonify({"success": False, "in_library": True,
                        "error": "That episode is already downloaded."}), 409
    pid = get_current_profile_id()
    me = db.get_profile(pid) or {}
    rid = db.add_media_request(
        profile_id=pid, requester_name=me.get("name") or "", kind=PODCAST, item_key=key,
        title=payload.get("title") or "Episode", subtitle=payload.get("show_title") or None,
        image_url=payload.get("artwork_url") or None, payload=payload)
    if not rid:
        waiting = db.list_media_requests(profile_id=pid, status="pending", kind=PODCAST)
        if any(r.get("item_key") == key for r in waiting):
            return jsonify({"success": True, "requested": True, "already": True}), 200
        return jsonify({"success": False, "error": "Couldn't save the request"}), 500
    logger.info("podcast episode request %s filed by profile %s: %s", rid, pid, payload.get("title"))
    return jsonify({"success": True, "requested": True, "id": rid}), 200


def _with_downloaded_flags(show_data: Dict[str, Any], feed_url: str) -> Dict[str, Any]:
    """the show with each episode saying whether it is on disk.

    the page used to learn "downloaded" only from the in-memory download
    list, which a restart empties: every episode looked downloadable again
    and a click fetched it a second time. the database remembers; this is
    read per request, after the feed cache, so it is never stale. a pruned
    episode (retention took the file) is not on disk and reads as not
    downloaded, which is what a manual click should see."""
    db = _db()
    if not db or not feed_url:
        return show_data
    try:
        rows = db.get_downloaded_podcast_episodes(feed_url=feed_url, unpruned_only=True)
    except Exception as exc:
        logger.debug("Could not read downloaded episodes for %s: %s", feed_url[:80], exc)
        return show_data
    on_disk = {}
    for row in rows:
        if not row.get("file_path"):
            continue
        for key in (row.get("enclosure_url"), row.get("guid")):
            if key:
                on_disk[str(key)] = row["file_path"]
    if not on_disk:
        return show_data
    episodes = []
    for ep in show_data.get("episodes") or []:
        path = on_disk.get(str(ep.get("enclosure_url") or "")) or on_disk.get(str(ep.get("guid") or ""))
        # where it sits on disk is the admin's (#2201): a member's page only
        # needs to know it's there
        if path and not is_admin_request():
            episodes.append({**ep, "downloaded": True})
        else:
            episodes.append({**ep, "downloaded": True, "file_path": path} if path else ep)
    return {**show_data, "episodes": episodes}


_CARD_WORDS = 300


def _card_words(text: str) -> str:
    """a description as plain words, as many as fit beside a picture."""
    plain = html.unescape(re.sub(r"<[^>]*>", " ", text[:_CARD_WORDS * 8]))
    return " ".join(plain.split())[:_CARD_WORDS]


def _places_in_episodes() -> set:
    """the episodes this profile is part way through, by the players' key."""
    try:
        from core.player import progress
        from core.profile_context import get_current_profile_id
        from database.player_database import get_player_database
        pid = get_current_profile_id()
        if pid is None:
            return set()
        rows = progress.continue_list(get_player_database(), int(pid), ["podcast_episode"], 50)
        return {str(row.get("item_id") or "") for row in rows}
    except Exception as exc:  # noqa: BLE001 - the newest episodes stand without them
        logger.debug("Could not read places in podcast episodes: %s", exc)
        return set()


def _short_show(show_data: Dict[str, Any], limit: Optional[int], brief: bool) -> Dict[str, Any]:
    """the show as a list of shows needs it.

    a feed carries every episode with its whole notes, 6 MB for some. the
    players' podcast page reads up to 24 of them: 56 MB in one go, which closed
    the roku app for want of memory. limit keeps the newest episodes and the
    ones you're in the middle of, brief leaves out what a card doesn't show.
    the cached show is never touched."""
    episodes = show_data.get("episodes") or []
    if limit is not None and len(episodes) > limit:
        places = _places_in_episodes()
        # the key the players save a place under (PodcastShelf.episodeKey)
        def key(ep):
            for name in ("guid", "enclosure_url", "title"):
                if ep.get(name) is not None:
                    return str(ep[name])[:200]
            return ""
        episodes = episodes[:limit] + [ep for ep in episodes[limit:] if places and key(ep) in places]
    if brief:
        art = show_data.get("artwork_url")
        short = []
        for ep in episodes:
            small = {k: v for k, v in ep.items()
                     if v is not None and k not in ("show_notes", "show_title", "author")}
            if small.get("artwork_url") == art:
                small.pop("artwork_url", None)      # the show's own: said once
            if small.get("description"):
                small["description"] = _card_words(str(small["description"]))
            short.append(small)
        episodes = short
    return {**show_data, "episodes": episodes}


# ---------------------------------------------------------------------------
# Proxy helper
# ---------------------------------------------------------------------------

def _proxy_get_following_checked_redirects(url: str, headers: dict):
    """GET a checked url for streaming, re-checking every redirect hop.

    fetch_guarded in the ingest guard buffers its body, which is right for a
    feed and wrong here: this proxy forwards Range requests so seeking inside
    an episode works, and that means handing back the live response. Same rule
    though - requests would follow a 302 to anywhere, so the hops are walked by
    hand and each one goes back through check_url.

    Returns the response, or None when a hop is refused or the chain is too long.
    """
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        ok, reason = check_url(current)
        if not ok:
            logger.warning("audio-proxy refused a redirect hop: %s (%s)", current[:120], reason)
            return None
        resp = requests.get(current, headers=headers, stream=True,
                            timeout=15, allow_redirects=False)
        if resp.status_code not in (301, 302, 303, 307, 308):
            return resp
        location = resp.headers.get("Location") or ""
        resp.close()
        if not location:
            return None
        current = urljoin(current, location)
    return None


# ---------------------------------------------------------------------------
# OPML Helpers
# ---------------------------------------------------------------------------

def parse_opml_content(content: str | bytes) -> List[Dict[str, str]]:
    """Parse an OPML XML string or bytes and extract podcast RSS feeds.

    Handles outline hierarchies (nested categories/folders as exported by
    Pocket Casts, Overcast, Apple Podcasts, AntennaPod).
    """
    if not content:
        return []

    try:
        if isinstance(content, str):
            content_bytes = content.strip().encode("utf-8")
        else:
            content_bytes = content

        # an opml file is uploaded, so it is untrusted the same way a feed is.
        # parse_xml_safely refuses a DOCTYPE, which is the whole billion-laughs
        # family - stdlib ElementTree will not fetch an external entity but it
        # expands internal ones happily.
        root = parse_xml_safely(content_bytes)
    except Exception as exc:
        logger.warning("Failed to parse OPML XML: %s", exc)
        return []

    feeds: List[Dict[str, str]] = []
    seen_urls = set()

    for outline in root.iter("outline"):
        xml_url = (
            outline.get("xmlUrl")
            or outline.get("xmlurl")
            or outline.get("url")
            or ""
        ).strip()
        if not xml_url:
            continue

        # Normalize pseudo-schemes common in Apple Podcasts & Overcast exports
        if xml_url.startswith("feed://https://"):
            xml_url = xml_url[7:]
        elif xml_url.startswith("feed://http://"):
            xml_url = xml_url[7:]
        elif xml_url.startswith("feed://"):
            xml_url = "http://" + xml_url[7:]
        elif xml_url.startswith("itpc://"):
            xml_url = "https://" + xml_url[7:]
        elif xml_url.startswith("pcast://"):
            xml_url = "https://" + xml_url[8:]

        normalized = xml_url.lower()
        if normalized in seen_urls:
            continue
        seen_urls.add(normalized)

        title = (
            outline.get("text")
            or outline.get("title")
            or outline.get("description")
            or ""
        ).strip()
        description = (outline.get("description") or "").strip()
        html_url = (outline.get("htmlUrl") or outline.get("htmlurl") or "").strip()

        # an opml file is a list of urls somebody else wrote, so a scheme we do
        # not fetch is dropped here rather than stored and retried on a timer
        # forever. only the scheme: whether a HOST is private is a dns question,
        # and check_url asks it at fetch time, where the answer is still true.
        if not has_fetchable_scheme(xml_url):
            logger.warning("OPML import skipped a feed URL we cannot fetch: %s", xml_url[:120])
            continue

        feeds.append({
            "title": title or xml_url,
            "feed_url": xml_url,
            "description": description,
            "html_url": html_url,
        })

    return feeds


def generate_opml_content(shows: List[Dict[str, Any]]) -> str:
    """Generate OPML 2.0 XML from a list of podcast shows."""
    now_str = format_datetime(datetime.now(timezone.utc))
    outlines: List[str] = []

    for s in shows:
        title = str(s.get("title") or s.get("name") or "").strip()
        feed_url = str(s.get("feed_url") or "").strip()
        html_url = str(s.get("website") or "").strip()
        desc = str(s.get("description") or "").strip()

        if not feed_url:
            continue

        clean_title = " ".join(title.split()) if title else feed_url
        clean_desc = " ".join(desc.split())[:300] if desc else ""

        attr_parts = [
            f'text="{html.escape(clean_title, quote=True)}"',
            f'title="{html.escape(clean_title, quote=True)}"',
            'type="rss"',
            f'xmlUrl="{html.escape(feed_url, quote=True)}"',
        ]
        if html_url:
            attr_parts.append(f'htmlUrl="{html.escape(html_url, quote=True)}"')
        if clean_desc:
            attr_parts.append(f'description="{html.escape(clean_desc, quote=True)}"')

        outlines.append(f'    <outline {" ".join(attr_parts)} />')

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<opml version="2.0">',
        '  <head>',
        '    <title>SoulSync Podcast Subscriptions</title>',
        f'    <dateCreated>{now_str}</dateCreated>',
        '  </head>',
        '  <body>',
        *outlines,
        '  </body>',
        '</opml>',
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Background Download Queuing
# ---------------------------------------------------------------------------

def _finish_without_download(download_id: str, task_id: str, status: str, error: str,
                             feed_url: str, enclosure_url: str) -> None:
    """a download that did not land: the placeholder row that was written at
    queue time goes, so the next scan tries again instead of treating the
    episode as downloaded forever, and then the card says so. the record
    first, the card second: anything that reacts to the card's state finds
    the truth already written."""
    db = _db()
    if db and feed_url and enclosure_url:
        try:
            db.forget_podcast_episode_attempt(feed_url=feed_url, enclosure_url=enclosure_url)
        except Exception as exc:
            logger.debug("Could not drop the podcast download placeholder: %s", exc)
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task:
            task["status"] = status
            task["error_message"] = error
            task["status_change_time"] = time.time()
    with _download_lock:
        rec = _downloads.get(download_id)
        if rec:
            rec["status"] = "cancelled" if status == "cancelled" else "error"
            rec["error"] = error


def queue_podcast_download(data: Dict[str, Any]) -> Dict[str, Any]:
    """Queue background download of a podcast episode and register it in download_tasks."""
    enclosure_url = (data.get("enclosure_url") or "").strip()
    title = (data.get("title") or "Episode").strip()
    guid = (data.get("guid") or enclosure_url).strip()
    show_title = (data.get("show_title") or "Podcasts").strip()
    author = (data.get("author") or "").strip()
    pub_date_raw = data.get("pub_date")
    pub_date = None
    if pub_date_raw:
        try:
            pub_date = datetime.fromisoformat(str(pub_date_raw).replace("Z", "+00:00"))
        except Exception:
            pub_date = None
    artwork_url = (data.get("artwork_url") or "").strip()
    duration_seconds = data.get("duration_seconds")
    feed_url = (data.get("feed_url") or "").strip()

    if not enclosure_url:
        return {"success": False, "error": "enclosure_url is required"}

    download_id = _make_download_id(enclosure_url, guid)
    task_id = f"podcast_{download_id}"
    track_index = _next_podcast_track_index()

    with _download_lock:
        existing = _downloads.get(download_id)
        if existing and existing.get("status") in ("downloading", "queued"):
            return {
                "success": True,
                "download_id": download_id,
                "task_id": existing.get("task_id", task_id),
                "track_index": existing.get("track_index", track_index),
                "status": existing["status"],
            }

        record = {
            "download_id": download_id,
            "task_id": task_id,
            "track_index": track_index,
            "title": title,
            "show_title": show_title,
            "author": author,
            "artwork_url": artwork_url,
            "enclosure_url": enclosure_url,
            "duration_seconds": duration_seconds,
            "status": "queued",
            "progress_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "file_path": None,
            "error": None,
            "started_at": time.time(),
            "completed_at": None,
        }
        _downloads[download_id] = record

    # Pre-emptively record into downloaded_podcast_episodes if feed_url is known
    db = _db()
    if db and feed_url:
        try:
            db.record_downloaded_podcast_episode(
                feed_url=feed_url,
                enclosure_url=enclosure_url,
                guid=guid,
                title=title,
                pub_date=pub_date,
            )
        except Exception as pre_err:
            logger.debug("Pre-recording downloaded podcast episode: %s", pre_err)

    with tasks_lock:
        if "podcasts" not in download_batches:
            download_batches["podcasts"] = {
                "queue": [],
                "active_count": 0,
                "max_concurrent": 3,
                "queue_index": 0,
                "playlist_id": "podcasts",
                "playlist_name": "Podcasts",
                "source_page": "Podcasts",
                "batch_type": "podcast",
                "is_music": False,
                "managed_externally": True,
                "phase": "downloading",
            }
        batch = download_batches["podcasts"]
        batch["is_music"] = False
        batch["managed_externally"] = True
        batch["batch_type"] = "podcast"
        batch["source_page"] = "Podcasts"
        if task_id not in batch["queue"]:
            batch["queue"].append(task_id)
        batch["phase"] = "downloading"

        download_tasks[task_id] = {
            "status": "queued",
            "track_info": {
                "title": title,
                "name": title,
                "track_name": title,
                "artist": author or show_title,
                "artist_name": author or show_title,
                "album": show_title,
                "album_name": show_title,
                "artwork_url": artwork_url,
            },
            "playlist_id": "podcasts",
            "batch_id": "podcasts",
            "track_index": track_index,
            "download_source": "Podcast",
            "quality": data.get("enclosure_type") or "audio/mpeg",
            "progress": 0.0,
            "speed": 0.0,
            "bytes_transferred": 0,
            "size": data.get("enclosure_length") or 0,
            "status_change_time": time.time(),
            "cancel_requested": False,
            "error_message": None,
        }

    # Run background worker thread
    def _worker():
        slots = _download_slot_semaphore()
        # wait for a slot as "queued". a cancel while waiting is honoured
        # before any byte moves.
        while not slots.acquire(timeout=1.0):
            with tasks_lock:
                t = download_tasks.get(task_id)
                waiting_cancelled = bool(t and (t.get("cancel_requested") or t.get("status") == "cancelled"))
            with _download_lock:
                rec = _downloads.get(download_id)
                waiting_cancelled = waiting_cancelled or bool(rec and rec.get("status") == "cancelled")
            if waiting_cancelled:
                _finish_without_download(download_id, task_id, "cancelled", "Download cancelled", feed_url, enclosure_url)
                return
        try:
            _run_download()
        finally:
            slots.release()

    def _run_download():
        with tasks_lock:
            if "podcasts" in download_batches:
                download_batches["podcasts"]["active_count"] = (
                    download_batches["podcasts"].get("active_count", 0) + 1
                )
            if task_id in download_tasks:
                download_tasks[task_id]["status"] = "downloading"
                download_tasks[task_id]["status_change_time"] = time.time()

        with _download_lock:
            if download_id in _downloads:
                _downloads[download_id]["status"] = "downloading"

        _last_bytes = 0
        _last_time = time.time()

        def _progress(downloaded: int, total: int):
            nonlocal _last_bytes, _last_time
            now = time.time()
            elapsed = max(0.001, now - _last_time)
            speed = max(0.0, (downloaded - _last_bytes) / elapsed) if downloaded > _last_bytes else 0.0
            _last_bytes = downloaded
            _last_time = now

            pct = (downloaded / total * 100.0) if total else 0.0
            with _download_lock:
                rec = _downloads.get(download_id)
                if rec:
                    rec["progress_bytes"] = downloaded
                    rec["total_bytes"] = total
                    rec["percent"] = round(pct, 1)

            with tasks_lock:
                task = download_tasks.get(task_id)
                if task:
                    task["progress"] = pct
                    task["bytes_transferred"] = downloaded
                    task["speed"] = speed
                    if total and not task.get("size"):
                        task["size"] = total

        def _is_cancelled() -> bool:
            with tasks_lock:
                t = download_tasks.get(task_id)
                if t and (t.get("cancel_requested") or t.get("status") == "cancelled"):
                    return True
            with _download_lock:
                rec = _downloads.get(download_id)
                if rec and rec.get("status") == "cancelled":
                    return True
            return False

        try:
            dl_client = _get_download_client()
            show_metadata = {
                "title": show_title,
                "author": author,
                "description": data.get("show_description") or "",
                "artwork_url": data.get("show_artwork_url") or artwork_url,
                "feed_url": feed_url,
                "itunes_id": data.get("itunes_id"),
                "website": data.get("website") or "",
                "categories": data.get("categories") or [],
            }

            ep = PodcastEpisode(
                guid=guid,
                title=title,
                enclosure_url=enclosure_url,
                enclosure_type=data.get("enclosure_type", "audio/mpeg"),
                enclosure_length=data.get("enclosure_length"),
                pub_date=pub_date,
                duration_seconds=duration_seconds,
                description=data.get("description") or "",
                show_notes=data.get("show_notes") or data.get("description") or "",
                season=data.get("season"),
                episode_number=data.get("episode_number"),
                episode_type=data.get("episode_type", "full"),
                artwork_url=artwork_url,
                chapter_url=data.get("chapter_url"),
                transcript_url=data.get("transcript_url"),
                show_title=show_title,
                author=author,
            )
            try:
                file_path = dl_client.download_episode(
                    ep,
                    progress_callback=_progress,
                    show_title=show_title,
                    author=author,
                    is_cancelled=_is_cancelled,
                    show_metadata=show_metadata,
                )
            except TypeError as te:
                if "show_metadata" in str(te):
                    file_path = dl_client.download_episode(
                        ep,
                        progress_callback=_progress,
                        show_title=show_title,
                        author=author,
                        is_cancelled=_is_cancelled,
                    )
                else:
                    raise

            if _is_cancelled():
                raise InterruptedError("Podcast download cancelled by user")

            if not file_path:
                raise RuntimeError("Download failed or file was invalid")

            # Record in library history
            db_conn = _db()
            history_id = None
            if db_conn:
                try:
                    fn = os.path.basename(file_path) if file_path else ""
                    history_id = db_conn.add_library_history_entry(
                        event_type="podcast",
                        title=title,
                        artist_name=author or show_title,
                        album_name=show_title,
                        quality=data.get("enclosure_type") or "audio/mpeg",
                        file_path=file_path,
                        thumb_url=artwork_url,
                        download_source="Podcast",
                        source_filename=fn,
                        source_track_id=guid or enclosure_url,
                        origin="podcast",
                        origin_context=show_title,
                        verification_status="verified",
                    )
                except Exception as db_err:
                    logger.error("Failed to record library history for podcast download: %s", db_err)

                try:
                    db_conn.record_downloaded_podcast_episode(
                        feed_url=feed_url,
                        enclosure_url=enclosure_url,
                        guid=guid,
                        title=title,
                        pub_date=pub_date,
                        file_path=file_path,
                    )
                except Exception as rec_err:
                    logger.error("Failed to record downloaded podcast episode: %s", rec_err)

            with tasks_lock:
                task = download_tasks.get(task_id)
                if task:
                    task["status"] = "completed"
                    task["progress"] = 100.0
                    task["final_file_path"] = file_path
                    task["history_id"] = history_id
                    task["status_change_time"] = time.time()

            with _download_lock:
                rec = _downloads.get(download_id)
                if rec:
                    rec["status"] = "completed"
                    rec["file_path"] = file_path
                    rec["percent"] = 100.0
                    rec["completed_at"] = time.time()

        except (InterruptedError, KeyboardInterrupt):
            logger.info("Podcast download cancelled: %s", title)
            _finish_without_download(download_id, task_id, "cancelled", "Download cancelled", feed_url, enclosure_url)
        except Exception as exc:
            logger.error("Podcast download failed for %s: %s", title, exc)
            _finish_without_download(download_id, task_id, "failed", str(exc), feed_url, enclosure_url)
        finally:
            with tasks_lock:
                if "podcasts" in download_batches:
                    b = download_batches["podcasts"]
                    b["active_count"] = max(0, b.get("active_count", 1) - 1)
                    queue = b.get("queue", [])
                    all_done = all(
                        download_tasks.get(tid, {}).get("status") in ("completed", "failed", "cancelled")
                        for tid in queue if tid in download_tasks
                    )
                    if all_done:
                        b["phase"] = "complete"

    thread = threading.Thread(target=_worker, daemon=True, name=f"podcast-dl-{download_id}")
    thread.start()

    return {
        "success": True,
        "download_id": download_id,
        "task_id": task_id,
        "track_index": track_index,
        "status": "queued",
    }


# ---------------------------------------------------------------------------
# Blueprint Factory
# ---------------------------------------------------------------------------

def _profile() -> int:
    """Whose podcasts these are.

    Falls back to the X-Profile-Id header every other profile-aware endpoint
    already accepts, rather than to a literal 1 — a caller that forgets the
    query parameter used to silently read and write profile 1's watchlist.
    An explicit parameter still wins, so nothing that already passes one
    changes behaviour.
    """
    from .helpers import acting_profile_id

    return acting_profile_id(request)


def create_podcasts_blueprint() -> Blueprint:
    bp = Blueprint("podcasts_api", __name__, url_prefix="/api/podcasts")

    @bp.route("/search", methods=["GET"])
    @requires("podcasts.access")
    def search():
        """Search podcasts via iTunes Search API."""
        query = request.args.get("q", "").strip()
        if not query:
            return jsonify({"success": True, "results": []})

        try:
            limit = min(50, max(1, int(request.args.get("limit", 20))))
        except (ValueError, TypeError):
            limit = 20

        client = get_podcast_client()
        shows = client.search_podcasts(query, limit=limit)
        results = [show_to_dict(s, include_episodes=False) for s in shows]
        return jsonify({"success": True, "query": query, "results": results})

    @bp.route("/featured", methods=["GET"])
    @requires("podcasts.access")
    def featured():
        """Return curated top podcasts across genres with in-memory caching."""
        category = request.args.get("category", "Trending").strip()
        cache_key = category.lower()

        now = time.time()
        cached = _featured_cache.get(cache_key)
        if cached and (now - cached["timestamp"]) < _CACHE_TTL:
            return jsonify({"success": True, "category": category, "results": cached["results"]})

        # Map display category to search term
        term_map = {
            "trending": "top podcast",
            "technology": "technology",
            "news": "news politics",
            "true crime": "true crime",
            "comedy": "comedy",
            "science": "science",
            "business": "business finance",
            "culture": "culture history",
            "music": "music",
            "health": "health fitness",
            "mental health": "mental health psychology",
            "sports": "sports",
            "film": "film movies",
            "gaming": "video games gaming",
            "education": "education learning",
            "fiction": "audio drama fiction",
            "kids": "kids family",
            "philosophy": "philosophy wisdom",
            "arts": "arts design",
            "society": "society documentary",
            "automotive": "cars automotive",
        }
        term = term_map.get(cache_key, category)

        try:
            limit = min(50, max(1, int(request.args.get("limit", 40))))
        except (ValueError, TypeError):
            limit = 40

        client = get_podcast_client()
        shows = client.search_podcasts(term, limit=limit)
        results = [show_to_dict(s, include_episodes=False) for s in shows]

        # a topic is never really empty: nothing means the search failed, and
        # keeping that showed an empty topic for the next hour. what it had
        # before is better than nothing, and the next visit asks again
        if results:
            _featured_cache[cache_key] = {"timestamp": now, "results": results}
        elif cached:
            results = cached["results"]
        return jsonify({"success": True, "category": category, "results": results})

    @bp.route("/show", methods=["GET"])
    @device_playback
    @requires("podcasts.access")
    def show_detail():
        """Fetch full show metadata and episode list from RSS feed URL.

        limit=N keeps the newest N episodes (and any you're part way through),
        brief=1 leaves out the notes and cuts the descriptions: for a page that
        lists shows."""
        limit_raw = request.args.get("limit", "").strip()
        limit = max(1, int(limit_raw)) if limit_raw.isdigit() else None
        brief = request.args.get("brief") == "1"

        def answer(show):
            show = _with_downloaded_flags(show, feed_url)
            if limit is not None or brief:
                show = _short_show(show, limit, brief)
            return jsonify({"success": True, "show": show})

        feed_url = request.args.get("url", "").strip()
        itunes_id_raw = request.args.get("itunes_id", "").strip()
        itunes_id: Optional[int] = None
        if itunes_id_raw.isdigit():
            itunes_id = int(itunes_id_raw)

        client = get_podcast_client()
        show_hint = None

        if itunes_id is not None:
            show_hint = client.lookup_by_itunes_id(itunes_id)
            if not feed_url and show_hint and show_hint.feed_url:
                feed_url = show_hint.feed_url

        if not feed_url:
            if show_hint:
                return jsonify({"success": True, "show": show_to_dict(show_hint, include_episodes=False)})
            return jsonify({"success": False, "error": "Feed URL or valid iTunes ID required"}), 400

        now = time.time()
        cached_show = _show_cache.get(feed_url)
        if cached_show and (now - cached_show["timestamp"]) < _SHOW_CACHE_TTL:
            return answer(cached_show["show"])

        show = client.fetch_feed(feed_url, show_hint=show_hint)
        if show is None:
            return jsonify({"success": False, "error": f"Failed to fetch or parse feed at {feed_url}"}), 502

        show_data = show_to_dict(show, include_episodes=True)
        _show_cache[feed_url] = {"timestamp": now, "show": show_data}

        return answer(show_data)

    @bp.route("/download", methods=["POST"])
    @requires("podcasts.access")
    def download_episode():
        """Trigger background download of a podcast episode."""
        # Same switch music and video answer to. Nothing here had ever asked,
        # so a profile with downloads off could still fill the podcast folder.
        from .helpers import media_asks_first, media_download_error

        # a profile that asks first asks for the episode instead (#2188)
        asks = media_asks_first("podcasts.get")
        denied = None if asks else media_download_error("podcasts.get")
        if denied is not None:
            return denied

        data = request.get_json(silent=True) or {}
        if not (data.get("enclosure_url") or "").strip():
            return jsonify({"success": False, "error": "enclosure_url is required"}), 400
        if asks:
            return _request_episode(data)
        res = queue_podcast_download(data)
        return jsonify(res), 200

    @bp.route("/downloads", methods=["GET"])
    @requires("podcasts.access")
    def get_downloads():
        """Return status of all tracked podcast downloads."""
        with _download_lock:
            # Sort newest started first
            items = sorted(_downloads.values(), key=lambda x: x.get("started_at", 0), reverse=True)
            # the file's path is the admin's (#2201)
            if not is_admin_request():
                items = [{k: v for k, v in rec.items() if k != "file_path"} for rec in items]
            return jsonify({"success": True, "downloads": items})

    @bp.route("/audio-proxy", methods=["GET"])
    # the apps play episodes through here: their connection trusts only this
    # server, so a podcast's own host was refused and nothing played
    @device_playback
    @requires("podcasts.access")
    def audio_proxy():
        """Streaming proxy with range-request forwarding for enclosures."""
        target_url = request.args.get("url", "").strip()
        if not target_url:
            return jsonify({"error": "Missing url parameter"}), 400

        # this endpoint takes a url from the query string and fetches it from
        # the server, which is an open relay into whatever network soulsync is
        # running on unless it is checked. the audiobook sample proxy says the
        # same thing about itself and solves it with an allowlist; podcast audio
        # comes from thousands of cdns so there is no list, and the check is on
        # the address instead. login is off by default, so anyone who can reach
        # the web ui could otherwise read internal http services through this.
        ok, reason = check_url(target_url)
        if not ok:
            logger.warning("audio-proxy refused a URL: %s (%s)", target_url[:120], reason)
            return jsonify({"error": reason}), 400

        headers = {}
        if "Range" in request.headers:
            headers["Range"] = request.headers["Range"]

        headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )

        try:
            # redirects are NOT followed: the check above applies to the url we
            # were handed, and a 302 could point anywhere. real enclosure hosts
            # do redirect, so a hop is re-checked and followed by hand.
            req = _proxy_get_following_checked_redirects(target_url, headers)
            if req is None:
                return jsonify({"error": "That host redirected somewhere SoulSync will not fetch"}), 502
            forward_headers = {}
            for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                if h in req.headers:
                    forward_headers[h] = req.headers[h]

            def _generate():
                for chunk in req.iter_content(chunk_size=32 * 1024):
                    if chunk:
                        yield chunk

            return Response(_generate(), status=req.status_code, headers=forward_headers)
        except Exception as exc:
            logger.warning("Audio proxy error for %s: %s", target_url, exc)
            return jsonify({"error": f"Failed to stream audio: {exc}"}), 502

    # -----------------------------------------------------------------------
    # Watchlist endpoints (parity with artists and labels)
    # -----------------------------------------------------------------------

    @bp.route("/watchlist", methods=["GET"])
    @device_playback
    @requires("podcasts.access")
    def podcasts_watchlist_list():
        """List all watchlisted podcasts."""
        db = _db()
        if db is None:
            return jsonify({"success": True, "podcasts": []})
        from .helpers import acting_profile_id
        profile_id = acting_profile_id(request, request.args.get("profile_id"))
        try:
            items = db.get_watchlist_podcasts(profile_id=profile_id)
            return jsonify({"success": True, "podcasts": items})
        except Exception as exc:
            logger.exception("podcasts_watchlist_list failed: %s", exc)
            return jsonify({"success": True, "podcasts": []})

    @bp.route("/watchlist/check", methods=["POST"])
    @requires("podcasts.access")
    def podcasts_watchlist_check():
        """Check if a podcast is currently in the watchlist."""
        body = request.get_json(silent=True) or {}
        feed_url = str(body.get("feed_url") or "").strip()
        itunes_id = body.get("itunes_id")
        try:
            itunes_id = int(itunes_id) if itunes_id is not None else None
        except (ValueError, TypeError):
            itunes_id = None

        db = _db()
        if db is None or (not feed_url and itunes_id is None):
            return jsonify({"success": True, "is_watching": False, "podcast": None})

        try:
            pod = db.get_watchlist_podcast(feed_url=feed_url or None, itunes_id=itunes_id,
                                          profile_id=_profile())
            is_watching = pod is not None
            return jsonify({"success": True, "is_watching": is_watching, "podcast": pod})
        except Exception as exc:
            logger.exception("podcasts_watchlist_check failed: %s", exc)
            return jsonify({"success": False, "is_watching": False, "podcast": None})

    @bp.route("/watchlist/add", methods=["POST"])
    @requires("podcasts.access")
    def podcasts_watchlist_add():
        """Add or update a podcast in the watchlist."""
        body = request.get_json(silent=True) or {}
        feed_url = str(body.get("feed_url") or "").strip()
        title = str(body.get("title") or body.get("name") or "").strip()
        if not feed_url or not title:
            return jsonify({"success": False, "error": "feed_url and title are required"}), 400

        itunes_id = body.get("itunes_id")
        try:
            itunes_id = int(itunes_id) if itunes_id is not None else None
        except (ValueError, TypeError):
            itunes_id = None

        retention_days = body.get("retention_days", 14)
        try:
            retention_days = max(0, int(retention_days))
        except (ValueError, TypeError):
            retention_days = 14

        auto_download = bool(body.get("auto_download", True))
        author = str(body.get("author") or "").strip() or None
        description = str(body.get("description") or "").strip() or None
        artwork_url = str(body.get("artwork_url") or "").strip() or None
        website = str(body.get("website") or "").strip() or None

        episode_count = body.get("episode_count")
        try:
            episode_count = int(episode_count) if episode_count is not None else None
        except (ValueError, TypeError):
            episode_count = None

        from .helpers import acting_profile_id, media_download_error
        profile_id = acting_profile_id(request, body.get("profile_id"))

        # The direct /download endpoint asks this; the watchlist never did, so
        # a profile with downloads off could follow a show (auto_download
        # defaults on) and the automation would fetch episodes for it anyway.
        # Following is harmless — only the downloading is gated — so the
        # follow lands with auto-download forced off instead of 403ing.
        downloads_off = media_download_error("podcasts.get") is not None
        if downloads_off:
            auto_download = False

        db = _db()
        if db is None:
            return jsonify({"success": False, "error": "database unavailable"}), 500

        try:
            ok = db.add_watchlist_podcast(
                feed_url,
                title,
                itunes_id=itunes_id,
                author=author,
                description=description,
                artwork_url=artwork_url,
                website=website,
                auto_download=auto_download,
                retention_days=retention_days,
                episode_count=episode_count,
                profile_id=profile_id,
            )
            pod = db.get_watchlist_podcast(feed_url=feed_url, profile_id=profile_id)
            return jsonify({"success": bool(ok), "is_watching": True, "podcast": pod,
                            "downloads_disabled": downloads_off})
        except Exception as exc:
            logger.exception("podcasts_watchlist_add failed for %s: %s", title, exc)
            return jsonify({"success": False, "error": f"Failed to add to watchlist: {exc}"}), 500

    @bp.route("/watchlist/remove", methods=["POST"])
    @requires("podcasts.access")
    def podcasts_watchlist_remove():
        """Remove a podcast from the watchlist."""
        body = request.get_json(silent=True) or {}
        feed_url = str(body.get("feed_url") or "").strip()
        itunes_id = body.get("itunes_id")
        try:
            itunes_id = int(itunes_id) if itunes_id is not None else None
        except (ValueError, TypeError):
            itunes_id = None

        if not feed_url and itunes_id is None:
            return jsonify({"success": False, "error": "feed_url or itunes_id required"}), 400

        db = _db()
        if db is None:
            return jsonify({"success": False, "error": "database unavailable"}), 500

        try:
            ok = db.remove_watchlist_podcast(feed_url=feed_url or None, itunes_id=itunes_id,
                                            profile_id=_profile())
            return jsonify({"success": bool(ok), "is_watching": False})
        except Exception as exc:
            logger.exception("podcasts_watchlist_remove failed: %s", exc)
            return jsonify({"success": False, "error": f"Failed to remove: {exc}"}), 500

    @bp.route("/watchlist/settings", methods=["POST"])
    @requires("podcasts.access")
    def podcasts_watchlist_settings():
        """Update settings (auto_download, retention_days) for a watchlisted podcast."""
        body = request.get_json(silent=True) or {}
        feed_url = str(body.get("feed_url") or "").strip()
        if not feed_url:
            return jsonify({"success": False, "error": "feed_url is required"}), 400

        auto_download = body.get("auto_download")
        if auto_download is not None:
            auto_download = bool(auto_download)
            # same gate as /watchlist/add: a profile that may not download
            # can't arm auto-download here either (the automation re-checks,
            # but the flag should never be set in the first place)
            if auto_download:
                from .helpers import media_download_error
                denied = media_download_error("podcasts.get")
                if denied is not None:
                    return denied

        retention_days = body.get("retention_days")
        if retention_days is not None:
            try:
                retention_days = max(0, int(retention_days))
            except (ValueError, TypeError):
                retention_days = None

        db = _db()
        if db is None:
            return jsonify({"success": False, "error": "database unavailable"}), 500

        try:
            ok = db.update_watchlist_podcast_settings(
                feed_url,
                auto_download=auto_download,
                retention_days=retention_days,
                profile_id=_profile(),
            )
            pod = db.get_watchlist_podcast(feed_url=feed_url, profile_id=_profile())
            return jsonify({"success": bool(ok), "podcast": pod})
        except Exception as exc:
            logger.exception("podcasts_watchlist_settings failed for %s: %s", feed_url, exc)
            return jsonify({"success": False, "error": f"Failed to update settings: {exc}"}), 500

    @bp.route("/watchlist/scan-now", methods=["POST"])
    @requires("podcasts.access")
    def podcasts_watchlist_scan_now():
        """Trigger an immediate scan of all watchlisted podcast feeds."""
        try:
            from core.podcast_automation import scan_and_auto_download_podcasts
            # a person pressing Scan Now means their own shows, not profile 1's
            res = scan_and_auto_download_podcasts(profile_id=_profile())
            return jsonify(res), 200
        except Exception as exc:
            logger.exception("Failed to run podcast scan: %s", exc)
            return jsonify({"success": False, "error": str(exc)}), 500

    @bp.route("/watchlist/scan-status", methods=["GET"])
    @requires("podcasts.access")
    def podcasts_watchlist_scan_status():
        """Return status and metrics from the podcast automation scanner."""
        try:
            from core.podcast_automation import get_scan_status
            return jsonify({"success": True, "status": get_scan_status()}), 200
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 500

    @bp.route("/downloads/cancel-queued", methods=["POST"])
    @admin_only
    def cancel_queued_downloads():
        """Cancel all pending/queued podcast downloads in memory.

        everyone's queue, not the caller's, so it's the admin's (#2201)."""
        cancelled_count = 0
        with tasks_lock:
            batch = download_batches.get("podcasts", {})
            queue = batch.get("queue", [])
            for tid in list(queue):
                task = download_tasks.get(tid)
                if task and task.get("status") == "queued":
                    task["status"] = "cancelled"
                    task["error_message"] = "Cancelled by user"
                    task["status_change_time"] = time.time()
                    cancelled_count += 1

        with _download_lock:
            for rec in _downloads.values():
                if rec.get("status") == "queued":
                    rec["status"] = "cancelled"
                    rec["error"] = "Cancelled by user"

        return jsonify({"success": True, "cancelled_count": cancelled_count}), 200

    # -----------------------------------------------------------------------
    # OPML Import & Export
    # -----------------------------------------------------------------------

    @bp.route("/opml/import", methods=["POST"])
    @requires("podcasts.access")
    def opml_import():
        """Import podcast subscriptions from an OPML file or XML payload.

        Supports two workflows:
          - Preview (action="preview"): parses the OPML and returns discovered feeds.
          - Subscribe (action="subscribe"): adds provided or discovered feeds to the watchlist.
        """
        action = request.args.get("action", "").lower().strip()
        body_json = request.get_json(silent=True) or {}
        if not action and body_json.get("action"):
            action = str(body_json["action"]).lower().strip()

        explicit_shows = body_json.get("shows")
        feeds: List[Dict[str, str]] = []

        if explicit_shows and isinstance(explicit_shows, list):
            feeds = explicit_shows
            action = "subscribe"
        elif "file" in request.files:
            uploaded = request.files["file"]
            # read one byte past the cap so a file that is exactly at the limit
            # still imports and anything larger is refused rather than truncated
            raw_content = uploaded.read(MAX_OPML_BYTES + 1)
            if len(raw_content) > MAX_OPML_BYTES:
                return jsonify({
                    "success": False,
                    "error": f"That OPML file is larger than {MAX_OPML_BYTES // (1024 * 1024)}MB",
                }), 413
            feeds = parse_opml_content(raw_content)
        else:
            content = body_json.get("opml_text") or body_json.get("xml") or ""
            if len(content) > MAX_OPML_BYTES:
                return jsonify({
                    "success": False,
                    "error": f"That OPML document is larger than {MAX_OPML_BYTES // (1024 * 1024)}MB",
                }), 413
            if content:
                feeds = parse_opml_content(content)
            else:
                return jsonify({"success": False, "error": "No OPML file, XML text, or shows list provided"}), 400

        if not action or action == "preview":
            return jsonify({
                "success": True,
                "action": "preview",
                "count": len(feeds),
                "feeds": feeds,
            })

        db = _db()
        if db is None:
            return jsonify({"success": False, "error": "Database unavailable"}), 500

        from .helpers import acting_profile_id
        profile_id = acting_profile_id(request, request.args.get("profile_id")
                                       or body_json.get("profile_id"))

        imported_count = 0
        errors = 0
        for f in feeds:
            feed_url = str(f.get("feed_url") or "").strip()
            title = str(f.get("title") or "").strip() or feed_url
            if not feed_url:
                continue

            try:
                ok = db.add_watchlist_podcast(
                    feed_url=feed_url,
                    title=title,
                    description=f.get("description"),
                    website=f.get("html_url") or f.get("website"),
                    auto_download=True,
                    retention_days=14,
                    profile_id=profile_id,
                )
                if ok:
                    imported_count += 1
            except Exception as sub_err:
                logger.debug("Failed adding OPML feed %s to watchlist: %s", feed_url, sub_err)
                errors += 1

        return jsonify({
            "success": True,
            "action": "subscribe",
            "total_feeds": len(feeds),
            "imported_count": imported_count,
            "errors": errors,
        })

    @bp.route("/opml/export", methods=["GET"])
    @requires("podcasts.access")
    def opml_export():
        """Export all watchlisted podcasts as an OPML 2.0 XML file."""
        db = _db()
        if db is None:
            return jsonify({"success": False, "error": "Database unavailable"}), 500

        from .helpers import acting_profile_id
        profile_id = acting_profile_id(request, request.args.get("profile_id"))

        try:
            shows = db.get_watchlist_podcasts(profile_id=profile_id)
            xml_text = generate_opml_content(shows)
            return Response(
                xml_text,
                mimetype="application/xml",
                headers={
                    "Content-Disposition": "attachment; filename=soulsync-podcasts.opml",
                    "Content-Type": "application/xml; charset=utf-8",
                },
            )
        except Exception as exc:
            logger.exception("opml_export failed: %s", exc)
            return jsonify({"success": False, "error": str(exc)}), 500

    return bp
