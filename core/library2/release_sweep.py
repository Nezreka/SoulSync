"""What your artists are releasing: a daily MusicBrainz sweep for the calendar.

The library's catalogue knows the releases it has seen, but not what's
announced. Once a day the artists that are yours (you own something by them,
or they're on your watchlist) are asked of MusicBrainz in batches, one
release-group search per batch of artist ids, for albums, EPs and singles
first released within ``WINDOW_DAYS`` either side of today. What comes back
is kept in ``music_release_calendar`` and the calendar shows it beside the
catalogue's own releases.

Goes through SoulSync's MusicBrainz client, so it shares the one pace every
MusicBrainz call keeps (a mirror set in Settings is used too). Only public
artist ids are sent. A sweep that can't finish keeps what the last one found:
rows are replaced only when nearly every batch answered.
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.release_sweep")

WINDOW_DAYS = 90
BATCH = 40              # artist ids per search (the url stays well under 2k)
MAX_PAGES = 5           # 500 release groups a batch at most
STALE_HOURS = 20        # a calendar opened after this asks again
REPLACE_SHARE = 0.9     # rows are replaced only when this share of batches answered

# kinds of release that aren't a release you'd wait for
SKIP_SECONDARY = frozenset({"dj-mix", "interview", "audiobook", "spokenword", "audio drama",
                            "field recording"})

_lock = threading.Lock()
_running = {"on": False}


def ensure_table(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS music_release_calendar (
            release_group_mbid TEXT PRIMARY KEY,
            artist_mbid TEXT NOT NULL,
            title TEXT NOT NULL,
            primary_type TEXT,
            secondary_types TEXT,
            release_date TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_music_release_calendar_date "
                 "ON music_release_calendar(release_date)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS music_release_calendar_meta (
            key TEXT PRIMARY KEY, value TEXT)""")


def _meta(conn, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM music_release_calendar_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _set_meta(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO music_release_calendar_meta(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def status(conn) -> Dict[str, Any]:
    """When the last sweep finished and whether one runs now."""
    ensure_table(conn)
    return {"swept_at": _meta(conn, "swept_at"), "running": _running["on"],
            "last_error": _meta(conn, "last_error") or None}


def is_stale(conn, now: Optional[datetime] = None) -> bool:
    ensure_table(conn)
    raw = _meta(conn, "swept_at")
    if not raw:
        return True
    try:
        swept = datetime.fromisoformat(raw)
    except ValueError:
        return True
    now = now or datetime.now(timezone.utc)
    if swept.tzinfo is None:
        swept = swept.replace(tzinfo=timezone.utc)
    return now - swept > timedelta(hours=STALE_HOURS)


def artists_to_sweep(conn) -> List[str]:
    """MusicBrainz ids of the artists that are yours: one of their albums is
    in a library, or they're on the watchlist."""
    from core.library2.sql_util import ANY_OWNER, monitored_sql, owned_sql
    rows = conn.execute(
        "SELECT DISTINCT LOWER(ar.musicbrainz_id) FROM lib2_artists ar "
        "WHERE ar.musicbrainz_id IS NOT NULL AND length(ar.musicbrainz_id) = 36 "
        f"AND ({monitored_sql('artist', 'ar')}=1 OR EXISTS (SELECT 1 FROM lib2_albums own "
        f"WHERE own.primary_artist_id = ar.id AND {owned_sql('album', 'own', scope=ANY_OWNER)}))"
    ).fetchall()
    return sorted({r[0] for r in rows if r[0]})


def _rows_from(groups: List[Dict[str, Any]], batch: List[str]) -> List[tuple]:
    wanted = set(batch)
    out = []
    for rg in groups or []:
        day = str(rg.get("first-release-date") or "")
        if len(day) != 10 or not rg.get("id") or not rg.get("title"):
            continue   # a year or a month alone can't be put on a day
        secondary = [str(t).lower() for t in (rg.get("secondary-types") or [])]
        if any(t in SKIP_SECONDARY for t in secondary):
            continue
        artist = next((c.get("artist", {}).get("id") for c in rg.get("artist-credit") or []
                       if isinstance(c, dict) and str(c.get("artist", {}).get("id") or "").lower() in wanted),
                      None)
        if not artist:
            continue   # someone else's release that merely credits them
        out.append((str(rg["id"]).lower(), str(artist).lower(), str(rg["title"]),
                    str(rg.get("primary-type") or "").lower() or None, ",".join(secondary) or None, day))
    return out


def sweep(conn, client, *, today: Optional[date] = None,
          sleep: Callable[[float], None] = time.sleep) -> Dict[str, Any]:
    """Ask MusicBrainz about every artist of yours and keep what's dated
    within the window. Returns ``{artists, batches, answered, releases}``."""
    ensure_table(conn)
    today = today or date.today()
    first = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    last = (today + timedelta(days=WINDOW_DAYS)).isoformat()
    artists = artists_to_sweep(conn)
    batches = [artists[i:i + BATCH] for i in range(0, len(artists), BATCH)]
    found: Dict[str, tuple] = {}
    answered = 0
    error = None
    for batch in batches:
        try:
            offset = 0
            for _page in range(MAX_PAGES):
                page = client.search_release_groups_by_artists(batch, first, last, limit=100, offset=offset)
                groups = page.get("release-groups") or []
                for row in _rows_from(groups, batch):
                    found[row[0]] = row
                offset += len(groups)
                if not groups or offset >= int(page.get("count") or 0):
                    break
            answered += 1
        except Exception as e:  # noqa: BLE001 - one batch that fails is retried next sweep
            error = f"{type(e).__name__}: {e}"
            logger.info("release calendar: a MusicBrainz batch failed (%s)", error)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    complete = not batches or answered / len(batches) >= REPLACE_SHARE
    with conn:
        if complete:
            conn.execute("DELETE FROM music_release_calendar")
        conn.executemany(
            "INSERT INTO music_release_calendar(release_group_mbid, artist_mbid, title, primary_type, "
            "secondary_types, release_date, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(release_group_mbid) DO UPDATE SET artist_mbid=excluded.artist_mbid, "
            "title=excluded.title, primary_type=excluded.primary_type, "
            "secondary_types=excluded.secondary_types, release_date=excluded.release_date, "
            "fetched_at=excluded.fetched_at",
            [(*row, stamp) for row in found.values()])
        if complete:
            _set_meta(conn, "swept_at", stamp)
            _set_meta(conn, "last_error", "")
        else:
            _set_meta(conn, "last_error", error or "MusicBrainz didn't answer every batch")
    logger.info("release calendar: %d artists, %d/%d batches answered, %d releases",
                len(artists), answered, len(batches), len(found))
    return {"artists": len(artists), "batches": len(batches), "answered": answered,
            "releases": len(found), "complete": complete}


def start_if_stale(connect: Callable[[], Any], client_factory: Callable[[], Any],
                   *, force: bool = False) -> bool:
    """Start a sweep in the background when the last is older than a day (or
    ``force``). True when one was started. Never two at once."""
    with _lock:
        if _running["on"]:
            return False
        conn = connect()
        try:
            if not force and not is_stale(conn):
                return False
        finally:
            conn.close()
        _running["on"] = True

    def run():
        conn = connect()
        try:
            sweep(conn, client_factory())
        except Exception:  # noqa: BLE001
            logger.warning("release calendar sweep failed", exc_info=True)
        finally:
            conn.close()
            _running["on"] = False

    threading.Thread(target=run, name="release-calendar-sweep", daemon=True).start()
    return True
