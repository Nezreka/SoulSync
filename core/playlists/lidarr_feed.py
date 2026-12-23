"""a playlist as a list lidarr can follow.

lidarr's "Custom List" reads a url every few hours and adds the artists it
finds there: ``[{"MusicBrainzId": "<artist>"}, ...]``. it can't send a login,
so each playlist gets a link of its own with a secret in it. there is none
until the playlist's owner makes one, and it can be swapped or taken away.
every gate leaves a well-formed feed path open and the route refuses a secret
it doesn't know, like the calendar feed (core/video/calendar_feed.py).

lidarr may be set to drop artists that left its lists, so a list that can't
be worked out is an error, never an empty one.
"""

from __future__ import annotations

import hmac
import re
import secrets
import threading
from typing import Any, Dict, List, Optional, Sequence

from utils.logging_config import get_logger

logger = get_logger("playlists.lidarr_feed")

FEED_PREFIX = "/api/playlist-feed/"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,64}")
_FEED_PATH = re.compile(re.escape(FEED_PREFIX) + _TOKEN.pattern + r"\.json")

MISSING = "missing"  # the artists of songs that aren't in the library
ALL = "all"
SONGS = (MISSING, ALL)

# names asked about in one go. musicbrainz answers one a second, and lidarr
# comes back for the rest
_LOOKUPS = 500

_looking: set = set()
_looking_lock = threading.Lock()


def is_feed_path(path: str, method: str) -> bool:
    """a GET for a well-formed feed link. only the shape is checked here"""
    return (method or "GET").upper() == "GET" and _FEED_PATH.fullmatch(path or "") is not None


def feed_path(token: str) -> str:
    return f"{FEED_PREFIX}{token}.json"


def ensure_schema(cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS playlist_feeds (
            playlist_id INTEGER PRIMARY KEY,
            token TEXT NOT NULL,
            songs TEXT NOT NULL DEFAULT 'missing',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            read_at TIMESTAMP,
            FOREIGN KEY (playlist_id) REFERENCES mirrored_playlists(id) ON DELETE CASCADE
        )
    """)


# ── the link ──────────────────────────────────────────────────────────────

def get(db: Any, playlist_id: int) -> Optional[Dict[str, Any]]:
    with db._get_connection() as conn:
        row = conn.execute("SELECT playlist_id, token, songs, read_at FROM playlist_feeds WHERE playlist_id = ?",
                           (int(playlist_id),)).fetchone()
    return dict(row) if row else None


def save(db: Any, playlist_id: int, *, songs: Optional[str] = None, new_link: bool = False) -> Dict[str, Any]:
    """make the playlist's link, or change which songs count. ``new_link``:
    swap the secret, the old link stops working"""
    if songs is not None and songs not in SONGS:
        raise ValueError("songs must be missing or all")
    have = get(db, playlist_id)
    token = secrets.token_urlsafe(32) if new_link or not have else have["token"]
    keep = songs or (have or {}).get("songs") or MISSING
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO playlist_feeds (playlist_id, token, songs) VALUES (?, ?, ?) ON CONFLICT(playlist_id) "
            "DO UPDATE SET token = excluded.token, songs = excluded.songs, "
            # nobody has read the new link yet
            "read_at = CASE WHEN token = excluded.token THEN read_at END",
            (int(playlist_id), token, keep))
        conn.commit()
    return get(db, playlist_id) or {}


def remove(db: Any, playlist_id: int) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM playlist_feeds WHERE playlist_id = ?", (int(playlist_id),))
        conn.commit()


def by_token(db: Any, token: str) -> Optional[Dict[str, Any]]:
    if not _TOKEN.fullmatch(token or ""):
        return None
    with db._get_connection() as conn:
        rows = conn.execute("SELECT playlist_id, token, songs, read_at FROM playlist_feeds").fetchall()
    found = None
    for r in rows:
        if hmac.compare_digest(str(r["token"]), token):
            found = dict(r)
    return found


def note_read(db: Any, playlist_id: int) -> None:
    """when it was last read, at most once a minute. best effort"""
    try:
        with db._get_connection() as conn:
            conn.execute("UPDATE playlist_feeds SET read_at = CURRENT_TIMESTAMP WHERE playlist_id = ? "
                         "AND (read_at IS NULL OR read_at < datetime('now', '-1 minute'))", (int(playlist_id),))
            conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("feed read time not saved: %s", exc)


# ── who is on it ──────────────────────────────────────────────────────────

def _names(credit: str) -> List[str]:
    """who a song's credit could be by, best guess first: the whole credit (an
    act can have a comma or an "&" in its name), then the first one named"""
    from core.playlists.user_playlists import _FEAT
    whole = _FEAT.sub("", str(credit or "")).strip()
    if not whole:
        return []
    from core.matching.artist_credit import split_names
    first = (split_names(whole, conjunctions=False) or [whole])[0]
    return [whole] if first.casefold() == whole.casefold() else [whole, first]


def wanted_credits(db: Any, playlist_id: int, songs: str) -> List[str]:
    """the credits of the playlist's songs, each once, in playlist order.
    raises when the playlist or the library can't be read"""
    from core.player.playlists import in_library
    # not get_mirrored_playlist_tracks: a read that fails is an empty list there
    with db._get_connection() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT track_name, artist_name, album_name, extra_data FROM mirrored_playlist_tracks "
            "WHERE playlist_id = ? ORDER BY position", (int(playlist_id),)).fetchall()]
    if songs != ALL and rows:
        # anyone's copy counts: lidarr looks after the whole server's music
        have = in_library(db, rows, playlist_id=int(playlist_id))
        rows = [r for r, owned in zip(rows, have, strict=True) if not owned]
    out: Dict[str, str] = {}
    for r in rows:
        credit = str(r.get("artist_name") or "").strip()
        if credit:
            out.setdefault(credit.casefold(), credit)
    return list(out.values())


