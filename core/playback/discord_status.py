"""what you're playing, on your Discord profile. off until you turn it on.

Discord only talks to programs on its own computer, so there are two ways:
the server's own Discord, for one profile, when SoulSync runs on a computer
somebody sits at (the admin picks that); and for everybody else a small file
from their settings that runs next to their Discord and asks here what's
playing, over a link with a secret in it (core/playback/discord_helper.py is
both). every gate leaves a well-formed link open and the route refuses a
secret it doesn't know, like a playlist's lidarr list.

only the song, who it's by, its album, a public cover and how far in it is
ever leave, and nothing in a private session (core/playback/playing.py).
Discord shows the name of the application the ID belongs to.
"""

from __future__ import annotations

import hmac
import json
import re
import secrets
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlsplit

from core.playback import discord_helper, playing
from utils.logging_config import get_logger

logger = get_logger("playback.discord")

# SoulSync's own application at discord.com/developers: public, not a
# secret. an admin can put their own in (discord.application_id)
APPLICATION_ID = "1585020313811427448"

PREFIX = "/api/player/discord/link/"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,64}")
_PATH = re.compile(re.escape(PREFIX) + _TOKEN.pattern + r"\.json")
_APP_ID = re.compile(r"\d{17,20}")
_SERVER = re.compile(r"https?://[A-Za-z0-9.\-\[\]:]{1,255}(?:/[A-Za-z0-9._~/-]{0,200})?")

EVERY = 3.0
# a helper asks every five seconds
HEARD_FOR = 30
TABLE = "player_discord"

_heard: Dict[int, float] = {}
_turned = threading.Event()
_problem = ""


class DiscordError(ValueError):
    """the message is safe to show"""


def is_link_path(path: str, method: str) -> bool:
    """a GET for a well-formed link. only the shape is checked here"""
    return (method or "GET").upper() == "GET" and _PATH.fullmatch(path or "") is not None


def link_path(token: str) -> str:
    return f"{PREFIX}{token}.json"


def ensure_schema(conn) -> None:
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            profile_id INTEGER PRIMARY KEY,
            token TEXT NOT NULL,
            here INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)


def _rows(db: Any) -> list:
    with db._get_connection() as conn:
        ensure_schema(conn)
        return [dict(r) for r in conn.execute(f"SELECT profile_id, token, here FROM {TABLE}")]  # noqa: S608


def get(db: Any, profile_id: int) -> Optional[Dict[str, Any]]:
    return next((r for r in _rows(db) if r["profile_id"] == int(profile_id)), None)


def turn_on(db: Any, profile_id: int, *, here: Optional[bool] = None, new_link: bool = False) -> Dict[str, Any]:
    """on for this profile, or change how. ``here``: on the server's own
    Discord, which shows one profile, so it moves from whoever had it.
    ``new_link``: the old helper stops working"""
    have = get(db, profile_id)
    token = secrets.token_urlsafe(32) if new_link or not have else have["token"]
    on_server = bool(have and have["here"]) if here is None else bool(here)
    with db._get_connection() as conn:
        ensure_schema(conn)
        if on_server:
            conn.execute(f"UPDATE {TABLE} SET here = 0 WHERE profile_id <> ?", (int(profile_id),))  # noqa: S608
        conn.execute(
            f"INSERT INTO {TABLE} (profile_id, token, here) VALUES (?, ?, ?) ON CONFLICT(profile_id) "  # noqa: S608
            "DO UPDATE SET token = excluded.token, here = excluded.here",
            (int(profile_id), token, int(on_server)))
        conn.commit()
    if new_link:
        _heard.pop(int(profile_id), None)
    _turned.set()
    return get(db, profile_id) or {}


def turn_off(db: Any, profile_id: int) -> None:
    with db._get_connection() as conn:
        ensure_schema(conn)
        conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ?", (int(profile_id),))  # noqa: S608
        conn.commit()
    _heard.pop(int(profile_id), None)
    _turned.set()


def by_token(db: Any, token: str) -> Optional[Dict[str, Any]]:
    if not _TOKEN.fullmatch(token or ""):
        return None
    found = None
    for r in _rows(db):
        if hmac.compare_digest(str(r["token"]), token):
            found = r
    return found


def follows(db: Any, profile_id: Any) -> bool:
    """does anybody want to know when this profile pauses?"""
    if profile_id is None:
        return False
    try:
        return get(db, int(profile_id)) is not None
    except Exception as e:  # noqa: BLE001 - playing matters more
        logger.debug("discord status lookup failed: %s", e)
        return False


# ── the application ───────────────────────────────────────────────────────

def application_id(config: Any) -> str:
    own = str(config.get("discord.application_id", "") or "").strip()
    return own if _APP_ID.fullmatch(own) else APPLICATION_ID


def set_application_id(config: Any, value: Any) -> str:
    """'' goes back to SoulSync's own"""
    text = str(value or "").strip()
    if text and not _APP_ID.fullmatch(text):
        raise DiscordError("An application ID is 17 to 20 digits.")
    config.set("discord.application_id", text)
    _turned.set()
    return application_id(config)


# ── the cover ─────────────────────────────────────────────────────────────
# Discord fetches it itself, so it has to be a public one: never this
# server's address, or a media server's with a key in it

_COVER_HOSTS = ("dzcdn.net", "mzstatic.com", "coverartarchive.org", "scdn.co", "theaudiodb.com")
_COVERS = 500
_COVER_AGAIN = 6 * 3600
_covers: "OrderedDict[tuple, tuple]" = OrderedDict()
_covers_lock = threading.Lock()
_looker: Optional[ThreadPoolExecutor] = None


