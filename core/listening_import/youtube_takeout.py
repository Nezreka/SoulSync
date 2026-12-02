"""youtube music history, from a google takeout export.

the browser opens watch-history.json (takeout: YouTube and YouTube Music,
history, json format) and sends only the youtube music plays, in batches:
the time, the title, the channel. nothing else in the export leaves the
device (plain youtube videos, searches, ads), and anything that isn't a
youtube music play is dropped here again in case a client didn't.

takeout writes "Watched <title>" and the channel. most music plays come
from an artist's "<Artist> - Topic" channel; a music video from the
artist's own channel is often titled "Artist - Song (Official Video)". both
are turned into a plain title and artist before they're matched to the
library, so a play is a real track-level play like the spotify import's:
the same piles, the same dedup against listenbrainz and last.fm, the same
taste-only switch and remove-all.

takeout has no play length, so every entry counts as a play.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.listening_import import spotify_export as base
from core.listening_import.dedup import CANONICAL, insert_import_events
from core.listening_scope import TASTE_ONLY_SOURCES
from utils.logging_config import get_logger

logger = get_logger("listening_import.youtube_takeout")

SOURCE = "youtube_music_takeout"
TABLE = TASTE_ONLY_SOURCES[SOURCE]
MAX_BATCH = base.MAX_BATCH
# takeout knows the second a play started; a scrobble of the same play can
# sit a little later (scrobblers post at the half way point or the end)
TOLERANCE_SECONDS = 240

_VIDEO_ID = re.compile(r"[?&]v=([A-Za-z0-9_-]{11})")
# what a music video's title wraps around the song: (Official Video),
# [Official Audio], (Lyrics), (Visualizer), (MV), (HD) ...
_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*\b(official|video|audio|lyrics?|lyric video|visuali[sz]er|mv|m/v|hd|hq|4k|"
    r"music video|clip officiel|performance video)\b[^\)\]]*[\)\]]",
    re.IGNORECASE)
_CHANNEL_NOISE = re.compile(r"(vevo|official|music|tv|channel)$", re.IGNORECASE)


def _fold(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.casefold())


def split_title(title: str, channel: str) -> Tuple[str, str]:
    """(title, artist) from takeout's title and channel"""
    title = re.sub(r"^Watched\s+", "", base._text(title))
    channel = base._text(channel)
    topic = channel.endswith(" - Topic")
    artist = channel[: -len(" - Topic")].strip() if topic else channel
    if not topic and " - " in title:
        left, right = title.split(" - ", 1)
        chan = _CHANNEL_NOISE.sub("", _fold(channel)) or _fold(channel)
        # "Artist - Song" on the artist's own channel (ArtistVEVO and the like)
        if _fold(left) and (_fold(left) == chan or chan.startswith(_fold(left)) or _fold(left).startswith(chan)):
            artist, title = left.strip(), right
    title = _NOISE.sub("", title).strip(" -")
    return title, artist


def normalize_row(row: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(event, None) for a play to keep, (None, why) for one to drop.

    the row is what the browser sends: time, title, channel, url, and header
    (takeout's own 'YouTube Music' or 'YouTube')."""
    if not isinstance(row, dict):
        return None, "invalid"
    if base._text(row.get("header")) and base._text(row.get("header")) != "YouTube Music":
        return None, "not_music"
    title, artist = split_title(row.get("title"), row.get("channel"))
    when = base._ended_at(row.get("time"))
    if not title or not artist or when is None:
        # a video since removed has no channel: nothing to match it to
        return None, "invalid"
    if when > datetime.now(timezone.utc) + timedelta(days=1):
        return None, "invalid"
    found = _VIDEO_ID.search(base._text(row.get("url")))
    return {
        "track_id": None,
        "video_id": found.group(1) if found else None,
        "title": title[:500],
        "artist": artist[:500],
        "album": "",
        "played_at": when.strftime(CANONICAL),
        "duration_ms": 0,
        "lib2_track_id": None,
        # an export is history, never something to scrobble back
        "scrobble_eligible": False,
    }, None


def import_batch(database, rows: Iterable[Any], profile_id: Any,
                 include_in_stats: Optional[bool] = None) -> Dict[str, Any]:
    """store one batch of parsed plays: {received, kept, added, merged,
    dropped: {not_music, invalid}}"""
    owner = base.import_owner(profile_id)
    rows = list(rows or [])[:MAX_BATCH]
    dropped = {"not_music": 0, "invalid": 0}
    events: List[Dict[str, Any]] = []
    for row in rows:
        event, why = normalize_row(row)
        if event is None:
            dropped[why] += 1
        else:
            event.pop("video_id", None)
            events.append(event)
    base.note_batch(database, owner, len(rows), sum(dropped.values()), include_in_stats, table=TABLE)
    added = 0
    if events:
        base.resolve_library_tracks(database, events)
        added = insert_import_events(database, events, SOURCE, profile_id=owner,
                                     tolerance_seconds=TOLERANCE_SECONDS)
    return {"received": len(rows), "kept": len(events), "added": added,
            "merged": len(events) - added, "dropped": dropped}


def summary(database, profile_id: Any) -> Dict[str, Any]:
    return base.summary(database, profile_id, source=SOURCE, table=TABLE)


def set_include_in_stats(database, profile_id: Any, include: bool) -> bool:
    return base.set_include_in_stats(database, profile_id, include, table=TABLE)


def remove_import(database, profile_id: Any) -> int:
    return base.remove_import(database, profile_id, source=SOURCE, table=TABLE)


__all__ = ["MAX_BATCH", "SOURCE", "import_batch", "normalize_row", "remove_import",
           "set_include_in_stats", "split_title", "summary"]