def _answers(db: Any, names: Sequence[str]) -> Dict[str, Optional[str]]:
    """{name: its MusicBrainz id, or None when nobody has one} for the names
    there's an answer for, without asking musicbrainz: the library's artists,
    then what was asked before. raises when neither can be read"""
    from core.subsonic.library import _sql_lower
    names = list(dict.fromkeys(names))
    out: Dict[str, Optional[str]] = {}
    with db._get_connection() as conn:
        for i in range(0, len(names), 400):
            chunk = names[i:i + 400]
            marks = ",".join("?" * len(chunk))
            # an id once found stays (an artist mustn't drop off the list for
            # a day); "nobody" is asked again after a month
            for r in conn.execute(
                    "SELECT entity_name, musicbrainz_id FROM musicbrainz_cache WHERE entity_type = "
                    f"'artist_recording_pin' AND artist_name IS NULL AND entity_name IN ({marks}) AND "
                    "(musicbrainz_id IS NOT NULL OR last_updated > datetime('now', '-31 days')) "
                    "ORDER BY last_updated", chunk).fetchall():
                out[r[0]] = r[1] or out.get(r[0])
            ids: Dict[str, set] = {}
            for r in conn.execute(
                    f"SELECT LOWER(name), musicbrainz_id FROM lib2_artists WHERE LOWER(name) IN ({marks}) "
                    "AND COALESCE(musicbrainz_id, '') <> ''", [_sql_lower(n) for n in chunk]).fetchall():
                ids.setdefault(r[0], set()).add(r[1])
            for n in chunk:
                # two acts with one name: the name doesn't say which
                found = ids.get(_sql_lower(n)) or ()
                if len(found) == 1:
                    out[n] = next(iter(found))
    return out


def resolve(db: Any, credits: Sequence[str]) -> Dict[str, Any]:
    """{artists: [{mbid, name}], unknown: [credits musicbrainz can't place],
    waiting: [credits nobody has asked about yet]}"""
    tries = {credit: _names(credit) for credit in credits}
    answers = _answers(db, [n for names in tries.values() for n in names])
    artists: Dict[str, str] = {}
    unknown: List[str] = []
    waiting: List[str] = []
    for credit, names in tries.items():
        hit = next((n for n in names if answers.get(n)), None)
        # the whole credit first: until it's answered, the first name is a guess
        if hit is not None and all(n in answers for n in names[:names.index(hit)]):
            artists.setdefault(answers[hit], hit)
        else:
            (unknown if all(n in answers for n in names) else waiting).append(credit)
    return {"artists": [{"mbid": m, "name": n} for m, n in artists.items()], "unknown": unknown, "waiting": waiting}


def look_up(db: Any, service: Any, credits: Sequence[str]) -> int:
    """ask musicbrainz about the ones nobody has asked about; the service
    keeps the answers. stops at the first one it can't get. how many it asked"""
    asked = 0
    for credit in list(credits)[:_LOOKUPS]:
        names = _names(credit)
        answers = _answers(db, names)
        for name in names:
            mbid = answers.get(name)
            if name not in answers:
                try:
                    mbid = service._resolve_unambiguous_artist_mbid(name)
                except Exception as exc:  # noqa: BLE001 - an outage: the next read tries again
                    logger.debug("musicbrainz didn't answer about %r: %s", name, exc)
                    return asked
                asked += 1
            if mbid:
                break
    return asked


def look_up_soon(db: Any, service: Any, playlist_id: int, credits: Sequence[str]) -> bool:
    """the same in the background, one at a time per playlist"""
    key = int(playlist_id)
    if not credits:
        return False
    with _looking_lock:
        if key in _looking:
            return False
        _looking.add(key)

    def run():
        try:
            look_up(db, service, credits)
        except Exception:  # noqa: BLE001
            logger.warning("looking up the artists of playlist %s failed", key, exc_info=True)
        finally:
            with _looking_lock:
                _looking.discard(key)

    threading.Thread(target=run, name=f"playlist-feed-{key}", daemon=True).start()
    return True


def artists_for(db: Any, service: Any, feed: Dict[str, Any], owner: Any = None) -> Dict[str, Any]:
    """who is on this feed now, asking after the rest in the background.
    ``owner``'s blocked artists stay off it"""
    found = resolve(db, wanted_credits(db, feed["playlist_id"], feed["songs"]))
    if owner:
        from core.discovery.blocked import BlockedArtists
        blocked = BlockedArtists.load(db, owner)
        found["artists"] = [a for a in found["artists"] if not blocked.blocks_artist(a)]
    if found["waiting"]:
        look_up_soon(db, service, feed["playlist_id"], found["waiting"])
    return found


def import_list(artists: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """what lidarr's Custom List reads. it only looks at MusicBrainzId, the
    name is for whoever opens the link in a browser"""
    return [{"MusicBrainzId": a["mbid"], "ArtistName": a["name"]} for a in artists]


__all__ = ["ALL", "FEED_PREFIX", "MISSING", "SONGS", "artists_for", "by_token", "ensure_schema", "feed_path", "get",
           "import_list", "is_feed_path", "look_up", "look_up_soon", "note_read", "remove", "resolve", "save",
           "wanted_credits"]