def public_cover(url: Any) -> Optional[str]:
    text = str(url or "").strip()
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username or parts.query or len(text) > 256:
        return None
    return text if any(host == h or host.endswith("." + h) for h in _COVER_HOSTS) else None


def _find_cover(artist: str, album: str) -> Optional[str]:
    from core.metadata.art_lookup import build_art_lookup
    lookup = build_art_lookup(artist, album)
    for source in ("deezer", "itunes"):
        url = public_cover(lookup(source))
        if url:
            return url
    return None


def cover_for(artist: str, album: str, *, find: Optional[Callable[[str, str], Optional[str]]] = None,
              now: Optional[float] = None) -> Optional[str]:
    """the album's public cover if it's known. else it's looked for in the
    background and there next time"""
    global _looker
    if not artist or not album:
        return None
    key = (artist.casefold(), album.casefold())
    t = time.time() if now is None else now
    with _covers_lock:
        have = _covers.get(key)
        if have is not None and (have[0] or t - have[1] < _COVER_AGAIN):
            _covers.move_to_end(key)
            return have[0]
        # asked once: the next ones find this and wait
        _covers[key] = (None, t)
        while len(_covers) > _COVERS:
            _covers.popitem(last=False)
        if _looker is None:
            _looker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="discord-cover")

    def look() -> None:
        try:
            url = (find or _find_cover)(artist, album)
        except Exception as e:  # noqa: BLE001 - it plays without a picture
            logger.debug("no cover for %s: %s", album, e)
            return
        with _covers_lock:
            if key in _covers:
                _covers[key] = (url, t)

    _looker.submit(look)
    return None


def song_for(db: Any, profile_id: int) -> Optional[Dict[str, Any]]:
    """what goes on the profile now, None for nothing. ``db``: the music one"""
    song = playing.song_of(db, profile_id)
    if song:
        song["cover"] = cover_for(song["artist"], song["album"])
    return song


# ── the helper ────────────────────────────────────────────────────────────

def note_heard(profile_id: int, *, now: Optional[float] = None) -> None:
    _heard[int(profile_id)] = time.time() if now is None else now


def helper_file(server: Any, token: str, app_id: str) -> str:
    """the file for somebody's own computer, filled in"""
    server = str(server or "").strip().rstrip("/")
    if not _SERVER.fullmatch(server):
        raise DiscordError("That isn't an address of this server.")
    text = Path(discord_helper.__file__).read_text(encoding="utf-8")
    for name, value in (("SERVER", server), ("LINK", link_path(token)), ("APP_ID", app_id)):
        blank = f'\n{name} = ""\n'
        if text.count(blank) != 1:
            raise RuntimeError(f"the helper has no {name} line")
        text = text.replace(blank, f"\n{name} = {json.dumps(value)}\n")
    return text


def state(db: Any, config: Any, profile_id: int, *, is_admin: bool, now: Optional[float] = None) -> Dict[str, Any]:
    """what the settings show"""
    row = get(db, profile_id)
    t = time.time() if now is None else now
    out: Dict[str, Any] = {
        "on": bool(row), "ready": bool(application_id(config)),
        "helper_connected": bool(row) and t - _heard.get(int(profile_id), 0) < HEARD_FOR}
    if is_admin:
        out["here"] = bool(row and row["here"])
        out["here_found"] = discord_helper.found()
        out["here_problem"] = _problem if out["here"] else ""
        out["application_id"] = str(config.get("discord.application_id", "") or "")
        out["built_in"] = bool(APPLICATION_ID)
    return out


# ── the server's own Discord ──────────────────────────────────────────────

def _here(db: Any) -> Optional[int]:
    return next((r["profile_id"] for r in _rows(db) if r["here"]), None)


def run_here(player_db: Callable[[], Any], music_db: Callable[[], Any], config: Any, stop: threading.Event,
             *, discord: Callable[[str], Any] = discord_helper.Discord, every: float = EVERY) -> None:
    """the server's thread. asleep until a profile is on this computer's
    Discord; one connection for as long as it is"""
    global _problem
    status = None
    using = ""
    while not stop.is_set():
        pid = None
        app = ""
        song = None
        try:
            _turned.clear()
            pid, app = _here(player_db()), application_id(config)
            if pid is not None and app:
                song = song_for(music_db(), pid)
        except Exception as e:  # noqa: BLE001 - a busy database is tried again
            logger.debug("discord status: %s", e)
            stop.wait(every)
            continue
        if status is not None and (pid is None or app != using):
            status.clear()
            status = None
        if pid is None or not app:
            _problem = ""
            _turned.wait()
            continue
        if status is None:
            status, using = discord_helper.Status(discord(app)), app
        try:
            status.tick(song, time.time())
        except Exception:  # noqa: BLE001 - never the end of the thread
            logger.debug("discord status failed", exc_info=True)
        _problem = status.problem
        _turned.wait(every)
    if status is not None:
        status.clear()


def start(player_db: Callable[[], Any], music_db: Callable[[], Any], config: Any) -> threading.Event:
    stop = threading.Event()
    threading.Thread(target=run_here, args=(player_db, music_db, config, stop), daemon=True,
                     name="discord-status").start()
    return stop


__all__ = ["DiscordError", "application_id", "by_token", "cover_for", "ensure_schema", "follows", "get",
           "helper_file", "is_link_path", "link_path", "note_heard", "public_cover", "run_here",
           "set_application_id", "song_for", "start", "state", "turn_off", "turn_on"]
