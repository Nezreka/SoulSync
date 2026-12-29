"""every play jellyfin's playback reporting plugin wrote down.

jellyfin itself only knows when a song was played last, so plays from before
soulsync were lost, and so was a song put on twice between two looks. with the
plugin (jellyfin's own, emby has the same one) every play is a row: when it
began, who heard it and for how long.

the plugin takes sql and answers with rows. we only ever read.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from core.listening_scope import SHARED_OWNER, media_account_owner
from utils.logging_config import get_logger

logger = get_logger("listening_import.jellyfin_reporting")

# its own name, not "jellyfin": a play jellyfin told us about too is a second
# source for the same one, and the matcher only looks for those across names
SOURCE = "jellyfin_reporting"

_CURSOR_KEY = "listening_jellyfin_reporting_{user}"
_PAGE = 1000

# the plugin writes a play down after it ran for this long, with that moment as
# its time. jellyfin's own time is the start
_WRITTEN_AFTER = 20

# a play this young may still be running, its length isn't final
_SETTLED_AFTER = 3600

# the rule the spotify export has: under 30 seconds was a skip
MIN_HEARD_SECONDS = 30

# the same song from another service this close is this play: some scrobblers
# note when a song ended, not when it began
_SAME_PLAY_SECONDS = 360

_USER = re.compile(r"^[0-9a-f]{32}$")


class NotInstalled(Exception):
    """this server has no playback reporting plugin (or won't let us ask it)."""


def _user(value: Any) -> Optional[str]:
    """a user id as the plugin writes it. goes into sql, so nothing else."""
    text = str(value or "").replace("-", "").strip().lower()
    return text if _USER.match(text) else None


def _whole(value: Any) -> Optional[int]:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def plays_sql(user: str, after: int) -> str:
    # the time is the server's own clock without a zone. 'utc' has the server
    # itself turn it, it knows its summers
    return ("SELECT rowid, CAST(strftime('%s', substr(DateCreated, 1, 19), 'utc') AS INTEGER), "
            "ItemId, ItemName, PlayDuration FROM PlaybackActivity "
            f"WHERE rowid > {int(after)} AND ItemType = 'Audio' "
            f"AND lower(replace(UserId, '-', '')) = '{user}' "
            f"ORDER BY rowid LIMIT {_PAGE}")


NEWEST_SQL = "SELECT COALESCE(MAX(rowid), 0) FROM PlaybackActivity"


def song_from_name(name: Any) -> Optional[Dict[str, str]]:
    """the plugin's own words, "artist - title (album)", for a song that's gone
    from the server. None when it could be read two ways."""
    text = str(name or "").strip()
    if not text.endswith(")"):
        return None
    depth = 0
    for at in range(len(text) - 1, -1, -1):
        depth += (text[at] == ")") - (text[at] == "(")
        if depth == 0:
            break
    else:
        return None
    album, parts = text[at + 1:-1].strip(), text[:at].strip().split(" - ")
    if len(parts) != 2:
        return None
    artist, title = parts[0].strip(), parts[1].strip()
    if not title or not artist or artist == "Not Known":
        return None
    return {"track_title": title, "artist": artist, "album": "" if album == "Not Known" else album}


def _cursor(db, user: str) -> Dict[str, int]:
    key = _CURSOR_KEY.format(user=user)
    try:
        kept = json.loads(db.get_metadata(key) or "")
        return {"row": int(kept["row"]), "since": int(kept["since"])}
    except (TypeError, ValueError, KeyError):
        first = {"row": 0, "since": int(time.time())}
        db.set_metadata(key, json.dumps(first))
        return first


def _events(rows: List[list], songs: Dict[str, dict], user: str, pile: int, since: int) -> List[dict]:
    events = []
    for _row, at, item, name, heard in rows:
        began, seconds = _whole(at), _whole(heard) or 0
        # no length means the server stopped before it could be written
        if not began or 0 < seconds < MIN_HEARD_SECONDS:
            continue
        began -= _WRITTEN_AFTER
        item = str(item or "").replace("-", "").lower()
        song = songs.get(item) or song_from_name(name)
        if not song or not song.get("track_title"):
            continue
        whole = int(song.get("duration_ms") or 0)
        events.append({
            "track_id": item, "title": song["track_title"], "artist": song.get("artist") or "",
            "album": song.get("album") or "",
            "played_at": datetime.fromtimestamp(began, timezone.utc).isoformat(),
            "duration_ms": min(seconds * 1000, whole or seconds * 1000) or whole,
            "server_source": SOURCE, "profile_id": pile, "server_account_id": user, "db_track_id": None,
            # what was played before we began reading is history, not news for
            # last.fm or listenbrainz
            "scrobble_eligible": 1 if began >= since else 0,
        })
    return events


def read_user(db, client, user_id: str, pile: int, *,
              link: Callable[[List[dict]], Any] = lambda events: None,
              should_stop: Callable[[], bool] = lambda: False) -> int:
    """the plays of one jellyfin user we haven't read yet, into that pile.
    client acts as that user. raises NotInstalled. returns how many were new."""
    from core.listening_import.dedup import insert_import_events
    user = _user(user_id)
    if not user:
        return 0
    cursor = _cursor(db, user)
    songs: Dict[str, dict] = {}
    added, restarted = 0, False
    while not should_stop():
        rows = client.playback_reporting(plays_sql(user, cursor["row"]))
        if rows is None:
            break
        if not rows:
            # an emptied or new plugin database counts from one again. reading
            # it all once more is harmless, known plays are known
            newest = client.playback_reporting(NEWEST_SQL) if cursor["row"] and not restarted else None
            if newest and (_whole(newest[0][0]) or 0) < cursor["row"]:
                cursor["row"], restarted = 0, True
                continue
            break
        now = time.time()
        settled = []
        for row in rows:
            if (_whole(row[1]) or 0) > now - _SETTLED_AFTER:
                break
            settled.append(row)
        if settled:
            unknown = {str(r[2] or "").replace("-", "").lower() for r in settled} - set(songs) - {""}
            found = client.songs_played(sorted(unknown)) if unknown else {}
            if found is None:
                break
            songs.update(found)
            events = _events(settled, songs, user_id, pile, cursor["since"])
            link(events)
            added += insert_import_events(db, events, SOURCE, profile_id=pile,
                                          tolerance_seconds=_SAME_PLAY_SECONDS)
            cursor["row"] = _whole(settled[-1][0]) or cursor["row"]
        db.set_metadata(_CURSOR_KEY.format(user=user), json.dumps(cursor))
        if len(settled) < _PAGE:
            break
    return added


def read_all(db, client, users: List[str], owners: Dict[str, int], **kwargs) -> int:
    """every user soulsync reads plays for: the app's own and each linked one."""
    app_user, added = str(getattr(client, "user_id", "") or ""), 0
    for user in users:
        pile = media_account_owner(owners, user) if owners else SHARED_OWNER
        acting = client if user == app_user else client.as_user(user)
        added += read_user(db, acting, user, pile, **kwargs)
    return added


__all__ = ["MIN_HEARD_SECONDS", "NEWEST_SQL", "NotInstalled", "SOURCE", "plays_sql",
           "read_all", "read_user", "song_from_name"]
