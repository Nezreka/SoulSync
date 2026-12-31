"""does the library already have a mirror's tracks? (#1910)

a mirror's track statuses (#1721) read an ownership answer the sync matcher
stamps onto each track. only a sync stamps it, so a playlist pushed some other
way, or never synced, read "not synced yet" on every track even when the
server playlist held all of them.

this asks the same question the download modal's analysis asks (a saved
manual match, then the library) and stamps the same three fields the sync
does. read-only toward everything else: nothing is queued, wishlisted or
pushed, and the next sync overwrites the stamp with its own verdict.

a "missing" is asked again when a file of that name or by that artist came into
the library after it was written. a sync looks before the downloads it starts
are done, so its "missing" stood there until the next sync while the songs
played (#3155). one this check wrote is also asked again once it's
RECHECK_MISSING_AFTER old: a lookup that failed quietly (the library search logs
and answers "not found") can't leave a wrong "not downloaded" behind for good.
what a person said by hand is never asked again.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from core.discovery.wing_it import is_stub_id
from core.playlists.track_status import parse_extra
from core.text.normalize import normalize_for_comparison
from core.text.title_match import bare_name
from utils.logging_config import get_logger

logger = get_logger("playlists.library_check")

# one call checks for at most this long (a library lookup is a few hundred
# ms on a big library, and requests time out at 120s). the caller asks again
# while some remain.
TIME_BUDGET_SECONDS = 15.0
# and never more than this many in one call
MAX_PER_CALL = 500
# a "missing" this check wrote is checked again after this long
RECHECK_MISSING_AFTER = 6 * 3600
# the newest files whose names are compared. more than that since a stamp (a
# first scan, a moved library): then every missing song is worth asking about
NEWEST_FILES = 2000

# who wrote a stamp
_VIA = "library_checked_via"


def _credit_artists(db: Any, artist: str) -> List[str]:
    """the source's credit text, then each artist in it ("A & B" -> A, B).

    the matcher skips an artist form the library has no artist for, so the
    whole "A & B" asked alone never got to compare titles (#2214). split the
    way the importer splits, keeping a run the library knows as one artist
    whole ("Above & Beyond")."""
    from core.library2.importer import split_known_artist_credits

    def known(name: str) -> bool:
        try:
            return bool(db._library_artist_forms([name]))
        except Exception:  # noqa: BLE001 - a failed probe just splits
            return False

    out = [artist]
    for piece in split_known_artist_credits(artist, known):
        if piece.casefold() not in {a.casefold() for a in out}:
            out.append(piece)
    return out


def _query_track(row: Dict[str, Any], extra: Dict[str, Any], db: Any = None) -> Optional[Dict[str, Any]]:
    """the track to look for: the identified match when there is a real one,
    else the source's own title and artist."""
    md = extra.get("matched_data")
    if isinstance(md, dict) and md.get("name") and not is_stub_id(str(md.get("id") or "")):
        artists = md.get("artists") or []
        if isinstance(artists, str):
            artists = [artists]
        if artists:
            return {
                "name": md.get("name"),
                "artists": artists,
                "id": md.get("id"),
                "source_track_id": row.get("source_track_id"),
                "duration_ms": md.get("duration_ms") or row.get("duration_ms"),
                "isrc": md.get("isrc"),
                "external_ids": md.get("external_ids"),
            }
    name = (row.get("track_name") or "").strip()
    artist = (row.get("artist_name") or "").strip()
    if not name or not artist:
        return None
    return {
        "name": name,
        "artists": _credit_artists(db, artist),
        "id": row.get("source_track_id"),
        "source_track_id": row.get("source_track_id"),
        "duration_ms": row.get("duration_ms"),
    }


def _title(text: Any) -> tuple:
    """loose on purpose: a name too many costs one lookup"""
    return "title", normalize_for_comparison(bare_name(str(text or "")))


def _artist(text: Any) -> tuple:
    return "artist", normalize_for_comparison(str(text or ""))


class _Arrived:
    """what came into the library lately and when, by its title and its artist
    (a title may be written another way there). read once, and only when a
    missing song asks"""

    def __init__(self, db: Any) -> None:
        self._db = db
        self._names: Optional[Dict[tuple, float]] = None
        self._back_to = 0.0     # what came before this isn't known

    def _read(self) -> Dict[tuple, float]:
        names: Dict[tuple, float] = {}
        try:
            with self._db._get_connection() as conn:
                rows = conn.execute(
                    """SELECT t.title, t.track_artist, a.name, CAST(strftime('%s', f.added_at) AS INTEGER)
                         FROM (SELECT id, track_id, added_at FROM lib2_track_files
                                ORDER BY id DESC LIMIT ?) f
                         JOIN lib2_tracks t ON t.id = f.track_id
                         LEFT JOIN lib2_albums al ON al.id = t.album_id
                         LEFT JOIN lib2_artists a ON a.id = al.primary_artist_id""", (NEWEST_FILES,)).fetchall()
        except Exception as e:  # noqa: BLE001 - then only the age counts
            logger.debug("newest files unavailable: %s", e)
            return names
        for title, credit, artist, at in rows:
            if at is not None:
                for name in (_title(title), _artist(credit), _artist(artist)):
                    names[name] = max(names.get(name, 0.0), float(at))
        if len(rows) >= NEWEST_FILES:
            self._back_to = min((float(row[3]) for row in rows if row[3] is not None), default=0.0)
        return names

    def since(self, names: List[tuple], checked_at: float) -> bool:
        if self._names is None:
            self._names = self._read()
        return checked_at < self._back_to or any(self._names.get(n, -1.0) >= checked_at for n in names if n[1])


def _due(row: Dict[str, Any], now: float, arrived: Optional[_Arrived]) -> bool:
    extra = parse_extra(row.get("extra_data"))
    if extra.get("in_library") is True:
        return False
    checked_at = extra.get("library_checked_at")
    if not checked_at:
        return True
    if extra.get(_VIA) == "manual":
        return False
    try:
        checked_at = float(checked_at)
    except (TypeError, ValueError):
        return extra.get(_VIA) == "check"
    if extra.get(_VIA) == "check" and now - checked_at >= RECHECK_MISSING_AFTER:
        return True
    if arrived is None:
        return False
    md = extra.get("matched_data")
    md = md if isinstance(md, dict) else {}
    artists = md.get("artists") or []
    artists = artists if isinstance(artists, list) else [artists]
    return arrived.since([_title(row.get("track_name")), _title(md.get("name")), _artist(row.get("artist_name")),
                          *(_artist(a.get("name") if isinstance(a, dict) else a) for a in artists)], checked_at)


def unchecked_rows(tracks: List[Dict[str, Any]], now: Optional[float] = None,
                   db: Any = None) -> List[Dict[str, Any]]:
    """the rows nothing has looked at yet, plus this check's own stale misses
    and those a new file may have answered (that needs ``db``)."""
    now = time.time() if now is None else now
    arrived = _Arrived(db) if db is not None else None
    return [row for row in tracks if _due(row, now, arrived)]


def check_mirror_tracks(db: Any, tracks: List[Dict[str, Any]], *, profile_id: int,
                        source: Optional[str],
                        limit: int = MAX_PER_CALL,
                        time_budget: float = TIME_BUDGET_SECONDS) -> Dict[str, int]:
    """stamp in_library / library_track_id / library_checked_at on the rows
    that are due, up to ``limit`` of them or ``time_budget`` seconds,
    whichever comes first. returns {checked, found, remaining}."""
    from core.downloads.master import live_manual_match, match_track_in_library
    from core.sync.owned_placement import refused
    from core.wishlist.soundcloud_exact import exact_id_of, is_exact_id, upload_acquired

    pending = unchecked_rows(tracks, db=db)
    batch = pending[:max(0, int(limit))]
    alias_cache = {}
    try:
        from core.settings import config_manager
        server_source = config_manager.get_active_media_server()
    except Exception:
        server_source = None
    checked_at = int(time.time())
    deadline = time.monotonic() + max(0.0, float(time_budget))
    checked = found_count = attempted = 0
    for row in batch:
        # at least one per call, so a slow library still makes progress
        if attempted and time.monotonic() >= deadline:
            break
        attempted += 1
        extra = parse_extra(row.get("extra_data"))
        query = _query_track(row, extra, db)
        exact_id = (str(row.get("source_track_id")).split("::", 1)[0]
                    if is_exact_id(row.get("source_track_id")) else exact_id_of(query))
        if exact_id and query is not None:
            # every lookup below then goes by the upload's id
            query = {**query, "id": exact_id}
        found, lib_id, id_kind = False, None, None
        if query is not None:
            try:
                manual = live_manual_match(db, profile_id, query, source)
                if manual:
                    found, lib_id = True, manual.get("library_track_id")
                    id_kind = manual.get("library_track_id_kind") or "lib2"
                elif exact_id:
                    # an exact soundcloud upload is owned by its own download
                    # (its id match above, or its history), never by a library
                    # track with the same names
                    found = upload_acquired(db, query, profile_id)
                else:
                    hit, _conf, db_track = match_track_in_library(
                        db, query, album_tracks_map={}, album_context=None,
                        expected_year=None, album_only=False,
                        alias_cache=alias_cache, server_source=server_source,
                        include_downloads=False)
                    if hit and refused(db, profile_id, query, db_track, server_source):
                        hit = False
                    if hit:
                        found = True
                        lib_id = getattr(db_track, "id", None) if db_track is not None else None
                        id_kind = getattr(db_track, "id_kind", None)
            except Exception as e:  # noqa: BLE001 - one bad row must not stop the rest
                logger.debug("library check failed for mirror track %s: %s", row.get("id"), e)
                continue
        if db.update_mirrored_track_extra_data(row["id"], {
            "in_library": found,
            "library_track_id": lib_id if found else None,
            # a catalogue id and a server id look alike: the stamp says which
            # (review 5 W2-WB-2)
            "library_track_id_kind": id_kind if found and lib_id else None,
            "library_checked_at": checked_at,
            _VIA: "check",
        }):
            checked += 1
            found_count += int(found)
    return {"checked": checked, "found": found_count,
            "remaining": max(0, len(pending) - attempted)}


def check_after_downloads(db: Any, playlist_ids: List[int]) -> None:
    """the playlists a batch of downloads fed, asked again right away: the
    cards on the sync page count these stamps and nobody opens every playlist
    (#3155). never raises, the downloads are done either way."""
    from core.library_scope import library_scope, library_scope_for_profile

    deadline = time.monotonic() + TIME_BUDGET_SECONDS
    for playlist_id in playlist_ids:
        left = deadline - time.monotonic()
        if left <= 0:
            return      # opening the playlist asks the rest
        try:
            playlist = db.get_mirrored_playlist(playlist_id)
            if not playlist:
                continue
            owner = int(playlist.get("profile_id") or 1)
            with library_scope(library_scope_for_profile(owner)):
                check_mirror_tracks(db, db.get_mirrored_playlist_tracks(playlist_id), profile_id=owner,
                                    source=playlist.get("source"), time_budget=left)
        except Exception as e:  # noqa: BLE001
            logger.debug("mirror %s not checked after its downloads: %s", playlist_id, e)


__all__ = ["MAX_PER_CALL", "check_after_downloads", "check_mirror_tracks", "unchecked_rows"]
