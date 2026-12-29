"""An announced release you asked for, from the calendar to its day.

The calendar shows releases only MusicBrainz knows about yet
(core/library2/release_sweep). Asking for one files it in the catalogue, so
it is wanted like any other release and the calendar, the artist's page and
the wishlist all speak of the same row.

An announced release has no songs to wish for: no provider lists them before
the day. ``release_day`` asks again once it is out and wishes for them then,
for everyone who asked. It looks once an hour at most, when the wishlist
runs, and backs off when no provider has the songs yet. A release that was
put off is given its new date and waits on.
"""

from __future__ import annotations

import threading
import time
from contextlib import closing
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("library2.announced")

LOOK_BACK_DAYS = 60   # a release still without songs after this stays as it is
PER_RUN = 20
EVERY_SECONDS = 3600

_lock = threading.Lock()
_state: Dict[str, Any] = {"last": None, "running": False}


def file_release(conn, release_group_mbid: Any) -> Optional[int]:
    """The catalogue's id for a release the sweep found: the row that is it
    already, else a new one that nobody wants yet. None when the sweep doesn't
    have it or its artist isn't in the library. The caller commits."""
    from core.library2.discography import _existing_release_index, _link_release_artists, _match_existing
    from core.library2.release_kind import confirm_release_kind
    from core.library2.release_sweep import ensure_table

    group = str(release_group_mbid or "").strip().lower()
    ensure_table(conn)
    found = conn.execute(
        "SELECT artist_mbid, title, primary_type, release_date FROM music_release_calendar "
        "WHERE release_group_mbid = ?", (group,)).fetchone()
    if not found:
        return None
    artist_mbid, title, kind, day = (found[0], found[1], str(found[2] or "album").lower(), found[3])
    artist = conn.execute(
        "SELECT id, name, quality_profile_id FROM lib2_artists WHERE musicbrainz_id IN (?, ?) ORDER BY id LIMIT 1",
        (str(artist_mbid).lower(), str(artist_mbid).upper())).fetchone()
    if not artist:
        return None
    artist_id = int(artist[0])
    held = _match_existing(_existing_release_index(conn, artist_id), title=title, album_type=kind,
                           provider_id=group, source="musicbrainz", release_group_id=group,
                           release_date=day, track_count=None, year=int(day[:4]), several=False)
    # a new album may carry the name of an old one
    if held and (str(held["musicbrainz_release_group_id"] or "").lower() == group
                 or abs(int(held["year"] or str(held["release_date"] or day)[:4]) - int(day[:4])) <= 1):
        conn.execute(
            "UPDATE lib2_albums SET release_date = COALESCE(NULLIF(release_date, ''), ?), "
            "musicbrainz_release_group_id = COALESCE(NULLIF(musicbrainz_release_group_id, ''), ?) WHERE id = ?",
            (day, group, held["id"]))
        return int(held["id"])
    from core.library2.profile_lookup import default_quality_profile_id
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO lib2_albums (primary_artist_id, title, album_type, release_date, year, external_ids, "
        "origin, monitored, quality_profile_id, musicbrainz_release_group_id) "
        "VALUES (?, ?, ?, ?, ?, '{}', 'discography', 0, ?, ?)",
        (artist_id, title, kind, day, int(day[:4]), artist[2] or default_quality_profile_id(conn), group))
    album_id = int(cursor.lastrowid)
    confirm_release_kind(cursor, album_id, kind)
    _link_release_artists(conn, album_id, artist_id, artist[1], (), "musicbrainz")
    return album_id


def due(conn, today: Optional[date] = None) -> List[Dict[str, Any]]:
    """Releases somebody asked for that are out and have no songs yet:
    [{id, group, profiles}]."""
    today = today or date.today()
    rows = conn.execute(
        """SELECT al.id, al.monitored, al.musicbrainz_release_group_id
             FROM lib2_albums al
            WHERE al.release_date >= ? AND al.release_date < ?
              AND length(al.release_date) >= 10
              AND al.origin = 'discography'
              AND (al.tracklist_retry_at IS NULL OR al.tracklist_retry_at <= CURRENT_TIMESTAMP)
              AND (al.monitored = 1 OR EXISTS (
                    SELECT 1 FROM lib2_monitor_rules r
                     WHERE r.entity_type = 'album' AND r.entity_id = al.id AND r.monitored = 1))
              AND NOT EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id)
            ORDER BY al.release_date DESC, al.id LIMIT ?""",
        ((today - timedelta(days=LOOK_BACK_DAYS)).isoformat(),
         (today + timedelta(days=1)).isoformat(), PER_RUN)).fetchall()
    from core.library2 import ADMIN_PROFILE_ID
    out = []
    for row in rows:
        profiles: Set[int] = {int(r[0]) for r in conn.execute(
            "SELECT profile_id FROM lib2_monitor_rules WHERE entity_type = 'album' "
            "AND entity_id = ? AND monitored = 1", (row[0],)) if int(r[0]) > 0}
        if row[1]:
            profiles.add(ADMIN_PROFILE_ID)
        if profiles:
            out.append({"id": int(row[0]), "group": str(row[2] or ""), "profiles": sorted(profiles)})
    return out


def _put_off(conn, client: Optional[Callable[[], Any]], release: Dict[str, Any], today: date) -> bool:
    """MusicBrainz has a later day for it now: it waits for that one."""
    if not release["group"] or client is None:
        return False
    try:
        found = client().get_release_group(release["group"]) or {}
    except Exception as e:  # noqa: BLE001 - the date we have stands
        logger.debug("release date of album %s not asked: %s", release["id"], e)
        return False
    day = str(found.get("first-release-date") or "")
    if len(day) != 10 or day <= today.isoformat():
        return False
    conn.execute("UPDATE lib2_albums SET release_date = ?, year = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                 (day, int(day[:4]), release["id"]))
    conn.commit()
    logger.info("album %s was put off to %s", release["id"], day)
    return True


def release_day(db: Any, config_manager: Any, *, client: Optional[Callable[[], Any]] = None,
                today: Optional[date] = None, approve: Optional[Callable[..., int]] = None) -> Dict[str, int]:
    """Wish for the songs of what came out. {out, wished, put_off}"""
    if approve is None:
        from core.library2.discography import approve_release as approve
    today = today or date.today()
    done = {"out": 0, "wished": 0, "put_off": 0}
    with closing(db._get_connection()) as conn:
        releases = due(conn, today)
        for release in releases:
            if _put_off(conn, client, release, today):
                done["put_off"] += 1
                continue
            done["out"] += 1
            for profile in release["profiles"]:
                try:
                    done["wished"] += int(approve(db, config_manager, release["id"], profile_id=profile,
                                                  requested=True) or 0)
                except LookupError:
                    break
                # nobody lists its songs yet: asking again for the next
                # profile would only ask the same providers again
                if not conn.execute("SELECT 1 FROM lib2_tracks WHERE album_id = ? LIMIT 1",
                                    (release["id"],)).fetchone():
                    break
    if releases:
        logger.info("release day: %(out)d out, %(wished)d songs wished for, %(put_off)d put off", done)
    return done


def start_if_due(get_db: Callable[[], Any], config_manager: Any) -> bool:
    """Look in the background, once an hour at most. True when it started."""
    with _lock:
        fresh = _state["last"] is not None and time.monotonic() - _state["last"] < EVERY_SECONDS
        if _state["running"] or fresh:
            return False
        _state.update(running=True, last=time.monotonic())

    def musicbrainz() -> Any:
        from core.musicbrainz_service import get_musicbrainz_service
        return get_musicbrainz_service().mb_client

    def run() -> None:
        try:
            release_day(get_db(), config_manager, client=musicbrainz)
        except Exception:  # noqa: BLE001 - the next run looks again
            logger.warning("release day check failed", exc_info=True)
        finally:
            _state["running"] = False

    threading.Thread(target=run, name="release-day", daemon=True).start()
    return True


__all__ = ["due", "file_release", "release_day", "start_if_due"]
